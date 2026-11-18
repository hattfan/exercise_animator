"""Local Ollama integration for natural-language exercise suggestions."""

import json
import math
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


OLLAMA_CHAT_URL = "http://127.0.0.1:11434/api/chat"
DEFAULT_OLLAMA_MODEL = "qwen3:8b"
MAX_SUGGESTED_ACTIONS = 20
MAX_SUGGESTED_PLAYERS = 16
MOVE_TYPES = ("RUN", "BACKRUN", "DRIBBLE", "PASS", "SHOT")


def _point_schema(nullable=False):
    schema = {
        "type": "array",
        "items": {"type": "number"},
        "minItems": 2,
        "maxItems": 2,
    }
    if nullable:
        schema["type"] = ["array", "null"]
    return schema


def _movement_response_schema(player_ids):
    action = {
        "type": "object",
        "properties": {
            "type": {"type": "string", "enum": list(MOVE_TYPES)},
            "player": {"type": "string", "enum": player_ids},
            "receiver": {
                "type": ["string", "null"],
                "enum": player_ids + [None],
            },
            "target": _point_schema(nullable=True),
            "waypoints": {
                "type": "array",
                "items": _point_schema(),
                "maxItems": 6,
            },
            "outcome": {"type": "string", "enum": ["GOAL", "SAVE"]},
        },
        "required": [
            "type",
            "player",
            "receiver",
            "target",
            "waypoints",
            "outcome",
        ],
        "additionalProperties": False,
    }
    return {
        "type": "object",
        "properties": {
            "actions": {
                "type": "array",
                "items": action,
                "minItems": 1,
                "maxItems": MAX_SUGGESTED_ACTIONS,
            }
        },
        "required": ["actions"],
        "additionalProperties": False,
    }


def _full_exercise_response_schema():
    action = {
        "type": "object",
        "properties": {
            "type": {"type": "string", "enum": list(MOVE_TYPES)},
            "player": {"type": "string"},
            "receiver": {"type": ["string", "null"]},
            "target": _point_schema(nullable=True),
            "waypoints": {
                "type": "array",
                "items": _point_schema(),
                "maxItems": 6,
            },
            "outcome": {"type": "string", "enum": ["GOAL", "SAVE"]},
        },
        "required": [
            "type",
            "player",
            "receiver",
            "target",
            "waypoints",
            "outcome",
        ],
        "additionalProperties": False,
    }
    player = {
        "type": "object",
        "properties": {
            "id": {"type": "string"},
            "team": {"type": "string", "enum": ["R", "B", "Y"]},
            "number": {"type": "integer", "minimum": 1, "maximum": 99},
            "role": {"type": "string", "enum": ["player", "goalkeeper"]},
            "x": {"type": "number", "minimum": 0, "maximum": 1},
            "y": {"type": "number", "minimum": 0, "maximum": 1},
            "facing_degrees": {"type": "number", "minimum": -360, "maximum": 360},
        },
        "required": [
            "id",
            "team",
            "number",
            "role",
            "x",
            "y",
            "facing_degrees",
        ],
        "additionalProperties": False,
    }
    return {
        "type": "object",
        "properties": {
            "title": {"type": "string"},
            "players": {
                "type": "array",
                "items": player,
                "minItems": 1,
                "maxItems": MAX_SUGGESTED_PLAYERS,
            },
            "actions": {
                "type": "array",
                "items": action,
                "minItems": 1,
                "maxItems": MAX_SUGGESTED_ACTIONS,
            },
        },
        "required": ["title", "players", "actions"],
        "additionalProperties": False,
    }


def validate_full_exercise_suggestion(suggestion):
    if not isinstance(suggestion, dict) or set(suggestion) != {
        "title",
        "players",
        "actions",
    }:
        raise ValueError("The AI suggestion must contain only a title, players, and actions.")
    title = suggestion["title"]
    if not isinstance(title, str) or not title.strip() or len(title.strip()) > 100:
        raise ValueError("The AI exercise title must contain 1 to 100 characters.")

    raw_players = suggestion["players"]
    if (
        not isinstance(raw_players, list)
        or not 1 <= len(raw_players) <= MAX_SUGGESTED_PLAYERS
    ):
        raise ValueError(
            f"The AI must suggest between 1 and {MAX_SUGGESTED_PLAYERS} players."
        )
    players = []
    player_ids = set()
    player_fields = {
        "id",
        "team",
        "number",
        "role",
        "x",
        "y",
        "facing_degrees",
    }
    for index, raw_player in enumerate(raw_players, start=1):
        if not isinstance(raw_player, dict) or set(raw_player) != player_fields:
            raise ValueError(f"AI player {index} has invalid fields.")
        team = raw_player["team"]
        number = raw_player["number"]
        role = raw_player["role"]
        if team not in ("R", "B", "Y"):
            raise ValueError(f"AI player {index} has an unsupported team.")
        if isinstance(number, bool) or not isinstance(number, int) or not 1 <= number <= 99:
            raise ValueError(f"AI player {index} must have a number from 1 to 99.")
        if role not in ("player", "goalkeeper"):
            raise ValueError(f"AI player {index} has an unsupported role.")
        if role == "goalkeeper" and team not in ("R", "B"):
            raise ValueError(f"AI goalkeeper {index} has an unsupported team.")
        player_id = raw_player["id"]
        expected_id = f"{team}{'GK' if role == 'goalkeeper' else ''}{number}"
        if player_id != expected_id or player_id in player_ids:
            raise ValueError(f"AI player {index} has an invalid or duplicate ID.")
        player_ids.add(player_id)
        x, y = _normalized_point(
            (raw_player["x"], raw_player["y"]),
            f"Position for AI player {index}",
        )
        facing = raw_player["facing_degrees"]
        if (
            isinstance(facing, bool)
            or not isinstance(facing, (int, float))
            or not math.isfinite(facing)
            or not -360 <= facing <= 360
        ):
            raise ValueError(f"AI player {index} has an invalid facing direction.")
        players.append({
            "id": player_id,
            "team": team,
            "number": number,
            "numbered": True,
            "role": role,
            "x": x,
            "y": y,
            "facing_degrees": float(facing),
            "keyframes": [{"frame": 1, "x": x, "y": y}],
        })

    actions = suggestion["actions"]
    if not isinstance(actions, list) or not 1 <= len(actions) <= MAX_SUGGESTED_ACTIONS:
        raise ValueError(
            f"The AI must suggest between 1 and {MAX_SUGGESTED_ACTIONS} actions."
        )
    action_fields = {
        "type",
        "player",
        "receiver",
        "target",
        "waypoints",
        "outcome",
    }
    for index, action in enumerate(actions, start=1):
        if not isinstance(action, dict) or set(action) != action_fields:
            raise ValueError(f"AI action {index} has invalid fields.")
        move_type = action["type"]
        if move_type not in MOVE_TYPES:
            raise ValueError(f"AI action {index} has an unsupported action type.")
        if not isinstance(action["player"], str) or action["player"] not in player_ids:
            raise ValueError(f"AI action {index} refers to an unknown player.")
        receiver = action["receiver"]
        if move_type == "PASS":
            if (
                not isinstance(receiver, str)
                or receiver not in player_ids
                or receiver == action["player"]
                or action["target"] is not None
                or action["waypoints"] != []
            ):
                raise ValueError(f"AI pass {index} must name another player as receiver.")
        else:
            if receiver is not None:
                raise ValueError(f"AI action {index} has an unexpected receiver.")
            _normalized_point(action["target"], f"Target for action {index}")
            waypoints = action["waypoints"]
            if not isinstance(waypoints, list) or len(waypoints) > 6:
                raise ValueError(f"Waypoints for action {index} are invalid.")
            for waypoint in waypoints:
                _normalized_point(waypoint, f"Waypoint for action {index}")
        if action["outcome"] not in ("GOAL", "SAVE"):
            raise ValueError(f"AI action {index} has an invalid outcome.")
        if move_type != "SHOT" and action["outcome"] != "GOAL":
            raise ValueError(f"AI action {index} has an invalid non-shot outcome.")

    return {"title": title.strip(), "players": players, "actions": suggestion["actions"]}


def request_full_exercise_suggestion(prompt, goal_placement):
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("Describe the exercise you want to create.")
    schema = _full_exercise_response_schema()
    request_data = {
        "model": DEFAULT_OLLAMA_MODEL,
        "stream": False,
        "format": schema,
        "options": {"temperature": 0.2},
        "messages": [
            {
                "role": "system",
                "content": (
                    "Create a complete floorball exercise. Return only JSON matching the schema, "
                    "including a concise title, all players, and sequential actions. The rink is a "
                    "rectangular floorball rink, 29.77 m long by 14.95 m wide. Coordinates are "
                    "normalized from 0 to 1 with (0, 0) at the bottom-left; x runs across the rink "
                    "from left to right and y from bottom to top. Use the supplied goal placement "
                    "when planning shots. Teams are R (red), B (blue), or Y (yellow); give each "
                    "player a unique ID matching its team and number (for example R1 or BGK1). "
                    "Use role 'goalkeeper' only for a goalkeeper and 'player' otherwise. "
                    "Players must be at useful starting positions. Actions are scheduled "
                    "sequentially after a 3-second player-label introduction. Use only listed "
                    "player IDs. For PASS, set receiver to another player, target to null, and "
                    "waypoints to []. For other actions, receiver must be null and target must be "
                    "the endpoint. Use at most six waypoints. For SHOT choose GOAL or SAVE; "
                    "otherwise outcome must be GOAL. Plan one ball sequence: start with a player "
                    "who will handle the ball, and use passes to transfer possession."
                ),
            },
            {
                "role": "user",
                "content": (
                    f"Goal placement: {goal_placement}.\n"
                    f"Requested exercise: {prompt.strip()}"
                ),
            },
        ],
    }
    request = Request(
        OLLAMA_CHAT_URL,
        data=json.dumps(request_data, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=240) as response:
            response_data = json.load(response)
    except HTTPError as error:
        details = error.read().decode("utf-8", errors="replace").strip()
        raise ValueError(
            f"Ollama returned HTTP {error.code}"
            + (f": {details}" if details else ".")
        ) from error
    except URLError as error:
        raise ValueError(
            "Could not connect to Ollama at http://127.0.0.1:11434. "
            f"Start Ollama and install {DEFAULT_OLLAMA_MODEL}."
        ) from error

    if not isinstance(response_data, dict):
        raise ValueError("Ollama returned an invalid response.")
    if response_data.get("error"):
        raise ValueError(f"Ollama error: {response_data['error']}")
    message = response_data.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, str):
        raise ValueError("Ollama returned no full exercise suggestion.")
    try:
        suggestion = json.loads(content)
    except json.JSONDecodeError as error:
        raise ValueError("Ollama returned invalid exercise JSON.") from error
    return validate_full_exercise_suggestion(suggestion)


def request_movement_suggestion(prompt, players, existing_movements, goal_placement):
    player_ids = [player["id"] for player in players]
    if not player_ids:
        raise ValueError("Add at least one player before generating an exercise.")

    schema = _movement_response_schema(player_ids)
    context = json.dumps(
        {
            "players": players,
            "existing_movements": existing_movements,
            "goal_placement": goal_placement,
        },
        ensure_ascii=False,
    )
    request_data = {
        "model": DEFAULT_OLLAMA_MODEL,
        "stream": False,
        "format": schema,
        "options": {"temperature": 0.2},
        "messages": [
            {
                "role": "system",
                "content": (
                    "You plan floorball exercises. Return only actions matching the supplied JSON schema. "
                    "Use only the supplied player IDs and action types. Coordinates are normalized from 0 to 1, "
                    "with (0, 0) at the bottom-left of the rink. Each action will be scheduled sequentially. "
                    "For PASS, set receiver to another supplied player, target to null, and waypoints to []. "
                    "For every other action, set receiver to null and target to the intended endpoint. "
                    "Use short paths with at most six waypoints. For SHOT, choose GOAL or SAVE; otherwise use GOAL. "
                    "Respect the goal placement in the exercise context when aiming shots. "
                    "Only propose DRIBBLE, PASS, or SHOT when the player has an assigned ball, "
                    "or when the ball is transferred to them by an earlier pass."
                ),
            },
            {
                "role": "user",
                "content": (
                    f"Rink and exercise context (JSON): {context}\n"
                    f"Requested exercise: {prompt}"
                ),
            },
        ],
    }
    request = Request(
        OLLAMA_CHAT_URL,
        data=json.dumps(request_data).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=240) as response:
            response_data = json.load(response)
    except HTTPError as error:
        details = error.read().decode("utf-8", errors="replace").strip()
        raise ValueError(
            f"Ollama returned HTTP {error.code}"
            + (f": {details}" if details else ".")
        ) from error
    except URLError as error:
        raise ValueError(
            "Could not connect to Ollama at http://127.0.0.1:11434. "
            "Start Ollama and install qwen3:8b."
        ) from error

    if not isinstance(response_data, dict):
        raise ValueError("Ollama returned an invalid response.")
    if response_data.get("error"):
        raise ValueError(f"Ollama error: {response_data['error']}")
    message = response_data.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, str):
        raise ValueError("Ollama returned no movement suggestion.")
    suggestion = json.loads(content)
    if not isinstance(suggestion, dict):
        raise ValueError("The AI suggestion must be a JSON object.")
    return suggestion


def translate_to_english(text):
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Enter Swedish text before asking for a translation.")
    request_data = {
        "model": DEFAULT_OLLAMA_MODEL,
        "stream": False,
        "think": False,
        "options": {"temperature": 0.1},
        "messages": [
            {
                "role": "system",
                "content": (
                    "Translate the user's Swedish floorball exercise text into natural, "
                    "concise English. Preserve player IDs, numbers, timings, and floorball "
                    "terms. Return only the English translation, without quotes or notes."
                ),
            },
            {"role": "user", "content": text.strip()},
        ],
    }
    request = Request(
        OLLAMA_CHAT_URL,
        data=json.dumps(request_data, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=120) as response:
            response_data = json.load(response)
    except HTTPError as error:
        details = error.read().decode("utf-8", errors="replace").strip()
        raise ValueError(
            f"Ollama returned HTTP {error.code}"
            + (f": {details}" if details else ".")
        ) from error
    except URLError as error:
        raise ValueError(
            "Could not connect to Ollama at http://127.0.0.1:11434. "
            f"Start Ollama and install {DEFAULT_OLLAMA_MODEL}."
        ) from error

    if not isinstance(response_data, dict):
        raise ValueError("Ollama returned an invalid translation response.")
    if response_data.get("error"):
        raise ValueError(f"Ollama error: {response_data['error']}")
    message = response_data.get("message")
    translation = message.get("content") if isinstance(message, dict) else None
    if not isinstance(translation, str) or not translation.strip():
        raise ValueError("Ollama returned no translation.")
    return translation.strip()


def _normalized_point(value, description):
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ValueError(f"{description} must contain an x and y coordinate.")
    if any(
        isinstance(coordinate, bool)
        or not isinstance(coordinate, (int, float))
        or not math.isfinite(coordinate)
        or not 0.0 <= coordinate <= 1.0
        for coordinate in value
    ):
        raise ValueError(f"{description} coordinates must be numbers from 0 to 1.")
    return float(value[0]), float(value[1])


def build_movement_plan(
    suggestion,
    players,
    starting_positions,
    first_frame,
    first_order,
    duration_for_path,
):
    actions = suggestion.get("actions") if isinstance(suggestion, dict) else None
    if not isinstance(actions, list) or not 1 <= len(actions) <= MAX_SUGGESTED_ACTIONS:
        raise ValueError(
            f"The AI must suggest between 1 and {MAX_SUGGESTED_ACTIONS} actions."
        )

    player_ids = {
        player["id"]
        for player in players
        if isinstance(player, dict) and isinstance(player.get("id"), str)
    }
    positions = {
        player_id: _normalized_point(position, f"Starting position for {player_id}")
        for player_id, position in starting_positions.items()
        if player_id in player_ids
    }
    if set(positions) != player_ids:
        raise ValueError("Could not determine a valid starting position for every player.")

    moves = []
    next_frame = int(first_frame)
    next_order = int(first_order)
    for action_index, action in enumerate(actions, start=1):
        if not isinstance(action, dict):
            raise ValueError(f"AI action {action_index} is not an object.")
        move_type = action.get("type")
        player_id = action.get("player")
        if move_type not in MOVE_TYPES:
            raise ValueError(f"AI action {action_index} has an unsupported action type.")
        if not isinstance(player_id, str) or player_id not in player_ids:
            raise ValueError(f"AI action {action_index} refers to an unknown player.")
        receiver_id = action.get("receiver")
        if move_type == "PASS":
            if (
                not isinstance(receiver_id, str)
                or receiver_id not in player_ids
                or receiver_id == player_id
            ):
                raise ValueError(
                    f"AI pass {action_index} must name another existing player as receiver."
                )
            if action.get("target") is not None or action.get("waypoints") != []:
                raise ValueError(f"AI pass {action_index} must not include a target or waypoints.")
            points = [positions[player_id], positions[receiver_id]]
        else:
            if receiver_id is not None:
                raise ValueError(f"AI action {action_index} has an unexpected receiver.")
            target = _normalized_point(action.get("target"), f"Target for action {action_index}")
            waypoints = action.get("waypoints")
            if not isinstance(waypoints, list) or len(waypoints) > 6:
                raise ValueError(f"Waypoints for action {action_index} are invalid.")
            points = [positions[player_id]]
            points.extend(
                _normalized_point(point, f"Waypoint for action {action_index}")
                for point in waypoints
            )
            points.append(target)
        if len(set(points)) < 2:
            raise ValueError(f"AI action {action_index} does not move or pass the ball.")

        outcome = action.get("outcome")
        if outcome not in ("GOAL", "SAVE"):
            raise ValueError(f"AI action {action_index} has an invalid shot outcome.")
        duration = duration_for_path(points, move_type)
        if isinstance(duration, bool) or not isinstance(duration, int) or duration < 1:
            raise ValueError(f"AI action {action_index} has an invalid duration.")

        move = {
            "order": next_order,
            "type": move_type,
            "path_style": "STRAIGHT" if move_type == "PASS" else "SMOOTH",
            "player": player_id,
            "receiver": receiver_id,
            "speed": 1.0,
            "start_frame": next_frame,
            "end_frame": next_frame + duration,
            "points": points,
        }
        if move_type == "PASS":
            move["direct_pass"] = False
        elif move_type == "SHOT":
            move["outcome"] = outcome
        moves.append(move)
        if move_type in ("RUN", "BACKRUN", "DRIBBLE"):
            positions[player_id] = points[-1]
        next_frame = move["end_frame"] + 1
        next_order += 1

    return moves
