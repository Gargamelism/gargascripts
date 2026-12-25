"""Virtual tracks for single-FLAC + CUE albums: discovery, apply, and pair rename."""

import os
from collections import defaultdict
from dataclasses import replace
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from cue_sheet import CueSheet, find_images, parse_cue, track_metadata, write_cue
from folder_manager.naming import sanitize_name
from models import AudioFile, AudioFormat, TrackMetadata


def expand_cue_images(
    folder_path: str, audio_files: List[AudioFile]
) -> List[AudioFile]:
    """Replace each FLAC image that has a cue with one AudioFile per cue track."""
    images = {Path(flac): sheet for sheet, flac in find_images(folder_path)}
    expanded: List[AudioFile] = []
    for af in audio_files:
        sheet = images.get(Path(af.file_path))
        if sheet is None:
            expanded.append(af)
            continue
        sheet.siblings = [
            AudioFile(
                file_path=af.file_path,
                format=AudioFormat.FLAC,
                current_tags=track_metadata(sheet, track, af.current_tags),
                cue_track=track,
                cue_sheet=sheet,
            )
            for track in sheet.tracks
        ]
        expanded.extend(sheet.siblings)
    return expanded


def image_filename(metadata: TrackMetadata, extension: str) -> Optional[str]:
    artist = metadata.album_artist or metadata.artist
    if not artist or not metadata.album:
        return None
    disc = ""
    if metadata.disc_number and metadata.total_discs and metadata.total_discs > 1:
        disc = f" CD{metadata.disc_number}"
    return f"{sanitize_name(artist)} - {sanitize_name(metadata.album)}{disc}{extension}"


def apply_cue_changes(proc, cue_files: List[AudioFile]) -> Tuple[bool, List[AudioFile]]:
    """Write proposed tags to each image's cue and FLAC, then rename the pair.

    Returns (ok, one AudioFile per updated image)."""
    groups: Dict[str, List[AudioFile]] = defaultdict(list)
    for af in cue_files:
        if af.proposed_tags:
            groups[af.cue_sheet.path].append(af)

    tagged: List[AudioFile] = []
    for files in groups.values():
        sheet = files[0].cue_sheet
        # Existing values win, as in SafeWriter, so the cue and the FLAC stay in step
        updates = {
            af.cue_track.number: af.current_tags.merge_with(af.proposed_tags)
            for af in files
        }
        first = updates[files[0].cue_track.number]
        album = replace(first, title=None, track_number=None, artist=first.album_artist)

        if proc.args.dry_run:
            proc.prompts.print(
                f"  [DRY RUN] Would update cue: {Path(sheet.path).name} "
                f"({len(files)} tracks)"
            )
            proc.prompts.print(
                f"  [DRY RUN] Would update: {Path(files[0].file_path).name} "
                f"(album: {album.album}, artist: {album.album_artist}, "
                f"year: {album.year}, genre: {album.genre})"
            )
        else:
            error = _write_pair(proc, sheet, files[0].file_path, updates, album)
            if error:
                proc.stats.errors.append(error)
                proc.prompts.print(f"  Error: {error}")
                return False, tagged
            proc.prompts.print(
                f"  Updated: {Path(sheet.path).name} ({len(files)} tracks)"
            )
            proc.stats.tags_updated += len(files)
            tagged.append(files[0])

        if not proc.args.no_file_rename:
            _rename_pair(proc, sheet, files[0].file_path, album)

    return True, tagged


def _write_pair(
    proc,
    sheet: CueSheet,
    flac_path: str,
    updates: Dict[int, TrackMetadata],
    album: TrackMetadata,
) -> Optional[str]:
    """Write the cue, then the FLAC; put the cue back if the FLAC fails."""
    try:
        original = Path(sheet.path).read_bytes()
        _write_atomic(sheet.path, write_cue(sheet, updates, album))
    except OSError as e:
        return f"Failed to write cue: {sheet.path}: {e}"

    try:
        ok = proc.id3_handler.write_tags(flac_path, album, preserve_existing=True)
        error = None if ok else f"Failed to write tags: {flac_path}"
    except RuntimeError as e:
        error = str(e)

    if error:
        try:
            _write_atomic(sheet.path, original)
        except OSError as e:
            error += f"; restoring {sheet.path} also failed: {e}"
        return error

    _reload(sheet)
    return None


def _rename_pair(proc, sheet: CueSheet, flac_path: str, album: TrackMetadata) -> None:
    new_flac = image_filename(album, ".flac")
    new_cue = image_filename(album, ".cue")
    if not new_flac or not new_cue:
        return
    old_flac, old_cue = Path(flac_path), Path(sheet.path)
    renames = [
        (str(old), new)
        for old, new in ((old_flac, new_flac), (old_cue, new_cue))
        if old.name != new
    ]
    if not renames or not proc.prompts.confirm_file_renames(renames):
        return

    if proc.args.dry_run:
        for old, new in renames:
            proc.prompts.print(f"  [DRY RUN] Would rename: {Path(old).name} -> {new}")
        return

    for old, new in renames:
        commit = proc.folder_manager.rename_audio_file(old, new)
        if not commit.success:
            proc.prompts.print(f"  Failed: {Path(old).name} - {commit.message}")
            proc.stats.errors.append(f"Failed to rename {old}: {commit.message}")
            if Path(old) == old_flac:
                return
            continue
        proc.prompts.print(f"  Renamed: {Path(old).name} -> {new}")
        if Path(old) == old_flac:
            for sibling in sheet.siblings:
                sibling.file_path = str(old_flac.with_name(new))
        else:
            sheet.path = str(old_cue.with_name(new))

    # Even if the cue kept its old name, it must point at the renamed FLAC
    try:
        _write_atomic(sheet.path, write_cue(sheet, {}, None, file_name=new_flac))
    except OSError as e:
        proc.stats.errors.append(f"Failed to write cue: {sheet.path}: {e}")
        return
    _reload(sheet)


def _write_atomic(path: str, data: bytes) -> None:
    tmp = Path(f"{path}.tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _reload(sheet: CueSheet) -> None:
    """Refresh the sheet in place: every sibling shares this object."""
    fresh = parse_cue(sheet.path)
    fresh.siblings = sheet.siblings
    vars(sheet).update(vars(fresh))
