"""`review`: look through a library and decide its possible duplicates.
Nothing is deleted: the copy not kept is set aside and can be put back."""

from __future__ import annotations

import hashlib
import http.client
import io
import json
import os
import shutil
import threading
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from takeout_organizer import cli, review, undo, verify
from takeout_organizer.main_processor import MainProcessor
from takeout_organizer.manifest import Manifest
from takeout_organizer.review_server import ReviewServer

needs_exiftool = pytest.mark.skipif(shutil.which("exiftool") is None,
                                    reason="ExifTool not installed")
HOLDING = review.REMOVED_DIR
EXPORT = "Takeout/Google Photos"


def _jpeg(color, size=(40, 30)) -> bytes:
    data = io.BytesIO()
    Image.new("RGB", size, color).save(data, "JPEG")
    return data.getvalue()


def _library(tmp_path) -> Path:
    """A library as a run leaves it, written by hand: two look-alikes the run
    kept both of (A and B, both in the album Trip), a third photo, a video,
    and the record of a fourth copy that was not copied."""
    dest = tmp_path / "library"
    files = {
        "2023/06/A.jpg": ("a", f"{EXPORT}/Photos from 2023/A.jpg", _jpeg((200, 30, 30)), "photo"),
        "2023/06/B.jpg": ("b", f"{EXPORT}/Trip/B.jpg", _jpeg((190, 40, 40)), "photo"),
        "2023/07/C.jpg": ("c", f"{EXPORT}/Photos from 2023/C.jpg", _jpeg((10, 90, 200)), "photo"),
        "2023/07/V.mp4": ("v", f"{EXPORT}/Photos from 2023/V.mp4", b"not really a video", "video"),
    }
    rows = []
    for target, (input_id, rel_path, data, kind) in files.items():
        path = dest / target
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        stat = path.stat()
        rows.append({
            "input_id": input_id, "zip": "takeout-001.zip", "rel_path": rel_path,
            "size": len(data), "sha256": hashlib.sha256(data).hexdigest(), "kind": kind,
            "date_chosen": "2023-06-15T14:30:45", "date_source": "sidecar",
            "dedup_role": "flag" if input_id in "ab" else "keep", "target_path": target,
            "outcome": "written", "status": "done", "output_size": stat.st_size,
            "output_mtime_ns": stat.st_mtime_ns,
            "error": "ExifTool error" if input_id == "v" else None})
    rows.append({"input_id": "a2", "zip": "takeout-001.zip", "rel_path": f"{EXPORT}/Trip/A.jpg",
                 "size": rows[0]["size"], "sha256": rows[0]["sha256"], "kind": "photo",
                 "dedup_role": "drop", "kept_input_id": "a", "outcome": "duplicate",
                 "status": "done"})
    manifest = Manifest(review.manifest_path(str(dest)))
    manifest.start_run("r1", "the export", str(dest), False, {})
    manifest.record_files("r1", rows)
    manifest.record_pairs("r1", [("a", "b", 4, "the capture times differ")])
    manifest.finish_run("r1", "completed")
    manifest.close()
    albums = dest / "Albums"
    albums.mkdir()
    (albums / "Trip.m3u8").write_text("#EXTM3U\n../2023/06/A.jpg\n../2023/06/B.jpg\n",
                                      encoding="utf-8", newline="\n")
    (albums / "Solo.m3u8").write_text("#EXTM3U\n../2023/06/B.jpg\n../2023/07/C.jpg\n",
                                      encoding="utf-8", newline="\n")
    (albums / "albums.json").write_text(json.dumps(
        {"Trip": ["2023/06/A.jpg", "2023/06/B.jpg"], "Solo": ["2023/06/B.jpg", "2023/07/C.jpg"]},
        indent=2), encoding="utf-8")
    return dest


def _tree(dest: Path) -> dict:
    """Every file outside the state folder, with its bytes."""
    return {str(p.relative_to(dest)).replace("\\", "/"): p.read_bytes()
            for p in sorted(dest.rglob("*"))
            if p.is_file() and ".takeout-organizer" not in p.parts}


def _target_of(dest: Path, input_id: str) -> str:
    manifest = Manifest(review.manifest_path(str(dest)))
    try:
        return next(row["target_path"] for row in manifest.files("r1")
                    if row["input_id"] == input_id)
    finally:
        manifest.close()


# ---- what the page shows ----------------------------------------------

def test_the_library_lists_every_file_with_where_it_came_from(tmp_path):
    state = review.Library(str(_library(tmp_path))).state()
    items = {item["p"]: item for item in state["items"]}
    assert sorted(items) == ["2023/06/A.jpg", "2023/06/B.jpg", "2023/07/C.jpg", "2023/07/V.mp4"]
    assert items["2023/06/A.jpg"]["o"] == "Photos from 2023"
    assert items["2023/06/A.jpg"]["c"] == ["Trip"]          # the identical copy not copied
    assert items["2023/06/B.jpg"]["o"] == "Trip" and items["2023/06/B.jpg"]["f"]
    assert items["2023/07/V.mp4"]["n"] == "ExifTool error" and not items["2023/07/C.jpg"]["f"]
    assert [(p["status"], p["reason"], p["distance"]) for p in state["pairs"]] == [
        ("open", "the capture times differ", 4)]


def test_a_file_deleted_since_the_run_is_shown_as_missing(tmp_path):
    dest = _library(tmp_path)
    (dest / "2023/06/B.jpg").unlink()
    library = review.Library(str(dest))
    state = library.state()
    assert {i["p"]: i["st"] for i in state["items"]}["2023/06/B.jpg"] == "missing"
    assert state["pairs"][0]["status"] == "settled"
    with pytest.raises(review.ReviewError):
        library.decide(0, "a")


# ---- deciding ---------------------------------------------------------

def test_keeping_one_sets_the_other_aside_and_deletes_nothing(tmp_path):
    dest = _library(tmp_path)
    before = _tree(dest)
    library = review.Library(str(dest))

    changed = library.decide(0, "a")

    after = _tree(dest)
    assert f"{HOLDING}/2023/06/B.jpg" in after and "2023/06/B.jpg" not in after
    assert after[f"{HOLDING}/2023/06/B.jpg"] == before["2023/06/B.jpg"]
    assert after["2023/06/A.jpg"] == before["2023/06/A.jpg"]
    assert sorted(after.values()) != [] and len(after) == len(before)
    assert changed["pairs"][0]["status"] == "decided" and changed["pairs"][0]["decision"] == "a"
    # The manifest follows the file, so verify still finds everything.
    assert _target_of(dest, "b") == f"{HOLDING}/2023/06/B.jpg"
    result = verify.check(str(dest))
    assert result.missing == [] and result.changed == []
    # Albums that listed the copy set aside list the copy kept, once.
    assert (dest / "Albums/Trip.m3u8").read_text(encoding="utf-8") == \
        "#EXTM3U\n../2023/06/A.jpg\n"
    assert (dest / "Albums/Solo.m3u8").read_text(encoding="utf-8") == \
        "#EXTM3U\n../2023/06/A.jpg\n../2023/07/C.jpg\n"
    assert json.loads((dest / "Albums/albums.json").read_text(encoding="utf-8")) == {
        "Trip": ["2023/06/A.jpg"], "Solo": ["2023/06/A.jpg", "2023/07/C.jpg"]}


def test_taking_a_decision_back_puts_everything_back(tmp_path):
    dest = _library(tmp_path)
    before = _tree(dest)
    library = review.Library(str(dest))
    library.decide(0, "b")
    assert f"{HOLDING}/2023/06/A.jpg" in _tree(dest)

    changed = library.restore(0)

    assert _tree(dest) == before
    assert not (dest / HOLDING).exists()
    assert changed["pairs"][0]["status"] == "open" and _target_of(dest, "a") == "2023/06/A.jpg"
    # And it is remembered as undecided the next time the page is opened.
    assert review.Library(str(dest)).state()["pairs"][0]["decision"] is None


def test_keeping_both_moves_nothing_and_is_remembered(tmp_path):
    dest = _library(tmp_path)
    before = _tree(dest)
    review.Library(str(dest)).decide(0, "both")
    assert _tree(dest) == before
    again = review.Library(str(dest))
    assert again.state()["pairs"][0]["status"] == "decided"
    with pytest.raises(review.ReviewError):
        again.decide(0, "a")
    again.restore(0)
    assert again.state()["pairs"][0]["status"] == "open"


def test_a_decision_is_all_or_nothing(tmp_path, monkeypatch):
    dest = _library(tmp_path)
    before = _tree(dest)
    library = review.Library(str(dest))

    def fail(*_args):
        raise OSError("the disk is full")
    monkeypatch.setattr(review, "_swap_in_albums", fail)

    with pytest.raises(review.ReviewError, match="could not be set aside"):
        library.decide(0, "a")
    assert _tree(dest) == before
    assert library.state()["pairs"][0]["status"] == "open"
    assert _target_of(dest, "b") == "2023/06/B.jpg"


def test_the_manifest_is_not_half_changed_when_a_decision_fails(tmp_path, monkeypatch):
    dest = _library(tmp_path)
    before = _tree(dest)
    library = review.Library(str(dest))

    def fail(*_args, **_fields):
        raise OSError("the manifest cannot be written")
    monkeypatch.setattr(Manifest, "decide_pair", fail)

    with pytest.raises(review.ReviewError, match="could not be set aside"):
        library.decide(0, "a")
    monkeypatch.undo()
    assert _tree(dest) == before
    assert _target_of(dest, "b") == "2023/06/B.jpg"
    assert review.Library(str(dest)).state()["pairs"][0]["status"] == "open"


@pytest.mark.parametrize("path", ["../outside.jpg", "2023/../../outside.jpg", "/outside.jpg",
                                  "C:/outside.jpg", "2023\\06\\B.jpg"])
def test_a_manifest_that_names_a_place_outside_the_library_moves_nothing(tmp_path, path):
    dest = _library(tmp_path)
    outside = tmp_path / "outside.jpg"
    outside.write_bytes(b"not the library's")
    manifest = Manifest(review.manifest_path(str(dest)))
    manifest.update_file("r1", "b", target_path=path)
    manifest.close()
    before = _tree(dest)
    library = review.Library(str(dest))
    library.items[1].state = "ok"     # as if the file were found there

    with pytest.raises(review.ReviewError):
        library.decide(0, "a")
    assert _tree(dest) == before and outside.read_bytes() == b"not the library's"
    assert not (dest / HOLDING).exists()


def test_a_copy_set_aside_never_replaces_a_file(tmp_path):
    dest = _library(tmp_path)
    taken = dest / HOLDING / "2023/06/B.jpg"
    taken.parent.mkdir(parents=True)
    taken.write_bytes(b"something of the user's")
    review.Library(str(dest)).decide(0, "a")
    assert taken.read_bytes() == b"something of the user's"
    assert (dest / HOLDING / "2023/06/B_1.jpg").is_file()


def test_putting_back_refuses_when_the_place_is_taken(tmp_path):
    dest = _library(tmp_path)
    library = review.Library(str(dest))
    library.decide(0, "a")
    (dest / "2023/06/B.jpg").write_bytes(b"a new photo with the old name")
    with pytest.raises(review.ReviewError, match="taken by another file"):
        library.restore(0)
    assert (dest / "2023/06/B.jpg").read_bytes() == b"a new photo with the old name"
    assert (dest / HOLDING / "2023/06/B.jpg").is_file()


def test_the_files_next_to_a_photo_move_with_it(tmp_path):
    dest = _library(tmp_path)
    (dest / "2023/06/B.jpg.xmp").write_text("<x/>", encoding="utf-8")
    library = review.Library(str(dest))
    library.decide(0, "a")
    assert (dest / HOLDING / "2023/06/B.jpg.xmp").is_file()
    assert not (dest / "2023/06/B.jpg.xmp").exists()
    library.restore(0)
    assert (dest / "2023/06/B.jpg.xmp").read_text(encoding="utf-8") == "<x/>"


def test_verify_and_undo_after_the_holding_folder_is_emptied(tmp_path):
    dest = _library(tmp_path)
    review.Library(str(dest)).decide(0, "a")
    # Undo of the run would remove the copy set aside too: the run wrote it.
    plan, _reason = undo.plan(str(dest))
    assert str(dest / HOLDING / "2023" / "06" / "B.jpg") in plan.files
    # Emptying the holding folder is the user's to do, and no problem later.
    shutil.rmtree(dest / HOLDING)
    result = verify.check(str(dest))
    assert result.missing == [] and result.checked == 3
    state = review.Library(str(dest)).state()
    assert state["pairs"][0]["status"] == "decided"


def test_choices_are_read_without_changing_an_older_manifest(tmp_path):
    dest = _library(tmp_path)
    assert review.set_aside_contents(str(dest)) == {}
    assert review.set_aside_contents(str(tmp_path / "nothing here")) == {}
    library = review.Library(str(dest))
    library.decide(0, "a")
    a, b = (dest / "2023/06/A.jpg").read_bytes(), (dest / HOLDING / "2023/06/B.jpg").read_bytes()
    assert review.set_aside_contents(str(dest)) == {
        (len(b), hashlib.sha256(b).hexdigest()): (len(a), hashlib.sha256(a).hexdigest())}


def test_pairs_of_a_run_by_an_older_version_come_from_its_duplicates_list(tmp_path):
    dest = _library(tmp_path)
    manifest = Manifest(review.manifest_path(str(dest)))
    manifest.db.execute("DELETE FROM pairs")
    manifest.db.commit()
    manifest.close()
    (dest / ".takeout-organizer" / "duplicates.md").write_text(
        "# Duplicate report\n\nMode: `perceptual`\n\n"
        "## Removed duplicates (kept the best copy)\n\n| Dropped | Kept instead |\n|---|---|\n"
        f"| {EXPORT}/Trip/A.jpg | {EXPORT}/Photos from 2023/A.jpg |\n"
        "\n## Possible duplicates (kept both, review these)\n\n"
        "| File A | File B | Visual distance | Why both were kept |\n|---|---|---|---|\n"
        "| Photos from 2023\\A.jpg | Trip\\B.jpg | 7 | shapes differ |\n"
        "| not a file of this run | nor this | 3 | x |\n", encoding="utf-8")

    library = review.Library(str(dest))

    assert library.imported == 1
    assert [(p["a"], p["b"], p["distance"], p["reason"]) for p in library.state()["pairs"]] == [
        (0, 1, 7, "shapes differ")]
    # Read once: the next opening finds them in the manifest.
    assert review.Library(str(dest)).imported == 0


# ---- a real run -------------------------------------------------------

def _blocky(seed: int, quality: int) -> bytes:
    image = Image.new("RGB", (64, 64))
    for x in range(0, 64, 8):
        for y in range(0, 64, 8):
            value = (x * 7 + y * 13 + seed * 31) % 256
            image.paste((value, (value * 3) % 256, 255 - value), (x, y, x + 8, y + 8))
    data = io.BytesIO()
    image.save(data, "JPEG", quality=quality)
    return data.getvalue()


def _sidecar(title: str, stamp: int) -> str:
    return json.dumps({"title": title, "photoTakenTime": {"timestamp": str(stamp)}})


def _export(tmp_path) -> Path:
    """Two frames that look the same and were taken a minute apart, and a
    third photo."""
    src = tmp_path / "src"
    src.mkdir()
    with zipfile.ZipFile(src / "takeout-001.zip", "w") as zf:
        folder = f"{EXPORT}/Photos from 2023"
        zf.writestr(f"{folder}/A.jpg", _blocky(1, 92))
        zf.writestr(f"{folder}/A.jpg.supplemental-metadata.json", _sidecar("A.jpg", 1686839445))
        zf.writestr(f"{folder}/B.jpg", _blocky(1, 70))
        zf.writestr(f"{folder}/B.jpg.supplemental-metadata.json", _sidecar("B.jpg", 1686839505))
        zf.writestr(f"{folder}/C.jpg", _blocky(5, 92))
        zf.writestr(f"{folder}/C.jpg.supplemental-metadata.json", _sidecar("C.jpg", 1686839445))
    return src


def _photos(dest: Path) -> list:
    return sorted(str(p.relative_to(dest)).replace("\\", "/") for p in dest.rglob("*.jpg")
                  if ".takeout-organizer" not in p.parts)


@needs_exiftool
def test_a_run_records_its_possible_duplicates_and_a_later_run_respects_the_choice(tmp_path):
    src, dest = _export(tmp_path), tmp_path / "out"
    first = MainProcessor(str(src), str(dest), time_zone="+00:00")
    assert first.run()
    assert _photos(dest) == ["2023/06/A.jpg", "2023/06/B.jpg", "2023/06/C.jpg"]

    library = review.Library(str(dest))
    pairs = library.state()["pairs"]
    assert len(pairs) == 1 and pairs[0]["status"] == "open"
    names = {library.items[pairs[0]["a"]].path, library.items[pairs[0]["b"]].path}
    assert names == {"2023/06/A.jpg", "2023/06/B.jpg"}
    keep = "a" if library.items[pairs[0]["a"]].path.endswith("A.jpg") else "b"
    library.decide(0, keep)
    assert _photos(dest) == ["2023/06/A.jpg", "2023/06/C.jpg", f"{HOLDING}/2023/06/B.jpg"]

    # The user empties the holding folder; the same export is run again.
    shutil.rmtree(dest / HOLDING)
    second = MainProcessor(str(src), str(dest), time_zone="+00:00")
    assert second.run()
    assert _photos(dest) == ["2023/06/A.jpg", "2023/06/C.jpg"]
    summary = second.summary
    assert summary["balanced"] and summary["written"] == 0 and summary["duplicates"] == 1


# ---- the page's server ------------------------------------------------

class _Served:
    def __init__(self, dest: Path):
        self.library = review.Library(str(dest))
        self.server = ReviewServer(self.library)
        self.thread = threading.Thread(target=self.server.serve, daemon=True)
        self.thread.start()

    def ask(self, method: str, path: str, body=None, headers=None, token=True):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=10)
        sent = dict(headers or {})
        data = None
        if body is not None:
            data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
            sent.setdefault("Content-Type", "application/json")
        full = (f"/{self.server.token}/" if token else "/") + path
        try:
            connection.request(method, full, body=data, headers=sent)
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            connection.close()

    def close(self):
        self.server.stop()
        self.thread.join(timeout=10)


@pytest.fixture
def served(tmp_path):
    page = _Served(_library(tmp_path))
    yield page
    page.close()


def test_the_page_and_its_data_are_served_with_the_token(served):
    status, headers, body = served.ask("GET", "")
    assert status == 200 and headers["Content-Type"].startswith("text/html")
    assert b"Takeout Organizer review" in body
    assert "default-src 'none'" in headers["Content-Security-Policy"]
    assert headers["X-Content-Type-Options"] == "nosniff"
    # Nothing is loaded from anywhere else.
    assert b"http://" not in body and b"https://" not in body and b"//cdn" not in body
    status, headers, body = served.ask("GET", "api/state")
    assert status == 200 and headers["Cache-Control"] == "no-store"
    assert len(json.loads(body)["items"]) == 4


@pytest.mark.parametrize("path", ["", "api/state", "thumb/0", "file/0"])
def test_nothing_is_served_without_the_token(served, path):
    status, _headers, body = served.ask("GET", path, token=False)
    assert status == 404 and b"items" not in body
    status, _headers, _body = served.ask("GET", "x/" + path, token=False)
    assert status == 404


def test_requests_under_another_name_or_from_another_page_are_refused(served):
    assert served.ask("GET", "api/state", headers={"Host": "evil.example"})[0] == 403
    assert served.ask("GET", "api/state",
                      headers={"Host": f"evil.example:{served.server.port}"})[0] == 403
    assert served.ask("POST", "api/decide", {"pair": 0, "keep": "a"},
                      headers={"Origin": "https://evil.example"})[0] == 403
    assert served.ask("POST", "api/decide", {"pair": 0, "keep": "a"},
                      headers={"Origin": "null"})[0] == 403
    # Nothing was moved by any of them.
    assert served.library.state()["pairs"][0]["status"] == "open"
    own = f"http://127.0.0.1:{served.server.port}"
    assert served.ask("GET", "api/state", headers={"Origin": own})[0] == 200


def test_a_photo_is_served_as_a_small_upright_jpeg(served):
    status, headers, body = served.ask("GET", "thumb/0")
    assert status == 200 and headers["Content-Type"] == "image/jpeg"
    assert Image.open(io.BytesIO(body)).size == (40, 30)
    assert json.loads(served.ask("GET", "api/info/0")[2]) == {"i": 0, "width": 40, "height": 30}
    # A video has no picture; its file is served in parts for the player.
    assert served.ask("GET", "thumb/3")[0] == 404
    status, headers, body = served.ask("GET", "file/3", headers={"Range": "bytes=4-9"})
    assert status == 206 and body == b"really" and headers["Content-Range"] == "bytes 4-9/18"
    assert served.ask("GET", "file/3", headers={"Range": "bytes=99-"})[0] == 416


@pytest.mark.parametrize("path", [
    "file/99", "file/-1", "file/0/../../manifest.db", "file/..%2f..%2fmanifest.db",
    "thumb/abc", "view/1e3", "file/", "../.takeout-organizer/manifest.db", "api/other"])
def test_only_listed_files_are_served(served, path):
    status, _headers, body = served.ask("GET", path)
    assert status == 404 and b"SQLite" not in body


def test_a_file_that_went_away_is_not_found(served):
    os.remove(Path(served.library.dest) / "2023/07/V.mp4")
    assert served.ask("GET", "file/3")[0] == 404
    os.remove(Path(served.library.dest) / "2023/07/C.jpg")
    assert served.ask("GET", "thumb/2")[0] == 404
    assert served.ask("GET", "api/info/2")[2] == b'{"i": 2, "width": 0, "height": 0}'
    # The server still answers.
    assert served.ask("GET", "api/state")[0] == 200


def test_deeply_nested_json_is_refused(served):
    assert served.ask("POST", "api/decide", b"[" * 30000)[0] == 400
    assert served.ask("GET", "api/state")[0] == 200


def test_deciding_and_taking_back_through_the_page(served):
    dest = Path(served.library.dest)
    status, _headers, body = served.ask("POST", "api/decide", {"pair": 0, "keep": "a"})
    assert status == 200 and json.loads(body)["pairs"][0]["status"] == "decided"
    assert (dest / HOLDING / "2023/06/B.jpg").is_file()
    # A second decision on the same pair is refused, with the reason.
    status, _headers, body = served.ask("POST", "api/decide", {"pair": 0, "keep": "b"})
    assert status == 409 and "already decided" in json.loads(body)["error"]
    status, _headers, body = served.ask("POST", "api/restore", {"pair": 0})
    assert status == 200 and (dest / "2023/06/B.jpg").is_file()
    assert not (dest / HOLDING).exists()


@pytest.mark.parametrize("body,headers,expected", [
    (b"pair=0&keep=a", {"Content-Type": "application/x-www-form-urlencoded"}, 415),
    (b"pair=0&keep=a", {"Content-Type": "text/plain"}, 415),
    (b"not json", None, 400),
    (b"[1, 2]", None, 400),
    ({"pair": "0", "keep": "a"}, None, 409),
    ({"pair": True, "keep": "a"}, None, 409),
    ({"pair": 5, "keep": "a"}, None, 409),
    ({"pair": 0, "keep": "delete"}, None, 409),
])
def test_a_request_that_is_not_the_pages_moves_nothing(served, body, headers, expected):
    assert served.ask("POST", "api/decide", body, headers=headers)[0] == expected
    assert served.library.state()["pairs"][0]["status"] == "open"
    assert (Path(served.library.dest) / "2023/06/B.jpg").is_file()


def test_the_finish_button_stops_the_server(tmp_path):
    page = _Served(_library(tmp_path))
    try:
        assert page.ask("POST", "api/stop", {})[0] == 200
        page.thread.join(timeout=10)
        assert not page.thread.is_alive()
    finally:
        page.close()


def test_the_server_listens_on_this_computer_only(served):
    assert served.server.httpd.server_address[0] == "127.0.0.1"
    assert served.server.url.startswith(f"http://127.0.0.1:{served.server.port}/")
    assert len(served.server.token) >= 32


# ---- the command ------------------------------------------------------

def test_review_needs_a_library(tmp_path, capsys):
    assert cli.main(["review", "--dest", str(tmp_path), "--no-browser"]) == 2
    assert "No library made by this tool" in capsys.readouterr().err


def test_review_waits_for_a_run_that_is_using_the_library(tmp_path, capsys, monkeypatch):
    dest = _library(tmp_path)
    monkeypatch.setattr("takeout_organizer.runguard.RunLock.acquire",
                        lambda self: "started 14:02, process 4182")
    assert cli.main(["review", "--dest", str(dest), "--no-browser"]) == 2
    assert "A run is using" in capsys.readouterr().err


def test_review_serves_until_stopped_and_frees_the_library(tmp_path, capsys, monkeypatch):
    dest = _library(tmp_path)
    started = {}

    def serve(self):
        started["url"] = self.url
        self.httpd.server_close()
    monkeypatch.setattr(ReviewServer, "serve", serve)
    assert cli.main(["review", "--dest", str(dest), "--no-browser"]) == 0
    out = capsys.readouterr().out
    assert "4 files" in out and "1 possible duplicate to decide" in out
    assert started["url"] in out and "Nothing is deleted" in out
    assert not os.path.exists(dest / ".takeout-organizer" / "lock")


def test_a_manifest_of_the_version_before_gets_its_pairs_table(tmp_path):
    dest = _library(tmp_path)
    path = review.manifest_path(str(dest))
    manifest = Manifest(path)
    manifest.db.execute("DROP TABLE pairs")
    manifest.db.execute("INSERT OR REPLACE INTO meta VALUES ('schema_version', '4')")
    manifest.db.commit()
    manifest.close()

    library = review.Library(str(dest))

    assert library.state()["pairs"] == [] and len(library.items) == 4
    manifest = Manifest(path)
    try:
        assert manifest.db.execute(
            "SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0] == "5"
        assert manifest.pairs() == []
    finally:
        manifest.close()


# ---- the text log and the copies of the manifest ------------------------

def _log_lines(dest: Path) -> list:
    path = Path(review.moves_log_path(str(dest)))
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _backups(dest: Path) -> list:
    folder = dest / ".takeout-organizer" / review.BACKUPS_DIR
    return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []


def test_every_move_is_written_to_a_text_log(tmp_path):
    dest = _library(tmp_path)
    data = (dest / "2023/06/B.jpg").read_bytes()
    library = review.Library(str(dest))

    library.decide(0, "a")
    library.restore(0)

    aside, back = _log_lines(dest)
    assert aside["action"] == "set-aside" and back["action"] == "put-back"
    assert (aside["from"], aside["to"]) == ("2023/06/B.jpg", f"{HOLDING}/2023/06/B.jpg")
    assert (back["from"], back["to"]) == (f"{HOLDING}/2023/06/B.jpg", "2023/06/B.jpg")
    for line in (aside, back):
        assert line["size"] == len(data)
        assert line["sha256"] == hashlib.sha256(data).hexdigest()
        assert line["time"][:2] == "20"


def test_keeping_both_writes_nothing_to_the_log(tmp_path):
    dest = _library(tmp_path)
    review.Library(str(dest)).decide(0, "both")
    assert _log_lines(dest) == []


def test_the_log_says_when_a_move_was_taken_back(tmp_path, monkeypatch):
    dest = _library(tmp_path)
    before = _tree(dest)
    library = review.Library(str(dest))

    def fail(*_args, **_kwargs):
        raise OSError("the share went away")
    monkeypatch.setattr(review.Library, "_save", fail)

    with pytest.raises(review.ReviewError, match="could not be set aside"):
        library.decide(0, "a")
    assert _tree(dest) == before
    aside, back = _log_lines(dest)
    assert (aside["action"], back["action"]) == ("set-aside", "taken-back")
    assert (back["from"], back["to"]) == (aside["to"], aside["from"])


def test_nothing_is_moved_when_the_log_cannot_be_written(tmp_path, monkeypatch):
    dest = _library(tmp_path)
    before = _tree(dest)
    library = review.Library(str(dest))

    def fail(*_args):
        raise OSError("the disk is full")
    monkeypatch.setattr(review, "_log_moves", fail)

    with pytest.raises(review.ReviewError, match="could not be set aside"):
        library.decide(0, "a")
    assert _tree(dest) == before
    assert library.state()["pairs"][0]["status"] == "open"
    assert _target_of(dest, "b") == "2023/06/B.jpg"


def test_the_manifest_is_copied_aside_before_a_review(tmp_path):
    dest = _library(tmp_path)

    first = review.backup_manifest(str(dest))

    assert first and Path(first).parent.name == review.BACKUPS_DIR
    copy = Manifest(first)
    try:
        assert len(copy.files("r1")) == 5 and len(copy.pairs()) == 1
    finally:
        copy.close()
    # The same record is not saved twice; a changed one is.
    assert review.backup_manifest(str(dest)) is None
    review.Library(str(dest)).decide(0, "a")
    second = review.backup_manifest(str(dest))
    assert second and second != first and len(_backups(dest)) == 2


def test_only_the_newest_copies_of_the_manifest_are_kept(tmp_path):
    dest = _library(tmp_path)
    folder = dest / ".takeout-organizer" / review.BACKUPS_DIR
    folder.mkdir()
    for day in range(1, 5):
        (folder / f"manifest-2020010{day}-120000.db").write_bytes(b"older copy %d" % day)
    (folder / "notes.txt").write_text("not a copy", encoding="utf-8")

    made = review.backup_manifest(str(dest), kept=3)

    assert _backups(dest) == ["manifest-20200103-120000.db", "manifest-20200104-120000.db",
                              Path(made).name, "notes.txt"]


def test_a_manifest_that_cannot_be_read_stops_the_review(tmp_path, capsys):
    dest = _library(tmp_path)
    saved = review.backup_manifest(str(dest))
    Path(review.manifest_path(str(dest))).write_bytes(b"this is not a database " * 400)
    before = _tree(dest)

    assert cli.main(["review", "--dest", str(dest), "--no-browser"]) == 2

    err = capsys.readouterr().err
    assert "could not start" in err and Path(saved).name in err
    assert _backups(dest) == [Path(saved).name] and _tree(dest) == before
    assert not os.path.exists(dest / ".takeout-organizer" / "lock")


def test_review_says_where_the_copy_and_the_log_are(tmp_path, capsys, monkeypatch):
    dest = _library(tmp_path)
    monkeypatch.setattr(ReviewServer, "serve", lambda self: self.httpd.server_close())

    assert cli.main(["review", "--dest", str(dest), "--no-browser"]) == 0

    out = capsys.readouterr().out
    assert _backups(dest)[0] in out and review.MOVES_LOG in out


def test_a_review_leaves_the_manifest_as_one_file(tmp_path):
    dest = _library(tmp_path)
    library = review.Library(str(dest))
    library.decide(0, "a")
    assert verify.check(str(dest)).missing == []

    state = dest / ".takeout-organizer"
    assert sorted(p.name for p in state.iterdir() if p.name.startswith("manifest.db")) == \
        ["manifest.db"]
    manifest = Manifest(review.manifest_path(str(dest)), journal="DELETE")
    try:
        assert manifest.db.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
    finally:
        manifest.close()


def test_a_manifest_takes_only_the_journal_modes_it_knows(tmp_path):
    with pytest.raises(ValueError):
        Manifest(str(tmp_path / "manifest.db"), journal="OFF; DROP TABLE files")
