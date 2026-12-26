"""Extra coverage tests for main.py — collision detection and other gaps."""

import sys
from pathlib import Path
from argparse import Namespace
from unittest.mock import Mock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from folder_manager import FolderManager
from main import main
from models import (
    AudioFile,
    TrackMetadata,
    DiscTrack,
    DiscogsCandidateAction,
    DiscogsRelease,
    DiscogsTrack,
    AlbumFolder,
    ConfirmAction,
    CollisionResolutionAction,
    NoACRMatchAction,
    NoDiscogsMatchAction,
    TrackNotInReleaseAction,
)
from processor.matching import _track_position
from sync_results import CommitResult, RcloneResult
from tests.helpers import make_processor


# ---------------------------------------------------------------------------
# Shared fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def args():
    return Namespace(
        path="/test/path",
        recursive=False,
        include_root=False,
        start_at=None,
        dry_run=False,
        yes=False,
        force=False,
        skip_acr=True,
        skip_discogs=True,
        no_rename=False,
        no_file_rename=False,
        rename_only=False,
        edit_only=False,
        env_file=".env",
        no_color=True,
        quiet=True,
        mirror_onedrive=False,
        onedrive_root=None,
        onedrive_remote="onedrive:",
        rclone_path=None,
    )


@pytest.fixture
def prompts():
    p = Mock()
    p.print = Mock()
    p.show_progress = Mock()
    p.show_folder_status = Mock()
    p.show_file_comparison = Mock()
    p.show_acr_result = Mock()
    p.show_summary = Mock()
    p.confirm_tag_changes = Mock(return_value=ConfirmAction.SKIP)
    p.confirm_folder_rename = Mock(return_value=False)
    p.confirm_file_renames = Mock(return_value=False)
    p.confirm_collision_resolution = Mock(return_value=CollisionResolutionAction.SKIP)
    p.handle_no_acr_match = Mock(return_value=NoACRMatchAction.SKIP)
    p.handle_no_discogs_match = Mock(return_value=NoDiscogsMatchAction.SKIP)
    p.handle_track_not_in_release = Mock(return_value=TrackNotInReleaseAction.SKIP)
    p.prompt_missing_fields = Mock(side_effect=lambda m, f: m)
    p.get_manual_metadata = Mock(return_value=None)
    p.get_discogs_url_or_id = Mock(return_value=None)
    p.show_discogs_candidates = Mock(return_value=DiscogsCandidateAction.SKIP)
    p.edit_collision_files = Mock()
    p.confirm_force_override = Mock(return_value=True)
    return p


def _af(
    title="Song",
    artist="A",
    album="B",
    track=1,
    disc=1,
    total_discs=None,
    path="/f/s.mp3",
):
    return AudioFile(
        file_path=path,
        format="mp3",
        current_tags=TrackMetadata(
            title=title,
            artist=artist,
            album=album,
            track_number=track,
            disc_number=disc,
            total_discs=total_discs,
        ),
    )


def _proposed(af, track=None, disc=None, title=None):
    """Attach proposed_tags to an AudioFile."""
    af.proposed_tags = TrackMetadata(
        title=title or af.current_tags.title,
        artist=af.current_tags.artist,
        album=af.current_tags.album,
        track_number=track if track is not None else af.current_tags.track_number,
        disc_number=disc if disc is not None else af.current_tags.disc_number,
    )
    return af


# ---------------------------------------------------------------------------
# _detect_track_collisions
# ---------------------------------------------------------------------------


class TestDetectTrackCollisions:
    """Collision = two files propose the same (disc, track) number."""

    def test_no_collisions_unique_tracks(self, args, prompts):
        p = make_processor(args, prompts)
        files = [
            _af(track=1),
            _af(track=2, path="/f/b.mp3"),
            _af(track=3, path="/f/c.mp3"),
        ]
        assert p._detect_track_collisions(files) == {}

    def test_detects_two_files_same_disc_track(self, args, prompts):
        p = make_processor(args, prompts)
        a = _af(track=1, disc=1, path="/f/a.mp3")
        b = _af(track=1, disc=1, path="/f/b.mp3")
        collisions = p._detect_track_collisions([a, b])
        assert len(collisions) == 1
        key = DiscTrack(disc=1, track=1)
        assert key in collisions
        assert set(collisions[key]) == {a, b}

    def test_collision_uses_proposed_tags_over_current(self, args, prompts):
        p = make_processor(args, prompts)
        # current_tags differ, but proposed_tags collide
        a = _af(track=5, disc=1, path="/f/a.mp3")
        b = _af(track=6, disc=1, path="/f/b.mp3")
        _proposed(a, track=3)
        _proposed(b, track=3)  # both propose track 3
        collisions = p._detect_track_collisions([a, b])
        assert DiscTrack(disc=1, track=3) in collisions

    def test_no_collision_different_discs(self, args, prompts):
        p = make_processor(args, prompts)
        a = _af(track=1, disc=1, path="/f/a.mp3")
        b = _af(track=1, disc=2, path="/f/b.mp3")
        assert p._detect_track_collisions([a, b]) == {}

    def test_files_without_track_number_excluded(self, args, prompts):
        p = make_processor(args, prompts)
        a = AudioFile(
            file_path="/f/a.mp3",
            format="mp3",
            current_tags=TrackMetadata(track_number=None),
        )
        b = AudioFile(
            file_path="/f/b.mp3",
            format="mp3",
            current_tags=TrackMetadata(track_number=None),
        )
        assert p._detect_track_collisions([a, b]) == {}

    def test_null_disc_treated_as_disc_1(self, args, prompts):
        p = make_processor(args, prompts)
        a = AudioFile(
            file_path="/f/a.mp3",
            format="mp3",
            current_tags=TrackMetadata(track_number=1, disc_number=None),
        )
        b = AudioFile(
            file_path="/f/b.mp3",
            format="mp3",
            current_tags=TrackMetadata(track_number=1, disc_number=1),
        )
        collisions = p._detect_track_collisions([a, b])
        assert DiscTrack(disc=1, track=1) in collisions

    def test_three_way_collision(self, args, prompts):
        p = make_processor(args, prompts)
        files = [_af(track=2, path=f"/f/{i}.mp3") for i in range(3)]
        collisions = p._detect_track_collisions(files)
        key = DiscTrack(disc=1, track=2)
        assert len(collisions[key]) == 3

    def test_partial_collision_only_colliding_group_returned(self, args, prompts):
        p = make_processor(args, prompts)
        a = _af(track=1, path="/f/a.mp3")
        b = _af(track=1, path="/f/b.mp3")  # collides with a
        c = _af(track=2, path="/f/c.mp3")  # unique
        collisions = p._detect_track_collisions([a, b, c])
        assert len(collisions) == 1
        assert DiscTrack(disc=1, track=1) in collisions
        assert DiscTrack(disc=1, track=2) not in collisions


# ---------------------------------------------------------------------------
# _process_files — collision resolution flow
# ---------------------------------------------------------------------------


class TestProcessFilesCollisionFlow:
    def _release_with_track(self, n=2):
        tracks = [
            DiscogsTrack(position=str(i), title=f"T{i}", track_number=i, disc_number=1)
            for i in range(1, n + 1)
        ]
        return DiscogsRelease(
            release_id=1,
            title="A",
            artists=["A"],
            year=2020,
            tracklist=tracks,
            total_discs=1,
        )

    def test_collision_skip_clears_proposed_tags(self, args, prompts):
        p = make_processor(args, prompts)
        p.folder_manager = Mock()
        p.folder_manager.infer_disc_info_from_path = Mock(return_value=None)
        p.folder_manager.should_rename_file = Mock(return_value=False)

        a = _af(track=1, path="/f/a.mp3")
        b = _af(track=1, path="/f/b.mp3")
        _proposed(a, track=1, title="Song A")
        _proposed(b, track=1, title="Song B")

        prompts.confirm_collision_resolution.return_value = (
            CollisionResolutionAction.SKIP
        )
        prompts.confirm_tag_changes.return_value = ConfirmAction.SKIP

        p._process_files([a, b])

        # Both files should have proposed_tags cleared due to collision skip
        assert a.proposed_tags is None
        assert b.proposed_tags is None
        assert p.stats.files_skipped == 2

    def test_collision_apply_keeps_proposed_tags(self, args, prompts):
        p = make_processor(args, prompts)
        p.folder_manager = Mock()
        p.folder_manager.infer_disc_info_from_path = Mock(return_value=None)
        p.folder_manager.should_rename_file = Mock(return_value=False)

        a = _af(track=1, path="/f/a.mp3")
        b = _af(track=1, path="/f/b.mp3")
        _proposed(a, track=1, title="Song A")
        _proposed(b, track=1, title="Song B")

        prompts.confirm_collision_resolution.return_value = (
            CollisionResolutionAction.APPLY
        )
        prompts.confirm_tag_changes.return_value = ConfirmAction.APPLY

        p.id3_handler = Mock()
        p.id3_handler.write_tags = Mock(return_value=True)
        p.folder_manager.onedrive_sync = None

        p._process_files([a, b])

        assert p.id3_handler.write_tags.call_count == 2

    def test_collision_edit_re_checks_collisions(self, args, prompts):
        p = make_processor(args, prompts)
        p.folder_manager = Mock()
        p.folder_manager.infer_disc_info_from_path = Mock(return_value=None)
        p.folder_manager.should_rename_file = Mock(return_value=False)

        a = _af(track=1, path="/f/a.mp3")
        b = _af(track=1, path="/f/b.mp3")
        _proposed(a, track=1, title="Song A")
        _proposed(b, track=1, title="Song B")

        call_count = [0]

        def side_effect(collisions):
            call_count[0] += 1
            if call_count[0] == 1:
                return CollisionResolutionAction.EDIT
            # After edit, fix the collision
            a.proposed_tags = None
            b.proposed_tags = None
            return CollisionResolutionAction.SKIP

        prompts.confirm_collision_resolution.side_effect = side_effect
        prompts.confirm_tag_changes.return_value = ConfirmAction.SKIP

        p._process_files([a, b])

        assert prompts.edit_collision_files.call_count == 1

    def test_collision_quit_exits(self, args, prompts):
        p = make_processor(args, prompts)
        p.folder_manager = Mock()
        p.folder_manager.infer_disc_info_from_path = Mock(return_value=None)

        a = _af(track=1, path="/f/a.mp3")
        b = _af(track=1, path="/f/b.mp3")
        _proposed(a, track=1)
        _proposed(b, track=1)

        prompts.confirm_collision_resolution.return_value = (
            CollisionResolutionAction.QUIT
        )

        with pytest.raises(SystemExit):
            p._process_files([a, b])


# ---------------------------------------------------------------------------
# _process_files — confirm_tag_changes paths
# ---------------------------------------------------------------------------


class TestProcessFilesConfirmation:
    def test_apply_calls_write_tags(self, args, prompts):
        p = make_processor(args, prompts)
        p.folder_manager = Mock()
        p.folder_manager.infer_disc_info_from_path = Mock(return_value=None)
        p.folder_manager.should_rename_file = Mock(return_value=False)
        p.folder_manager.onedrive_sync = None
        p.id3_handler = Mock()
        p.id3_handler.write_tags = Mock(return_value=True)

        a = _af(track=1, path="/f/a.mp3")
        _proposed(a, title="New Title")

        prompts.confirm_tag_changes.return_value = ConfirmAction.APPLY
        p._process_files([a])

        p.id3_handler.write_tags.assert_called_once()

    def test_quit_exits(self, args, prompts):
        p = make_processor(args, prompts)
        p.folder_manager = Mock()
        p.folder_manager.infer_disc_info_from_path = Mock(return_value=None)

        a = _af(track=1, path="/f/a.mp3")
        _proposed(a, title="New")

        prompts.confirm_tag_changes.return_value = ConfirmAction.QUIT
        with pytest.raises(SystemExit):
            p._process_files([a])

    def test_skip_increments_skipped(self, args, prompts):
        p = make_processor(args, prompts)
        p.folder_manager = Mock()
        p.folder_manager.infer_disc_info_from_path = Mock(return_value=None)
        p.folder_manager.should_rename_file = Mock(return_value=False)

        a = _af(track=1, path="/f/a.mp3")
        _proposed(a, title="New")

        prompts.confirm_tag_changes.return_value = ConfirmAction.SKIP
        p._process_files([a])

        assert p.stats.files_skipped == 1

    def test_review_includes_all_files_and_applies_only_changed(self, args, prompts):
        p = make_processor(args, prompts)
        p.folder_manager = Mock()
        p.folder_manager.infer_disc_info_from_path = Mock(return_value=None)
        p.folder_manager.should_rename_file = Mock(return_value=False)
        p.folder_manager.onedrive_sync = None
        p.id3_handler = Mock()
        p.id3_handler.write_tags = Mock(return_value=True)

        changed = _proposed(_af(track=1, path="/f/a.mp3"), title="New")
        unchanged = _af(track=2, path="/f/b.mp3")

        prompts.confirm_tag_changes.return_value = ConfirmAction.APPLY
        p._process_files([changed], [changed, unchanged])

        prompts.confirm_tag_changes.assert_called_once_with([changed, unchanged])
        p.id3_handler.write_tags.assert_called_once()
        assert p.id3_handler.write_tags.call_args[0][0] == "/f/a.mp3"


# ---------------------------------------------------------------------------
# _process_single_file
# ---------------------------------------------------------------------------


class TestProcessSingleFile:
    def test_unsupported_format_prints_and_returns(self, args, prompts):
        p = make_processor(args, prompts)
        with patch("main.ID3Handler.is_supported", return_value=False):
            p._process_single_file("/f/file.xyz")
        prompts.print.assert_not_called()  # logger used, not prompts.print

    def test_has_changes_apply_writes_tags(self, args, prompts):
        p = make_processor(args, prompts)
        p.id3_handler = Mock()
        p.id3_handler.read_tags = Mock(return_value=TrackMetadata())
        p.id3_handler.write_tags = Mock(return_value=True)
        p.folder_manager = Mock()
        p.folder_manager.should_rename_file = Mock(return_value=False)
        p.folder_manager.onedrive_sync = None

        af_holder = [None]

        def fake_process(proc, af, folder_release=None):
            af.proposed_tags = TrackMetadata(
                title="New", artist="A", album="B", track_number=1
            )
            af_holder[0] = af
            return folder_release

        with (
            patch("main.ID3Handler.is_supported", return_value=True),
            patch("main.ID3Handler.get_format", return_value="mp3"),
            patch(
                "processor.dispatch.process_single_file_obj", side_effect=fake_process
            ),
        ):
            prompts.confirm_tag_changes.return_value = ConfirmAction.APPLY
            p._process_single_file("/f/song.mp3")

        p.id3_handler.write_tags.assert_called_once()

    def test_has_changes_quit_exits(self, args, prompts):
        p = make_processor(args, prompts)
        p.id3_handler = Mock()
        p.id3_handler.read_tags = Mock(return_value=TrackMetadata())

        def fake_process(proc, af, folder_release=None):
            af.proposed_tags = TrackMetadata(
                title="New", artist="A", album="B", track_number=1
            )
            return folder_release

        with (
            patch("main.ID3Handler.is_supported", return_value=True),
            patch("main.ID3Handler.get_format", return_value="mp3"),
            patch(
                "processor.dispatch.process_single_file_obj", side_effect=fake_process
            ),
        ):
            prompts.confirm_tag_changes.return_value = ConfirmAction.QUIT
            with pytest.raises(SystemExit):
                p._process_single_file("/f/song.mp3")

    def test_no_changes_but_needs_rename(self, args, prompts):
        p = make_processor(args, prompts)
        p.id3_handler = Mock()
        p.id3_handler.read_tags = Mock(
            return_value=TrackMetadata(title="T", artist="A", album="B", track_number=1)
        )
        p.folder_manager = Mock()
        p.folder_manager.should_rename_file = Mock(return_value=True)
        p.folder_manager.generate_filename = Mock(return_value="new.mp3")
        p.folder_manager.rename_audio_file = Mock(return_value=CommitResult(True, "ok"))

        with (
            patch("main.ID3Handler.is_supported", return_value=True),
            patch("main.ID3Handler.get_format", return_value="mp3"),
            patch.object(p, "_process_single_file_obj", return_value=None),
            patch("models.file_needs_rename", return_value=True),
        ):
            prompts.confirm_file_renames.return_value = True
            p._process_single_file("/f/song.mp3")

        p.folder_manager.rename_audio_file.assert_called_once()


# ---------------------------------------------------------------------------
# process() dispatch
# ---------------------------------------------------------------------------


class TestProcess:
    def test_single_file_dispatches(self, args, prompts, tmp_path):
        f = tmp_path / "song.mp3"
        f.touch()
        args.path = str(f)
        p = make_processor(args, prompts)

        with patch.object(p, "_process_single_file") as mock_sf:
            p.process(str(f))

        mock_sf.assert_called_once_with(str(f))

    def test_directory_dispatches_to_folder(self, args, prompts, tmp_path):
        p = make_processor(args, prompts)
        with patch.object(p, "_process_folder") as mock_folder:
            p.process(str(tmp_path))

        mock_folder.assert_called_once_with(str(tmp_path))

    def test_recursive_directory_dispatches(self, args, prompts, tmp_path):
        args.recursive = True
        p = make_processor(args, prompts)
        with patch.object(p, "_process_recursive") as mock_rec:
            p.process(str(tmp_path))

        mock_rec.assert_called_once_with(str(tmp_path))

    def test_nonexistent_path_exits(self, args, prompts):
        p = make_processor(args, prompts)
        with pytest.raises(SystemExit):
            p.process("/nonexistent/path/xyz")


# ---------------------------------------------------------------------------
# _process_folder — multi-disc path
# ---------------------------------------------------------------------------


class TestProcessFolderMultiDisc:
    def test_multi_disc_processes_each_disc(self, args, prompts, tmp_path):
        disc1 = tmp_path / "CD1"
        disc2 = tmp_path / "CD2"
        disc1.mkdir()
        disc2.mkdir()

        p = make_processor(args, prompts)
        p.folder_manager = Mock()
        p.folder_manager.onedrive_sync = None
        p.folder_manager.detect_multi_disc_structure = Mock(
            return_value=[
                AlbumFolder(
                    folder_path=str(disc1),
                    detected_disc_number=1,
                    parent_folder=str(tmp_path),
                ),
                AlbumFolder(
                    folder_path=str(disc2),
                    detected_disc_number=2,
                    parent_folder=str(tmp_path),
                ),
            ]
        )
        p.folder_manager.normalize_disc_folder_name = Mock(
            side_effect=lambda path, disc, dry_run=False: CommitResult(True, path)
        )
        p.folder_manager.is_folder_properly_named = Mock(return_value=True)
        p.folder_manager.get_album_info_from_files = Mock(return_value=(None, None))

        def fake_discover(folder_path):
            return [
                _af(disc=1 if "CD1" in folder_path else 2, path=folder_path + "/s.mp3")
            ]

        with (
            patch.object(p, "_discover_audio_files", side_effect=fake_discover),
            patch.object(p, "_process_disc") as mock_disc,
        ):
            p._process_folder(str(tmp_path))

        assert mock_disc.call_count == 2

    def test_empty_folder_prints_message(self, args, prompts, tmp_path):
        p = make_processor(args, prompts)
        p.folder_manager = Mock()
        p.folder_manager.detect_multi_disc_structure = Mock(
            return_value=[
                AlbumFolder(
                    folder_path=str(tmp_path),
                    detected_disc_number=None,
                    parent_folder=str(tmp_path.parent),
                )
            ]
        )

        with patch.object(p, "_discover_audio_files", return_value=[]):
            p._process_folder(str(tmp_path))

        prompts.print.assert_called()
        msg = prompts.print.call_args[0][0]
        assert "No audio files" in msg

    # "Disc 1" rather than "cd1", which is already "CD1" on a case-insensitive disk
    def _run_with_disc_folders(self, p, album, files=True):
        """Process an album with Disc 1 and Disc 2; return (discovered, processed) paths."""
        for name in ("Disc 1", "Disc 2"):
            (album / name).mkdir()
        discovered = []

        def fake_discover(folder_path):
            discovered.append(folder_path)
            has_audio = folder_path != str(album) and files
            return [_af(path=f"{folder_path}/s.mp3")] if has_audio else []

        with (
            patch.object(p, "_discover_audio_files", side_effect=fake_discover),
            patch.object(p, "_process_disc") as process_disc,
        ):
            p._process_folder_lookups(str(album), [])
        return discovered, [c.args[0].folder_path for c in process_disc.call_args_list]

    def test_renamed_disc_folders_are_processed_at_new_paths(
        self, args, prompts, tmp_path
    ):
        p = make_processor(args, prompts)
        discovered, processed = self._run_with_disc_folders(p, tmp_path)
        new_paths = [str(tmp_path / "CD1"), str(tmp_path / "CD2")]
        assert discovered == processed == new_paths
        assert sorted(d.name for d in tmp_path.iterdir()) == ["CD1", "CD2"]

    def test_dry_run_keeps_old_disc_paths(self, args, prompts, tmp_path):
        args.dry_run = True
        p = make_processor(args, prompts)
        discovered, processed = self._run_with_disc_folders(p, tmp_path)
        old_paths = [str(tmp_path / "Disc 1"), str(tmp_path / "Disc 2")]
        assert discovered == processed == old_paths
        assert sorted(d.name for d in tmp_path.iterdir()) == ["Disc 1", "Disc 2"]

    def test_failed_disc_rename_uses_old_path(self, args, prompts, tmp_path):
        p = make_processor(args, prompts)
        with patch.object(
            p.folder_manager,
            "normalize_disc_folder_name",
            return_value=CommitResult(False, "denied"),
        ):
            _, processed = self._run_with_disc_folders(p, tmp_path)
        assert processed == [str(tmp_path / "Disc 1"), str(tmp_path / "Disc 2")]
        assert p.stats.errors == []

    def test_disc_folder_without_audio_is_skipped(self, args, prompts, tmp_path):
        p = make_processor(args, prompts)
        discovered, processed = self._run_with_disc_folders(p, tmp_path, files=False)
        assert len(discovered) == 2
        assert processed == []


# ---------------------------------------------------------------------------
# _process_disc
# ---------------------------------------------------------------------------


class TestProcessDisc:
    def test_sets_disc_number_for_files_missing_it(self, args, prompts):
        p = make_processor(args, prompts)
        p.folder_manager = Mock()

        disc_folder = AlbumFolder(
            folder_path="/disc", detected_disc_number=2, parent_folder="/album"
        )
        af = AudioFile(
            file_path="/disc/s.mp3",
            format="mp3",
            current_tags=TrackMetadata(title="T", artist="A", album="B"),
        )

        with patch.object(p, "_process_files"):
            p._process_disc(disc_folder, [af])

        assert af.proposed_tags is not None
        assert af.proposed_tags.disc_number == 2


# ---------------------------------------------------------------------------
# _process_single_file_obj — no-ACR paths
# ---------------------------------------------------------------------------


class TestProcessSingleFileObjNoACR:
    def test_returns_folder_release_when_no_acr_result(self, args, prompts):
        args.skip_acr = False
        p = make_processor(args, prompts)
        p.acr_client = Mock()
        p.acr_client.recognize_with_retry = Mock(return_value=None)
        p.discogs_client = None

        prompts.handle_no_acr_match.return_value = NoACRMatchAction.SKIP

        af = _af(track=None)  # incomplete tags so needs_processing=True
        cached = object()  # sentinel for folder_release
        result = p._process_single_file_obj(af, cached)

        assert result is cached
        assert p.stats.files_skipped == 1

    def test_handle_no_acr_manual_sets_proposed(self, args, prompts):
        args.skip_acr = False
        p = make_processor(args, prompts)
        p.acr_client = Mock()
        p.acr_client.recognize_with_retry = Mock(return_value=None)
        p.discogs_client = None

        manual = TrackMetadata(title="M", artist="A", album="B", track_number=1)
        prompts.handle_no_acr_match.return_value = NoACRMatchAction.MANUAL
        prompts.get_manual_metadata.return_value = manual

        af = _af(track=None)  # incomplete tags so needs_processing=True
        p._process_single_file_obj(af)

        assert af.proposed_tags is manual

    def test_handle_no_acr_existing_with_artist(self, args, prompts):
        args.skip_acr = False
        p = make_processor(args, prompts)
        p.acr_client = Mock()
        p.acr_client.recognize_with_retry = Mock(return_value=None)
        p.discogs_client = None

        prompts.handle_no_acr_match.return_value = "existing"

        # No track_number → needs_processing=True; has artist so skips get_modified_search_query
        af = AudioFile(
            file_path="/f/s.mp3",
            format="mp3",
            current_tags=TrackMetadata(title="Song", artist="Artist", album="Album"),
        )
        p._process_single_file_obj(af)
        # Should not skip (artist was present)
        assert p.stats.files_skipped == 0

    @pytest.mark.parametrize("skip_acr", [False, True])
    @pytest.mark.parametrize("auto_yes", [False, True])
    def test_existing_tags_without_artist(self, args, prompts, skip_acr, auto_yes):
        """The artist is asked for, except under --yes; without one the file is skipped."""
        args.skip_acr = skip_acr
        p = make_processor(args, prompts)
        p.acr_client = None if skip_acr else Mock()
        if p.acr_client:
            p.acr_client.recognize_with_retry.return_value = None
        p.discogs_client = Mock()

        prompts.auto_yes = auto_yes
        prompts.handle_no_acr_match.return_value = NoACRMatchAction.EXISTING
        prompts.get_modified_search_query = Mock(return_value=("", ""))

        af = AudioFile(
            file_path="/f/s.mp3",
            format="mp3",
            current_tags=TrackMetadata(title="Song", artist=None, album="Album"),
        )
        p._process_single_file_obj(af)
        assert prompts.get_modified_search_query.called is not auto_yes
        assert p.stats.files_skipped == 1

    def test_handle_no_acr_quit_exits(self, args, prompts):
        args.skip_acr = False
        p = make_processor(args, prompts)
        p.acr_client = Mock()
        p.acr_client.recognize_with_retry = Mock(return_value=None)

        prompts.handle_no_acr_match.return_value = NoACRMatchAction.QUIT

        with pytest.raises(SystemExit):
            p._process_single_file_obj(_af(track=None))  # incomplete tags

    def test_acr_only_mode_sets_basic_tags(self, args, prompts):
        args.skip_acr = False
        p = make_processor(args, prompts)
        p.discogs_client = None

        acr = Mock(title="Song", artists=["Artist"], album="Album", confidence=0.9)
        p.acr_client = Mock()
        p.acr_client.recognize_with_retry = Mock(return_value=acr)

        af = _af(track=None)  # incomplete tags so needs_processing=True
        p._process_single_file_obj(af)

        assert af.proposed_tags is not None
        assert af.proposed_tags.title == "Song"


# ---------------------------------------------------------------------------
# _process_single_file_obj — discogs cached release paths
# ---------------------------------------------------------------------------


class TestProcessSingleFileObjCachedRelease:
    def _make_acr(self, title="Song", artist="Artist", album="Album"):
        return Mock(title=title, artists=[artist], album=album, confidence=0.9)

    def _make_release(self, title="Album"):
        track = DiscogsTrack(position="1", title="Song", track_number=1, disc_number=1)
        return DiscogsRelease(
            release_id=1,
            title=title,
            artists=["Artist"],
            year=2020,
            tracklist=[track],
            total_discs=1,
        )

    def test_uses_cached_release_when_track_matches(self, args, prompts):
        args.skip_acr = False
        p = make_processor(args, prompts)
        p.discogs_client = Mock()  # fixture sets skip_discogs=True so must override
        release = self._make_release()
        acr = self._make_acr()
        p.acr_client = Mock()
        p.acr_client.recognize_with_retry = Mock(return_value=acr)

        with patch(
            "processor.matching.match_track_from_cached_release", return_value=True
        ) as mock_m:
            result = p._process_single_file_obj(_af(track=None), folder_release=release)

        mock_m.assert_called_once()
        assert result is release

    def test_no_match_in_cached_release_handle_not_in_release(self, args, prompts):
        args.skip_acr = False
        p = make_processor(args, prompts)
        p.discogs_client = Mock()
        release = self._make_release()
        acr = self._make_acr()
        p.acr_client = Mock()
        p.acr_client.recognize_with_retry = Mock(return_value=acr)

        prompts.handle_track_not_in_release.return_value = TrackNotInReleaseAction.SKIP

        with patch(
            "processor.matching.match_track_from_cached_release", return_value=False
        ):
            result = p._process_single_file_obj(_af(track=None), folder_release=release)

        assert p.stats.files_skipped == 1
        assert result is release

    def test_no_match_in_cached_release_search_new(self, args, prompts):
        args.skip_acr = False
        p = make_processor(args, prompts)
        p.discogs_client = Mock()
        release = self._make_release()
        new_release = self._make_release("New Album")
        acr = self._make_acr()
        p.acr_client = Mock()
        p.acr_client.recognize_with_retry = Mock(return_value=acr)

        prompts.handle_track_not_in_release.return_value = (
            TrackNotInReleaseAction.SEARCH
        )

        with (
            patch(
                "processor.matching.match_track_from_cached_release", return_value=False
            ),
            patch(
                "processor.matching.search_and_match_discogs", return_value=new_release
            ),
        ):
            result = p._process_single_file_obj(_af(track=None), folder_release=release)

        assert result is new_release

    def test_no_match_in_cached_release_manual_entry(self, args, prompts):
        args.skip_acr = False
        p = make_processor(args, prompts)
        p.discogs_client = Mock()
        release = self._make_release()
        acr = self._make_acr()
        p.acr_client = Mock()
        p.acr_client.recognize_with_retry = Mock(return_value=acr)

        prompts.handle_track_not_in_release.return_value = (
            TrackNotInReleaseAction.MANUAL
        )
        manual_tags = TrackMetadata(
            title="Manual Song", artist="Artist", track_number=1
        )
        prompts.get_manual_metadata.return_value = manual_tags

        af = _af(track=None)
        with patch(
            "processor.matching.match_track_from_cached_release", return_value=False
        ):
            result = p._process_single_file_obj(af, folder_release=release)

        assert af.proposed_tags is manual_tags
        assert result is release

    def test_no_match_in_cached_release_manual_entry_cancelled(self, args, prompts):
        args.skip_acr = False
        p = make_processor(args, prompts)
        p.discogs_client = Mock()
        release = self._make_release()
        acr = self._make_acr()
        p.acr_client = Mock()
        p.acr_client.recognize_with_retry = Mock(return_value=acr)

        prompts.handle_track_not_in_release.return_value = (
            TrackNotInReleaseAction.MANUAL
        )
        prompts.get_manual_metadata.return_value = None

        af = _af(track=None)
        with patch(
            "processor.matching.match_track_from_cached_release", return_value=False
        ):
            result = p._process_single_file_obj(af, folder_release=release)

        assert af in p.stats.skipped_files
        assert result is release

    def test_no_match_in_cached_release_quit_exits(self, args, prompts):
        args.skip_acr = False
        p = make_processor(args, prompts)
        p.discogs_client = Mock()
        release = self._make_release()
        acr = self._make_acr()
        p.acr_client = Mock()
        p.acr_client.recognize_with_retry = Mock(return_value=acr)

        prompts.handle_track_not_in_release.return_value = TrackNotInReleaseAction.QUIT

        with patch(
            "processor.matching.match_track_from_cached_release", return_value=False
        ):
            with pytest.raises(SystemExit):
                p._process_single_file_obj(_af(track=None), folder_release=release)


# ---------------------------------------------------------------------------
# _search_and_match_discogs — early exits
# ---------------------------------------------------------------------------


class TestSearchAndMatchDiscogsEarlyExit:
    def test_no_artist_returns_none(self, args, prompts):
        p = make_processor(args, prompts)
        p.discogs_client = Mock()
        acr = Mock(title="Song", artists=[], album="Album")
        result = p._search_and_match_discogs(_af(), acr)
        assert result is None

    def test_no_releases_skip_increments_skipped(self, args, prompts):
        p = make_processor(args, prompts)
        p.discogs_client = Mock()
        p.discogs_client.find_best_release = Mock(return_value=[])
        prompts.handle_no_discogs_match.return_value = NoDiscogsMatchAction.SKIP
        acr = Mock(title="Song", artists=["Artist"], album="Album")
        result = p._search_and_match_discogs(_af(), acr)
        assert result is None
        assert p.stats.files_skipped == 1

    def test_no_releases_acr_only_sets_proposed(self, args, prompts):
        p = make_processor(args, prompts)
        p.discogs_client = Mock()
        p.discogs_client.find_best_release = Mock(return_value=[])
        prompts.handle_no_discogs_match.return_value = NoDiscogsMatchAction.ACR_ONLY
        prompts.prompt_missing_fields.side_effect = lambda m, f: m

        af = _af(track=1)
        acr = Mock(title="Song", artists=["Artist"], album="Album")
        p._search_and_match_discogs(af, acr)

        assert af.proposed_tags is not None
        assert af.proposed_tags.title == "Song"

    def test_manual_url_release_not_found_skips(self, args, prompts):
        p = make_processor(args, prompts)
        p.discogs_client = Mock()
        p.discogs_client.find_best_release = Mock(return_value=[])
        p.discogs_client.get_entity = Mock(return_value=None)
        prompts.handle_no_discogs_match.return_value = NoDiscogsMatchAction.MANUAL_URL
        prompts.get_discogs_url_or_id.return_value = (False, 999)
        acr = Mock(title="Song", artists=["Artist"], album="Album")
        result = p._search_and_match_discogs(_af(), acr)
        assert result is None
        assert p.stats.files_skipped == 1

    def test_no_releases_quit_exits(self, args, prompts):
        p = make_processor(args, prompts)
        p.discogs_client = Mock()
        p.discogs_client.find_best_release = Mock(return_value=[])
        prompts.handle_no_discogs_match.return_value = NoDiscogsMatchAction.QUIT
        acr = Mock(title="Song", artists=["Artist"], album="Album")
        with pytest.raises(SystemExit):
            p._search_and_match_discogs(_af(), acr)

    def test_no_releases_manual_sets_proposed(self, args, prompts):
        p = make_processor(args, prompts)
        p.discogs_client = Mock()
        p.discogs_client.find_best_release = Mock(return_value=[])
        manual = TrackMetadata(title="M", artist="A", album="B", track_number=1)
        prompts.handle_no_discogs_match.return_value = NoDiscogsMatchAction.MANUAL
        prompts.get_manual_metadata.return_value = manual
        acr = Mock(title="Song", artists=["Artist"], album="Album")
        af = _af()
        p._search_and_match_discogs(af, acr)
        assert af.proposed_tags is manual


# ---------------------------------------------------------------------------
# _search_and_match_discogs — manual_url in release selection
# ---------------------------------------------------------------------------


class TestSearchAndMatchDiscogsManualUrl:
    def _make_release(self, title="Album"):
        track = DiscogsTrack(position="1", title="Song", track_number=1, disc_number=1)
        return DiscogsRelease(
            release_id=1,
            title=title,
            artists=["Artist"],
            year=2020,
            tracklist=[track],
            total_discs=1,
        )

    def test_manual_url_in_candidate_selection(self, args, prompts):
        p = make_processor(args, prompts)
        release = self._make_release()
        track = release.tracklist[0]

        p.discogs_client = Mock()
        p.discogs_client.find_best_release = Mock(return_value=[release])
        p.discogs_client.match_track_to_release = Mock(return_value=track)
        p.discogs_client.get_entity = Mock(return_value=release)
        prompts.show_discogs_candidates.return_value = DiscogsCandidateAction.MANUAL_URL
        prompts.get_discogs_url_or_id.return_value = (False, 1)
        prompts.prompt_missing_fields.side_effect = lambda m, f: m

        af = _af()
        acr = Mock(title="Song", artists=["Artist"], album="Album")
        result = p._search_and_match_discogs(af, acr)
        assert result is release

    def test_manual_url_no_id_skips(self, args, prompts):
        p = make_processor(args, prompts)
        release = self._make_release()
        track = release.tracklist[0]

        p.discogs_client = Mock()
        p.discogs_client.find_best_release = Mock(return_value=[release])
        p.discogs_client.match_track_to_release = Mock(return_value=track)
        prompts.show_discogs_candidates.return_value = DiscogsCandidateAction.MANUAL_URL
        prompts.get_discogs_url_or_id.return_value = None

        af = _af()
        acr = Mock(title="Song", artists=["Artist"], album="Album")
        result = p._search_and_match_discogs(af, acr)
        assert result is None
        assert p.stats.files_skipped == 1

    def test_candidate_selection_none_skips(self, args, prompts):
        p = make_processor(args, prompts)
        release = self._make_release()
        track = release.tracklist[0]

        p.discogs_client = Mock()
        p.discogs_client.find_best_release = Mock(return_value=[release])
        p.discogs_client.match_track_to_release = Mock(return_value=track)
        prompts.show_discogs_candidates.return_value = DiscogsCandidateAction.SKIP

        af = _af()
        acr = Mock(title="Song", artists=["Artist"], album="Album")
        result = p._search_and_match_discogs(af, acr)
        assert result is None
        assert p.stats.files_skipped == 1


# ---------------------------------------------------------------------------
# _match_track_from_cached_release — force path
# ---------------------------------------------------------------------------


class TestMatchTrackFromCachedReleaseForce:
    def test_force_override_declined_returns_true_no_proposed_change(
        self, args, prompts
    ):
        args.force = True
        p = make_processor(args, prompts)

        complete_tags = TrackMetadata(
            title="T",
            artist="A",
            album="B",
            track_number=5,
        )
        af = AudioFile(file_path="/f/s.mp3", format="mp3", current_tags=complete_tags)

        track = DiscogsTrack(position="1", title="T", track_number=1, disc_number=1)
        release = DiscogsRelease(
            release_id=1,
            title="B",
            artists=["A"],
            year=2020,
            tracklist=[track],
            total_discs=1,
        )

        p.discogs_client = Mock()
        p.discogs_client.match_track_to_release = Mock(return_value=track)
        prompts.confirm_force_override.return_value = False
        prompts.prompt_missing_fields.side_effect = lambda m, f: m

        result = p._match_track_from_cached_release(
            af, release, Mock(title="T", artists=["A"])
        )
        assert result is True
        assert af.proposed_tags is None  # not set when override declined


# ---------------------------------------------------------------------------
# _apply_tag_changes — RuntimeError path
# ---------------------------------------------------------------------------


class TestApplyTagChangesRuntimeError:
    def test_runtime_error_stops_processing_records_error(self, args, prompts):
        p = make_processor(args, prompts)
        p.id3_handler = Mock()
        p.id3_handler.write_tags = Mock(side_effect=RuntimeError("write backup failed"))
        p.folder_manager = Mock()
        p.folder_manager.infer_disc_info_from_path = Mock(return_value=None)

        a = _af(path="/f/a.mp3")
        b = _af(path="/f/b.mp3")
        a.proposed_tags = TrackMetadata(title="New A")
        b.proposed_tags = TrackMetadata(title="New B")

        p._apply_tag_changes([a, b])

        assert len(p.stats.errors) == 1
        # Second file should NOT have been attempted
        assert p.id3_handler.write_tags.call_count == 1


# ---------------------------------------------------------------------------
# _push_tag_writes_to_onedrive
# ---------------------------------------------------------------------------


class TestPushTagWritesToOneDrive:
    def test_skips_when_no_onedrive_sync(self, args, prompts):
        p = make_processor(args, prompts)
        p.folder_manager = Mock()
        p.folder_manager.onedrive_sync = None
        p._push_tag_writes_to_onedrive([_af()])  # should not raise

    def test_queues_folder_when_sync_enabled(self, args, prompts):
        p = make_processor(args, prompts)
        sync = Mock()
        p.folder_manager = FolderManager(onedrive_sync=sync)

        p._push_tag_writes_to_onedrive([_af(path="/f/s.mp3")])

        assert p.folder_manager.pending_sync == [Path("/f").resolve()]

    def test_prints_nothing_immediately(self, args, prompts):
        p = make_processor(args, prompts)
        sync = Mock()
        p.folder_manager = FolderManager(onedrive_sync=sync)

        p._push_tag_writes_to_onedrive([_af()])

        prompts.print.assert_not_called()


# ---------------------------------------------------------------------------
# _backfill_disc_info
# ---------------------------------------------------------------------------


class TestBackfillDiscInfo:
    def test_fills_disc_info_from_path(self, args, prompts):
        p = make_processor(args, prompts)
        p.folder_manager = Mock()
        p.folder_manager.infer_disc_info_from_path = Mock(return_value=(2, 3))

        af = _af(disc=None, total_discs=None)
        p._backfill_disc_info([af])

        assert af.proposed_tags is not None
        assert af.proposed_tags.disc_number == 2
        assert af.proposed_tags.total_discs == 3

    def test_skips_files_with_complete_disc_info(self, args, prompts):
        p = make_processor(args, prompts)
        p.folder_manager = Mock()
        p.folder_manager.infer_disc_info_from_path = Mock(return_value=(2, 3))

        af = _af(disc=1, total_discs=2)
        p._backfill_disc_info([af])

        p.folder_manager.infer_disc_info_from_path.assert_not_called()


# ---------------------------------------------------------------------------
# _handle_file_renames
# ---------------------------------------------------------------------------


class TestHandleFileRenames:
    def test_generate_filename_none_skips(self, args, prompts):
        p = make_processor(args, prompts)
        p.folder_manager = Mock()
        p.folder_manager.should_rename_file = Mock(return_value=True)
        p.folder_manager.generate_filename = Mock(return_value=None)

        p._handle_file_renames([_af()])

        prompts.confirm_file_renames.assert_not_called()

    def test_confirm_false_skips_rename(self, args, prompts):
        p = make_processor(args, prompts)
        p.folder_manager = Mock()
        p.folder_manager.should_rename_file = Mock(return_value=True)
        p.folder_manager.generate_filename = Mock(return_value="new.mp3")
        prompts.confirm_file_renames.return_value = False

        p._handle_file_renames([_af()])

        p.folder_manager.rename_audio_file.assert_not_called()

    def test_dry_run_prints_without_renaming(self, args, prompts):
        args.dry_run = True
        p = make_processor(args, prompts)
        p.folder_manager = Mock()
        p.folder_manager.should_rename_file = Mock(return_value=True)
        p.folder_manager.generate_filename = Mock(return_value="new.mp3")
        prompts.confirm_file_renames.return_value = True

        p._handle_file_renames([_af()])

        p.folder_manager.rename_audio_file.assert_not_called()
        prompts.print.assert_called()
        assert "DRY RUN" in prompts.print.call_args[0][0]

    def test_failed_rename_records_error(self, args, prompts):
        p = make_processor(args, prompts)
        p.folder_manager = Mock()
        p.folder_manager.should_rename_file = Mock(return_value=True)
        p.folder_manager.generate_filename = Mock(return_value="new.mp3")
        p.folder_manager.rename_audio_file = Mock(
            return_value=CommitResult(False, "permission denied")
        )
        prompts.confirm_file_renames.return_value = True

        p._handle_file_renames([_af()])

        assert len(p.stats.errors) == 1
        assert "permission denied" in p.stats.errors[0]

    def test_already_correct_name_message(self, args, prompts):
        p = make_processor(args, prompts)
        p.folder_manager = Mock()
        p.folder_manager.should_rename_file = Mock(return_value=True)
        p.folder_manager.generate_filename = Mock(return_value="new.mp3")
        p.folder_manager.rename_audio_file = Mock(
            return_value=CommitResult(True, "any text", unchanged=True)
        )
        prompts.confirm_file_renames.return_value = True

        p._handle_file_renames([_af()])

        assert "already correct" in prompts.print.call_args[0][0]


# ---------------------------------------------------------------------------
# _handle_folder_rename
# ---------------------------------------------------------------------------


class TestHandleFolderRename:
    def test_skips_when_already_properly_named(self, args, prompts, tmp_path):
        p = make_processor(args, prompts)
        p.folder_manager = Mock()
        p.folder_manager.is_folder_properly_named = Mock(return_value=True)
        p.folder_manager.get_album_info_from_files = Mock(return_value=(None, None))

        p._handle_folder_rename(str(tmp_path), [])

        prompts.confirm_folder_rename.assert_not_called()

    def test_skips_when_no_year_or_album(self, args, prompts, tmp_path):
        p = make_processor(args, prompts)
        p.folder_manager = Mock()
        p.folder_manager.is_folder_properly_named = Mock(return_value=False)
        p.folder_manager.get_album_info_from_files = Mock(return_value=(None, None))

        p._handle_folder_rename(str(tmp_path), [])

        prompts.confirm_folder_rename.assert_not_called()

    def test_single_disc_rename_confirmed(self, args, prompts, tmp_path):
        p = make_processor(args, prompts)
        p.folder_manager = Mock()
        p.folder_manager.is_folder_properly_named = Mock(return_value=False)
        p.folder_manager.get_album_info_from_files = Mock(return_value=(2020, "Album"))
        p.folder_manager.detect_multi_disc_from_metadata = Mock(return_value=1)
        p.folder_manager.generate_folder_name = Mock(return_value="2020 - Album")
        p.folder_manager.rename_folder = Mock(return_value=CommitResult(True, "ok"))

        prompts.confirm_folder_rename.return_value = True
        p._handle_folder_rename(str(tmp_path), [])

        p.folder_manager.rename_folder.assert_called_once()
        assert p.stats.folders_renamed == 1

    def test_single_disc_rename_dry_run(self, args, prompts, tmp_path):
        args.dry_run = True
        p = make_processor(args, prompts)
        p.folder_manager = Mock()
        p.folder_manager.is_folder_properly_named = Mock(return_value=False)
        p.folder_manager.get_album_info_from_files = Mock(return_value=(2020, "Album"))
        p.folder_manager.detect_multi_disc_from_metadata = Mock(return_value=1)
        p.folder_manager.generate_folder_name = Mock(return_value="2020 - Album")

        prompts.confirm_folder_rename.return_value = True
        p._handle_folder_rename(str(tmp_path / "Old Album"), [])

        p.folder_manager.rename_folder = Mock()  # should not be called
        prompts.print.assert_called()
        assert "DRY RUN" in prompts.print.call_args[0][0]

    def test_multi_disc_rename_confirmed(self, args, prompts, tmp_path):
        p = make_processor(args, prompts)
        p.folder_manager = Mock()
        p.folder_manager.is_folder_properly_named = Mock(return_value=False)
        p.folder_manager.get_album_info_from_files = Mock(return_value=(2020, "Album"))
        p.folder_manager.detect_multi_disc_from_metadata = Mock(return_value=2)
        p.folder_manager.generate_folder_name = Mock(return_value="2020 - Album")
        p.folder_manager.reorganize_multi_disc_album = Mock(
            return_value=(True, "2020 - Album")
        )

        prompts.confirm_folder_rename.return_value = True
        p._handle_folder_rename(str(tmp_path), [])

        p.folder_manager.reorganize_multi_disc_album.assert_called_once()
        assert p.stats.folders_renamed == 1

    def test_folder_rename_failure_records_error(self, args, prompts, tmp_path):
        p = make_processor(args, prompts)
        p.folder_manager = Mock()
        p.folder_manager.is_folder_properly_named = Mock(return_value=False)
        p.folder_manager.get_album_info_from_files = Mock(return_value=(2020, "Album"))
        p.folder_manager.detect_multi_disc_from_metadata = Mock(return_value=1)
        p.folder_manager.generate_folder_name = Mock(return_value="2020 - Album")
        p.folder_manager.rename_folder = Mock(
            return_value=CommitResult(False, "locked")
        )

        prompts.confirm_folder_rename.return_value = True
        p._handle_folder_rename(str(tmp_path / "Old"), [])

        assert len(p.stats.errors) == 1
        assert "locked" in p.stats.errors[0]


# ---------------------------------------------------------------------------
# _discover_audio_files — malformed file handling
# ---------------------------------------------------------------------------


class TestDiscoverAudioFilesMalformed:
    def test_malformed_file_tracked_and_skipped(self, args, prompts, tmp_path):
        p = make_processor(args, prompts)
        f = tmp_path / "bad.mp3"
        f.touch()

        p.id3_handler = Mock()
        p.id3_handler.read_tags = Mock(side_effect=Exception("corrupt"))

        with (
            patch("main.ID3Handler.is_supported", return_value=True),
            patch("main.ID3Handler.get_format", return_value="mp3"),
        ):
            files = p._discover_audio_files(str(tmp_path))

        assert files == []
        assert str(f) in p.stats.malformed_files


# ---------------------------------------------------------------------------
# _process_recursive
# ---------------------------------------------------------------------------


class TestDiscoverAudioFilesOrder:
    def test_unnumbered_file_sorts_after_track_998(self, args, prompts, tmp_path):
        p = make_processor(args, prompts)
        numbers = {"a.mp3": None, "b.mp3": 998, "c.mp3": 1}
        for name in numbers:
            (tmp_path / name).touch()
        with patch.object(
            p.id3_handler,
            "read_tags",
            side_effect=lambda f: TrackMetadata(track_number=numbers[Path(f).name]),
        ):
            files = p._discover_audio_files(str(tmp_path))
        assert [Path(af.file_path).name for af in files] == ["c.mp3", "b.mp3", "a.mp3"]


class TestProcessRecursive:
    def test_finds_and_processes_subfolders(self, args, prompts, tmp_path):
        sub = tmp_path / "album"
        sub.mkdir()
        (sub / "song.mp3").touch()

        args.recursive = True

        p = make_processor(args, prompts)
        processed = []

        with (
            patch.object(p, "_process_folder", side_effect=processed.append),
            patch("main.ID3Handler.SUPPORTED_EXTENSIONS", [".mp3"]),
        ):
            p._process_recursive(str(tmp_path))

        assert str(sub) in processed

    def test_skips_root_unless_include_root(self, args, prompts, tmp_path):
        (tmp_path / "song.mp3").touch()
        args.recursive = True
        args.include_root = False

        p = make_processor(args, prompts)
        processed = []

        with (
            patch.object(p, "_process_folder", side_effect=processed.append),
            patch("main.ID3Handler.SUPPORTED_EXTENSIONS", [".mp3"]),
        ):
            p._process_recursive(str(tmp_path))

        assert str(tmp_path) not in processed


# ---------------------------------------------------------------------------
# _filter_folders_from_start — parent fallback
# ---------------------------------------------------------------------------


class TestFilterFoldersFromStartParentFallback:
    def test_start_at_parent_of_subfolder(self, args, prompts, tmp_path):
        """When start_at is a parent directory of folders in the list, start from first match."""
        sub_a = tmp_path / "group_a" / "album1"
        sub_b = tmp_path / "group_a" / "album2"
        sub_a.mkdir(parents=True)
        sub_b.mkdir(parents=True)

        p = make_processor(args, prompts)
        folders = [str(sub_a), str(sub_b)]
        start_at = tmp_path / "group_a"

        result = p._filter_folders_from_start(folders, start_at)

        assert result == folders


# ---------------------------------------------------------------------------
# main() function
# ---------------------------------------------------------------------------


class TestMainFunction:
    def test_missing_config_exits(self, tmp_path):
        f = tmp_path / "song.mp3"
        f.touch()
        with (
            patch("sys.argv", ["main.py", str(f), "--skip-discogs"]),
            patch("main.load_config", return_value={}),
            patch("main.validate_config", return_value=["ACRCLOUD_ACCESS_KEY"]),
        ):
            with pytest.raises(SystemExit) as exc:
                main()
            assert exc.value.code == 1

    def test_nonexistent_path_exits(self, tmp_path):
        with patch("sys.argv", ["main.py", str(tmp_path / "nonexistent.mp3")]):
            with pytest.raises(SystemExit):
                main()

    def test_start_at_without_recursive_warns(self, tmp_path):
        f = tmp_path / "song.mp3"
        f.touch()
        start = tmp_path
        with (
            patch("sys.argv", ["main.py", str(f), "--start-at", str(start)]),
            patch("main.load_config", return_value={}),
            patch("main.validate_config", return_value=[]),
            patch("main.InteractivePrompts"),
            patch("main.ID3Processor") as MockProc,
        ):
            MockProc.return_value.process = Mock()
            main()  # should not raise — warning only

    def test_start_at_nonexistent_exits(self, tmp_path):
        f = tmp_path / "song.mp3"
        f.touch()
        with patch(
            "sys.argv",
            ["main.py", str(f), "--recursive", "--start-at", str(tmp_path / "nope")],
        ):
            with pytest.raises(SystemExit):
                main()

    def test_mirror_onedrive_without_root_exits(self, tmp_path):
        f = tmp_path / "song.mp3"
        f.touch()
        with patch("sys.argv", ["main.py", str(f), "--mirror-onedrive"]):
            with pytest.raises(SystemExit):
                main()

    def test_mirror_onedrive_nonexistent_root_exits(self, tmp_path):
        f = tmp_path / "song.mp3"
        f.touch()
        with patch(
            "sys.argv",
            [
                "main.py",
                str(f),
                "--mirror-onedrive",
                "--onedrive-root",
                str(tmp_path / "nope"),
            ],
        ):
            with pytest.raises(SystemExit):
                main()

    def test_sync_only_without_root_exits(self, tmp_path):
        folder = tmp_path / "album"
        folder.mkdir()
        with patch("sys.argv", ["main.py", str(folder), "--sync-only"]):
            with pytest.raises(SystemExit):
                main()

    def test_sync_only_nonexistent_root_exits(self, tmp_path):
        folder = tmp_path / "album"
        folder.mkdir()
        with patch(
            "sys.argv",
            [
                "main.py",
                str(folder),
                "--sync-only",
                "--onedrive-root",
                str(tmp_path / "nope"),
            ],
        ):
            with pytest.raises(SystemExit):
                main()

    def test_sync_only_runs_sync_folder_and_exits(self, tmp_path):
        folder = tmp_path / "album"
        folder.mkdir()
        with (
            patch(
                "sys.argv",
                [
                    "main.py",
                    str(folder),
                    "--sync-only",
                    "--onedrive-root",
                    str(tmp_path),
                ],
            ),
            patch("main.OneDriveSync") as MockSync,
            patch("main.load_config") as mock_load_config,
        ):
            MockSync.return_value.sync_folder = Mock(
                return_value=RcloneResult(True, "synced")
            )
            with pytest.raises(SystemExit) as exc_info:
                main()
            assert exc_info.value.code == 0

        MockSync.return_value.sync_folder.assert_called_once()
        called_path = MockSync.return_value.sync_folder.call_args[0][0]
        assert Path(called_path) == folder
        mock_load_config.assert_not_called()

    def test_sync_only_failure_exits_nonzero(self, tmp_path):
        folder = tmp_path / "album"
        folder.mkdir()
        with (
            patch(
                "sys.argv",
                [
                    "main.py",
                    str(folder),
                    "--sync-only",
                    "--onedrive-root",
                    str(tmp_path),
                ],
            ),
            patch("main.OneDriveSync") as MockSync,
        ):
            MockSync.return_value.sync_folder = Mock(
                return_value=RcloneResult(False, "rclone exit 1: boom")
            )
            with pytest.raises(SystemExit) as exc:
                main()
        assert exc.value.code == 1

    def test_keyboard_interrupt_exits(self, tmp_path):
        f = tmp_path / "song.mp3"
        f.touch()
        with (
            patch("sys.argv", ["main.py", str(f), "--skip-acr", "--skip-discogs"]),
            patch("main.load_config", return_value={}),
            patch("main.validate_config", return_value=[]),
            patch("main.InteractivePrompts"),
            patch("main.ID3Processor") as MockProc,
        ):
            MockProc.return_value.process = Mock(side_effect=KeyboardInterrupt)
            with pytest.raises(SystemExit) as exc:
                main()
            assert exc.value.code == 1

    def test_rename_only_sets_skip_flags(self, tmp_path):
        f = tmp_path / "song.mp3"
        f.touch()
        captured_args = []
        with (
            patch("sys.argv", ["main.py", str(f), "--rename-only"]),
            patch("main.load_config", return_value={}),
            patch("main.validate_config", return_value=[]),
            patch("main.InteractivePrompts"),
            patch("main.ID3Processor") as MockProc,
        ):
            MockProc.return_value.process = Mock()

            def capture_init(a, prompts, **kwargs):
                captured_args.append(a)
                return Mock(process=Mock())

            MockProc.side_effect = capture_init
            main()

        assert captured_args[0].skip_acr is True
        assert captured_args[0].skip_discogs is True

    def test_edit_only_sets_skip_flags(self, tmp_path):
        f = tmp_path / "song.mp3"
        f.touch()
        captured_args = []
        with (
            patch("sys.argv", ["main.py", str(f), "--edit-only"]),
            patch("main.load_config", return_value={}),
            patch("main.validate_config", return_value=[]),
            patch("main.InteractivePrompts"),
            patch("main.ID3Processor") as MockProc,
        ):
            MockProc.return_value.process = Mock()

            def capture_init(a, prompts, **kwargs):
                captured_args.append(a)
                return Mock(process=Mock())

            MockProc.side_effect = capture_init
            main()

        assert captured_args[0].skip_acr is True
        assert captured_args[0].skip_discogs is True

    def test_rename_only_and_edit_only_mutually_exclusive(self, tmp_path):
        f = tmp_path / "song.mp3"
        f.touch()
        with patch("sys.argv", ["main.py", str(f), "--rename-only", "--edit-only"]):
            with pytest.raises(SystemExit):
                main()

    def test_mirror_onedrive_creates_onedrive_sync(self, tmp_path):
        f = tmp_path / "song.mp3"
        f.touch()
        onedrive_root = tmp_path  # exists and is a directory
        captured_args = []
        with (
            patch(
                "sys.argv",
                [
                    "main.py",
                    str(f),
                    "--mirror-onedrive",
                    "--onedrive-root",
                    str(onedrive_root),
                    "--skip-acr",
                    "--skip-discogs",
                ],
            ),
            patch("main.load_config", return_value={}),
            patch("main.validate_config", return_value=[]),
            patch("main.InteractivePrompts"),
            patch("main.ID3Processor") as MockProc,
        ):
            MockProc.return_value.process = Mock()

            def capture_init(a, prompts, **kwargs):
                captured_args.append(a)
                return Mock(process=Mock())

            MockProc.side_effect = capture_init
            main()

        assert captured_args[0].mirror_onedrive is True
        assert captured_args[0].onedrive_root == str(onedrive_root)

    def test_mirror_onedrive_reaches_the_folder_manager(self, tmp_path):
        argv = ["main.py", str(tmp_path), "--mirror-onedrive"]
        argv += ["--onedrive-root", str(tmp_path), "--skip-acr", "--skip-discogs"]
        with (
            patch("sys.argv", argv),
            patch("main.load_config", return_value={}),
            patch("main.validate_config", return_value=[]),
            patch("main.InteractivePrompts"),
            patch("main.OneDriveSync") as MockSync,
            patch("main.ID3Processor") as MockProc,
        ):
            main()
        folder_manager = MockProc.call_args.kwargs["folder_manager"]
        assert folder_manager.onedrive_sync is MockSync.return_value


# ---------------------------------------------------------------------------
# processor.matching — remaining coverage gaps
# ---------------------------------------------------------------------------


def _match_release(title="Album", track_title="Song", track_number=1, total_discs=1):
    track = DiscogsTrack(
        position="1", title=track_title, track_number=track_number, disc_number=1
    )
    return DiscogsRelease(
        release_id=1,
        title=title,
        artists=["Artist"],
        year=2020,
        tracklist=[track],
        total_discs=total_discs,
    )


class TestMatchTrackFromCachedReleaseFallbackTitle:
    def test_falls_back_to_current_tags_title(self, args, prompts):
        p = make_processor(args, prompts)
        release = _match_release()
        good_track = release.tracklist[0]

        p.discogs_client = Mock()
        p.discogs_client.match_track_to_release = Mock(side_effect=[None, good_track])
        prompts.prompt_missing_fields.side_effect = lambda m, f: m

        af = _af(title="Different Title", track=None)
        acr = Mock(title="ACR Title", artists=["Artist"])

        result = p._match_track_from_cached_release(af, release, acr)

        assert result is True
        assert af.proposed_tags.title == "Song"
        assert p.discogs_client.match_track_to_release.call_count == 2
        p.discogs_client.match_track_to_release.assert_any_call(release, "ACR Title")
        p.discogs_client.match_track_to_release.assert_any_call(
            release, "Different Title"
        )


class TestVinylSplit:
    def _release(self, release_id=1):
        release = _match_release(total_discs=2)
        release.release_id = release_id
        release.has_vinyl_discs = True
        release.tracklist[0].disc_number = 2
        release.tracklist[0].sequential_number = 9
        return release

    def _position(self, p, release):
        return _track_position(p, _af(), release, release.tracklist[0])

    @pytest.mark.parametrize(
        "answer, expected", [(True, (1, 2, 2)), (False, (9, None, None))]
    )
    def test_answer_decides_numbering_and_is_asked_once(
        self, args, prompts, answer, expected
    ):
        prompts.confirm_vinyl_split.return_value = answer
        p = make_processor(args, prompts)
        release = self._release()
        assert self._position(p, release) == expected
        assert self._position(p, release) == expected
        prompts.confirm_vinyl_split.assert_called_once_with(release)

    def test_another_release_asks_again(self, args, prompts):
        prompts.confirm_vinyl_split.side_effect = [True, False]
        p = make_processor(args, prompts)
        assert self._position(p, self._release(1)) == (1, 2, 2)
        assert self._position(p, self._release(2)) == (9, None, None)
        assert prompts.confirm_vinyl_split.call_count == 2


def _printed(prompts):
    return " ".join(str(c.args[0]) for c in prompts.print.call_args_list if c.args)


class TestUnnumberedDiscogsTrack:
    def test_cached_release_unnumbered_track_prompts_with_hint(self, args, prompts):
        p = make_processor(args, prompts)
        release = _match_release(track_number=None)
        release.tracklist[0].position = "3a"
        release.tracklist[0].sequential_number = 1
        p.discogs_client = Mock()
        p.discogs_client.match_track_to_release = Mock(
            return_value=release.tracklist[0]
        )

        af = _af(title="Song", track=None)
        result = p._match_track_from_cached_release(af, release, Mock(title="Song"))

        assert result is True
        prompts.prompt_missing_fields.assert_called_once()
        prompts.handle_track_not_in_release.assert_not_called()
        assert 'Discogs position "3a" not understood' in _printed(prompts)
        assert "#1 of 1" in _printed(prompts)

    def test_no_hint_when_track_numbered(self, args, prompts):
        p = make_processor(args, prompts)
        release = _match_release(track_number=1)
        p.discogs_client = Mock()
        p.discogs_client.match_track_to_release = Mock(
            return_value=release.tracklist[0]
        )

        p._match_track_from_cached_release(_af(), release, Mock(title="Song"))

        assert "not understood" not in _printed(prompts)

    def test_fallback_none_keeps_first_unnumbered_match(self, args, prompts):
        p = make_processor(args, prompts)
        release = _match_release(track_title="First", track_number=None)
        p.discogs_client = Mock()
        p.discogs_client.match_track_to_release = Mock(
            side_effect=[release.tracklist[0], None]
        )

        af = _af(title="Other", track=None)
        assert p._match_track_from_cached_release(af, release, Mock(title="X"))
        assert af.proposed_tags.title == "First"

    def test_fallback_numbered_replaces_unnumbered(self, args, prompts):
        p = make_processor(args, prompts)
        release = _match_release(track_title="First", track_number=None)
        numbered = DiscogsTrack(
            position="2", title="Second", track_number=2, disc_number=1
        )
        p.discogs_client = Mock()
        p.discogs_client.match_track_to_release = Mock(
            side_effect=[release.tracklist[0], numbered]
        )

        af = _af(title="Other", track=None)
        assert p._match_track_from_cached_release(af, release, Mock(title="X"))
        assert af.proposed_tags.title == "Second"
        assert af.proposed_tags.track_number == 2

    def test_search_keeps_release_with_unnumbered_track(self, args, prompts):
        p = make_processor(args, prompts)
        release = _match_release(track_number=None)
        p.discogs_client = Mock()
        p.discogs_client.find_best_release = Mock(return_value=[release])
        p.discogs_client.match_track_to_release = Mock(
            return_value=release.tracklist[0]
        )
        prompts.show_discogs_candidates.return_value = DiscogsCandidateAction.SKIP

        p._search_and_match_discogs(_af(), Mock(title="Song", artists=["Artist"]))

        prompts.show_discogs_candidates.assert_called_once_with([release])
        prompts.handle_no_discogs_match.assert_not_called()

    def test_search_orders_numbered_releases_first(self, args, prompts):
        p = make_processor(args, prompts)
        unnumbered = _match_release(title="U", track_number=None)
        numbered = _match_release(title="N", track_number=1)
        p.discogs_client = Mock()
        p.discogs_client.find_best_release = Mock(return_value=[unnumbered, numbered])
        p.discogs_client.match_track_to_release = Mock(
            side_effect=[unnumbered.tracklist[0], numbered.tracklist[0]]
        )
        prompts.show_discogs_candidates.return_value = DiscogsCandidateAction.SKIP

        p._search_and_match_discogs(_af(), Mock(title="Song", artists=["Artist"]))

        prompts.show_discogs_candidates.assert_called_once_with([numbered, unnumbered])


class TestSearchAndMatchDiscogsNoReleasesBranch:
    def test_acr_only_proposed_none_skips(self, args, prompts):
        p = make_processor(args, prompts)
        p.discogs_client = Mock()
        p.discogs_client.find_best_release = Mock(return_value=[])
        prompts.handle_no_discogs_match.return_value = NoDiscogsMatchAction.ACR_ONLY
        prompts.prompt_missing_fields.side_effect = lambda m, f: None

        af = _af()
        acr = Mock(title="Song", artists=["Artist"], album="Album")
        result = p._search_and_match_discogs(af, acr)

        assert result is None
        assert p.stats.files_skipped == 1
        assert af.proposed_tags is None

    def test_manual_url_fetch_succeeds_then_no_matchable_releases(self, args, prompts):
        p = make_processor(args, prompts)
        release = _match_release(track_title="No Match")
        p.discogs_client = Mock()
        p.discogs_client.find_best_release = Mock(return_value=[])
        p.discogs_client.get_entity = Mock(return_value=release)
        p.discogs_client.match_track_to_release = Mock(return_value=None)
        prompts.handle_no_discogs_match.side_effect = [
            NoDiscogsMatchAction.MANUAL_URL,
            NoDiscogsMatchAction.SKIP,
        ]
        prompts.get_discogs_url_or_id.return_value = (True, 42)

        af = _af()
        acr = Mock(title="Song", artists=["Artist"], album="Album")
        result = p._search_and_match_discogs(af, acr)

        p.discogs_client.get_entity.assert_called_once_with(42, True)
        assert result is None
        assert p.stats.files_skipped == 1

    def test_manual_url_no_parsed_id_skips(self, args, prompts):
        p = make_processor(args, prompts)
        p.discogs_client = Mock()
        p.discogs_client.find_best_release = Mock(return_value=[])
        prompts.handle_no_discogs_match.return_value = NoDiscogsMatchAction.MANUAL_URL
        prompts.get_discogs_url_or_id.return_value = None

        af = _af()
        acr = Mock(title="Song", artists=["Artist"], album="Album")
        result = p._search_and_match_discogs(af, acr)

        assert result is None
        assert p.stats.files_skipped == 1

    def test_retry_still_no_releases_returns_none(self, args, prompts):
        p = make_processor(args, prompts)
        p.discogs_client = Mock()
        p.discogs_client.find_best_release = Mock(return_value=[])
        prompts.handle_no_discogs_match.return_value = NoDiscogsMatchAction.RETRY
        prompts.get_modified_search_query.return_value = ("Artist", "Song")

        af = _af()
        acr = Mock(title="Song", artists=["Artist"], album="Album")
        result = p._search_and_match_discogs(af, acr)

        assert result is None
        assert p.discogs_client.find_best_release.call_count == 2


class TestSearchAndMatchDiscogsWhileLoopBranches:
    def test_acr_only_in_while_loop(self, args, prompts):
        p = make_processor(args, prompts)
        release = _match_release(track_title="No Match")
        p.discogs_client = Mock()
        p.discogs_client.find_best_release = Mock(return_value=[release])
        p.discogs_client.match_track_to_release = Mock(return_value=None)
        prompts.handle_no_discogs_match.return_value = NoDiscogsMatchAction.ACR_ONLY
        prompts.prompt_missing_fields.side_effect = lambda m, f: m

        af = _af()
        acr = Mock(title="Song", artists=["Artist"], album="Album")
        result = p._search_and_match_discogs(af, acr)

        assert result is None
        assert af.proposed_tags is not None
        assert af.proposed_tags.title == "Song"

    def test_acr_only_in_while_loop_proposed_none_skips(self, args, prompts):
        p = make_processor(args, prompts)
        release = _match_release(track_title="No Match")
        p.discogs_client = Mock()
        p.discogs_client.find_best_release = Mock(return_value=[release])
        p.discogs_client.match_track_to_release = Mock(return_value=None)
        prompts.handle_no_discogs_match.return_value = NoDiscogsMatchAction.ACR_ONLY
        prompts.prompt_missing_fields.side_effect = lambda m, f: None

        af = _af()
        acr = Mock(title="Song", artists=["Artist"], album="Album")
        result = p._search_and_match_discogs(af, acr)

        assert result is None
        assert p.stats.files_skipped == 1
        assert af.proposed_tags is None

    def test_manual_url_fetch_fails_in_while_loop_then_skip(self, args, prompts):
        p = make_processor(args, prompts)
        release = _match_release(track_title="No Match")
        p.discogs_client = Mock()
        p.discogs_client.find_best_release = Mock(return_value=[release])
        p.discogs_client.match_track_to_release = Mock(return_value=None)
        p.discogs_client.get_entity = Mock(return_value=None)
        prompts.handle_no_discogs_match.side_effect = [
            NoDiscogsMatchAction.MANUAL_URL,
            NoDiscogsMatchAction.SKIP,
        ]
        prompts.get_discogs_url_or_id.return_value = (False, 1)

        af = _af()
        acr = Mock(title="Song", artists=["Artist"], album="Album")
        result = p._search_and_match_discogs(af, acr)

        assert result is None
        assert p.stats.files_skipped == 1

    def test_manual_url_no_parsed_id_continues_loop_in_while(self, args, prompts):
        p = make_processor(args, prompts)
        release = _match_release(track_title="No Match")
        p.discogs_client = Mock()
        p.discogs_client.find_best_release = Mock(return_value=[release])
        p.discogs_client.match_track_to_release = Mock(return_value=None)
        prompts.handle_no_discogs_match.side_effect = [
            NoDiscogsMatchAction.MANUAL_URL,
            NoDiscogsMatchAction.SKIP,
        ]
        prompts.get_discogs_url_or_id.return_value = None

        af = _af()
        acr = Mock(title="Song", artists=["Artist"], album="Album")
        result = p._search_and_match_discogs(af, acr)

        assert result is None
        assert p.stats.files_skipped == 1
        assert prompts.handle_no_discogs_match.call_count == 2

    def test_manual_action_sets_proposed_in_while_loop(self, args, prompts):
        p = make_processor(args, prompts)
        release = _match_release(track_title="No Match")
        manual = TrackMetadata(title="M", artist="A", album="B", track_number=1)
        p.discogs_client = Mock()
        p.discogs_client.find_best_release = Mock(return_value=[release])
        p.discogs_client.match_track_to_release = Mock(return_value=None)
        prompts.handle_no_discogs_match.return_value = NoDiscogsMatchAction.MANUAL
        prompts.get_manual_metadata.return_value = manual

        af = _af()
        acr = Mock(title="Song", artists=["Artist"], album="Album")
        result = p._search_and_match_discogs(af, acr)

        assert result is None
        assert af.proposed_tags is manual

    def test_manual_action_none_skips_in_while_loop(self, args, prompts):
        p = make_processor(args, prompts)
        release = _match_release(track_title="No Match")
        p.discogs_client = Mock()
        p.discogs_client.find_best_release = Mock(return_value=[release])
        p.discogs_client.match_track_to_release = Mock(return_value=None)
        prompts.handle_no_discogs_match.return_value = NoDiscogsMatchAction.MANUAL
        prompts.get_manual_metadata.return_value = None

        af = _af()
        acr = Mock(title="Song", artists=["Artist"], album="Album")
        result = p._search_and_match_discogs(af, acr)

        assert result is None
        assert p.stats.files_skipped == 1

    def test_quit_in_while_loop_exits(self, args, prompts):
        p = make_processor(args, prompts)
        release = _match_release(track_title="No Match")
        p.discogs_client = Mock()
        p.discogs_client.find_best_release = Mock(return_value=[release])
        p.discogs_client.match_track_to_release = Mock(return_value=None)
        prompts.handle_no_discogs_match.return_value = NoDiscogsMatchAction.QUIT

        af = _af()
        acr = Mock(title="Song", artists=["Artist"], album="Album")
        with pytest.raises(SystemExit):
            p._search_and_match_discogs(af, acr)

    def test_unhandled_action_in_while_loop_returns_none(self, args, prompts):
        p = make_processor(args, prompts)
        release = _match_release(track_title="No Match")
        p.discogs_client = Mock()
        p.discogs_client.find_best_release = Mock(return_value=[release])
        p.discogs_client.match_track_to_release = Mock(return_value=None)
        prompts.handle_no_discogs_match.return_value = object()

        af = _af()
        acr = Mock(title="Song", artists=["Artist"], album="Album")
        result = p._search_and_match_discogs(af, acr)

        assert result is None


class TestSearchAndMatchDiscogsFinalSelectionBranches:
    def test_manual_url_fetch_fails_in_candidate_selection_skips(self, args, prompts):
        p = make_processor(args, prompts)
        release = _match_release()
        track = release.tracklist[0]
        p.discogs_client = Mock()
        p.discogs_client.find_best_release = Mock(return_value=[release])
        p.discogs_client.match_track_to_release = Mock(return_value=track)
        p.discogs_client.get_entity = Mock(return_value=None)
        prompts.show_discogs_candidates.return_value = DiscogsCandidateAction.MANUAL_URL
        prompts.get_discogs_url_or_id.return_value = (False, 1)

        af = _af()
        acr = Mock(title="Song", artists=["Artist"], album="Album")
        result = p._search_and_match_discogs(af, acr)

        assert result is None
        assert p.stats.files_skipped == 1

    def test_manual_metadata_entry_in_candidate_selection(self, args, prompts):
        p = make_processor(args, prompts)
        release = _match_release()
        track = release.tracklist[0]
        p.discogs_client = Mock()
        p.discogs_client.find_best_release = Mock(return_value=[release])
        p.discogs_client.match_track_to_release = Mock(return_value=track)
        prompts.show_discogs_candidates.return_value = DiscogsCandidateAction.MANUAL
        manual_tags = TrackMetadata(
            title="Manual Song", artist="Artist", track_number=1
        )
        prompts.get_manual_metadata.return_value = manual_tags

        af = _af()
        acr = Mock(title="Song", artists=["Artist"], album="Album")
        result = p._search_and_match_discogs(af, acr)

        assert result is None
        assert af.proposed_tags is manual_tags

    def test_manual_metadata_entry_in_candidate_selection_cancelled(
        self, args, prompts
    ):
        p = make_processor(args, prompts)
        release = _match_release()
        track = release.tracklist[0]
        p.discogs_client = Mock()
        p.discogs_client.find_best_release = Mock(return_value=[release])
        p.discogs_client.match_track_to_release = Mock(return_value=track)
        prompts.show_discogs_candidates.return_value = DiscogsCandidateAction.MANUAL
        prompts.get_manual_metadata.return_value = None

        af = _af()
        acr = Mock(title="Song", artists=["Artist"], album="Album")
        result = p._search_and_match_discogs(af, acr)

        assert result is None
        assert p.stats.files_skipped == 1

    def test_final_proposed_none_skips(self, args, prompts):
        p = make_processor(args, prompts)
        release = _match_release()
        track = release.tracklist[0]
        p.discogs_client = Mock()
        p.discogs_client.find_best_release = Mock(return_value=[release])
        p.discogs_client.match_track_to_release = Mock(return_value=track)
        prompts.show_discogs_candidates.return_value = 0
        prompts.prompt_missing_fields.side_effect = lambda m, f: None

        af = _af()
        acr = Mock(title="Song", artists=["Artist"], album="Album")
        result = p._search_and_match_discogs(af, acr)

        assert result is None
        assert p.stats.files_skipped == 1

    def test_force_override_declined_returns_release_without_proposed(
        self, args, prompts
    ):
        args.force = True
        p = make_processor(args, prompts)
        release = _match_release()
        track = release.tracklist[0]
        p.discogs_client = Mock()
        p.discogs_client.find_best_release = Mock(return_value=[release])
        p.discogs_client.match_track_to_release = Mock(return_value=track)
        prompts.show_discogs_candidates.return_value = 0
        prompts.prompt_missing_fields.side_effect = lambda m, f: m
        prompts.confirm_force_override.return_value = False

        af = _af(track=5)  # complete tags; track_number differs from proposed (1)
        acr = Mock(title="Song", artists=["Artist"], album="Album")
        result = p._search_and_match_discogs(af, acr)

        assert result is release
        assert af.proposed_tags is None
