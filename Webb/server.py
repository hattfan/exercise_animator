"""Serve the local Exercise Animator web prototype and run local Blender renders."""

import argparse
import ipaddress
import json
import math
import mimetypes
import os
import shutil
import subprocess
import sys
import threading
import uuid
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from firebase_admin import auth as firebase_auth

WEB_ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = WEB_ROOT.parent
RENDER_ROOT = PROJECT_ROOT / "renders"
BLENDER_TEMPLATE = PROJECT_ROOT / "template.blend"
BLENDER_SCRIPT = PROJECT_ROOT / "apply_sketch_in_blender.py"
MUSIC_PATH = PROJECT_ROOT / "music.mp3"
MAX_REQUEST_BYTES = 2 * 1024 * 1024
ALLOWED_QUADRANTS = {"top_left", "top_right", "bottom_left", "bottom_right"}
ALLOWED_MOVE_TYPES = {"RUN", "BACKRUN", "PASS", "DRIBBLE", "SHOT", "ROTATE", "STEAL"}
JOBS = {}
JOBS_LOCK = threading.Lock()

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from firebase_admin.exceptions import FirebaseError
from google.api_core.exceptions import GoogleAPIError
from google.auth.exceptions import GoogleAuthError

from firebase_client import (
    FIREBASE_SERVICE_ACCOUNT_PATH,
    FIREBASE_STORAGE_BUCKET,
    WEB_DRAWN_EXERCISE_COLLECTION_NAME,
    get_firebase_app,
)
from firestore_exercise_store import get_exercise, list_exercises, save_exercise


def find_blender():
    executable = shutil.which("blender")
    if executable:
        return Path(executable)

    program_files = Path(os.environ.get("PROGRAMFILES", r"C:\Program Files"))
    blender_directory = program_files / "Blender Foundation"
    if blender_directory.is_dir():
        candidates = sorted(blender_directory.glob("Blender*/blender.exe"), reverse=True)
        if candidates:
            return candidates[0]
    return None


def _is_number(value):
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def validate_exercise(exercise, *, require_players=True):
    if not isinstance(exercise, dict) or exercise.get("format") != "floorball-exercise":
        raise ValueError("JSON-filen är inte en Floorball Exercise.")
    exercise_name = exercise.get("exercise_name")
    if not isinstance(exercise_name, str):
        raise ValueError("Övningen behöver ett namn.")
    if not exercise_name.strip():
        raise ValueError("Ange ett namn innan du sparar övningen.")

    players = exercise.get("players")
    movements = exercise.get("movements")
    queues = exercise.get("queues", [])
    equipment = exercise.get("equipment", [])
    custom_goals = exercise.get("custom_goals", [])
    goal_rotations = exercise.get("goal_rotations", {})
    balls = exercise.get("balls")
    overlays = exercise.get("video_text_overlays", [])
    if not isinstance(players, list) or not isinstance(movements, list):
        raise ValueError("Övningen måste innehålla listor för spelare och rörelser.")
    if (
        not isinstance(queues, list)
        or not isinstance(equipment, list)
        or not isinstance(custom_goals, list)
        or not isinstance(overlays, list)
    ):
        raise ValueError("Övningen innehåller ogiltiga köer, mål, utrustning eller texter.")
    if not isinstance(goal_rotations, dict) or any(
        side not in ("left", "right") or not _is_number(degrees)
        for side, degrees in goal_rotations.items()
    ):
        raise ValueError("Övningen innehåller ogiltiga rotationer för standardmålen.")
    if require_players and players == [] and queues == []:
        raise ValueError("Lägg till minst en spelare eller kö före rendering.")

    player_ids = set()
    for player in players:
        if not isinstance(player, dict) or not isinstance(player.get("id"), str):
            raise ValueError("En spelare har ogiltigt ID.")
        if player["id"] in player_ids:
            raise ValueError(f"Spelar-ID förekommer flera gånger: {player['id']}.")
        player_ids.add(player["id"])
        if player.get("team") not in ("R", "B", "Y", "C"):
            raise ValueError(f"Spelaren {player['id']} har ogiltigt lag.")
        if not _is_number(player.get("x")) or not _is_number(player.get("y")):
            raise ValueError(f"Spelaren {player['id']} saknar position.")
        if not 0 <= player["x"] <= 1 or not 0 <= player["y"] <= 1:
            raise ValueError(f"Spelaren {player['id']} ligger utanför planen.")
        keyframes = player.get("keyframes", [])
        if not isinstance(keyframes, list):
            raise ValueError(f"Spelaren {player['id']} har ogiltiga nyckelrutor.")
        if any(
            not isinstance(keyframe, dict)
            or isinstance(keyframe.get("frame"), bool)
            or not isinstance(keyframe.get("frame"), int)
            or keyframe["frame"] < 1
            or not _is_number(keyframe.get("x"))
            or not _is_number(keyframe.get("y"))
            or not 0 <= keyframe["x"] <= 1
            or not 0 <= keyframe["y"] <= 1
            for keyframe in keyframes
        ):
            raise ValueError(f"Spelaren {player['id']} har ogiltiga nyckelrutor.")

    for move in movements:
        if not isinstance(move, dict):
            raise ValueError("En rörelse har ogiltigt format.")
        if move.get("player") not in player_ids:
            raise ValueError("En rörelse hänvisar till en spelare som saknas.")
        if move.get("type") not in ALLOWED_MOVE_TYPES:
            raise ValueError("En rörelse saknar typ.")
        order = move.get("order")
        if isinstance(order, bool) or not isinstance(order, int) or order < 1:
            raise ValueError("En rörelse har ogiltigt ordningsnummer.")
        start = move.get("start_frame")
        end = move.get("end_frame")
        if (
            isinstance(start, bool)
            or not isinstance(start, int)
            or isinstance(end, bool)
            or not isinstance(end, int)
            or start < 1
            or end <= start
        ):
            raise ValueError("En rörelse har ogiltig start- eller sluttid.")
        points = move.get("points", [])
        if move["type"] == "ROTATE":
            if (
                not _is_number(move.get("start_facing_degrees"))
                or not _is_number(move.get("rotation_delta_degrees"))
            ):
                raise ValueError("En rotationsrörelse saknar vinkeldata.")
        else:
            if not isinstance(points, list) or len(points) < 2:
                raise ValueError("Varje rörelse behöver minst två ritade punkter.")
            if any(
                not isinstance(point, (list, tuple))
                or len(point) != 2
                or not all(_is_number(coordinate) and 0 <= coordinate <= 1 for coordinate in point)
                for point in points
            ):
                raise ValueError("En rörelse innehåller punkter utanför planen.")
        receiver = move.get("receiver")
        if receiver is not None and receiver not in player_ids:
            raise ValueError("En passning hänvisar till en mottagare som saknas.")
        if move["type"] == "STEAL":
            target_player = move.get("target_player")
            if not isinstance(target_player, str) or target_player not in player_ids:
                raise ValueError("En bollstöld hänvisar till en spelare som saknas.")
            if target_player == move["player"]:
                raise ValueError("En bollstöld måste ha en annan spelare som mål.")

    for queue in queues:
        if (
            not isinstance(queue, dict)
            or not isinstance(queue.get("id"), str)
            or queue.get("team") not in ("R", "B")
        ):
            raise ValueError("En kö har ogiltigt lag.")
        if (
            not all(_is_number(queue.get(key)) for key in ("x", "y"))
            or not 0 <= queue["x"] <= 1
            or not 0 <= queue["y"] <= 1
        ):
            raise ValueError("En kö saknar position.")
        if (
            "player_count" in queue
            and (
                isinstance(queue["player_count"], bool)
                or not isinstance(queue["player_count"], int)
                or queue["player_count"] not in (1, 3)
            )
        ):
            raise ValueError("En kö måste innehålla 1 eller 3 spelare.")

    for item in equipment:
        if (
            not isinstance(item, dict)
            or item.get("type") not in ("CONE", "BALL", "BALL_PILE", "SMALL_GOAL")
            or not all(_is_number(item.get(key)) for key in ("x", "y"))
            or (
                "facing_degrees" in item
                and not _is_number(item["facing_degrees"])
            )
            or not 0 <= item["x"] <= 1
            or not 0 <= item["y"] <= 1
        ):
            raise ValueError("Övningen innehåller ogiltig utrustning.")

    for goal in custom_goals:
        if (
            not isinstance(goal, dict)
            or not all(_is_number(goal.get(key)) for key in ("x", "y"))
            or (
                "facing_degrees" in goal
                and not _is_number(goal["facing_degrees"])
            )
            or not 0 <= goal["x"] <= 1
            or not 0 <= goal["y"] <= 1
        ):
            raise ValueError("Övningen innehåller ett ogiltigt extra mål.")

    if balls is not None:
        if not isinstance(balls, list) or any(
            not isinstance(ball, dict)
            or not isinstance(ball.get("id"), str)
            or ball.get("player") not in player_ids
            or isinstance(ball.get("start_frame", 1), bool)
            or not isinstance(ball.get("start_frame", 1), (int, float))
            or not _is_number(ball.get("start_frame", 1))
            for ball in balls
        ):
            raise ValueError("Övningen innehåller ogiltig bolltilldelning.")

    for pause in exercise.get("pause_intervals", []):
        if (
            not isinstance(pause, dict)
            or isinstance(pause.get("frame"), bool)
            or not isinstance(pause.get("frame"), int)
            or pause["frame"] < 1
            or not _is_number(pause.get("duration_seconds"))
            or pause["duration_seconds"] <= 0
        ):
            raise ValueError("Övningen innehåller en ogiltig paus.")

    for interval in exercise.get("label_intervals", []):
        if (
            not isinstance(interval, dict)
            or isinstance(interval.get("start_frame"), bool)
            or not isinstance(interval.get("start_frame"), int)
            or isinstance(interval.get("end_frame"), bool)
            or not isinstance(interval.get("end_frame"), int)
            or interval["start_frame"] < 1
            or interval["end_frame"] <= interval["start_frame"]
        ):
            raise ValueError("Övningen innehåller ogiltig tidsinställning för spelarnamn.")

    for overlay in overlays:
        if (
            not isinstance(overlay, dict)
            or not isinstance(overlay.get("text"), str)
            or not overlay["text"].strip()
            or overlay.get("quadrant") not in ALLOWED_QUADRANTS
            or (
                ("x" in overlay or "y" in overlay)
                and (
                    not _is_number(overlay.get("x"))
                    or not _is_number(overlay.get("y"))
                    or not 0 <= overlay["x"] <= 1
                    or not 0 <= overlay["y"] <= 1
                )
            )
            or isinstance(overlay.get("start_frame"), bool)
            or not isinstance(overlay.get("start_frame"), int)
            or isinstance(overlay.get("end_frame"), bool)
            or not isinstance(overlay.get("end_frame"), int)
            or overlay["start_frame"] < 1
            or overlay["end_frame"] <= overlay["start_frame"]
        ):
            raise ValueError("Övningen innehåller ogiltig text eller texttid.")

    coordinate_system = exercise.get("coordinate_system")
    if not isinstance(coordinate_system, dict):
        raise ValueError("Övningen saknar koordinatsystem.")
    for key in ("rink_width_m", "rink_height_m"):
        if not _is_number(coordinate_system.get(key)) or coordinate_system[key] <= 0:
            raise ValueError("Övningen har ogiltiga planmått.")
    speed = exercise.get("video_playback_speed", 0.6)
    if not _is_number(speed) or not 0.1 <= speed <= 1:
        raise ValueError("Videohastigheten måste vara mellan 10 och 100 procent.")


def _safe_name(name):
    safe = "".join(
        character if character.isalnum() or character in "-_ " else "_"
        for character in name
    ).strip().replace(" ", "_")
    return safe or "exercise"


def _render_exercise(job_id, exercise, quick_preview):
    try:
        blender = find_blender()
        if blender is None:
            raise RuntimeError("Blender hittades inte. Installera Blender eller lägg till det i PATH.")
        if not BLENDER_TEMPLATE.is_file() or not BLENDER_SCRIPT.is_file():
            raise FileNotFoundError("Blender-mallen eller apply_sketch_in_blender.py saknas.")
        if not MUSIC_PATH.is_file():
            raise FileNotFoundError(f"Bakgrundsmusiken saknas: {MUSIC_PATH}")

        render_directory = RENDER_ROOT / (
            "Webb_" + datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        )
        render_directory.mkdir(parents=True, exist_ok=False)
        exercise = dict(exercise)
        exercise["music_audio"] = str(MUSIC_PATH)
        exercise["voice_intro"] = ""
        exercise["voice_audio"] = ""
        exercise_path = render_directory / "floorball_exercise.json"
        exercise_path.write_text(
            json.dumps(exercise, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        log_path = render_directory / "blender.log"
        command = [
            str(blender),
            "--background",
            str(BLENDER_TEMPLATE),
            "--python",
            str(BLENDER_SCRIPT),
            "--",
            "--render-mode",
            "video",
            str(render_directory),
            "--video-speed",
            str(exercise["video_playback_speed"]),
        ]
        if quick_preview:
            command.append("--fast-preview")
        with log_path.open("w", encoding="utf-8") as log_file:
            result = subprocess.run(
                command,
                cwd=str(render_directory),
                stdout=log_file,
                stderr=subprocess.STDOUT,
                check=False,
            )
        if result.returncode:
            log_tail = log_path.read_text(encoding="utf-8", errors="replace")[-6000:]
            raise RuntimeError(
                f"Blender avslutades med kod {result.returncode}.\n{log_tail}"
            )

        from floorball_sketch import _compose_exercise_video

        video_path = _compose_exercise_video(
            render_directory,
            exercise["exercise_name"],
            "",
            "",
            str(MUSIC_PATH),
            exercise.get("pause_intervals", []),
            fast_preview=quick_preview,
        )
        with JOBS_LOCK:
            JOBS[job_id].update(
                state="done",
                message="Videon är klar.",
                video_path=video_path,
            )
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        with JOBS_LOCK:
            JOBS[job_id].update(state="error", message=str(error))


class WebbHandler(BaseHTTPRequestHandler):
    server_version = "ExerciseAnimatorWeb/0.1"

    def _send_bytes(self, status, content, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(content)

    def _send_json(self, status, payload):
        content = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status, content, "application/json; charset=utf-8")

    def _request_json(self):
        try:
            content_length = int(self.headers.get("Content-Length", "0"))
        except ValueError as error:
            raise ValueError("Ogiltig Content-Length.") from error
        if content_length <= 0 or content_length > MAX_REQUEST_BYTES:
            raise ValueError("Begäran är tom eller större än 2 MB.")
        try:
            return json.loads(self.rfile.read(content_length))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError("Begäran innehåller ogiltig JSON.") from error

    def _is_loopback(self):
        return ipaddress.ip_address(self.client_address[0]).is_loopback

    def _authorize_request(self):
        if not os.environ.get("K_SERVICE"):
            if self._is_loopback():
                return True
            self._send_json(403, {"error": "Endast lokal åtkomst är tillåten."})
            return False

        scheme, separator, token = self.headers.get("Authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not separator or not token.strip():
            self._send_json(401, {"error": "Logga in med Google för att fortsätta."})
            return False
        try:
            _, app = get_firebase_app(
                FIREBASE_SERVICE_ACCOUNT_PATH,
                FIREBASE_STORAGE_BUCKET,
            )
            claims = firebase_auth.verify_id_token(token.strip(), app=app)
        except (
            FirebaseError,
            GoogleAPIError,
            GoogleAuthError,
            OSError,
            RuntimeError,
            ValueError,
        ):
            self._send_json(401, {"error": "Google-inloggningen är ogiltig eller har gått ut."})
            return False

        firebase_claims = claims.get("firebase", {})
        if (
            not isinstance(firebase_claims, dict)
            or firebase_claims.get("sign_in_provider") != "google.com"
            or claims.get("email_verified") is not True
        ):
            self._send_json(403, {"error": "Använd ett verifierat Google-konto."})
            return False
        return True

    def do_GET(self):
        if not self._authorize_request():
            return

        parsed = urlparse(self.path)
        if parsed.path == "/api/config":
            on_cloud_run = bool(os.environ.get("K_SERVICE"))
            self._send_json(
                200,
                {
                    "blender_available": (
                        not on_cloud_run and find_blender() is not None
                    ),
                    "music_available": not on_cloud_run and MUSIC_PATH.is_file(),
                },
            )
            return
        if parsed.path == "/api/web-exercises":
            try:
                exercises = list_exercises(
                    FIREBASE_SERVICE_ACCOUNT_PATH,
                    FIREBASE_STORAGE_BUCKET,
                    collection_name=WEB_DRAWN_EXERCISE_COLLECTION_NAME,
                )
            except (
                FirebaseError,
                GoogleAPIError,
                GoogleAuthError,
                OSError,
                RuntimeError,
            ) as error:
                self._send_json(500, {"error": f"Kunde inte hämta övningar från Firestore: {error}"})
                return
            self._send_json(
                200,
                {
                    "exercises": [
                        {
                            "id": document_id,
                            "name": exercise.get("exercise_name", "Namnlös övning"),
                        }
                        for document_id, exercise in exercises
                    ]
                },
            )
            return
        if parsed.path == "/api/web-exercise":
            document_id = parse_qs(parsed.query).get("id", [""])[0]
            if not document_id:
                self._send_json(400, {"error": "Välj en sparad övning."})
                return
            try:
                exercise = get_exercise(
                    document_id,
                    FIREBASE_SERVICE_ACCOUNT_PATH,
                    FIREBASE_STORAGE_BUCKET,
                    collection_name=WEB_DRAWN_EXERCISE_COLLECTION_NAME,
                )
            except ValueError as error:
                self._send_json(400, {"error": str(error)})
                return
            except (
                FirebaseError,
                GoogleAPIError,
                GoogleAuthError,
                OSError,
                RuntimeError,
            ) as error:
                self._send_json(500, {"error": f"Kunde inte hämta övningen från Firestore: {error}"})
                return
            if exercise is None:
                self._send_json(404, {"error": "Övningen hittades inte i Firestore."})
                return
            self._send_json(200, {"exercise": exercise})
            return
        if parsed.path == "/api/status":
            job_id = parse_qs(parsed.query).get("id", [""])[0]
            with JOBS_LOCK:
                job = JOBS.get(job_id)
                if job is None:
                    self._send_json(404, {"error": "Renderingen hittades inte."})
                else:
                    self._send_json(
                        200,
                        {
                            "state": job["state"],
                            "message": job["message"],
                            "video_url": (
                                f"/api/video?id={job_id}"
                                if job["state"] == "done" else None
                            ),
                        },
                    )
            return
        if parsed.path == "/api/video":
            job_id = parse_qs(parsed.query).get("id", [""])[0]
            with JOBS_LOCK:
                job = JOBS.get(job_id)
                video_path = job.get("video_path") if job else None
            if video_path is None or not Path(video_path).is_file():
                self._send_json(404, {"error": "Färdig video saknas."})
                return
            video_path = Path(video_path)
            self.send_response(200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Length", str(video_path.stat().st_size))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            with video_path.open("rb") as video_file:
                shutil.copyfileobj(video_file, self.wfile)
            return
        if parsed.path in (
            "/assets/rink.jpg",
            "/assets/tom_coachen.jpg",
            "/assets/tom.png",
        ):
            self._serve_file(WEB_ROOT / "tom.png")
            return
        if parsed.path == "/assets/coachen-logo.png":
            self._serve_file(WEB_ROOT / "Coachen_logo_green_black.png")
            return

        static_files = {
            "/": WEB_ROOT / "index.html",
            "/index.html": WEB_ROOT / "index.html",
            "/app.js": WEB_ROOT / "app.js",
            "/tom.png": WEB_ROOT / "tom.png",
            "/Coachen_logo_green_black.png": WEB_ROOT / "Coachen_logo_green_black.png",
            "/firebase-config.js": WEB_ROOT / "firebase-config.js",
            "/style.css": WEB_ROOT / "style.css",
        }
        static_path = static_files.get(parsed.path)
        if static_path is None:
            self._send_json(404, {"error": "Sidan hittades inte."})
            return
        self._serve_file(static_path)

    def _serve_file(self, path):
        try:
            content = path.read_bytes()
        except OSError:
            self._send_json(404, {"error": "Filen hittades inte."})
            return
        content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if content_type.startswith("text/") or content_type in (
            "application/javascript",
            "application/json",
        ):
            content_type += "; charset=utf-8"
        self._send_bytes(200, content, content_type)

    def do_POST(self):
        if not self._authorize_request():
            return
        try:
            request_path = urlparse(self.path).path
            if request_path == "/api/render" and os.environ.get("K_SERVICE"):
                self._send_json(
                    503,
                    {"error": "Blender-rendering är avstängd på den hostade webbplatsen."},
                )
                return
            request = self._request_json()
            exercise = request.get("exercise") if isinstance(request, dict) else None
            validate_exercise(
                exercise,
                require_players=request_path != "/api/web-exercises/save",
            )
            if request_path == "/api/web-exercises/save":
                exercise_name = exercise["exercise_name"].strip()
                exercise["exercise_name"] = exercise_name
                document_id = save_exercise(
                    exercise,
                    FIREBASE_SERVICE_ACCOUNT_PATH,
                    FIREBASE_STORAGE_BUCKET,
                    collection_name=WEB_DRAWN_EXERCISE_COLLECTION_NAME,
                )
                self._send_json(
                    200,
                    {
                        "id": document_id,
                        "name": exercise_name,
                        "message": "Övningen sparades i Firestore.",
                    },
                )
                return
            if request_path == "/api/save":
                output_directory = WEB_ROOT / "output"
                output_directory.mkdir(parents=True, exist_ok=True)
                save_path = output_directory / "floorball_exercise.json"
                save_path.write_text(
                    json.dumps(exercise, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                self._send_json(200, {"message": f"Sparad: {save_path}"})
                return
            if request_path == "/api/render":
                quick_preview = request.get("quick_preview", True)
                if not isinstance(quick_preview, bool):
                    raise ValueError("Inställningen för snabb förhandsvisning är ogiltig.")
                job_id = uuid.uuid4().hex[:12]
                with JOBS_LOCK:
                    JOBS[job_id] = {"state": "running", "message": "Startar lokal rendering."}
                threading.Thread(
                    target=_render_exercise,
                    args=(job_id, exercise, quick_preview),
                    daemon=True,
                ).start()
                self._send_json(202, {"job_id": job_id, "message": "Renderingen startad."})
                return
            self._send_json(404, {"error": "API-anropet hittades inte."})
        except ValueError as error:
            self._send_json(400, {"error": str(error)})
        except OSError as error:
            self._send_json(500, {"error": f"Kunde inte spara filen: {error}"})
        except (
            FirebaseError,
            GoogleAPIError,
            GoogleAuthError,
            RuntimeError,
        ) as error:
            self._send_json(500, {"error": f"Firestore-fel: {error}"})

    def log_message(self, format_string, *args):
        print(f"[webb] {self.address_string()} {format_string % args}")


def main():
    parser = argparse.ArgumentParser(description="Starta Exercise Animator Webb lokalt.")
    parser.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8765")))
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), WebbHandler)
    address = f"http://127.0.0.1:{args.port}"
    print(f"Exercise Animator Webb körs på {address}. Avsluta med Ctrl+C.")
    if not args.no_browser:
        webbrowser.open(address)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nWebbservern stoppas.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
