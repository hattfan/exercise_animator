import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

from floorball_sketch import (
    FloorballSketch,
    _compose_exercise_video,
    _create_video_intro,
    _create_video_outro,
)


class FakeClip:
    def __init__(self, duration, name, start=0.0, fps=24.0):
        self.duration = duration
        self.name = name
        self.start = start
        self.fps = fps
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
        return FakeClip(end - start, self.name, fps=self.fps)

    def with_fps(self, fps, change_duration=False):
        duration = self.duration
        if change_duration:
            duration *= self.fps / fps
        return FakeClip(duration, self.name, start=self.start, fps=fps)

    def get_frame(self, time):
        return f"{self.name}@{time:g}"

    def with_audio(self, audio):
        self.audio = audio
        return self

    def write_videofile(self, path, **kwargs):
        self.write_fps = kwargs.get("fps")
        Path(path).touch()

    def close(self):
        self.closed = True


class ExerciseVideoTests(unittest.TestCase):
    def test_video_queue_item_uses_saved_exercise_settings(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            exercise_directory = Path(temporary_directory)
            exercise_path = exercise_directory / "Practice.json"
            intro_path = exercise_directory / "intro.wav"
            voice_path = exercise_directory / "voice.wav"
            music_path = exercise_directory / "music.mp3"
            for path in (intro_path, voice_path, music_path):
                path.touch()
            exercise_path.write_text(
                json.dumps(
                    {
                        "format": "floorball-exercise",
                        "exercise_name": "Saved practice",
                        "players": [{}],
                        "queues": [],
                        "movements": [],
                        "video_playback_speed": 0.75,
                        "voice_intro": str(intro_path),
                        "voice_audio": str(voice_path),
                        "music_audio": str(music_path),
                        "pause_intervals": [{"frame": 30, "duration_seconds": 2.0}],
                    }
                ),
                encoding="utf-8",
            )
            sketch = FloorballSketch.__new__(FloorballSketch)
            sketch.voice_intro_var = types.SimpleNamespace(get=lambda: "")
            sketch.voice_audio_var = types.SimpleNamespace(get=lambda: "")
            sketch.music_audio_var = types.SimpleNamespace(get=lambda: "")
            sketch.video_playback_speed_var = types.SimpleNamespace(get=lambda: "60")

            with patch("floorball_sketch.EXERCISE_JSON_DIR", exercise_directory):
                queue_item = sketch._prepare_video_queue_item(exercise_path)

        self.assertEqual(queue_item["name"], "Saved practice")
        self.assertEqual(queue_item["video_speed_percent"], 75.0)
        self.assertEqual(queue_item["voice_intro"], str(intro_path))
        self.assertEqual(queue_item["voice_audio"], str(voice_path))
        self.assertEqual(queue_item["music_audio"], str(music_path))
        self.assertEqual(
            queue_item["pause_intervals"],
            [{"frame": 30, "duration_seconds": 2.0}],
        )

    def test_video_render_removes_only_the_working_blend_copy(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            template_path = Path(temporary_directory) / "template.blend"
            working_blend_path = Path(temporary_directory) / "template_Practice.blend"
            output_path = Path(temporary_directory) / "Practice.mp4"
            overview_image_path = Path(temporary_directory) / "full_exercise.png"
            template_path.touch()
            working_blend_path.touch()
            output_path.touch()
            overview_image_path.touch()
            sketch = FloorballSketch.__new__(FloorballSketch)
            sketch.root = types.SimpleNamespace(after=Mock())
            sketch.status_var = types.SimpleNamespace(set=Mock())
            process = Mock()
            process.wait.return_value = 0

            with patch("builtins.print") as log_message:
                with patch("floorball_sketch._compose_exercise_video", return_value=output_path):
                    sketch._finish_video_render(
                        process,
                        Path(temporary_directory),
                        "Practice",
                        "",
                        "",
                        "",
                        [],
                        False,
                        working_blend_path=working_blend_path,
                    )

            self.assertTrue(template_path.is_file())
            self.assertFalse(working_blend_path.exists())
            log_message.assert_called_once_with(
                f"Exercise video completed: {output_path}; overview image: {overview_image_path}",
                flush=True,
            )
            sketch.root.after.assert_any_call(
                0,
                sketch._video_render_succeeded,
                output_path,
                overview_image_path,
            )

    def test_quick_video_preview_runs_blender_in_background_on_a_template_copy(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            blend_path = Path(temporary_directory) / "template.blend"
            blend_path.write_bytes(b"untouched template")
            render_root = Path(temporary_directory) / "renders"
            music_path = Path(__file__).parent.parent / "requirements.txt"
            sketch = FloorballSketch.__new__(FloorballSketch)
            sketch.players = [{}]
            sketch.queues = []
            sketch._rendering_video = False
            sketch.exercise_name_var = types.SimpleNamespace(get=lambda: "Practice")
            sketch.video_playback_speed_var = types.SimpleNamespace(get=lambda: "60")
            sketch.music_audio_var = types.SimpleNamespace(get=lambda: str(music_path))
            sketch.voice_intro_var = types.SimpleNamespace(get=lambda: "")
            sketch.voice_audio_var = types.SimpleNamespace(get=lambda: "")
            sketch.pause_intervals = []
            sketch._rescale_timeline_for_video_speed = lambda _speed: None
            sketch._write_exercise = Mock()
            sketch._find_blender_executable = lambda: Path(temporary_directory) / "blender.exe"
            sketch.render_menu = types.SimpleNamespace(entryconfigure=lambda *_args, **_kwargs: None)
            sketch.status_var = types.SimpleNamespace(set=lambda _value: None)
            fake_moviepy = types.ModuleType("moviepy")

            with patch.dict(sys.modules, {"moviepy": fake_moviepy}):
                with patch("floorball_sketch.BLENDER_TEMPLATE", blend_path):
                    with patch("floorball_sketch.RENDER_OUTPUT_DIRECTORY", render_root):
                        with patch("floorball_sketch.subprocess.Popen") as popen:
                            with patch("floorball_sketch.threading.Thread"):
                                sketch._launch_blender(
                                    render_mode="video",
                                    fast_preview=True,
                                )

            command = popen.call_args.args[0]
            self.assertEqual(command[1], "--background")
            self.assertIn("--fast-preview", command)
            working_blend_path = Path(command[2])
            self.assertEqual(working_blend_path.parent, blend_path.parent)
            self.assertTrue(working_blend_path.name.startswith("template_Practice_"))
            self.assertTrue(working_blend_path.is_file())
            self.assertEqual(blend_path.read_bytes(), b"untouched template")
            exercise_path = Path(sketch._write_exercise.call_args.args[0])
            self.assertEqual(exercise_path.parent, Path(popen.call_args.kwargs["cwd"]))
            self.assertEqual(exercise_path.name, "floorball_exercise.json")

    def test_title_card_uses_a_black_background(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            logo_path = Path(temporary_directory) / "logo.png"
            card_path = Path(temporary_directory) / "intro.png"
            Image.new("RGBA", (16, 16), (255, 255, 255, 255)).save(logo_path)

            with patch("floorball_sketch.COACHEN_LOGO", logo_path):
                _create_video_intro(card_path, "Practice")

            with Image.open(card_path) as card:
                self.assertEqual(card.getpixel((0, 0)), (0, 0, 0))

    def test_outro_card_uses_a_black_background(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            logo_path = Path(temporary_directory) / "logo.png"
            card_path = Path(temporary_directory) / "outro.png"
            Image.new("RGBA", (16, 16), (255, 255, 255, 255)).save(logo_path)

            with patch("floorball_sketch.COACHEN_LOGO", logo_path):
                _create_video_outro(card_path)

            with Image.open(card_path) as card:
                self.assertEqual(card.getpixel((0, 0)), (0, 0, 0))

    def _render(
        self,
        temporary_directory,
        voice_intro="",
        voice_audio="",
        pause_intervals=(),
        fast_preview=False,
    ):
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
        captured = {"video_order": (), "video_durations": (), "audio_tracks": ()}

        def image_clip(path):
            name = Path(path).name if isinstance(path, (str, Path)) else str(path)
            return FakeClip(0.0, name)

        def video_clip(path):
            return FakeClip(video_durations[Path(path).name], Path(path).name)

        def audio_clip(path):
            return FakeClip(audio_durations[Path(path).name], Path(path).name)

        def concatenate(clips, method):
            self.assertEqual(method, "compose")
            captured["video_order"] = tuple(clip.name for clip in clips)
            captured["video_durations"] = tuple(clip.duration for clip in clips)
            final_clip = FakeClip(sum(clip.duration for clip in clips), "final")
            captured["final_clip"] = final_clip
            return final_clip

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
                            pause_intervals,
                            fast_preview,
                        )
        return output_path, captured

    def test_quick_preview_uses_a_separate_output_filename(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            output_path, captured = self._render(
                temporary_directory,
                fast_preview=True,
            )

        self.assertEqual(output_path.name, "Practice_preview.mp4")
        self.assertEqual(
            captured["video_durations"],
            (3.0, 48.0, 72.0, 5.0),
        )
        self.assertEqual(captured["final_clip"].write_fps, 6.0)

    def test_music_covers_the_complete_video_when_there_is_no_voice_over(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            output_path, captured = self._render(temporary_directory)

        self.assertEqual(captured["video_order"], ("intro.png", "overview.mp4", "action.mp4", "outro.png"))
        tracks = captured["audio_tracks"]
        self.assertEqual(tracks[0].name, "music.mp3")
        self.assertEqual(tracks[0].start, 0.0)
        self.assertAlmostEqual(sum(track.duration for track in tracks), 38.0)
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
                ("voice.wav", 3.0, 35.0),
                ("music.mp3", 38.0, 5.0),
            ],
        )
        self.assertEqual(output_path.name, "Practice.mp4")

    def test_inserted_pauses_extend_only_the_overview_video(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            _output_path, captured = self._render(
                temporary_directory,
                pause_intervals=[
                    {"frame": 25, "duration_seconds": 5.0},
                ],
            )

        self.assertEqual(
            captured["video_durations"],
            (3.0, 17.0, 18.0, 5.0),
        )
        self.assertAlmostEqual(
            sum(track.duration for track in captured["audio_tracks"]),
            43.0,
        )


if __name__ == "__main__":
    unittest.main()
