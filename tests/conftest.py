"""Small books of each format, made here so the tests need nobody's files and no paid voice."""

import os
import subprocess
import tempfile

os.environ["AUDIO_QUALITY_DATA"] = tempfile.mkdtemp(prefix="audio-quality-tests-")

import pytest
from fastapi.testclient import TestClient

from audio_quality.server import app
from audio_quality.sound import ffmpeg


def tone(*pieces: tuple[str, float], rate: int = 22050, kbps: int = 96) -> bytes:
    """An MP3 of voice-like noise and silence: ``("v", seconds)`` and ``("s", seconds)``."""
    sources = [f"anoisesrc=d={length}:c=pink:a=0.4:r={rate}" if kind == "v" else f"anullsrc=r={rate}:cl=mono:d={length}"
               for kind, length in pieces]
    command = [ffmpeg(), "-v", "error"]
    for source in sources:
        command += ["-f", "lavfi", "-i", source]
    joined = "".join(f"[{number}:a]" for number in range(len(sources)))
    command += ["-filter_complex", f"{joined}concat=n={len(sources)}:v=0:a=1", "-ac", "1", "-ar", str(rate),
                "-b:a", f"{kbps}k", "-f", "mp3", "pipe:1"]
    return subprocess.run(command, capture_output=True, check=True).stdout


VOICE = (("s", 1), ("v", 3), ("s", .5), ("v", 3), ("s", .5), ("v", 3), ("s", 1))
# title, sentence, sentence: the edges fall in the middle of the silences
CUTS = ((0, 4250), (4250, 7750), (7750, 12000))
TEXTS = ("Capítulo uno de la prueba", "Esta es la primera frase del libro.", "Y esta otra es la segunda frase.")


def clock(ms: int) -> str:
    return f"0:00:{ms / 1000:06.3f}"


def daisy3(cuts=CUTS, wrong: bool = False) -> dict[str, bytes]:
    texts = "\n".join(f'<par id="p{n}"><text src="libro.xml#t{n}"/><audio src="a1.mp3" clipBegin="{clock(begin)}" '
                      f'clipEnd="{clock(end)}"/></par>' for n, (begin, end) in enumerate(cuts))
    uid = "PRUEBA-2" if wrong else "PRUEBA-1"
    generator = "" if wrong else '<meta name="dtb:generator" content="prueba"/>'
    files = {
        "libro.opf": f'''<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE package PUBLIC "+//ISBN 0-9673008-1-9//DTD OEB 1.2 Package//EN" "http://openebook.org/dtds/oeb-1.2/oebpkg12.dtd">
<package xmlns="http://openebook.org/namespaces/oeb-package/1.0/" unique-identifier="uid">
<metadata>
<dc-metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
<dc:Format>ANSI/NISO Z39.86-2005</dc:Format>
<dc:Title>Libro de prueba</dc:Title>
<dc:Identifier id="uid">PRUEBA-1</dc:Identifier>
<dc:Language>es-ES</dc:Language>
<dc:Publisher>Editorial</dc:Publisher>
<dc:Date>2026-01-01</dc:Date>
</dc-metadata>
<x-metadata>
<meta name="dtb:multimediaType" content="audioFullText"/>
<meta name="dtb:multimediaContent" content="audio,text"/>
<meta name="dtb:totalTime" content="{"0:59:59" if wrong else "0:00:12"}"/>
</x-metadata>
</metadata>
<manifest>
<item id="opf" href="libro.opf" media-type="text/xml"/>
<item id="ncx" href="libro.ncx" media-type="application/x-dtbncx+xml"/>
<item id="s1" href="s1.smil" media-type="application/smil"/>
<item id="texto" href="libro.xml" media-type="application/x-dtbook+xml"/>
<item id="a1" href="a1.mp3" media-type="audio/mpeg"/>
</manifest>
<spine><itemref idref="s1"/></spine>
</package>''',
        "libro.ncx": f'''<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE ncx PUBLIC "-//NISO//DTD ncx 2005-1//EN" "http://www.daisy.org/z3986/2005/ncx-2005-1.dtd">
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1" xml:lang="es">
<head>
<meta name="dtb:uid" content="{uid}"/>
<meta name="dtb:depth" content="1"/>
{generator}
<meta name="dtb:totalPageCount" content="0"/>
<meta name="dtb:maxPageNumber" content="0"/>
</head>
<docTitle><text>Libro de prueba</text></docTitle>
<navMap>
<navPoint id="n1" playOrder="1" class="h1"><navLabel><text>{TEXTS[0]}</text></navLabel><content src="s1.smil#p0"/></navPoint>
</navMap>
</ncx>''',
        "s1.smil": f'''<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE smil PUBLIC "-//NISO//DTD dtbsmil 2005-2//EN" "http://www.daisy.org/z3986/2005/dtbsmil-2005-2.dtd">
<smil xmlns="http://www.w3.org/2001/SMIL20/">
<head>
<meta name="dtb:uid" content="{uid}"/>
<meta name="dtb:generator" content="prueba"/>
<meta name="dtb:totalElapsedTime" content="0:00:00"/>
</head>
<body><seq id="base" dur="0:00:12.000">
{texts}
</seq></body>
</smil>''',
        "libro.xml": f'''<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE dtbook PUBLIC "-//NISO//DTD dtbook 2005-3//EN" "http://www.daisy.org/z3986/2005/dtbook-2005-3.dtd">
<dtbook xmlns="http://www.daisy.org/z3986/2005/dtbook/" version="2005-3" xml:lang="es">
<head><meta name="dtb:uid" content="PRUEBA-1"/><meta name="dc:Title" content="Libro de prueba"/></head>
<book><bodymatter><level1>
<h1 id="t0" smilref="s1.smil#p0">{TEXTS[0]}</h1>
<p><sent id="t1" smilref="s1.smil#p1">{TEXTS[1]}</sent> <sent id="t2" smilref="s1.smil#p2">{TEXTS[2]}</sent></p>
</level1></bodymatter></book>
</dtbook>''',
    }
    return {name: text.encode() for name, text in files.items()} | {"a1.mp3": tone(*VOICE)}


def daisy202() -> dict[str, bytes]:
    pars = "\n".join(f'<par endsync="last" id="p{n}"><text src="texto.html#t{n}" id="x{n}"/><seq><audio src="a1.mp3" '
                     f'clip-begin="npt={begin / 1000:.3f}s" clip-end="npt={end / 1000:.3f}s" id="c{n}"/></seq></par>'
                     for n, (begin, end) in enumerate(CUTS))
    files = {
        "ncc.html": f'''<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" lang="es"><head><title>Libro de prueba</title>
<meta name="dc:title" content="Libro de prueba"/><meta name="dc:identifier" content="P1"/>
<meta name="dc:format" content="Daisy 2.02"/><meta name="dc:language" content="es"/></head>
<body><h1 class="title" id="n1"><a href="s1.smil#p0">{TEXTS[0]}</a></h1></body></html>''',
        "s1.smil": f'<?xml version="1.0" encoding="utf-8"?>\n<smil><head><meta name="dc:format" content="Daisy 2.02"/></head>'
                   f'<body><seq dur="12.000s">\n{pars}\n</seq></body></smil>',
        "texto.html": '<?xml version="1.0" encoding="utf-8"?>\n<html xmlns="http://www.w3.org/1999/xhtml"><head><title>L</title></head><body>'
                      f'<h1 id="t0">{TEXTS[0]}</h1><p><span id="t1">{TEXTS[1]}</span> <span id="t2">{TEXTS[2]}</span></p></body></html>',
    }
    return {name: text.encode() for name, text in files.items()} | {"a1.mp3": tone(*VOICE)}


def epub3() -> dict[str, bytes]:
    pars = "\n".join(f'<par id="p{n}"><text src="texto.xhtml#t{n}"/><audio src="a1.mp3" clipBegin="{begin / 1000}s" '
                     f'clipEnd="{end / 1000}s"/></par>' for n, (begin, end) in enumerate(CUTS))
    files = {
        "mimetype": "application/epub+zip",
        "META-INF/container.xml": '''<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
<rootfiles><rootfile full-path="OPS/libro.opf" media-type="application/oebps-package+xml"/></rootfiles></container>''',
        "OPS/libro.opf": '''<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="uid">P1</dc:identifier><dc:title>Libro de prueba</dc:title>
<dc:language>es</dc:language><meta property="dcterms:modified">2026-01-01T00:00:00Z</meta></metadata>
<manifest><item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
<item id="t" href="texto.xhtml" media-type="application/xhtml+xml" media-overlay="mo"/>
<item id="mo" href="t.smil" media-type="application/smil+xml"/><item id="a" href="a1.mp3" media-type="audio/mpeg"/></manifest>
<spine><itemref idref="t"/></spine></package>''',
        "OPS/nav.xhtml": f'''<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"><head><title>I</title></head>
<body><nav epub:type="toc"><ol><li><a href="texto.xhtml#t0">{TEXTS[0]}</a></li></ol></nav></body></html>''',
        "OPS/t.smil": f'<?xml version="1.0"?>\n<smil xmlns="http://www.w3.org/ns/SMIL" version="3.0"><body>{pars}</body></smil>',
        "OPS/texto.xhtml": '<?xml version="1.0" encoding="utf-8"?>\n<html xmlns="http://www.w3.org/1999/xhtml"><head><title>L</title></head><body>'
                           f'<h1 id="t0">{TEXTS[0]}</h1><p><span id="t1">{TEXTS[1]}</span> <span id="t2">{TEXTS[2]}</span></p></body></html>',
    }
    return {name: text.encode() for name, text in files.items()} | {"OPS/a1.mp3": tone(*VOICE)}


@pytest.fixture(scope="session")
def client():
    with TestClient(app, base_url="http://localhost") as client:
        yield client
