import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from elevenlabs_client import generate_speech, list_voices


class FakeResponse:
    def __init__(self, content):
        self.content = content

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return self.content


class ElevenLabsClientTests(unittest.TestCase):
    def test_list_voices_returns_account_voice_names_and_ids(self):
        response = FakeResponse(json.dumps({
            "voices": [
                {"name": "Coach voice", "voice_id": "voice-1"},
                {"name": "Invalid"},
            ],
        }).encode("utf-8"))
        with patch("elevenlabs_client.urlopen", return_value=response) as urlopen_mock:
            voices = list_voices("test-key")

        request = urlopen_mock.call_args.args[0]
        self.assertEqual(voices, [{"name": "Coach voice", "voice_id": "voice-1"}])
        self.assertEqual(request.get_header("Xi-api-key"), "test-key")
        self.assertTrue(request.full_url.endswith("/v2/voices"))

    def test_generate_speech_writes_mp3_and_sends_multilingual_text(self):
        response = FakeResponse(b"mp3 bytes")
        with tempfile.TemporaryDirectory() as temporary_directory:
            output_path = Path(temporary_directory) / "voice.mp3"
            with patch("elevenlabs_client.urlopen", return_value=response) as urlopen_mock:
                result = generate_speech(
                    "test-key",
                    "voice-1",
                    "Spring till mål.",
                    output_path,
                )

            request = urlopen_mock.call_args.args[0]
            body = json.loads(request.data.decode("utf-8"))
            self.assertEqual(result, output_path)
            self.assertEqual(output_path.read_bytes(), b"mp3 bytes")
            self.assertEqual(body["text"], "Spring till mål.")
            self.assertEqual(body["model_id"], "eleven_multilingual_v2")
            self.assertEqual(request.get_header("Xi-api-key"), "test-key")

    def test_http_errors_are_reported_without_request_credentials(self):
        error = HTTPError(
            "https://api.elevenlabs.io/v2/voices",
            401,
            "Unauthorized",
            {},
            io.BytesIO(b'{"detail":{"message":"Invalid API key"}}'),
        )
        with patch("elevenlabs_client.urlopen", side_effect=error):
            with self.assertRaisesRegex(RuntimeError, "HTTP 401: Invalid API key"):
                list_voices("secret-test-key")


if __name__ == "__main__":
    unittest.main()
