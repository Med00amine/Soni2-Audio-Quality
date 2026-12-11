"""The website: it receives a book, runs it through the tests, and serves what they found.

    python -m audio_quality.server [--open]

It listens only on this computer unless AUDIO_QUALITY_HOST says otherwise. There are no
accounts: before opening it to a network, put it behind something that asks
who is coming in, and name the site in AUDIO_QUALITY_SITES.
"""

from __future__ import annotations

import mimetypes
import os
import re
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import Body, Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import __version__, fixes, intake, report
from .store import Busy, Session, Store, catalogue

ROOT = Path(__file__).resolve().parents[1]
SITES = [name.strip() for name in os.environ.get("AUDIO_QUALITY_SITES", "localhost,127.0.0.1").split(",") if name.strip()]
AUDIO_TYPES = {".mp3": "audio/mpeg", ".wav": "audio/wav", ".m4a": "audio/mp4", ".mp4": "audio/mp4",
               ".aac": "audio/aac", ".ogg": "audio/ogg", ".opus": "audio/ogg", ".flac": "audio/flac"}
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("font/woff2", ".woff2")

store = Store(Path(os.environ.get("AUDIO_QUALITY_DATA", ROOT / "data")))
app = FastAPI(title="Soni2 Audio Quality", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=SITES)


@app.middleware("http")
async def same_site(request: Request, call_next):
    """Only this page may change anything: another website open in the browser cannot."""
    origin = request.headers.get("origin")
    if request.method not in {"GET", "HEAD"} and origin and urlsplit(origin).netloc != request.headers.get("host"):
        return JSONResponse({"detail": "Petición de otro sitio."}, 403)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = ("default-src 'self'; style-src 'self' 'unsafe-inline'; "
                                                   "img-src 'self' data:; frame-ancestors 'none'")
    if not request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.exception_handler(Busy)
async def busy(_request: Request, exc: Busy) -> JSONResponse:
    return JSONResponse({"detail": str(exc)}, 409)


@app.exception_handler(fixes.EditError)
@app.exception_handler(intake.IntakeError)
async def refused(_request: Request, exc: ValueError) -> JSONResponse:
    return JSONResponse({"detail": str(exc)}, 422)


def session(key: str) -> Session:
    found = store.get(key)
    if found is None:
        raise HTTPException(404, "Ese libro ya no está aquí.")
    return found


Book = Annotated[Session, Depends(session)]


@app.get("/api/catalogue")
def get_catalogue() -> dict:
    return catalogue()


@app.get("/api/books")
def books() -> list[dict]:
    return [item.summary() for item in store.all()]


@app.post("/api/books")
def create(name: Annotated[str, Body(embed=True)]) -> dict:
    return {"id": store.create(name).id}


@app.put("/api/books/{key}/files")
async def receive_file(book: Book, path: str, request: Request) -> dict:
    """One file of the book, as it is; its place in the folder comes in ``path``."""
    if book.working or book.state["books"]:
        raise HTTPException(409, "Este libro ya se ha probado.")
    name = intake.safe_relative(path)
    if name is None:
        raise HTTPException(422, f"«{path}» no es un nombre de archivo válido.")
    if intake.is_junk(name):
        return {"bytes": 0}
    target = book.files / name
    target.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    with target.open("wb") as writer:
        async for block in request.stream():
            written += len(block)
            if written > intake.MAX_BYTES:
                raise HTTPException(413, "El archivo es demasiado grande.")
            writer.write(block)
    return {"bytes": written}


@app.post("/api/books/{key}/start")
def start(book: Book) -> dict:
    if not book.state["books"]:
        book.begin(book.receive)
    return book.summary()


@app.get("/api/books/{key}")
def view(book: Book) -> dict:
    return book.view()


@app.get("/api/books/{key}/status")
def status(book: Book) -> dict:
    return book.summary()


@app.delete("/api/books/{key}")
def delete(book: Book) -> dict:
    store.delete(book)
    return {}


@app.post("/api/books/{key}/options")
def options(book: Book, chosen: Annotated[int, Body(embed=True)]) -> dict:
    """Look at another of the books that came together."""
    with book.held():
        if 0 <= chosen < len(book.state["books"]) and chosen != book.state["chosen"]:
            if book.state["history"]:
                raise fixes.EditError("Descarga o deshaz los cambios de este libro antes de pasar a otro.")
            book.state |= {"chosen": chosen, "marks": [], "first": None}
            book._book = None
    book.begin(book.check)
    return book.summary()


# ---------------------------------------------------------------- listening

@app.get("/api/books/{key}/strip")
def strip(book: Book) -> dict:
    with book.held():
        return book.strip()


@app.get("/api/books/{key}/sections/{number}")
def section(book: Book, number: int) -> list[dict]:
    with book.held():
        return book.units(number)


@app.get("/api/books/{key}/structure")
def structure(book: Book) -> dict:
    with book.held():
        return book.structure()


@app.get("/api/books/{key}/wave")
def wave(book: Book, audio: str, begin: int, end: int) -> dict:
    with book.held():
        _book, sounds = book.opened()
        if audio not in sounds:
            raise HTTPException(404, "Ese audio no está en el libro.")
        return {"shape": sounds[audio].wave(max(0, begin), end, 500), "ms": sounds[audio].ms}


@app.get("/api/books/{key}/audio")
def audio(book: Book, path: str) -> FileResponse:
    with book.held():
        file = book.audible(path)
    if file is None:
        raise HTTPException(404, "Ese audio no está en el libro.")
    return FileResponse(file, media_type=AUDIO_TYPES.get(file.suffix.lower(), "application/octet-stream"),
                        headers={"Cache-Control": "no-cache"})


# --------------------------------------------------------------- correcting

@app.post("/api/books/{key}/correct")
def correct(book: Book, audio: Annotated[bool, Body(embed=True)] = False) -> dict:
    book.begin(book.correct, audio)
    return book.summary()


@app.post("/api/books/{key}/clip")
def clip(book: Book, index: Annotated[int, Body()], begin: Annotated[int, Body()], end: Annotated[int, Body()]) -> dict:
    def work(opened, change, sounds):
        fixes.move_clip(opened, change, sounds, index, begin, end)
        fixes.times(opened, change, sounds)
    book.change("Corte movido", work)
    return book.view()


@app.post("/api/books/{key}/gap")
def gap(book: Book, previous: Annotated[int | None, Body()] = None,
        following: Annotated[int | None, Body()] = None) -> dict:
    def work(opened, change, sounds):
        fixes.include_gap(opened, change, sounds, previous, following)
        fixes.times(opened, change, sounds)
    book.change("Voz recuperada", work)
    return book.view()


@app.post("/api/books/{key}/text")
def text(book: Book, unit: Annotated[int, Body()], text: Annotated[str, Body()]) -> dict:
    book.change("Texto corregido", lambda opened, change, _sounds: fixes.set_text(opened, change, unit, text))
    return book.view()


@app.post("/api/books/{key}/label")
def label(book: Book, index: Annotated[int, Body()], text: Annotated[str, Body()]) -> dict:
    book.change("Índice corregido", lambda opened, change, _sounds: fixes.set_label(opened, change, index, text))
    return book.view()


@app.post("/api/books/{key}/fields")
def fields(book: Book, fields: Annotated[dict[str, str], Body(embed=True)]) -> dict:
    book.change("Datos del libro", lambda opened, change, _sounds: fixes.set_fields(opened, change, fields))
    return book.view()


@app.post("/api/books/{key}/undo")
def undo(book: Book) -> dict:
    book.undo()
    return book.view()


@app.post("/api/books/{key}/marks")
def mark(book: Book, unit: Annotated[int, Body()], kind: Annotated[str, Body()],
         note: Annotated[str, Body()] = "") -> dict:
    book.mark(unit, kind, note)
    return book.view()


@app.delete("/api/books/{key}/marks/{mark_id}")
def unmark(book: Book, mark_id: str) -> dict:
    book.unmark(mark_id)
    return book.view()


# ------------------------------------------------------------------- taking

def _name(book: Session) -> str:
    return re.sub(r"[^\w \-.]+", " ", book.state["name"]).strip() or "libro"


@app.get("/api/books/{key}/report")
def get_report(book: Book) -> HTMLResponse:
    if not book.state["result"]:
        raise HTTPException(404, "Todavía no hay informe.")
    return HTMLResponse(report.html(book.view()))


@app.get("/api/books/{key}/download")
def download(book: Book) -> FileResponse:
    with book.held():
        file = book.export()
    return FileResponse(file, media_type="application/zip", filename=f"{_name(book)} - corregido.zip")


app.mount("/", StaticFiles(directory=ROOT / "web", html=True), name="web")


def main() -> None:
    import sys
    import threading
    import webbrowser

    import uvicorn

    port = int(os.environ.get("AUDIO_QUALITY_PORT", "8040"))
    print(f"Soni2 Audio Quality está abierto en http://localhost:{port}  (cierra esta ventana para apagarlo)")
    if "--open" in sys.argv:
        threading.Timer(1.5, webbrowser.open, [f"http://localhost:{port}"]).start()
    uvicorn.run(app, host=os.environ.get("AUDIO_QUALITY_HOST", "127.0.0.1"), port=port, log_level="warning")


if __name__ == "__main__":
    main()
