"""A photo or video too large for a Takeout part is delivered as a part of its
own: a plain file named after the photo with the part number added
(VID-002.mp4). It is read with the ZIPs and filed under its real name."""

from __future__ import annotations

import hashlib
import io
import json
import logging
import shutil
import struct
import zipfile

import pytest
from PIL import Image

from takeout_organizer import preflight
from takeout_organizer.file_processor import FileProcessor
from takeout_organizer.main_processor import MainProcessor
from takeout_organizer.metadata_handler import MetadataHandler
from takeout_organizer.parts import find_lone_parts

needs_exiftool = pytest.mark.skipif(shutil.which("exiftool") is None,
                                    reason="ExifTool not installed")
SERIES = "takeout-20261001T120000Z"
YEAR = "Takeout/Google Photos/Photos from 2023"
ALBUM = "Takeout/Google Photos/Summer"


def _jpeg(color=(10, 20, 30)) -> bytes:
    data = io.BytesIO()
    Image.new("RGB", (8, 8), color).save(data, "JPEG")
    return data.getvalue()


def _mp4(filler: int = 0) -> bytes:
    """The smallest QuickTime file ExifTool will write to: ftyp plus moov/mvhd."""
    def box(kind: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", 8 + len(payload)) + kind + payload

    matrix = struct.pack(">9I", 0x10000, 0, 0, 0, 0x10000, 0, 0, 0, 0x40000000)
    mvhd = box(b"mvhd", bytes(12) + struct.pack(">IIIH", 1000, 0, 0x10000, 0x100)
               + bytes(10) + matrix + bytes(24) + struct.pack(">I", 2))
    return (box(b"ftyp", b"isom\0\0\x02\0isommp41") + box(b"moov", mvhd)
            + box(b"free", bytes(filler)))


def _sidecar(title: str) -> str:
    return json.dumps({"title": title, "photoTakenTime": {"timestamp": "1686839445"}})


def _part(folder, number: int, files: dict, series: str = SERIES) -> None:
    with zipfile.ZipFile(folder / f"{series}-{number:03d}.zip", "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)


def _export(tmp_path, sidecar_in=(YEAR,)):
    """Parts 001 and 003 as ZIPs, and part 002 as the video VID.mp4 alone."""
    src = tmp_path / "src"
    src.mkdir()
    first = {f"{YEAR}/IMG.jpg": _jpeg(), f"{YEAR}/IMG.jpg.json": _sidecar("IMG.jpg")}
    for folder in sidecar_in:
        first[f"{folder}/VID.mp4.supplemental-metadata.json"] = _sidecar("VID.mp4")
    _part(src, 1, first)
    _part(src, 3, {f"{YEAR}/LAST.jpg": _jpeg((200, 0, 0)),
                   f"{YEAR}/LAST.jpg.json": _sidecar("LAST.jpg")})
    (src / "VID-002.mp4").write_bytes(_mp4())
    return src


def _names(folder) -> list:
    return sorted(p.name for p in folder.rglob("*")
                  if p.is_file() and ".takeout-organizer" not in p.parts
                  and p.suffix in (".jpg", ".mp4"))


# --- which files are parts ---------------------------------------------------

def test_a_file_filling_a_gap_or_following_the_last_part_is_a_part(tmp_path):
    for number in (1, 2, 4):
        _part(tmp_path, number, {})
    for name in ("VID-003.mp4", "LAST-005.MOV"):
        (tmp_path / name).write_bytes(b"video")

    parts = find_lone_parts(str(tmp_path))
    assert [(p.name, p.part, p.series) for p in parts] == [
        ("VID.mp4", 3, SERIES), ("LAST.MOV", 5, SERIES)]


def test_two_files_after_the_last_zip_are_both_parts(tmp_path):
    _part(tmp_path, 1, {})
    for name in ("A-002.mp4", "B-003.mp4"):
        (tmp_path / name).write_bytes(b"video")
    assert [p.part for p in find_lone_parts(str(tmp_path))] == [2, 3]


@pytest.mark.parametrize("name", [
    "clip-009.mp4",      # far past the last part: a file of the user's own
    "IMG-002.mp4",       # part 002 is there as a ZIP
    "notes-003.txt",     # not a photo or video
    "VID-03.mp4",        # not a part number
    "VID-000.mp4",       # parts are counted from 001
])
def test_other_files_beside_the_zips_are_not_parts(tmp_path, name):
    for number in (1, 2, 4):
        _part(tmp_path, number, {})
    (tmp_path / name).write_bytes(b"data")
    assert find_lone_parts(str(tmp_path)) == []


def test_a_folder_without_parts_has_no_lone_parts(tmp_path):
    (tmp_path / "VID-002.mp4").write_bytes(b"video")
    with zipfile.ZipFile(tmp_path / "Summer trip.zip", "w") as zf:
        zf.writestr("IMG.jpg", _jpeg())
    assert find_lone_parts(str(tmp_path)) == []


def test_a_lone_part_goes_to_the_series_it_completes(tmp_path):
    for number in (1, 3):
        _part(tmp_path, number, {})
    _part(tmp_path, 1, {}, series="Shared album")   # an album download that ends in -001
    (tmp_path / "VID-002.mp4").write_bytes(b"video")

    assert [p.series for p in find_lone_parts(str(tmp_path))] == [SERIES]
    result = preflight.check(str(tmp_path), str(tmp_path.parent / "out"), str(tmp_path.parent),
                             dry_run=True)
    assert not any("is missing" in warning for warning in result.warnings)


# --- the checks before a run -------------------------------------------------

def test_a_lone_part_is_not_reported_missing_and_its_size_counts(tmp_path):
    src = _export(tmp_path)
    video = src / "VID-002.mp4"
    video.write_bytes(_mp4(filler=50_000))
    with_video = preflight.check(str(src), str(tmp_path / "out"), str(tmp_path), dry_run=False)
    assert not with_video.problems
    assert not any("is missing" in warning for warning in with_video.warnings)

    video.unlink()
    without = preflight.check(str(src), str(tmp_path / "out"), str(tmp_path), dry_run=False)
    assert any("Part 002 of 003 is missing" in warning for warning in without.warnings)
    assert with_video.work_needed - without.work_needed == len(_mp4(filler=50_000))
    assert with_video.dest_needed - without.dest_needed == len(_mp4(filler=50_000))


# --- a run ---------------------------------------------------------------------

@needs_exiftool
def test_a_lone_part_is_filed_under_its_real_name_with_its_sidecar_date(tmp_path):
    src, dest = _export(tmp_path), tmp_path / "out"
    before = hashlib.sha256((src / "VID-002.mp4").read_bytes()).hexdigest()

    processor = MainProcessor(str(src), str(dest), dedup_mode="off", time_zone="+00:00")
    assert processor.run()

    assert _names(dest) == ["IMG.jpg", "LAST.jpg", "VID.mp4"]
    video = next(dest.rglob("VID.mp4"))
    assert video.relative_to(dest).parts[:2] == ("2023", "06")
    result = MetadataHandler()._run_exiftool(["-CreateDate", "-json", str(video)])
    assert result.returncode == 0, result.stderr
    assert str(json.loads(result.stdout)[0].get("CreateDate", "")).startswith("2023:06:15")
    summary = processor.summary
    assert summary["balanced"] and summary["input"] == 3 and summary["written"] == 3
    assert summary["failed"] == 0 and processor.photos_missing == []
    # The downloaded file is only read.
    assert sorted(p.name for p in src.iterdir()) == [
        "VID-002.mp4", f"{SERIES}-001.zip", f"{SERIES}-003.zip"]
    assert hashlib.sha256((src / "VID-002.mp4").read_bytes()).hexdigest() == before


def test_a_preview_counts_the_lone_part_and_writes_nothing(tmp_path):
    src, dest = _export(tmp_path), tmp_path / "out"
    processor = MainProcessor(str(src), str(dest), dry_run=True)
    assert processor.run()
    assert not dest.exists()
    summary = processor.summary
    assert summary["balanced"] and summary["input"] == 3 and summary["written"] == 3
    assert processor.match_counts == {"with_sidecar": 3, "without_sidecar": 0}
    assert processor.preflight_warnings == []


def test_a_lone_part_no_sidecar_names_keeps_its_downloaded_name(tmp_path, caplog):
    src, dest = _export(tmp_path, sidecar_in=()), tmp_path / "out"
    with caplog.at_level(logging.WARNING):
        processor = MainProcessor(str(src), str(dest), dry_run=True)
        assert processor.run()
    summary = processor.summary
    assert summary["balanced"] and summary["input"] == 3 and summary["written"] == 3
    assert processor.match_counts == {"with_sidecar": 2, "without_sidecar": 1}
    assert [name for name in map(str, processor.unmatched_media)
            if name.endswith("VID-002.mp4")]
    assert "no sidecar names VID.mp4" in caplog.text


def test_a_lone_part_that_cannot_be_read_counts_as_a_failed_file(tmp_path, monkeypatch):
    src = _export(tmp_path)

    def fail(self, source, target, chunk_size=0):
        with open(target, "wb") as cut_off:
            cut_off.write(b"half")
        raise OSError("the network share dropped out")

    monkeypatch.setattr(FileProcessor, "_copy_with_progress", fail)
    processor = MainProcessor(str(src), str(tmp_path / "out"), dry_run=True)
    assert processor.run()
    summary = processor.summary
    assert summary["balanced"] and summary["input"] == 3
    assert summary["written"] == 2 and summary["failed"] == 1
    assert f"VID-002.mp4: {YEAR}/VID.mp4" in processor.inputs


# --- where the file goes -------------------------------------------------------

def _merged(tmp_path, files: dict):
    """A merged export as the run builds it, holding files (path -> text)."""
    root = tmp_path / "merged" / "Google Photos"
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    return root


def _add(tmp_path, root, name="VID-002.mp4"):
    (tmp_path / "src").mkdir()
    for number in (1, 3):
        _part(tmp_path / "src", number, {})
    (tmp_path / "src" / name).write_bytes(b"video")
    processor = FileProcessor()
    added = processor.add_lone_parts(find_lone_parts(str(tmp_path / "src")), str(root),
                                     lambda folder: folder.startswith("Photos from "))
    return processor, added


def test_a_year_folder_comes_before_an_album_that_repeats_the_sidecar(tmp_path):
    root = _merged(tmp_path, {
        "Summer/VID.mp4.supplemental-metadata.json": _sidecar("VID.mp4"),
        "Photos from 2023/VID.mp4.supplemental-metadata.json": _sidecar("VID.mp4"),
    })
    processor, added = _add(tmp_path, root)
    assert added == 1
    target = root / "Photos from 2023" / "VID.mp4"
    assert target.read_bytes() == b"video" and not (root / "Summer" / "VID.mp4").exists()
    assert processor.origins[str(target)] == (
        "VID-002.mp4", "Takeout/Google Photos/Photos from 2023/VID.mp4")


def test_a_sidecar_whose_file_is_there_belongs_to_that_file(tmp_path):
    root = _merged(tmp_path, {
        "Photos from 2023/VID.mp4": "the video this sidecar is for",
        "Photos from 2023/VID.mp4.supplemental-metadata.json": _sidecar("VID.mp4"),
    })
    processor, added = _add(tmp_path, root)
    assert added == 1
    assert (root / "Photos from 2023" / "VID.mp4").read_text() == "the video this sidecar is for"
    assert (root / "VID-002.mp4").read_bytes() == b"video"


def test_a_sidecar_is_matched_by_its_title_not_by_a_similar_name(tmp_path):
    root = _merged(tmp_path, {
        "Photos from 2023/VID.mp4.supplemental-metadata.json": _sidecar("VID.mp4.mov"),
        "Photos from 2023/VID.mp4.json": "not json",
        "Photos from 2023/VID.mp4(1).json": json.dumps(["a list, not a sidecar"]),
    })
    _, added = _add(tmp_path, root)
    assert added == 1
    assert not (root / "Photos from 2023" / "VID.mp4").exists()
    assert (root / "VID-002.mp4").read_bytes() == b"video"
