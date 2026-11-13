import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from floorball_sketch import _compose_exercise_video, _create_video_intro


class FakeClip:
    def __init__(self, duration, name, start=0.0):
        self.duration = duration
        self.name = name
        self.start = start
        self.closed = False

    def without_audio(self):
        return self

    def with_duration(self, duration):
        self.duration = duration
        return self

    def with_start(self, start):
        self.start = start
        return self

    def subclipped(self, start, end):
        return FakeClip(end - start, self.name)

    def with_audio(self, audio):
        self.audio = audio
        return self

    def write_videofile(self, path, **_kwargs):
        Path(path).touch()

    def close(self):
        self.closed = True


class ExerciseVideoTests(unittest.TestCase):
    def test_title_card_uses_a_black_background(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            logo_path = Path(temporary_directory) / "logo.png"
            card_path = Path(temporary_directory) / "intro.png"
            Image.new("RGBA", (16, 16), (255, 255, 255, 255)).save(logo_path)

            with patch("floorball_sketch.COACHEN_LOGO", logo_path):
                _create_video_intro(card_path, "Practice")

            with Image.open(card_path) as card:
                self.assertEqual(card.getpixel((0, 0)), (0, 0, 0))

    def _render(self, temporary_directory, voice_intro="", voice_audio=""):
        render_directory = Path(temporary_directory)
        logo_path = render_directory / "logo.png"
        logo_path.touch()
        (render_directory / "overview.mp4").touch()
        (render_directory / "action.mp4").touch()

        audio_durations = {
            "intro.wav": 3.0,
            "voice.wav": 35.0,
            "music.mp3": 6.0,
        }
        video_durations = {"overview.mp4": 12.0, "action.mp4": 18.0}
        captured = {"video_order": (), "audio_tracks": ()}

        def image_clip(path):
            return FakeClip(0.0, Path(path).name)

        def video_clip(path):
            return FakeClip(video_durations[Path(path).name], Path(path).name)

        def audio_clip(path):
            return FakeClip(audio_durations[Path(path).name], Path(path).name)

        def concatenate(clips, method):
            self.assertEqual(method, "compose")
            captured["video_order"] = tuple(clip.name for clip in clips)
            return FakeClip(sum(clip.duration for clip in clips), "final")

        def composite_audio(tracks):
            captured["audio_tracks"] = tuple(tracks)
            return FakeClip(0.0, "audio")

        fake_moviepy = types.ModuleType("moviepy")
        fake_moviepy.AudioFileClip = audio_clip
        fake_moviepy.CompositeAudioClip = composite_audio
        fake_moviepy.ImageClip = image_clip
        fake_moviepy.VideoFileClip = video_clip
        fake_moviepy.concatenate_videoclips = concatenate

        def create_card(path, *_args):
            Path(path).touch()

        with patch.dict(sys.modules, {"moviepy": fake_moviepy}):
            with patch("floorball_sketch.COACHEN_LOGO", logo_path):
                with patch("floorball_sketch._create_video_intro", side_effect=create_card):
                    with patch("floorball_sketch._create_video_outro", side_effect=create_card):
                        output_path = _compose_exercise_video(
                            render_directory,
                            "Practice",
                            voice_intro,
                            voice_audio,
                            str(render_directory / "music.mp3"),
                        )
        return output_path, captured

    def test_music_covers_the_complete_video_when_there_is_no_voice_over(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            output_path, captured = self._render(temporary_directory)

        self.assertEqual(captured["video_order"], ("intro.png", "overview.mp4", "action.mp4", "outro.png"))
        tracks = captured["audio_tracks"]
        self.assertEqual(tracks[0].name, "music.mp3")
        self.assertEqual(tracks[0].start, 0.0)
        self.assertAlmostEqual(sum(track.duration for track in tracks), 40.0)
        self.assertEqual(output_path.name, "Practice.mp4")

    def test_music_starts_after_all_voice_over_and_outro_holds_until_it_finishes(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            render_directory = Path(temporary_directory)
            (render_directory / "intro.wav").touch()
            (render_directory / "voice.wav").touch()
            output_path, captured = self._render(
                temporary_directory,
                str(render_directory / "intro.wav"),
                str(render_directory / "voice.wav"),
            )

        tracks = captured["audio_tracks"]
        self.assertEqual(
            [(track.name, track.start, track.duration) for track in tracks],
            [
                ("intro.wav", 0.0, 3.0),
                ("voice.wav", 5.0, 35.0),
                ("music.mp3", 40.0, 5.0),
            ],
        )
        self.assertEqual(output_path.name, "Practice.mp4")


if __name__ == "__main__":
    unittest.main()
