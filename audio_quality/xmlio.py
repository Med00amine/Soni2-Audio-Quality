"""Read and write the XML files of a book without disturbing what is not being corrected.

A book is somebody else's work: a correction must change the value that is
wrong and nothing around it. lxml keeps the body as it was, but it moves what
comes before the root element (a stylesheet line expected right after the XML
declaration ends up below the DOCTYPE). So the text before and after the root
is kept from the original file, and only the root is written again.

The files are untrusted: no entity is expanded and nothing is fetched.
"""

from __future__ import annotations

import html.entities
import re
from dataclasses import dataclass, field
from pathlib import Path

from lxml import etree

_ENTITY = re.compile(rb"&([A-Za-z][A-Za-z0-9]*);")
_XML_ENTITIES = {b"amp", b"lt", b"gt", b"quot", b"apos"}


def local(element) -> str:
    """The element's name without its namespace; empty for comments and processing instructions."""
    return element.tag.rsplit("}", 1)[-1] if isinstance(element.tag, str) else ""


def named(root, *names: str):
    """Every descendant (and the root) with one of these local names, in document order."""
    wanted = set(names)
    for element in root.iter():
        if local(element) in wanted:
            yield element


def first(root, name: str):
    return next(named(root, name), None)


def children(element, name: str) -> list:
    return [child for child in element if local(child) == name]


def text_of(element) -> str:
    """The visible text of an element, with its spaces collapsed."""
    return re.sub(r"\s+", " ", "".join(part for part in element.itertext() if isinstance(part, str))).strip()


def _numeric(match: re.Match) -> bytes:
    name = match.group(1)
    if name in _XML_ENTITIES:
        return match.group(0)
    code = html.entities.name2codepoint.get(name.decode("ascii"))
    return match.group(0) if code is None else b"&#%d;" % code


@dataclass
class Doc:
    path: str  # relative to the book
    file: Path
    root: etree._Element | None = None
    error: str = ""
    line: int | None = None
    before: str = ""
    after: str = ""
    encoding: str = "utf-8"
    bom: bool = False
    crlf: bool = False
    _ids: dict | None = field(default=None, repr=False)

    @property
    def ids(self) -> dict:
        if self._ids is None:
            self._ids = {}
            if self.root is not None:
                for element in self.root.iter():
                    if isinstance(element.tag, str) and element.get("id"):
                        self._ids.setdefault(element.get("id"), element)
        return self._ids

    def data(self) -> bytes:
        body = etree.tostring(self.root, encoding="unicode", with_tail=False)
        if self.crlf:
            body = body.replace("\r\n", "\n").replace("\n", "\r\n")
        content = (self.before + body + self.after).encode(self.encoding, "xmlcharrefreplace")
        return (b"\xef\xbb\xbf" if self.bom else b"") + content


def parser() -> etree.XMLParser:
    return etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, huge_tree=True)


def _root_start(text: str) -> int:
    """Where the root element begins: after the declaration, comments, instructions and DOCTYPE."""
    at = 0
    while True:
        at = text.find("<", at)
        if at < 0:
            return 0
        if text.startswith("<?", at):
            at = text.find("?>", at) + 2
        elif text.startswith("<!--", at):
            at = text.find("-->", at) + 3
        elif text.startswith("<!", at):
            depth, quote = 0, ""
            while at < len(text):
                char = text[at]
                if quote:
                    quote = "" if char == quote else quote
                elif char in "\"'":
                    quote = char
                elif char == "[":
                    depth += 1
                elif char == "]":
                    depth -= 1
                elif char == ">" and depth <= 0:
                    break
                at += 1
            at += 1
        else:
            return at


def load(path: str, file: Path) -> Doc:
    doc = Doc(path, file)
    try:
        raw = file.read_bytes()
    except OSError as exc:
        doc.error = str(exc)
        return doc
    try:
        doc.root = etree.fromstring(_ENTITY.sub(_numeric, raw), parser())
    except etree.XMLSyntaxError as exc:
        doc.error, doc.line = str(exc)[:240], exc.lineno
        return doc
    except ValueError as exc:
        doc.error = str(exc)[:240]
        return doc
    doc.encoding = (doc.root.getroottree().docinfo.encoding or "utf-8").lower()
    doc.bom = raw.startswith(b"\xef\xbb\xbf")
    text = raw[3:].decode("utf-8", "replace") if doc.bom else raw.decode(doc.encoding, "replace")
    doc.crlf = "\r\n" in text
    start = _root_start(text)
    doc.before = text[:start]
    name = re.match(r"<([^\s/>]+)", text[start:])
    close = text.rfind(f"</{name.group(1)}") if name else -1
    doc.after = text[text.find(">", close) + 1:] if close >= 0 else ""
    return doc


_FULL = re.compile(r"^(\d+):([0-5]?\d):([0-5]?\d)(?:\.(\d+))?$")
_PARTIAL = re.compile(r"^([0-5]?\d):([0-5]\d)(?:\.(\d+))?$")
_COUNT = re.compile(r"^(\d+)(?:\.(\d+))?(h|min|s|ms)?$")


def clock_ms(value: str | None) -> int | None:
    """A SMIL clock value in whole milliseconds, read as ZedVal reads it; None if it is not one."""
    if value is None:
        return None
    text = value.strip()
    text = text[4:] if text.startswith("npt=") else text

    def thousandths(digits: str | None) -> int:
        return int(((digits or "") + "000")[:3])

    if match := _FULL.match(text):
        return (int(match[1]) * 3600 + int(match[2]) * 60 + int(match[3])) * 1000 + thousandths(match[4])
    if match := _PARTIAL.match(text):
        return (int(match[1]) * 60 + int(match[2])) * 1000 + thousandths(match[3])
    if match := _COUNT.match(text):
        scale = {"h": 3_600_000, "min": 60_000, "s": 1000, "ms": 1}[match[3] or "s"]
        digits = match[2] or ""
        return int(match[1]) * scale + (int(digits) * scale // 10 ** len(digits) if digits else 0)
    return None


def clock(ms: int) -> str:
    """Milliseconds as the full clock value DAISY books use: 0:01:02.345."""
    ms = max(0, int(ms))
    return f"{ms // 3_600_000}:{ms // 60_000 % 60:02d}:{ms // 1000 % 60:02d}.{ms % 1000:03d}"
