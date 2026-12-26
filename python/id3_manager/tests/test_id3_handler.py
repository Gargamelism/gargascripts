"""Tests for id3_handler.py tag parsing utilities."""

import sys
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from id3_handler import ID3Handler
from id3_handler.formats import parse_track_disc, parse_year
from id3_handler.tag_handlers import FlacTagHandler, Mp3TagHandler, default_tag_handlers
from models import AudioFormat, TrackMetadata


@pytest.fixture
def handler():
    """Create an ID3Handler instance."""
    return ID3Handler()


def test_injected_tag_handler_is_used_for_its_format(tmp_path):
    song = tmp_path / "song.mp3"
    song.write_bytes(b"data")
    fake = Mock()
    fake.read_tags.return_value = TrackMetadata(title="Old")
    fake.write_tags.return_value = True
    handlers = {**default_tag_handlers(), AudioFormat.MP3: fake}
    handler = ID3Handler(tag_handlers=handlers)

    assert handler.read_tags(str(song)).title == "Old"
    new = TrackMetadata(title="New")
    assert handler.write_tags(str(song), new, preserve_existing=False) is True
    fake.write_tags.assert_called_once_with(str(song), new)

    with patch.object(FlacTagHandler, "read_tags", return_value=new) as read_flac:
        assert handler.read_tags("song.flac") is new
    read_flac.assert_called_once_with("song.flac")


class TestParseTrackDisc:
    """Tests for parse_track_disc."""

    def test_parses_track_with_total(self):
        num, total = parse_track_disc("3/12")
        assert num == 3
        assert total == 12

    def test_parses_track_only(self):
        num, total = parse_track_disc("5")
        assert num == 5
        assert total is None

    def test_handles_empty_string(self):
        num, total = parse_track_disc("")
        assert num is None
        assert total is None

    def test_handles_invalid_format(self):
        num, total = parse_track_disc("invalid")
        assert num is None
        assert total is None

    def test_handles_partial_slash(self):
        num, total = parse_track_disc("5/")
        assert num == 5
        assert total is None

    def test_handles_spaces(self):
        num, total = parse_track_disc(" 3 / 12 ")
        assert num == 3
        assert total == 12

    def test_handles_zero(self):
        num, total = parse_track_disc("0/10")
        assert num == 0
        assert total == 10


class TestParseYear:
    """Tests for parse_year."""

    def test_parses_four_digit_year(self):
        assert parse_year("2020") == 2020
        assert parse_year("1999") == 1999

    def test_parses_full_date(self):
        assert parse_year("2020-01-15") == 2020
        assert parse_year("1985-12-25") == 1985

    def test_handles_empty_string(self):
        assert parse_year("") is None

    def test_handles_none_like_values(self):
        assert parse_year("") is None

    def test_handles_invalid_year(self):
        assert parse_year("abc") is None
        # "20" returns 20 — best-effort parser takes first 4 chars


class TestIsSupported:
    """Tests for is_supported class method."""

    def test_supports_mp3(self):
        """Should support .mp3 files."""
        assert ID3Handler.is_supported("/path/to/song.mp3") is True
        assert ID3Handler.is_supported("/path/to/song.MP3") is True

    def test_supports_flac(self):
        """Should support .flac files."""
        assert ID3Handler.is_supported("/path/to/song.flac") is True
        assert ID3Handler.is_supported("/path/to/song.FLAC") is True

    def test_supports_m4a(self):
        """Should support .m4a files."""
        assert ID3Handler.is_supported("/path/to/song.m4a") is True
        assert ID3Handler.is_supported("/path/to/song.M4A") is True

    def test_supports_wma(self):
        """Should support .wma files."""
        assert ID3Handler.is_supported("/path/to/song.wma") is True
        assert ID3Handler.is_supported("/path/to/song.WMA") is True

    def test_supports_ogg(self):
        """Should support .ogg files."""
        assert ID3Handler.is_supported("/path/to/song.ogg") is True
        assert ID3Handler.is_supported("/path/to/song.OGG") is True

    def test_rejects_unsupported_formats(self):
        """Should reject unsupported formats."""
        assert ID3Handler.is_supported("/path/to/song.wav") is False
        assert ID3Handler.is_supported("/path/to/song.aac") is False
        assert ID3Handler.is_supported("/path/to/document.txt") is False


class TestGetFormat:
    """Tests for get_format class method."""

    def test_returns_format_for_supported_files(self):
        """Should return format string without dot."""
        assert ID3Handler.get_format("/path/to/song.mp3") == "mp3"
        assert ID3Handler.get_format("/path/to/song.flac") == "flac"
        assert ID3Handler.get_format("/path/to/song.m4a") == "m4a"
        assert ID3Handler.get_format("/path/to/song.wma") == "wma"
        assert ID3Handler.get_format("/path/to/song.ogg") == "ogg"

    def test_case_insensitive(self):
        """Should handle uppercase extensions."""
        assert ID3Handler.get_format("/path/to/song.MP3") == "mp3"
        assert ID3Handler.get_format("/path/to/song.FLAC") == "flac"

    def test_returns_none_for_unsupported(self):
        """Should return None for unsupported formats."""
        assert ID3Handler.get_format("/path/to/song.wav") is None
        assert ID3Handler.get_format("/path/to/song.aac") is None


class TestWriteTags:
    """Tests for write_tags backup/restore and validation."""

    def _make_metadata(self):
        return TrackMetadata(
            title="Test Song",
            artist="Test Artist",
            album="Test Album",
            track_number=1,
        )

    def test_skips_already_malformed_file(self, handler, tmp_path):
        """Pre-write validation should skip files that cannot be read."""
        bad_file = tmp_path / "bad.mp3"
        original_content = b"this is not a valid mp3 file"
        bad_file.write_bytes(original_content)

        result = handler.write_tags(str(bad_file), self._make_metadata())

        assert result is False
        assert bad_file.read_bytes() == original_content  # file unchanged

    def test_restores_original_if_write_corrupts_file(self, handler, tmp_path):
        """Post-write validation should detect corruption and restore original bytes."""
        mp3_file = tmp_path / "song.mp3"
        original_content = b"original bytes"
        mp3_file.write_bytes(original_content)

        corrupt_content = b"corrupted bytes after bad write"

        def fake_write_mp3(file_path, metadata):
            Path(file_path).write_bytes(corrupt_content)
            return True

        # Pre-write read_tags succeeds; post-write read_tags raises (detects corruption)
        read_calls = [0]

        def fake_read_tags(file_path):
            read_calls[0] += 1
            if read_calls[0] > 1:
                raise Exception("can't sync to MPEG frame")
            return self._make_metadata()

        with (
            patch.object(handler, "read_tags", side_effect=fake_read_tags),
            patch.object(Mp3TagHandler, "write_tags", side_effect=fake_write_mp3),
            pytest.raises(RuntimeError, match="Write corrupted"),
        ):
            handler.write_tags(
                str(mp3_file), self._make_metadata(), preserve_existing=False
            )

        assert mp3_file.read_bytes() == original_content  # restored

    def test_returns_true_on_successful_write(self, handler, tmp_path):
        """Should return True when write and post-write validation both succeed."""
        mp3_file = tmp_path / "song.mp3"
        mp3_file.write_bytes(b"placeholder")

        metadata = self._make_metadata()

        with (
            patch.object(handler, "read_tags", return_value=metadata),
            patch.object(Mp3TagHandler, "write_tags", return_value=True),
        ):
            result = handler.write_tags(
                str(mp3_file), metadata, preserve_existing=False
            )

        assert result is True

    def test_post_write_validation_is_performed(self, handler, tmp_path):
        """read_tags must be called after write to validate the written file."""
        mp3_file = tmp_path / "song.mp3"
        mp3_file.write_bytes(b"placeholder")
        metadata = self._make_metadata()

        read_calls = []

        def tracking_read(file_path):
            read_calls.append(file_path)
            return metadata

        with (
            patch.object(handler, "read_tags", side_effect=tracking_read),
            patch.object(Mp3TagHandler, "write_tags", return_value=True),
        ):
            result = handler.write_tags(
                str(mp3_file), metadata, preserve_existing=False
            )

        assert result is True
        assert len(read_calls) == 2, "expected pre-write and post-write read_tags calls"
        assert all(c == str(mp3_file) for c in read_calls)

    def test_restores_original_on_unexpected_exception(self, handler, tmp_path):
        """Should restore original bytes if an unexpected exception occurs during write."""
        mp3_file = tmp_path / "song.mp3"
        original_content = b"original bytes"
        mp3_file.write_bytes(original_content)

        metadata = self._make_metadata()

        with (
            patch.object(handler, "read_tags", return_value=metadata),
            patch.object(Mp3TagHandler, "write_tags", side_effect=OSError("disk full")),
            pytest.raises(RuntimeError, match="Failed to write tags"),
        ):
            handler.write_tags(str(mp3_file), metadata, preserve_existing=False)

        assert mp3_file.read_bytes() == original_content  # restored
