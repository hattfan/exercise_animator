import io
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from elevenlabs_client import (
    find_default_voice,
    generate_speech_with_pause,
    generate_speech,
    get_api_key,
    list_voices,
)


class FakeResponse:
    def __init__(self, content, headers=None):
        self.content = content
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return self.content


class ElevenLabsClientTests(unittest.TestCase):
    def test_find_default_voice_matches_the_configured_voice_name(self):
        voices = [
            {"name": "Other voice", "voice_id": "other-id"},
            {
                "name": "roger - laid-back, casual, resonant",
                "voice_id": "roger-id",
            },
        ]

        self.assertEqual(find_default_voice(voices), voices[1])

    def test_find_default_voice_matches_a_short_account_voice_name(self):
        voice = {"name": "Roger", "voice_id": "roger-id"}

        self.assertEqual(find_default_voice([voice]), voice)

    def test_get_api_key_reads_dotenv_when_environment_variable_is_empty(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            env_file = Path(temporary_directory) / ".env"
            env_file.write_text(
                "# local credentials\nexport ELEVEN_LABS_API_KEY = 'dotenv-key'\n",
                encoding="utf-8",
            )
            with patch.dict(
                "os.environ",
                {"ELEVENLABS_API_KEY": "", "ELEVEN_LABS_API_KEY": ""},
            ):
                api_key = get_api_key(env_file)

        self.assertEqual(api_key, "dotenv-key")

    def test_get_api_key_reads_dotenv_from_the_application_root(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            application_root = Path(temporary_directory)
            (application_root / ".env").write_text(
                "ELEVENLABS_API_KEY=root-dotenv-key\n",
                encoding="utf-8",
            )
            with patch(
                "elevenlabs_client.get_application_directory",
                return_value=application_root,
            ), patch.dict(
                "os.environ",
                {"ELEVENLABS_API_KEY": "", "ELEVEN_LABS_API_KEY": ""},
            ):
                api_key = get_api_key()

        self.assertEqual(api_key, "root-dotenv-key")

    def test_get_api_key_prefers_environment_variable(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            env_file = Path(temporary_directory) / ".env"
            env_file.write_text(
                "ELEVENLABS_API_KEY=dotenv-key\n",
                encoding="utf-8",
            )
            with patch.dict("os.environ", {"ELEVENLABS_API_KEY": " environment-key "}):
                api_key = get_api_key(env_file)

        self.assertEqual(api_key, "environment-key")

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

    def test_generate_speech_writes_mp3_and_reports_character_cost(self):
        response = FakeResponse(
            b"mp3 bytes",
            headers={"character-cost": "14"},
        )
        with tempfile.TemporaryDirectory() as temporary_directory:
            output_path = Path(temporary_directory) / "voice.mp3"
            with patch("elevenlabs_client.urlopen", return_value=response) as urlopen_mock:
                result = generate_speech(
                    "test-key",
                    "voice-1",
                    "Spring till mål.",
                    output_path,
                    "swedish",
                )

            request = urlopen_mock.call_args.args[0]
            body = json.loads(request.data.decode("utf-8"))
            self.assertEqual(result, (output_path, 14))
            self.assertEqual(output_path.read_bytes(), b"mp3 bytes")
            self.assertEqual(body["text"], "Spring till mål.")
            self.assertEqual(body["model_id"], "eleven_v4")
            self.assertEqual(body["language_code"], "sv")
            self.assertEqual(request.get_header("Xi-api-key"), "test-key")

    def test_generate_speech_sends_english_language_code(self):
        response = FakeResponse(b"mp3 bytes")
        with tempfile.TemporaryDirectory() as temporary_directory:
            output_path = Path(temporary_directory) / "voice.mp3"
            with patch("elevenlabs_client.urlopen", return_value=response) as urlopen_mock:
                generate_speech(
                    "test-key",
                    "voice-1",
                    "Flying 2v1.",
                    output_path,
                    "english",
                )

        request = urlopen_mock.call_args.args[0]
        body = json.loads(request.data.decode("utf-8"))
        self.assertEqual(body["language_code"], "en")

    def test_generate_speech_includes_neighboring_text_context(self):
        response = FakeResponse(b"mp3 bytes")
        with tempfile.TemporaryDirectory() as temporary_directory:
            output_path = Path(temporary_directory) / "voice.mp3"
            with patch("elevenlabs_client.urlopen", return_value=response) as urlopen_mock:
                generate_speech(
                    "test-key",
                    "voice-1",
                    "Flygande 2 mot 1",
                    output_path,
                    "swedish",
                    previous_text="Övningen börjar.",
                    next_text="Passa bollen.",
                )

        request = urlopen_mock.call_args.args[0]
        body = json.loads(request.data.decode("utf-8"))
        self.assertEqual(body["previous_text"], "Övningen börjar.")
        self.assertEqual(body["next_text"], "Passa bollen.")

    def test_language_speech_adds_one_second_silence_after_title(self):
        generated_texts = []
        generated_languages = []
        generated_contexts = []
        segment_durations = {"segment_0.mp3": 2, "segment_1.mp3": 3}
        captured = {}

        class FakeAudioClip:
            def __init__(self, path):
                self.duration = segment_durations[Path(path).name]
                self.nchannels = 2

            def close(self):
                pass

        class FakeSilence:
            def __init__(self, _frame_function, duration, fps):
                self.duration = duration
                captured["silence_fps"] = fps

            def close(self):
                pass

        class FakeCombinedClip:
            def __init__(self, clips):
                self.duration = sum(clip.duration for clip in clips)
                captured["clip_durations"] = [clip.duration for clip in clips]

            def write_audiofile(self, path, **kwargs):
                captured["write_options"] = kwargs
                Path(path).write_bytes(b"combined audio")

            def close(self):
                pass

        def fake_generate_speech(
            _api_key,
            _voice_id,
            text,
            output_path,
            language,
            timeout,
            previous_text=None,
            next_text=None,
        ):
            generated_texts.append(text)
            generated_languages.append(language)
            generated_contexts.append((previous_text, next_text))
            Path(output_path).write_bytes(b"segment")
            return Path(output_path), len(text)

        moviepy_module = types.ModuleType("moviepy")
        moviepy_module.AudioFileClip = FakeAudioClip
        moviepy_module.concatenate_audioclips = FakeCombinedClip
        audio_package = types.ModuleType("moviepy.audio")
        audio_clip_module = types.ModuleType("moviepy.audio.AudioClip")
        audio_clip_module.AudioClip = FakeSilence

        with tempfile.TemporaryDirectory() as temporary_directory:
            with patch.dict(
                sys.modules,
                {
                    "moviepy": moviepy_module,
                    "moviepy.audio": audio_package,
                    "moviepy.audio.AudioClip": audio_clip_module,
                },
            ):
                with patch(
                    "elevenlabs_client.generate_speech",
                    side_effect=fake_generate_speech,
                ):
                    for language, name, narration, title_text in (
                        (
                            "swedish",
                            "Flygande 2 mot 1",
                            "Passa bollen.",
                            "Flygande 2 mot 1",
                        ),
                        (
                            "english",
                            "Flying 2v1",
                            "Pass the ball.",
                            "Flying 2v1",
                        ),
                    ):
                        with self.subTest(language=language):
                            generated_texts.clear()
                            generated_languages.clear()
                            generated_contexts.clear()
                            output_path = (
                                Path(temporary_directory) / f"{language}.mp3"
                            )
                            result_path, character_cost = generate_speech_with_pause(
                                "test-key",
                                "voice-1",
                                name,
                                narration,
                                language,
                                output_path,
                            )

                            self.assertEqual(result_path, output_path)
                            self.assertEqual(
                                character_cost,
                                len(title_text) + len(narration),
                            )
                            self.assertEqual(
                                output_path.read_bytes(),
                                b"combined audio",
                            )
                            self.assertEqual(
                                generated_texts,
                                [title_text, narration],
                            )
                            self.assertEqual(
                                generated_languages,
                                [language, language],
                            )
                            self.assertEqual(
                                generated_contexts,
                                [(None, narration), (title_text, None)],
                            )
                            self.assertEqual(
                                captured["clip_durations"],
                                [2, 1.0, 3],
                            )
                            self.assertEqual(captured["silence_fps"], 44100)
                            self.assertEqual(
                                captured["write_options"]["codec"],
                                "libmp3lame",
                            )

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
