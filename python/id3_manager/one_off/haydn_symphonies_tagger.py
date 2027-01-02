#!/usr/bin/env python3
"""Tag Haydn's symphonies from the Dorati Discogs master and split them into per-piece folders.

Run from the id3_manager directory:
  python one_off/haydn_symphonies_tagger.py --music-root PATH [--dry-run] [--yes]
"""

import argparse
import logging
import re
import sys
import unicodedata
from dataclasses import dataclass, field
from enum import StrEnum
from itertools import groupby
from pathlib import Path
from typing import Protocol

sys.path.insert(0, str(Path(__file__).parent.parent))

from config import load_config, validate_config
from discogs_client import DiscogsClient
from folder_manager import FolderManager
from folder_manager.naming import generate_filename
from id3_handler import ID3Handler
from models import DiscogsRelease, DiscogsTrack, TrackMetadata
from utils import UNICODE_FORM

MASTER_ID = 1103389
SOURCE_FOLDER = "2002 - Symphonies (Complete)"
TARGET_FOLDER = "1991 - The Symphonies"
ARTIST = "Antal Dorati, Philharmonia Hungarica"
ALBUM_ARTIST = "Joseph Haydn"
YEAR = 1991
GENRE = "Classical"
EXTENSION = ".mp3"
CONFIRM_YES = "y"
DECOMPOSED_FORM = "NFKD"


class ExtraPiece(StrEnum):
    """Pieces without a symphony number; the value is the target piece name."""

    SYMPHONY_A = "Symphony 'A' in B flat major"
    SYMPHONY_B = "Symphony 'B' in B flat major"
    SINFONIA_CONCERTANTE = "Sinfonia Concertante in B flat major"


PieceId = int | ExtraPiece  # symphony number, or an unnumbered piece

EXTRA_HEADINGS = {
    'Symphony "A" In B Flat Major': ExtraPiece.SYMPHONY_A,
    'Symphony "B" In B Flat Major': ExtraPiece.SYMPHONY_B,
    "Sinfonia Concertante In B Flat Major": ExtraPiece.SINFONIA_CONCERTANTE,
}
EXTRA_FILE_NAMES = {
    "Symphony 'A'": ExtraPiece.SYMPHONY_A,
    "Symphony 'B'": ExtraPiece.SYMPHONY_B,
    "Sinfonia concertante": ExtraPiece.SINFONIA_CONCERTANTE,
}

FILE_STYLE_A = re.compile(
    r"^Haydn, Joseph - Symphony No\. (?P<n>\d{3}) in [^']+?(?:'(?P<nick>.+)')? *- (?P<m>\d)\. +.+\.mp3$"
)
FILE_STYLE_B = re.compile(
    r"^Joseph Haydn - .+, H\.I No\.(?P<n>\d+) - (?P<m>\d)\. .+\.mp3$"
)
# "majorr" is a typo in the Symphony 'B' filenames.
FILE_STYLE_EXTRA = re.compile(
    r"^Haydn, Joseph - (?P<piece>Symphony '[AB]'|Sinfonia concertante) in B flat majorr?"
    r" - (?P<m>\d)\. +.+\.mp3$"
)
HEADING_RE = re.compile(
    r"^Symphony No\. ?(?P<n>\d+) In (?P<k>[A-G])(?P<acc> Flat| Sharp)? "
    r'(?P<mode>Major|Minor)(?P<nicks> ".+")?$'
)
PIECE_FOLDER_RE = re.compile(
    r"^Symphony No\. (?P<n>\d{3}) in [^']+?(?: '(?P<nick>.+)')?$"
)
QUOTED_RE = re.compile(r'"([^"]+)"')


class MasterSource(Protocol):
    def get_master(self, master_id: int) -> DiscogsRelease | None: ...


@dataclass(frozen=True)
class Movement:
    piece: PieceId
    number: int
    metadata: TrackMetadata
    filename: str


@dataclass
class BoxContents:
    """What is on disk: loose source files by (piece, movement), and piece folders."""

    sources: dict[tuple[PieceId, int], Path] = field(default_factory=dict)
    folders: list[Path] = field(default_factory=list)
    nicknames: dict[PieceId, list[str | None]] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)


def parse_source_name(name: str) -> tuple[PieceId, int, str | None] | None:
    """(piece, movement, nickname) from any of the filename styles."""
    if match := FILE_STYLE_A.match(name):
        nick = match["nick"]
        return int(match["n"]), int(match["m"]), nick.strip() if nick else None
    if match := FILE_STYLE_B.match(name):
        return int(match["n"]), int(match["m"]), None
    if match := FILE_STYLE_EXTRA.match(name):
        return EXTRA_FILE_NAMES[match["piece"]], int(match["m"]), None
    return None


def parse_folder_name(name: str) -> tuple[PieceId, str | None] | None:
    """(piece, nickname) from a piece folder created by an earlier run."""
    if match := PIECE_FOLDER_RE.match(name):
        return int(match["n"]), match["nick"]
    if name in ExtraPiece:
        return ExtraPiece(name), None
    return None


def clean_title(raw: str) -> str:
    title = re.sub(r"^[IVX]+\s+", "", raw.strip())
    title = re.sub(r"\s*[:;]\s+", " - ", title)
    return re.sub(r"[\s-]+$", "", title)


def _fold(nickname: str | None) -> str | None:
    """Comparison key ignoring case, accents and punctuation."""
    if nickname is None:
        return None
    decomposed = unicodedata.normalize(DECOMPOSED_FORM, nickname)
    return "".join(c for c in decomposed if c.isalnum()).casefold()


def _nfc(name: str) -> str:
    return unicodedata.normalize(UNICODE_FORM, name)


def piece_name(heading: str, file_nickname: str | None) -> str:
    """Zero-padded piece name from Discogs. Raises ValueError if the nickname is unresolved."""
    if extra := EXTRA_HEADINGS.get(heading.strip()):
        return extra.value
    match = HEADING_RE.match(heading.strip())
    if not match:
        raise ValueError(f"Unrecognised Discogs heading: {heading!r}")
    name = (
        f"Symphony No. {int(match['n']):03d} in {match['k']}"
        f"{(match['acc'] or '').lower()} {match['mode'].lower()}"
    )
    options = [nick.strip() for nick in QUOTED_RE.findall(match["nicks"] or "")]
    if not options and file_nickname is None:
        return name
    for option in options:
        if _fold(option) == _fold(file_nickname):
            return f"{name} '{option}'"
    raise ValueError(
        f"{name}: nickname {file_nickname!r} does not match Discogs {options}"
    )


def group_by_piece(release: DiscogsRelease) -> dict[PieceId, list[DiscogsTrack]]:
    """Tracks per piece in tracklist order. Raises ValueError on unknown headings."""
    groups: dict[PieceId, list[DiscogsTrack]] = {}
    unknown = []
    for heading, tracks in groupby(
        release.tracklist, key=lambda t: (t.heading or "").strip()
    ):
        if match := HEADING_RE.match(heading):
            groups.setdefault(int(match["n"]), []).extend(tracks)
        elif extra := EXTRA_HEADINGS.get(heading):
            groups.setdefault(extra, []).extend(tracks)
        else:
            unknown.append(f"Unrecognised Discogs heading: {heading!r}")
    if unknown:
        raise ValueError("\n".join(unknown))
    return groups


def build_movements(
    release: DiscogsRelease, nicknames: dict[PieceId, str | None]
) -> list[Movement]:
    """Target tags and filename per movement. Raises one ValueError listing every problem."""
    movements = []
    problems = []
    for piece, tracks in group_by_piece(release).items():
        try:
            album = piece_name(tracks[0].heading, nicknames.get(piece))
        except ValueError as e:
            problems.append(str(e))
            continue
        for number, track in enumerate(tracks, 1):
            metadata = TrackMetadata(
                title=clean_title(track.title),
                artist=ARTIST,
                album=album,
                album_artist=ALBUM_ARTIST,
                track_number=number,
                total_tracks=len(tracks),
                year=YEAR,
                genre=GENRE,
            )
            filename = generate_filename(metadata, EXTENSION)
            if filename is None:
                problems.append(f"{album}: movement {number} has no title on Discogs")
                continue
            movements.append(Movement(piece, number, metadata, filename))
    if problems:
        raise ValueError("\n".join(problems))
    return movements


def _visible(folder: Path) -> list[Path]:
    return sorted(p for p in folder.iterdir() if not p.name.startswith("."))


def scan(box: Path) -> BoxContents:
    contents = BoxContents()
    for path in _visible(box):
        if path.is_dir():
            parsed_folder = parse_folder_name(path.name)
            if parsed_folder is None:
                contents.problems.append(f"Unexpected folder: {path.name}")
                continue
            contents.folders.append(path)
            piece, nickname = parsed_folder
            contents.nicknames.setdefault(piece, []).append(nickname)
            continue
        parsed = parse_source_name(path.name)
        if parsed is None:
            contents.problems.append(f"Unexpected file: {path.name}")
            continue
        piece, number, nickname = parsed
        contents.nicknames.setdefault(piece, []).append(nickname)
        if existing := contents.sources.get((piece, number)):
            contents.problems.append(
                f"Duplicate movement {piece}/{number}: {existing.name} | {path.name}"
            )
            continue
        contents.sources[piece, number] = path
    return contents


def resolve_nicknames(
    found: dict[PieceId, list[str | None]], pieces: list[PieceId]
) -> tuple[dict[PieceId, str | None], list[str]]:
    """One nickname per piece, plus problems for conflicts and absent pieces."""
    nicknames: dict[PieceId, str | None] = {}
    problems = []
    for piece in pieces:
        label = piece if isinstance(piece, ExtraPiece) else f"Symphony No. {piece}"
        candidates = {_fold(nick): nick for nick in found.get(piece, [])}
        match list(candidates.values()):
            case []:
                problems.append(f"{label}: no files or folder found")
            case [nickname]:
                nicknames[piece] = nickname
            case several:
                problems.append(f"{label}: conflicting nicknames {several}")
    return nicknames, problems


def check(
    box: Path, movements: list[Movement]
) -> tuple[list[tuple[Path, Path, Movement]], list[str]]:
    """Moves still to do, and every problem that should stop the run."""
    contents = scan(box)
    problems = contents.problems
    pending = []
    expected: dict[str, set[str]] = {}
    for mv in movements:
        folder = mv.metadata.album
        expected.setdefault(_nfc(folder), set()).add(_nfc(mv.filename))
        src = contents.sources.pop((mv.piece, mv.number), None)
        dst = box / folder / mv.filename
        match src is not None, dst.exists():
            case True, True:
                problems.append(f"Target already exists: {dst} (source: {src.name})")
            case True, False:
                pending.append((src, dst, mv))
            case False, False:
                problems.append(f"Missing movement: {folder} - {mv.number}")

    for src in contents.sources.values():
        problems.append(f"Not on Discogs: {src.name}")
    for folder in contents.folders:
        filenames = expected.get(_nfc(folder.name))
        if filenames is None:
            problems.append(f"Unexpected folder: {folder.name}")
            continue
        problems += [
            f"Unexpected file: {folder.name}/{p.name}"
            for p in _visible(folder)
            if _nfc(p.name) not in filenames
        ]
    return pending, problems


def apply(pending: list[tuple[Path, Path, Movement]], handler: ID3Handler) -> None:
    """Tag then move one file at a time. Raises on the first failure."""
    for src, dst, mv in pending:
        if not handler.write_tags(str(src), mv.metadata, preserve_existing=False):
            raise RuntimeError(f"Could not write tags: {src.name}")
        dst.parent.mkdir(exist_ok=True)
        if dst.exists():
            raise FileExistsError(f"Target already exists: {dst}")
        src.rename(dst)


def print_plan(box: Path, pending: list[tuple[Path, Path, Movement]]) -> None:
    for folder, moves in groupby(pending, key=lambda move: move[1].parent.name):
        print(f"\n{folder}/")
        for src, dst, _ in moves:
            print(f"  {src.name}\n    -> {dst.name}")
    print(f"\n{len(pending)} files to tag and move")
    print(f"Top folder: {box.name} -> {TARGET_FOLDER}")


def _fail(*problems: str) -> int:
    for problem in problems:
        print(f"ERROR: {problem}", file=sys.stderr)
    return 1


def run(
    music_root: Path,
    client: MasterSource,
    handler: ID3Handler,
    folder_manager: FolderManager,
    dry_run: bool = False,
    yes: bool = False,
) -> int:
    boxes = [
        music_root / name
        for name in (SOURCE_FOLDER, TARGET_FOLDER)
        if (music_root / name).is_dir()
    ]
    if len(boxes) != 1:
        return _fail(
            f"Expected exactly one of {SOURCE_FOLDER!r} and {TARGET_FOLDER!r} "
            f"in {music_root}, found {len(boxes)}"
        )
    box = boxes[0]

    release = client.get_master(MASTER_ID)
    if release is None:
        return _fail(f"Could not fetch Discogs master {MASTER_ID}")

    try:
        contents = scan(box)
        nicknames, problems = resolve_nicknames(
            contents.nicknames, list(group_by_piece(release))
        )
        if problems:
            return _fail(*contents.problems, *problems)
        movements = build_movements(release, nicknames)
    except ValueError as e:
        return _fail(*str(e).splitlines())

    pending, problems = check(box, movements)
    if problems:
        return _fail(*problems)
    if box.name == TARGET_FOLDER:
        if pending:
            return _fail(f"{len(pending)} unprocessed files in {TARGET_FOLDER!r}")
        print("Nothing to do")
        return 0

    print_plan(box, pending)
    if dry_run:
        return 0
    if not yes and input("\nApply? [y/N] ").strip().lower() != CONFIRM_YES:
        return 0

    try:
        apply(pending, handler)
    except (RuntimeError, OSError) as e:
        return _fail(str(e), "Stopped. Rerun to process what is left.")
    result = folder_manager.rename_folder(str(box), TARGET_FOLDER)
    if not result.success:
        return _fail(result.message)
    print("Done")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--music-root", type=Path, required=True, help="the 'Haydn, Joseph' folder"
    )
    parser.add_argument("--dry-run", action="store_true", help="print the plan only")
    parser.add_argument("--yes", action="store_true", help="skip the confirmation")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(message)s")

    config = load_config()
    if missing := validate_config(config, skip_acr=True):
        return _fail(f"Missing credentials: {', '.join(missing)}")
    return run(
        args.music_root,
        DiscogsClient(config["discogs_user_token"]),
        ID3Handler(),
        FolderManager(),
        dry_run=args.dry_run,
        yes=args.yes,
    )


if __name__ == "__main__":
    sys.exit(main())
