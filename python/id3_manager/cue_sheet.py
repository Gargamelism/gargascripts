"""CUE sheet parsing, in-place rewriting, and FLAC image detection."""

import codecs
import logging
import re
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Tuple

from models import TrackMetadata

logger = logging.getLogger(__name__)

SECONDS_PER_MINUTE = 60
FRAMES_PER_SECOND = 75
_INDEX_POSITION_RE = re.compile(r"(\d+):(\d{1,2}):(\d{1,2})")
_LINE_BREAKS_RE = re.compile(r"[\r\n]+")
_YEAR_RE = re.compile(r"\d{4}")


class CueKeyword(StrEnum):
    """Cue sheet keywords we understand; DATE and GENRE appear as REM comments."""

    REM = "REM"
    DATE = "DATE"
    GENRE = "GENRE"
    FILE = "FILE"
    TRACK = "TRACK"
    TITLE = "TITLE"
    PERFORMER = "PERFORMER"
    INDEX = "INDEX"


class CueEncoding(StrEnum):
    """Encodings we read and write cue sheets in."""

    UTF8 = "utf-8"
    UTF8_BOM = "utf-8-sig"
    CP1252 = "cp1252"


@dataclass
class CueTrack:
    number: int
    title: Optional[str]
    performer: Optional[str]
    start_frames: int  # INDEX 01, in CD frames (75/s)
    start_sec: float
    end_frames: Optional[int] = None  # next track's start; None = end of file
    end_sec: Optional[float] = None


@dataclass
class CueSheet:
    path: str
    file_name: Optional[str]
    title: Optional[str]
    performer: Optional[str]
    date: Optional[str]
    genre: Optional[str]
    tracks: List[CueTrack]
    is_single_image: bool
    encoding: CueEncoding
    newline: str
    lines: List[str]  # split on "\n"; CRLF files keep their "\r" so rewrites are exact
    # Every virtual AudioFile of this image, so a pair rename reaches all of them.
    siblings: list = field(default_factory=list, repr=False, compare=False)


def _unquote(value: str) -> Optional[str]:
    value = value.strip()
    if value.startswith('"'):
        end = value.rfind('"')
        value = value[1:end] if end > 0 else value[1:]
    return value or None


def _split_word(text: str) -> Tuple[str, str]:
    word, *rest = text.split(None, 1) or [""]
    return word, rest[0].strip() if rest else ""


def _scan(
    lines: List[str],
) -> Iterator[Tuple[int, Optional[int], CueKeyword, str]]:
    """Yield (line index, section, keyword, rest) for the lines we understand.

    section is None in the header, the track number in an audio track, -1 in a data track."""
    section: Optional[int] = None
    for i, line in enumerate(lines):
        word, rest = _split_word(line)
        match word.upper():
            case CueKeyword.REM:
                word, rest = _split_word(rest)
                match word.upper():
                    case CueKeyword.DATE | CueKeyword.GENRE if section is None:
                        yield i, section, CueKeyword(word.upper()), rest
            case CueKeyword.TRACK:
                number, kind = _split_word(rest)
                section = int(number) if kind.upper() == "AUDIO" else -1
                yield i, section, CueKeyword.TRACK, rest
            case (
                CueKeyword.FILE
                | CueKeyword.TITLE
                | CueKeyword.PERFORMER
                | CueKeyword.INDEX
            ):
                yield i, section, CueKeyword(word.upper()), rest


def _index_frames(rest: str) -> Optional[int]:
    """Frames of an INDEX 01 line; None for any other index."""
    number, position = _split_word(rest)
    if int(number) != 1:
        return None
    match = _INDEX_POSITION_RE.fullmatch(position)
    if not match:
        raise ValueError(f"bad INDEX position: {rest}")
    mm, ss, ff = map(int, match.groups())
    if ss >= SECONDS_PER_MINUTE or ff >= FRAMES_PER_SECOND:
        raise ValueError(f"bad INDEX position: {rest}")
    return (mm * SECONDS_PER_MINUTE + ss) * FRAMES_PER_SECOND + ff


def parse_cue(path) -> CueSheet:
    """Parse a cue sheet. Raises ValueError if it is unreadable or malformed."""
    try:
        raw = Path(path).read_bytes()
    except OSError as e:
        raise ValueError(f"cannot read cue: {e}") from e

    if raw.startswith(codecs.BOM_UTF8):
        encoding = CueEncoding.UTF8_BOM
        text = raw.decode(encoding)
    else:
        try:
            encoding = CueEncoding.UTF8
            text = raw.decode(encoding)
        except UnicodeDecodeError:
            encoding = CueEncoding.CP1252
            text = raw.decode(encoding)

    lines = text.split("\n")
    header: Dict[CueKeyword, Optional[str]] = {}
    tracks: Dict[int, Dict] = {}
    files: List[str] = []

    for _, section, key, rest in _scan(lines):
        match key:
            case CueKeyword.FILE:
                files.append(rest)
            case _ if section == -1:
                continue
            case CueKeyword.TRACK:
                if section in tracks:
                    raise ValueError(f"duplicate track {section}")
                tracks[section] = {}
            case CueKeyword.INDEX:
                if section is None:
                    raise ValueError("INDEX before the first TRACK")
                frames = _index_frames(rest)
                if frames is not None:
                    tracks[section].setdefault("start", frames)
            case _:
                target = header if section is None else tracks[section]
                target.setdefault(key, _unquote(rest))

    cue_tracks = []
    for number, info in tracks.items():
        if "start" not in info:
            raise ValueError(f"track {number} has no INDEX 01")
        start = info["start"]
        cue_tracks.append(
            CueTrack(
                number=number,
                title=info.get(CueKeyword.TITLE),
                performer=info.get(CueKeyword.PERFORMER),
                start_frames=start,
                start_sec=start / FRAMES_PER_SECOND,
            )
        )

    is_single_image = len(files) == 1
    if is_single_image:
        for track, following in zip(cue_tracks, cue_tracks[1:]):
            if following.start_frames <= track.start_frames:
                raise ValueError(f"track {following.number} starts out of order")
            track.end_frames = following.start_frames
            track.end_sec = following.start_sec

    file_name = None
    if files:
        name = files[0]
        file_name = _unquote(name if name.startswith('"') else name.rsplit(None, 1)[0])

    return CueSheet(
        path=str(path),
        file_name=file_name,
        title=header.get(CueKeyword.TITLE),
        performer=header.get(CueKeyword.PERFORMER),
        date=header.get(CueKeyword.DATE) and _unquote(header[CueKeyword.DATE]),
        genre=header.get(CueKeyword.GENRE),
        tracks=cue_tracks,
        is_single_image=is_single_image,
        encoding=encoding,
        newline="\r\n" if lines[0].endswith("\r") else "\n",
        lines=lines,
    )


def write_cue(
    sheet: CueSheet,
    updates: Dict[int, TrackMetadata],
    album: Optional[TrackMetadata],
    file_name: Optional[str] = None,
) -> bytes:
    """Return the cue's bytes with the given values replaced or inserted.

    None values and values that already match leave their line untouched."""
    lines = sheet.lines
    positions: Dict[Tuple[Optional[int], CueKeyword], Tuple[int, str]] = {}
    for i, section, key, rest in _scan(lines):
        positions.setdefault(
            (None if key == CueKeyword.FILE else section, key), (i, rest)
        )

    replaced: Dict[int, str] = {}
    before: Dict[int, List[str]] = {}
    after: Dict[int, List[str]] = {}
    file_index, file_rest = positions[(None, CueKeyword.FILE)]

    def clean(value) -> str:
        # CUE has no escaping and is line-based
        return _LINE_BREAKS_RE.sub(" ", str(value)).replace('"', "'")

    def indent_of(index: int) -> str:
        line = lines[index]
        return line[: len(line) - len(line.lstrip())].rstrip("\r")

    def replace_line(index: int, content: str) -> None:
        eol = "\r" if lines[index].endswith("\r") else ""
        replaced[index] = f"{indent_of(index)}{content}{eol}"

    def put(section: Optional[int], key: CueKeyword, value, prefix: str = "") -> None:
        if not value:
            return
        new = clean(value)
        content = (
            f"{prefix}{key} {new}"
            if key == CueKeyword.DATE
            else f'{prefix}{key} "{new}"'
        )
        existing = positions.get((section, key))
        if existing:
            index, rest = existing
            old = _unquote(rest) or ""
            # A full date such as 1999-05-01 already carries the year
            if old == new or (key == CueKeyword.DATE and old.startswith(new)):
                return
            replace_line(index, content)
            return
        eol = "\r" if sheet.newline == "\r\n" else ""
        if section is None:
            before.setdefault(file_index, []).append(content + eol)
        else:
            index = positions[(section, CueKeyword.TRACK)][0]
            indent = indent_of(index + 1) if index + 1 < len(lines) else ""
            after.setdefault(index, []).append(f"{indent or '    '}{content}{eol}")

    for number, metadata in updates.items():
        put(number, CueKeyword.TITLE, metadata.title)
        put(number, CueKeyword.PERFORMER, metadata.artist)

    if album:
        put(None, CueKeyword.TITLE, album.album)
        put(None, CueKeyword.PERFORMER, album.album_artist)
        put(None, CueKeyword.DATE, album.year, "REM ")
        put(None, CueKeyword.GENRE, album.genre, "REM ")

    if file_name:
        kind = file_rest.split()[-1]
        replace_line(file_index, f'FILE "{clean(file_name)}" {kind}')

    out: List[str] = []
    for i, line in enumerate(lines):
        out.extend(before.get(i, []))
        out.append(replaced.get(i, line))
        out.extend(after.get(i, []))

    text = "\n".join(out)
    try:
        return text.encode(sheet.encoding)
    except UnicodeEncodeError:
        logger.warning(
            f"{Path(sheet.path).name}: new values do not fit {sheet.encoding}, "
            "saving as UTF-8"
        )
        return text.encode(CueEncoding.UTF8_BOM)


def resolve_image_path(sheet: CueSheet, flac_paths: List[str]) -> Optional[str]:
    """Pick the FLAC a cue describes, or None if nothing matches."""

    def find(attribute: str, wanted: str) -> Optional[str]:
        for path in flac_paths:
            if getattr(Path(path), attribute).lower() == wanted.lower():
                return path
        return None

    found = None
    if sheet.file_name:
        # Cues written on Windows may carry a path
        name = sheet.file_name.replace("\\", "/")
        found = find("name", Path(name).name) or find("stem", Path(name).stem)
    found = found or find("stem", Path(sheet.path).stem)
    if not found and len(flac_paths) == 1:
        found = flac_paths[0]
    return found


def find_images(folder_path: str) -> List[Tuple[CueSheet, str]]:
    """Return (sheet, flac_path) for every single-FLAC + CUE image in a folder."""
    folder = Path(folder_path)
    if not folder.is_dir():
        return []
    entries = sorted(p for p in folder.iterdir() if p.is_file())
    cues = [p for p in entries if p.suffix.lower() == ".cue"]
    flac_paths = [str(p) for p in entries if p.suffix.lower() == ".flac"]

    images: List[Tuple[CueSheet, str]] = []
    claimed = set()
    for cue in cues:
        try:
            sheet = parse_cue(cue)
        except ValueError as e:
            logger.warning(f"Skipping cue {cue.name}: {e}")
            continue
        if not sheet.is_single_image or len(sheet.tracks) < 2:
            continue
        flac_path = resolve_image_path(sheet, flac_paths)
        if flac_path is None or flac_path in claimed:
            continue
        claimed.add(flac_path)
        images.append((sheet, flac_path))
    return images


def track_metadata(
    sheet: CueSheet, track: CueTrack, flac: TrackMetadata
) -> TrackMetadata:
    """Tags of one cue track: the cue wins per track, the FLAC wins per album."""
    year = _YEAR_RE.match(sheet.date or "")
    return TrackMetadata(
        title=track.title,
        artist=track.performer or sheet.performer or flac.artist,
        album=flac.album or sheet.title,
        album_artist=flac.album_artist or sheet.performer,
        track_number=track.number,
        total_tracks=len(sheet.tracks),
        disc_number=flac.disc_number,
        total_discs=flac.total_discs,
        year=flac.year or (int(year.group()) if year else None),
        genre=flac.genre or sheet.genre,
    )
