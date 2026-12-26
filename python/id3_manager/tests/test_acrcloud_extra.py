"""Additional coverage tests for acrcloud_client.py."""

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
import requests

sys.path.insert(0, str(Path(__file__).parent.parent))

from acrcloud_client import (
    GENERAL_ERROR_CODE,
    LIMIT_EXCEEDED_CODE,
    ACRCloudClient,
)
from models import ACRCloudResult


@pytest.fixture
def client():
    mock_handler = MagicMock()
    mock_handler.get_audio_duration.return_value = 120.0
    mock_handler.extract_audio_segment.return_value = (np.zeros((2, 1000)), 44100)
    return ACRCloudClient("fake.host.com", "fake_key", "fake_secret", mock_handler)


class TestRecognize:
    def test_returns_result_on_success(self, client, tmp_path):
        f = tmp_path / "song.mp3"
        f.touch()
        with patch.object(
            client,
            "_call_api",
            return_value={
                "status": {"code": 0},
                "metadata": {"music": [{"title": "T", "artists": [], "score": 80}]},
            },
        ):
            result = client.recognize(str(f))
        assert result is not None
        assert result.title == "T"

    def test_cleans_up_snippet_file(self, client, tmp_path):
        f = tmp_path / "song.mp3"
        f.touch()
        created_paths = []

        def fake_export(audio_data, sr, path):
            Path(path).touch()
            created_paths.append(Path(path))

        client._audio_handler.export_audio_segment.side_effect = fake_export
        with patch.object(
            client, "_call_api", return_value={"status": {"code": 1001}, "metadata": {}}
        ):
            client.recognize(str(f))

        assert created_paths
        assert not created_paths[0].exists()

    def test_returns_general_error_on_audio_load_error(self, client, tmp_path):
        f = tmp_path / "song.mp3"
        f.touch()
        client._audio_handler.get_audio_duration.side_effect = Exception("bad file")
        result = client.recognize(str(f))
        assert result == GENERAL_ERROR_CODE

    def test_returns_general_error_on_api_exception(self, client, tmp_path):
        f = tmp_path / "song.mp3"
        f.touch()
        with patch.object(client, "_call_api", side_effect=Exception("network error")):
            result = client.recognize(str(f))
        assert result == GENERAL_ERROR_CODE

    def test_reraises_request_exception(self, client, tmp_path):
        f = tmp_path / "song.mp3"
        f.touch()
        with patch.object(
            client, "_call_api", side_effect=requests.exceptions.Timeout()
        ):
            with pytest.raises(requests.exceptions.Timeout):
                client.recognize(str(f))

    @pytest.mark.parametrize(
        "attempt, expected_start", [(0, 60.0), (1, 0), (2, 30.0), (3, 90.0)]
    )
    def test_uses_segment_position_for_attempt(
        self, client, tmp_path, attempt, expected_start
    ):
        f = tmp_path / "song.mp3"
        f.touch()
        with patch.object(
            client, "_call_api", return_value={"status": {"code": 1001}, "metadata": {}}
        ):
            client.recognize(str(f), attempt=attempt)
        start_arg = client._audio_handler.extract_audio_segment.call_args[0][1]
        assert start_arg == expected_start

    def test_raises_for_attempt_beyond_positions(self, client, tmp_path):
        f = tmp_path / "song.mp3"
        f.touch()
        with pytest.raises(ValueError):
            client.recognize(str(f), attempt=99)


class TestCallApi:
    def test_posts_to_correct_url(self, client, tmp_path):
        f = tmp_path / "clip.mp3"
        f.write_bytes(b"fake mp3")

        mock_resp = MagicMock()
        mock_resp.json.return_value = {"status": {"code": 0}, "metadata": {}}

        with (
            patch("acrcloud_client.requests.post", return_value=mock_resp) as mock_post,
            patch("acrcloud_client.time.time", return_value=1234567890),
        ):
            client._call_api(str(f))

        (url,) = mock_post.call_args[0]
        assert "fake.host.com" in url
        assert "/v1/identify" in url

    def test_raises_for_http_error(self, client, tmp_path):
        f = tmp_path / "clip.mp3"
        f.write_bytes(b"data")

        mock_resp = MagicMock()
        mock_resp.raise_for_status.side_effect = requests.HTTPError("403")

        with (
            patch("acrcloud_client.requests.post", return_value=mock_resp),
            patch("acrcloud_client.time.time", return_value=1000),
        ):
            with pytest.raises(requests.HTTPError):
                client._call_api(str(f))


class TestRecognizeWithRetry:
    def test_returns_result_on_first_attempt(self, client, tmp_path):
        f = tmp_path / "song.mp3"
        f.touch()
        mock_result = MagicMock(spec=ACRCloudResult)
        with patch.object(client, "recognize", return_value=mock_result):
            result = client.recognize_with_retry(str(f))
        assert result is mock_result

    def test_tries_next_segment_on_no_match(self, client, tmp_path):
        f = tmp_path / "song.mp3"
        f.touch()
        alt_result = MagicMock(spec=ACRCloudResult)
        with patch.object(
            client, "recognize", side_effect=[GENERAL_ERROR_CODE, alt_result]
        ) as mock_recognize:
            result = client.recognize_with_retry(str(f), max_attempts=2)
        assert result is alt_result
        assert [c.kwargs["attempt"] for c in mock_recognize.call_args_list] == [0, 1]

    def test_retries_on_timeout(self, client, tmp_path):
        f = tmp_path / "song.mp3"
        f.touch()
        good_result = MagicMock(spec=ACRCloudResult)
        with (
            patch.object(
                client,
                "recognize",
                side_effect=[requests.exceptions.Timeout(), good_result],
            ),
            patch("acrcloud_client.time.sleep"),
        ):
            result = client.recognize_with_retry(str(f), max_attempts=2)
        assert result is good_result

    def test_sleeps_2s_on_request_error(self, client, tmp_path):
        f = tmp_path / "song.mp3"
        f.touch()
        good_result = MagicMock(spec=ACRCloudResult)
        with (
            patch.object(
                client,
                "recognize",
                side_effect=[
                    requests.exceptions.RequestException("connection reset"),
                    good_result,
                ],
            ),
            patch("acrcloud_client.time.sleep") as mock_sleep,
        ):
            client.recognize_with_retry(str(f), max_attempts=2)
        mock_sleep.assert_called_with(2)

    def test_returns_none_after_all_attempts_exhausted(self, client, tmp_path):
        f = tmp_path / "song.mp3"
        f.touch()
        with patch.object(
            client, "recognize", return_value=GENERAL_ERROR_CODE
        ) as mock_recognize:
            result = client.recognize_with_retry(str(f), max_attempts=4)
        assert result is None
        assert mock_recognize.call_count == 4

    def test_returns_none_on_final_request_exception(self, client, tmp_path):
        f = tmp_path / "song.mp3"
        f.touch()
        with (
            patch.object(
                client,
                "recognize",
                side_effect=requests.exceptions.RequestException("network down"),
            ),
            patch("acrcloud_client.time.sleep"),
        ):
            assert client.recognize_with_retry(str(f), max_attempts=1) is None

    def test_returns_none_after_final_timeout(self, client):
        with (
            patch.object(
                client, "recognize", side_effect=requests.exceptions.Timeout()
            ) as mock_recognize,
            patch("acrcloud_client.time.sleep") as mock_sleep,
        ):
            assert client.recognize_with_retry("song.mp3") is None
        assert mock_recognize.call_count == 4
        assert [c.args[0] for c in mock_sleep.call_args_list] == [2, 2, 2]


class TestLimitExceeded:
    """The wait has no maximum: always use a side_effect list, or the test loops forever."""

    LIMIT = {"status": {"code": LIMIT_EXCEEDED_CODE}}
    OK = {
        "status": {"code": 0},
        "metadata": {"music": [{"title": "T", "artists": [], "score": 80}]},
    }

    def test_waits_an_hour_and_retries_on_limit(self, client):
        with (
            patch.object(
                client, "_call_api", side_effect=[self.LIMIT, self.LIMIT, self.OK]
            ) as call_api,
            patch("acrcloud_client.time.sleep") as mock_sleep,
        ):
            result = client.recognize("song.mp3")
        assert call_api.call_count == 3
        assert result.title == "T"
        assert [c.args[0] for c in mock_sleep.call_args_list] == [3600, 3600]
        assert len({c.args[0] for c in call_api.call_args_list}) == 1
        client._audio_handler.export_audio_segment.assert_called_once()

    def test_interrupt_during_limit_wait_propagates(self, client):
        with (
            patch.object(client, "_call_api", side_effect=[self.LIMIT]) as call_api,
            patch("acrcloud_client.time.sleep", side_effect=KeyboardInterrupt),
            pytest.raises(KeyboardInterrupt),
        ):
            client.recognize("song.mp3")
        assert call_api.call_count == 1
        assert not Path(call_api.call_args.args[0]).exists()
