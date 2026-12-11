"""Open whatever the provider sent: unpack it safely and work out what it is."""

from __future__ import annotations

import re
import zipfile
from pathlib import Path, PurePosixPath

from . import xmlio

AUDIO = {".mp3", ".wav", ".m4a", ".mp4", ".aac", ".ogg", ".opus", ".flac", ".wma"}
JUNK = {".ds_store", "thumbs.db", "desktop.ini"}
MAX_BYTES = 12 * 1024 ** 3
MAX_FILES = 60_000


class IntakeError(ValueError):
    """The delivery cannot be opened; the message is for the person who sent it."""


def safe_relative(name: str) -> str | None:
    """A path that stays inside the book, with forward slashes, or None."""
    name = name.replace("\\", "/")
    parts = PurePosixPath(name).parts
    if not parts or name.startswith("/") or ".." in parts or re.match(r"^[A-Za-z]:", name) or "\0" in name:
        return None
    if any(re.search(r'[<>:"|?*\x00-\x1f]', part) for part in parts):
        return None
    return "/".join(parts)


def is_junk(name: str) -> bool:
    parts = PurePosixPath(name).parts
    return "__MACOSX" in parts or parts[-1].lower() in JUNK or parts[-1].startswith("._")


def unpack(archive: Path, target: Path, progress=None) -> list[dict]:
    """Extract a ZIP; return what was wrong with it as ``{"file", "detail"}``."""
    problems: list[dict] = []
    try:
        source = zipfile.ZipFile(archive)
    except (zipfile.BadZipFile, OSError) as exc:
        raise IntakeError(f"El ZIP no se puede abrir: está incompleto o dañado ({exc}).") from exc
    with source:
        entries = [entry for entry in source.infolist() if not entry.is_dir() and not is_junk(entry.filename)]
        if len(entries) > MAX_FILES or sum(entry.file_size for entry in entries) > MAX_BYTES:
            raise IntakeError("El ZIP es demasiado grande para comprobarlo.")
        seen: set[str] = set()
        written = 0
        for number, entry in enumerate(entries, 1):
            name = safe_relative(entry.filename)
            if name is None:
                problems.append({"file": entry.filename, "detail": "su ruta sale de la carpeta del libro o tiene "
                                                                   "caracteres no permitidos; no se ha abierto"})
                continue
            if name.lower() in seen:
                problems.append({"file": name, "detail": "aparece dos veces en el ZIP"})
                continue
            seen.add(name.lower())
            path = target / name
            path.parent.mkdir(parents=True, exist_ok=True)
            try:
                with source.open(entry) as reader, path.open("wb") as writer:
                    while block := reader.read(1 << 20):
                        # The declared size can lie; what counts is what comes out.
                        written += len(block)
                        if written > MAX_BYTES:
                            raise IntakeError("El ZIP es demasiado grande para comprobarlo.")
                        writer.write(block)
            except (zipfile.BadZipFile, RuntimeError, OSError, EOFError, NotImplementedError, ValueError) as exc:
                if isinstance(exc, IntakeError):
                    raise
                path.unlink(missing_ok=True)
                protected = "password" in str(exc).lower() or entry.flag_bits & 1
                problems.append({"file": name, "detail": "está protegido con contraseña" if protected
                                 else "está dañado dentro del ZIP y no se puede leer"})
            if progress:
                progress(number, len(entries))
    return problems


def _epub_top(opf: Path, base: Path) -> Path:
    folder = opf.parent
    while folder != base.parent:
        if (folder / "META-INF" / "container.xml").is_file():
            return folder
        folder = folder.parent
    return opf.parent


def find_books(base: Path) -> list[dict]:
    """The books inside a delivery, as ``{"format", "root", "entry"}`` with paths relative to it."""
    books: list[dict] = []

    def relative(path: Path) -> str:
        text = path.relative_to(base).as_posix()
        return "" if text == "." else text

    files = sorted((path for path in base.rglob("*") if path.is_file()), key=lambda path: (len(path.parts), str(path)))
    for path in files:
        if path.suffix.lower() == ".opf":
            doc = xmlio.load("", path)
            epub = doc.root is not None and "idpf.org" in (doc.root.tag if isinstance(doc.root.tag, str) else "")
            root = _epub_top(path, base) if epub else path.parent
            books.append({"format": "epub3" if epub else "daisy3", "root": relative(root), "entry": relative(path)})
        elif path.name.lower() in {"ncc.html", "ncc.htm"}:
            books.append({"format": "daisy202", "root": relative(path.parent), "entry": relative(path)})
    if books:
        return books
    audio = [path for path in files if path.suffix.lower() in AUDIO]
    if audio:
        shared = audio[0].parent
        while not all(shared in path.parents for path in audio):
            shared = shared.parent
        return [{"format": "audio", "root": relative(shared), "entry": ""}]
    raise IntakeError("Aquí no hay ningún audiolibro: ni un paquete DAISY (archivo .opf o ncc.html), ni un EPUB, "
                      "ni archivos de audio.")
