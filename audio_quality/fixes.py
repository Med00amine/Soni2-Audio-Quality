"""Correct a DAISY 3 book: the safe corrections a program can make, and the ones a person decides.

Every function changes the book in memory and says in Spanish what it did. The
caller (store.py) keeps a copy of each file before it is written, so any
correction can be undone, and checks the whole book again afterwards.

What is done alone never invents anything: it counts again, adds up again, or
takes a value the book itself already gives. Text that is not read, a missing
recording or a publisher's name are left to a person.
"""

from __future__ import annotations

import posixpath
import re
from pathlib import Path

from lxml import etree

from . import sound as sounds_module
from .book import MEDIA, Book, Clip, Nav, natural
from .checks import (AUTO_OVERLAP_MS, DAISY_RATES, LEVEL_DB, MIN_LEAD_MS, MIN_TAIL_MS, NCX_NAMESPACE, HOUSE_CHANNELS,
                     HOUSE_EDGE_MS, HOUSE_KBPS, HOUSE_RATE, has_stylesheet, identifier, main_sequence, members, metadata,
                     misleading, missing_resources, ncx_counts, order_faults, positions, smil_lengths, usual_level)
from .sound import Sound
from .xmlio import Doc, children, clock, clock_ms, first, local, named, text_of

DC = "{http://purl.org/dc/elements/1.1/}"
# In the order they must run: each one can create work for the next.
SAFE = ("references", "manifest", "uid", "data", "stylesheet", "clips", "times", "navigation", "resources")
LABELS = {"references": "Nombres de archivo", "manifest": "Lista del paquete", "uid": "Identificadores",
          "data": "Datos que se deducen del libro", "stylesheet": "Hoja de estilo", "clips": "Fragmentos de audio",
          "times": "Duraciones", "navigation": "Índice", "resources": "Archivo de recursos",
          "audio": "Conversión del audio"}
RESOURCE_WORDS = {"PAGE_NUMBER": ("página", "page"), "NOTE": ("nota", "note"),
                  "NOTE_REFERENCE": ("llamada de nota", "note reference"), "ANNOTATION": ("anotación", "annotation"),
                  "LINE_NUMBER": ("línea", "line"), "OPTIONAL_SIDEBAR": ("recuadro", "sidebar"),
                  "OPTIONAL_PRODUCER_NOTE": ("nota de producción", "producer note")}


class EditError(ValueError):
    """A correction that cannot be made; the message says why."""


class Change:
    """What one correction touches: XML files to write again, files to replace, and the account of it."""

    def __init__(self, book: Book) -> None:
        self.book = book
        self.docs: dict[str, Doc] = {}
        self.created: dict[str, bytes] = {}
        self.replaced: dict[str, Path] = {}  # file of the book -> new content, in a temporary file
        self.done: list[str] = []

    def touch(self, doc: Doc) -> None:
        self.docs[doc.path] = doc

    def say(self, text: str) -> None:
        self.done.append(text)

    @property
    def empty(self) -> bool:
        return not (self.docs or self.created or self.replaced)


def counted(number: int, one: str, many: str) -> str:
    return f"1 {one}" if number == 1 else f"{number} {many}"


def insert(parent, element, at: int | None = None) -> None:
    """Add a child keeping the file's own indentation."""
    at = len(parent) if at is None else at
    if len(parent):
        before = parent[at - 1] if at else None
        if before is None:
            element.tail = parent.text
        else:
            element.tail = before.tail
            inner = parent[at - 2].tail if at >= 2 else parent.text
            before.tail = inner
    parent.insert(at, element)


def remove(element) -> None:
    parent, before = element.getparent(), element.getprevious()
    if element.getnext() is None:
        # The last child carries the indentation of the closing tag.
        if before is not None:
            before.tail = element.tail
        else:
            parent.text = element.tail
    parent.remove(element)


def _tag(like, name: str) -> str:
    namespace = etree.QName(like).namespace
    return f"{{{namespace}}}{name}" if namespace else name


def set_meta(parent, name: str, content: str) -> bool:
    """Give a ``meta`` its value, creating it if needed; False when it already had it."""
    for element in children(parent, "meta"):
        if element.get("name") == name:
            if element.get("content") == content:
                return False
            element.set("content", content)
            return True
    element = etree.Element(_tag(parent, "meta"))
    element.set("name", name)
    element.set("content", content)
    metas = children(parent, "meta")
    insert(parent, element, parent.index(metas[-1]) + 1 if metas else 0)
    return True


def _opf(book: Book):
    root = book.doc(book.entry).root
    if root is None:
        raise EditError("El archivo principal del libro (.opf) no se puede leer.")
    return root


def _section(root, name: str, parent=None):
    """A container of the OPF, created when the book lacks it."""
    found = first(root, name)
    if found is None:
        parent = parent if parent is not None else root
        found = etree.Element(_tag(root, name))
        insert(parent, found, 0 if name in {"metadata", "dc-metadata"} else None)
    return found


# ----------------------------------------------------- what a program can do

def references(book: Book, change: Change, _sounds) -> None:
    wrong = [ref for ref in book.refs if ref.actual and not ref.exact]
    for ref in wrong:
        folder = posixpath.dirname(ref.doc.path)
        path = posixpath.relpath(ref.actual, folder or ".")
        ref.element.set(ref.attribute, path + (f"#{ref.fragment}" if ref.fragment else ""))
        change.touch(ref.doc)
    if wrong:
        change.say(f"Nombres de archivo escritos como se llaman de verdad: {len(wrong)}")


def manifest(book: Book, change: Change, _sounds) -> None:
    root = _opf(book)
    parent = _section(root, "manifest")
    used = members(book)
    listed = {item.actual for item in book.manifest if item.actual}
    folder = posixpath.dirname(book.entry)
    ids = {item.id for item in book.manifest}
    added = sorted(used - listed, key=natural)
    for name in added:
        element = etree.Element(_tag(root, "item"))
        base = "opf" if name == book.entry else "ncx" if name == book.ncx else "resource" if name == book.resource \
            else "file-" + re.sub(r"[^A-Za-z0-9]+", "-", name).strip("-")
        key, number = base, 2
        while key in ids:
            key, number = f"{base}-{number}", number + 1
        ids.add(key)
        element.set("id", key)
        element.set("href", posixpath.relpath(name, folder or "."))
        element.set("media-type", MEDIA.get(Path(name).suffix.lower(), "application/octet-stream"))
        insert(parent, element)
    if added:
        change.say(f"Añadidos a la lista del paquete: {', '.join(added[:5])}{'…' if len(added) > 5 else ''}")
    in_spine = {ref.get("idref") for ref in named(root, "itemref")}
    needed = {ref.target for ref in book.refs if local(ref.element) != "item"}
    gone = [item for item in book.manifest if item.id not in in_spine and (
        (item.actual is None and item.path not in needed) or (item.actual and item.actual not in used))]
    for item in gone:
        remove(item.element)
    if gone:
        names = ", ".join(item.href for item in gone[:5])
        change.say(f"Quitados de la lista del paquete, sin borrar ningún archivo: {names}{'…' if len(gone) > 5 else ''}")
    if added or gone:
        change.touch(book.doc(book.entry))


def uid(book: Book, change: Change, _sounds) -> None:
    value = identifier(_opf(book))
    if not value:
        return
    number = 0
    for path in dict.fromkeys([book.ncx, *book.texts, *book.spine]):
        doc = book.doc(path) if path else None
        head = first(doc.root, "head") if doc is not None and doc.root is not None else None
        if head is not None and set_meta(head, "dtb:uid", value):
            change.touch(doc)
            number += 1
    if number:
        change.say(f"Identificador «{value}» puesto en {counted(number, 'archivo', 'archivos')}")


def data(book: Book, change: Change, _sounds) -> None:
    """Data the book itself gives: its format, its language, its title, its kind."""
    root = _opf(book)
    dc, meta = metadata(root)
    fields: dict[str, str] = {}
    if dc.get("Format") != ["ANSI/NISO Z39.86-2005"]:
        fields["dc:Format"] = "ANSI/NISO Z39.86-2005"
    texts = [book.doc(path).root for path in book.texts if book.doc(path).root is not None]
    if not any(dc.get("Language", [])):
        language = next((text.get("{http://www.w3.org/XML/1998/namespace}lang") for text in texts
                         if text.get("{http://www.w3.org/XML/1998/namespace}lang")), "")
        if language:
            fields["dc:Language"] = language
    title = next(iter(dc.get("Title", [])), "")
    if not title:
        found = next((element for text in texts for element in named(text, "doctitle", "h1") if text_of(element)), None)
        if found is not None:
            title = fields["dc:Title"] = text_of(found)
    if not any(meta.get("dtb:multimediaType", [])) and book.clips:
        fields["dtb:multimediaType"] = "audioFullText" if texts else "audioNCX"
    if not any(meta.get("dtb:multimediaContent", [])) and book.clips:
        images = any(Path(name).suffix.lower() in {".jpg", ".jpeg", ".png", ".svg"} for name in members(book))
        fields["dtb:multimediaContent"] = ",".join(["audio"] + ["text"] * bool(texts) + ["image"] * images)
    if fields:
        _write_fields(book, change, fields)
    for path in book.texts:
        doc = book.doc(path)
        head = first(doc.root, "head") if doc.root is not None else None
        if head is not None and title and not any(
                element.get("name") == "dc:Title" for element in children(head, "meta")):
            set_meta(head, "dc:Title", title)
            change.touch(doc)
            change.say(f"Título «{title}» puesto en la cabecera del texto")


def stylesheet(book: Book, change: Change, _sounds) -> None:
    css = Path(__file__).parent / "dtbookbasic.css"
    for path in book.texts:
        doc = book.doc(path)
        if doc.root is None or has_stylesheet(doc.before):
            continue
        folder = posixpath.dirname(path)
        name = posixpath.join(folder, css.name)
        if book.find(name)[0] is None:
            change.created[name] = css.read_bytes()
        before = re.sub(r"\s*<\?xml-stylesheet[^>]*dtbookbasic\.css[^>]*\?>", "", doc.before)
        declaration = re.match(r"\s*<\?xml[^>]*\?>", before)
        start = declaration.group(0) if declaration else f'<?xml version="1.0" encoding="{doc.encoding}"?>'
        rest = before[declaration.end():] if declaration else before
        line = "\r\n" if doc.crlf else "\n"
        doc.before = f'{start}{line}<?xml-stylesheet href="{css.name}" type="text/css"?>{line}{rest.lstrip()}'
        change.touch(doc)
        root = _opf(book)
        if name not in {item.actual for item in book.manifest}:
            element = etree.Element(_tag(root, "item"))
            element.set("id", "dtbookbasic-css")
            element.set("href", posixpath.relpath(name, posixpath.dirname(book.entry) or "."))
            element.set("media-type", "text/css")
            insert(_section(root, "manifest"), element)
            change.touch(book.doc(book.entry))
        change.say("Hoja de estilo dtbookbasic.css añadida y declarada")


def _set_time(book: Book, change: Change, clip: Clip, begin: int | None = None, end: int | None = None) -> None:
    for names, value in ((("clipBegin", "clip-begin"), begin), (("clipEnd", "clip-end"), end)):
        if value is not None:
            clip.element.set(names[1] if clip.element.get(names[1]) is not None else names[0], clock(value))
    clip.begin, clip.end = clip.begin if begin is None else begin, clip.end if end is None else end
    change.touch(book.doc(clip.unit.smil))


def _labels_like(book: Book, clip: Clip) -> list:
    """Index labels that play exactly this clip: they must go on doing so when it moves."""
    root = book.doc(book.ncx).root if book.ncx else None
    if root is None or clip.begin is None or clip.end is None:
        return []
    folder = posixpath.dirname(book.ncx)
    return [element for element in named(root, "audio")
            if book.find(posixpath.normpath(posixpath.join(folder, element.get("src") or "")))[0] == clip.audio
            and clock_ms(element.get("clipBegin")) == clip.begin and clock_ms(element.get("clipEnd")) == clip.end]


def _move(book: Book, change: Change, clip: Clip, begin: int | None = None, end: int | None = None) -> None:
    labels = _labels_like(book, clip)
    _set_time(book, change, clip, begin, end)
    for element in labels:
        element.set("clipBegin", clock(clip.begin))
        element.set("clipEnd", clock(clip.end))
        change.touch(book.doc(book.ncx))


def clips(book: Book, change: Change, sounds: dict[str, Sound]) -> None:
    """End clips where their audio ends, and join the ones with a silence between them."""
    ended = joined = parted = 0
    by_audio: dict[str, list[Clip]] = {}
    for clip in book.clips:
        if clip.valid and clip.audio in sounds:
            by_audio.setdefault(clip.audio, []).append(clip)
    for name, found in by_audio.items():
        sound = sounds[name]
        limit = sound.ms if misleading(sound) or sound.eof_ms is None else min(sound.ms, sound.eof_ms)
        for clip in found:
            if clip.raw[1] is not None and clip.end > limit > clip.begin:
                _move(book, change, clip, end=limit)
                ended += 1
        order = sorted(found, key=lambda clip: (clip.begin, clip.end))
        if order[0].begin > 1 and sound.voice_ms(0, order[0].begin) < 150:
            _move(book, change, order[0], begin=0)
            joined += 1
        for before, after in zip(order, order[1:]):
            space = after.begin - before.end
            if space > 1 and sound.voice_ms(before.end, after.begin) < 150:
                _move(book, change, before, end=after.begin)
                joined += 1
            elif 0 < -space <= AUTO_OVERLAP_MS and before.begin < after.begin:
                _move(book, change, before, end=after.begin)
                parted += 1
        last = max(order, key=lambda clip: clip.end)
        if last.raw[1] is not None and limit - last.end > 30 and sound.voice_ms(last.end, limit) < 150:
            _move(book, change, last, end=limit)
            joined += 1
    if ended:
        change.say(f"Fragmentos que ahora acaban con su audio: {ended}")
    if joined:
        change.say(f"Silencios que ahora sí se oyen: {joined}")
    if parted:
        change.say(f"Fragmentos que ya no se pisan: {parted}")


def times(book: Book, change: Change, _sounds) -> None:
    """Every declared duration, added up again from the clips."""
    elapsed = fixed = 0
    for path, own in smil_lengths(book):
        doc = book.doc(path)
        head, main = first(doc.root, "head"), main_sequence(doc.root)
        if head is None:
            head = etree.Element(_tag(doc.root, "head"))
            insert(doc.root, head, 0)
        declared = next((element.get("content") for element in children(head, "meta")
                         if element.get("name") == "dtb:totalElapsedTime"), None)
        if clock_ms(declared) != elapsed:
            set_meta(head, "dtb:totalElapsedTime", clock(elapsed))
            change.touch(doc)
            fixed += 1
        if main is not None and main.get("dur") is not None and clock_ms(main.get("dur")) != own:
            main.set("dur", clock(own))
            change.touch(doc)
        elapsed += own
    root = _opf(book)
    values = metadata(root)[1].get("dtb:totalTime", [])
    if len(values) != 1 or clock_ms(values[0]) != elapsed:
        repeated = [element for element in named(root, "meta") if element.get("name") == "dtb:totalTime"]
        for element in repeated[1:]:
            remove(element)
        _write_fields(book, change, {"dtb:totalTime": clock(elapsed)}, quiet=True)
        change.say(f"Duración total del libro: {clock(elapsed)}")
    if fixed:
        change.say(f"Tiempo transcurrido vuelto a sumar en {counted(fixed, 'archivo', 'archivos')}")


def navigation(book: Book, change: Change, _sounds) -> None:
    doc = book.doc(book.ncx) if book.ncx else None
    head = first(doc.root, "head") if doc is not None and doc.root is not None else None
    if head is None:
        return
    points, pages = ([nav for nav in book.nav if nav.kind == kind] for kind in ("point", "page"))
    declared = {element.get("name"): element.get("content") or "" for element in children(head, "meta")}
    for name, actual, label in ncx_counts(points, pages):
        value = declared.get(name, "").strip()
        if not value.isdigit() or int(value) != actual:
            set_meta(head, name, str(actual))
            change.touch(doc)
            change.say(f"El índice declara {actual} {label}")
    if not declared.get("dtb:generator", "").strip():
        set_meta(head, "dtb:generator", "Soni2 Audio Quality")
        change.touch(doc)
        change.say("El índice ya dice qué programa lo creó")
    if order_faults(book):
        place_of = positions(book)
        places = {nav.index: place_of.get((nav.smil, nav.ref.fragment if nav.ref else "")) for nav in book.nav}
        # An entry that leads nowhere keeps its place after the one before it.
        ranked, last = {}, -1.0
        for nav in book.nav:
            last = float(places[nav.index]) if places[nav.index] is not None else last + 1e-6
            ranked[nav.index] = last
        numbers = {value: number for number, value in enumerate(sorted(set(ranked.values())), 1)}
        for nav in book.nav:
            nav.element.set("playOrder", str(numbers[ranked[nav.index]]))
        change.touch(doc)
        change.say("Índice numerado en el orden en que se lee el libro")


def resources(book: Book, change: Change, _sounds) -> None:
    ncx = book.doc(book.ncx).root if book.ncx else None
    if ncx is None:
        return
    doc = book.doc(book.resource) if book.resource else None
    missing = missing_resources(ncx, doc.root if doc is not None else None)
    if not missing or (doc is not None and doc.root is None):
        return
    if doc is None:
        name = posixpath.join(posixpath.dirname(book.entry), "resources.res")
        if name in book.files:
            return
        root = etree.fromstring(b'<resources xmlns="http://www.daisy.org/z3986/2005/resource/" version="2005-1">\n'
                                b'\t<scope nsuri="%s">\n\t</scope>\n</resources>' % NCX_NAMESPACE.encode())
        doc = Doc(name, book.root / name, root, before='<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE resources '
                  'PUBLIC "-//NISO//DTD resource 2005-1//EN" '
                  '"http://www.daisy.org/z3986/2005/resource-2005-1.dtd">\n', after="\n")
        package = _opf(book)
        element = etree.Element(_tag(package, "item"))
        for key, value in (("id", "resource"), ("href", "resources.res"), ("media-type", MEDIA[".res"])):
            element.set(key, value)
        insert(_section(package, "manifest"), element)
        change.touch(book.doc(book.entry))
    scope = next((element for element in named(doc.root, "scope") if element.get("nsuri") == NCX_NAMESPACE), None)
    if scope is None:
        scope = etree.Element(_tag(doc.root, "scope"))
        scope.set("nsuri", NCX_NAMESPACE)
        insert(doc.root, scope)
    for key, struct in missing:
        node = etree.Element(_tag(doc.root, "nodeSet"))
        node.set("id", f"set-{key}")
        node.set("select", f"//smilCustomTest[@bookStruct='{struct}']" if struct else f"//smilCustomTest[@id='{key}']")
        for language, word in zip(("es", "en"), RESOURCE_WORDS.get(struct, (key, key))):
            resource = etree.SubElement(node, _tag(doc.root, "resource"))
            resource.set("{http://www.w3.org/XML/1998/namespace}lang", language)
            etree.SubElement(resource, _tag(doc.root, "text")).text = word
        insert(scope, node)
    change.touch(doc)
    change.say(f"Archivo de recursos completado: {', '.join(key for key, _struct in missing)}")


def audio_work(book: Book, sounds: dict[str, Sound], profile: str) -> list[tuple]:
    """The files worth converting: ``(sound, rate, channels, kbps, gain, lead, tail)``."""
    played = [sounds[name] for name in book.audio_files if name in sounds and sounds[name].decoded
              and sounds[name].codec == "mp3" and "no_frames" not in sounds[name].errors]
    spoken = [sound for sound in played if sound.voiced.sum() * 10 >= 3000]
    usual = usual_level(spoken) if len(spoken) >= 3 else None
    read = {clip.audio for clip in book.clips if clip.valid}
    work = []
    for sound in played:
        lead = tail = 0
        rate, channels, kbps = HOUSE_RATE, HOUSE_CHANNELS, HOUSE_KBPS
        if profile == "casa":
            wrong = [list(sound.rates), list(sound.channels), list(sound.kbps)] != [[rate], [channels], [kbps]]
            if sound.path in read and sound.voiced.any():
                lead = HOUSE_EDGE_MS - sound.lead_ms if sound.lead_ms < MIN_LEAD_MS else 0
                tail = HOUSE_EDGE_MS - sound.tail_ms if sound.tail_ms < MIN_TAIL_MS else 0
        else:
            wrong = len(sound.kbps) != 1 or len(sound.rates) != 1 or not set(sound.rates) <= DAISY_RATES
            rate = sound.rates[0] if len(sound.rates) == 1 and sound.rates[0] in DAISY_RATES else 44100
            channels = max(sound.channels, default=1)
            kbps = {44100: 128, 22050: 96}.get(rate, 64)
        gain = 0.0
        if usual is not None and sound in spoken and abs(sound.speech_db - usual) > LEVEL_DB:
            gain = min(usual - sound.speech_db, max(0.0, -1.0 - sound.peak_db))
        if wrong or misleading(sound) or lead or tail or abs(gain) > 0.5:
            work.append((sound, rate, channels, kbps, gain, lead, tail))
    return work


def audio(book: Book, change: Change, sounds: dict[str, Sound], profile: str, folder: Path, progress=None) -> None:
    """Convert what a player may not read, in a single encode per file.

    Constant bitrate and, with the house profile, its format, its silences and an even
    volume. The silence is added inside the first and the last clip of the file,
    so every other clip moves by exactly that much.
    """
    folder.mkdir(parents=True, exist_ok=True)
    by_audio: dict[str, list[Clip]] = {}
    for clip in book.clips:
        if clip.valid:
            by_audio.setdefault(clip.audio, []).append(clip)
    work = audio_work(book, sounds, profile)
    ncx_labels: list[tuple] = []
    root = book.doc(book.ncx).root if book.ncx else None
    for element in named(root, "audio") if root is not None else []:
        name = book.find(posixpath.normpath(posixpath.join(posixpath.dirname(book.ncx), element.get("src") or "")))[0]
        ncx_labels.append((name, element, clock_ms(element.get("clipBegin")), clock_ms(element.get("clipEnd"))))
    for number, (sound, rate, channels, kbps, gain, lead, tail) in enumerate(work, 1):
        target = folder / f"{number:04d}.mp3"
        sounds_module.reencode(book.root / sound.path, target, rate=rate, channels=channels, kbps=kbps, gain_db=gain,
                               lead_ms=lead, tail_ms=tail)
        heard = sounds_module.listen(sound.path, target)
        if heard.errors or abs(heard.ms - (sound.ms + lead + tail)) > 120:
            raise EditError(f"«{sound.path}» cambia de duración al convertirlo; se ha dejado como estaba.")
        change.replaced[sound.path] = target
        _follow_audio(book, change, sound, heard, lead, by_audio.get(sound.path, []),
                      [row[1:] for row in ncx_labels if row[0] == sound.path])
        if progress:
            progress(number, len(work))
    if work:
        change.say(f"Audio convertido: {counted(len(work), 'archivo', 'archivos')}")
        if any(row[5] or row[6] for row in work):
            change.say(f"Silencio añadido al principio o al final de "
                       f"{counted(sum(bool(row[5] or row[6]) for row in work), 'archivo', 'archivos')}")
        if any(abs(row[4]) > 0.5 for row in work):
            change.say(f"Volumen igualado en {counted(sum(abs(row[4]) > 0.5 for row in work), 'archivo', 'archivos')}")


def _follow_audio(book: Book, change: Change, old: Sound, new: Sound, lead: int, found: list[Clip], labels: list) -> None:
    """Move the clips and index labels of a file whose audio now starts later and may end later."""
    limit = min(new.ms, new.eof_ms) if new.eof_ms is not None else new.ms

    def moved(begin: int, end: int) -> tuple[int, int]:
        return (begin + lead if begin > 0 else 0), (limit if end >= old.ms - 30 else min(limit, end + lead))

    for clip in found:
        if clip.raw[1] is None and clip.raw[0] is None:
            continue  # it plays the whole file, whatever its length
        begin, end = moved(clip.begin, clip.end)
        if (begin, end) != (clip.begin, clip.end):
            _set_time(book, change, clip, begin, end)
    for element, begin, end in labels:
        if begin is not None and end is not None and moved(begin, end) != (begin, end):
            begin, end = moved(begin, end)
            element.set("clipBegin", clock(begin))
            element.set("clipEnd", clock(end))
            change.touch(book.doc(book.ncx))


FIXES = {"references": references, "manifest": manifest, "uid": uid, "data": data, "stylesheet": stylesheet,
         "clips": clips, "times": times, "navigation": navigation, "resources": resources}


# -------------------------------------------------------- what a person decides

def move_clip(book: Book, change: Change, sounds: dict[str, Sound], index: int, begin: int, end: int) -> None:
    """Set where a clip begins and ends; the clips that touched it go on touching it."""
    clip = _clip(book, index)
    sound = sounds.get(clip.audio or "")
    if sound is None or clip.audio is None:
        raise EditError("Este fragmento no tiene audio.")
    limit = sound.ms if sound.eof_ms is None or misleading(sound) else min(sound.ms, sound.eof_ms)
    if not 0 <= begin < end:
        raise EditError("El final tiene que ir después del principio.")
    if end > limit + 1:
        raise EditError(f"El audio acaba en {clock(limit)}.")
    old = (clip.begin, clip.end)
    for other in book.clips:
        if other is clip or other.audio != clip.audio or not other.valid:
            continue
        if other.end == old[0]:
            if other.begin >= begin:
                raise EditError("Así el fragmento anterior se quedaría sin audio.")
            _move(book, change, other, end=begin)
        elif other.begin == old[1]:
            if other.end <= end:
                raise EditError("Así el fragmento siguiente se quedaría sin audio.")
            _move(book, change, other, begin=end)
    _move(book, change, clip, begin, end)
    change.say(f"Fragmento «{clip.unit.text[:60]}»: de {clock(begin)} a {clock(end)}")


def include_gap(book: Book, change: Change, sounds: dict[str, Sound], previous: int | None,
                following: int | None) -> None:
    """Make a stretch nobody heard part of the clip before it, or of the first one when it opens the file."""
    if previous is None and following is None:
        raise EditError("No hay ningún fragmento al que unirlo.")
    if previous is None:
        clip = _clip(book, following)
        _move(book, change, clip, begin=0)
    else:
        clip = _clip(book, previous)
        sound = sounds.get(clip.audio or "")
        end = _clip(book, following).begin if following is not None else sound.ms if sound else None
        if end is None or clip.end is None or end <= clip.end:
            raise EditError("Ese tramo ya está incluido.")
        _move(book, change, clip, end=end)
    change.say(f"Voz incluida en el fragmento «{clip.unit.text[:60]}»")


def set_text(book: Book, change: Change, index: int, text: str) -> None:
    text = re.sub(r"\s+", " ", text).strip()
    unit = book.units[index] if 0 <= index < len(book.units) else None
    if unit is None or unit.target is None or unit.ref is None:
        raise EditError("Este fragmento no tiene texto que corregir.")
    if not text:
        raise EditError("El texto no puede quedar vacío.")
    if any(isinstance(child.tag, str) for child in unit.target):
        raise EditError("Este texto lleva dentro notas, páginas o enlaces: hay que corregirlo en el programa que "
                        "generó el libro para no perderlos.")
    old = unit.text
    unit.target.text = text
    change.touch(book.doc(unit.ref.actual))
    for nav in book.nav:
        if nav.title == old and nav.smil == unit.smil and nav.kind == "point":
            _label(book, change, nav, text)
    change.say(f"Texto corregido: «{old[:60]}» → «{text[:60]}»")


def _label(book: Book, change: Change, nav: Nav, text: str) -> None:
    label = next(iter(children(nav.element, "navLabel")), None)
    element = first(label, "text") if label is not None else None
    if element is None:
        raise EditError("Esta entrada del índice no tiene dónde escribir el nombre.")
    element.text = text
    change.touch(book.doc(book.ncx))


def set_label(book: Book, change: Change, index: int, text: str) -> None:
    text = re.sub(r"\s+", " ", text).strip()
    if not 0 <= index < len(book.nav) or not text:
        raise EditError("Escribe el nombre de la entrada.")
    nav = book.nav[index]
    _label(book, change, nav, text)
    change.say(f"Entrada del índice: «{nav.title[:60]}» → «{text[:60]}»")


FIELDS = ("dc:Title", "dc:Creator", "dc:Publisher", "dc:Date", "dc:Language", "dc:Identifier", "dc:Subject",
          "dc:Source", "dc:Rights", "dc:Description", "dc:Contributor", "dtb:sourceTitle", "dtb:sourcePublisher",
          "dtb:sourceDate", "dtb:sourceEdition", "dtb:narrator", "dtb:producer", "dtb:producedDate")


def set_fields(book: Book, change: Change, fields: dict[str, str]) -> None:
    unknown = set(fields) - set(FIELDS)
    if unknown:
        raise EditError(f"Dato desconocido: {', '.join(sorted(unknown))}")
    dc, meta = metadata(_opf(book))
    current = {name: next(iter(dc.get(name[3:], []) if name.startswith("dc:") else meta.get(name, [])), "")
               for name in fields}
    wanted = {name: re.sub(r"\s+", " ", value).strip() for name, value in fields.items()}
    wanted = {name: value for name, value in wanted.items() if value != current[name]}
    if any(re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", value) for value in wanted.values()):
        raise EditError("Hay un carácter que no se puede escribir en el libro.")
    _write_fields(book, change, wanted)
    if "dc:Identifier" in wanted:
        uid(book, change, None)
    title = wanted.get("dc:Title")
    for path in book.texts if title else []:
        doc = book.doc(path)
        head = first(doc.root, "head") if doc.root is not None else None
        if head is not None and set_meta(head, "dc:Title", title):
            change.touch(doc)


def _write_fields(book: Book, change: Change, fields: dict[str, str], quiet: bool = False) -> None:
    root = _opf(book)
    box = _section(root, "metadata")
    for name, value in fields.items():
        if name.startswith("dc:"):
            parent = _section(root, "dc-metadata", box)
            element = next((found for found in parent.iter() if found.tag == DC + name[3:]), None)
            if element is not None and not value:
                remove(element)
            elif element is not None:
                element.text = value
            elif value:
                element = etree.Element(DC + name[3:], nsmap={"dc": DC[1:-1]})
                element.text = value
                if name == "dc:Identifier":
                    element.set("id", root.get("unique-identifier") or "uid")
                    root.set("unique-identifier", element.get("id"))
                insert(parent, element)
        else:
            existing = next((found for found in named(root, "meta") if found.get("name") == name), None)
            if existing is not None and not value:
                remove(existing)
            elif existing is not None:
                existing.set("content", value)
            elif value:
                set_meta(_section(root, "x-metadata", box), name, value)
        if not quiet:
            change.say(f"{name}: «{value}»" if value else f"{name}: quitado")
    if fields:
        change.touch(book.doc(book.entry))


def _clip(book: Book, index: int) -> Clip:
    if not 0 <= index < len(book.clips):
        raise EditError("Ese fragmento ya no existe.")
    return book.clips[index]


def run_safe(book: Book, change: Change, sounds: dict[str, Sound], only: set[str] | None = None) -> dict[str, list[str]]:
    """Every safe correction in order, on the book in memory; what each one did."""
    account: dict[str, list[str]] = {}
    for key in SAFE:
        if only is not None and key not in only:
            continue
        before = len(change.done)
        FIXES[key](book, change, sounds)
        if len(change.done) > before:
            account[key] = change.done[before:]
    return account


def plan(book: Book, sounds: dict[str, Sound], profile: str) -> dict[str, list[str]]:
    """What the corrections would do, found by doing them on a copy in memory that nobody saves."""
    try:
        work = audio_work(book, sounds, profile)
        result = run_safe(book, Change(book), sounds, set(SAFE) - (set() if profile == "casa" else {"stylesheet"}))
    except EditError:
        return {}
    if work:
        result["audio"] = [f"{counted(len(work), 'archivo', 'archivos')} de audio por convertir"]
    return result
