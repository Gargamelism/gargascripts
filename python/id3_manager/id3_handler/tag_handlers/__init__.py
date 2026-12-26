"""Per-format tag handlers implementing the TagHandler protocol."""

from models import AudioFormat
from id3_handler.tag_handlers.protocol import TagHandler
from id3_handler.tag_handlers.mp3 import Mp3TagHandler
from id3_handler.tag_handlers.flac import FlacTagHandler
from id3_handler.tag_handlers.m4a import M4aTagHandler
from id3_handler.tag_handlers.wma import WmaTagHandler
from id3_handler.tag_handlers.ogg import OggTagHandler

__all__ = [
    "TagHandler",
    "Mp3TagHandler",
    "FlacTagHandler",
    "M4aTagHandler",
    "WmaTagHandler",
    "OggTagHandler",
    "default_tag_handlers",
]


def default_tag_handlers() -> dict[AudioFormat, TagHandler]:
    """One handler per supported format."""
    return {
        AudioFormat.MP3: Mp3TagHandler(),
        AudioFormat.FLAC: FlacTagHandler(),
        AudioFormat.M4A: M4aTagHandler(),
        AudioFormat.WMA: WmaTagHandler(),
        AudioFormat.OGG: OggTagHandler(),
    }
