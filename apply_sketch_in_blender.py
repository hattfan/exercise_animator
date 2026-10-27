"""Apply a Floorball Exercise Sketch JSON file to the open Blender scene.

Export the exercise as floorball_exercise.json beside the .blend file, open
this script in Blender's Text Editor, and choose Run Script.
"""

import json
import math
from pathlib import Path

import bpy
from mathutils import Euler, Vector


MOVE_NLA_TRACKS = {
    "RUN": (("Running", None),),
    "DRIBBLE": (("Running", None),),
    "PASS": (("BackhandPass", None),),
    "SHOT": (("ShootingRun", "Shooting"), ("PassingRun", "Shooting")),
}


def find_exercise_file():
    blend_path = Path(bpy.data.filepath)
    candidates = [Path.cwd() / "floorball_exercise.json"]
    if blend_path.name:
        candidates.insert(0, blend_path.with_name("floorball_exercise.json"))
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(
        "Could not find floorball_exercise.json beside the .blend file "
        "or in Blender's current working directory."
    )


def player_objects(team):
    prefix = "APlayerRed" if team == "R" else "APlayerBlue"
    return [
        obj for obj in bpy.context.scene.objects
        if obj.type == "ARMATURE"
        and obj.name.startswith(prefix)
        and obj.name[len(prefix):].isdigit()
    ]


def queued_player_objects(team):
    prefix = "RedQueue" if team == "R" else "BlueQueue"
    objects = [
        obj for obj in bpy.context.scene.objects
        if obj.type == "ARMATURE"
        and (obj.name == prefix or obj.name.startswith(prefix + "."))
    ]

    def sort_key(obj):
        suffix = obj.name[len(prefix):].lstrip(".")
        return int(suffix) if suffix else 0

    return sorted(objects, key=sort_key)


def remap_copied_object_references(copies):
    for duplicate in copies.values():
        for modifier in duplicate.modifiers:
            if hasattr(modifier, "object") and modifier.object in copies:
                modifier.object = copies[modifier.object]
        for constraint in duplicate.constraints:
            if hasattr(constraint, "target") and constraint.target in copies:
                constraint.target = copies[constraint.target]


def duplicate_player(template, number):
    sources = []
    pending = [template]
    while pending:
        source = pending.pop()
        sources.append(source)
        pending.extend(source.children)

    copies = {}
    world_matrices = {source: source.matrix_world.copy() for source in sources}
    collection = template.users_collection[0]
    for source in sources:
        duplicate = source.copy()
        if source.data:
            duplicate.data = source.data
        duplicate.name = (
            f"APlayerRed{number}" if source == template
            else f"APlayerRed{number}Part.{source.name}"
        )
        duplicate["sketch_generated_player"] = True
        collection.objects.link(duplicate)
        copies[source] = duplicate
    for source, duplicate in copies.items():
        if source.parent in copies:
            duplicate.parent = copies[source.parent]
        duplicate.matrix_world = world_matrices[source]
    remap_copied_object_references(copies)
    return copies[template]


def goalie_object(team):
    team_name = "red" if team == "R" else "blue"
    return next(
        (
            obj for obj in bpy.context.scene.objects
            if obj.type == "ARMATURE"
            and "goalie" in obj.name.lower()
            and team_name in obj.name.lower()
        ),
        None,
    )


def duplicate_coach(template, player_id):
    sources = []
    pending = [template]
    while pending:
        source = pending.pop()
        sources.append(source)
        pending.extend(source.children)
    copies = {}
    world_matrices = {source: source.matrix_world.copy() for source in sources}
    collection = template.users_collection[0]
    for source in sources:
        duplicate = source.copy()
        if source.data:
            duplicate.data = source.data
        duplicate.name = (
            f"SketchCoach.{player_id}" if source == template
            else f"SketchCoachPart.{player_id}.{source.name}"
        )
        duplicate["sketch_coach_id"] = player_id
        collection.objects.link(duplicate)
        copies[source] = duplicate
    for source, duplicate in copies.items():
        if source.parent in copies:
            duplicate.parent = copies[source.parent]
        duplicate.matrix_world = world_matrices[source]
    remap_copied_object_references(copies)
    return copies[template]


def duplicate_queue_member(template, queue_id):
    sources = []
    pending = [template]
    while pending:
        source = pending.pop()
        sources.append(source)
        pending.extend(source.children)
    copies = {}
    world_matrices = {source: source.matrix_world.copy() for source in sources}
    collection = template.users_collection[0]
    for source in sources:
        duplicate = source.copy()
        if source.data:
            duplicate.data = source.data
        duplicate.name = (
            f"SketchQueue.{queue_id}.{source.name}" if source == template
            else f"SketchQueuePart.{queue_id}.{source.name}"
        )
        duplicate["sketch_generated_queue"] = queue_id
        collection.objects.link(duplicate)
        copies[source] = duplicate
    for source, duplicate in copies.items():
        if source.parent in copies:
            duplicate.parent = copies[source.parent]
        duplicate.matrix_world = world_matrices[source]
    remap_copied_object_references(copies)
    return copies[template]


def world_position(point, width, height):
    return Vector(((point[0] - 0.5) * width, (point[1] - 0.5) * height, 0.0))


def interpolate_path(points, factor):
    if len(points) < 2:
        return points[0]
    lengths = [(points[index + 1] - points[index]).length for index in range(len(points) - 1)]
    total = sum(lengths)
    if total <= 0:
        return points[-1]
    distance = max(0.0, min(1.0, factor)) * total
    for index, length in enumerate(lengths):
        if distance <= length:
            amount = 0.0 if length == 0 else distance / length
            return points[index].lerp(points[index + 1], amount)
        distance -= length
    return points[-1]


def path_heading(points, factor, previous_heading):
    step = 1.0 / max(2, len(points) - 1)
    before = interpolate_path(points, max(0.0, factor - step * 0.5))
    after = interpolate_path(points, min(1.0, factor + step * 0.5))
    direction = after - before
    if direction.length_squared < 1e-10:
        return previous_heading

    # The rig faces local +Z; its 90-degree X rotation makes Euler Z the heading plus 90 degrees.
    heading = math.atan2(direction.y, direction.x) + math.pi / 2
    while heading - previous_heading > math.pi:
        heading -= math.tau
    while heading - previous_heading < -math.pi:
        heading += math.tau
    return heading


def find_nla_strip(obj, track_name, strip_name=None):
    if not obj.animation_data:
        return None, None
    track = next((item for item in obj.animation_data.nla_tracks if item.name == track_name), None)
    if not track:
        return None, None
    strip = next(
        (
            item for item in track.strips
            if item.action and (strip_name is None or item.name == strip_name)
        ),
        None,
    )
    return track, strip


def find_move_nla_strip(obj, move_type):
    for track_name, strip_name in MOVE_NLA_TRACKS.get(move_type, ()):
        track, strip = find_nla_strip(obj, track_name, strip_name)
        if strip:
            return track, strip
    return None, None


def remove_generated_tracks(obj):
    if not obj.animation_data:
        return
    for track in list(obj.animation_data.nla_tracks):
        if track.name.startswith("Sketch "):
            obj.animation_data.nla_tracks.remove(track)


def add_nla_action(obj, action, track_name, strip_name, start, end, scale_to_range=False):
    obj.animation_data_create()
    track = obj.animation_data.nla_tracks.new()
    track.name = track_name
    strip_start = start if scale_to_range else round(action.frame_range[0])
    strip = track.strips.new(strip_name, strip_start, action)
    strip.action_frame_start = action.frame_range[0]
    strip.action_frame_end = action.frame_range[1]
    strip.blend_type = "REPLACE"
    strip.extrapolation = "HOLD"
    strip.blend_in = 2 if scale_to_range else 0
    strip.blend_out = 2 if scale_to_range else 0
    if scale_to_range and end > start:
        strip.scale = (end - start) / max(1.0, action.frame_range[1] - action.frame_range[0])
    return strip


def add_template_nla_strip(obj, source_strip, track_name, strip_name, start, end):
    obj.animation_data_create()
    track = obj.animation_data.nla_tracks.new()
    track.name = track_name
    strip = track.strips.new(strip_name, start, source_strip.action)
    strip.action_frame_start = source_strip.action_frame_start
    strip.action_frame_end = source_strip.action_frame_end
    strip.scale = source_strip.scale
    cycle_length = (
        (source_strip.action_frame_end - source_strip.action_frame_start)
        * source_strip.scale
    )
    strip.repeat = max(0.01, (end - start) / max(0.01, cycle_length))
    strip.blend_type = source_strip.blend_type
    strip.extrapolation = "NOTHING"
    return strip


def make_motion_action(obj, player, moves, width, height, frame_end):
    action = bpy.data.actions.new("Sketch Motion - " + player["id"])
    obj.animation_data_create()
    obj.animation_data.action = action
    obj.rotation_mode = "XYZ"
    heading = obj.rotation_euler.z
    if "facing_degrees" in player:
        heading = math.radians(float(player["facing_degrees"])) + math.pi / 2
        obj.rotation_euler.z = heading
    initial = player.get("keyframes", [])
    if initial:
        for key in sorted(initial, key=lambda item: item["frame"]):
            obj.location = world_position((key["x"], key["y"]), width, height)
            obj.keyframe_insert(data_path="location", frame=key["frame"], group="Path")
            obj.keyframe_insert(data_path="rotation_euler", index=2, frame=key["frame"], group="Facing")
    elif not moves:
        return action

    for move in sorted(moves, key=lambda item: (item["start_frame"], item["order"])):
        if move["type"] in ("PASS", "SHOT"):
            continue
        points = [world_position(point, width, height) for point in move["points"]]
        start = int(move["start_frame"])
        end = max(start + 1, int(move["end_frame"]))
        steps = max(2, len(points))
        for index in range(steps):
            fraction = index / (steps - 1)
            frame = start + fraction * (end - start)
            obj.location = interpolate_path(points, fraction)
            heading = path_heading(points, fraction, heading)
            obj.rotation_euler.z = heading
            obj.keyframe_insert(data_path="location", frame=frame, group="Path")
            obj.keyframe_insert(data_path="rotation_euler", index=2, frame=frame, group="Facing")

    final_events = [
        (key["frame"], 0, world_position((key["x"], key["y"]), width, height), None)
        for key in initial
    ]
    for move in moves:
        if move["type"] not in ("PASS", "SHOT"):
            points = [world_position(point, width, height) for point in move["points"]]
            move_heading = path_heading(points, 1.0, heading)
            final_events.append((
                move["end_frame"],
                1,
                points[-1],
                move_heading,
            ))
    if final_events:
        _, _, final_position, final_heading = max(final_events, key=lambda event: (event[0], event[1]))
        obj.location = final_position
        if final_heading is not None:
            obj.rotation_euler.z = final_heading
        obj.keyframe_insert(data_path="location", frame=frame_end + 1, group="Path")
        obj.keyframe_insert(data_path="rotation_euler", index=2, frame=frame_end + 1, group="Facing")

    for curve in action.fcurves:
        for key in curve.keyframe_points:
            key.interpolation = "LINEAR"
    obj.animation_data.action = None
    return action


def make_ball_action(ball, moves, width, height, frame_end, assigned):
    ball_moves = [move for move in moves if move["type"] in ("PASS", "DRIBBLE", "SHOT")]
    for constraint in list(ball.constraints):
        if constraint.name.startswith("Sketch Dribble Holder "):
            ball.constraints.remove(constraint)
    if not ball_moves:
        return None
    action = bpy.data.actions.new("Sketch Ball Motion")
    ball.animation_data_create()
    ball.animation_data.action = action

    for move in ball_moves:
        if move["type"] != "DRIBBLE":
            continue
        player_obj = assigned[move["player"]]
        holder_name = player_obj.name.replace("APlayer", "Holder", 1)
        holder = bpy.data.objects.get(holder_name)
        if holder is None:
            raise ValueError(
                f"Could not find dribble holder {holder_name!r} for {move['player']}."
            )
        constraint = ball.constraints.new("COPY_LOCATION")
        constraint.name = "Sketch Dribble Holder " + move["player"]
        constraint.target = holder
        start = int(move["start_frame"])
        end = max(start + 1, int(move["end_frame"]))
        if start > 1:
            constraint.influence = 0.0
            constraint.keyframe_insert(data_path="influence", frame=start - 1)
        constraint.influence = 1.0
        constraint.keyframe_insert(data_path="influence", frame=start)
        constraint.keyframe_insert(data_path="influence", frame=end)
        constraint.influence = 0.0
        constraint.keyframe_insert(data_path="influence", frame=end + 1)

    for move in sorted(ball_moves, key=lambda item: (item["start_frame"], item["order"])):
        points = [world_position(point, width, height) for point in move["points"]]
        start = int(move["start_frame"])
        end = max(start + 1, int(move["end_frame"]))
        for index in range(max(2, len(points))):
            fraction = index / (max(2, len(points)) - 1)
            frame = start + fraction * (end - start)
            position = interpolate_path(points, fraction)
            ball.location = (position.x, position.y, max(0.05, ball.location.z))
            ball.keyframe_insert(data_path="location", frame=frame, group="Ball Path")
    final_move = max(ball_moves, key=lambda move: (move["end_frame"], move["order"]))
    final_position = world_position(final_move["points"][-1], width, height)
    ball.location = (final_position.x, final_position.y, max(0.05, ball.location.z))
    ball.keyframe_insert(data_path="location", frame=frame_end + 1, group="Ball Path")
    for curve in action.fcurves:
        for key in curve.keyframe_points:
            key.interpolation = "CONSTANT" if curve.data_path.endswith(".influence") else "LINEAR"
    ball.animation_data.action = None
    return action


def animate_saved_shots(moves, width, height):
    goalies = [
        obj for obj in bpy.context.scene.objects
        if obj.type == "ARMATURE" and "goalie" in obj.name.lower()
    ]
    for goalie in goalies:
        if goalie.animation_data:
            for track in list(goalie.animation_data.nla_tracks):
                if track.name.startswith("Sketch Shot Save "):
                    goalie.animation_data.nla_tracks.remove(track)

    saved_shots = [
        move for move in moves
        if move["type"] == "SHOT" and move.get("outcome", "GOAL") == "SAVE"
    ]
    for move in saved_shots:
        if not goalies:
            raise ValueError("A shot is marked Saved, but no goalkeeper armature exists in the Blender scene.")
        target = world_position(move["points"][-1], width, height)
        goalie = min(
            goalies,
            key=lambda obj: (obj.matrix_world.translation - target).length_squared,
        )
        local_direction = goalie.matrix_world.inverted().to_3x3() @ (
            target - goalie.matrix_world.translation
        )
        save_side = "LeftSave" if local_direction.x < 0 else "RightSave"
        source_track, source_strip = find_nla_strip(goalie, save_side)
        if source_strip is None:
            raise ValueError(
                f"Could not find the {save_side} NLA strip on goalkeeper {goalie.name!r} "
                "for a saved shot."
            )
        source_track.mute = True
        end = max(int(move["start_frame"]) + 1, int(move["end_frame"]))
        cycle_length = (
            (source_strip.action_frame_end - source_strip.action_frame_start)
            * source_strip.scale
        )
        start = max(
            int(move["start_frame"]),
            round(end - max(1.0, cycle_length)),
        )
        add_template_nla_strip(
            goalie,
            source_strip,
            f"Sketch Shot Save {move['order']}",
            f"Saved Shot - {move['order']}",
            start,
            end,
        )


def apply_exercise():
    exercise_path = find_exercise_file()
    with exercise_path.open("r", encoding="utf-8") as source:
        exercise = json.load(source)
    if exercise.get("format") != "floorball-exercise":
        raise ValueError("The selected JSON file is not a Floorball Exercise Sketch.")

    scene = bpy.context.scene
    scene.render.fps = int(exercise.get("fps", scene.render.fps))
    scene.render.fps_base = 1.0
    coordinate_system = exercise["coordinate_system"]
    width = float(coordinate_system["rink_width_m"])
    height = float(coordinate_system["rink_height_m"])
    players = exercise["players"]
    queues = exercise.get("queues", [])
    movements = sorted(exercise.get("movements", []), key=lambda move: (move["start_frame"], move["order"]))
    by_id = {player["id"]: player for player in players}
    if len(by_id) != len(players):
        raise ValueError("The sketch contains duplicate player IDs.")
    assigned = {}
    for obj in list(bpy.data.objects):
        if (
            obj.get("sketch_coach_id")
            or obj.get("sketch_generated_player")
            or obj.get("sketch_generated_queue")
        ):
            bpy.data.objects.remove(obj, do_unlink=True)

    for team in ("R", "B"):
        numbered_players = player_objects(team)
        queued_players = queued_player_objects(team)
        requested = sorted(
            (
                player for player in players
                if player["team"] == team
                and player.get("role") not in ("goalkeeper", "coach")
            ),
            key=lambda player: player["number"],
        )
        for player in requested:
            number = int(player["number"])
            numbered_prefix = "APlayerRed" if team == "R" else "APlayerBlue"
            obj = next(
                (
                    candidate for candidate in numbered_players
                    if int(candidate.name[len(numbered_prefix):]) == number
                ),
                None,
            )
            if obj is None and team == "R":
                template = bpy.data.objects.get("APlayerRed1")
                if template is not None and template.type == "ARMATURE":
                    obj = duplicate_player(template, number)
            if obj is None and number <= len(queued_players):
                obj = queued_players[number - 1]
            if obj is None or obj.type != "ARMATURE":
                object_name = f"APlayer{'Red' if team == 'R' else 'Blue'}{number}"
                raise ValueError(
                    f"Could not find armature {object_name!r} or a matching team {team} queue armature "
                    f"in the Blender template "
                    f"for sketch player {player['id']}."
                )
            assigned[player["id"]] = obj

        goalkeepers = [player for player in players if player["team"] == team and player.get("role") == "goalkeeper"]
        if len(goalkeepers) > 1:
            raise ValueError(f"The scene mapping supports only one team {team} goalkeeper.")
        if goalkeepers:
            goalie = goalie_object(team)
            if goalie is None:
                raise ValueError(f"Could not find a team {team} goalkeeper armature in the Blender scene.")
            assigned[goalkeepers[0]["id"]] = goalie

    coaches = sorted(
        (player for player in players if player.get("role") == "coach"),
        key=lambda player: player["number"],
    )
    coach_template = bpy.data.objects.get("Coach")
    if coaches and (coach_template is None or coach_template.type != "ARMATURE"):
        raise ValueError("Could not find the Coach armature in the Blender template.")
    for index, coach in enumerate(coaches):
        assigned[coach["id"]] = (
            coach_template
            if index == 0
            else duplicate_coach(coach_template, coach["id"])
        )

    queue_ids = [queue["id"] for queue in queues]
    if len(set(queue_ids)) != len(queue_ids):
        raise ValueError("The sketch contains duplicate queue IDs.")
    for queue in queues:
        team = queue.get("team")
        if team not in ("R", "B"):
            raise ValueError(f"Queue {queue['id']} has an invalid team.")
        templates = queued_player_objects(team)
        if not templates:
            color = "red" if team == "R" else "blue"
            raise ValueError(f"Could not find any {color} queue armatures in the Blender template.")
        source_center = sum((obj.matrix_world.translation for obj in templates), Vector()) / len(templates)
        target = world_position((float(queue["x"]), float(queue["y"])), width, height)
        heading = math.radians(float(queue.get("facing_degrees", 0.0)))
        for template in templates:
            duplicate = duplicate_queue_member(template, queue["id"])
            offset = template.matrix_world.translation - source_center
            offset.rotate(Euler((0.0, 0.0, heading)))
            duplicate.location = target + offset
            duplicate.rotation_mode = "XYZ"
            duplicate.rotation_euler.z = heading + math.pi / 2

    frame_end = max(
        [250]
        + [int(move["end_frame"]) for move in movements]
        + [int(key["frame"]) for player in players for key in player.get("keyframes", [])]
    )

    for player_id, obj in assigned.items():
        player = by_id[player_id]
        player_moves = [move for move in movements if move["player"] == player_id]
        remove_generated_tracks(obj)
        for constraint in obj.constraints:
            if constraint.type == "FOLLOW_PATH" and not getattr(constraint, "target", None):
                constraint.mute = True
        motion_action = make_motion_action(obj, player, player_moves, width, height, frame_end)
        add_nla_action(obj, motion_action, "Sketch Path", "Path - " + player_id, 1, frame_end)
        for move in player_moves:
            track_name, source_strip = find_move_nla_strip(obj, move["type"])
            if source_strip is None:
                continue
            track_name.mute = True
            if move["type"] == "SHOT":
                cycle_length = (
                    (source_strip.action_frame_end - source_strip.action_frame_start)
                    * source_strip.scale
                )
                shot_start = int(move["start_frame"])
                pose_start = max(1, shot_start - max(1, round(cycle_length * 0.5)))
                add_template_nla_strip(
                    obj,
                    source_strip,
                    "Sketch Shot Pose " + player_id,
                    "Shooting - " + player_id + " - " + str(move["order"]),
                    pose_start,
                    max(pose_start + 1, shot_start),
                )
                continue
            add_template_nla_strip(
                obj,
                source_strip,
                "Sketch Pose " + player_id,
                move["type"].title() + " - " + player_id,
                int(move["start_frame"]),
                int(move["end_frame"]),
            )
        for move in player_moves:
            if move["type"] in MOVE_NLA_TRACKS and find_move_nla_strip(obj, move["type"])[1] is None:
                print(
                    f"No matching native NLA strip for {move['type']} on {player_id}; "
                    "pose animation skipped."
                )

    animate_saved_shots(movements, width, height)

    ball = bpy.data.objects.get("Floorball1")
    if ball:
        remove_generated_tracks(ball)
        ball_action = make_ball_action(ball, movements, width, height, frame_end, assigned)
        if ball_action:
            add_nla_action(ball, ball_action, "Sketch Ball", "Ball - Exercise", 1, frame_end)
    elif any(move["type"] in ("PASS", "DRIBBLE", "SHOT") for move in movements):
        raise ValueError("Could not find Floorball1 in the Blender scene for ball movement.")

    scene.frame_start = 1
    scene.frame_end = frame_end
    scene.frame_set(1)

    def start_preview():
        if not bpy.app.background and bpy.context.screen and bpy.ops.screen.animation_play.poll():
            bpy.ops.screen.animation_play()
        return None

    bpy.app.timers.register(start_preview, first_interval=0.5)

    print(f"Applied {len(movements)} movement(s) from {exercise_path}.")
    print("Player mapping:", {key: value.name for key, value in assigned.items()})
    print("Run pose uses each player's existing Running NLA strip.")


apply_exercise()
