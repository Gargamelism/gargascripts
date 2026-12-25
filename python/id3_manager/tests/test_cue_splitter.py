"""Tests for cue_splitter.py."""

import sys
from argparse import Namespace
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np
import pytest
import soundfile
from mutagen.flac import FLAC, Picture

sys.path.insert(0, str(Path(__file__).parent.parent))

import cue_splitter
from cue_sheet import find_images
from interactive import InteractivePrompts
from main import ID3Processor

SR = 44100
CUE = """PERFORMER "Band"
TITLE "Cue Album"
REM DATE 1999
FILE "Album.flac" WAVE
  TRACK 01 AUDIO
    TITLE "One"
    INDEX 01 00:00:00
  TRACK 02 AUDIO
    TITLE "Two"
    PERFORMER "Guest"
    INDEX 01 00:01:00
  TRACK 03 AUDIO
    TITLE "Three"
    INDEX 01 00:02:00
"""
NAMES = [
    "Band - Cue Album - 01 - One.flac",
    "Band - Cue Album - 02 - Two.flac",
    "Band - Cue Album - 03 - Three.flac",
]


def _audio(dtype="int16"):
    ramp = np.arange(SR * 3) % 30000
    data = np.column_stack([ramp, -ramp]).astype(dtype)
    return data * 65536 + 256 * 7 if dtype == "int32" else data


def _make(folder, subtype="PCM_16"):
    folder.mkdir(parents=True, exist_ok=True)
    flac = folder / "Album.flac"
    data = _audio("int16" if subtype == "PCM_16" else "int32")
    soundfile.write(flac, data, SR, subtype=subtype)
    tags = FLAC(flac)
    tags["title"] = "Whole disc"
    tags["comment"] = ["a", "b"]
    tags["cuesheet"] = "x"
    picture = Picture()
    picture.data = b"img"
    picture.mime = "image/png"
    tags.add_picture(picture)
    tags.save()
    (folder / "Album.cue").write_text(CUE)
    return folder


@pytest.fixture
def album(tmp_path):
    return _make(tmp_path / "album")


@pytest.fixture
def args():
    return Namespace(
        recursive=False,
        include_root=False,
        start_at=None,
        dry_run=False,
        force=False,
        skip_acr=True,
        skip_discogs=True,
        no_rename=True,
        no_file_rename=False,
        rename_only=False,
        edit_only=False,
    )


@pytest.fixture
def proc(args):
    prompts = Mock()
    prompts.confirm_cue_split = Mock(return_value=True)
    return ID3Processor({}, args, prompts)


def _names(folder):
    return sorted(p.name for p in folder.iterdir())


@pytest.mark.parametrize("subtype", ["PCM_16", "PCM_24"])
def test_split_is_lossless_and_tagged(tmp_path, subtype):
    album = _make(tmp_path / "a", subtype)
    ((sheet, flac),) = find_images(str(album))
    out = cue_splitter.split_image(sheet, flac, str(album))
    assert [Path(p).name for p in out] == NAMES

    source, _ = soundfile.read(flac, dtype="int32")
    parts = [soundfile.read(p, dtype="int32")[0] for p in out]
    assert [len(p) for p in parts] == [SR, SR, SR]
    assert np.array_equal(np.concatenate(parts), source)
    assert {soundfile.info(p).subtype for p in out} == {subtype}

    tags = FLAC(out[1])
    assert (tags["title"], tags["artist"]) == (["Two"], ["Guest"])
    assert (tags["tracknumber"], tags["totaltracks"]) == (["2"], ["3"])
    # Album data known only to the cue survives the split
    assert (tags["album"], tags["date"]) == (["Cue Album"], ["1999"])
    assert tags["comment"] == ["a", "b"]
    assert "cuesheet" not in tags
    assert tags.pictures[0].data == b"img"


def test_audio_before_track_one_is_kept(album):
    cue = album / "Album.cue"
    cue.write_text(CUE.replace("INDEX 01 00:00:00", "INDEX 01 00:00:30"))
    ((sheet, flac),) = find_images(str(album))
    out = cue_splitter.split_image(sheet, flac, str(album))
    assert sum(soundfile.info(p).frames for p in out) == SR * 3


def test_failure_removes_partial_output(album):
    before = _names(album)
    ((sheet, flac),) = find_images(str(album))
    real_write = soundfile.write

    def fail_on_third(path, *a, **kw):
        real_write(path, *a, **kw)
        if "03" in Path(path).name:
            raise OSError("disk full")

    with patch.object(cue_splitter.soundfile, "write", side_effect=fail_on_third):
        with pytest.raises(RuntimeError, match="disk full"):
            cue_splitter.split_image(sheet, flac, str(album))
    assert _names(album) == before


def test_existing_target_is_not_overwritten(album):
    (album / NAMES[2]).write_bytes(b"mine")
    before = _names(album)
    ((sheet, flac),) = find_images(str(album))
    with pytest.raises(RuntimeError, match="already exists"):
        cue_splitter.split_image(sheet, flac, str(album))
    assert _names(album) == before
    assert (album / NAMES[2]).read_bytes() == b"mine"


def test_cue_longer_than_audio_is_refused(album):
    cue = album / "Album.cue"
    cue.write_text(CUE.replace("00:02:00", "09:00:00"))
    ((sheet, flac),) = find_images(str(album))
    with pytest.raises(RuntimeError, match="past the end"):
        cue_splitter.split_image(sheet, flac, str(album))


def test_accepted_split_feeds_the_normal_flow(proc, album):
    with patch.object(proc, "_process_folder_lookups") as lookups:
        proc._process_folder(str(album))
    files = lookups.call_args.args[1]
    assert [Path(f.file_path).name for f in files] == NAMES
    assert not any(f.cue_track for f in files)
    assert _names(album / ".cue_image") == ["Album.cue", "Album.flac"]


def test_declined_split_gives_virtual_tracks(proc, album):
    proc.prompts.confirm_cue_split.return_value = False
    before = _names(album)
    with patch.object(proc, "_process_folder_lookups") as lookups:
        proc._process_folder(str(album))
    assert [f.cue_track.number for f in lookups.call_args.args[1]] == [1, 2, 3]
    assert _names(album) == before


@pytest.mark.parametrize("mode", ["dry_run", "rename_only", "edit_only"])
def test_no_offer_in_modes_that_must_not_touch_audio(proc, album, args, mode):
    setattr(args, mode, True)
    before = _names(album)
    assert cue_splitter.offer_split(proc, str(album)) == []
    proc.prompts.confirm_cue_split.assert_not_called()
    assert _names(album) == before


def test_no_offer_without_a_cue(proc, album):
    (album / "Album.cue").unlink()
    assert cue_splitter.offer_split(proc, str(album)) == []
    proc.prompts.confirm_cue_split.assert_not_called()


def test_auto_yes_never_splits():
    prompts = InteractivePrompts(auto_yes=True, quiet=True)
    assert prompts.confirm_cue_split("f", [("a.flac", 3)]) is False


def test_occupied_stash_blocks_the_split(proc, album):
    (album / ".cue_image").mkdir()
    (album / ".cue_image" / "Album.cue").write_text("old")
    before = _names(album)
    assert cue_splitter.offer_split(proc, str(album)) == []
    assert _names(album) == before
    assert len(proc.stats.errors) == 1


def test_failed_move_undoes_the_split(proc, album):
    before = _names(album)
    real_rename = Path.rename

    def rename(self, target):
        if self.name == "Album.cue":
            raise OSError("nope")
        return real_rename(self, target)

    with patch.object(Path, "rename", rename):
        assert cue_splitter.offer_split(proc, str(album)) == []
    assert _names(album) == sorted(before + [".cue_image"])
    assert _names(album / ".cue_image") == []
    assert len(proc.stats.errors) == 1


def test_one_offer_covers_disc_subfolders(proc, tmp_path):
    for disc in ("CD1", "CD2"):
        _make(tmp_path / "set" / disc)
    assert len(cue_splitter.offer_split(proc, str(tmp_path / "set"))) == 6
    proc.prompts.confirm_cue_split.assert_called_once()


def test_single_file_split(proc, album):
    with patch("processor.dispatch.process_files") as process_files:
        proc._process_single_file(str(album / "Album.flac"))
    files = process_files.call_args.args[1]
    assert [Path(f.file_path).name for f in files] == NAMES


def test_recursive_scan_skips_hidden_folders(proc, album, tmp_path):
    cue_splitter.offer_split(proc, str(album))
    with patch.object(proc, "_process_folder") as process_folder:
        proc._process_recursive(str(tmp_path))
    process_folder.assert_called_once_with(str(album))
