"""ACRCloud audio fingerprinting client."""

import base64
import hashlib
import hmac
import logging
import tempfile
import time
from pathlib import Path
from typing import Optional

import requests

from audio_handler import AudioHandler
from models import ACRCloudResult

logger = logging.getLogger(__name__)
GENERAL_ERROR_CODE = 1
LIMIT_EXCEEDED_CODE = 3003
ONE_HOUR_IN_SECONDS = 3600
SUCCESS_CODE = 0
REQUEST_TIMEOUT_SECONDS = 15
SEGMENT_SECONDS = 15
MAX_ATTEMPTS = 4  # one per segment position
RETRY_DELAY_SECONDS = 2
MAX_SCORE = 100
IDENTIFY_PATH = "/v1/identify"


class ACRCloudClient:
    """Client for ACRCloud audio fingerprinting service."""

    def __init__(
        self,
        host: str,
        access_key: str,
        access_secret: str,
        audio_handler: AudioHandler,
    ):
        """
        Initialize ACRCloud client.

        Args:
            host: ACRCloud API host
            access_key: ACRCloud access key
            access_secret: ACRCloud access secret
        """
        self._host = host
        self._access_key = access_key
        self._access_secret = access_secret
        self._timeout = REQUEST_TIMEOUT_SECONDS
        self._audio_handler = audio_handler

    def recognize(
        self,
        audio_path: str,
        duration_seconds: int = SEGMENT_SECONDS,
        attempt: int = 0,
        window: Optional[tuple[float, Optional[float]]] = None,
    ) -> ACRCloudResult | int:
        """
        Recognize one segment of an audio file using ACRCloud.

        The segment start depends on `attempt`: 50%, 0%, 25%, then 75% of the track.
        If the API reports its limit is exceeded, waits an hour and retries indefinitely.

        Args:
            audio_path: Path to audio file
            duration_seconds: Duration of segment to analyze
            attempt: Index of the segment position to use (0-3)
            window: (start, end) seconds to sample within; end None means end of file

        Returns:
            ACRCloudResult if match found; otherwise an int: the ACRCloud status code,
            or GENERAL_ERROR_CODE for no match or a local failure

        Raises:
            ValueError: If attempt is out of range
            requests.exceptions.RequestException: On HTTP/network errors
        """
        try:
            if window and window[1] is not None:
                end_sec = window[1]
            else:
                end_sec = self._audio_handler.get_audio_duration(audio_path)
        except Exception as e:
            logger.error(f"Error loading audio file {audio_path}: {e}")
            return GENERAL_ERROR_CODE

        start_sec = window[0] if window else 0
        length_sec = end_sec - start_sec
        positions_sec = [
            start_sec + length_sec / 2,  # 50%
            start_sec,  # Start
            start_sec + length_sec / 4,  # 25%
            start_sec + length_sec * 3 / 4,  # 75%
        ]
        if window:
            # Keep the segment from running into the next track
            latest_sec = max(start_sec, end_sec - duration_seconds)
            positions_sec = [min(p, latest_sec) for p in positions_sec]
            duration_seconds = min(duration_seconds, length_sec)

        if attempt >= len(positions_sec):
            raise ValueError("attempt index exceeds available segment positions")

        # Extract segment
        audio_data, sr = self._audio_handler.extract_audio_segment(
            audio_path, positions_sec[attempt], duration_seconds
        )

        # Create temporary file for API
        snippet_path = tempfile.NamedTemporaryFile(
            suffix=".wav", delete=False, delete_on_close=False
        ).name

        try:
            self._audio_handler.export_audio_segment(audio_data, sr, snippet_path)
            hours_waited = 0
            start_time = time.time()
            while True:
                result = self._call_api(snippet_path)
                parsed_result = self._parse_response(result)
                error = parsed_result if isinstance(parsed_result, int) else None
                if error == LIMIT_EXCEEDED_CODE:
                    logger.warning(
                        f"ACRCloud API limit exceeded, waiting 1 hour before retrying... (waited {hours_waited} hours, started at {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(start_time))})"
                    )
                    time.sleep(ONE_HOUR_IN_SECONDS)
                    hours_waited += 1
                    continue

                return parsed_result

        except requests.exceptions.RequestException:
            raise
        except Exception as e:
            logger.error(f"ACRCloud recognition error: {e}")
            return GENERAL_ERROR_CODE
        finally:
            Path(snippet_path).unlink(missing_ok=True)

    def _call_api(self, file_path: str) -> dict:
        """
        Call ACRCloud API with audio file.

        Args:
            file_path: Path to audio file to identify

        Returns:
            API response as dictionary
        """
        http_method = "POST"
        http_uri = IDENTIFY_PATH
        data_type = "audio"
        signature_version = "1"
        timestamp = str(int(time.time()))

        string_to_sign = "\n".join(
            [
                http_method,
                http_uri,
                self._access_key,
                data_type,
                signature_version,
                timestamp,
            ]
        )

        sign = base64.b64encode(
            hmac.new(
                self._access_secret.encode("utf-8"),
                string_to_sign.encode("utf-8"),
                digestmod=hashlib.sha1,
            ).digest()
        ).decode("utf-8")

        with open(file_path, "rb") as f:
            files = {
                "sample": f,
                "access_key": (None, self._access_key),
                "data_type": (None, data_type),
                "signature_version": (None, signature_version),
                "signature": (None, sign),
                "timestamp": (None, timestamp),
            }
            resp = requests.post(
                f"https://{self._host}{IDENTIFY_PATH}",
                files=files,
                timeout=self._timeout,
            )
            resp.raise_for_status()
            return resp.json()

    def _parse_response(self, data: dict) -> ACRCloudResult | int:
        """
        Parse ACRCloud response into structured result.

        Args:
            data: API response dictionary

        Returns:
            ACRCloudResult if match found; otherwise the non-zero status code,
            or GENERAL_ERROR_CODE if the status is OK but there is no match
        """
        status = data.get("status", {})
        status_code = status.get("code")
        if status_code != SUCCESS_CODE:
            print(f"ACRCloud API error: {status.get('msg')}")
            return status_code

        music = data.get("metadata", {}).get("music", [])
        if not music:
            return GENERAL_ERROR_CODE

        best_match = music[0]

        return ACRCloudResult(
            title=best_match.get("title", ""),
            artists=[a["name"] for a in best_match.get("artists", [])],
            album=best_match.get("album", {}).get("name"),
            release_date=best_match.get("release_date"),
            label=best_match.get("label"),
            confidence=best_match.get("score", 0) / MAX_SCORE,
        )

    def recognize_with_retry(
        self,
        audio_path: str,
        max_attempts: int = MAX_ATTEMPTS,
        window: Optional[tuple[float, Optional[float]]] = None,
    ) -> Optional[ACRCloudResult]:
        """
        Recognize audio, trying a different segment on each attempt.

        Each attempt uses the next segment position (see `recognize`). Request errors
        are retried on the next attempt after a short sleep.

        Args:
            audio_path: Path to audio file
            max_attempts: Maximum number of attempts (at most 4, one per segment position)
            window: (start, end) seconds to sample within (see `recognize`)

        Returns:
            ACRCloudResult if match found, None otherwise (including when the
            final attempt fails with a request error)
        """
        for attempt in range(max_attempts):
            try:
                result = self.recognize(audio_path, attempt=attempt, window=window)
                if isinstance(result, ACRCloudResult):
                    return result
                logger.info(
                    f"No match, trying different segment (attempt {attempt + 1}/{max_attempts})..."
                )

            except requests.exceptions.Timeout:
                if attempt < max_attempts - 1:
                    logger.warning(
                        f"Request timeout, retrying ({attempt + 2}/{max_attempts})..."
                    )
                    time.sleep(RETRY_DELAY_SECONDS)
                else:
                    logger.error("ACRCloud request timed out after retries")

            except requests.exceptions.RequestException as e:
                if attempt < max_attempts - 1:
                    logger.warning(f"Request error, retrying: {e}")
                    time.sleep(RETRY_DELAY_SECONDS)
                else:
                    logger.error(f"ACRCloud request failed after retries: {e}")

        return None
