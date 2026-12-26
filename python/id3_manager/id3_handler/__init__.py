"""ID3 tag handler using mutagen for cross-format support."""

import logging
from pathlib import Path
from typing import Mapping, Optional

from models import AudioFormat, TrackMetadata
from id3_handler.tag_handlers import TagHandler, default_tag_handlers
from id3_handler.tag_handlers.mp3 import ID3_ENCODING_UTF8  # noqa: F401 (re-exported)
from id3_handler.backup import SafeWriter

logger = logging.getLogger(__name__)


class ID3Handler:
    """Handles reading and writing ID3 tags using mutagen."""

    SUPPORTED_EXTENSIONS = {
        fmt.extension for fmt in AudioFormat if fmt is not AudioFormat.UNKNOWN
    }

    def __init__(
        self,
        writer=None,
        tag_handlers: Optional[Mapping[AudioFormat, TagHandler]] = None,
    ):
        """tag_handlers replaces the whole default map; a format it lacks is unsupported."""
        self._writer = writer or SafeWriter()
        self._tag_handlers = (
            tag_handlers if tag_handlers is not None else default_tag_handlers()
        )

    @classmethod
    def is_supported(cls, file_path: str) -> bool:
        return Path(file_path).suffix.lower() in cls.SUPPORTED_EXTENSIONS

    @classmethod
    def get_format(cls, file_path: str) -> Optional[AudioFormat]:
        ext = Path(file_path).suffix.lower()
        if ext in cls.SUPPORTED_EXTENSIONS:
            return AudioFormat(ext[1:])
        return None

    def tag_handler_for(self, file_path: str) -> Optional[TagHandler]:
        """The handler for the file's format, or None if there is none."""
        return self._tag_handlers.get(self.get_format(file_path))

    def read_tags(self, file_path: str) -> TrackMetadata:
        tag_handler = self.tag_handler_for(file_path)
        if tag_handler is None:
            logger.warning(f"Unsupported format: {Path(file_path).suffix.lower()}")
            return TrackMetadata()
        return tag_handler.read_tags(file_path)

    def write_tags(
        self, file_path: str, metadata: TrackMetadata, preserve_existing: bool = True
    ) -> bool:
        return self._writer.write(self, file_path, metadata, preserve_existing)
