"""Shared helpers for id3_manager tests."""

from folder_manager import FolderManager
from id3_handler import ID3Handler
from processor import ID3Processor


def make_processor(args, prompts, **overrides) -> ID3Processor:
    """An ID3Processor with real local collaborators and lookups off."""
    collaborators = {
        "id3_handler": ID3Handler(),
        "folder_manager": FolderManager(),
        "acr_client": None,
        "discogs_client": None,
        **overrides,
    }
    return ID3Processor(args, prompts, **collaborators)
