"""Data models for ID3 Manager."""

import dataclasses
from dataclasses import dataclass, field
from enum import Enum, StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Dict, List, NamedTuple, Optional

from utils import SECONDS_PER_MINUTE, file_needs_rename

if TYPE_CHECKING:
    from cue_sheet import CueSheet, CueTrack


class AudioFormat(str, Enum):
    """Supported audio file formats."""

    MP3 = "mp3"
    FLAC = "flac"
    M4A = "m4a"
    WMA = "wma"
    OGG = "ogg"
    UNKNOWN = "unknown"

    def __str__(self) -> str:
        return self.value

    @property
    def extension(self) -> str:
        """File extension including the dot."""
        return f".{self.value}"


class TagStatus(Enum):
    """Status of ID3 tags for an audio file."""

    COMPLETE = "complete"
    PARTIAL = "partial"
    MISSING = "missing"


class ConfirmAction(Enum):
    """User's response at the confirm-tag-changes prompt."""

    APPLY = "apply"
    SKIP = "skip"
    QUIT = "quit"
    REVIEW = "review"
    EDIT = "edit"
    ALBUM_EDIT = "album_edit"


class CollisionResolutionAction(Enum):
    SKIP = "skip"
    EDIT = "edit"
    APPLY = "apply"
    QUIT = "quit"


class NoACRMatchAction(Enum):
    MANUAL = "manual"
    EXISTING = "existing"
    SKIP = "skip"
    QUIT = "quit"


class NoDiscogsMatchAction(Enum):
    ACR_ONLY = "acr_only"
    RETRY = "retry"
    MANUAL_URL = "manual_url"
    MANUAL = "manual"
    SKIP = "skip"
    QUIT = "quit"


class TrackNotInReleaseAction(Enum):
    SEARCH = "search"
    MANUAL = "manual"
    SKIP = "skip"
    QUIT = "quit"


class DiscogsCandidateAction(Enum):
    MANUAL_URL = "manual_url"
    MANUAL = "manual"
    SKIP = "skip"


class ForceOverrideAction(StrEnum):
    ACCEPT = "accept"
    EDIT = "edit"
    DECLINE = "decline"


class EditBase(StrEnum):
    """Which tags the track editor starts from when they conflict."""

    IDENTIFICATION = "identification"
    EXISTING = "existing"


class MissingFieldsAction(StrEnum):
    EDIT = "edit"
    SKIP = "skip"


class DiscTrack(NamedTuple):
    """A (disc, track) position; the key used to detect rename collisions."""

    disc: int
    track: int


@dataclass
class TrackMetadata:
    """Represents metadata for a single track."""

    title: Optional[str] = None
    artist: Optional[str] = None
    album: Optional[str] = None
    album_artist: Optional[str] = None
    track_number: Optional[int] = None
    total_tracks: Optional[int] = None
    disc_number: Optional[int] = None
    total_discs: Optional[int] = None
    year: Optional[int] = None
    genre: Optional[str] = None

    def is_complete(self, is_multi_disc: bool = False) -> bool:
        """Check if required tags are present."""
        required = [self.title, self.artist, self.track_number]
        if is_multi_disc:
            required.append(self.disc_number)
        return all(r is not None for r in required)

    def get_status(self, is_multi_disc: bool = False) -> TagStatus:
        """Get the overall tag status."""
        if self.is_complete(is_multi_disc):
            return TagStatus.COMPLETE
        if any([self.title, self.artist, self.album]):
            return TagStatus.PARTIAL
        return TagStatus.MISSING

    def get_missing_required_fields(self) -> List[str]:
        """Return list of missing required field names."""
        missing = []
        if not self.title:
            missing.append("title")
        if not self.artist:
            missing.append("artist")
        if not self.track_number:
            missing.append("track_number")
        if not self.album:
            missing.append("album")
        return missing

    def conflicts_with(self, other: "TrackMetadata") -> List[str]:
        """Field names where both self and other are set but differ."""
        return [
            f.name
            for f in dataclasses.fields(self)
            if getattr(self, f.name) is not None
            and getattr(other, f.name) is not None
            and getattr(self, f.name) != getattr(other, f.name)
        ]

    def merge_with(self, other: "TrackMetadata") -> "TrackMetadata":
        """Create new metadata by filling missing fields from other."""
        return TrackMetadata(
            title=self.title or other.title,
            artist=self.artist or other.artist,
            album=self.album or other.album,
            album_artist=self.album_artist or other.album_artist,
            track_number=self.track_number or other.track_number,
            total_tracks=self.total_tracks or other.total_tracks,
            disc_number=self.disc_number or other.disc_number,
            total_discs=self.total_discs or other.total_discs,
            year=self.year or other.year,
            genre=self.genre or other.genre,
        )


@dataclass
class ACRCloudResult:
    """Result from ACRCloud fingerprint recognition."""

    title: str
    artists: List[str]
    album: Optional[str] = None
    release_date: Optional[str] = None
    label: Optional[str] = None
    confidence: float = 0.0


@dataclass
class DiscogsTrack:
    """A single track from a Discogs release."""

    position: str
    title: str
    duration: Optional[str] = None
    track_number: Optional[int] = None
    disc_number: Optional[int] = None
    heading: Optional[str] = None
    artist: Optional[str] = None
    sequential_number: Optional[int] = None


@dataclass
class DiscogsRelease:
    """Discogs release information."""

    release_id: int
    title: str
    artists: List[str]
    year: int
    tracklist: List[DiscogsTrack] = field(default_factory=list)
    total_discs: int = 1
    genres: List[str] = field(default_factory=list)
    label: Optional[str] = None
    is_master: bool = False
    has_vinyl_discs: bool = False
    unparsed_positions: List[str] = field(default_factory=list)

    @property
    def discogs_url(self) -> str:
        """Public Discogs URL for this entity (master or specific release)."""
        kind = "master" if self.is_master else "release"
        return f"https://www.discogs.com/{kind}/{self.release_id}"

    def find_track(self, title: str, artist: str = None) -> Optional[DiscogsTrack]:
        """Find a track in the tracklist by title (fuzzy match)."""
        title_lower = title.lower()
        for track in self.tracklist:
            if title_lower in track.title.lower() or track.title.lower() in title_lower:
                return track
        return None


@dataclass
class AudioFile:
    """Represents an audio file with its current and proposed metadata."""

    file_path: str
    format: AudioFormat
    current_tags: TrackMetadata = field(default_factory=TrackMetadata)
    proposed_tags: Optional[TrackMetadata] = None
    acr_result: Optional[ACRCloudResult] = None
    discogs_release: Optional[DiscogsRelease] = None
    discogs_track: Optional[DiscogsTrack] = None
    # Set on virtual tracks: one AudioFile per cue track, all sharing one FLAC image.
    cue_track: Optional["CueTrack"] = None
    cue_image: Optional["CueImage"] = None

    @property
    def _identity(self) -> tuple:
        return self.file_path, self.cue_track.number if self.cue_track else None

    def __hash__(self):
        return hash(self._identity)

    def __eq__(self, other):
        if not isinstance(other, AudioFile):
            return False
        return self._identity == other._identity

    @property
    def display_name(self) -> str:
        name = Path(self.file_path).name
        if not self.cue_track:
            return name
        minutes, seconds = divmod(int(self.cue_track.start_sec), SECONDS_PER_MINUTE)
        return f"{name} [{self.cue_track.number:02d} @ {minutes:02d}:{seconds:02d}]"

    @property
    def tag_status(self) -> TagStatus:
        """Get current tag status."""
        return self.current_tags.get_status()

    @property
    def needs_processing(self) -> bool:
        """Check if file needs tag processing."""
        return self.tag_status != TagStatus.COMPLETE

    @property
    def needs_rename(self) -> bool:
        """Check if file needs renaming based on current tags."""
        if self.cue_track:
            return False  # the image is renamed together with its cue
        return file_needs_rename(self.file_path, self.current_tags)

    @property
    def has_actual_changes(self) -> bool:
        """Check if proposed tags actually differ from current tags."""
        return (
            self.proposed_tags is not None and self.proposed_tags != self.current_tags
        )

    @property
    def inferred_disc_number(self) -> Optional[int]:
        """Return disc_number already set in proposed_tags (e.g. from folder structure), if any."""
        return self.proposed_tags.disc_number if self.proposed_tags else None


@dataclass
class CueImage:
    """A FLAC image with a cue, and the virtual tracks made from it."""

    sheet: "CueSheet"
    tracks: List[AudioFile] = field(default_factory=list, repr=False)


CollisionMap = Dict[DiscTrack, List[AudioFile]]


@dataclass
class AlbumFolder:
    """Represents a folder containing audio files (potentially one disc of an album)."""

    folder_path: str
    audio_files: List[AudioFile] = field(default_factory=list)
    detected_disc_number: Optional[int] = None
    parent_folder: Optional[str] = None
    proposed_name: Optional[str] = None
    album_info: Optional[TrackMetadata] = None

    @property
    def is_multi_disc_part(self) -> bool:
        """Check if this folder is part of a multi-disc album."""
        return self.parent_folder is not None or self.detected_disc_number is not None


@dataclass
class ProcessingStats:
    """Statistics for a processing run."""

    total_files: int = 0
    acr_lookups: int = 0
    discogs_lookups: int = 0
    tags_updated: int = 0
    errors: List[str] = field(default_factory=list)
    malformed_files: List[str] = field(default_factory=list)
    skipped_files: List["AudioFile"] = field(default_factory=list)
    renamed_folders: List[str] = field(default_factory=list)

    @property
    def files_skipped(self) -> int:
        return len(self.skipped_files)

    @property
    def folders_renamed(self) -> int:
        return len(self.renamed_folders)
