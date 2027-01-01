#!/usr/bin/env python3
"""
ID3 Manager - Audio tag management with ACRCloud and Discogs integration.

Usage:
    python main.py /path/to/album [options]
"""

import argparse
import logging
import os
import sys
from pathlib import Path
from typing import Optional

from acrcloud_client import ACRCloudClient
from audio_handler import LibrosaHandler
from config import (
    AppArgs,
    AppConfig,
    load_config,
    validate_config,
    get_discogs_token_instructions,
    get_acrcloud_instructions,
)
from discogs_client import DiscogsClient
from folder_manager import FolderManager
from id3_handler import ID3Handler
from interactive import InteractivePrompts
from interactive.line_input import enable_line_editing
from onedrive_sync import DEFAULT_RCLONE_PATH, DEFAULT_REMOTE, OneDriveSync
from processor import ID3Processor

logger = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    """Build argument parser."""
    parser = argparse.ArgumentParser(
        description="ID3 tag manager: identify songs via ACRCloud, "
        "fetch metadata from Discogs, and organize album folders.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Process a single album folder
  python main.py /path/to/album

  # Process with auto-confirmation
  python main.py /path/to/album --yes

  # Dry run to preview changes
  python main.py /path/to/album --dry-run

  # Process recursively
  python main.py /path/to/music --recursive

  # Skip folder renaming
  python main.py /path/to/album --no-rename

  # Only rename files based on existing ID3 tags (no lookups)
  python main.py /path/to/album --rename-only
""",
    )

    # Required arguments
    parser.add_argument("path", help="Path to audio file or folder to process")

    # Processing options
    parser.add_argument(
        "--recursive",
        "-r",
        action="store_true",
        help="Recursively process all subfolders",
    )

    parser.add_argument(
        "--include-root",
        action="store_true",
        help="Include files in root folder when using --recursive (skipped by default)",
    )

    parser.add_argument(
        "--start-at",
        help="When using --recursive, start processing from this folder path (skips earlier folders)",
    )

    parser.add_argument(
        "--dry-run", action="store_true", help="Preview changes without applying them"
    )

    parser.add_argument(
        "--yes",
        "-y",
        action="store_true",
        help="Auto-confirm all changes (non-interactive)",
    )

    # Tag handling
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-process files even if they have complete tags",
    )

    parser.add_argument(
        "--skip-acr",
        action="store_true",
        help="Skip ACRCloud lookup (use existing tags for Discogs search)",
    )

    parser.add_argument(
        "--skip-discogs",
        action="store_true",
        help="Skip Discogs lookup (use ACRCloud results only)",
    )

    parser.add_argument(
        "--rename-only",
        action="store_true",
        help="Only rename files based on existing ID3 tags (skip all lookups)",
    )

    parser.add_argument(
        "--edit-only",
        action="store_true",
        help="Skip ACRCloud/Discogs lookups and open the manual editor for every "
        "file, even ones with complete tags (e.g. to fix a single field like year)",
    )

    # Folder handling
    parser.add_argument(
        "--no-rename", action="store_true", help="Skip folder renaming step"
    )

    parser.add_argument(
        "--no-file-rename", action="store_true", help="Skip file renaming step"
    )

    # OneDrive mirroring (keeps bisync in lockstep with local renames)
    parser.add_argument(
        "--mirror-onedrive",
        action="store_true",
        help="Mirror every local rename/move to OneDrive via rclone server-side "
        "moves, so rclone bisync sees matching names on both sides.",
    )

    parser.add_argument(
        "--onedrive-root",
        default=None,
        help="Local root of the OneDrive sync. Required when --mirror-onedrive "
        "is set. Renames outside this root are not mirrored.",
    )

    parser.add_argument(
        "--onedrive-remote",
        default=DEFAULT_REMOTE,
        help=f"rclone remote for OneDrive (default: {DEFAULT_REMOTE})",
    )

    parser.add_argument(
        "--rclone-path",
        default=None,
        help="Path to the rclone binary (default: auto-detect via PATH, "
        f"falling back to {DEFAULT_RCLONE_PATH})",
    )

    parser.add_argument(
        "--sync-only",
        action="store_true",
        help="Sync the given folder to OneDrive via rclone and exit — no "
        "tagging, renaming, or lookups. Requires --onedrive-root.",
    )

    # Configuration
    parser.add_argument(
        "--env-file", default=".env", help="Path to .env file (default: ./.env)"
    )

    parser.add_argument(
        "--no-color", action="store_true", help="Disable colored output"
    )

    # Verbosity
    parser.add_argument(
        "--quiet", "-q", action="store_true", help="Suppress non-essential output"
    )

    return parser


def build_acr_client(config: AppConfig, args: AppArgs) -> Optional[ACRCloudClient]:
    """Return the ACRCloud client, or None if the lookup is off or not configured."""
    if args.skip_acr or not config.get("acrcloud_host"):
        return None
    return ACRCloudClient(
        config["acrcloud_host"],
        config["acrcloud_access_key"],
        config["acrcloud_access_secret"],
        LibrosaHandler(),
    )


def build_discogs_client(config: AppConfig, args: AppArgs) -> Optional[DiscogsClient]:
    """Return the Discogs client, or None if the lookup is off or not configured."""
    if args.skip_discogs or not config.get("discogs_user_token"):
        return None
    return DiscogsClient(config["discogs_user_token"])


def main():
    """Main entry point."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = build_parser()
    args = parser.parse_args()

    if sys.stdin.isatty():
        enable_line_editing()

    # Validate path
    if not os.path.exists(args.path):
        parser.error(f"Path does not exist: {args.path}")

    # Validate --start-at usage
    if args.start_at:
        if not args.recursive:
            logger.warning("Warning: --start-at has no effect without --recursive")
        elif not os.path.exists(args.start_at):
            parser.error(f"Start folder does not exist: {args.start_at}")
        elif not os.path.isdir(args.start_at):
            parser.error(f"Start path is not a folder: {args.start_at}")

    if args.rename_only and args.edit_only:
        parser.error("--rename-only and --edit-only cannot be used together")

    # Validate --onedrive-root when mirroring/syncing is requested so
    # misconfiguration fails loudly instead of silently no-op'ing.
    if args.mirror_onedrive or args.sync_only:
        if not args.onedrive_root:
            parser.error(
                "--onedrive-root is required when --mirror-onedrive or "
                "--sync-only is set"
            )
        onedrive_root = Path(args.onedrive_root)
        if not onedrive_root.exists():
            parser.error(f"OneDrive root does not exist: {args.onedrive_root}")
        elif not onedrive_root.is_dir():
            parser.error(f"OneDrive root is not a directory: {args.onedrive_root}")

    if args.sync_only:
        onedrive_sync = OneDriveSync(
            local_root=Path(args.onedrive_root),
            remote=args.onedrive_remote,
            rclone_path=args.rclone_path,
        )
        result = onedrive_sync.sync_folder(Path(args.path), dry_run=args.dry_run)
        if result.success:
            print(result.message)
            sys.exit(0)
        else:
            logger.error(result.message)
            sys.exit(1)

    # --rename-only implies skipping all lookups
    if args.rename_only:
        args.skip_acr = True
        args.skip_discogs = True

    # --edit-only implies skipping all lookups too (manual edit instead)
    if args.edit_only:
        args.skip_acr = True
        args.skip_discogs = True

    # Load configuration
    config = load_config(args.env_file)
    missing = validate_config(config, args.skip_acr, args.skip_discogs)

    if missing:
        logger.error(f"\nMissing required credentials: {', '.join(missing)}")
        if "DISCOGS_USER_TOKEN" in missing:
            logger.error(get_discogs_token_instructions())
        if any("ACRCLOUD" in m for m in missing):
            logger.error(get_acrcloud_instructions())
        logger.error("Use --skip-acr or --skip-discogs to proceed without them.\n")
        sys.exit(1)

    # Initialize prompts
    prompts = InteractivePrompts(
        no_color=args.no_color, auto_yes=args.yes, quiet=args.quiet
    )

    # Run processor
    onedrive_sync = (
        OneDriveSync(
            local_root=Path(args.onedrive_root),
            remote=args.onedrive_remote,
            rclone_path=args.rclone_path,
        )
        if args.mirror_onedrive
        else None
    )
    processor = ID3Processor(
        args,
        prompts,
        id3_handler=ID3Handler(),
        folder_manager=FolderManager(onedrive_sync=onedrive_sync),
        acr_client=build_acr_client(config, args),
        discogs_client=build_discogs_client(config, args),
    )

    try:
        processor.process(args.path)
    except KeyboardInterrupt:
        print("\nInterrupted by user.")
        sys.exit(1)


if __name__ == "__main__":
    main()
