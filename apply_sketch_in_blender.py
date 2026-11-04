"""Apply a Floorball Exercise Sketch JSON file to the open Blender scene.

Export the exercise as floorball_exercise.json beside the .blend file, open
this script in Blender's Text Editor, and choose Run Script.
"""

import json
import math
import sys
from pathlib import Path

import bpy
from mathutils import Euler, Vector


MOVE_NLA_TRACKS = {
    "RUN": (("Running", None),),
    "BACKRUN": (("Running", None),),
    "DRIBBLE": (("Running", None),),
    "PASS": (("PassingStill", None),),
    "SHOT": (("ShootingStill", None),),
}
TIMELINE_SCALE_VERSION = 3
MOVEMENT_TIME_MULTIPLIER = 1.5
PASS_STILL_ANTICIPATION_FRAMES = 12
RUN_ACTION_ANTICIPATION_FRAMES = 13
IDLE_WITH_BALL_TRACK = "IdleWithBall"
IDLE_WITH_BALL_DURATION_FRAMES = 12


def upgrade_exercise_timeline(exercise):
    source_version = int(exercise.get("version", 1))
    if source_version >= TIMELINE_SCALE_VERSION:
        return

    scale = MOVEMENT_TIME_MULTIPLIER if source_version < 2 else MOVEMENT_TIME_MULTIPLIER / 2

    def scale_frame(frame):
        return 1 + round((int(frame) - 1) * scale)

    for player in exercise.get("players", []):
        for keyframe in player.get("keyframes", []):
            keyframe["frame"] = scale_frame(keyframe["frame"])
    for ball in exercise.get("balls", []):
        if "start_frame" in ball:
            ball["start_frame"] = scale_frame(ball["start_frame"])
    for move in exercise.get("movements", []):
        move["start_frame"] = scale_frame(move["start_frame"])
        move["end_frame"] = scale_frame(move["end_frame"])
    exercise["version"] = TIMELINE_SCALE_VERSION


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


def unhide_collection(collection):
    collection.hide_viewport = False
    collection.hide_render = False
    pending = [bpy.context.view_layer.layer_collection]
    while pending:
        layer_collection = pending.pop()
        if layer_collection.collection == collection:
            layer_collection.exclude = False
            layer_collection.hide_viewport = False
        pending.extend(layer_collection.children)


def unhide_object_tree(obj):
    pending = [obj]
    while pending:
        current = pending.pop()
        current.hide_set(False)
        current.hide_viewport = False
        current.hide_render = False
        for collection in current.users_collection:
            unhide_collection(collection)
        pending.extend(current.children)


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


def duplicate_ball(template, player_id):
    duplicate = template.copy()
    duplicate.data = template.data
    duplicate.name = "SketchBall." + player_id
    duplicate["sketch_generated_ball"] = player_id
    duplicate.animation_data_clear()
    template.users_collection[0].objects.link(duplicate)
    duplicate.matrix_world = template.matrix_world.copy()
    return duplicate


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


def path_fractions(points):
    lengths = [(points[index + 1] - points[index]).length for index in range(len(points) - 1)]
    total = sum(lengths)
    if total <= 0:
        return [index / max(1, len(points) - 1) for index in range(len(points))]

    fractions = [0.0]
    distance = 0.0
    for length in lengths:
        distance += length
        fractions.append(distance / total)
    return fractions


def ball_travel_end(start, end):
    return start + max(1, round((end - start) / 2))


def goal_shot_trajectory(origin, target, goal, ball_radius, ground_height):
    corners = [goal.matrix_world @ Vector(corner) for corner in goal.bound_box]
    minimum = [min(point[axis] for point in corners) for axis in (0, 1)]
    maximum = [max(point[axis] for point in corners) for axis in (0, 1)]
    depth_axis = min((0, 1), key=lambda axis: maximum[axis] - minimum[axis])
    width_axis = 1 - depth_axis
    direction = target[depth_axis] - origin[depth_axis]
    if abs(direction) < 1e-8:
        direction = goal.matrix_world.translation[depth_axis] - origin[depth_axis]
    if abs(direction) < 1e-8:
        return [origin, target]

    toward_back = 1 if direction < 0 else -1
    back_plane = minimum[depth_axis] if toward_back == 1 else maximum[depth_axis]
    width_min = minimum[width_axis] + ball_radius
    width_max = maximum[width_axis] - ball_radius
    corner_width = min(
        (width_min, width_max),
        key=lambda value: abs(value - target[width_axis]),
    )
    top_height = max(point.z for point in corners) - ball_radius
    corner = origin.copy()
    corner[depth_axis] = back_plane + toward_back * ball_radius
    corner[width_axis] = corner_width
    corner.z = top_height
    drop = corner.copy()
    drop.z = ground_height
    return [origin, corner, drop]


def object_matrix_at_frame(obj, frame):
    scene = bpy.context.scene
    previous_frame = scene.frame_current
    try:
        scene.frame_set(frame)
        depsgraph = bpy.context.evaluated_depsgraph_get()
        return obj.evaluated_get(depsgraph).matrix_world.copy()
    finally:
        scene.frame_set(previous_frame)


def object_position_at_frame(obj, frame):
    return object_matrix_at_frame(obj, frame).translation


def ensure_camera(scene, mode, width, height):
    if mode == "top":
        camera_data = bpy.data.cameras.get("Sketch Top Camera")
        if camera_data is None:
            camera_data = bpy.data.cameras.new("Sketch Top Camera")
        camera = bpy.data.objects.get("Sketch Top Camera")
        if camera is None:
            camera = bpy.data.objects.new("Sketch Top Camera", camera_data)
            scene.collection.objects.link(camera)
        camera.data = camera_data
        camera.location = (0.0, 0.0, max(width, height) * 1.5)
        camera.rotation_euler = (0.0, 0.0, 0.0)
        camera.data.type = "ORTHO"
        aspect = scene.render.resolution_x / max(1, scene.render.resolution_y)
        camera.data.ortho_scale = max(width, height * aspect) * 1.08
        camera.data.clip_end = max(100.0, max(width, height) * 4)
        scene.camera = camera
    elif scene.camera is None:
        camera_data = bpy.data.cameras.new("Sketch Perspective Camera")
        camera = bpy.data.objects.new("Sketch Perspective Camera", camera_data)
        scene.collection.objects.link(camera)
        camera.location = (width * 0.65, -height * 0.8, max(width, height) * 0.8)
        target = Vector((0.0, 0.0, 0.0))
        camera.rotation_euler = (target - camera.location).to_track_quat("-Z", "Y").to_euler()
        camera.data.lens = 50
        camera.data.clip_end = max(500.0, max(width, height) * 10)
        scene.camera = camera
    return scene.camera


def render_video_cameras(scene, output_directory):
    scene.render.use_sequencer = False
    scene.render.image_settings.media_type = "VIDEO"
    scene.render.image_settings.file_format = "FFMPEG"
    scene.render.ffmpeg.format = "MPEG4"
    scene.render.ffmpeg.codec = "H264"
    scene.render.ffmpeg.audio_codec = "AAC"
    scene.render.ffmpeg.audio_mixrate = 48000
    for camera_name, output_name in (
        ("OverviewCamera", "overview"),
        ("ActionCamera", "action"),
    ):
        camera = bpy.data.objects.get(camera_name)
        if camera is None or camera.type != "CAMERA":
            raise ValueError(f"Could not find the {camera_name} camera in the Blender template.")
        scene.camera = camera
        scene.frame_set(scene.frame_start)
        scene.render.filepath = str(output_directory / f"{output_name}.mp4")
        bpy.ops.render.render(animation=True, scene=scene.name)


def player_holder_object(player_obj, player_id):
    candidate_names = []
    if player_obj.name.startswith("APlayer"):
        candidate_names.append(player_obj.name.replace("APlayer", "Holder", 1))
    if player_obj.name == "Coach":
        candidate_names.append("Holder")
    if player_obj.get("sketch_coach_id"):
        candidate_names.append(f"SketchCoachPart.{player_id}.Holder")
    for name in candidate_names:
        holder = bpy.data.objects.get(name)
        if holder is not None:
            return holder

    pending = list(player_obj.children)
    while pending:
        child = pending.pop()
        if child.name.rsplit(".", 1)[-1].lower().startswith("holder"):
            return child
        pending.extend(child.children)
    raise ValueError(f"Could not find a Holder object for {player_id}.")


def pass_holder_path(move, start, end, assigned):
    passer_holder = player_holder_object(assigned[move["player"]], move["player"])
    receiver_holder = player_holder_object(
        assigned[move["receiver"]], move["receiver"]
    )
    destination = object_position_at_frame(receiver_holder, end)
    return [
        object_position_at_frame(passer_holder, start),
        destination,
    ]


def shot_start_position(move, ball_moves, width, height, assigned):
    player_obj = assigned[move["player"]]
    holder = player_holder_object(player_obj, move["player"])
    return object_position_at_frame(holder, int(move["start_frame"]))


def closest_path_approach(points, obj, start_frame, end_frame):
    nearest = None
    for frame in range(start_frame, end_frame + 1):
        fraction = (frame - start_frame) / max(1, end_frame - start_frame)
        position = interpolate_path(points, fraction)
        matrix = object_matrix_at_frame(obj, frame)
        distance = (position.xy - matrix.translation.xy).length
        if nearest is None or distance < nearest[0]:
            nearest = (distance, frame, position, matrix)
    return nearest


def path_heading(points, factor, previous_heading, heading_window=0.1, reverse=False):
    step = max(1.0 / max(2, len(points) - 1), heading_window)
    before = interpolate_path(points, max(0.0, factor - step * 0.5))
    after = interpolate_path(points, min(1.0, factor + step * 0.5))
    direction = after - before
    if direction.length_squared < 1e-10:
        return previous_heading

    # The rig faces local +Z; its 90-degree X rotation makes Euler Z the heading plus 90 degrees.
    heading = math.atan2(direction.y, direction.x) + math.pi / 2
    if reverse:
        heading += math.pi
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


def find_move_nla_strip(obj, move_type, running=False):
    if move_type == "PASS":
        return find_nla_strip(obj, "PassingRun" if running else "PassingStill")
    if move_type == "SHOT":
        return find_nla_strip(obj, "ShootingRun" if running else "ShootingStill")
    for track_name, strip_name in MOVE_NLA_TRACKS.get(move_type, ()):
        track, strip = find_nla_strip(obj, track_name, strip_name)
        if strip:
            return track, strip
    return None, None


def active_locomotion_move(move, player_moves, frame=None):
    frame = int(move["start_frame"]) if frame is None else int(frame)
    locomotion_moves = [
        candidate for candidate in player_moves
        if candidate["type"] in ("RUN", "BACKRUN", "DRIBBLE")
    ]
    active = max(
        (
            candidate for candidate in locomotion_moves
            if int(candidate["start_frame"]) <= frame < int(candidate["end_frame"])
        ),
        key=lambda candidate: (candidate["start_frame"], candidate["order"]),
        default=None,
    )
    if active or move["type"] not in ("PASS", "SHOT"):
        return active
    return max(
        (
            candidate for candidate in locomotion_moves
            if 0 <= frame - int(candidate["end_frame"]) <= 6
        ),
        key=lambda candidate: (candidate["end_frame"], candidate["order"]),
        default=None,
    )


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


def add_template_nla_strip(
    obj,
    source_strip,
    track_name,
    strip_name,
    start,
    end,
    speed_multiplier=1.0,
):
    obj.animation_data_create()
    track = obj.animation_data.nla_tracks.new()
    track.name = track_name
    strip = track.strips.new(strip_name, start, source_strip.action)
    strip.action_frame_start = source_strip.action_frame_start
    strip.action_frame_end = source_strip.action_frame_end
    speed_multiplier = max(0.01, float(speed_multiplier))
    strip.scale = source_strip.scale / speed_multiplier
    cycle_length = (
        (source_strip.action_frame_end - source_strip.action_frame_start)
        * strip.scale
    )
    duration = max(0.01, end - start)
    blend_frames = min(8.0, duration / 2)
    strip.blend_in = blend_frames
    strip.blend_out = blend_frames
    if speed_multiplier > 1.0:
        strip.repeat = duration / max(0.01, cycle_length)
    elif duration < cycle_length:
        strip.scale = source_strip.scale * duration / cycle_length
        strip.repeat = 1.0
    else:
        strip.repeat = duration / max(0.01, cycle_length)
    strip.blend_type = source_strip.blend_type
    strip.extrapolation = "NOTHING"
    return strip


def action_fcurves(action, animation_data):
    if hasattr(action, "fcurves"):
        return action.fcurves

    action_slot = getattr(animation_data, "action_slot", None)
    if action_slot is None:
        return ()

    curves = []
    for layer in action.layers:
        for strip in layer.strips:
            if strip.type == "KEYFRAME":
                channelbag = strip.channelbag(action_slot)
                if channelbag is not None:
                    curves.extend(channelbag.fcurves)
    return curves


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
    start_pose = min(initial, key=lambda key: key["frame"]) if initial else player
    obj.location = world_position((start_pose["x"], start_pose["y"]), width, height)
    obj.keyframe_insert(data_path="location", frame=0, group="Path")
    obj.keyframe_insert(data_path="rotation_euler", index=2, frame=0, group="Facing")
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
        heading_window = min(0.25, 4.0 / (end - start))
        move_start_heading = heading
        initial_path_heading = path_heading(
            points,
            0.0,
            move_start_heading,
            heading_window,
            reverse=move["type"] == "BACKRUN",
        )
        heading_offset = move_start_heading - initial_path_heading
        while heading_offset > math.pi:
            heading_offset -= math.tau
        while heading_offset < -math.pi:
            heading_offset += math.tau
        heading_transition_frames = min(6.0, float(end - start))
        steps = max(2, len(points))
        for index in range(steps):
            fraction = index / (steps - 1)
            frame = start + fraction * (end - start)
            obj.location = interpolate_path(points, fraction)
            path_heading_at_frame = path_heading(
                points,
                fraction,
                heading,
                heading_window,
                reverse=move["type"] == "BACKRUN",
            )
            transition = min(
                1.0,
                max(0.0, (frame - start) / heading_transition_frames),
            )
            transition = transition * transition * (3.0 - 2.0 * transition)
            heading = path_heading_at_frame + heading_offset * (1.0 - transition)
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
            move_duration = max(1, int(move["end_frame"]) - int(move["start_frame"]))
            heading_window = min(0.25, 4.0 / move_duration)
            move_heading = path_heading(
                points,
                1.0,
                heading,
                heading_window,
                reverse=move["type"] == "BACKRUN",
            )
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

    for curve in action_fcurves(action, obj.animation_data):
        for key in curve.keyframe_points:
            key.interpolation = "LINEAR"
    obj.animation_data.action = None
    return action


def infer_ball_assignments(moves):
    balls = []
    owners = {}
    pending_transfers = []
    transfer_index = 0
    for move in sorted(moves, key=lambda item: (item["start_frame"], item["order"])):
        start = int(move["start_frame"])
        pending_transfers.sort(key=lambda transfer: (transfer[0], transfer[1]))
        while pending_transfers and pending_transfers[0][0] <= start:
            frame, order, ball_id, receiver = pending_transfers.pop(0)
            owners[ball_id] = (receiver, frame, order)
        if move["type"] not in ("PASS", "DRIBBLE", "SHOT"):
            continue
        candidates = [
            (acquired, index, ball_id)
            for index, (ball_id, (player, acquired, _)) in enumerate(owners.items())
            if player == move["player"] and acquired <= start
        ]
        if not candidates:
            incoming_index = next(
                (
                    index for index, transfer in enumerate(pending_transfers)
                    if transfer[3] == move["player"]
                ),
                None,
            )
            if incoming_index is not None:
                frame, order, ball_id, receiver = pending_transfers.pop(incoming_index)
                owners[ball_id] = (receiver, start, order)
                candidates = [(start, order, ball_id)]
        if candidates:
            ball_id = max(candidates)[2]
        else:
            ball_id = f"Ball{len(balls) + 1}"
            balls.append({
                "id": ball_id,
                "player": move["player"],
                "start_frame": start,
            })
            owners[ball_id] = (move["player"], start, len(owners))
        if move["type"] == "PASS" and move.get("receiver"):
            transfer_index += 1
            transfer_frame = ball_travel_end(
                start, max(start + 1, int(move["end_frame"]))
            )
            pending_transfers.append((
                transfer_frame,
                int(move["order"]) * 10000 + transfer_index,
                ball_id,
                move["receiver"],
            ))
        elif move["type"] == "SHOT":
            owners[ball_id] = (None, start, len(owners))
    return balls


def assign_ball_ids(balls, moves):
    owners = {
        ball["id"]: {
            "player": ball["player"],
            "acquired": int(ball.get("start_frame", 1)),
            "index": index,
        }
        for index, ball in enumerate(balls)
    }
    pending_transfers = []
    transfer_index = 0
    assigned_moves = []
    for move in sorted(moves, key=lambda item: (item["start_frame"], item["order"])):
        start = int(move["start_frame"])
        pending_transfers.sort(key=lambda transfer: (transfer[0], transfer[1]))
        while pending_transfers and pending_transfers[0][0] <= start:
            frame, order, ball_id, receiver = pending_transfers.pop(0)
            state = owners[ball_id]
            state["player"] = receiver
            state["acquired"] = frame
            state["index"] = order
        assigned_move = dict(move)
        if move["type"] not in ("PASS", "DRIBBLE", "SHOT"):
            assigned_moves.append(assigned_move)
            continue
        assigned_move.pop("ball_id", None)
        candidates = [
            (state["acquired"], state["index"], ball_id)
            for ball_id, state in owners.items()
            if state["player"] == move["player"] and state["acquired"] <= start
        ]
        if not candidates:
            incoming_index = next(
                (
                    index for index, transfer in enumerate(pending_transfers)
                    if transfer[3] == move["player"]
                ),
                None,
            )
            if incoming_index is not None:
                frame, order, ball_id, receiver = pending_transfers.pop(incoming_index)
                owners[ball_id] = {
                    "player": receiver,
                    "acquired": start,
                    "index": order,
                }
                candidates = [(start, order, ball_id)]
        if candidates:
            ball_id = max(candidates)[2]
            assigned_move["ball_id"] = ball_id
            if move["type"] == "PASS" and move.get("receiver"):
                transfer_index += 1
                transfer_frame = ball_travel_end(
                    start, max(start + 1, int(move["end_frame"]))
                )
                pending_transfers.append((
                    transfer_frame,
                    int(move["order"]) * 10000 + transfer_index,
                    ball_id,
                    move["receiver"],
                ))
            elif move["type"] == "SHOT":
                owners[ball_id]["player"] = None
        assigned_moves.append(assigned_move)
    return assigned_moves


def make_ball_action(ball, ball_record, moves, width, height, frame_end, assigned):
    ball_id = ball_record["id"]
    ball_moves = [
        move for move in moves
        if move.get("ball_id") == ball_id and move["type"] in ("PASS", "DRIBBLE", "SHOT")
    ]
    for constraint in list(ball.constraints):
        if constraint.name.startswith(("Sketch Dribble Holder ", "Sketch Ball Holder ")):
            ball.constraints.remove(constraint)
    action = bpy.data.actions.new("Sketch Ball Motion")
    ball.animation_data_create()
    ball.animation_data.action = action
    original_scale = ball.scale.copy()
    start_frame = int(ball_record.get("start_frame", 1))
    if start_frame > 1:
        ball.scale = (0.0, 0.0, 0.0)
        ball.keyframe_insert(data_path="scale", frame=0, group="Ball Visibility")
        ball.keyframe_insert(data_path="scale", frame=1, group="Ball Visibility")
        ball.scale = original_scale
        ball.keyframe_insert(data_path="scale", frame=start_frame, group="Ball Visibility")
    owner = ball_record["player"]
    possession_start = start_frame
    possession_intervals = []
    initial_holder = player_holder_object(assigned[owner], owner)
    ball.location = object_position_at_frame(initial_holder, start_frame)
    ball.keyframe_insert(data_path="location", frame=0, group="Ball Path")
    ball.keyframe_insert(data_path="location", frame=start_frame, group="Ball Path")
    goals = [
        obj for obj in bpy.context.scene.objects
        if obj.type == "MESH"
        and obj.name.lower().startswith("goal")
        and "area" not in obj.name.lower()
    ]
    for move in sorted(ball_moves, key=lambda item: (item["start_frame"], item["order"])):
        start = int(move["start_frame"])
        end = max(start + 1, int(move["end_frame"]))
        travel_end = ball_travel_end(start, end)
        if move["type"] == "DRIBBLE":
            continue
        if move["type"] == "PASS":
            if owner:
                possession_intervals.append((owner, possession_start, start))
            owner = None
            points = pass_holder_path(
                move,
                start,
                travel_end,
                assigned,
            )
            owner = move.get("receiver")
            possession_start = travel_end
        else:
            points = [world_position(point, width, height) for point in move["points"]]
        if move["type"] == "SHOT":
            ball_radius = min(ball.dimensions.x, ball.dimensions.y) / 2
            origin = shot_start_position(move, ball_moves, width, height, assigned)
            origin.z = max(ball_radius, origin.z)
            points[0] = origin
            if move.get("outcome", "GOAL") == "GOAL" and goals:
                target = points[-1]
                goal = min(
                    goals,
                    key=lambda obj: (obj.matrix_world.translation.xy - target.xy).length_squared,
                )
                points = goal_shot_trajectory(
                    origin,
                    target,
                    goal,
                    ball_radius,
                    ball_radius,
                )
        if move["type"] == "SHOT":
            if owner:
                possession_intervals.append((owner, possession_start, start))
            owner = None
        for fraction, position in zip(path_fractions(points), points):
            frame = start + fraction * (travel_end - start)
            ball.location = (
                position.x,
                position.y,
                max(min(ball.dimensions.x, ball.dimensions.y) / 2, position.z),
            )
            ball.keyframe_insert(data_path="location", frame=frame, group="Ball Path")
    if owner:
        possession_intervals.append((owner, possession_start, frame_end + 1))
    for index, (player_id, interval_start, interval_end) in enumerate(possession_intervals):
        if interval_end <= interval_start:
            continue
        holder = player_holder_object(assigned[player_id], player_id)
        constraint = ball.constraints.new("COPY_LOCATION")
        constraint.name = f"Sketch Ball Holder {ball_id}.{index}"
        constraint.target = holder
        if interval_start > 1:
            constraint.influence = 0.0
            constraint.keyframe_insert(data_path="influence", frame=interval_start - 1)
        constraint.influence = 1.0
        constraint.keyframe_insert(data_path="influence", frame=interval_start)
        constraint.influence = 0.0
        constraint.keyframe_insert(data_path="influence", frame=interval_end)
    for curve in action_fcurves(action, ball.animation_data):
        for key in curve.keyframe_points:
            key.interpolation = (
                "CONSTANT"
                if curve.data_path.endswith(".influence") or curve.data_path == "scale"
                else "LINEAR"
            )
    ball.animation_data.action = None
    return action


def animate_saved_shots(moves, width, height, assigned):
    goalies = [
        obj for obj in bpy.context.scene.objects
        if obj.type == "ARMATURE" and "goalie" in obj.name.lower()
    ]
    for goalie in goalies:
        if goalie.animation_data:
            for track in list(goalie.animation_data.nla_tracks):
                if track.name.startswith("Sketch Shot Save "):
                    goalie.animation_data.nla_tracks.remove(track)

    shots = [
        move for move in moves
        if move["type"] == "SHOT"
    ]
    if shots and not goalies:
        if any(move.get("outcome", "GOAL") == "SAVE" for move in shots):
            raise ValueError("A shot is marked Saved, but no goalkeeper armature exists in the Blender scene.")
        return

    ball = bpy.data.objects.get("Floorball1")
    ball_radius = min(ball.dimensions.x, ball.dimensions.y) / 2 if ball else 0.075
    goals = [
        obj for obj in bpy.context.scene.objects
        if obj.type == "MESH"
        and obj.name.lower().startswith("goal")
        and "area" not in obj.name.lower()
    ]
    ball_moves = [move for move in moves if move["type"] in ("PASS", "DRIBBLE", "SHOT")]
    for move in shots:
        if not goalies:
            raise ValueError("A shot is marked Saved, but no goalkeeper armature exists in the Blender scene.")
        target = world_position(move["points"][-1], width, height)
        start = int(move["start_frame"])
        end = ball_travel_end(start, max(start + 1, int(move["end_frame"])))
        points = [world_position(point, width, height) for point in move["points"]]
        origin = shot_start_position(move, ball_moves, width, height, assigned)
        origin.z = max(ball_radius, origin.z)
        points[0] = origin
        if move.get("outcome", "GOAL") == "GOAL" and goals:
            goal = min(
                goals,
                key=lambda obj: (obj.matrix_world.translation.xy - target.xy).length_squared,
            )
            points = goal_shot_trajectory(origin, target, goal, ball_radius, ball_radius)

        approaches = [
            closest_path_approach(points, goalie, start, end)
            for goalie in goalies
        ]
        goalie_index = min(range(len(goalies)), key=lambda index: approaches[index][0])
        distance, impact_frame, impact_position, goalie_matrix = approaches[goalie_index]
        if move.get("outcome", "GOAL") != "SAVE" and distance > 1.5:
            continue
        goalie = goalies[goalie_index]
        local_direction = goalie_matrix.inverted().to_3x3() @ (
            impact_position - goalie_matrix.translation
        )
        save_side = "LeftSave" if local_direction.x < 0 else "RightSave"
        source_track, source_strip = find_nla_strip(goalie, save_side)
        if source_strip is None:
            raise ValueError(
                f"Could not find the {save_side} NLA strip on goalkeeper {goalie.name!r} "
                "for a saved shot."
            )
        source_track.mute = True
        cycle_length = (
            (source_strip.action_frame_end - source_strip.action_frame_start)
            * source_strip.scale
        )
        save_end = impact_frame if move.get("outcome", "GOAL") != "SAVE" else end
        start = max(int(move["start_frame"]), round(save_end - max(1.0, cycle_length)))
        add_template_nla_strip(
            goalie,
            source_strip,
            f"Sketch Shot Save {move['order']}",
            f"Saved Shot - {move['order']}",
            start,
            max(start + 1, save_end),
        )


def equipment_material(name, color):
    material = bpy.data.materials.get(name)
    if material is None:
        material = bpy.data.materials.new(name)
    material.diffuse_color = color
    material.use_nodes = True
    material.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = color
    return material


def dribble_arrow_points(points, width, height):
    if len(points) < 2:
        return points[:]
    metric_points = [(point[0] * width, point[1] * height) for point in points]
    segments = []
    total_length = 0.0
    for start, end in zip(metric_points, metric_points[1:]):
        dx, dy = end[0] - start[0], end[1] - start[1]
        length = math.hypot(dx, dy)
        if length == 0:
            continue
        segments.append((start, end, length, total_length))
        total_length += length
    if not segments:
        return points[:]

    straight_tail = min(1.6, total_length)
    sample_count = max(2, int(total_length * 12 / 0.85) + 1)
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
        offset = 0.12 * math.sin(math.tau * distance / 0.85) * tail_factor
        if sample == sample_count - 1:
            offset = 0.0
        x = start[0] + (end[0] - start[0]) * factor - dy * offset
        y = start[1] + (end[1] - start[1]) * factor + dx * offset
        zigzag.append((x / width, y / height))
    zigzag[0] = points[0]
    zigzag[-1] = points[-1]
    return zigzag


def dashed_path_splines(points, dash_length=0.25, gap_length=0.20):
    splines = []
    pattern_length = dash_length + gap_length
    distance_on_path = 0.0
    for start, end in zip(points, points[1:]):
        length = (end - start).length
        if length <= 0:
            continue
        segment_offset = 0.0
        while segment_offset < length:
            pattern_offset = distance_on_path % pattern_length
            drawing = pattern_offset < dash_length
            interval = (dash_length - pattern_offset) if drawing else (pattern_length - pattern_offset)
            interval = max(interval, 1e-6)
            next_offset = min(length, segment_offset + interval)
            if drawing and next_offset > segment_offset:
                splines.append((
                    start.lerp(end, segment_offset / length),
                    start.lerp(end, next_offset / length),
                ))
            distance_on_path += next_offset - segment_offset
            segment_offset = next_offset
    return splines


def animate_frame_zero_visibility(obj):
    obj.hide_viewport = False
    obj.hide_render = False
    obj.keyframe_insert(data_path="hide_viewport", frame=0, group="Frame 0 Overlay")
    obj.keyframe_insert(data_path="hide_render", frame=0, group="Frame 0 Overlay")
    obj.hide_viewport = True
    obj.hide_render = True
    obj.keyframe_insert(data_path="hide_viewport", frame=1, group="Frame 0 Overlay")
    obj.keyframe_insert(data_path="hide_render", frame=1, group="Frame 0 Overlay")
    animation = obj.animation_data
    if animation and animation.action:
        for fcurve in action_fcurves(animation.action, animation):
            for keyframe in fcurve.keyframe_points:
                keyframe.interpolation = "CONSTANT"


def create_arrow_object(scene, name, polylines, material, line_width=0.055):
    curve = bpy.data.curves.new(name + " Curve", "CURVE")
    curve.dimensions = "3D"
    curve.resolution_u = 1
    curve.bevel_depth = line_width / 2
    curve.bevel_resolution = 2
    for points in polylines:
        if len(points) < 2:
            continue
        spline = curve.splines.new("POLY")
        spline.points.add(len(points) - 1)
        for point, position in zip(spline.points, points):
            point.co = (position.x, position.y, position.z, 1.0)
    if not curve.splines:
        bpy.data.curves.remove(curve)
        return None

    obj = bpy.data.objects.new(name, curve)
    scene.collection.objects.link(obj)
    obj.data.materials.append(material)
    obj["sketch_generated_arrow"] = True
    animate_frame_zero_visibility(obj)
    return obj


def create_frame_zero_labels(
    players,
    movements,
    width,
    height,
    show_movement_numbers=True,
):
    scene = bpy.context.scene
    for obj in list(bpy.data.objects):
        if obj.get("sketch_generated_frame0_label"):
            obj_type = obj.type
            data = obj.data
            bpy.data.objects.remove(obj, do_unlink=True)
            if data.users == 0:
                if obj_type == "FONT":
                    bpy.data.curves.remove(data)
                elif obj_type == "MESH":
                    bpy.data.meshes.remove(data)

    player_by_id = {player["id"]: player for player in players}
    text_white = equipment_material("Sketch Frame 0 Label Text", (1.0, 1.0, 1.0, 1.0))
    movement_white = equipment_material("Sketch Frame 0 Movement Number", (1.0, 1.0, 1.0, 1.0))
    segments = 32
    label_height = 2.4

    def add_label(label, position, background, foreground, name, radius=0.38, size=0.42):
        vertices = [
            (
                position.x + radius * math.cos(math.tau * index / segments),
                position.y + radius * math.sin(math.tau * index / segments),
                label_height,
            )
            for index in range(segments)
        ]
        mesh = bpy.data.meshes.new("Sketch Frame 0 Badge " + name)
        mesh.from_pydata(vertices, [], [list(range(segments))])
        mesh.update()
        badge = bpy.data.objects.new("Sketch Frame 0 Badge " + name, mesh)
        scene.collection.objects.link(badge)
        badge.data.materials.append(background)
        badge["sketch_generated_frame0_label"] = True
        animate_frame_zero_visibility(badge)

        text_data = bpy.data.curves.new("Sketch Frame 0 Text " + name, "FONT")
        text_data.body = str(label)
        text_data.align_x = "CENTER"
        text_data.align_y = "CENTER"
        text_data.size = size
        text = bpy.data.objects.new("Sketch Frame 0 Text " + name, text_data)
        text.location = (position.x, position.y, label_height + 0.01)
        text.rotation_euler = (0.0, 0.0, 0.0)
        scene.collection.objects.link(text)
        text.data.materials.append(foreground)
        text["sketch_generated_frame0_label"] = True
        animate_frame_zero_visibility(text)

    for player in players:
        start_pose = min(
            player.get("keyframes", []),
            key=lambda key: key["frame"],
            default=player,
        )
        position = world_position(
            (float(start_pose["x"]), float(start_pose["y"])),
            width,
            height,
        )
        label = "GK" if player.get("role") == "goalkeeper" else str(player["id"])
        if player.get("role") == "coach":
            color_key, color = "Coach", (0.07, 0.07, 0.07, 1.0)
        elif player.get("team") == "B":
            color_key, color = "Blue", (0.14, 0.39, 0.68, 1.0)
        else:
            color_key, color = "Red", (0.77, 0.20, 0.20, 1.0)
        background = equipment_material(
            "Sketch Frame 0 Label " + color_key,
            color,
        )
        add_label(
            label,
            position,
            background,
            text_white,
            str(player["id"]),
        )

    if not show_movement_numbers:
        return
    for move in movements:
        player = player_by_id.get(move["player"])
        if (
            not move.get("show_path", True)
            or (player is not None and not player.get("show_paths", True))
        ):
            continue
        points = move["points"]
        if move["type"] == "DRIBBLE":
            points = dribble_arrow_points(points, width, height)
        elif move["type"] == "SHOT":
            points = [points[0], points[-1]]
        if len(points) < 2:
            continue
        point = points[len(points) // 2]
        position = world_position(point, width, height)
        if move["type"] == "SHOT":
            color_key, color = "Shot", (0.94, 0.08, 0.44, 1.0)
        elif player is None or player.get("role") != "coach":
            if player and player.get("team") == "B":
                color_key, color = "Blue", (0.30, 0.56, 0.88, 1.0)
            else:
                color_key, color = "Red", (0.85, 0.18, 0.18, 1.0)
        else:
            color_key, color = "Coach", (0.07, 0.07, 0.07, 1.0)
        foreground = equipment_material(
            "Sketch Frame 0 Number " + color_key,
            color,
        )
        add_label(
            move["order"],
            position,
            movement_white,
            foreground,
            "Move " + str(move["order"]),
            radius=0.30,
            size=0.36,
        )


def create_movement_arrows(movements, players, queues, width, height):
    scene = bpy.context.scene
    for obj in list(bpy.data.objects):
        if obj.get("sketch_generated_arrow"):
            curve = obj.data if obj.type == "CURVE" else None
            bpy.data.objects.remove(obj, do_unlink=True)
            if curve is not None and curve.users == 0:
                bpy.data.curves.remove(curve)

    player_by_id = {player["id"]: player for player in players}
    materials = {}

    def arrow_material(key, color):
        if key not in materials:
            materials[key] = equipment_material("Sketch Arrow " + key, color)
        return materials[key]

    def add_arrow(name, points, material, dashed=False, line_width=0.055, head_length=0.25, head_width=0.105):
        if len(points) < 2:
            return
        world_points = [world_position(point, width, height) for point in points]
        for point in world_points:
            point.z = 0.08
        delta = world_points[-1] - world_points[-2]
        if delta.length <= 1e-6:
            return
        direction = delta.normalized()
        perpendicular = Vector((-direction.y, direction.x, 0.0))
        head_base = world_points[-1] - direction * head_length
        paths = (
            dashed_path_splines(world_points) if dashed else [world_points]
        )
        arrowhead = (
            [head_base + perpendicular * head_width, world_points[-1]],
            [head_base - perpendicular * head_width, world_points[-1]],
        )
        create_arrow_object(
            scene,
            name,
            [*paths, *arrowhead],
            material,
            line_width,
        )

    for move in movements:
        player = player_by_id.get(move["player"])
        if (
            not move.get("show_path", True)
            or (player is not None and not player.get("show_paths", True))
        ):
            continue
        points = move["points"]
        if move["type"] == "DRIBBLE":
            points = dribble_arrow_points(points, width, height)
        elif move["type"] == "SHOT":
            points = [points[0], points[-1]]
        if len(points) < 2:
            continue
        if move["type"] == "SHOT":
            color_key, color = "Shot", (0.94, 0.08, 0.44, 1.0)
        elif player is None or player.get("role") != "coach":
            if player and player.get("team") == "B":
                color_key, color = "Blue", (0.30, 0.56, 0.88, 1.0)
            else:
                color_key, color = "Red", (0.85, 0.18, 0.18, 1.0)
        else:
            color_key, color = "Coach", (0.07, 0.07, 0.07, 1.0)
        add_arrow(
            "Sketch Movement Arrow " + str(move["order"]),
            points,
            arrow_material(color_key, color),
            dashed=move["type"] in ("PASS", "SHOT"),
        )

    white = arrow_material("Direction", (1.0, 1.0, 1.0, 1.0))
    for player in players:
        if not player.get("show_paths", True):
            continue
        center = world_position((float(player["x"]), float(player["y"])), width, height)
        angle = math.radians(float(player.get("facing_degrees", 0.0)))
        direction = Vector((math.cos(angle), math.sin(angle), 0.0))
        start = center + direction * 0.26
        end = center + direction * 0.50
        add_arrow(
            "Sketch Player Direction " + str(player["id"]),
            [(start.x / width + 0.5, start.y / height + 0.5),
             (end.x / width + 0.5, end.y / height + 0.5)],
            white,
            line_width=0.035,
            head_length=0.13,
            head_width=0.055,
        )

    for queue in queues:
        center = world_position((float(queue["x"]), float(queue["y"])), width, height)
        angle = math.radians(float(queue.get("facing_degrees", 0.0)))
        direction = Vector((math.cos(angle), math.sin(angle), 0.0))
        start = center + direction * 0.56
        end = center + direction * 0.83
        add_arrow(
            "Sketch Queue Direction " + str(queue["id"]),
            [(start.x / width + 0.5, start.y / height + 0.5),
             (end.x / width + 0.5, end.y / height + 0.5)],
            white,
            line_width=0.035,
            head_length=0.13,
            head_width=0.055,
        )


def create_equipment(items, width, height):
    if not items:
        return
    cone_material = equipment_material("Sketch Cone Orange", (1.0, 0.22, 0.025, 1.0))
    ball_material = equipment_material("Sketch Ball White", (0.92, 0.94, 1.0, 1.0))
    for index, item in enumerate(items, start=1):
        x, y, _ = world_position((float(item["x"]), float(item["y"])), width, height)
        if item["type"] == "CONE":
            bpy.ops.mesh.primitive_cone_add(
                vertices=24,
                radius1=0.11,
                radius2=0.015,
                depth=0.24,
                location=(x, y, 0.12),
            )
            objects = [bpy.context.object]
            objects[0].data.materials.append(cone_material)
        else:
            offsets = (
                ((0.0, 0.0),)
                if item["type"] == "BALL"
                else ((-0.07, -0.035), (0.07, -0.035), (0.0, 0.075))
            )
            objects = []
            for offset_x, offset_y in offsets:
                bpy.ops.mesh.primitive_uv_sphere_add(
                    segments=16,
                    ring_count=8,
                    radius=0.075,
                    location=(x + offset_x, y + offset_y, 0.075),
                )
                ball = bpy.context.object
                ball.data.materials.append(ball_material)
                for polygon in ball.data.polygons:
                    polygon.use_smooth = True
                objects.append(ball)

        for object_index, obj in enumerate(objects, start=1):
            obj.name = f"Sketch Equipment {index}.{object_index}"
            obj["sketch_generated_equipment"] = True


def apply_exercise(render_mode=None, render_directory=None):
    exercise_path = find_exercise_file()
    with exercise_path.open("r", encoding="utf-8") as source:
        exercise = json.load(source)
    upgrade_exercise_timeline(exercise)
    if exercise.get("format") != "floorball-exercise":
        raise ValueError("The selected JSON file is not a Floorball Exercise Sketch.")
    if render_mode not in (None, "top", "perspective", "video"):
        raise ValueError(f"Unknown render mode: {render_mode}")
    rendering = render_mode is not None

    scene = bpy.context.scene
    scene.render.fps = int(exercise.get("fps", scene.render.fps))
    scene.render.fps_base = 1.0
    coordinate_system = exercise["coordinate_system"]
    width = float(coordinate_system["rink_width_m"])
    height = float(coordinate_system["rink_height_m"])
    players = exercise["players"]
    queues = exercise.get("queues", [])
    movements = sorted(exercise.get("movements", []), key=lambda move: (move["start_frame"], move["order"]))
    balls = exercise.get("balls")
    if balls is None:
        balls = infer_ball_assignments(movements)
    movements = assign_ball_ids(balls, movements)
    by_id = {player["id"]: player for player in players}
    if len(by_id) != len(players):
        raise ValueError("The sketch contains duplicate player IDs.")
    assigned = {}
    for obj in list(bpy.data.objects):
        if (
            obj.get("sketch_coach_id")
            or obj.get("sketch_generated_player")
            or obj.get("sketch_generated_queue")
            or obj.get("sketch_generated_equipment")
            or obj.get("sketch_generated_ball")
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

    for obj in assigned.values():
        unhide_object_tree(obj)

    create_equipment(exercise.get("equipment", []), width, height)
    create_movement_arrows(movements, players, queues, width, height)
    create_frame_zero_labels(
        players,
        movements,
        width,
        height,
        exercise.get("show_movement_numbers", True),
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
            unhide_object_tree(duplicate)

    frame_end = max(
        [1 if rendering else 250]
        + [int(move["end_frame"]) for move in movements]
        + [int(key["frame"]) for player in players for key in player.get("keyframes", [])]
        + [int(ball.get("start_frame", 1)) for ball in balls]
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
            move_start = int(move["start_frame"])
            animation_start = move_start - 1 if move["type"] in ("PASS", "SHOT") else move_start
            active_run = active_locomotion_move(move, player_moves, animation_start)
            track_name, source_strip = find_move_nla_strip(
                obj,
                move["type"],
                running=active_run is not None,
            )
            if source_strip is None:
                continue
            track_name.mute = True
            if move["type"] in ("PASS", "SHOT"):
                speed_multiplier = 2.0 if active_run else 1.0
                if active_run:
                    pose_start = max(
                        int(active_run["start_frame"]),
                        min(
                            move_start - RUN_ACTION_ANTICIPATION_FRAMES,
                            int(active_run["end_frame"]),
                        ),
                    )
                elif move["type"] == "PASS":
                    pose_start = max(
                        1,
                        move_start - PASS_STILL_ANTICIPATION_FRAMES,
                    )
                else:
                    pose_start = move_start
                move_end = int(move["end_frame"])
                pose_end = max(pose_start + 1, move_end)
                is_shot = move["type"] == "SHOT"
                pose_label = "Shooting" if is_shot else "Passing"
                pose_track = "Sketch Shot Pose " if is_shot else "Sketch Pass Pose "
                if move["type"] == "PASS" and not active_run:
                    idle_track, idle_strip = find_nla_strip(
                        obj, IDLE_WITH_BALL_TRACK
                    )
                    if idle_strip is None:
                        print(
                            f"No {IDLE_WITH_BALL_TRACK} NLA strip on {player_id}; "
                            "idle-with-ball animation skipped."
                        )
                    else:
                        idle_track.mute = True
                        idle_end = pose_start
                        idle_start = max(
                            1,
                            idle_end - IDLE_WITH_BALL_DURATION_FRAMES,
                        )
                        add_template_nla_strip(
                            obj,
                            idle_strip,
                            "Sketch Idle With Ball " + player_id,
                            "Idle with ball - " + player_id + " - " + str(move["order"]),
                            idle_start,
                            idle_end,
                        )
                add_template_nla_strip(
                    obj,
                    source_strip,
                    pose_track + player_id,
                    pose_label + " - " + player_id + " - " + str(move["order"]),
                    pose_start,
                    max(pose_start + 1, pose_end),
                    speed_multiplier=speed_multiplier,
                )
                if is_shot:
                    _, run_strip = find_move_nla_strip(obj, "RUN")
                    next_move_start = min(
                        (
                            int(candidate["start_frame"])
                            for candidate in player_moves
                            if (candidate["start_frame"], candidate["order"])
                            > (move["start_frame"], move["order"])
                        ),
                        default=move_end,
                    )
                    run_end = min(move_end, next_move_start)
                    if run_strip is not None and run_end > pose_end:
                        add_template_nla_strip(
                            obj,
                            run_strip,
                            "Sketch Shot Run " + player_id,
                            "Running after shooting - " + player_id + " - " + str(move["order"]),
                            pose_end,
                            run_end,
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
            move_start = int(move["start_frame"])
            animation_start = move_start - 1 if move["type"] in ("PASS", "SHOT") else move_start
            active_run = active_locomotion_move(move, player_moves, animation_start)
            if move["type"] in MOVE_NLA_TRACKS and find_move_nla_strip(
                obj,
                move["type"],
                running=active_run is not None,
            )[1] is None:
                print(
                    f"No matching native NLA strip for {move['type']} on {player_id}; "
                    "pose animation skipped."
                )

    animate_saved_shots(movements, width, height, assigned)

    ball_template = bpy.data.objects.get("Floorball1")
    if ball_template and balls:
        for index, ball_record in enumerate(balls):
            ball = (
                ball_template
                if index == 0
                else duplicate_ball(ball_template, ball_record["id"])
            )
            remove_generated_tracks(ball)
            ball_action = make_ball_action(
                ball,
                ball_record,
                movements,
                width,
                height,
                frame_end,
                assigned,
            )
            if ball_action:
                add_nla_action(
                    ball,
                    ball_action,
                    "Sketch Ball " + ball_record["id"],
                    "Ball - " + ball_record["id"],
                    1,
                    frame_end,
                )
    elif balls:
        raise ValueError("Could not find Floorball1 in the Blender scene for ball movement.")

    scene.frame_start = 0
    scene.frame_end = frame_end
    scene.frame_set(0)

    def start_preview():
        if not bpy.app.background and bpy.context.screen and bpy.ops.screen.animation_play.poll():
            bpy.ops.screen.animation_play()
        return None

    if not rendering:
        bpy.app.timers.register(start_preview, first_interval=0.5)

    print(f"Applied {len(movements)} movement(s) from {exercise_path}.")
    print("Player mapping:", {key: value.name for key, value in assigned.items()})
    print("Run pose uses each player's existing Running NLA strip.")

    if rendering:
        if not render_directory:
            raise ValueError("A render output directory is required for rendering.")
        output_directory = Path(render_directory)
        output_directory.mkdir(parents=True, exist_ok=True)
        if render_mode == "video":
            render_video_cameras(scene, output_directory)
        else:
            ensure_camera(scene, render_mode, width, height)
            scene.frame_set(0)
            scene.render.image_settings.file_format = "PNG"
            scene.render.filepath = str(
                output_directory / f"{render_mode}_view.png"
            )
            bpy.ops.render.render(write_still=True)


arguments = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
render_mode = None
render_directory = None
if "--render-mode" in arguments:
    render_index = arguments.index("--render-mode")
    if render_index + 2 >= len(arguments):
        raise ValueError("--render-mode requires a mode and output directory.")
    render_mode = arguments[render_index + 1]
    render_directory = arguments[render_index + 2]
elif "--render-animation" in arguments:
    render_index = arguments.index("--render-animation")
    render_mode = "video"
    render_directory = (
        arguments[render_index + 1]
        if render_index + 1 < len(arguments)
        else None
    )
apply_exercise(render_mode, render_directory)
