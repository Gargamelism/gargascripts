"""Naming helpers and rename operations for FolderManager."""

import re
import unicodedata
from pathlib import Path
from typing import List, Optional, Tuple

from models import AudioFile
from sync_results import CommitResult
from folder_manager.protocols import RenameCoordinator
from utils import UNICODE_FORM


def sanitize_name(name: str) -> str:
    invalid_chars = '<>:"/\\|?*'
    for char in invalid_chars:
        name = name.replace(char, "_")
    name = re.sub(r"[_\s]+", " ", name)
    name = name.strip(". ")
    return unicodedata.normalize(UNICODE_FORM, name)


def generate_folder_name(year: int, album_name: str) -> str:
    return f"{year} - {sanitize_name(album_name)}"


def generate_disc_folder_name(disc_number: int) -> str:
    return f"CD{disc_number}"


def album_prefix(metadata) -> Optional[str]:
    """'Artist - Album', plus ' CD<n>' for multi-disc albums; None if either is missing."""
    artist = metadata.album_artist or metadata.artist
    if not artist or not metadata.album:
        return None
    prefix = f"{sanitize_name(artist)} - {sanitize_name(metadata.album)}"
    if metadata.disc_number and metadata.total_discs and metadata.total_discs > 1:
        prefix += f" CD{metadata.disc_number}"
    return prefix


def generate_filename(metadata, extension: str) -> Optional[str]:
    prefix = album_prefix(metadata)
    if not prefix or not metadata.track_number or not metadata.title:
        return None
    title = sanitize_name(metadata.title)
    return f"{prefix} - {metadata.track_number:02d} - {title}{extension}"


def parse_folder_name(
    folder_path: str, pattern: str
) -> Tuple[Optional[int], Optional[str]]:
    folder_name = Path(folder_path).name
    match = re.match(pattern, folder_name)
    if match:
        return int(match.group(1)), match.group(2).strip()
    return None, None


def is_folder_properly_named(folder_path: str, pattern: str) -> bool:
    return bool(re.match(pattern, Path(folder_path).name))


def get_album_info_from_files(
    audio_files: List[AudioFile],
) -> Tuple[Optional[int], Optional[str]]:
    year = None
    album = None
    for af in audio_files:
        tags = af.proposed_tags or af.current_tags
        if tags.year and not year:
            year = tags.year
        if tags.album and not album:
            album = tags.album
        if year and album:
            break
    return year, album


def should_rename_file(current_path: str, metadata) -> bool:
    extension = Path(current_path).suffix.lower()
    expected_filename = generate_filename(metadata, extension)
    if expected_filename is None:
        return False
    return Path(current_path).name != expected_filename


def rename_folder(
    renamer: RenameCoordinator, current_path: str, new_name: str, dry_run: bool = False
) -> CommitResult:
    current = Path(current_path)
    new_path = current.parent / new_name

    if new_path.exists():
        return CommitResult(
            success=False, message=f"Target folder already exists: {new_path}"
        )

    if current.name == new_name:
        return CommitResult(
            success=True, message="Folder already has correct name", unchanged=True
        )

    if dry_run:
        return CommitResult(success=True, message=f"Would rename to: {new_path}")

    return renamer.commit_and_queue(
        new_path, lambda: current.rename(new_path), current.parent
    )


def rename_audio_file(
    renamer: RenameCoordinator, file_path: str, new_name: str, dry_run: bool = False
) -> CommitResult:
    current = Path(file_path)
    new_path = current.parent / new_name

    if new_path.exists() and new_path != current:
        return CommitResult(
            success=False, message=f"Target file already exists: {new_path}"
        )

    if current.name == new_name:
        return CommitResult(
            success=True, message="File already has correct name", unchanged=True
        )

    if dry_run:
        return CommitResult(success=True, message=f"Would rename to: {new_name}")

    return renamer.commit_and_queue(
        new_path, lambda: current.rename(new_path), current.parent
    )
