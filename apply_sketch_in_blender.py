"""Apply a Floorball Exercise Sketch JSON file to the open Blender scene.

Export the exercise as floorball_exercise.json beside the .blend file, open
this script in Blender's Text Editor, and choose Run Script.
"""

import json
import math
import sys
import traceback
from pathlib import Path

import bpy
from mathutils import Euler, Matrix, Vector


MOVE_NLA_TRACKS = {
    "RUN": (("Running", None),),
    "BACKRUN": (("Running", None),),
    "DRIBBLE": (("Running", None),),
    "PASS": (("PassingStill", None),),
    "SHOT": (("ShootingStill", None),),
    "STEAL": (("TakeBack", "TakeBallBw"),),
}
GOALIE_MOVE_NLA_TRACKS = {
    "GOALIE_SIDE_STEP": (("Goalie_crouch_sidewalk", None),),
    "PASS": (("Goalie_throw_crouching", None),),
}
TEMPLATE_ACTION_TRACKS = frozenset(
    {
        "IdleWithBall",
        "RecievingBall",
        "BackhandPass",
        "BackwardRun",
        "PassingRun",
        "ShootingRun",
    }
    | {
        track_name
        for tracks in (*MOVE_NLA_TRACKS.values(), *GOALIE_MOVE_NLA_TRACKS.values())
        for track_name, _strip_name in tracks
    }
)
BALL_TO_SPACE = "BALL_TO_SPACE"
BALL_PICKUP = "BALL_PICKUP"
LOCOMOTION_MOVE_TYPES = ("RUN", "BACKRUN", "DRIBBLE", "GOALIE_SIDE_STEP")
BALL_MOVE_TYPES = ("PASS", "DRIBBLE", "SHOT", "STEAL", BALL_TO_SPACE)
TIMELINE_SCALE_VERSION = 3
MOVEMENT_TIME_MULTIPLIER = 1.5
PASS_STILL_ANTICIPATION_FRAMES = 12
RUN_ACTION_ANTICIPATION_FRAMES = 13
FLIP_PASS_CLEARANCE_METERS = 1.0
GOALIE_SAVE_END_DELAY_FRAMES = 14
GOALIE_SAVE_DURATION_MULTIPLIER = 1.5
GOAL_PLACEMENT_OPTIONS = {"none", "both", "left", "right"}
DEFAULT_GOAL_POSITIONS = {
    "left": (0.1, 0.5),
    "right": (0.9, 0.5),
}
BLENDER_GOAL_VERTICAL_OFFSET_RATIO = 0.012
DEFAULT_LABEL_INTRO_DURATION_SECONDS = 3.0
VIDEO_PLAYBACK_SPEED = 0.6
VIDEO_TEXT_SIZE_MULTIPLIER = 1.5
MAX_TURN_RATE_DEGREES_PER_SECOND = 180.0
FAST_PREVIEW_FRAME_STEP = 8
FAST_PREVIEW_RESOLUTION_SCALE = 0.7
GIF_FRAME_STEP = 3
GIF_RESOLUTION_SCALE = 0.4
GIF_MAX_WIDTH = 800
BALL_DISPLAY_SCALE = 2.0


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
    for ball in exercise.get("balls") or []:
        if "start_frame" in ball:
            ball["start_frame"] = scale_frame(ball["start_frame"])
    for move in exercise.get("movements", []):
        move["start_frame"] = scale_frame(move["start_frame"])
        move["end_frame"] = scale_frame(move["end_frame"])
    for overlay in exercise.get("video_text_overlays", []):
        overlay["start_frame"] = scale_frame(overlay["start_frame"])
        overlay["end_frame"] = scale_frame(overlay["end_frame"])
    exercise["version"] = TIMELINE_SCALE_VERSION


def stretch_exercise_timeline(exercise, scale):
    def scale_frame(frame):
        return 1 + round((int(frame) - 1) * scale)

    for player in exercise.get("players", []):
        for keyframe in player.get("keyframes", []):
            keyframe["frame"] = scale_frame(keyframe["frame"])
    for ball in exercise.get("balls") or []:
        if "start_frame" in ball:
            ball["start_frame"] = scale_frame(ball["start_frame"])
    for move in exercise.get("movements", []):
        move["start_frame"] = scale_frame(move["start_frame"])
        move["end_frame"] = scale_frame(move["end_frame"])
    for overlay in exercise.get("video_text_overlays", []):
        overlay["start_frame"] = scale_frame(overlay["start_frame"])
        overlay["end_frame"] = scale_frame(overlay["end_frame"])


def find_exercise_file():
    blend_path = Path(bpy.data.filepath)
    candidates = [Path.cwd() / "floorball_exercise.json"]
    if blend_path.name:
        candidates.append(blend_path.with_name("floorball_exercise.json"))
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(
        "Could not find floorball_exercise.json beside the .blend file "
        "or in Blender's current working directory."
    )


PLAYER_OBJECT_PREFIXES = {
    "R": "APlayerRed",
    "B": "APlayerBlue",
    "Y": "APlayerYellow",
}
QUEUE_OBJECT_PREFIXES = {
    "R": "RedQueue",
    "B": "BlueQueue",
    "Y": "YellowQueue",
}
QUEUE_IDLE_PLAYER_OBJECTS = {
    "R": "RedIdlePlayer",
    "B": "BlueIdlePlayer",
}
TEAM_NAMES = {"R": "red", "B": "blue", "Y": "yellow"}


def player_objects(team):
    prefix = PLAYER_OBJECT_PREFIXES[team]
    return [
        obj for obj in bpy.context.scene.objects
        if obj.type == "ARMATURE"
        and obj.name.startswith(prefix)
        and obj.name[len(prefix):].isdigit()
    ]


def player_template_object(team):
    prefix = PLAYER_OBJECT_PREFIXES[team]
    for name in (prefix + "1", prefix):
        obj = bpy.data.objects.get(name)
        if obj is not None and obj.type == "ARMATURE":
            return obj
    return None


def set_red_player_jersey_texture(player_obj, number):
    texture_name = f"Red_{number}.png"
    texture = next(
        (
            image for image in bpy.data.images
            if image.name == texture_name or image.name.startswith(texture_name + ".")
        ),
        None,
    )
    if texture is None:
        texture_directories = []
        script_path = globals().get("__file__")
        if script_path:
            texture_directories.append(Path(script_path).resolve().parent)
        blend_path = Path(bpy.data.filepath)
        if blend_path.name:
            texture_directories.append(blend_path.resolve().parent)
        texture_paths = [
            directory / "textures" / texture_name
            for directory in texture_directories
        ]
        texture_path = next((path for path in texture_paths if path.is_file()), None)
        if texture_path is None:
            return
        texture = bpy.data.images.load(str(texture_path), check_existing=True)

    for child in player_obj.children_recursive:
        if child.type != "MESH":
            continue
        for slot in child.material_slots:
            material = slot.material
            if material is None or not material.use_nodes:
                continue
            jersey_node = next(
                (
                    node for node in material.node_tree.nodes
                    if node.type == "TEX_IMAGE"
                    and node.image
                    and node.image.name.startswith("Red_")
                ),
                None,
            )
            if jersey_node is None or jersey_node.image == texture:
                continue

            material_copy = material.copy()
            copied_jersey_node = next(
                node for node in material_copy.node_tree.nodes
                if node.type == "TEX_IMAGE"
                and node.image
                and node.image.name.startswith("Red_")
            )
            copied_jersey_node.image = texture
            slot.link = "OBJECT"
            slot.material = material_copy


def queued_player_objects(team):
    prefix = QUEUE_OBJECT_PREFIXES[team]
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
    def remap_constraint(constraint):
        if hasattr(constraint, "target") and constraint.target in copies:
            constraint.target = copies[constraint.target]
        for target in getattr(constraint, "targets", []):
            if target.target in copies:
                target.target = copies[target.target]

    for duplicate in copies.values():
        for modifier in duplicate.modifiers:
            if hasattr(modifier, "object") and modifier.object in copies:
                modifier.object = copies[modifier.object]
        for constraint in duplicate.constraints:
            remap_constraint(constraint)
        for pose_bone in getattr(getattr(duplicate, "pose", None), "bones", []):
            for constraint in pose_bone.constraints:
                remap_constraint(constraint)


def attach_copied_sticks_to_hand_bones(copies):
    for source, duplicate in copies.items():
        if source.type != "MESH" or "stick" not in source.name.casefold():
            continue
        armature_constraint = next(
            (
                constraint for constraint in source.constraints
                if constraint.type == "ARMATURE"
            ),
            None,
        )
        target = next(
            (
                target for target in armature_constraint.targets
                if target.target in copies and target.subtarget
            ),
            None,
        ) if armature_constraint else None
        if target is None:
            continue
        source_rig = target.target
        duplicate_rig = copies[source_rig]
        source_bone = source_rig.pose.bones.get(target.subtarget)
        if source_bone is None or duplicate_rig.pose.bones.get(target.subtarget) is None:
            raise ValueError(
                f"Stick {source.name!r} refers to missing hand bone "
                f"{target.subtarget!r}."
            )
        bone_world = source_rig.matrix_world @ source_bone.matrix
        stick_in_bone_space = bone_world.inverted() @ source.matrix_world
        duplicate.animation_data_clear()
        duplicate.parent = duplicate_rig
        duplicate.parent_type = "BONE"
        duplicate.parent_bone = target.subtarget
        duplicate.matrix_parent_inverse = Matrix.Identity(4)
        duplicate.matrix_basis = stick_in_bone_space
        for constraint in list(duplicate.constraints):
            if constraint.type == "ARMATURE":
                duplicate.constraints.remove(constraint)


def duplicate_player(template, number=None, player_id=None):
    sources = []
    related_armatures = {}
    pending = [template]
    while pending:
        source = pending.pop()
        if source in sources:
            continue
        sources.append(source)
        pending.extend(source.children)
        if source.type == "ARMATURE":
            for candidate in bpy.context.scene.objects:
                if candidate in sources or candidate is source:
                    continue
                uses_armature = any(
                    modifier.type == "ARMATURE" and modifier.object is source
                    for modifier in candidate.modifiers
                )
                if uses_armature:
                    related_armatures[candidate] = source
                    pending.append(candidate)

    copies = {}
    world_matrices = {source: source.matrix_world.copy() for source in sources}
    collection = template.users_collection[0]
    if number is not None:
        prefix = template.name.rstrip("0123456789")
        root_name = f"{prefix}{number}"
    else:
        root_name = f"SketchUnnumbered.{player_id}"
    for source in sources:
        duplicate = source.copy()
        if source.data:
            duplicate.data = source.data
        duplicate.name = (
            root_name if source == template
            else f"{root_name}Part.{source.name}"
        )
        duplicate["sketch_generated_player"] = True
        if source == template:
            duplicate["sketch_player_template_name"] = template.name
        collection.objects.link(duplicate)
        copies[source] = duplicate
    for source, duplicate in copies.items():
        if source.parent in copies:
            duplicate.parent = copies[source.parent]
            duplicate.matrix_parent_inverse = source.matrix_parent_inverse.copy()
            duplicate.matrix_basis = source.matrix_basis.copy()
            continue

        related_parent = related_armatures.get(source)
        duplicate.parent = copies.get(related_parent)
        if duplicate.parent is None:
            duplicate.matrix_world = world_matrices[source]
        else:
            duplicate.matrix_parent_inverse = duplicate.parent.matrix_world.inverted()
            duplicate.matrix_basis = world_matrices[source]
    remap_copied_object_references(copies)
    attach_copied_sticks_to_hand_bones(copies)
    return copies[template]


def goalie_object(team):
    team_name = "red" if team == "R" else "blue"
    preferred_name = f"{team_name}_goalie"
    armatures = [
        obj for obj in bpy.context.scene.objects
        if obj.type == "ARMATURE"
    ]
    return next(
        (
            obj for obj in armatures
            if obj.name.lower() == preferred_name
        ),
        next(
            (
                obj for obj in armatures
                if "goalie" in obj.name.lower()
                and team_name in obj.name.lower()
            ),
            None,
        ),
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
    related_armatures = {}
    pending = [template]
    while pending:
        source = pending.pop()
        if source in sources:
            continue
        sources.append(source)
        pending.extend(source.children)
        if source.type == "ARMATURE":
            for candidate in bpy.context.scene.objects:
                if candidate in sources or candidate is source:
                    continue
                uses_armature = any(
                    modifier.type == "ARMATURE" and modifier.object is source
                    for modifier in candidate.modifiers
                )
                if uses_armature:
                    related_armatures[candidate] = source
                    pending.append(candidate)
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
        parent = source.parent if source.parent in copies else related_armatures.get(source)
        duplicate.parent = copies.get(parent)
        duplicate.matrix_world = world_matrices[source]
    remap_copied_object_references(copies)
    attach_copied_sticks_to_hand_bones(copies)
    return copies[template]


def duplicate_ball(template, player_id):
    duplicate = template.copy()
    duplicate.data = template.data
    duplicate.name = "SketchBall." + player_id
    duplicate["sketch_generated_ball"] = player_id
    duplicate.animation_data_clear()
    template.users_collection[0].objects.link(duplicate)
    duplicate.matrix_world = template.matrix_world.copy()
    duplicate.scale = template.scale.copy()
    return duplicate


def world_position(point, width, height):
    return Vector(((point[0] - 0.5) * width, (point[1] - 0.5) * height, 0.0))


def set_world_location(obj, position):
    local_position = position
    if obj.parent is not None:
        parent_transform = obj.parent.matrix_world @ obj.matrix_parent_inverse
        local_position = parent_transform.inverted() @ position
    obj.location = local_position


def place_goals(placement, width, height, goal_positions, goal_rotations=None):
    if not isinstance(placement, str) or placement not in GOAL_PLACEMENT_OPTIONS:
        raise ValueError(f"Unknown goal placement: {placement!r}")
    if goal_rotations is None:
        goal_rotations = {}
    if not isinstance(goal_rotations, dict) or any(
        side not in ("left", "right")
        or isinstance(degrees, bool)
        or not isinstance(degrees, (int, float))
        or not math.isfinite(degrees)
        for side, degrees in goal_rotations.items()
    ):
        raise ValueError("The exercise contains invalid goal rotations.")

    goals = [
        obj for obj in bpy.context.scene.objects
        if obj.type == "MESH"
        and obj.name.lower().startswith("goal")
        and "area" not in obj.name.lower()
    ]
    if placement != "none" and len(goals) != 2:
        raise ValueError(
            f"Goal placement {placement!r} requires two goal meshes; found {len(goals)}."
        )
    if placement != "none":
        if not isinstance(goal_positions, dict) or set(goal_positions) != {"left", "right"}:
            raise ValueError("The exercise contains invalid goal positions.")
        for side, point in goal_positions.items():
            if (
                not isinstance(point, (list, tuple))
                or len(point) != 2
                or any(
                    isinstance(coordinate, bool)
                    or not isinstance(coordinate, (int, float))
                    or not math.isfinite(coordinate)
                    or not 0.0 <= coordinate <= 1.0
                    for coordinate in point
                )
            ):
                raise ValueError(f"The exercise contains an invalid {side} goal position.")
    if len(goals) == 2:
        if {goal.get("sketch_goal_side") for goal in goals} != {"left", "right"}:
            for index, goal in enumerate(
                sorted(goals, key=lambda obj: obj.matrix_world.translation.x)
            ):
                goal["sketch_goal_side"] = "left" if index == 0 else "right"
        goals.sort(key=lambda obj: obj["sketch_goal_side"])

    for goal in goals:
        on_left = goal.get("sketch_goal_side") == "left"
        should_show = (
            placement == "both"
            or placement == ("left" if on_left else "right")
        )
        goal.hide_set(not should_show)
        goal.hide_viewport = not should_show
        goal.hide_render = not should_show
        if not should_show:
            continue

        base_rotation = goal.get("sketch_original_rotation")
        if base_rotation is None:
            base_rotation = list(goal.rotation_euler)
            goal["sketch_original_rotation"] = base_rotation
        goal.rotation_euler = Euler(
            (
                base_rotation[0],
                base_rotation[1],
                base_rotation[2]
                + (math.pi if on_left else 0.0)
                + math.radians(goal_rotations.get(
                    "left" if on_left else "right",
                    0.0,
                )),
            ),
            goal.rotation_mode,
        )
        corners = [goal.matrix_world @ Vector(corner) for corner in goal.bound_box]
        minimum_x = min(point.x for point in corners)
        maximum_x = max(point.x for point in corners)
        minimum_y = min(point.y for point in corners)
        maximum_y = max(point.y for point in corners)
        goal_position = world_position(
            goal_positions["left" if on_left else "right"],
            width,
            height,
        )
        goal_position.y += height * BLENDER_GOAL_VERTICAL_OFFSET_RATIO
        matrix = goal.matrix_world.copy()
        matrix.translation += Vector((
            goal_position.x - (minimum_x + maximum_x) / 2,
            goal_position.y - (minimum_y + maximum_y) / 2,
            0.0,
        ))
        goal.matrix_world = matrix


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


def steal_transfer_frame(move):
    start = int(move["start_frame"])
    end = max(start + 1, int(move["end_frame"]))
    return ball_travel_end(start, end)


def ball_move_frames(move):
    start = int(move["start_frame"])
    end = max(start + 1, int(move["end_frame"]))
    return start, ball_travel_end(start, end)


def add_initial_pass_lead_in(movements, anticipation_frames):
    if not movements or movements[0]["type"] != "PASS":
        return 0
    if movements[0].get("start_at_playhead"):
        return 0
    start = int(movements[0]["start_frame"])
    lead_in = max(0, anticipation_frames - max(0, start - 1))
    for move in movements:
        move["start_frame"] = int(move["start_frame"]) + lead_in
        move["end_frame"] = int(move["end_frame"]) + lead_in
    return lead_in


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
    corner_width = max(width_min, min(width_max, target[width_axis]))
    top_height = max(point.z for point in corners) - ball_radius
    front_plane = maximum[depth_axis] if toward_back == 1 else minimum[depth_axis]
    entry = origin.copy()
    entry[depth_axis] = front_plane - toward_back * ball_radius
    entry[width_axis] = corner_width
    entry.z = top_height
    corner = origin.copy()
    corner[depth_axis] = back_plane + toward_back * ball_radius
    corner[width_axis] = corner_width
    corner.z = top_height
    drop = corner.copy()
    drop.z = ground_height
    return [origin, entry, corner, drop]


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


def configure_video_output(scene, fast_preview=False):
    scene.render.use_sequencer = False
    scene.render.fps_base = 1.0
    scene.frame_step = FAST_PREVIEW_FRAME_STEP if fast_preview else 1
    if fast_preview:
        scene.render.image_settings.media_type = "IMAGE"
        scene.render.image_settings.file_format = "JPEG"
        scene.render.image_settings.color_mode = "RGB"
        scene.render.image_settings.quality = 95
        scene.render.use_file_extension = True
        return
    scene.render.image_settings.media_type = "VIDEO"
    scene.render.image_settings.file_format = "FFMPEG"
    scene.render.ffmpeg.format = "MPEG4"
    scene.render.ffmpeg.codec = "H264"
    scene.render.ffmpeg.audio_codec = "AAC"
    scene.render.ffmpeg.audio_mixrate = 48000


def render_video_camera(scene, camera, output_path, fast_preview=False):
    configure_video_output(scene, fast_preview)
    camera_markers = [
        (marker, marker.camera)
        for marker in scene.timeline_markers
        if marker.camera is not None
    ]
    previous_camera = scene.camera
    previous_use_preview_range = scene.use_preview_range
    try:
        for marker, _ in camera_markers:
            marker.camera = camera
        scene.frame_set(scene.frame_start)
        scene.camera = camera
        if fast_preview:
            scene.use_preview_range = False
        viewport_output_path = (
            output_path.parent
            / f"viewport_{output_path.stem}_frames"
            / output_path.stem
            if fast_preview
            else output_path
        )
        if fast_preview:
            viewport_output_path.parent.mkdir(parents=True, exist_ok=True)
        scene.render.filepath = str(viewport_output_path)
        if fast_preview:
            window = bpy.context.window
            if window is None:
                raise RuntimeError(
                    "Viewport preview rendering requires Blender to run with its UI."
                )
            area = next(
                (area for area in window.screen.areas if area.type == "VIEW_3D"),
                None,
            )
            if area is None:
                raise RuntimeError(
                    "Viewport preview rendering requires a 3D Viewport area."
                )
            region = next(
                (region for region in area.regions if region.type == "WINDOW"),
                None,
            )
            if region is None:
                raise RuntimeError(
                    "Could not find a renderable region in the 3D Viewport."
                )
            space = area.spaces.active
            previous_view = space.region_3d.view_perspective
            previous_shading = space.shading.type
            previous_overlays = space.overlay.show_overlays
            try:
                space.region_3d.view_perspective = "CAMERA"
                space.shading.type = "RENDERED"
                space.overlay.show_overlays = False
                with bpy.context.temp_override(
                    window=window,
                    area=area,
                    region=region,
                ):
                    result = bpy.ops.render.opengl(
                        animation=True,
                        view_context=True,
                    )
                if "FINISHED" not in result:
                    raise RuntimeError(
                        f"Blender viewport rendering did not finish: {result}"
                    )
            finally:
                space.region_3d.view_perspective = previous_view
                space.shading.type = previous_shading
                space.overlay.show_overlays = previous_overlays
            rendered_frames = tuple(
                viewport_output_path.parent.glob(f"{viewport_output_path.name}*.jpg")
            )
            frame_span = scene.frame_end - scene.frame_start
            expected_frame_count = (
                (frame_span + scene.frame_step - 1) // scene.frame_step
            ) + 1
            if len(rendered_frames) != expected_frame_count:
                raise RuntimeError(
                    "Blender viewport rendering created "
                    f"{len(rendered_frames)} of {expected_frame_count} expected "
                    f"frame images in {viewport_output_path.parent}."
                )
        else:
            bpy.ops.render.render(animation=True, scene=scene.name)
    finally:
        for marker, marker_camera in camera_markers:
            marker.camera = marker_camera
        scene.use_preview_range = previous_use_preview_range
        scene.camera = previous_camera


def render_overview_gif_camera(scene, camera, output_directory):
    scene.render.use_sequencer = False
    scene.render.fps_base = 1.0
    scene.frame_step = GIF_FRAME_STEP
    scene.render.image_settings.media_type = "IMAGE"
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.use_file_extension = True
    frame_directory = output_directory / "overview_frames"
    frame_directory.mkdir(parents=True, exist_ok=True)
    camera_markers = [
        (marker, marker.camera)
        for marker in scene.timeline_markers
        if marker.camera is not None
    ]
    previous_camera = scene.camera
    try:
        for marker, _ in camera_markers:
            marker.camera = camera
        scene.camera = camera
        scene.frame_set(scene.frame_start)
        scene.render.filepath = str(frame_directory / "overview_")
        bpy.ops.render.render(animation=True, scene=scene.name)
    finally:
        for marker, marker_camera in camera_markers:
            marker.camera = marker_camera
        scene.camera = previous_camera


def render_still_camera(
    scene,
    camera,
    output_path,
    frame,
    show_labels=True,
    show_arrows=False,
    orient_labels_to_camera=False,
    visible_player_ids=None,
    player_objects=None,
):
    scene.render.use_sequencer = False
    scene.render.image_settings.media_type = "IMAGE"
    scene.render.image_settings.file_format = "PNG"
    scene.render.use_file_extension = True
    camera_markers = [
        (marker, marker.camera)
        for marker in scene.timeline_markers
        if marker.camera is not None
    ]
    arrow_shadow_states = [
        (obj, obj.visible_shadow)
        for obj in scene.objects
        if obj.get("sketch_generated_arrow")
    ]
    arrow_visibility_states = [
        (obj, obj.hide_render)
        for obj, _visible_shadow in arrow_shadow_states
    ]
    arrow_visibility_curves = [
        (curve, curve.mute)
        for obj, _hide_render in arrow_visibility_states
        if obj.animation_data and obj.animation_data.action
        for curve in action_fcurves(obj.animation_data.action, obj.animation_data)
        if curve.data_path == "hide_render"
    ]
    label_shadow_states = [
        (obj, obj.visible_shadow)
        for obj in scene.objects
        if obj.get("sketch_generated_frame0_label")
    ]
    label_rotation_states = [
        (obj, obj.rotation_euler.copy())
        for obj, _visible_shadow in label_shadow_states
        if orient_labels_to_camera and obj.type == "MESH"
    ]
    label_collection_states = [
        (obj, tuple(obj.users_collection))
        for obj, _ in label_shadow_states
    ] if not show_labels else []
    previous_camera = scene.camera
    try:
        for marker, _ in camera_markers:
            marker.camera = camera
        for curve, _ in arrow_visibility_curves:
            curve.mute = True
        scene.frame_set(frame)
        scene.camera = camera
        if show_arrows:
            for obj, _ in arrow_visibility_states:
                obj.hide_render = False
        else:
            for obj, _ in arrow_visibility_states:
                obj.hide_render = True
        for label, _rotation in label_rotation_states:
            label.rotation_euler = camera.rotation_euler.copy()
        if visible_player_ids is not None:
            visible_player_ids = set(visible_player_ids)
            for player_id, root in (player_objects or {}).items():
                pending = [root]
                while pending:
                    obj = pending.pop()
                    obj.hide_render = player_id not in visible_player_ids
                    pending.extend(obj.children)
            for obj in bpy.data.objects:
                player_id = obj.get("sketch_player_id")
                if obj.get("sketch_generated_frame0_label") and player_id is not None:
                    obj.hide_render = player_id not in visible_player_ids
        for obj, collections in label_collection_states:
            for collection in collections:
                collection.objects.unlink(obj)
        for obj, _ in arrow_shadow_states:
            obj.visible_shadow = False
        for obj, _ in label_shadow_states:
            obj.visible_shadow = False
        scene.render.filepath = str(output_path.with_suffix(""))
        bpy.ops.render.render(write_still=True, scene=scene.name)
    finally:
        for marker, marker_camera in camera_markers:
            marker.camera = marker_camera
        for obj, visible_shadow in arrow_shadow_states:
            obj.visible_shadow = visible_shadow
        for obj, visible_shadow in label_shadow_states:
            obj.visible_shadow = visible_shadow
        for label, rotation in label_rotation_states:
            label.rotation_euler = rotation
        for obj, collections in label_collection_states:
            for collection in collections:
                collection.objects.link(obj)
        for curve, mute in arrow_visibility_curves:
            curve.mute = mute
        for obj, hide_render in arrow_visibility_states:
            obj.hide_render = hide_render
        scene.camera = previous_camera


def render_video_cameras(scene, output_directory, fast_preview=False):
    labels = [
        obj for obj in scene.objects
        if obj.get("sketch_generated_frame0_label") and obj.type == "MESH"
    ]
    original_rotations = [
        (obj, obj.rotation_euler.copy())
        for obj in labels
    ]
    label_shadow_states = [
        (obj, obj.visible_shadow)
        for obj in labels
    ]
    previous_frame = scene.frame_current
    arrows = [
        obj for obj in scene.objects
        if obj.get("sketch_generated_arrow")
    ]
    original_arrow_visibility = [
        (obj, obj.hide_render)
        for obj in arrows
    ]
    original_arrow_viewport_visibility = [
        (obj, obj.hide_get())
        for obj in arrows
    ] if fast_preview else []
    arrow_visibility_curves = [
        (curve, curve.mute)
        for obj in arrows
        if obj.animation_data and obj.animation_data.action
        for curve in action_fcurves(obj.animation_data.action, obj.animation_data)
        if curve.data_path == "hide_render"
    ]
    try:
        for label in labels:
            label.visible_shadow = False
        for camera_name, output_name in (
            ("OverviewCamera", "overview"),
            ("ActionCamera", "action"),
        ):
            camera = get_render_camera(camera_name)
            for arrow in arrows:
                arrow.hide_render = True
                if fast_preview:
                    arrow.hide_set(True)
            for curve, _ in arrow_visibility_curves:
                curve.mute = True
            if camera_name == "ActionCamera":
                for label in labels:
                    label.rotation_euler = camera.rotation_euler.copy()
            render_video_camera(
                scene,
                camera,
                output_directory / f"{output_name}.mp4",
                fast_preview,
            )
    finally:
        for label, rotation in original_rotations:
            label.rotation_euler = rotation
        for label, visible_shadow in label_shadow_states:
            label.visible_shadow = visible_shadow
        for curve, mute in arrow_visibility_curves:
            curve.mute = mute
        scene.frame_set(previous_frame)
        for arrow, hide_render in original_arrow_visibility:
            arrow.hide_render = hide_render
        for arrow, hidden in original_arrow_viewport_visibility:
            arrow.hide_set(hidden)


def render_custom_exercise_cameras(scene, output_directory):
    output_directory = Path(output_directory)
    output_directory.mkdir(parents=True, exist_ok=True)
    output_paths = (
        output_directory / "overview.mp4",
        output_directory / "action.mp4",
    )
    for output_path in output_paths:
        try:
            output_path.unlink()
        except FileNotFoundError:
            pass

    render_video_cameras(scene, output_directory)
    missing_outputs = [str(path) for path in output_paths if not path.is_file()]
    if missing_outputs:
        raise FileNotFoundError(
            "Blender did not create the expected custom render(s): "
            + ", ".join(missing_outputs)
        )


def get_render_camera(camera_name):
    camera = bpy.data.objects.get(camera_name)
    if camera is None or camera.type != "CAMERA":
        raise ValueError(f"Could not find the {camera_name} camera in the Blender template.")
    return camera


def player_holder_object(player_obj, player_id):
    generated_holder = bpy.data.objects.get(f"Sketch Ball Holder {player_id}")
    if generated_holder is not None:
        return generated_holder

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


def flip_pass_trajectory(points):
    if len(points) < 2:
        return points[:]
    start, end = points[0], points[-1]
    trajectory = []
    sample_count = 17
    for index in range(sample_count):
        fraction = index / (sample_count - 1)
        position = start.lerp(end, fraction)
        position.z += (
            4
            * FLIP_PASS_CLEARANCE_METERS
            * fraction
            * (1 - fraction)
        )
        trajectory.append(position)
    return trajectory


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


def find_move_nla_strip(obj, move_type, running=False, goalkeeper=False):
    if goalkeeper and move_type in GOALIE_MOVE_NLA_TRACKS:
        for track_name, strip_name in GOALIE_MOVE_NLA_TRACKS[move_type]:
            track, strip = find_nla_strip(obj, track_name, strip_name)
            if strip:
                return track, strip
        return None, None
    if move_type == "PASS":
        return find_nla_strip(obj, "PassingRun" if running else "PassingStill")
    if move_type == "SHOT":
        return find_nla_strip(obj, "ShootingRun" if running else "ShootingStill")
    for track_name, strip_name in MOVE_NLA_TRACKS.get(move_type, ()):
        track, strip = find_nla_strip(obj, track_name, strip_name)
        if strip:
            return track, strip
    return None, None


def active_locomotion_move(move, player_moves, frame=None, time_scale=1.0):
    frame = int(move["start_frame"]) if frame is None else int(frame)
    locomotion_moves = [
        candidate for candidate in player_moves
        if candidate["type"] in LOCOMOTION_MOVE_TYPES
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
            if 0 <= frame - int(candidate["end_frame"]) <= round(6 * time_scale)
        ),
        key=lambda candidate: (candidate["end_frame"], candidate["order"]),
        default=None,
    )


def locomotion_blend_overrides(move, player_moves):
    if move["type"] not in LOCOMOTION_MOVE_TYPES:
        return None, None

    move_order = (int(move["start_frame"]), int(move["order"]))
    start = int(move["start_frame"])
    end = int(move["end_frame"])
    previous_move = any(
        candidate["type"] in LOCOMOTION_MOVE_TYPES
        and (int(candidate["start_frame"]), int(candidate["order"])) < move_order
        and 0 <= start - int(candidate["end_frame"]) <= 1
        for candidate in player_moves
    )
    next_move = any(
        candidate["type"] in LOCOMOTION_MOVE_TYPES
        and (int(candidate["start_frame"]), int(candidate["order"])) > move_order
        and 0 <= int(candidate["start_frame"]) - end <= 1
        for candidate in player_moves
    )
    return (0.0 if previous_move else None, 0.0 if next_move else None)


def remove_generated_tracks(obj):
    if not obj.animation_data:
        return
    for track in list(obj.animation_data.nla_tracks):
        if track.name.startswith("Sketch "):
            obj.animation_data.nla_tracks.remove(track)


def mute_template_action_tracks(obj):
    if not obj.animation_data:
        return
    for track in obj.animation_data.nla_tracks:
        if track.name in TEMPLATE_ACTION_TRACKS:
            track.mute = True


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
    playback_speed=1.0,
    loop=True,
    blend_in_frames=None,
    blend_out_frames=None,
):
    obj.animation_data_create()
    track = obj.animation_data.nla_tracks.new()
    track.name = track_name
    strip = track.strips.new(strip_name, start, source_strip.action)
    strip.action_frame_start = source_strip.action_frame_start
    strip.action_frame_end = source_strip.action_frame_end
    playback_speed = max(0.01, float(playback_speed))
    speed_multiplier = max(0.01, float(speed_multiplier) * playback_speed)
    strip.scale = source_strip.scale / speed_multiplier
    cycle_length = (
        (source_strip.action_frame_end - source_strip.action_frame_start)
        * strip.scale
    )
    duration = max(0.01, end - start)
    default_blend_frames = min(8.0 / playback_speed, duration / 2)
    strip.blend_in = (
        default_blend_frames if blend_in_frames is None else blend_in_frames
    )
    strip.blend_out = (
        default_blend_frames if blend_out_frames is None else blend_out_frames
    )
    if not loop:
        strip.repeat = 1.0
        if duration < cycle_length:
            strip.scale *= duration / cycle_length
    elif speed_multiplier > 1.0:
        strip.repeat = duration / max(0.01, cycle_length)
    elif duration < cycle_length:
        strip.scale = source_strip.scale * duration / cycle_length
        strip.repeat = 1.0
    else:
        strip.repeat = duration / max(0.01, cycle_length)
    strip.blend_type = source_strip.blend_type
    strip.extrapolation = "NOTHING"
    return strip


def ball_possession_intervals(ball_record, ball_moves, frame_end):
    owner = ball_record["player"]
    possession_start = int(ball_record.get("start_frame", 1))
    intervals = []
    for move in sorted(ball_moves, key=lambda item: (item["start_frame"], item["order"])):
        start = int(move["start_frame"])
        if move["type"] == "DRIBBLE":
            continue
        if move["type"] == "PASS":
            start, travel_end = ball_move_frames(move)
        elif move["type"] == "STEAL":
            travel_end = steal_transfer_frame(move)
        if owner:
            intervals.append((owner, possession_start, start))
        if move["type"] == "PASS":
            owner = move.get("receiver")
            possession_start = travel_end
        elif move["type"] == "STEAL":
            owner = move["player"]
            possession_start = travel_end
        elif move["type"] == BALL_PICKUP:
            owner = move["player"]
            possession_start = start
        else:
            owner = None
    if owner:
        intervals.append((owner, possession_start, frame_end + 1))
    return intervals


def idle_with_ball_intervals(ball_records, movements, frame_end, time_scale=1.0):
    anticipation_frames = round(PASS_STILL_ANTICIPATION_FRAMES * time_scale)
    intervals_by_player = {}
    for ball_record in ball_records:
        ball_id = ball_record["id"]
        ball_moves = [
            move for move in movements
            if move.get("ball_id") == ball_id
            and move["type"] in (*BALL_MOVE_TYPES, BALL_PICKUP)
        ]
        incoming_starts = {}
        for move in ball_moves:
            if move["type"] != "PASS" or not move.get("receiver"):
                continue
            pass_start, arrival = ball_move_frames(move)
            key = (move["receiver"], arrival)
            start = max(pass_start, arrival - anticipation_frames)
            incoming_starts[key] = min(incoming_starts.get(key, start), start)

        for player_id, start, end in ball_possession_intervals(
            ball_record,
            ball_moves,
            frame_end,
        ):
            if player_id is None:
                continue
            start = incoming_starts.get((player_id, start), start)
            if any(
                move["type"] == "PASS"
                and move["player"] == player_id
                and int(move["start_frame"]) == end
                for move in ball_moves
            ):
                end = max(start, end - anticipation_frames)
            if end > start:
                intervals_by_player.setdefault(player_id, []).append((start, end))

    for player_id, intervals in intervals_by_player.items():
        merged = []
        for start, end in sorted(intervals):
            if merged and start <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], end))
            else:
                merged.append((start, end))
        intervals_by_player[player_id] = merged
    return intervals_by_player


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


def limit_heading_change(previous_heading, target_heading, time_scale=1.0):
    delta = target_heading - previous_heading
    while delta > math.pi:
        delta -= math.tau
    while delta < -math.pi:
        delta += math.tau
    max_delta = (
        math.radians(MAX_TURN_RATE_DEGREES_PER_SECOND)
        / max(0.1, time_scale)
        / max(1, bpy.context.scene.render.fps)
    )
    delta = max(-max_delta, min(max_delta, delta))
    return previous_heading + delta


def make_motion_action(obj, player, moves, width, height, frame_end, time_scale=1.0):
    action = bpy.data.actions.new("Sketch Motion - " + player["id"])
    obj.animation_data_create()
    obj.animation_data.action = action
    obj.rotation_mode = "XYZ"
    heading = obj.rotation_euler.z
    if "facing_degrees" in player:
        heading = math.radians(float(player["facing_degrees"])) + math.pi / 2
        obj.rotation_euler.z = heading
    initial_heading = heading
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

    final_heading_by_move = {}
    for move in sorted(moves, key=lambda item: (item["start_frame"], item["order"])):
        if move["type"] in ("PASS", "SHOT"):
            continue
        if move["type"] == "ROTATE":
            start = int(move["start_frame"])
            end = max(start + 1, int(move["end_frame"]))
            heading = (
                math.radians(float(move["start_facing_degrees"]))
                + math.pi / 2
            )
            rotation_delta = math.radians(
                float(move["rotation_delta_degrees"])
            )
            obj.rotation_euler.z = heading
            obj.keyframe_insert(
                data_path="rotation_euler",
                index=2,
                frame=start,
                group="Facing",
            )
            heading += rotation_delta
            obj.rotation_euler.z = heading
            obj.keyframe_insert(
                data_path="rotation_euler",
                index=2,
                frame=end,
                group="Facing",
            )
            continue
        points = [world_position(point, width, height) for point in move["points"]]
        start = int(move["start_frame"])
        end = max(start + 1, int(move["end_frame"]))
        steps = max(2, len(points))
        for index in range(steps):
            fraction = index / (steps - 1)
            frame = start + fraction * (end - start)
            obj.location = interpolate_path(points, fraction)
            obj.keyframe_insert(data_path="location", frame=frame, group="Path")
        if move["type"] == "GOALIE_SIDE_STEP":
            continue

        heading_window = min(0.25, 4.0 * time_scale / (end - start))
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
        heading_transition_frames = min(6.0 * time_scale, float(end - start))
        for frame in range(start, end + 1):
            fraction = (frame - start) / max(1, end - start)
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
            target_heading = path_heading_at_frame + heading_offset * (1.0 - transition)
            heading = limit_heading_change(heading, target_heading, time_scale)
            obj.rotation_euler.z = heading
            obj.keyframe_insert(data_path="rotation_euler", index=2, frame=frame, group="Facing")
        final_heading_by_move[id(move)] = heading

    initial_position = world_position(
        (start_pose["x"], start_pose["y"]),
        width,
        height,
    )
    final_positions = [(0, 0, 0, initial_position)]
    final_headings = [(0, 0, 0, initial_heading)]
    final_positions.extend(
        (
            int(key["frame"]),
            0,
            index + 1,
            world_position((key["x"], key["y"]), width, height),
        )
        for index, key in enumerate(initial)
    )
    for move in moves:
        if move["type"] == "ROTATE":
            final_headings.append((
                int(move["end_frame"]),
                2,
                int(move["order"]),
                math.radians(
                    float(move["start_facing_degrees"])
                    + float(move["rotation_delta_degrees"])
                ) + math.pi / 2,
            ))
            continue
        if move["type"] in ("PASS", "SHOT"):
            continue
        points = [world_position(point, width, height) for point in move["points"]]
        final_positions.append((
            int(move["end_frame"]),
            1,
            int(move["order"]),
            points[-1],
        ))
        if move["type"] == "GOALIE_SIDE_STEP":
            continue
        move_duration = max(1, int(move["end_frame"]) - int(move["start_frame"]))
        heading_window = min(0.25, 4.0 * time_scale / move_duration)
        move_heading = final_heading_by_move.get(id(move))
        if move_heading is None:
            move_heading = path_heading(
                points,
                1.0,
                initial_heading,
                heading_window,
                reverse=move["type"] == "BACKRUN",
            )
        final_headings.append((
            move["end_frame"],
            1,
            int(move["order"]),
            move_heading,
        ))
    obj.location = max(
        final_positions,
        key=lambda event: (event[0], event[1], event[2]),
    )[3]
    obj.rotation_euler.z = max(
        final_headings,
        key=lambda event: (event[0], event[1], event[2]),
    )[3]
    obj.keyframe_insert(data_path="location", frame=frame_end + 1, group="Path")
    obj.keyframe_insert(data_path="rotation_euler", index=2, frame=frame_end + 1, group="Facing")

    motion_intervals = {
        "location": [
            (int(move["start_frame"]), int(move["end_frame"]))
            for move in moves
            if move["type"] not in ("PASS", "SHOT", "ROTATE")
        ],
        "rotation_euler": [
            (int(move["start_frame"]), int(move["end_frame"]))
            for move in moves
            if move["type"] not in ("PASS", "SHOT", "GOALIE_SIDE_STEP")
        ],
    }
    for curve in action_fcurves(action, obj.animation_data):
        intervals = motion_intervals.get(curve.data_path)
        if intervals is None:
            continue
        for key in curve.keyframe_points:
            frame = key.co.x
            key.interpolation = (
                "LINEAR"
                if any(start <= frame < end for start, end in intervals)
                else "CONSTANT"
            )
    obj.animation_data.action = None
    return action


def add_rotation_strip(obj, move):
    start = int(move["start_frame"])
    end = max(start + 1, int(move["end_frame"]))
    action = bpy.data.actions.new(
        "Sketch Rotation - " + move["player"] + " - " + str(move["order"])
    )
    obj.animation_data_create()
    obj.animation_data.action = action
    obj.rotation_mode = "XYZ"
    obj.rotation_euler.z = (
        math.radians(float(move["start_facing_degrees"]))
        + math.pi / 2
    )
    obj.keyframe_insert(
        data_path="rotation_euler",
        index=2,
        frame=start,
        group="Facing",
    )
    obj.rotation_euler.z += math.radians(
        float(move["rotation_delta_degrees"])
    )
    obj.keyframe_insert(
        data_path="rotation_euler",
        index=2,
        frame=end,
        group="Facing",
    )
    for curve in action_fcurves(action, obj.animation_data):
        for key in curve.keyframe_points:
            key.interpolation = "LINEAR"
    obj.animation_data.action = None

    track = obj.animation_data.nla_tracks.new()
    track.name = "Sketch Rotation " + str(move["order"])
    strip = track.strips.new(
        "Rotate - " + move["player"] + " - " + str(move["order"]),
        start,
        action,
    )
    strip.action_frame_start = start
    strip.action_frame_end = end
    strip.blend_type = "REPLACE"
    strip.extrapolation = "NOTHING"
    strip.blend_in = 0
    strip.blend_out = 0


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
                or not ball_id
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
        if move["type"] == BALL_TO_SPACE and (
            not isinstance(move.get("ball_id"), str)
            or not move["ball_id"]
        ):
            raise ValueError("A ball-to-space movement must specify a ball ID.")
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
            transfer_frame = ball_travel_end(
                start, max(start + 1, int(move["end_frame"]))
            )
            pending_transfers.append((
                transfer_frame,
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
            frame, order, ball_id, receiver, _ = pending_transfers.pop(0)
            state = owners[ball_id]
            state["player"] = receiver
            state["acquired"] = frame
            state["index"] = order
        assigned_move = dict(move)
        if move["type"] == BALL_PICKUP:
            ball_id = move.get("ball_id")
            state = owners.get(ball_id)
            if (
                not isinstance(ball_id, str)
                or not ball_id
                or state is None
                or state["player"] is not None
                or state["acquired"] > start
            ):
                raise ValueError(
                    f"Loose ball {ball_id or '?'} is not available at frame {start}."
                )
            assigned_move["ball_id"] = ball_id
            owners[ball_id] = {
                "player": move["player"],
                "acquired": start,
                "index": int(move["order"]),
            }
            assigned_moves.append(assigned_move)
            continue
        if move["type"] not in BALL_MOVE_TYPES:
            assigned_moves.append(assigned_move)
            continue
        if move["type"] == BALL_TO_SPACE and (
            not isinstance(move.get("ball_id"), str)
            or not move["ball_id"]
        ):
            raise ValueError("A ball-to-space movement must specify a ball ID.")
        if move["type"] == "STEAL" and move.get("transfer_ball") is False:
            assigned_move.pop("ball_id", None)
            assigned_moves.append(assigned_move)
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
        assigned_move.pop("ball_id", None)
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
        if not candidates and requested_ball_id is not None:
            raise ValueError(
                f"Selected ball {requested_ball_id} is not available "
                f"at frame {start}."
            )
        if candidates:
            ball_id = max(candidates)[2]
            assigned_move["ball_id"] = ball_id
            if move["type"] == "PASS":
                transfer_index += 1
                transfer_frame = ball_travel_end(
                    start, max(start + 1, int(move["end_frame"]))
                )
                pending_transfers.append((
                    transfer_frame,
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
        assigned_moves.append(assigned_move)
    return assigned_moves


def make_ball_action(
    ball,
    ball_record,
    moves,
    width,
    height,
    frame_end,
    assigned,
):
    ball_id = ball_record["id"]
    ball_moves = [
        move for move in moves
        if move.get("ball_id") == ball_id
        and move["type"] in (*BALL_MOVE_TYPES, BALL_PICKUP)
    ]
    for constraint in list(ball.constraints):
        if constraint.name.startswith((
            "Sketch Dribble Holder ",
            "Sketch Ball Holder ",
            "Sketch Ball Floor Limit ",
        )):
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
    initial_owner = ball_record.get("player")
    if initial_owner is not None:
        initial_holder = player_holder_object(assigned[initial_owner], initial_owner)
        initial_position = object_position_at_frame(initial_holder, start_frame)
    else:
        initial_position = ball_record.get("position")
        if (
            not isinstance(initial_position, (list, tuple))
            or len(initial_position) != 2
        ):
            raise ValueError(
                f"Unowned ball {ball_id} must have an initial sketch position."
            )
        initial_position = world_position(initial_position, width, height)
        initial_position.z = max(
            min(ball.dimensions.x, ball.dimensions.y) / 2,
            initial_position.z,
        )
    set_world_location(ball, initial_position)
    ball.keyframe_insert(data_path="location", frame=0, group="Ball Path")
    ball.keyframe_insert(data_path="location", frame=start_frame, group="Ball Path")
    goals = [
        obj for obj in bpy.context.scene.objects
        if obj.type == "MESH"
        and obj.name.lower().startswith("goal")
        and "area" not in obj.name.lower()
        and not obj.hide_render
    ]
    for move in sorted(ball_moves, key=lambda item: (item["start_frame"], item["order"])):
        if move["type"] == BALL_PICKUP:
            continue
        if move["type"] == "PASS":
            start, travel_end = ball_move_frames(move)
        elif move["type"] == "STEAL":
            start = int(move["start_frame"])
            travel_end = steal_transfer_frame(move)
        elif move["type"] == BALL_TO_SPACE:
            start = int(move["start_frame"])
            travel_end = int(move["end_frame"])
        else:
            start = int(move["start_frame"])
            end = max(start + 1, int(move["end_frame"]))
            travel_end = ball_travel_end(start, end)
        if move["type"] == "DRIBBLE":
            continue
        if move["type"] == "PASS":
            points = (
                pass_holder_path(move, start, travel_end, assigned)
                if move.get("receiver")
                else [
                    world_position(point, width, height)
                    for point in move["points"]
                ]
            )
            if move.get("flip_pass"):
                points = flip_pass_trajectory(points)
        elif move["type"] == "STEAL":
            source_id = move.get("target_player")
            if source_id not in assigned:
                continue
            source_holder = player_holder_object(assigned[source_id], source_id)
            thief_holder = player_holder_object(
                assigned[move["player"]],
                move["player"],
            )
            points = [
                object_position_at_frame(source_holder, start),
                object_position_at_frame(thief_holder, travel_end),
            ]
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
        for fraction, position in zip(path_fractions(points), points):
            frame = start + fraction * (travel_end - start)
            set_world_location(
                ball,
                Vector((
                    position.x,
                    position.y,
                    max(min(ball.dimensions.x, ball.dimensions.y) / 2, position.z),
                )),
            )
            ball.keyframe_insert(data_path="location", frame=frame, group="Ball Path")
    possession_intervals = ball_possession_intervals(
        ball_record,
        ball_moves,
        frame_end,
    )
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
    floor_limit = ball.constraints.new("LIMIT_LOCATION")
    floor_limit.name = f"Sketch Ball Floor Limit {ball_id}"
    floor_limit.owner_space = "WORLD"
    floor_limit.use_min_z = True
    floor_limit.min_z = min(ball.dimensions.x, ball.dimensions.y) / 2
    for curve in action_fcurves(action, ball.animation_data):
        for key in curve.keyframe_points:
            key.interpolation = (
                "CONSTANT"
                if curve.data_path.endswith(".influence") or curve.data_path == "scale"
                else "LINEAR"
            )
    ball.animation_data.action = None
    return action


def animate_saved_shots(moves, width, height, assigned, time_scale=1.0):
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
        and not obj.hide_render
    ]
    ball_moves = [move for move in moves if move["type"] in BALL_MOVE_TYPES]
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
        save_side = "LeftSave" if local_direction.x > 0 else "RightSave"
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
        save_end = (
            impact_frame if move.get("outcome", "GOAL") != "SAVE" else end
        ) + round(GOALIE_SAVE_END_DELAY_FRAMES * time_scale)
        save_duration = max(
            1,
            round(cycle_length * GOALIE_SAVE_DURATION_MULTIPLIER * time_scale),
        )
        start = max(1, save_end - save_duration)
        actual_duration = max(1, save_end - start)
        add_template_nla_strip(
            goalie,
            source_strip,
            f"Sketch Shot Save {move['order']}",
            f"Saved Shot - {move['order']}",
            start,
            max(start + 1, save_end),
            speed_multiplier=max(0.01, cycle_length / actual_duration),
        )


def equipment_material(name, color):
    material = bpy.data.materials.get(name)
    if material is None:
        material = bpy.data.materials.new(name)
    material.diffuse_color = color
    material.use_nodes = True
    material.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = color
    return material


def frame_zero_label_material(name, color_hex):
    channels = [int(color_hex[index:index + 2], 16) / 255 for index in (1, 3, 5)]
    color = tuple(
        channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4
        for channel in channels
    ) + (1.0,)
    material = bpy.data.materials.get(name)
    if material is None:
        material = bpy.data.materials.new(name)
    material.diffuse_color = color
    material.use_nodes = True
    shader = material.node_tree.nodes["Principled BSDF"]
    shader.inputs["Base Color"].default_value = (0.0, 0.0, 0.0, 1.0)
    shader.inputs["Emission Color"].default_value = color
    shader.inputs["Emission Strength"].default_value = 1.0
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


def animate_frame_zero_visibility(
    obj,
    visible_intervals=None,
    show_at_frame_zero=True,
):
    changes = {0: not show_at_frame_zero, 1: True}
    intervals = sorted(
        (
            max(1, int(interval["start_frame"])),
            max(max(1, int(interval["start_frame"])), int(interval["end_frame"])),
        )
        for interval in (visible_intervals or [])
    )
    merged = []
    for start, end in intervals:
        if merged and start <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    for start, end in merged:
        changes[start] = False
        changes[end + 1] = True
    for frame, hidden in sorted(changes.items()):
        obj.hide_viewport = hidden
        obj.hide_render = hidden
        obj.keyframe_insert(
            data_path="hide_viewport",
            frame=frame,
            group="Frame 0 Overlay",
        )
        obj.keyframe_insert(
            data_path="hide_render",
            frame=frame,
            group="Frame 0 Overlay",
        )
    animation = obj.animation_data
    if animation and animation.action:
        for fcurve in action_fcurves(animation.action, animation):
            for keyframe in fcurve.keyframe_points:
                keyframe.interpolation = "CONSTANT"


def animate_player_label_position(obj, player_obj, intervals, frame_end):
    scene = bpy.context.scene
    original_frame = scene.frame_current
    frames = {0}
    for interval in intervals:
        start = max(1, int(interval["start_frame"]))
        end = max(start, int(interval["end_frame"]))
        frames.update(range(start, min(end + 1, frame_end + 1)))
    for frame in sorted(frames):
        scene.frame_set(frame)
        position = object_position_at_frame(player_obj, frame)
        obj.location = (position.x, position.y, obj.location.z)
        obj.keyframe_insert(data_path="location", frame=frame, group="Player Label")
    for fcurve in action_fcurves(obj.animation_data.action, obj.animation_data):
        if fcurve.data_path != "location":
            continue
        for keyframe in fcurve.keyframe_points:
            keyframe.interpolation = "LINEAR"
    scene.frame_set(original_frame)


def create_arrow_object(
    scene,
    name,
    polylines,
    material,
    line_width=0.055,
    visible_intervals=None,
    show_at_frame_zero=True,
):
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
    animate_frame_zero_visibility(
        obj,
        visible_intervals,
        show_at_frame_zero=show_at_frame_zero,
    )
    return obj


def create_frame_zero_labels(
    players,
    width,
    height,
    visible_intervals=None,
    assigned=None,
    frame_end=250,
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

    text_white = equipment_material("Sketch Frame 0 Label Text", (1.0, 1.0, 1.0, 1.0))
    text_dark = equipment_material("Sketch Frame 0 Label Text Dark", (0.08, 0.08, 0.08, 1.0))
    segments = 32
    label_height = 2.4

    visible_intervals = visible_intervals or []

    def add_label(
        label,
        position,
        background,
        foreground,
        name,
        player_obj,
        radius=0.38,
        size=0.42,
    ):
        vertices = [
            (
                radius * math.cos(math.tau * index / segments),
                radius * math.sin(math.tau * index / segments),
                0.0,
            )
            for index in range(segments)
        ]
        mesh = bpy.data.meshes.new("Sketch Frame 0 Badge " + name)
        mesh.from_pydata(vertices, [], [list(range(segments))])
        mesh.update()
        badge = bpy.data.objects.new("Sketch Frame 0 Badge " + name, mesh)
        scene.collection.objects.link(badge)
        badge.location = (position.x, position.y, label_height)
        badge.visible_shadow = False
        badge.data.materials.append(background)
        badge["sketch_generated_frame0_label"] = True
        badge["sketch_player_id"] = name
        animate_frame_zero_visibility(badge, visible_intervals)
        if player_obj is not None:
            animate_player_label_position(
                badge,
                player_obj,
                visible_intervals,
                frame_end,
            )

        text_data = bpy.data.curves.new("Sketch Frame 0 Text " + name, "FONT")
        text_data.body = str(label)
        text_data.align_x = "CENTER"
        text_data.align_y = "CENTER"
        text_data.size = size
        text = bpy.data.objects.new("Sketch Frame 0 Text " + name, text_data)
        text.parent = badge
        text.location = (0.0, 0.0, 0.01)
        text.rotation_euler = (0.0, 0.0, 0.0)
        scene.collection.objects.link(text)
        text.visible_shadow = False
        text.data.materials.append(foreground)
        text["sketch_generated_frame0_label"] = True
        text["sketch_player_id"] = name
        animate_frame_zero_visibility(text, visible_intervals)

    for player in players:
        if (
            player.get("numbered", True) is False
            or player.get("role") == "queue"
        ):
            continue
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
        label = (
            "GK" if player.get("role") == "goalkeeper"
            else str(player["id"])
        )
        if player.get("role") == "coach":
            color_key, color_hex = "Coach", "#111111"
        elif player.get("team") == "B":
            color_key, color_hex = "Blue", "#2463ae"
        elif player.get("team") == "Y":
            color_key, color_hex = "Yellow", "#e0b400"
        else:
            color_key, color_hex = "Red", "#c43232"
        background = frame_zero_label_material(
            "Sketch Frame 0 Label " + color_key,
            color_hex,
        )
        add_label(
            label,
            position,
            background,
            text_dark if player.get("team") == "Y" else text_white,
            str(player["id"]),
            assigned.get(player["id"]) if assigned is not None else None,
        )


def create_video_text_overlays(overlays):
    if not overlays:
        return

    scene = bpy.context.scene
    for obj in list(bpy.data.objects):
        if obj.get("sketch_generated_video_text"):
            curve = obj.data if obj.type == "FONT" else None
            bpy.data.objects.remove(obj, do_unlink=True)
            if curve is not None and curve.users == 0:
                bpy.data.curves.remove(curve)

    material = bpy.data.materials.new("Sketch Video Text")
    material.diffuse_color = (1.0, 1.0, 1.0, 1.0)
    material.use_nodes = True
    nodes = material.node_tree.nodes
    nodes.clear()
    emission = nodes.new("ShaderNodeEmission")
    output = nodes.new("ShaderNodeOutputMaterial")
    material.node_tree.links.new(
        emission.outputs["Emission"],
        output.inputs["Surface"],
    )

    for overlay_index, overlay in enumerate(overlays, start=1):
        for camera_name in ("OverviewCamera", "ActionCamera"):
            camera = get_render_camera(camera_name)
            distance = max(0.5, float(camera.data.clip_start) * 2.0)
            view_frame = camera.data.view_frame(scene=scene)
            normalized_x = [vertex.x / abs(vertex.z) for vertex in view_frame]
            normalized_y = [vertex.y / abs(vertex.z) for vertex in view_frame]
            left = min(normalized_x) * distance
            right = max(normalized_x) * distance
            bottom = min(normalized_y) * distance
            top = max(normalized_y) * distance
            margin_x = (right - left) * 0.05
            margin_y = (top - bottom) * 0.06
            if "x" in overlay and "y" in overlay:
                align_x = "CENTER"
                align_y = "CENTER"
                x = left + float(overlay["x"]) * (right - left)
                y = bottom + float(overlay["y"]) * (top - bottom)
            else:
                quadrant = overlay["quadrant"]
                align_x = "LEFT" if quadrant.endswith("left") else "RIGHT"
                align_y = "TOP_BASELINE" if quadrant.startswith("top") else "BOTTOM_BASELINE"
                x = left + margin_x if align_x == "LEFT" else right - margin_x
                y = top - margin_y if quadrant.startswith("top") else bottom + margin_y

            text_data = bpy.data.curves.new(
                f"Sketch Video Text {overlay_index} {camera_name}",
                "FONT",
            )
            text_data.body = overlay["text"]
            text_data.align_x = align_x
            text_data.align_y = align_y
            text_data.size = (
                (top - bottom)
                * 0.045
                * VIDEO_TEXT_SIZE_MULTIPLIER
                * float(overlay.get("font_size", 100))
                / 100
            )
            text_obj = bpy.data.objects.new(text_data.name, text_data)
            scene.collection.objects.link(text_obj)
            text_obj.parent = camera
            text_obj.location = (x, y, -distance)
            text_obj.visible_shadow = False
            text_obj.data.materials.append(material)
            text_obj["sketch_generated_video_text"] = True

            start_frame = int(overlay["start_frame"])
            end_frame = int(overlay["end_frame"])
            text_obj.hide_render = True
            text_obj.keyframe_insert(data_path="hide_render", frame=0)
            if start_frame > 1:
                text_obj.keyframe_insert(
                    data_path="hide_render",
                    frame=start_frame - 1,
                )
            text_obj.hide_render = False
            text_obj.keyframe_insert(
                data_path="hide_render",
                frame=start_frame,
            )
            text_obj.hide_render = True
            text_obj.keyframe_insert(
                data_path="hide_render",
                frame=end_frame,
            )
            for curve in action_fcurves(
                text_obj.animation_data.action,
                text_obj.animation_data,
            ):
                if curve.data_path == "hide_render":
                    for keyframe in curve.keyframe_points:
                        keyframe.interpolation = "CONSTANT"


def create_movement_arrows(
    movements,
    players,
    queues,
    width,
    height,
    include_direction_arrows=True,
    selected_player_orders=None,
    selected_ball_orders=None,
    assigned=None,
    visible_intervals=None,
    show_at_frame_zero=True,
):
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

    def movement_color(move, player):
        if move["type"] == "SHOT":
            return "Shot", (0.94, 0.08, 0.44, 1.0)
        if player is None or player.get("role") != "coach":
            if player and player.get("team") == "B":
                return "Blue", (0.30, 0.56, 0.88, 1.0)
            if player and player.get("team") == "Y":
                return "Yellow", (0.88, 0.68, 0.05, 1.0)
            return "Red", (0.85, 0.18, 0.18, 1.0)
        return "Coach", (0.07, 0.07, 0.07, 1.0)

    def movement_arrow_points(move):
        if (
            move["type"] == "PASS"
            and assigned is not None
            and move.get("receiver") in assigned
            and move["player"] in assigned
        ):
            start, travel_end = ball_move_frames(move)
            path = pass_holder_path(move, start, travel_end, assigned)
            return [
                (point.x / width + 0.5, point.y / height + 0.5)
                for point in path
            ]
        return move["points"]

    def steal_ball_arrow_points(move):
        source = player_by_id.get(move.get("target_player"))
        if source is None or not move["points"]:
            return move["points"]
        return [
            (float(source["x"]), float(source["y"])),
            move["points"][-1],
        ]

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
            visible_intervals,
            show_at_frame_zero,
        )

    for move in movements:
        player = player_by_id.get(move["player"])
        if move["type"] == "ROTATE":
            continue
        if (
            not move.get("show_path", True)
            or (
                move["type"] != BALL_TO_SPACE
                and player is not None
                and not player.get("show_paths", True)
            )
        ):
            continue
        if selected_player_orders is not None or selected_ball_orders is not None:
            order = int(move["order"])
            if (
                move["type"] not in ("PASS", "SHOT", BALL_TO_SPACE)
                and order in (selected_player_orders or ())
            ):
                color_key, color = movement_color(move, player)
                add_arrow(
                    "Sketch Movement Arrow " + str(order),
                    move["points"],
                    arrow_material(color_key, color),
                )
            if (
                move["type"] in BALL_MOVE_TYPES
                and order in (selected_ball_orders or ())
            ):
                points = (
                    steal_ball_arrow_points(move)
                    if move["type"] == "STEAL"
                    else movement_arrow_points(move)
                )
                if move["type"] == "DRIBBLE":
                    points = dribble_arrow_points(points, width, height)
                elif move["type"] == "SHOT":
                    points = [points[0], points[-1]]
                if len(points) >= 2:
                    add_arrow(
                        "Sketch Ball Arrow " + str(order),
                        points,
                        arrow_material("Ball", (1.0, 0.72, 0.08, 1.0)),
                        dashed=True,
                        line_width=0.035,
                        head_length=0.2,
                        head_width=0.075,
                    )
            continue
        points = movement_arrow_points(move)
        if move["type"] == BALL_TO_SPACE:
            add_arrow(
                "Sketch Ball Arrow " + str(move["order"]),
                points,
                arrow_material("Ball", (1.0, 0.72, 0.08, 1.0)),
                dashed=True,
                line_width=0.035,
                head_length=0.2,
                head_width=0.075,
            )
            continue
        if move["type"] == "DRIBBLE":
            points = dribble_arrow_points(points, width, height)
        elif move["type"] == "SHOT":
            points = [points[0], points[-1]]
        if len(points) < 2:
            continue
        color_key, color = movement_color(move, player)
        add_arrow(
            "Sketch Movement Arrow " + str(move["order"]),
            points,
            arrow_material(color_key, color),
            dashed=move["type"] in ("PASS", "SHOT"),
        )

    if include_direction_arrows:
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
    small_goal_frame_material = equipment_material(
        "Sketch Small Goal Frame",
        (0.88, 0.9, 0.93, 1.0),
    )
    small_goal_opening_material = equipment_material(
        "Sketch Small Goal Opening",
        (0.78, 0.08, 0.06, 1.0),
    )
    small_goal_net_material = equipment_material(
        "Sketch Small Goal Net",
        (0.6, 0.68, 0.76, 1.0),
    )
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
        elif item["type"] == "BALL_PILE":
            collection = bpy.data.collections.get("BallPile")
            if collection is None:
                raise ValueError("Could not find the BallPile collection in the Blender scene.")
            source_points = [
                obj.matrix_world @ Vector(corner)
                for obj in collection.all_objects
                if obj.type == "MESH" and not obj.hide_render
                for corner in obj.bound_box
            ]
            if not source_points:
                raise ValueError("The BallPile collection does not contain renderable meshes.")
            source_center_x = (
                min(point.x for point in source_points)
                + max(point.x for point in source_points)
            ) / 2
            source_center_y = (
                min(point.y for point in source_points)
                + max(point.y for point in source_points)
            ) / 2
            instance = bpy.data.objects.new("BallPile Instance", None)
            instance.instance_type = "COLLECTION"
            instance.instance_collection = collection
            instance.location = (x - source_center_x, y - source_center_y, 0.0)
            bpy.context.scene.collection.objects.link(instance)
            objects = [instance]
        elif item["type"] == "SMALL_GOAL":
            objects = []
            angle = math.radians(float(item.get("facing_degrees", 0.0)))
            cosine = math.cos(angle)
            sine = math.sin(angle)
            depth = 0.2875
            goal_width = 0.8
            goal_height = 0.48
            front_x = depth / 2
            back_x = -depth / 2
            side_y = goal_width / 2

            def goal_point(local_x, local_y, z):
                return (
                    x + local_x * cosine - local_y * sine,
                    y + local_x * sine + local_y * cosine,
                    z,
                )

            def add_goal_beam(start, end, radius, material):
                direction = Vector(end) - Vector(start)
                bpy.ops.mesh.primitive_cylinder_add(
                    vertices=10,
                    radius=radius,
                    depth=direction.length,
                    location=(Vector(start) + Vector(end)) / 2,
                )
                beam = bpy.context.object
                beam.rotation_mode = "QUATERNION"
                beam.rotation_quaternion = direction.to_track_quat("Z", "Y")
                beam.data.materials.append(material)
                objects.append(beam)

            floor_z = 0.025
            top_z = goal_height
            for side in (-side_y, side_y):
                add_goal_beam(
                    goal_point(front_x, side, floor_z),
                    goal_point(front_x, side, top_z),
                    0.02,
                    small_goal_opening_material,
                )
                add_goal_beam(
                    goal_point(back_x, side, floor_z),
                    goal_point(back_x, side, top_z),
                    0.014,
                    small_goal_frame_material,
                )
                add_goal_beam(
                    goal_point(back_x, side, floor_z),
                    goal_point(front_x, side, floor_z),
                    0.012,
                    small_goal_frame_material,
                )
                add_goal_beam(
                    goal_point(back_x, side, top_z),
                    goal_point(front_x, side, top_z),
                    0.012,
                    small_goal_frame_material,
                )
            add_goal_beam(
                goal_point(front_x, -side_y, top_z),
                goal_point(front_x, side_y, top_z),
                0.02,
                small_goal_opening_material,
            )
            add_goal_beam(
                goal_point(back_x, -side_y, top_z),
                goal_point(back_x, side_y, top_z),
                0.014,
                small_goal_frame_material,
            )
            for fraction in (1 / 3, 2 / 3):
                net_y = -side_y + goal_width * fraction
                add_goal_beam(
                    goal_point(back_x, net_y, floor_z),
                    goal_point(back_x, net_y, top_z),
                    0.003,
                    small_goal_net_material,
                )
                net_z = floor_z + (top_z - floor_z) * fraction
                add_goal_beam(
                    goal_point(back_x, -side_y, net_z),
                    goal_point(back_x, side_y, net_z),
                    0.003,
                    small_goal_net_material,
                )
        else:
            bpy.ops.mesh.primitive_uv_sphere_add(
                segments=16,
                ring_count=8,
                radius=0.075,
                location=(x, y, 0.075),
            )
            ball = bpy.context.object
            ball.data.materials.append(ball_material)
            for polygon in ball.data.polygons:
                polygon.use_smooth = True
            objects = [ball]

        for object_index, obj in enumerate(objects, start=1):
            obj.name = f"Sketch Equipment {index}.{object_index}"
            obj["sketch_generated_equipment"] = True


def apply_exercise(
    render_mode=None,
    render_directory=None,
    video_playback_speed=VIDEO_PLAYBACK_SPEED,
    fast_preview=False,
):
    exercise_path = find_exercise_file()
    with exercise_path.open("r", encoding="utf-8") as source:
        exercise = json.load(source)
    upgrade_exercise_timeline(exercise)
    if exercise.get("format") != "floorball-exercise":
        raise ValueError("The selected JSON file is not a Floorball Exercise Sketch.")
    if render_mode not in (None, "top", "perspective", "images", "video", "gif"):
        raise ValueError(f"Unknown render mode: {render_mode}")
    if fast_preview and render_mode != "video":
        raise ValueError("Fast preview rendering is only available for complete exercise videos.")
    timeline_speed_applied = "video_playback_speed" in exercise
    rendering = render_mode is not None
    video_rendering = render_mode in ("top", "perspective", "video")
    if timeline_speed_applied:
        video_playback_speed = exercise["video_playback_speed"]
    elif render_mode != "video":
        video_playback_speed = VIDEO_PLAYBACK_SPEED
    video_playback_speed = float(video_playback_speed)
    if not math.isfinite(video_playback_speed) or not 0.1 <= video_playback_speed <= 1.0:
        raise ValueError("Video playback speed must be between 10% and 100%.")
    animation_playback_speed = video_playback_speed if video_rendering else 1.0
    time_scale = 1.0 / video_playback_speed if video_rendering else 1.0
    if video_rendering and not timeline_speed_applied:
        stretch_exercise_timeline(exercise, time_scale)

    scene = bpy.context.scene
    scene.render.fps = int(exercise.get("fps", scene.render.fps))
    scene.render.fps_base = 1.0
    intro_duration = exercise.get(
        "label_intro_duration_seconds",
        DEFAULT_LABEL_INTRO_DURATION_SECONDS,
    )
    if video_rendering and (
        isinstance(intro_duration, bool)
        or not isinstance(intro_duration, (int, float))
        or not math.isfinite(intro_duration)
        or intro_duration <= 0
    ):
        raise ValueError("The exercise contains an invalid label intro duration.")
    if video_rendering:
        delay_applied = exercise.get("label_intro_delay_applied", False)
        if not isinstance(delay_applied, bool):
            raise ValueError("The exercise contains an invalid label intro delay setting.")
        if not delay_applied:
            delay_frames = max(
                0,
                round(intro_duration * scene.render.fps) - 1,
            )
            for player in exercise.get("players", []):
                for keyframe in player.get("keyframes", []):
                    keyframe["frame"] += delay_frames
            for move in exercise.get("movements", []):
                move["start_frame"] += delay_frames
                move["end_frame"] += delay_frames
            for ball in exercise.get("balls") or []:
                if "start_frame" in ball:
                    ball["start_frame"] += delay_frames
            for interval in exercise.get("label_intervals", []):
                interval["start_frame"] += delay_frames
                interval["end_frame"] += delay_frames
            for overlay in exercise.get("video_text_overlays", []):
                overlay["start_frame"] += delay_frames
                overlay["end_frame"] += delay_frames
            for pause in exercise.get("pause_intervals", []):
                pause["frame"] += delay_frames
            exercise["label_intro_delay_applied"] = True
    label_intervals = (
        []
        if render_mode == "gif"
        else list(exercise.get("label_intervals", []))
    )
    intro_label_interval = None
    if render_mode == "video":
        intro_label_interval = {
            "start_frame": 1,
            "end_frame": max(
                1,
                round(intro_duration * scene.render.fps) - 1,
            ),
        }
        label_intervals.append(intro_label_interval)
    coordinate_system = exercise["coordinate_system"]
    width = float(coordinate_system["rink_width_m"])
    height = float(coordinate_system["rink_height_m"])
    place_goals(
        exercise.get("goal_placement", "none"),
        width,
        height,
        exercise.get("goal_positions", DEFAULT_GOAL_POSITIONS),
        exercise.get("goal_rotations"),
    )
    players = exercise["players"]
    queues = exercise.get("queues", [])
    movements = sorted(exercise.get("movements", []), key=lambda move: (move["start_frame"], move["order"]))
    add_initial_pass_lead_in(
        movements,
        round(PASS_STILL_ANTICIPATION_FRAMES * time_scale),
    )
    balls = exercise.get("balls")
    if balls is None:
        balls = infer_ball_assignments(movements)
    movements = assign_ball_ids(balls, movements)
    by_id = {player["id"]: player for player in players}
    if len(by_id) != len(players):
        raise ValueError("The sketch contains duplicate player IDs.")
    for move in movements:
        if move["type"] == "STEAL":
            target_player = move.get("target_player")
            if (
                not isinstance(target_player, str)
                or target_player not in by_id
                or target_player == move["player"]
            ):
                raise ValueError("A ball-steal movement must target another existing player.")
    assigned = {}
    for obj in list(bpy.data.objects):
        if (
            obj.get("sketch_coach_id")
            or obj.get("sketch_generated_player")
            or obj.get("sketch_generated_queue")
            or obj.get("sketch_generated_equipment")
            or obj.get("sketch_generated_ball")
            or obj.get("sketch_generated_ball_holder")
        ):
            bpy.data.objects.remove(obj, do_unlink=True)

    for team in ("R", "B", "Y"):
        numbered_players = player_objects(team)
        queued_players = queued_player_objects(team)
        numbered_prefix = PLAYER_OBJECT_PREFIXES[team]
        requested = sorted(
            (
                player for player in players
                if player["team"] == team
                and player.get("role") not in ("goalkeeper", "coach")
                and player.get("numbered", True)
            ),
            key=lambda player: player["number"],
        )
        for player in requested:
            number = int(player["number"])
            obj = next(
                (
                    candidate for candidate in numbered_players
                    if int(candidate.name[len(numbered_prefix):]) == number
                ),
                None,
            )
            if obj is None and team in ("R", "Y"):
                template = player_template_object(team)
                if template is not None:
                    obj = duplicate_player(template, number)
            if obj is None and number <= len(queued_players):
                obj = queued_players[number - 1]
            if obj is None or obj.type != "ARMATURE":
                object_name = f"{numbered_prefix}{number}"
                raise ValueError(
                    f"Could not find armature {object_name!r} or a matching team {team} queue armature "
                    f"in the Blender template "
                    f"for sketch player {player['id']}."
                )
            if team == "R":
                set_red_player_jersey_texture(obj, number)
            assigned[player["id"]] = obj

        unnumbered_players = [
            player for player in players
            if player["team"] == team
            and player.get("role") not in ("goalkeeper", "coach")
            and player.get("numbered", True) is False
        ]
        if unnumbered_players:
            template = (
                numbered_players[0]
                if numbered_players
                else player_template_object(team)
            )
            if template is None or template.type != "ARMATURE":
                raise ValueError(
                    f"Could not find a {TEAM_NAMES[team]} player armature in the Blender template "
                    f"for unnumbered player {unnumbered_players[0]['id']}. "
                    f"Add an armature named {numbered_prefix}1 or {numbered_prefix} "
                    "with its NLA strips."
                )
            for player in unnumbered_players:
                assigned[player["id"]] = duplicate_player(
                    template,
                    player_id=player["id"],
                )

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

    scene.frame_set(0)
    create_equipment(exercise.get("equipment", []), width, height)

    queue_ids = [queue["id"] for queue in queues]
    if len(set(queue_ids)) != len(queue_ids):
        raise ValueError("The sketch contains duplicate queue IDs.")
    for queue in queues:
        team = queue.get("team")
        if team not in ("R", "B"):
            raise ValueError(f"Queue {queue['id']} has an invalid team.")
        player_count = queue.get("player_count", 3)
        if (
            isinstance(player_count, bool)
            or not isinstance(player_count, int)
            or player_count not in (1, 3)
        ):
            raise ValueError(
                f"Queue {queue['id']} has an invalid player count; expected 1 or 3."
            )
        template_name = QUEUE_IDLE_PLAYER_OBJECTS[team]
        template = bpy.data.objects.get(template_name)
        if template is None or template.type != "ARMATURE":
            raise ValueError(
                f"Could not find armature {template_name!r} in the Blender template "
                f"for queue {queue['id']}."
            )
        target = world_position((float(queue["x"]), float(queue["y"])), width, height)
        heading = math.radians(float(queue.get("facing_degrees", 0.0)))
        direction = Vector((math.cos(heading), math.sin(heading), 0.0))
        spacing = 0.9
        for index in range(player_count):
            duplicate = duplicate_queue_member(
                template,
                f"{queue['id']}.{index + 1}",
            )
            offset = direction * ((index - (player_count - 1) / 2) * spacing)
            duplicate.location = target + offset
            duplicate.rotation_mode = "XYZ"
            duplicate.rotation_euler.z = heading + math.pi / 2
            unhide_object_tree(duplicate)

    pause_intervals = (
        []
        if render_mode == "gif"
        else exercise.get("pause_intervals", [])
    )
    frame_end = max(
        [1 if rendering else 250]
        + [int(move["end_frame"]) for move in movements]
        + [int(key["frame"]) for player in players for key in player.get("keyframes", [])]
        + [int(ball.get("start_frame", 1)) for ball in balls]
        + [
            int(interval["end_frame"])
            for interval in label_intervals
        ]
        + [
            int(overlay["end_frame"])
            for overlay in exercise.get("video_text_overlays", [])
        ]
        + [
            int(pause["frame"])
            for pause in pause_intervals
        ]
    )
    if render_mode == "gif":
        label_intervals = [{"start_frame": 1, "end_frame": frame_end}]
    arrow_visible_intervals = (
        [{
            "start_frame": intro_label_interval["end_frame"] + 1,
            "end_frame": max(
                intro_label_interval["end_frame"] + 1,
                frame_end,
            ),
        }]
        if intro_label_interval is not None
        else None
    )
    idle_with_ball_by_player = idle_with_ball_intervals(
        balls,
        movements,
        frame_end,
        time_scale,
    )
    for player_id, obj in assigned.items():
        player = by_id[player_id]
        player_moves = [
            move for move in movements
            if move["player"] == player_id
            and move["type"] not in (BALL_TO_SPACE, BALL_PICKUP)
        ]
        remove_generated_tracks(obj)
        mute_template_action_tracks(obj)
        _, idle_with_ball_source = find_nla_strip(
            obj,
            "IdleWithBall",
        )
        for constraint in obj.constraints:
            if constraint.type == "FOLLOW_PATH" and not getattr(constraint, "target", None):
                constraint.mute = True
        motion_action = make_motion_action(
            obj,
            player,
            player_moves,
            width,
            height,
            frame_end,
            time_scale,
        )
        add_nla_action(obj, motion_action, "Sketch Path", "Path - " + player_id, 1, frame_end)
        if idle_with_ball_source is not None:
            for interval_index, (start, end) in enumerate(
                idle_with_ball_by_player.get(player_id, []),
                start=1,
            ):
                add_template_nla_strip(
                    obj,
                    idle_with_ball_source,
                    "Sketch IdleWithBall " + player_id,
                    f"IdleWithBall - {player_id} - {interval_index}",
                    start,
                    end,
                    playback_speed=animation_playback_speed if rendering else 1.0,
                )
        elif idle_with_ball_by_player.get(player_id):
            print(
                f"No matching native IdleWithBall NLA strip for {player_id}; "
                "ball-holding pose skipped."
            )
        for move in player_moves:
            move_start = int(move["start_frame"])
            animation_start = move_start - 1 if move["type"] in ("PASS", "SHOT") else move_start
            active_run = active_locomotion_move(
                move,
                player_moves,
                animation_start,
                time_scale,
            )
            track_name, source_strip = find_move_nla_strip(
                obj,
                move["type"],
                running=active_run is not None,
                goalkeeper=player.get("role") == "goalkeeper",
            )
            if source_strip is None:
                continue
            track_name.mute = True
            if move["type"] in ("PASS", "SHOT"):
                is_goalkeeper_throw = (
                    player.get("role") == "goalkeeper"
                    and move["type"] == "PASS"
                )
                speed_multiplier = (
                    1.0 if is_goalkeeper_throw else 2.0 if active_run else 1.0
                )
                if is_goalkeeper_throw:
                    pose_start = move_start
                elif active_run:
                    pose_start = max(
                        int(active_run["start_frame"]),
                        min(
                            move_start - round(RUN_ACTION_ANTICIPATION_FRAMES * time_scale),
                            int(active_run["end_frame"]),
                        ),
                    )
                elif move["type"] == "PASS":
                    pose_start = max(
                        1,
                        move_start - round(PASS_STILL_ANTICIPATION_FRAMES * time_scale),
                    )
                else:
                    pose_start = move_start
                move_end = int(move["end_frame"])
                pose_end = max(pose_start + 1, move_end)
                is_shot = move["type"] == "SHOT"
                pose_label = "Shooting" if is_shot else "Passing"
                pose_track = "Sketch Shot Pose " if is_shot else "Sketch Pass Pose "
                add_template_nla_strip(
                    obj,
                    source_strip,
                    pose_track + player_id,
                    pose_label + " - " + player_id + " - " + str(move["order"]),
                    pose_start,
                    max(pose_start + 1, pose_end),
                    speed_multiplier=speed_multiplier,
                    playback_speed=animation_playback_speed if rendering else 1.0,
                    loop=False,
                )
                if is_shot:
                    _, run_strip = find_move_nla_strip(
                        obj,
                        "RUN",
                        goalkeeper=player.get("role") == "goalkeeper",
                    )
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
                            playback_speed=animation_playback_speed if rendering else 1.0,
                        )
                continue
            blend_in_frames, blend_out_frames = locomotion_blend_overrides(
                move,
                player_moves,
            )
            add_template_nla_strip(
                obj,
                source_strip,
                "Sketch Pose " + player_id,
                move["type"].title() + " - " + player_id,
                int(move["start_frame"]),
                int(move["end_frame"]),
                playback_speed=animation_playback_speed if rendering else 1.0,
                blend_in_frames=blend_in_frames,
                blend_out_frames=blend_out_frames,
            )
        for move in player_moves:
            move_start = int(move["start_frame"])
            animation_start = move_start - 1 if move["type"] in ("PASS", "SHOT") else move_start
            active_run = active_locomotion_move(
                move,
                player_moves,
                animation_start,
                time_scale,
            )
            if (
                move["type"] in MOVE_NLA_TRACKS
                or (
                    player.get("role") == "goalkeeper"
                    and move["type"] in GOALIE_MOVE_NLA_TRACKS
                )
            ) and find_move_nla_strip(
                obj,
                move["type"],
                running=active_run is not None,
                goalkeeper=player.get("role") == "goalkeeper",
            )[1] is None:
                print(
                    f"No matching native NLA strip for {move['type']} on {player_id}; "
                    "pose animation skipped."
                )

    for player_id, obj in assigned.items():
        for move in sorted(
            (
                move for move in movements
                if move["player"] == player_id and move["type"] == "ROTATE"
            ),
            key=lambda item: (item["start_frame"], item["order"]),
        ):
            add_rotation_strip(obj, move)

    ball_template = bpy.data.objects.get("Floorball1")
    ball_objects = []
    if ball_template is not None and balls:
        remove_generated_tracks(ball_template)
        scene.frame_set(scene.frame_current)
        if render_mode == "gif":
            ball_template.scale *= BALL_DISPLAY_SCALE
        ball_objects = [ball_template]
        ball_objects.extend(
            duplicate_ball(ball_template, ball_record["id"])
            for ball_record in balls[1:]
        )
    animate_saved_shots(movements, width, height, assigned, time_scale)

    create_frame_zero_labels(
        players,
        width,
        height,
        label_intervals,
        assigned,
        frame_end,
    )

    if render_mode in ("video", "gif"):
        create_video_text_overlays(exercise.get("video_text_overlays", []))

    create_movement_arrows(
        movements,
        players,
        queues,
        width,
        height,
        include_direction_arrows=render_mode != "images",
        assigned=assigned,
        visible_intervals=arrow_visible_intervals,
        show_at_frame_zero=intro_label_interval is None,
    )

    ball_template = bpy.data.objects.get("Floorball1")
    if ball_template and balls:
        for ball, ball_record in zip(ball_objects, balls):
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

    scene.frame_start = 1 if render_mode == "gif" else 0
    scene.frame_end = frame_end
    scene.frame_set(scene.frame_start)

    def start_preview():
        if not bpy.app.background and bpy.context.screen and bpy.ops.screen.animation_play.poll():
            bpy.ops.screen.animation_play()
        return None

    if not rendering:
        bpy.app.timers.register(start_preview, first_interval=0.5)

    print(f"Applied {len(movements)} movement(s) from {exercise_path}.")
    print("Player mapping:", {key: value.name for key, value in assigned.items()})
    print(
        "Flip-pass movements:",
        [move["order"] for move in movements if move.get("flip_pass")],
    )
    print("Run pose uses each player's existing Running NLA strip.")

    if rendering:
        if not render_directory:
            raise ValueError("A render output directory is required for rendering.")
        output_directory = Path(render_directory)
        output_directory.mkdir(parents=True, exist_ok=True)
        if render_mode == "gif":
            render_percentage = min(
                scene.render.resolution_percentage * GIF_RESOLUTION_SCALE,
                GIF_MAX_WIDTH * 100 / scene.render.resolution_x,
            )
            scene.render.resolution_percentage = max(
                1,
                math.floor(render_percentage),
            )
            render_overview_gif_camera(
                scene,
                get_render_camera("OverviewCamera"),
                output_directory,
            )
        elif render_mode == "video":
            if fast_preview:
                scene.render.resolution_percentage = max(
                    1,
                    round(
                        scene.render.resolution_percentage
                        * FAST_PREVIEW_RESOLUTION_SCALE
                    ),
                )
            if not fast_preview:
                render_still_camera(
                    scene,
                    get_render_camera("OverviewCamera"),
                    output_directory / "full_exercise.png",
                    0,
                    show_labels=True,
                    show_arrows=True,
                )
            render_video_cameras(
                scene,
                output_directory,
                fast_preview=fast_preview,
            )
        elif render_mode == "images":
            image_selections = exercise.get("image_movement_selections")
            if image_selections is None:
                image_selections = [None]
            if not isinstance(image_selections, list) or not image_selections:
                raise ValueError("At least one image movement selection is required.")
            image_views = (
                ("OverviewCamera", "overview", True, True, False),
                ("ActionCamera", "perspective", True, False, True),
            )
            for image_index, image_selection in enumerate(image_selections, start=1):
                selected_players = None
                if image_selection is not None:
                    if not isinstance(image_selection, dict):
                        raise ValueError("Invalid image movement selection.")
                    visible_players = image_selection.get("players")
                    player_orders = image_selection.get("player_orders")
                    ball_orders = image_selection.get("ball_orders")
                    if (
                        not isinstance(visible_players, list)
                        or any(not isinstance(player_id, str) for player_id in visible_players)
                        or not isinstance(player_orders, list)
                        or any(not isinstance(order, int) for order in player_orders)
                        or not isinstance(ball_orders, list)
                        or any(not isinstance(order, int) for order in ball_orders)
                    ):
                        raise ValueError("Invalid image movement selection.")
                    selected_players = set(visible_players)
                    create_movement_arrows(
                        movements,
                        players,
                        queues,
                        width,
                        height,
                        include_direction_arrows=False,
                        selected_player_orders=set(player_orders),
                        selected_ball_orders=set(ball_orders),
                        assigned=assigned,
                    )

                filename_prefix = (
                    f"image_{image_index}_"
                    if len(image_selections) > 1
                    else ""
                )
                for (
                    camera_name,
                    image_name,
                    show_labels,
                    show_arrows,
                    orient_labels_to_camera,
                ) in image_views:
                    render_still_camera(
                        scene,
                        get_render_camera(camera_name),
                        output_directory / f"{filename_prefix}{image_name}.png",
                        0,
                        show_labels=show_labels,
                        show_arrows=show_arrows,
                        orient_labels_to_camera=orient_labels_to_camera,
                        visible_player_ids=selected_players,
                        player_objects=assigned,
                    )
        else:
            camera_name = {
                "top": "OverviewCamera",
                "perspective": "ActionCamera",
            }[render_mode]
            camera = get_render_camera(camera_name)
            render_video_camera(
                scene,
                camera,
                output_directory / f"{render_mode}_view.mp4",
            )


arguments = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
render_mode = None
render_directory = None
video_playback_speed = VIDEO_PLAYBACK_SPEED
fast_preview = "--fast-preview" in arguments
custom_render_index = (
    arguments.index("--render-custom-cameras")
    if "--render-custom-cameras" in arguments
    else None
)
if "--video-speed" in arguments:
    speed_index = arguments.index("--video-speed")
    if speed_index + 1 >= len(arguments):
        raise ValueError("--video-speed requires a speed between 0.1 and 1.0.")
    video_playback_speed = float(arguments[speed_index + 1])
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
if custom_render_index is not None:
    if custom_render_index + 1 >= len(arguments):
        raise ValueError("--render-custom-cameras requires an output directory.")
    try:
        render_custom_exercise_cameras(
            bpy.context.scene,
            arguments[custom_render_index + 1],
        )
    except Exception:
        traceback.print_exc()
        sys.exit(1)
else:
    try:
        apply_exercise(render_mode, render_directory, video_playback_speed, fast_preview)
    finally:
        if fast_preview and render_mode == "video" and not bpy.app.background:
            bpy.ops.wm.quit_blender()
