"""Find the mistakes of a book. Nothing here changes a file.

``Checks.run`` takes the book and what was heard in its audio and returns one
``Issue`` per mistake, each with where it is and, when it can be heard, the
stretch of audio to play.
"""

from __future__ import annotations

import posixpath
import re
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path

from lxml import etree

from .book import HEADINGS, STYLESHEET, XML_SUFFIXES, Book, Clip
from .catalogue import RULES, WARNING
from .sound import Sound
from .xmlio import children, clock, clock_ms, first, local, named, text_of

SCHEMAS = Path(__file__).parent / "schemas"
DTDS = {"dtbook": "dtbook-2005-3.dtd", "ncx": "ncx-2005-1.dtd", "resources": "resource-2005-1.dtd",
        "smil": "dtbsmil-2005-2.dtd", "package": "oebpkg12.dtd"}
DAISY_RATES = {44100, 22050, 11025}
HOUSE_RATE, HOUSE_CHANNELS, HOUSE_KBPS = 22050, 1, 96
# The house style asks for a second of silence at each edge, and converting the audio adds
# it. Its own reference book (0369940) starts with 1.3 s and ends with 0.25 s in
# half of its files, so a shorter ending is only reported when there is almost none.
HOUSE_EDGE_MS = 1000
MIN_LEAD_MS, MIN_TAIL_MS = 900, 150
# Differences up to a frame of audio are rounding, not gaps.
SLACK_MS = 30
# The silent padding an encoder leaves at the end of a file is not a gap either.
TAIL_SLACK_MS = 250
# Against the usual pace of the book. In one professionally read book of 5 121 sentences the pace goes from
# 0.65 to 1.29 times the usual one, so what is outside these limits stands out.
TOO_FAST, TOO_SLOW = 1.5, 0.55
GAP_VOICE_MS = 150
LONG_SILENCE_MS = 5000
AUTO_OVERLAP_MS = 500
LEVEL_DB = 4
BLOCKS = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "hd", "li", "td", "th", "dt", "dd", "line", "caption", "lic",
          "address", "blockquote", "div", "byline", "dateline", "epigraph", "bridgehead"}
UNREAD_OK = {"pagenum", "linenum", "doctitle", "docauthor", "head", "style", "script", "title", "noteref", "annoref"}
MOJIBAKE = re.compile("�|Ã[\u0080-¿ƒ‘-›]|Â[ -¿]|â€|ï»¿")
BOOK_STRUCT = {"pagenum": "PAGE_NUMBER", "note": "NOTE", "noteref": "NOTE_REFERENCE", "annotation": "ANNOTATION",
               "linenum": "LINE_NUMBER", "sidebar": "OPTIONAL_SIDEBAR", "prodnote": "OPTIONAL_PRODUCER_NOTE"}
SKIPPABLE = ("pagenum", "note", "noteref", "annotation", "linenum")
NCX_NAMESPACE = "http://www.daisy.org/z3986/2005/ncx/"
_ISO_DATE = re.compile(r"^\d{4}(-\d{2}(-\d{2}(T[\d:.]+(Z|[+-]\d{2}:\d{2})?)?)?)?$")
_LANGUAGE = re.compile(r"^[A-Za-z]{2,3}(-[A-Za-z0-9]{1,8})*$")


@dataclass
class Issue:
    rule: str
    detail: str
    file: str = ""
    line: int | None = None
    unit: int | None = None  # the piece of text it concerns
    audio: str = ""
    begin: int | None = None  # what to listen to
    end: int | None = None
    data: dict = field(default_factory=dict)  # what a correction needs to know

    def as_dict(self) -> dict:
        return asdict(self)


class Checks:
    def __init__(self, book: Book, sounds: dict[str, Sound], profile: str = "norma",
                 intake: list[dict] | None = None) -> None:
        self.book, self.sounds, self.profile = book, sounds, profile
        self.intake = intake or []
        self.issues: list[Issue] = []
        self.facts: dict = {}

    def add(self, rule: str, detail: str, file: str = "", **where) -> None:
        assert rule in RULES, rule
        self.issues.append(Issue(rule, detail, file, **where))

    def at(self, rule: str, detail: str, clip: Clip, begin: int | None = None, end: int | None = None, **data) -> None:
        """An issue that can be heard."""
        self.add(rule, detail, clip.unit.smil, line=getattr(clip.element, "sourceline", None), unit=clip.unit.index,
                 audio=clip.audio or "", begin=clip.begin if begin is None else begin,
                 end=clip.end if end is None else end, data=data)

    def run(self) -> list[Issue]:
        book = self.book
        for problem in self.intake:
            self.add("file_damaged_zip", f"«{problem['file']}» {problem['detail']}", problem["file"])
        if book.format == "audio":
            found = sorted(name for name in book.files if Path(name).suffix.lower() in {".smil", ".ncx"})
            self.add("file_no_package", f"{len(book.clips)} archivos de audio sueltos"
                     + (f"; quedan restos de un paquete, como {found[0]}" if found else ""))
        else:
            self.check_files()
            self.check_references()
            if book.format == "daisy3":
                self.check_manifest()
                self.check_data()
                self.check_skippable()
            self.check_navigation()
            self.check_text()
            self.check_unread()
        self.check_clip_times()
        self.check_coverage()
        if book.format == "daisy3":
            self.check_totals()
        self.check_sound()
        self.check_speech()
        if self.profile == "casa":
            self.check_house()
        return self.issues

    # ------------------------------------------------------------- files

    def check_files(self) -> None:
        book = self.book
        dtds: dict[str, etree.DTD] = {}
        for name, size in sorted(book.files.items()):
            if size == 0:
                self.add("file_empty", "no contiene nada", name)
                continue
            if re.search(r"[^\w.\-/]|[^\x00-\x7f]", name):
                self.add("file_name", f"«{posixpath.basename(name)}»", name)
            if Path(name).suffix.lower() not in XML_SUFFIXES:
                continue
            doc = book.doc(name)
            if doc.root is None:
                self.add("file_xml", doc.error, name, line=doc.line)
                continue
            kind = DTDS.get(local(doc.root)) if book.format == "daisy3" else None
            if kind:
                if kind not in dtds:
                    dtds[kind] = etree.DTD(str(SCHEMAS / kind))
                if not dtds[kind].validate(doc.root):
                    for entry in list(dtds[kind].error_log.filter_from_errors())[:20]:
                        self.add("file_dtd", entry.message[:300], name, line=entry.line)

    def check_references(self) -> None:
        """Every name of a file written in the book, against the files there are."""
        book = self.book
        units = {id(clip.element): clip.unit.index for clip in book.clips}
        for ref in book.refs:
            owner = local(ref.element)
            where = {"line": ref.line}
            if ref.actual is None:
                if owner == "item":
                    self.add("file_missing", f"«{ref.raw}» está en la lista del paquete y no existe", ref.doc.path,
                             data={"href": ref.raw}, **where)
                elif owner == "audio":
                    self.add("sync_no_audio", f"«{ref.raw}» no existe", ref.doc.path, unit=units.get(id(ref.element)),
                             **where)
                elif owner == "text":
                    self.add("sync_no_text", f"«{ref.raw}» no existe", ref.doc.path, **where)
                elif ref.attribute == "smilref":
                    self.add("sync_link", f"«{ref.raw}» no existe", ref.doc.path, **where)
                elif owner == "img":
                    self.add("file_missing", f"la imagen «{ref.raw}» no existe", ref.doc.path, **where)
                # A dead index entry is reported by check_navigation.
                continue
            if not ref.exact:
                self.add("file_case", f"dice «{ref.raw.partition('#')[0]}» y el archivo se llama "
                                      f"«{posixpath.basename(ref.actual)}»", ref.doc.path, **where)
            if ref.fragment and ref.fragment not in book.doc(ref.actual).ids:
                if owner == "text":
                    self.add("sync_no_text", f"«{ref.raw}»: ese texto no está en el libro", ref.doc.path, **where)
                elif ref.attribute == "smilref":
                    self.add("sync_link", f"«{ref.raw}» no existe", ref.doc.path, **where)

    # ---------------------------------------------------------- manifest

    def check_manifest(self) -> None:
        book, opf = self.book, self.book.entry
        root = book.doc(opf).root
        if root is None:
            return
        listed = {item.actual for item in book.manifest if item.actual}
        used = members(book)
        for name in sorted(used - listed):
            self.add("file_unlisted", f"«{name}»", opf, data={"path": name})
        for name in sorted(listed - used):
            self.add("file_unused", f"«{name}»", opf, data={"path": name})
        for name in sorted(set(book.files) - listed - used):
            self.add("file_stray", f"«{name}»", name)
        for key, count in Counter(item.id for item in book.manifest).items():
            if count > 1:
                self.add("file_manifest", f"el identificador «{key}» se repite {count} veces", opf)
        for path, count in Counter(item.path for item in book.manifest).items():
            if count > 1:
                self.add("file_manifest", f"«{path}» está {count} veces en la lista", opf)
        for media, key, label in (("application/x-dtbncx+xml", "ncx", "índice (NCX)"),
                                  ("application/x-dtbresource+xml", "resource", "archivo de recursos")):
            found = [item for item in book.manifest if item.media == media]
            if len(found) > 1:
                self.add("file_manifest", f"hay {len(found)} archivos de {label}; solo puede haber uno", opf)
            elif found and found[0].id != key:
                self.add("file_manifest", f"el {label} tiene el identificador «{found[0].id}» y debe ser «{key}»", opf)
        if not any(item.media == "application/x-dtbook+xml" for item in book.manifest):
            self.add("file_manifest", "no figura ningún texto (DTBook)", opf)
        ids = {item.id: item for item in book.manifest}
        order = [ref.get("idref") or "" for ref in named(root, "itemref")]
        if not order:
            self.add("file_manifest", "falta el orden de lectura (spine)", opf)
        for key in order:
            if key not in ids:
                self.add("file_manifest", f"el orden de lectura nombra «{key}», que no está en la lista", opf)
            elif ids[key].media != "application/smil":
                self.add("file_manifest", f"el orden de lectura incluye «{ids[key].href}», que no es un SMIL", opf)
        for item in book.manifest:
            if item.media == "application/smil" and item.id not in order:
                self.add("file_manifest", f"«{item.href}» no está en el orden de lectura: nunca sonará", opf)

    # -------------------------------------------------------------- data

    def check_data(self) -> None:
        book, opf = self.book, self.book.entry
        root = book.doc(opf).root
        if root is None:
            return
        dc, meta = metadata(root)
        for name in ("Title", "Identifier", "Publisher", "Date", "Language", "Format"):
            if not any(dc.get(name, [])):
                self.add("data_missing", f"dc:{name}", opf, data={"name": f"dc:{name}"})
        shapes = (("Date", _ISO_DATE, "AAAA, AAAA-MM o AAAA-MM-DD"), ("Language", _LANGUAGE, "un código como es-ES"),
                  ("Format", re.compile(r"^ANSI/NISO Z39\.86-2005$"), "«ANSI/NISO Z39.86-2005»"))
        for name, pattern, shape in shapes:
            for value in dc.get(name, []):
                if value and not pattern.match(value):
                    self.add("data_invalid", f"dc:{name} «{value}»: debe ser {shape}", opf, data={"name": f"dc:{name}"})
        for name, allowed in (("dtb:multimediaType", {"audioOnly", "audioNCX", "audioPartText", "audioFullText",
                                                      "textPartAudio", "textNCX"}),
                              ("dtb:multimediaContent", {"audio", "text", "image"})):
            values = meta.get(name, [])
            if not any(values):
                self.add("data_missing", name, opf, data={"name": name})
            elif not {part.strip() for part in values[0].split(",")} <= allowed:
                self.add("data_invalid", f"{name} «{values[0]}»", opf, data={"name": name})
        day = r"^\d{4}(-\d{2}(-\d{2})?)?$"
        for name, pattern, shape in (("dtb:sourceDate", r"^\d{4}-\d{2}-\d{2}$", "AAAA-MM-DD"),
                                     ("dtb:producedDate", day, "AAAA-MM-DD"), ("dtb:revisionDate", day, "AAAA-MM-DD"),
                                     ("dtb:revision", r"^\d+$", "un número")):
            for value in meta.get(name, []):
                if not re.match(pattern, value):
                    self.add("data_invalid", f"{name} «{value}»: debe ser {shape}", opf, data={"name": name})
        uid = identifier(root)
        if not uid and any(dc.get("Identifier", [])):
            self.add("data_invalid", "ningún dc:Identifier está marcado como identificador del libro "
                                     "(unique-identifier)", opf, data={"name": "dc:Identifier"})
        for path in dict.fromkeys([book.ncx, *book.texts, *book.spine]) if uid else []:
            doc = book.doc(path) if path else None
            if doc is None or doc.root is None:
                continue
            found = [element.get("content") or "" for element in named(doc.root, "meta")
                     if element.get("name") == "dtb:uid"]
            if not found or found[0] != uid:
                self.add("data_uid", f"dice «{found[0]}» y el paquete «{uid}»" if found else "no lleva identificador",
                         path)
        titles = []
        ncx = book.doc(book.ncx).root if book.ncx else None
        if ncx is not None:
            titles += [("índice", text_of(element)) for element in children(ncx, "docTitle")]
        for path in book.texts:
            text = book.doc(path).root
            if text is None:
                continue
            heads = [element.get("content") or "" for element in named(text, "meta")
                     if element.get("name") == "dc:Title"]
            if not heads:
                self.add("data_missing", "dc:Title en la cabecera del texto", path, data={"name": "dtbook:title"})
            titles += [("texto", value) for value in heads]
        official = next(iter(dc.get("Title", [])), "")
        for where, value in titles:
            if official and value and plain(value) != plain(official):
                self.add("data_title", f"el {where} dice «{value}» y el paquete «{official}»", opf)

    # -------------------------------------------------------- navigation

    def check_navigation(self) -> None:
        book = self.book
        points = [nav for nav in book.nav if nav.kind == "point"]
        pages = [nav for nav in book.nav if nav.kind == "page"]
        owner = book.ncx or book.entry
        if not points:
            self.add("nav_none", "no hay ninguna entrada de capítulo", owner)
        for nav in book.nav:
            line = nav.element.sourceline
            if not nav.title:
                self.add("nav_empty", f"entrada {nav.index + 1}", owner, line=line, data={"nav": nav.index})
            if nav.ref is None or nav.ref.actual is None or (
                    nav.ref.fragment and nav.ref.fragment not in book.doc(nav.ref.actual).ids):
                self.add("nav_target", f"«{nav.title or 'sin nombre'}» apunta a "
                                       f"«{nav.ref.raw if nav.ref else 'nada'}»", owner, line=line)
        if book.format == "daisy3" and book.ncx and book.doc(book.ncx).root is not None:
            self._ncx_numbers(points, pages)
        self._pages(pages, owner)
        if book.format == "daisy3":
            self._headings(points, owner)

    def _pages(self, pages, owner: str) -> None:
        numbers = []
        seen: Counter = Counter()
        for page in pages:
            label, kind = page.element.get("value") or page.title, page.element.get("type") or ""
            seen[(label, kind)] += 1
            if label.isdigit() and kind in {"", "normal"}:
                numbers.append(int(label))
        for (label, _kind), count in seen.items():
            if count > 1:
                self.add("nav_page_repeated", f"la página {label} aparece {count} veces", owner)
        missing = sorted(set(range(min(numbers), max(numbers) + 1)) - set(numbers)) if numbers else []
        for start, end in runs(missing):
            self.add("nav_page_missing", f"falta la página {start}" if start == end
                     else f"faltan las páginas {start} a {end}", owner)

    def _headings(self, points, owner: str) -> None:
        """The titles written in the book against the names the index gives them."""
        book = self.book
        reached = {(nav.ref.actual, nav.ref.fragment): nav for nav in points if nav.ref}
        for path in book.texts:
            root = book.doc(path).root
            for heading in named(root, *HEADINGS - {"hd"}) if root is not None else []:
                title = text_of(heading)
                if not title:
                    continue  # reported by check_text
                nav = None
                for element in heading.iter():
                    reference = element.get("smilref") if isinstance(element.tag, str) else None
                    if not reference:
                        continue
                    target, _, fragment = reference.partition("#")
                    smil = book.find(posixpath.normpath(posixpath.join(posixpath.dirname(path), target)))[0]
                    nav = self._entry_at(reached, smil, fragment)
                    if nav:
                        break
                if nav is None:
                    self.add("nav_heading", f"«{title[:90]}»", path, line=heading.sourceline)
                elif plain(nav.title) and plain(nav.title) != plain(title):
                    self.add("nav_label", f"el índice dice «{nav.title[:90]}» y el título «{title[:90]}»", owner,
                             line=nav.element.sourceline, data={"nav": nav.index})

    def _entry_at(self, reached: dict, smil: str | None, fragment: str):
        """The index entry for a point of a SMIL file, or for the sequence or sentence that is the same place."""
        if smil is None:
            return None
        if (smil, fragment) in reached:
            return reached[(smil, fragment)]
        start = self.book.doc(smil).ids.get(fragment)
        if start is None:
            return None
        for inner in start.iterdescendants():
            if isinstance(inner.tag, str) and (smil, inner.get("id") or "") in reached:
                return reached[(smil, inner.get("id"))]
        element = start
        while (parent := element.getparent()) is not None and local(parent) in {"par", "seq"}:
            # Further up than the first thing of a sequence is another place.
            before = element.getprevious()
            while before is not None and (not isinstance(before.tag, str) or before.get("customTest")):
                before = before.getprevious()
            if before is not None:
                break
            if (smil, parent.get("id") or "") in reached:
                return reached[(smil, parent.get("id"))]
            element = parent
        return None

    def _ncx_numbers(self, points, pages) -> None:
        book = self.book
        declared = {element.get("name"): (element.get("content") or "").strip()
                    for element in named(book.doc(book.ncx).root, "meta")}
        for name, actual, label in ncx_counts(points, pages):
            value = declared.get(name, "")
            if not value.isdigit():
                self.add("nav_counts", f"{name} «{value}»" if value else f"falta {name} (son {actual})", book.ncx)
            elif int(value) != actual:
                self.add("nav_counts", f"declara {int(value)} {label} y son {actual}", book.ncx)
        if not declared.get("dtb:generator"):
            self.add("nav_counts", "no dice qué programa lo creó (dtb:generator)", book.ncx)
        for detail, line in order_faults(book):
            self.add("nav_order", detail, book.ncx, line=line)

    def check_skippable(self) -> None:
        book = self.book
        ncx = book.doc(book.ncx).root if book.ncx else None
        if ncx is None:
            return
        tests = {element.get("id") or "": element for element in named(ncx, "smilCustomTest")}
        for key, element in tests.items():
            expected = BOOK_STRUCT.get(key)
            if expected and element.get("bookStruct") != expected:
                self.add("nav_skippable", f"«{key}» debe declararse como {expected}", book.ncx, line=element.sourceline)
        declared: set[str] = set()
        for path in book.spine:
            root = book.doc(path).root
            if root is None:
                continue
            own = {element.get("id") or "" for element in named(root, "customTest")}
            declared |= own
            for element in root.iter():
                test = element.get("customTest") if isinstance(element.tag, str) else None
                if test and test not in own:
                    self.add("nav_skippable", f"usa «{test}» sin declararlo", path, line=element.sourceline)
        for key in sorted(declared - set(tests)):
            self.add("nav_skippable", f"«{key}» está en los SMIL y no en el índice", book.ncx)
        for key in sorted(set(tests) - declared):
            self.add("nav_skippable", f"«{key}» está en el índice y no en los SMIL", book.ncx)
        resources = book.doc(book.resource).root if book.resource else None
        for key, _struct in missing_resources(ncx, resources):
            self.add("nav_skippable", f"el archivo de recursos no nombra «{key}»" if resources is not None
                     else f"no hay archivo de recursos y el índice usa «{key}»", book.resource or book.entry)
        for path in book.texts:
            root = book.doc(path).root
            for element in named(root, *SKIPPABLE) if root is not None else []:
                target, _, fragment = (element.get("smilref") or "").partition("#")
                if not fragment:
                    continue
                smil = book.find(posixpath.normpath(posixpath.join(posixpath.dirname(path), target)))[0]
                node = book.doc(smil).ids.get(fragment) if smil else None
                if node is not None and not node.get("customTest"):
                    self.add("nav_skippable", f"«{text_of(element)[:40]}» ({local(element)}) no se puede saltar", path,
                             line=element.sourceline)

    # -------------------------------------------------------------- text

    def check_text(self) -> None:
        book = self.book
        units = {id(unit.target): unit.index for unit in book.units if unit.target is not None}
        for path in book.texts:
            doc = book.doc(path)
            if doc.root is None:
                continue
            previous = 0
            for element in doc.root.iter():
                name = local(element)
                if not name:
                    continue
                for part, owner in ((element.text, element), (element.tail, element.getparent())):
                    found = MOJIBAKE.search(part) if part else None
                    if found:
                        while owner is not None and id(owner) not in units:
                            owner = owner.getparent()
                        around = re.sub(r"\s+", " ", part[max(0, found.start() - 30):found.end() + 30]).strip()
                        self.add("text_encoding", f"«…{around}…»", path, line=element.sourceline,
                                 unit=units.get(id(owner)) if owner is not None else None)
                if name in HEADINGS - {"hd"}:
                    level = int(name[1])
                    if not text_of(element) and first(element, "img") is None:
                        self.add("text_empty_heading", f"nivel {level}", path, line=element.sourceline)
                    if previous and level > previous + 1:
                        self.add("text_levels", f"de nivel {previous} a {level} en «{text_of(element)[:70]}»", path,
                                 line=element.sourceline)
                    previous = level
                if name in {"noteref", "annoref"} and (element.get("idref") or "").lstrip("#") not in doc.ids:
                    self.add("text_note", f"«{text_of(element)[:40]}» apunta a «{element.get('idref') or 'nada'}»",
                             path, line=element.sourceline)

    def check_unread(self) -> None:
        """Written text that no clip reads, for books that promise their full text is narrated."""
        book = self.book
        if book.format == "daisy3":
            root = book.doc(book.entry).root
            kind = next(iter(metadata(root)[1].get("dtb:multimediaType", [])), "") if root is not None else ""
            if kind and kind != "audioFullText":
                return
        if not book.clips:
            self.add("sync_none", f"{len(book.texts)} archivos de texto y ningún fragmento de audio", book.entry)
            return
        read = {id(unit.target) for unit in book.units if unit.target is not None and unit.clips}
        place: dict[int, tuple] = {}
        for number, path in enumerate(book.texts):
            root = book.doc(path).root
            if root is None:
                continue
            body = first(root, "book")
            body = body if body is not None else first(root, "body")
            if body is not None:
                for element, words in loose_text(body, read):
                    self.add("sync_unread", f"«{words[:140]}{'…' if len(words) > 140 else ''}»", path,
                             line=element.sourceline)
            # The order the voice follows against the order on the page.
            for at, element in enumerate(root.iter()):
                place[id(element)] = (number, at)
        last = None
        for unit in book.units:
            here = place.get(id(unit.target)) if unit.target is not None and unit.clips else None
            # Notes are read where the reader meets their reference: that is not a disorder.
            if here is None or any(local(up) in {"note", "annotation", "sidebar", "prodnote"}
                                   for up in unit.target.iterancestors()):
                continue
            if last is not None and here < last[0]:
                self.at("sync_order", f"«{unit.text[:70]}» se lee después de «{last[1][:70]}», que va más adelante",
                        unit.clips[0])
            last = (here, unit.text)

    # ------------------------------------------------------------- times

    def check_clip_times(self) -> None:
        late: dict[str, list[Clip]] = defaultdict(list)
        for clip in self.book.clips:
            if clip.audio is None:
                continue
            sound = self.sounds.get(clip.audio)
            if clip.begin is None or (clip.raw[1] is not None and clip.end is None):
                self.at("time_invalid", f"principio «{clip.raw[0]}», final «{clip.raw[1]}»", clip, 0, 0)
            elif sound is None or clip.end is None or (sound.errors and not sound.ms):
                continue
            elif clip.end <= clip.begin:
                self.at("time_invalid", f"acaba en {clock(clip.end)}, antes de empezar ({clock(clip.begin)})", clip)
            elif clip.end > sound.ms + SLACK_MS:
                self.at("time_past_end", f"acaba en {clock(clip.end)} y «{clip.audio}» dura {clock(sound.ms)}", clip)
            elif clip.raw[1] is not None and sound.eof_ms is not None and clip.end > sound.eof_ms:
                if misleading(sound):
                    late[clip.audio].append(clip)
                else:
                    self.at("time_past_end", f"acaba en {clock(clip.end)} y «{clip.audio}» en {clock(sound.eof_ms)}",
                            clip)
        # A file that misleads is one mistake, not one for each of its clips.
        for name, clips in late.items():
            sound = self.sounds[name]
            self.at("time_estimate", f"«{name}» dura {clock(sound.ms)} y parece durar {clock(sound.eof_ms)}: "
                                     f"fragmentos que quedan fuera: {len(clips)}", clips[0])

    def check_coverage(self) -> None:
        """What each audio file holds against what the clips play of it."""
        by_audio: dict[str, list[Clip]] = defaultdict(list)
        for clip in self.book.clips:
            if clip.valid:
                by_audio[clip.audio].append(clip)
        for name, clips in by_audio.items():
            sound = self.sounds.get(name)
            if sound is None:
                continue
            previous: Clip | None = None
            reached = 0
            for clip in sorted(clips, key=lambda clip: (clip.begin, clip.end)):
                if clip.begin - reached > 1:
                    self._gap(sound, reached, clip.begin, previous, clip)
                elif previous is not None and min(reached, clip.end) - clip.begin > 20:
                    overlap = min(reached, clip.end) - clip.begin
                    self.at("time_overlap", f"se repiten {overlap / 1000:.2f} s de «{name}»", clip,
                            clip.begin, clip.begin + overlap, previous=previous.index, next=clip.index)
                if clip.end >= reached:
                    reached, previous = clip.end, clip
            if sound.ms - reached > SLACK_MS:
                self._gap(sound, reached, sound.ms, previous, None)

    def _gap(self, sound: Sound, begin: int, end: int, before: Clip | None, after: Clip | None) -> None:
        voice = sound.voice_ms(begin, end)
        clip = before or after
        where = "al principio" if before is None else "al final" if after is None else "entre dos frases"
        data = {"previous": before.index if before else None, "next": after.index if after else None}
        if voice >= GAP_VOICE_MS:
            self.at("time_gap_voice", f"{voice / 1000:.1f} s de voz {where} de «{sound.path}», desde {clock(begin)}",
                    clip, begin, end, **data)
        elif end - begin > (SLACK_MS if after else TAIL_SLACK_MS):
            self.at("time_gap", f"{(end - begin) / 1000:.2f} s {where} de «{sound.path}»", clip, begin, end, **data)

    def check_totals(self) -> None:
        book = self.book
        elapsed = 0
        for path, own in smil_lengths(book):
            root = book.doc(path).root
            declared = next((element.get("content") for element in named(root, "meta")
                             if element.get("name") == "dtb:totalElapsedTime"), None)
            if declared is None:
                self.add("time_totals", "no dice cuánto tiempo ha pasado hasta aquí", path)
            elif clock_ms(declared) != elapsed:
                self.add("time_totals", f"dice que empieza en {declared} y empieza en {clock(elapsed)}", path)
            main = main_sequence(root)
            if main is not None and main.get("dur") is not None and clock_ms(main.get("dur")) != own:
                self.add("time_totals", f"dice que dura {main.get('dur')} y dura {clock(own)}", path)
            elapsed += own
        self.facts["total_ms"] = elapsed
        root = book.doc(book.entry).root
        if root is not None:
            values = metadata(root)[1].get("dtb:totalTime", [])
            if len(values) != 1:
                self.add("time_totals", "la duración total aparece varias veces" if values
                         else "falta la duración total del libro", book.entry)
            elif clock_ms(values[0]) != elapsed:
                self.add("time_totals", f"dice que el libro dura {values[0]} y dura {clock(elapsed)}", book.entry)

    # ------------------------------------------------------------- sound

    def _played(self) -> list[Sound]:
        return [self.sounds[name] for name in self.book.audio_files if name in self.sounds]

    def check_sound(self) -> None:
        sounds = self._played()
        words = {"undecodable": "no se puede reproducir", "no_frames": "no contiene audio MP3",
                 "truncated": "está cortado al final", "corrupt": "tiene partes ilegibles"}
        by_audio: dict[str, list[Clip]] = defaultdict(list)
        for clip in self.book.clips:
            if clip.audio:
                by_audio[clip.audio].append(clip)
        for sound in sounds:
            clips = by_audio[sound.path]
            where = {"audio": sound.path, "unit": clips[0].unit.index if clips else None}
            bad = [words[error] for error in sound.errors if error in words]
            if bad:
                self.add("sound_damaged", ", ".join(bad), sound.path, **where)
            if "mixed_format" in sound.errors:
                self.add("sound_format", "cambia de frecuencia o de canales dentro del archivo", sound.path, **where)
            elif self.book.format == "daisy3" and sound.rates and not set(sound.rates) <= DAISY_RATES:
                self.add("sound_format", f"{sound.rates[0]} Hz", sound.path, **where)
            if len(sound.kbps) > 1:
                self.add("sound_variable", f"entre {min(sound.kbps)} y {max(sound.kbps)} kbit/s", sound.path, **where)
            if sound.clipped > 0.0005:
                self.add("sound_clipping", f"{sound.clipped * 100:.2f} % del audio", sound.path, **where)
        spoken = [sound for sound in sounds if sound.decoded and sound.voiced.sum() * 10 >= 3000]
        for sound in spoken:
            clips = [clip for clip in by_audio[sound.path] if clip.valid]
            if not clips:
                continue
            for begin, end in sound.silences(LONG_SILENCE_MS):
                near = next((clip for clip in clips if clip.begin <= begin < clip.end), clips[0])
                self.at("sound_silence", f"{(end - begin) / 1000:.1f} s de silencio en {clock(begin)}", near,
                        max(0, begin - 1500), end + 1000)
            if sound.tail_ms <= 20 and float(sound.level[-5:].mean()) > sound.speech_db - 12:
                self.at("sound_abrupt", f"«{sound.path}» acaba sin ninguna pausa",
                        max(clips, key=lambda clip: clip.end), max(0, sound.ms - 3000), sound.ms)
        if len(spoken) < 3:
            return
        usual = self.facts["speech_db"] = usual_level(spoken)
        for sound in spoken:
            difference = sound.speech_db - usual
            if abs(difference) > LEVEL_DB:
                clips = by_audio[sound.path]
                self.add("sound_level", f"suena {abs(difference):.0f} dB más {'fuerte' if difference > 0 else 'bajo'}",
                         sound.path, audio=sound.path, begin=sound.lead_ms, end=min(sound.ms, sound.lead_ms + 8000),
                         unit=clips[0].unit.index if clips else None)

    # ------------------------------------------------------------ speech

    def check_speech(self) -> None:
        """What can be told about the reading from its timing alone, without understanding the words."""
        rates = []
        for unit in self.book.units:
            clips = [clip for clip in unit.clips if clip.valid and clip.audio in self.sounds
                     and self.sounds[clip.audio].decoded]
            if not clips:
                continue
            if not re.search(r"\w", unit.text):
                # Without its text all that can be said is that nothing sounds.
                if self.book.format == "audio" and not any(self.sounds[clip.audio].voice_ms(clip.begin, clip.end)
                                                           for clip in clips):
                    self.at("sync_silent", f"«{clips[0].audio}» no tiene voz", clips[0], end=clips[-1].end)
                continue
            voice = sum(self.sounds[clip.audio].voice_ms(clip.begin, clip.end) for clip in clips)
            size = spoken_size(unit.text)
            if voice < min(120, size * 15):
                self.at("sync_silent", f"«{unit.text[:100]}»", clips[0], end=clips[-1].end)
            elif size >= 25:
                rates.append((size / voice * 1000, unit, clips))
        if len(rates) >= 12:
            usual = sorted(rate for rate, _unit, _clips in rates)[len(rates) // 2]
            self.facts["chars_per_second"] = round(usual, 1)
            for rate, unit, clips in rates:
                rule = "sync_fast" if rate > usual * TOO_FAST else "sync_slow" if rate < usual * TOO_SLOW else ""
                if rule:
                    times = rate / usual if rule == "sync_fast" else usual / rate
                    self.at(rule, f"{times:.1f} veces más {'deprisa' if rule == 'sync_fast' else 'despacio'} que lo "
                                  f"normal en este libro: «{unit.text[:100]}»", clips[0], end=clips[-1].end)
        previous = None
        for clip in self.book.clips:
            sound = self.sounds.get(clip.audio) if clip.valid else None
            if sound is not None and previous is not None and previous.audio == clip.audio \
                    and abs(previous.end - clip.begin) <= 2 and sound.cut_in_voice(clip.begin):
                self.at("sync_cut", f"en {clock(clip.begin)}, antes de «{clip.unit.text[:80]}»", clip,
                        max(0, clip.begin - 1500), clip.begin + 1500)
            previous = clip if clip.valid else None

    # -------------------------------------------------------------- house

    def check_house(self) -> None:
        book = self.book
        played = {clip.audio for clip in book.clips}
        for sound in self._played():
            if "no_frames" in sound.errors:
                continue
            found = []
            if sound.codec != "mp3":
                found.append(sound.codec.upper())
            else:
                if sound.rates and list(sound.rates) != [HOUSE_RATE]:
                    found.append(f"{sound.rates[0]} Hz")
                if sound.channels and list(sound.channels) != [HOUSE_CHANNELS]:
                    found.append("estéreo")
                if sound.kbps and list(sound.kbps) != [HOUSE_KBPS]:
                    found.append(f"{sound.kbps[0]} kbit/s" if len(sound.kbps) == 1 else "velocidad variable")
            if found:
                self.add("house_audio", ", ".join(found), sound.path, audio=sound.path)
            if sound.decoded and sound.path in played and sound.voiced.any():
                short = [f"{value / 1000:.2f} s {label}" for value, minimum, label in (
                    (sound.lead_ms, MIN_LEAD_MS, "al principio"), (sound.tail_ms, MIN_TAIL_MS, "al final"))
                         if value < minimum]
                if short:
                    self.add("house_edges", " y ".join(short), sound.path, audio=sound.path)
        if book.format != "daisy3":
            return
        spoken = [unit for unit in book.units if unit.clips]
        several = [unit for unit in spoken if re.search(r"[.!?…][»”\"]?\s+[A-ZÁÉÍÓÚÑ¿¡«]", unit.text)]
        if len(several) > 0.1 * len(spoken):
            self.at("house_sentences", f"fragmentos con varias frases: {len(several)}", several[0].clips[0])
        for path in book.texts:
            doc = book.doc(path)
            if doc.root is not None and not has_stylesheet(doc.before):
                self.add("house_stylesheet", "no está declarada en su sitio", path)
        for path in dict.fromkeys([book.entry, book.ncx, *book.texts, *book.spine]):
            root = book.doc(path).root if path else None
            if root is not None and len(root) and not any("\n" in (element.text or "") for element in (root, *root)):
                self.add("house_indent", "todo su contenido va en una línea", path)
        folders = sorted({posixpath.dirname(name) for name in book.files} - {""})
        if folders:
            self.add("house_folders", ", ".join(f"«{name}»" for name in folders[:6]))


# ------------------------------------------------------------------- helpers
# Shared with fixes.py: what a check calls wrong and what a correction puts
# right are the same arithmetic.

def plain(text: str) -> str:
    """Text reduced to its letters and figures, to compare titles whatever their punctuation."""
    return "".join(re.findall(r"\w+", text.lower()))


def spoken_size(text: str) -> int:
    """Roughly how much there is to say: a figure is said with a whole word."""
    letters = re.sub(r"\W", "", text)
    digits = sum(char.isdigit() for char in letters)
    return len(letters) - digits + digits * 6


def runs(numbers: list[int]) -> list[tuple[int, int]]:
    result: list[tuple[int, int]] = []
    for number in numbers:
        if result and number == result[-1][1] + 1:
            result[-1] = (result[-1][0], number)
        else:
            result.append((number, number))
    return result


def misleading(sound: Sound) -> bool:
    """True for a file whose first frame makes it look clearly shorter than it is."""
    return sound.eof_ms is not None and sound.header != "Info" and (
        len(sound.kbps) > 1 or sound.ms - sound.eof_ms > 200)


def usual_level(sounds: list[Sound]) -> float:
    return sorted(sound.speech_db for sound in sounds)[len(sounds) // 2]


def has_stylesheet(before: str) -> bool:
    return bool(re.match(r"\s*<\?xml[^>]*\?>\s*<\?xml-stylesheet[^>]*dtbookbasic\.css", before))


def metadata(root) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """``dc:`` elements and ``meta`` names of an OPF, each with its values."""
    dc: dict[str, list[str]] = defaultdict(list)
    meta: dict[str, list[str]] = defaultdict(list)
    for element in root.iter():
        if isinstance(element.tag, str) and element.tag.startswith("{http://purl.org/dc/elements/"):
            dc[local(element)].append(text_of(element))
        elif local(element) == "meta" and element.get("name"):
            meta[element.get("name")].append((element.get("content") or "").strip())
    return dc, meta


def identifier(root) -> str:
    """The book's own identifier: the dc:Identifier the package points at."""
    key = root.get("unique-identifier")
    return next((text_of(element) for element in named(root, "Identifier", "identifier") if element.get("id") == key), "")


def members(book: Book) -> set[str]:
    """The files that are part of a DAISY 3 book because something in it uses them."""
    used = {ref.actual for ref in book.refs if ref.actual and local(ref.element) != "item"}
    for path in book.texts:
        for href in STYLESHEET.findall(book.doc(path).before):
            sheet = book.find(posixpath.normpath(posixpath.join(posixpath.dirname(path), href)))[0]
            if sheet:
                used.add(sheet)
                css = (book.root / sheet).read_text(encoding="utf-8", errors="replace")
                for url in re.findall(r"url\(\s*[\"']?([^\"')]+)", css):
                    inner = book.find(posixpath.normpath(posixpath.join(posixpath.dirname(sheet), url)))[0]
                    used |= {inner} if inner else set()
    used |= {item.actual for item in book.manifest if item.actual and item.media in {
        "application/smil", "application/x-dtbncx+xml", "application/x-dtbresource+xml"}}
    return used | set(book.spine) | {name for name in (book.ncx, book.resource, book.entry) if name}


def main_sequence(root):
    body = first(root, "body")
    return next(iter(children(body, "seq")), None) if body is not None else None


def smil_lengths(book: Book) -> list[tuple[str, int]]:
    """Each readable SMIL file in reading order with the sum of its clips, as ZedVal adds them."""
    own: dict[str, int] = defaultdict(int)
    for clip in book.clips:
        if clip.begin is not None and clip.end is not None:
            own[clip.unit.smil] += clip.end - clip.begin
    return [(path, own[path]) for path in book.spine if book.doc(path).root is not None]


def ncx_counts(points, pages) -> list[tuple[str, int, str]]:
    values = [int(page.element.get("value")) for page in pages if (page.element.get("value") or "").isdigit()]
    return [("dtb:depth", max((nav.level for nav in points), default=0), "niveles"),
            ("dtb:totalPageCount", len(pages), "páginas"),
            ("dtb:maxPageNumber", max(values, default=0), "como página más alta")]


def positions(book: Book) -> dict[tuple, int]:
    """Where each identified point of the SMIL files falls in reading order."""
    result: dict[tuple, int] = {}
    for path in book.spine:
        root = book.doc(path).root
        for element in root.iter() if root is not None else []:
            if isinstance(element.tag, str) and element.get("id"):
                result.setdefault((path, element.get("id")), len(result))
    return result


def order_faults(book: Book) -> list[tuple[str, int | None]]:
    """What is wrong with the index's playOrder numbers."""
    faults: list[tuple[str, int | None]] = []
    place_of = positions(book)
    by_order: dict[int, set] = defaultdict(set)
    by_place: dict[tuple, set] = defaultdict(set)
    for nav in book.nav:
        value = nav.element.get("playOrder") or ""
        if not value.isdigit() or int(value) < 1:
            faults.append((f"«{nav.title[:60]}» no tiene un número de orden válido", nav.element.sourceline))
            continue
        place = (nav.smil, nav.ref.fragment if nav.ref else "")
        by_order[int(value)].add(place)
        by_place[place].add(int(value))
    if any(len(found) > 1 for found in by_order.values()):
        faults.append(("un mismo número de orden se usa para sitios distintos", None))
    if any(len(found) > 1 for found in by_place.values()):
        faults.append(("un mismo sitio tiene varios números de orden", None))
    if by_order and sorted(by_order) != list(range(1, len(by_order) + 1)):
        faults.append(("la numeración no va seguida desde 1", None))
    reading = [place_of[place] for order in sorted(by_order) for place in by_order[order] if place in place_of]
    if reading != sorted(reading):
        faults.append(("la numeración no sigue el orden en que se lee el libro", None))
    return faults


def missing_resources(ncx, resources) -> list[tuple[str, str]]:
    """Skippable structures of the index that the resource file does not name."""
    selects = [(element.get("select") or "").replace('"', "'")
               for scope in (named(resources, "scope") if resources is not None else [])
               if scope.get("nsuri") == NCX_NAMESPACE for element in named(scope, "nodeSet")]
    result = []
    for element in named(ncx, "smilCustomTest"):
        key, struct = element.get("id") or "", element.get("bookStruct") or ""
        if not any((struct and "@bookStruct" in select and f"'{struct}'" in select)
                   or ("@id" in select and f"'{key}'" in select) for select in selects):
            result.append((key, struct))
    return result


def loose_text(body, read: set[int]) -> list[tuple]:
    """Stretches of text no clip reads, joined by the paragraph they are in."""
    found: dict[int, tuple] = {}

    def walk(element, block) -> None:
        name = local(element)
        if name in UNREAD_OK:
            return
        block = element if name in BLOCKS else block
        for part in [element.text] + [child.tail for child in element]:
            if part and re.search(r"\w{2}", part):
                owner = block if block is not None else element
                found.setdefault(id(owner), (owner, []))[1].append(part)
        for child in element:
            # What is inside something that is read is read with it.
            if isinstance(child.tag, str) and id(child) not in read:
                walk(child, block)

    walk(body, None)
    return [(element, re.sub(r"\s+", " ", " ".join(parts)).strip()) for element, parts in found.values()]


def verdict(issues: list[Issue], marks: int = 0) -> dict:
    """How the book stands: with errors, to be looked at, or ready."""
    warnings = sum(RULES[issue.rule].severity == WARNING for issue in issues)
    errors = len(issues) - warnings
    return {"status": "errors" if errors else "review" if warnings or marks else "ready",
            "errors": errors, "warnings": warnings, "marks": marks}
