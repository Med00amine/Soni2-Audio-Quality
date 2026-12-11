"""The whole journey through the website's own addresses: send, test, correct, undo, take away."""

import io
import time
import zipfile

from conftest import CUTS, TEXTS, daisy3, daisy202, epub3, tone


def wait(client, key):
    for _ in range(600):
        status = client.get(f"/api/books/{key}/status").json()
        if not status["working"]:
            return status
        time.sleep(.05)
    raise AssertionError("no termina")


def send(client, files: dict[str, bytes]):
    key = client.post("/api/books", json={"name": "prueba"}).json()["id"]
    for path, content in files.items():
        assert client.put(f"/api/books/{key}/files", params={"path": path}, content=content).status_code == 200
    assert client.post(f"/api/books/{key}/start").status_code == 200
    wait(client, key)
    return key, client.get(f"/api/books/{key}").json()


def zipped(files: dict[str, bytes], folder="") -> bytes:
    box = io.BytesIO()
    with zipfile.ZipFile(box, "w") as archive:
        for path, content in files.items():
            archive.writestr(folder + path, content)
    return box.getvalue()


def taken(client, key) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(client.get(f"/api/books/{key}/download").content)) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def rules(view):
    return set(view["result"]["counts"])


def errors(client, view):
    catalogue = client.get("/api/catalogue").json()["rules"]
    return {rule for rule in rules(view) if catalogue[rule]["severity"] == "error"}


def test_good_book_has_no_errors(client):
    _key, view = send(client, daisy3())
    # Only the running totals of this little book are left for the correction to write.
    assert errors(client, view) <= {"time_totals"}, view["result"]["issues"]
    assert view["result"]["totals"]["units"] == 3


def test_folder_zip_and_zip_inside_a_folder_are_the_same(client):
    book = daisy3()
    views = [send(client, {f"entrega/{path}": content for path, content in book.items()}),
             send(client, {"libro.zip": zipped(book)}), send(client, {"carpeta/libro.zip": zipped(book, "dentro/")})]
    assert len({str(sorted(view["result"]["counts"].items())) for _key, view in views}) == 1


def test_automatic_correction_and_undo(client):
    book = daisy3(wrong=True)
    key, view = send(client, book)
    assert {"data_uid", "time_totals", "nav_counts"} <= rules(view)
    client.post(f"/api/books/{key}/correct", json={"audio": True})
    assert not wait(client, key)["error"]
    after = client.get(f"/api/books/{key}").json()
    assert not errors(client, after), after["result"]["issues"]
    assert not after["result"]["plan"]
    assert b'name="dtb:generator"' in taken(client, key)["libro.ncx"]
    while after["history"]:
        after = client.post(f"/api/books/{key}/undo").json()
    assert taken(client, key) == book


def test_every_correction_by_hand(client):
    book = daisy3()
    key, _view = send(client, book)
    units = client.get(f"/api/books/{key}/sections/0").json()
    assert [unit["text"] for unit in units] == list(TEXTS)
    middle = units[1]["clips"][0]
    view = client.post(f"/api/books/{key}/clip", json={"index": middle["index"], "begin": 4200, "end": 7700}).json()
    units = client.get(f"/api/books/{key}/sections/0").json()
    assert [(unit["clips"][0]["begin"], unit["clips"][0]["end"]) for unit in units] == [(0, 4200), (4200, 7700), (7700, CUTS[2][1])]
    client.post(f"/api/books/{key}/text", json={"unit": 0, "text": "Título <nuevo> & otro"})
    structure = client.get(f"/api/books/{key}/structure").json()
    assert structure["nav"][0]["title"] == "Título <nuevo> & otro"  # the index follows its heading
    client.post(f"/api/books/{key}/label", json={"index": 0, "text": "Uno"})
    view = client.post(f"/api/books/{key}/fields", json={"fields": {"dc:Creator": "Alguien", "dtb:narrator": "Voz"}}).json()
    assert view["result"]["fields"]["dc:Creator"] == "Alguien" and view["result"]["fields"]["dtb:narrator"] == "Voz"
    assert "file_dtd" not in rules(view), view["result"]["issues"]
    view = client.post(f"/api/books/{key}/marks", json={"unit": 1, "kind": "missing", "note": "falta «no»"}).json()
    assert view["marks"][0]["begin"] == 4200
    view = client.post(f"/api/books/{key}/text", json={"unit": 1, "text": "Otra frase."}).json()
    assert view["marks"][0]["text"] == "Otra frase."
    client.post(f"/api/books/{key}/undo")
    assert "falta «no»" in client.get(f"/api/books/{key}/report").text
    view = client.delete(f"/api/books/{key}/marks/{view['marks'][0]['id']}").json()
    assert not view["marks"] and len(view["history"]) == 4
    for _ in range(4):
        client.post(f"/api/books/{key}/undo")
    assert taken(client, key) == book


def test_impossible_corrections_change_nothing(client):
    book = daisy3()
    key, _view = send(client, book)
    for path, body in (("clip", {"index": 1, "begin": 5000, "end": 4000}), ("clip", {"index": 2, "begin": 7750, "end": 99000}),
                       ("clip", {"index": 99, "begin": 0, "end": 10}), ("text", {"unit": 1, "text": "  "}),
                       ("label", {"index": 9, "text": "x"}), ("fields", {"fields": {"dc:Inventado": "x"}}),
                       ("marks", {"unit": 99, "kind": "missing"}), ("gap", {})):
        answer = client.post(f"/api/books/{key}/{path}", json=body)
        assert answer.status_code == 422 and answer.json()["detail"], (path, body)
    assert taken(client, key) == book


def test_voice_left_out_is_found_and_put_back(client):
    key, view = send(client, daisy3(cuts=(CUTS[0], (4250, 5500), CUTS[2])))
    gap = next(issue for issue in view["result"]["issues"] if issue["rule"] == "time_gap_voice")
    view = client.post(f"/api/books/{key}/gap", json={"previous": gap["data"]["previous"], "following": gap["data"]["next"]}).json()
    assert "time_gap_voice" not in rules(view)
    assert client.get(f"/api/books/{key}/sections/0").json()[1]["clips"][0]["end"] == 7750


def test_other_formats(client):
    for files, kind in ((daisy202(), "daisy202"), (epub3(), "epub3")):
        key, view = send(client, files)
        result = view["result"]
        assert result["format"] == kind and result["title"] == "Libro de prueba"
        assert result["totals"]["units"] == 3 and abs(result["totals"]["ms"] - 12000) < 5
        assert not errors(client, view), result["issues"]
        assert [unit["text"] for unit in client.get(f"/api/books/{key}/sections/0").json()] == list(TEXTS)
        assert len(client.get(f"/api/books/{key}/structure").json()["nav"]) == 1
        # They are tested but not rewritten.
        answer = client.post(f"/api/books/{key}/clip", json={"index": 1, "begin": 4200, "end": 7700})
        assert answer.status_code == 422, answer.text
        client.post(f"/api/books/{key}/correct", json={"audio": True})
        wait(client, key)
        assert taken(client, key) == files


def test_folder_of_audio(client):
    files = {"01 uno.mp3": tone(("s", 1), ("v", 2), ("s", 1)), "02.mp3": tone(("s", 6)), "03.mp3": b"no es audio"}
    key, view = send(client, files)
    assert view["result"]["format"] == "audio"
    assert {"file_no_package", "sync_silent", "sound_damaged"} <= rules(view), rules(view)
    assert client.get(f"/api/books/{key}/strip").json()["ms"] > 9000


def test_things_that_are_not_books(client):
    for files in ({"foto.jpg": b"x"}, {"roto.zip": b"PK no"}, {"vacio.zip": zipped({})}):
        key, view = send(client, files)
        assert view["error"] and not view["result"], files.keys()


def test_listening(client):
    key, _view = send(client, daisy3())
    part = client.get(f"/api/books/{key}/audio", params={"path": "a1.mp3"}, headers={"Range": "bytes=100-199"})
    assert part.status_code == 206 and len(part.content) == 100
    for path in ("libro.xml", "../state.json", "C:/Windows/win.ini", "nada.mp3"):
        assert client.get(f"/api/books/{key}/audio", params={"path": path}).status_code == 404
    wave = client.get(f"/api/books/{key}/wave", params={"audio": "a1.mp3", "begin": 0, "end": 4000}).json()
    assert max(wave["shape"][:100]) < .1 < max(wave["shape"][200:])


def test_variable_audio_is_heard_from_an_exact_copy(client):
    book = daisy3()
    # Two bitrates one after the other, as a variable encoder leaves them.
    book["a1.mp3"] = tone(("s", 1), ("v", 3), ("s", .5), ("v", 1.5), kbps=64) + tone(("v", 1.5), ("s", .5), ("v", 3), ("s", 1), kbps=128)
    key, view = send(client, book)
    assert "sound_variable" in rules(view)
    heard = client.get(f"/api/books/{key}/audio", params={"path": "a1.mp3"})
    assert heard.headers["content-type"] == "audio/wav" and heard.content[:4] == b"RIFF"
    assert taken(client, key) == book  # the copy is not part of the book


def test_the_door(client):
    key = client.post("/api/books", json={"name": "x"}).json()["id"]
    for path in ("../fuera.txt", "/etc/x", "C:/x.txt", "a/../../x"):
        answer = client.put(f"/api/books/{key}/files", params={"path": path}, content=b"x")
        assert answer.status_code == 422, path
    assert client.post("/api/books", json={"name": "x"}, headers={"Origin": "https://otro.example"}).status_code == 403
    assert client.get("/api/books", headers={"Host": "otro.example"}).status_code == 400
    assert client.delete(f"/api/books/{key}").status_code == 200
    assert client.get(f"/api/books/{key}").status_code == 404
