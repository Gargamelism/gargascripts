"""Tests for acrcloud_client.py response parsing."""

import sys
from pathlib import Path

import pytest
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).parent.parent))

from acrcloud_client import GENERAL_ERROR_CODE, ACRCloudClient


@pytest.fixture
def client():
    """Create an ACRCloudClient instance (credentials not needed for parsing tests)."""
    return ACRCloudClient("fake.host.com", "fake_key", "fake_secret", MagicMock())


class TestParseResponse:
    """Tests for _parse_response method."""

    def test_parses_successful_response(self, client):
        """Should parse a successful ACRCloud response."""
        response = {
            "status": {"code": 0, "msg": "Success"},
            "metadata": {
                "music": [
                    {
                        "title": "Test Song",
                        "artists": [{"name": "Test Artist"}],
                        "album": {"name": "Test Album"},
                        "release_date": "2020-01-15",
                        "label": "Test Label",
                        "score": 95,
                    }
                ]
            },
        }
        result = client._parse_response(response)
        assert result is not None
        assert result.title == "Test Song"
        assert result.artists == ["Test Artist"]
        assert result.album == "Test Album"
        assert result.release_date == "2020-01-15"
        assert result.label == "Test Label"
        assert result.confidence == 0.95

    def test_parses_multiple_artists(self, client):
        """Should parse response with multiple artists."""
        response = {
            "status": {"code": 0, "msg": "Success"},
            "metadata": {
                "music": [
                    {
                        "title": "Collaboration Song",
                        "artists": [
                            {"name": "Artist One"},
                            {"name": "Artist Two"},
                            {"name": "Artist Three"},
                        ],
                        "album": {"name": "Collab Album"},
                        "score": 80,
                    }
                ]
            },
        }
        result = client._parse_response(response)
        assert result is not None
        assert result.artists == ["Artist One", "Artist Two", "Artist Three"]

    def test_returns_status_code_for_no_match(self, client):
        """Should return the status code when it indicates no match."""
        response = {"status": {"code": 1001, "msg": "No result"}, "metadata": {}}
        result = client._parse_response(response)
        assert result == 1001

    def test_returns_general_error_for_empty_music_list(self, client):
        """Should return GENERAL_ERROR_CODE when music list is empty."""
        response = {"status": {"code": 0, "msg": "Success"}, "metadata": {"music": []}}
        result = client._parse_response(response)
        assert result == GENERAL_ERROR_CODE

    def test_returns_general_error_for_missing_metadata(self, client):
        """Should return GENERAL_ERROR_CODE when metadata is missing."""
        response = {"status": {"code": 0, "msg": "Success"}}
        result = client._parse_response(response)
        assert result == GENERAL_ERROR_CODE

    def test_handles_missing_optional_fields(self, client):
        """Should handle missing optional fields gracefully."""
        response = {
            "status": {"code": 0, "msg": "Success"},
            "metadata": {
                "music": [{"title": "Simple Song", "artists": [], "score": 70}]
            },
        }
        result = client._parse_response(response)
        assert result is not None
        assert result.title == "Simple Song"
        assert result.artists == []
        assert result.album is None
        assert result.release_date is None
        assert result.label is None
        assert result.confidence == 0.70

    def test_uses_first_match_only(self, client):
        """Should use only the first match from multiple results."""
        response = {
            "status": {"code": 0, "msg": "Success"},
            "metadata": {
                "music": [
                    {
                        "title": "First Match",
                        "artists": [{"name": "First Artist"}],
                        "score": 90,
                    },
                    {
                        "title": "Second Match",
                        "artists": [{"name": "Second Artist"}],
                        "score": 85,
                    },
                ]
            },
        }
        result = client._parse_response(response)
        assert result is not None
        assert result.title == "First Match"
        assert result.artists == ["First Artist"]

    def test_handles_zero_score(self, client):
        """Should handle zero score correctly."""
        response = {
            "status": {"code": 0, "msg": "Success"},
            "metadata": {
                "music": [
                    {
                        "title": "Low Confidence Match",
                        "artists": [{"name": "Unknown"}],
                        "score": 0,
                    }
                ]
            },
        }
        result = client._parse_response(response)
        assert result is not None
        assert result.confidence == 0.0

    def test_handles_missing_score(self, client):
        """Should default to 0 confidence when score is missing."""
        response = {
            "status": {"code": 0, "msg": "Success"},
            "metadata": {
                "music": [{"title": "No Score Song", "artists": [{"name": "Artist"}]}]
            },
        }
        result = client._parse_response(response)
        assert result is not None
        assert result.confidence == 0.0

    def test_handles_error_status(self, client):
        """Should return the status code for error status codes."""
        error_codes = [2000, 2001, 3000, 3001, 3003, 3014, 3015]
        for code in error_codes:
            response = {"status": {"code": code, "msg": "Error"}, "metadata": {}}
            result = client._parse_response(response)
            assert result == code, f"Expected {code} for error code {code}"


class TestClientInitialization:
    """Tests for ACRCloudClient initialization."""

    def test_stores_credentials(self):
        """Should store provided credentials."""
        client = ACRCloudClient("test.host", "test_key", "test_secret", MagicMock())
        assert client._host == "test.host"
        assert client._access_key == "test_key"
        assert client._access_secret == "test_secret"

    def test_default_timeout(self):
        """Should have default timeout of 15 seconds."""
        client = ACRCloudClient("test.host", "test_key", "test_secret", MagicMock())
        assert client._timeout == 15
