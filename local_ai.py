"""Local Ollama integration for natural-language exercise suggestions."""

import json
import math
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


OLLAMA_CHAT_URL = "http://127.0.0.1:11434/api/chat"
DEFAULT_OLLAMA_MODEL = "qwen3:8b"
MAX_SUGGESTED_ACTIONS = 20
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
