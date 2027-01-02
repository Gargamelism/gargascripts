"""Tests for one_off/haydn_symphonies_tagger.py."""

import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from mutagen.id3 import ID3, TCOM

sys.path.insert(0, str(Path(__file__).parent.parent))

from folder_manager import FolderManager
from id3_handler import ID3_ENCODING_UTF8, ID3Handler
from models import DiscogsRelease, DiscogsTrack
from one_off import haydn_symphonies_tagger as tagger
from one_off.haydn_symphonies_tagger import ExtraPiece
from tests.test_id3_handler_extra import make_mp3

COMPOSER = "Haydn, Joseph"
PREFIX = "Haydn, Joseph - Symphony No. "
IMPERIALE = "Symphony No. 053 in D major 'L'Impériale'"
PLAIN = "Symphony No. 001 in D major"

SOURCES = [
    "Joseph Haydn - Symphony in D, H.I No.1 - 1. Presto.mp3",
    "Joseph Haydn - Symphony in D, H.I No.1 - 2. Andante.mp3",
    PREFIX + "053 in D major 'L'Imperiale' - 1.  Largo.mp3",
    PREFIX + "053 in D major 'L'Imperiale' - 2.  Andante.mp3",
    PREFIX + "053 in D major 'L'Imperiale' - 3.  Finale - Presto.mp3",
    "Haydn, Joseph - Symphony 'A' in B flat major - 1.  Largo.mp3",
]


def make_release(*extra: DiscogsTrack) -> DiscogsRelease:
    first = "Symphony No. 1 In D Major"
    second = 'Symphony No. 53 In D Major "L\'Impériale" • "Imperial"'
    return DiscogsRelease(
        release_id=tagger.MASTER_ID,
        title="The Symphonies",
        artists=["Joseph Haydn"],
        year=1991,
        tracklist=[
            DiscogsTrack("1-1", "I Presto ", heading=first),
            DiscogsTrack("1-2", "II Andante", heading=first),
            DiscogsTrack("1-3", "I Largo", heading='Symphony "A" In B Flat Major '),
            DiscogsTrack("1-4", "I Largo", heading=second),
            DiscogsTrack("1-5", "II Andante", heading=second),
            DiscogsTrack("1-6", "III Finale: Presto", heading=second),
            *extra,
        ],
    )


@pytest.fixture
def root(tmp_path):
    box = tmp_path / tagger.SOURCE_FOLDER
    box.mkdir()
    for name in SOURCES:
        make_mp3(box / name)
        tags = ID3()
        tags.add(TCOM(encoding=ID3_ENCODING_UTF8, text=COMPOSER))
        tags.save(box / name)
    (box / ".DS_Store").touch()
    return tmp_path


def run(root, release=None, handler=None, **kwargs):
    client = MagicMock()
    client.get_master.return_value = release or make_release()
    kwargs.setdefault("yes", True)
    return tagger.run(root, client, handler or ID3Handler(), FolderManager(), **kwargs)


def snapshot(root):
    return {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}


class FailsOnCall(ID3Handler):
    """Fails on the nth write, by returning False or raising."""

    def __init__(self, nth, error=None):
        super().__init__()
        self.remaining = nth
        self.error = error

    def write_tags(self, *args, **kwargs):
        self.remaining -= 1
        if self.remaining == 0:
            if self.error:
                raise self.error
            return False
        return super().write_tags(*args, **kwargs)


@pytest.mark.parametrize(
    "name, expected",
    [
        (PREFIX + "003 in G major - 1.  Allegro.mp3", (3, 1, None)),
        (PREFIX + "054 in G major  - 1.  Adagio - Presto.mp3", (54, 1, None)),
        (PREFIX + "006 in D major 'Le Matin' - 2.  Adagio.mp3", (6, 2, "Le Matin")),
        (PREFIX + "082 in C major ' The Bear' - 4.  Finale.mp3", (82, 4, "The Bear")),
        (SOURCES[2], (53, 1, "L'Imperiale")),
        (SOURCES[1], (1, 2, None)),
        (SOURCES[5], (ExtraPiece.SYMPHONY_A, 1, None)),
        (
            "Haydn, Joseph - Symphony 'B' in B flat majorr - 4.  Finale - Presto.mp3",
            (ExtraPiece.SYMPHONY_B, 4, None),
        ),
        (
            "Haydn, Joseph - Sinfonia concertante in B flat major - 2.  Andante.mp3",
            (ExtraPiece.SINFONIA_CONCERTANTE, 2, None),
        ),
        ("cover.jpg", None),
        (PREFIX + "003 in G major.mp3", None),
    ],
)
def test_parse_source_name(name, expected):
    assert tagger.parse_source_name(name) == expected


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("II Adagio ", "Adagio"),
        ("I Vivace", "Vivace"),
        ("Vivace", "Vivace"),
        ("IV Finale: Presto", "Finale - Presto"),
        ("IV Finale; Vivace", "Finale - Vivace"),
        ("V Adagio (Di Lamentatione) -", "Adagio (Di Lamentatione)"),
        ("I Adagio - [Allegro]", "Adagio - [Allegro]"),
        ("II Più Tosto", "Più Tosto"),
    ],
)
def test_clean_title(raw, expected):
    assert tagger.clean_title(raw) == expected


@pytest.mark.parametrize(
    "heading, nickname, expected",
    [
        ("Symphony No. 16 In B Flat Major", None, "Symphony No. 016 in B flat major"),
        (
            'Symphony No. 45 In F Sharp Minor "Abschied" • "Farewell"',
            "Abschied",
            "Symphony No. 045 in F sharp minor 'Abschied'",
        ),
        (
            'Symphony No.103 In E Flat Major "Drum-Roll"',
            "Drum-roll",
            "Symphony No. 103 in E flat major 'Drum-Roll'",
        ),
        (
            'Symphony No. 43 In E Flat Major "Merkur" • "Mercury"',
            "Mercury",
            "Symphony No. 043 in E flat major 'Mercury'",
        ),
        ('Symphony No. 53 In D Major "L\'Impériale"', "L'Imperiale", IMPERIALE),
        ('Symphony "A" In B Flat Major ', None, "Symphony 'A' in B flat major"),
        (
            "Sinfonia Concertante In B Flat Major",
            None,
            "Sinfonia Concertante in B flat major",
        ),
    ],
)
def test_piece_name(heading, nickname, expected):
    assert tagger.piece_name(heading, nickname) == expected


@pytest.mark.parametrize(
    "heading, nickname",
    [
        ('Symphony No. 43 In E Flat Major "Merkur"', "Echo"),
        ('Symphony No. 43 In E Flat Major "Merkur"', None),
        ("Symphony No. 43 In E Flat Major", "Merkur"),
    ],
)
def test_piece_name_unresolved_nickname(heading, nickname):
    with pytest.raises(ValueError):
        tagger.piece_name(heading, nickname)


def test_build_movements_numbers_per_piece():
    movements = tagger.build_movements(make_release(), {1: None, 53: "L'Imperiale"})

    assert [
        (m.piece, m.metadata.track_number, m.metadata.total_tracks)
        for m in movements
    ] == [(1, 1, 2), (1, 2, 2), (ExtraPiece.SYMPHONY_A, 1, 1), (53, 1, 3), (53, 2, 3), (53, 3, 3)]


def test_unknown_heading_stops(root, capsys):
    before = snapshot(root)
    release = make_release(DiscogsTrack("2-1", "I Allegro", heading="Overture"))

    assert run(root, release) == 1
    assert "Overture" in capsys.readouterr().err
    assert snapshot(root) == before


def remove_movement(box):
    (box / SOURCES[3]).unlink()


def remove_symphony(box):
    for name in SOURCES[:2]:
        (box / name).unlink()


def remove_extra_piece(box):
    (box / SOURCES[5]).unlink()


def add_duplicate(box):
    make_mp3(box / (PREFIX + "001 in D major - 1.  Presto.mp3"))


def add_unexpected_file(box):
    (box / "cover.jpg").touch()


def add_unexpected_folder(box):
    (box / "Scans").mkdir()


def add_extra_movement(box):
    make_mp3(box / (PREFIX + "001 in D major - 3.  Presto.mp3"))


def add_target(box):
    (box / PLAIN).mkdir()
    make_mp3(box / PLAIN / f"Joseph Haydn - {PLAIN} - 01 - Presto.mp3")


def add_conflicting_nickname(box):
    (box / SOURCES[4]).rename(
        box / (PREFIX + "053 in D major 'Echo' - 3.  Finale.mp3")
    )


@pytest.mark.parametrize(
    "break_box, message",
    [
        (remove_movement, "Missing movement"),
        (remove_symphony, "no files or folder"),
        (remove_extra_piece, "Symphony 'A' in B flat major: no files or folder"),
        (add_duplicate, "Duplicate movement"),
        (add_unexpected_file, "Unexpected file"),
        (add_unexpected_folder, "Unexpected folder"),
        (add_extra_movement, "Not on Discogs"),
        (add_target, "Target already exists"),
        (add_conflicting_nickname, "conflicting nicknames"),
    ],
)
def test_problem_stops_before_any_change(root, capsys, break_box, message):
    break_box(root / tagger.SOURCE_FOLDER)
    before = snapshot(root)

    assert run(root) == 1
    assert message in capsys.readouterr().err
    assert snapshot(root) == before


def test_every_problem_is_listed(root, capsys):
    box = root / tagger.SOURCE_FOLDER
    remove_movement(box)
    add_unexpected_file(box)

    assert run(root) == 1
    err = capsys.readouterr().err
    assert "Missing movement" in err
    assert "Unexpected file" in err


def test_dry_run_changes_nothing_and_does_not_prompt(root, capsys, monkeypatch):
    monkeypatch.setattr("builtins.input", MagicMock(side_effect=AssertionError))
    before = snapshot(root)

    assert run(root, dry_run=True, yes=False) == 0
    assert IMPERIALE in capsys.readouterr().out
    assert snapshot(root) == before


def test_declined_prompt_changes_nothing(root, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda _: "n")
    before = snapshot(root)

    assert run(root, yes=False) == 0
    assert snapshot(root) == before


def assert_finished(root):
    assert not (root / tagger.SOURCE_FOLDER).exists()
    box = root / tagger.TARGET_FOLDER
    assert len(list(box.glob("*/*.mp3"))) == len(SOURCES)
    assert not list(box.glob("*.mp3"))


def test_real_run_tags_moves_and_renames(root):
    assert run(root) == 0

    assert_finished(root)
    path = (
        root
        / tagger.TARGET_FOLDER
        / IMPERIALE
        / f"Joseph Haydn - {IMPERIALE} - 03 - Finale - Presto.mp3"
    )
    tags = ID3Handler().read_tags(str(path))
    assert tags.title == "Finale - Presto"
    assert tags.artist == tagger.ARTIST
    assert tags.album == IMPERIALE
    assert tags.album_artist == tagger.ALBUM_ARTIST
    assert (tags.track_number, tags.total_tracks) == (3, 3)
    assert tags.disc_number is None
    assert tags.year == tagger.YEAR
    assert tags.genre == tagger.GENRE
    assert str(ID3(path)["TCOM"]) == COMPOSER


# The 4th write is the second of three movements, so No. 53 is left half moved: the folder
# has the Discogs accent and the remaining files do not.
@pytest.mark.parametrize("nth", [2, 4])
@pytest.mark.parametrize("error", [None, RuntimeError("disk full")])
def test_failure_stops_and_rerun_finishes(root, nth, error):
    assert run(root, handler=FailsOnCall(nth, error)) == 1

    box = root / tagger.SOURCE_FOLDER
    assert len(list(box.glob("*/*.mp3"))) == nth - 1
    assert len(list(box.glob("*.mp3"))) == len(SOURCES) - nth + 1

    assert run(root) == 0
    assert_finished(root)


def test_rerun_after_all_moves_only_renames_top_folder(root):
    assert run(root) == 0
    (root / tagger.TARGET_FOLDER).rename(root / tagger.SOURCE_FOLDER)

    assert run(root) == 0
    assert_finished(root)


def test_rerun_after_success_changes_nothing(root, capsys):
    assert run(root) == 0
    before = snapshot(root)

    assert run(root) == 0
    assert "Nothing to do" in capsys.readouterr().out
    assert snapshot(root) == before


def test_source_files_in_target_folder_is_an_error(root):
    (root / tagger.SOURCE_FOLDER).rename(root / tagger.TARGET_FOLDER)
    before = snapshot(root)

    assert run(root) == 1
    assert snapshot(root) == before


def test_both_or_neither_top_folder_is_an_error(root, tmp_path_factory):
    (root / tagger.TARGET_FOLDER).mkdir()

    assert run(root) == 1
    assert run(tmp_path_factory.mktemp("empty")) == 1


def test_discogs_failure_exits_1(root):
    client = MagicMock()
    client.get_master.return_value = None

    assert tagger.run(root, client, ID3Handler(), FolderManager(), yes=True) == 1


def test_main_wires_arguments(root, monkeypatch):
    client = MagicMock()
    client.return_value.get_master.return_value = make_release()
    monkeypatch.setattr(tagger, "DiscogsClient", client)
    monkeypatch.setattr(tagger, "load_config", lambda: {"discogs_user_token": "t"})
    before = snapshot(root)

    assert tagger.main(["--music-root", str(root), "--dry-run"]) == 0
    client.return_value.get_master.assert_called_once_with(tagger.MASTER_ID)
    assert snapshot(root) == before


def test_main_without_token_exits_1(root, monkeypatch):
    monkeypatch.setattr(tagger, "load_config", lambda: {"discogs_user_token": None})

    assert tagger.main(["--music-root", str(root), "--yes"]) == 1
