"""Split a single-FLAC + CUE image into per-track FLACs."""

import logging
from dataclasses import replace
from pathlib import Path
from typing import List, Optional

import soundfile
from mutagen.flac import FLAC

from cue_sheet import (
    FRAMES_PER_SECOND,
    CueSheet,
    CueTrack,
    find_images,
    track_metadata,
)
from folder_manager.naming import generate_filename, sanitize_name
from id3_handler.tag_handlers.flac import FlacTagHandler
from models import TrackMetadata

logger = logging.getLogger(__name__)

ORIGINALS_DIR = ".cue_image"
_PER_IMAGE_TAGS = {"CUESHEET", "TITLE", "ARTIST", "TRACKNUMBER", "TOTALTRACKS"}
_ALBUM_FIELDS = ("album", "album_artist", "disc_number", "total_discs", "year", "genre")


def _output_name(track: CueTrack, metadata: TrackMetadata) -> str:
    return (
        generate_filename(metadata, ".flac")
        or f"{track.number:02d} - {sanitize_name(track.title or 'Track')}.flac"
    )


def _write_tags(source: FLAC, out: Path, metadata: TrackMetadata) -> None:
    target = FLAC(out)
    if target.tags is None:
        target.add_tags()
    copied = {}
    for key, value in source.tags or []:
        if key.upper() not in _PER_IMAGE_TAGS:
            copied.setdefault(key, []).append(value)
    for key, values in copied.items():
        target[key] = values
    for picture in source.pictures:
        target.add_picture(picture)
    target.save()
    FlacTagHandler().write_tags(str(out), metadata)


def split_image(sheet: CueSheet, flac_path: str, out_dir: str) -> List[str]:
    """Write one FLAC per cue track; on failure remove them all and raise RuntimeError."""
    written: List[Path] = []
    try:
        handler = FlacTagHandler()
        image_tags = handler.read_tags(flac_path)
        source = FLAC(flac_path)

        jobs = []
        for track in sheet.tracks:
            metadata = track_metadata(sheet, track, image_tags)
            out = Path(out_dir) / _output_name(track, metadata)
            if out.exists():
                raise FileExistsError(f"target already exists: {out.name}")
            # Album tags the image has are copied verbatim; fill only the missing ones
            present = {f: None for f in _ALBUM_FIELDS if getattr(image_tags, f)}
            jobs.append((track, out, replace(metadata, **present)))

        with soundfile.SoundFile(flac_path) as src:
            sr = src.samplerate
            if sheet.tracks[-1].start_frames * sr // FRAMES_PER_SECOND >= src.frames:
                raise ValueError("cue runs past the end of the audio")
            for i, (track, out, metadata) in enumerate(jobs):
                # Audio before the first INDEX 01 stays with track 1, so nothing is lost
                start = track.start_frames * sr // FRAMES_PER_SECOND if i else 0
                end = (
                    src.frames
                    if track.end_frames is None
                    else track.end_frames * sr // FRAMES_PER_SECOND
                )
                src.seek(start)
                data = src.read(end - start, dtype="int32", always_2d=True)
                if len(data) != end - start:
                    raise ValueError(f"short read on track {track.number}")
                written.append(out)
                soundfile.write(out, data, sr, format="FLAC", subtype=src.subtype)
                _write_tags(source, out, metadata)
    except Exception as e:
        for path in written:
            path.unlink(missing_ok=True)
        raise RuntimeError(f"Failed to split {Path(flac_path).name}: {e}") from e
    return [str(p) for p in written]


def _split_and_stash(sheet: CueSheet, flac_path: str) -> List[str]:
    """Split one image, then move its FLAC and cue into .cue_image/."""
    folder = Path(flac_path).parent
    stash = folder / ORIGINALS_DIR
    originals = [Path(flac_path), Path(sheet.path)]
    for original in originals:
        if (stash / original.name).exists():
            raise RuntimeError(
                f"Not splitting {original.name}: already in {ORIGINALS_DIR}/"
            )

    new_files = split_image(sheet, flac_path, str(folder))
    moved: List[Path] = []
    try:
        stash.mkdir(exist_ok=True)
        for original in originals:
            original.rename(stash / original.name)
            moved.append(original)
    except OSError as e:
        for original in moved:
            (stash / original.name).rename(original)
        for path in new_files:
            Path(path).unlink(missing_ok=True)
        raise RuntimeError(
            f"Could not move {Path(flac_path).name} to {ORIGINALS_DIR}/: {e}"
        ) from e
    return new_files


def offer_split(proc, folder_path: str, only: Optional[str] = None) -> List[str]:
    """Offer to split the folder's cue images; return the new track files, if any."""
    if proc.args.rename_only or proc.args.edit_only or not Path(folder_path).is_dir():
        return []

    folders = [folder_path]
    if only is None:
        folders += [
            disc.folder_path
            for disc in proc.folder_manager.detect_multi_disc_structure(folder_path)
            if disc.folder_path != folder_path
        ]
    images = [image for folder in folders for image in find_images(folder)]
    if only is not None:
        images = [(s, flac) for s, flac in images if Path(flac) == Path(only)]
    if not images:
        return []

    if proc.args.dry_run:
        for sheet, flac_path in images:
            proc.prompts.print(
                f"  [DRY RUN] Cue image found: {Path(flac_path).name} "
                f"({len(sheet.tracks)} tracks); you would be offered a split"
            )
        return []

    if not proc.prompts.confirm_cue_split(
        Path(folder_path).name,
        [(Path(flac).name, len(sheet.tracks)) for sheet, flac in images],
    ):
        return []

    new_files: List[str] = []
    for sheet, flac_path in images:
        try:
            tracks = _split_and_stash(sheet, flac_path)
        except RuntimeError as e:
            logger.error(str(e))
            proc.stats.errors.append(str(e))
            continue
        proc.prompts.print(
            f"  Split: {Path(flac_path).name} -> {len(tracks)} tracks "
            f"(original in {ORIGINALS_DIR}/)"
        )
        proc.folder_manager.queue_sync(Path(flac_path).parent)
        new_files += tracks
    return new_files
