"""Offer to split cue images into per-track FLACs before a folder is processed."""

import logging
from pathlib import Path
from typing import List, Optional

from cue_sheet import find_images
from cue_splitter import ORIGINALS_DIR, split_and_stash

logger = logging.getLogger(__name__)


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
            tracks = split_and_stash(sheet, flac_path)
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
