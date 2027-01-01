"""Split a single-FLAC + CUE image into per-track FLACs."""

import shutil
import tempfile
from dataclasses import replace
from pathlib import Path
from typing import List

import soundfile
from mutagen.flac import FLAC

from cue_sheet import FRAMES_PER_SECOND, CueSheet, CueTrack, track_metadata
from folder_manager.naming import generate_filename, sanitize_name
from id3_handler.tag_handlers.flac import FlacTagHandler
from models import AudioFormat, TrackMetadata

ORIGINALS_DIR = ".cue_image"
# Not copied to the split tracks: they describe the image or a single recording
_PER_IMAGE_TAGS = {
    "CUESHEET",
    "TITLE",
    "ARTIST",
    "TRACKNUMBER",
    "TOTALTRACKS",
    "TRACKTOTAL",
    "ISRC",
    "MUSICBRAINZ_TRACKID",
    "REPLAYGAIN_TRACK_GAIN",
    "REPLAYGAIN_TRACK_PEAK",
}
_ALBUM_FIELDS = ("album", "album_artist", "disc_number", "total_discs", "year", "genre")


def _output_name(track: CueTrack, metadata: TrackMetadata) -> str:
    extension = AudioFormat.FLAC.extension
    return (
        generate_filename(metadata, extension)
        or f"{track.number:02d} - {sanitize_name(track.title or 'Track')}{extension}"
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


def _copy_all(sources: List[Path], out_dir: str) -> List[str]:
    """Copy the files into out_dir; if interrupted, remove the copies made so far."""
    copied: List[Path] = []
    try:
        for source in sources:
            target = Path(out_dir) / source.name
            copied.append(target)
            shutil.copyfile(source, target)
    except BaseException:  # Ctrl-C included
        for path in copied:
            path.unlink(missing_ok=True)
        raise
    return [str(path) for path in copied]


def split_image(sheet: CueSheet, flac_path: str, out_dir: str) -> List[str]:
    """Write one FLAC per cue track; on failure leave out_dir as it was and raise RuntimeError.

    Tracks are built in the system temp folder, so an interrupted split leaves nothing in out_dir."""
    try:
        handler = FlacTagHandler()
        image_tags = handler.read_tags(flac_path)
        source = FLAC(flac_path)

        jobs = []
        for track in sheet.tracks:
            metadata = track_metadata(sheet, track, image_tags)
            name = _output_name(track, metadata)
            if (Path(out_dir) / name).exists():
                raise FileExistsError(f"target already exists: {name}")
            # Album tags the image has are copied verbatim; fill only the missing ones
            present = {f: None for f in _ALBUM_FIELDS if getattr(image_tags, f)}
            jobs.append((track, name, replace(metadata, **present)))

        with (
            tempfile.TemporaryDirectory(prefix="cue_split_") as temp_dir,
            soundfile.SoundFile(flac_path) as src,
        ):
            sample_rate = src.samplerate
            if sheet.tracks[-1].start_frames * sample_rate // FRAMES_PER_SECOND >= src.frames:
                raise ValueError("cue runs past the end of the audio")
            built: List[Path] = []
            for i, (track, name, metadata) in enumerate(jobs):
                # Audio before the first INDEX 01 stays with track 1, so nothing is lost
                start = track.start_frames * sample_rate // FRAMES_PER_SECOND if i else 0
                end = (
                    src.frames
                    if track.end_frames is None
                    else track.end_frames * sample_rate // FRAMES_PER_SECOND
                )
                src.seek(start)
                data = src.read(end - start, dtype="int32", always_2d=True)
                if len(data) != end - start:
                    raise ValueError(f"short read on track {track.number}")
                out = Path(temp_dir) / name
                soundfile.write(out, data, sample_rate, format="FLAC", subtype=src.subtype)
                _write_tags(source, out, metadata)
                built.append(out)
            return _copy_all(built, out_dir)
    except Exception as e:
        raise RuntimeError(f"Failed to split {Path(flac_path).name}: {e}") from e


def split_and_stash(sheet: CueSheet, flac_path: str) -> List[str]:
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
        try:
            for original in moved:
                (stash / original.name).rename(original)
        except OSError as restore_error:
            # The original is stuck in the stash, so keep the split tracks
            raise RuntimeError(
                f"Could not move {original.name} back from {stash}: {restore_error}"
            ) from e
        for path in new_files:
            Path(path).unlink(missing_ok=True)
        raise RuntimeError(
            f"Could not move {Path(flac_path).name} to {ORIGINALS_DIR}/: {e}"
        ) from e
    return new_files
