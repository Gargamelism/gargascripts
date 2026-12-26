"""Stateless parsing helpers for Discogs API responses."""

import logging
import re
from enum import StrEnum

from models import DiscogsRelease, DiscogsTrack

logger = logging.getLogger(__name__)

SIDES_PER_DISC = 2


class TracklistRowType(StrEnum):
    """Values of a Discogs tracklist row's `type_`."""

    HEADING = "heading"
    TRACK = "track"


# Position format patterns
_RE_VINYL = re.compile(r"^([A-Za-z])(\d+)$")
_RE_DISC_TRACK = re.compile(r"^(\d+)-(\d+)(?:\.\d+)?$")
_RE_CD_TRACK = re.compile(r"^CD(\d*)-(\d+)$", re.IGNORECASE)
_RE_DVD = re.compile(r"^DVD\d*-", re.IGNORECASE)
_RE_ROMAN_NUMERAL = re.compile(
    r"^(?=[IVXL])(XC|XL|L?X{0,3})(IX|IV|V?I{0,3})$", re.IGNORECASE
)
_RE_SIMPLE_TRACK = re.compile(r"^(\d+)$")

# Artist name cleanup
_RE_ARTIST_DISAMBIG = re.compile(r"\s*\(\d+\)$")


def is_vinyl_position(position: str) -> bool:
    return bool(_RE_VINYL.match(position))


def parse_vinyl_position(position: str) -> tuple:
    match = _RE_VINYL.match(position)
    if match:
        return match.group(1).upper(), int(match.group(2))
    return None, None


def side_to_disc(side: str) -> int:
    """Disc number of an uppercase vinyl side letter: A and B are disc 1."""
    return (ord(side) - ord("A")) // SIDES_PER_DISC + 1


def is_roman_numeral_position(position: str) -> bool:
    return bool(_RE_ROMAN_NUMERAL.match(position))


def parse_roman_numeral_position(roman: str) -> int:
    roman_values = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100}
    total = 0
    prev_value = 0
    for char in reversed(roman.upper()):
        value = roman_values.get(char, 0)
        if value < prev_value:
            total -= value
        else:
            total += value
        prev_value = value
    return total


def parse_position(position: str) -> tuple:
    """Parse track position string into (track_number, disc_number)."""
    if not position:
        return None, None

    disc_track_match = _RE_DISC_TRACK.match(position)
    if disc_track_match:
        return int(disc_track_match.group(2)), int(disc_track_match.group(1))

    cd_match = _RE_CD_TRACK.match(position)
    if cd_match:
        disc = cd_match.group(1)
        return int(cd_match.group(2)), int(disc) if disc else None

    vinyl_match = _RE_VINYL.match(position)
    if vinyl_match:
        side = vinyl_match.group(1).upper()
        track = int(vinyl_match.group(2))
        disc = side_to_disc(side)
        return track, disc

    simple_match = _RE_SIMPLE_TRACK.match(position)
    if simple_match:
        return int(simple_match.group(1)), None

    if _RE_ROMAN_NUMERAL.match(position):
        return parse_roman_numeral_position(position), None

    return None, None


def join_artists(artists: list) -> str:
    """Join Discogs artist entries using their `join` strings, e.g. "A & B"."""
    parts = []
    for artist in artists:
        join = (artist.get("join") or "").strip()
        parts += [
            _RE_ARTIST_DISAMBIG.sub("", artist.get("name", "")),
            ", " if join in ("", ",") else f" {join} ",
        ]
    return "".join(parts[:-1])


def _iter_track_entries(tracklist: list, heading: str = None) -> list:
    """Flatten a Discogs tracklist, descending into sub_tracks (used for
    box sets / classical works where movements are nested under a heading).
    Each returned entry carries its parent heading title, if any — either the
    index track holding its sub_tracks, or the last preceding "heading" row."""
    entries = []
    for track_data in tracklist:
        if track_data.get("type_") == TracklistRowType.HEADING:
            heading = track_data.get("title") or heading
        sub_tracks = track_data.get("sub_tracks")
        if sub_tracks:
            sub_heading = track_data.get("title") or heading
            entries.extend(_iter_track_entries(sub_tracks, sub_heading))
            continue
        entry = dict(track_data)
        entry["heading"] = heading
        entries.append(entry)
    return entries


def parse_release(data: dict, is_master: bool = False) -> DiscogsRelease:
    """Parse a Discogs release or master API response dict into a DiscogsRelease."""
    raw_tracks = []
    has_vinyl_positions = False

    for track_data in _iter_track_entries(data.get("tracklist", [])):
        row_type = track_data.get("type_", TracklistRowType.TRACK)
        if row_type != TracklistRowType.TRACK:
            continue
        position = track_data.get("position", "")
        if _RE_DVD.match(position):
            continue
        if is_vinyl_position(position):
            has_vinyl_positions = True
        raw_tracks.append(
            {
                "position": position,
                "title": track_data.get("title", ""),
                "duration": track_data.get("duration"),
                "heading": track_data.get("heading"),
                "artist": join_artists(track_data.get("artists", [])) or None,
            }
        )

    tracklist = []

    if has_vinyl_positions:
        vinyl_tracks = []
        non_vinyl_tracks = []

        for track_data in raw_tracks:
            position = track_data["position"]
            if is_vinyl_position(position):
                side, track_on_side = parse_vinyl_position(position)
                vinyl_tracks.append((side, track_on_side, track_data))
            else:
                non_vinyl_tracks.append(track_data)

        vinyl_tracks.sort(key=lambda x: (x[0], x[1]))

        track_number = 1
        current_disc = 1

        for side, track_on_side, track_data in vinyl_tracks:
            disc = side_to_disc(side)
            if disc != current_disc:
                track_number = 1
                current_disc = disc

            tracklist.append(
                DiscogsTrack(
                    position=track_data["position"],
                    title=track_data["title"],
                    duration=track_data["duration"],
                    track_number=track_number,
                    disc_number=disc,
                    heading=track_data["heading"],
                    artist=track_data["artist"],
                )
            )
            track_number += 1

        for track_data in non_vinyl_tracks:
            track_num, disc_num = parse_position(track_data["position"])
            tracklist.append(
                DiscogsTrack(
                    position=track_data["position"],
                    title=track_data["title"],
                    duration=track_data["duration"],
                    track_number=track_num,
                    disc_number=disc_num,
                    heading=track_data["heading"],
                    artist=track_data["artist"],
                )
            )
    else:
        for track_data in raw_tracks:
            position = track_data["position"]
            track_num, disc_num = parse_position(position)
            tracklist.append(
                DiscogsTrack(
                    position=position,
                    title=track_data["title"],
                    duration=track_data["duration"],
                    track_number=track_num,
                    disc_number=disc_num,
                    heading=track_data["heading"],
                    artist=track_data["artist"],
                )
            )

    for i, track in enumerate(tracklist, 1):
        track.sequential_number = i

    unparsed = [t.position for t in tracklist if t.track_number is None]
    if unparsed:
        logger.debug(
            "Discogs %s %s: unparsed positions %s",
            "master" if is_master else "release",
            data.get("id"),
            unparsed,
        )

    disc_numbers = {t.disc_number for t in tracklist if t.disc_number}
    total_discs = max(disc_numbers) if disc_numbers else 1

    artists = [a.get("name", "") for a in data.get("artists", [])]
    artists = [_RE_ARTIST_DISAMBIG.sub("", a) for a in artists]

    labels = data.get("labels", [])
    label = labels[0].get("name") if labels else None

    return DiscogsRelease(
        release_id=data.get("id", 0),
        title=data.get("title", ""),
        artists=artists,
        year=data.get("year", 0),
        tracklist=tracklist,
        total_discs=total_discs,
        genres=data.get("genres", []),
        label=label,
        is_master=is_master,
        has_vinyl_discs=has_vinyl_positions and total_discs > 1,
        unparsed_positions=unparsed,
    )
