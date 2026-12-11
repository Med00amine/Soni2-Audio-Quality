"""The books being checked: their files, what was found in them, and every change made.

One folder per book under the data folder::

    book/       the delivery, unpacked; corrections are written here
    upload/     the ZIP while it is being unpacked
    history/N/  the files as they were before change N, so it can be undone
    heard/      what was measured in each audio file
    listen/     exact copies, to be listened to, of audio of variable bitrate
    state.json  name, profile, changes, the reviewer's marks and the last result

The file the person uploaded stays on their computer as it was.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
import time
import uuid
import zipfile
from collections import Counter
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

import numpy as np

from . import fixes, intake
from .book import FORMATS, Book
from .catalogue import CATEGORIES, RULES
from .checks import Checks, Issue, metadata, verdict
from .sound import Sound, listen_all, listening_copy
from .xmlio import load

# More than this of one kind is the same mistake over and over: the count says it.
MAX_PER_RULE = 300
MARKS = {"pronunciation": "Mal pronunciado", "missing": "Faltan palabras", "extra": "Sobran o se repiten palabras",
         "noise": "Ruido o corte", "pause": "Pausa incorrecta", "tone": "Entonación extraña", "other": "Otro"}
_ID = re.compile(r"^[0-9a-f]{12}$")


class Busy(RuntimeError):
    """Something is already being done with this book."""


STAGES = {"open": "Abrir", "read": "Reconocer", "listen": "Escuchar", "check": "Comprobar", "fix": "Corregir"}


class Session:
    def __init__(self, folder: Path, name: str = "", profile: str = "norma") -> None:
        self.folder = folder
        self.id = folder.name
        self.lock = threading.Lock()
        self.progress = {"stage": "", "done": 0, "total": 0}
        self.working = False
        self.error = ""
        self._book: Book | None = None
        self._sounds: dict[str, Sound] = {}
        self.state: dict = {"name": name, "profile": profile, "created": datetime.now().isoformat(timespec="seconds"),
                            "books": [], "chosen": 0, "intake": [], "history": [], "marks": [], "result": None,
                            "first": None}
        if (folder / "state.json").is_file():
            self.state |= json.loads((folder / "state.json").read_text(encoding="utf-8"))
            if self.state["result"] is None:
                self.error = "La prueba se interrumpió. Borra este libro y vuelve a subirlo."

    # ------------------------------------------------------------- basics

    @property
    def files(self) -> Path:
        return self.folder / "book"

    def save(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        temporary = self.folder / "state.tmp"
        temporary.write_text(json.dumps(self.state, ensure_ascii=False), encoding="utf-8")
        temporary.replace(self.folder / "state.json")

    def _step(self, stage: str, done: int = 0, total: int = 0) -> None:
        self.progress = {"stage": stage, "done": done, "total": total}

    @contextmanager
    def held(self):
        """The book to oneself for something short; a long job is not waited for."""
        if self.working or not self.lock.acquire(timeout=60):
            raise Busy("Este libro se está probando; espera a que termine.")
        try:
            yield self
        finally:
            self.lock.release()

    def begin(self, work, *args) -> None:
        """Do something long in the background; only one thing at a time."""
        if not self.lock.acquire(blocking=False):
            raise Busy("Este libro se está probando; espera a que termine.")
        self.working, self.error = True, ""
        self._step("open")

        def run() -> None:
            try:
                work(*args)
            except (intake.IntakeError, fixes.EditError, RuntimeError) as exc:
                self.error = str(exc)
            except Exception as exc:  # noqa: BLE001 - shown to the person, and logged
                import logging
                logging.getLogger("audio_quality").exception("El trabajo ha fallado")
                self.error = f"Ha fallado algo inesperado: {type(exc).__name__}: {exc}"
            finally:
                self.working = False
                self.lock.release()

        threading.Thread(target=run, daemon=True).start()

    def change(self, label: str, work) -> list[str]:
        """Make one correction now, save it so it can be undone, and check the book again."""
        with self.held():
            book, sounds = self.correctable()
            change = fixes.Change(book)
            try:
                work(book, change, sounds)
                self._commit(label, change)
            finally:
                # The book in memory may be half changed: read it again from disk.
                self._book = None
            self.check()
            return change.done

    # -------------------------------------------------------------- intake

    def receive(self) -> None:
        """Unpack what was uploaded, find the book in it, and check it."""
        self._step("open")
        upload = self.folder / "upload"
        sent = [path for path in self.files.rglob("*") if path.is_file()] if self.files.is_dir() else []
        if not sent:
            raise intake.IntakeError("No ha llegado ningún archivo.")
        if len(sent) == 1 and sent[0].suffix.lower() in {".zip", ".epub"}:
            # Sent as one file or as a folder with one ZIP inside: it is the same to the person.
            upload.mkdir(exist_ok=True)
            archive = upload / "book.zip"
            os.replace(sent[0], archive)
            shutil.rmtree(self.files)
            self.state["intake"] = intake.unpack(archive, self.files,
                                                 lambda done, total: self._step("open", done, total))
            shutil.rmtree(upload, ignore_errors=True)
            if not self.files.is_dir():
                raise intake.IntakeError("El ZIP está vacío.")
        self._step("read")
        self.state["books"] = intake.find_books(self.files)
        self.check()

    def opened(self) -> tuple[Book, dict[str, Sound]]:
        """The book and its audio, read once and kept until something changes."""
        if self._book is None:
            if not self.state["books"]:
                raise intake.IntakeError("Este libro todavía no se ha abierto.")
            book = Book(self.files, self.state["books"][self.state["chosen"]])
            files = {name: book.root / name for name in book.audio_files}
            self._sounds = listen_all(files, self.folder / "heard",
                                      lambda done, total: self._step("listen", done, total))
            book.complete(self._sounds)
            self._book = book
        return self._book, self._sounds

    def correctable(self) -> tuple[Book, dict[str, Sound]]:
        """Corrections know DAISY 3 only: in another format they would write what does not belong there."""
        book, sounds = self.opened()
        if book.format != "daisy3":
            raise fixes.EditError("Soni2 Audio Quality solo corrige libros DAISY 3; los de otros formatos los prueba.")
        return book, sounds

    def check(self) -> None:
        self._step("read")
        started = time.monotonic()
        book, sounds = self.opened()
        self._step("check")
        checks = Checks(book, sounds, self.state["profile"], self.state["intake"])
        issues = checks.run()
        plan: dict[str, list[str]] = {}
        if book.format == "daisy3":
            # The corrections are tried on a second copy: they change the book they are given.
            copy = Book(self.files, self.state["books"][self.state["chosen"]])
            copy.complete(sounds)
            plan = fixes.plan(copy, sounds, self.state["profile"])
        self.state["result"] = self._result(book, sounds, checks, issues, plan)
        self.state["result"]["seconds"] = round(time.monotonic() - started, 1)
        for mark in self.state["marks"]:
            # A correction moves the times and the text; the mark stays on its sentence.
            mark |= self._sentence(book, mark["unit"])
        if self.state["first"] is None:
            self.state["first"] = {key: self.state["result"]["verdict"][key] for key in ("status", "errors", "warnings")}
        self.save()

    def _result(self, book: Book, sounds: dict[str, Sound], checks: Checks, issues: list[Issue], plan: dict) -> dict:
        counts = Counter(issue.rule for issue in issues)
        kept: Counter = Counter()
        listed = []
        flagged: dict[str, str] = {}  # every text with something wrong, also those past the limit
        for issue in issues:
            if issue.unit is not None and flagged.get(str(issue.unit)) != "error":
                flagged[str(issue.unit)] = RULES[issue.rule].severity
            kept[issue.rule] += 1
            if kept[issue.rule] <= MAX_PER_RULE:
                listed.append(issue.as_dict())
        root = book.doc(book.entry).root if book.entry else None
        dc, meta = metadata(root) if root is not None else ({}, {})
        fields = {f"dc:{name}": values[0] for name, values in dc.items() if values}
        fields |= {name: values[0] for name, values in meta.items() if values}
        return {
            "format": book.format, "format_label": FORMATS[book.format], "title": book.title or self.state["name"],
            "verdict": verdict(issues, len(self.state["marks"])), "counts": dict(counts), "issues": listed,
            "flagged": flagged,
            "plan": plan, "facts": checks.facts, "fields": fields,
            "totals": {"ms": sum(clip.end - clip.begin for clip in book.clips if clip.valid),
                       "units": sum(bool(unit.clips) for unit in book.units), "audio": len(sounds),
                       "sections": len(book.spine), "entries": sum(nav.kind == "point" for nav in book.nav),
                       "pages": sum(nav.kind == "page" for nav in book.nav), "files": len(book.files),
                       "bytes": sum(book.files.values())},
        }

    # ------------------------------------------------------------- changes

    def _commit(self, label: str, change: fixes.Change) -> None:
        """Write what a correction touched, keeping each file as it was."""
        if change.empty:
            raise fixes.EditError("No había nada que cambiar.")
        number = len(self.state["history"]) + 1
        backup = self.folder / "history" / str(number)
        shutil.rmtree(backup, ignore_errors=True)
        root = change.book.root
        # Build every new content first: if one cannot be written, nothing has changed yet.
        contents: dict[str, bytes] = {path: doc.data() for path, doc in change.docs.items()} | change.created
        saved, created = [], []
        for path in [*contents, *change.replaced]:
            target = root / path
            if target.is_file():
                keep = backup / "files" / path
                keep.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(target, keep)
                saved.append(path)
            else:
                created.append(path)
        entry = {"label": label, "at": datetime.now().isoformat(timespec="seconds"), "done": change.done,
                 "saved": saved, "created": created, "chosen": self.state["chosen"],
                 "before": {key: self.state["result"]["verdict"][key] for key in ("errors", "warnings")}}
        # Recorded before writing, so a change cut short half way can still be undone.
        self.state["history"].append(entry)
        self.save()
        for path, content in contents.items():
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_name(target.name + ".new")
            temporary.write_bytes(content)
            if path in change.docs and load(path, temporary).root is None:
                temporary.unlink()
                self._restore(entry, backup, root)
                self.state["history"].pop()
                self.save()
                raise fixes.EditError(f"«{path}» habría quedado mal escrito; no se ha cambiado nada.")
            os.replace(temporary, target)
        for path, source in change.replaced.items():
            os.replace(source, root / path)

    @staticmethod
    def _restore(entry: dict, backup: Path, root: Path) -> None:
        for path in entry["created"]:
            (root / path).unlink(missing_ok=True)
        for path in entry["saved"]:
            shutil.copy2(backup / "files" / path, root / path)

    def undo(self) -> None:
        with self.held():
            if not self.state["history"]:
                raise fixes.EditError("No hay ningún cambio que deshacer.")
            number, entry = len(self.state["history"]), self.state["history"][-1]
            info = self.state["books"][entry["chosen"]]
            backup = self.folder / "history" / str(number)
            self._restore(entry, backup, self.files / info["root"] if info["root"] else self.files)
            self.state["history"].pop()
            self.save()
            shutil.rmtree(backup, ignore_errors=True)
            self._book = None
            self.check()

    def correct(self, with_audio: bool) -> None:
        """The automatic corrections, with the audio first because it moves the times."""
        self.correctable()
        profile = self.state["profile"]
        if with_audio:
            book, sounds = self.opened()
            change = fixes.Change(book)
            try:
                fixes.audio(book, change, sounds, profile, self.folder / "converting",
                            lambda done, total: self._step("fix", done, total))
                if not change.empty:
                    self._commit("Conversión del audio", change)
            finally:
                self._book = None
                shutil.rmtree(self.folder / "converting", ignore_errors=True)
        # A name put right or a file added can bring to light something else, so
        # it is done again until there is nothing left; it settles in one or two rounds.
        for _round in range(4):
            book, sounds = self.opened()
            change = fixes.Change(book)
            self._step("fix")
            try:
                fixes.run_safe(book, change, sounds,
                               set(fixes.SAFE) - (set() if profile == "casa" else {"stylesheet"}))
                if change.empty:
                    break
                self._commit("Correcciones automáticas", change)
            finally:
                self._book = None
        self.check()

    def mark(self, unit: int, kind: str, note: str) -> None:
        with self.held():
            book, _sounds = self.opened()
        if kind not in MARKS or not 0 <= unit < len(book.units):
            raise fixes.EditError("No se puede marcar ese fragmento.")
        self.state["marks"].append({
            "id": uuid.uuid4().hex[:8], "unit": unit, "kind": kind, "label": MARKS[kind], "note": note.strip()[:1000],
            "at": datetime.now().isoformat(timespec="seconds")} | self._sentence(book, unit))
        self._marked()

    @staticmethod
    def _sentence(book: Book, unit: int) -> dict:
        item = book.units[unit]
        clip = next((clip for clip in item.clips if clip.valid), None)
        return {"text": item.text[:300], "file": item.smil, "audio": clip.audio if clip else "",
                "begin": clip.begin if clip else None, "end": clip.end if clip else None}

    def unmark(self, key: str) -> None:
        self.state["marks"] = [mark for mark in self.state["marks"] if mark["id"] != key]
        self._marked()

    def _marked(self) -> None:
        if self.state["result"]:
            found = self.state["result"]["verdict"]
            found["marks"] = len(self.state["marks"])
            found["status"] = "errors" if found["errors"] else "review" if found["warnings"] or found["marks"] \
                else "ready"
        self.save()

    # ------------------------------------------------------------ listening

    def units(self, section: int) -> list[dict]:
        """The texts of one section with the stretch of audio that reads each."""
        book, _sounds = self.opened()
        sections = book.sections()
        if not 0 <= section < len(sections):
            return []
        smil = sections[section]["smil"]
        return [{"unit": unit.index, "kind": unit.kind, "text": unit.text,
                 "editable": unit.target is not None and not any(isinstance(child.tag, str) for child in unit.target),
                 "clips": [{"index": clip.index, "audio": clip.audio, "begin": clip.begin, "end": clip.end}
                           for clip in unit.clips if clip.valid]}
                for unit in book.units if unit.smil == smil]

    def audible(self, path: str) -> Path | None:
        """The file to listen to. In audio of variable bitrate a browser jumps to the wrong place, and the
        person would judge another moment than the one shown: of those, an exact copy."""
        book, sounds = self.opened()
        # Only what the book plays: nothing else on the disk, and no page of the book, can be asked for.
        if path not in sounds:
            return None
        source = book.root / path
        if len(sounds[path].kbps) < 2:
            return source
        folder = self.folder / "listen"
        folder.mkdir(exist_ok=True)
        key = hashlib.sha1(path.encode()).hexdigest()[:16]
        copy = folder / f"{key}-{source.stat().st_mtime_ns}.wav"
        if not copy.is_file():
            for old in folder.glob(f"{key}-*"):
                old.unlink(missing_ok=True)
            listening_copy(source, copy)
        return copy

    def strip(self, points: int = 1400) -> dict:
        """The whole book as one line of sound: its shape, its sections, and where each text falls in it."""
        book, sounds = self.opened()
        at, parts, places = 0, [], {}
        sections = {row["smil"]: row | {"begin": None, "end": 0} for row in book.sections()}
        for clip in book.clips:
            if not clip.valid:
                continue
            length = clip.end - clip.begin
            places.setdefault(clip.unit.index, at)
            row = sections.get(clip.unit.smil)
            if row is not None:
                row["begin"] = at if row["begin"] is None else row["begin"]
                row["end"] = at + length
            sound = sounds.get(clip.audio)
            level = sound.level[clip.begin // 10:clip.end // 10] if sound is not None and sound.level is not None else []
            parts.append(np.asarray(level, dtype=np.float32))
            at += length
        line = np.concatenate(parts) if parts else np.zeros(0)
        groups = np.array_split(line, min(points, len(line))) if len(line) else []
        # The usual level of each stretch, not its peak: over hours of voice every stretch has a peak.
        shape = [round(float(np.clip((np.percentile(group, 75) + 55) / 50, 0.02, 1)), 3) for group in groups]
        wanted = {int(unit) for unit in self.state["result"]["flagged"]} if self.state["result"] else set()
        wanted |= {mark["unit"] for mark in self.state["marks"]}
        return {"ms": at, "shape": shape, "places": {str(unit): places[unit] for unit in wanted if unit in places},
                "sections": [{key: row[key] for key in ("index", "title", "begin", "end", "units", "first")}
                             for row in sections.values()]}

    def structure(self) -> dict:
        book, _sounds = self.opened()
        order = {row["smil"]: row["index"] for row in book.sections()}
        return {"nav": [{"index": nav.index, "title": nav.title, "level": nav.level, "kind": nav.kind,
                         "section": order.get(nav.smil or "")} for nav in book.nav],
                "files": [{"path": path, "bytes": size} for path, size in sorted(book.files.items())],
                "extras": book.extras, "root": self.state["books"][self.state["chosen"]]["root"]}

    # -------------------------------------------------------------- output

    def export(self) -> Path:
        """The book with its corrections, with the same folders it came with."""
        target = self.folder / "corrected.zip"
        temporary = self.folder / "corrected.tmp"
        with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            for path in sorted(path for path in self.files.rglob("*") if path.is_file()):
                kind = zipfile.ZIP_STORED if path.suffix.lower() in intake.AUDIO else zipfile.ZIP_DEFLATED
                archive.write(path, path.relative_to(self.files).as_posix(), compress_type=kind)
        temporary.replace(target)
        return target

    def summary(self) -> dict:
        result = self.state["result"]
        return {"id": self.id, "name": self.state["name"], "profile": self.state["profile"],
                "created": self.state["created"], "working": self.working, "error": self.error,
                "progress": self.progress, "title": result["title"] if result else self.state["name"],
                "verdict": result["verdict"] if result else None, "changes": len(self.state["history"])}

    def view(self) -> dict:
        history = [{key: entry[key] for key in ("label", "at", "done", "before")} for entry in self.state["history"]]
        return self.summary() | {"result": self.state["result"], "marks": self.state["marks"], "history": history,
                                 "first": self.state["first"], "chosen": self.state["chosen"],
                                 "books": [book["root"] or book["entry"] for book in self.state["books"]]}


class Store:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)
        self._open: dict[str, Session] = {}
        self._guard = threading.Lock()

    def create(self, name: str, profile: str = "norma") -> Session:
        session = Session(self.folder / uuid.uuid4().hex[:12], re.sub(r"[\x00-\x1f]", "", name).strip()[:200] or "Libro",
                          profile)
        session.save()
        with self._guard:
            self._open[session.id] = session
        return session

    def get(self, key: str) -> Session | None:
        if not _ID.match(key):
            return None
        with self._guard:
            if key not in self._open:
                if not (self.folder / key / "state.json").is_file():
                    return None
                self._open[key] = Session(self.folder / key)
            return self._open[key]

    def all(self) -> list[Session]:
        found = [self.get(path.name) for path in self.folder.iterdir() if path.is_dir() and _ID.match(path.name)]
        return sorted((session for session in found if session), key=lambda session: session.state["created"],
                      reverse=True)

    def delete(self, session: Session) -> None:
        with session.held(), self._guard:
            self._open.pop(session.id, None)
            shutil.rmtree(session.folder, ignore_errors=True)


def catalogue() -> dict:
    return {"rules": {key: rule.as_dict() for key, rule in RULES.items()}, "categories": CATEGORIES, "marks": MARKS,
            "stages": STAGES, "fixes": fixes.LABELS, "fields": list(fixes.FIELDS)}
