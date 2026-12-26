"""Discogs API client for fetching album metadata."""

import logging
import re
import time
from http import HTTPStatus
from typing import List, Optional

import requests
from rapidfuzz import fuzz

from models import DiscogsRelease, DiscogsTrack
from . import parsing as _parsing

logger = logging.getLogger(__name__)

REQUEST_TIMEOUT_SECONDS = 15
RATE_LIMIT_PER_MINUTE = 60
RATE_LIMIT_WAIT_SECONDS = 60
LOW_QUOTA = 5
MIN_REQUEST_INTERVAL_SECONDS = 1.0
MAX_CANDIDATES = 5
MIN_MATCH_SCORE = 0.7
MAX_FUZZ_SCORE = 100

# Title normalization patterns for track matching
_RE_LEADING_TRACKNUM = re.compile(r"^\d+[\.\-\s]+")
_RE_TRAILING_PAREN = re.compile(r"\s*\([^)]*\)\s*$")


class DiscogsClient:
    """Client for Discogs API."""

    BASE_URL = "https://api.discogs.com"
    USER_AGENT = "ID3Manager/1.0 +https://github.com/gargascripts"

    def __init__(self, user_token: str, session: Optional[requests.Session] = None):
        self.user_token = user_token
        self.session = session if session is not None else requests.Session()
        self.session.headers.update(
            {
                "Authorization": f"Discogs token={user_token}",
                "User-Agent": self.USER_AGENT,
            }
        )
        self.rate_limit_remaining = RATE_LIMIT_PER_MINUTE
        self._last_request_time = 0

    def _respect_rate_limit(self):
        elapsed = time.time() - self._last_request_time
        if elapsed < MIN_REQUEST_INTERVAL_SECONDS:
            time.sleep(MIN_REQUEST_INTERVAL_SECONDS - elapsed)

        if self.rate_limit_remaining <= LOW_QUOTA:
            logger.warning(
                f"Approaching rate limit, waiting {RATE_LIMIT_WAIT_SECONDS} seconds..."
            )
            time.sleep(RATE_LIMIT_WAIT_SECONDS)
            self.rate_limit_remaining = RATE_LIMIT_PER_MINUTE

    def _update_rate_limit(self, response: requests.Response):
        remaining = response.headers.get("X-Discogs-Ratelimit-Remaining")
        if remaining:
            self.rate_limit_remaining = int(remaining)
        self._last_request_time = time.time()

    def search(
        self, artist: str, album: Optional[str] = None, track: Optional[str] = None
    ) -> List[dict]:
        self._respect_rate_limit()

        params = {
            "type": "release",
            "artist": artist,
        }
        if album:
            params["release_title"] = album
        if track:
            params["track"] = track

        try:
            resp = self.session.get(
                f"{self.BASE_URL}/database/search",
                params=params,
                timeout=REQUEST_TIMEOUT_SECONDS,
            )
            resp.raise_for_status()
            self._update_rate_limit(resp)
            return resp.json().get("results", [])
        except requests.exceptions.RequestException as e:
            logger.error(f"Discogs search error: {e}")
            return []

    def get_release(self, release_id: int) -> Optional[DiscogsRelease]:
        return self._fetch(release_id, is_master=False)

    def get_master(self, master_id: int) -> Optional[DiscogsRelease]:
        return self._fetch(master_id, is_master=True)

    def _fetch(self, entity_id: int, is_master: bool) -> Optional[DiscogsRelease]:
        kind = "master" if is_master else "release"
        self._respect_rate_limit()

        try:
            resp = self.session.get(
                f"{self.BASE_URL}/{kind}s/{entity_id}", timeout=REQUEST_TIMEOUT_SECONDS
            )
            resp.raise_for_status()
            self._update_rate_limit(resp)
            return _parsing.parse_release(resp.json(), is_master=is_master)
        except requests.exceptions.RequestException as e:
            if (
                e.response is not None
                and e.response.status_code == HTTPStatus.NOT_FOUND
            ):
                logger.warning(
                    f"Discogs {kind} {entity_id} not fetchable (404) — likely "
                    f"deleted/withdrawn, private, or still in moderation. Skipping."
                )
            else:
                logger.error(f"Discogs {kind} fetch error: {e}")
            return None

    def get_entity(self, entity_id: int, is_master: bool) -> Optional[DiscogsRelease]:
        """Fetch a Discogs master or specific release by id."""
        if is_master:
            return self.get_master(entity_id)
        return self.get_release(entity_id)

    def find_best_release(
        self,
        artist: str,
        album: Optional[str] = None,
        track: Optional[str] = None,
        max_results: int = MAX_CANDIDATES,
    ) -> List[DiscogsRelease]:
        results = []
        if album:
            results = self.search(artist, album=album)

        if not results and track:
            results = self.search(artist, track=track)

        if not results:
            results = self.search(artist)

        if not results:
            return []

        candidates = []
        seen = set()
        for result in results[:max_results]:
            master_id = result.get("master_id")
            entity = None
            if master_id:
                master = self.get_master(master_id)
                # Use the master only if it actually contains the track (or there's
                # no track to check) — bonus tracks live only on the specific release.
                if master and (not track or self.match_track_to_release(master, track)):
                    entity = master
            if entity is None:
                entity = self.get_release(result["id"])

            if entity and entity.tracklist:
                key = (entity.is_master, entity.release_id)
                if key not in seen:
                    seen.add(key)
                    candidates.append(entity)

        candidates.sort(key=lambda r: len(r.tracklist), reverse=True)
        return candidates

    def match_track_to_release(
        self, release: DiscogsRelease, track_title: str
    ) -> Optional[DiscogsTrack]:
        title_lower = track_title.lower().strip()
        clean_title = _RE_LEADING_TRACKNUM.sub("", title_lower)
        clean_title = _RE_TRAILING_PAREN.sub("", clean_title)

        best_match = None
        best_score = 0

        for track in release.tracklist:
            track_lower = track.title.lower().strip()
            clean_track = _RE_TRAILING_PAREN.sub("", track_lower)

            if clean_title == clean_track:
                return track

            score = fuzz.token_sort_ratio(clean_title, clean_track) / MAX_FUZZ_SCORE
            if score > best_score:
                best_score = score
                best_match = track

        if best_score > MIN_MATCH_SCORE:
            return best_match

        return None
