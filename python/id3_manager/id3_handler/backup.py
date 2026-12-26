"""Backup-aware tag writer for ID3Handler."""

import logging
from pathlib import Path

logger = logging.getLogger(__name__)


class SafeWriter:
    """Writes tags with in-memory backup and restore on failure."""

    def write(
        self, handler, file_path: str, metadata, preserve_existing: bool = True
    ) -> bool:
        path = Path(file_path)

        try:
            handler.read_tags(file_path)
        except Exception as e:
            logger.warning(f"Skipping unreadable file (won't write): {path.name} - {e}")
            return False

        try:
            original_bytes = path.read_bytes()
        except OSError as e:
            logger.warning(f"Cannot read file for backup: {path.name} - {e}")
            return False

        try:
            if preserve_existing:
                existing = handler.read_tags(file_path)
                metadata = existing.merge_with(metadata)

            tag_handler = handler.tag_handler_for(file_path)
            if tag_handler is None:
                return False
            ok = tag_handler.write_tags(file_path, metadata)

            if not ok:
                try:
                    path.write_bytes(original_bytes)
                except (OSError, IOError) as restore_err:
                    raise RuntimeError(
                        f"Write failed for {path.name} and restore also failed: {restore_err}"
                    )
                return False

            try:
                handler.read_tags(file_path)
            except Exception as e:
                try:
                    path.write_bytes(original_bytes)
                except (OSError, IOError) as restore_err:
                    raise RuntimeError(
                        f"Write corrupted {path.name} and restore also failed: {restore_err}"
                    ) from e
                raise RuntimeError(
                    f"Write corrupted {path.name} — original restored"
                ) from e

            return True

        except RuntimeError:
            raise
        except Exception as e:
            try:
                path.write_bytes(original_bytes)
            except (OSError, IOError) as restore_err:
                raise RuntimeError(
                    f"Failed to write tags to {path.name} and restore also failed: {restore_err}"
                ) from e
            raise RuntimeError(
                f"Failed to write tags to {path.name} — original restored"
            ) from e
