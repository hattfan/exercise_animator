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
    _migrate_legacy_exercise_json,
    _create_overview_gif,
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
    def test_overview_gif_uses_only_overview_frames_and_loops(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            frame_directory = root / "overview_frames"
            frame_directory.mkdir()
            for filename, color in (
                ("overview_0001.png", "red"),
                ("overview_0003.png", "blue"),
                ("action_0001.png", "green"),
            ):
                frame = Image.new("RGB", (640, 320), color)
                frame.save(frame_directory / filename)
                frame.close()

            output_path = _create_overview_gif(
                frame_directory,
                root / "practice.gif",
            )

            with Image.open(output_path) as gif:
                self.assertEqual(gif.size, (640, 320))
                self.assertEqual(gif.n_frames, 2)
                self.assertEqual(gif.info["loop"], 0)
                self.assertEqual(gif.info["duration"], 120)
            self.assertFalse(
                (frame_directory / "overview_frames.ffconcat").exists()
            )

    def test_overview_gif_preserves_long_frame_sequences(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            frame_directory = root / "overview_frames"
            frame_directory.mkdir()
            frame_numbers = range(1, 20, 2)
            for index, frame_number in enumerate(frame_numbers):
                frame = Image.new(
                    "RGB",
                    (32, 24),
                    (index * 23, 255 - index * 17, index * 11),
                )
                frame.save(frame_directory / f"overview_{frame_number:04d}.png")
                frame.close()

            output_path = _create_overview_gif(
                frame_directory,
                root / "practice.gif",
            )

            with Image.open(output_path) as gif:
                self.assertEqual(gif.n_frames, len(frame_numbers))

    def test_overview_gif_crops_selected_quadrant(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            frame_directory = root / "overview_frames"
            frame_directory.mkdir()
            frame = Image.new("RGB", (120, 80), "black")
            frame.paste("green", (60, 0, 120, 40))
            frame.save(frame_directory / "overview_0001.png")
            frame.close()

            output_path = _create_overview_gif(
                frame_directory,
                root / "practice.gif",
                selected_quadrants=("top_right",),
            )

            with Image.open(output_path) as gif:
                self.assertEqual(gif.size, (60, 40))
                gif.seek(0)
                self.assertEqual(gif.convert("RGB").getpixel((0, 0)), (0, 128, 0))

    def test_overview_gif_half_court_crops_include_center_overlap(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            frame_directory = root / "overview_frames"
            frame_directory.mkdir()
            frame = Image.new("RGB", (120, 80), "red")
            frame.paste("blue", (60, 0, 120, 80))
            frame.save(frame_directory / "overview_0001.png")
            frame.close()

            for name, quadrants in (
                ("left", ("top_left", "bottom_left")),
                ("right", ("top_right", "bottom_right")),
            ):
                output_path = _create_overview_gif(
                    frame_directory,
                    root / f"{name}.gif",
                    selected_quadrants=quadrants,
                )

                with Image.open(output_path) as gif:
                    self.assertEqual(gif.size, (66, 80))
                    gif.seek(0)
                    frame = gif.convert("RGB")
                    self.assertEqual(frame.getpixel((0, 0)), (255, 0, 0))
                    self.assertEqual(frame.getpixel((65, 0)), (0, 0, 255))

    def test_overview_gif_uses_bounding_rectangle_for_disjoint_quadrants(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            frame_directory = root / "overview_frames"
            frame_directory.mkdir()
            frame = Image.new("RGB", (120, 80), "black")
            frame.paste("red", (0, 0, 60, 40))
            frame.paste("green", (60, 0, 120, 40))
            frame.paste("blue", (0, 40, 60, 80))
            frame.paste("yellow", (60, 40, 120, 80))
            frame.save(frame_directory / "overview_0001.png")
            frame.close()

            output_path = _create_overview_gif(
                frame_directory,
                root / "practice.gif",
                selected_quadrants=("top_left", "bottom_right"),
            )

            with Image.open(output_path) as gif:
                self.assertEqual(gif.size, (120, 80))

    def test_overview_gif_requires_rendered_frames(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            with self.assertRaisesRegex(FileNotFoundError, "overview GIF frames"):
                _create_overview_gif(
                    temporary_directory,
                    Path(temporary_directory) / "practice.gif",
                )

    def test_custom_blender_render_composes_saved_scene_outputs(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            render_directory = Path(temporary_directory) / "custom_render"
            render_directory.mkdir()
            (render_directory / "overview.mp4").touch()
            (render_directory / "action.mp4").touch()
            target_json_path = Path(temporary_directory) / "Practice.json"
            sketch = FloorballSketch.__new__(FloorballSketch)
            sketch.root = Mock()
            sketch.status_var = Mock()
            process = Mock()
            process.wait.return_value = 0
            session = {
                "render_directory": render_directory,
                "exercise_name": "Practice",
                "exercise_name_swedish": "Träning",
                "voice_intro": "intro.wav",
                "voice_audio_swedish": "swedish.wav",
                "voice_audio_english": "english.wav",
                "music_audio": "music.mp3",
                "pause_intervals": [],
                "video_json_target_path": target_json_path,
                "video_firestore_id": "practice-id",
            }

            def compose(render_path, title, *_args, output_language, **_kwargs):
                result = Path(render_path) / f"{title}_{output_language}.mp4"
                result.touch()
                return result

            with patch(
                "floorball_sketch._compose_exercise_video",
                side_effect=compose,
            ) as compose_video:
                sketch._compose_custom_blender_render(process, session)

        process.wait.assert_called_once_with()
        self.assertEqual(
            [call.kwargs["output_language"] for call in compose_video.call_args_list],
            ["swedish", "english"],
        )
        self.assertEqual(
            [call.args[1] for call in compose_video.call_args_list],
            ["Träning", "Practice"],
        )
        self.assertEqual(
            [call.args[2:6] for call in compose_video.call_args_list],
            [
                ("intro.wav", "swedish.wav", "music.mp3", []),
                ("intro.wav", "english.wav", "music.mp3", []),
            ],
        )
        callback = sketch.root.after.call_args
        self.assertEqual(callback.args[0], 0)
        self.assertEqual(
            callback.args[1].__func__,
            FloorballSketch._video_render_succeeded,
        )
        self.assertIs(callback.args[1].__self__, sketch)
        self.assertEqual(
            [path.name for path in callback.args[2]],
            ["Träning_swedish.mp4", "Practice_english.mp4"],
        )
        self.assertEqual(callback.args[4], target_json_path)
        self.assertIsNone(callback.args[5])
        self.assertEqual(callback.args[6], "practice-id")

    def test_finish_custom_render_runs_the_saved_blend_in_background(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            blend_path = root / "custom.blend"
            blend_path.touch()
            render_directory = root / "custom_render"
            sketch = FloorballSketch.__new__(FloorballSketch)
            sketch._rendering_video = False
            session = {
                "working_directory": root,
                "working_blend_path": blend_path,
                "initial_blend_mtime_ns": blend_path.stat().st_mtime_ns - 1,
                "render_directory": render_directory,
                "blender_executable": root / "blender.exe",
                "script_path": root / "apply_sketch_in_blender.py",
            }
            sketch._custom_blender_session = session
            sketch.root = Mock()
            sketch.render_menu = Mock()
            sketch.custom_menu = Mock()
            sketch.status_var = Mock()
            process = Mock()

            with patch("floorball_sketch.subprocess.Popen", return_value=process) as popen:
                with patch("floorball_sketch.threading.Thread") as render_thread:
                    sketch._finish_custom_blender_render()

        command = popen.call_args.args[0]
        self.assertIn("--background", command)
        self.assertIn(str(blend_path), command)
        render_index = command.index("--render-custom-cameras")
        self.assertEqual(command[render_index + 1], str(render_directory))
        self.assertNotIn("custom_render_manifest.json", " ".join(command))
        self.assertEqual(
            render_thread.call_args.kwargs["target"],
            sketch._compose_custom_blender_render,
        )
        self.assertEqual(
            render_thread.call_args.kwargs["args"],
            (process, session),
        )

    def test_finish_custom_render_requires_saving_the_blend_file(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            blend_path = Path(temporary_directory) / "custom.blend"
            blend_path.touch()
            sketch = FloorballSketch.__new__(FloorballSketch)
            sketch._rendering_video = False
            sketch._custom_blender_session = {
                "working_blend_path": blend_path,
                "initial_blend_mtime_ns": blend_path.stat().st_mtime_ns,
            }
            sketch.render_menu = Mock()
            sketch.custom_menu = Mock()
            sketch.status_var = Mock()

            with patch("floorball_sketch.subprocess.Popen") as popen:
                with patch("floorball_sketch.threading.Thread") as render_thread:
                    with patch("floorball_sketch.messagebox.showinfo") as show_info:
                        sketch._finish_custom_blender_render()

        popen.assert_not_called()
        render_thread.assert_not_called()
        show_info.assert_called_once()
        self.assertIn("Ctrl+S", show_info.call_args.args[1])

    def test_video_queue_item_uses_saved_exercise_settings(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            exercise_directory = Path(temporary_directory)
            exercise_path = exercise_directory / "Practice.json"
            intro_path = exercise_directory / "intro.wav"
            voices_directory = exercise_directory / "voices"
            voices_directory.mkdir()
            voice_path = voices_directory / "voice.wav"
            music_path = exercise_directory / "music.mp3"
            for path in (intro_path, voice_path, music_path):
                path.touch()
            exercise_path.write_text(
                json.dumps(
                    {
                        "format": "floorball-exercise",
                        "exercise_name": "Beta",
                        "exercise_name": "Saved practice",
                        "firestore_exercise_id": "practice-id",
                        "players": [{}],
                        "queues": [],
                        "movements": [],
                        "video_playback_speed": 0.75,
                        "gif_selected_quadrants": ["top_right"],
                        "voice_intro": str(intro_path),
                        "voice_audio": "./voices/voice.wav",
                        "music_audio": str(music_path),
                        "pause_intervals": [{"frame": 30, "duration_seconds": 2.0}],
                    }
                ),
                encoding="utf-8",
            )
            sketch = FloorballSketch.__new__(FloorballSketch)
            sketch.voice_intro_var = types.SimpleNamespace(get=lambda: "")
            sketch.voice_audio_var = types.SimpleNamespace(get=lambda: "")
            sketch.voice_audio_swedish_var = types.SimpleNamespace(get=lambda: "")
            sketch.voice_audio_english_var = types.SimpleNamespace(get=lambda: "")
            sketch.music_audio_var = types.SimpleNamespace(get=lambda: "")
            sketch.video_playback_speed_var = types.SimpleNamespace(get=lambda: "60")

            with patch("floorball_sketch.EXERCISE_JSON_DIR", exercise_directory):
                with patch(
                    "floorball_sketch.VOICE_OUTPUT_DIRECTORY",
                    voices_directory,
                ):
                    queue_item = sketch._prepare_video_queue_item(exercise_path)

        self.assertEqual(queue_item["name"], "Saved practice")
        self.assertEqual(queue_item["firestore_exercise_id"], "practice-id")
        self.assertEqual(queue_item["video_speed_percent"], 75.0)
        self.assertEqual(queue_item["voice_intro"], str(intro_path))
        self.assertEqual(queue_item["voice_audio_swedish"], str(voice_path))
        self.assertEqual(queue_item["voice_audio_english"], str(voice_path))
        self.assertEqual(queue_item["name_swedish"], "Saved practice")
        self.assertEqual(queue_item["music_audio"], str(music_path))
        self.assertEqual(queue_item["gif_selected_quadrants"], ["top_right"])
        self.assertEqual(
            queue_item["pause_intervals"],
            [{"frame": 30, "duration_seconds": 2.0}],
        )

    def test_video_render_queue_skips_invalid_exercises_and_keeps_valid_ones(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch._prepare_video_queue_item = Mock(
            side_effect=[
                FileNotFoundError("missing music file"),
                {"name": "Good exercise"},
            ]
        )

        queue, skipped = sketch._prepare_video_render_queue(
            [
                (Path("broken.json"), "Broken exercise", None),
                (Path("good.json"), "Good exercise", ["top_left"]),
            ]
        )

        self.assertEqual(
            queue,
            [{"name": "Good exercise", "gif_selected_quadrants": ["top_left"]}],
        )
        self.assertEqual(
            skipped,
            [("Broken exercise", "missing music file")],
        )

    def test_saved_video_voice_status_reports_each_required_language(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            exercise_path = root / "Practice.json"
            swedish_voice = root / "swedish.wav"
            swedish_voice.touch()
            exercise_path.write_text(
                json.dumps(
                    {
                        "voice_audio_swedish": str(swedish_voice),
                        "voice_audio_english": str(root / "missing-english.wav"),
                    }
                ),
                encoding="utf-8",
            )
            sketch = FloorballSketch.__new__(FloorballSketch)

            status = sketch._saved_video_voice_status(exercise_path)

        self.assertEqual(status, {"swedish": True, "english": False})

    def test_saved_video_voice_status_uses_voices_generated_for_firestore_exercise(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            exercise_path = root / "Practice.json"
            swedish_voice = root / "new-swedish.mp3"
            english_voice = root / "new-english.mp3"
            swedish_voice.touch()
            english_voice.touch()
            exercise_path.write_text(
                json.dumps(
                    {
                        "format": "floorball-exercise",
                        "firestore_exercise_id": "practice-id",
                        "voice_audio_swedish": "",
                        "voice_audio_english": "",
                    }
                ),
                encoding="utf-8",
            )
            sketch = FloorballSketch.__new__(FloorballSketch)
            sketch._generated_voice_paths_by_exercise_id = {
                "practice-id": {
                    "voice_audio_swedish": str(swedish_voice),
                    "voice_audio_english": str(english_voice),
                }
            }

            status = sketch._saved_video_voice_status(exercise_path)

            other_exercise_path = root / "Other.json"
            other_exercise_path.write_text(
                json.dumps(
                    {
                        "format": "floorball-exercise",
                        "firestore_exercise_id": "other-id",
                        "voice_audio_swedish": "",
                        "voice_audio_english": "",
                    }
                ),
                encoding="utf-8",
            )
            other_status = sketch._saved_video_voice_status(other_exercise_path)

        self.assertEqual(status, {"swedish": True, "english": True})
        self.assertEqual(other_status, {"swedish": False, "english": False})

    def test_saved_video_queue_is_alphabetical_without_firestore_suffix(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            exercise_directory = Path(temporary_directory)
            local_path = exercise_directory / "beta.json"
            local_path.write_text(
                json.dumps(
                    {
                        "format": "floorball-exercise",
                        "exercise_name": "Beta",
                    }
                ),
                encoding="utf-8",
            )
            firestore_path = exercise_directory / "firestore_alpha-id.json"
            firestore_path.write_text(
                json.dumps(
                    {
                        "format": "floorball-exercise",
                        "exercise_name": "Alpha",
                        "firestore_exercise_id": "alpha-id",
                    }
                ),
                encoding="utf-8",
            )
            sketch = FloorballSketch.__new__(FloorballSketch)
            sketch._firestore_exercises_cache = [
                (
                    "alpha-id",
                    {
                        "format": "floorball-exercise",
                        "exercise_name": "Alpha",
                    },
                ),
                (
                    "zulu-id",
                    {
                        "format": "floorball-exercise",
                        "exercise_name": "Zulu",
                    },
                ),
            ]

            with patch("floorball_sketch.EXERCISE_JSON_DIR", exercise_directory):
                paths, names = sketch._saved_video_queue_exercises()

        self.assertEqual(names, ["Alpha", "Beta", "Zulu"])
        self.assertEqual(
            paths,
            [
                firestore_path,
                local_path,
                exercise_directory / "firestore_zulu-id.json",
            ],
        )
        self.assertFalse(any("(Firestore)" in name for name in names))

    def test_video_queue_merges_firestore_voice_urls_into_local_copy(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            exercise_directory = Path(temporary_directory)
            exercise_path = exercise_directory / "Practice.json"
            exercise_path.write_text(
                json.dumps(
                    {
                        "format": "floorball-exercise",
                        "exercise_name": "Practice",
                        "firestore_exercise_id": "practice-id",
                        "voice_storage_urls": {},
                        "voice_storage_content_types": {},
                    }
                ),
                encoding="utf-8",
            )
            latest_url = (
                "https://firebasestorage.googleapis.com/v0/b/"
                "coacharn-5d339.firebasestorage.app/o/"
                "exercises%2Fpractice-id%2Fvoices%2Fvoice_audio_swedish"
                "?alt=media&token=latest"
            )
            sketch = FloorballSketch.__new__(FloorballSketch)
            sketch._firestore_exercises_cache = [
                (
                    "practice-id",
                    {
                        "format": "floorball-exercise",
                        "exercise_name": "Practice",
                        "voice_storage_urls": {
                            "voice_audio_swedish": latest_url,
                        },
                        "voice_storage_content_types": {
                            "voice_audio_swedish": "audio/mpeg",
                        },
                    },
                )
            ]

            with patch("floorball_sketch.EXERCISE_JSON_DIR", exercise_directory):
                paths, names = sketch._saved_video_queue_exercises()

            saved_exercise = json.loads(exercise_path.read_text(encoding="utf-8"))

        self.assertEqual(paths, [exercise_path])
        self.assertEqual(names, ["Practice"])
        self.assertEqual(
            saved_exercise["voice_storage_urls"]["voice_audio_swedish"],
            latest_url,
        )
        self.assertEqual(
            saved_exercise["voice_storage_content_types"]["voice_audio_swedish"],
            "audio/mpeg",
        )

    def test_video_queue_prefers_latest_firestore_voice_over_local_copy(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            exercise_directory = root / "exercise_json"
            exercise_directory.mkdir()
            voices_directory = root / "voices"
            voices_directory.mkdir()
            swedish_voice = voices_directory / "old-swedish.mp3"
            english_voice = voices_directory / "old-english.mp3"
            music_path = root / "music.mp3"
            for path in (swedish_voice, english_voice, music_path):
                path.touch()
            exercise_path = exercise_directory / "Practice.json"
            voice_urls = {
                field: (
                    "https://firebasestorage.googleapis.com/v0/b/"
                    "coacharn-5d339.firebasestorage.app/o/"
                    f"exercises%2Fpractice-id%2Fvoices%2F{field}"
                    "?alt=media&token=latest"
                )
                for field in ("voice_audio_swedish", "voice_audio_english")
            }
            exercise_path.write_text(
                json.dumps(
                    {
                        "format": "floorball-exercise",
                        "exercise_name": "Practice",
                        "firestore_exercise_id": "practice-id",
                        "players": [{}],
                        "queues": [],
                        "movements": [],
                        "voice_audio_swedish": str(swedish_voice),
                        "voice_audio_english": str(english_voice),
                        "voice_storage_urls": voice_urls,
                        "voice_storage_content_types": {
                            field: "audio/mpeg" for field in voice_urls
                        },
                        "music_audio": str(music_path),
                        "video_playback_speed": 1.0,
                    }
                ),
                encoding="utf-8",
            )
            sketch = FloorballSketch.__new__(FloorballSketch)
            sketch.voice_intro_var = types.SimpleNamespace(get=lambda: "")
            sketch.voice_audio_swedish_var = types.SimpleNamespace(get=lambda: "")
            sketch.voice_audio_english_var = types.SimpleNamespace(get=lambda: "")
            sketch.music_audio_var = types.SimpleNamespace(get=lambda: "")

            with patch("floorball_sketch.EXERCISE_JSON_DIR", exercise_directory):
                queue_item = sketch._prepare_video_queue_item(exercise_path)

        self.assertEqual(queue_item["voice_audio_swedish"], "")
        self.assertEqual(queue_item["voice_audio_english"], "")
        self.assertEqual(queue_item["voice_download_fields"], {
            "voice_audio_swedish": "voice_audio_swedish",
            "voice_audio_english": "voice_audio_english",
        })
        self.assertEqual(queue_item["music_audio"], str(music_path))

    def test_video_queue_uses_voice_files_generated_for_current_firestore_exercise(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            exercise_directory = root / "exercise_json"
            exercise_directory.mkdir()
            voice_directory = root / "voices"
            voice_directory.mkdir()
            swedish_voice = voice_directory / "new-swedish.mp3"
            english_voice = voice_directory / "new-english.mp3"
            music_path = root / "music.mp3"
            for path in (swedish_voice, english_voice, music_path):
                path.touch()
            exercise_path = exercise_directory / "Practice.json"
            voice_urls = {
                field: (
                    "https://firebasestorage.googleapis.com/v0/b/"
                    "coacharn-5d339.firebasestorage.app/o/"
                    f"exercises%2Fpractice-id%2Fvoices%2F{field}"
                    "?alt=media&token=old"
                )
                for field in ("voice_audio_swedish", "voice_audio_english")
            }
            exercise_path.write_text(
                json.dumps(
                    {
                        "format": "floorball-exercise",
                        "exercise_name": "Practice",
                        "firestore_exercise_id": "practice-id",
                        "players": [{}],
                        "queues": [],
                        "movements": [],
                        "voice_audio_swedish": "",
                        "voice_audio_english": "",
                        "voice_storage_urls": voice_urls,
                        "voice_storage_content_types": {
                            field: "audio/mpeg" for field in voice_urls
                        },
                        "music_audio": str(music_path),
                        "video_playback_speed": 1.0,
                    }
                ),
                encoding="utf-8",
            )
            sketch = FloorballSketch.__new__(FloorballSketch)
            sketch.voice_intro_var = types.SimpleNamespace(get=lambda: "")
            sketch.voice_audio_swedish_var = types.SimpleNamespace(get=lambda: "")
            sketch.voice_audio_english_var = types.SimpleNamespace(get=lambda: "")
            sketch.music_audio_var = types.SimpleNamespace(get=lambda: "")
            sketch._generated_voice_paths_by_exercise_id = {
                "practice-id": {
                    "voice_audio_swedish": str(swedish_voice),
                    "voice_audio_english": str(english_voice),
                }
            }

            with patch("floorball_sketch.EXERCISE_JSON_DIR", exercise_directory):
                queue_item = sketch._prepare_video_queue_item(exercise_path)

        self.assertEqual(queue_item["voice_audio_swedish"], str(swedish_voice))
        self.assertEqual(queue_item["voice_audio_english"], str(english_voice))
        self.assertEqual(queue_item["voice_download_fields"], {})
        self.assertEqual(queue_item["voice_storage_urls"], {})

    def test_legacy_exercise_json_is_migrated_without_overwriting_user_files(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            resources = root / "resources"
            application = root / "application"
            user_exercises = root / "user-data" / "exercise_json"
            for directory in (
                resources / "exercise_json",
                application / "exercise_json",
                user_exercises,
            ):
                directory.mkdir(parents=True)
            (resources / "exercise_json" / "old-resource.json").write_text(
                "resource",
                encoding="utf-8",
            )
            (application / "exercise_json" / "old-app.json").write_text(
                "app",
                encoding="utf-8",
            )
            existing_path = user_exercises / "existing.json"
            existing_path.write_text("newer user copy", encoding="utf-8")
            (application / "exercise_json" / "existing.json").write_text(
                "old installed copy",
                encoding="utf-8",
            )

            with patch("floorball_sketch.IS_FROZEN", True), patch(
                "floorball_sketch.RESOURCE_DIRECTORY",
                resources,
            ), patch(
                "floorball_sketch.APPLICATION_DIRECTORY",
                application,
            ), patch(
                "floorball_sketch.EXERCISE_JSON_DIR",
                user_exercises,
            ):
                migrated_count = _migrate_legacy_exercise_json()

            migrated_resource = user_exercises / "old-resource.json"
            migrated_app = user_exercises / "old-app.json"
            self.assertEqual(migrated_count, 2)
            self.assertEqual(
                migrated_resource.read_text(encoding="utf-8"),
                "resource",
            )
            self.assertEqual(migrated_app.read_text(encoding="utf-8"), "app")
            self.assertEqual(
                existing_path.read_text(encoding="utf-8"),
                "newer user copy",
            )

    def test_saved_exercise_completion_status_is_persisted(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            exercise_directory = Path(temporary_directory)
            exercise_path = exercise_directory / "Practice.json"
            exercise_path.write_text(
                json.dumps({"format": "floorball-exercise"}),
                encoding="utf-8",
            )
            sketch = FloorballSketch.__new__(FloorballSketch)
            sketch._loaded_exercise_json_path = exercise_path
            sketch.exercise_completed = False

            with patch("floorball_sketch.EXERCISE_JSON_DIR", exercise_directory):
                self.assertFalse(
                    sketch._saved_exercise_completion_status(exercise_path)
                )
                sketch._set_saved_exercise_completion(exercise_path, True)

            saved_exercise = json.loads(exercise_path.read_text(encoding="utf-8"))

        self.assertTrue(saved_exercise["exercise_completed"])
        self.assertTrue(sketch.exercise_completed)

    def test_saved_exercise_gif_area_is_persisted_and_loaded(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            exercise_directory = Path(temporary_directory)
            exercise_path = exercise_directory / "Practice.json"
            exercise_path.write_text(
                json.dumps({"format": "floorball-exercise"}),
                encoding="utf-8",
            )
            sketch = FloorballSketch.__new__(FloorballSketch)

            with patch("floorball_sketch.EXERCISE_JSON_DIR", exercise_directory):
                self.assertIsNone(sketch._saved_exercise_gif_area(exercise_path))
                sketch._set_saved_exercise_gif_area(
                    exercise_path,
                    ("top_right", "bottom_left"),
                )
                saved_area = sketch._saved_exercise_gif_area(exercise_path)

            saved_exercise = json.loads(exercise_path.read_text(encoding="utf-8"))

        self.assertEqual(saved_area, ("top_right", "bottom_left"))
        self.assertEqual(
            saved_exercise["gif_selected_quadrants"],
            ["top_right", "bottom_left"],
        )

    def test_current_gif_area_is_persisted_for_a_saved_exercise(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            exercise_directory = Path(temporary_directory)
            exercise_path = exercise_directory / "Practice.json"
            exercise_path.write_text(
                json.dumps({"format": "floorball-exercise"}),
                encoding="utf-8",
            )
            sketch = FloorballSketch.__new__(FloorballSketch)
            sketch._loaded_exercise_json_path = exercise_path
            sketch.gif_selected_quadrants = None
            sketch._mark_exercise_saved = Mock()

            with patch("floorball_sketch.EXERCISE_JSON_DIR", exercise_directory):
                sketch._set_current_gif_area(("bottom_right", "top_left"))
                saved_area = sketch._saved_exercise_gif_area(exercise_path)

            saved_exercise = json.loads(exercise_path.read_text(encoding="utf-8"))

        self.assertEqual(saved_area, ("top_left", "bottom_right"))
        self.assertEqual(sketch.gif_selected_quadrants, saved_area)
        self.assertEqual(
            saved_exercise["gif_selected_quadrants"],
            ["top_left", "bottom_right"],
        )
        sketch._mark_exercise_saved.assert_called_once_with()

    def test_video_queue_renders_gif_after_each_video_pair(self):
        queue_item = {
            "name": "Saved practice",
            "path": Path("Practice.json"),
            "firestore_exercise_id": "",
            "gif_selected_quadrants": ("top_right",),
        }
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch._rendering_video = True
        sketch._video_render_queue = [queue_item]
        sketch._video_render_queue_index = 0
        sketch._record_rendered_video_pair = Mock()
        sketch.status_var = Mock()
        sketch._launch_blender = Mock(
            side_effect=lambda **_kwargs: setattr(sketch, "_rendering_video", True)
        )

        sketch._video_queue_item_succeeded(
            (Path("Practice_swedish.mp4"), Path("Practice_english.mp4")),
            queue_item=queue_item,
        )

        sketch._record_rendered_video_pair.assert_called_once()
        sketch._launch_blender.assert_called_once_with(
            render_mode="gif",
            queue_item=queue_item,
            gif_selected_quadrants=("top_right",),
        )
        self.assertEqual(sketch._video_render_queue_index, 0)

    def test_render_log_reads_new_blender_output_without_repeating_lines(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            log_path = Path(temporary_directory) / "blender.log"
            log_path.write_text("frame 1\n", encoding="utf-8")
            sketch = FloorballSketch.__new__(FloorballSketch)
            sketch._render_log_path = log_path
            sketch._render_log_offset = 0
            sketch._render_log_lines = []

            sketch._read_render_log_file()
            with log_path.open("a", encoding="utf-8") as log_file:
                log_file.write("frame 2\n")
            sketch._read_render_log_file()

        self.assertEqual(
            sketch._render_log_lines,
            ["frame 1", "frame 2"],
        )

    def test_video_queue_advances_only_after_gif_succeeds(self):
        queue_item = {"name": "Saved practice"}
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch._video_render_queue = [queue_item]
        sketch._video_render_queue_index = 0
        sketch._video_queue_rendered = []
        sketch._video_queue_failures = []
        sketch._finish_video_render_queue = Mock()
        sketch.status_var = Mock()

        sketch._video_queue_gif_succeeded(
            Path("Practice_overview.gif"),
            queue_item,
        )

        self.assertEqual(sketch._video_render_queue_index, 1)
        self.assertEqual(queue_item["gif_path"], "Practice_overview.gif")
        self.assertEqual(
            sketch._video_queue_rendered,
            [{
                "name": "Saved practice",
                "outputs": ("Practice_overview.gif",),
            }],
        )
        sketch._finish_video_render_queue.assert_called_once()

    def test_video_render_failure_is_recorded_and_queue_continues(self):
        failed_item = {"name": "Broken exercise"}
        next_item = {"name": "Next exercise"}
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch._video_render_queue = [failed_item, next_item]
        sketch._video_render_queue_index = 0
        sketch._video_queue_failures = []
        sketch.status_var = Mock()
        sketch.root = Mock()
        sketch._stop_render_log = Mock()

        sketch._video_render_failed("Blender exited with code 1.", failed_item)

        self.assertEqual(sketch._video_render_queue_index, 1)
        self.assertEqual(
            sketch._video_queue_failures,
            [{
                "name": "Broken exercise",
                "stage": "Video render",
                "error": "Blender exited with code 1.",
                "partial_outputs": (),
            }],
        )
        sketch.root.after.assert_called_once_with(
            100,
            sketch._render_next_video_queue_item,
        )

    def test_gif_failure_reports_videos_already_rendered_and_continues(self):
        failed_item = {
            "name": "Partial exercise",
            "video_output_paths": (
                "Partial_swedish.mp4",
                "Partial_english.mp4",
            ),
        }
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch._video_render_queue = [failed_item, {"name": "Next exercise"}]
        sketch._video_render_queue_index = 0
        sketch._video_queue_failures = []
        sketch.status_var = Mock()
        sketch.root = Mock()
        sketch._stop_render_log = Mock()

        sketch._gif_render_failed("GIF generation failed.", failed_item)

        self.assertEqual(sketch._video_render_queue_index, 1)
        self.assertEqual(
            sketch._video_queue_failures,
            [{
                "name": "Partial exercise",
                "stage": "Overview GIF",
                "error": "GIF generation failed.",
                "partial_outputs": (
                    "Partial_swedish.mp4",
                    "Partial_english.mp4",
                ),
            }],
        )
        sketch.root.after.assert_called_once_with(
            100,
            sketch._render_next_video_queue_item,
        )

    def test_video_queue_summary_lists_rendered_outputs_and_failures(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch._video_render_queue = []
        sketch._video_queue_rendered = [{
            "name": "Completed exercise",
            "outputs": ("Completed_swedish.mp4", "Completed_overview.gif"),
        }]
        sketch._video_queue_failures = [{
            "name": "Broken exercise",
            "stage": "Preparation",
            "error": "Missing music.mp3",
            "partial_outputs": (),
        }]
        sketch.render_menu = Mock()
        sketch.custom_menu = Mock()
        sketch.root = Mock()
        sketch.status_var = Mock()
        sketch._update_firebase_upload_menu_state = Mock()

        with patch("floorball_sketch.messagebox.showinfo") as showinfo:
            sketch._finish_video_render_queue()

        summary = showinfo.call_args.args[1]
        self.assertIn("Completed exercise: Completed_swedish.mp4, Completed_overview.gif", summary)
        self.assertIn("Broken exercise (Preparation): Missing music.mp3", summary)
        self.assertIn("Rendered successfully (1)", summary)
        self.assertIn("Failed or skipped (1)", summary)

    def test_video_render_removes_only_the_working_blend_copy(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            template_path = Path(temporary_directory) / "template.blend"
            working_blend_path = Path(temporary_directory) / "template_Practice.blend"
            swedish_output_path = Path(temporary_directory) / "Practice_swedish.mp4"
            english_output_path = Path(temporary_directory) / "Practice_english.mp4"
            overview_image_path = Path(temporary_directory) / "full_exercise.png"
            template_path.touch()
            working_blend_path.touch()
            swedish_output_path.touch()
            english_output_path.touch()
            overview_image_path.touch()
            sketch = FloorballSketch.__new__(FloorballSketch)
            sketch.root = types.SimpleNamespace(after=Mock())
            sketch.status_var = types.SimpleNamespace(set=Mock())
            process = Mock()
            process.wait.return_value = 0

            with patch("builtins.print") as log_message:
                with patch(
                    "floorball_sketch._compose_exercise_video",
                    side_effect=(swedish_output_path, english_output_path),
                ) as compose_video:
                    sketch._finish_video_render(
                        process,
                        Path(temporary_directory),
                        "Practice",
                        "Övning",
                        "intro-voice.mp3",
                        "swedish-voice.mp3",
                        "english-voice.mp3",
                        "music.mp3",
                        [],
                        False,
                        working_blend_path=working_blend_path,
                    )

            self.assertTrue(template_path.is_file())
            self.assertFalse(working_blend_path.exists())
            self.assertEqual(compose_video.call_count, 2)
            self.assertEqual(
                [call.kwargs["output_language"] for call in compose_video.call_args_list],
                ["swedish", "english"],
            )
            self.assertEqual(
                [call.args[1] for call in compose_video.call_args_list],
                ["Övning", "Practice"],
            )
            self.assertEqual(
                [call.args[3] for call in compose_video.call_args_list],
                ["swedish-voice.mp3", "english-voice.mp3"],
            )
            output_paths = (swedish_output_path, english_output_path)
            log_message.assert_called_once_with(
                "Exercise videos completed: "
                f"{swedish_output_path}, {english_output_path}; "
                f"overview image: {overview_image_path}",
                flush=True,
            )
            sketch.root.after.assert_any_call(
                0,
                sketch._video_render_succeeded,
                output_paths,
                overview_image_path,
            )

    def test_quick_video_preview_runs_blender_viewport_on_a_template_copy(self):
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
            sketch.exercise_name_swedish_var = types.SimpleNamespace(get=lambda: "Övning")
            sketch.firestore_exercise_id_var = types.SimpleNamespace(
                get=lambda: "cloud-id"
            )
            sketch._loaded_exercise_json_path = None
            sketch.video_playback_speed_var = types.SimpleNamespace(get=lambda: "60")
            sketch.music_audio_var = types.SimpleNamespace(get=lambda: str(music_path))
            sketch.voice_intro_var = types.SimpleNamespace(get=lambda: "")
            sketch.voice_audio_var = types.SimpleNamespace(get=lambda: "")
            sketch.voice_audio_swedish_var = types.SimpleNamespace(get=lambda: "")
            sketch.voice_audio_english_var = types.SimpleNamespace(get=lambda: "")
            sketch.pause_intervals = []
            sketch._rescale_timeline_for_video_speed = lambda _speed: None
            sketch._write_exercise = Mock()
            sketch._find_blender_executable = lambda: Path(temporary_directory) / "blender.exe"
            sketch.render_menu = types.SimpleNamespace(entryconfigure=lambda *_args, **_kwargs: None)
            sketch.custom_menu = Mock()
            sketch.status_var = types.SimpleNamespace(set=lambda _value: None)
            fake_moviepy = types.ModuleType("moviepy")

            with patch.dict(sys.modules, {"moviepy": fake_moviepy}):
                with patch("floorball_sketch.BLENDER_TEMPLATE", blend_path):
                    with patch("floorball_sketch.RENDER_OUTPUT_DIRECTORY", render_root):
                        with patch("floorball_sketch.subprocess.Popen") as popen:
                            with patch("floorball_sketch.threading.Thread") as render_thread:
                                sketch._launch_blender(
                                    render_mode="video",
                                    fast_preview=True,
                                )

            command = popen.call_args.args[0]
            self.assertNotIn("--background", command)
            self.assertIn("--fast-preview", command)
            working_blend_path = Path(command[command.index("--python") - 1])
            self.assertEqual(working_blend_path.parent, blend_path.parent)
            self.assertTrue(working_blend_path.name.startswith("template_Practice_"))
            self.assertTrue(working_blend_path.is_file())
            self.assertEqual(blend_path.read_bytes(), b"untouched template")
            exercise_path = Path(sketch._write_exercise.call_args.args[0])
            self.assertEqual(exercise_path.parent, Path(popen.call_args.kwargs["cwd"]))
            self.assertEqual(exercise_path.name, "floorball_exercise.json")
            render_args = render_thread.call_args.kwargs["args"]
            self.assertEqual(render_args[12], exercise_path)
            self.assertEqual(render_args[14], "cloud-id")
            sketch.custom_menu.entryconfigure.assert_called_once_with(
                "Render saved Blender file...",
                state="disabled",
            )

    def test_overview_gif_runs_blender_in_background_with_gif_mode(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            blend_path = root / "template.blend"
            blend_path.write_bytes(b"untouched template")
            render_root = root / "renders"
            sketch = FloorballSketch.__new__(FloorballSketch)
            sketch.players = [{}]
            sketch.queues = []
            sketch._rendering_video = False
            sketch.exercise_name_var = types.SimpleNamespace(get=lambda: "Practice")
            sketch.exercise_name_swedish_var = types.SimpleNamespace(get=lambda: "")
            sketch.firestore_exercise_id_var = types.SimpleNamespace(get=lambda: "")
            sketch._loaded_exercise_json_path = None
            sketch.voice_intro_var = types.SimpleNamespace(get=lambda: "")
            sketch.voice_audio_swedish_var = types.SimpleNamespace(get=lambda: "")
            sketch.voice_audio_english_var = types.SimpleNamespace(get=lambda: "")
            sketch.music_audio_var = types.SimpleNamespace(get=lambda: "")
            sketch._write_exercise = Mock()
            sketch._find_blender_executable = lambda: root / "blender.exe"
            sketch.render_menu = Mock()
            sketch.custom_menu = Mock()
            sketch.status_var = Mock()

            with patch("floorball_sketch.BLENDER_TEMPLATE", blend_path):
                with patch("floorball_sketch.RENDER_OUTPUT_DIRECTORY", render_root):
                    with patch("floorball_sketch.subprocess.Popen") as popen:
                        with patch(
                            "floorball_sketch.threading.Thread"
                        ) as render_thread:
                            sketch._launch_blender(
                                render_mode="gif",
                                gif_selected_quadrants=("top_right",),
                            )

            command = popen.call_args.args[0]
            self.assertIn("--background", command)
            render_index = command.index("--render-mode")
            self.assertEqual(command[render_index + 1], "gif")
            self.assertNotIn("--video-speed", command)
            self.assertEqual(
                render_thread.call_args.kwargs["target"],
                sketch._finish_gif_render,
            )
            self.assertEqual(
                render_thread.call_args.kwargs["args"][-1],
                None,
            )
            self.assertEqual(
                render_thread.call_args.kwargs["args"][-2],
                ("top_right",),
            )
            sketch.render_menu.entryconfigure.assert_any_call(
                "Create overview GIF",
                state="disabled",
            )

    def test_open_in_blender_tracks_the_saved_blend_session(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            blend_path = root / "template.blend"
            blend_path.write_bytes(b"untouched template")
            session_root = root / "blender_sessions"
            sketch = FloorballSketch.__new__(FloorballSketch)
            sketch.players = [{}]
            sketch.queues = []
            sketch.exercise_name_var = types.SimpleNamespace(get=lambda: "Practice")
            sketch.exercise_name_swedish_var = types.SimpleNamespace(get=lambda: "")
            sketch.firestore_exercise_id_var = types.SimpleNamespace(get=lambda: "")
            sketch._loaded_exercise_json_path = None
            sketch.voice_intro_var = types.SimpleNamespace(get=lambda: "")
            sketch.voice_audio_swedish_var = types.SimpleNamespace(get=lambda: "")
            sketch.voice_audio_english_var = types.SimpleNamespace(get=lambda: "")
            sketch.music_audio_var = types.SimpleNamespace(get=lambda: "")
            sketch._write_exercise = Mock()
            sketch._find_blender_executable = lambda: root / "blender.exe"
            sketch.status_var = Mock()

            with patch("floorball_sketch.BLENDER_TEMPLATE", blend_path):
                with patch("floorball_sketch.BLENDER_SESSION_DIRECTORY", session_root):
                    with patch("floorball_sketch.subprocess.Popen"):
                        sketch._launch_blender()

            self.assertTrue(
                sketch._custom_blender_session[
                    "working_blend_path"
                ].name.startswith("template_Practice_")
            )
            self.assertEqual(
                sketch._custom_blender_session["working_blend_path"].parent,
                blend_path.parent,
            )
            self.assertEqual(
                sketch._custom_blender_session["render_directory"],
                sketch._custom_blender_session["working_directory"]
                / "custom_render",
            )
            self.assertEqual(
                sketch._custom_blender_session["working_directory"].parent,
                session_root,
            )
            self.assertFalse(
                (
                    sketch._custom_blender_session["working_directory"]
                    / "custom_render_context.json"
                ).exists()
            )

    def test_generate_images_runs_blender_in_background_on_a_template_copy(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            blend_path = Path(temporary_directory) / "template.blend"
            blend_path.write_bytes(b"untouched template")
            render_root = Path(temporary_directory) / "renders"
            sketch = FloorballSketch.__new__(FloorballSketch)
            sketch.players = [{}]
            sketch.queues = []
            sketch.exercise_name_var = types.SimpleNamespace(get=lambda: "Practice")
            sketch.exercise_name_swedish_var = types.SimpleNamespace(get=lambda: "Övning")
            sketch.voice_intro_var = types.SimpleNamespace(get=lambda: "")
            sketch.voice_audio_var = types.SimpleNamespace(get=lambda: "")
            sketch.voice_audio_swedish_var = types.SimpleNamespace(get=lambda: "")
            sketch.voice_audio_english_var = types.SimpleNamespace(get=lambda: "")
            sketch.music_audio_var = types.SimpleNamespace(get=lambda: "")
            sketch._write_exercise = Mock()
            sketch._find_blender_executable = lambda: Path(temporary_directory) / "blender.exe"
            sketch.status_var = types.SimpleNamespace(set=lambda _value: None)

            with patch("floorball_sketch.BLENDER_TEMPLATE", blend_path):
                with patch("floorball_sketch.RENDER_OUTPUT_DIRECTORY", render_root):
                    with patch("floorball_sketch.subprocess.Popen") as popen:
                        with patch("floorball_sketch.threading.Thread"):
                            sketch._launch_blender(
                                render_mode="images",
                                image_movement_selection=[None],
                            )

            command = popen.call_args.args[0]
            self.assertEqual(command[1], "--background")
            self.assertIn("--render-mode", command)
            self.assertEqual(command[command.index("--render-mode") + 1], "images")
            working_blend_path = Path(command[2])
            self.assertTrue(working_blend_path.is_file())
            self.assertEqual(blend_path.read_bytes(), b"untouched template")
            exercise_path = Path(sketch._write_exercise.call_args.args[0])
            self.assertEqual(exercise_path.parent, Path(popen.call_args.kwargs["cwd"]))
            self.assertEqual(
                sketch._write_exercise.call_args.kwargs["image_movement_selection"],
                [None],
            )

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
        output_language=None,
    ):
        render_directory = Path(temporary_directory)
        logo_path = render_directory / "logo.png"
        logo_path.touch()
        if fast_preview:
            for camera_name in ("overview", "action"):
                frame_directory = render_directory / f"viewport_{camera_name}_frames"
                frame_directory.mkdir()
                (frame_directory / f"{camera_name}0001.jpg").touch()
        else:
            (render_directory / "overview.mp4").touch()
            (render_directory / "action.mp4").touch()

        audio_durations = {
            "intro.wav": 3.0,
            "voice.wav": 35.0,
            "music.mp3": 6.0,
        }
        video_durations = {"overview": 12.0, "action": 18.0}
        captured = {
            "video_order": (),
            "video_durations": (),
            "audio_tracks": (),
            "sequence_fps": (),
            "video_reads": [],
        }

        def image_clip(path):
            name = Path(path).name if isinstance(path, (str, Path)) else str(path)
            return FakeClip(0.0, name)

        def video_clip(path):
            captured["video_reads"].append(Path(path).name)
            camera_name = Path(path).stem
            return FakeClip(video_durations[camera_name], Path(path).name)

        def image_sequence_clip(image_paths, fps):
            image_paths = tuple(image_paths)
            frame_directory_name = Path(image_paths[0]).parent.name
            camera_name = frame_directory_name.removeprefix("viewport_").removesuffix(
                "_frames"
            )
            captured["sequence_fps"] += (fps,)
            return FakeClip(
                video_durations[camera_name],
                f"viewport_{camera_name}_frames",
                fps=fps,
            )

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
        fake_moviepy.ImageSequenceClip = image_sequence_clip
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
                            output_language=output_language,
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
            (3.0, 12.0, 18.0, 5.0),
        )
        self.assertEqual(captured["sequence_fps"], (3.0, 3.0))
        self.assertEqual(captured["video_reads"], [])
        self.assertEqual(captured["final_clip"].write_fps, 3.0)

    def test_language_video_uses_a_language_specific_filename(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            output_path, _captured = self._render(
                temporary_directory,
                output_language="swedish",
            )

        self.assertEqual(output_path.name, "Practice_swedish.mp4")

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
