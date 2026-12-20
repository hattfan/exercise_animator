import ctypes
import json
import math
import os
import threading
from datetime import datetime
from copy import copy, deepcopy
from pathlib import Path
import shutil
import subprocess
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

from PIL import Image, ImageDraw, ImageFont, ImageTk
from tkfontawesome import icon_to_image

from app_paths import (
    get_application_directory,
    IS_FROZEN,
    RESOURCE_DIRECTORY,
    get_user_data_directory,
)
from firebase_client import FIREBASE_SERVICE_ACCOUNT_PATH, FIREBASE_STORAGE_BUCKET
from app_updater import (
    download_release_installer,
    get_latest_release,
    record_update_check,
    update_check_is_due,
)
from firebase_voice_storage import (
    download_voice_files,
    is_valid_voice_download_url,
)
from local_ai import (
    DEFAULT_OLLAMA_MODEL,
    build_movement_plan,
    request_full_exercise_suggestion,
    request_movement_suggestion,
    translate_to_english,
)
from elevenlabs_client import (
    DEFAULT_VOICE_NAME,
    find_default_voice,
    generate_speech_with_pause,
    get_api_key,
    list_voices,
)
from ollama_service import ensure_ollama_server


APP_TITLE = "Floorball Exercise Sketch"
RINK_WIDTH_M = 29.77
RINK_HEIGHT_M = 14.95
CANVAS_REFERENCE_WIDTH = 700.0
CANVAS_REFERENCE_HEIGHT = 350.0
FRAME_RATE = 24
GIF_FRAME_RATE = 8
GIF_COURT_QUADRANTS = (
    "top_left",
    "top_right",
    "bottom_left",
    "bottom_right",
)
GIF_HALF_COURT_OVERLAP = 0.05
VIDEO_TEXT_SIZE_MULTIPLIER = 1.5
AUDIO_PREVIEW_MIXER_BUFFER = 2048
LABEL_INTRO_DURATION_SECONDS = 3.0
FAST_PREVIEW_FRAME_STEP = 8
FULL_RINK_RUN_SECONDS = 8
MOVEMENT_TIME_MULTIPLIER = 1.5
TIMELINE_SCALE_VERSION = 3
BALL_SPEED_MULTIPLIER = 2.0
PASS_STILL_ANTICIPATION_FRAMES = 12
BALL_TO_SPACE = "BALL_TO_SPACE"
BALL_PICKUP = "BALL_PICKUP"
GOALIE_SIDE_STEP = "GOALIE_SIDE_STEP"
LOCOMOTION_MOVE_TYPES = ("RUN", "BACKRUN", "DRIBBLE", GOALIE_SIDE_STEP)
BALL_MOVE_TYPES = ("PASS", "DRIBBLE", "SHOT", "STEAL", BALL_TO_SPACE)
STEAL_MOVEMENT_ONLY = "Movement only"
RUN_ACTION_ANTICIPATION_FRAMES = 13
GOALIE_SAVE_DISTANCE_M = 1.5
GOALIE_SAVE_END_DELAY_FRAMES = 14
QUEUE_ICON_SCALE = 1.15
MARGIN = 32
USER_DATA_DIRECTORY = get_user_data_directory()
APPLICATION_DIRECTORY = get_application_directory()
APP_VERSION = (RESOURCE_DIRECTORY / "app_version.txt").read_text(
    encoding="ascii"
).strip()
DEFAULT_BACKGROUND = RESOURCE_DIRECTORY / "tom.jpg"
EXERCISE_JSON_DIR = USER_DATA_DIRECTORY / "exercise_json"
BLENDER_TEMPLATE = RESOURCE_DIRECTORY / "template.blend"
RENDER_OUTPUT_DIRECTORY = USER_DATA_DIRECTORY / "renders"
VOICE_OUTPUT_DIRECTORY = USER_DATA_DIRECTORY / "voices"
BLENDER_SESSION_DIRECTORY = USER_DATA_DIRECTORY / "blender_sessions"
COACHEN_LOGO = RESOURCE_DIRECTORY / "Coachen_logo_green_white.png"
DEFAULT_MUSIC = RESOURCE_DIRECTORY / "music.mp3"
INTRO_DURATION_SECONDS = 3.0
OUTRO_DURATION_SECONDS = 5.0


def _migrate_legacy_exercise_json():
    if not IS_FROZEN:
        return 0

    legacy_directories = {
        (RESOURCE_DIRECTORY / "exercise_json").resolve(),
        (APPLICATION_DIRECTORY / "exercise_json").resolve(),
    }
    legacy_files = [
        path
        for directory in legacy_directories
        if directory != EXERCISE_JSON_DIR.resolve() and directory.is_dir()
        for path in directory.glob("*.json")
        if path.is_file()
    ]
    if not legacy_files:
        return 0

    EXERCISE_JSON_DIR.mkdir(parents=True, exist_ok=True)
    migrated_count = 0
    for source_path in legacy_files:
        destination_path = EXERCISE_JSON_DIR / source_path.name
        if destination_path.exists():
            continue
        shutil.copy2(source_path, destination_path)
        migrated_count += 1
    return migrated_count


GOAL_PLACEMENT_LABELS = {
    "None": "none",
    "2 goals (standard)": "both",
    "Left goal": "left",
    "Right goal": "right",
}
GOAL_PLACEMENT_VALUES = {value: label for label, value in GOAL_PLACEMENT_LABELS.items()}
GOAL_SKETCH_POSITIONS = {"left": (0.1, 0.5), "right": (0.9, 0.5)}
GOAL_SKETCH_DEPTH_SCALE = 0.5
CONE_LINE_PLAYABLE_BOUNDS = (0.02, 0.09, 0.98, 0.91)
STANDARD_GOALKEEPER_POSITIONS = {
    "R": (0.13, 0.5, 0.0),
    "B": (0.87, 0.5, 180.0),
}
PLAYER_TEAM_COLORS = {
    "R": "#d94a4a",
    "B": "#4d8fe0",
    "Y": "#e0b400",
}
PLAYER_TEAM_NAMES = {"R": "red", "B": "blue", "Y": "yellow"}


def cone_line_positions(
    start,
    pointer,
    span_fraction,
    count,
    bounds=(0.0, 0.0, 1.0, 1.0),
):
    left, bottom, right, top = bounds
    width, height = right - left, top - bottom
    start = (
        max(0.0, min(1.0, (start[0] - left) / width)),
        max(0.0, min(1.0, (start[1] - bottom) / height)),
    )
    pointer = (
        max(0.0, min(1.0, (pointer[0] - left) / width)),
        max(0.0, min(1.0, (pointer[1] - bottom) / height)),
    )
    dx = (pointer[0] - start[0]) * RINK_WIDTH_M
    dy = (pointer[1] - start[1]) * RINK_HEIGHT_M
    if max(abs(dx), abs(dy)) < 0.1:
        return []

    horizontal = abs(dx) >= abs(dy)
    axis_delta = dx if horizontal else dy
    direction = 1 if axis_delta > 0 else -1
    axis_start = start[0] if horizontal else start[1]
    axis_span = min(span_fraction, 1.0)
    if direction > 0:
        axis_start = max(0.0, min(1.0 - axis_span, axis_start))
    else:
        axis_start = max(axis_span, min(1.0, axis_start))
    axis_end = axis_start + direction * axis_span
    perpendicular = start[1] if horizontal else start[0]
    perpendicular = max(0.0, min(1.0, perpendicular))

    positions = []
    for index in range(count):
        fraction = index / (count - 1) if count > 1 else 0.5
        axis_position = axis_start + (axis_end - axis_start) * fraction
        local_position = (
            (axis_position, perpendicular)
            if horizontal
            else (perpendicular, axis_position)
        )
        positions.append((
            left + local_position[0] * width,
            bottom + local_position[1] * height,
        ))
    return positions


def _active_data_directory():
    return USER_DATA_DIRECTORY if IS_FROZEN else Path(__file__).resolve().parent


def _resolve_audio_path(audio_path):
    if not audio_path:
        return ""
    path = Path(audio_path).expanduser()
    if path.is_absolute():
        return str(path)
    if path.parts and path.parts[0].casefold() == "voices":
        return str((VOICE_OUTPUT_DIRECTORY.parent / path).resolve())
    if path.is_file():
        return str(path.resolve())
    data_directory = _active_data_directory()
    for directory in (data_directory, RESOURCE_DIRECTORY):
        candidate = directory / path
        if candidate.is_file():
            return str(candidate.resolve())
    return str((data_directory / path).resolve())


def _portable_audio_path(audio_path):
    if not audio_path:
        return ""
    resolved_path = Path(_resolve_audio_path(audio_path)).resolve()
    try:
        relative_path = resolved_path.relative_to(VOICE_OUTPUT_DIRECTORY.resolve())
    except ValueError:
        return str(audio_path)
    return "./voices/" + relative_path.as_posix()


def _portable_video_path(video_path):
    if not video_path:
        return ""
    resolved_path = Path(video_path).expanduser().resolve()
    try:
        relative_path = resolved_path.relative_to(_active_data_directory().resolve())
    except ValueError:
        return str(resolved_path)
    return "./" + relative_path.as_posix()


def _resolve_video_path(video_path):
    if not video_path:
        return ""
    path = Path(video_path).expanduser()
    if path.is_absolute():
        return str(path.resolve())
    data_directory = _active_data_directory()
    for directory in (data_directory, RESOURCE_DIRECTORY):
        candidate = directory / path
        if candidate.is_file():
            return str(candidate.resolve())
    return str((data_directory / path).resolve())


def _exercise_file_stem(exercise_name):
    file_stem = "".join(
        character if character.isalnum() or character in " _-" else "_"
        for character in exercise_name
    ).strip(" _-")
    file_stem = file_stem or "Floorball exercise"
    if file_stem.upper() in {
        "CON", "PRN", "AUX", "NUL",
        *(f"COM{number}" for number in range(1, 10)),
        *(f"LPT{number}" for number in range(1, 10)),
    }:
        file_stem += "_exercise"
    return file_stem


def _write_rendered_video_paths(path, output_paths, exercise_data=None):
    path = Path(path)
    if len(output_paths) != 2:
        raise ValueError("Both Swedish and English exercise videos are required.")

    if path.is_file():
        with path.open("r", encoding="utf-8") as exercise_file:
            data = json.load(exercise_file)
        if (
            not isinstance(data, dict)
            or data.get("format") != "floorball-exercise"
        ):
            raise ValueError(f"'{path.name}' is not a valid saved exercise.")
    elif exercise_data is not None:
        data = deepcopy(exercise_data)
        if not isinstance(data, dict) or data.get("format") != "floorball-exercise":
            raise ValueError("The render snapshot is not a valid saved exercise.")
        path.parent.mkdir(parents=True, exist_ok=True)
    else:
        raise FileNotFoundError(f"Exercise JSON file was not found:\n{path}")

    data["video_path_swedish"] = _portable_video_path(output_paths[0])
    data["video_path_english"] = _portable_video_path(output_paths[1])
    temporary_path = path.with_name(path.name + ".tmp")
    try:
        with temporary_path.open("w", encoding="utf-8") as exercise_file:
            json.dump(data, exercise_file, ensure_ascii=False, indent=2)
        os.replace(temporary_path, path)
    finally:
        if temporary_path.exists():
            temporary_path.unlink()
    return data


def _create_video_card(output_path, exercise_name=None):
    width, height = 1920, 1080
    background = Image.new("RGB", (width, height), (0, 0, 0))
    logo = Image.open(COACHEN_LOGO).convert("RGBA")
    alpha_bounds = logo.getchannel("A").getbbox()
    if alpha_bounds:
        logo = logo.crop(alpha_bounds)
    logo.thumbnail((int(width * 0.68), int(height * 0.28)), Image.Resampling.LANCZOS)

    logo_x = (width - logo.width) // 2
    logo_y = 250 if exercise_name else (height - logo.height) // 2
    background.paste(logo, (logo_x, logo_y), logo)

    if exercise_name:
        draw = ImageDraw.Draw(background)
        divider_y = logo_y + logo.height + 70
        draw.rounded_rectangle(
            (width * 0.43, divider_y, width * 0.57, divider_y + 7),
            radius=3,
            fill=(88, 207, 101),
        )

        font_path = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "segoeui.ttf"
        font_size = 72
        font = ImageFont.truetype(str(font_path), font_size) if font_path.is_file() else ImageFont.load_default()
        max_text_width = int(width * 0.78)
        words = exercise_name.split()
        lines = []
        current_line = ""
        for word in words:
            candidate = f"{current_line} {word}".strip()
            if current_line and draw.textbbox((0, 0), candidate, font=font)[2] > max_text_width:
                lines.append(current_line)
                current_line = word
            else:
                current_line = candidate
        if current_line:
            lines.append(current_line)

        while any(draw.textbbox((0, 0), line, font=font)[2] > max_text_width for line in lines) and font_size > 36:
            font_size -= 4
            font = ImageFont.truetype(str(font_path), font_size) if font_path.is_file() else ImageFont.load_default()
        draw.multiline_text(
            (width // 2, divider_y + 55),
            "\n".join(lines),
            font=font,
            fill=(255, 255, 255),
            anchor="ma",
            align="center",
            spacing=18,
        )
    background.save(output_path)


def _create_video_intro(output_path, exercise_name):
    _create_video_card(output_path, exercise_name)


def _compose_english_exercise_text(english_name, narration):
    narration = narration.strip()
    lines = narration.splitlines()
    if lines and lines[0].strip().casefold().startswith(
        ("exercise name:", "exercise:")
    ):
        narration = "\n".join(lines[1:]).strip()
    if not english_name.strip():
        return narration
    title = f"Exercise name: {english_name.strip()}."
    return f"{title}\n\n{narration}" if narration else title


def _english_exercise_name_from_text(text):
    first_line = text.strip().splitlines()[0] if text.strip() else ""
    if not first_line.casefold().startswith(("exercise name:", "exercise:")):
        return ""
    return first_line.partition(":")[2].strip().rstrip(".")


def _english_narration_from_text(text):
    lines = text.strip().splitlines()
    if lines and lines[0].strip().casefold().startswith(
        ("exercise name:", "exercise:")
    ):
        return "\n".join(lines[1:]).strip()
    return text.strip()


def _create_video_outro(output_path):
    _create_video_card(output_path)


def _insert_video_pauses(video_clip, pause_intervals, moviepy):
    pause_events = sorted(
        pause_intervals,
        key=lambda pause: (pause["frame"], pause["duration_seconds"]),
    )
    if not pause_events:
        return video_clip

    segments = []
    cursor = 0.0
    for pause in pause_events:
        pause_time = min(
            video_clip.duration,
            max(0.0, (int(pause["frame"]) - 1) / FRAME_RATE),
        )
        if pause_time > cursor:
            segments.append(video_clip.subclipped(cursor, pause_time))
        frame_time = min(
            pause_time,
            max(0.0, video_clip.duration - 1 / FRAME_RATE),
        )
        frozen_frame = moviepy.ImageClip(
            video_clip.get_frame(frame_time)
        ).with_duration(float(pause["duration_seconds"]))
        segments.append(frozen_frame)
        cursor = pause_time

    if cursor < video_clip.duration:
        segments.append(video_clip.subclipped(cursor, video_clip.duration))
    return moviepy.concatenate_videoclips(segments, method="compose")


def _image_region_bounds(selection):
    """Return a generated-image crop as left, top, right, bottom fractions."""
    selection = selection or {}
    region = selection.get("court_region", "full")
    if region == "full":
        return 0.0, 0.0, 1.0, 1.0
    if region == "left_half":
        return 0.0, 0.0, 0.5, 1.0
    if region == "quarter":
        quadrants = {
            "top_left": (0.0, 0.0, 0.5, 0.5),
            "top_right": (0.5, 0.0, 1.0, 0.5),
            "bottom_left": (0.0, 0.5, 0.5, 1.0),
            "bottom_right": (0.5, 0.5, 1.0, 1.0),
        }
        quadrant = selection.get("court_quadrant", "bottom_left")
        if quadrant in quadrants:
            return quadrants[quadrant]
    raise ValueError("Invalid image court region selection.")


def _gif_court_crop_bounds(selected_quadrants=None):
    if selected_quadrants is None:
        selected_quadrants = GIF_COURT_QUADRANTS
    if not isinstance(selected_quadrants, (list, tuple, set, frozenset)):
        raise ValueError("Invalid GIF court quadrant selection.")
    selected_quadrants = set(selected_quadrants)
    if not selected_quadrants or not selected_quadrants.issubset(
        GIF_COURT_QUADRANTS
    ):
        raise ValueError("Select at least one valid court quadrant for the GIF.")

    quadrant_bounds = [
        _image_region_bounds({
            "court_region": "quarter",
            "court_quadrant": quadrant,
        })
        for quadrant in GIF_COURT_QUADRANTS
        if quadrant in selected_quadrants
    ]
    bounds = (
        min(bounds[0] for bounds in quadrant_bounds),
        min(bounds[1] for bounds in quadrant_bounds),
        max(bounds[2] for bounds in quadrant_bounds),
        max(bounds[3] for bounds in quadrant_bounds),
    )
    if selected_quadrants == {"top_left", "bottom_left"}:
        return (
            bounds[0],
            bounds[1],
            min(1.0, bounds[2] + GIF_HALF_COURT_OVERLAP),
            bounds[3],
        )
    if selected_quadrants == {"top_right", "bottom_right"}:
        return (
            max(0.0, bounds[0] - GIF_HALF_COURT_OVERLAP),
            bounds[1],
            bounds[2],
            bounds[3],
        )
    return bounds


def _crop_generated_image(image_path, selection):
    bounds = _image_region_bounds(selection)
    if bounds == (0.0, 0.0, 1.0, 1.0):
        return
    with Image.open(image_path) as image:
        width, height = image.size
        left, top, right, bottom = bounds
        crop = image.crop((
            round(left * width),
            round(top * height),
            round(right * width),
            round(bottom * height),
        ))
        image_format = image.format or "PNG"
    crop.save(image_path, format=image_format)


def _movement_arrow_orders_completed_by_frame(movements, frame):
    player_orders = set()
    ball_orders = set()
    for move in movements:
        if move["type"] == "ROTATE" or int(move["end_frame"]) > frame:
            continue
        order = int(move["order"])
        if move["type"] not in ("PASS", "SHOT", BALL_TO_SPACE, BALL_PICKUP):
            player_orders.add(order)
        if move["type"] in BALL_MOVE_TYPES:
            ball_orders.add(order)
    return player_orders, ball_orders


def _create_overview_gif(frame_directory, output_path, selected_quadrants=None):
    frame_directory = Path(frame_directory)
    output_path = Path(output_path)
    crop_bounds = _gif_court_crop_bounds(selected_quadrants)
    frame_paths = sorted(
        frame_directory.glob("overview_*.png"),
        key=lambda path: int(path.stem.rsplit("_", 1)[1]),
    )
    if not frame_paths:
        raise FileNotFoundError(
            f"Blender did not create overview GIF frames in {frame_directory}."
        )

    import imageio_ffmpeg

    manifest_path = frame_directory / "overview_frames.ffconcat"
    manifest_lines = ["ffconcat version 1.0"]
    frame_duration = 1.0 / GIF_FRAME_RATE
    for frame_path in frame_paths:
        manifest_frame_name = frame_path.name
        if crop_bounds != (0.0, 0.0, 1.0, 1.0):
            with Image.open(frame_path) as frame:
                width, height = frame.size
                left, top, right, bottom = crop_bounds
                cropped_frame = frame.crop((
                    round(left * width),
                    round(top * height),
                    round(right * width),
                    round(bottom * height),
                ))
                manifest_frame_name = f"gif_{frame_path.name}"
                cropped_frame.save(
                    frame_directory / manifest_frame_name,
                    format="PNG",
                )
        manifest_lines.extend(
            (
                f"file '{manifest_frame_name}'",
                f"duration {frame_duration:.9f}",
            )
        )
    manifest_path.write_text(
        "\n".join(manifest_lines) + "\n",
        encoding="ascii",
    )

    palette_filter = (
        "[0:v]split[frames][palette_src];"
        "[palette_src]palettegen=max_colors=128:stats_mode=diff[palette];"
        "[frames][palette]paletteuse=dither=none"
    )
    command = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(manifest_path),
        "-filter_complex",
        palette_filter,
        "-fps_mode",
        "vfr",
        "-loop",
        "0",
        str(output_path),
    ]
    try:
        result = subprocess.run(
            command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    finally:
        manifest_path.unlink(missing_ok=True)
    if result.returncode:
        error_detail = result.stderr.strip()
        raise RuntimeError(
            f"FFmpeg exited with code {result.returncode}."
            + (f"\n{error_detail}" if error_detail else "")
        )
    return output_path


def _compose_exercise_video(
    render_directory,
    exercise_name,
    voice_intro,
    voice_audio,
    music_audio,
    pause_intervals=(),
    fast_preview=False,
    output_language=None,
):
    import moviepy
    from moviepy import (
        AudioFileClip,
        CompositeAudioClip,
        ImageClip,
        ImageSequenceClip,
        VideoFileClip,
        concatenate_videoclips,
    )

    output_directory = Path(render_directory)
    logo_path = COACHEN_LOGO
    if not logo_path.is_file():
        raise FileNotFoundError(f"Could not find the Coachen logo: {logo_path}")

    intro_image_path = output_directory / "intro.png"
    outro_image_path = output_directory / "outro.png"
    _create_video_intro(intro_image_path, exercise_name)
    _create_video_outro(outro_image_path)
    overview_path = output_directory / "overview.mp4"
    action_path = output_directory / "action.mp4"

    video_sources = []
    audio_sources = []
    final_video = None
    audio_mix = None
    try:
        if fast_preview:
            preview_fps = FRAME_RATE / FAST_PREVIEW_FRAME_STEP
            frame_sequences = []
            for camera_name in ("overview", "action"):
                frame_directory = output_directory / f"viewport_{camera_name}_frames"
                frame_paths = sorted(frame_directory.glob(f"{camera_name}*.jpg"))
                if not frame_paths:
                    raise FileNotFoundError(
                        f"Blender did not create viewport frame images in "
                        f"{frame_directory}"
                    )
                frame_sequences.append(
                    ImageSequenceClip(
                        [str(frame_path) for frame_path in frame_paths],
                        fps=preview_fps,
                    )
                )
                video_sources.append(frame_sequences[-1])
            overview_source, action_source = frame_sequences
        else:
            for video_path in (overview_path, action_path):
                if not video_path.is_file():
                    raise FileNotFoundError(
                        "Blender did not create the expected camera video: "
                        f"{video_path}"
                    )
            overview_source = VideoFileClip(str(overview_path)).without_audio()
            action_source = VideoFileClip(str(action_path)).without_audio()
            video_sources.extend((overview_source, action_source))
        overview = overview_source
        action = action_source
        overview_with_pauses = _insert_video_pauses(overview, pause_intervals, moviepy)
        if overview_with_pauses is not overview:
            overview = overview_with_pauses
            video_sources.append(overview)
        body_duration = overview.duration + action.duration

        intro_voice_clip = AudioFileClip(voice_intro) if voice_intro else None
        narration_clip = AudioFileClip(voice_audio) if voice_audio else None
        music_clip = AudioFileClip(music_audio) if music_audio else None
        audio_sources.extend(
            clip for clip in (intro_voice_clip, narration_clip, music_clip) if clip is not None
        )
        intro_voice_duration = (
            float(intro_voice_clip.duration) if intro_voice_clip is not None else 0.0
        )
        narration_duration = (
            float(narration_clip.duration) if narration_clip is not None else 0.0
        )
        intro_duration = INTRO_DURATION_SECONDS
        narration_start = max(intro_duration, intro_voice_duration)
        music_start = (
            narration_start + narration_duration
            if narration_duration > 0
            else intro_voice_duration
        )
        if intro_voice_duration <= 0 and narration_duration <= 0:
            music_start = 0.0
        outro_duration = max(
            OUTRO_DURATION_SECONDS,
            music_start + OUTRO_DURATION_SECONDS - intro_duration - body_duration,
        )

        intro = ImageClip(str(intro_image_path)).with_duration(intro_duration)
        outro = ImageClip(str(outro_image_path)).with_duration(outro_duration)
        video_clips = [intro, overview, action, outro]
        video_sources.extend((intro, outro))
        final_video = concatenate_videoclips(
            video_clips,
            method="compose",
        )
        audio_tracks = []
        if intro_voice_duration > 0:
            audio_tracks.append(
                intro_voice_clip.subclipped(0, intro_voice_duration)
            )
        if narration_duration > 0:
            audio_tracks.append(
                narration_clip.subclipped(0, narration_duration).with_start(narration_start)
            )

        remaining_duration = final_video.duration - music_start
        if remaining_duration > 1 / FRAME_RATE:
            if music_clip is None:
                raise FileNotFoundError(
                    "Select a music file to play after the voice-over and fill the remaining video."
                )
            if music_clip.duration <= 0:
                raise ValueError("The selected music file has no audio.")
            elapsed = 0.0
            while elapsed < remaining_duration:
                segment_duration = min(float(music_clip.duration), remaining_duration - elapsed)
                audio_tracks.append(
                    music_clip.subclipped(0, segment_duration).with_start(music_start + elapsed)
                )
                elapsed += segment_duration

        if audio_tracks:
            audio_mix = CompositeAudioClip(audio_tracks).with_duration(final_video.duration)
            final_video = final_video.with_audio(audio_mix)

        safe_name = "".join(
            character if character.isalnum() or character in "-_ " else "_"
            for character in exercise_name
        ).strip().replace(" ", "_")
        suffix = "_preview" if fast_preview else ""
        if output_language:
            suffix = f"_{output_language}{suffix}"
        output_path = output_directory / f"{safe_name or 'exercise'}{suffix}.mp4"
        final_video.write_videofile(
            str(output_path),
            fps=FRAME_RATE / FAST_PREVIEW_FRAME_STEP if fast_preview else FRAME_RATE,
            codec="libx264",
            audio_codec="aac",
            logger=None,
        )
        return output_path
    finally:
        if final_video is not None:
            final_video.close()
        if audio_mix is not None:
            audio_mix.close()
        for clip in reversed(audio_sources):
            clip.close()
        for clip in reversed(video_sources):
            clip.close()


def upgrade_exercise_timeline(exercise):
    source_version = int(exercise.get("version", 1))
    if source_version >= TIMELINE_SCALE_VERSION:
        return

    scale = MOVEMENT_TIME_MULTIPLIER if source_version < 2 else MOVEMENT_TIME_MULTIPLIER / 2

    def scale_frame(frame):
        return 1 + round((int(frame) - 1) * scale)

    for player in exercise.get("players", []):
        if not isinstance(player, dict) or not isinstance(player.get("keyframes", []), list):
            continue
        for keyframe in player.get("keyframes", []):
            if not isinstance(keyframe, dict) or "frame" not in keyframe:
                continue
            keyframe["frame"] = scale_frame(keyframe["frame"])
    for ball in exercise.get("balls", []):
        if isinstance(ball, dict) and "start_frame" in ball:
            ball["start_frame"] = scale_frame(ball["start_frame"])
    for move in exercise.get("movements", []):
        if not isinstance(move, dict) or "start_frame" not in move or "end_frame" not in move:
            continue
        move["start_frame"] = scale_frame(move["start_frame"])
        move["end_frame"] = scale_frame(move["end_frame"])
    for overlay in exercise.get("video_text_overlays", []):
        if not isinstance(overlay, dict):
            continue
        if "start_frame" in overlay:
            overlay["start_frame"] = scale_frame(overlay["start_frame"])
        if "end_frame" in overlay:
            overlay["end_frame"] = scale_frame(overlay["end_frame"])
    exercise["version"] = TIMELINE_SCALE_VERSION


def _shift_exercise_activity(exercise, frame_offset):
    if frame_offset <= 0:
        return
    for player in exercise.get("players", []):
        for keyframe in player.get("keyframes", []):
            keyframe["frame"] += frame_offset
    for move in exercise.get("movements", []):
        move["start_frame"] += frame_offset
        move["end_frame"] += frame_offset
    for ball in exercise.get("balls") or []:
        if "start_frame" in ball:
            ball["start_frame"] += frame_offset
    for interval in exercise.get("label_intervals", []):
        interval["start_frame"] += frame_offset
        interval["end_frame"] += frame_offset
    for overlay in exercise.get("video_text_overlays", []):
        overlay["start_frame"] += frame_offset
        overlay["end_frame"] += frame_offset
    for pause in exercise.get("pause_intervals", []):
        pause["frame"] += frame_offset


def _is_valid_video_text_overlay(overlay):
    if (
        not isinstance(overlay, dict)
        or not isinstance(overlay.get("text"), str)
        or not overlay["text"].strip()
    ):
        return False

    has_position = "x" in overlay or "y" in overlay
    if has_position:
        if not all(
            isinstance(overlay.get(key), (int, float))
            and not isinstance(overlay.get(key), bool)
            and 0.0 <= overlay[key] <= 1.0
            for key in ("x", "y")
        ):
            return False
    elif overlay.get("quadrant") not in (
        "top_left",
        "top_right",
        "bottom_left",
        "bottom_right",
    ):
        return False

    font_size = overlay.get("font_size", 100)
    if (
        isinstance(font_size, bool)
        or not isinstance(font_size, (int, float))
        or not 25 <= font_size <= 300
    ):
        return False

    start_frame = overlay.get("start_frame")
    end_frame = overlay.get("end_frame")
    return (
        isinstance(start_frame, int)
        and not isinstance(start_frame, bool)
        and start_frame >= 1
        and isinstance(end_frame, int)
        and not isinstance(end_frame, bool)
        and end_frame > start_frame
    )


def _timeline_overlap_intervals(events):
    changes = {}
    for event in events:
        start = int(event["start"])
        end = max(start + 1, int(event["end"]))
        changes[start] = changes.get(start, 0) + 1
        changes[end] = changes.get(end, 0) - 1

    intervals = []
    active = 0
    overlap_start = None
    for frame, change in sorted(changes.items()):
        previous_active = active
        active += change
        if previous_active < 2 <= active:
            overlap_start = frame
        elif previous_active >= 2 > active:
            intervals.append((overlap_start, frame))
            overlap_start = None
    return intervals


def infer_ball_assignments(moves):
    balls = []
    owners = {}
    pending_transfers = []
    transfer_index = 0
    for move in sorted(moves, key=lambda item: (item["start_frame"], item["order"])):
        start = int(move["start_frame"])
        pending_transfers.sort(key=lambda transfer: (transfer[0], transfer[1]))
        while pending_transfers and pending_transfers[0][0] <= start:
            frame, order, ball_id, receiver, _ = pending_transfers.pop(0)
            owners[ball_id] = (receiver, frame, order)
        if move["type"] == BALL_PICKUP:
            ball_id = move.get("ball_id")
            state = owners.get(ball_id)
            if (
                not isinstance(ball_id, str)
                or not isinstance(move.get("player"), str)
                or not move["player"]
                or state is None
                or state[0] is not None
                or state[1] > start
            ):
                raise ValueError(
                    f"Loose ball {ball_id or '?'} is not available at frame {start}."
                )
            owners[ball_id] = (move["player"], start, int(move["order"]))
            continue
        if move["type"] not in BALL_MOVE_TYPES:
            continue
        if move["type"] == "STEAL" and move.get("transfer_ball") is False:
            continue
        owner_player = (
            move.get("target_player")
            if move["type"] == "STEAL"
            else move["player"]
        )
        requested_ball_id = (
            move.get("ball_id")
            if move["type"] in ("STEAL", BALL_TO_SPACE)
            else None
        )
        candidates = [
            (acquired, index, ball_id)
            for index, (ball_id, (player, acquired, _)) in enumerate(owners.items())
            if (
                move["type"] == BALL_TO_SPACE
                and (
                    ball_id == requested_ball_id
                    if requested_ball_id is not None
                    else player == owner_player
                )
                or move["type"] != BALL_TO_SPACE
                and player == owner_player
                and (
                    requested_ball_id is None
                    or ball_id == requested_ball_id
                )
            )
            and acquired <= start
        ]
        if not candidates:
            incoming_index = next(
                (
                    index for index, transfer in enumerate(pending_transfers)
                    if transfer[3] == owner_player
                    and (
                        transfer[4] != "STEAL"
                        or transfer[0] <= start
                    )
                    and (
                        requested_ball_id is None
                        or transfer[2] == requested_ball_id
                    )
                ),
                None,
            )
            if incoming_index is not None:
                frame, order, ball_id, receiver, _ = pending_transfers.pop(
                    incoming_index
                )
                owners[ball_id] = (receiver, start, order)
                candidates = [(start, order, ball_id)]
        if candidates:
            ball_id = max(candidates)[2]
        else:
            if requested_ball_id is not None and requested_ball_id in owners:
                continue
            ball_id = requested_ball_id or f"Ball{len(balls) + 1}"
            ball_record = {
                "id": ball_id,
                "player": owner_player,
                "start_frame": start,
            }
            if move["type"] == BALL_TO_SPACE:
                ball_record["player"] = None
                ball_record["position"] = list(move["points"][0])
            balls.append(ball_record)
            owners[ball_id] = (owner_player, start, len(owners))
        if move["type"] == "PASS":
            transfer_index += 1
            duration = max(1, int(move["end_frame"]) - start)
            travel_duration = max(1, round(duration / BALL_SPEED_MULTIPLIER))
            pending_transfers.append((
                start + travel_duration,
                int(move["order"]) * 10000 + transfer_index,
                ball_id,
                move.get("receiver"),
                "PASS",
            ))
        elif move["type"] == "STEAL":
            transfer_index += 1
            pending_transfers.append((
                steal_transfer_frame(move),
                int(move["order"]) * 10000 + transfer_index,
                ball_id,
                move["player"],
                "STEAL",
            ))
            owners[ball_id] = (None, start, int(move["order"]))
        elif move["type"] == BALL_TO_SPACE:
            owners[ball_id] = (None, start, len(owners))
        elif move["type"] == "SHOT":
            owners[ball_id] = (None, start, len(owners))
    return balls


def steal_transfer_frame(move):
    start = int(move["start_frame"])
    end = max(start + 1, int(move["end_frame"]))
    return start + max(1, round((end - start) / 2))


class FloorballSketch:
    def __init__(self, root):
        self.root = root
        self.root.title(f"{APP_TITLE} - v{APP_VERSION}")
        self.root.geometry("1120x760")
        self.players = []
        self.queues = []
        self.equipment = []
        self.balls = []
        self.moves = []
        self.label_intervals = []
        self.video_text_overlays = []
        self.label_intro_duration_seconds = LABEL_INTRO_DURATION_SECONDS
        self.label_intro_delay_applied = True
        self.pause_intervals = []
        self.undo_stack = []
        self.redo_stack = []
        self.background_path = DEFAULT_BACKGROUND
        self.background_source = Image.open(self.background_path).convert("RGB")
        self.background_photo = None
        self.background_size = None
        self.mode = "select"
        self._pending_video_text = None
        self.next_player = {"R": 1, "B": 1, "Y": 1}
        self.next_unnumbered = {"R": 1, "B": 1, "Y": 1}
        self.next_goalkeeper = {"R": 1, "B": 1}
        self.next_coach = 1
        self.next_queue = {"R": 1, "B": 1}
        self.next_equipment = 1
        self.next_ball = 1
        self.selected_player = None
        self.selected_queue = None
        self.selected_equipment_id = None
        self.current_stroke = []
        self._placing_player = None
        self._placement_start = None
        self.path_style = tk.StringVar(value="Smooth")
        self.player_number_var = tk.StringVar(value="")
        self.frame_var = tk.IntVar(value=1)
        self.start_move_at_playhead_var = tk.BooleanVar(value=False)
        self.show_movement_numbers_var = tk.BooleanVar(value=True)
        self.timeline_canvas = None
        self.timeline_zoom = 4
        self.timeline_horizontal_scroll = None
        self.timeline_vertical_scroll = None
        self._timeline_label_scroll_x = 0.0
        self._timeline_header_scroll_y = 0.0
        self._timeline_audio_duration_cache = {}
        self.view_zoom = 1.0
        self.view_pan_x = 0.0
        self.view_pan_y = 0.0
        self.view_pan_drag = None
        self.view_zoom_var = tk.StringVar(value="100%")
        self.timeline_drag = None
        self.timeline_marquee = None
        self.timeline_ripple_var = tk.BooleanVar(value=False)
        self.timeline_ruler_only_seek_var = tk.BooleanVar(value=True)
        self.selected_timeline_move = None
        self.selected_timeline_moves = []
        self.selected_timeline_ball = None
        self.selected_timeline_label_interval = None
        self.selected_timeline_text_overlay = None
        self.selected_timeline_pause = None
        self.timeline_speed_var = tk.DoubleVar(value=1.0)
        self._timeline_video_speed = 60.0
        self.playing = False
        self.play_after_id = None
        self._playback_pause_index = 0
        self._playback_pause_remaining = 0
        self._playback_pause_elapsed = 0
        self._playback_pause_seek_index = None
        self.sound_preview_enabled = True
        self._audio_preview_backend = None
        self._audio_preview_path = None
        self._audio_preview_start_seconds = 0.0
        self._audio_preview_paused = False
        self._suppress_audio_frame_sync = False
        self._button_icon_images = {}
        self.preview_ball = None
        self.current_move_type = tk.StringVar(value="RUN")
        self.shot_outcome_var = tk.StringVar(value="Goal")
        self.receiver_var = tk.StringVar(value="—")
        self.pass_to_area_selected = False
        self.steal_ball_var = tk.StringVar(value=STEAL_MOVEMENT_ONLY)
        self.move_ball_var = tk.StringVar(value="")
        self.direct_pass_var = tk.BooleanVar(value=False)
        self.flip_pass_var = tk.BooleanVar(value=False)
        self.order_var = tk.IntVar(value=1)
        self.exercise_name_var = tk.StringVar(value="Floorball exercise")
        self.exercise_name_swedish_var = tk.StringVar(value="")
        self.exercise_name_english_var = tk.StringVar(value="")
        self.firestore_exercise_id_var = tk.StringVar(value="")
        self.exercise_video_paths = {"swedish": "", "english": ""}
        self._loaded_exercise_json_path = None
        self.exercise_completed = False
        self.gif_selected_quadrants = None
        self._latest_render_firestore_id = ""
        self._firebase_uploading = False
        self._firestore_exercise_saving = False
        self._firestore_exercises_cache = None
        self._firestore_exercises_cache_error = None
        self._firestore_exercises_loading = False
        self._firestore_exercises_pending_changes = {}
        self._generated_voice_paths_by_exercise_id = {}
        self.goal_placement_var = tk.StringVar(value="None")
        self.goal_positions = deepcopy(GOAL_SKETCH_POSITIONS)
        self.goal_rotations = {"left": 0.0, "right": 0.0}
        self.goal_rotation_var = tk.StringVar(value="0")
        self.selected_goal = None
        self.voice_audio_var = tk.StringVar(value="")
        self.voice_audio_swedish_var = tk.StringVar(value="")
        self.voice_audio_english_var = tk.StringVar(value="")
        self.voice_intro_var = tk.StringVar(value="")
        self.voice_audio_text_source = ""
        self.voice_audio_text_english = ""
        self.voice_intro_text_source = ""
        self.voice_intro_text_english = ""
        self.video_playback_speed_var = tk.StringVar(value="60")
        self.music_audio_var = tk.StringVar(
            value=str(DEFAULT_MUSIC) if DEFAULT_MUSIC.is_file() else ""
        )
        self._rendering_video = False
        self._custom_blender_session = None
        self._video_render_queue = []
        self._video_render_queue_index = 0
        self._video_queue_blender = None
        self._video_queue_open_pending = False
        self._render_log_lines = []
        self._render_log_path = None
        self._render_log_offset = 0
        self._render_log_active = False
        self._render_log_after_id = None
        self._render_log_window = None
        self._render_log_text = None
        self.status_var = tk.StringVar(value="Select or place players, then draw a movement path.")
        self._update_check_in_progress = False
        self._update_download_in_progress = False
        self._update_check_cache_path = USER_DATA_DIRECTORY / "update_check.txt"
        self._update_progress_window = None
        self._update_progress_bar = None
        self._update_progress_label = None
        self._update_progress_log = None
        self._legacy_exercise_migration_error = None
        try:
            self._legacy_exercise_migration_count = _migrate_legacy_exercise_json()
        except OSError as error:
            self._legacy_exercise_migration_error = str(error)

        self._apply_dark_theme()
        self._build_ui()
        self.root.bind("<Map>", self._apply_dark_titlebar, add="+")
        if self._legacy_exercise_migration_error:
            migration_error = self._legacy_exercise_migration_error
            self.root.after_idle(
                lambda: messagebox.showwarning(
                    APP_TITLE,
                    "Could not import saved exercises from the previous "
                    f"installation:\n{migration_error}",
                    parent=self.root,
                )
            )
        elif self._legacy_exercise_migration_count:
            self.status_var.set(
                f"Restored {self._legacy_exercise_migration_count} saved "
                "exercise(s) from the previous installation."
            )
        self._update_firebase_upload_menu_state()
        self._shortcut_toast_generation = 0
        self.shortcut_toast_label = tk.Label(
            self.root,
            bg="#303640",
            fg="#f2f4f8",
            padx=14,
            pady=9,
            font=("Segoe UI", 10, "bold"),
            highlightthickness=1,
            highlightbackground="#566273",
        )
        self._bind_canvas()
        self._keyboard_bindtag = "FloorballKeyboardShortcuts"
        self.root.bind_class(
            self._keyboard_bindtag,
            "<KeyPress-space>",
            self._space_playback,
        )
        self.root.bind_class(
            self._keyboard_bindtag,
            "<Control-p>",
            self._toggle_start_move_at_playhead,
        )
        shortcut_bindings = (
            ("<Control-h>", self._hide_arrows_shortcut),
            ("<Control-H>", self._hide_arrows_shortcut),
            ("<Control-u>", self._unhide_arrows_shortcut),
            ("<Control-U>", self._unhide_arrows_shortcut),
            ("<Control-y>", self._redo),
            ("<Control-Y>", self._redo),
        )
        for sequence, callback in shortcut_bindings:
            self.root.bind_class(self._keyboard_bindtag, sequence, callback)
        self._install_keyboard_bindtag(self.root)
        self.root.bind_all("<Escape>", self._cancel_redraw)
        self.root.bind_all("<Control-z>", self._undo)
        self.root.bind_all("<Control-Z>", self._undo)
        self.root.bind_all("<Control-p>", self._toggle_start_move_at_playhead)
        for sequence, callback in shortcut_bindings:
            self.root.bind_all(sequence, callback)
        self.frame_var.trace_add("write", self._frame_changed)
        self.voice_audio_var.trace_add("write", self._voice_audio_changed)
        self.voice_audio_swedish_var.trace_add(
            "write",
            self._language_audio_paths_changed,
        )
        self.voice_audio_english_var.trace_add(
            "write",
            self._language_audio_paths_changed,
        )
        self._update_sound_preview_button()
        self._update_play_button()
        self._draw()
        self._mark_exercise_saved()
        self.root.bind_all("<Map>", self._decorate_mapped_button, add="+")
        self.root.after_idle(self._decorate_existing_buttons)
        self.root.after_idle(self._start_firestore_exercises_load)
        self._start_ollama_server()
        self.root.after(3000, self._check_for_updates)

    def _schedule_update_callback(self, callback, *args):
        try:
            self.root.after(0, callback, *args)
        except tk.TclError:
            pass

    def _check_for_updates(self, manual=False):
        if not IS_FROZEN:
            if manual:
                messagebox.showinfo(
                    APP_TITLE,
                    "Update checks are available in the installed app.",
                    parent=self.root,
                )
            return
        if self._update_check_in_progress or self._update_download_in_progress:
            return
        if not manual and not update_check_is_due(self._update_check_cache_path):
            return

        self._update_check_in_progress = True

        def worker():
            try:
                release = get_latest_release(APP_VERSION)
                record_update_check(self._update_check_cache_path)
                error = None
            except (OSError, RuntimeError, ValueError) as exception:
                release = None
                error = str(exception)
            self._schedule_update_callback(
                self._update_check_completed,
                release,
                error,
                manual,
            )

        threading.Thread(target=worker, daemon=True).start()

    def _update_check_completed(self, release, error, manual):
        self._update_check_in_progress = False
        if error is not None:
            self._update_ball_to_space_control()
            self.status_var.set(f"Update check failed: {error}")
            if manual:
                messagebox.showwarning(APP_TITLE, error, parent=self.root)
            return
        if release is None:
            if manual:
                messagebox.showinfo(
                    APP_TITLE,
                    f"You are using the latest version ({APP_VERSION}).",
                    parent=self.root,
                )
            return

        size_mb = release.size / (1024 * 1024)
        should_update = messagebox.askyesno(
            APP_TITLE,
            f"Version {release.version} is available "
            f"({size_mb:.0f} MB).\n\n"
            "Download and install it now? The app will close to run the installer. "
            "Save your exercise first.",
            parent=self.root,
        )
        if should_update:
            self._download_update(release)

    def _download_update(self, release):
        if self._update_download_in_progress:
            return
        self._update_download_in_progress = True
        self.status_var.set(f"Downloading update {release.version}...")
        self._open_update_progress_window(release)
        last_reported_percent = [-1]

        def report_progress(downloaded, total):
            percent = min(100, downloaded * 100 // total)
            if percent == last_reported_percent[0] or (
                percent % 5 != 0 and percent != 100
            ):
                return
            last_reported_percent[0] = percent
            self._schedule_update_callback(
                self._show_update_download_progress,
                release.version,
                percent,
                downloaded,
                total,
            )

        def worker():
            try:
                installer_path = download_release_installer(
                    release,
                    progress_callback=report_progress,
                )
                error = None
            except (OSError, RuntimeError, ValueError) as exception:
                installer_path = None
                error = str(exception)
            self._schedule_update_callback(
                self._update_download_completed,
                release,
                installer_path,
                error,
            )

        threading.Thread(target=worker, daemon=True).start()

    def _open_update_progress_window(self, release):
        window = tk.Toplevel(self.root)
        window.title("Updating Exercise Animator")
        window.transient(self.root)
        window.geometry("500x310")
        window.minsize(420, 260)
        self._update_progress_window = window

        content = ttk.Frame(window, padding=12)
        content.pack(fill="both", expand=True)
        ttk.Label(
            content,
            text=f"Current version: {APP_VERSION}    New version: {release.version}",
        ).pack(anchor="w", pady=(0, 10))

        self._update_progress_label = tk.StringVar(value="Starting download...")
        ttk.Label(
            content,
            textvariable=self._update_progress_label,
        ).pack(anchor="w", pady=(0, 6))
        self._update_progress_bar = ttk.Progressbar(
            content,
            mode="determinate",
            maximum=100,
            value=0,
        )
        self._update_progress_bar.pack(fill="x", pady=(0, 10))

        log_frame = ttk.Frame(content)
        log_frame.pack(fill="both", expand=True)
        self._update_progress_log = tk.Text(
            log_frame,
            height=8,
            state="disabled",
            wrap="word",
            background="#171b21",
            foreground="#dce4ee",
            insertbackground="#ffffff",
            font=("Consolas", 9),
            borderwidth=0,
            padx=8,
            pady=6,
        )
        self._update_progress_log.pack(side="left", fill="both", expand=True)
        scrollbar = ttk.Scrollbar(
            log_frame,
            orient="vertical",
            command=self._update_progress_log.yview,
        )
        scrollbar.pack(side="right", fill="y")
        self._update_progress_log.configure(yscrollcommand=scrollbar.set)
        window.protocol("WM_DELETE_WINDOW", self._close_update_progress_window)
        self._append_update_progress_log(
            f"Downloading the installer for version {release.version}."
        )

    def _close_update_progress_window(self):
        window = self._update_progress_window
        self._update_progress_window = None
        self._update_progress_bar = None
        self._update_progress_label = None
        self._update_progress_log = None
        if window is not None:
            try:
                if window.winfo_exists():
                    window.destroy()
            except tk.TclError:
                pass

    def _append_update_progress_log(self, message):
        log_widget = self._update_progress_log
        if log_widget is None:
            return
        try:
            if not log_widget.winfo_exists():
                return
            log_widget.configure(state="normal")
            log_widget.insert("end", f"{datetime.now():%H:%M:%S}  {message}\n")
            log_widget.see("end")
            log_widget.configure(state="disabled")
        except tk.TclError:
            pass

    def _show_update_download_progress(self, version, percent, downloaded, total):
        self.status_var.set(f"Downloading update {version}: {percent}%")
        downloaded_mb = downloaded / (1024 * 1024)
        total_mb = total / (1024 * 1024)
        progress_message = (
            f"{percent}% downloaded ({downloaded_mb:.1f} MB / {total_mb:.1f} MB)"
        )
        if self._update_progress_label is not None:
            self._update_progress_label.set(progress_message)
        if self._update_progress_bar is not None:
            self._update_progress_bar.configure(value=percent)
        self._append_update_progress_log(progress_message)

    def _update_download_completed(self, release, installer_path, error):
        self._update_download_in_progress = False
        if error is not None:
            self.status_var.set(f"Update download failed: {error}")
            if self._update_progress_label is not None:
                self._update_progress_label.set("Download failed.")
            self._append_update_progress_log(f"Download failed: {error}")
            messagebox.showerror(APP_TITLE, error, parent=self.root)
            return
        if self._update_progress_label is not None:
            self._update_progress_label.set("Download verified. Starting installer...")
        self._append_update_progress_log(
            f"Version {release.version} downloaded and verified; starting installer."
        )
        self.root.update_idletasks()
        try:
            subprocess.Popen([str(installer_path)], close_fds=True)
        except OSError as exception:
            self.status_var.set(f"Could not launch the installer: {exception}")
            if self._update_progress_label is not None:
                self._update_progress_label.set("Could not start the installer.")
            self._append_update_progress_log(
                f"Could not launch the installer: {exception}"
            )
            messagebox.showerror(APP_TITLE, str(exception), parent=self.root)
            return
        self.status_var.set(
            f"Starting installer for version {release.version}..."
        )
        self.root.destroy()

    def _start_ollama_server(self):
        def worker():
            try:
                started = ensure_ollama_server()
                error = None
            except (OSError, RuntimeError) as exception:
                started = False
                error = str(exception)
            self.root.after(
                0,
                self._ollama_start_completed,
                started,
                error,
            )

        threading.Thread(target=worker, daemon=True).start()

    def _ollama_start_completed(self, started, error):
        if error is not None:
            self.status_var.set(f"Ollama did not start: {error}")
        elif started:
            self.status_var.set("Ollama started; local AI is available.")
        else:
            self.status_var.set("Ollama is already running; local AI is available.")

    @staticmethod
    def _button_icon_name(text):
        text = " ".join(str(text).lower().split())
        if "play" in text:
            return "play"
        if "stop" in text:
            return "stop"
        if "pause" in text:
            return "pause"
        if any(word in text for word in ("sound", "audio", "music")):
            return "volume-high"
        if any(word in text for word in ("delete", "remove", "clear")):
            return "trash-can"
        if any(word in text for word in ("undo", "back")):
            return "arrow-rotate-left"
        if "repeat" in text or "redo" in text:
            return "repeat"
        if any(word in text for word in ("export", "video", "render")):
            return "film"
        if any(word in text for word in ("save", "download")):
            return "floppy-disk"
        if any(word in text for word in ("load", "open", "import")):
            return "folder-open"
        if any(word in text for word in ("apply", "confirm", "done")):
            return "check"
        if any(word in text for word in ("reset", "new")):
            return "arrow-rotate-left"
        if "zoom" in text or text in ("+", "-", "−"):
            return (
                "magnifying-glass-minus"
                if "-" in text or "−" in text
                else "magnifying-glass-plus"
            )
        if any(word in text for word in ("hide", "show", "visibility")):
            return "eye"
        if "select" in text:
            return "arrow-pointer"
        if any(word in text for word in ("goalkeeper", "goalie")):
            return "bullseye"
        if "coach" in text:
            return "chalkboard-user"
        if "queue" in text:
            return "people-group"
        if "ball" in text:
            return "futbol"
        if any(word in text for word in ("red", "blue", "unnumbered")) and "add" in text:
            return "person"
        if any(word in text for word in ("label", "tag")):
            return "tag"
        if any(word in text for word in ("run", "move", "path", "dribble")):
            return "person-running"
        if any(word in text for word in ("cone", "equipment")):
            return "toolbox"
        if "add" in text or "insert" in text:
            return "plus"
        return "gear"

    def _set_button_icon(self, widget, name, color="#c8d7e8"):
        if widget is None:
            return
        key = (name, color)
        icon = self._button_icon_images.get(key)
        if icon is None:
            icon = icon_to_image(name, fill=color, scale_to_width=16)
            self._button_icon_images[key] = icon
        widget.configure(image=icon, compound="left")

    def _decorate_button(self, widget):
        if not isinstance(widget, ttk.Button):
            return
        if widget.cget("image"):
            return
        text = widget.cget("text")
        name = self._button_icon_name(text)
        color = "#c8d7e8"
        if "red" in text.lower():
            color = "#f08c83"
        elif "blue" in text.lower():
            color = "#82b5f4"
        elif "yellow" in text.lower():
            color = "#e9c477"
        elif any(word in text.lower() for word in ("delete", "remove")):
            color = "#f08c83"
        elif any(word in text.lower() for word in ("play", "apply", "done")):
            color = "#8fdda6"
        self._set_button_icon(widget, name, color)

    def _decorate_mapped_button(self, event):
        self._decorate_button(event.widget)

    def _decorate_existing_buttons(self):
        def decorate_children(parent):
            for child in parent.winfo_children():
                self._decorate_button(child)
                decorate_children(child)

        decorate_children(self.root)

    def _apply_dark_theme(self):
        self.root.configure(background="#20242b")
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(".", background="#20242b", foreground="#e7eaf0", fieldbackground="#303640")
        style.configure("TFrame", background="#20242b")
        style.configure("TLabel", background="#20242b", foreground="#e7eaf0")
        style.configure(
            "TLabelframe",
            background="#20242b",
            bordercolor="#4a5360",
        )
        style.configure(
            "TLabelframe.Label",
            background="#20242b",
            foreground="#e7eaf0",
        )
        style.configure(
            "Queue.Treeview",
            background="#252b34",
            fieldbackground="#252b34",
            foreground="#edf2f8",
            bordercolor="#4a5360",
            rowheight=27,
            font=("Segoe UI", 9),
        )
        style.map(
            "Queue.Treeview",
            background=[("selected", "#3478bd")],
            foreground=[("selected", "#ffffff")],
        )
        style.configure(
            "Queue.Treeview.Heading",
            background="#303640",
            foreground="#f2f4f8",
            bordercolor="#4a5360",
            relief="flat",
            font=("Segoe UI", 9, "bold"),
        )
        style.map(
            "Queue.Treeview.Heading",
            background=[("active", "#465365")],
            foreground=[("active", "#ffffff")],
        )
        style.configure(
            "Queue.RequirementReady.TLabel",
            background="#20242b",
            foreground="#73d99a",
            font=("Segoe UI", 9, "bold"),
        )
        style.configure(
            "Queue.RequirementPending.TLabel",
            background="#20242b",
            foreground="#f17b84",
            font=("Segoe UI", 9, "bold"),
        )
        style.configure(
            "TButton",
            background="#343d4a",
            foreground="#edf2f8",
            bordercolor="#465263",
            lightcolor="#465263",
            darkcolor="#252b34",
            borderwidth=1,
            relief="flat",
            focusthickness=2,
            focuscolor="#78a9f5",
            padding=(13, 8),
            font=("Segoe UI", 9, "bold"),
        )
        style.map(
            "TButton",
            background=[
                ("disabled", "#2b3039"),
                ("pressed", "#29313c"),
                ("selected", "#405a78"),
                ("active", "#465365"),
            ],
            foreground=[("disabled", "#8993a1")],
            bordercolor=[("selected", "#7095bf"), ("active", "#5b6a7e")],
            relief=[("pressed", "sunken")],
        )
        style.configure(
            "Primary.TButton",
            background="#3478bd",
            foreground="#ffffff",
            bordercolor="#4b91d3",
            lightcolor="#4b91d3",
            darkcolor="#22578d",
            borderwidth=1,
            padding=(15, 8),
            font=("Segoe UI", 9, "bold"),
        )
        style.map(
            "Primary.TButton",
            background=[
                ("disabled", "#344454"),
                ("pressed", "#285f97"),
                ("selected", "#28649f"),
                ("active", "#438bd0"),
            ],
            foreground=[("disabled", "#8993a1")],
            bordercolor=[("selected", "#79b3e9"), ("active", "#65a2dc")],
        )
        style.configure(
            "Tool.TButton",
            background="#2b313a",
            foreground="#dce3ec",
            bordercolor="#3c4653",
            lightcolor="#3c4653",
            darkcolor="#20252d",
            borderwidth=1,
            padding=(12, 7),
            font=("Segoe UI", 9, "bold"),
        )
        style.configure("Compact.Tool.TButton", padding=(6, 3))
        style.map(
            "Tool.TButton",
            background=[
                ("disabled", "#272c34"),
                ("pressed", "#222831"),
                ("selected", "#394e68"),
                ("active", "#39424e"),
            ],
            foreground=[("disabled", "#8993a1")],
            bordercolor=[("selected", "#647f9f"), ("active", "#536172")],
        )
        style.configure(
            "Danger.TButton",
            background="#382d33",
            foreground="#f0c7cb",
            bordercolor="#594047",
            lightcolor="#594047",
            darkcolor="#292227",
            borderwidth=1,
            padding=(12, 7),
            font=("Segoe UI", 9, "bold"),
        )
        style.map(
            "Danger.TButton",
            background=[("disabled", "#2d292e"), ("pressed", "#38242a"), ("active", "#51353d")],
            foreground=[("disabled", "#8993a1"), ("active", "#ffe4e6")],
            bordercolor=[("active", "#80515d")],
        )
        style.configure(
            "Dark.TCheckbutton",
            background="#20242b",
            foreground="#e7eaf0",
            indicatorcolor="#303640",
        )
        style.map(
            "Dark.TCheckbutton",
            background=[("active", "#303640")],
            foreground=[("disabled", "#8993a1"), ("active", "#ffffff")],
            indicatorcolor=[("selected", "#3478bd"), ("active", "#465365")],
        )
        style.configure(
            "Dark.TRadiobutton",
            background="#20242b",
            foreground="#e7eaf0",
            indicatorcolor="#303640",
        )
        style.map(
            "Dark.TRadiobutton",
            background=[("active", "#303640")],
            foreground=[("disabled", "#8993a1"), ("active", "#ffffff")],
            indicatorcolor=[("selected", "#3478bd"), ("active", "#465365")],
        )
        style.configure(
            "TCombobox",
            background="#303640",
            foreground="#f2f4f8",
            fieldbackground="#303640",
            arrowcolor="#e7eaf0",
            bordercolor="#4a5360",
            lightcolor="#4a5360",
            darkcolor="#252b34",
        )
        style.map(
            "TCombobox",
            background=[
                ("disabled", "#272c33"),
                ("pressed", "#3a414c"),
                ("active", "#465365"),
            ],
            fieldbackground=[
                ("disabled", "#272c33"),
                ("readonly", "#303640"),
                ("!disabled", "#303640"),
            ],
            foreground=[
                ("disabled", "#8993a1"),
                ("readonly", "#f2f4f8"),
                ("!disabled", "#f2f4f8"),
            ],
            arrowcolor=[("disabled", "#8993a1"), ("active", "#ffffff")],
            selectbackground=[("readonly", "#536b88")],
            selectforeground=[("readonly", "#ffffff")],
        )
        style.configure("TSpinbox", background="#303640", foreground="#f2f4f8",
                        fieldbackground="#303640", arrowcolor="#e7eaf0", bordercolor="#4a5360")
        style.configure("TSeparator", background="#454d58")
        style.configure(
            "TScrollbar",
            background="#343d4a",
            troughcolor="#20242b",
            bordercolor="#20242b",
            arrowcolor="#e7eaf0",
            relief="flat",
        )
        style.configure("Menubar.TFrame", background="#20242b")
        style.configure(
            "Menubar.TMenubutton",
            background="#20242b",
            foreground="#e7eaf0",
            padding=(10, 5),
            relief="flat",
        )
        style.map(
            "Menubar.TMenubutton",
            background=[("pressed", "#303640"), ("active", "#465365")],
            foreground=[("active", "#ffffff")],
        )
        self.root.option_add("*TCombobox*Listbox.background", "#303640")
        self.root.option_add("*TCombobox*Listbox.foreground", "#f2f4f8")
        self.root.option_add("*TCombobox*Listbox.selectBackground", "#536b88")
        self.root.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")
        self.root.option_add("*Listbox.background", "#303640")
        self.root.option_add("*Listbox.foreground", "#f2f4f8")
        self.root.option_add("*Listbox.selectBackground", "#536b88")
        self.root.option_add("*Listbox.selectForeground", "#ffffff")
        self.root.option_add("*Text.background", "#303640")
        self.root.option_add("*Text.foreground", "#f2f4f8")
        self.root.option_add("*Text.insertBackground", "#f2f4f8")
        self.root.option_add("*Text.selectBackground", "#536b88")
        self.root.option_add("*Text.selectForeground", "#ffffff")
        self.root.option_add("*Text.highlightBackground", "#4a5360")
        self.root.option_add("*Text.highlightColor", "#78a9f5")
        self.root.option_add("*Text.relief", "flat")

    def _apply_dark_titlebar(self, _event=None):
        if os.name != "nt":
            return

        try:
            widget_handle = self.root.winfo_id()
            user32 = ctypes.WinDLL("user32")
            dwm_api = ctypes.WinDLL("dwmapi")
        except (AttributeError, OSError, tk.TclError) as error:
            print(f"Could not enable the dark Windows title bar: {error}")
            return

        get_ancestor = user32.GetAncestor
        get_ancestor.argtypes = (ctypes.c_void_p, ctypes.c_uint)
        get_ancestor.restype = ctypes.c_void_p
        window_handle = get_ancestor(ctypes.c_void_p(widget_handle), 2)
        if not window_handle:
            window_handle = widget_handle

        set_window_attribute = dwm_api.DwmSetWindowAttribute
        set_window_attribute.argtypes = (
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_void_p,
            ctypes.c_uint,
        )
        set_window_attribute.restype = ctypes.c_long
        enabled = ctypes.c_int(1)
        last_result = None
        for attribute in (20, 19):
            last_result = set_window_attribute(
                ctypes.c_void_p(window_handle),
                attribute,
                ctypes.byref(enabled),
                ctypes.sizeof(enabled),
            )
            if last_result == 0:
                return

        print(
            "Windows did not accept the dark title bar setting "
            f"(HRESULT 0x{last_result & 0xFFFFFFFF:08X})."
        )

    def _build_ui(self):
        self._build_menu()
        toolbar = ttk.Frame(self.root, padding=8)
        toolbar.pack(fill="x")

        self.mode_buttons = {
            "add_R": ttk.Button(toolbar, text="Add red", style="Tool.TButton",
                                command=lambda: self._set_mode("add_R")),
            "add_B": ttk.Button(toolbar, text="Add blue", style="Tool.TButton",
                                command=lambda: self._set_mode("add_B")),
            "add_U": ttk.Button(toolbar, text="Add unnumbered", style="Tool.TButton",
                                command=self._show_unnumbered_menu),
            "add_GK": ttk.Button(toolbar, text="Add goalkeeper", style="Tool.TButton",
                                 command=self._show_goalkeeper_menu),
            "add_C": ttk.Button(toolbar, text="Add coach", style="Tool.TButton",
                                command=lambda: self._set_mode("add_C")),
            "add_QR": ttk.Button(toolbar, text="Add red queue", style="Tool.TButton",
                                 command=lambda: self._show_queue_size_menu("R")),
            "add_QB": ttk.Button(toolbar, text="Add blue queue", style="Tool.TButton",
                                 command=lambda: self._show_queue_size_menu("B")),
            "select": ttk.Button(toolbar, text="Select", style="Tool.TButton",
                                 command=lambda: self._set_mode("select")),
        }
        self.goalkeeper_menu = tk.Menu(
            self.root,
            tearoff=False,
            background="#303640",
            foreground="#f2f4f8",
            activebackground="#465365",
            activeforeground="#ffffff",
        )
        self.goalkeeper_menu.add_command(
            label="Red goalkeeper (place manually)",
            command=lambda: self._set_mode("add_GKR"),
        )
        self.goalkeeper_menu.add_command(
            label="Blue goalkeeper (place manually)",
            command=lambda: self._set_mode("add_GKB"),
        )
        self.goalkeeper_menu.add_separator()
        self.goalkeeper_menu.add_command(
            label="2 goalkeepers (standard positions)",
            command=self._place_standard_goalkeepers,
        )
        self.goalkeeper_menu.add_command(
            label="Red and blue (standard positions)",
            command=self._place_standard_goalkeepers,
        )
        self.unnumbered_menu = tk.Menu(
            self.root,
            tearoff=False,
            background="#303640",
            foreground="#f2f4f8",
            activebackground="#465365",
            activeforeground="#ffffff",
        )
        for team, team_name in PLAYER_TEAM_NAMES.items():
            self.unnumbered_menu.add_command(
                label=team_name.title(),
                command=lambda team=team: self._set_mode("add_U" + team),
            )
        self.queue_size_menu = tk.Menu(
            self.root,
            tearoff=False,
            background="#303640",
            foreground="#f2f4f8",
            activebackground="#465365",
            activeforeground="#ffffff",
        )
        self.queue_size_menu.add_command(
            label="1 player",
            command=lambda: self._set_queue_size(1),
        )
        self.queue_size_menu.add_command(
            label="3 players",
            command=lambda: self._set_queue_size(3),
        )
        self.queue_size_team = None
        self.queue_player_count = 3
        for button_mode, button in self.mode_buttons.items():
            if button_mode not in ("add_QR", "add_QB"):
                button.pack(side="left", padx=3)
        self.mode_buttons["add_QR"].pack(side="left", padx=3)
        self.mode_buttons["add_QB"].pack(side="left", padx=3)
        ttk.Button(
            toolbar,
            text="New / Reset",
            style="Danger.TButton",
            command=self._reset_exercise,
        ).pack(side="right", padx=3)
        self._update_mode_buttons()
        number_controls = ttk.Frame(self.root, padding=(8, 0, 8, 8))
        number_controls.pack(fill="x")
        ttk.Label(number_controls, text="Player number (blank = first available for new players):").pack(
            side="left", padx=(0, 4)
        )
        ttk.Spinbox(
            number_controls,
            from_=1,
            to=999,
            textvariable=self.player_number_var,
            width=6,
        ).pack(side="left")
        ttk.Checkbutton(
            toolbar,
            text="Show movement numbers",
            variable=self.show_movement_numbers_var,
            command=self._draw,
            style="Dark.TCheckbutton",
        ).pack(side="left", padx=4)
        ttk.Label(toolbar, text="Pass/shot: 2× speed").pack(side="left", padx=(2, 8))

        queue_toolbar = ttk.Frame(self.root, padding=(8, 0, 8, 8))
        queue_toolbar.pack(fill="x")
        ttk.Label(queue_toolbar, text="Equipment:").pack(side="left", padx=(12, 4))
        for mode, label in (
            ("add_equipment_cone", "▲ Cone"),
            ("add_equipment_ball", "● Ball"),
            ("add_equipment_ball_pile", "●● Ball pile"),
            ("add_equipment_small_goal", "Small goal"),
        ):
            button = ttk.Button(
                queue_toolbar,
                text=label,
                style="Tool.TButton",
                command=lambda value=mode: self._set_mode(value),
            )
            button.pack(side="left", padx=3)
            self.mode_buttons[mode] = button
        cone_line_button = ttk.Button(
            queue_toolbar,
            text="Cone line",
            style="Tool.TButton",
            command=self._show_cone_line_dialog,
        )
        cone_line_button.pack(side="left", padx=3)
        self.mode_buttons["place_cone_line"] = cone_line_button
        ttk.Label(queue_toolbar, text="Goals:").pack(side="left", padx=(12, 3))
        goal_placement_combo = ttk.Combobox(
            queue_toolbar,
            textvariable=self.goal_placement_var,
            values=tuple(GOAL_PLACEMENT_LABELS),
            state="readonly",
            width=19,
        )
        goal_placement_combo.pack(side="left", padx=3)
        goal_placement_combo.bind(
            "<<ComboboxSelected>>",
            self._goal_placement_changed,
        )
        self.goal_rotation_label = ttk.Label(
            queue_toolbar,
            text="Select a goal to rotate:",
        )
        self.goal_rotation_label.pack(side="left", padx=(8, 3))
        self.goal_rotation_spinbox = ttk.Spinbox(
            queue_toolbar,
            from_=-180,
            to=180,
            increment=5,
            textvariable=self.goal_rotation_var,
            width=6,
            state="disabled",
        )
        self.goal_rotation_spinbox.pack(side="left", padx=2)
        self.goal_rotation_apply_button = ttk.Button(
            queue_toolbar,
            text="Set angle",
            style="Tool.TButton",
            command=self._apply_selected_goal_rotation,
            state="disabled",
        )
        self.goal_rotation_apply_button.pack(side="left", padx=2)
        ttk.Label(queue_toolbar, text="Goalkeepers:").pack(side="left", padx=(12, 3))
        ttk.Button(
            queue_toolbar,
            text="Standard positions",
            style="Tool.TButton",
            command=self._place_standard_goalkeepers,
        ).pack(side="left", padx=3)
        ttk.Label(queue_toolbar, text="View zoom:").pack(side="left", padx=(12, 3))
        ttk.Button(
            queue_toolbar,
            text="−",
            width=3,
            style="Compact.Tool.TButton",
            command=lambda: self._zoom_view(-0.2),
        ).pack(side="left", padx=2)
        ttk.Label(queue_toolbar, textvariable=self.view_zoom_var, width=5).pack(side="left")
        ttk.Button(
            queue_toolbar,
            text="+",
            width=3,
            style="Compact.Tool.TButton",
            command=lambda: self._zoom_view(0.2),
        ).pack(side="left", padx=2)
        ttk.Button(
            queue_toolbar,
            text="Reset",
            width=5,
            style="Compact.Tool.TButton",
            command=self._reset_view,
        ).pack(side="left", padx=2)
        ttk.Label(
            queue_toolbar,
            text="Pan: touchpad scroll (Shift = horizontal) / middle-right-drag",
        ).pack(
            side="left", padx=(8, 0)
        )
        ttk.Button(
            queue_toolbar,
            text="Delete last path",
            style="Danger.TButton",
            command=self._delete_move,
        ).pack(side="right", padx=(8, 0))
        timeline = ttk.Frame(self.root, padding=(8, 0, 8, 8))
        timeline.pack(fill="x")
        ttk.Label(
            timeline,
            text="Drag players or queues to reposition; press Space to play/pause.",
        ).pack(side="left", padx=8)

        guidance = ttk.Frame(self.root, padding=(12, 0, 12, 6))
        guidance.pack(fill="x")
        ttk.Label(guidance, textvariable=self.status_var, anchor="w").pack(
            side="left",
            fill="x",
            expand=True,
        )
        self.render_log_button = ttk.Button(
            guidance,
            text="Render log",
            style="Compact.Tool.TButton",
            command=self._open_render_log_window,
        )
        self.render_log_button.pack(side="right", padx=(8, 0))
        ttk.Label(
            guidance,
            text=f"Version {APP_VERSION}",
        ).pack(side="right", padx=(8, 0))

        self.main_pane = ttk.Panedwindow(self.root, orient="vertical")
        self.main_pane.pack(fill="both", expand=True)
        body = ttk.Frame(self.main_pane, padding=(8, 0, 8, 8))
        self.main_pane.add(body, weight=4)
        action_panel = ttk.LabelFrame(body, text="Actions", padding=5)
        action_panel.pack(side="left", fill="y", padx=(0, 8))
        action_labels = (
            ("RUN", "Springa"),
            ("BACKRUN", "Springa baklänges"),
            ("PASS", "Passa"),
            (BALL_TO_SPACE, "Flytta boll till yta"),
            (GOALIE_SIDE_STEP, "Flytta målvakt"),
            ("STEAL", "Ta bollen"),
            ("DRIBBLE", "Dribbla"),
            ("SHOT", "Skjuta"),
            ("ROTATE", "Rotera"),
        )
        action_panel.columnconfigure(0, weight=1, uniform="action_buttons")
        action_panel.columnconfigure(1, weight=1, uniform="action_buttons")
        self.action_buttons = {}
        for index, (action_type, label) in enumerate(action_labels):
            button = ttk.Button(
                action_panel,
                text=label,
                style="Compact.Tool.TButton",
                padding=(4, 2),
                command=lambda value=action_type: self._set_move_type(value),
            )
            button.grid(
                row=index // 2,
                column=index % 2,
                sticky="ew",
                padx=2,
                pady=2,
            )
            self.action_buttons[action_type] = button
        self._update_ball_to_space_control()
        ttk.Button(
            action_panel,
            text="Redraw selected path",
            style="Compact.Tool.TButton",
            padding=(4, 2),
            command=self._begin_redraw_selected_movement,
        ).grid(
            row=(len(action_labels) + 1) // 2,
            column=0,
            columnspan=2,
            sticky="ew",
            padx=2,
            pady=(5, 2),
        )

        self.player_layout_pane = ttk.Panedwindow(body, orient="horizontal")
        self.player_layout_pane.pack(side="left", fill="both", expand=True)
        player_controls = ttk.LabelFrame(self.player_layout_pane, text="Players", padding=6)
        player_controls.configure(width=184)
        player_controls.pack_propagate(False)
        self.player_layout_pane.add(player_controls, weight=0)
        court_frame = ttk.Frame(self.player_layout_pane)
        self.player_layout_pane.add(court_frame, weight=1)
        ttk.Label(player_controls, text="Player").pack(anchor="w")
        self.player_buttons_canvas = tk.Canvas(
            player_controls, width=166, height=36, background="#20242b", highlightthickness=0
        )
        self.player_buttons_canvas.pack(fill="x", pady=(2, 6))
        self.player_buttons_canvas.bind("<Button-1>", self._player_button_clicked)
        self.player_buttons_canvas.bind("<Configure>", lambda _event: self._draw_player_buttons())
        ttk.Button(
            player_controls,
            text="Set number on selected",
            style="Compact.Tool.TButton",
            command=self._set_selected_player_number,
        ).pack(fill="x", pady=(0, 6))
        self.receiver_heading = ttk.Label(
            player_controls,
            text="Receiver (click to pass)",
        )
        self.receiver_heading.pack(anchor="w")
        self.receiver_buttons_canvas = tk.Canvas(
            player_controls, width=166, height=36, background="#20242b", highlightthickness=0
        )
        self.receiver_buttons_canvas.pack(fill="x", pady=(2, 0))
        self.receiver_buttons_canvas.bind("<Button-1>", self._receiver_button_clicked)
        self.receiver_buttons_canvas.bind("<Configure>", lambda _event: self._draw_receiver_buttons())
        self.pass_to_area_button = ttk.Button(
            player_controls,
            text="Pass to area",
            style="Compact.Tool.TButton",
            command=self._select_pass_to_area,
        )
        self.pass_to_area_button.pack(fill="x", pady=(4, 0))
        ttk.Label(player_controls, text="Ball transfer").pack(
            anchor="w",
            pady=(4, 0),
        )
        self.steal_ball_combo = ttk.Combobox(
            player_controls,
            textvariable=self.steal_ball_var,
            values=(STEAL_MOVEMENT_ONLY,),
            width=10,
            state="disabled",
        )
        self.steal_ball_combo.pack(fill="x", pady=(2, 0))
        self._update_steal_ball_control()
        ttk.Label(player_controls, text="Shot result").pack(anchor="w", pady=(6, 0))
        self.shot_outcome_combo = ttk.Combobox(
            player_controls,
            textvariable=self.shot_outcome_var,
            values=("Goal", "Saved"),
            width=10,
            state="disabled",
        )
        self.shot_outcome_combo.pack(fill="x", pady=(2, 0))
        self.shot_outcome_combo.bind("<<ComboboxSelected>>", lambda _event: self._update_action_guidance())

        render_panel = ttk.Frame(body, padding=6, relief="groove", borderwidth=1)
        render_panel.pack(side="right", fill="y", padx=(8, 0))
        video_panel = ttk.LabelFrame(render_panel, text="Exercise video settings", padding=6)
        video_panel.pack(fill="x", pady=(0, 6))
        ttk.Label(video_panel, text="Exercise name").pack(anchor="w")
        ttk.Entry(video_panel, textvariable=self.exercise_name_var).pack(fill="x", pady=(2, 5))
        ttk.Label(video_panel, text="Video speed (%)").pack(anchor="w")
        video_speed_spinbox = ttk.Spinbox(
            video_panel,
            from_=10,
            to=100,
            increment=5,
            textvariable=self.video_playback_speed_var,
            width=8,
            command=self._apply_video_playback_speed,
        )
        video_speed_spinbox.pack(fill="x", pady=(2, 5))
        video_speed_spinbox.bind("<FocusOut>", self._apply_video_playback_speed)
        video_speed_spinbox.bind("<Return>", self._apply_video_playback_speed)
        self._add_audio_picker(
            video_panel,
            "Swedish voice-over",
            self.voice_audio_swedish_var,
        )
        self._add_audio_picker(
            video_panel,
            "English voice-over",
            self.voice_audio_english_var,
        )
        self._add_audio_picker(video_panel, "Music (after voice-over)", self.music_audio_var)
        ttk.Button(
            video_panel,
            text="Generate voice with ElevenLabs...",
            style="Compact.Tool.TButton",
            command=self._show_elevenlabs_dialog,
        ).pack(fill="x", pady=(5, 0))
        ttk.Label(video_panel, text="Swedish narration text").pack(
            anchor="w",
            pady=(6, 0),
        )
        self.voice_audio_text_widget = tk.Text(
            video_panel,
            width=18,
            height=7,
            wrap="word",
            font=("Segoe UI", 8),
            background="#303640",
            foreground="#f2f4f8",
            insertbackground="#f2f4f8",
            selectbackground="#536b88",
            selectforeground="#ffffff",
            highlightbackground="#4a5360",
            highlightcolor="#78a9f5",
        )
        self.voice_audio_text_widget.pack(fill="both", expand=True, pady=(2, 0))
        self.voice_audio_text_widget.insert("1.0", self.voice_audio_text_source)
        self.voice_audio_text_widget.bind(
            "<FocusOut>",
            self._sync_voice_audio_text_source,
        )

        self.canvas = tk.Canvas(court_frame, background="#20242b", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.player_ball_controls = ttk.Frame(self.canvas)
        ttk.Label(self.player_ball_controls, text="Player ball:").pack(side="left", padx=(2, 4))
        ttk.Button(
            self.player_ball_controls,
            text="Assign from start",
            style="Tool.TButton",
            command=self._assign_ball_to_selected_player,
        ).pack(side="left", padx=3)
        ttk.Button(
            self.player_ball_controls,
            text="Assign ball now",
            style="Tool.TButton",
            command=lambda: self._assign_ball_to_selected_player(from_start=False),
        ).pack(side="left", padx=3)
        ttk.Button(
            self.player_ball_controls,
            text="Assign loose ball",
            style="Tool.TButton",
            command=self._open_assign_loose_ball_dialog,
        ).pack(side="left", padx=3)
        ttk.Button(
            self.player_ball_controls,
            text="Remove selected",
            style="Danger.TButton",
            command=self._delete_selected_player,
        ).pack(side="left", padx=3)
        ttk.Button(
            self.player_ball_controls,
            text="Switch team",
            style="Tool.TButton",
            command=self._switch_selected_player_team,
        ).pack(side="left", padx=3)
        self.player_ball_controls.place(x=130, y=4)
        self.player_ball_controls.place_forget()
        self._draw_player_buttons()
        self._draw_receiver_buttons()
        self._update_action_buttons()
        self._update_receiver_state()
        self._update_shot_outcome_state()

        timeline_panel = ttk.Frame(self.main_pane, padding=(8, 4), relief="groove", borderwidth=1)
        timeline_header = ttk.Frame(timeline_panel)
        timeline_header.pack(fill="x", pady=(0, 4))
        ttk.Label(
            timeline_header,
            text="Movement timeline",
            font=("Segoe UI", 9, "bold"),
        ).pack(side="left")
        self.visibility_toggle_button = ttk.Button(
            timeline_header,
            text="Hide all",
            style="Compact.Tool.TButton",
            command=self._toggle_all_player_visibility,
        )
        self.visibility_toggle_button.pack(side="left", padx=(10, 0))

        self.player_visibility_canvas = tk.Canvas(
            timeline_header,
            height=24,
            background="#20242b",
            highlightthickness=0,
        )
        self.player_visibility_canvas.pack(side="left", fill="x", expand=True, padx=(10, 4))
        self.player_visibility_canvas.bind("<Configure>", lambda _event: self._draw_visibility_icons())
        self.player_visibility_canvas.bind("<Button-1>", self._toggle_visibility_icon)

        timeline_controls_view = ttk.Frame(timeline_panel)
        timeline_controls_view.pack(fill="x", pady=(0, 4))
        timeline_controls_canvas = tk.Canvas(
            timeline_controls_view,
            height=34,
            background="#20242b",
            highlightthickness=0,
        )
        timeline_controls_scroll = ttk.Scrollbar(
            timeline_controls_view,
            orient="horizontal",
            command=timeline_controls_canvas.xview,
        )
        timeline_controls_canvas.configure(xscrollcommand=timeline_controls_scroll.set)
        timeline_controls_canvas.pack(fill="x")
        timeline_controls_scroll.pack(fill="x")
        timeline_controls = ttk.Frame(timeline_controls_canvas)
        timeline_controls_canvas.create_window(
            (0, 0), window=timeline_controls, anchor="nw"
        )
        timeline_controls.bind(
            "<Configure>",
            lambda _event: timeline_controls_canvas.configure(
                scrollregion=timeline_controls_canvas.bbox("all")
            ),
        )
        ttk.Button(
            timeline_controls,
            text="−",
            width=3,
            style="Compact.Tool.TButton",
            command=lambda: self._zoom_timeline(-1),
        ).pack(side="left")
        ttk.Button(
            timeline_controls,
            text="+",
            width=3,
            style="Compact.Tool.TButton",
            command=lambda: self._zoom_timeline(1),
        ).pack(side="left", padx=(3, 8))
        ttk.Checkbutton(
            timeline_controls,
            text="← Ripple edit",
            variable=self.timeline_ripple_var,
            style="Dark.TCheckbutton",
        ).pack(side="left", padx=(0, 8))
        ttk.Checkbutton(
            timeline_controls,
            text="Only seek when clicking ruler",
            variable=self.timeline_ruler_only_seek_var,
            style="Dark.TCheckbutton",
        ).pack(side="left", padx=(0, 8))
        ttk.Button(
            timeline_controls,
            text="Hide arrows up to playhead",
            style="Tool.TButton",
            command=self._hide_arrows_up_to_playhead,
        ).pack(side="left", padx=(0, 4))
        ttk.Button(
            timeline_controls,
            text="Unhide all arrows",
            style="Tool.TButton",
            command=self._unhide_all_arrows,
        ).pack(side="left", padx=(0, 8))
        ttk.Label(
            timeline_controls,
            text="Shift/Ctrl-click or drag empty space to select; drag blocks to move; right edge resizes.",
        ).pack(side="left")
        ttk.Label(timeline_controls, text="Selected move speed (×):").pack(side="left", padx=(12, 4))
        ttk.Spinbox(
            timeline_controls,
            from_=0.25,
            to=8.0,
            increment=0.25,
            textvariable=self.timeline_speed_var,
            width=5,
        ).pack(side="left")
        ttk.Button(
            timeline_controls,
            text="Apply",
            style="Compact.Tool.TButton",
            command=self._apply_selected_move_speed,
        ).pack(side="left", padx=4)
        ttk.Button(
            timeline_controls,
            text="Repeat selected",
            style="Compact.Tool.TButton",
            command=self._repeat_selected_moves,
        ).pack(side="left", padx=(4, 0))
        ttk.Button(
            timeline_controls,
            text="Delete selected",
            style="Danger.TButton",
            command=self._delete_selected_moves,
        ).pack(side="left", padx=(4, 0))
        frame_scrubber = ttk.Frame(timeline_panel)
        frame_scrubber.pack(fill="x", pady=(0, 4))
        self.play_button = ttk.Button(
            frame_scrubber,
            text="Play",
            style="Compact.Tool.TButton",
            command=self._toggle_playback,
        )
        self.play_button.pack(side="left", padx=3)
        ttk.Button(
            frame_scrubber,
            text="Stop",
            style="Compact.Tool.TButton",
            command=self._stop_playback,
        ).pack(side="left", padx=3)
        ttk.Button(
            frame_scrubber,
            text="Insert pause",
            style="Compact.Tool.TButton",
            command=self._insert_timeline_pause,
        ).pack(side="left", padx=3)
        ttk.Button(
            frame_scrubber,
            text="Add video text",
            style="Compact.Tool.TButton",
            command=self._add_video_text,
        ).pack(side="left", padx=3)
        ttk.Button(
            frame_scrubber,
            text="Add player labels",
            style="Compact.Tool.TButton",
            command=self._add_player_labels,
        ).pack(side="left", padx=3)
        self.sound_preview_button = ttk.Button(
            frame_scrubber,
            text="Sound on",
            style="Compact.Tool.TButton",
            command=self._toggle_sound_preview,
            state="disabled",
        )
        self.sound_preview_button.pack(side="left", padx=3)
        ttk.Label(frame_scrubber, text="Frame:").pack(side="left")
        ttk.Spinbox(
            frame_scrubber,
            from_=1,
            to=9999,
            textvariable=self.frame_var,
            width=7,
        ).pack(side="left", padx=4)
        ttk.Label(frame_scrubber, text="New moves:").pack(
            side="left",
            padx=(4, 2),
        )
        ttk.Radiobutton(
            frame_scrubber,
            text="After player's previous move",
            variable=self.start_move_at_playhead_var,
            value=False,
            style="Dark.TRadiobutton",
        ).pack(side="left", padx=3)
        ttk.Radiobutton(
            frame_scrubber,
            text="At playhead",
            variable=self.start_move_at_playhead_var,
            value=True,
            style="Dark.TRadiobutton",
        ).pack(side="left", padx=(3, 8))
        self.timeline_scale = ttk.Scale(
            frame_scrubber,
            from_=1,
            to=250,
            command=self._scale_frame_changed,
        )
        self.timeline_scale.pack(side="left", fill="x", expand=True, padx=8)

        timeline_frame = ttk.Frame(timeline_panel)
        timeline_frame.pack(fill="both", expand=True)
        self.timeline_canvas = tk.Canvas(
            timeline_frame,
            background="#252b34",
            highlightthickness=1,
            highlightbackground="#465263",
            height=260,
            yscrollincrement=18,
        )
        horizontal_scroll = ttk.Scrollbar(
            timeline_frame, orient="horizontal", command=self.timeline_canvas.xview
        )
        self.timeline_horizontal_scroll = horizontal_scroll
        vertical_scroll = ttk.Scrollbar(
            timeline_frame, orient="vertical", command=self.timeline_canvas.yview
        )
        self.timeline_vertical_scroll = vertical_scroll
        self.timeline_canvas.configure(
            xscrollcommand=self._timeline_xscroll_changed,
            yscrollcommand=self._timeline_yscroll_changed,
        )
        self.timeline_canvas.grid(row=0, column=0, sticky="nsew")
        vertical_scroll.grid(row=0, column=1, sticky="ns")
        horizontal_scroll.grid(row=1, column=0, sticky="ew")
        timeline_frame.grid_columnconfigure(0, weight=1)
        timeline_frame.grid_rowconfigure(0, weight=1)
        self.timeline_canvas.bind("<ButtonPress-1>", self._timeline_mouse_down)
        self.timeline_canvas.bind("<B1-Motion>", self._timeline_mouse_drag)
        self.timeline_canvas.bind("<ButtonRelease-1>", self._timeline_mouse_up)
        self.timeline_canvas.bind("<Motion>", self._timeline_mouse_move)
        self.timeline_canvas.bind(
            "<Leave>",
            lambda _event: self.timeline_canvas.configure(cursor=""),
        )
        self.timeline_canvas.bind("<MouseWheel>", self._timeline_mousewheel)
        self.timeline_canvas.bind("<Button-4>", lambda event: self._timeline_mousewheel(event, -1))
        self.timeline_canvas.bind("<Button-5>", lambda event: self._timeline_mousewheel(event, 1))

        self.main_pane.add(timeline_panel, weight=1)
        self._draw_timeline()

    def _open_render_log_window(self):
        window = self._render_log_window
        if window is not None and window.winfo_exists():
            window.deiconify()
            window.lift()
            return

        window = tk.Toplevel(self.root)
        window.title("Render log")
        window.transient(self.root)
        window.geometry("560x280")
        window.minsize(420, 180)
        self.root.update_idletasks()
        x = self.root.winfo_rootx() + self.root.winfo_width() - 580
        y = self.root.winfo_rooty() + 72
        x = max(0, min(x, self.root.winfo_screenwidth() - 560))
        y = max(0, min(y, self.root.winfo_screenheight() - 280))
        window.geometry(f"560x280+{x}+{y}")

        content = ttk.Frame(window, padding=8)
        content.pack(fill="both", expand=True)
        log_text = tk.Text(
            content,
            wrap="none",
            state="disabled",
            background="#171b21",
            foreground="#dce4ee",
            insertbackground="#ffffff",
            font=("Consolas", 9),
            borderwidth=0,
            padx=8,
            pady=6,
        )
        vertical_scroll = ttk.Scrollbar(
            content,
            orient="vertical",
            command=log_text.yview,
        )
        horizontal_scroll = ttk.Scrollbar(
            content,
            orient="horizontal",
            command=log_text.xview,
        )
        log_text.configure(
            yscrollcommand=vertical_scroll.set,
            xscrollcommand=horizontal_scroll.set,
        )
        log_text.grid(row=0, column=0, sticky="nsew")
        vertical_scroll.grid(row=0, column=1, sticky="ns")
        horizontal_scroll.grid(row=1, column=0, sticky="ew")
        content.grid_columnconfigure(0, weight=1)
        content.grid_rowconfigure(0, weight=1)
        self._render_log_window = window
        self._render_log_text = log_text
        if self._render_log_lines:
            log_text.configure(state="normal")
            log_text.insert("end", "\n".join(self._render_log_lines) + "\n")
            log_text.configure(state="disabled")
            log_text.see("end")

        def close_window():
            self._render_log_window = None
            self._render_log_text = None
            window.destroy()

        window.protocol("WM_DELETE_WINDOW", close_window)

    def _append_render_log_lines(self, lines):
        lines = [line.rstrip("\r\n") for line in lines if line.strip()]
        if not lines:
            return
        if not hasattr(self, "_render_log_lines"):
            self._render_log_lines = []
        self._render_log_lines.extend(lines)
        removed = max(0, len(self._render_log_lines) - 1200)
        if removed:
            del self._render_log_lines[:removed]

        log_text = getattr(self, "_render_log_text", None)
        if log_text is None:
            return
        try:
            if not log_text.winfo_exists():
                return
            log_text.configure(state="normal")
            if removed:
                log_text.delete("1.0", f"{removed + 1}.0")
            log_text.insert("end", "\n".join(lines) + "\n")
            log_text.see("end")
            log_text.configure(state="disabled")
        except tk.TclError:
            self._render_log_text = None
            self._render_log_window = None

    def _append_render_log_message(self, message):
        timestamp = datetime.now().strftime("%H:%M:%S")
        self._append_render_log_lines([f"[{timestamp}] {message}"])

    def _read_render_log_file(self):
        path = getattr(self, "_render_log_path", None)
        if path is None:
            return
        try:
            with Path(path).open("rb") as log_file:
                size = os.fstat(log_file.fileno()).st_size
                if size < self._render_log_offset:
                    self._render_log_offset = 0
                log_file.seek(self._render_log_offset)
                output = log_file.read()
                self._render_log_offset += len(output)
        except OSError as error:
            if not isinstance(error, FileNotFoundError):
                self._append_render_log_message(f"Could not read Blender log: {error}")
            return
        text = output.decode("utf-8", errors="replace")
        self._append_render_log_lines(text.splitlines())

    def _poll_render_log_file(self):
        self._read_render_log_file()
        if self._render_log_active:
            self._render_log_after_id = self.root.after(
                400,
                self._poll_render_log_file,
            )

    def _start_render_log(self, path, description):
        pending_callback = getattr(self, "_render_log_after_id", None)
        if pending_callback is not None:
            try:
                self.root.after_cancel(pending_callback)
            except tk.TclError:
                pass
        self._render_log_after_id = None
        self._render_log_path = Path(path)
        self._render_log_offset = 0
        self._render_log_active = True
        self._append_render_log_message(description)
        if getattr(self, "render_log_button", None) is not None:
            self._open_render_log_window()
            self._poll_render_log_file()

    def _stop_render_log(self, message):
        self._read_render_log_file()
        self._render_log_active = False
        pending_callback = getattr(self, "_render_log_after_id", None)
        if pending_callback is not None:
            try:
                self.root.after_cancel(pending_callback)
            except tk.TclError:
                pass
        self._render_log_after_id = None
        self._append_render_log_message(message)

    def _build_menu(self):
        menu_bar = ttk.Frame(self.root, style="Menubar.TFrame")
        menu_bar.pack(fill="x")
        menu_options = {
            "tearoff": False,
            "background": "#303640",
            "foreground": "#f2f4f8",
            "activebackground": "#465365",
            "activeforeground": "#ffffff",
        }

        file_menu = tk.Menu(self.root, **menu_options)
        file_menu.add_command(label="New exercise", command=self._reset_exercise)
        file_menu.add_command(
            label="Save exercise",
            command=self._save_exercise,
        )
        self.firestore_exercises_menu = tk.Menu(self.root, **menu_options)
        self.firestore_exercises_menu.configure(
            postcommand=lambda: self._populate_firestore_exercises_menu(
                self.firestore_exercises_menu,
                deleting=False,
            )
        )
        self.delete_firestore_exercises_menu = tk.Menu(self.root, **menu_options)
        self.delete_firestore_exercises_menu.configure(
            postcommand=lambda: self._populate_firestore_exercises_menu(
                self.delete_firestore_exercises_menu,
                deleting=True,
            )
        )
        file_menu.add_cascade(
            label="Load saved exercise from Firestore",
            menu=self.firestore_exercises_menu,
        )
        file_menu.add_cascade(
            label="Delete saved exercise from Firestore",
            menu=self.delete_firestore_exercises_menu,
        )
        file_menu.add_command(label="Browse for JSON...", command=self._load_exercise)
        file_menu.add_command(label="Export exercise JSON...", command=self._export)
        file_menu.add_separator()
        file_menu.add_command(label="Exit", command=self._close_application)
        self.root.protocol("WM_DELETE_WINDOW", self._close_application)

        exercise_menu = tk.Menu(self.root, **menu_options)
        exercise_menu.add_command(
            label="Add movements from prompt...",
            command=self._show_ai_prompt_dialog,
        )
        exercise_menu.add_command(
            label="Create full exercise from prompt...",
            command=self._show_ai_full_exercise_dialog,
        )

        self.custom_menu = tk.Menu(self.root, **menu_options)
        self.custom_menu.add_command(
            label="Open in Blender",
            command=self._launch_blender,
        )
        self.custom_menu.add_separator()
        self.custom_menu.add_command(
            label="Render saved Blender file...",
            command=self._finish_custom_blender_render,
        )

        help_menu = tk.Menu(self.root, **menu_options)
        help_menu.add_command(
            label="Check for updates",
            command=lambda: self._check_for_updates(manual=True),
        )

        self.render_menu = tk.Menu(self.root, **menu_options)
        self.render_menu.add_command(
            label="Render top view (MP4)",
            command=lambda: self._launch_blender(render_mode="top"),
        )
        self.render_menu.add_command(
            label="Generate images",
            command=self._show_image_movement_dialog,
        )
        self.render_menu.add_command(
            label="Render perspective view (MP4)",
            command=lambda: self._launch_blender(render_mode="perspective"),
        )
        self.render_menu.add_separator()
        self.render_menu.add_command(
            label="Create exercise video",
            command=lambda: self._launch_blender(render_mode="video"),
        )
        self.render_menu.add_command(
            label="Create quick preview",
            command=lambda: self._launch_blender(render_mode="video", fast_preview=True),
        )
        self.render_menu.add_command(
            label="Create overview GIF",
            command=self._show_gif_area_dialog,
        )
        self.render_menu.add_command(
            label="Queue saved exercise videos...",
            command=self._show_video_queue_dialog,
        )
        self.render_menu.add_separator()
        self.render_menu.add_command(
            label="Open Swedish exercise video",
            command=lambda: self._open_exercise_video("swedish"),
        )
        self.render_menu.add_command(
            label="Open English exercise video",
            command=lambda: self._open_exercise_video("english"),
        )
        self.render_menu.add_command(
            label="Upload latest video pair to Firebase",
            command=self._upload_latest_exercise_videos,
        )
        for label, menu in (
            ("File", file_menu),
            ("Exercise", exercise_menu),
            ("Custom", self.custom_menu),
            ("Render", self.render_menu),
            ("Help", help_menu),
        ):
            ttk.Menubutton(
                menu_bar,
                text=label,
                menu=menu,
                style="Menubar.TMenubutton",
            ).pack(side="left")

    @staticmethod
    def _example_exercise_paths():
        return sorted(
            (
                path for path in EXERCISE_JSON_DIR.glob("*.json")
                if path.is_file()
            ),
            key=lambda path: path.name.casefold(),
        ) if EXERCISE_JSON_DIR.is_dir() else []

    def _saved_video_queue_exercises(self):
        exercise_paths = self._example_exercise_paths()
        exercise_names = []
        local_firestore_paths = {}
        for path in exercise_paths:
            exercise_names.append(path.stem)
            try:
                with path.open("r", encoding="utf-8") as exercise_file:
                    exercise = json.load(exercise_file)
            except (OSError, UnicodeError, json.JSONDecodeError):
                continue
            if isinstance(exercise, dict):
                document_id = exercise.get("firestore_exercise_id")
                if (
                    exercise.get("format") == "floorball-exercise"
                    and isinstance(document_id, str)
                    and document_id.strip()
                ):
                    local_firestore_paths[document_id.strip()] = path
                exercise_name = exercise.get("exercise_name")
                if isinstance(exercise_name, str) and exercise_name.strip():
                    exercise_names[-1] = exercise_name.strip()

        for document_id, exercise in self._firestore_exercises_cache or ():
            local_path = local_firestore_paths.get(document_id)
            if local_path is not None:
                storage_metadata = {
                    key: deepcopy(exercise[key])
                    for key in (
                        "voice_storage_urls",
                        "voice_storage_content_types",
                    )
                    if key in exercise
                }
                if storage_metadata:
                    self._update_saved_exercise_metadata(
                        local_path,
                        storage_metadata,
                    )
                continue
            path = self._cache_firestore_exercise_for_queue(
                document_id,
                exercise,
            )
            if path not in exercise_paths:
                exercise_paths.append(path)
                exercise_name = exercise.get("exercise_name")
                if not isinstance(exercise_name, str) or not exercise_name.strip():
                    exercise_name = path.stem
                exercise_names.append(exercise_name.strip())
                local_firestore_paths[document_id] = path
        ordered_exercises = sorted(
            zip(exercise_names, exercise_paths),
            key=lambda item: item[0].casefold(),
        )
        return (
            [path for _name, path in ordered_exercises],
            [name for name, _path in ordered_exercises],
        )

    @staticmethod
    def _cache_firestore_exercise_for_queue(document_id, exercise):
        if (
            not isinstance(document_id, str)
            or not document_id.strip()
            or "/" in document_id
            or "\\" in document_id
        ):
            raise ValueError("A Firestore exercise has an invalid document ID.")
        if (
            not isinstance(exercise, dict)
            or exercise.get("format") != "floorball-exercise"
        ):
            raise ValueError("A Firestore exercise is not a valid saved exercise.")

        EXERCISE_JSON_DIR.mkdir(parents=True, exist_ok=True)
        safe_document_id = "".join(
            character
            if character.isalnum() or character in "-_"
            else "_"
            for character in document_id
        )
        base_name = f"firestore_{safe_document_id}"
        destination = EXERCISE_JSON_DIR / f"{base_name}.json"
        suffix = 2
        existing_data = None
        while destination.exists():
            try:
                with destination.open("r", encoding="utf-8") as exercise_file:
                    candidate = json.load(exercise_file)
            except (OSError, UnicodeError, json.JSONDecodeError):
                candidate = None
            if (
                isinstance(candidate, dict)
                and candidate.get("firestore_exercise_id") == document_id
            ):
                existing_data = candidate
                break
            destination = EXERCISE_JSON_DIR / f"{base_name}_{suffix}.json"
            suffix += 1

        data = deepcopy(exercise)
        data["firestore_exercise_id"] = document_id
        if existing_data is not None:
            data.update({
                key: value
                for key, value in existing_data.items()
                if key not in data
            })
            for key in (
                "exercise_completed",
                "gif_selected_quadrants",
                "video_path_swedish",
                "video_path_english",
            ):
                if key in existing_data:
                    data[key] = existing_data[key]

        temporary_path = destination.with_name(destination.name + ".tmp")
        try:
            with temporary_path.open("w", encoding="utf-8") as exercise_file:
                json.dump(data, exercise_file, ensure_ascii=False, indent=2)
            os.replace(temporary_path, destination)
        finally:
            temporary_path.unlink(missing_ok=True)
        return destination

    def _show_video_queue_dialog(self):
        if self._rendering_video:
            messagebox.showinfo(APP_TITLE, "A video render is already running.")
            return
        if (
            self._firestore_exercises_loading
            or (
                self._firestore_exercises_cache is None
                and self._firestore_exercises_cache_error is None
            )
        ):
            self._video_queue_open_pending = True
            self.status_var.set("Loading saved exercises from Firestore...")
            self._start_firestore_exercises_load()
            return

        exercise_paths, exercise_names = self._saved_video_queue_exercises()
        if not exercise_paths:
            if self._firestore_exercises_cache_error:
                messagebox.showerror(
                    APP_TITLE,
                    "No local saved exercises were found, and Firestore could "
                    "not be loaded:\n"
                    f"{self._firestore_exercises_cache_error}",
                    parent=self.root,
                )
            else:
                messagebox.showinfo(
                    APP_TITLE,
                    "No saved exercises were found locally or in Firestore. "
                    "Save an exercise first.",
                    parent=self.root,
                )
            return
        if self._firestore_exercises_cache_error:
            messagebox.showwarning(
                APP_TITLE,
                "Could not load Firestore exercises. The queue will show "
                "local exercises only:\n"
                f"{self._firestore_exercises_cache_error}",
                parent=self.root,
            )

        dialog = tk.Toplevel(self.root)
        dialog.title("Queue exercise videos")
        dialog.transient(self.root)
        dialog.geometry("930x590")
        dialog.minsize(760, 460)

        content = ttk.Frame(dialog, padding=12)
        content.pack(fill="both", expand=True)
        ttk.Label(
            content,
            text="Select saved exercises to render, in the order shown.",
        ).pack(anchor="w", pady=(0, 8))

        table_frame = ttk.Frame(content)
        table_frame.pack(fill="both", expand=True)
        columns = ("exercise", "swedish", "english", "gif_area", "completed")
        exercise_table = ttk.Treeview(
            table_frame,
            columns=columns,
            show="headings",
            selectmode="extended",
            style="Queue.Treeview",
        )
        for column, heading, width in (
            ("exercise", "Saved exercise", 260),
            ("swedish", "Swedish voice-over", 150),
            ("english", "English voice-over", 150),
            ("gif_area", "GIF area", 120),
            ("completed", "Exercise complete", 130),
        ):
            exercise_table.heading(column, text=heading)
            exercise_table.column(
                column,
                width=width,
                minwidth=80,
                anchor="w" if column == "exercise" else "center",
            )
        scrollbar = ttk.Scrollbar(
            table_frame,
            orient="vertical",
            command=exercise_table.yview,
        )
        exercise_table.configure(yscrollcommand=scrollbar.set)
        exercise_table.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        voice_status = {}
        completion_status = {}
        gif_areas_by_index = {}
        for index, path in enumerate(exercise_paths):
            voice_status[index] = self._saved_video_voice_status(path)
            completion_status[index] = self._saved_exercise_completion_status(path)
            saved_gif_area = self._saved_exercise_gif_area(path)
            if saved_gif_area:
                gif_areas_by_index[index] = saved_gif_area
            exercise_table.insert(
                "",
                "end",
                iid=str(index),
                values=(
                    exercise_names[index],
                    "",
                    "",
                    "",
                    "",
                ),
            )

        selection_controls = ttk.Frame(content)
        selection_controls.pack(fill="x", pady=(6, 8))
        ttk.Button(
            selection_controls,
            text="Select all",
            command=lambda: exercise_table.selection_set(
                *exercise_table.get_children()
            ),
        ).pack(side="left")
        ttk.Button(
            selection_controls,
            text="Clear selection",
            command=lambda: exercise_table.selection_remove(
                *exercise_table.selection()
            ),
        ).pack(side="left", padx=(6, 0))

        def set_selected_completion(completed):
            selected_indices = tuple(
                int(item_id) for item_id in exercise_table.selection()
            )
            for index in selected_indices:
                try:
                    self._set_saved_exercise_completion(
                        exercise_paths[index],
                        completed,
                    )
                except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError) as error:
                    messagebox.showerror(
                        APP_TITLE,
                        f"Could not update completion status for "
                        f"{exercise_paths[index].name}:\n{error}",
                        parent=dialog,
                    )
                    return
                completion_status[index] = completed
            update_status_icons()

        gif_area_status = tk.StringVar(value="No GIF area selected")
        status_widgets = {}

        def status_is_ready(index, column):
            if column in ("swedish", "english"):
                return voice_status[index][column]
            if column == "gif_area":
                return index in gif_areas_by_index
            return completion_status[index]

        def select_icon_row(event, item_id):
            if event.state & 0x0004:
                if item_id in exercise_table.selection():
                    exercise_table.selection_remove(item_id)
                else:
                    exercise_table.selection_add(item_id)
            elif event.state & 0x0001:
                exercise_table.selection_add(item_id)
            else:
                exercise_table.selection_set(item_id)
            exercise_table.focus(item_id)
            return "break"

        def update_status_icons():
            selected_items = set(exercise_table.selection())
            for (item_id, column), icon in status_widgets.items():
                cell = exercise_table.bbox(item_id, column)
                if not cell:
                    icon.place_forget()
                    continue
                x, y, width, height = cell
                ready = status_is_ready(int(item_id), column)
                icon.configure(
                    text="✓" if ready else "✕",
                    foreground="#73d99a" if ready else "#f17b84",
                    background=(
                        "#3478bd" if item_id in selected_items else "#252b34"
                    ),
                )
                icon.place(
                    x=x + max(0, (width - 24) // 2),
                    y=y,
                    width=24,
                    height=height,
                )

        for index in range(len(exercise_paths)):
            item_id = str(index)
            for column in ("swedish", "english", "gif_area", "completed"):
                icon = tk.Label(
                    exercise_table,
                    text="",
                    font=("Segoe UI Symbol", 13, "bold"),
                    borderwidth=0,
                    padx=0,
                    pady=0,
                    takefocus=False,
                )
                icon.bind(
                    "<Button-1>",
                    lambda event, iid=item_id: select_icon_row(event, iid),
                )
                status_widgets[(item_id, column)] = icon

        def on_tree_scroll(first, last):
            scrollbar.set(first, last)
            dialog.after_idle(update_status_icons)

        exercise_table.configure(yscrollcommand=on_tree_scroll)
        exercise_table.bind(
            "<Configure>",
            lambda _event: dialog.after_idle(update_status_icons),
            add="+",
        )
        exercise_table.bind(
            "<<TreeviewSelect>>",
            lambda _event: dialog.after_idle(update_status_icons),
            add="+",
        )
        dialog.after_idle(update_status_icons)

        def open_gif_area_dialog():
            selected_items = exercise_table.selection()
            if not selected_items:
                messagebox.showwarning(
                    APP_TITLE,
                    "Select a saved exercise to preview its GIF area.",
                    parent=dialog,
                )
                return
            focused_item = exercise_table.focus()
            selected_item = (
                focused_item
                if focused_item in selected_items
                else selected_items[0]
            )
            selected_index = int(selected_item)
            self._show_gif_area_dialog(
                on_select=select_gif_area,
                preview_exercise_path=exercise_paths[selected_index],
                initial_selected_quadrants=gif_areas_by_index.get(
                    selected_index
                ),
            )

        def update_gif_area_status(selected_indices):
            if not selected_indices:
                gif_area_status.set("No exercise selected")
                return
            configured_count = sum(
                index in gif_areas_by_index for index in selected_indices
            )
            if len(selected_indices) == 1:
                index = selected_indices[0]
                message = (
                    "GIF area set for"
                    if index in gif_areas_by_index
                    else "No GIF area for"
                )
                gif_area_status.set(f"{message} {exercise_names[index]}")
            else:
                gif_area_status.set(
                    f"GIF area set for {configured_count}/{len(selected_indices)} selected"
                )

        selected_area_button = ttk.Button(
            selection_controls,
            text="Select GIF area",
            command=open_gif_area_dialog,
        )
        selected_area_button.pack(side="right")
        ttk.Label(selection_controls, textvariable=gif_area_status).pack(
            side="right",
            padx=(0, 8),
        )

        requirements = ttk.LabelFrame(
            content,
            text="Required before rendering",
            padding=8,
        )
        requirements.pack(fill="x", pady=(0, 6))
        requirement_vars = {
            "swedish": tk.BooleanVar(value=False),
            "english": tk.BooleanVar(value=False),
            "gif_area": tk.BooleanVar(value=False),
        }
        requirement_labels = {}
        requirement_text = {
            "swedish": "Swedish voice-over",
            "english": "English voice-over",
            "gif_area": "GIF area selected",
        }
        for column, label in requirement_text.items():
            requirement_labels[column] = ttk.Label(
                requirements,
                text=f"✕ {label}",
                style="Queue.RequirementPending.TLabel",
            )
            requirement_labels[column].pack(side="left", padx=(0, 16))

        def start_queue():
            selected_indices = tuple(
                int(item_id) for item_id in exercise_table.selection()
            )
            if not selected_indices:
                messagebox.showwarning(
                    APP_TITLE,
                    "Select at least one exercise to render.",
                    parent=dialog,
                )
                return
            if not all(requirement_vars[key].get() for key in requirement_vars):
                return
            selected_exercises = [
                (
                    exercise_paths[index],
                    exercise_names[index],
                    gif_areas_by_index[index],
                )
                for index in selected_indices
            ]
            queue, skipped_exercises = self._prepare_video_render_queue(
                selected_exercises
            )
            if skipped_exercises:
                details = "\n".join(
                    f"- {name}: {error}"
                    for name, error in skipped_exercises
                )
                if not queue:
                    messagebox.showerror(
                        APP_TITLE,
                        "No selected exercises could be prepared for rendering:\n"
                        f"{details}",
                        parent=dialog,
                    )
                    return
                messagebox.showwarning(
                    APP_TITLE,
                    "These exercises could not be prepared and will be skipped:\n"
                    f"{details}",
                    parent=dialog,
                )

            try:
                import moviepy
            except ImportError:
                messagebox.showerror(
                    APP_TITLE,
                    "MoviePy is required to create exercise videos.\n"
                    "Install the project dependencies with: python -m pip install -r requirements.txt",
                    parent=dialog,
                )
                return

            blender_executable = self._find_blender_executable()
            if blender_executable is None:
                selected_executable = filedialog.askopenfilename(
                    parent=dialog,
                    title="Locate Blender",
                    filetypes=(("Blender executable", "blender.exe"),),
                )
                if not selected_executable:
                    return
                blender_executable = Path(selected_executable)
            dialog.destroy()
            self._start_video_render_queue(
                queue,
                blender_executable,
                initial_failures=skipped_exercises,
            )

        def refresh_requirements(_event=None):
            selected_indices = tuple(
                int(item_id) for item_id in exercise_table.selection()
            )
            has_selection = bool(selected_indices)
            mark_complete_button.configure(
                state="normal" if has_selection else "disabled"
            )
            mark_incomplete_button.configure(
                state="normal" if has_selection else "disabled"
            )
            requirement_vars["swedish"].set(
                has_selection
                and all(voice_status[index]["swedish"] for index in selected_indices)
            )
            requirement_vars["english"].set(
                has_selection
                and all(voice_status[index]["english"] for index in selected_indices)
            )
            requirement_vars["gif_area"].set(
                has_selection
                and all(index in gif_areas_by_index for index in selected_indices)
            )
            update_gif_area_status(selected_indices)
            for key, label in requirement_text.items():
                complete = requirement_vars[key].get()
                requirement_labels[key].configure(
                    text=f"{'✓' if complete else '✕'} {label}",
                    style=(
                        "Queue.RequirementReady.TLabel"
                        if complete
                        else "Queue.RequirementPending.TLabel"
                    ),
                )
            ready = all(variable.get() for variable in requirement_vars.values())
            render_button.configure(state="normal" if ready else "disabled")

        def select_gif_area(selected_quadrants):
            selected_indices = tuple(
                int(item_id) for item_id in exercise_table.selection()
            )
            for index in selected_indices:
                try:
                    self._set_saved_exercise_gif_area(
                        exercise_paths[index],
                        selected_quadrants,
                    )
                except (
                    OSError,
                    UnicodeError,
                    json.JSONDecodeError,
                    TypeError,
                    ValueError,
                ) as error:
                    messagebox.showerror(
                        APP_TITLE,
                        f"Could not save GIF area for "
                        f"{exercise_paths[index].name}:\n{error}",
                        parent=dialog,
                    )
                    update_status_icons()
                    refresh_requirements()
                    return
                gif_areas_by_index[index] = tuple(selected_quadrants)
            update_status_icons()
            refresh_requirements()

        mark_complete_button = ttk.Button(
            selection_controls,
            text="Mark complete",
            command=lambda: set_selected_completion(True),
            state="disabled",
        )
        mark_complete_button.pack(side="left", padx=(6, 0))
        mark_incomplete_button = ttk.Button(
            selection_controls,
            text="Mark incomplete",
            command=lambda: set_selected_completion(False),
            state="disabled",
        )
        mark_incomplete_button.pack(side="left", padx=(6, 0))

        exercise_table.bind("<<TreeviewSelect>>", refresh_requirements)

        buttons = ttk.Frame(content)
        buttons.pack(fill="x", pady=(8, 0))
        ttk.Button(buttons, text="Cancel", command=dialog.destroy).pack(side="right")
        render_button = ttk.Button(
            buttons,
            text="Render selected",
            style="Primary.TButton",
            command=start_queue,
        )
        render_button.pack(side="right", padx=(0, 6))
        render_button.configure(state="disabled")
        dialog.protocol("WM_DELETE_WINDOW", dialog.destroy)
        dialog.grab_set()

    def _saved_video_voice_status(self, path):
        try:
            with Path(path).open("r", encoding="utf-8") as exercise_file:
                exercise = json.load(exercise_file)
        except (OSError, UnicodeError, json.JSONDecodeError):
            return {"swedish": False, "english": False}
        if not isinstance(exercise, dict):
            return {"swedish": False, "english": False}

        legacy_voice_audio = exercise.get("voice_audio", "")
        voice_storage_urls = exercise.get("voice_storage_urls", {})
        exercise_id = exercise.get("firestore_exercise_id", "")
        status = {}
        for language, key, variable_name in (
            ("swedish", "voice_audio_swedish", "voice_audio_swedish_var"),
            ("english", "voice_audio_english", "voice_audio_english_var"),
        ):
            generated_audio_path = self._generated_voice_audio_path(
                exercise_id,
                key,
            )
            fallback = legacy_voice_audio or getattr(
                getattr(self, variable_name, None),
                "get",
                lambda: "",
            )().strip()
            audio_path = exercise.get(key, fallback)
            if isinstance(audio_path, str) and audio_path.strip():
                resolved_path = _resolve_audio_path(audio_path.strip())
                local_ready = bool(
                    resolved_path and Path(resolved_path).is_file()
                )
            else:
                local_ready = False
            local_ready = local_ready or bool(generated_audio_path)
            storage_field = (
                key if isinstance(voice_storage_urls, dict) and key in voice_storage_urls
                else (
                    "voice_audio"
                    if key not in exercise
                    and isinstance(voice_storage_urls, dict)
                    and "voice_audio" in voice_storage_urls
                    else None
                )
            )
            download_url = (
                voice_storage_urls.get(storage_field)
                if storage_field and isinstance(voice_storage_urls, dict)
                else None
            )
            status[language] = local_ready or bool(
                storage_field
                and is_valid_voice_download_url(
                    download_url,
                    exercise_id,
                    FIREBASE_STORAGE_BUCKET,
                    storage_field,
                    exercise.get("exercise_name"),
                )
            )
        return status

    def _generated_voice_audio_path(self, exercise_id, key):
        if not isinstance(exercise_id, str) or not exercise_id:
            return ""
        generated_exercises = getattr(
            self,
            "_generated_voice_paths_by_exercise_id",
            {},
        )
        if not isinstance(generated_exercises, dict):
            return ""
        generated_paths = generated_exercises.get(exercise_id, {})
        audio_path = generated_paths.get(key, "") if isinstance(
            generated_paths,
            dict,
        ) else ""
        if not isinstance(audio_path, str) or not audio_path.strip():
            return ""
        resolved_path = _resolve_audio_path(audio_path.strip())
        return (
            resolved_path
            if resolved_path and Path(resolved_path).is_file()
            else ""
        )

    def _saved_exercise_completion_status(self, path):
        try:
            with Path(path).open("r", encoding="utf-8") as exercise_file:
                exercise = json.load(exercise_file)
        except (OSError, UnicodeError, json.JSONDecodeError):
            return False
        return (
            isinstance(exercise, dict)
            and exercise.get("exercise_completed") is True
        )

    def _saved_exercise_gif_area(self, path):
        try:
            with Path(path).open("r", encoding="utf-8") as exercise_file:
                exercise = json.load(exercise_file)
        except (OSError, UnicodeError, json.JSONDecodeError):
            return None
        if not isinstance(exercise, dict):
            return None
        selected_quadrants = exercise.get("gif_selected_quadrants")
        if selected_quadrants is None:
            return None
        try:
            _gif_court_crop_bounds(selected_quadrants)
        except (TypeError, ValueError):
            return None
        selected_set = set(selected_quadrants)
        return tuple(
            quadrant
            for quadrant in GIF_COURT_QUADRANTS
            if quadrant in selected_set
        )

    def _update_saved_exercise_metadata(self, path, metadata):
        path = Path(path)
        if path.resolve().parent != EXERCISE_JSON_DIR.resolve():
            raise ValueError(f"'{path.name}' is not in the saved exercises folder.")
        with path.open("r", encoding="utf-8") as exercise_file:
            exercise = json.load(exercise_file)
        if (
            not isinstance(exercise, dict)
            or exercise.get("format") != "floorball-exercise"
        ):
            raise ValueError(f"'{path.name}' is not a valid saved exercise.")

        exercise.update(metadata)
        temporary_path = path.with_name(path.name + ".tmp")
        try:
            with temporary_path.open("w", encoding="utf-8") as exercise_file:
                json.dump(exercise, exercise_file, ensure_ascii=False, indent=2)
            os.replace(temporary_path, path)
        finally:
            temporary_path.unlink(missing_ok=True)

    def _set_saved_exercise_completion(self, path, completed):
        path = Path(path)
        completed = bool(completed)
        self._update_saved_exercise_metadata(
            path,
            {"exercise_completed": completed},
        )

        loaded_path = getattr(self, "_loaded_exercise_json_path", None)
        if loaded_path and Path(loaded_path).resolve() == path.resolve():
            self.exercise_completed = completed

    def _set_saved_exercise_gif_area(self, path, selected_quadrants):
        path = Path(path)
        _gif_court_crop_bounds(selected_quadrants)
        selected_set = set(selected_quadrants)
        normalized_quadrants = [
            quadrant
            for quadrant in GIF_COURT_QUADRANTS
            if quadrant in selected_set
        ]
        self._update_saved_exercise_metadata(
            path,
            {"gif_selected_quadrants": normalized_quadrants},
        )
        loaded_path = getattr(self, "_loaded_exercise_json_path", None)
        if loaded_path and Path(loaded_path).resolve() == path.resolve():
            self.gif_selected_quadrants = tuple(normalized_quadrants)
            self._mark_exercise_saved()

    def _set_current_gif_area(self, selected_quadrants):
        _gif_court_crop_bounds(selected_quadrants)
        selected_set = set(selected_quadrants)
        normalized_quadrants = tuple(
            quadrant
            for quadrant in GIF_COURT_QUADRANTS
            if quadrant in selected_set
        )
        loaded_path = getattr(self, "_loaded_exercise_json_path", None)
        if (
            loaded_path
            and Path(loaded_path).resolve().parent == EXERCISE_JSON_DIR.resolve()
        ):
            self._set_saved_exercise_gif_area(loaded_path, normalized_quadrants)
        else:
            self.gif_selected_quadrants = normalized_quadrants

    def _prepare_video_render_queue(self, selected_exercises):
        queue = []
        skipped_exercises = []
        for path, name, gif_selected_quadrants in selected_exercises:
            try:
                item = self._prepare_video_queue_item(path)
            except (OSError, TypeError, ValueError) as error:
                skipped_exercises.append((name, str(error)))
                continue
            item["gif_selected_quadrants"] = gif_selected_quadrants
            queue.append(item)
        return queue, skipped_exercises

    def _prepare_video_queue_item(self, path):
        path = Path(path)
        if path.resolve().parent != EXERCISE_JSON_DIR.resolve():
            raise ValueError(f"'{path.name}' is not in the saved exercises folder.")
        with path.open("r", encoding="utf-8") as exercise_file:
            exercise = json.load(exercise_file)
        if (
            not isinstance(exercise, dict)
            or exercise.get("format") != "floorball-exercise"
            or not isinstance(exercise.get("players"), list)
            or not isinstance(exercise.get("queues", []), list)
            or not isinstance(exercise.get("movements"), list)
        ):
            raise ValueError(f"'{path.name}' is not a valid saved exercise.")
        if not isinstance(exercise.get("firestore_exercise_id", ""), str):
            raise ValueError(f"'{path.name}' has invalid Firestore exercise ID metadata.")
        if not exercise["players"] and not exercise.get("queues"):
            raise ValueError(f"'{path.name}' does not contain any players or queues.")
        voice_storage_urls = exercise.get("voice_storage_urls", {})
        if not isinstance(voice_storage_urls, dict):
            raise ValueError(f"'{path.name}' has invalid voice Storage metadata.")
        voice_storage_content_types = exercise.get(
            "voice_storage_content_types",
            {},
        )
        if not isinstance(voice_storage_content_types, dict):
            raise ValueError(f"'{path.name}' has invalid voice Storage metadata.")

        name = exercise.get("exercise_name", path.stem)
        if not isinstance(name, str) or not name.strip():
            name = path.stem
        swedish_name = exercise.get("exercise_name_swedish", "")
        if not isinstance(swedish_name, str):
            raise ValueError(f"'{path.name}' has invalid Swedish exercise name metadata.")
        audio_paths = {}
        remote_voice_urls = {}
        remote_voice_content_types = {}
        voice_download_fields = {}
        legacy_voice_audio = exercise.get("voice_audio", "")
        for key, variable, label, fallback in (
            ("voice_intro", self.voice_intro_var, "Intro voice-over", ""),
            (
                "voice_audio_swedish",
                self.voice_audio_swedish_var,
                "Swedish voice-over",
                legacy_voice_audio,
            ),
            (
                "voice_audio_english",
                self.voice_audio_english_var,
                "English voice-over",
                legacy_voice_audio,
            ),
            ("music_audio", self.music_audio_var, "Music", ""),
        ):
            audio_path = exercise.get(
                key,
                fallback or variable.get().strip(),
            )
            if not isinstance(audio_path, str):
                raise ValueError(f"'{path.name}' has invalid {label} metadata.")
            audio_path = _resolve_audio_path(audio_path.strip())
            local_audio_path = audio_path if audio_path and Path(audio_path).is_file() else ""
            if key == "music_audio":
                if local_audio_path:
                    audio_paths[key] = local_audio_path
                elif audio_path:
                    raise FileNotFoundError(
                        f"'{path.name}' refers to a missing {label} file:\n"
                        f"{audio_path}"
                    )
                else:
                    audio_paths[key] = ""
                continue
            generated_audio_path = self._generated_voice_audio_path(
                exercise.get("firestore_exercise_id", ""),
                key,
            )
            if generated_audio_path:
                audio_paths[key] = generated_audio_path
                continue

            storage_field = (
                key
                if key in voice_storage_urls
                else "voice_audio"
                if key not in exercise and "voice_audio" in voice_storage_urls
                else None
            )
            download_url = (
                voice_storage_urls.get(storage_field)
                if storage_field is not None
                else None
            )
            if download_url and is_valid_voice_download_url(
                download_url,
                exercise.get("firestore_exercise_id", ""),
                FIREBASE_STORAGE_BUCKET,
                storage_field,
                name,
            ):
                audio_paths[key] = ""
                remote_voice_urls[storage_field] = download_url
                content_type = voice_storage_content_types.get(storage_field)
                if content_type:
                    remote_voice_content_types[storage_field] = content_type
                voice_download_fields[key] = storage_field
            elif local_audio_path:
                audio_paths[key] = local_audio_path
            elif download_url:
                raise ValueError(
                    f"'{path.name}' has an invalid Firebase URL for {label}."
                )
            elif audio_path:
                raise FileNotFoundError(
                    f"'{path.name}' refers to a missing {label} file:\n"
                    f"{audio_path}"
                )
            else:
                audio_paths[key] = ""
        if not audio_paths["music_audio"]:
            raise ValueError(f"Select a music file for '{path.name}' before rendering.")

        speed = exercise.get("video_playback_speed")
        if speed is None:
            try:
                speed = float(self.video_playback_speed_var.get()) / 100
            except (TypeError, ValueError, tk.TclError) as error:
                raise ValueError("Video speed must be a number from 10 to 100%.") from error
        if (
            isinstance(speed, bool)
            or not isinstance(speed, (int, float))
            or not math.isfinite(speed)
            or not 0.1 <= speed <= 1.0
        ):
            raise ValueError(f"'{path.name}' has an invalid video speed.")

        pause_intervals = exercise.get("pause_intervals", [])
        if not isinstance(pause_intervals, list):
            raise ValueError(f"'{path.name}' has invalid pause timing.")
        gif_area = exercise.get("gif_selected_quadrants")
        if gif_area is not None:
            try:
                _gif_court_crop_bounds(gif_area)
            except (TypeError, ValueError) as error:
                raise ValueError(f"'{path.name}' has an invalid GIF area.") from error
            gif_area_set = set(gif_area)
            gif_area = [
                quadrant
                for quadrant in GIF_COURT_QUADRANTS
                if quadrant in gif_area_set
            ]
        return {
            "path": path,
            "name": name.strip(),
            "exercise_name": name.strip(),
            "name_swedish": swedish_name.strip() or name.strip(),
            "firestore_exercise_id": exercise.get("firestore_exercise_id", ""),
            "voice_storage_urls": remote_voice_urls,
            "voice_storage_content_types": remote_voice_content_types,
            "voice_download_fields": voice_download_fields,
            "video_speed_percent": float(speed) * 100,
            "pause_intervals": deepcopy(pause_intervals),
            "gif_selected_quadrants": gif_area,
            **audio_paths,
        }

    def _start_video_render_queue(
        self,
        queue,
        blender_executable,
        initial_failures=(),
    ):
        self._video_render_queue = queue
        self._video_render_queue_index = 0
        self._video_queue_blender = blender_executable
        self._video_queue_rendered = []
        self._video_queue_failures = [
            {
                "name": name,
                "stage": "Preparation",
                "error": error,
                "partial_outputs": (),
            }
            for name, error in initial_failures
        ]
        if any(item.get("voice_download_fields") for item in queue):
            self._download_video_queue_voice_assets()
            return
        self._render_next_video_queue_item()

    def _download_video_queue_voice_assets(self):
        self._rendering_video = True
        for label in (
            "Create exercise video",
            "Create quick preview",
            "Create overview GIF",
            "Queue saved exercise videos...",
        ):
            self.render_menu.entryconfigure(label, state="disabled")
        self.status_var.set("Downloading voice files for queued exercises...")

        def worker():
            failures = []
            for item in self._video_render_queue:
                download_fields = item.get("voice_download_fields", {})
                if not download_fields:
                    continue
                try:
                    exercise = download_voice_files(
                        {
                            "firestore_exercise_id": item["firestore_exercise_id"],
                            "exercise_name": item["exercise_name"],
                            "voice_storage_urls": item["voice_storage_urls"],
                            "voice_storage_content_types": item[
                                "voice_storage_content_types"
                            ],
                        },
                        VOICE_OUTPUT_DIRECTORY,
                        FIREBASE_STORAGE_BUCKET,
                    )
                    for target_field, storage_field in download_fields.items():
                        item[target_field] = exercise[storage_field]
                except (OSError, RuntimeError, ValueError) as exception:
                    failures.append((item, str(exception)))
            self._schedule_update_callback(
                self._video_queue_voice_downloads_completed,
                failures,
            )

        threading.Thread(target=worker, daemon=True).start()

    def _video_queue_voice_downloads_completed(self, failures):
        failed_items = set()
        for item, error in failures:
            failed_items.add(id(item))
            self._record_video_queue_failure(
                item["name"],
                "Voice download",
                error,
            )
        if failed_items:
            self._video_render_queue = [
                item
                for item in self._video_render_queue
                if id(item) not in failed_items
            ]
        self._rendering_video = False
        if not self._video_render_queue:
            self._finish_video_render_queue()
            return
        self._render_next_video_queue_item()

    def _render_next_video_queue_item(self):
        if self._video_render_queue_index >= len(self._video_render_queue):
            self._finish_video_render_queue()
            return
        item = self._video_render_queue[self._video_render_queue_index]
        self._rendering_video = False
        self.status_var.set(
            f"Rendering video {self._video_render_queue_index + 1}/"
            f"{len(self._video_render_queue)}: {item['name']}"
        )
        self._launch_blender(render_mode="video", queue_item=item)
        if not self._rendering_video:
            self._video_queue_item_failed(
                item,
                "Video render",
                "Blender could not start rendering this exercise. See the error dialog for details.",
            )

    def _record_video_queue_failure(
        self,
        name,
        stage,
        error,
        partial_outputs=(),
    ):
        self._video_queue_failures.append(
            {
                "name": name,
                "stage": stage,
                "error": str(error),
                "partial_outputs": tuple(partial_outputs),
            }
        )

    def _video_queue_item_failed(
        self,
        queue_item,
        stage,
        error,
        partial_outputs=(),
    ):
        self._record_video_queue_failure(
            queue_item["name"],
            stage,
            error,
            partial_outputs,
        )
        self._rendering_video = False
        self._advance_video_render_queue()

    def _finish_video_render_queue(self):
        rendered = tuple(self._video_queue_rendered)
        failures = tuple(self._video_queue_failures)
        self._clear_video_render_queue()

        lines = [
            "Video rendering session complete.",
            "",
            f"Rendered successfully ({len(rendered)}):",
        ]
        if rendered:
            for item in rendered:
                outputs = ", ".join(
                    Path(path).name for path in item["outputs"]
                )
                lines.append(f"- {item['name']}: {outputs}")
        else:
            lines.append("- None")

        lines.extend(("", f"Failed or skipped ({len(failures)}):"))
        if failures:
            for item in failures:
                lines.append(
                    f"- {item['name']} ({item['stage']}): {item['error']}"
                )
                if item["partial_outputs"]:
                    outputs = ", ".join(
                        Path(path).name for path in item["partial_outputs"]
                    )
                    lines.append(f"  Already rendered: {outputs}")
        else:
            lines.append("- None")

        self.status_var.set(
            "Render session complete: "
            f"{len(rendered)} rendered, {len(failures)} failed or skipped."
        )
        messagebox.showinfo(
            APP_TITLE,
            "\n".join(lines),
            parent=self.root,
        )

    def _clear_video_render_queue(self):
        self._video_render_queue = []
        self._video_render_queue_index = 0
        self._video_queue_blender = None
        self._rendering_video = False
        for label in (
            "Create exercise video",
            "Create quick preview",
            "Create overview GIF",
            "Queue saved exercise videos...",
        ):
            self.render_menu.entryconfigure(label, state="normal")
        self.custom_menu.entryconfigure(
            "Render saved Blender file...",
            state="normal",
        )
        self._update_firebase_upload_menu_state()

    def _record_rendered_video_pair(
        self,
        output_paths,
        exercise_json_path,
        exercise_snapshot_path=None,
        firestore_exercise_id="",
    ):
        exercise_data = None
        try:
            if not Path(exercise_json_path).is_file() and exercise_snapshot_path:
                with Path(exercise_snapshot_path).open(
                    "r", encoding="utf-8"
                ) as exercise_file:
                    exercise_data = json.load(exercise_file)
            _write_rendered_video_paths(
                exercise_json_path,
                output_paths,
                exercise_data=exercise_data,
            )
        except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as error:
            messagebox.showerror(
                APP_TITLE,
                "The videos were created, but their paths could not be saved "
                f"to the exercise JSON:\n{error}",
            )
        self.exercise_video_paths = {
            "swedish": str(Path(output_paths[0]).resolve()),
            "english": str(Path(output_paths[1]).resolve()),
        }
        self._latest_render_firestore_id = str(firestore_exercise_id or "").strip()
        self._update_firebase_upload_menu_state()

    def _update_firebase_upload_menu_state(self):
        menu = getattr(self, "render_menu", None)
        if menu is None:
            return
        video_paths = getattr(self, "exercise_video_paths", {})
        pair_ready = all(
            video_paths.get(language)
            and Path(video_paths[language]).is_file()
            for language in ("swedish", "english")
        )
        upload_ready = (
            pair_ready
            and bool(getattr(self, "_latest_render_firestore_id", "").strip())
            and not getattr(self, "_firebase_uploading", False)
        )
        menu.entryconfigure(
            "Upload latest video pair to Firebase",
            state="normal" if upload_ready else "disabled",
        )

    def _video_queue_item_succeeded(
        self,
        output_paths,
        still_image_path=None,
        queue_item=None,
    ):
        if queue_item is not None:
            self._record_rendered_video_pair(
                output_paths,
                queue_item["path"],
                firestore_exercise_id=queue_item.get("firestore_exercise_id", ""),
            )
        if queue_item is not None:
            queue_item["video_output_paths"] = tuple(
                str(path) for path in output_paths
            )
            queue_item["still_image_path"] = (
                str(still_image_path) if still_image_path is not None else ""
            )
            self._rendering_video = False
            self.status_var.set(
                f"Creating overview GIF for {queue_item['name']} "
                f"({self._video_render_queue_index + 1}/"
                f"{len(self._video_render_queue)})"
            )
            self._launch_blender(
                render_mode="gif",
                queue_item=queue_item,
                gif_selected_quadrants=queue_item["gif_selected_quadrants"],
            )
            if not self._rendering_video:
                self._video_queue_item_failed(
                    queue_item,
                    "Overview GIF",
                    "Blender could not start rendering the GIF. See the error dialog for details.",
                    queue_item["video_output_paths"],
                )
            return

        self._advance_video_render_queue()

    def _video_queue_gif_succeeded(self, output_path, queue_item):
        queue_item["gif_path"] = str(output_path)
        outputs = list(queue_item.get("video_output_paths", ()))
        outputs.append(str(output_path))
        if queue_item.get("still_image_path"):
            outputs.append(queue_item["still_image_path"])
        self._video_queue_rendered.append(
            {
                "name": queue_item["name"],
                "outputs": tuple(outputs),
            }
        )
        self._advance_video_render_queue()

    def _advance_video_render_queue(self):
        self._video_render_queue_index += 1
        if self._video_render_queue_index >= len(self._video_render_queue):
            self._finish_video_render_queue()
            return
        self.status_var.set(
            f"Completed {self._video_render_queue_index}/"
            f"{len(self._video_render_queue)} video sets. Starting the next exercise."
        )
        self.root.after(100, self._render_next_video_queue_item)

    def _show_image_movement_dialog(self):
        dialog = tk.Toplevel(self.root)
        dialog.title("Choose arrows for generated images")
        dialog.transient(self.root)
        dialog.geometry("920x680")
        dialog.minsize(720, 500)

        content = ttk.Frame(dialog, padding=12)
        content.pack(fill="both", expand=True)
        ttk.Label(
            content,
            text=(
                "Click arrows to include or remove them. Choose a court area for the "
                "overview image; the perspective image remains full."
            ),
            wraplength=880,
        ).pack(anchor="w", pady=(0, 10))

        players = sorted(
            self.players,
            key=lambda player: (
                player.get("team", ""),
                int(player.get("number", 0)),
                player["id"],
            ),
        )
        movements_by_player = {
            player["id"]: sorted(
                (
                    move for move in self.moves
                    if move["player"] == player["id"]
                    and move["type"] not in (BALL_TO_SPACE, BALL_PICKUP)
                ),
                key=lambda move: (int(move["order"]), int(move["start_frame"])),
            )
            for player in players
        }
        player_by_order = {
            int(move["order"]): move["player"] for move in self.moves
        }

        def make_image_state():
            return {
                "players": {
                    player["id"]: tk.BooleanVar(value=True)
                    for player in players
                },
                "player_orders": {
                    int(move["order"]): tk.BooleanVar(value=True)
                    for move in self.moves
                    if move["type"] not in (
                        "PASS",
                        "SHOT",
                        BALL_TO_SPACE,
                        BALL_PICKUP,
                    )
                },
                "ball_orders": {
                    int(move["order"]): tk.BooleanVar(value=True)
                    for move in self.moves
                    if move["type"] in BALL_MOVE_TYPES
                },
                "court_region": "full",
                "court_quadrant": "bottom_left",
            }

        image_states = [make_image_state()]
        current_image = tk.IntVar(value=0)
        region_var = tk.StringVar(value="Full court")
        quadrant_var = tk.StringVar(value="Bottom-left")

        selectors = ttk.Frame(content)
        selectors.pack(fill="x", pady=(0, 8))
        ttk.Label(selectors, text="Court area:").pack(side="left")
        region_combo = ttk.Combobox(
            selectors,
            textvariable=region_var,
            values=("Full court", "Left half court", "Quarter court"),
            state="readonly",
            width=20,
        )
        region_combo.pack(side="left", padx=(6, 12))
        ttk.Label(selectors, text="Quadrant:").pack(side="left")
        quadrant_combo = ttk.Combobox(
            selectors,
            textvariable=quadrant_var,
            values=("Top-left", "Top-right", "Bottom-left", "Bottom-right"),
            state="readonly",
            width=16,
        )
        quadrant_combo.pack(side="left", padx=6)

        preview = tk.Canvas(
            content,
            height=390,
            background="#20242b",
            highlightthickness=0,
        )
        preview.pack(fill="both", expand=True)

        player_controls = ttk.Frame(content)
        player_controls.pack(fill="x", pady=(8, 0))

        image_controls = ttk.Frame(content)
        image_controls.pack(fill="x", pady=(8, 0))
        image_selector = ttk.Combobox(
            image_controls,
            state="readonly",
            width=12,
        )
        image_selector.pack(side="left", padx=(0, 8))

        def add_image():
            image_states.append(make_image_state())
            current_image.set(len(image_states) - 1)
            refresh_image_controls()

        def remove_image():
            if len(image_states) > 1:
                removed_index = current_image.get()
                image_states.pop(removed_index)
                current_image.set(min(removed_index, len(image_states) - 1))
                refresh_image_controls()

        def refresh_image_controls():
            image_selector.configure(
                values=tuple(f"Image {index + 1}" for index in range(len(image_states)))
            )
            image_selector.current(current_image.get())
            for widget in player_controls.winfo_children():
                widget.destroy()
            image_state = image_states[current_image.get()]
            ttk.Label(player_controls, text="Players:").pack(side="left", padx=(0, 6))
            for player in players:
                player_id = player["id"]
                ttk.Checkbutton(
                    player_controls,
                    text=player_id,
                    variable=image_state["players"][player_id],
                    command=draw_preview,
                ).pack(side="left", padx=2)
            update_region_controls()
            draw_preview()

        def select_image(_event=None):
            selected = image_selector.current()
            if selected >= 0:
                current_image.set(selected)
                update_region_controls()
                draw_preview()

        image_selector.bind("<<ComboboxSelected>>", select_image)

        ttk.Button(
            image_controls,
            text="Add image",
            style="Tool.TButton",
            command=add_image,
        ).pack(side="left")
        ttk.Button(
            image_controls,
            text="Remove image",
            style="Tool.TButton",
            command=remove_image,
        ).pack(side="left", padx=(6, 0))

        def set_all(value):
            image_state = image_states[current_image.get()]
            for variable in image_state["players"].values():
                variable.set(value)
            for state_key in ("player_orders", "ball_orders"):
                for variable in image_state[state_key].values():
                    variable.set(value)
            draw_preview()

        ttk.Button(
            image_controls,
            text="Select all",
            style="Tool.TButton",
            command=lambda: set_all(True),
        ).pack(side="left", padx=(12, 0))
        ttk.Button(
            image_controls,
            text="Clear all",
            style="Tool.TButton",
            command=lambda: set_all(False),
        ).pack(side="left", padx=(6, 0))
        ttk.Button(
            image_controls,
            text="Cancel",
            style="Tool.TButton",
            command=dialog.destroy,
        ).pack(side="right")

        def selected_region():
            region = region_var.get()
            if region == "Left half court":
                return "left_half", None
            if region == "Quarter court":
                return "quarter", quadrant_var.get().lower().replace("-", "_")
            return "full", None

        def update_region_controls(_event=None):
            image_state = image_states[current_image.get()]
            region = image_state.get("court_region", "full")
            region_var.set({
                "full": "Full court",
                "left_half": "Left half court",
                "quarter": "Quarter court",
            }.get(region, "Full court"))
            quadrant = image_state.get("court_quadrant", "bottom_left")
            quadrant_var.set(quadrant.replace("_", "-").title())
            quadrant_combo.configure(
                state="readonly" if region == "quarter" else "disabled"
            )

        def apply_region(_event=None):
            region, quadrant = selected_region()
            image_state = image_states[current_image.get()]
            image_state["court_region"] = region
            if quadrant:
                image_state["court_quadrant"] = quadrant
            draw_preview()

        region_combo.bind("<<ComboboxSelected>>", apply_region)
        quadrant_combo.bind("<<ComboboxSelected>>", apply_region)

        def draw_preview(_event=None):
            image_state = image_states[current_image.get()]
            preview.delete("all")
            width = max(1, preview.winfo_width())
            height = max(1, preview.winfo_height())
            margin = 30
            court_width = max(1, width - margin * 2)
            court_height = court_width * RINK_HEIGHT_M / RINK_WIDTH_M
            if court_height > height - 2 * margin:
                court_height = max(1, height - 2 * margin)
                court_width = court_height * RINK_WIDTH_M / RINK_HEIGHT_M
            x0 = (width - court_width) / 2
            y0 = (height - court_height) / 2
            x1, y1 = x0 + court_width, y0 + court_height
            region, quadrant = selected_region()
            crop_selection = {
                "court_region": region,
                "court_quadrant": quadrant or "bottom_left",
            }
            left, top, right, bottom = _image_region_bounds(crop_selection)

            def screen_point(point):
                return (
                    x0 + point[0] * court_width,
                    y1 - point[1] * court_height,
                )

            preview.create_rectangle(
                x0, y0, x1, y1, fill="#397444", outline="#e6e9ed", width=2
            )
            preview.create_line(
                (x0 + x1) / 2, y0, (x0 + x1) / 2, y1,
                fill="#d9e7dc", width=2,
            )
            preview.create_oval(
                (x0 + x1) / 2 - 22, (y0 + y1) / 2 - 22,
                (x0 + x1) / 2 + 22, (y0 + y1) / 2 + 22,
                outline="#d9e7dc", width=2,
            )
            highlight = (
                x0 + left * court_width,
                y0 + top * court_height,
                x0 + right * court_width,
                y0 + bottom * court_height,
            )
            preview.create_rectangle(
                *highlight,
                fill="#f3dc58",
                stipple="gray50",
                outline="#ffe873",
                width=3,
            )

            for player in players:
                player_id = player["id"]
                if not image_state["players"][player_id].get():
                    continue
                point = screen_point((player["x"], player["y"]))
                color = PLAYER_TEAM_COLORS.get(player.get("team"), "#d94a4a")
                preview.create_oval(
                    point[0] - 7, point[1] - 7, point[0] + 7, point[1] + 7,
                    fill=color, outline="white", width=1,
                )
                preview.create_text(
                    point[0], point[1], text=str(player.get("number", "")),
                    fill="white", font=("Segoe UI", 8, "bold"),
                )

            for player in players:
                player_id = player["id"]
                if not image_state["players"][player_id].get():
                    continue
                for move in movements_by_player[player_id]:
                    order = int(move["order"])
                    move_type = move["type"]
                    if (
                        move_type == "ROTATE"
                        or not move.get("show_path", True)
                        or not player.get("show_paths", True)
                    ):
                        continue
                    paths = []
                    if move_type not in (
                        "PASS",
                        "SHOT",
                        BALL_TO_SPACE,
                        BALL_PICKUP,
                    ):
                        paths.append(("player_orders", order, move["points"]))
                    if move_type in BALL_MOVE_TYPES:
                        path_points = move["points"]
                        if move_type == "SHOT" and len(path_points) >= 2:
                            path_points = [path_points[0], path_points[-1]]
                        elif move_type == "STEAL":
                            path_points = self._steal_ball_preview_points(move)
                        paths.append(("ball_orders", order, path_points))
                    for state_key, move_order, path in paths:
                        if len(path) < 2:
                            continue
                        enabled = image_state[state_key][move_order].get()
                        color = (
                            "#f0529c" if move_type == "SHOT"
                            else "#ffd34e" if state_key == "ball_orders"
                            else PLAYER_TEAM_COLORS.get(
                                next(
                                    (item.get("team") for item in players
                                     if item["id"] == player_id),
                                    None,
                                ),
                                "#f4f4f4",
                            )
                        )
                        tag = f"arrow_{state_key}_{move_order}"
                        coords = [
                            coordinate
                            for point in path
                            for coordinate in screen_point(point)
                        ]
                        preview.create_line(
                            *coords,
                            fill=color if enabled else "#64706a",
                            width=3 if enabled else 1,
                            dash=(
                                (6, 4) if state_key == "ball_orders" and enabled
                                else (3, 4) if not enabled
                                else None
                            ),
                            arrow=tk.LAST if enabled else tk.NONE,
                            arrowshape=(12, 14, 5),
                            tags=("selectable_arrow", tag),
                        )
                        preview.tag_bind(
                            tag,
                            "<Button-1>",
                            lambda _event, state_key=state_key, move_order=move_order:
                                toggle_arrow(state_key, move_order),
                        )
            preview.create_text(
                width / 2,
                height - 12,
                text=f"{region_var.get()} — solid arrows selected, faded paths excluded",
                fill="white",
                font=("Segoe UI", 9),
            )

        def toggle_arrow(state_key, move_order):
            variable = image_states[current_image.get()][state_key][move_order]
            variable.set(not variable.get())
            draw_preview()

        preview.bind("<Configure>", draw_preview)

        select_controls = ttk.Frame(content)
        select_controls.pack(fill="x", pady=(8, 0))

        def generate():
            selection = []
            for image_state in image_states:
                included_players = [
                    player_id for player_id, variable in image_state["players"].items()
                    if variable.get()
                ]
                included_player_set = set(included_players)
                selection.append({
                    "players": included_players,
                    "player_orders": [
                        order
                        for order, variable in image_state["player_orders"].items()
                        if variable.get() and player_by_order.get(order) in included_player_set
                    ],
                    "ball_orders": [
                        order
                        for order, variable in image_state["ball_orders"].items()
                        if variable.get() and player_by_order.get(order) in included_player_set
                    ],
                    "court_region": image_state.get("court_region", "full"),
                    "court_quadrant": image_state.get("court_quadrant", "bottom_left"),
                })
            dialog.destroy()
            self._launch_blender(
                render_mode="images",
                image_movement_selection=selection,
            )

        refresh_image_controls()
        ttk.Button(
            select_controls,
            text="Generate images",
            style="Primary.TButton",
            command=generate,
        ).pack(side="right", padx=(0, 6))
        dialog.grab_set()

    def _add_audio_picker(self, parent, label, variable):
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=2)
        ttk.Label(row, text=label).pack(anchor="w")
        controls = ttk.Frame(row)
        controls.pack(fill="x", pady=(2, 0))
        ttk.Entry(controls, textvariable=variable).pack(side="left", fill="x", expand=True)
        ttk.Button(
            controls,
            text="Browse",
            style="Compact.Tool.TButton",
            command=lambda: self._choose_audio_file(variable),
        ).pack(side="right", padx=(4, 0))

    def _choose_audio_file(self, variable):
        path = filedialog.askopenfilename(
            title="Choose audio file",
            filetypes=(("Audio files", "*.wav *.mp3 *.m4a *.aac *.ogg *.flac"), ("All files", "*.*")),
        )
        if path:
            variable.set(_portable_audio_path(path))

    def _sync_voice_audio_text_source(self, _event=None):
        widget = getattr(self, "voice_audio_text_widget", None)
        if widget is not None:
            self.voice_audio_text_source = widget.get("1.0", "end-1c").strip()

    def _set_voice_audio_text_source(self, text):
        self.voice_audio_text_source = text
        widget = getattr(self, "voice_audio_text_widget", None)
        if widget is not None:
            widget.delete("1.0", "end")
            widget.insert("1.0", text)

    def _show_elevenlabs_dialog(self):
        self._sync_voice_audio_text_source()
        try:
            configured_api_key = get_api_key()
        except RuntimeError as error:
            messagebox.showerror(APP_TITLE, str(error), parent=self.root)
            configured_api_key = ""

        dialog = tk.Toplevel(self.root)
        dialog.title("Generate voice with ElevenLabs")
        dialog.transient(self.root)
        dialog.resizable(True, True)

        content = ttk.Frame(dialog, padding=12)
        content.pack(fill="both", expand=True)
        ttk.Label(
            content,
            text="API key (environment or .env beside the app; not saved)",
        ).pack(anchor="w")
        api_key_var = tk.StringVar(value=configured_api_key)
        api_key_entry = ttk.Entry(content, textvariable=api_key_var, show="*")
        api_key_entry.pack(fill="x", pady=(2, 8))

        saved_english_text = self.voice_audio_text_english
        saved_english_name = _english_exercise_name_from_text(saved_english_text)
        english_title_var = tk.StringVar(
            value=saved_english_name or self.exercise_name_var.get().strip()
        )
        ttk.Label(content, text="Firestore exercise ID (optional)").pack(anchor="w")
        firestore_id_var = tk.StringVar(
            value=self.firestore_exercise_id_var.get().strip()
        )
        ttk.Entry(content, textvariable=firestore_id_var).pack(
            fill="x",
            pady=(2, 8),
        )

        ttk.Label(content, text="Voice (choose one or enter a voice ID)").pack(anchor="w")
        voice_row = ttk.Frame(content)
        voice_row.pack(fill="x", pady=(2, 8))
        voice_id_var = tk.StringVar()
        voice_combo = ttk.Combobox(
            voice_row,
            textvariable=voice_id_var,
            state="normal",
        )
        voice_combo.pack(side="left", fill="x", expand=True)
        voice_labels = {}
        load_voices_button = ttk.Button(voice_row, text="Load voices")
        load_voices_button.pack(side="right", padx=(5, 0))

        ttk.Label(content, text="Exercise name in Swedish (spoken first)").pack(
            anchor="w"
        )
        swedish_name_var = tk.StringVar(
            value=self.exercise_name_swedish_var.get().strip()
        )
        swedish_name_entry = ttk.Entry(content, textvariable=swedish_name_var)
        swedish_name_entry.pack(
            fill="x",
            pady=(2, 5),
        )

        source_header = ttk.Frame(content)
        source_header.pack(fill="x")
        ttk.Label(
            source_header,
            text="Swedish narration (after the name and a 1-second pause)",
        ).pack(side="left")
        translate_button = ttk.Button(
            source_header,
            text="Translate to English (local/free)",
        )
        translate_button.pack(side="right")
        source_text_widget = tk.Text(
            content,
            height=5,
            wrap="word",
            background="#303640",
            foreground="#f2f4f8",
            insertbackground="#f2f4f8",
            selectbackground="#536b88",
            selectforeground="#ffffff",
            highlightbackground="#4a5360",
            highlightcolor="#78a9f5",
        )
        source_text_widget.pack(fill="both", expand=True, pady=(2, 8))

        ttk.Label(content, text="Exercise name").pack(anchor="w")
        english_title_entry = ttk.Entry(content, textvariable=english_title_var)
        english_title_entry.pack(fill="x", pady=(2, 8))

        speech_header = ttk.Frame(content)
        speech_header.pack(fill="x")
        ttk.Label(
            speech_header,
            text="English exercise narration",
        ).pack(side="left")
        speech_text_widget = tk.Text(
            content,
            height=5,
            wrap="word",
            background="#303640",
            foreground="#f2f4f8",
            insertbackground="#f2f4f8",
            selectbackground="#536b88",
            selectforeground="#ffffff",
            highlightbackground="#4a5360",
            highlightcolor="#78a9f5",
        )
        speech_text_widget.pack(fill="both", expand=True, pady=(2, 8))

        narration_text = {
            "source": self.voice_audio_text_source,
            "english": self.voice_audio_text_english,
        }
        source_text_widget.insert(
            "1.0",
            narration_text["source"],
        )
        speech_text_widget.insert(
            "1.0",
            _english_narration_from_text(narration_text["english"]),
        )

        status_var = tk.StringVar(value="")
        ttk.Label(content, textvariable=status_var, wraplength=500).pack(
            anchor="w",
            pady=(0, 8),
        )
        buttons = ttk.Frame(content)
        buttons.pack(fill="x")
        retry_upload_button = ttk.Button(
            buttons,
            text="Retry Firebase upload",
        )
        ttk.Button(
            buttons,
            text="Cancel",
            command=lambda: close_dialog(),
        ).pack(side="right")
        generate_button = ttk.Button(
            buttons,
            text="Generate MP3",
            style="Primary.TButton",
        )
        generate_button.pack(side="right", padx=(0, 6))

        def persist_narration_texts(source_text, english_text):
            narration_text["source"] = source_text
            narration_text["english"] = english_text
            self._set_voice_audio_text_source(source_text)
            self.voice_audio_text_english = english_text

        def save_current_narration_texts():
            swedish_name = swedish_name_var.get().strip()
            if swedish_name:
                self.exercise_name_swedish_var.set(swedish_name)
            english_text = speech_text_widget.get("1.0", "end-1c").strip()
            english_name = english_title_var.get().strip()
            if english_name:
                self.exercise_name_var.set(english_name)
                self.exercise_name_english_var.set(english_name)
            self.firestore_exercise_id_var.set(firestore_id_var.get().strip())
            persist_narration_texts(
                source_text_widget.get("1.0", "end-1c").strip(),
                english_text,
            )

        def close_dialog():
            save_current_narration_texts()
            dialog.destroy()

        def finish_translation(translation, error, source_text):
            if not dialog.winfo_exists():
                return
            translate_button.configure(state="normal")
            source_text_widget.configure(state="normal")
            english_title_entry.configure(state="normal")
            speech_text_widget.configure(state="normal")
            generate_button.configure(state="normal")
            if error is not None:
                status_var.set(f"Could not translate text: {error}")
                messagebox.showerror(APP_TITLE, str(error), parent=dialog)
                return
            english_text = translation.strip()
            narration_text["source"] = source_text
            narration_text["english"] = english_text
            persist_narration_texts(source_text, english_text)
            speech_text_widget.delete("1.0", "end")
            speech_text_widget.insert("1.0", english_text)
            status_var.set(f"Translated locally with {DEFAULT_OLLAMA_MODEL}.")

        def translate():
            source_text = source_text_widget.get("1.0", "end-1c").strip()
            if not source_text:
                messagebox.showwarning(
                    APP_TITLE,
                    "Enter the Swedish text you want translated.",
                    parent=dialog,
                )
                source_text_widget.focus_set()
                return
            translate_button.configure(state="disabled")
            source_text_widget.configure(state="disabled")
            english_title_entry.configure(state="disabled")
            speech_text_widget.configure(state="disabled")
            generate_button.configure(state="disabled")
            status_var.set(f"Translating locally with {DEFAULT_OLLAMA_MODEL}...")

            def worker():
                try:
                    translation = translate_to_english(source_text)
                    result = (translation, None)
                except (ValueError, OSError) as error:
                    result = (None, error)
                self.root.after(
                    0,
                    finish_translation,
                    result[0],
                    result[1],
                    source_text,
                )

            threading.Thread(target=worker, daemon=True).start()

        translate_button.configure(command=translate)

        def finish_voice_load(voices, error):
            if not dialog.winfo_exists():
                return
            load_voices_button.configure(state="normal")
            if error is not None:
                status_var.set(f"Could not load voices: {error}")
                messagebox.showerror(APP_TITLE, str(error), parent=dialog)
                return
            voice_labels.clear()
            options = []
            for voice in sorted(voices, key=lambda item: item["name"].casefold()):
                label = f"{voice['name']} ({voice['voice_id']})"
                voice_labels[label] = voice["voice_id"]
                options.append(label)
            voice_combo.configure(values=options)
            preferred_voice = find_default_voice(voices)
            if preferred_voice is not None:
                preferred_label = (
                    f"{preferred_voice['name']} ({preferred_voice['voice_id']})"
                )
                voice_id_var.set(preferred_label)
                status_var.set(
                    f"Loaded {len(options)} voice(s); selected {DEFAULT_VOICE_NAME}."
                )
            else:
                voice_id_var.set("")
                if options:
                    status_var.set(
                        f"Default voice {DEFAULT_VOICE_NAME!r} was not found. "
                        "Choose a voice from the list."
                    )
                else:
                    status_var.set("No voices were returned by ElevenLabs.")

        def load_voices():
            api_key = api_key_var.get().strip()
            if not api_key:
                messagebox.showwarning(
                    APP_TITLE,
                    "Enter an ElevenLabs API key first.",
                    parent=dialog,
                )
                api_key_entry.focus_set()
                return
            load_voices_button.configure(state="disabled")
            status_var.set("Loading voices...")

            def worker():
                try:
                    voices = list_voices(api_key)
                    result = (voices, None)
                except (RuntimeError, ValueError, OSError) as error:
                    result = (None, error)
                self.root.after(
                    0,
                    finish_voice_load,
                    result[0],
                    result[1],
                )

            threading.Thread(target=worker, daemon=True).start()

        load_voices_button.configure(command=load_voices)

        def finish_generation(
            swedish_output_path,
            english_output_path,
            swedish_character_cost,
            english_character_cost,
            error,
            source_text,
            english_text,
        ):
            if not dialog.winfo_exists():
                return
            if error is not None:
                generate_button.configure(state="normal")
                source_text_widget.configure(state="normal")
                english_title_entry.configure(state="normal")
                speech_text_widget.configure(state="normal")
                status_var.set(f"Could not generate audio: {error}")
                messagebox.showerror(APP_TITLE, str(error), parent=dialog)
                return
            persist_narration_texts(source_text, english_text)
            english_name = english_title_var.get().strip()
            swedish_display_path = _portable_audio_path(str(swedish_output_path))
            english_display_path = _portable_audio_path(str(english_output_path))
            self.voice_audio_swedish_var.set(swedish_display_path)
            self.voice_audio_english_var.set(english_display_path)
            exercise_id = firestore_id_var.get().strip()

            def remember_generated_paths(document_id):
                if not document_id:
                    return
                generated_paths = getattr(
                    self,
                    "_generated_voice_paths_by_exercise_id",
                    {},
                )
                generated_paths[document_id] = {
                    "voice_audio_swedish": str(swedish_output_path),
                    "voice_audio_english": str(english_output_path),
                }
                self._generated_voice_paths_by_exercise_id = generated_paths

            remember_generated_paths(exercise_id)
            swedish_cost_text = (
                f"{swedish_character_cost} credits"
                if swedish_character_cost is not None
                else "not reported"
            )
            english_cost_text = (
                f"{english_character_cost} credits"
                if english_character_cost is not None
                else "not reported"
            )
            cost_summary = (
                f"ElevenLabs credits used: Swedish {swedish_cost_text}; "
                f"English {english_cost_text}."
            )
            status_var.set("Generated MP3s. Uploading both files to Firebase Storage...")
            self.status_var.set("Uploading generated voice files to Firebase Storage...")

            def finish_voice_upload(document_id, upload_error):
                if upload_error is not None:
                    message = (
                        f"Generated MP3s were saved locally, but Firebase upload "
                        f"failed: {upload_error}"
                    )
                    self.status_var.set(message)
                    if dialog.winfo_exists():
                        generate_button.configure(state="normal")
                        source_text_widget.configure(state="normal")
                        english_title_entry.configure(state="normal")
                        speech_text_widget.configure(state="normal")
                        retry_upload_button.configure(state="normal")
                        retry_upload_button.pack(side="right", padx=(0, 6))
                        status_var.set(message)
                        messagebox.showerror(APP_TITLE, message, parent=dialog)
                    return
                self.firestore_exercise_id_var.set(document_id)
                firestore_id_var.set(document_id)
                remember_generated_paths(document_id)
                self.status_var.set(
                    f"Generated and uploaded voice MP3s for {english_name}."
                )
                if dialog.winfo_exists():
                    messagebox.showinfo(
                        APP_TITLE,
                        f"{cost_summary}\n\nUploaded to Firebase Storage.\n"
                        f"Saved files:\n{swedish_display_path}\n"
                        f"{english_display_path}",
                        parent=dialog,
                    )
                    dialog.destroy()

            def upload_worker():
                try:
                    from firestore_exercise_store import save_voice_files

                    saved_document_id, _urls, _content_types = save_voice_files(
                        english_name,
                        swedish_output_path,
                        english_output_path,
                        FIREBASE_SERVICE_ACCOUNT_PATH,
                        FIREBASE_STORAGE_BUCKET,
                        document_id=exercise_id or None,
                    )
                    result = (saved_document_id, None)
                except Exception as upload_error:
                    result = (None, upload_error)
                self.root.after(
                    0,
                    finish_voice_upload,
                    result[0],
                    result[1],
                )

            threading.Thread(target=upload_worker, daemon=True).start()

        def retry_voice_upload():
            if not dialog.winfo_exists():
                return
            retry_upload_button.configure(state="disabled")
            generate_button.configure(state="disabled")
            status_var.set("Retrying Firebase upload...")
            self.status_var.set("Retrying Firebase upload...")
            upload_worker()

        retry_upload_button.configure(command=retry_voice_upload)

        def generate():
            retry_upload_button.pack_forget()
            api_key = api_key_var.get().strip()
            voice_selection = voice_id_var.get().strip()
            source_text = source_text_widget.get("1.0", "end-1c").strip()
            english_text = speech_text_widget.get("1.0", "end-1c").strip()
            if not api_key:
                messagebox.showwarning(
                    APP_TITLE,
                    "Enter an ElevenLabs API key first.",
                    parent=dialog,
                )
                api_key_entry.focus_set()
                return
            voice_id = voice_labels.get(voice_selection, voice_selection)
            if not voice_id:
                messagebox.showwarning(
                    APP_TITLE,
                    "Choose a voice or enter its voice ID.",
                    parent=dialog,
                )
                voice_combo.focus_set()
                return
            swedish_name = swedish_name_var.get().strip()
            if not swedish_name:
                messagebox.showwarning(
                    APP_TITLE,
                    "Enter the Swedish exercise name.",
                    parent=dialog,
                )
                swedish_name_entry.focus_set()
                return
            english_name = english_title_var.get().strip()
            if not english_name:
                messagebox.showwarning(
                    APP_TITLE,
                    "Enter the English exercise name.",
                    parent=dialog,
                )
                english_title_entry.focus_set()
                return
            if not source_text:
                messagebox.showwarning(
                    APP_TITLE,
                    "Enter the Swedish exercise narration.",
                    parent=dialog,
                )
                source_text_widget.focus_set()
                return
            if not english_text:
                messagebox.showwarning(
                    APP_TITLE,
                    "Enter or translate the English text to speak.",
                    parent=dialog,
                )
                speech_text_widget.focus_set()
                return
            self.exercise_name_swedish_var.set(swedish_name)
            self.exercise_name_var.set(english_name)
            self.exercise_name_english_var.set(english_name)
            self.firestore_exercise_id_var.set(firestore_id_var.get().strip())
            persist_narration_texts(source_text, english_text)
            safe_name = "".join(
                character if character.isalnum() or character in "-_ " else "_"
                for character in english_name
            ).strip().replace(" ", "_") or "exercise"
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            voice_directory = VOICE_OUTPUT_DIRECTORY
            swedish_output_path = (
                voice_directory / f"{safe_name}_swedish_{timestamp}.mp3"
            )
            english_output_path = (
                voice_directory / f"{safe_name}_english_{timestamp}.mp3"
            )
            generate_button.configure(state="disabled")
            source_text_widget.configure(state="disabled")
            english_title_entry.configure(state="disabled")
            speech_text_widget.configure(state="disabled")
            status_var.set("Generating speech...")

            def worker():
                try:
                    generated_swedish_path, swedish_character_cost = generate_speech_with_pause(
                        api_key,
                        voice_id,
                        swedish_name,
                        source_text,
                        "swedish",
                        swedish_output_path,
                    )
                    generated_english_path, english_character_cost = generate_speech_with_pause(
                        api_key,
                        voice_id,
                        english_name,
                        english_text,
                        "english",
                        english_output_path,
                    )
                    result = (
                        generated_swedish_path,
                        generated_english_path,
                        swedish_character_cost,
                        english_character_cost,
                        None,
                    )
                except (RuntimeError, OSError, ValueError, ImportError) as error:
                    result = (None, None, None, None, error)
                self.root.after(
                    0,
                    finish_generation,
                    result[0],
                    result[1],
                    result[2],
                    result[3],
                    result[4],
                    source_text,
                    english_text,
                )

            threading.Thread(target=worker, daemon=True).start()

        generate_button.configure(command=generate)
        dialog.protocol("WM_DELETE_WINDOW", close_dialog)
        dialog.grab_set()
        if configured_api_key:
            load_voices()
        else:
            api_key_entry.focus_set()

    def _show_ai_prompt_dialog(self):
        if not self.players:
            messagebox.showwarning(
                APP_TITLE,
                "Place at least one player before creating movements from a prompt.",
                parent=self.root,
            )
            return

        window = tk.Toplevel(self.root)
        window.title("Add movements from a prompt")
        window.geometry("720x640")
        window.minsize(580, 480)
        window.transient(self.root)
        window.grab_set()

        content = ttk.Frame(window, padding=12)
        content.pack(fill="both", expand=True)
        ttk.Label(
            content,
            text=f"Local model: {DEFAULT_OLLAMA_MODEL} (Ollama)",
        ).pack(anchor="w")
        ttk.Label(
            content,
            text="Describe the drill. The AI suggestion is shown for review before it is added.",
        ).pack(anchor="w", pady=(2, 8))
        prompt_text = tk.Text(
            content,
            height=5,
            wrap="word",
            background="#303640",
            foreground="#f2f4f8",
            insertbackground="#f2f4f8",
        )
        prompt_text.pack(fill="x")
        ttk.Label(
            content,
            text="Example: R1 passes to B1, who runs forward and shoots.",
        ).pack(anchor="w", pady=(3, 10))
        preview = tk.Text(
            content,
            wrap="word",
            state="disabled",
            background="#303640",
            foreground="#f2f4f8",
            insertbackground="#f2f4f8",
        )
        preview.pack(fill="both", expand=True)
        status_var = tk.StringVar(value="The suggestion runs locally on this computer.")
        ttk.Label(content, textvariable=status_var, wraplength=680).pack(anchor="w", pady=(8, 4))

        result = {"moves": None}
        buttons = ttk.Frame(content)
        buttons.pack(fill="x")
        generate_button = ttk.Button(
            buttons,
            text="Generate suggestion",
            style="Primary.TButton",
        )
        generate_button.pack(side="left")
        add_button = ttk.Button(
            buttons,
            text="Add to timeline",
            style="Tool.TButton",
            state="disabled",
        )
        add_button.pack(side="right", padx=(4, 0))
        ttk.Button(
            buttons,
            text="Close",
            style="Tool.TButton",
            command=window.destroy,
        ).pack(side="right")

        def set_preview(text):
            preview.configure(state="normal")
            preview.delete("1.0", "end")
            preview.insert("1.0", text)
            preview.configure(state="disabled")

        def add_suggestion():
            moves = result["moves"]
            if not moves:
                return
            self._record_undo()
            self.moves.extend(moves)
            self.order_var.set(max(move["order"] for move in self.moves) + 1)
            self.selected_timeline_move = moves[-1]
            self.selected_timeline_moves = [moves[-1]]
            self.frame_var.set(moves[0]["start_frame"])
            self._frame_changed()
            assignments = self._ball_move_assignments()
            missing_ball = [
                move for move in moves
                if move["type"] in ("DRIBBLE", "PASS", "SHOT")
                and move["order"] not in assignments
            ]
            if missing_ball:
                status = (
                    f"Added {len(moves)} AI-suggested movements. "
                    f"Assign a ball for {len(missing_ball)} ball action(s) before rendering."
                )
                if any(move["type"] == "PASS" for move in missing_ball):
                    messagebox.showwarning(
                        APP_TITLE,
                        "A player is passing without an assigned ball. "
                        "Assign a ball to the passer before the pass to animate it.",
                        parent=self.root,
                    )
            else:
                status = f"Added {len(moves)} AI-suggested movements to the timeline."
            self.status_var.set(status)
            window.destroy()

        def show_suggestion(suggestion, start_frame, first_order, starting_positions):
            if not window.winfo_exists():
                return
            try:
                moves = build_movement_plan(
                    suggestion,
                    self.players,
                    starting_positions,
                    start_frame,
                    first_order,
                    self._movement_duration_frames,
                )
            except (TypeError, ValueError) as error:
                status_var.set(f"Could not use the AI suggestion: {error}")
                set_preview("No movements were added.")
                prompt_text.configure(state="normal")
                generate_button.configure(state="normal")
                return

            lines = [
                f"These {len(moves)} movements will be appended sequentially "
                f"starting at frame {moves[0]['start_frame']}:",
                "",
            ]
            for move in moves:
                action = move["type"].replace("_", " ").title()
                participants = move["player"]
                if move["type"] == "PASS":
                    participants += f" to {move['receiver']}"
                route = " -> ".join(
                    f"({point[0]:.2f}, {point[1]:.2f})"
                    for point in move["points"]
                )
                line = (
                    f"{move['order']}. {action} - {participants}: "
                    f"{route}; frames {move['start_frame']}-{move['end_frame']}"
                )
                if not event.get("assignment") and move["type"] == "SHOT":
                    line += " (Saved)" if move["outcome"] == "SAVE" else " (Goal)"
                lines.append(line)
            set_preview("\n".join(lines))
            result["moves"] = moves
            add_button.configure(state="normal")
            prompt_text.configure(state="normal")
            generate_button.configure(state="normal")
            status_var.set("Review the proposed movements, then choose Add to timeline.")

        def generate_suggestion():
            prompt = prompt_text.get("1.0", "end").strip()
            if not prompt:
                messagebox.showwarning(
                    APP_TITLE,
                    "Describe the exercise you want to create.",
                    parent=window,
                )
                return

            result["moves"] = None
            add_button.configure(state="disabled")
            generate_button.configure(state="disabled")
            prompt_text.configure(state="disabled")
            status_var.set(f"Waiting for {DEFAULT_OLLAMA_MODEL}...")
            set_preview("Generating a suggestion. The first request may take a little while.")

            start_frame = max(
                self._current_frame(),
                max((int(move["end_frame"]) for move in self.moves), default=0) + 1,
            )
            starting_positions = {
                player["id"]: self._preview_position(player, start_frame)
                for player in self.players
            }
            ball_owners = {ball["player"] for ball in self.balls}
            player_context = [
                {
                    "id": player["id"],
                    "team": player.get("team"),
                    "role": player.get("role", "player"),
                    "position": list(starting_positions[player["id"]]),
                    "has_assigned_ball": player["id"] in ball_owners,
                }
                for player in self.players
            ]
            existing_movements = [
                {
                    "type": move["type"],
                    "player": move["player"],
                    "receiver": move.get("receiver"),
                    "start_frame": int(move["start_frame"]),
                    "end_frame": int(move["end_frame"]),
                }
                for move in self._timed_moves()[-40:]
            ]
            first_order = max((int(move["order"]) for move in self.moves), default=0) + 1
            goal_placement = GOAL_PLACEMENT_LABELS[self.goal_placement_var.get()]

            def request_suggestion():
                try:
                    suggestion = request_movement_suggestion(
                        prompt,
                        player_context,
                        existing_movements,
                        goal_placement,
                    )
                except (OSError, TimeoutError, TypeError, ValueError) as error:
                    self.root.after(
                        0,
                        lambda error=error: show_error(error),
                    )
                    return
                self.root.after(
                    0,
                    lambda: show_suggestion(
                        suggestion,
                        start_frame,
                        first_order,
                        starting_positions,
                    ),
                )

            threading.Thread(target=request_suggestion, daemon=True).start()

        def invalidate_suggestion(_event=None):
            prompt_text.edit_modified(False)
            if result["moves"] is not None:
                result["moves"] = None
                add_button.configure(state="disabled")
                set_preview("Prompt changed. Generate a new suggestion to review it.")
                status_var.set("Prompt changed. Generate a new suggestion to add movements.")

        def show_error(error):
            if not window.winfo_exists():
                return
            status_var.set(f"AI request failed: {error}")
            set_preview(
                f"Make sure Ollama is running and install the model with "
                f"`ollama pull {DEFAULT_OLLAMA_MODEL}`."
            )
            prompt_text.configure(state="normal")
            generate_button.configure(state="normal")

        generate_button.configure(command=generate_suggestion)
        add_button.configure(command=add_suggestion)
        prompt_text.bind("<<Modified>>", invalidate_suggestion)

    def _show_ai_full_exercise_dialog(self):
        window = tk.Toplevel(self.root)
        window.title("Create a full exercise from a prompt")
        window.geometry("720x640")
        window.minsize(580, 480)
        window.transient(self.root)
        window.grab_set()

        content = ttk.Frame(window, padding=12)
        content.pack(fill="both", expand=True)
        ttk.Label(
            content,
            text=f"Local model: {DEFAULT_OLLAMA_MODEL} (Ollama)",
        ).pack(anchor="w")
        ttk.Label(
            content,
            text=(
                "Describe the complete drill. The AI creates a title, players, and "
                "movements; review everything before replacing the current exercise."
            ),
            wraplength=680,
        ).pack(anchor="w", pady=(2, 8))
        prompt_text = tk.Text(
            content,
            height=5,
            wrap="word",
            background="#303640",
            foreground="#f2f4f8",
            insertbackground="#f2f4f8",
        )
        prompt_text.pack(fill="x")
        ttk.Label(
            content,
            text="Coordinates are normalized (0–1) with the origin at the rink’s bottom-left.",
        ).pack(anchor="w", pady=(3, 10))
        preview = tk.Text(
            content,
            wrap="word",
            state="disabled",
            background="#303640",
            foreground="#f2f4f8",
            insertbackground="#f2f4f8",
        )
        preview.pack(fill="both", expand=True)
        status_var = tk.StringVar(value="The suggestion runs locally on this computer.")
        ttk.Label(content, textvariable=status_var, wraplength=680).pack(anchor="w", pady=(8, 4))

        result = {"suggestion": None, "moves": None}
        buttons = ttk.Frame(content)
        buttons.pack(fill="x")
        generate_button = ttk.Button(
            buttons,
            text="Generate suggestion",
            style="Primary.TButton",
        )
        generate_button.pack(side="left")
        apply_button = ttk.Button(
            buttons,
            text="Replace with this exercise",
            style="Tool.TButton",
            state="disabled",
        )
        apply_button.pack(side="right", padx=(4, 0))
        ttk.Button(
            buttons,
            text="Close",
            style="Tool.TButton",
            command=window.destroy,
        ).pack(side="right")

        def set_preview(text):
            preview.configure(state="normal")
            preview.delete("1.0", "end")
            preview.insert("1.0", text)
            preview.configure(state="disabled")

        def show_suggestion(suggestion):
            if not window.winfo_exists():
                return
            try:
                first_frame = self._first_activity_frame()
                starting_positions = {
                    player["id"]: (player["x"], player["y"])
                    for player in suggestion["players"]
                }
                moves = build_movement_plan(
                    suggestion,
                    suggestion["players"],
                    starting_positions,
                    first_frame,
                    1,
                    self._movement_duration_frames,
                )
            except (TypeError, ValueError) as error:
                status_var.set(f"Could not use the AI suggestion: {error}")
                set_preview("No exercise was applied.")
                prompt_text.configure(state="normal")
                generate_button.configure(state="normal")
                return

            lines = [
                f"Exercise: {suggestion['title']}",
                f"Players ({len(suggestion['players'])}):",
            ]
            for player in suggestion["players"]:
                role = "goalkeeper" if player["role"] == "goalkeeper" else player["team"]
                lines.append(
                    f"  {player['id']} ({role}) at "
                    f"({player['x']:.2f}, {player['y']:.2f})"
                )
            lines.extend((
                "",
                f"Movements ({len(moves)}), starting at frame {first_frame} "
                f"after the 3-second label introduction:",
            ))
            for move in moves:
                participants = move["player"]
                if move["type"] == "PASS":
                    participants += f" to {move['receiver']}"
                route = " -> ".join(
                    f"({point[0]:.2f}, {point[1]:.2f})"
                    for point in move["points"]
                )
                line = (
                    f"{move['order']}. {move['type'].title()} - {participants}: "
                    f"{route}; frames {move['start_frame']}-{move['end_frame']}"
                )
                if move["type"] == "SHOT":
                    line += " (Saved)" if move["outcome"] == "SAVE" else " (Goal)"
                lines.append(line)
            set_preview("\n".join(lines))
            result["suggestion"] = suggestion
            result["moves"] = moves
            apply_button.configure(state="normal")
            prompt_text.configure(state="normal")
            generate_button.configure(state="normal")
            status_var.set(
                "Review the complete exercise, then choose Replace with this exercise."
            )

        def generate_suggestion():
            prompt = prompt_text.get("1.0", "end").strip()
            if not prompt:
                messagebox.showwarning(
                    APP_TITLE,
                    "Describe the exercise you want to create.",
                    parent=window,
                )
                return

            result["suggestion"] = None
            result["moves"] = None
            apply_button.configure(state="disabled")
            generate_button.configure(state="disabled")
            prompt_text.configure(state="disabled")
            status_var.set(f"Waiting for {DEFAULT_OLLAMA_MODEL}...")
            set_preview("Generating a complete exercise. The first request may take a little while.")
            goal_placement = GOAL_PLACEMENT_LABELS[self.goal_placement_var.get()]

            def request_suggestion():
                try:
                    suggestion = request_full_exercise_suggestion(prompt, goal_placement)
                except (OSError, TimeoutError, TypeError, ValueError) as error:
                    self.root.after(0, lambda error=error: show_error(error))
                    return
                self.root.after(0, lambda: show_suggestion(suggestion))

            threading.Thread(target=request_suggestion, daemon=True).start()

        def apply_suggestion():
            suggestion = result["suggestion"]
            moves = result["moves"]
            if suggestion is None or moves is None:
                return
            if self._apply_full_exercise_suggestion(suggestion, moves):
                window.destroy()

        def invalidate_suggestion(_event=None):
            prompt_text.edit_modified(False)
            if result["suggestion"] is not None:
                result["suggestion"] = None
                result["moves"] = None
                apply_button.configure(state="disabled")
                set_preview("Prompt changed. Generate a new exercise to review it.")
                status_var.set("Prompt changed. Generate a new suggestion before applying.")

        def show_error(error):
            if not window.winfo_exists():
                return
            status_var.set(f"AI request failed: {error}")
            set_preview(
                f"Make sure Ollama is running and install the model with "
                f"`ollama pull {DEFAULT_OLLAMA_MODEL}`."
            )
            prompt_text.configure(state="normal")
            generate_button.configure(state="normal")

        generate_button.configure(command=generate_suggestion)
        apply_button.configure(command=apply_suggestion)
        prompt_text.bind("<<Modified>>", invalidate_suggestion)

    def _apply_full_exercise_suggestion(self, suggestion, moves):
        has_content = any((
            self.players,
            self.queues,
            self.equipment,
            self.balls,
            self.moves,
            self.label_intervals,
            self.video_text_overlays,
            self.pause_intervals,
            self.voice_audio_var.get(),
            self.voice_intro_var.get(),
            self.voice_audio_text_source,
            self.voice_intro_text_source,
            self.exercise_name_var.get().strip() != "Floorball exercise",
            self.music_audio_var.get().strip()
            != (str(DEFAULT_MUSIC) if DEFAULT_MUSIC.is_file() else ""),
            self.label_intro_duration_seconds != LABEL_INTRO_DURATION_SECONDS,
        ))
        if has_content and not messagebox.askyesno(
            APP_TITLE,
            "Replace the current exercise with the reviewed AI exercise? "
            "This removes its players, movements, balls, queues, and equipment. "
            "You can undo this replacement.",
            parent=self.root,
        ):
            return False

        self._record_undo()
        self._stop_playback()
        self.players = deepcopy(suggestion["players"])
        self.queues.clear()
        self.equipment.clear()
        self.balls.clear()
        self.moves = deepcopy(moves)
        self.label_intervals.clear()
        self.video_text_overlays.clear()
        self.label_intro_duration_seconds = LABEL_INTRO_DURATION_SECONDS
        self.pause_intervals.clear()
        self.next_player = {
            team: max(
                (
                    player["number"] + 1
                    for player in self.players
                    if player["team"] == team and player["role"] != "goalkeeper"
                ),
                default=1,
            )
            for team in ("R", "B", "Y")
        }
        self.next_unnumbered = {"R": 1, "B": 1, "Y": 1}
        self.next_goalkeeper = {
            team: max(
                (
                    player["number"] + 1
                    for player in self.players
                    if player["team"] == team and player["role"] == "goalkeeper"
                ),
                default=1,
            )
            for team in ("R", "B")
        }
        self.next_coach = 1
        self.next_queue = {"R": 1, "B": 1}
        self.next_equipment = 1
        ball_action = next(
            (
                action for action in suggestion["actions"]
                if action["type"] in ("DRIBBLE", "PASS", "SHOT")
            ),
            None,
        )
        if ball_action:
            self.balls.append({
                "id": "Ball1",
                "player": ball_action["player"],
                "start_frame": 1,
            })
        self.next_ball = len(self.balls) + 1
        self.player_number_var.set("")
        self.selected_player = self.players[0]["id"]
        self.selected_queue = None
        self.selected_timeline_move = None
        self.selected_timeline_moves = []
        self.selected_timeline_ball = None
        self.selected_timeline_label_interval = None
        self.selected_timeline_text_overlay = None
        self.selected_timeline_pause = None
        self.current_stroke.clear()
        self._redraw_move = None
        self._redraw_start = None
        self._redraw_undo_state = None
        self._placing_player = None
        self._placement_start = None
        self.timeline_drag = None
        self.timeline_marquee = None
        self.receiver_var.set("—")
        self.direct_pass_var.set(False)
        self.flip_pass_var.set(False)
        self.order_var.set(max((move["order"] for move in self.moves), default=0) + 1)
        self.frame_var.set(1)
        self.timeline_speed_var.set(1.0)
        self.exercise_name_var.set(suggestion["title"])
        self.exercise_name_swedish_var.set("")
        self.exercise_name_english_var.set("")
        self.firestore_exercise_id_var.set("")
        self.exercise_video_paths = {"swedish": "", "english": ""}
        self._loaded_exercise_json_path = None
        self.gif_selected_quadrants = None
        self._latest_render_firestore_id = ""
        self._update_firebase_upload_menu_state()
        self.voice_audio_var.set("")
        self.voice_intro_var.set("")
        self._set_voice_audio_text_source("")
        self.voice_audio_text_english = ""
        self.voice_intro_text_source = ""
        self.voice_intro_text_english = ""
        self.music_audio_var.set(str(DEFAULT_MUSIC) if DEFAULT_MUSIC.is_file() else "")
        self.mode = "select"
        self._pending_video_text = None
        self._update_mode_buttons()
        self._refresh_players()
        self._frame_changed()
        self.status_var.set(f"Created '{suggestion['title']}' from the AI suggestion.")
        return True

    def _bind_canvas(self):
        self.canvas.bind("<Configure>", lambda _event: self._draw())
        self.canvas.bind("<Button-1>", self._mouse_down)
        self.canvas.bind("<B1-Motion>", self._mouse_drag)
        self.canvas.bind("<ButtonRelease-1>", self._mouse_up)
        for button in (2, 3):
            self.canvas.bind(f"<ButtonPress-{button}>", self._pan_start)
            self.canvas.bind(f"<B{button}-Motion>", self._pan_drag)
            self.canvas.bind(f"<ButtonRelease-{button}>", self._pan_end)
        self.canvas.bind("<MouseWheel>", self._pan_mousewheel)
        self.canvas.bind(
            "<Button-4>",
            lambda event: self._pan_mousewheel(event, 120),
        )
        self.canvas.bind(
            "<Button-5>",
            lambda event: self._pan_mousewheel(event, -120),
        )
        self.root.bind("<Delete>", self._delete_shortcut)

    def _install_keyboard_bindtag(self, widget):
        tags = widget.bindtags()
        if self._keyboard_bindtag not in tags:
            widget.bindtags((self._keyboard_bindtag, *tags))
        for child in widget.winfo_children():
            self._install_keyboard_bindtag(child)

    def _text_input_has_focus(self):
        root = getattr(self, "root", None)
        if root is None:
            return False
        try:
            focused_widget = root.focus_get()
        except tk.TclError:
            return False
        return isinstance(
            focused_widget,
            (tk.Entry, tk.Text, tk.Spinbox, ttk.Entry, ttk.Combobox, ttk.Spinbox),
        )

    def _toggle_start_move_at_playhead(self, _event=None):
        if _event is not None and self._text_input_has_focus():
            return None
        enabled = not self.start_move_at_playhead_var.get()
        self.start_move_at_playhead_var.set(enabled)
        self._show_shortcut_toast(enabled)
        return "break"

    def _show_shortcut_toast(self, enabled):
        self._shortcut_toast_generation += 1
        generation = self._shortcut_toast_generation
        message = (
            "Start new moves at playhead: ON"
            if enabled
            else "Start after player's previous move: ON"
        )
        self.shortcut_toast_label.configure(
            text=message
        )
        self.shortcut_toast_label.place(
            relx=1.0,
            rely=1.0,
            anchor="se",
            x=-18,
            y=-18,
        )
        self.root.after(
            1800,
            lambda: self._hide_shortcut_toast(generation),
        )

    def _hide_shortcut_toast(self, generation):
        if generation == self._shortcut_toast_generation:
            self.shortcut_toast_label.place_forget()

    def _hit_movement_path(self, x, y, tolerance=9):
        closest = None
        closest_distance = tolerance
        ball_assignments = self._ball_move_assignments()
        for move in self._timed_moves():
            player = next(
                (item for item in self.players if item["id"] == move["player"]),
                None,
            )
            if not move.get("show_path", True) or (
                move["type"] != BALL_TO_SPACE
                and player is not None
                and not player.get("show_paths", True)
            ):
                continue
            if move["type"] == "ROTATE":
                continue
            if not self._ball_path_visible(move, ball_assignments):
                continue
            points = move["points"]
            if move["type"] == "DRIBBLE":
                points = self._dribble_path(points)
            elif move["type"] == "SHOT":
                points = [points[0], points[-1]]
            canvas_points = [self._to_canvas(point) for point in points]
            for start, end in zip(canvas_points, canvas_points[1:]):
                dx, dy = end[0] - start[0], end[1] - start[1]
                length_squared = dx * dx + dy * dy
                fraction = (
                    0.0
                    if length_squared == 0
                    else max(
                        0.0,
                        min(
                            1.0,
                            ((x - start[0]) * dx + (y - start[1]) * dy)
                            / length_squared,
                        ),
                    )
                )
                distance = math.hypot(
                    x - (start[0] + fraction * dx),
                    y - (start[1] + fraction * dy),
                )
                if distance <= closest_distance:
                    closest = move
                    closest_distance = distance
        return closest

    def _begin_redraw_selected_movement(self):
        move = self.selected_timeline_move
        if move is None or not any(candidate is move for candidate in self.moves):
            self.status_var.set("Select a movement in the timeline or on the rink first.")
            return
        if len(move.get("points", [])) < 2:
            self.status_var.set("This movement does not have a redrawable path.")
            return

        self._redraw_move = move
        self._redraw_start = tuple(move["points"][0])
        self._redraw_undo_state = self._capture_undo_state()
        self.current_stroke = []
        self.selected_player = move["player"]
        self.current_move_type.set(move["type"])
        if move["type"] == BALL_TO_SPACE:
            self.move_ball_var.set(move["ball_id"])
        self._update_ball_to_space_control()
        self._update_flip_pass_control()
        self.path_style.set(
            "Straight" if move.get("path_style") == "STRAIGHT" else "Smooth"
        )
        self.receiver_var.set(
            move.get("target_player", "—")
            if move.get("type") == "STEAL"
            else move.get("receiver") or "—"
        )
        self.direct_pass_var.set(bool(move.get("direct_pass", False)))
        self.flip_pass_var.set(bool(move.get("flip_pass", False)))
        self.shot_outcome_var.set(
            "Saved" if move.get("outcome") == "SAVE" else "Goal"
        )
        self.mode = "redraw"
        self._update_action_buttons()
        self._update_receiver_state()
        self._update_shot_outcome_state()
        self._update_mode_buttons()
        self._update_player_ball_controls()
        self._draw_player_buttons()
        self._draw_receiver_buttons()
        redraw_action = (
            "drag a new arrow"
            if move["type"] == BALL_TO_SPACE
            else "drag a new path"
        )
        self.status_var.set(
            f"Redrawing #{move['order']} {move['type']}: {redraw_action}; "
            "the original start position stays fixed."
        )
        self._draw()
        self._draw_timeline()

    def _finish_redraw_selected_movement(self, event):
        move = self._redraw_move
        start = self._redraw_start
        if move is None or start is None or not self.current_stroke:
            return
        end = self._to_norm(event.x, event.y)
        if len(self.current_stroke) == 1 or (
            (end[0] - self.current_stroke[-1][0]) ** 2
            + (end[1] - self.current_stroke[-1][1]) ** 2
            > 0.000001
        ):
            self.current_stroke.append(end)
        if len(self.current_stroke) < 2 or all(
            math.hypot(point[0] - start[0], point[1] - start[1]) < 0.0001
            for point in self.current_stroke[1:]
        ):
            self.status_var.set("The path was unchanged; drag farther to redraw it.")
        else:
            points = self._format_path(
                [start, *self.current_stroke[1:]],
                straight=move["type"] in ("PASS", "SHOT", BALL_TO_SPACE),
            )
            points[0] = start
            self._record_undo(self._redraw_undo_state)
            move["points"] = points
            following_move = None
            if move["type"] not in ("PASS", "SHOT", BALL_TO_SPACE):
                following_move = min(
                    (
                        candidate for candidate in self.moves
                        if candidate is not move
                        and candidate["player"] == move["player"]
                        and int(candidate["order"]) > int(move["order"])
                        and candidate.get("points")
                    ),
                    key=lambda candidate: int(candidate["order"]),
                    default=None,
                )
            if following_move is not None:
                following_points = list(following_move["points"])
                following_points[0] = tuple(points[-1])
                following_move["points"] = following_points
                self.status_var.set(
                    f"Redrew #{move['order']} and moved the start of "
                    f"#{following_move['order']} to the new endpoint."
                )
            else:
                self.status_var.set(f"Redrew the path for #{move['order']} {move['player']}.")

        self.current_stroke = []
        self._redraw_move = None
        self._redraw_start = None
        self._redraw_undo_state = None
        self.mode = "select"
        self._update_mode_buttons()
        self._draw()
        self._draw_timeline()

    def _capture_undo_state(self):
        self._sync_voice_audio_text_source()
        return {
            "players": deepcopy(self.players),
            "queues": deepcopy(self.queues),
            "equipment": deepcopy(self.equipment),
            "balls": deepcopy(self.balls),
            "moves": deepcopy(self.moves),
            "label_intervals": deepcopy(getattr(self, "label_intervals", [])),
            "video_text_overlays": deepcopy(
                getattr(self, "video_text_overlays", [])
            ),
            "label_intro_duration_seconds": getattr(
                self,
                "label_intro_duration_seconds",
                LABEL_INTRO_DURATION_SECONDS,
            ),
            "pause_intervals": deepcopy(getattr(self, "pause_intervals", [])),
            "next_player": self.next_player.copy(),
            "next_unnumbered": self.next_unnumbered.copy(),
            "next_goalkeeper": self.next_goalkeeper.copy(),
            "next_coach": self.next_coach,
            "next_queue": self.next_queue.copy(),
            "next_equipment": self.next_equipment,
            "next_ball": self.next_ball,
            "player_number": (
                self.player_number_var.get()
                if hasattr(self, "player_number_var") else ""
            ),
            "exercise_name": self.exercise_name_var.get(),
            "exercise_name_swedish": self.exercise_name_swedish_var.get(),
            "exercise_name_english": self.exercise_name_english_var.get(),
            "exercise_completed": getattr(self, "exercise_completed", False),
            "firestore_exercise_id": self.firestore_exercise_id_var.get(),
            "exercise_video_paths": deepcopy(
                getattr(self, "exercise_video_paths", {"swedish": "", "english": ""})
            ),
            "goal_placement": self.goal_placement_var.get(),
            "goal_positions": deepcopy(
                getattr(self, "goal_positions", GOAL_SKETCH_POSITIONS)
            ),
            "goal_rotations": deepcopy(
                getattr(self, "goal_rotations", {"left": 0.0, "right": 0.0})
            ),
            "voice_audio": self.voice_audio_var.get(),
            "voice_audio_swedish": self.voice_audio_swedish_var.get(),
            "voice_audio_english": self.voice_audio_english_var.get(),
            "voice_intro": self.voice_intro_var.get(),
            "voice_audio_text_source": self.voice_audio_text_source,
            "voice_audio_text_english": self.voice_audio_text_english,
            "voice_intro_text_source": self.voice_intro_text_source,
            "voice_intro_text_english": self.voice_intro_text_english,
            "music_audio": self.music_audio_var.get(),
            "video_playback_speed": self._timeline_video_speed,
            "flip_pass": self.flip_pass_var.get(),
            "selected_player": self.selected_player,
            "selected_queue": self.selected_queue,
            "selected_equipment_id": getattr(self, "selected_equipment_id", None),
            "order": self.order_var.get(),
        }

    def _record_undo(self, state=None):
        self.undo_stack.append(state if state is not None else self._capture_undo_state())
        redo_stack = getattr(self, "redo_stack", None)
        if redo_stack is not None:
            redo_stack.clear()

    def _update_player_ball_controls(self):
        if hasattr(self, "action_buttons"):
            self._update_action_buttons()
        controls = getattr(self, "player_ball_controls", None)
        if controls is None:
            return
        is_selected_player = any(
            player["id"] == self.selected_player for player in self.players
        )
        if is_selected_player:
            controls.place(x=130, y=4)
        else:
            controls.place_forget()

    def _reset_exercise(self):
        if not self._can_replace_current_exercise("start a new exercise"):
            return
        if not self._has_unsaved_changes() and not messagebox.askyesno(
            APP_TITLE,
            "Start a new exercise? This will remove all players, movements, balls, queues, and equipment.",
            parent=self.root,
        ):
            return
        self._record_undo()
        self._stop_playback()
        self.players.clear()
        self.queues.clear()
        self.equipment.clear()
        self.balls.clear()
        self.moves.clear()
        self.label_intervals.clear()
        self.video_text_overlays.clear()
        self.label_intro_duration_seconds = LABEL_INTRO_DURATION_SECONDS
        self.pause_intervals.clear()
        self.next_player = {"R": 1, "B": 1, "Y": 1}
        self.next_unnumbered = {"R": 1, "B": 1, "Y": 1}
        self.next_goalkeeper = {"R": 1, "B": 1}
        self.next_coach = 1
        self.next_queue = {"R": 1, "B": 1}
        self.next_equipment = 1
        self.next_ball = 1
        self.player_number_var.set("")
        self.selected_player = None
        self.selected_queue = None
        self.selected_equipment_id = None
        self.selected_timeline_move = None
        self.selected_timeline_moves = []
        self.selected_timeline_ball = None
        self.selected_timeline_label_interval = None
        self.selected_timeline_text_overlay = None
        self.selected_timeline_pause = None
        self.current_stroke.clear()
        self._redraw_move = None
        self._redraw_start = None
        self._redraw_undo_state = None
        self._placing_player = None
        self._placement_start = None
        self.timeline_drag = None
        self.timeline_marquee = None
        self.receiver_var.set("—")
        self.direct_pass_var.set(False)
        self.flip_pass_var.set(False)
        self.order_var.set(1)
        self.frame_var.set(1)
        self.timeline_speed_var.set(1.0)
        self.exercise_name_var.set("Floorball exercise")
        self.exercise_name_swedish_var.set("")
        self.exercise_name_english_var.set("")
        self.firestore_exercise_id_var.set("")
        self.exercise_video_paths = {"swedish": "", "english": ""}
        self._loaded_exercise_json_path = None
        self.exercise_completed = False
        self.gif_selected_quadrants = None
        self._latest_render_firestore_id = ""
        self._update_firebase_upload_menu_state()
        self.goal_placement_var.set("None")
        self.goal_positions = deepcopy(GOAL_SKETCH_POSITIONS)
        self.goal_rotations = {"left": 0.0, "right": 0.0}
        self.selected_goal = None
        self._update_goal_rotation_controls()
        self._pending_video_text = None
        self.voice_audio_var.set("")
        self.voice_audio_swedish_var.set("")
        self.voice_audio_english_var.set("")
        self.voice_intro_var.set("")
        self._set_voice_audio_text_source("")
        self.voice_audio_text_english = ""
        self.voice_intro_text_source = ""
        self.voice_intro_text_english = ""
        self.music_audio_var.set(str(DEFAULT_MUSIC) if DEFAULT_MUSIC.is_file() else "")
        self.mode = "select"
        self._update_mode_buttons()
        self._refresh_players()
        self._frame_changed()
        self._mark_exercise_saved()
        self.status_var.set("New exercise. Place players to get started.")

    def _exercise_snapshot(self, exercise=None):
        data = self._exercise_data() if exercise is None else exercise
        return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

    def _mark_exercise_saved(self):
        self._saved_exercise_snapshot = self._exercise_snapshot()

    def _has_unsaved_changes(self):
        saved_snapshot = getattr(self, "_saved_exercise_snapshot", None)
        return (
            saved_snapshot is not None
            and self._exercise_snapshot() != saved_snapshot
        )

    def _confirm_discard_unsaved_changes(self, action):
        return messagebox.askyesno(
            APP_TITLE,
            "This exercise has unsaved changes. Save it with File > Save exercise "
            "or Export exercise JSON before continuing. Discard the changes and "
            f"{action}?",
            parent=self.root,
        )

    def _can_replace_current_exercise(self, action):
        if getattr(self, "_firestore_exercise_saving", False):
            messagebox.showwarning(
                APP_TITLE,
                "The exercise is currently being saved. Wait for the save to finish before continuing.",
                parent=self.root,
            )
            return False
        return (
            not self._has_unsaved_changes()
            or self._confirm_discard_unsaved_changes(action)
        )

    def _close_application(self):
        if not self._can_replace_current_exercise("exit"):
            return
        self.root.destroy()

    def _undo(self, _event=None):
        if _event is not None and self._text_input_has_focus():
            return None
        if not self.undo_stack:
            self.status_var.set("Nothing to undo.")
            return "break"

        redo_state = self._capture_undo_state()
        state = self.undo_stack.pop()
        self.redo_stack.append(redo_state)
        self._restore_undo_state(state)
        self.status_var.set("Undid the last action.")
        return "break"

    def _redo(self, _event=None):
        if _event is not None and self._text_input_has_focus():
            return None
        if not self.redo_stack:
            self.status_var.set("Nothing to redo.")
            return "break"

        undo_state = self._capture_undo_state()
        state = self.redo_stack.pop()
        self.undo_stack.append(undo_state)
        self._restore_undo_state(state)
        self.status_var.set("Redid the last action.")
        return "break"

    def _restore_undo_state(self, state):
        self.players = state["players"]
        self.queues = state.get("queues", [])
        self.equipment = state.get("equipment", [])
        self.balls = state.get("balls", [])
        self.moves = state["moves"]
        self.label_intervals = state.get("label_intervals", [])
        self.video_text_overlays = state.get("video_text_overlays", [])
        self.label_intro_duration_seconds = state.get(
            "label_intro_duration_seconds",
            LABEL_INTRO_DURATION_SECONDS,
        )
        self.pause_intervals = state.get("pause_intervals", [])
        self.selected_timeline_move = None
        self.selected_timeline_moves = []
        self.selected_timeline_ball = None
        self.selected_timeline_label_interval = None
        self.selected_timeline_text_overlay = None
        self.selected_timeline_pause = None
        self.timeline_marquee = None
        self.next_player = state["next_player"]
        self.next_unnumbered = state.get(
            "next_unnumbered",
            {"R": 1, "B": 1, "Y": 1},
        )
        self.next_goalkeeper = state["next_goalkeeper"]
        self.next_coach = state["next_coach"]
        self.next_queue = state.get("next_queue", {"R": 1, "B": 1})
        self.next_equipment = state.get("next_equipment", 1)
        self.next_ball = state.get("next_ball", 1)
        if hasattr(self, "player_number_var"):
            self.player_number_var.set(state.get("player_number", ""))
        self.exercise_name_var.set(state.get("exercise_name", "Floorball exercise"))
        self.exercise_name_swedish_var.set(
            state.get("exercise_name_swedish", "")
        )
        self.exercise_name_english_var.set(state.get("exercise_name_english", ""))
        self.exercise_completed = state.get("exercise_completed", False) is True
        self.firestore_exercise_id_var.set(state.get("firestore_exercise_id", ""))
        self.exercise_video_paths = deepcopy(
            state.get("exercise_video_paths", {"swedish": "", "english": ""})
        )
        self._latest_render_firestore_id = state.get("firestore_exercise_id", "").strip()
        self._update_firebase_upload_menu_state()
        self.goal_placement_var.set(state.get("goal_placement", "None"))
        self.goal_positions = deepcopy(
            state.get("goal_positions", GOAL_SKETCH_POSITIONS)
        )
        self.goal_rotations = deepcopy(
            state.get("goal_rotations", {"left": 0.0, "right": 0.0})
        )
        self._update_goal_rotation_controls()
        legacy_voice_audio = state.get("voice_audio", "")
        self.voice_audio_swedish_var.set(
            state.get("voice_audio_swedish", legacy_voice_audio)
        )
        self.voice_audio_english_var.set(
            state.get("voice_audio_english", legacy_voice_audio)
        )
        self.voice_intro_var.set(state.get("voice_intro", ""))
        self._set_voice_audio_text_source(
            state.get("voice_audio_text_source", "")
        )
        self.voice_audio_text_english = state.get("voice_audio_text_english", "")
        self.voice_intro_text_source = state.get("voice_intro_text_source", "")
        self.voice_intro_text_english = state.get("voice_intro_text_english", "")
        self.music_audio_var.set(
            state.get("music_audio", str(DEFAULT_MUSIC) if DEFAULT_MUSIC.is_file() else "")
        )
        self._timeline_video_speed = float(
            state.get("video_playback_speed", 60.0)
        )
        self.video_playback_speed_var.set(
            f"{self._timeline_video_speed:g}"
        )
        self.flip_pass_var.set(state.get("flip_pass", False))
        self.selected_player = state["selected_player"]
        self.selected_queue = state.get("selected_queue")
        self.selected_equipment_id = state.get("selected_equipment_id")
        self.order_var.set(state["order"])
        self._refresh_players()
        self._frame_changed()

    def _hide_arrows_shortcut(self, _event=None):
        if _event is not None and self._text_input_has_focus():
            return None
        self._hide_arrows_up_to_playhead()
        return "break"

    def _unhide_arrows_shortcut(self, _event=None):
        if _event is not None and self._text_input_has_focus():
            return None
        self._unhide_all_arrows()
        return "break"

    def _set_mode(self, mode):
        if self.mode == "redraw":
            self._cancel_redraw()
        if self.mode == "place_video_text":
            self._pending_video_text = None
        self.mode = mode
        self._update_mode_buttons()
        if mode == "select":
            self.status_var.set(
                "Drag players, queues, goals, or equipment to reposition."
            )
        elif mode == "place_cone_line":
            self.status_var.set(
                "Drag from a start point horizontally or vertically to place the cone line."
            )
        elif mode.startswith("add_"):
            self.selected_player = None
            self._update_player_ball_controls()
            if mode == "add_C":
                self.status_var.set("Click and drag to place a coach and set the direction they face.")
            elif mode in ("add_QR", "add_QB"):
                color = "red" if mode == "add_QR" else "blue"
                self.status_var.set(
                    f"Click and drag to place a {color} queue of "
                    f"{getattr(self, 'queue_player_count', 3)} players and set its direction."
                )
            elif mode.startswith("add_equipment_"):
                item_name = mode[len("add_equipment_"):].replace("_", " ")
                self.status_var.set(f"Click the rink to place {item_name}.")
            elif mode.startswith("add_U"):
                team_name = PLAYER_TEAM_NAMES[mode[-1]]
                self.status_var.set(
                    f"Click and drag to place an unnumbered {team_name} player."
                )
            else:
                color = PLAYER_TEAM_NAMES.get(mode[-1], "blue")
                role = "goalkeeper" if mode.startswith("add_GK") else "player"
                self.status_var.set(
                    f"Click and drag to place a {color} {role} and set the direction they face."
                )
        elif mode == "draw":
            self.status_var.set(
                "Click the selected player, then drag; each movement continues from that player's previous endpoint."
            )
        else:
            self.status_var.set(
                "Drag players or queues to reposition; drag a direction arrow to rotate."
            )
        self._draw()

    def _show_goalkeeper_menu(self):
        button = self.mode_buttons["add_GK"]
        self.goalkeeper_menu.tk_popup(button.winfo_rootx(), button.winfo_rooty() + button.winfo_height())

    def _show_cone_line_dialog(self):
        dialog = tk.Toplevel(self.root)
        dialog.title("Place a cone line")
        dialog.transient(self.root)
        dialog.resizable(False, False)
        dialog.grab_set()
        ttk.Label(
            dialog,
            text="Choose the line span and cone count:",
            padding=(16, 14, 16, 8),
        ).pack(anchor="w")
        ttk.Label(
            dialog,
            text="The line follows the rink's horizontal or vertical axis.",
            padding=(16, 0, 16, 10),
        ).pack(anchor="w")
        for label, span_fraction, count in (
            ("Planbredd — 10 cones", 1.0, 10),
            ("½ planbredd — 5 cones", 0.5, 5),
        ):
            ttk.Button(
                dialog,
                text=label,
                command=lambda span=span_fraction, number=count: self._start_cone_line(
                    dialog,
                    span,
                    number,
                ),
            ).pack(fill="x", padx=16, pady=4)
        ttk.Button(
            dialog,
            text="Cancel",
            command=dialog.destroy,
        ).pack(anchor="e", padx=16, pady=(8, 14))
        dialog.protocol("WM_DELETE_WINDOW", dialog.destroy)
        dialog.bind("<Escape>", lambda _event: dialog.destroy())

    def _start_cone_line(self, dialog, span_fraction, count):
        dialog.destroy()
        self._cone_line_span_fraction = span_fraction
        self._cone_line_count = count
        self._cone_line_drag_start = None
        self._cone_line_drag_current = None
        self._set_mode("place_cone_line")

    def _show_unnumbered_menu(self):
        button = self.mode_buttons["add_U"]
        self.unnumbered_menu.tk_popup(
            button.winfo_rootx(),
            button.winfo_rooty() + button.winfo_height(),
        )

    def _show_queue_size_menu(self, team):
        self.queue_size_team = team
        button = self.mode_buttons["add_Q" + team]
        self.queue_size_menu.tk_popup(
            button.winfo_rootx(),
            button.winfo_rooty() + button.winfo_height(),
        )

    def _set_queue_size(self, player_count):
        self.queue_player_count = player_count
        team = self.queue_size_team
        if team in ("R", "B"):
            self._set_mode("add_Q" + team)

    def _place_standard_goalkeepers(self):
        existing = {
            team: [
                player for player in self.players
                if player.get("role") == "goalkeeper" and player["team"] == team
            ]
            for team in STANDARD_GOALKEEPER_POSITIONS
        }
        if any(len(players) > 1 for players in existing.values()):
            self.status_var.set(
                "There can only be one goalkeeper per team to place both at standard positions."
            )
            return

        self._record_undo()
        frame = self._current_frame()
        for team, (x, y, facing_degrees) in STANDARD_GOALKEEPER_POSITIONS.items():
            goalkeepers = existing[team]
            if goalkeepers:
                player = goalkeepers[0]
            else:
                number = self.next_goalkeeper[team]
                while any(
                    player["id"] == f"{team}GK{number}"
                    for player in self.players
                ):
                    number += 1
                self.next_goalkeeper[team] = number + 1
                player = {
                    "id": f"{team}GK{number}",
                    "team": team,
                    "number": number,
                    "role": "goalkeeper",
                    "facing_degrees": facing_degrees,
                    "keyframes": [],
                }
                self.players.append(player)

            player["x"], player["y"] = x, y
            player["facing_degrees"] = facing_degrees
            keyframes = player.setdefault("keyframes", [])
            keyframe = next(
                (item for item in keyframes if item["frame"] == frame),
                None,
            )
            if keyframe is None:
                keyframe = {"frame": frame}
                keyframes.append(keyframe)
            keyframe["x"], keyframe["y"] = x, y
            keyframes.sort(key=lambda item: item["frame"])

        self.mode = "select"
        self._placing_player = None
        self._placement_start = None
        self.current_stroke.clear()
        self._update_mode_buttons()
        self._refresh_players()
        self._draw()
        self.status_var.set("Both goalkeepers placed at their standard positions.")

    def _update_mode_buttons(self):
        for button_mode, button in self.mode_buttons.items():
            selected = (
                self.mode.startswith("add_GK")
                if button_mode == "add_GK"
                else self.mode.startswith("add_U")
                if button_mode == "add_U"
                else button_mode == self.mode
            )
            button.state(["selected"] if selected else ["!selected"])

    def _canvas_rect(self):
        width = max(1, self.canvas.winfo_width() - MARGIN * 2)
        height = max(1, self.canvas.winfo_height() - MARGIN * 2)
        aspect = self.background_source.width / self.background_source.height
        if width / height > aspect:
            width = height * aspect
        else:
            height = width / aspect
        left = (self.canvas.winfo_width() - width) / 2
        top = (self.canvas.winfo_height() - height) / 2
        return left, top, left + width, top + height

    def _zoomed_canvas_rect(self):
        left, top, right, bottom = self._canvas_rect()
        center_x = (left + right) / 2
        center_y = (top + bottom) / 2
        half_width = (right - left) * self.view_zoom / 2
        half_height = (bottom - top) * self.view_zoom / 2
        pan_x = getattr(self, "view_pan_x", 0.0)
        pan_y = getattr(self, "view_pan_y", 0.0)
        return (
            center_x + pan_x - half_width,
            center_y + pan_y - half_height,
            center_x + pan_x + half_width,
            center_y + pan_y + half_height,
        )

    def _canvas_scale_factor(self, rink_rect=None):
        if rink_rect is None:
            rink_rect = self._zoomed_canvas_rect()
        left, top, right, bottom = rink_rect
        return min(
            (right - left) / CANVAS_REFERENCE_WIDTH,
            (bottom - top) / CANVAS_REFERENCE_HEIGHT,
        )

    def _set_view_zoom(self, zoom):
        self.view_zoom = max(0.6, min(3.0, round(float(zoom), 2)))
        self.view_zoom_var.set(f"{round(self.view_zoom * 100)}%")
        self._draw()

    def _reset_view(self):
        self.view_pan_x = 0.0
        self.view_pan_y = 0.0
        self._set_view_zoom(1.0)

    def _zoom_view(self, amount):
        self._set_view_zoom(self.view_zoom + amount)

    def _pan_start(self, event):
        self.view_pan_drag = (event.x, event.y)
        self.canvas.configure(cursor="fleur")
        return "break"

    def _pan_drag(self, event):
        if self.view_pan_drag is None:
            return
        previous_x, previous_y = self.view_pan_drag
        self.view_pan_x += event.x - previous_x
        self.view_pan_y += event.y - previous_y
        self.view_pan_drag = (event.x, event.y)
        self._draw()
        return "break"

    def _pan_end(self, _event):
        if self.view_pan_drag is not None:
            self.view_pan_drag = None
            self.canvas.configure(cursor="")
        return "break"

    def _pan_mousewheel(self, event, delta=None):
        wheel_delta = getattr(event, "delta", 0) if delta is None else delta
        horizontal_delta = getattr(event, "deltaX", 0)
        vertical_delta = getattr(event, "deltaY", 0)
        shift_pressed = bool(getattr(event, "state", 0) & 0x0001)
        if horizontal_delta or vertical_delta:
            if shift_pressed:
                zoom_delta = vertical_delta or horizontal_delta
                self._zoom_view(float(zoom_delta) * 0.01)
                return "break"
            else:
                self.view_pan_x -= float(horizontal_delta) * 0.5
                self.view_pan_y -= float(vertical_delta) * 0.5
        elif wheel_delta:
            distance = float(wheel_delta) * (0.15 if shift_pressed else 0.5)
            if shift_pressed:
                self.view_pan_x -= distance
            else:
                self.view_pan_y -= distance
        else:
            return "break"
        self._draw()
        return "break"

    def _to_norm(self, x, y):
        left, top, right, bottom = self._zoomed_canvas_rect()
        return (
            max(0.0, min(1.0, (x - left) / (right - left))),
            max(0.0, min(1.0, (bottom - y) / (bottom - top))),
        )

    def _to_canvas(self, point):
        left, top, right, bottom = self._zoomed_canvas_rect()
        x, y = point
        return left + x * (right - left), bottom - y * (bottom - top)

    @staticmethod
    def _shot_arrowhead(start, end, length=14, half_width=6):
        dx, dy = end[0] - start[0], end[1] - start[1]
        distance = math.hypot(dx, dy)
        if distance == 0:
            return None
        ux, uy = dx / distance, dy / distance
        base = (end[0] - length * ux, end[1] - length * uy)
        perpendicular = (-uy, ux)
        return (
            (base[0] + half_width * perpendicular[0], base[1] + half_width * perpendicular[1]),
            (base[0] - half_width * perpendicular[0], base[1] - half_width * perpendicular[1]),
        )

    def _visible_goal_sides(self):
        placement = GOAL_PLACEMENT_LABELS[self.goal_placement_var.get()]
        return (
            ("left", "right") if placement == "both"
            else (placement,) if placement in GOAL_SKETCH_POSITIONS
            else ()
        )

    def _goal_rotation_degrees(self, side):
        return float(
            getattr(self, "goal_rotations", {}).get(side, 0.0)
        )

    def _goal_canvas_point(self, side, point, rink_rect):
        x1, y1, x2, y2 = self._goal_marker_rect(side, rink_rect)
        center_x = (x1 + x2) / 2
        center_y = (y1 + y2) / 2
        angle = -math.radians(self._goal_rotation_degrees(side))
        cosine = math.cos(angle)
        sine = math.sin(angle)
        dx, dy = point[0] - center_x, point[1] - center_y
        return (
            center_x + dx * cosine - dy * sine,
            center_y + dx * sine + dy * cosine,
        )

    def _goal_marker_corners(self, side, rink_rect):
        x1, y1, x2, y2 = self._goal_marker_rect(side, rink_rect)
        return tuple(
            self._goal_canvas_point(side, point, rink_rect)
            for point in ((x1, y1), (x2, y1), (x2, y2), (x1, y2))
        )

    def _update_goal_rotation_controls(self):
        selected = getattr(self, "selected_goal", None)
        is_visible = selected in self._visible_goal_sides()
        if hasattr(self, "goal_rotation_label"):
            self.goal_rotation_label.configure(
                text=(
                    f"{selected.title()} goal angle:"
                    if is_visible
                    else "Select a goal to rotate:"
                )
            )
        if hasattr(self, "goal_rotation_spinbox"):
            self.goal_rotation_spinbox.configure(
                state="normal" if is_visible else "disabled"
            )
        if hasattr(self, "goal_rotation_apply_button"):
            self.goal_rotation_apply_button.configure(
                state="normal" if is_visible else "disabled"
            )
        if is_visible:
            self.goal_rotation_var.set(
                f"{self._goal_rotation_degrees(selected):g}"
            )

    def _goal_placement_changed(self, _event=None):
        self._update_goal_rotation_controls()
        self._draw()

    def _apply_selected_goal_rotation(self):
        side = getattr(self, "selected_goal", None)
        if side not in self._visible_goal_sides():
            self.status_var.set("Select a visible goal before changing its angle.")
            return
        try:
            degrees = float(self.goal_rotation_var.get())
        except (tk.TclError, TypeError, ValueError):
            self.status_var.set("Enter a valid goal angle between -180 and 180 degrees.")
            return
        if not math.isfinite(degrees) or not -180 <= degrees <= 180:
            self.status_var.set("Enter a valid goal angle between -180 and 180 degrees.")
            return
        if math.isclose(degrees, self._goal_rotation_degrees(side)):
            self.status_var.set(f"{side.title()} goal angle is already {degrees:g}°.")
            return
        self._record_undo()
        self.goal_rotations[side] = degrees
        self._draw()
        self.status_var.set(f"Set the {side} goal angle to {degrees:g}°.")

    def _goal_marker_rect(self, side, rink_rect):
        left, top, right, bottom = rink_rect
        scale = self._canvas_scale_factor(rink_rect)
        goal_depth = max(
            10 * scale,
            (right - left) * 1.15 * GOAL_SKETCH_DEPTH_SCALE / RINK_WIDTH_M,
        )
        goal_width = max(
            28 * scale,
            (bottom - top) * 1.6 / RINK_HEIGHT_M,
        )
        center_x, center_y = self._to_canvas(
            getattr(self, "goal_positions", GOAL_SKETCH_POSITIONS)[side]
        )
        return (
            center_x - goal_depth / 2,
            center_y - goal_width / 2,
            center_x + goal_depth / 2,
            center_y + goal_width / 2,
        )

    def _small_goal_marker_rect(self, item, rink_rect):
        left, top, right, bottom = rink_rect
        scale = self._canvas_scale_factor(rink_rect)
        goal_depth = 0.5 * max(
            10 * scale,
            (right - left) * 1.15 * GOAL_SKETCH_DEPTH_SCALE / RINK_WIDTH_M,
        )
        goal_width = 0.5 * max(
            28 * scale,
            (bottom - top) * 1.6 / RINK_HEIGHT_M,
        )
        center_x, center_y = self._to_canvas((item["x"], item["y"]))
        return (
            center_x - goal_depth / 2,
            center_y - goal_width / 2,
            center_x + goal_depth / 2,
            center_y + goal_width / 2,
        )

    def _small_goal_canvas_point(self, item, point, rink_rect):
        x1, y1, x2, y2 = self._small_goal_marker_rect(item, rink_rect)
        center_x = (x1 + x2) / 2
        center_y = (y1 + y2) / 2
        angle = -math.radians(float(item.get("facing_degrees", 0.0)))
        cosine = math.cos(angle)
        sine = math.sin(angle)
        dx, dy = point[0] - center_x, point[1] - center_y
        return (
            center_x + dx * cosine - dy * sine,
            center_y + dx * sine + dy * cosine,
        )

    def _small_goal_facing_handle_points(self, item, rink_rect):
        x1, y1, x2, y2 = self._small_goal_marker_rect(item, rink_rect)
        center_x, center_y = self._to_canvas((item["x"], item["y"]))
        scale = self._canvas_scale_factor(rink_rect)
        start_offset = max(x2 - x1, y2 - y1) / 2 + 5 * scale
        end_offset = start_offset + 18 * scale
        angle = math.radians(float(item.get("facing_degrees", 0.0)))
        return (
            (
                center_x + start_offset * math.cos(angle),
                center_y - start_offset * math.sin(angle),
            ),
            (
                center_x + end_offset * math.cos(angle),
                center_y - end_offset * math.sin(angle),
            ),
        )

    def _clamp_small_goal_position(self, item, point):
        rink_rect = self._zoomed_canvas_rect()
        left, top, right, bottom = rink_rect
        center_x, center_y = self._to_canvas((item["x"], item["y"]))
        x1, y1, x2, y2 = self._small_goal_marker_rect(item, rink_rect)
        corners = tuple(
            self._small_goal_canvas_point(item, corner, rink_rect)
            for corner in ((x1, y1), (x2, y1), (x2, y2), (x1, y2))
        )
        half_width = max(abs(x - center_x) for x, _ in corners) / (right - left)
        half_height = max(abs(y - center_y) for _, y in corners) / (bottom - top)
        return (
            max(half_width, min(1 - half_width, point[0])),
            max(half_height, min(1 - half_height, point[1])),
        )

    def _draw_small_goal_marker(self, item, rink_rect, selected=False):
        x1, y1, x2, y2 = self._small_goal_marker_rect(item, rink_rect)
        corners = tuple(
            self._small_goal_canvas_point(item, point, rink_rect)
            for point in ((x1, y1), (x2, y1), (x2, y2), (x1, y2))
        )
        scale = self._canvas_scale_factor(rink_rect)
        line_width = max(1, round(scale))
        outline = "#e5aa28" if selected else "#d9dce0"
        self.canvas.create_polygon(
            *(coordinate for point in corners for coordinate in point),
            fill="#263544",
            outline=outline,
            width=line_width,
        )
        for fraction in (1 / 3, 2 / 3):
            for point_pair in (
                ((x1 + (x2 - x1) * fraction, y1),
                 (x1 + (x2 - x1) * fraction, y2)),
                ((x1, y1 + (y2 - y1) * fraction),
                 (x2, y1 + (y2 - y1) * fraction)),
            ):
                start = self._small_goal_canvas_point(
                    item, point_pair[0], rink_rect
                )
                end = self._small_goal_canvas_point(
                    item, point_pair[1], rink_rect
                )
                self.canvas.create_line(
                    *start,
                    *end,
                    fill="#a8bacb",
                    width=max(1, round(scale * 0.7)),
                )
        opening_start = self._small_goal_canvas_point(item, (x2, y1), rink_rect)
        opening_end = self._small_goal_canvas_point(item, (x2, y2), rink_rect)
        self.canvas.create_line(
            *opening_start,
            *opening_end,
            fill="#cf302a",
            width=max(1, round(2 * scale)),
        )
        if selected:
            handle_start, handle_end = self._small_goal_facing_handle_points(
                item,
                rink_rect,
            )
            self.canvas.create_line(
                *handle_start,
                *handle_end,
                fill="#ffffff",
                width=max(1, round(2 * scale)),
                arrow=tk.LAST,
                arrowshape=tuple(
                    max(1, round(value * scale)) for value in (8, 9, 3)
                ),
            )

    def _hit_goal(self, x, y):
        rink_rect = self._zoomed_canvas_rect()
        for side in reversed(self._visible_goal_sides()):
            x1, y1, x2, y2 = self._goal_marker_rect(side, rink_rect)
            center_x, center_y = (x1 + x2) / 2, (y1 + y2) / 2
            angle = math.radians(self._goal_rotation_degrees(side))
            dx, dy = x - center_x, y - center_y
            local_x = center_x + dx * math.cos(angle) - dy * math.sin(angle)
            local_y = center_y + dx * math.sin(angle) + dy * math.cos(angle)
            if x1 <= local_x <= x2 and y1 <= local_y <= y2:
                return side
        return None

    def _clamp_goal_position(self, side, point):
        rink_rect = self._zoomed_canvas_rect()
        left, top, right, bottom = rink_rect
        center_x, center_y = self._to_canvas(
            getattr(self, "goal_positions", GOAL_SKETCH_POSITIONS)[side]
        )
        offsets = [
            (x - center_x, y - center_y)
            for x, y in self._goal_marker_corners(side, rink_rect)
        ]
        half_width = max(abs(x) for x, _ in offsets) / (right - left)
        half_height = max(abs(y) for _, y in offsets) / (bottom - top)
        return (
            max(half_width, min(1 - half_width, point[0])),
            max(half_height, min(1 - half_height, point[1])),
        )

    def _draw_goal_markers(self, rink_rect):
        scale = self._canvas_scale_factor(rink_rect)
        for side in self._visible_goal_sides():
            x1, y1, x2, y2 = self._goal_marker_rect(side, rink_rect)
            goal_depth = x2 - x1
            goal_width = y2 - y1
            corners = self._goal_marker_corners(side, rink_rect)
            outline = (
                "#fff15a"
                if getattr(self, "selected_goal", None) == side
                else "#f2f4f8"
            )
            if math.isclose(self._goal_rotation_degrees(side) % 360, 0.0):
                self.canvas.create_rectangle(
                    x1,
                    y1,
                    x2,
                    y2,
                    fill="#263544",
                    outline=outline,
                    width=max(1, round(scale)),
                )
            else:
                self.canvas.create_polygon(
                    *(coordinate for point in corners for coordinate in point),
                    fill="#263544",
                    outline=outline,
                    width=max(1, round(scale)),
                )
            for fraction in (1 / 3, 2 / 3):
                vertical_start = self._goal_canvas_point(
                    side,
                    (x1 + goal_depth * fraction, y1),
                    rink_rect,
                )
                vertical_end = self._goal_canvas_point(
                    side,
                    (x1 + goal_depth * fraction, y2),
                    rink_rect,
                )
                horizontal_start = self._goal_canvas_point(
                    side,
                    (x1, y1 + goal_width * fraction),
                    rink_rect,
                )
                horizontal_end = self._goal_canvas_point(
                    side,
                    (x2, y1 + goal_width * fraction),
                    rink_rect,
                )
                dash = tuple(max(1, round(2 * scale)) for _ in range(2))
                self.canvas.create_line(
                    *vertical_start, *vertical_end, fill="#8293a2", dash=dash,
                    width=max(1, round(scale)),
                )
                self.canvas.create_line(
                    *horizontal_start, *horizontal_end, fill="#8293a2", dash=dash,
                    width=max(1, round(scale)),
                )
            opening_x = x2 if side == "left" else x1
            opening_start = self._goal_canvas_point(
                side,
                (opening_x, y1),
                rink_rect,
            )
            opening_end = self._goal_canvas_point(
                side,
                (opening_x, y2),
                rink_rect,
            )
            self.canvas.create_line(
                *opening_start,
                *opening_end,
                fill="#ff5555",
                width=max(1, round(2 * scale)),
            )
            post_radius = max(3 * scale, goal_width * 0.06)
            for post_x, post_y in ((opening_x, y1), (opening_x, y2)):
                post_x, post_y = self._goal_canvas_point(
                    side,
                    (post_x, post_y),
                    rink_rect,
                )
                self.canvas.create_oval(
                    opening_x - post_radius,
                    post_y - post_radius,
                    opening_x + post_radius,
                    post_y + post_radius,
                    fill="#ff5555",
                    outline="#ffffff",
                    width=max(1, round(scale)),
                )

    def _draw(self):
        if not hasattr(self, "canvas"):
            return
        self.canvas.delete("all")
        left, top, right, bottom = self._zoomed_canvas_rect()
        image_size = (max(1, round(right - left)), max(1, round(bottom - top)))
        if self.background_size != image_size:
            resized = self.background_source.resize(image_size, Image.Resampling.LANCZOS)
            self.background_photo = ImageTk.PhotoImage(resized)
            self.background_size = image_size
        scale = self._canvas_scale_factor((left, top, right, bottom))
        thin_line = max(1, round(scale))
        normal_line = max(1, round(2 * scale))
        bold_line = max(1, round(3 * scale))
        arrow_shape = tuple(max(1, round(value * scale)) for value in (5, 6, 2))
        movement_arrow_shape = tuple(
            max(1, round(value * scale)) for value in (12, 14, 5)
        )
        movement_dash = tuple(max(1, round(value * scale)) for value in (5, 4))
        self.canvas.create_image(left, top, anchor="nw", image=self.background_photo)
        self._draw_goal_markers((left, top, right, bottom))
        frame = self._current_frame()

        for player in self.players:
            if not player.get("show_paths", True):
                continue
            x, y = self._to_canvas((player["x"], player["y"]))
            radius = 14 * scale
            facing = math.radians(self._preview_facing_degrees(player, frame))
            start = (
                x + (radius + 2 * scale) * math.cos(facing),
                y - (radius + 2 * scale) * math.sin(facing),
            )
            end = (
                x + (radius + 16 * scale) * math.cos(facing),
                y - (radius + 16 * scale) * math.sin(facing),
            )
            self.canvas.create_line(
                *start, *end, fill="white", width=normal_line, arrow=tk.LAST,
                arrowshape=arrow_shape,
            )
        for queue in self.queues:
            x, y = self._to_canvas((queue["x"], queue["y"]))
            facing = math.radians(queue.get("facing_degrees", 0.0))
            dx, dy = math.cos(facing), -math.sin(facing)
            self.canvas.create_line(
                x + 34 * QUEUE_ICON_SCALE * scale * dx,
                y + 34 * QUEUE_ICON_SCALE * scale * dy,
                x + 50 * QUEUE_ICON_SCALE * scale * dx,
                y + 50 * QUEUE_ICON_SCALE * scale * dy,
                fill="white", width=normal_line, arrow=tk.LAST, arrowshape=arrow_shape,
            )
        for item in self.equipment:
            x, y = self._to_canvas((item["x"], item["y"]))
            if item["type"] == "CONE":
                self.canvas.create_polygon(
                    x, y - 10 * scale, x - 8 * scale, y + 8 * scale,
                    x + 8 * scale, y + 8 * scale,
                    fill="#ff8c32", outline="white", width=thin_line,
                )
                self.canvas.create_oval(
                    x - 8 * scale, y + 5 * scale,
                    x + 8 * scale, y + 9 * scale,
                    fill="#f3f4f6", outline="#d5d9df", width=thin_line,
                )
            elif item["type"] == "BALL":
                self._draw_floorball_icon(self.canvas, x, y, radius=6 * scale)
            elif item["type"] == "SMALL_GOAL":
                self._draw_small_goal_marker(
                    item,
                    (left, top, right, bottom),
                    selected=item.get("id") == getattr(self, "selected_equipment_id", None),
                )
            else:
                for dx, dy in ((-7, 4), (7, 4), (0, -7)):
                    self._draw_floorball_icon(
                        self.canvas,
                        x + dx * scale,
                        y + dy * scale,
                        radius=5 * scale,
                    )
            if item.get("id") == getattr(self, "selected_equipment_id", None):
                radius = 14 * scale
                self.canvas.create_oval(
                    x - radius,
                    y - radius,
                    x + radius,
                    y + radius,
                    outline="#e5aa28",
                    width=normal_line,
                )

        line_start = getattr(self, "_cone_line_drag_start", None)
        line_current = getattr(self, "_cone_line_drag_current", None)
        if line_start is not None and line_current is not None:
            positions = cone_line_positions(
                self._to_norm(*line_start),
                self._to_norm(*line_current),
                self._cone_line_span_fraction,
                self._cone_line_count,
                CONE_LINE_PLAYABLE_BOUNDS,
            )
            if positions:
                first = self._to_canvas(positions[0])
                last = self._to_canvas(positions[-1])
                self.canvas.create_line(
                    *first,
                    *last,
                    fill="#ffffff",
                    width=normal_line,
                    dash=movement_dash,
                )
                for position in positions:
                    x, y = self._to_canvas(position)
                    self.canvas.create_polygon(
                        x,
                        y - 6 * scale,
                        x - 5 * scale,
                        y + 5 * scale,
                        x + 5 * scale,
                        y + 5 * scale,
                        fill="#ff8c32",
                        outline="#ffffff",
                        width=thin_line,
                    )

        players_by_id = {item["id"]: item for item in self.players}
        ball_assignments = self._ball_move_assignments()
        for move in self._timed_moves():
            if move["type"] == BALL_PICKUP:
                continue
            player = players_by_id.get(move["player"])
            if not move.get("show_path", True) or (
                move["type"] != BALL_TO_SPACE
                and player is not None
                and not player.get("show_paths", True)
            ):
                continue
            if not self._ball_path_visible(move, ball_assignments):
                continue
            if move["type"] == "ROTATE":
                continue
            path_points = move["points"]
            if move["type"] == "PASS":
                path_points = self._pass_preview_points(move)
            elif move["type"] == "DRIBBLE":
                path_points = self._dribble_path(path_points)
            points = [self._to_canvas(p) for p in path_points]
            if len(points) >= 2:
                is_shot = move["type"] == "SHOT"
                is_dribble = move["type"] == "DRIBBLE"
                if is_shot:
                    points = [points[0], points[-1]]
                color = (
                    "#f0529c"
                    if is_shot
                    else "#f4c542"
                    if move["type"] == BALL_TO_SPACE
                    else self._movement_color(move)
                )
                dash = movement_dash if move["type"] in ("PASS", BALL_TO_SPACE) else None
                flat = [coordinate for point in points for coordinate in point]
                active = move["start_frame"] <= frame <= move["end_frame"]
                selected = any(
                    move is selected_move
                    for selected_move in getattr(self, "selected_timeline_moves", [])
                ) or move is getattr(self, "selected_timeline_move", None)
                width = max(
                    1,
                    round((6 if selected else 4 if active else 2) * scale),
                )
                if is_shot or is_dribble:
                    self.canvas.create_line(
                        *flat, fill=color, width=width,
                        dash=movement_dash if is_shot else None,
                    )
                    arrow_points = (
                        points[-2:]
                        if is_dribble else points
                    )
                    arrowhead = self._shot_arrowhead(
                        *arrow_points, length=14 * scale, half_width=6 * scale
                    )
                    if arrowhead:
                        for wing in arrowhead:
                            self.canvas.create_line(
                                *wing, *arrow_points[-1], fill=color, width=width,
                                dash=movement_dash if is_shot else None,
                            )
                else:
                    self.canvas.create_line(*flat, fill=color, width=width, dash=dash, arrow=tk.LAST,
                                            arrowshape=movement_arrow_shape)
                if self.show_movement_numbers_var.get():
                    mx, my = points[len(points) // 2]
                    number_radius = 11 * scale
                    self.canvas.create_oval(
                        mx - number_radius, my - number_radius,
                        mx + number_radius, my + number_radius,
                        fill="white", outline=color, width=thin_line,
                    )
                    self.canvas.create_text(mx, my, text=str(move["order"]), fill=color,
                                            font=("Segoe UI", max(6, round(9 * scale)), "bold"))

        selected_player = players_by_id.get(self.selected_player)
        if len(self.current_stroke) > 1 and (
            selected_player is None or selected_player.get("show_paths", True)
        ):
            move_type = self.current_move_type.get()
            preview = self._format_path(self.current_stroke, straight=move_type == "PASS")
            if self.current_move_type.get() == "DRIBBLE":
                preview = self._dribble_path(preview)
            points = [self._to_canvas(point) for point in preview]
            if self.current_move_type.get() == "SHOT":
                points = [points[0], points[-1]]
                color = "#f0529c"
                self.canvas.create_line(
                    *points[0], *points[-1], fill=color, width=bold_line,
                    dash=movement_dash,
                )
                arrowhead = self._shot_arrowhead(
                    *points, length=14 * scale, half_width=6 * scale
                )
                if arrowhead:
                    for wing in arrowhead:
                        self.canvas.create_line(
                            *wing, *points[-1], fill=color, width=bold_line,
                            dash=movement_dash,
                        )
            elif self.current_move_type.get() == "DRIBBLE":
                flat = [coordinate for point in points for coordinate in point]
                color = self._player_color(self.selected_player)
                self.canvas.create_line(*flat, fill=color, width=bold_line)
                arrow_points = points[-2:]
                arrowhead = self._shot_arrowhead(
                    *arrow_points, length=14 * scale, half_width=6 * scale
                )
                if arrowhead:
                    for wing in arrowhead:
                        self.canvas.create_line(
                            *wing, *arrow_points[-1], fill=color, width=bold_line
                        )
            elif self.current_move_type.get() == BALL_TO_SPACE:
                flat = [coordinate for point in points for coordinate in point]
                self.canvas.create_line(
                    *flat,
                    fill="#f4c542",
                    width=bold_line,
                    dash=movement_dash,
                    arrow=tk.LAST,
                    arrowshape=movement_arrow_shape,
                )
            else:
                flat = [coordinate for point in points for coordinate in point]
                self.canvas.create_line(
                    *flat, fill=self._player_color(self.selected_player),
                    width=bold_line, arrow=tk.LAST, arrowshape=movement_arrow_shape,
                )

        self.canvas.create_text(
            left + 8 * scale,
            top + 8 * scale,
            anchor="nw",
            text=f"Frame {self._current_frame()}",
            fill="#102a36",
            font=("Segoe UI", max(6, round(10 * scale)), "bold"),
        )
        for player in self.players:
            if not player.get("show_paths", True):
                continue
            x, y = self._to_canvas((player["x"], player["y"]))
            color = (
                "#111111" if player.get("role") == "coach"
                else self._player_color(player["id"])
            )
            radius = 14 * scale
            outline = "#fff15a" if player["id"] == self.selected_player else "white"
            if player.get("role") == "goalkeeper":
                self._draw_goalkeeper_icon(
                    self.canvas, x, y, radius, color, outline, bold_line,
                    ("Segoe UI", max(6, round(8 * scale)), "bold"),
                )
            elif player.get("role") == "coach":
                self.canvas.create_oval(x - radius, y - radius, x + radius, y + radius,
                                        fill=color, outline=outline, width=bold_line)
                self.canvas.create_text(x, y, text=self._player_label(player),
                                        fill=self._player_text_color(player),
                                        font=("Segoe UI", max(6, round(8 * scale)), "bold"))
            else:
                self.canvas.create_oval(x - radius, y - radius, x + radius, y + radius,
                                        fill=color, outline=outline, width=bold_line)
                label_size = 7 if player.get("numbered", True) is False else 9
                self.canvas.create_text(x, y, text=self._player_label(player),
                                        fill=self._player_text_color(player),
                                        font=("Segoe UI", max(6, round(label_size * scale)), "bold"))
        for queue in self.queues:
            x, y = self._to_canvas((queue["x"], queue["y"]))
            color = "#c43232" if queue["team"] == "R" else "#2463ae"
            facing = math.radians(queue.get("facing_degrees", 0.0))
            dx, dy = math.cos(facing), -math.sin(facing)
            radius = 14 * scale
            player_count = queue.get("player_count", 3)
            offsets = (
                (-17 * QUEUE_ICON_SCALE * scale, 0, 17 * QUEUE_ICON_SCALE * scale)
                if player_count == 3 else (0,)
            )
            for offset in offsets:
                cx, cy = x + offset * dx, y + offset * dy
                self.canvas.create_oval(
                    cx - radius, cy - radius, cx + radius, cy + radius,
                    fill=color,
                    outline="#fff15a" if queue["id"] == self.selected_queue else "white",
                    width=normal_line,
                )
        self._draw_preview_ball()
        self._draw_video_text_overlays(
            frame,
            (left, top, right, bottom),
            scale,
        )

    def _draw_video_text_overlays(self, frame, bounds, scale):
        left, top, right, bottom = bounds
        margin = 18 * scale
        outline = max(1, round(2 * scale))
        text_width = max(80, round((right - left) * 0.42))
        positions = {
            "top_left": (left + margin, top + margin, "nw", "left"),
            "top_right": (right - margin, top + margin, "ne", "right"),
            "bottom_left": (left + margin, bottom - margin, "sw", "left"),
            "bottom_right": (right - margin, bottom - margin, "se", "right"),
        }
        for overlay in getattr(self, "video_text_overlays", []):
            if not (
                int(overlay["start_frame"]) <= frame
                < int(overlay["end_frame"])
            ):
                continue
            if "x" in overlay and "y" in overlay:
                x = left + float(overlay["x"]) * (right - left)
                y = bottom - float(overlay["y"]) * (bottom - top)
                anchor = "center"
                justify = "center"
            else:
                x, y, anchor, justify = positions[overlay["quadrant"]]
            font_size = max(
                10,
                round(
                    (bottom - top)
                    * 0.045
                    * VIDEO_TEXT_SIZE_MULTIPLIER
                    * float(overlay.get("font_size", 100))
                    / 100,
                ),
            )
            options = {
                "text": overlay["text"],
                "anchor": anchor,
                "justify": justify,
                "width": text_width,
                "font": ("Segoe UI", font_size, "bold"),
                "tags": ("video_text_preview",),
            }
            for dx, dy in (
                (-outline, 0),
                (outline, 0),
                (0, -outline),
                (0, outline),
            ):
                self.canvas.create_text(
                    x + dx,
                    y + dy,
                    fill="#102a36",
                    **options,
                )
            self.canvas.create_text(
                x,
                y,
                fill="white",
                **options,
            )

    def _current_frame(self):
        try:
            return max(1, int(self.frame_var.get()))
        except (tk.TclError, ValueError):
            return 1

    def _first_activity_frame(self):
        if not getattr(self, "label_intro_delay_applied", False):
            return 1
        return max(
            1,
            round(
                getattr(
                    self,
                    "label_intro_duration_seconds",
                    LABEL_INTRO_DURATION_SECONDS,
                )
                * FRAME_RATE
            ),
        )

    def _insert_timeline_pause(self):
        if self.playing:
            self.status_var.set("Stop playback before inserting a pause.")
            return
        duration = simpledialog.askfloat(
            "Insert pause",
            "Pause duration in seconds:",
            parent=self.root,
            initialvalue=5.0,
            minvalue=0.1,
        )
        if duration is None:
            return
        self._record_undo()
        pause = {
            "frame": self._current_frame(),
            "duration_seconds": float(duration),
        }
        self.pause_intervals.append(pause)
        self._draw_timeline()
        self.status_var.set(
            f"Inserted a {duration:g}-second pause at frame {pause['frame']}."
        )

    def _commit_video_text_overlay(self, overlay):
        self._record_undo()
        self.video_text_overlays.append(overlay)
        self.selected_timeline_text_overlay = overlay
        self.selected_timeline_label_interval = None
        self.selected_timeline_pause = None
        self.selected_timeline_move = None
        self.selected_timeline_moves = []
        self._pending_video_text = None
        self.mode = "select"
        self._update_mode_buttons()
        self._draw_timeline()
        self._draw()
        self.status_var.set(
            f"Added video text at frame {overlay['start_frame']}; "
            "resize its timeline block to adjust duration."
        )

    def _add_video_text(self):
        if self.playing:
            self.status_var.set("Stop playback before adding video text.")
            return

        dialog = tk.Toplevel(self.root)
        dialog.title("Add video text")
        dialog.transient(self.root)
        dialog.resizable(False, False)
        dialog.grab_set()

        body = ttk.Frame(dialog, padding=12)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="Text to show in the exercise video:").pack(anchor="w")
        text_input = tk.Text(body, width=42, height=4, wrap="word")
        text_input.pack(fill="x", pady=(4, 10))
        ttk.Label(body, text="Position:").pack(anchor="w")
        quadrant_var = tk.StringVar(value="Click on rink")
        quadrant_combo = ttk.Combobox(
            body,
            textvariable=quadrant_var,
            values=(
                "Click on rink",
                "Top left",
                "Top right",
                "Bottom left",
                "Bottom right",
            ),
            state="readonly",
            width=20,
        )
        quadrant_combo.pack(anchor="w", pady=(4, 10))
        ttk.Label(body, text="Text size (% of standard):").pack(anchor="w")
        font_size_var = tk.StringVar(value="100")
        ttk.Spinbox(
            body,
            from_=25,
            to=300,
            increment=5,
            textvariable=font_size_var,
            width=8,
        ).pack(anchor="w", pady=(4, 10))

        buttons = ttk.Frame(body)
        buttons.pack(fill="x")
        ttk.Button(
            buttons,
            text="Cancel",
            command=dialog.destroy,
        ).pack(side="right")

        def save_text():
            text = text_input.get("1.0", "end-1c").strip()
            if not text:
                messagebox.showwarning(
                    APP_TITLE,
                    "Enter the text to show in the video.",
                    parent=dialog,
                )
                return
            try:
                font_size = int(font_size_var.get())
            except (tk.TclError, ValueError):
                messagebox.showwarning(
                    APP_TITLE,
                    "Text size must be a whole number between 25 and 300.",
                    parent=dialog,
                )
                return
            if not 25 <= font_size <= 300:
                messagebox.showwarning(
                    APP_TITLE,
                    "Text size must be between 25 and 300.",
                    parent=dialog,
                )
                return
            start_frame = self._current_frame()
            overlay = {
                "text": text,
                "font_size": font_size,
                "start_frame": start_frame,
                "end_frame": start_frame + 3 * FRAME_RATE,
            }
            position = quadrant_var.get()
            if position == "Click on rink":
                self._pending_video_text = overlay
                self.mode = "place_video_text"
                self._update_mode_buttons()
                dialog.destroy()
                self.status_var.set("Click anywhere on the rink to place the text.")
                return
            overlay["quadrant"] = position.lower().replace(" ", "_")
            dialog.destroy()
            self._commit_video_text_overlay(overlay)

        ttk.Button(
            buttons,
            text="Add text",
            style="Accent.TButton",
            command=save_text,
        ).pack(side="right", padx=(0, 6))
        text_input.focus_set()
        dialog.bind("<Escape>", lambda _event: dialog.destroy())
        dialog.bind("<Control-Return>", lambda _event: save_text())
        self.root.wait_window(dialog)

    def _add_player_labels(self):
        if self.playing:
            self.status_var.set("Stop playback before adding player labels.")
            return
        if not self.players:
            self.status_var.set("Add players before adding player labels.")
            return

        start_frame = self._current_frame()
        interval = {
            "type": "LABELS",
            "order": max(
                (item.get("order", 0) for item in self.label_intervals),
                default=0,
            ) + 1,
            "start_frame": start_frame,
            "end_frame": start_frame + 3 * FRAME_RATE,
        }
        self._record_undo()
        self.label_intervals.append(interval)
        self.selected_timeline_label_interval = interval
        self.selected_timeline_text_overlay = None
        self.selected_timeline_pause = None
        self.selected_timeline_move = None
        self.selected_timeline_moves = []
        self.selected_timeline_ball = None
        self._draw()
        self._draw_timeline()
        self.status_var.set(
            f"Added player labels at frame {start_frame}; resize the timeline block to adjust duration."
        )

    @staticmethod
    def _pause_duration_frames(pause):
        return max(1, round(float(pause["duration_seconds"]) * FRAME_RATE))

    def _frame_to_display_frame(self, frame):
        frame = int(frame)
        return frame + sum(
            self._pause_duration_frames(pause)
            for pause in getattr(self, "pause_intervals", [])
            if int(pause["frame"]) < frame
        )

    def _pause_to_display_frame(self, target_pause):
        pauses = getattr(self, "pause_intervals", [])
        ordered = sorted(
            enumerate(pauses),
            key=lambda item: (int(item[1]["frame"]), item[0]),
        )
        offset = 0
        for _index, pause in ordered:
            if pause is target_pause:
                return int(pause["frame"]) + offset
            if int(pause["frame"]) <= int(target_pause["frame"]):
                offset += self._pause_duration_frames(pause)
        return self._frame_to_display_frame(target_pause["frame"])

    def _display_playhead_frame(self):
        frame = self._frame_to_display_frame(self._current_frame())
        return frame + self._playback_pause_elapsed

    def _display_frame_to_timeline_frame(self, display_frame):
        offset = 0
        for pause in sorted(
            getattr(self, "pause_intervals", []),
            key=lambda item: int(item["frame"]),
        ):
            start = int(pause["frame"]) + offset
            duration = self._pause_duration_frames(pause)
            end = start + duration
            if display_frame <= start:
                break
            if display_frame <= end:
                return int(pause["frame"])
            offset += duration
        return max(1, int(display_frame) - offset)

    def _max_frame(self):
        movement_end = max((move["end_frame"] for move in self._timed_moves()), default=1)
        keyframe_end = max(
            (keyframe["frame"] for player in self.players for keyframe in player.get("keyframes", [])),
            default=1,
        )
        label_end = max(
            (interval["end_frame"] for interval in getattr(self, "label_intervals", [])),
            default=1,
        )
        video_text_end = max(
            (
                overlay["end_frame"]
                for overlay in getattr(self, "video_text_overlays", [])
            ),
            default=1,
        )
        label_intro_end = max(
            1,
            round(
                getattr(
                    self,
                    "label_intro_duration_seconds",
                    LABEL_INTRO_DURATION_SECONDS,
                )
                * FRAME_RATE
            ) - 1,
        )
        pause_end = max(
            (pause["frame"] for pause in getattr(self, "pause_intervals", [])),
            default=1,
        )
        return max(
            250,
            movement_end,
            keyframe_end,
            label_end,
            video_text_end,
            label_intro_end,
            pause_end,
        )

    def _timed_moves(self):
        return sorted(self.moves, key=lambda item: (item["start_frame"], item["order"]))

    def _movement_animation_variant(self, move, moves=None):
        if move["type"] not in ("PASS", "SHOT"):
            return None
        moves = self._timed_moves() if moves is None else moves
        animation_frame = move["start_frame"] - 1
        locomotion_moves = [
            candidate for candidate in moves
            if candidate["player"] == move["player"]
            and candidate["type"] in LOCOMOTION_MOVE_TYPES
        ]
        is_running = any(
            candidate["start_frame"] <= animation_frame < candidate["end_frame"]
            for candidate in locomotion_moves
        )
        if not is_running:
            is_running = any(
                0 <= animation_frame - candidate["end_frame"] <= 6
                for candidate in locomotion_moves
            )
        return "RUN" if is_running else "STILL"

    def _prepare_new_move_order(self):
        next_order = max((move["order"] for move in self.moves), default=0) + 1
        self.order_var.set(next_order)
        return int(self.order_var.get())

    def _new_action_start_frame(self, order, player_id=None, move_type=None):
        start_at_playhead = getattr(self, "start_move_at_playhead_var", None)
        if start_at_playhead is not None and start_at_playhead.get():
            return max(self._current_frame(), self._first_activity_frame())
        if player_id is not None:
            return self._new_player_move_start_frame(
                order,
                player_id,
                move_type,
            )
        return self._new_move_start_frame(order, player_id, move_type)

    def _new_player_move_start_frame(self, order, player_id, move_type=None):
        moves = self._timed_moves()
        previous_move = max(
            (
                move for move in moves
                if move["player"] == player_id
                and move["order"] < order
            ),
            key=lambda move: (move["order"], move["start_frame"]),
            default=None,
        )
        if previous_move and move_type in ("ROTATE", GOALIE_SIDE_STEP):
            matching_type = (
                GOALIE_SIDE_STEP if move_type == "ROTATE" else "ROTATE"
            )
            if previous_move["type"] == matching_type:
                return int(previous_move["start_frame"])

        start_frame = (
            int(previous_move["end_frame"]) + 1
            if previous_move is not None
            else max(self._current_frame(), self._first_activity_frame())
        )
        incoming_pass = max(
            (
                move for move in moves
                if move["order"] < order
                and move.get("receiver") == player_id
                and move["type"] == "PASS"
            ),
            key=lambda move: (move["order"], move["start_frame"]),
            default=None,
        )
        if incoming_pass is not None:
            arrival_frame = (
                self._ball_move_travel_end_frame(incoming_pass)
                if incoming_pass.get("direct_pass")
                else int(incoming_pass["end_frame"]) + 1
            )
            start_frame = max(start_frame, arrival_frame)
        return start_frame

    def _new_move_start_frame(self, order, player_id=None, move_type=None):
        moves = self._timed_moves()
        if not moves:
            return max(self._current_frame(), self._first_activity_frame())
        if player_id and move_type in ("ROTATE", GOALIE_SIDE_STEP):
            previous_move = max(
                (
                    move for move in moves
                    if move["player"] == player_id
                    and move["order"] < order
                ),
                key=lambda move: (move["order"], move["start_frame"]),
                default=None,
            )
            matching_type = (
                GOALIE_SIDE_STEP if move_type == "ROTATE" else "ROTATE"
            )
            if previous_move and previous_move["type"] == matching_type:
                return int(previous_move["start_frame"])
        if player_id and move_type in LOCOMOTION_MOVE_TYPES:
            previous_locomotion = max(
                (
                    move for move in moves
                    if move["player"] == player_id
                    and move["order"] < order
                    and move["type"] in LOCOMOTION_MOVE_TYPES
                ),
                key=lambda move: (move["order"], move["start_frame"]),
                default=None,
            )
            if previous_locomotion is not None:
                return int(previous_locomotion["end_frame"]) + 1
        if player_id and move_type == "PASS":
            latest_incoming_pass = max(
                (
                    move for move in moves
                    if move["order"] < order
                    and move.get("receiver") == player_id
                    and move["type"] == "PASS"
                ),
                key=lambda move: (move["order"], move["start_frame"]),
                default=None,
            )
            if latest_incoming_pass is not None and latest_incoming_pass.get("direct_pass"):
                return self._ball_move_travel_end_frame(latest_incoming_pass)
        return max(move["end_frame"] for move in moves)

    def _overlapped_action_start_frame(
        self, player_id, move_type, order, start_frame, duration
    ):
        if move_type not in (*LOCOMOTION_MOVE_TYPES, "PASS", "SHOT"):
            return start_frame
        if move_type == GOALIE_SIDE_STEP:
            previous_move = max(
                (
                    move for move in self._timed_moves()
                    if move["player"] == player_id
                    and move["order"] < order
                ),
                key=lambda move: (move["order"], move["start_frame"]),
                default=None,
            )
            if previous_move and previous_move["type"] == "ROTATE":
                return int(previous_move["start_frame"])
        incoming_pass = max(
            (
                move for move in self._timed_moves()
                if move["order"] < order
                and move.get("receiver") == player_id
                and move["type"] == "PASS"
            ),
            key=lambda move: (move["order"], move["start_frame"]),
            default=None,
        )
        if move_type == "PASS" and incoming_pass is not None:
            if not incoming_pass.get("direct_pass"):
                return start_frame
            return self._ball_move_travel_end_frame(incoming_pass)
        previous_move = max(
            (
                move for move in self._timed_moves()
                if move["player"] == player_id
                and move["order"] < order
                and move["type"] in LOCOMOTION_MOVE_TYPES
            ),
            key=lambda move: (move["order"], move["start_frame"]),
            default=None,
        )
        if previous_move is None:
            return start_frame
        if move_type in LOCOMOTION_MOVE_TYPES:
            return int(previous_move["end_frame"]) + 1
        previous_duration = max(
            1,
            int(previous_move["end_frame"]) - int(previous_move["start_frame"]),
        )
        overlap = min(max(1, duration // 2 - 2), previous_duration)
        start_frame = max(1, int(previous_move["end_frame"]) - overlap)
        return start_frame

    def _align_incoming_pass_to_frame(self, player_id, order, target_frame):
        incoming_pass = max(
            (
                move for move in self._timed_moves()
                if move["order"] < order
                and move.get("receiver") == player_id
                and move["type"] == "PASS"
            ),
            key=lambda move: (move["order"], move["start_frame"]),
            default=None,
        )
        if incoming_pass is None:
            return

        start = int(incoming_pass["start_frame"])
        end = int(incoming_pass["end_frame"])
        arrival = self._ball_move_travel_end_frame(incoming_pass)
        if arrival <= target_frame:
            return

        shift = min(start - 1, arrival - int(target_frame))
        if shift <= 0:
            return
        incoming_pass["start_frame"] = start - shift
        incoming_pass["end_frame"] = end - shift

    def _zoom_timeline(self, direction):
        self.timeline_zoom = max(1, min(16, self.timeline_zoom + direction))
        self._draw_timeline()

    def _goalie_save_timeline_events(self, moves):
        goalies = [
            player for player in self.players
            if player.get("role") == "goalkeeper"
        ]
        events = []
        for shot in moves:
            if shot["type"] != "SHOT" or not shot.get("points"):
                continue

            start = int(shot["start_frame"])
            travel_end = start + max(
                1,
                round(
                    max(1, int(shot["end_frame"]) - start)
                    / BALL_SPEED_MULTIPLIER
                ),
            )
            approaches = []
            for goalie in goalies:
                nearest = None
                for frame in range(start, travel_end + 1):
                    ball_position = self._point_along_path(
                        shot["points"],
                        (frame - start) / max(1, travel_end - start),
                    )
                    goalie_position = self._preview_position(goalie, frame)
                    distance = math.hypot(
                        (ball_position[0] - goalie_position[0]) * RINK_WIDTH_M,
                        (ball_position[1] - goalie_position[1]) * RINK_HEIGHT_M,
                    )
                    if nearest is None or distance < nearest[0]:
                        nearest = (distance, frame)
                if nearest is not None:
                    approaches.append((nearest[0], nearest[1], goalie))

            if not approaches:
                continue
            distance, impact_frame, goalie = min(
                approaches,
                key=lambda approach: approach[0],
            )
            is_saved = shot.get("outcome", "GOAL") == "SAVE"
            if not is_saved and distance > GOALIE_SAVE_DISTANCE_M:
                continue

            save_end = (
                travel_end if is_saved else impact_frame
            ) + GOALIE_SAVE_END_DELAY_FRAMES
            save_move = {**shot, "player": goalie["id"], "type": "GOALIE_SAVE"}
            events.append({
                "move": save_move,
                "track": "player",
                "start": start,
                "end": max(start + 1, save_end),
                "label": "Goalie Save",
                "interactive": False,
            })
        return events

    def _timeline_audio_tracks(self):
        variable = getattr(self, "voice_audio_var", None)
        if variable is None:
            return []
        raw_path = variable.get()
        if not isinstance(raw_path, str) or not raw_path.strip():
            return []
        path = _resolve_audio_path(raw_path.strip())
        if not path:
            return []
        duration = self._timeline_audio_duration(path)
        duration_label = (
            f"{duration:.1f} s" if duration is not None else "length unavailable"
        )
        end_frame = max(
            2,
            round(duration * FRAME_RATE) + 1 if duration is not None else 2,
        )
        return [{
            "label": "Voice-over",
            "event": {
                "move": {"type": "AUDIO", "order": 0},
                "track": "audio",
                "start": 1,
                "end": end_frame,
                "label": f"Voice-over · {duration_label}",
                "interactive": False,
                "audio": True,
            },
        }]

    def _timeline_audio_duration(self, path):
        cache = getattr(self, "_timeline_audio_duration_cache", None)
        if cache is None:
            cache = {}
            self._timeline_audio_duration_cache = cache
        if path in cache:
            return cache[path]
        try:
            from moviepy import AudioFileClip
        except ImportError:
            cache[path] = None
            return None
        try:
            clip = AudioFileClip(path)
            try:
                duration = float(clip.duration)
            finally:
                clip.close()
        except (OSError, RuntimeError, ValueError):
            cache[path] = None
            return None
        if not math.isfinite(duration) or duration <= 0:
            duration = None
        cache[path] = duration
        return duration

    def _timeline_rows(self, moves):
        player_moves = {player["id"]: [] for player in self.players}
        ball_moves = {ball["id"]: [] for ball in self.balls}
        assignments = self._ball_move_assignments()
        initial_pass_order = self._initial_pass_order(moves)

        for move in moves:
            player_event = {
                "move": move,
                "track": "player",
                "start": int(move["start_frame"]),
                "end": int(move["end_frame"]),
            }
            if move["type"] == "ROTATE":
                player_event["label"] = "Rotate"
            elif move["type"] == "STEAL":
                player_event["label"] = f"Take from {move.get('target_player', '?')}"
            elif move["type"] == GOALIE_SIDE_STEP:
                player_event["label"] = "Goalkeeper slide"
            if move["type"] == "PASS" and move.get("flip_pass"):
                player_event["label"] = "Flip-pass"
            if (
                move["type"] == "PASS"
                and int(move["order"]) == initial_pass_order
            ):
                player_event["end"] += self._initial_pass_extra_frames(moves)
            if (
                move["type"] == "PASS"
                and self._movement_animation_variant(move, moves) == "STILL"
            ):
                player_event["start"] = max(
                    1,
                    int(move["start_frame"]) - self._video_speed_frames(
                        PASS_STILL_ANTICIPATION_FRAMES
                    ),
                )
            if (
                move["type"] in ("PASS", "SHOT")
                and self._movement_animation_variant(move, moves) == "RUN"
            ):
                locomotion = max(
                    (
                        candidate for candidate in moves
                        if candidate["player"] == move["player"]
                        and candidate["type"] in LOCOMOTION_MOVE_TYPES
                        and candidate["start_frame"] <= move["start_frame"]
                        and candidate["end_frame"] >= move["start_frame"] - 7
                    ),
                    key=lambda candidate: candidate["end_frame"],
                    default=None,
                )
                if locomotion is not None:
                    player_event["start"] = max(
                        int(locomotion["start_frame"]),
                        min(
                            int(move["start_frame"]) - self._video_speed_frames(
                                RUN_ACTION_ANTICIPATION_FRAMES
                            ),
                            int(locomotion["end_frame"]),
                        ),
                    )
            if move["type"] not in (BALL_TO_SPACE, BALL_PICKUP):
                player_moves.setdefault(move["player"], []).append(player_event)
            ball_id = assignments.get(move["order"])
            if ball_id in ball_moves:
                ball_start = self._ball_move_start_frame(move, initial_pass_order)
                duration = max(1, int(move["end_frame"]) - int(move["start_frame"]))
                travel_duration = (
                    max(1, round(duration / BALL_SPEED_MULTIPLIER))
                    if move["type"] in ("PASS", "SHOT")
                    else duration
                )
                ball_moves[ball_id].append({
                    "move": move,
                    "track": "ball",
                    "start": ball_start,
                    "end": ball_start + travel_duration,
                    **(
                        {"label": f"Take from {move.get('target_player', '?')}"}
                        if move["type"] == "STEAL"
                        else {}
                    ),
                    **(
                        {"label": "Move to space"}
                        if move["type"] == BALL_TO_SPACE
                        else {}
                    ),
                    **(
                        {"label": "Picked up"}
                        if move["type"] == BALL_PICKUP
                        else {}
                    ),
                    **({"label": "Flip-pass"} if move.get("flip_pass") else {}),
                })

        for ball in self.balls:
            start = max(1, int(ball.get("start_frame", 1)))
            ball_moves.setdefault(ball["id"], []).append({
                "move": ball,
                "track": "ball",
                "start": start,
                "end": start + 1,
                "label": "Assigned",
                "assignment": True,
            })

        for event in self._goalie_save_timeline_events(moves):
            player_moves[event["move"]["player"]].append(event)

        rows = [
            {
                "label": track["label"],
                "kind": "audio",
                "events": [track["event"]],
            }
            for track in self._timeline_audio_tracks()
        ]
        added_balls = set()
        for player in self.players:
            player_id = player["id"]
            if player_moves.get(player_id):
                rows.append({
                    "label": player_id,
                    "kind": "player",
                    "player": player,
                    "events": player_moves[player_id],
                })
            for ball in self.balls:
                if ball.get("player") == player_id and ball["id"] in ball_moves:
                    events = ball_moves[ball["id"]]
                    if events:
                        rows.append({
                            "label": ball["id"],
                            "kind": "ball",
                            "ball": ball,
                            "events": events,
                        })
                    added_balls.add(ball["id"])
        for ball in self.balls:
            if ball["id"] not in added_balls and ball_moves.get(ball["id"]):
                rows.append({
                    "label": ball["id"],
                    "kind": "ball",
                    "ball": ball,
                    "events": ball_moves[ball["id"]],
                })

        if self.players:
            label_events = [
                {
                    "move": interval,
                    "track": "labels",
                    "start": int(interval["start_frame"]),
                    "end": int(interval["end_frame"]),
                    "label": "Player labels",
                }
                for interval in getattr(self, "label_intervals", [])
            ]
            intro_duration = getattr(
                self,
                "label_intro_duration_seconds",
                LABEL_INTRO_DURATION_SECONDS,
            )
            intro_end = max(1, round(intro_duration * FRAME_RATE) - 1)
            label_events.append({
                "move": {
                    "type": "LABELS",
                    "order": 0,
                    "start_frame": 1,
                    "end_frame": intro_end,
                },
                "track": "labels",
                "start": 1,
                "end": intro_end,
                "label": f"Intro labels ({intro_duration:g}s)",
                "interactive": False,
                "fixed_intro": True,
            })
            rows.append({
                "label": "Player labels",
                "kind": "labels",
                "events": label_events,
            })

        if getattr(self, "video_text_overlays", []):
            rows.append({
                "label": "Video text",
                "kind": "video_text",
                "events": [
                    {
                        "move": overlay,
                        "track": "video_text",
                        "start": int(overlay["start_frame"]),
                        "end": int(overlay["end_frame"]),
                        "label": overlay["text"],
                    }
                    for overlay in self.video_text_overlays
                ],
            })

        if getattr(self, "pause_intervals", []):
            rows.append({
                "label": "Pauses",
                "kind": "pauses",
                "events": [
                    {
                        "move": pause,
                        "track": "pauses",
                        "start": self._pause_to_display_frame(pause),
                        "end": self._pause_to_display_frame(pause)
                        + self._pause_duration_frames(pause),
                        "label": f"Pause {pause['duration_seconds']:g}s",
                        "pause": True,
                    }
                    for pause in self.pause_intervals
                ],
            })

        for row in rows:
            if row["kind"] not in ("pauses", "audio"):
                for event in row["events"]:
                    event["start"] = self._frame_to_display_frame(event["start"])
                    event["end"] = self._frame_to_display_frame(event["end"])
                    if event["track"] == "video_text":
                        duration = (
                            max(0, event["end"] - event["start"])
                            / FRAME_RATE
                        )
                        event["label"] = (
                            f"{event['label']} ({duration:g}s)"
                        )
            lane_ends = []
            for event in sorted(
                row["events"],
                key=lambda item: (
                    item["start"],
                    item["move"].get("order", 0),
                ),
            ):
                slot = next(
                    (
                        index for index, lane_end in enumerate(lane_ends)
                        if lane_end <= event["start"]
                    ),
                    len(lane_ends),
                )
                if slot == len(lane_ends):
                    lane_ends.append(event["end"])
                else:
                    lane_ends[slot] = event["end"]
                event["slot"] = slot
            row["height"] = max(30, 8 + len(lane_ends) * 16)
        return rows

    def _timeline_xscroll_changed(self, first, last):
        scrollbar = getattr(self, "timeline_horizontal_scroll", None)
        if scrollbar is not None:
            scrollbar.set(first, last)
        canvas = getattr(self, "timeline_canvas", None)
        if canvas is None or not canvas.winfo_exists():
            return
        offset = canvas.canvasx(0)
        previous = getattr(self, "_timeline_label_scroll_x", 0.0)
        if offset != previous:
            canvas.move("timeline_sticky_label", offset - previous, 0)
            self._timeline_label_scroll_x = offset

    def _timeline_yscroll_changed(self, first, last):
        scrollbar = getattr(self, "timeline_vertical_scroll", None)
        if scrollbar is not None:
            scrollbar.set(first, last)
        canvas = getattr(self, "timeline_canvas", None)
        if canvas is None or not canvas.winfo_exists():
            return
        offset = canvas.canvasy(0)
        previous = getattr(self, "_timeline_header_scroll_y", 0.0)
        if offset != previous:
            canvas.move("timeline_sticky_header", 0, offset - previous)
            self._timeline_header_scroll_y = offset

    @staticmethod
    def _timeline_team_color(team):
        return {
            "R": "#c43232",
            "B": "#2463ae",
            "Y": "#e0b400",
            "C": "#25282c",
        }.get(team, "#66788e")

    def _draw_timeline_row_marker(self, canvas, row, center_x, center_y):
        marker_tags = ("timeline_sticky_label",)
        if row["kind"] == "player":
            player = row["player"]
            color = self._timeline_team_color(player.get("team"))
            if player.get("role") == "goalkeeper":
                canvas.create_arc(
                    center_x - 8,
                    center_y - 9,
                    center_x + 8,
                    center_y + 5,
                    start=0,
                    extent=180,
                    fill=color,
                    outline="#e7eaf0",
                    width=1,
                    tags=marker_tags,
                )
                canvas.create_line(
                    center_x - 8, center_y + 1,
                    center_x + 8, center_y + 1,
                    fill="#e7eaf0",
                    width=1,
                    tags=marker_tags,
                )
                canvas.create_line(
                    center_x - 4, center_y + 1,
                    center_x - 2, center_y + 6,
                    center_x + 2, center_y + 6,
                    center_x + 4, center_y + 1,
                    fill="#e7eaf0",
                    width=1,
                    tags=marker_tags,
                )
            else:
                canvas.create_oval(
                    center_x - 8, center_y - 8,
                    center_x + 8, center_y + 8,
                    fill=color,
                    outline="#e7eaf0",
                    width=1,
                    tags=marker_tags,
                )
            text_x = center_x + 13
        elif row["kind"] == "ball":
            self._draw_floorball_icon(canvas, center_x, center_y, radius=6)
            for item_id in canvas.find_all()[-5:]:
                canvas.addtag_withtag("timeline_sticky_label", item_id)
            text_x = center_x + 13
        elif row["kind"] == "audio":
            canvas.create_polygon(
                center_x - 7, center_y - 3,
                center_x - 3, center_y - 3,
                center_x + 2, center_y - 7,
                center_x + 2, center_y + 7,
                center_x - 3, center_y + 3,
                center_x - 7, center_y + 3,
                fill="#b9a2ed",
                outline="#e2d9fa",
                tags=marker_tags,
            )
            canvas.create_arc(
                center_x - 3, center_y - 10,
                center_x + 9, center_y + 10,
                start=300,
                extent=120,
                style="arc",
                outline="#b9a2ed",
                width=2,
                tags=marker_tags,
            )
            text_x = center_x + 13
        else:
            text_x = 12
        canvas.create_text(
            text_x,
            center_y,
            anchor="w",
            text=row["label"],
            fill=(
                "#e0b56d" if row["kind"] == "labels"
                else "#9bb8ee" if row["kind"] == "video_text"
                else "#d8b287" if row["kind"] == "pauses"
                else "#e7eaf0" if row["kind"] == "player"
                else "#e6ce9a" if row["kind"] == "ball"
                else "#e3d8fb" if row["kind"] == "audio"
                else "#aab4c2"
            ),
            font=("Segoe UI", 9, "bold"),
            tags=marker_tags,
        )

    def _draw_timeline(self):
        canvas = self.timeline_canvas
        if canvas is None or not canvas.winfo_exists():
            return
        self._update_steal_ball_control()
        self._update_ball_to_space_control()
        self._draw_visibility_icons()
        canvas.delete("all")
        self._timeline_label_scroll_x = 0.0
        self._timeline_header_scroll_y = 0.0
        label_width = 180
        header_height = 30
        moves = sorted(
            self.moves,
            key=lambda item: (item["order"], item["start_frame"], item["player"]),
        )
        rows = self._timeline_rows(moves)
        self.timeline_rows = rows
        last_frame = max(
            self._frame_to_display_frame(self._max_frame()),
            max((event["end"] for row in rows for event in row["events"]), default=1),
        )
        content_width = label_width + (last_frame + 30) * self.timeline_zoom
        content_height = header_height + sum(row["height"] for row in rows) + 8
        self._timeline_label_scroll_x = 0.0

        for frame in range(0, last_frame + 31, 24):
            x = label_width + frame * self.timeline_zoom
            canvas.create_line(x, header_height, x, content_height, fill="#3a424e")
        canvas.create_rectangle(
            label_width, 0, content_width, header_height,
            fill="#252b34",
            outline="",
            tags=("timeline_sticky_header",),
        )
        for frame in range(0, last_frame + 31, 24):
            x = label_width + frame * self.timeline_zoom
            canvas.create_text(
                x + 3,
                7,
                anchor="nw",
                text=str(frame + 1),
                fill="#aab4c2",
                tags=("timeline_sticky_header",),
            )
        canvas.create_rectangle(
            0, 0, label_width, header_height,
            fill="#252b34",
            outline="#566171",
            tags=("timeline_sticky_label", "timeline_sticky_header"),
        )
        canvas.create_text(
            12,
            7,
            anchor="nw",
            text="Player / ball",
            fill="#aab4c2",
            tags=("timeline_sticky_label", "timeline_sticky_header"),
        )
        canvas.create_text(
            12, 17, anchor="nw",
            text="Hatched areas = overlap",
            fill="#c58b73",
            tags=("timeline_sticky_label", "timeline_sticky_header"),
        )
        canvas.create_line(
            0,
            header_height,
            content_width,
            header_height,
            fill="#566171",
            tags=("timeline_sticky_header",),
        )

        if not rows:
            canvas.create_text(label_width + 12, header_height + 18, anchor="w",
                               text="Draw a movement to add it to the timeline.", fill="#c3cad4")

        top = header_height
        for row in rows:
            row["top"] = top
            bottom = top + row["height"]
            canvas.create_rectangle(0, top, content_width, bottom, fill="#2a3039", outline="#3a424e")
            center_y = top + row["height"] / 2
            canvas.create_rectangle(
                0, top, label_width, bottom,
                fill="#252b34",
                outline="#3a424e",
                tags=("timeline_sticky_label",),
            )
            self._draw_timeline_row_marker(
                canvas,
                row,
                20,
                center_y,
            )

            for event in row["events"]:
                move = event["move"]
                start = max(1, event["start"])
                end = max(start + 1, event["end"])
                left = label_width + (start - 1) * self.timeline_zoom
                right = max(
                    left + 12,
                    label_width + (end - 1) * self.timeline_zoom,
                )
                if event.get("assignment"):
                    right = max(left + 64, right)
                elif event.get("pause"):
                    right = max(left + 72, right)
                bar_top = top + 4 + event["slot"] * 16
                bar_bottom = min(bottom - 3, bar_top + 15)
                event.update({
                    "left": left,
                    "right": right,
                    "top": bar_top,
                    "bottom": bar_bottom,
                })
                if (
                    row["kind"] == "player"
                    and event.get("interactive", True)
                    and move["type"] != "ROTATE"
                ):
                    eye_x = left - 17
                    canvas.create_rectangle(
                        eye_x, bar_top + 2, eye_x + 12, bar_top + 13,
                        fill="#303640",
                        outline="#8fe0a2" if move.get("show_path", True) else "#aab4c2",
                        tags=(f"visibility:{move['order']}",),
                    )
                    if move.get("show_path", True):
                        canvas.create_line(
                            eye_x + 2, bar_top + 8, eye_x + 5, bar_top + 11,
                            eye_x + 10, bar_top + 4,
                            fill="#8fe0a2",
                            width=2,
                            tags=(f"visibility:{move['order']}",),
                        )

            for overlap_start, overlap_end in _timeline_overlap_intervals(row["events"]):
                overlap_left = label_width + (overlap_start - 1) * self.timeline_zoom
                overlap_right = label_width + (overlap_end - 1) * self.timeline_zoom
                canvas.create_rectangle(
                    overlap_left, top + 2, overlap_right, bottom - 2,
                    fill="#493d42",
                    outline="#c58b73",
                    dash=(3, 2),
                    tags=("timeline_overlap",),
                )
                for hatch_x in range(int(overlap_left + 4), int(overlap_right), 32):
                    canvas.create_line(
                        hatch_x, top + 3, hatch_x, bottom - 3,
                        fill="#a76b60",
                        dash=(2, 3),
                        tags=("timeline_overlap",),
                    )

            for event in row["events"]:
                move = event["move"]
                start = max(1, event["start"])
                end = max(start + 1, event["end"])
                left = event["left"]
                right = event["right"]
                if event.get("assignment"):
                    tags = ("timeline_assignment", f"ball:{move['id']}")
                elif event.get("pause"):
                    tags = ("timeline_pause",)
                elif row["kind"] == "video_text":
                    tags = ("timeline_video_text",)
                else:
                    tags = ("timeline_move", f"move:{move['order']}")
                if event.get("assignment"):
                    fill = "#a17c35"
                elif event.get("pause"):
                    fill = "#7a6650"
                elif row["kind"] == "labels":
                    fill = "#397d74"
                elif row["kind"] == "video_text":
                    fill = "#4969a5"
                elif row["kind"] == "audio":
                    fill = "#66548c"
                elif move.get("type") == "ROTATE":
                    fill = "#705aa8"
                elif move.get("type") == "PASS":
                    fill = "#685c85"
                elif move.get("type") == "SHOT":
                    fill = "#a34b4b"
                elif row["kind"] == "ball":
                    fill = "#a17c35"
                else:
                    fill = self._movement_color(move)
                canvas.create_rectangle(
                    left, event["top"], right, event["bottom"],
                    fill=fill,
                    outline=(
                        "#fff15a"
                        if event.get("pause")
                        and move is getattr(self, "selected_timeline_pause", None)
                        else "#fff15a"
                        if event.get("assignment")
                        and move is getattr(self, "selected_timeline_ball", None)
                        else "#fff15a"
                        if move is getattr(self, "selected_timeline_label_interval", None)
                        or move is getattr(self, "selected_timeline_text_overlay", None)
                        else "#fff15a"
                        if any(move is selected for selected in self.selected_timeline_moves)
                        else "#f3d76b"
                    ),
                    width=(
                        3
                        if (
                            event.get("pause")
                            and move is getattr(self, "selected_timeline_pause", None)
                        )
                        or (
                            event.get("assignment")
                            and move is getattr(self, "selected_timeline_ball", None)
                        )
                        or move is getattr(self, "selected_timeline_label_interval", None)
                        or move is getattr(self, "selected_timeline_text_overlay", None)
                        or any(move is selected for selected in self.selected_timeline_moves)
                        else 2
                    ),
                    tags=tags,
                )
                label = event.get("label", move.get("type", "Assigned"))
                if event.get("assignment"):
                    label = f"{move['id']} assigned"
                elif row["kind"] == "labels":
                    label = event.get("label", "Player labels")
                elif row["kind"] == "video_text":
                    label = event.get("label", "Video text").replace("\n", " ")
                    if len(label) > 28:
                        label = label[:25] + "..."
                elif move.get("type") == "ROTATE":
                    label = "Rotate"
                elif row["kind"] == "player" and move.get("type") in ("PASS", "SHOT"):
                    variant = self._movement_animation_variant(move, moves)
                    if move.get("flip_pass"):
                        label = "Flip-pass"
                    elif variant:
                        label = ("Passing" if move["type"] == "PASS" else "Shooting")
                        label += variant.title()
                elif row["kind"] == "ball":
                    label = f"Ball {event['label'] if event.get('label') else move['type']}"
                if not event.get("assignment") and move.get("type") == "SHOT":
                    label += " " + ("Saved" if move.get("outcome") == "SAVE" else "Goal")
                if right - left > 46 or event.get("label"):
                    canvas.create_text(
                        left + 5,
                        (event["top"] + event["bottom"]) / 2,
                        anchor="w",
                        text=f"{label} {start}-{end}",
                        fill="white",
                        tags=tags,
                    )
            top = bottom

        playhead_frame = self._display_playhead_frame()
        playhead_x = label_width + (playhead_frame - 1) * self.timeline_zoom
        canvas.create_line(
            playhead_x, 0, playhead_x, content_height,
            fill="#ffe34d",
            width=2,
        )
        if self.timeline_marquee is not None:
            marquee = self.timeline_marquee
            canvas.create_rectangle(
                marquee["start_x"],
                marquee["start_y"],
                marquee["current_x"],
                marquee["current_y"],
                fill="#648f69",
                stipple="gray25",
                outline="#9cf0a7",
                dash=(3, 2),
            )
        canvas.configure(scrollregion=(0, 0, content_width, content_height))
        self._timeline_yscroll_changed(
            *(canvas.yview() if hasattr(canvas, "yview") else (0.0, 1.0))
        )
        self._timeline_xscroll_changed(
            *(
                canvas.xview()
                if hasattr(canvas, "xview")
                else (0.0, 1.0)
            )
        )
        canvas.tag_raise("timeline_sticky_label")
        canvas.tag_raise("timeline_sticky_header")

    def _draw_visibility_icons(self):
        canvas = getattr(self, "player_visibility_canvas", None)
        if canvas is None or not canvas.winfo_exists():
            return
        canvas.delete("all")
        self.visibility_hitboxes = []
        x = 4
        y = 12
        items = [
            (player, player["id"], self._player_color(player["id"]))
            for player in self.players
        ]
        items.extend((ball, ball["id"], "#a17c35") for ball in self.balls)
        for item, item_id, color in items:
            label_width = max(28, len(item_id) * 7)
            item_width = 23 + label_width
            visible = item.get("show_paths", True)
            canvas.create_oval(
                x + 1, y - 6, x + 13, y + 6,
                fill=color,
                outline="#f2f4f8",
                width=1,
            )
            eye_x = x + 19
            if visible:
                canvas.create_oval(
                    eye_x, y - 4, eye_x + 10, y + 4,
                    outline="#aab4c2",
                    width=1,
                )
                canvas.create_oval(
                    eye_x + 3, y - 2, eye_x + 7, y + 2,
                    fill="#aab4c2",
                    outline="",
                )
            else:
                canvas.create_line(
                    eye_x - 1, y + 5, eye_x + 11, y - 5,
                    fill="#f08080",
                    width=2,
                )
            canvas.create_text(
                x + 33, y,
                anchor="w",
                text=item_id,
                fill="#e7eaf0" if visible else "#858d98",
                font=("Segoe UI", 8),
            )
            self.visibility_hitboxes.append((x, x + item_width, item))
            x += item_width + 8
        self._update_visibility_toggle_button()

    def _toggle_visibility_icon(self, event):
        canvas = self.player_visibility_canvas
        x = canvas.canvasx(event.x)
        for left, right, item in self.visibility_hitboxes:
            if left <= x <= right:
                self._record_undo()
                item["show_paths"] = not item.get("show_paths", True)
                self._draw()
                self._draw_visibility_icons()
                self.status_var.set(
                    f"Visibility {'shown' if item['show_paths'] else 'hidden'} for {item['id']}."
                )
                return "break"
        return None

    def _toggle_all_player_visibility(self):
        if not self.players:
            return
        show_players = any(
            not player.get("show_paths", True) for player in self.players
        )
        self._record_undo()
        for player in self.players:
            player["show_paths"] = show_players
        self._draw()
        self._draw_visibility_icons()
        self.status_var.set(
            "All players and arrows shown."
            if show_players
            else "All players and arrows hidden."
        )

    def _hide_arrows_up_to_playhead(self):
        frame = self._current_frame()
        player_orders, ball_orders = _movement_arrow_orders_completed_by_frame(
            self.moves,
            frame,
        )
        orders_to_hide = player_orders | ball_orders
        moves_to_hide = [
            move for move in self.moves
            if int(move["order"]) in orders_to_hide
            and move.get("show_path", True)
        ]
        if not moves_to_hide:
            self.status_var.set(f"No movement arrows to hide through frame {frame}.")
            return
        self._record_undo()
        for move in moves_to_hide:
            move["show_path"] = False
        self._draw()
        self._draw_timeline()
        self.status_var.set(
            f"Hidden {len(moves_to_hide)} movement arrow(s) completed by frame {frame}."
        )

    def _unhide_all_arrows(self):
        has_hidden_paths = any(
            not move.get("show_path", True) for move in self.moves
        ) or any(
            not item.get("show_paths", True)
            for item in (*self.players, *self.balls)
        )
        if not has_hidden_paths:
            self.status_var.set("All movement arrows are already visible.")
            return
        self._record_undo()
        for move in self.moves:
            move["show_path"] = True
        for item in (*self.players, *self.balls):
            item["show_paths"] = True
        self._draw()
        self._draw_timeline()
        self.status_var.set("All movement arrows shown.")

    def _update_visibility_toggle_button(self):
        button = getattr(self, "visibility_toggle_button", None)
        if button is None:
            return
        has_players = bool(self.players)
        any_hidden = any(
            not player.get("show_paths", True) for player in self.players
        )
        button.configure(
            text="Unhide all" if any_hidden else "Hide all",
            state="normal" if has_players else "disabled",
        )
        self._set_button_icon(
            button,
            "eye-slash" if any_hidden else "eye",
        )

    def _timeline_frame_at(self, x, label_width=180):
        display_frame = max(
            1,
            round((x - label_width) / self.timeline_zoom) + 1,
        )
        return self._display_frame_to_timeline_frame(display_frame)

    def _seek_timeline_to_x(self, x, label_width=180):
        display_frame = max(
            1,
            round((x - label_width) / self.timeline_zoom) + 1,
        )
        offset = 0
        pauses = sorted(
            getattr(self, "pause_intervals", []),
            key=lambda item: int(item["frame"]),
        )
        for index, pause in enumerate(pauses):
            pause_start = int(pause["frame"]) + offset
            duration = self._pause_duration_frames(pause)
            if display_frame < pause_start:
                break
            if display_frame <= pause_start + duration:
                self._playback_pause_elapsed = display_frame - pause_start
                self._playback_pause_remaining = (
                    duration - self._playback_pause_elapsed
                )
                self._playback_pause_index = index + 1
                self._playback_pause_seek_index = index
                self._set_frame_without_audio_sync(int(pause["frame"]))
                self._finish_timeline_seek()
                return
            offset += duration

        self._playback_pause_elapsed = 0
        self._playback_pause_remaining = 0
        self._playback_pause_seek_index = None
        self._set_frame_without_audio_sync(max(1, display_frame - offset))
        self._finish_timeline_seek()

    def _finish_timeline_seek(self):
        if getattr(self, "sound_preview_enabled", False):
            if self.playing:
                self._sync_audio_preview(
                    self._display_playhead_frame(),
                    force_restart=True,
                )
            else:
                self._stop_audio_preview()

    def _timeline_mouse_move(self, event):
        if self.timeline_drag:
            return
        x = self.timeline_canvas.canvasx(event.x)
        y = self.timeline_canvas.canvasy(event.y)
        row = next(
            (
                item for item in getattr(self, "timeline_rows", [])
                if item["top"] <= y < item["top"] + item["height"]
            ),
            None,
        )
        hovered = None
        if row is not None:
            hovered = next(
                (
                    item for item in row["events"]
                    if item.get("interactive", True)
                    and item["left"] - 19 <= x <= item["right"]
                    and item["top"] - 2 <= y <= item["bottom"] + 2
                ),
                None,
            )
        cursor = ""
        if hovered is not None:
            on_right_edge = abs(x - hovered["right"]) <= 8
            on_left_edge = (
                row["kind"] in ("labels", "video_text")
                and abs(x - hovered["left"]) <= 8
            )
            if (
                not hovered.get("assignment")
                and (on_right_edge or on_left_edge)
            ):
                cursor = "sb_h_double_arrow"
            elif hovered.get("assignment") or hovered.get("pause"):
                cursor = "hand2"
            else:
                cursor = "fleur"
        self.timeline_canvas.configure(cursor=cursor)

    def _timeline_mouse_down(self, event):
        canvas = self.timeline_canvas
        x = canvas.canvasx(event.x)
        y = canvas.canvasy(event.y)
        label_width = 180
        header_height = 30
        if event.y < header_height:
            if event.x >= label_width:
                self._seek_timeline_to_x(x, label_width)
            return
        if event.x < label_width:
            return
        frame = (
            self._timeline_frame_at(x, label_width)
            if x >= label_width
            else None
        )
        ruler_only_seek = getattr(self, "timeline_ruler_only_seek_var", None)
        if (
            event.x >= label_width
            and ruler_only_seek is not None
            and not ruler_only_seek.get()
        ):
            self._seek_timeline_to_x(x, label_width)

        row = next(
            (
                row for row in getattr(self, "timeline_rows", [])
                if row["top"] <= y < row["top"] + row["height"]
            ),
            None,
        )
        event_layout = None
        if row is not None:
            event_layout = next(
                (
                    event for event in row["events"]
                    if event["left"] - 19 <= x <= event["right"]
                    and event["top"] - 2 <= y <= event["bottom"] + 2
                    and event.get("interactive", True)
                ),
                None,
            )
        if row is not None and row.get("kind") == "pauses" and event_layout is not None:
            pause = event_layout["move"]
            self.selected_timeline_pause = pause
            self.selected_timeline_label_interval = None
            self.selected_timeline_text_overlay = None
            self.selected_timeline_move = None
            self.selected_timeline_moves = []
            self.selected_timeline_ball = None
            self._draw_timeline()
            if abs(x - event_layout["right"]) > 8:
                return
            self.timeline_drag = {
                "move": pause,
                "kind": "pauses",
                "mode": "resize",
                "x": x,
                "duration_frames": self._pause_duration_frames(pause),
                "undo_state": self._capture_undo_state(),
            }
            return
        if row is not None and row.get("kind") in ("labels", "video_text"):
            if frame is None:
                return
            is_video_text = row["kind"] == "video_text"
            if event_layout is None and any(
                event.get("fixed_intro")
                and event["left"] <= x <= event["right"]
                and event["top"] - 2 <= y <= event["bottom"] + 2
                for event in row["events"]
            ):
                return
            if event_layout is None:
                if is_video_text:
                    return
                return

            interval = event_layout["move"]
            self.selected_timeline_label_interval = (
                None if is_video_text else interval
            )
            self.selected_timeline_text_overlay = (
                interval if is_video_text else None
            )
            if is_video_text:
                self.selected_equipment_id = None
            self.selected_timeline_pause = None
            self.selected_timeline_move = None
            self.selected_timeline_moves = []
            self.selected_timeline_ball = None
            self._draw()
            self._draw_timeline()
            undo_state = self._capture_undo_state()
            left = event_layout["left"]
            right = event_layout["right"]
            if abs(x - left) <= 8:
                mode = "resize_start"
            elif abs(x - right) <= 8:
                mode = "resize"
            else:
                mode = "move"
            self.timeline_drag = {
                "move": interval,
                "kind": row["kind"],
                "moves": [(interval, int(interval["start_frame"]), int(interval["end_frame"]))],
                "mode": mode,
                "x": x,
                "start": int(interval["start_frame"]),
                "end": int(interval["end_frame"]),
                "ripple": False,
                "ripple_moves": [],
                "frame_scale": 1,
                "undo_state": undo_state,
            }
            return
        if event_layout is None:
            self.selected_timeline_pause = None
            self.selected_timeline_text_overlay = None
            if y >= header_height and frame is not None:
                self.timeline_drag = None
                self.timeline_marquee = {
                    "start_x": x,
                    "start_y": y,
                    "current_x": x,
                    "current_y": y,
                    "shift": bool(getattr(event, "state", 0) & 0x0001),
                    "control": bool(getattr(event, "state", 0) & 0x0004),
                }
                self._draw_timeline()
                self._draw()
            return
        if event_layout.get("assignment"):
            self.selected_timeline_label_interval = None
            self.selected_timeline_text_overlay = None
            self.selected_timeline_pause = None
            self.selected_timeline_ball = event_layout["move"]
            self.selected_timeline_move = None
            self.selected_timeline_moves = []
            self._update_flip_pass_control()
            self._draw()
            self._draw_timeline()
            return
        move = event_layout["move"]
        self.selected_timeline_label_interval = None
        self.selected_timeline_text_overlay = None
        self.selected_timeline_pause = None
        if row["kind"] == "player" and x < event_layout["left"]:
            self._record_undo()
            move["show_path"] = not move.get("show_path", True)
            self.selected_timeline_move = move
            self.selected_timeline_moves = [move]
            self.selected_timeline_ball = None
            self.timeline_speed_var.set(float(move.get("speed", 1.0)))
            self._update_flip_pass_control()
            self._draw()
            self._draw_timeline()
            self.status_var.set(
                f"Movement path {'shown' if move['show_path'] else 'hidden'} for "
                f"#{move['order']} {move['player']}."
            )
            return
        selected_moves = list(getattr(self, "selected_timeline_moves", []))
        already_selected = any(move is selected for selected in selected_moves)
        shift_pressed = bool(getattr(event, "state", 0) & 0x0001)
        control_pressed = bool(getattr(event, "state", 0) & 0x0004)
        if control_pressed:
            if already_selected:
                selected_moves = [selected for selected in selected_moves if selected is not move]
            else:
                selected_moves.append(move)
        elif shift_pressed:
            if not already_selected:
                selected_moves.append(move)
        elif not already_selected:
            selected_moves = [move]
        self.selected_timeline_moves = selected_moves
        if already_selected and control_pressed:
            self.selected_timeline_ball = None
            self.selected_timeline_move = selected_moves[-1] if selected_moves else None
            if self.selected_timeline_move is not None:
                self.timeline_speed_var.set(
                    float(self.selected_timeline_move.get("speed", 1.0))
                )
            self._update_flip_pass_control()
            self._draw()
            self._draw_timeline()
            return
        if not any(move is selected for selected in selected_moves):
            return
        self.selected_timeline_move = move
        self.selected_timeline_ball = None
        self.timeline_speed_var.set(float(move.get("speed", 1.0)))
        self._update_flip_pass_control()
        self._draw()
        self._draw_timeline()
        undo_state = self._capture_undo_state()
        start = int(move["start_frame"])
        end = int(move["end_frame"])
        right = event_layout["right"]
        mode = "resize" if len(selected_moves) == 1 and abs(x - right) <= 8 else "move"
        ripple = self.timeline_ripple_var.get() and (
            mode == "resize"
            or (mode == "move" and len(selected_moves) == 1 and row["kind"] == "player")
        )
        ripple_boundary = end if mode == "move" else start
        self.timeline_drag = {
            "move": move,
            "moves": [
                (selected, int(selected["start_frame"]), int(selected["end_frame"]))
                for selected in selected_moves
            ] if mode == "move" else [(move, start, end)],
            "mode": mode,
            "x": x,
            "start": start,
            "end": end,
            "ripple": ripple,
            "ripple_moves": [
                (candidate, int(candidate["start_frame"]), int(candidate["end_frame"]))
                for candidate in self.moves
                if (
                    candidate is not move
                    and int(candidate["start_frame"]) > ripple_boundary
                    and (
                        mode == "resize"
                        or candidate["player"] == move["player"]
                    )
                )
            ] if ripple else [],
            "frame_scale": (
                BALL_SPEED_MULTIPLIER
                if row["kind"] == "ball" and move["type"] in ("PASS", "SHOT")
                else 1
            ),
            "undo_state": undo_state,
        }

    def _timeline_mouse_drag(self, event):
        if self.timeline_marquee is not None:
            self.timeline_marquee["current_x"] = self.timeline_canvas.canvasx(event.x)
            self.timeline_marquee["current_y"] = self.timeline_canvas.canvasy(event.y)
            self._draw_timeline()
            return
        if not self.timeline_drag:
            return
        drag = self.timeline_drag
        x = self.timeline_canvas.canvasx(event.x)
        delta = round((x - drag["x"]) / self.timeline_zoom)
        if drag.get("kind") == "pauses":
            drag["move"]["duration_seconds"] = (
                max(1, drag["duration_frames"] + delta) / FRAME_RATE
            )
            self._draw_timeline()
            return
        elif drag["mode"] == "resize_start":
            target_frame = self._display_frame_to_timeline_frame(
                self._frame_to_display_frame(drag["start"]) + delta
            )
            drag["move"]["start_frame"] = min(
                target_frame,
                drag["end"] - 1,
            )
            self._draw_timeline()
            return
        elif drag.get("kind") in ("labels", "video_text") and drag["mode"] == "resize":
            target_frame = self._display_frame_to_timeline_frame(
                self._frame_to_display_frame(drag["end"]) + delta
            )
            drag["move"]["end_frame"] = max(
                drag["start"] + 1,
                target_frame,
            )
            self._draw_timeline()
            return
        elif drag.get("kind") in ("labels", "video_text"):
            interval = drag["move"]
            target_frame = self._display_frame_to_timeline_frame(
                self._frame_to_display_frame(drag["start"]) + delta
            )
            move_delta = max(target_frame - drag["start"], 1 - drag["start"])
            interval["start_frame"] = drag["start"] + move_delta
            interval["end_frame"] = drag["end"] + move_delta
            self._draw_timeline()
            return
        elif drag["mode"] == "resize":
            target_frame = self._display_frame_to_timeline_frame(
                self._frame_to_display_frame(drag["end"])
                + round(delta * drag["frame_scale"])
            )
            drag["move"]["end_frame"] = max(
                drag["start"] + 1,
                target_frame,
            )
            if drag["ripple"]:
                shortened_by = max(0, drag["end"] - drag["move"]["end_frame"])
                for move, start, end in drag["ripple_moves"]:
                    move["start_frame"] = start - shortened_by
                    move["end_frame"] = end - shortened_by
            duration = drag["move"]["end_frame"] - drag["move"]["start_frame"]
            base_duration = self._movement_duration_for_move(drag["move"])
            drag["move"]["speed"] = base_duration / max(1, duration)
            self.timeline_speed_var.set(drag["move"]["speed"])
        else:
            first_start = min(start for _move, start, _end in drag["moves"])
            target_frame = self._display_frame_to_timeline_frame(
                self._frame_to_display_frame(first_start) + delta
            )
            move_delta = max(target_frame - first_start, 1 - first_start)
            for move, start, end in drag["moves"]:
                move["start_frame"] = start + move_delta
                move["end_frame"] = end + move_delta
            if drag["ripple"]:
                for move, start, end in drag["ripple_moves"]:
                    move["start_frame"] = start + move_delta
                    move["end_frame"] = end + move_delta
        self._frame_changed()

    def _timeline_mouse_up(self, _event):
        if self.timeline_marquee is not None:
            marquee = self.timeline_marquee
            self.timeline_marquee = None
            left = min(marquee["start_x"], marquee["current_x"])
            right = max(marquee["start_x"], marquee["current_x"])
            top = min(marquee["start_y"], marquee["current_y"])
            bottom = max(marquee["start_y"], marquee["current_y"])
            hits = []
            for row in getattr(self, "timeline_rows", []):
                for event in row["events"]:
                    if (
                        not event.get("assignment")
                        and
                        event.get("interactive", True)
                        and event["left"] <= right
                        and event["right"] >= left
                        and event["top"] <= bottom
                        and event["bottom"] >= top
                        and not any(event["move"] is move for move in hits)
                    ):
                        hits.append(event["move"])
            selected = list(getattr(self, "selected_timeline_moves", []))
            if marquee["control"]:
                for move in hits:
                    if any(move is item for item in selected):
                        selected = [item for item in selected if item is not move]
                    else:
                        selected.append(move)
            elif marquee["shift"]:
                for move in hits:
                    if not any(move is item for item in selected):
                        selected.append(move)
            else:
                selected = hits
            self.selected_timeline_moves = selected
            self.selected_timeline_ball = None
            if not any(
                self.selected_timeline_move is move for move in selected
            ):
                self.selected_timeline_move = selected[-1] if selected else None
            if self.selected_timeline_move is not None:
                self.timeline_speed_var.set(
                    float(self.selected_timeline_move.get("speed", 1.0))
                )
            self._draw_timeline()
            return
        if self.timeline_drag:
            state = self.timeline_drag["undo_state"]
            self.timeline_drag = None
            current_label_intervals = getattr(self, "label_intervals", [])
            current_video_text = getattr(self, "video_text_overlays", [])
            current_pause_intervals = getattr(self, "pause_intervals", [])
            if (
                state["moves"] != self.moves
                or state.get("label_intervals", []) != current_label_intervals
                or state.get("video_text_overlays", []) != current_video_text
                or state.get("pause_intervals", []) != current_pause_intervals
            ):
                self._record_undo(state)
                if (
                    state.get("pause_intervals", []) != current_pause_intervals
                    and state["moves"] == self.moves
                    and state.get("label_intervals", []) == current_label_intervals
                    and state.get("video_text_overlays", []) == current_video_text
                ):
                    status = "Pause duration updated in the timeline."
                elif (
                    state.get("label_intervals", []) != current_label_intervals
                    and state["moves"] == self.moves
                ):
                    status = "Player-label visibility updated in the timeline."
                elif (
                    state.get("video_text_overlays", []) != current_video_text
                    and state["moves"] == self.moves
                ):
                    status = "Video text timing updated in the timeline."
                else:
                    status = "Timeline updated; movement timing will be used in preview and Blender."
                self.status_var.set(status)
                self._draw()

    def _timeline_mousewheel(self, event, x11_direction=None):
        if x11_direction is not None:
            steps = x11_direction
        else:
            steps = -int(event.delta / 120)
            if steps == 0:
                steps = -1 if event.delta > 0 else 1
        steps *= 3
        if getattr(event, "state", 0) & 0x0001:
            self.timeline_canvas.xview_scroll(steps, "units")
        else:
            self.timeline_canvas.yview_scroll(steps, "units")
        return "break"

    def _apply_selected_move_speed(self):
        move = self.selected_timeline_move
        if move not in self.moves:
            self.status_var.set("Select a movement block in the timeline first.")
            return
        try:
            speed = float(self.timeline_speed_var.get())
        except (tk.TclError, TypeError, ValueError):
            self.status_var.set("Enter a valid movement speed.")
            return
        if not 0.25 <= speed <= 8.0:
            self.status_var.set("Movement speed must be between 0.25× and 8×.")
            return
        self._record_undo()
        move["speed"] = speed
        duration = self._movement_duration_for_move(move, speed)
        move["end_frame"] = move["start_frame"] + duration
        self._frame_changed()
        self.status_var.set(
            f"Set {move['type'].lower()} #{move['order']} speed to {speed:g}×."
        )

    def _apply_video_playback_speed(self, _event=None):
        try:
            target_speed = float(self.video_playback_speed_var.get())
        except (tk.TclError, TypeError, ValueError):
            self.status_var.set("Video speed must be a number from 10 to 100%.")
            return
        if not math.isfinite(target_speed) or not 10 <= target_speed <= 100:
            self.status_var.set("Video speed must be a number from 10 to 100%.")
            return

        if self._rescale_timeline_for_video_speed(target_speed):
            self.status_var.set(
                f"Set video speed to {target_speed:g}%; timeline and preview updated."
            )

    def _rescale_timeline_for_video_speed(self, target_speed, record_undo=True):
        current_speed = float(self._timeline_video_speed)
        if math.isclose(target_speed, current_speed):
            return False

        if record_undo:
            undo_state = self._capture_undo_state()
            undo_state["video_playback_speed"] = current_speed
            self._record_undo(undo_state)
        scale = current_speed / target_speed
        intro_offset = self._first_activity_frame() - 1

        def scale_frame(frame):
            frame = int(frame)
            if frame > intro_offset:
                return intro_offset + max(
                    1,
                    round(1 + (frame - intro_offset - 1) * scale),
                )
            return max(1, round(1 + (frame - 1) * scale))

        for player in self.players:
            keyframes = player.get("keyframes", [])
            for keyframe in keyframes:
                keyframe["frame"] = scale_frame(keyframe["frame"])
            keyframes.sort(key=lambda keyframe: keyframe["frame"])
        for ball in self.balls:
            if "start_frame" in ball:
                ball["start_frame"] = scale_frame(ball["start_frame"])
        for move in self.moves:
            move["start_frame"] = scale_frame(move["start_frame"])
            move["end_frame"] = max(
                move["start_frame"] + 1,
                scale_frame(move["end_frame"]),
            )
        for interval in self.label_intervals:
            interval["start_frame"] = scale_frame(interval["start_frame"])
            interval["end_frame"] = max(
                interval["start_frame"] + 1,
                scale_frame(interval["end_frame"]),
            )
        for overlay in getattr(self, "video_text_overlays", []):
            overlay["start_frame"] = scale_frame(overlay["start_frame"])
            overlay["end_frame"] = max(
                overlay["start_frame"] + 1,
                scale_frame(overlay["end_frame"]),
            )
        for pause in getattr(self, "pause_intervals", []):
            pause["frame"] = scale_frame(pause["frame"])

        self._timeline_video_speed = target_speed
        self.video_playback_speed_var.set(f"{target_speed:g}")
        self.frame_var.set(scale_frame(self._current_frame()))
        self._frame_changed()
        return True

    def _set_frame_without_audio_sync(self, frame):
        previous_suppression = getattr(self, "_suppress_audio_frame_sync", False)
        self._suppress_audio_frame_sync = True
        try:
            self.frame_var.set(frame)
        finally:
            self._suppress_audio_frame_sync = previous_suppression

    def _frame_changed(self, *_args):
        frame = self._current_frame()
        pause_seek_index = getattr(self, "_playback_pause_seek_index", None)
        if pause_seek_index is not None:
            pauses = sorted(
                getattr(self, "pause_intervals", []),
                key=lambda item: int(item["frame"]),
            )
            if (
                pause_seek_index >= len(pauses)
                or int(pauses[pause_seek_index]["frame"]) != frame
            ):
                self._playback_pause_seek_index = None
                self._playback_pause_elapsed = 0
                self._playback_pause_remaining = 0
        if hasattr(self, "timeline_scale"):
            self.timeline_scale.configure(to=self._max_frame())
            self.timeline_scale.set(frame)
        for player in self.players:
            player["x"], player["y"] = self._preview_position(player, frame)
        self._draw()
        self._draw_timeline()
        if (
            self.sound_preview_enabled
            and self.playing
            and not self._suppress_audio_frame_sync
        ):
            self._sync_audio_preview(
                self._display_playhead_frame(),
                force_restart=True,
            )
        elif (
            self.sound_preview_enabled
            and getattr(self, "_audio_preview_paused", False)
        ):
            self._stop_audio_preview()

    def _get_audio_preview_backend(self):
        if self._audio_preview_backend is None:
            import pygame

            if pygame.mixer.get_init() is None:
                pygame.mixer.init(buffer=AUDIO_PREVIEW_MIXER_BUFFER)
            self._audio_preview_backend = pygame
        return self._audio_preview_backend

    def _stop_audio_preview(self):
        backend = self._audio_preview_backend
        if backend is not None and backend.mixer.get_init() is not None:
            backend.mixer.music.stop()
        self._audio_preview_paused = False

    def _pause_audio_preview(self):
        backend = self._audio_preview_backend
        if (
            not self.sound_preview_enabled
            or backend is None
            or backend.mixer.get_init() is None
        ):
            return
        try:
            if backend.mixer.music.get_busy():
                backend.mixer.music.pause()
                self._audio_preview_paused = True
        except backend.error as error:
            self._audio_preview_failed(error)

    def _resume_audio_preview(self):
        backend = self._audio_preview_backend
        if (
            not self._audio_preview_paused
            or backend is None
            or backend.mixer.get_init() is None
        ):
            self._audio_preview_paused = False
            return False
        try:
            backend.mixer.music.unpause()
            self._audio_preview_paused = False
            return True
        except backend.error as error:
            self._audio_preview_failed(error)
            return False

    def _sync_audio_preview(self, frame, force_restart=False):
        if not self.sound_preview_enabled:
            return
        path = _resolve_audio_path(self.voice_audio_var.get().strip())
        if not path:
            return
        if not Path(path).is_file():
            self._audio_preview_failed(
                FileNotFoundError("Choose an existing Voice-over after intro file.")
            )
            return
        try:
            import pygame
        except ImportError as error:
            self._audio_preview_failed(error)
            return
        try:
            backend = self._get_audio_preview_backend()
            start_seconds = max(0, int(frame) - 1) / FRAME_RATE
            if (
                path == self._audio_preview_path
                and self.playing
                and not force_restart
            ):
                return
            if path != self._audio_preview_path:
                backend.mixer.music.stop()
                backend.mixer.music.load(path)
                self._audio_preview_path = path
            if start_seconds > 0:
                backend.mixer.music.play(start=start_seconds)
            else:
                backend.mixer.music.play()
            self._audio_preview_start_seconds = start_seconds
            self._audio_preview_paused = False
        except (OSError, pygame.error) as error:
            self._audio_preview_failed(error)

    def _audio_preview_failed(self, error):
        self.sound_preview_enabled = False
        self._stop_audio_preview()
        self._update_sound_preview_button()
        messagebox.showerror(
            APP_TITLE,
            f"Could not play the voice-over preview:\n{error}",
            parent=self.root,
        )

    def _update_sound_preview_button(self):
        button = getattr(self, "sound_preview_button", None)
        if button is None:
            return
        path = _resolve_audio_path(self.voice_audio_var.get().strip())
        available = bool(path and Path(path).is_file())
        if not available and self.sound_preview_enabled:
            self._stop_audio_preview()
        button.configure(
            text="Sound on" if self.sound_preview_enabled else "Sound off",
            state="normal" if available else "disabled",
        )
        self._set_button_icon(
            button,
            "volume-high" if self.sound_preview_enabled else "volume-xmark",
            "#8fdda6" if self.sound_preview_enabled else "#c8d7e8",
        )

    def _update_play_button(self):
        button = getattr(self, "play_button", None)
        if button is None:
            return
        is_playing = bool(self.playing)
        button.configure(text="Pause" if is_playing else "Play")
        self._set_button_icon(
            button,
            "pause" if is_playing else "play",
            "#e9c477" if is_playing else "#8fdda6",
        )

    def _voice_audio_changed(self, *_args):
        self._stop_audio_preview()
        self._audio_preview_path = None
        self._update_sound_preview_button()
        if getattr(self, "timeline_canvas", None) is not None:
            self._draw_timeline()
        if self.sound_preview_enabled and self.playing:
            self._sync_audio_preview(
                self._display_playhead_frame(),
                force_restart=True,
            )

    def _language_audio_paths_changed(self, *_args):
        english_path = self.voice_audio_english_var.get().strip()
        swedish_path = self.voice_audio_swedish_var.get().strip()
        preview_path = swedish_path or english_path
        if self.voice_audio_var.get() != preview_path:
            self.voice_audio_var.set(preview_path)

    def _toggle_sound_preview(self):
        if getattr(self, "sound_preview_enabled", False):
            self.sound_preview_enabled = False
            self._stop_audio_preview()
        else:
            path = _resolve_audio_path(self.voice_audio_var.get().strip())
            if not path or not Path(path).is_file():
                return
            self.sound_preview_enabled = True
            if self.playing:
                self._sync_audio_preview(
                    self._display_playhead_frame(),
                    force_restart=True,
                )
        self._update_sound_preview_button()

    def _scale_frame_changed(self, value):
        frame = max(1, round(float(value)))
        if self._current_frame() != frame:
            self._set_frame_without_audio_sync(frame)
            if self.sound_preview_enabled and self.playing:
                self._sync_audio_preview(
                    self._display_playhead_frame(),
                    force_restart=True,
                )

    def _toggle_playback(self):
        if self.playing:
            self.playing = False
            self._update_play_button()
            self.root.after_cancel(self.play_after_id)
            self.play_after_id = None
            self._pause_audio_preview()
            return
        self.playing = True
        self._update_play_button()
        resuming_pause = (
            self._playback_pause_remaining > 0
            or self._playback_pause_seek_index is not None
        )
        restart_at_beginning = self._current_frame() >= self._max_frame()
        if restart_at_beginning:
            self._stop_audio_preview()
            self._set_frame_without_audio_sync(1)
            resuming_pause = False
        if not resuming_pause:
            pauses = sorted(self.pause_intervals, key=lambda pause: pause["frame"])
            self._playback_pause_index = next(
                (
                    index for index, pause in enumerate(pauses)
                    if pause["frame"] >= self._current_frame()
                ),
                len(pauses),
            )
            self._playback_pause_remaining = 0
            self._playback_pause_elapsed = 0
            self._playback_pause_seek_index = None
            if (
                self._playback_pause_index < len(pauses)
                and pauses[self._playback_pause_index]["frame"] == self._current_frame()
            ):
                pause = pauses[self._playback_pause_index]
                self._playback_pause_index += 1
                self._playback_pause_remaining = max(
                    1,
                    round(pause["duration_seconds"] * FRAME_RATE),
                )
        if not self._resume_audio_preview():
            self._sync_audio_preview(
                self._display_playhead_frame(),
                force_restart=True,
            )
        if self._playback_pause_remaining:
            self.play_after_id = self.root.after(
                round(1000 / FRAME_RATE),
                self._play_next_frame,
            )
        else:
            self._play_next_frame()

    def _space_playback(self, _event=None):
        if self._text_input_has_focus():
            return None
        self._toggle_playback()
        return "break"

    def _sync_playhead_to_audio(self):
        if not getattr(self, "sound_preview_enabled", False):
            return False
        backend = getattr(self, "_audio_preview_backend", None)
        if backend is None:
            return False
        try:
            if (
                backend.mixer.get_init() is None
                or not backend.mixer.music.get_busy()
            ):
                return False
            elapsed_milliseconds = backend.mixer.music.get_pos()
        except backend.error:
            return False
        if (
            not isinstance(elapsed_milliseconds, (int, float))
            or elapsed_milliseconds < 0
        ):
            return False

        display_seconds = (
            getattr(self, "_audio_preview_start_seconds", 0.0)
            + elapsed_milliseconds / 1000
        )
        display_frame = max(1, round(display_seconds * FRAME_RATE) + 1)
        pauses = sorted(
            getattr(self, "pause_intervals", []),
            key=lambda item: int(item["frame"]),
        )
        offset = 0
        for index, pause in enumerate(pauses):
            pause_start = int(pause["frame"]) + offset
            duration = self._pause_duration_frames(pause)
            pause_end = pause_start + duration
            if pause_start <= display_frame <= pause_end:
                self._playback_pause_elapsed = display_frame - pause_start
                self._playback_pause_remaining = pause_end - display_frame
                self._playback_pause_index = index + 1
                self._playback_pause_seek_index = index
                self._set_frame_without_audio_sync(int(pause["frame"]))
                return True
            offset += duration

        frame = self._display_frame_to_timeline_frame(display_frame)
        self._playback_pause_elapsed = 0
        self._playback_pause_remaining = 0
        self._playback_pause_seek_index = None
        self._playback_pause_index = next(
            (
                index
                for index, pause in enumerate(pauses)
                if int(pause["frame"]) >= frame
            ),
            len(pauses),
        )
        self._set_frame_without_audio_sync(frame)
        return True

    def _audio_preview_is_playing(self):
        backend = getattr(self, "_audio_preview_backend", None)
        if not self.sound_preview_enabled or backend is None:
            return False
        try:
            return (
                backend.mixer.get_init() is not None
                and backend.mixer.music.get_busy()
            )
        except backend.error:
            return False

    def _play_next_frame(self):
        if not self.playing:
            return
        previous_frame = self._current_frame()
        previous_pause_elapsed = self._playback_pause_elapsed
        if self._sync_playhead_to_audio():
            if (
                self._current_frame() == previous_frame
                and self._playback_pause_elapsed != previous_pause_elapsed
            ):
                self._draw_timeline()
            self.play_after_id = self.root.after(
                round(1000 / FRAME_RATE),
                self._play_next_frame,
            )
            return
        if self._playback_pause_remaining > 0:
            self._playback_pause_elapsed += 1
            self._playback_pause_remaining -= 1
            self._draw_timeline()
            if self._playback_pause_remaining > 0:
                self.play_after_id = self.root.after(
                    round(1000 / FRAME_RATE),
                    self._play_next_frame,
                )
                return
            self._playback_pause_elapsed = 0
            self._playback_pause_seek_index = None
        elif self._playback_pause_seek_index is not None:
            self._playback_pause_elapsed = 0
            self._playback_pause_seek_index = None
        pauses = sorted(self.pause_intervals, key=lambda pause: pause["frame"])
        if (
            self._playback_pause_index < len(pauses)
            and pauses[self._playback_pause_index]["frame"] == self._current_frame()
        ):
            pause = pauses[self._playback_pause_index]
            self._playback_pause_index += 1
            self._playback_pause_remaining = max(
                0,
                round(pause["duration_seconds"] * FRAME_RATE) - 1,
            )
            if self._playback_pause_remaining:
                self._playback_pause_elapsed = 1
                self._draw_timeline()
                self.play_after_id = self.root.after(
                    round(1000 / FRAME_RATE),
                    self._play_next_frame,
                )
                return
        if self._current_frame() >= self._max_frame():
            if self._audio_preview_is_playing():
                self._set_frame_without_audio_sync(self._max_frame())
                self.play_after_id = self.root.after(
                    round(1000 / FRAME_RATE),
                    self._play_next_frame,
                )
                return
            self._set_frame_without_audio_sync(1)
            self._playback_pause_index = 0
            self._playback_pause_elapsed = 0
            self._sync_audio_preview(1, force_restart=True)
        else:
            self._set_frame_without_audio_sync(self._current_frame() + 1)
        self.play_after_id = self.root.after(
            round(1000 / FRAME_RATE),
            self._play_next_frame,
        )

    def _stop_playback(self):
        self.playing = False
        self._update_play_button()
        if self.play_after_id is not None:
            self.root.after_cancel(self.play_after_id)
            self.play_after_id = None
        self._playback_pause_index = 0
        self._playback_pause_remaining = 0
        self._playback_pause_elapsed = 0
        self._playback_pause_seek_index = None
        self._suppress_audio_frame_sync = True
        try:
            self.frame_var.set(1)
        finally:
            self._suppress_audio_frame_sync = False
        self._stop_audio_preview()

    @staticmethod
    def _point_along_path(points, factor):
        if len(points) == 1:
            return points[0]
        segments = []
        total_length = 0.0
        for start, end in zip(points, points[1:]):
            length = ((end[0] - start[0]) ** 2 + (end[1] - start[1]) ** 2) ** 0.5
            segments.append((start, end, length))
            total_length += length
        if total_length == 0:
            return points[-1]
        distance = max(0.0, min(1.0, factor)) * total_length
        for start, end, length in segments:
            if distance <= length:
                amount = 0.0 if length == 0 else distance / length
                return (
                    start[0] + (end[0] - start[0]) * amount,
                    start[1] + (end[1] - start[1]) * amount,
                )
            distance -= length
        return points[-1]

    def _preview_position(self, player, frame):
        position = self._position_at(player, frame)
        player_moves = sorted(
            (
                move for move in self._timed_moves()
                if move["player"] == player["id"]
                and move["type"] not in (
                    "PASS",
                    "SHOT",
                    "ROTATE",
                    BALL_TO_SPACE,
                    BALL_PICKUP,
                )
            ),
            key=lambda move: (move["start_frame"], move["order"]),
        )
        for move in player_moves:
            if frame < move["start_frame"]:
                continue
            duration = max(1, move["end_frame"] - move["start_frame"])
            factor = min(1.0, (frame - move["start_frame"]) / duration)
            position = self._point_along_path(move["points"], factor)
        return position

    @staticmethod
    def _path_direction_degrees(points, factor):
        if len(points) < 2:
            return None
        segments = []
        total_length = 0.0
        for start, end in zip(points, points[1:]):
            dx = end[0] - start[0]
            dy = end[1] - start[1]
            length = math.hypot(dx, dy)
            if length:
                segments.append((dx, dy, length))
                total_length += length
        if not total_length:
            return None

        distance = max(0.0, min(1.0, factor)) * total_length
        for dx, dy, length in segments:
            if distance <= length:
                return math.degrees(math.atan2(dy, dx))
            distance -= length
        dx, dy, _ = segments[-1]
        return math.degrees(math.atan2(dy, dx))

    def _preview_facing_degrees(self, player, frame):
        facing_degrees = float(player.get("facing_degrees", 0.0))
        for move in self._timed_moves():
            if move["player"] != player["id"] or frame < move["start_frame"]:
                continue
            if move["type"] == "ROTATE":
                start = float(move["start_facing_degrees"])
                delta = float(move["rotation_delta_degrees"])
                duration = max(1, move["end_frame"] - move["start_frame"])
                factor = min(1.0, (frame - move["start_frame"]) / duration)
                facing_degrees = (start + delta * factor) % 360
                continue
            if move["type"] == GOALIE_SIDE_STEP:
                continue
            if move["type"] not in ("RUN", "BACKRUN", "DRIBBLE", "STEAL"):
                continue
            duration = max(1, move["end_frame"] - move["start_frame"])
            factor = min(1.0, (frame - move["start_frame"]) / duration)
            direction = self._path_direction_degrees(move["points"], factor)
            if direction is not None:
                facing_degrees = (
                    (direction + 180) % 360
                    if move["type"] == "BACKRUN"
                    else direction
                )
        return facing_degrees

    def _pass_endpoint_at_arrival(
        self, receiver, start_frame, duration_frames, initial_pass_lead_in=0
    ):
        arrival_frame = int(start_frame) + initial_pass_lead_in + max(
            1, round(max(1, int(duration_frames)) / BALL_SPEED_MULTIPLIER)
        )
        return self._preview_position(receiver, arrival_frame)

    def _draw_preview_ball(self):
        frame = self._current_frame()
        scale = self._canvas_scale_factor()
        for position in self._ball_positions_at_frame(frame, visible_only=True):
            x, y = self._to_canvas(position)
            self._draw_floorball_icon(self.canvas, x, y, radius=6 * scale)

    def _ball_path_visible(self, move, assignments):
        if move["type"] not in ("PASS", "SHOT", "STEAL", BALL_TO_SPACE):
            return True
        if move["type"] == "STEAL" and move.get("transfer_ball") is False:
            return True
        ball_id = assignments.get(move["order"])
        if ball_id is None:
            return True
        ball = next((item for item in self.balls if item["id"] == ball_id), None)
        return ball is None or ball.get("show_paths", True)

    def _initial_pass_order(self, moves=None):
        timeline_moves = self._timed_moves() if moves is None else sorted(
            moves,
            key=lambda move: (move["start_frame"], move["order"]),
        )
        if timeline_moves and timeline_moves[0]["type"] == "PASS":
            return int(timeline_moves[0]["order"])
        return None

    def _initial_pass_extra_frames(self, moves=None):
        timeline_moves = self._timed_moves() if moves is None else sorted(
            moves,
            key=lambda move: (move["start_frame"], move["order"]),
        )
        if not timeline_moves or timeline_moves[0]["type"] != "PASS":
            return 0
        if timeline_moves[0].get("start_at_playhead"):
            return 0
        start = int(timeline_moves[0]["start_frame"])
        return max(
            0,
            self._video_speed_frames(PASS_STILL_ANTICIPATION_FRAMES)
            - max(0, start - 1),
        )

    def _video_speed_frames(self, frames):
        return max(
            1,
            round(
                frames
                * 100.0
                / max(10.0, getattr(self, "_timeline_video_speed", 100.0))
            ),
        )

    def _add_initial_pass_lead_in(self, moves=None):
        timeline_moves = self._timed_moves() if moves is None else sorted(
            moves,
            key=lambda move: (move["start_frame"], move["order"]),
        )
        if timeline_moves and timeline_moves[0].get("start_at_playhead"):
            return 0
        lead_in = self._initial_pass_extra_frames(timeline_moves)
        if lead_in:
            for move in timeline_moves:
                move["start_frame"] = int(move["start_frame"]) + lead_in
                move["end_frame"] = int(move["end_frame"]) + lead_in
        return lead_in

    def _is_initial_pass_candidate(self, start_frame, order):
        return not self.moves or (int(start_frame), int(order)) < min(
            (int(move["start_frame"]), int(move["order"]))
            for move in self.moves
        )

    def _initial_pass_lead_in_for_candidate(self, start_frame, order):
        if not self._is_initial_pass_candidate(start_frame, order):
            return 0
        return max(
            0,
            self._video_speed_frames(PASS_STILL_ANTICIPATION_FRAMES)
            - max(0, int(start_frame) - 1),
        )

    def _ball_move_start_frame(self, move, initial_pass_order=None):
        start = int(move["start_frame"])
        initial_pass_order = (
            self._initial_pass_order()
            if initial_pass_order is None
            else initial_pass_order
        )
        if (
            move["type"] == "PASS"
            and int(move["order"]) == initial_pass_order
        ):
            return start + self._initial_pass_extra_frames()
        return start

    def _ball_move_travel_end_frame(self, move):
        start = self._ball_move_start_frame(move)
        duration = max(
            1,
            int(move["end_frame"]) - int(move["start_frame"]),
        )
        travel_duration = (
            max(1, round(duration / BALL_SPEED_MULTIPLIER))
            if move["type"] in ("PASS", "SHOT")
            else duration
        )
        return start + travel_duration

    def _pass_preview_points(self, move, start_frame=None, travel_end_frame=None):
        if move["type"] != "PASS" or not move.get("receiver"):
            return move["points"]
        passer = next(
            (player for player in self.players if player["id"] == move["player"]),
            None,
        )
        receiver = next(
            (player for player in self.players if player["id"] == move["receiver"]),
            None,
        )
        if passer is None or receiver is None:
            return move["points"]
        start_frame = (
            self._ball_move_start_frame(move)
            if start_frame is None
            else start_frame
        )
        travel_end_frame = (
            self._ball_move_travel_end_frame(move)
            if travel_end_frame is None
            else travel_end_frame
        )
        start = self._preview_position(passer, start_frame)
        end = self._preview_position(receiver, travel_end_frame)
        if start is None or end is None:
            return move["points"]
        return [start, end]

    def _steal_ball_preview_points(self, move):
        source = next(
            (
                player for player in self.players
                if player["id"] == move.get("target_player")
            ),
            None,
        )
        thief = next(
            (player for player in self.players if player["id"] == move["player"]),
            None,
        )
        if source is None or thief is None:
            return move["points"]
        start = self._preview_position(source, int(move["start_frame"]))
        end = self._preview_position(thief, int(move["end_frame"]))
        return [start, end] if start is not None and end is not None else move["points"]

    def _ball_move_assignments(self):
        owners = {
            ball["id"]: {
                "player": ball["player"],
                "acquired": int(ball.get("start_frame", 1)),
                "index": index,
            }
            for index, ball in enumerate(self.balls)
        }
        pending_transfers = []
        assignments = {}
        transfer_index = 0
        moves = sorted(
            self._timed_moves(),
            key=lambda move: (move["start_frame"], move["order"]),
        )
        for move in moves:
            start = int(move["start_frame"])
            pending_transfers.sort(key=lambda transfer: (transfer[0], transfer[1]))
            while pending_transfers and pending_transfers[0][0] <= start:
                frame, order, ball_id, receiver, _ = pending_transfers.pop(0)
                state = owners[ball_id]
                state["player"] = receiver
                state["acquired"] = frame
                state["index"] = order
            if move["type"] == BALL_PICKUP:
                ball_id = move.get("ball_id")
                state = owners.get(ball_id)
                if (
                    not isinstance(ball_id, str)
                    or state is None
                    or state["player"] is not None
                    or state["acquired"] > start
                ):
                    continue
                assignments[move["order"]] = ball_id
                owners[ball_id] = {
                    "player": move["player"],
                    "acquired": start,
                    "index": int(move["order"]),
                }
                continue
            if move["type"] not in BALL_MOVE_TYPES:
                continue
            if move["type"] == "STEAL" and move.get("transfer_ball") is False:
                continue
            owner_player = (
                move.get("target_player")
                if move["type"] == "STEAL"
                else move["player"]
            )
            requested_ball_id = (
                move.get("ball_id")
                if move["type"] in ("STEAL", BALL_TO_SPACE)
                else None
            )
            candidates = [
                (state["acquired"], state["index"], ball_id)
                for ball_id, state in owners.items()
                if (
                    move["type"] == BALL_TO_SPACE
                    and (
                        ball_id == requested_ball_id
                        if requested_ball_id is not None
                        else state["player"] == owner_player
                    )
                    or move["type"] != BALL_TO_SPACE
                    and state["player"] == owner_player
                    and (
                        requested_ball_id is None
                        or ball_id == requested_ball_id
                    )
                )
                and state["acquired"] <= start
            ]
            if not candidates:
                incoming_index = next(
                    (
                        index for index, transfer in enumerate(pending_transfers)
                        if transfer[3] == owner_player
                        and (
                            transfer[4] != "STEAL"
                            or transfer[0] <= start
                        )
                        and (
                            requested_ball_id is None
                            or transfer[2] == requested_ball_id
                        )
                    ),
                    None,
                )
                if incoming_index is not None:
                    frame, order, ball_id, receiver, _ = pending_transfers.pop(
                        incoming_index
                    )
                    owners[ball_id] = {
                        "player": receiver,
                        "acquired": start,
                        "index": order,
                    }
                    candidates = [(start, order, ball_id)]
            if not candidates:
                continue
            ball_id = max(candidates)[2]
            assignments[move["order"]] = ball_id
            if move["type"] == "PASS":
                transfer_index += 1
                pending_transfers.append((
                    self._ball_move_travel_end_frame(move),
                    int(move["order"]) * 10000 + transfer_index,
                    ball_id,
                    move.get("receiver"),
                    "PASS",
                ))
            elif move["type"] == "STEAL":
                transfer_index += 1
                pending_transfers.append((
                    steal_transfer_frame(move),
                    int(move["order"]) * 10000 + transfer_index,
                    ball_id,
                    move["player"],
                    "STEAL",
                ))
                owners[ball_id] = {
                    "player": None,
                    "acquired": start,
                    "index": int(move["order"]),
                }
            elif move["type"] == BALL_TO_SPACE:
                owners[ball_id]["player"] = None
            elif move["type"] == "SHOT":
                owners[ball_id]["player"] = None
        return assignments

    def _ball_positions_at_frame(self, frame, visible_only=False, ball_id=None):
        assignments = self._ball_move_assignments()
        moves = sorted(
            self._timed_moves(),
            key=lambda move: (move["start_frame"], move["order"]),
        )
        initial_pass_order = self._initial_pass_order(moves)
        positions = []
        for ball in self.balls:
            if ball_id is not None and ball["id"] != ball_id:
                continue
            if visible_only and not ball.get("show_paths", True):
                continue
            if frame < int(ball.get("start_frame", 1)):
                continue
            owner = ball["player"]
            position = (
                tuple(ball["position"])
                if owner is None and ball.get("position") is not None
                else None
            )
            for move in moves:
                ball_start = self._ball_move_start_frame(move, initial_pass_order)
                if assignments.get(move["order"]) != ball["id"] or frame < ball_start:
                    continue
                duration = max(1, move["end_frame"] - move["start_frame"])
                travel_duration = (
                    max(1, round(duration / BALL_SPEED_MULTIPLIER))
                    if move["type"] in ("PASS", "SHOT")
                    else duration
                )
                factor = min(1.0, (frame - ball_start) / travel_duration)
                if move["type"] == BALL_PICKUP:
                    owner = move["player"]
                    position = None
                elif move["type"] == "PASS":
                    if frame <= ball_start + travel_duration:
                        pass_points = self._pass_preview_points(
                            move,
                            ball_start,
                            ball_start + travel_duration,
                        )
                        position = self._point_along_path(pass_points, factor)
                        owner = None
                    else:
                        owner = move.get("receiver")
                        position = (
                            None
                            if owner
                            else self._pass_preview_points(move)[-1]
                        )
                elif move["type"] == "SHOT":
                    position = self._point_along_path(move["points"], factor)
                    owner = None
                elif move["type"] == BALL_TO_SPACE:
                    position = self._point_along_path(move["points"], factor)
                    owner = None
                elif move["type"] == "DRIBBLE" and frame <= move["end_frame"]:
                    position = self._point_along_path(
                        self._dribble_path(move["points"]),
                        factor,
                    )
                    position = (position[0] + 0.012, position[1] + 0.012)
                    owner = move["player"]
                elif move["type"] == "STEAL":
                    transfer_frame = steal_transfer_frame(move)
                    if frame >= transfer_frame:
                        owner = move["player"]
                    else:
                        thief = next(
                            (item for item in self.players if item["id"] == move["player"]),
                            None,
                        )
                        source = next(
                            (
                                item for item in self.players
                                if item["id"] == move.get("target_player")
                            ),
                            None,
                        )
                        if thief is not None and source is not None:
                            source_position = self._preview_position(source, ball_start)
                            thief_position = self._preview_position(thief, frame)
                            if source_position is not None and thief_position is not None:
                                factor = min(
                                    1.0,
                                    max(
                                        0.0,
                                        (frame - ball_start)
                                        / max(1, transfer_frame - ball_start),
                                    ),
                                )
                                position = (
                                    source_position[0]
                                    + (thief_position[0] - source_position[0]) * factor
                                    + 0.012,
                                    source_position[1]
                                    + (thief_position[1] - source_position[1]) * factor
                                    + 0.012,
                                )
                                owner = None
            if position is None and owner:
                player = next(
                    (item for item in self.players if item["id"] == owner),
                    None,
                )
                if player:
                    position = self._preview_position(player, frame)
                    if position:
                        position = (position[0] + 0.012, position[1] + 0.012)
            if position:
                positions.append(position)
        return positions

    def _ball_owner_at_frame(self, ball_id, frame):
        assignments = self._ball_move_assignments()
        moves = sorted(
            self._timed_moves(),
            key=lambda move: (move["start_frame"], move["order"]),
        )
        initial_pass_order = self._initial_pass_order(moves)
        ball = next(
            (item for item in self.balls if item["id"] == ball_id),
            None,
        )
        if ball is None or frame < int(ball.get("start_frame", 1)):
            return None
        owner = ball["player"]
        for move in moves:
            ball_start = self._ball_move_start_frame(move, initial_pass_order)
            if assignments.get(move["order"]) != ball_id or frame < ball_start:
                continue
            if move["type"] == "PASS":
                owner = (
                    move.get("receiver")
                    if frame > self._ball_move_travel_end_frame(move)
                    else None
                )
            elif move["type"] == BALL_PICKUP:
                owner = move["player"]
            elif move["type"] in ("SHOT", BALL_TO_SPACE):
                owner = None
            elif move["type"] == "DRIBBLE" and frame <= move["end_frame"]:
                owner = move["player"]
            elif move["type"] == "STEAL":
                owner = (
                    move["player"]
                    if frame >= steal_transfer_frame(move)
                    else None
                )
        return owner

    def _player_has_ball_at_frame(self, player_id, frame, ball_id=None):
        return any(
            ball["id"] == ball_id or ball_id is None
            for ball in self.balls
            if self._ball_owner_at_frame(ball["id"], frame) == player_id
        )

    def _ball_in_transit_at_frame(self, ball_id, frame):
        assignments = self._ball_move_assignments()
        for move in self._timed_moves():
            if assignments.get(move["order"]) != ball_id:
                continue
            start = self._ball_move_start_frame(move)
            if move["type"] == "PASS":
                end = self._ball_move_travel_end_frame(move)
            elif move["type"] == "STEAL":
                end = steal_transfer_frame(move)
            elif move["type"] in ("SHOT", BALL_TO_SPACE):
                end = int(move["end_frame"])
                if move["type"] == "SHOT":
                    duration = max(1, int(move["end_frame"]) - int(move["start_frame"]))
                    end = start + max(
                        1,
                        round(duration / BALL_SPEED_MULTIPLIER),
                    )
            else:
                continue
            if start <= frame < end:
                return True
        return False

    def _nearby_ball_for_player(self, player, frame):
        candidates = []
        for item in getattr(self, "equipment", []):
            if item.get("type") == "BALL":
                candidates.append({
                    "kind": "equipment",
                    "item": item,
                    "position": (item["x"], item["y"]),
                })
        assignments = self._ball_move_assignments()
        for ball in getattr(self, "balls", []):
            if ball.get("player") is not None or frame < int(ball.get("start_frame", 1)):
                continue
            if any(
                assignments.get(move["order"]) == ball["id"]
                and int(move["start_frame"]) <= frame
                for move in self._timed_moves()
            ):
                continue
            positions = self._ball_positions_at_frame(frame, ball_id=ball["id"])
            if positions:
                candidates.append({
                    "kind": "assigned",
                    "item": ball,
                    "position": positions[0],
                })
        if not candidates:
            return None
        player_position = self._preview_position(player, frame)
        closest = min(
            candidates,
            key=lambda candidate: math.hypot(
                (candidate["position"][0] - player_position[0]) * RINK_WIDTH_M,
                (candidate["position"][1] - player_position[1]) * RINK_HEIGHT_M,
            ),
        )
        return closest if math.hypot(
            (closest["position"][0] - player_position[0]) * RINK_WIDTH_M,
            (closest["position"][1] - player_position[1]) * RINK_HEIGHT_M,
        ) <= 1.5 else None

    def _assign_ball_to_selected_player(self, from_start=True):
        player = next(
            (item for item in self.players if item["id"] == self.selected_player),
            None,
        )
        if player is None:
            self.status_var.set("Select a player before assigning a ball.")
            return
        start_frame = 1 if from_start else self._current_frame()
        if self._player_has_ball_at_frame(player["id"], start_frame):
            self.status_var.set(f"{player['id']} already has an assigned ball.")
            return
        nearby_ball = self._nearby_ball_for_player(player, start_frame)
        self._record_undo()
        if nearby_ball and nearby_ball["kind"] == "equipment":
            equipment = nearby_ball["item"]
            ball_number = int(getattr(self, "next_ball", 1))
            existing_ids = {item["id"] for item in self.balls}
            while f"Ball{ball_number}" in existing_ids:
                ball_number += 1
            pending = {
                "ball_id": f"Ball{ball_number}",
                "equipment_id": equipment["id"],
                "new_ball_number": ball_number,
                "start_position": list(nearby_ball["position"]),
            }
            if not self._promote_equipment_ball(pending, record_undo=False):
                return
            ball = next(item for item in self.balls if item["id"] == pending["ball_id"])
            ball["player"] = player["id"]
            ball["start_frame"] = start_frame
            ball.pop("position", None)
        elif nearby_ball and nearby_ball["kind"] == "assigned":
            ball = nearby_ball["item"]
            ball["player"] = player["id"]
            ball["start_frame"] = start_frame
            ball.pop("position", None)
        else:
            self.balls.append({
                "id": f"Ball{self.next_ball}",
                "player": player["id"],
                "start_frame": start_frame,
            })
            self.next_ball += 1
        self._update_steal_ball_control()
        if nearby_ball:
            source = (
                nearby_ball["item"]["id"]
                if nearby_ball["kind"] == "assigned"
                else "nearby ball"
            )
            status = f"Assigned {source} to {player['id']} from frame {start_frame}."
        else:
            status = f"Assigned a ball to {player['id']} from frame {start_frame}."
        self.status_var.set(status)
        self._draw()
        self._draw_timeline()

    def _nearby_loose_balls_for_player(self, player, frame):
        player_position = self._preview_position(player, frame)
        if player_position is None:
            return []
        candidates = []
        for equipment in getattr(self, "equipment", []):
            if equipment.get("type") == "BALL":
                candidates.append({
                    "kind": "equipment",
                    "item": equipment,
                    "position": (equipment["x"], equipment["y"]),
                })
        for ball in getattr(self, "balls", []):
            if (
                frame < int(ball.get("start_frame", 1))
                or self._ball_owner_at_frame(ball["id"], frame) is not None
                or self._ball_in_transit_at_frame(ball["id"], frame)
            ):
                continue
            positions = self._ball_positions_at_frame(frame, ball_id=ball["id"])
            if positions:
                candidates.append({
                    "kind": "assigned",
                    "item": ball,
                    "position": positions[0],
                })
        for candidate in candidates:
            candidate["distance"] = math.hypot(
                (candidate["position"][0] - player_position[0]) * RINK_WIDTH_M,
                (candidate["position"][1] - player_position[1]) * RINK_HEIGHT_M,
            )
            candidate["key"] = (
                candidate["kind"],
                candidate["item"]["id"],
            )
            label = (
                f"Sketch ball {candidate['item']['id']}"
                if candidate["kind"] == "equipment"
                else candidate["item"]["id"]
            )
            candidate["label"] = f"{label} ({candidate['distance']:.1f} m)"
        return sorted(
            (
                candidate for candidate in candidates
                if candidate["distance"] <= 1.5
            ),
            key=lambda candidate: (
                candidate["distance"],
                candidate["label"],
            ),
        )

    def _assign_loose_ball(self, player_id, ball_key, frame=None):
        frame = self._current_frame() if frame is None else int(frame)
        player = next(
            (item for item in self.players if item["id"] == player_id),
            None,
        )
        if player is None:
            self.status_var.set("Select a player before assigning a loose ball.")
            return False
        if self._player_has_ball_at_frame(player_id, frame):
            self.status_var.set(f"{player_id} already has an assigned ball.")
            return False
        candidate = next(
            (
                item for item in self._nearby_loose_balls_for_player(player, frame)
                if item["key"] == ball_key
            ),
            None,
        )
        if candidate is None:
            self.status_var.set(
                "The selected ball is not loose and within 1.5 m of the player."
            )
            return False

        self._record_undo()
        if candidate["kind"] == "equipment":
            ball_number = int(getattr(self, "next_ball", 1))
            existing_ids = {item["id"] for item in self.balls}
            while f"Ball{ball_number}" in existing_ids:
                ball_number += 1
            pending = {
                "ball_id": f"Ball{ball_number}",
                "equipment_id": candidate["item"]["id"],
                "new_ball_number": ball_number,
                "start_position": list(candidate["position"]),
            }
            if not self._promote_equipment_ball(pending, record_undo=False):
                return False
            ball_id = pending["ball_id"]
        else:
            ball_id = candidate["item"]["id"]

        order = self._prepare_new_move_order()
        position = candidate["position"]
        move = {
            "order": order,
            "type": BALL_PICKUP,
            "path_style": "STRAIGHT",
            "player": player_id,
            "ball_id": ball_id,
            "speed": 1.0,
            "start_frame": frame,
            "end_frame": frame + 1,
            "points": [position, position],
        }
        self.moves.append(move)
        self.selected_timeline_move = move
        self.selected_timeline_moves = [move]
        self.order_var.set(order + 1)
        self._update_steal_ball_control()
        self.status_var.set(
            f"Assigned {ball_id} to {player_id} at frame {frame}."
        )
        self._draw()
        self._draw_timeline()
        return True

    def _open_assign_loose_ball_dialog(self):
        dialog = tk.Toplevel(self.root)
        dialog.title("Assign loose ball")
        dialog.transient(self.root)
        dialog.resizable(True, True)
        dialog.minsize(480, 210)
        dialog.geometry("620x250")

        content = ttk.Frame(dialog, padding=12)
        content.pack(fill="both", expand=True)
        content.columnconfigure(1, weight=1)
        frame = self._current_frame()
        ttk.Label(
            content,
            text=f"Choose the player and loose ball near them at frame {frame}.",
        ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 10))
        ttk.Label(content, text="Player").grid(row=1, column=0, sticky="w", padx=(0, 8))
        player_var = tk.StringVar(
            master=dialog,
            value=(
                self.selected_player
                if any(player["id"] == self.selected_player for player in self.players)
                else self.players[0]["id"] if self.players else ""
            ),
        )
        player_combo = ttk.Combobox(
            content,
            textvariable=player_var,
            values=tuple(player["id"] for player in self.players),
            state="readonly",
        )
        player_combo.grid(row=1, column=1, sticky="ew", pady=(0, 8))
        ttk.Label(content, text="Loose ball").grid(row=2, column=0, sticky="w", padx=(0, 8))
        ball_var = tk.StringVar(master=dialog)
        ball_combo = ttk.Combobox(
            content,
            textvariable=ball_var,
            state="readonly",
        )
        ball_combo.grid(row=2, column=1, sticky="ew")
        availability = ttk.Label(content, text="")
        availability.grid(row=3, column=0, columnspan=2, sticky="w", pady=(8, 0))

        candidates_by_label = {}
        assign_button = ttk.Button(content, text="Assign ball")

        def refresh_candidates(_event=None):
            player = next(
                (item for item in self.players if item["id"] == player_var.get()),
                None,
            )
            candidates = (
                self._nearby_loose_balls_for_player(player, frame)
                if player is not None
                else []
            )
            candidates_by_label.clear()
            for candidate in candidates:
                label = candidate["label"]
                candidates_by_label[label] = candidate
            labels = tuple(candidates_by_label)
            ball_combo.configure(values=labels)
            if ball_var.get() not in candidates_by_label:
                ball_var.set(labels[0] if labels else "")
            assign_button.configure(
                state="normal" if labels and player is not None else "disabled"
            )
            availability.configure(
                text=(
                    f"{len(labels)} loose ball(s) within 1.5 m."
                    if labels
                    else "No loose balls within 1.5 m of this player."
                )
            )

        def assign():
            candidate = candidates_by_label.get(ball_var.get())
            if candidate is None:
                return
            if self._assign_loose_ball(
                player_var.get(),
                candidate["key"],
                frame=frame,
            ):
                dialog.destroy()
            else:
                refresh_candidates()

        player_combo.bind("<<ComboboxSelected>>", refresh_candidates)
        assign_button.configure(command=assign)
        assign_button.grid(row=4, column=1, sticky="e", pady=(14, 0))
        ttk.Button(
            content,
            text="Cancel",
            command=dialog.destroy,
        ).grid(row=4, column=0, sticky="w", pady=(14, 0))
        refresh_candidates()
        dialog.protocol("WM_DELETE_WINDOW", dialog.destroy)
        dialog.grab_set()

    @staticmethod
    def _draw_floorball_icon(canvas, x, y, radius=6):
        scale = radius / 6
        canvas.create_oval(
            x - radius, y - radius, x + radius, y + radius,
            fill="#f0529c",
            outline="#81264f",
            width=max(1, round(scale)),
        )
        for hole_x, hole_y in ((-2, -2), (2, -1), (-1, 2), (3, 2)):
            hole_radius = scale
            canvas.create_oval(
                x + hole_x * scale - hole_radius,
                y + hole_y * scale - hole_radius,
                x + hole_x * scale + hole_radius,
                y + hole_y * scale + hole_radius,
                fill="#81264f",
                outline="",
            )

    @staticmethod
    def _position_at(player, frame):
        keyframes = sorted(player.get("keyframes", []), key=lambda key: key["frame"])
        if not keyframes:
            return player["x"], player["y"]
        if frame <= keyframes[0]["frame"]:
            return keyframes[0]["x"], keyframes[0]["y"]
        position = (keyframes[0]["x"], keyframes[0]["y"])
        for keyframe in keyframes[1:]:
            if frame < keyframe["frame"]:
                break
            position = (keyframe["x"], keyframe["y"])
        return position

    @staticmethod
    def _point_line_distance(point, start, end):
        dx = end[0] - start[0]
        dy = end[1] - start[1]
        length_squared = dx * dx + dy * dy
        if length_squared == 0:
            return ((point[0] - start[0]) ** 2 + (point[1] - start[1]) ** 2) ** 0.5
        factor = max(0.0, min(1.0, ((point[0] - start[0]) * dx + (point[1] - start[1]) * dy) / length_squared))
        projection = (start[0] + factor * dx, start[1] + factor * dy)
        return ((point[0] - projection[0]) ** 2 + (point[1] - projection[1]) ** 2) ** 0.5

    @classmethod
    def _simplify_path(cls, points, tolerance=0.008):
        if len(points) <= 2:
            return points[:]
        greatest_distance = 0.0
        split_index = 0
        for index in range(1, len(points) - 1):
            distance = cls._point_line_distance(points[index], points[0], points[-1])
            if distance > greatest_distance:
                greatest_distance = distance
                split_index = index
        if greatest_distance > tolerance:
            left = cls._simplify_path(points[:split_index + 1], tolerance)
            right = cls._simplify_path(points[split_index:], tolerance)
            return left[:-1] + right
        return [points[0], points[-1]]

    def _format_path(self, points, straight=False):
        if len(points) <= 2 or straight or self.path_style.get() == "Straight":
            return [points[0], points[-1]] if len(points) > 1 else points[:]

        controls = self._simplify_path(points, tolerance=0.005)
        if len(controls) <= 2:
            return controls

        # Corner cutting smooths hand-drawn bends without Catmull-Rom overshoot.
        smoothed = controls
        for _ in range(3):
            refined = [smoothed[0]]
            for start, end in zip(smoothed, smoothed[1:]):
                refined.append(tuple(0.75 * start[axis] + 0.25 * end[axis] for axis in (0, 1)))
                refined.append(tuple(0.25 * start[axis] + 0.75 * end[axis] for axis in (0, 1)))
            refined.append(smoothed[-1])
            smoothed = refined
        return smoothed

    @staticmethod
    def _dribble_path(points, amplitude=0.12, wavelength=0.85):
        if len(points) < 2:
            return points[:]
        metric_points = [(x * RINK_WIDTH_M, y * RINK_HEIGHT_M) for x, y in points]
        segments = []
        total_length = 0.0
        for start, end in zip(metric_points, metric_points[1:]):
            dx, dy = end[0] - start[0], end[1] - start[1]
            length = (dx * dx + dy * dy) ** 0.5
            if length == 0:
                continue
            segments.append((start, end, length, total_length))
            total_length += length
        if not segments:
            return points[:]

        straight_tail = min(1.6, total_length)
        sample_count = max(2, int(total_length * 12 / wavelength) + 1)
        zigzag = []
        segment_index = 0
        for sample in range(sample_count + 1):
            distance = total_length * sample / sample_count
            while (
                segment_index < len(segments) - 1
                and distance > segments[segment_index][3] + segments[segment_index][2]
            ):
                segment_index += 1
            start, end, length, segment_start = segments[segment_index]
            factor = max(0.0, min(1.0, (distance - segment_start) / length))
            dx, dy = (end[0] - start[0]) / length, (end[1] - start[1]) / length
            tail_factor = min(1.0, max(0.0, (total_length - distance) / straight_tail))
            offset = amplitude * math.sin(math.tau * distance / wavelength) * tail_factor
            if sample == sample_count - 1:
                offset = 0.0
            x = start[0] + (end[0] - start[0]) * factor - dy * offset
            y = start[1] + (end[1] - start[1]) * factor + dx * offset
            zigzag.append((x / RINK_WIDTH_M, y / RINK_HEIGHT_M))
        zigzag[0] = points[0]
        zigzag[-1] = points[-1]
        return zigzag

    def _player_color(self, player_id):
        player = next((item for item in self.players if item["id"] == player_id), None)
        if not player:
            return PLAYER_TEAM_COLORS["R"]
        if player.get("role") == "coach":
            return "#111111"
        return PLAYER_TEAM_COLORS.get(player["team"], PLAYER_TEAM_COLORS["R"])

    @staticmethod
    def _player_label(player):
        if player.get("numbered", True):
            return "GK" if player.get("role") == "goalkeeper" else player["id"]
        return player["id"]

    @staticmethod
    def _player_text_color(player):
        return "#20242b" if player.get("team") == "Y" else "white"

    def _movement_color(self, move):
        team = move.get("color_team")
        if team in PLAYER_TEAM_COLORS:
            return PLAYER_TEAM_COLORS[team]
        return self._player_color(move["player"])

    @staticmethod
    def _draw_goalkeeper_icon(canvas, x, y, radius, color, outline, line_width, font, tags=()):
        shape = (
            x - radius * 0.68, y - radius * 0.62,
            x - radius * 0.70, y - radius * 0.88,
            x - radius * 0.35, y - radius,
            x + radius * 0.35, y - radius,
            x + radius * 0.70, y - radius * 0.88,
            x + radius * 0.68, y - radius * 0.62,
            x + radius, y - radius * 0.20,
            x + radius * 0.85, y + radius * 0.48,
            x + radius * 0.48, y + radius * 0.82,
            x, y + radius,
            x - radius * 0.48, y + radius * 0.82,
            x - radius * 0.85, y + radius * 0.48,
            x - radius, y - radius * 0.20,
        )
        canvas.create_polygon(
            *shape, fill=color, outline=outline, width=line_width,
            joinstyle=tk.ROUND, tags=tags,
        )
        canvas.create_text(
            x, y, text="GK", fill="white", font=font, tags=tags,
        )

    def _refresh_players(self):
        values = [player["id"] for player in self.players]
        if self.receiver_var.get() not in values:
            self.receiver_var.set("—")
        if self.selected_player not in values and values:
            self.selected_player = values[0]
        elif not values:
            self.selected_player = None
        self._draw_player_buttons()
        self._draw_receiver_buttons()
        self._update_receiver_state()
        self._update_player_ball_controls()

    def _draw_player_buttons(self):
        if not hasattr(self, "player_buttons_canvas"):
            return
        canvas = self.player_buttons_canvas
        canvas.delete("all")
        players = self.players
        width = max(1, canvas.winfo_width())
        diameter = 30
        spacing = 5
        columns = max(1, (width - spacing) // (diameter + spacing))
        rows = max(1, (len(players) + columns - 1) // columns)
        canvas.configure(height=rows * (diameter + spacing) + spacing)
        for index, player in enumerate(players):
            column, row = index % columns, index // columns
            x = spacing + column * (diameter + spacing)
            y = spacing + row * (diameter + spacing)
            color = self._player_color(player["id"])
            outline = "#fff15a" if player["id"] == self.selected_player else "white"
            if player.get("role") == "goalkeeper":
                self._draw_goalkeeper_icon(
                    canvas, x + diameter / 2, y + diameter / 2, diameter / 2,
                    color, outline, 2, ("Segoe UI", 7, "bold"),
                    tags=("player_select", "player:" + player["id"]),
                )
            else:
                canvas.create_oval(
                    x, y, x + diameter, y + diameter,
                    fill=color, outline=outline, width=2,
                    tags=("player_select", "player:" + player["id"]),
                )
            label = self._player_label(player)
            canvas.create_text(
                x + diameter / 2, y + diameter / 2,
                text=label, fill=self._player_text_color(player),
                font=("Segoe UI", 7, "bold"),
                tags=("player_select", "player:" + player["id"]),
            )

    def _player_button_clicked(self, event):
        for item in reversed(self.player_buttons_canvas.find_overlapping(event.x, event.y, event.x, event.y)):
            tags = self.player_buttons_canvas.gettags(item)
            player_tag = next((tag for tag in tags if tag.startswith("player:")), None)
            if player_tag:
                self.selected_player = player_tag.split(":", 1)[1]
                self._update_player_ball_controls()
                if self.mode == "draw":
                    self._update_action_guidance()
                self._draw_player_buttons()
                self._draw_receiver_buttons()
                self._draw()
                break

    def _set_selected_player_number(self):
        player = next(
            (item for item in self.players if item["id"] == self.selected_player),
            None,
        )
        if player is None:
            self.status_var.set("Select a player before changing their number.")
            return
        number_text = getattr(self, "player_number_var", None)
        number_text = number_text.get().strip() if number_text is not None else ""
        try:
            number = int(number_text)
        except (TypeError, ValueError):
            self.status_var.set("Enter a positive whole number for the player.")
            return
        if number < 1:
            self.status_var.set("Enter a positive whole number for the player.")
            return

        role = player.get("role")
        team = player.get("team")
        if role == "coach":
            new_id = f"C{number}"
            counter = self.next_coach
        elif role == "goalkeeper":
            new_id = f"{team}GK{number}"
            counter = self.next_goalkeeper[team]
        else:
            new_id = f"{team}{number}"
            counter = self.next_player[team]
        if any(item is not player and item["id"] == new_id for item in self.players):
            self.status_var.set(f"{new_id} already exists. Choose another number.")
            return

        old_id = player["id"]
        if old_id == new_id and player.get("numbered", True):
            self.status_var.set(f"{old_id} already has that number.")
            return

        self._record_undo()
        player["id"] = new_id
        player["number"] = number
        player["numbered"] = True
        for move in self.moves:
            if move.get("player") == old_id:
                move["player"] = new_id
            if move.get("receiver") == old_id:
                move["receiver"] = new_id
            if move.get("target_player") == old_id:
                move["target_player"] = new_id
        for ball in self.balls:
            if ball.get("player") == old_id:
                ball["player"] = new_id
        if self.receiver_var.get() == old_id:
            self.receiver_var.set(new_id)
        self.selected_player = new_id
        if role == "coach":
            self.next_coach = max(counter, number + 1)
        elif role == "goalkeeper":
            self.next_goalkeeper[team] = max(counter, number + 1)
        else:
            self.next_player[team] = max(counter, number + 1)
        self.player_number_var.set("")
        self._refresh_players()
        self._draw()
        self._draw_timeline()
        self.status_var.set(f"Changed player number: {old_id} → {new_id}.")

    def _switch_selected_player_team(self):
        player = next(
            (item for item in self.players if item["id"] == self.selected_player),
            None,
        )
        if player is None:
            self.status_var.set("Select a player before changing teams.")
            return
        if player.get("role") == "coach":
            self.status_var.set("Coaches cannot be switched between teams.")
            return
        if player.get("numbered") is False:
            teams = tuple(PLAYER_TEAM_NAMES)
            old_id = player["id"]
            old_team = player["team"]
            team = teams[(teams.index(old_team) + 1) % len(teams)]
            self._record_undo()
            for move in self.moves:
                if move.get("player") == old_id:
                    move.setdefault("color_team", old_team)
            player["team"] = team
            self._refresh_players()
            self._draw()
            self._draw_timeline()
            self.status_var.set(
                f"Switched {old_id} to {PLAYER_TEAM_NAMES[team]}; "
                f"future movements will use {PLAYER_TEAM_NAMES[team]}."
            )
            return
        if player.get("team") not in ("R", "B"):
            self.status_var.set("This player cannot be switched between teams.")
            return

        old_id = player["id"]
        old_team = player["team"]
        team = "B" if old_team == "R" else "R"
        is_goalkeeper = player.get("role") == "goalkeeper"
        if is_goalkeeper and any(
            item is not player
            and item.get("team") == team
            and item.get("role") == "goalkeeper"
            for item in self.players
        ):
            team_name = "blue" if team == "B" else "red"
            self.status_var.set(f"The {team_name} team already has a goalkeeper.")
            return

        counters = self.next_goalkeeper if is_goalkeeper else self.next_player
        prefix = f"{team}GK" if is_goalkeeper else team
        number = int(player["number"])
        existing_ids = {
            item["id"] for item in self.players
            if item is not player
        }
        candidate_id = f"{prefix}{number}"
        if candidate_id in existing_ids:
            number = max(1, int(counters[team]))
            candidate_id = f"{prefix}{number}"
            while candidate_id in existing_ids:
                number += 1
                candidate_id = f"{prefix}{number}"

        self._record_undo()
        counters[team] = max(int(counters[team]), number + 1)
        for move in self.moves:
            if move.get("player") == old_id:
                move.setdefault("color_team", old_team)
        player["team"] = team
        player["number"] = number
        self._refresh_players()
        self._draw()
        self._draw_timeline()
        team_name = "blue" if team == "B" else "red"
        self.status_var.set(
            f"Switched {old_id} to {team_name}; future movements will use {team_name}."
        )

    def _draw_receiver_buttons(self):
        if not hasattr(self, "receiver_buttons_canvas"):
            return
        canvas = self.receiver_buttons_canvas
        canvas.delete("all")
        receivers = [player for player in self.players if player["id"] != self.selected_player]
        width = max(1, canvas.winfo_width())
        diameter = 30
        spacing = 5
        columns = max(1, (width - spacing) // (diameter + spacing))
        rows = max(1, (len(receivers) + columns - 1) // columns)
        canvas.configure(height=rows * (diameter + spacing) + spacing)
        for index, player in enumerate(receivers):
            column, row = index % columns, index // columns
            x = spacing + column * (diameter + spacing)
            y = spacing + row * (diameter + spacing)
            color = self._player_color(player["id"])
            outline = "#55d6ff" if player["id"] == self.receiver_var.get() else "white"
            tags = ("receiver_select", "receiver:" + player["id"])
            if player.get("role") == "goalkeeper":
                self._draw_goalkeeper_icon(
                    canvas, x + diameter / 2, y + diameter / 2, diameter / 2,
                    color, outline, 2, ("Segoe UI", 7, "bold"), tags=tags,
                )
                continue
            canvas.create_oval(
                x, y, x + diameter, y + diameter,
                fill=color, outline=outline, width=2,
                tags=tags,
            )
            canvas.create_text(
                x + diameter / 2, y + diameter / 2,
                text=self._player_label(player), fill=self._player_text_color(player),
                font=("Segoe UI", 7, "bold"),
                tags=("receiver_select", "receiver:" + player["id"]),
            )

    def _receiver_button_clicked(self, event):
        move_type = self.current_move_type.get()
        if move_type not in ("PASS", "STEAL"):
            return
        for item in reversed(self.receiver_buttons_canvas.find_overlapping(
            event.x, event.y, event.x, event.y
        )):
            tags = self.receiver_buttons_canvas.gettags(item)
            receiver_tag = next((tag for tag in tags if tag.startswith("receiver:")), None)
            if receiver_tag:
                receiver_id = receiver_tag.split(":", 1)[1]
                if receiver_id == self.selected_player:
                    self.status_var.set("Choose a receiver other than the passer.")
                    return
                self.pass_to_area_selected = False
                self.receiver_var.set(receiver_id)
                self._draw_receiver_buttons()
                if move_type == "PASS":
                    self._create_pass_to_receiver(receiver_id)
                else:
                    self._update_action_guidance()
                return

    def _create_pass_to_receiver(self, receiver_id):
        passer = next((p for p in self.players if p["id"] == self.selected_player), None)
        receiver = next((p for p in self.players if p["id"] == receiver_id), None)
        if passer is None or receiver is None:
            self.status_var.set("Select a passer and receiver before creating a pass.")
            return
        order = self._prepare_new_move_order()
        start_at_playhead = bool(
            getattr(self, "start_move_at_playhead_var", None)
            and self.start_move_at_playhead_var.get()
        )
        start_frame = self._new_action_start_frame(order, passer["id"], "PASS")

        start = self._movement_start_position(passer)
        end = self._preview_position(receiver, start_frame + 1)
        duration_frames = self._movement_duration_frames([start, end], "PASS")
        initial_pass_lead_in = (
            0
            if start_at_playhead
            else self._initial_pass_lead_in_for_candidate(start_frame, order)
        )
        for _ in range(8):
            end = self._pass_endpoint_at_arrival(
                receiver,
                start_frame,
                duration_frames,
                initial_pass_lead_in,
            )
            updated_duration = self._movement_duration_frames([start, end], "PASS")
            if updated_duration == duration_frames:
                break
            duration_frames = updated_duration
            initial_pass_lead_in = (
                0
                if start_at_playhead
                else self._initial_pass_lead_in_for_candidate(start_frame, order)
            )
        if math.hypot(
            (end[0] - start[0]) * RINK_WIDTH_M,
            (end[1] - start[1]) * RINK_HEIGHT_M,
        ) < 0.01:
            self.status_var.set("The passer and receiver are at the same position.")
            return
        self._record_undo()
        points = [start, end]
        self.moves.append({
            "order": order,
            "type": "PASS",
            "path_style": "STRAIGHT",
            "player": passer["id"],
            "receiver": receiver_id,
            "speed": 1.0,
            "start_frame": start_frame,
            "end_frame": start_frame + duration_frames,
            "points": points,
            **({"start_at_playhead": True} if start_at_playhead else {}),
        })
        if not start_at_playhead:
            self._add_initial_pass_lead_in()
        self.selected_timeline_move = self.moves[-1]
        self.selected_timeline_moves = [self.moves[-1]]
        self.timeline_speed_var.set(1.0)
        self.order_var.set(int(self.order_var.get()) + 1)
        self.status_var.set(f"Added PASS from {passer['id']} to {receiver_id}.")
        self._warn_if_pass_without_ball(self.moves[-1])
        self._frame_changed()

    def _warn_if_pass_without_ball(self, move):
        if move["order"] in self._ball_move_assignments():
            return
        messagebox.showwarning(
            APP_TITLE,
            f"{move['player']} is passing without an assigned ball. "
            "Assign a ball to this player before the pass to animate it.",
        )

    def _set_move_type(self, move_type):
        if move_type == GOALIE_SIDE_STEP and not self._selected_player_is_goalkeeper():
            self.status_var.set("Select a goalkeeper before choosing this action.")
            return
        if self.mode == "redraw":
            self._cancel_redraw()
        if move_type != self.current_move_type.get():
            self.receiver_var.set("—")
        if move_type == "STEAL" and move_type != self.current_move_type.get():
            self.steal_ball_var.set(STEAL_MOVEMENT_ONLY)
        if move_type == BALL_TO_SPACE and move_type != self.current_move_type.get():
            self.move_ball_var.set("")
        self.current_move_type.set(move_type)
        self._update_action_buttons()
        self.mode = "draw"
        self._update_mode_buttons()
        self._update_receiver_state()
        self._update_shot_outcome_state()
        self._update_flip_pass_control()
        self._update_ball_to_space_control()
        self._update_action_guidance()

    def _selected_flip_pass_moves(self):
        selected_moves = list(getattr(self, "selected_timeline_moves", []))
        if not selected_moves:
            selected_move = getattr(self, "selected_timeline_move", None)
            if selected_move is not None:
                selected_moves = [selected_move]
        return [move for move in selected_moves if move.get("type") == "PASS"]

    def _update_flip_pass_control(self):
        flip_pass_var = getattr(self, "flip_pass_var", None)
        if flip_pass_var is None:
            return
        selected_moves = self._selected_flip_pass_moves()
        if selected_moves:
            flip_pass_var.set(bool(selected_moves[-1].get("flip_pass", False)))
        if hasattr(self, "flip_pass_check"):
            enabled = self.current_move_type.get() == "PASS" or bool(selected_moves)
            self.flip_pass_check.configure(state="normal" if enabled else "disabled")

    def _flip_pass_setting_changed(self):
        selected_moves = self._selected_flip_pass_moves()
        if not selected_moves:
            return
        enabled = bool(self.flip_pass_var.get())
        changed_moves = [
            move for move in selected_moves
            if bool(move.get("flip_pass", False)) != enabled
        ]
        if not changed_moves:
            return
        self._record_undo()
        for move in changed_moves:
            move["flip_pass"] = enabled
        self._draw()
        self._draw_timeline()
        self.status_var.set(
            f"{'Enabled' if enabled else 'Disabled'} flip pass on "
            f"{len(changed_moves)} selected pass(es)."
        )

    def _cancel_redraw(self, _event=None):
        if _event is not None and self._text_input_has_focus():
            return None
        if self.mode == "place_video_text":
            self._pending_video_text = None
            self.mode = "select"
            self._update_mode_buttons()
            self._draw()
            self.status_var.set("Video text placement cancelled.")
            return "break"
        if self.mode != "redraw":
            return None
        self.current_stroke = []
        self._redraw_move = None
        self._redraw_start = None
        self._redraw_undo_state = None
        self.mode = "select"
        self._update_mode_buttons()
        self._draw()
        self._draw_timeline()
        self.status_var.set("Movement redraw cancelled.")
        return "break"

    def _update_action_buttons(self):
        goalkeeper_selected = self._selected_player_is_goalkeeper()
        for move_type, button in self.action_buttons.items():
            button.configure(
                style="Primary.TButton" if move_type == self.current_move_type.get() else "Tool.TButton",
                state=(
                    "normal"
                    if move_type != GOALIE_SIDE_STEP or goalkeeper_selected
                    else "disabled"
                ),
            )

    def _selected_player_is_goalkeeper(self):
        return any(
            player["id"] == self.selected_player
            and player.get("role") == "goalkeeper"
            for player in self.players
        )

    def _update_action_guidance(self):
        action = self.current_move_type.get()
        if action == BALL_TO_SPACE:
            has_ball = bool(self.balls) or any(
                item.get("type") == "BALL" for item in self.equipment
            )
            if not has_ball:
                self.status_var.set(
                    "Flytta boll till yta: placera en boll och dra en pil från "
                    "bollen till målområdet."
                )
            elif self.move_ball_var.get():
                self.status_var.set(
                    f"Flytta {self.move_ball_var.get()}: klicka på bollen och dra "
                    "en pil till målområdet. Endast bollen flyttas."
                )
            else:
                self.status_var.set(
                    "Flytta boll till yta: välj en boll, klicka på den och dra "
                    "en pil till målområdet. Endast bollen flyttas."
                )
        elif action == GOALIE_SIDE_STEP:
            if self._selected_player_is_goalkeeper():
                self.status_var.set(
                    f"Move {self.selected_player} sideways by drawing a path; "
                    "the goalkeeper keeps facing the same direction."
                )
            else:
                self.status_var.set("Select a goalkeeper to use this action.")
        elif not self.players:
            self.status_var.set(f"{action.title()}: add a player first, then select who performs the action.")
        elif not self.selected_player:
            self.status_var.set(f"{action.title()}: select the player who performs this action.")
        elif action == "STEAL" and self.receiver_var.get() == "—":
            self.status_var.set(
                f"Take ball by {self.selected_player}: choose the player with the ball, "
                "choose a ball to transfer or Movement only, then draw the route."
            )
        elif action == "STEAL":
            self.status_var.set(
                f"Take the ball from {self.receiver_var.get()} with {self.selected_player}: "
                "choose a ball to transfer or Movement only, then draw the route."
            )
        elif action == "PASS":
            if self.receiver_var.get() == "—":
                if self.pass_to_area_selected:
                    self.status_var.set(
                        f"Pass by {self.selected_player} to an area: draw the route."
                    )
                else:
                    self.status_var.set(
                        f"Pass by {self.selected_player}: click a receiver for a player pass, "
                        "or choose Pass to area and draw the route."
                    )
            else:
                self.status_var.set(
                    f"Pass by {self.selected_player} to {self.receiver_var.get()}."
                )
        elif action == "SHOT":
            start = self._previous_move_for_player(self.selected_player)
            prompt = "continue from the last endpoint" if start else "start at the player"
            self.status_var.set(
                f"Shot by {self.selected_player} ({self.shot_outcome_var.get()}): "
                f"{prompt} and draw the shot."
            )
        elif action == "ROTATE":
            self.status_var.set(
                f"Rotate {self.selected_player}: drag from the player toward the "
                "new facing direction; the turn takes about 180°/s."
            )
        else:
            labels = {
                "RUN": "Run",
                "BACKRUN": "Run backwards",
                "DRIBBLE": "Dribble",
                "SHOT": "Shot",
            }
            start = self._previous_move_for_player(self.selected_player)
            prompt = "continue from the last endpoint" if start else "start at the player"
            self.status_var.set(f"{labels.get(action, action)} by {self.selected_player}: {prompt} and draw the path.")

    def _update_receiver_state(self):
        move_type = self.current_move_type.get()
        if hasattr(self, "pass_to_area_button"):
            self.pass_to_area_button.configure(
                state="normal" if move_type == "PASS" else "disabled"
            )
        if move_type in ("PASS", "STEAL"):
            if hasattr(self, "receiver_heading"):
                self.receiver_heading.configure(
                    text=(
                        "Receiver (click to pass)"
                        if move_type == "PASS"
                        else "Ball carrier (click to steal from)"
                    )
                )
            self._draw_receiver_buttons()
        else:
            self.receiver_var.set("—")
            self.pass_to_area_selected = False
            if hasattr(self, "receiver_heading"):
                self.receiver_heading.configure(text="Receiver (click to pass)")
            self._draw_receiver_buttons()
        self._update_steal_ball_control()
        self._update_ball_to_space_control()

    def _select_pass_to_area(self):
        if self.current_move_type.get() != "PASS":
            return
        self.pass_to_area_selected = True
        self.receiver_var.set("—")
        self._draw_receiver_buttons()
        self._update_action_guidance()

    def _update_steal_ball_control(self):
        combo = getattr(self, "steal_ball_combo", None)
        if combo is None:
            return
        values = [STEAL_MOVEMENT_ONLY]
        values.extend(
            ball["id"]
            for ball in self.balls
            if isinstance(ball.get("id"), str)
        )
        combo.configure(
            values=tuple(values),
            state="readonly" if self.current_move_type.get() == "STEAL" else "disabled",
        )
        if self.steal_ball_var.get() not in values:
            self.steal_ball_var.set(STEAL_MOVEMENT_ONLY)

    def _update_ball_to_space_control(self):
        combo = getattr(self, "move_ball_combo", None)
        values = [""] + [
            ball["id"]
            for ball in self.balls
            if isinstance(ball.get("id"), str)
        ]
        if combo is not None:
            combo.configure(
                values=tuple(values),
                state=(
                    "readonly"
                    if self.current_move_type.get() == BALL_TO_SPACE
                    and len(values) > 1
                    else "disabled"
                ),
            )
        if self.move_ball_var.get() not in values:
            self.move_ball_var.set("")

    def _update_shot_outcome_state(self):
        self.shot_outcome_combo.configure(
            state="readonly" if self.current_move_type.get() == "SHOT" else "disabled"
        )

    def _hit_player(self, x, y):
        radius = 22 * self._canvas_scale_factor()
        for player in reversed(self.players):
            px, py = self._to_canvas((player["x"], player["y"]))
            if (px - x) ** 2 + (py - y) ** 2 < radius ** 2:
                return player
        return None

    def _hit_facing_handle(self, x, y):
        scale = self._canvas_scale_factor()
        for player in reversed(self.players):
            px, py = self._to_canvas((player["x"], player["y"]))
            facing = math.radians(player.get("facing_degrees", 0.0))
            start = (px + 16 * scale * math.cos(facing), py - 16 * scale * math.sin(facing))
            end = (px + 30 * scale * math.cos(facing), py - 30 * scale * math.sin(facing))
            dx, dy = end[0] - start[0], end[1] - start[1]
            length_squared = dx * dx + dy * dy
            factor = max(0.0, min(1.0, ((x - start[0]) * dx + (y - start[1]) * dy) / length_squared))
            nearest = (start[0] + factor * dx, start[1] + factor * dy)
            if (nearest[0] - x) ** 2 + (nearest[1] - y) ** 2 <= (10 * scale) ** 2:
                return player
        return None

    def _hit_queue(self, x, y):
        scale = self._canvas_scale_factor()
        for queue in reversed(self.queues):
            qx, qy = self._to_canvas((queue["x"], queue["y"]))
            facing = math.radians(queue.get("facing_degrees", 0.0))
            dx, dy = math.cos(facing), -math.sin(facing)
            if any(
                (qx + offset * dx - x) ** 2 + (qy + offset * dy - y) ** 2
                < (19 * QUEUE_ICON_SCALE * scale) ** 2
                for offset in (
                    -17 * QUEUE_ICON_SCALE * scale,
                    0,
                    17 * QUEUE_ICON_SCALE * scale,
                )
            ):
                return queue
        return None

    def _hit_queue_facing_handle(self, x, y):
        scale = self._canvas_scale_factor()
        for queue in reversed(self.queues):
            qx, qy = self._to_canvas((queue["x"], queue["y"]))
            facing = math.radians(queue.get("facing_degrees", 0.0))
            start_offset = 34 * QUEUE_ICON_SCALE * scale
            end_offset = 50 * QUEUE_ICON_SCALE * scale
            start = (qx + start_offset * math.cos(facing), qy - start_offset * math.sin(facing))
            end = (qx + end_offset * math.cos(facing), qy - end_offset * math.sin(facing))
            dx, dy = end[0] - start[0], end[1] - start[1]
            length_squared = dx * dx + dy * dy
            factor = max(
                0.0,
                min(1.0, ((x - start[0]) * dx + (y - start[1]) * dy) / length_squared),
            )
            nearest = (start[0] + factor * dx, start[1] + factor * dy)
            if (nearest[0] - x) ** 2 + (nearest[1] - y) ** 2 <= (
                10 * QUEUE_ICON_SCALE * scale
            ) ** 2:
                return queue
        return None

    def _hit_equipment(self, x, y):
        scale = self._canvas_scale_factor()
        for item in reversed(self.equipment):
            ix, iy = self._to_canvas((item["x"], item["y"]))
            radius = (
                14 if item["type"] in ("BALL_PILE", "SMALL_GOAL") else 11
            ) * scale
            if (ix - x) ** 2 + (iy - y) ** 2 <= radius ** 2:
                return item
        return None

    def _hit_small_goal_facing_handle(self, x, y):
        item = next(
            (
                equipment for equipment in reversed(
                    getattr(self, "equipment", [])
                )
                if equipment.get("id") == getattr(self, "selected_equipment_id", None)
                and equipment.get("type") == "SMALL_GOAL"
            ),
            None,
        )
        if item is None:
            return None
        start, end = self._small_goal_facing_handle_points(
            item,
            self._zoomed_canvas_rect(),
        )
        dx, dy = end[0] - start[0], end[1] - start[1]
        length_squared = dx * dx + dy * dy
        factor = max(
            0.0,
            min(1.0, ((x - start[0]) * dx + (y - start[1]) * dy) / length_squared),
        )
        nearest = (start[0] + factor * dx, start[1] + factor * dy)
        tolerance = 10 * self._canvas_scale_factor()
        return (
            item
            if (nearest[0] - x) ** 2 + (nearest[1] - y) ** 2 <= tolerance ** 2
            else None
        )

    def _hit_movable_ball(self, x, y):
        frame = self._current_frame()
        radius_squared = (10 * self._canvas_scale_factor()) ** 2
        for ball in reversed(self.balls):
            for position in self._ball_positions_at_frame(
                frame,
                ball_id=ball["id"],
            ):
                bx, by = self._to_canvas(position)
                if (bx - x) ** 2 + (by - y) ** 2 <= radius_squared:
                    return ball
        return None

    def _movement_start_position(self, player):
        current_order = int(self.order_var.get())
        previous_move = self._previous_position_move(player["id"], current_order)
        if previous_move is not None:
            return tuple(previous_move["points"][-1])
        return self._position_at(player, self._current_frame())

    def _previous_position_move(self, player_id, order):
        previous_locomotion = max(
            (
                move for move in self.moves
                if move["player"] == player_id
                and move["order"] < order
                and move["type"] in LOCOMOTION_MOVE_TYPES
                and move.get("points")
            ),
            key=lambda move: move["order"],
            default=None,
        )
        incoming_pass = self._incoming_pass_before_order(player_id, order)
        if incoming_pass is None:
            return previous_locomotion

        pass_arrival = self._ball_move_travel_end_frame(incoming_pass)
        if (
            previous_locomotion is None
            or pass_arrival >= int(previous_locomotion["end_frame"])
        ):
            return incoming_pass
        return previous_locomotion

    def _incoming_pass_before_order(self, player_id, order):
        return max(
            (
                move for move in self.moves
                if move["type"] == "PASS"
                and move.get("receiver") == player_id
                and move["order"] < order
            ),
            key=lambda move: move["order"],
            default=None,
        )

    def _anchor_locomotion_path(self, points, player_id, order):
        previous_move = self._previous_position_move(player_id, order)
        if previous_move is not None and points:
            points[0] = tuple(previous_move["points"][-1])
        return points

    def _previous_move_for_player(self, player_id):
        current_order = int(self.order_var.get())
        return max(
            (
                move for move in self.moves
                if move["player"] == player_id
                and move["order"] < current_order
                and move["type"] not in (
                    "PASS",
                    "SHOT",
                    BALL_TO_SPACE,
                    BALL_PICKUP,
                )
                and move.get("points")
            ),
            key=lambda move: move["order"],
            default=None,
        )

    def _used_player_numbers(self, team):
        used = set()
        for player in self.players:
            if (
                player.get("team") != team
                or player.get("role") in ("coach", "goalkeeper")
                or player.get("numbered", True) is False
            ):
                continue
            number_value = player.get("number")
            if number_value is None:
                player_id = player.get("id", "")
                suffix = (
                    player_id[len(team):]
                    if isinstance(player_id, str) and player_id.startswith(team)
                    else ""
                )
                if suffix.isdigit():
                    number_value = suffix
            try:
                number = int(number_value)
            except (TypeError, ValueError):
                continue
            if number > 0:
                used.add(number)
        return used

    def _next_available_player_number(self, team):
        used = self._used_player_numbers(team)
        number = 1
        while number in used:
            number += 1
        return number

    def _mouse_down(self, event):
        left, top, right, bottom = self._zoomed_canvas_rect()
        if not (left <= event.x <= right and top <= event.y <= bottom):
            return
        if self.mode == "place_video_text":
            pending = getattr(self, "_pending_video_text", None)
            if pending is None:
                self.mode = "select"
                self._update_mode_buttons()
                self.status_var.set("No video text is waiting to be placed.")
                return
            x, y = self._to_norm(event.x, event.y)
            self._commit_video_text_overlay({**pending, "x": x, "y": y})
            return
        if self.mode == "place_cone_line":
            self.selected_equipment_id = None
            self._cone_line_drag_start = (event.x, event.y)
            self._cone_line_drag_current = (event.x, event.y)
            self._draw()
            return
        if self.mode.startswith("add_equipment_"):
            self.selected_equipment_id = None
            self._record_undo()
            equipment_type = self.mode[len("add_equipment_"):].upper()
            x, y = self._to_norm(event.x, event.y)
            self.equipment.append({
                "id": f"E{self.next_equipment}",
                "type": equipment_type,
                "x": x,
                "y": y,
                **(
                    {"facing_degrees": 0.0}
                    if equipment_type == "SMALL_GOAL"
                    else {}
                ),
            })
            self.next_equipment += 1
            self.status_var.set(f"Placed {equipment_type.lower().replace('_', ' ')}.")
            self._draw()
            return
        if self.mode.startswith("add_"):
            is_queue = self.mode in ("add_QR", "add_QB")
            team = self.mode[-1]
            is_goalkeeper = self.mode.startswith("add_GK")
            is_coach = self.mode == "add_C"
            is_unnumbered = self.mode.startswith("add_U")
            is_standard_player = not (
                is_queue or is_goalkeeper or is_coach or is_unnumbered
            )
            requested_number = None
            if is_standard_player:
                number_text = getattr(self, "player_number_var", None)
                number_text = number_text.get().strip() if number_text is not None else ""
                if number_text:
                    try:
                        requested_number = int(number_text)
                    except (TypeError, ValueError):
                        self.status_var.set("Player number must be a positive whole number.")
                        return
                    if requested_number < 1:
                        self.status_var.set("Player number must be a positive whole number.")
                        return
                    used_numbers = self._used_player_numbers(team)
                    if requested_number in used_numbers:
                        self.status_var.set(
                            f"{team}{requested_number} already exists. Choose another number."
                        )
                        return
            self._record_undo()
            if is_queue:
                number = self.next_queue[team]
                self.next_queue[team] += 1
                marker_id = f"{team}Q{number}"
            elif is_coach:
                number = self.next_coach
                self.next_coach += 1
                player_id = f"C{number}"
            elif is_goalkeeper:
                number = self.next_goalkeeper[team]
                self.next_goalkeeper[team] += 1
                player_id = f"{team}GK{number}"
            elif is_unnumbered:
                number = self.next_unnumbered[team]
                player_id = f"{team}U{number}"
                existing_ids = {player["id"] for player in self.players}
                while player_id in existing_ids:
                    number += 1
                    player_id = f"{team}U{number}"
                self.next_unnumbered[team] = number + 1
            else:
                number = (
                    requested_number
                    if requested_number is not None
                    else self._next_available_player_number(team)
                )
                self.next_player[team] = max(self.next_player[team], number + 1)
                player_id = f"{team}{number}"
            nx, ny = self._to_norm(event.x, event.y)
            if is_queue:
                queue = {
                    "id": marker_id,
                    "team": team,
                    "number": number,
                    "player_count": getattr(self, "queue_player_count", 3),
                    "x": nx,
                    "y": ny,
                    "facing_degrees": 0.0,
                }
                self.queues.append(queue)
                self.selected_player = None
                self.selected_queue = marker_id
                self._placing_player = queue
                self._placement_start = (event.x, event.y)
                self.mode = "place_facing"
                self._update_mode_buttons()
                self._update_player_ball_controls()
                self._draw()
                return
            player = {
                "id": player_id,
                "team": "C" if is_coach else team,
                "number": number,
                "numbered": not is_unnumbered,
                "x": nx,
                "y": ny,
                "facing_degrees": 0.0,
            }
            if is_goalkeeper:
                player["role"] = "goalkeeper"
            elif is_coach:
                player["role"] = "coach"
            self.players.append(player)
            self.players[-1]["keyframes"] = [{"frame": self._current_frame(), "x": nx, "y": ny}]
            if is_standard_player and getattr(self, "player_number_var", None) is not None:
                self.player_number_var.set("")
            self.selected_player = player_id
            self._placing_player = self.players[-1]
            self._placement_start = (event.x, event.y)
            self.mode = "place_facing"
            self._update_mode_buttons()
            self._refresh_players()
            self._draw()
            return
        if self.mode == "select":
            rotating_equipment = self._hit_small_goal_facing_handle(
                event.x,
                event.y,
            )
            if rotating_equipment is not None:
                self._drag_undo_state = self._capture_undo_state()
                self._rotate_equipment = rotating_equipment
                self.status_var.set("Drag the arrow to rotate the small goal.")
                self._draw()
                return
            self.selected_equipment_id = None
            equipment = self._hit_equipment(event.x, event.y)
            if equipment:
                self.selected_equipment_id = equipment["id"]
                self._drag_undo_state = self._capture_undo_state()
                self._drag_equipment = equipment
                self.status_var.set(
                    f"Selected {equipment['type'].lower().replace('_', ' ')}. "
                    + (
                        "Drag to move it or use the arrow to rotate it, "
                        "or press Delete to remove it."
                        if equipment["type"] == "SMALL_GOAL"
                        else "Drag to move it, or press Delete to remove it."
                    )
                )
                self._draw()
                return
            movement = self._hit_movement_path(event.x, event.y)
            if movement:
                self.selected_player = movement["player"]
                self.selected_timeline_move = movement
                self.selected_timeline_moves = [movement]
                self.timeline_speed_var.set(float(movement.get("speed", 1.0)))
                self._update_flip_pass_control()
                self._update_player_ball_controls()
                self._draw_player_buttons()
                self._draw_receiver_buttons()
                self._draw()
                self._draw_timeline()
                self.status_var.set(
                    f"Selected movement #{movement['order']} for {movement['player']}."
                )
                return
            facing_player = self._hit_facing_handle(event.x, event.y)
            if facing_player:
                self.selected_player = facing_player["id"]
                self._update_player_ball_controls()
                self._drag_undo_state = self._capture_undo_state()
                self._rotate_player = facing_player
                self._draw_player_buttons()
                self._draw_receiver_buttons()
                self._draw()
                return
            facing_queue = self._hit_queue_facing_handle(event.x, event.y)
            if facing_queue:
                self.selected_player = None
                self.selected_queue = facing_queue["id"]
                self._update_player_ball_controls()
                self._drag_undo_state = self._capture_undo_state()
                self._rotate_queue = facing_queue
                self._draw()
                return
            player = self._hit_player(event.x, event.y)
            if player:
                self.selected_goal = None
                self._update_goal_rotation_controls()
                self.selected_player = player["id"]
                self._update_player_ball_controls()
                self._drag_undo_state = self._capture_undo_state()
                self._drag_player = player
                self._draw_player_buttons()
                self._draw_receiver_buttons()
                self._draw()
                return
            queue = self._hit_queue(event.x, event.y)
            if queue:
                self.selected_goal = None
                self._update_goal_rotation_controls()
                self.selected_player = None
                self.selected_queue = queue["id"]
                self._update_player_ball_controls()
                self._drag_undo_state = self._capture_undo_state()
                self._drag_queue = queue
                self._draw()
                return
            goal = self._hit_goal(event.x, event.y)
            if goal is not None:
                self.selected_goal = goal
                self._update_goal_rotation_controls()
                self.selected_player = None
                self.selected_queue = None
                self._drag_undo_state = self._capture_undo_state()
                self._drag_goal = goal
                self.status_var.set(
                    f"Dragging the {goal} goal. Release to place it."
                )
                self._draw()
                return
            self._drag_player = None
            self._drag_queue = None
            self.selected_goal = None
            self._update_goal_rotation_controls()
            self.selected_player = None
            self._update_player_ball_controls()
            self._draw_player_buttons()
            self._draw_receiver_buttons()
            return
        if self.mode == "redraw":
            move = getattr(self, "_redraw_move", None)
            start = getattr(self, "_redraw_start", None)
            if move is None or start is None:
                self.mode = "select"
                self._update_mode_buttons()
                return
            self.current_stroke = [start]
            self._draw()
            return
        if self.mode == "draw":
            if (
                self.current_move_type.get() == GOALIE_SIDE_STEP
                and not self._selected_player_is_goalkeeper()
            ):
                self.status_var.set("Select a goalkeeper before drawing this movement.")
                return
            if self.current_move_type.get() == BALL_TO_SPACE:
                ball = self._hit_movable_ball(event.x, event.y)
                selection_click = ball is not None
                equipment_ball = None
                new_ball_number = None
                if ball is None:
                    equipment = self._hit_equipment(event.x, event.y)
                    if equipment is not None and equipment["type"] == "BALL":
                        equipment_ball = equipment
                        selection_click = True
                        existing_ids = {item["id"] for item in self.balls}
                        new_ball_number = int(getattr(self, "next_ball", 1))
                        while f"Ball{new_ball_number}" in existing_ids:
                            new_ball_number += 1
                        ball = {
                            "id": f"Ball{new_ball_number}",
                            "player": None,
                            "start_frame": 1,
                            "position": (equipment["x"], equipment["y"]),
                        }
                if ball is None:
                    ball_id = self.move_ball_var.get()
                    ball = next(
                        (item for item in self.balls if item["id"] == ball_id),
                        None,
                    )
                if ball is None:
                    self.status_var.set(
                        "Click a ball in the sketch before drawing its path."
                    )
                    return
                ball_id = ball["id"]
                if equipment_ball is None:
                    self.move_ball_var.set(ball_id)
                order = self._prepare_new_move_order()
                start_at_playhead = bool(
                    getattr(self, "start_move_at_playhead_var", None)
                    and self.start_move_at_playhead_var.get()
                )
                start_frame = self._new_action_start_frame(
                    order,
                    ball.get("player"),
                    BALL_TO_SPACE,
                )
                if not start_at_playhead:
                    start_frame = max(
                        start_frame,
                        int(ball.get("start_frame", 1)),
                    )
                ball_positions = (
                    [tuple(ball["position"])]
                    if equipment_ball is not None
                    else self._ball_positions_at_frame(
                        start_frame,
                        ball_id=ball_id,
                    )
                )
                if not ball_positions:
                    self.status_var.set(
                        f"{ball_id} is not available at frame {start_frame}."
                    )
                    return
                start_position = ball_positions[0]
                self._ball_to_space_pending = {
                    "order": order,
                    "ball_id": ball_id,
                    "player": ball["player"],
                    "start_frame": start_frame,
                    "start_position": start_position,
                    "start_at_playhead": start_at_playhead,
                    "equipment_id": (
                        equipment_ball["id"]
                        if equipment_ball is not None
                        else None
                    ),
                    "new_ball_number": new_ball_number,
                    "click_start": (event.x, event.y),
                    "selection_click": selection_click,
                }
                self.current_stroke = [start_position]
                self._draw()
                return
            if (
                self.current_move_type.get() == "PASS"
                and self.receiver_var.get() == "—"
                and not self.pass_to_area_selected
            ):
                self.status_var.set(
                    "Choose a receiver or select Pass to area before drawing a pass."
                )
                return
            if self.current_move_type.get() == "STEAL" and self.receiver_var.get() == "—":
                self.status_var.set(
                    "Choose the player who has the ball before drawing the steal."
                )
                return
            self._prepare_new_move_order()
            player = next(
                (item for item in self.players if item["id"] == self.selected_player),
                None,
            )
            if player is None:
                self.status_var.set("Select the player who performs this movement.")
                return
            previous_move = self._previous_move_for_player(player["id"])
            if previous_move is None:
                hit_player = self._hit_player(event.x, event.y)
                if hit_player is None or hit_player["id"] != player["id"]:
                    self.status_var.set("Start the first route by clicking the selected player.")
                    return
            start_at_playhead = (
                getattr(self, "start_move_at_playhead_var", None) is not None
                and self.start_move_at_playhead_var.get()
            )
            if start_at_playhead:
                position = self._preview_position(player, self._current_frame())
            else:
                position = self._movement_start_position(player)
            self.current_stroke = [position]
            self._draw()
            return
        if not self.players:
            self.status_var.set("Add players before drawing a route.")
            return
        if not self.selected_player:
            self.status_var.set("Select the player who performs this movement.")
            return
        self.current_stroke = [self._to_norm(event.x, event.y)]
        self._draw()

    def _mouse_drag(self, event):
        if (
            self.mode == "place_cone_line"
            and getattr(self, "_cone_line_drag_start", None) is not None
        ):
            self._cone_line_drag_current = (event.x, event.y)
            self._draw()
            return
        if self._placing_player is not None and self._placement_start is not None:
            dx = event.x - self._placement_start[0]
            dy = self._placement_start[1] - event.y
            if dx * dx + dy * dy >= 16:
                self._placing_player["facing_degrees"] = math.degrees(math.atan2(dy, dx))
                self._draw()
            return
        if self.mode == "select" and getattr(self, "_rotate_player", None):
            player = self._rotate_player
            px, py = self._to_canvas((player["x"], player["y"]))
            dx, dy = event.x - px, py - event.y
            if dx * dx + dy * dy >= 16:
                player["facing_degrees"] = math.degrees(math.atan2(dy, dx))
                self._draw()
            return
        if self.mode == "select" and getattr(self, "_rotate_queue", None):
            queue = self._rotate_queue
            qx, qy = self._to_canvas((queue["x"], queue["y"]))
            dx, dy = event.x - qx, qy - event.y
            if dx * dx + dy * dy >= 16:
                queue["facing_degrees"] = math.degrees(math.atan2(dy, dx))
                self._draw()
            return
        if self.mode == "select" and getattr(self, "_rotate_equipment", None):
            item = self._rotate_equipment
            x, y = self._to_canvas((item["x"], item["y"]))
            dx, dy = event.x - x, y - event.y
            if dx * dx + dy * dy >= 16:
                item["facing_degrees"] = math.degrees(math.atan2(dy, dx))
                item["x"], item["y"] = self._clamp_small_goal_position(
                    item,
                    self._to_norm(x, y),
                )
                self._draw()
            return
        if self.mode == "select" and getattr(self, "_drag_queue", None):
            self._drag_queue["x"], self._drag_queue["y"] = self._to_norm(event.x, event.y)
            self._draw()
            return
        if self.mode == "select" and getattr(self, "_drag_goal", None):
            side = self._drag_goal
            self.goal_positions[side] = self._clamp_goal_position(
                side,
                self._to_norm(event.x, event.y),
            )
            self._draw()
            return
        if self.mode == "select" and getattr(self, "_drag_equipment", None):
            self._drag_equipment["x"], self._drag_equipment["y"] = self._to_norm(event.x, event.y)
            self._draw()
            return
        if self.mode == "select" and getattr(self, "_drag_player", None):
            player = self._drag_player
            player["x"], player["y"] = self._to_norm(event.x, event.y)
            frame = self._current_frame()
            keyframes = player.setdefault("keyframes", [])
            keyframe = next(
                (item for item in keyframes if item["frame"] == frame),
                None,
            )
            if keyframe is None:
                keyframe = {"frame": frame}
                keyframes.append(keyframe)
                keyframes.sort(key=lambda item: item["frame"])
            keyframe["x"], keyframe["y"] = player["x"], player["y"]
            self._draw()
        elif self.current_stroke:
            point = self._to_norm(event.x, event.y)
            if self.current_move_type.get() == BALL_TO_SPACE:
                self.current_stroke = [self.current_stroke[0], point]
                self._draw()
            else:
                previous = self.current_stroke[-1]
                left, top, right, bottom = self._zoomed_canvas_rect()
                threshold_squared = (8 / max(right - left, bottom - top)) ** 2
                if ((point[0] - previous[0]) ** 2 + (point[1] - previous[1]) ** 2) > threshold_squared:
                    self.current_stroke.append(point)
                    self._draw()

    def _mouse_up(self, event):
        if (
            self.mode == "place_cone_line"
            and getattr(self, "_cone_line_drag_start", None) is not None
        ):
            start = self._to_norm(*self._cone_line_drag_start)
            pointer = self._to_norm(event.x, event.y)
            positions = cone_line_positions(
                start,
                pointer,
                self._cone_line_span_fraction,
                self._cone_line_count,
                CONE_LINE_PLAYABLE_BOUNDS,
            )
            self._cone_line_drag_start = None
            self._cone_line_drag_current = None
            if positions:
                self._record_undo()
                for x, y in positions:
                    self.equipment.append({
                        "id": f"E{self.next_equipment}",
                        "type": "CONE",
                        "x": x,
                        "y": y,
                    })
                    self.next_equipment += 1
                self.mode = "select"
                self._update_mode_buttons()
                self.selected_equipment_id = None
                self.status_var.set(
                    f"Placed {len(positions)} cones in a straight line. "
                    "Click a cone and press Delete to remove it."
                )
            else:
                self.status_var.set(
                    "Drag farther horizontally or vertically to place the cone line."
                )
            self._draw()
            return
        if self._placing_player is not None and self._placement_start is not None:
            dx = event.x - self._placement_start[0]
            dy = self._placement_start[1] - event.y
            if dx * dx + dy * dy >= 16:
                self._placing_player["facing_degrees"] = math.degrees(math.atan2(dy, dx))
            self._placing_player = None
            self._placement_start = None
            self.mode = "select"
            self._update_mode_buttons()
            self.status_var.set("Click a player or queue to select it, or drag to reposition it.")
            self._draw()
            return
        if self.mode == "redraw":
            self._finish_redraw_selected_movement(event)
            return
        if self.mode == "select":
            undo_state = getattr(self, "_drag_undo_state", None)
            if undo_state and (
                undo_state["players"] != self.players
                or undo_state.get("queues", []) != self.queues
                or undo_state.get("equipment", []) != self.equipment
                or undo_state.get("goal_positions", GOAL_SKETCH_POSITIONS)
                != self.goal_positions
                or undo_state.get("goal_rotations", {"left": 0.0, "right": 0.0})
                != self.goal_rotations
            ):
                self._record_undo(undo_state)
            self._drag_undo_state = None
            self._drag_player = None
            self._rotate_player = None
            self._drag_queue = None
            self._rotate_queue = None
            self._rotate_equipment = None
            self._drag_equipment = None
            self._drag_goal = None
            return
        if self.current_move_type.get() == "ROTATE":
            self._finish_rotation(event)
            return
        if not self.current_stroke:
            return
        end = self._to_norm(event.x, event.y)
        if self.current_move_type.get() == BALL_TO_SPACE:
            if len(self.current_stroke) == 1:
                pending = getattr(self, "_ball_to_space_pending", None) or {}
                click_start = pending.get("click_start")
                selection_click = pending.get("selection_click", False)
                moved_from_click = (
                    click_start is not None
                    and (
                        (event.x - click_start[0]) ** 2
                        + (event.y - click_start[1]) ** 2
                        > (6 * self._canvas_scale_factor()) ** 2
                    )
                )
                if not selection_click or moved_from_click:
                    self.current_stroke.append(end)
            elif (
                (end[0] - self.current_stroke[-1][0]) ** 2
                + (end[1] - self.current_stroke[-1][1]) ** 2
                > 0.000001
            ):
                self.current_stroke.append(end)
            self._finish_ball_to_space()
            return
        if len(self.current_stroke) == 1 or (
            (end[0] - self.current_stroke[-1][0]) ** 2 + (end[1] - self.current_stroke[-1][1]) ** 2 > 0.000001
        ):
            self.current_stroke.append(end)
        if len(self.current_stroke) >= 2:
            move_type = self.current_move_type.get()
            order = int(self.order_var.get())
            steal_ball_choice = (
                self.steal_ball_var.get()
                if move_type == "STEAL"
                and hasattr(self, "steal_ball_var")
                else STEAL_MOVEMENT_ONLY
            )
            transfer_steal_ball = (
                move_type == "STEAL"
                and steal_ball_choice != STEAL_MOVEMENT_ONLY
            )
            selected_steal_ball_id = (
                steal_ball_choice if transfer_steal_ball else None
            )
            target_player_id = (
                self.receiver_var.get()
                if move_type == "STEAL" and self.receiver_var.get() != "—"
                else None
            )
            formatted_path = self._format_path(
                self.current_stroke,
                straight=move_type in ("PASS", "SHOT"),
            )
            if move_type in LOCOMOTION_MOVE_TYPES:
                formatted_path = self._anchor_locomotion_path(
                    formatted_path, self.selected_player, order
                )
            receiver = self.receiver_var.get() if move_type == "PASS" and self.receiver_var.get() != "—" else None
            speed = 1.0
            duration_frames = self._movement_duration_frames(formatted_path, move_type, speed)
            start_at_playhead = bool(
                getattr(self, "start_move_at_playhead_var", None)
                and self.start_move_at_playhead_var.get()
            )
            start_frame = self._new_action_start_frame(
                order, self.selected_player, move_type
            )
            if move_type == "STEAL" and (
                target_player_id is None
                or target_player_id == self.selected_player
                or not any(
                    player["id"] == target_player_id
                    for player in self.players
                )
            ):
                self.status_var.set(
                    "Choose another existing player to steal the ball from."
                )
                self.current_stroke = []
                self._draw()
                return
            if transfer_steal_ball and not self._player_has_ball_at_frame(
                target_player_id,
                start_frame,
                ball_id=selected_steal_ball_id,
            ):
                self.status_var.set(
                    f"{selected_steal_ball_id} is not held by {target_player_id} "
                    f"at frame {start_frame}. Choose another ball or select "
                    f"{STEAL_MOVEMENT_ONLY.lower()}."
                )
                self.current_stroke = []
                self._draw()
                return
            self._record_undo()
            self.moves.append({
                "order": order,
                "type": move_type,
                "path_style": "STRAIGHT" if move_type == "PASS" else self.path_style.get().upper(),
                "player": self.selected_player,
                "receiver": receiver,
                **(
                    {"target_player": target_player_id}
                    if move_type == "STEAL" else {}
                ),
                **(
                    {"transfer_ball": transfer_steal_ball}
                    if move_type == "STEAL" else {}
                ),
                **(
                    {"ball_id": selected_steal_ball_id}
                    if transfer_steal_ball else {}
                ),
                "speed": speed,
                **(
                    {"outcome": "SAVE" if self.shot_outcome_var.get() == "Saved" else "GOAL"}
                    if move_type == "SHOT" else {}
                ),
                "start_frame": start_frame,
                "end_frame": start_frame + duration_frames,
                "points": formatted_path,
                **({"start_at_playhead": True} if start_at_playhead else {}),
            })
            if not start_at_playhead:
                self._add_initial_pass_lead_in()
            self.selected_timeline_move = self.moves[-1]
            self.selected_timeline_moves = [self.moves[-1]]
            self.timeline_speed_var.set(speed)
            self.order_var.set(int(self.order_var.get()) + 1)
            duration_seconds = duration_frames / FRAME_RATE
            ball_moves = BALL_MOVE_TYPES
            if move_type == "STEAL" and not transfer_steal_ball:
                self.status_var.set(
                    f"Added STEAL from {target_player_id} by "
                    f"{self.selected_player} #{self.moves[-1]['order']} "
                    f"({duration_frames} frames, {duration_seconds:.1f} s); "
                    "movement only, no ball transferred."
                )
            elif (
                move_type in ball_moves
                and self.moves[-1]["order"] not in self._ball_move_assignments()
            ):
                if move_type == "STEAL":
                    self.status_var.set(
                        f"Added STEAL from {target_player_id} by "
                        f"{self.selected_player} #{self.moves[-1]['order']} "
                        f"({duration_frames} frames, {duration_seconds:.1f} s); "
                        f"no ball is assigned to {target_player_id} at frame "
                        f"{start_frame}, so only the player movement will animate."
                    )
                elif move_type == "DRIBBLE":
                    messagebox.showwarning(
                        APP_TITLE,
                        f"{self.selected_player} is dribbling without an assigned ball. "
                        "Assign a ball to this player before the dribble to animate it.",
                    )
                elif move_type == "PASS":
                    self._warn_if_pass_without_ball(self.moves[-1])
                if move_type != "STEAL":
                    self.status_var.set(
                        f"Added {move_type} without a ball for {self.selected_player}; "
                        "assign a ball before the movement to animate it."
                    )
            else:
                self.status_var.set(
                    (
                        f"Added STEAL from {target_player_id} by {self.selected_player} "
                        f"#{self.moves[-1]['order']}"
                        if move_type == "STEAL"
                        else f"Added {move_type} {self.moves[-1]['order']} for {self.selected_player} "
                    )
                    +
                    f"({duration_frames} frames, {duration_seconds:.1f} s)."
                )
        self.current_stroke = []
        self._draw()
        self._draw_timeline()

    def _finish_ball_to_space(self):
        pending = getattr(self, "_ball_to_space_pending", None)
        stroke = self.current_stroke
        self._ball_to_space_pending = None
        self.current_stroke = []
        if pending is None:
            self.status_var.set(
                "Click a ball in the sketch, then drag an arrow to its destination."
            )
            self._draw()
            return
        if len(stroke) < 2:
            if pending.get("equipment_id") is not None:
                if self._promote_equipment_ball(pending, record_undo=True):
                    self.status_var.set(
                        f"{pending['ball_id']} selected. Drag an arrow to its destination."
                    )
                    self._draw_timeline()
            else:
                self.status_var.set(
                    f"{pending['ball_id']} selected. Drag an arrow to its destination."
                )
            self._draw()
            return

        points = self._format_path(stroke, straight=True)
        points[0] = pending["start_position"]
        if sum(
            math.hypot(
                (end[0] - start[0]) * RINK_WIDTH_M,
                (end[1] - start[1]) * RINK_HEIGHT_M,
            )
            for start, end in zip(points, points[1:])
        ) < 0.01:
            self.status_var.set("Choose a destination different from the ball's current position.")
            self._draw()
            return

        speed = 1.0
        duration_frames = self._movement_duration_frames(
            points,
            BALL_TO_SPACE,
            speed,
        )
        move = {
            "order": pending["order"],
            "type": BALL_TO_SPACE,
            "path_style": "STRAIGHT",
            "player": pending["player"],
            "ball_id": pending["ball_id"],
            "speed": speed,
            "start_frame": pending["start_frame"],
            "end_frame": pending["start_frame"] + duration_frames,
            "points": points,
            **(
                {"start_at_playhead": True}
                if pending["start_at_playhead"]
                else {}
            ),
        }
        equipment_id = pending.get("equipment_id")
        if equipment_id is not None:
            equipment = next(
                (
                    item for item in self.equipment
                    if item.get("id") == equipment_id
                    and item.get("type") == "BALL"
                ),
                None,
            )
            if equipment is None:
                self.status_var.set(
                    "The selected sketch ball is no longer available."
                )
                self._draw()
                return
        self._record_undo()
        if equipment_id is not None:
            if not self._promote_equipment_ball(pending, record_undo=False):
                self._draw()
                return
        self.moves.append(move)
        self.selected_timeline_move = move
        self.selected_timeline_moves = [move]
        self.timeline_speed_var.set(speed)
        self.order_var.set(int(self.order_var.get()) + 1)
        self._update_ball_to_space_control()
        self.status_var.set(
            f"Added Move ball to space for {pending['ball_id']} "
            f"#{move['order']} ({duration_frames} frames, "
            f"{duration_frames / FRAME_RATE:.1f} s)."
        )
        self._draw()
        self._draw_timeline()

    def _promote_equipment_ball(self, pending, record_undo):
        equipment = next(
            (
                item for item in self.equipment
                if item.get("id") == pending.get("equipment_id")
                and item.get("type") == "BALL"
            ),
            None,
        )
        if equipment is None or any(
            ball["id"] == pending["ball_id"] for ball in self.balls
        ):
            self.status_var.set(
                "The selected sketch ball is no longer available."
            )
            return False
        if record_undo:
            self._record_undo()
        self.equipment.remove(equipment)
        self.balls.append({
            "id": pending["ball_id"],
            "player": None,
            "start_frame": 1,
            "position": list(pending["start_position"]),
        })
        self.next_ball = max(
            int(getattr(self, "next_ball", 1)),
            int(pending["new_ball_number"]) + 1,
        )
        self.move_ball_var.set(pending["ball_id"])
        self._update_ball_to_space_control()
        return True

    def _finish_rotation(self, event):
        stroke = self.current_stroke
        self.current_stroke = []
        if len(stroke) < 2:
            self.status_var.set("Drag from the player to choose the new facing direction.")
            self._draw()
            return
        player = next(
            (item for item in self.players if item["id"] == self.selected_player),
            None,
        )
        if player is None:
            self.status_var.set("Select a player before adding a rotation.")
            self._draw()
            return

        order = int(self.order_var.get())
        start_at_playhead = bool(
            getattr(self, "start_move_at_playhead_var", None)
            and self.start_move_at_playhead_var.get()
        )
        start_frame = self._new_action_start_frame(order, player["id"], "ROTATE")
        position = self._preview_position(player, start_frame)
        px, py = self._to_canvas(position)
        dx, dy = event.x - px, py - event.y
        if dx * dx + dy * dy < 16:
            self.status_var.set("Drag farther from the player to choose a facing direction.")
            self._draw()
            return

        start_facing = self._preview_facing_degrees(player, start_frame)
        target_facing = math.degrees(math.atan2(dy, dx))
        rotation_delta = (target_facing - start_facing + 180) % 360 - 180
        if abs(rotation_delta) < 1:
            self.status_var.set("The player is already facing that direction.")
            self._draw()
            return

        speed = 1.0
        duration_frames = self._rotation_duration_frames(rotation_delta, speed)
        self._record_undo()
        move = {
            "order": order,
            "type": "ROTATE",
            "path_style": "STRAIGHT",
            "player": player["id"],
            "speed": speed,
            "start_facing_degrees": start_facing,
            "rotation_delta_degrees": rotation_delta,
            "start_frame": start_frame,
            "end_frame": start_frame + duration_frames,
            "points": [position, position],
            **({"start_at_playhead": True} if start_at_playhead else {}),
        }
        self.moves.append(move)
        self.selected_timeline_move = move
        self.selected_timeline_moves = [move]
        self.timeline_speed_var.set(speed)
        self.order_var.set(order + 1)
        self.status_var.set(
            f"Added rotation for {player['id']} "
            f"({duration_frames} frames, {duration_frames / FRAME_RATE:.1f} s)."
        )
        self._draw()
        self._draw_timeline()

    def _rotation_duration_frames(self, rotation_delta_degrees, speed=1.0):
        return max(
            1,
            round(
                abs(rotation_delta_degrees)
                / 180.0
                * FRAME_RATE
                / max(
                    0.01,
                    speed * getattr(self, "_timeline_video_speed", 100.0) / 100.0,
                )
            ),
        )

    def _movement_duration_for_move(self, move, speed=1.0):
        if move["type"] == "ROTATE":
            return self._rotation_duration_frames(
                move["rotation_delta_degrees"],
                speed,
            )
        return self._movement_duration_frames(move["points"], move["type"], speed)

    def _movement_duration_frames(self, points, move_type, speed=1.0):
        distance_m = sum(
            math.hypot(
                (end[0] - start[0]) * RINK_WIDTH_M,
                (end[1] - start[1]) * RINK_HEIGHT_M,
            )
            for start, end in zip(points, points[1:])
        )
        duration_seconds = FULL_RINK_RUN_SECONDS * distance_m / RINK_WIDTH_M
        if move_type in ("PASS", "SHOT"):
            duration_seconds *= 0.5
        duration_seconds *= MOVEMENT_TIME_MULTIPLIER
        return max(
            1,
            round(
                duration_seconds
                * FRAME_RATE
                / max(
                    0.01,
                    speed * getattr(self, "_timeline_video_speed", 100.0) / 100.0,
                )
            ),
        )

    def _delete_move(self):
        if self.moves:
            self._record_undo()
            removed = self.moves.pop()
            self.selected_timeline_moves = [
                selected for selected in self.selected_timeline_moves
                if selected is not removed
                and any(selected is move for move in self.moves)
            ]
            if not any(
                self.selected_timeline_move is selected
                for selected in self.selected_timeline_moves
            ):
                self.selected_timeline_move = (
                    self.selected_timeline_moves[-1]
                    if self.selected_timeline_moves else None
                )
            self.status_var.set("Removed the most recent movement.")
            self._draw()
            self._draw_timeline()

    def _repeat_selected_moves(self):
        selected = [
            move for move in self._timed_moves()
            if move is self.selected_timeline_move
            or any(move is item for item in self.selected_timeline_moves)
        ]
        if not selected:
            self.status_var.set("Select one or more movements in the timeline to repeat.")
            return
        repeat_count = simpledialog.askinteger(
            "Repeat movements",
            "Number of additional repetitions:",
            parent=self.root,
            initialvalue=1,
            minvalue=1,
            maxvalue=100,
        )
        if repeat_count is None:
            return

        sequence_start = min(int(move["start_frame"]) for move in selected)
        sequence_end = max(int(move["end_frame"]) for move in selected)
        sequence_duration = max(1, sequence_end - sequence_start)
        ripple_moves = [
            move for move in self.moves
            if not any(move is item for item in selected)
            and int(move["start_frame"]) > sequence_end
        ] if self.timeline_ripple_var.get() else []
        self._record_undo()
        next_order = self._prepare_new_move_order()
        last_repetition = []
        for repetition in range(1, repeat_count + 1):
            frame_offset = sequence_duration * repetition
            repeated_moves = []
            for move in selected:
                repeated_move = deepcopy(move)
                repeated_move["order"] = next_order
                next_order += 1
                repeated_move["start_frame"] = int(move["start_frame"]) + frame_offset
                repeated_move["end_frame"] = int(move["end_frame"]) + frame_offset
                repeated_moves.append(repeated_move)
            self.moves.extend(repeated_moves)
            last_repetition = repeated_moves

        ripple_offset = sequence_duration * repeat_count
        for move in ripple_moves:
            move["start_frame"] = int(move["start_frame"]) + ripple_offset
            move["end_frame"] = int(move["end_frame"]) + ripple_offset
        self.order_var.set(next_order)
        self.selected_timeline_moves = last_repetition
        self.selected_timeline_move = last_repetition[-1]
        self.timeline_speed_var.set(float(self.selected_timeline_move.get("speed", 1.0)))
        self._draw()
        self._draw_timeline()
        self.status_var.set(
            f"Repeated {len(selected)} selected movement"
            f"{'s' if len(selected) != 1 else ''} {repeat_count} time"
            f"{'s' if repeat_count != 1 else ''}."
        )

    def _delete_selected_moves(self):
        selected_text = getattr(self, "selected_timeline_text_overlay", None)
        if selected_text is not None:
            if not any(
                overlay is selected_text
                for overlay in self.video_text_overlays
            ):
                self.selected_timeline_text_overlay = None
                self.status_var.set("Select video text in the timeline to delete.")
                return
            self._record_undo()
            self.video_text_overlays = [
                overlay for overlay in self.video_text_overlays
                if overlay is not selected_text
            ]
            self.selected_timeline_text_overlay = None
            self._draw()
            self._draw_timeline()
            self.status_var.set("Removed video text.")
            return
        selected_label = getattr(self, "selected_timeline_label_interval", None)
        if selected_label is not None:
            if not any(
                interval is selected_label
                for interval in self.label_intervals
            ):
                self.selected_timeline_label_interval = None
                self.status_var.set("Select a player-label interval in the timeline to delete.")
                return
            self._record_undo()
            self.label_intervals = [
                interval for interval in self.label_intervals
                if interval is not selected_label
            ]
            self.selected_timeline_label_interval = None
            self._draw_timeline()
            self.status_var.set("Removed player-label visibility interval.")
            return
        selected_pause = getattr(self, "selected_timeline_pause", None)
        if selected_pause is not None:
            if not any(pause is selected_pause for pause in self.pause_intervals):
                self.selected_timeline_pause = None
                self.status_var.set("Select a pause in the timeline to delete.")
                return
            self._record_undo()
            self.pause_intervals = [
                pause for pause in self.pause_intervals
                if pause is not selected_pause
            ]
            self.selected_timeline_pause = None
            self._draw_timeline()
            self.status_var.set("Removed timeline pause.")
            return
        selected_ball = getattr(self, "selected_timeline_ball", None)
        if selected_ball is not None:
            if not any(ball is selected_ball for ball in self.balls):
                self.selected_timeline_ball = None
                self.status_var.set("Select a ball assignment in the timeline to delete.")
                return
            self._record_undo()
            self.balls = [ball for ball in self.balls if ball is not selected_ball]
            self.selected_timeline_ball = None
            self._draw()
            self._draw_timeline()
            self.status_var.set(f"Removed {selected_ball['id']}.")
            return
        selected = [
            move for move in self.moves
            if move is self.selected_timeline_move
            or any(move is item for item in self.selected_timeline_moves)
        ]
        if not selected:
            self.status_var.set("Select one or more movements in the timeline to delete.")
            return

        self._record_undo()
        selected_ids = {id(move) for move in selected}
        self.moves = [move for move in self.moves if id(move) not in selected_ids]
        self.selected_timeline_move = None
        self.selected_timeline_moves = []
        self._draw()
        self._draw_timeline()
        self.status_var.set(
            f"Removed {len(selected)} selected movement"
            f"{'s' if len(selected) != 1 else ''}."
        )

    def _delete_selected_or_last_move(self):
        if getattr(self, "selected_equipment_id", None) is not None:
            self._delete_selected_equipment()
        elif (
            self.selected_timeline_move is not None
            or self.selected_timeline_moves
            or getattr(self, "selected_timeline_label_interval", None) is not None
            or getattr(self, "selected_timeline_text_overlay", None) is not None
            or getattr(self, "selected_timeline_pause", None) is not None
        ):
            self._delete_selected_moves()
        else:
            self._delete_move()

    def _delete_selected_equipment(self):
        equipment_id = self.selected_equipment_id
        equipment = next(
            (item for item in self.equipment if item["id"] == equipment_id),
            None,
        )
        if equipment is None:
            self.selected_equipment_id = None
            self.status_var.set("Select a cone or other equipment to remove.")
            return

        self._record_undo()
        self.equipment.remove(equipment)
        self.selected_equipment_id = None
        self._draw()
        self.status_var.set(
            f"Removed {equipment['type'].lower().replace('_', ' ')}."
        )

    def _delete_shortcut(self, event=None):
        if event is not None and self._text_input_has_focus():
            return "break"
        self._delete_selected_or_last_move()
        return "break"

    def _delete_selected_player(self):
        player_id = self.selected_player
        player = next(
            (item for item in self.players if item["id"] == player_id),
            None,
        )
        if player is None:
            self.status_var.set("Select a player, goalkeeper, or coach to remove.")
            return

        self._record_undo()
        self.players = [item for item in self.players if item["id"] != player_id]
        self.moves = [
            move for move in self.moves
            if move.get("player") != player_id
            and move.get("receiver") != player_id
            and move.get("target_player") != player_id
        ]
        self.balls = [ball for ball in self.balls if ball.get("player") != player_id]
        self.selected_player = None
        self.selected_timeline_ball = None
        self.selected_timeline_moves = [
            selected for selected in self.selected_timeline_moves
            if any(selected is move for move in self.moves)
        ]
        if not any(
            self.selected_timeline_move is selected
            for selected in self.selected_timeline_moves
        ):
            self.selected_timeline_move = (
                self.selected_timeline_moves[-1]
                if self.selected_timeline_moves else None
            )
        self._refresh_players()
        self._draw()
        self._draw_timeline()
        self.status_var.set(f"Removed {player_id}.")

    def _export(self):
        if (
            not self.players
            and not self.queues
            and not getattr(self, "equipment", [])
        ):
            messagebox.showwarning(
                APP_TITLE,
                "Place at least one player, queue, or piece of equipment before exporting.",
            )
            return
        path = filedialog.asksaveasfilename(
            title="Export exercise sketch",
            defaultextension=".json",
            filetypes=(("Exercise JSON", "*.json"),),
            initialfile="floorball_exercise.json",
        )
        if not path:
            return
        try:
            self._write_exercise(path)
        except OSError as error:
            messagebox.showerror(APP_TITLE, f"Could not write the JSON file:\n{error}")
            return
        self._mark_exercise_saved()
        self.status_var.set(f"Exported sketch to {path}")

    def _save_exercise(self):
        if getattr(self, "_firestore_exercise_saving", False):
            return
        if (
            not self.players
            and not self.queues
            and not getattr(self, "equipment", [])
        ):
            messagebox.showwarning(
                APP_TITLE,
                "Place at least one player, queue, or piece of equipment before saving.",
            )
            return
        exercise_name = simpledialog.askstring(
            APP_TITLE,
            "Exercise name:",
            initialvalue=self.exercise_name_var.get().strip(),
        )
        if exercise_name is None:
            return
        exercise_name = exercise_name.strip()
        if not exercise_name:
            messagebox.showwarning(APP_TITLE, "Enter an exercise name before saving.")
            return
        self.exercise_name_var.set(exercise_name)
        exercise = deepcopy(self._exercise_data())
        saved_snapshot = self._exercise_snapshot(exercise)
        self._firestore_exercise_saving = True
        self.status_var.set("Saving exercise to Firestore...")

        def save():
            try:
                from firestore_exercise_store import save_exercise

                saved_document_id, saved_exercise = save_exercise(
                    exercise,
                    FIREBASE_SERVICE_ACCOUNT_PATH,
                    FIREBASE_STORAGE_BUCKET,
                    return_saved_exercise=True,
                )
            except Exception as error:
                self.root.after(
                    0,
                    self._firestore_exercise_save_failed,
                    str(error),
                )
                return
            self.root.after(
                0,
                self._firestore_exercise_save_succeeded,
                saved_document_id,
                saved_exercise,
                saved_snapshot,
            )

        threading.Thread(target=save, daemon=True).start()

    def _firestore_exercise_save_succeeded(
        self,
        document_id,
        exercise=None,
        saved_snapshot=None,
    ):
        self._firestore_exercise_saving = False
        self.firestore_exercise_id_var.set(document_id)
        self._loaded_exercise_json_path = None
        self.gif_selected_quadrants = None
        self._latest_render_firestore_id = document_id
        if saved_snapshot is not None:
            saved_data = json.loads(saved_snapshot)
            saved_data["firestore_exercise_id"] = document_id
            self._saved_exercise_snapshot = self._exercise_snapshot(saved_data)
        else:
            self._mark_exercise_saved()
        if exercise is not None:
            saved_exercise = deepcopy(exercise)
            saved_exercise["firestore_exercise_id"] = document_id
            self._update_firestore_exercise_cache(document_id, saved_exercise)
        self._update_firebase_upload_menu_state()
        self.status_var.set(f"Saved exercise to Firestore ({document_id}).")

    def _firestore_exercise_save_failed(self, error):
        self._firestore_exercise_saving = False
        self.status_var.set("Could not save exercise to Firestore.")
        messagebox.showerror(APP_TITLE, f"Could not save exercise to Firestore:\n{error}")

    def _populate_firestore_exercises_menu(self, menu, deleting=False):
        if getattr(self, "_firestore_exercises_loading", False):
            menu.delete(0, "end")
            menu.add_command(label="Loading Firestore exercises...", state="disabled")
            return
        exercises = getattr(self, "_firestore_exercises_cache", None)
        error = getattr(self, "_firestore_exercises_cache_error", None)
        if exercises is None and error is None:
            menu.delete(0, "end")
            menu.add_command(label="Loading Firestore exercises...", state="disabled")
            self._start_firestore_exercises_load()
            return
        self._firestore_exercises_menu_loaded(
            menu,
            deleting,
            exercises,
            error,
        )

    def _start_firestore_exercises_load(self):
        if (
            getattr(self, "_firestore_exercises_loading", False)
            or getattr(self, "_firestore_exercises_cache", None) is not None
        ):
            return
        self._firestore_exercises_loading = True
        self._firestore_exercises_cache_error = None

        for menu in (
            getattr(self, "firestore_exercises_menu", None),
            getattr(self, "delete_firestore_exercises_menu", None),
        ):
            if menu is not None:
                menu.delete(0, "end")
                menu.add_command(
                    label="Loading Firestore exercises...",
                    state="disabled",
                )

        def fetch():
            try:
                from firestore_exercise_store import list_exercises

                exercises = list_exercises(
                    FIREBASE_SERVICE_ACCOUNT_PATH,
                    FIREBASE_STORAGE_BUCKET,
                )
            except Exception as error:
                self._schedule_update_callback(
                    self._firestore_exercises_loaded,
                    None,
                    str(error),
                )
                return
            self._schedule_update_callback(
                self._firestore_exercises_loaded,
                exercises,
                None,
            )

        threading.Thread(target=fetch, daemon=True).start()

    def _firestore_exercises_loaded(self, exercises, error):
        self._firestore_exercises_loading = False
        if error is not None:
            self._firestore_exercises_cache_error = error
            self.status_var.set(f"Could not load Firestore exercises: {error}")
        else:
            exercises_by_id = {
                document_id: deepcopy(exercise)
                for document_id, exercise in exercises
            }
            for document_id, exercise in getattr(
                self,
                "_firestore_exercises_pending_changes",
                {},
            ).items():
                if exercise is None:
                    exercises_by_id.pop(document_id, None)
                else:
                    exercises_by_id[document_id] = deepcopy(exercise)
            self._firestore_exercises_cache = self._sort_firestore_exercises(
                list(exercises_by_id.items())
            )
            self._firestore_exercises_pending_changes.clear()
            self._firestore_exercises_cache_error = None
            self.status_var.set(
                f"Loaded {len(self._firestore_exercises_cache)} saved "
                "exercise(s) from Firestore."
            )

        for menu, deleting in (
            (getattr(self, "firestore_exercises_menu", None), False),
            (getattr(self, "delete_firestore_exercises_menu", None), True),
        ):
            if menu is not None:
                self._populate_firestore_exercises_menu(menu, deleting=deleting)
        if getattr(self, "_video_queue_open_pending", False):
            self._video_queue_open_pending = False
            self._show_video_queue_dialog()

    @staticmethod
    def _sort_firestore_exercises(exercises):
        return sorted(
            exercises,
            key=lambda item: (
                str(item[1].get("exercise_name", "")).casefold(),
                item[0].casefold(),
            ),
        )

    def _update_firestore_exercise_cache(self, document_id, exercise):
        cached_exercises = getattr(self, "_firestore_exercises_cache", None)
        if cached_exercises is None:
            pending_changes = getattr(
                self,
                "_firestore_exercises_pending_changes",
                {},
            )
            pending_changes[document_id] = (
                deepcopy(exercise) if exercise is not None else None
            )
            self._firestore_exercises_pending_changes = pending_changes
            return

        exercises_by_id = {
            cached_id: deepcopy(cached_exercise)
            for cached_id, cached_exercise in cached_exercises
        }
        if exercise is None:
            exercises_by_id.pop(document_id, None)
        else:
            exercises_by_id[document_id] = deepcopy(exercise)
        self._firestore_exercises_cache = self._sort_firestore_exercises(
            list(exercises_by_id.items())
        )

    def _retry_firestore_exercises_load(self):
        self._firestore_exercises_cache_error = None
        self._start_firestore_exercises_load()

    def _firestore_exercises_menu_loaded(
        self,
        menu,
        deleting,
        exercises,
        error,
    ):
        menu.delete(0, "end")
        if error is not None:
            menu.add_command(label="Could not load Firestore exercises", state="disabled")
            menu.add_command(
                label="Retry loading from Firestore",
                command=self._retry_firestore_exercises_load,
            )
            return
        if not exercises:
            menu.add_command(label="No Firestore exercises saved", state="disabled")
            return

        for document_id, exercise in exercises:
            exercise_name = str(exercise.get("exercise_name") or "Unnamed exercise")
            label = exercise_name
            if deleting:
                menu.add_command(
                    label=label,
                    command=lambda selected_id=document_id, selected_name=exercise_name:
                    self._delete_firestore_exercise(selected_id, selected_name),
                )
            else:
                menu.add_command(
                    label=label,
                    command=lambda selected_exercise=deepcopy(exercise), selected_label=label:
                    self._load_exercise(
                        exercise_data=selected_exercise,
                        source_label=selected_label,
                    ),
                )

    def _delete_firestore_exercise(self, document_id, exercise_name):
        if not messagebox.askyesno(
            APP_TITLE,
            f"Delete the Firestore exercise '{exercise_name}'? This cannot be undone.",
        ):
            return

        self.status_var.set(f"Deleting Firestore exercise '{exercise_name}'...")

        def delete():
            try:
                from firestore_exercise_store import delete_exercise

                delete_exercise(
                    document_id,
                    FIREBASE_SERVICE_ACCOUNT_PATH,
                    FIREBASE_STORAGE_BUCKET,
                )
            except Exception as error:
                self.root.after(
                    0,
                    self._firestore_exercise_delete_failed,
                    str(error),
                )
                return
            self.root.after(
                0,
                self._firestore_exercise_delete_succeeded,
                document_id,
                exercise_name,
            )

        threading.Thread(target=delete, daemon=True).start()

    def _firestore_exercise_delete_succeeded(self, document_id, exercise_name):
        self._update_firestore_exercise_cache(document_id, None)
        if self.firestore_exercise_id_var.get() == document_id:
            self.firestore_exercise_id_var.set("")
            self._latest_render_firestore_id = ""
            self._update_firebase_upload_menu_state()
        self.status_var.set(f"Deleted Firestore exercise '{exercise_name}'.")

    def _firestore_exercise_delete_failed(self, error):
        self.status_var.set("Could not delete Firestore exercise.")
        messagebox.showerror(
            APP_TITLE,
            f"Could not delete exercise from Firestore:\n{error}",
        )

    def _delete_exercise(self, selected_path):
        path = Path(selected_path)
        if path.resolve().parent != EXERCISE_JSON_DIR.resolve():
            messagebox.showerror(
                APP_TITLE,
                "Only exercises in the exercise_json folder can be deleted.",
            )
            return
        if not messagebox.askyesno(
            APP_TITLE,
            f"Delete '{path.stem}'? This cannot be undone.",
        ):
            return
        try:
            path.unlink()
        except OSError as error:
            messagebox.showerror(APP_TITLE, f"Could not delete the exercise:\n{error}")
            return
        self.status_var.set(f"Deleted exercise '{path.stem}'.")

    def _exercise_data(self):
        self._sync_voice_audio_text_source()
        movements = []
        ball_assignments = self._ball_move_assignments()
        for move in sorted(self._timed_moves(), key=lambda item: item["order"]):
            exported_move = dict(move)
            exported_move.pop("ball_id", None)
            if move["order"] in ball_assignments:
                exported_move["ball_id"] = ball_assignments[move["order"]]
            elif (
                move.get("type") in ("STEAL", BALL_TO_SPACE)
                and (
                    move.get("type") == BALL_TO_SPACE
                    or move.get("transfer_ball") is True
                )
                and isinstance(move.get("ball_id"), str)
            ):
                exported_move["ball_id"] = move["ball_id"]
            movements.append(exported_move)
        exercise = {
            "format": "floorball-exercise",
            "version": TIMELINE_SCALE_VERSION,
            "fps": FRAME_RATE,
            "exercise_name": self.exercise_name_var.get().strip() or "Floorball exercise",
            "exercise_name_swedish": self.exercise_name_swedish_var.get().strip(),
            "exercise_name_english": self.exercise_name_english_var.get().strip(),
            "exercise_completed": getattr(self, "exercise_completed", False),
            "firestore_exercise_id": self.firestore_exercise_id_var.get().strip(),
            "video_path_swedish": _portable_video_path(
                getattr(self, "exercise_video_paths", {}).get("swedish", "")
            ),
            "video_path_english": _portable_video_path(
                getattr(self, "exercise_video_paths", {}).get("english", "")
            ),
            "goal_placement": GOAL_PLACEMENT_LABELS[self.goal_placement_var.get()],
            "voice_audio": _portable_audio_path(self.voice_audio_var.get()),
            "voice_audio_swedish": _portable_audio_path(
                self.voice_audio_swedish_var.get()
            ),
            "voice_audio_english": _portable_audio_path(
                self.voice_audio_english_var.get()
            ),
            "voice_intro": self.voice_intro_var.get(),
            "voice_audio_text_source": self.voice_audio_text_source,
            "voice_audio_text_english": self.voice_audio_text_english,
            "voice_intro_text_source": self.voice_intro_text_source,
            "voice_intro_text_english": self.voice_intro_text_english,
            "music_audio": self.music_audio_var.get(),
            "video_playback_speed": (
                getattr(self, "_timeline_video_speed", 60.0) / 100.0
            ),
            "coordinate_system": {
                "origin": "bottom_left",
                "x_range": [0.0, 1.0],
                "y_range": [0.0, 1.0],
                "rink_width_m": RINK_WIDTH_M,
                "rink_height_m": RINK_HEIGHT_M,
            },
            "background_image": self.background_path.name,
            "goal_positions": {
                side: list(position)
                for side, position in getattr(
                    self,
                    "goal_positions",
                    GOAL_SKETCH_POSITIONS,
                ).items()
            },
            "goal_rotations": deepcopy(
                getattr(self, "goal_rotations", {"left": 0.0, "right": 0.0})
            ),
            "players": self.players,
            "queues": self.queues,
            "equipment": self.equipment,
            "balls": self.balls,
            "movements": movements,
            "label_intervals": getattr(self, "label_intervals", []),
            "video_text_overlays": getattr(self, "video_text_overlays", []),
            "label_intro_duration_seconds": getattr(
                self,
                "label_intro_duration_seconds",
                LABEL_INTRO_DURATION_SECONDS,
            ),
            "label_intro_delay_applied": True,
            "pause_intervals": getattr(self, "pause_intervals", []),
            "show_movement_numbers": self.show_movement_numbers_var.get(),
        }
        selected_quadrants = getattr(self, "gif_selected_quadrants", None)
        if selected_quadrants:
            exercise["gif_selected_quadrants"] = list(selected_quadrants)
        return exercise

    def _write_exercise(self, path, image_movement_selection=None):
        exercise = self._exercise_data()
        if image_movement_selection is not None:
            exercise["image_movement_selections"] = image_movement_selection
        with open(path, "w", encoding="utf-8") as exercise_file:
            json.dump(exercise, exercise_file, ensure_ascii=False, indent=2)

    def _load_exercise(self, selected_path=None, exercise_data=None, source_label=None):
        if (
            isinstance(exercise_data, dict)
            and exercise_data.get("voice_storage_urls")
        ):
            self._download_firestore_exercise_voice_files(
                exercise_data,
                source_label,
            )
            return
        if exercise_data is None:
            if selected_path is None:
                initial_directory = (
                    EXERCISE_JSON_DIR
                    if EXERCISE_JSON_DIR.is_dir()
                    else USER_DATA_DIRECTORY
                )
                selected_path = filedialog.askopenfilename(
                    title="Load exercise sketch",
                    initialdir=str(initial_directory),
                    filetypes=(("Exercise JSON", "*.json"),),
                )
                if not selected_path:
                    return
            path = Path(selected_path)
        else:
            path = None
            source_label = source_label or "Firestore"
        if not self._can_replace_current_exercise("load another exercise"):
                return
        try:
            if exercise_data is None:
                with open(path, "r", encoding="utf-8") as exercise_file:
                    exercise = json.load(exercise_file)
            else:
                exercise = deepcopy(exercise_data)
            if (
                not isinstance(exercise, dict)
                or exercise.get("format") != "floorball-exercise"
                or not isinstance(exercise.get("players"), list)
                or not isinstance(exercise.get("queues", []), list)
                or not isinstance(exercise.get("equipment", []), list)
                or not isinstance(exercise.get("balls", []), list)
                or not isinstance(exercise.get("movements"), list)
            ):
                raise ValueError("The selected file is not a valid exercise sketch.")
            if any(
                not isinstance(exercise.get(key, ""), str)
                for key in (
                    "exercise_name",
                    "exercise_name_swedish",
                    "exercise_name_english",
                    "firestore_exercise_id",
                    "video_path_swedish",
                    "video_path_english",
                    "voice_audio",
                    "voice_audio_swedish",
                    "voice_audio_english",
                    "voice_intro",
                    "voice_audio_text_source",
                    "voice_audio_text_english",
                    "voice_intro_text_source",
                    "voice_intro_text_english",
                    "music_audio",
                )
            ):
                raise ValueError("The exercise contains invalid video metadata.")
            if (
                "exercise_completed" in exercise
                and not isinstance(exercise["exercise_completed"], bool)
            ):
                raise ValueError("The exercise contains invalid completion metadata.")
            exercise_video_speed = exercise.get("video_playback_speed", 1.0)
            if (
                isinstance(exercise_video_speed, bool)
                or not isinstance(exercise_video_speed, (int, float))
                or not math.isfinite(exercise_video_speed)
                or not 0.1 <= exercise_video_speed <= 1.0
            ):
                raise ValueError("The exercise contains an invalid video speed.")
            goal_placement = exercise.get("goal_placement", "none")
            if not isinstance(goal_placement, str) or goal_placement not in GOAL_PLACEMENT_VALUES:
                raise ValueError("The exercise contains an invalid goal placement.")
            goal_rotations = exercise.get(
                "goal_rotations",
                {"left": 0.0, "right": 0.0},
            )
            if not isinstance(goal_rotations, dict) or any(
                side not in ("left", "right")
                or isinstance(degrees, bool)
                or not isinstance(degrees, (int, float))
                or not math.isfinite(degrees)
                for side, degrees in goal_rotations.items()
            ):
                raise ValueError("The exercise contains invalid goal rotations.")
            players = exercise["players"]
            queues = exercise.get("queues", [])
            equipment = exercise.get("equipment", [])
            balls = exercise.get("balls")
            moves = exercise["movements"]
            label_intervals = exercise.get("label_intervals", [])
            if not isinstance(label_intervals, list) or any(
                not isinstance(interval, dict)
                or not isinstance(interval.get("start_frame"), int)
                or not isinstance(interval.get("end_frame"), int)
                or interval["start_frame"] < 1
                or interval["end_frame"] <= interval["start_frame"]
                for interval in label_intervals
            ):
                raise ValueError("The exercise contains invalid player-label timing.")
            video_text_overlays = exercise.get("video_text_overlays", [])
            if not isinstance(video_text_overlays, list) or any(
                not _is_valid_video_text_overlay(overlay)
                for overlay in video_text_overlays
            ):
                raise ValueError("The exercise contains invalid video text.")
            label_intro_duration = exercise.get(
                "label_intro_duration_seconds",
                LABEL_INTRO_DURATION_SECONDS,
            )
            if (
                isinstance(label_intro_duration, bool)
                or not isinstance(label_intro_duration, (int, float))
                or not math.isfinite(label_intro_duration)
                or label_intro_duration <= 0
            ):
                raise ValueError("The exercise contains an invalid label intro duration.")
            label_intro_delay_applied = exercise.get(
                "label_intro_delay_applied",
                False,
            )
            if not isinstance(label_intro_delay_applied, bool):
                raise ValueError("The exercise contains an invalid label intro delay setting.")
            gif_selected_quadrants = exercise.get("gif_selected_quadrants")
            if gif_selected_quadrants is not None:
                if not isinstance(gif_selected_quadrants, list):
                    raise ValueError("The exercise contains an invalid GIF area.")
                try:
                    _gif_court_crop_bounds(gif_selected_quadrants)
                except (TypeError, ValueError) as error:
                    raise ValueError("The exercise contains an invalid GIF area.") from error
                selected_gif_quadrants = set(gif_selected_quadrants)
                gif_selected_quadrants = tuple(
                    quadrant
                    for quadrant in GIF_COURT_QUADRANTS
                    if quadrant in selected_gif_quadrants
                )
            pause_intervals = exercise.get("pause_intervals", [])
            if not isinstance(pause_intervals, list) or any(
                not isinstance(pause, dict)
                or isinstance(pause.get("frame"), bool)
                or not isinstance(pause.get("frame"), int)
                or pause["frame"] < 1
                or isinstance(pause.get("duration_seconds"), bool)
                or not isinstance(pause.get("duration_seconds"), (int, float))
                or not math.isfinite(pause["duration_seconds"])
                or pause["duration_seconds"] <= 0
                for pause in pause_intervals
            ):
                raise ValueError("The exercise contains invalid pause timing.")
            required_move_fields = ("order", "type", "player", "start_frame", "end_frame", "points")
            if any(
                not isinstance(move, dict)
                or any(field not in move for field in required_move_fields)
                for move in moves
            ):
                raise ValueError("The exercise contains an invalid movement.")
            if any(
                "direct_pass" in move and not isinstance(move["direct_pass"], bool)
                for move in moves
            ):
                raise ValueError("The exercise contains an invalid direct-pass setting.")
            if any(
                "flip_pass" in move
                and (
                    not isinstance(move["flip_pass"], bool)
                    or (move["flip_pass"] and move["type"] != "PASS")
                )
                for move in moves
            ):
                raise ValueError("The exercise contains an invalid flip-pass setting.")
            if any(
                "transfer_ball" in move
                and (
                    not isinstance(move["transfer_ball"], bool)
                    or move["type"] != "STEAL"
                )
                for move in moves
            ):
                raise ValueError("The exercise contains an invalid ball-transfer setting.")
            if any(
                move["type"] == BALL_TO_SPACE
                and (
                    not isinstance(move.get("ball_id"), str)
                    or not move["ball_id"]
                )
                for move in moves
            ):
                raise ValueError("The exercise contains an invalid ball-to-space movement.")
            if any(
                move["type"] == "ROTATE"
                and (
                    not isinstance(move.get("start_facing_degrees"), (int, float))
                    or not isinstance(move.get("rotation_delta_degrees"), (int, float))
                )
                for move in moves
            ):
                raise ValueError("The exercise contains invalid rotation data.")
            if any(
                move.get("type") == "STEAL"
                and (
                    not isinstance(move.get("target_player"), str)
                    or not move["target_player"]
                    or move["target_player"] == move.get("player")
                )
                for move in moves
            ):
                raise ValueError("The exercise contains an invalid ball-steal target.")
            if (
                "show_movement_numbers" in exercise
                and not isinstance(exercise["show_movement_numbers"], bool)
            ):
                raise ValueError("The exercise contains an invalid movement-number setting.")
            if any(not isinstance(player, dict) or "id" not in player for player in players):
                raise ValueError("The exercise contains an invalid player.")
            player_ids = {player["id"] for player in players}
            if any(
                move.get("type") == "STEAL"
                and move.get("target_player") not in player_ids
                for move in moves
            ):
                raise ValueError("A ball-steal movement refers to a missing player.")
            if any(
                not isinstance(queue, dict)
                or "id" not in queue
                or (
                    "player_count" in queue
                    and (
                        isinstance(queue["player_count"], bool)
                        or not isinstance(queue["player_count"], int)
                        or queue["player_count"] not in (1, 3)
                    )
                )
                for queue in queues
            ):
                raise ValueError("The exercise contains an invalid queue.")
            if any(
                not isinstance(item, dict)
                or any(field not in item for field in ("id", "type", "x", "y"))
                or item["type"] not in ("CONE", "BALL", "BALL_PILE", "SMALL_GOAL")
                for item in equipment
            ):
                raise ValueError("The exercise contains invalid equipment.")
            upgrade_exercise_timeline(exercise)
            moves = exercise["movements"]
            players = exercise["players"]
            balls = exercise.get("balls")
            if balls is None:
                balls = infer_ball_assignments(moves)
            player_ids = {player["id"] for player in players}
            if any(
                not isinstance(ball, dict)
                or any(field not in ball for field in ("id", "player"))
                or not isinstance(ball.get("id"), str)
                or not ball["id"]
                or (
                    ball["player"] is not None
                    and ball["player"] not in player_ids
                )
                or (
                    ball["player"] is None
                    and (
                        not isinstance(ball.get("position"), (list, tuple))
                        or len(ball["position"]) != 2
                        or any(
                            isinstance(value, bool)
                            or not isinstance(value, (int, float))
                            or not math.isfinite(value)
                            for value in ball["position"]
                        )
                    )
                )
                or not isinstance(ball.get("start_frame", 1), (int, float))
                for ball in balls
            ):
                raise ValueError("The exercise contains an invalid ball record.")
            ball_ids = {ball["id"] for ball in balls}
            if len(ball_ids) != len(balls):
                raise ValueError("The exercise contains duplicate ball IDs.")
            if any(
                move.get("type") == BALL_PICKUP
                and (
                    not isinstance(move.get("ball_id"), str)
                    or move["ball_id"] not in ball_ids
                    or not isinstance(move.get("player"), str)
                    or move["player"] not in player_ids
                )
                for move in moves
            ):
                raise ValueError("A loose-ball assignment refers to an invalid player or ball.")
            if not label_intro_delay_applied:
                delay_frames = max(
                    0,
                    round(label_intro_duration * FRAME_RATE) - 1,
                )
                _shift_exercise_activity({
                    "players": players,
                    "movements": moves,
                    "balls": balls,
                    "label_intervals": label_intervals,
                    "video_text_overlays": video_text_overlays,
                    "pause_intervals": pause_intervals,
                }, delay_frames)
                exercise["label_intro_delay_applied"] = True
        except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as error:
            messagebox.showerror(APP_TITLE, f"Could not load the exercise:\n{error}")
            return

        self._record_undo()
        self.players = players
        self.queues = queues
        self.equipment = equipment
        self.selected_equipment_id = None
        self._pending_video_text = None
        self.balls = balls
        self.moves = moves
        self.label_intervals = label_intervals
        self.video_text_overlays = video_text_overlays
        self.label_intro_duration_seconds = label_intro_duration
        self.label_intro_delay_applied = True
        self.pause_intervals = pause_intervals
        if "video_playback_speed" in exercise:
            target_video_speed = float(exercise_video_speed) * 100.0
        else:
            try:
                target_video_speed = float(self.video_playback_speed_var.get())
            except (tk.TclError, TypeError, ValueError):
                target_video_speed = 60.0
            if not math.isfinite(target_video_speed) or not 10 <= target_video_speed <= 100:
                target_video_speed = 60.0
        self._timeline_video_speed = float(exercise_video_speed) * 100.0
        self.video_playback_speed_var.set(f"{target_video_speed:g}")
        self._add_initial_pass_lead_in()
        self._rescale_timeline_for_video_speed(
            target_video_speed,
            record_undo=False,
        )
        self.flip_pass_var.set(False)
        self.show_movement_numbers_var.set(
            exercise.get("show_movement_numbers", True)
        )
        self.exercise_name_var.set(exercise.get("exercise_name", "Floorball exercise"))
        self.exercise_completed = exercise.get("exercise_completed", False) is True
        self.gif_selected_quadrants = gif_selected_quadrants
        self.exercise_name_swedish_var.set(
            exercise.get("exercise_name_swedish", "")
        )
        self.exercise_name_english_var.set(
            exercise.get("exercise_name_english", "")
        )
        self.firestore_exercise_id_var.set(
            exercise.get("firestore_exercise_id", "")
        )
        self.exercise_video_paths = {
            "swedish": _resolve_video_path(
                exercise.get("video_path_swedish", "")
            ),
            "english": _resolve_video_path(
                exercise.get("video_path_english", "")
            ),
        }
        self.goal_placement_var.set(
            GOAL_PLACEMENT_VALUES[exercise.get("goal_placement", "none")]
        )
        goal_positions = exercise.get("goal_positions")
        self.goal_positions = deepcopy(GOAL_SKETCH_POSITIONS)
        if isinstance(goal_positions, dict):
            for side in GOAL_SKETCH_POSITIONS:
                position = goal_positions.get(side)
                if isinstance(position, (list, tuple)) and len(position) == 2:
                    try:
                        x, y = float(position[0]), float(position[1])
                    except (TypeError, ValueError):
                        continue
                    if math.isfinite(x) and math.isfinite(y):
                        self.goal_positions[side] = (
                            max(0.0, min(1.0, x)),
                            max(0.0, min(1.0, y)),
                        )
        self.goal_rotations = {
            side: float(goal_rotations.get(side, 0.0))
            for side in ("left", "right")
        }
        self.selected_goal = None
        self._update_goal_rotation_controls()
        legacy_voice_audio = exercise.get("voice_audio", "")
        self.voice_audio_swedish_var.set(
            _portable_audio_path(
                _resolve_audio_path(
                    exercise.get("voice_audio_swedish", legacy_voice_audio)
                )
            )
        )
        self.voice_audio_english_var.set(
            _portable_audio_path(
                _resolve_audio_path(
                    exercise.get("voice_audio_english", legacy_voice_audio)
                )
            )
        )
        self.voice_intro_var.set(exercise.get("voice_intro", ""))
        self._set_voice_audio_text_source(
            exercise.get("voice_audio_text_source", "")
        )
        self.voice_audio_text_english = exercise.get("voice_audio_text_english", "")
        self.voice_intro_text_source = exercise.get("voice_intro_text_source", "")
        self.voice_intro_text_english = exercise.get("voice_intro_text_english", "")
        self.music_audio_var.set(
            exercise.get("music_audio", str(DEFAULT_MUSIC) if DEFAULT_MUSIC.is_file() else "")
        )
        self.next_equipment = max(
            (
                int(item["id"][1:])
                for item in equipment
                if isinstance(item.get("id"), str) and item["id"].startswith("E")
                and item["id"][1:].isdigit()
            ),
            default=0,
        ) + 1
        self.next_ball = max(
            (
                int(ball["id"][4:])
                for ball in balls
                if isinstance(ball.get("id"), str)
                and ball["id"].startswith("Ball")
                and ball["id"][4:].isdigit()
            ),
            default=0,
        ) + 1
        self.next_player = {
            team: max(
                (
                    int(player["number"])
                    for player in players
                    if player.get("team") == team
                    and player.get("role") not in ("coach", "goalkeeper")
                    and player.get("numbered", True)
                ),
                default=0,
            ) + 1
            for team in ("R", "B", "Y")
        }
        self.next_unnumbered = {
            team: max(
                (
                    int(player["id"][2:])
                    for player in players
                    if player.get("team") == team
                    and player.get("numbered", True) is False
                    and isinstance(player.get("id"), str)
                    and player["id"].startswith(team + "U")
                    and player["id"][2:].isdigit()
                ),
                default=0,
            ) + 1
            for team in PLAYER_TEAM_NAMES
        }
        self.next_goalkeeper = {
            team: max(
                (
                    int(player["number"])
                    for player in players
                    if player.get("team") == team and player.get("role") == "goalkeeper"
                ),
                default=0,
            ) + 1
            for team in ("R", "B")
        }
        self.next_coach = max(
            (int(player["number"]) for player in players if player.get("role") == "coach"),
            default=0,
        ) + 1
        self.next_queue = {
            team: max(
                (
                    int(queue["number"])
                    for queue in queues
                    if queue.get("team") == team
                ),
                default=0,
            ) + 1
            for team in ("R", "B")
        }
        self.order_var.set(max((int(move["order"]) for move in moves), default=0) + 1)
        self.frame_var.set(1)
        self.selected_timeline_move = None
        self.selected_timeline_moves = []
        self.selected_queue = None
        self.selected_timeline_text_overlay = None
        self.selected_timeline_pause = None
        self._refresh_players()
        self._frame_changed()
        self._loaded_exercise_json_path = path
        self._latest_render_firestore_id = self.firestore_exercise_id_var.get().strip()
        self._update_firebase_upload_menu_state()
        self._mark_exercise_saved()
        exercise_source = path.name if path is not None else source_label
        self.status_var.set(f"Loaded exercise from {exercise_source}.")

    def _download_firestore_exercise_voice_files(
        self,
        exercise_data,
        source_label,
    ):
        self.status_var.set("Downloading voice files from Firebase...")

        def worker():
            try:
                downloaded_exercise = download_voice_files(
                    exercise_data,
                    VOICE_OUTPUT_DIRECTORY,
                    FIREBASE_STORAGE_BUCKET,
                )
                downloaded_exercise.pop("voice_storage_urls", None)
                downloaded_exercise.pop("voice_storage_content_types", None)
                error = None
            except (OSError, RuntimeError, ValueError) as exception:
                downloaded_exercise = None
                error = str(exception)
            self._schedule_update_callback(
                self._firestore_exercise_voice_files_downloaded,
                downloaded_exercise,
                source_label,
                error,
            )

        threading.Thread(target=worker, daemon=True).start()

    def _firestore_exercise_voice_files_downloaded(
        self,
        exercise_data,
        source_label,
        error,
    ):
        if error is not None:
            self.status_var.set("Could not download the exercise voice files.")
            messagebox.showerror(
                APP_TITLE,
                f"Could not download voice files from Firebase:\n{error}",
                parent=self.root,
            )
            return
        self._load_exercise(
            exercise_data=exercise_data,
            source_label=source_label,
        )

    @staticmethod
    def _find_blender_executable():
        executable = shutil.which("blender")
        if executable:
            return Path(executable)
        program_files = Path(os.environ.get("PROGRAMFILES", r"C:\Program Files"))
        candidates = sorted(
            (program_files / "Blender Foundation").glob("Blender*/blender.exe"),
            reverse=True,
        )
        return candidates[0] if candidates else None

    @staticmethod
    def _remove_working_blend_file(path):
        if path is None:
            return
        try:
            Path(path).unlink()
        except FileNotFoundError:
            pass

    def _show_gif_area_dialog(
        self,
        on_select=None,
        preview_exercise_path=None,
        initial_selected_quadrants=None,
    ):
        preview_exercise = None
        if preview_exercise_path is not None:
            try:
                with open(preview_exercise_path, "r", encoding="utf-8") as exercise_file:
                    preview_exercise = json.load(exercise_file)
                if (
                    not isinstance(preview_exercise, dict)
                    or preview_exercise.get("format") != "floorball-exercise"
                    or not isinstance(preview_exercise.get("players"), list)
                    or not isinstance(preview_exercise.get("movements"), list)
                    or not isinstance(preview_exercise.get("queues", []), list)
                    or not isinstance(preview_exercise.get("equipment", []), list)
                    or preview_exercise.get("goal_placement", "none")
                    not in GOAL_PLACEMENT_VALUES
                ):
                    raise ValueError("The selected file is not a valid exercise sketch.")
                balls = preview_exercise.get("balls")
                if balls is not None and not isinstance(balls, list):
                    raise ValueError("The selected exercise has invalid ball data.")
                video_speed = preview_exercise.get("video_playback_speed", 1.0)
                if (
                    isinstance(video_speed, bool)
                    or not isinstance(video_speed, (int, float))
                    or not math.isfinite(video_speed)
                    or not 0.1 <= video_speed <= 1.0
                ):
                    raise ValueError("The selected exercise has an invalid video speed.")
                if (
                    "show_movement_numbers" in preview_exercise
                    and not isinstance(preview_exercise["show_movement_numbers"], bool)
                ):
                    raise ValueError(
                        "The selected exercise has an invalid movement-number setting."
                    )
                upgrade_exercise_timeline(preview_exercise)
                if balls is None:
                    preview_exercise["balls"] = infer_ball_assignments(
                        preview_exercise["movements"]
                    )
            except (
                OSError,
                UnicodeError,
                json.JSONDecodeError,
                KeyError,
                TypeError,
                ValueError,
            ) as error:
                messagebox.showerror(
                    APP_TITLE,
                    f"Could not preview the selected exercise:\n{error}",
                    parent=self.root,
                )
                return

        dialog = tk.Toplevel(self.root)
        dialog.title("Select GIF area" if on_select else "Create overview GIF")
        dialog.transient(self.root)
        dialog.geometry("760x520")
        dialog.minsize(600, 440)

        content = ttk.Frame(dialog, padding=12)
        content.pack(fill="both", expand=True)
        ttk.Label(
            content,
            text=(
                (
                    f"Previewing {preview_exercise.get('exercise_name') or Path(preview_exercise_path).stem}. "
                    if preview_exercise is not None
                    else ""
                )
                + "Click quadrants to include or exclude them. "
                "The GIF uses the rectangle around the selected quadrants."
            ),
            wraplength=700,
        ).pack(anchor="w", pady=(0, 8))

        if initial_selected_quadrants is None and on_select is None:
            initial_selected_quadrants = getattr(
                self,
                "gif_selected_quadrants",
                None,
            )
        if initial_selected_quadrants is None:
            selected_quadrants = set(GIF_COURT_QUADRANTS)
        else:
            _gif_court_crop_bounds(initial_selected_quadrants)
            selected_quadrants = set(initial_selected_quadrants)
        court_bounds = {"value": (0, 0, 0, 0)}
        preview_background_photo = {"image": None}
        preview = tk.Canvas(
            content,
            height=360,
            background="#20242b",
            highlightthickness=0,
        )
        preview.pack(fill="both", expand=True)

        preview_state = copy(self)
        preview_state.canvas = preview
        preview_state.background_photo = None
        preview_state.background_size = None
        preview_state.view_zoom = 1.0
        preview_state.view_pan_x = 0.0
        preview_state.view_pan_y = 0.0
        preview_state.current_stroke = []
        preview_state.selected_player = None
        preview_state.selected_queue = None
        preview_state.selected_timeline_move = None
        preview_state.selected_timeline_moves = []
        if preview_exercise is not None:
            preview_state.players = preview_exercise["players"]
            preview_state.queues = preview_exercise.get("queues", [])
            preview_state.equipment = preview_exercise.get("equipment", [])
            preview_state.balls = preview_exercise["balls"]
            preview_state.moves = preview_exercise["movements"]
            preview_state.video_text_overlays = preview_exercise.get(
                "video_text_overlays",
                [],
            )
            preview_state.goal_placement_var = tk.StringVar(
                master=dialog,
                value=GOAL_PLACEMENT_VALUES[
                    preview_exercise.get("goal_placement", "none")
                ],
            )
            preview_state.show_movement_numbers_var = tk.BooleanVar(
                master=dialog,
                value=preview_exercise.get("show_movement_numbers", True),
            )
            preview_state.frame_var = tk.StringVar(master=dialog, value="1")
            preview_state.current_move_type = tk.StringVar(
                master=dialog,
                value="RUN",
            )
            preview_state.path_style = tk.StringVar(
                master=dialog,
                value="Smooth",
            )
            preview_state.label_intro_delay_applied = preview_exercise.get(
                "label_intro_delay_applied",
                False,
            )
            preview_state.label_intro_duration_seconds = preview_exercise.get(
                "label_intro_duration_seconds",
                LABEL_INTRO_DURATION_SECONDS,
            )
            preview_state._timeline_video_speed = (
                float(preview_exercise.get("video_playback_speed", 1.0)) * 100.0
            )

        def draw_sketch_preview():
            preview_state.background_size = None
            preview_state._draw()
            preview_background_photo["image"] = preview_state.background_photo
            return preview_state._zoomed_canvas_rect()

        def draw_preview(_event=None):
            x0, y0, x1, y1 = draw_sketch_preview()
            court_width = x1 - x0
            court_height = y1 - y0
            court_bounds["value"] = (x0, y0, x1, y1)

            for quadrant in GIF_COURT_QUADRANTS:
                left, top, right, bottom = _image_region_bounds({
                    "court_region": "quarter",
                    "court_quadrant": quadrant,
                })
                selected = quadrant in selected_quadrants
                quadrant_x0 = x0 + left * court_width
                quadrant_y0 = y0 + top * court_height
                quadrant_x1 = x0 + right * court_width
                quadrant_y1 = y0 + bottom * court_height
                preview.create_rectangle(
                    quadrant_x0,
                    quadrant_y0,
                    quadrant_x1,
                    quadrant_y1,
                    fill="",
                    outline="#ffe873" if selected else "#8993a1",
                    width=3 if selected else 2,
                )
                quadrant_label = quadrant.replace("_", " ").title()
                preview.create_text(
                    quadrant_x0 + 8,
                    quadrant_y0 + 8,
                    anchor="nw",
                    text=f"{quadrant_label} {'ON' if selected else 'OFF'}",
                    fill="#ffe873" if selected else "#f2f4f8",
                    font=("Segoe UI", 8, "bold"),
                )

        def toggle_quadrant(event):
            x0, y0, x1, y1 = court_bounds["value"]
            if not (x0 <= event.x <= x1 and y0 <= event.y <= y1):
                return
            horizontal = "left" if event.x < (x0 + x1) / 2 else "right"
            vertical = "top" if event.y < (y0 + y1) / 2 else "bottom"
            quadrant = f"{vertical}_{horizontal}"
            if quadrant in selected_quadrants:
                selected_quadrants.remove(quadrant)
            else:
                selected_quadrants.add(quadrant)
            create_button.configure(
                state="normal" if selected_quadrants else "disabled"
            )
            draw_preview()

        preview.bind("<Configure>", draw_preview)
        preview.bind("<Button-1>", toggle_quadrant)

        buttons = ttk.Frame(content)
        buttons.pack(fill="x", pady=(8, 0))
        ttk.Button(
            buttons,
            text="Cancel",
            command=dialog.destroy,
        ).pack(side="right")

        def create_gif():
            if not selected_quadrants:
                return
            selected = tuple(
                quadrant
                for quadrant in GIF_COURT_QUADRANTS
                if quadrant in selected_quadrants
            )
            if on_select is not None:
                dialog.destroy()
                on_select(selected)
            else:
                try:
                    self._set_current_gif_area(selected)
                except (
                    OSError,
                    UnicodeError,
                    json.JSONDecodeError,
                    TypeError,
                    ValueError,
                ) as error:
                    messagebox.showerror(
                        APP_TITLE,
                        f"Could not save the selected GIF area:\n{error}",
                        parent=self.root,
                    )
                    return
                dialog.destroy()
                self._launch_blender(
                    render_mode="gif",
                    gif_selected_quadrants=selected,
                )

        create_button = ttk.Button(
            buttons,
            text="Use selected area" if on_select else "Create GIF",
            command=create_gif,
        )
        create_button.pack(side="right", padx=(0, 6))
        dialog.bind("<Return>", lambda _event: create_gif())
        dialog.grab_set()
        draw_preview()

    def _launch_blender(
        self,
        render_mode=None,
        image_movement_selection=None,
        fast_preview=False,
        queue_item=None,
        gif_selected_quadrants=None,
    ):
        if queue_item is None and not self.players and not self.queues:
            messagebox.showwarning(APP_TITLE, "Place at least one player or queue before launching Blender.")
            return
        if (
            render_mode in ("video", "gif")
            and self._rendering_video
            and queue_item is None
        ):
            messagebox.showinfo(APP_TITLE, "An exercise render is already running.")
            return
        exercise_name = (
            queue_item["name"]
            if queue_item is not None
            else self.exercise_name_var.get().strip()
        )
        exercise_name_swedish = (
            queue_item["name_swedish"]
            if queue_item is not None
            else self.exercise_name_swedish_var.get().strip() or exercise_name
        )
        if render_mode == "video" and not exercise_name:
            messagebox.showwarning(APP_TITLE, "Enter an exercise name before creating the video.")
            return
        video_speed_percent = (
            queue_item["video_speed_percent"]
            if queue_item is not None
            else 60.0
        )
        audio_paths = (
            {
                key: queue_item[key]
                for key in (
                    "voice_intro",
                    "voice_audio_swedish",
                    "voice_audio_english",
                    "music_audio",
                )
            }
            if queue_item is not None
            else {
                "voice_intro": _resolve_audio_path(
                    self.voice_intro_var.get().strip()
                ),
                "voice_audio_swedish": _resolve_audio_path(
                    self.voice_audio_swedish_var.get().strip()
                ),
                "voice_audio_english": _resolve_audio_path(
                    self.voice_audio_english_var.get().strip()
                ),
                "music_audio": _resolve_audio_path(
                    self.music_audio_var.get().strip()
                ),
            }
        )
        if render_mode == "video":
            if queue_item is None:
                try:
                    video_speed_percent = float(self.video_playback_speed_var.get())
                except (TypeError, ValueError, tk.TclError):
                    messagebox.showerror(APP_TITLE, "Video speed must be a number from 10 to 100%.")
                    return
            if not math.isfinite(video_speed_percent) or not 10 <= video_speed_percent <= 100:
                messagebox.showerror(APP_TITLE, "Video speed must be a number from 10 to 100%.")
                return
            if not audio_paths["music_audio"]:
                messagebox.showerror(
                    APP_TITLE,
                    "Select a music file to play when there is no voice-over and after the voice-over ends.",
                )
                return
            for label, variable in (
                ("Intro voice-over", audio_paths["voice_intro"]),
                ("Swedish voice-over", audio_paths["voice_audio_swedish"]),
                ("English voice-over", audio_paths["voice_audio_english"]),
                ("Music", audio_paths["music_audio"]),
            ):
                selected_path = variable
                if selected_path and not Path(selected_path).is_file():
                    messagebox.showerror(
                        APP_TITLE,
                        f"{label} file does not exist:\n{selected_path}",
                    )
                    return
            try:
                import moviepy
            except ImportError:
                messagebox.showerror(
                    APP_TITLE,
                    "MoviePy is required to create the complete video.\n"
                    "Install the project dependencies with: python -m pip install -r requirements.txt",
                )
                return
        blend_path = BLENDER_TEMPLATE
        if not blend_path.is_file():
            messagebox.showerror(
                APP_TITLE,
                f"Could not find the Blender template:\n{blend_path}\n\n"
                "Place template.blend beside floorball_sketch.py.",
            )
            return
        script_path = RESOURCE_DIRECTORY / "apply_sketch_in_blender.py"
        if not script_path.is_file():
            messagebox.showerror(APP_TITLE, f"Could not find the Blender import script:\n{script_path}")
            return

        blender_executable = (
            self._video_queue_blender
            if queue_item is not None
            else self._find_blender_executable()
        )
        if blender_executable is None:
            selected_executable = filedialog.askopenfilename(
                title="Locate Blender",
                filetypes=(("Blender executable", "blender.exe"),),
            )
            if not selected_executable:
                return
            blender_executable = Path(selected_executable)

        safe_name = "".join(
            character if character.isalnum() or character in "-_ " else "_"
            for character in (exercise_name or "exercise")
        ).strip().replace(" ", "_") or "exercise"
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        working_directory = (
            RENDER_OUTPUT_DIRECTORY if render_mode else BLENDER_SESSION_DIRECTORY
        ) / f"{safe_name}_{timestamp}"
        working_blend_name = (
            f"{blend_path.stem}_{safe_name}_{timestamp}{blend_path.suffix}"
        )
        working_blend_path = (
            working_directory / working_blend_name
            if IS_FROZEN
            else blend_path.with_name(working_blend_name)
        )
        exercise_path = working_directory / "floorball_exercise.json"
        video_json_target_path = None
        video_firestore_id = ""
        if render_mode == "video":
            video_firestore_id = (
                queue_item.get("firestore_exercise_id", "")
                if queue_item is not None
                else getattr(
                    getattr(self, "firestore_exercise_id_var", None),
                    "get",
                    lambda: "",
                )().strip()
            )
            video_json_target_path = (
                queue_item["path"]
                if queue_item is not None
                else getattr(self, "_loaded_exercise_json_path", None) or exercise_path
            )
        elif render_mode is None:
            self._custom_blender_session = None
            video_json_target_path = (
                getattr(self, "_loaded_exercise_json_path", None)
                or exercise_path
            )
            video_firestore_id = getattr(
                getattr(self, "firestore_exercise_id_var", None),
                "get",
                lambda: "",
            )().strip()

        if render_mode == "video" and queue_item is None:
            self._rescale_timeline_for_video_speed(video_speed_percent)

        try:
            working_directory.mkdir(parents=True, exist_ok=False)
            shutil.copy2(blend_path, working_blend_path)
            initial_blend_mtime_ns = working_blend_path.stat().st_mtime_ns
            if queue_item is None:
                self._write_exercise(
                    exercise_path,
                    image_movement_selection=(
                        image_movement_selection if render_mode == "images" else None
                    ),
                )
            else:
                shutil.copy2(queue_item["path"], exercise_path)
        except OSError as error:
            cleanup_error = ""
            try:
                self._remove_working_blend_file(working_blend_path)
            except OSError as remove_error:
                cleanup_error = f"\nCould not remove the temporary Blender file:\n{remove_error}"
            messagebox.showerror(
                APP_TITLE,
                f"Could not prepare the Blender working copy:\n{error}{cleanup_error}",
            )
            return
        try:
            command = [str(blender_executable)]
            if render_mode in ("video", "images", "gif") and not fast_preview:
                command.append("--background")
            command.extend([str(working_blend_path), "--python", str(script_path)])
            if render_mode:
                render_directory = working_directory
                command.extend(["--", "--render-mode", render_mode, str(render_directory)])
                if render_mode == "video":
                    command.extend(["--video-speed", str(video_speed_percent / 100)])
                    if fast_preview:
                        command.append("--fast-preview")
            render_log_path = (
                working_directory / "blender_render.log"
                if render_mode is not None
                else None
            )
            if render_log_path is None:
                process = subprocess.Popen(
                    command,
                    cwd=str(working_directory),
                )
            else:
                with render_log_path.open("wb") as log_file:
                    process = subprocess.Popen(
                        command,
                        cwd=str(working_directory),
                        stdout=log_file,
                        stderr=subprocess.STDOUT,
                    )
        except OSError as error:
            cleanup_error = ""
            try:
                self._remove_working_blend_file(working_blend_path)
            except OSError as remove_error:
                cleanup_error = f"\nCould not remove the temporary Blender file:\n{remove_error}"
            messagebox.showerror(
                APP_TITLE,
                f"Could not start Blender:\n{error}{cleanup_error}",
            )
            return
        if render_log_path is not None:
            self._start_render_log(
                render_log_path,
                f"Started {render_mode} render for {exercise_name}.",
            )
        if render_mode == "video":
            self._rendering_video = True
            self.render_menu.entryconfigure("Create exercise video", state="disabled")
            self.render_menu.entryconfigure("Create quick preview", state="disabled")
            self.render_menu.entryconfigure("Create overview GIF", state="disabled")
            self.render_menu.entryconfigure("Queue saved exercise videos...", state="disabled")
            self.custom_menu.entryconfigure(
                "Render saved Blender file...",
                state="disabled",
            )
            render_description = "quick preview" if fast_preview else "camera videos"
            self.status_var.set(
                f"Rendering video {self._video_render_queue_index + 1}/"
                f"{len(self._video_render_queue)}: {exercise_name}"
                if queue_item is not None
                else f"Rendering {render_description} in {render_directory}"
            )
            threading.Thread(
                target=self._finish_video_render,
                args=(
                    process,
                    render_directory,
                    exercise_name,
                    exercise_name_swedish,
                    audio_paths["voice_intro"],
                    audio_paths["voice_audio_swedish"],
                    audio_paths["voice_audio_english"],
                    audio_paths["music_audio"],
                    deepcopy(
                        queue_item["pause_intervals"]
                        if queue_item is not None
                        else self.pause_intervals
                    ),
                    fast_preview,
                    queue_item,
                    working_blend_path,
                    video_json_target_path,
                    exercise_path,
                    video_firestore_id,
                ),
                daemon=True,
            ).start()
        elif render_mode == "gif":
            self._rendering_video = True
            for label in (
                "Create exercise video",
                "Create quick preview",
                "Create overview GIF",
                "Queue saved exercise videos...",
            ):
                self.render_menu.entryconfigure(label, state="disabled")
            self.custom_menu.entryconfigure(
                "Render saved Blender file...",
                state="disabled",
            )
            gif_path = render_directory / f"{safe_name}_overview.gif"
            self.status_var.set(f"Rendering overview GIF in {render_directory}")
            threading.Thread(
                target=self._finish_gif_render,
                args=(
                    process,
                    render_directory,
                    gif_path,
                    working_blend_path,
                    gif_selected_quadrants,
                    queue_item,
                ),
                daemon=True,
            ).start()
        elif render_mode == "images":
            image_count = len(image_movement_selection or [None])
            output_paths = tuple(
                render_directory / (
                    f"image_{image_index}_{view_name}.png"
                    if image_count > 1
                    else f"{view_name}.png"
                )
                for image_index in range(1, image_count + 1)
                for view_name in ("overview", "perspective")
            )
            self.status_var.set(
                f"Generating {image_count} image set(s) in {render_directory}"
            )
            threading.Thread(
                target=self._finish_generated_images,
                args=(
                    process,
                    output_paths,
                    working_blend_path,
                    image_movement_selection,
                ),
                daemon=True,
            ).start()
        elif render_mode in ("top", "perspective"):
            output_path = render_directory / f"{render_mode}_view.mp4"
            render_label = f"{render_mode} view video"
            self.status_var.set(f"Rendering {render_label}: {output_path}")
            threading.Thread(
                target=self._finish_view_render,
                args=(process, render_label, output_path, working_blend_path),
                daemon=True,
            ).start()
        else:
            self._custom_blender_session = {
                "working_directory": working_directory,
                "working_blend_path": working_blend_path,
                "initial_blend_mtime_ns": initial_blend_mtime_ns,
                "render_directory": working_directory / "custom_render",
                "blender_executable": blender_executable,
                "script_path": script_path,
                "exercise_name": exercise_name or "Floorball exercise",
                "exercise_name_swedish": (
                    exercise_name_swedish
                    or exercise_name
                    or "Floorball exercise"
                ),
                "voice_intro": audio_paths["voice_intro"],
                "voice_audio_swedish": audio_paths["voice_audio_swedish"],
                "voice_audio_english": audio_paths["voice_audio_english"],
                "music_audio": audio_paths["music_audio"],
                "pause_intervals": deepcopy(
                    getattr(self, "pause_intervals", [])
                ),
                "video_json_target_path": video_json_target_path,
                "video_firestore_id": video_firestore_id,
            }
            self.status_var.set(
                f"Opened a working copy in Blender: {working_blend_path}"
            )

    def _finish_generated_images(
        self,
        process,
        output_paths,
        working_blend_path,
        image_movement_selection=None,
    ):
        try:
            try:
                return_code = process.wait()
            finally:
                self._remove_working_blend_file(working_blend_path)
            if return_code:
                raise RuntimeError(f"Blender exited with code {return_code}.")
            missing = [path for path in output_paths if not path.is_file()]
            if missing:
                raise FileNotFoundError(
                    "Blender did not create the expected images: "
                    + ", ".join(str(path) for path in missing)
                )
            for output_index, output_path in enumerate(output_paths):
                if image_movement_selection:
                    selection_index = output_index // 2
                    if (
                        output_index % 2 == 0
                        and selection_index < len(image_movement_selection)
                        and image_movement_selection[selection_index] is not None
                    ):
                        _crop_generated_image(
                            output_path,
                            image_movement_selection[selection_index],
                        )
        except (OSError, RuntimeError, ValueError) as error:
            self.root.after(
                0,
                self._view_render_failed,
                "overview and perspective images",
                str(error),
            )
            return
        self.root.after(0, self._images_render_succeeded, output_paths)

    def _images_render_succeeded(self, output_paths):
        self._stop_render_log(
            "Images created: " + ", ".join(str(path) for path in output_paths)
        )
        self.status_var.set(
            "Created images: " + ", ".join(str(path) for path in output_paths)
        )

    def _finish_view_render(self, process, render_label, output_path, working_blend_path):
        try:
            try:
                return_code = process.wait()
            finally:
                self._remove_working_blend_file(working_blend_path)
            if return_code:
                raise RuntimeError(f"Blender exited with code {return_code}.")
            if not output_path.is_file():
                raise FileNotFoundError(f"Blender did not create the render: {output_path}")
        except (OSError, RuntimeError) as error:
            self.root.after(0, self._view_render_failed, render_label, str(error))
            return
        self.root.after(0, self._view_render_succeeded, render_label, output_path)

    def _view_render_succeeded(self, render_label, output_path):
        self._stop_render_log(f"Created {render_label}: {output_path}")
        self.status_var.set(f"Created {render_label}: {output_path}")

    def _view_render_failed(self, render_label, error):
        self._stop_render_log(f"{render_label.title()} render failed: {error}")
        self.status_var.set(f"{render_label.title()} rendering failed.")
        messagebox.showerror(
            APP_TITLE,
            f"Could not render the {render_label}:\n{error}",
        )

    def _finish_custom_blender_render(self):
        if self._rendering_video:
            messagebox.showinfo(APP_TITLE, "A video render is already running.")
            return
        session = getattr(self, "_custom_blender_session", None)
        if session is None:
            messagebox.showinfo(
                APP_TITLE,
                "Choose Open in Blender first, then save the Blender file.",
            )
            return

        blend_path = Path(session["working_blend_path"])
        if not blend_path.is_file():
            messagebox.showerror(
                APP_TITLE,
                f"The Blender file could not be found:\n{blend_path}",
            )
            return
        try:
            if blend_path.stat().st_mtime_ns <= session["initial_blend_mtime_ns"]:
                messagebox.showinfo(
                    APP_TITLE,
                    "Save the Blender file with Ctrl+S before rendering it.",
                )
                return
        except OSError as error:
            messagebox.showerror(
                APP_TITLE,
                f"Could not check the saved Blender file:\n{error}",
            )
            return

        render_directory = Path(session["render_directory"])
        log_path = render_directory / "custom_render.log"
        command = [
            str(session["blender_executable"]),
            "--background",
            str(blend_path),
            "--python",
            str(session["script_path"]),
            "--",
            "--render-custom-cameras",
            str(render_directory),
        ]
        try:
            render_directory.mkdir(parents=True, exist_ok=True)
            with log_path.open("wb") as log_file:
                process = subprocess.Popen(
                    command,
                    cwd=str(session["working_directory"]),
                    stdout=log_file,
                    stderr=subprocess.STDOUT,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
        except OSError as error:
            messagebox.showerror(
                APP_TITLE,
                f"Could not start the Blender render:\n{error}",
            )
            return

        self._start_render_log(
            log_path,
            "Started custom Blender camera render for "
            f"{session.get('exercise_name', 'custom exercise')}.",
        )
        self._rendering_video = True
        for label in (
            "Create exercise video",
            "Create quick preview",
            "Create overview GIF",
            "Queue saved exercise videos...",
        ):
            self.render_menu.entryconfigure(label, state="disabled")
        self.custom_menu.entryconfigure(
            "Render saved Blender file...",
            state="disabled",
        )
        self.status_var.set(f"Rendering saved Blender file: {blend_path}")
        threading.Thread(
            target=self._compose_custom_blender_render,
            args=(process, session),
            daemon=True,
        ).start()

    def _compose_custom_blender_render(self, process, session):
        try:
            return_code = process.wait()
            if return_code:
                raise RuntimeError(
                    f"Blender exited with code {return_code}. "
                    f"See {session['render_directory'] / 'custom_render.log'}."
                )

            render_directory = Path(session["render_directory"])
            camera_paths = (
                render_directory / "overview.mp4",
                render_directory / "action.mp4",
            )
            missing = [path for path in camera_paths if not path.is_file()]
            if missing:
                raise FileNotFoundError(
                    "Blender did not create the expected camera videos: "
                    + ", ".join(str(path) for path in missing)
                )

            self.root.after(
                0,
                self._append_render_log_message,
                "Blender camera renders finished; composing the exercise videos.",
            )
            self.root.after(
                0,
                self.status_var.set,
                f"Combining custom camera videos in {render_directory}",
            )
            output_paths = []
            for language, title, voice_audio in (
                (
                    "swedish",
                    session["exercise_name_swedish"] or session["exercise_name"],
                    session["voice_audio_swedish"],
                ),
                (
                    "english",
                    session["exercise_name"] or "Floorball exercise",
                    session["voice_audio_english"],
                ),
            ):
                self.root.after(
                    0,
                    self._append_render_log_message,
                    f"Composing {language} video.",
                )
                output_path = _compose_exercise_video(
                    render_directory,
                    title,
                    session["voice_intro"],
                    voice_audio,
                    session["music_audio"],
                    session["pause_intervals"],
                    output_language=language,
                )
                if not output_path.is_file():
                    raise FileNotFoundError(
                        f"The finished {language} custom video was not created: "
                        f"{output_path}"
                    )
                output_paths.append(output_path)

            self.root.after(
                0,
                self._video_render_succeeded,
                tuple(output_paths),
                None,
                session["video_json_target_path"],
                None,
                session["video_firestore_id"],
            )
        except Exception as error:
            self.root.after(0, self._video_render_failed, str(error))

    def _finish_gif_render(
        self,
        process,
        render_directory,
        output_path,
        working_blend_path,
        selected_quadrants=None,
        queue_item=None,
    ):
        frame_directory = Path(render_directory) / "overview_frames"
        try:
            try:
                return_code = process.wait()
            finally:
                self._remove_working_blend_file(working_blend_path)
            if return_code:
                raise RuntimeError(f"Blender exited with code {return_code}.")
            _create_overview_gif(
                frame_directory,
                output_path,
                selected_quadrants=selected_quadrants,
            )
            cleanup_error = ""
            try:
                shutil.rmtree(frame_directory)
            except OSError as error:
                cleanup_error = str(error)
        except Exception as error:
            self.root.after(0, self._gif_render_failed, str(error), queue_item)
            return
        self.root.after(
            0,
            self._gif_render_succeeded,
            output_path,
            cleanup_error,
            queue_item,
        )

    def _gif_render_succeeded(self, output_path, cleanup_error="", queue_item=None):
        self._stop_render_log(f"Overview GIF created: {output_path}")
        self._rendering_video = False
        if queue_item is not None:
            self._video_queue_gif_succeeded(output_path, queue_item)
            if cleanup_error:
                messagebox.showwarning(
                    APP_TITLE,
                    "The GIF was created, but temporary render frames could not be "
                    f"removed:\n{cleanup_error}",
                )
            return
        for label in (
            "Create exercise video",
            "Create quick preview",
            "Create overview GIF",
            "Queue saved exercise videos...",
        ):
            self.render_menu.entryconfigure(label, state="normal")
        self.custom_menu.entryconfigure(
            "Render saved Blender file...",
            state="normal",
        )
        self._update_firebase_upload_menu_state()
        self.status_var.set(f"Created overview GIF: {output_path}")
        if cleanup_error:
            messagebox.showwarning(
                APP_TITLE,
                "The GIF was created, but temporary render frames could not be "
                f"removed:\n{cleanup_error}",
            )

    def _gif_render_failed(self, error, queue_item=None):
        self._stop_render_log(f"Overview GIF rendering failed: {error}")
        self._rendering_video = False
        if queue_item is not None:
            self._video_queue_item_failed(
                queue_item,
                "Overview GIF",
                error,
                queue_item.get("video_output_paths", ()),
            )
            return
        for label in (
            "Create exercise video",
            "Create quick preview",
            "Create overview GIF",
            "Queue saved exercise videos...",
        ):
            self.render_menu.entryconfigure(label, state="normal")
        self.custom_menu.entryconfigure(
            "Render saved Blender file...",
            state="normal",
        )
        self.status_var.set("Overview GIF rendering failed.")
        messagebox.showerror(
            APP_TITLE,
            f"Could not create the overview GIF:\n{error}",
        )

    def _finish_video_render(
        self,
        process,
        render_directory,
        exercise_name,
        exercise_name_swedish,
        voice_intro,
        voice_audio_swedish,
        voice_audio_english,
        music_audio,
        pause_intervals,
        fast_preview,
        queue_item=None,
        working_blend_path=None,
        video_json_target_path=None,
        exercise_snapshot_path=None,
        video_firestore_id="",
    ):
        try:
            try:
                return_code = process.wait()
            finally:
                self._remove_working_blend_file(working_blend_path)
            if return_code:
                raise RuntimeError(f"Blender exited with code {return_code}.")
            self.root.after(
                0,
                self._append_render_log_message,
                "Blender camera renders finished; composing the exercise videos.",
            )
            self.root.after(
                0,
                self.status_var.set,
                f"Combining camera videos and audio in {render_directory}",
            )
            output_paths = []
            for language, title, voice_audio in (
                ("swedish", exercise_name_swedish, voice_audio_swedish),
                ("english", exercise_name, voice_audio_english),
            ):
                self.root.after(
                    0,
                    self._append_render_log_message,
                    f"Composing {language} video.",
                )
                output_path = _compose_exercise_video(
                    render_directory,
                    title,
                    voice_intro,
                    voice_audio,
                    music_audio,
                    pause_intervals,
                    fast_preview,
                    output_language=language,
                )
                if not output_path.is_file():
                    raise FileNotFoundError(
                        f"The finished {language} exercise video was not created: "
                        f"{output_path}"
                    )
                output_paths.append(output_path)
            if fast_preview:
                for camera_name in ("overview", "action"):
                    frame_directory = (
                        Path(render_directory) / f"viewport_{camera_name}_frames"
                    )
                    for frame_path in frame_directory.glob(f"{camera_name}*.jpg"):
                        frame_path.unlink()
                    frame_directory.rmdir()
            output_paths = tuple(output_paths)
            still_image_path = None
            if not fast_preview:
                still_image_path = Path(render_directory) / "full_exercise.png"
                if not still_image_path.is_file():
                    raise FileNotFoundError(
                        f"The complete exercise image was not created: {still_image_path}"
                    )
            completion_log = (
                "Exercise videos completed: "
                + ", ".join(str(path) for path in output_paths)
            )
            if still_image_path is not None:
                completion_log += f"; overview image: {still_image_path}"
            print(completion_log, flush=True)
        except Exception as error:
            self.root.after(
                0,
                self._video_render_failed,
                str(error),
                queue_item,
            )
            return
        if queue_item is not None:
            self.root.after(
                0,
                self._video_queue_item_succeeded,
                output_paths,
                still_image_path,
                queue_item,
            )
        else:
            callback_args = (
                output_paths,
                still_image_path,
            )
            if video_json_target_path is not None:
                callback_args += (
                    video_json_target_path,
                    exercise_snapshot_path,
                    video_firestore_id,
                )
            self.root.after(
                0,
                self._video_render_succeeded,
                *callback_args,
            )

    def _video_render_succeeded(
        self,
        output_paths,
        still_image_path=None,
        video_json_target_path=None,
        exercise_snapshot_path=None,
        firestore_exercise_id="",
    ):
        self._stop_render_log(
            "Exercise videos created: " + ", ".join(str(path) for path in output_paths)
        )
        if video_json_target_path:
            self._record_rendered_video_pair(
                output_paths,
                video_json_target_path,
                exercise_snapshot_path,
                firestore_exercise_id,
            )
        self._rendering_video = False
        self.render_menu.entryconfigure("Create exercise video", state="normal")
        self.render_menu.entryconfigure("Create quick preview", state="normal")
        self.render_menu.entryconfigure("Create overview GIF", state="normal")
        self.render_menu.entryconfigure("Queue saved exercise videos...", state="normal")
        self.custom_menu.entryconfigure(
            "Render saved Blender file...",
            state="normal",
        )
        self._update_firebase_upload_menu_state()
        self.status_var.set(
            "Created complete exercise videos: "
            + ", ".join(str(path) for path in output_paths)
            + (
                f"; overview image: {still_image_path}"
                if still_image_path is not None
                else ""
            )
        )

    def _open_exercise_video(self, language):
        video_path = getattr(self, "exercise_video_paths", {}).get(language, "")
        if not video_path:
            messagebox.showwarning(
                APP_TITLE,
                f"No {language} exercise video is saved for this exercise.",
            )
            return
        path = Path(video_path)
        if not path.is_file():
            messagebox.showerror(
                APP_TITLE,
                f"The saved {language} exercise video could not be found:\n{path}",
            )
            return
        open_file = getattr(os, "startfile", None)
        if open_file is None:
            messagebox.showerror(
                APP_TITLE,
                "Opening videos from the GUI is supported on Windows.",
            )
            return
        try:
            open_file(str(path))
        except OSError as error:
            messagebox.showerror(
                APP_TITLE,
                f"Could not open the {language} exercise video:\n{error}",
            )

    def _upload_latest_exercise_videos(self):
        exercise_id = getattr(self, "_latest_render_firestore_id", "").strip()
        if not exercise_id:
            messagebox.showwarning(
                APP_TITLE,
                "Add a Firestore exercise ID before uploading videos.",
            )
            return
        video_paths = getattr(self, "exercise_video_paths", {})
        paths = {
            "swedish": video_paths.get("swedish", ""),
            "english": video_paths.get("english", ""),
        }
        missing = [
            f"{language.title()}: {path or 'no saved video path'}"
            for language, path in paths.items()
            if not path or not Path(path).is_file()
        ]
        if missing:
            messagebox.showerror(
                APP_TITLE,
                "Both rendered video files must exist before uploading:\n"
                + "\n".join(missing),
            )
            return
        if getattr(self, "_firebase_uploading", False):
            return

        self._firebase_uploading = True
        self._update_firebase_upload_menu_state()
        self.status_var.set("Uploading exercise videos to Firebase...")

        def upload():
            try:
                from firebase_video_uploader import upload_exercise_video_pair

                urls = upload_exercise_video_pair(
                    exercise_id,
                    paths["swedish"],
                    paths["english"],
                    FIREBASE_SERVICE_ACCOUNT_PATH,
                    FIREBASE_STORAGE_BUCKET,
                )
            except Exception as error:
                self.root.after(0, self._firebase_upload_failed, str(error))
                return
            self.root.after(0, self._firebase_upload_succeeded, urls)

        threading.Thread(target=upload, daemon=True).start()

    def _firebase_upload_succeeded(self, _urls):
        self._firebase_uploading = False
        self._update_firebase_upload_menu_state()
        self.status_var.set("Uploaded both videos and updated the Firestore exercise.")
        messagebox.showinfo(
            APP_TITLE,
            "Uploaded Swedish and English videos and updated the Firestore URLs.",
        )

    def _firebase_upload_failed(self, error):
        self._firebase_uploading = False
        self._update_firebase_upload_menu_state()
        self.status_var.set("Firebase video upload failed.")
        messagebox.showerror(APP_TITLE, f"Could not upload exercise videos:\n{error}")

    def _video_render_failed(self, error, queue_item=None):
        self._stop_render_log(f"Exercise video creation failed: {error}")
        if queue_item is not None:
            self._video_queue_item_failed(
                queue_item,
                "Video render",
                error,
            )
            return
        self._clear_video_render_queue()
        self.status_var.set("Exercise video creation failed.")
        messagebox.showerror(APP_TITLE, f"Could not create the exercise videos:\n{error}")


def main():
    root = tk.Tk()
    FloorballSketch(root)
    root.mainloop()


if __name__ == "__main__":
    main()
