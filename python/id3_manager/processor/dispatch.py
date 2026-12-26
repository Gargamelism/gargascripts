"""Per-file and per-batch processing dispatch."""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import TYPE_CHECKING, List, Optional, Set

from models import (
    AudioFile,
    AudioFormat,
    TrackMetadata,
    ConfirmAction,
    CollisionMap,
    CollisionResolutionAction,
    DiscogsRelease,
    NoACRMatchAction,
    TrackNotInReleaseAction,
)
from cue_sheet import MIN_CUE_TRACKS
from id3_handler import ID3Handler

from . import cue as _cue
from . import finalize as _finalize
from . import matching as _matching
from . import split as _split

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from processor import ID3Processor


def process_files(
    proc: ID3Processor,
    audio_files: List[AudioFile],
    all_files: Optional[List[AudioFile]] = None,
) -> None:
    # all_files is the whole folder/disc; every file in it is offered in the final review.
    all_files = audio_files if all_files is None else all_files
    folder_release: Optional[DiscogsRelease] = None

    for i, af in enumerate(audio_files):
        proc.prompts.show_progress(i + 1, len(audio_files), af.display_name)
        folder_release = process_single_file_obj(proc, af, folder_release)

    _finalize.backfill_disc_info(proc, audio_files)

    conflicting: Set[AudioFile] = set()
    collisions: CollisionMap = _finalize.detect_track_collisions(proc, audio_files)
    while collisions:
        action: CollisionResolutionAction = proc.prompts.confirm_collision_resolution(
            collisions
        )
        match action:
            case CollisionResolutionAction.QUIT:
                sys.exit(0)
            case CollisionResolutionAction.EDIT:
                proc.prompts.edit_collision_files(collisions)
                collisions = _finalize.detect_track_collisions(proc, audio_files)
                continue
            case CollisionResolutionAction.SKIP:
                conflicting = {af for grp in collisions.values() for af in grp}
                for af in conflicting:
                    af.proposed_tags = None
                proc.stats.skipped_files.extend(conflicting)
        break

    review_files = [af for af in all_files if af not in conflicting]
    changed: List[AudioFile] = []

    if review_files:
        for af in review_files:
            proc.prompts.show_file_comparison(af)

        result = proc.prompts.confirm_tag_changes(review_files)
        changed = [af for af in review_files if af.has_actual_changes]

        match result:
            case ConfirmAction.APPLY:
                _finalize.apply_tag_changes(proc, changed)
            case ConfirmAction.QUIT:
                sys.exit(0)
            case _:
                proc.stats.skipped_files.extend(changed)

    if not proc.args.no_file_rename:
        files_only_needing_rename = [
            af
            for af in all_files
            if af not in changed and af.needs_rename and af not in conflicting
        ]
        if files_only_needing_rename:
            _finalize.handle_file_renames(proc, files_only_needing_rename)


def _process_cue_image(proc: ID3Processor, af: AudioFile) -> bool:
    """Process a FLAC image that has a cue; return False if this file isn't one."""
    folder = str(Path(af.file_path).parent)
    split_paths = {
        Path(p) for p in _split.offer_split(proc, folder, only=af.file_path)
    }
    if split_paths:
        split_files = _finalize.discover_audio_files(proc, folder)
        process_files(proc, [f for f in split_files if Path(f.file_path) in split_paths])
        return True

    tracks = _cue.expand_cue_images(folder, [af])
    if len(tracks) < MIN_CUE_TRACKS:
        return False
    if proc.args.rename_only:
        proc.prompts.print(
            f"Skipping cue image under --rename-only: {Path(af.file_path).name}"
        )
    elif proc.args.edit_only:
        proc.stats.skipped_files.extend(tracks)
    else:
        process_files(proc, tracks)
    return True


def process_single_file(proc: ID3Processor, file_path: str) -> None:
    if not ID3Handler.is_supported(file_path):
        logger.warning(f"Unsupported format: {file_path}")
        return

    af = AudioFile(
        file_path=file_path,
        format=ID3Handler.get_format(file_path) or AudioFormat.UNKNOWN,
        current_tags=proc.id3_handler.read_tags(file_path),
    )

    if af.format == AudioFormat.FLAC and _process_cue_image(proc, af):
        return

    if proc.args.rename_only:
        if af.needs_rename:
            _finalize.handle_file_renames(proc, [af])
        return

    if proc.args.edit_only:
        proc.stats.skipped_files.append(af)
        return

    process_single_file_obj(proc, af)

    if af.has_actual_changes:
        proc.prompts.show_file_comparison(af)
        result = proc.prompts.confirm_tag_changes([af])

        match result:
            case ConfirmAction.APPLY:
                _finalize.apply_tag_changes(proc, [af])
            case ConfirmAction.QUIT:
                sys.exit(0)
    elif not proc.args.no_file_rename and af.needs_rename:
        _finalize.handle_file_renames(proc, [af])


def process_single_file_obj(proc: ID3Processor, af: AudioFile, folder_release=None):
    proc.stats.total_files += 1

    if not af.needs_processing and not proc.args.force:
        return folder_release

    acr_result = None
    if proc.acr_client:
        proc.prompts.print(f"\n  Identifying: {af.display_name}")
        if af.cue_track:
            acr_result = proc.acr_client.recognize_with_retry(
                af.file_path, window=(af.cue_track.start_sec, af.cue_track.end_sec)
            )
        else:
            acr_result = proc.acr_client.recognize_with_retry(af.file_path)
        proc.stats.acr_lookups += 1
        af.acr_result = acr_result

        if acr_result:
            proc.prompts.show_acr_result(acr_result)

    if not acr_result and (proc.acr_client or proc.discogs_client):
        # With ACR skipped, search Discogs using the existing tags
        action = (
            proc.prompts.handle_no_acr_match(af.display_name)
            if proc.acr_client
            else NoACRMatchAction.EXISTING
        )

        match action:
            case NoACRMatchAction.MANUAL:
                manual_tags = proc.prompts.get_manual_metadata(af.current_tags)
                if manual_tags:
                    af.proposed_tags = manual_tags
                else:
                    proc.stats.skipped_files.append(af)
                return folder_release
            case NoACRMatchAction.EXISTING:
                title = af.current_tags.title or ""
                artist = af.current_tags.artist or ""
                album = af.current_tags.album
                if not artist and folder_release and folder_release.artists:
                    artist = folder_release.artists[0]

                if not artist and not proc.prompts.auto_yes:
                    proc.prompts.print(
                        f"  Existing tags — title: '{title}', album: '{album or ''}'"
                    )
                    artist, title = proc.prompts.get_modified_search_query(
                        artist, title
                    )

                if artist:
                    acr_result = type(
                        "ACRResult",
                        (),
                        {
                            "title": title,
                            "artists": [artist],
                            "album": album,
                            "confidence": 0.0,
                        },
                    )()
                else:
                    proc.prompts.print("  No artist provided, skipping.")
                    proc.stats.skipped_files.append(af)
                    return folder_release
            case NoACRMatchAction.SKIP:
                proc.stats.skipped_files.append(af)
                return folder_release
            case NoACRMatchAction.QUIT:
                sys.exit(0)

    if not acr_result:
        return folder_release

    if proc.discogs_client:
        if folder_release:
            if _matching.match_track_from_cached_release(
                proc, af, folder_release, acr_result
            ):
                return folder_release
            else:
                action = proc.prompts.handle_track_not_in_release(
                    af.display_name, folder_release.title
                )
                match action:
                    case TrackNotInReleaseAction.SEARCH:
                        selected_release = _matching.search_and_match_discogs(
                            proc, af, acr_result
                        )
                        return selected_release or folder_release
                    case TrackNotInReleaseAction.MANUAL:
                        defaults = TrackMetadata(
                            album=folder_release.title,
                            artist=folder_release.artists[0]
                            if folder_release.artists
                            else None,
                            album_artist=folder_release.artists[0]
                            if folder_release.artists
                            else None,
                            total_discs=folder_release.total_discs
                            if folder_release.total_discs > 1
                            else None,
                            year=folder_release.year,
                            genre=folder_release.genres[0]
                            if folder_release.genres
                            else None,
                        ).merge_with(af.current_tags)
                        manual_tags = proc.prompts.get_manual_metadata(defaults)
                        if manual_tags:
                            af.proposed_tags = manual_tags
                        else:
                            proc.stats.skipped_files.append(af)
                        return folder_release
                    case TrackNotInReleaseAction.SKIP:
                        proc.stats.skipped_files.append(af)
                        return folder_release
                    case TrackNotInReleaseAction.QUIT:
                        sys.exit(0)
        else:
            selected_release = _matching.search_and_match_discogs(proc, af, acr_result)
            return selected_release
    else:
        af.proposed_tags = TrackMetadata(
            title=acr_result.title,
            artist=acr_result.artists[0] if acr_result.artists else None,
            album=acr_result.album,
        )

    return folder_release
