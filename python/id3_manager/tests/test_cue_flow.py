"""Tests for virtual cue tracks in the tag flow."""

import sys
from argparse import Namespace
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

import numpy as np
import pytest
import soundfile
from mutagen.flac import FLAC

sys.path.insert(0, str(Path(__file__).parent.parent))

from acrcloud_client import ACRCloudClient
from cue_sheet import parse_cue
from interactive import InteractivePrompts
from models import ACRCloudResult, ConfirmAction, TrackMetadata
from tests.helpers import make_processor

CUE = """PERFORMER "Band"
TITLE "Cue Album"
FILE "CDImage.wav" WAVE
  TRACK 01 AUDIO
    TITLE "One"
    INDEX 01 00:00:00
  TRACK 02 AUDIO
    TITLE "Two"
    PERFORMER "Guest"
    INDEX 01 00:01:00
  TRACK 03 AUDIO
    INDEX 01 00:02:00
"""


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
        no_rename=False,
        no_file_rename=False,
        rename_only=False,
        edit_only=False,
    )


@pytest.fixture
def prompts():
    p = Mock()
    p.confirm_cue_split = Mock(return_value=False)
    p.confirm_file_renames = Mock(return_value=True)
    p.confirm_folder_rename = Mock(return_value=False)
    p.confirm_tag_changes = Mock(return_value=ConfirmAction.SKIP)
    return p


@pytest.fixture
def proc(args, prompts):
    return make_processor(args, prompts)


@pytest.fixture
def album(tmp_path):
    folder = tmp_path / "album"
    folder.mkdir()
    flac = folder / "CDImage.flac"
    soundfile.write(flac, np.zeros((44100 * 3, 2), dtype="int16"), 44100)
    tags = FLAC(flac)
    tags["album"] = "Flac Album"
    tags.save()
    (folder / "Album.cue").write_text(CUE)
    return folder


def _propose(files, **overrides):
    for af in files:
        n = af.cue_track.number
        af.proposed_tags = TrackMetadata(
            **{
                "title": f"New {n}",
                "artist": "Band",
                "album": "Discogs Album",
                "album_artist": "Band",
                "track_number": n,
                "total_tracks": 3,
                "year": 1999,
                **overrides,
            }
        )
    return files


def _printed(prompts):
    return "\n".join(str(c.args[0]) for c in prompts.print.call_args_list)


def _names(folder):
    return sorted(p.name for p in folder.iterdir())


class TestDiscovery:
    def test_expands_into_virtual_tracks(self, proc, album):
        files = proc._discover_audio_files(str(album))
        assert [(f.cue_track.start_sec, f.cue_track.end_sec) for f in files] == [
            (0, 1),
            (1, 2),
            (2, None),
        ]
        assert [f.current_tags.title for f in files] == ["One", "Two", None]
        assert [f.current_tags.artist for f in files] == ["Band", "Guest", "Band"]
        assert {f.current_tags.album for f in files} == {"Flac Album"}
        assert len(set(files)) == 3
        assert not any(f.needs_rename for f in files)
        assert files[1].display_name == "CDImage.flac [02 @ 00:01]"

    def test_malformed_cue_is_ignored(self, proc, album, caplog):
        (album / "Album.cue").write_text(CUE.replace("00:02:00", "bad"))
        (af,) = proc._discover_audio_files(str(album))
        assert af.cue_track is None
        assert "Skipping cue Album.cue" in caplog.text

    def test_single_file_goes_through_batch_flow(self, proc, album):
        with patch("processor.dispatch.process_files") as process_files:
            proc._process_single_file(str(album / "CDImage.flac"))
        assert len(process_files.call_args.args[1]) == 3

    def test_single_file_does_not_claim_an_unrelated_cue(self, proc, album):
        (album / "CDImage.flac").rename(album / "a.flac")
        (album / "b.flac").write_bytes((album / "a.flac").read_bytes())
        with patch("processor.dispatch.process_files") as process_files:
            proc._process_single_file(str(album / "a.flac"))
        process_files.assert_not_called()

    def test_single_file_rename_only_and_edit_only(self, proc, album, args, prompts):
        args.rename_only = True
        proc._process_single_file(str(album / "CDImage.flac"))
        assert "Skipping cue image under --rename-only" in _printed(prompts)
        args.rename_only, args.edit_only = False, True
        proc._process_single_file(str(album / "CDImage.flac"))
        assert len(proc.stats.skipped_files) == 3


class TestAcrWindow:
    @pytest.mark.parametrize(
        "window, starts, length",
        [
            ((100, 200), [150, 100, 125, 175], 15),
            ((100, 120), [105, 100, 105, 105], 15),
            ((100, 110), [100, 100, 100, 100], 10),
            ((280, None), [285, 280, 285, 285], 15),
            (None, [150, 0, 75, 225], 15),
        ],
    )
    def test_segments_stay_in_window(self, window, starts, length):
        handler = MagicMock()
        handler.get_audio_duration.return_value = 300.0
        handler.extract_audio_segment.return_value = (np.zeros(10), 44100)
        client = ACRCloudClient("h", "k", "s", handler)
        no_match = {"status": {"code": 1001}}
        with patch.object(client, "_call_api", return_value=no_match):
            client.recognize_with_retry("x.flac", window=window)
        calls = [c.args for c in handler.extract_audio_segment.call_args_list]
        assert [c[1] for c in calls] == starts
        assert {c[2] for c in calls} == {length}

    def test_dispatch_passes_the_track_window(self, proc, album):
        files = proc._discover_audio_files(str(album))
        proc.acr_client = Mock()
        proc.acr_client.recognize_with_retry.return_value = ACRCloudResult("T", ["A"])
        proc._process_single_file_obj(files[2])  # no title, so it needs processing
        proc.acr_client.recognize_with_retry.assert_called_once_with(
            str(album / "CDImage.flac"), window=(2, None)
        )


class TestApply:
    def test_updates_cue_and_flac_and_renames_the_pair(self, proc, album):
        files = _propose(proc._discover_audio_files(str(album)))
        # Track 1 was skipped: it is not applied but must still follow the rename
        proc._apply_tag_changes(files[1:])

        assert proc.stats.errors == []
        assert proc.stats.tags_updated == 2
        flac = album / "Band - Flac Album.flac"
        cue = album / "Band - Flac Album.cue"
        assert sorted(album.iterdir()) == [cue, flac]
        assert {f.file_path for f in files} == {str(flac)}

        sheet = parse_cue(cue)
        assert sheet.file_name == flac.name
        # Existing values win in both files
        assert [t.title for t in sheet.tracks] == ["One", "Two", "New 3"]
        assert (sheet.title, sheet.date) == ("Flac Album", "1999")
        tags = FLAC(flac)
        assert (tags["album"], tags["date"]) == (["Flac Album"], ["1999"])
        assert "title" not in tags and "tracknumber" not in tags

        # The skipped track can still be applied afterwards
        proc._apply_tag_changes(files[:1])
        assert proc.stats.errors == []

    def test_writes_the_flac_once(self, proc, album):
        files = _propose(proc._discover_audio_files(str(album)))
        with patch.object(
            proc.id3_handler, "write_tags", return_value=True
        ) as write_tags:
            proc._apply_tag_changes(files)
        write_tags.assert_called_once()
        assert proc.stats.tags_updated == 3

    def test_dry_run_changes_nothing(self, proc, album, args, prompts):
        args.dry_run = True
        before = {p: p.read_bytes() for p in album.iterdir()}
        proc._apply_tag_changes(_propose(proc._discover_audio_files(str(album))))
        assert {p: p.read_bytes() for p in album.iterdir()} == before
        assert "Would update cue: Album.cue (3 tracks)" in _printed(prompts)
        assert "Would rename: CDImage.flac" in _printed(prompts)

    @pytest.mark.parametrize(
        "failure", [{"side_effect": RuntimeError("boom")}, {"return_value": False}]
    )
    def test_failed_flac_write_restores_the_cue(self, proc, album, failure):
        files = _propose(proc._discover_audio_files(str(album)))
        with patch.object(proc.id3_handler, "write_tags", **failure):
            proc._apply_tag_changes(files)
        assert (album / "Album.cue").read_text() == CUE
        assert (album / "CDImage.flac").exists()
        assert len(proc.stats.errors) == 1

    def test_missing_cue_is_an_error_not_a_crash(self, proc, album):
        files = _propose(proc._discover_audio_files(str(album)))
        (album / "Album.cue").unlink()
        proc._apply_tag_changes(files)
        assert len(proc.stats.errors) == 1

    def test_cue_follows_the_flac_when_its_own_rename_fails(self, proc, album):
        (album / "Band - Flac Album.cue").mkdir()
        proc._apply_tag_changes(_propose(proc._discover_audio_files(str(album))))
        assert parse_cue(album / "Album.cue").file_name == "Band - Flac Album.flac"
        assert len(proc.stats.errors) == 1

    def test_tracks_without_a_proposal_are_not_written(self, proc, album):
        files = proc._discover_audio_files(str(album))
        _propose(files[2:])
        proc._apply_tag_changes(files)
        assert proc.stats.tags_updated == 1
        sheet = parse_cue(album / "Band - Flac Album.cue")
        assert [t.title for t in sheet.tracks] == ["One", "Two", "New 3"]

    def test_no_file_rename_keeps_both_names(self, proc, album, args, prompts):
        args.no_file_rename = True
        proc._apply_tag_changes(_propose(proc._discover_audio_files(str(album))))
        prompts.confirm_file_renames.assert_not_called()
        assert _names(album) == ["Album.cue", "CDImage.flac"]
        assert parse_cue(album / "Album.cue").date == "1999"
        assert FLAC(album / "CDImage.flac")["date"] == ["1999"]

    def test_failed_cue_restore_is_reported_with_the_write_error(self, proc, album):
        files = _propose(proc._discover_audio_files(str(album)))
        with (
            patch.object(proc.id3_handler, "write_tags", return_value=False),
            patch(
                "processor.cue._write_atomic", side_effect=[None, OSError("disk full")]
            ),
        ):
            proc._apply_tag_changes(files)
        (error,) = proc.stats.errors
        assert "Failed to write tags" in error and "CDImage.flac" in error
        assert "Album.cue also failed: disk full" in error

    def test_no_album_artist_writes_tags_without_rename(self, proc, album, prompts):
        cue = album / "Album.cue"
        cue.write_text(CUE.replace('PERFORMER "Band"\n', ""))
        files = proc._discover_audio_files(str(album))
        proc._apply_tag_changes(_propose(files, album_artist=None))
        assert proc.stats.errors == []
        assert proc.stats.tags_updated == 3
        assert parse_cue(cue).date == "1999"
        prompts.confirm_file_renames.assert_not_called()

    def test_blocked_flac_rename_leaves_the_pair_alone(self, proc, album):
        (album / "Band - Flac Album.flac").mkdir()
        proc._apply_tag_changes(_propose(proc._discover_audio_files(str(album))))
        assert len(proc.stats.errors) == 1
        assert _names(album) == ["Album.cue", "Band - Flac Album.flac", "CDImage.flac"]
        assert parse_cue(album / "Album.cue").file_name == "CDImage.wav"

    def test_failed_file_line_rewrite_is_one_error(self, proc, album):
        files = _propose(proc._discover_audio_files(str(album)))
        with patch(
            "processor.cue._write_atomic", side_effect=[None, OSError("disk full")]
        ):
            proc._apply_tag_changes(files)
        assert _names(album) == ["Band - Flac Album.cue", "Band - Flac Album.flac"]
        (error,) = proc.stats.errors
        assert error.startswith("Failed to write cue")


def test_file_renames_ignore_virtual_tracks(proc, album, prompts):
    proc._handle_file_renames(_propose(proc._discover_audio_files(str(album))))
    prompts.confirm_file_renames.assert_not_called()


def test_folder_rename_skips_multi_disc_reorganize(proc, album, prompts):
    files = _propose(proc._discover_audio_files(str(album)))
    for af in files:
        af.current_tags.total_discs = 2
    proc._handle_folder_rename(str(album), files)
    prompts.confirm_folder_rename.assert_not_called()
    assert "Skipping multi-disc reorganize" in _printed(prompts)


def test_full_flow_with_auto_yes(args, album):
    """--yes: no split, untitled track proposed, everything applied and renamed."""
    prompts = InteractivePrompts(no_color=True, auto_yes=True, quiet=True)
    proc = make_processor(args, prompts)
    proc.acr_client = Mock()
    proc.acr_client.recognize_with_retry.return_value = ACRCloudResult("Three", ["B"])
    proc._process_folder(str(album))
    assert proc.stats.errors == []
    cue = parse_cue(album / "Band - Flac Album.cue")
    assert [t.title for t in cue.tracks] == ["One", "Two", "Three"]
