"""Tests for cue_sheet.py."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from cue_sheet import (
    CueEditor,
    find_images,
    parse_cue,
    resolve_image_path,
    write_cue,
)
from models import TrackMetadata

CUE = """REM GENRE "Alt Rock"
REM DATE 1999-05-01
REM COMMENT "ExactAudioCopy"
PERFORMER "Band"
TITLE "Album"
FILE "CDImage.wav" WAVE
  TRACK 01 AUDIO
    TITLE "One"
    PERFORMER "Guest"
    FLAGS DCP
    INDEX 01 00:00:00
  TRACK 02 AUDIO
    INDEX 00 01:00:00
    INDEX 01 01:02:37
"""


def _write(tmp_path, text=CUE, name="Album.cue", encoding="utf-8"):
    path = tmp_path / name
    path.write_bytes(text.encode(encoding))
    return path


def test_parse(tmp_path):
    sheet = parse_cue(_write(tmp_path))
    assert (sheet.title, sheet.performer) == ("Album", "Band")
    assert (sheet.date, sheet.genre) == ("1999-05-01", "Alt Rock")
    assert sheet.file_name == "CDImage.wav"
    assert sheet.is_single_image
    one, two = sheet.tracks
    assert (one.title, one.performer) == ("One", "Guest")
    assert two.title is None
    assert two.start_frames == 4687  # INDEX 01, not the INDEX 00 pregap
    assert two.start_sec == pytest.approx(62.4933, abs=1e-4)
    assert one.end_frames == 4687
    assert two.end_sec is None


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "cp1252"])
@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_round_trip_is_byte_identical(tmp_path, encoding, newline):
    text = CUE.replace("Band", "Café").replace("\n", newline)
    path = _write(tmp_path, text, encoding=encoding)
    sheet = parse_cue(path)
    assert sheet.performer == "Café"
    assert (sheet.encoding, sheet.newline) == (encoding, newline)
    assert write_cue(CueEditor(sheet), {}, None) == path.read_bytes()


def test_unquoted_file_name(tmp_path):
    text = CUE.replace('"CDImage.wav"', "My Album.wav")
    assert parse_cue(_write(tmp_path, text)).file_name == "My Album.wav"


def test_multiple_files_is_not_an_image(tmp_path):
    text = CUE.replace("  TRACK 02", 'FILE "b.wav" WAVE\n  TRACK 02')
    assert not parse_cue(_write(tmp_path, text)).is_single_image


def test_data_track_is_skipped(tmp_path):
    text = CUE + "  TRACK 03 MODE1/2352\n    INDEX 01 05:00:00\n"
    assert [t.number for t in parse_cue(_write(tmp_path, text)).tracks] == [1, 2]


@pytest.mark.parametrize(
    "old, new",
    [
        ("    INDEX 01 01:02:37\n", ""),
        ("01:02:37", "01:02:75"),
        ("01:02:37", "00:00:00"),
        ("TRACK 02", "TRACK 01"),
    ],
)
def test_malformed_raises_value_error(tmp_path, old, new):
    with pytest.raises(ValueError):
        parse_cue(_write(tmp_path, CUE.replace(old, new)))


def test_unreadable_raises_value_error(tmp_path):
    with pytest.raises(ValueError):
        parse_cue(tmp_path / "missing.cue")


def test_write_replaces_and_inserts_only_what_changes(tmp_path):
    sheet = parse_cue(_write(tmp_path))
    out = write_cue(
        CueEditor(sheet),
        {
            1: TrackMetadata(title='The "One"'),
            2: TrackMetadata(title="Two", artist="Band"),
        },
        TrackMetadata(album="New", album_artist="Band", year=1999, genre="Rock"),
        file_name="New.flac",
    ).decode()
    expected = (
        CUE.replace('"Alt Rock"', '"Rock"')
        .replace('TITLE "Album"', 'TITLE "New"')
        .replace("CDImage.wav", "New.flac")
        .replace('"One"', "\"The 'One'\"")
        .replace(
            "TRACK 02 AUDIO\n",
            'TRACK 02 AUDIO\n    TITLE "Two"\n    PERFORMER "Band"\n',
        )
    )
    assert out == expected  # the full date stays: it already carries the year


def test_matching_title_with_inner_quotes_is_untouched(tmp_path):
    path = _write(tmp_path, CUE.replace('"One"', '"The "One" x"'))
    sheet = parse_cue(path)
    same = {1: TrackMetadata(title=sheet.tracks[0].title)}
    assert write_cue(CueEditor(sheet), same, None) == path.read_bytes()


def test_missing_header_lines_go_before_file_with_crlf(tmp_path):
    text = CUE.split("\n", 5)[5].replace("\n", "\r\n")
    sheet = parse_cue(_write(tmp_path, text))
    out = write_cue(CueEditor(sheet), {}, TrackMetadata(album="A", year=2001))
    assert out.startswith(b'TITLE "A"\r\nREM DATE 2001\r\nFILE ')


def test_unencodable_value_switches_to_utf8_bom(tmp_path):
    path = _write(tmp_path, CUE.replace("Band", "Café"), encoding="cp1252")
    out = write_cue(CueEditor(parse_cue(path)), {1: TrackMetadata(title="日本")}, None)
    assert out.startswith(b"\xef\xbb\xbf")
    assert "Café" in out.decode("utf-8-sig") and "日本" in out.decode("utf-8-sig")


@pytest.mark.parametrize(
    "file_name, flacs, expected",
    [
        ("Image.flac", ["/a/x.flac", "/a/IMAGE.flac"], "/a/IMAGE.flac"),
        ("CDImage.wav", ["/a/x.flac", "/a/CDImage.flac"], "/a/CDImage.flac"),
        ("gone.wav", ["/a/x.flac", "/a/album.flac"], "/a/album.flac"),
        ("gone.wav", ["/a/x.flac"], "/a/x.flac"),
        ("gone.wav", ["/a/x.flac", "/a/y.flac"], None),
    ],
)
def test_resolve_image_path(tmp_path, file_name, flacs, expected):
    sheet = parse_cue(_write(tmp_path, CUE.replace("CDImage.wav", file_name)))
    assert resolve_image_path(sheet, flacs) == expected


def test_find_images_claims_each_flac_once(tmp_path):
    (tmp_path / "Album.flac").touch()
    _write(tmp_path)
    _write(tmp_path, name="Album (copy).cue")
    assert len(find_images(str(tmp_path))) == 1
    assert find_images(str(tmp_path / "missing")) == []
