"""A talking book as one model, whatever its format.

DAISY 3, DAISY 2.02 and EPUB 3 with audio say the same thing in different
files: pieces of text, the stretch of audio that reads each one, an order, and
an index. Every format is read into the same ``Unit`` (a piece of text),
``Clip`` (a stretch of audio) and ``Nav`` (an index entry), so the checks and
the listening page are written once. A folder with nothing but audio files is
a book with no text.

Reading never fails on a faulty book: what cannot be read is left out and the
checks say why.
"""

from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote

from .intake import AUDIO, is_junk
from .xmlio import Doc, children, clock_ms, first, load, local, named, text_of

XML_SUFFIXES = {".xml", ".opf", ".ncx", ".res", ".smil", ".html", ".htm", ".xhtml"}
MEDIA = {".mp3": "audio/mpeg", ".wav": "audio/x-wav", ".mp4": "audio/mp4", ".m4a": "audio/mp4", ".css": "text/css",
         ".smil": "application/smil", ".ncx": "application/x-dtbncx+xml", ".res": "application/x-dtbresource+xml",
         ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".svg": "image/svg+xml",
         ".gif": "image/gif", ".opf": "text/xml", ".xml": "application/x-dtbook+xml"}
HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6", "hd"}
STYLESHEET = re.compile(r"<\?xml-stylesheet\s[^>]*?href\s*=\s*[\"']([^\"']+)[\"']")
FORMATS = {"daisy3": "DAISY 3 (ANSI/NISO Z39.86-2005)", "daisy202": "DAISY 2.02", "epub3": "EPUB 3",
           "audio": "Carpeta de audio sin texto ni navegación"}


def natural(text: str) -> list:
    """Sort key that puts 2.mp3 before 10.mp3."""
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", text)]


@dataclass
class Ref:
    """One file naming another: what it says, and the file it really means."""
    doc: Doc
    element: object
    attribute: str
    raw: str
    target: str
    fragment: str
    actual: str | None
    exact: bool

    @property
    def line(self) -> int | None:
        return getattr(self.element, "sourceline", None)


@dataclass
class Clip:
    index: int
    unit: "Unit"
    element: object
    ref: Ref | None
    raw: tuple[str | None, str | None]
    begin: int | None
    end: int | None

    @property
    def audio(self) -> str | None:
        return self.ref.actual if self.ref else None

    @property
    def valid(self) -> bool:
        return self.audio is not None and self.begin is not None and self.end is not None and self.end > self.begin


@dataclass
class Unit:
    index: int
    smil: str
    id: str
    element: object
    kind: str
    text: str
    ref: Ref | None
    target: object | None  # the text element itself
    clips: list[Clip] = field(default_factory=list)


@dataclass
class Nav:
    index: int
    title: str
    level: int
    kind: str  # point, page, list
    element: object
    ref: Ref | None
    audio: object | None = None
    audio_ref: Ref | None = None

    @property
    def smil(self) -> str | None:
        return self.ref.actual if self.ref else None


@dataclass
class Item:
    id: str
    href: str
    media: str
    path: str
    actual: str | None
    element: object


class Book:
    def __init__(self, base: Path, info: dict) -> None:
        self.base = base
        self.format: str = info["format"]
        self.root = base / info["root"] if info["root"] else base
        self.entry = posixpath.relpath(info["entry"], info["root"] or ".") if info["entry"] else ""
        self.files = {path.relative_to(self.root).as_posix(): path.stat().st_size
                      for path in self.root.rglob("*") if path.is_file() and not is_junk(path.name)}
        self._lower = {name.lower(): name for name in self.files}
        self.extras = [] if self.root == base else sorted(
            path.relative_to(base).as_posix() for path in base.rglob("*")
            if path.is_file() and self.root not in path.parents and not is_junk(path.name))
        self.docs: dict[str, Doc] = {}
        self.refs: list[Ref] = []
        self.manifest: list[Item] = []
        self.spine: list[str] = []  # SMIL files in reading order
        self.units: list[Unit] = []
        self.clips: list[Clip] = []
        self.nav: list[Nav] = []
        self.texts: list[str] = []
        self.ncx = self.resource = ""
        getattr(self, f"_read_{self.format}")()

    # ---------------------------------------------------------- files

    def doc(self, path: str) -> Doc:
        if path not in self.docs:
            self.docs[path] = load(path, self.root / path)
        return self.docs[path]

    def find(self, target: str) -> tuple[str | None, bool]:
        """The file a path means, and whether it is written exactly as the file is called.

        Windows opens «Audio\\001.MP3» as «audio/001.mp3»; a DAISY player does not.
        """
        for name in (target, unquote(target)):
            if name in self.files:
                return name, True
        loose = posixpath.normpath(unquote(target).replace("\\", "/")).lower()
        return self._lower.get(loose), False

    def ref(self, doc: Doc, element, attribute: str) -> Ref | None:
        raw = element.get(attribute)
        if raw is None or re.match(r"^[a-z][a-z0-9+.-]+:", raw, re.IGNORECASE):
            return None
        path, _, fragment = raw.strip().partition("#")
        folder = posixpath.dirname(doc.path)
        target = posixpath.normpath(posixpath.join(folder, path)) if path else doc.path
        actual, exact = self.find(target)
        found = Ref(doc, element, attribute, raw, target, fragment, actual, exact)
        self.refs.append(found)
        return found

    @property
    def smils(self) -> set[str]:
        return {name for name in self.files if name.lower().endswith(".smil")}

    @property
    def audio_files(self) -> list[str]:
        """Every audio file a clip or an index label plays, in reading order."""
        order = [clip.audio for clip in self.clips if clip.audio]
        order += [nav.audio_ref.actual for nav in self.nav if nav.audio_ref and nav.audio_ref.actual]
        order += [ref.actual for ref in self.refs if ref.actual and local(ref.element) == "audio"]
        return list(dict.fromkeys(order))

    def target_of(self, ref: Ref | None):
        if ref is None or ref.actual is None:
            return None
        doc = self.doc(ref.actual)
        return doc.ids.get(ref.fragment) if ref.fragment else doc.root

    # ------------------------------------------------------- synchronisation

    def _read_smil(self, path: str) -> None:
        doc = self.doc(path)
        if doc.root is None:
            return
        for element in doc.root.iter():
            name = local(element)
            if name == "par":
                if any(local(inner) == "par" for inner in element.iterdescendants()):
                    continue
                text = next(named(element, "text"), None)
                self._unit(doc, element, text, list(named(element, "audio")))
            elif name == "audio" and not any(local(up) == "par" for up in element.iterancestors()):
                self._unit(doc, element, None, [element])

    def _unit(self, doc: Doc, element, text, audios: list) -> None:
        ref = self.ref(doc, text, "src") if text is not None else None
        target = self.target_of(ref)
        kind = local(target) if target is not None else ""
        if "page" in (element.get("class") or "") or "page" in (element.get("customTest") or "") \
                or "page" in (target.get("class") or "" if target is not None else ""):
            kind = "pagenum"
        elif target is not None and kind not in HEADINGS:
            # A sentence inside a title is a title.
            kind = next((local(up) for up in target.iterancestors() if local(up) in HEADINGS), kind)
        unit = Unit(len(self.units), doc.path, element.get("id") or "", element, kind,
                    text_of(target) if target is not None and ref and ref.fragment else "", ref, target)
        for audio in audios:
            raw = (audio.get("clipBegin") or audio.get("clip-begin"), audio.get("clipEnd") or audio.get("clip-end"))
            clip = Clip(len(self.clips), unit, audio, self.ref(doc, audio, "src"), raw,
                        clock_ms(raw[0]) if raw[0] is not None else 0, clock_ms(raw[1]))
            self.clips.append(clip)
            unit.clips.append(clip)
        self.units.append(unit)

    def complete(self, sounds: dict) -> None:
        """A clip with no end plays to the end of its file."""
        for clip in self.clips:
            if clip.raw[1] is None and clip.audio in sounds:
                clip.end = sounds[clip.audio].ms

    def _add_nav(self, doc: Doc, element, target, title: str, level: int, kind: str, audio=None,
                 attribute: str = "src") -> None:
        self.nav.append(Nav(len(self.nav), title, level, kind, element,
                            self.ref(doc, target, attribute) if target is not None else None, audio,
                            self.ref(doc, audio, "src") if audio is not None else None))

    # -------------------------------------------------------------- formats

    def _read_manifest(self) -> Doc:
        doc = self.doc(self.entry)
        if doc.root is None:
            return doc
        for element in named(doc.root, "item"):
            ref = self.ref(doc, element, "href")
            if ref:
                self.manifest.append(Item(element.get("id") or "", element.get("href") or "",
                                          element.get("media-type") or "", ref.target, ref.actual, element))
        return doc

    def _read_daisy3(self) -> None:
        opf = self._read_manifest()
        by_id = {item.id: item for item in self.manifest}
        if opf.root is not None:
            self.spine = [by_id[key].actual for key in (ref.get("idref") for ref in named(opf.root, "itemref"))
                          if key in by_id and by_id[key].actual]
        kinds = {item.media: item.actual for item in reversed(self.manifest) if item.actual}
        # A damaged manifest is reported, and the book is still read through what is there.
        self.ncx = kinds.get("application/x-dtbncx+xml") or next((n for n in self.files if n.endswith(".ncx")), "")
        self.resource = kinds.get("application/x-dtbresource+xml") or next(
            (n for n in self.files if n.endswith(".res")), "")
        if not self.spine:
            self.spine = sorted(self.smils, key=natural)
        for path in self.spine:
            if path.lower().endswith(".smil"):
                self._read_smil(path)
        self.texts = [item.actual for item in self.manifest
                      if item.media == "application/x-dtbook+xml" and item.actual]
        self.texts = self.texts or list(dict.fromkeys(unit.ref.actual for unit in self.units
                                                      if unit.ref and unit.ref.actual))
        for path in self.texts:
            doc = self.doc(path)
            if doc.root is None:
                continue
            for element in doc.root.iter():
                name = local(element)
                if not name:
                    continue
                if element.get("smilref") is not None:
                    self.ref(doc, element, "smilref")
                if name == "img":
                    self.ref(doc, element, "src")
                if name == "a" and element.get("external") != "true" and not (element.get("href") or "#").startswith("#"):
                    self.ref(doc, element, "href")
        if self.resource:
            doc = self.doc(self.resource)
            for element in named(doc.root, "audio", "img") if doc.root is not None else []:
                self.ref(doc, element, "src")
        if self.ncx:
            self._read_ncx(self.doc(self.ncx))

    def _read_ncx(self, doc: Doc) -> None:
        if doc.root is None:
            return

        def label(element) -> tuple[str, object | None]:
            found = next(iter(children(element, "navLabel")), None)
            if found is None:
                return "", None
            return (text_of(first(found, "text")) if first(found, "text") is not None else ""), first(found, "audio")

        def points(parent, level: int) -> None:
            for point in children(parent, "navPoint"):
                title, audio = label(point)
                self._add_nav(doc, point, next(iter(children(point, "content")), None), title, level, "point", audio)
                points(point, level + 1)

        for name in ("docTitle", "docAuthor"):
            for element in children(doc.root, name):
                for audio in named(element, "audio"):
                    self.ref(doc, audio, "src")
        for nav_map in children(doc.root, "navMap"):
            points(nav_map, 1)
        for name, kind in (("pageTarget", "page"), ("navTarget", "list")):
            for element in named(doc.root, name):
                title, audio = label(element)
                self._add_nav(doc, element, next(iter(children(element, "content")), None), title, 1, kind, audio)

    def _read_daisy202(self) -> None:
        ncc = self.doc(self.entry)
        body = first(ncc.root, "body") if ncc.root is not None else None
        for element in body.iter() if body is not None else []:
            name = local(element)
            if name not in HEADINGS | {"span", "div"}:
                continue
            link = next((child for child in element if local(child) == "a"), None)
            if link is None:
                continue
            kind = "point" if name in HEADINGS else "page" if "page" in (element.get("class") or "") else "list"
            self._add_nav(ncc, element, link, text_of(element), int(name[1]) if name[1:].isdigit() else 1, kind,
                          attribute="href")
        self.spine = list(dict.fromkeys(nav.smil for nav in self.nav if nav.smil and nav.smil.lower().endswith(".smil")))
        for path in self.spine:
            self._read_smil(path)
        self.texts = list(dict.fromkeys(unit.ref.actual for unit in self.units if unit.ref and unit.ref.actual))

    def _read_epub3(self) -> None:
        opf = self._read_manifest()
        by_id = {item.id: item for item in self.manifest}
        for ref in named(opf.root, "itemref") if opf.root is not None else []:
            item = by_id.get(ref.get("idref") or "")
            if item is None or item.actual is None:
                continue
            self.texts.append(item.actual)
            overlay = by_id.get(item.element.get("media-overlay") or "")
            if overlay is not None and overlay.actual:
                self.spine.append(overlay.actual)
                self._read_smil(overlay.actual)
        toc = next((item for item in self.manifest if "nav" in (item.element.get("properties") or "").split()), None)
        if toc is None or toc.actual is None:
            return
        doc = self.doc(toc.actual)
        for nav in named(doc.root, "nav") if doc.root is not None else []:
            role = next((value for key, value in nav.attrib.items() if key.endswith("type")), "")
            if role not in {"toc", "page-list"}:
                continue
            for link in named(nav, "a"):
                level = sum(1 for up in link.iterancestors() if local(up) == "ol")
                self._add_nav(doc, link, link, text_of(link), max(1, level), "point" if role == "toc" else "page",
                              attribute="href")

    def _read_audio(self) -> None:
        for number, name in enumerate(sorted((n for n in self.files if Path(n).suffix.lower() in AUDIO), key=natural)):
            unit = Unit(number, name, "", None, "audio", "", None, None)
            ref = Ref(Doc(name, self.root / name), None, "", name, name, "", name, True)
            unit.clips = [Clip(number, unit, None, ref, (None, None), 0, None)]
            self.units.append(unit)
            self.clips += unit.clips
            self.spine.append(name)

    # ------------------------------------------------------------- overview

    @property
    def title(self) -> str:
        doc = self.doc(self.entry) if self.entry else None
        if doc is not None and doc.root is not None:
            found = next(named(doc.root, "Title", "title"), None)
            if found is not None and text_of(found):
                return text_of(found)
        return ""

    def sections(self) -> list[dict]:
        """The book by synchronisation file, each with the title a reader would know it by."""
        titles: dict[str, str] = {}
        # In EPUB the index points at the text, not at its SMIL.
        overlays = {unit.ref.actual: unit.smil for unit in self.units if unit.ref and unit.ref.actual} \
            if self.format == "epub3" else {}
        for nav in self.nav:
            if nav.kind == "point" and nav.smil:
                titles.setdefault(overlays.get(nav.smil, nav.smil), nav.title)
        rows: dict[str, dict] = {path: {"smil": path, "title": titles.get(path, ""), "units": 0, "first": None}
                                 for path in self.spine}
        for unit in self.units:
            row = rows.setdefault(unit.smil, {"smil": unit.smil, "title": titles.get(unit.smil, ""), "units": 0,
                                              "first": None})
            row["units"] += 1
            row["first"] = unit.index if row["first"] is None else row["first"]
            if not row["title"] and unit.kind in HEADINGS:
                row["title"] = unit.text
        previous = ""
        for number, row in enumerate(rows.values()):
            row["index"] = number
            if not row["title"]:
                row["title"] = f"{previous} (continuación)" if previous and self.format != "audio" \
                    else Path(row["smil"]).name
            else:
                previous = row["title"]
        return list(rows.values())
