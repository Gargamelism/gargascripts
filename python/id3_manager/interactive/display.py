"""Display-only methods for InteractivePrompts."""

import sys
from enum import StrEnum
from pathlib import Path
from typing import List, Optional

from .line_input import read_line
from models import (
    AudioFile,
    ACRCloudResult,
    DiscogsCandidateAction,
    DiscogsRelease,
    ProcessingStats,
)

RULE_WIDTH = 60
LABEL_WIDTH = 14
VALUE_WIDTH = 22
TRUNCATE_LEN = 40
ELLIPSIS = "..."
MAX_UNPARSED_SHOWN = 5
MAX_GENRES_SHOWN = 3
PROGRESS_BAR_WIDTH = 30
MAX_SUMMARY_ITEMS = 10


class CandidateMenuKey(StrEnum):
    """Keys of the candidate menu, in the order the prompt lists them."""

    MANUAL_URL = "u"
    MANUAL = "m"
    SKIP = "s"
    QUIT = "q"


def show_file_comparison(ui, audio_file: AudioFile) -> None:
    filename = audio_file.display_name
    print(f"\n{ui._c('bold', 'File:')} {filename}")
    print("-" * RULE_WIDTH)

    current = audio_file.current_tags
    proposed = audio_file.proposed_tags

    fields = [
        ("Title", current.title, proposed.title if proposed else None),
        ("Artist", current.artist, proposed.artist if proposed else None),
        ("Album", current.album, proposed.album if proposed else None),
        (
            "Album Artist",
            current.album_artist,
            proposed.album_artist if proposed else None,
        ),
        (
            "Track #",
            f"{current.track_number or '?'}/{current.total_tracks or '?'}"
            if current.track_number
            else None,
            f"{proposed.track_number or '?'}/{proposed.total_tracks or '?'}"
            if proposed and proposed.track_number
            else None,
        ),
        (
            "Disc #",
            f"{current.disc_number or '?'}/{current.total_discs or '?'}"
            if current.disc_number
            else None,
            f"{proposed.disc_number or '?'}/{proposed.total_discs or '?'}"
            if proposed and proposed.disc_number
            else None,
        ),
        ("Year", current.year, proposed.year if proposed else None),
        ("Genre", current.genre, proposed.genre if proposed else None),
    ]

    print(
        f"{'Field':<{LABEL_WIDTH}} {'Current':<{VALUE_WIDTH}} {'Proposed':<{VALUE_WIDTH}}"
    )
    print(f"{'=' * LABEL_WIDTH} {'=' * VALUE_WIDTH} {'=' * VALUE_WIDTH}")

    for field, curr, prop in fields:
        curr_str = str(curr) if curr else ui._c("dim", "(empty)")
        if prop is None:
            prop_str = ui._c("dim", "(unchanged)")
        elif str(prop) != str(curr):
            prop_str = ui._c("green", str(prop))
        else:
            prop_str = str(prop)
        if len(curr_str) > TRUNCATE_LEN:
            curr_str = curr_str[: TRUNCATE_LEN - len(ELLIPSIS)] + ELLIPSIS
        if len(prop_str) > TRUNCATE_LEN:
            prop_str = prop_str[: TRUNCATE_LEN - len(ELLIPSIS)] + ELLIPSIS
        print(
            f"{field:<{LABEL_WIDTH}} {curr_str:<{VALUE_WIDTH}} {prop_str:<{VALUE_WIDTH}}"
        )


def show_acr_result(ui, result: ACRCloudResult) -> None:
    print(f"\n{ui._c('cyan', 'ACRCloud Match:')}")
    print(f"  Title:      {result.title}")
    print(f"  Artist:     {', '.join(result.artists)}")
    if result.album:
        print(f"  Album:      {result.album}")
    print(f"  Confidence: {result.confidence:.0%}")


def show_discogs_candidates(
    ui, releases: List[DiscogsRelease]
) -> Optional[int | DiscogsCandidateAction]:
    if ui.auto_yes and releases:
        return 0

    print(f"\n{ui._c('cyan', 'Discogs Search Results:')}")
    print("-" * RULE_WIDTH)

    for i, release in enumerate(releases, 1):
        artists = ", ".join(release.artists)
        discogs_url = release.discogs_url
        print(f"  [{i}] {release.title} ({release.year})")
        print(f"      Artists: {artists}")
        print(f"      Tracks: {len(release.tracklist)}, Discs: {release.total_discs}")
        if release.unparsed_positions:
            unparsed = release.unparsed_positions
            shown = ", ".join(p or '""' for p in unparsed[:MAX_UNPARSED_SHOWN])
            more = "…" if len(unparsed) > MAX_UNPARSED_SHOWN else ""
            print(
                f"      {ui._c('yellow', f'⚠ Unparsed positions ({len(unparsed)}): {shown}{more}')}"
            )
        if release.genres:
            print(f"      Genres: {', '.join(release.genres[:MAX_GENRES_SHOWN])}")
        print(f"      {ui._c('dim', discogs_url)}")
        print()

    print(f"  [{CandidateMenuKey.MANUAL_URL}] Enter Discogs URL/ID manually")
    print(f"  [{CandidateMenuKey.MANUAL}] Enter metadata manually")
    print(f"  [{CandidateMenuKey.SKIP}] Skip this file")
    print(f"  [{CandidateMenuKey.QUIT}] Quit processing")

    keys = "/".join(CandidateMenuKey)
    while True:
        choice = read_line(
            f"\n{ui._c('bold', f'Select release [1-{len(releases)}/{keys}]: ')} "
        ).strip()
        match choice.lower():
            case CandidateMenuKey.SKIP:
                return DiscogsCandidateAction.SKIP
            case CandidateMenuKey.QUIT:
                sys.exit(0)
            case CandidateMenuKey.MANUAL_URL:
                return DiscogsCandidateAction.MANUAL_URL
            case CandidateMenuKey.MANUAL:
                return DiscogsCandidateAction.MANUAL
        try:
            idx = int(choice)
            if 1 <= idx <= len(releases):
                return idx - 1
        except ValueError:
            pass
        print(ui._c("red", "Invalid selection. Try again."))


def show_file_rename(ui, current_name: str, new_name: str) -> None:
    print(f"  {current_name}")
    print(f"    -> {ui._c('green', new_name)}")


def show_progress(ui, current: int, total: int, message: str = "") -> None:
    if ui.quiet:
        return
    filled = int(PROGRESS_BAR_WIDTH * current / total) if total > 0 else 0
    bar = "=" * filled + "-" * (PROGRESS_BAR_WIDTH - filled)
    pct = (current / total * 100) if total > 0 else 0
    print(
        f"\r[{bar}] {pct:5.1f}% ({current}/{total}) {message}\033[K", end="", flush=True
    )
    if current == total:
        print()


def show_summary(ui, stats: ProcessingStats) -> None:
    print(f"\n{ui._c('bold', '=' * RULE_WIDTH)}")
    print(f"{ui._c('bold', 'Processing Summary')}")
    print("=" * RULE_WIDTH)
    print(f"Files processed:     {stats.total_files}")
    print(f"Tags updated:        {ui._c('green', str(stats.tags_updated))}")
    print(f"Files skipped:       {stats.files_skipped}")
    print(f"ACRCloud lookups:    {stats.acr_lookups}")
    print(f"Discogs lookups:     {stats.discogs_lookups}")
    print(f"Folders renamed:     {stats.folders_renamed}")
    if stats.malformed_files:
        print(
            f"\n{ui._c('yellow', f'Malformed files ({len(stats.malformed_files)}):')}"
        )
        for malformed in stats.malformed_files[:MAX_SUMMARY_ITEMS]:
            print(f"  - {Path(malformed).name}")
        if len(stats.malformed_files) > MAX_SUMMARY_ITEMS:
            print(f"  ... and {len(stats.malformed_files) - MAX_SUMMARY_ITEMS} more")
    if stats.errors:
        print(f"\n{ui._c('red', 'Errors:')}")
        for error in stats.errors[:MAX_SUMMARY_ITEMS]:
            print(f"  - {error}")
        if len(stats.errors) > MAX_SUMMARY_ITEMS:
            print(f"  ... and {len(stats.errors) - MAX_SUMMARY_ITEMS} more errors")


def show_folder_status(
    ui, folder_path: str, file_count: int, needs_tag_update: int, needs_rename: int
) -> None:
    print(f"\n{ui._c('bold', 'Processing folder:')} {folder_path}")
    print(f"  Files found: {file_count}")
    print(f"  Need tag update: {needs_tag_update}")
    print(f"  Need rename: {needs_rename}")
