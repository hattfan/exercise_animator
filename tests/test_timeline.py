import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from floorball_sketch import (
    BALL_PICKUP,
    BALL_TO_SPACE,
    FRAME_RATE,
    FloorballSketch,
    GOALIE_SIDE_STEP,
    VIDEO_TEXT_SIZE_MULTIPLIER,
    _is_valid_video_text_overlay,
    _shift_exercise_activity,
    _timeline_overlap_intervals,
    infer_ball_assignments,
)


class FakeTimelineCanvas:
    def __init__(self):
        self.scroll = None
        self.configuration = {}
        self.offset = 0.0
        self.y_offset = 0.0
        self.moves = []

    def canvasx(self, value):
        return value + self.offset

    def canvasy(self, value):
        return value + self.y_offset

    def winfo_exists(self):
        return True

    def xview(self):
        return (0.0, 1.0)

    def move(self, tag, delta_x, delta_y):
        self.moves.append((tag, delta_x, delta_y))

    def yview_scroll(self, steps, units):
        self.scroll = (steps, units)

    def configure(self, **kwargs):
        self.configuration.update(kwargs)


class FakeVariable:
    def __init__(self, value=None):
        self.value = value

    def set(self, _value):
        self.value = _value

    def get(self):
        return self.value


class FakeMarkerCanvas:
    def __init__(self):
        self.items = []
        self.tags = []

    def __getattr__(self, name):
        if not name.startswith("create_"):
            raise AttributeError(name)

        def create_item(*args, **kwargs):
            self.items.append((name, args, kwargs))
            return len(self.items)

        return create_item

    def find_all(self):
        return tuple(range(1, len(self.items) + 1))

    def addtag_withtag(self, tag, item_id):
        self.tags.append((tag, item_id))


class LanguageVoicePreviewTests(unittest.TestCase):
    def test_swedish_voice_is_preferred_with_english_as_fallback(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch.voice_audio_var = FakeVariable("")
        sketch.voice_audio_swedish_var = FakeVariable("swedish.mp3")
        sketch.voice_audio_english_var = FakeVariable("english.mp3")

        sketch._language_audio_paths_changed()
        self.assertEqual(sketch.voice_audio_var.get(), "swedish.mp3")

        sketch.voice_audio_swedish_var.set("")
        sketch._language_audio_paths_changed()
        self.assertEqual(sketch.voice_audio_var.get(), "english.mp3")


class PlayerPositionTests(unittest.TestCase):
    def test_position_keyframes_hold_until_their_frame(self):
        player = {
            "x": 0.4,
            "y": 0.5,
            "keyframes": [
                {"frame": 1, "x": 0.4, "y": 0.5},
                {"frame": 209, "x": 0.2, "y": 0.5},
            ],
        }

        self.assertEqual(FloorballSketch._position_at(player, 34), (0.4, 0.5))
        self.assertEqual(FloorballSketch._position_at(player, 208), (0.4, 0.5))
        self.assertEqual(FloorballSketch._position_at(player, 209), (0.2, 0.5))


class CanvasPanningTests(unittest.TestCase):
    @staticmethod
    def make_sketch():
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch.view_pan_x = 0.0
        sketch.view_pan_y = 0.0
        sketch._draw = Mock()
        return sketch

    def test_touchpad_scroll_pans_vertically(self):
        sketch = self.make_sketch()

        result = sketch._pan_mousewheel(SimpleNamespace(delta=120, state=0))

        self.assertEqual(sketch.view_pan_y, -60.0)
        self.assertEqual(sketch.view_pan_x, 0.0)
        self.assertEqual(result, "break")
        sketch._draw.assert_called_once_with()

    def test_shift_mousewheel_pans_horizontally_at_reduced_speed(self):
        sketch = self.make_sketch()

        sketch._pan_mousewheel(SimpleNamespace(delta=120, state=0x0001))

        self.assertEqual(sketch.view_pan_x, -18.0)
        self.assertEqual(sketch.view_pan_y, 0.0)

    def test_native_horizontal_and_vertical_scroll_deltas_pan_both_axes(self):
        sketch = self.make_sketch()

        sketch._pan_mousewheel(
            SimpleNamespace(delta=0, deltaX=8, deltaY=-4, state=0)
        )

        self.assertEqual(sketch.view_pan_x, -4.0)
        self.assertEqual(sketch.view_pan_y, 2.0)


class TimelineOverlapTests(unittest.TestCase):
    def test_many_overlapping_video_text_events_create_one_overlap_interval(self):
        events = [
            {"start": 1, "end": 365 + index}
            for index in range(7)
        ]

        self.assertEqual(_timeline_overlap_intervals(events), [(1, 370)])

    def test_adjacent_events_do_not_count_as_overlapping(self):
        events = [
            {"start": 1, "end": 5},
            {"start": 5, "end": 10},
        ]

        self.assertEqual(_timeline_overlap_intervals(events), [])


class VideoTextTimelineDeletionTests(unittest.TestCase):
    def test_selecting_text_and_pressing_delete_removes_and_redraws_it(self):
        overlay = {
            "text": "Practice",
            "x": 0.5,
            "y": 0.5,
            "font_size": 100,
            "start_frame": 10,
            "end_frame": 30,
        }
        event = {
            "move": overlay,
            "track": "video_text",
            "start": 10,
            "end": 30,
            "left": 180,
            "right": 260,
            "top": 35,
            "bottom": 50,
        }
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch.video_text_overlays = [overlay]
        sketch.label_intervals = []
        sketch.pause_intervals = []
        sketch.moves = []
        sketch.timeline_rows = [{
            "kind": "video_text",
            "top": 30,
            "height": 40,
            "events": [event],
        }]
        sketch.timeline_canvas = FakeTimelineCanvas()
        sketch.timeline_drag = None
        sketch.selected_equipment_id = "E1"
        sketch.selected_timeline_text_overlay = None
        sketch.selected_timeline_label_interval = None
        sketch.selected_timeline_pause = None
        sketch.selected_timeline_move = None
        sketch.selected_timeline_moves = []
        sketch.selected_timeline_ball = None
        sketch._timeline_frame_at = Mock(return_value=10)
        sketch._seek_timeline_to_x = Mock()
        sketch._capture_undo_state = Mock(return_value={"moves": []})
        sketch._record_undo = Mock()
        sketch._draw = Mock()
        sketch._draw_timeline = Mock()
        sketch._text_input_has_focus = Mock(return_value=False)
        sketch.status_var = Mock()

        sketch._timeline_mouse_down(SimpleNamespace(x=200, y=40, state=0))
        sketch._delete_shortcut(SimpleNamespace())

        self.assertEqual(sketch.video_text_overlays, [])
        self.assertIsNone(sketch.selected_timeline_text_overlay)
        self.assertIsNone(sketch.selected_equipment_id)
        self.assertEqual(sketch._draw.call_count, 2)
        self.assertEqual(sketch._draw_timeline.call_count, 2)
        sketch._record_undo.assert_called_once_with()
        sketch.status_var.set.assert_called_once_with("Removed video text.")


class VideoTextPreviewTests(unittest.TestCase):
    def test_click_places_pending_video_text_at_the_chosen_canvas_position(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch.mode = "place_video_text"
        sketch._pending_video_text = {
            "text": "Pass here",
            "font_size": 150,
            "start_frame": 10,
            "end_frame": 100,
        }
        sketch._zoomed_canvas_rect = lambda: (20, 30, 220, 130)
        sketch._to_norm = lambda x, y: ((x - 20) / 200, (130 - y) / 100)
        sketch._commit_video_text_overlay = Mock()

        sketch._mouse_down(SimpleNamespace(x=75, y=85))

        sketch._commit_video_text_overlay.assert_called_once_with({
            "text": "Pass here",
            "font_size": 150,
            "start_frame": 10,
            "end_frame": 100,
            "x": 0.275,
            "y": 0.45,
        })

    def test_active_video_text_is_drawn_in_its_quadrant(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch.canvas = Mock()
        sketch.video_text_overlays = [
            {
                "text": quadrant,
                "quadrant": quadrant,
                "start_frame": 10,
                "end_frame": 20,
            }
            for quadrant in (
                "top_left",
                "top_right",
                "bottom_left",
                "bottom_right",
            )
        ]

        sketch._draw_video_text_overlays(
            10,
            (0, 0, 400, 200),
            1.0,
        )

        visible_text = [
            call.kwargs
            for call in sketch.canvas.create_text.call_args_list
            if call.kwargs["fill"] == "white"
        ]
        self.assertEqual(
            [item["anchor"] for item in visible_text],
            ["nw", "ne", "sw", "se"],
        )
        self.assertEqual(
            [item["text"] for item in visible_text],
            ["top_left", "top_right", "bottom_left", "bottom_right"],
        )
        self.assertEqual(
            [item["font"][1] for item in visible_text],
            [14, 14, 14, 14],
        )

        sketch._draw_video_text_overlays(20, (0, 0, 400, 200), 1.0)
        self.assertEqual(len(sketch.canvas.create_text.call_args_list), 20)

    def test_video_text_can_be_placed_at_any_canvas_coordinate_and_resized(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch.canvas = Mock()
        sketch.video_text_overlays = [{
            "text": "Anywhere",
            "x": 0.25,
            "y": 0.75,
            "font_size": 200,
            "start_frame": 1,
            "end_frame": 10,
        }]

        sketch._draw_video_text_overlays(1, (10, 20, 410, 220), 1.0)

        text = next(
            call for call in sketch.canvas.create_text.call_args_list
            if call.kwargs["fill"] == "white"
        )
        self.assertEqual(text.args, (110, 70))
        self.assertEqual(text.kwargs["anchor"], "center")
        self.assertEqual(
            text.kwargs["font"][1],
            max(10, round(200 * 0.045 * VIDEO_TEXT_SIZE_MULTIPLIER * 2)),
        )

    def test_video_text_validation_accepts_free_positions_and_sizes(self):
        overlay = {
            "text": "Pass here",
            "x": 0.35,
            "y": 0.7,
            "font_size": 150,
            "start_frame": 1,
            "end_frame": 20,
        }

        self.assertTrue(_is_valid_video_text_overlay(overlay))

        overlay["x"] = 1.1
        self.assertFalse(_is_valid_video_text_overlay(overlay))

        overlay["x"] = 0.35
        overlay["font_size"] = 301
        self.assertFalse(_is_valid_video_text_overlay(overlay))


class StartMoveAtPlayheadShortcutTests(unittest.TestCase):
    def test_ctrl_p_toggles_setting_and_shows_current_state(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch.start_move_at_playhead_var = FakeVariable(False)
        sketch._shortcut_toast_generation = 0
        sketch.shortcut_toast_label = Mock()
        scheduled_callbacks = []
        sketch.root = Mock()
        sketch.root.after.side_effect = (
            lambda _delay, callback: scheduled_callbacks.append(callback)
        )

        result = sketch._toggle_start_move_at_playhead()

        self.assertEqual(result, "break")
        self.assertTrue(sketch.start_move_at_playhead_var.get())
        sketch.shortcut_toast_label.configure.assert_called_with(
            text="Start new moves at playhead: ON"
        )
        sketch.shortcut_toast_label.place.assert_called_with(
            relx=1.0, rely=1.0, anchor="se", x=-18, y=-18
        )

        old_hide = scheduled_callbacks[0]
        sketch._toggle_start_move_at_playhead()
        self.assertFalse(sketch.start_move_at_playhead_var.get())
        old_hide()
        sketch.shortcut_toast_label.place_forget.assert_not_called()
        scheduled_callbacks[1]()
        sketch.shortcut_toast_label.place_forget.assert_called_once_with()


class TextInputShortcutTests(unittest.TestCase):
    def test_animation_shortcuts_are_ignored_while_text_input_has_focus(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch._text_input_has_focus = lambda: True

        callbacks = (
            sketch._undo,
            sketch._redo,
            sketch._toggle_start_move_at_playhead,
            sketch._hide_arrows_shortcut,
            sketch._unhide_arrows_shortcut,
            sketch._space_playback,
            sketch._cancel_redraw,
        )

        self.assertEqual(
            [callback(object()) for callback in callbacks],
            [None] * len(callbacks),
        )

    def test_delete_shortcut_preserves_text_editing(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch._text_input_has_focus = lambda: True
        sketch._delete_selected_or_last_move = Mock()

        result = sketch._delete_shortcut(object())

        self.assertEqual(result, "break")
        sketch._delete_selected_or_last_move.assert_not_called()

    def test_delete_shortcut_still_deletes_when_text_input_is_not_focused(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch._text_input_has_focus = lambda: False
        sketch._delete_selected_or_last_move = Mock()

        result = sketch._delete_shortcut(object())

        self.assertEqual(result, "break")
        sketch._delete_selected_or_last_move.assert_called_once_with()


class RedoHistoryTests(unittest.TestCase):
    def setUp(self):
        self.sketch = FloorballSketch.__new__(FloorballSketch)
        self.sketch.undo_stack = ["before"]
        self.sketch.redo_stack = []
        self.sketch._capture_undo_state = Mock(
            side_effect=["current", "undone"]
        )
        self.sketch._restore_undo_state = Mock()
        self.sketch.status_var = Mock()

    def test_ctrl_y_redoes_undo_and_keeps_undo_available(self):
        self.assertEqual(self.sketch._undo(), "break")
        self.assertEqual(self.sketch.undo_stack, [])
        self.assertEqual(self.sketch.redo_stack, ["current"])
        self.sketch._restore_undo_state.assert_called_once_with("before")

        self.assertEqual(self.sketch._redo(), "break")
        self.assertEqual(self.sketch.undo_stack, ["undone"])
        self.assertEqual(self.sketch.redo_stack, [])
        self.sketch._restore_undo_state.assert_called_with("current")

    def test_new_action_clears_redo_history(self):
        self.sketch.redo_stack = ["redo"]

        self.sketch._record_undo(state="new action")

        self.assertEqual(self.sketch.undo_stack, ["before", "new action"])
        self.assertEqual(self.sketch.redo_stack, [])


class BallStealTimelineTests(unittest.TestCase):
    def setUp(self):
        self.sketch = FloorballSketch.__new__(FloorballSketch)
        self.sketch.players = [
            {"id": "R1", "x": 0.2, "y": 0.5},
            {"id": "B1", "x": 0.8, "y": 0.5},
        ]
        self.sketch.balls = [
            {"id": "Ball1", "player": "B1", "start_frame": 1}
        ]
        self.sketch.moves = [
            {
                "order": 1,
                "type": "STEAL",
                "player": "R1",
                "target_player": "B1",
                "start_frame": 10,
                "end_frame": 20,
                "points": [(0.2, 0.5), (0.8, 0.5)],
            },
            {
                "order": 2,
                "type": "DRIBBLE",
                "player": "R1",
                "start_frame": 21,
                "end_frame": 30,
                "points": [(0.8, 0.5), (0.9, 0.5)],
            },
        ]
        self.sketch._preview_position = lambda player, _frame: (
            player["x"],
            player["y"],
        )

    def test_steal_transfers_the_ball_and_enables_following_dribble(self):
        self.assertEqual(
            self.sketch._ball_move_assignments(),
            {1: "Ball1", 2: "Ball1"},
        )
        self.assertTrue(self.sketch._player_has_ball_at_frame("B1", 9))
        self.assertFalse(self.sketch._player_has_ball_at_frame("B1", 10))
        self.assertFalse(self.sketch._player_has_ball_at_frame("R1", 14))
        self.assertTrue(self.sketch._player_has_ball_at_frame("R1", 15))
        self.assertFalse(self.sketch._player_has_ball_at_frame("B1", 20))
        self.assertTrue(self.sketch._player_has_ball_at_frame("R1", 21))

    def test_inferred_ball_starts_with_the_player_being_stolen_from(self):
        self.assertEqual(
            infer_ball_assignments([self.sketch.moves[0]]),
            [{"id": "Ball1", "player": "B1", "start_frame": 10}],
        )

    def test_movement_only_steal_does_not_transfer_a_ball(self):
        self.sketch.moves[0]["transfer_ball"] = False

        self.assertEqual(self.sketch._ball_move_assignments(), {})
        self.assertTrue(self.sketch._player_has_ball_at_frame("B1", 15))
        self.assertFalse(self.sketch._player_has_ball_at_frame("R1", 15))
        self.assertEqual(
            infer_ball_assignments([self.sketch.moves[0]]),
            [],
        )

    def test_steal_uses_the_explicitly_selected_ball(self):
        self.sketch.balls.append({
            "id": "Ball2",
            "player": "B1",
            "start_frame": 1,
        })
        self.sketch.moves[0].update({
            "transfer_ball": True,
            "ball_id": "Ball2",
        })

        self.assertEqual(
            self.sketch._ball_move_assignments(),
            {1: "Ball2", 2: "Ball2"},
        )
        self.assertTrue(self.sketch._player_has_ball_at_frame("B1", 14))
        self.assertFalse(
            self.sketch._player_has_ball_at_frame("R1", 15, ball_id="Ball1")
        )
        self.assertTrue(
            self.sketch._player_has_ball_at_frame("B1", 15, ball_id="Ball1")
        )
        self.assertTrue(
            self.sketch._player_has_ball_at_frame("R1", 15, ball_id="Ball2")
        )

    def test_follow_up_movement_cannot_use_stolen_ball_before_transfer_frame(self):
        self.sketch.moves.append({
            "order": 3,
            "type": "DRIBBLE",
            "player": "R1",
            "start_frame": 14,
            "end_frame": 18,
            "points": [(0.8, 0.5), (0.9, 0.5)],
        })

        assignments = self.sketch._ball_move_assignments()
        self.assertEqual(assignments, {1: "Ball1", 2: "Ball1"})
        self.assertNotIn(3, assignments)

    def test_invalid_explicit_steal_ball_does_not_fall_back_to_another_ball(self):
        self.sketch.moves[0].update({
            "transfer_ball": True,
            "ball_id": "Ball2",
        })

        self.assertEqual(self.sketch._ball_move_assignments(), {})

    def _mouse_up_steal_sketch(self, ball_choice, owns_ball):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch.players = [{"id": "R1"}, {"id": "B1"}]
        sketch.balls = [{"id": "Ball1", "player": "B1", "start_frame": 1}]
        sketch.moves = []
        sketch.current_stroke = [(0.2, 0.5)]
        sketch.current_move_type = FakeVariable("STEAL")
        sketch.order_var = FakeVariable(1)
        sketch.receiver_var = FakeVariable("B1")
        sketch.steal_ball_var = FakeVariable(ball_choice)
        sketch.selected_player = "R1"
        sketch.mode = "draw"
        sketch._placing_player = None
        sketch._placement_start = None
        sketch.start_move_at_playhead_var = FakeVariable(True)
        sketch.timeline_speed_var = FakeVariable(1.0)
        sketch.path_style = FakeVariable("Smooth")
        sketch.status_var = FakeVariable()
        sketch._to_norm = lambda _x, _y: (0.8, 0.5)
        sketch._format_path = lambda points, straight=False: list(points)
        sketch._new_action_start_frame = lambda *_args: 10
        sketch._movement_duration_frames = lambda *_args: 10
        sketch._player_has_ball_at_frame = Mock(return_value=owns_ball)
        sketch._ball_move_assignments = (
            lambda: {1: "Ball1"} if owns_ball else {}
        )
        sketch._record_undo = Mock()
        sketch._draw = Mock()
        sketch._draw_timeline = Mock()
        return sketch

    def test_steal_without_assigned_ball_still_adds_a_timeline_movement(self):
        sketch = self._mouse_up_steal_sketch("Movement only", False)
        sketch._mouse_up(SimpleNamespace(x=100, y=50))

        self.assertEqual(len(sketch.moves), 1)
        self.assertEqual(sketch.moves[0]["type"], "STEAL")
        self.assertEqual(sketch.moves[0]["player"], "R1")
        self.assertEqual(sketch.moves[0]["target_player"], "B1")
        self.assertFalse(sketch.moves[0]["transfer_ball"])
        sketch._player_has_ball_at_frame.assert_not_called()
        sketch._draw_timeline.assert_called_once()
        self.assertIn("movement only, no ball transferred", sketch.status_var.get())

    def test_steal_can_explicitly_transfer_the_selected_ball(self):
        sketch = self._mouse_up_steal_sketch("Ball1", True)

        sketch._mouse_up(SimpleNamespace(x=100, y=50))

        self.assertEqual(len(sketch.moves), 1)
        self.assertTrue(sketch.moves[0]["transfer_ball"])
        self.assertEqual(sketch.moves[0]["ball_id"], "Ball1")
        sketch._player_has_ball_at_frame.assert_called_once_with(
            "B1", 10, ball_id="Ball1"
        )

    def test_steal_rejects_a_selected_ball_not_owned_at_start_frame(self):
        sketch = self._mouse_up_steal_sketch("Ball1", False)

        sketch._mouse_up(SimpleNamespace(x=100, y=50))

        self.assertEqual(sketch.moves, [])
        self.assertIn("is not held by B1 at frame 10", sketch.status_var.get())


class TimelineSchedulingTests(unittest.TestCase):
    def setUp(self):
        self.sketch = FloorballSketch.__new__(FloorballSketch)
        self.sketch.players = [{"id": "R1"}, {"id": "Coach"}]
        self.sketch.balls = [{"id": "Ball1", "player": "R1", "start_frame": 1}]
        self.sketch.moves = []
        self.sketch.timeline_marquee = None
        self.sketch.frame_var = FakeVariable(1)
        self.sketch.timeline_zoom = 4
        self.sketch.pause_intervals = []
        self.sketch._playback_pause_index = 0
        self.sketch._playback_pause_remaining = 0
        self.sketch._playback_pause_elapsed = 0
        self.sketch._playback_pause_seek_index = None
        self.sketch.sound_preview_enabled = False
        self.sketch.timeline_ripple_var = FakeVariable(False)
        self.sketch.start_move_at_playhead_var = FakeVariable(False)

    def test_audio_timeline_track_is_first_and_spans_the_clip_duration(self):
        self.sketch.voice_audio_var = FakeVariable("voice.mp3")
        self.sketch.music_audio_var = FakeVariable("music.mp3")
        self.sketch._timeline_audio_duration = Mock(return_value=4.0)

        rows = self.sketch._timeline_rows([])

        audio_rows = [row for row in rows if row["kind"] == "audio"]
        self.assertEqual(len(audio_rows), 1)
        self.assertEqual(rows[0]["kind"], "audio")
        self.assertEqual(rows[0]["label"], "Voice-over")
        self.assertEqual(rows[0]["height"], 30)
        event = rows[0]["events"][0]
        self.assertEqual((event["start"], event["end"]), (1, 97))
        self.assertEqual(event["label"], "Voice-over · 4.0 s")
        self.assertFalse(event["interactive"])

    def test_audio_timeline_duration_is_not_extended_by_video_pauses(self):
        self.sketch.voice_audio_var = FakeVariable("voice.mp3")
        self.sketch._timeline_audio_duration = Mock(return_value=4.0)
        self.sketch.pause_intervals = [{
            "frame": 10,
            "duration_seconds": 8.0,
        }]

        rows = self.sketch._timeline_rows([])

        audio_row = next(row for row in rows if row["kind"] == "audio")
        event = audio_row["events"][0]
        self.assertEqual(event["end"] - event["start"], 4.0 * FRAME_RATE)

    def test_audio_duration_is_cached_and_closes_the_metadata_clip(self):
        created = []
        closed = []

        class FakeAudioFileClip:
            duration = 2.5

            def __init__(self, path):
                created.append(path)

            def close(self):
                closed.append(True)

        sketch = FloorballSketch.__new__(FloorballSketch)
        with patch.dict(
            "sys.modules",
            {"moviepy": SimpleNamespace(AudioFileClip=FakeAudioFileClip)},
        ):
            self.assertEqual(sketch._timeline_audio_duration("clip.mp3"), 2.5)
            self.assertEqual(sketch._timeline_audio_duration("clip.mp3"), 2.5)

        self.assertEqual(created, ["clip.mp3"])
        self.assertEqual(closed, [True])

    def test_horizontal_timeline_scroll_keeps_lane_labels_at_the_viewport_edge(self):
        canvas = FakeTimelineCanvas()
        canvas.offset = 240
        scrollbar = Mock()
        self.sketch.timeline_canvas = canvas
        self.sketch.timeline_horizontal_scroll = scrollbar
        self.sketch._timeline_label_scroll_x = 0

        self.sketch._timeline_xscroll_changed("0.2", "0.8")

        scrollbar.set.assert_called_once_with("0.2", "0.8")
        self.assertEqual(
            canvas.moves,
            [("timeline_sticky_label", 240, 0)],
        )

    def test_vertical_timeline_scroll_keeps_the_ruler_at_the_viewport_top(self):
        canvas = FakeTimelineCanvas()
        canvas.y_offset = 120
        scrollbar = Mock()
        self.sketch.timeline_canvas = canvas
        self.sketch.timeline_vertical_scroll = scrollbar
        self.sketch._timeline_header_scroll_y = 0

        self.sketch._timeline_yscroll_changed("0.3", "0.9")

        scrollbar.set.assert_called_once_with("0.3", "0.9")
        self.assertEqual(
            canvas.moves,
            [("timeline_sticky_header", 0, 120)],
        )

    def test_timeline_rows_draw_player_helmets_and_ball_markers(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        canvas = FakeMarkerCanvas()
        sketch._draw_timeline_row_marker(
            canvas,
            {
                "kind": "player",
                "player": {"team": "B", "role": "goalkeeper"},
                "label": "BGK1",
            },
            20,
            20,
        )
        self.assertIn("create_arc", [item[0] for item in canvas.items])

        canvas = FakeMarkerCanvas()
        sketch._draw_timeline_row_marker(
            canvas,
            {"kind": "ball", "label": "Ball1"},
            20,
            20,
        )
        self.assertEqual(
            [item[0] for item in canvas.items].count("create_oval"),
            5,
        )
        self.assertEqual(len(canvas.tags), 5)

    def test_run_continues_after_previous_locomotion_despite_overlapping_pass(self):
        self.sketch.moves = [
            {
                "order": 1, "type": "DRIBBLE", "player": "R1",
                "start_frame": 1, "end_frame": 44,
            },
            {
                "order": 2, "type": "PASS", "player": "R1",
                "receiver": "Coach", "start_frame": 31, "end_frame": 62,
            },
        ]

        self.assertEqual(
            self.sketch._new_move_start_frame(3, "R1", "RUN"),
            45,
        )

    def test_goalkeeper_slide_and_rotate_start_together_in_either_creation_order(self):
        slide = {
            "order": 1,
            "type": GOALIE_SIDE_STEP,
            "player": "RGK1",
            "start_frame": 145,
            "end_frame": 169,
            "points": [(0.2, 0.3), (0.5, 0.3)],
        }
        rotation = {
            "order": 1,
            "type": "ROTATE",
            "player": "RGK1",
            "start_frame": 151,
            "end_frame": 168,
            "points": [(0.2, 0.3), (0.2, 0.3)],
        }
        self.sketch.moves = [slide]

        self.assertEqual(
            self.sketch._new_move_start_frame(2, "RGK1", "ROTATE"),
            145,
        )

        self.sketch.moves = [rotation]
        self.assertEqual(
            self.sketch._new_move_start_frame(2, "RGK1", GOALIE_SIDE_STEP),
            151,
        )

    def test_goalkeeper_slide_keeps_rotate_overlap_after_older_locomotion(self):
        self.sketch.moves = [
            {
                "order": 1,
                "type": "RUN",
                "player": "RGK1",
                "start_frame": 1,
                "end_frame": 120,
                "points": [(0.1, 0.2), (0.3, 0.2)],
            },
            {
                "order": 2,
                "type": "ROTATE",
                "player": "RGK1",
                "start_frame": 121,
                "end_frame": 140,
                "points": [(0.3, 0.2), (0.3, 0.2)],
            },
        ]

        self.assertEqual(
            self.sketch._overlapped_action_start_frame(
                "RGK1",
                GOALIE_SIDE_STEP,
                3,
                141,
                30,
            ),
            121,
        )

    def test_shot_after_incoming_pass_uses_overlapping_run_variant(self):
        self.sketch.moves = [
            {
                "order": 1, "type": "DRIBBLE", "player": "R1",
                "start_frame": 1, "end_frame": 44,
            },
            {
                "order": 2, "type": "RUN", "player": "R1",
                "start_frame": 45, "end_frame": 78,
            },
            {
                "order": 3, "type": "PASS", "player": "Coach",
                "receiver": "R1", "start_frame": 70, "end_frame": 90,
                "points": [(0.8, 0.3), (0.32, 0.79)],
            },
        ]

        shot_start = self.sketch._overlapped_action_start_frame(
            "R1", "SHOT", 4, 90, 20
        )
        shot = {
            "order": 4, "type": "SHOT", "player": "R1",
            "start_frame": shot_start, "end_frame": shot_start + 20,
        }

        self.assertEqual(shot_start, 70)
        self.assertEqual(
            self.sketch._movement_animation_variant(shot, self.sketch.moves),
            "RUN",
        )
        self.sketch._preview_position = lambda _player, frame: (frame / 100, 0.5)
        self.sketch._align_incoming_pass_to_frame("R1", 4, shot_start)
        incoming = self.sketch.moves[2]
        self.assertEqual(
            (incoming["start_frame"], incoming["end_frame"]),
            (60, 80),
        )
        self.assertEqual(incoming["points"], [(0.8, 0.3), (0.32, 0.79)])
        self.assertEqual(
            incoming["start_frame"]
            + round(
                (incoming["end_frame"] - incoming["start_frame"])
                / 2
            ),
            shot_start,
        )
        self.sketch.moves.append(shot)
        player_row = self.sketch._timeline_rows(self.sketch.moves)[0]
        shot_event = next(
            event for event in player_row["events"]
            if event["move"]["type"] == "SHOT"
        )
        run_event = next(
            event for event in player_row["events"]
            if event["move"]["type"] == "RUN"
        )
        self.assertEqual(shot_event["start"], 57)
        self.assertEqual(shot_event["end"], shot["end_frame"])
        self.assertLess(shot_event["start"], run_event["end"])

    def test_running_pass_timeline_keeps_the_same_overlap_as_its_movement(self):
        run = {
            "order": 1, "type": "RUN", "player": "R1",
            "start_frame": 20, "end_frame": 70,
        }
        passing = {
            "order": 2, "type": "PASS", "player": "R1",
            "start_frame": 55, "end_frame": 85,
        }
        self.sketch.moves = [run, passing]

        row = self.sketch._timeline_rows(self.sketch.moves)[0]
        pass_event = next(
            event for event in row["events"]
            if event["move"] is passing
        )

        self.assertEqual((pass_event["start"], pass_event["end"]), (42, 85))

    def test_video_text_uses_its_own_resizable_timeline_row(self):
        overlay = {
            "text": "Watch the pass",
            "quadrant": "top_left",
            "start_frame": 25,
            "end_frame": 73,
        }
        self.sketch.video_text_overlays = [overlay]

        row = next(
            row for row in self.sketch._timeline_rows(self.sketch.moves)
            if row["kind"] == "video_text"
        )

        self.assertEqual(row["label"], "Video text")
        self.assertEqual(len(row["events"]), 1)
        self.assertIs(row["events"][0]["move"], overlay)
        self.assertEqual(
            (row["events"][0]["start"], row["events"][0]["end"]),
            (25, 73),
        )
        self.assertEqual(row["events"][0]["label"], "Watch the pass (2s)")

    def test_video_text_timeline_resize_changes_its_duration(self):
        overlay = {
            "text": "Watch the pass",
            "quadrant": "top_left",
            "start_frame": 25,
            "end_frame": 73,
        }
        self.sketch.timeline_canvas = FakeTimelineCanvas()
        self.sketch._draw_timeline = Mock()
        self.sketch.timeline_drag = {
            "kind": "video_text",
            "mode": "resize",
            "move": overlay,
            "x": 0,
            "start": 25,
            "end": 73,
        }

        self.sketch._timeline_mouse_drag(SimpleNamespace(x=8))

        self.assertEqual(overlay["start_frame"], 25)
        self.assertEqual(overlay["end_frame"], 75)
        self.sketch._draw_timeline.assert_called_once_with()

    def test_preview_facing_follows_the_active_run_path(self):
        self.sketch.players[0]["facing_degrees"] = 25.0
        self.sketch.moves = [
            {
                "order": 1,
                "type": "RUN",
                "player": "R1",
                "start_frame": 1,
                "end_frame": 11,
                "points": [(0.1, 0.2), (0.5, 0.2), (0.5, 0.6)],
            },
        ]

        self.assertEqual(
            self.sketch._preview_facing_degrees(self.sketch.players[0], 5),
            0.0,
        )
        self.assertEqual(
            self.sketch._preview_facing_degrees(self.sketch.players[0], 10),
            90.0,
        )
        self.assertEqual(
            self.sketch._preview_facing_degrees(self.sketch.players[1], 10),
            0.0,
        )

    def test_goalkeeper_side_step_keeps_facing_while_moving(self):
        goalie = {
            "id": "RGK1",
            "role": "goalkeeper",
            "facing_degrees": 25.0,
        }
        self.sketch.moves = [{
            "order": 1,
            "type": GOALIE_SIDE_STEP,
            "player": "RGK1",
            "start_frame": 1,
            "end_frame": 11,
            "points": [(0.5, 0.2), (0.5, 0.8)],
        }]

        self.assertEqual(self.sketch._preview_facing_degrees(goalie, 5), 25.0)
        self.assertEqual(self.sketch._preview_facing_degrees(goalie, 11), 25.0)

    def test_goalkeeper_run_follows_the_direction_of_its_path(self):
        goalie = {
            "id": "RGK1",
            "role": "goalkeeper",
            "facing_degrees": 25.0,
        }
        self.sketch.moves = [{
            "order": 1,
            "type": "RUN",
            "player": "RGK1",
            "start_frame": 1,
            "end_frame": 11,
            "points": [(0.5, 0.2), (0.5, 0.8)],
        }]

        self.assertEqual(self.sketch._preview_facing_degrees(goalie, 5), 90.0)

    def test_rotate_does_not_override_a_simultaneous_goalkeeper_slide_position(self):
        goalie = {
            "id": "RGK1",
            "role": "goalkeeper",
            "x": 0.2,
            "y": 0.3,
        }
        self.sketch.moves = [
            {
                "order": 1,
                "type": GOALIE_SIDE_STEP,
                "player": "RGK1",
                "start_frame": 1,
                "end_frame": 11,
                "points": [(0.2, 0.3), (0.8, 0.3)],
            },
            {
                "order": 2,
                "type": "ROTATE",
                "player": "RGK1",
                "start_frame": 1,
                "end_frame": 10,
                "points": [(0.2, 0.3), (0.2, 0.3)],
            },
        ]

        self.assertEqual(self.sketch._preview_position(goalie, 6), (0.5, 0.3))

    def test_goalkeeper_side_step_button_is_only_enabled_for_a_goalkeeper(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch.players = [
            {"id": "R1"},
            {"id": "RGK1", "role": "goalkeeper"},
        ]
        sketch.selected_player = "R1"
        sketch.current_move_type = FakeVariable("RUN")
        side_step_button = Mock()
        sketch.action_buttons = {GOALIE_SIDE_STEP: side_step_button}

        sketch._update_action_buttons()
        side_step_button.configure.assert_called_with(
            style="Tool.TButton",
            state="disabled",
        )

        sketch.selected_player = "RGK1"
        sketch._update_action_buttons()
        side_step_button.configure.assert_called_with(
            style="Tool.TButton",
            state="normal",
        )

    def test_preview_facing_points_backwards_during_backrun(self):
        self.sketch.moves = [
            {
                "order": 1,
                "type": "BACKRUN",
                "player": "R1",
                "start_frame": 1,
                "end_frame": 11,
                "points": [(0.1, 0.2), (0.5, 0.2)],
            },
        ]

        self.assertEqual(
            self.sketch._preview_facing_degrees(self.sketch.players[0], 5),
            180.0,
        )

    def test_preview_facing_during_dribble_follows_the_movement_path(self):
        self.sketch.moves = [
            {
                "order": 1,
                "type": "DRIBBLE",
                "player": "R1",
                "start_frame": 1,
                "end_frame": 11,
                "points": [(0.1, 0.2), (0.5, 0.2)],
            },
        ]

        with patch.object(
            self.sketch,
            "_dribble_path",
            return_value=[(0.1, 0.2), (0.5, 0.6)],
        ) as dribble_path:
            facing = self.sketch._preview_facing_degrees(
                self.sketch.players[0],
                5,
            )

        self.assertEqual(facing, 0.0)
        dribble_path.assert_not_called()

    def test_direct_pass_starts_at_arrival_but_hold_waits(self):
        run = {
            "order": 0, "type": "RUN", "player": "Coach",
            "start_frame": 1, "end_frame": 60,
        }
        incoming = {
            "order": 1, "type": "PASS", "player": "R1",
            "receiver": "Coach", "start_frame": 31, "end_frame": 63,
            "direct_pass": True,
        }
        self.sketch.moves = [run, incoming]
        self.assertEqual(
            self.sketch._new_move_start_frame(2, "Coach", "PASS"),
            47,
        )
        self.assertEqual(
            self.sketch._overlapped_action_start_frame("Coach", "PASS", 2, 63, 20),
            47,
        )

        incoming["direct_pass"] = False
        self.assertEqual(
            self.sketch._new_move_start_frame(2, "Coach", "PASS"),
            63,
        )
        self.assertEqual(
            self.sketch._overlapped_action_start_frame("Coach", "PASS", 2, 63, 20),
            63,
        )

    def test_timeline_groups_players_and_ball_and_uses_ball_travel_time(self):
        self.sketch.moves = [
            {
                "order": 1, "type": "DRIBBLE", "player": "R1",
                "start_frame": 1, "end_frame": 44,
            },
            {
                "order": 2, "type": "PASS", "player": "R1",
                "receiver": "Coach", "start_frame": 31, "end_frame": 63,
            },
            {
                "order": 3, "type": "PASS", "player": "Coach",
                "receiver": "R1", "start_frame": 47, "end_frame": 67,
            },
        ]

        rows = self.sketch._timeline_rows(self.sketch.moves)

        self.assertEqual(
            [row["label"] for row in rows],
            ["R1", "Ball1", "Coach", "Player labels"],
        )
        ball_pass = next(event for event in rows[1]["events"] if event["move"]["order"] == 2)
        self.assertEqual((ball_pass["start"], ball_pass["end"]), (31, 47))
        r1_events = rows[0]["events"]
        self.assertNotEqual(r1_events[0]["slot"], r1_events[1]["slot"])
        self.assertEqual(
            self.sketch._ball_move_assignments(),
            {1: "Ball1", 2: "Ball1", 3: "Ball1"},
        )

    def test_clicking_empty_labels_row_does_not_move_the_playhead(self):
        self.sketch.label_intervals = []
        self.sketch.timeline_canvas = FakeTimelineCanvas()
        self.sketch.timeline_rows = [{
            "label": "Player labels",
            "kind": "labels",
            "top": 30,
            "height": 40,
            "events": [],
        }]
        self.sketch.timeline_drag = None
        self.sketch.timeline_marquee = None
        self.sketch._timeline_frame_at = Mock(return_value=10)
        self.sketch._seek_timeline_to_x = Mock()

        self.sketch._timeline_mouse_down(SimpleNamespace(x=216, y=45, state=0))

        self.assertEqual(self.sketch.label_intervals, [])
        self.assertIsNone(self.sketch.timeline_drag)
        self.sketch._seek_timeline_to_x.assert_not_called()

    def test_clicking_the_timeline_ruler_moves_the_playhead(self):
        self.sketch.timeline_canvas = FakeTimelineCanvas()
        self.sketch._seek_timeline_to_x = Mock()

        self.sketch._timeline_mouse_down(SimpleNamespace(x=216, y=12, state=0))

        self.sketch._seek_timeline_to_x.assert_called_once_with(216, 180)

    def test_clicking_a_movement_block_selects_it_without_moving_the_playhead(self):
        move = {
            "order": 1,
            "type": "RUN",
            "player": "R1",
            "start_frame": 10,
            "end_frame": 30,
            "points": [(0.2, 0.3), (0.4, 0.5)],
            "speed": 1.0,
        }
        self.sketch.timeline_canvas = FakeTimelineCanvas()
        self.sketch.timeline_rows = [{
            "kind": "player",
            "top": 30,
            "height": 40,
            "events": [{
                "left": 180,
                "right": 260,
                "top": 35,
                "bottom": 50,
                "move": move,
            }],
        }]
        self.sketch.moves = [move]
        self.sketch.selected_timeline_moves = []
        self.sketch.selected_timeline_move = None
        self.sketch.selected_timeline_ball = None
        self.sketch.timeline_speed_var = FakeVariable(1.0)
        self.sketch.timeline_ripple_var = FakeVariable(False)
        self.sketch.timeline_ruler_only_seek_var = FakeVariable(True)
        self.sketch._seek_timeline_to_x = Mock()
        self.sketch._capture_undo_state = Mock(return_value={})
        self.sketch._update_flip_pass_control = Mock()
        self.sketch._draw = Mock()
        self.sketch._draw_timeline = Mock()

        self.sketch._timeline_mouse_down(SimpleNamespace(x=200, y=40, state=0))

        self.assertEqual(self.sketch.selected_timeline_moves, [move])
        self.sketch._seek_timeline_to_x.assert_not_called()

    def test_clicking_a_movement_block_seeks_when_ruler_only_mode_is_disabled(self):
        move = {
            "order": 1,
            "type": "RUN",
            "player": "R1",
            "start_frame": 10,
            "end_frame": 30,
            "points": [(0.2, 0.3), (0.4, 0.5)],
            "speed": 1.0,
        }
        self.sketch.timeline_canvas = FakeTimelineCanvas()
        self.sketch.timeline_rows = [{
            "kind": "player",
            "top": 30,
            "height": 40,
            "events": [{
                "left": 180,
                "right": 260,
                "top": 35,
                "bottom": 50,
                "move": move,
            }],
        }]
        self.sketch.moves = [move]
        self.sketch.selected_timeline_moves = []
        self.sketch.selected_timeline_move = None
        self.sketch.selected_timeline_ball = None
        self.sketch.timeline_speed_var = FakeVariable(1.0)
        self.sketch.timeline_ripple_var = FakeVariable(False)
        self.sketch.timeline_ruler_only_seek_var = FakeVariable(False)
        self.sketch._seek_timeline_to_x = Mock()
        self.sketch._capture_undo_state = Mock(return_value={})
        self.sketch._update_flip_pass_control = Mock()
        self.sketch._draw = Mock()
        self.sketch._draw_timeline = Mock()

        self.sketch._timeline_mouse_down(SimpleNamespace(x=200, y=40, state=0))

        self.assertEqual(self.sketch.selected_timeline_moves, [move])
        self.sketch._seek_timeline_to_x.assert_called_once_with(200, 180)

    def test_add_player_labels_button_creates_interval_at_playhead(self):
        self.sketch.label_intervals = []
        self.sketch.playing = False
        self.sketch.frame_var.set(10)
        self.sketch._record_undo = Mock()
        self.sketch._draw = Mock()
        self.sketch._draw_timeline = Mock()
        self.sketch.status_var = Mock()

        self.sketch._add_player_labels()

        interval = self.sketch.label_intervals[0]
        self.assertEqual(interval["type"], "LABELS")
        self.assertEqual((interval["start_frame"], interval["end_frame"]), (
            10,
            10 + 3 * FRAME_RATE,
        ))
        self.assertIs(self.sketch.selected_timeline_label_interval, interval)
        self.sketch._record_undo.assert_called_once_with()
        self.sketch._draw.assert_called_once_with()
        self.sketch._draw_timeline.assert_called_once_with()

    def test_timeline_shows_the_fixed_video_intro_label_interval(self):
        self.sketch.label_intervals = []
        self.sketch.label_intro_duration_seconds = 3.0

        labels_row = next(
            row for row in self.sketch._timeline_rows([])
            if row["kind"] == "labels"
        )
        intro = next(
            event for event in labels_row["events"]
            if event.get("fixed_intro")
        )

        self.assertEqual((intro["start"], intro["end"]), (1, 71))
        self.assertEqual(intro["label"], "Intro labels (3s)")
        self.assertFalse(intro["interactive"])
        self.assertEqual(self.sketch.label_intervals, [])

    def test_new_movements_start_after_the_fixed_label_intro(self):
        self.sketch.label_intro_duration_seconds = 3.0
        self.sketch.label_intro_delay_applied = True

        self.assertEqual(self.sketch._new_move_start_frame(1, "R1", "RUN"), 72)

    def test_activity_shift_moves_timeline_data_after_the_intro(self):
        exercise = {
            "players": [{"keyframes": [{"frame": 1, "x": 0.2, "y": 0.3}]}],
            "movements": [{"start_frame": 1, "end_frame": 20}],
            "balls": [{"start_frame": 1}],
            "label_intervals": [{"start_frame": 1, "end_frame": 10}],
            "pause_intervals": [{"frame": 1, "duration_seconds": 2.0}],
        }

        _shift_exercise_activity(exercise, 71)

        self.assertEqual(exercise["players"][0]["keyframes"][0]["frame"], 72)
        self.assertEqual(
            (exercise["movements"][0]["start_frame"], exercise["movements"][0]["end_frame"]),
            (72, 91),
        )
        self.assertEqual(exercise["balls"][0]["start_frame"], 72)
        self.assertEqual(
            (exercise["label_intervals"][0]["start_frame"], exercise["label_intervals"][0]["end_frame"]),
            (72, 81),
        )
        self.assertEqual(exercise["pause_intervals"][0]["frame"], 72)

    def test_delete_selected_removes_player_label_interval(self):
        interval = {
            "type": "LABELS",
            "order": 1,
            "start_frame": 10,
            "end_frame": 30,
        }
        self.sketch.label_intervals = [interval]
        self.sketch.selected_timeline_label_interval = interval
        self.sketch._record_undo = Mock()
        self.sketch._draw_timeline = Mock()
        self.sketch.status_var = Mock()

        self.sketch._delete_selected_moves()

        self.assertEqual(self.sketch.label_intervals, [])
        self.assertIsNone(self.sketch.selected_timeline_label_interval)
        self.sketch._record_undo.assert_called_once_with()
        self.sketch._draw_timeline.assert_called_once_with()
        self.sketch.status_var.set.assert_called_once_with(
            "Removed player-label visibility interval."
        )

    def test_rotate_action_animates_facing_and_has_a_timeline_event(self):
        self.sketch.players = [{
            "id": "R1",
            "x": 0.5,
            "y": 0.5,
            "facing_degrees": 0.0,
        }]
        self.sketch.balls = []
        self.sketch.moves = []
        self.sketch.current_stroke = [(0.5, 0.5), (0.5, 0.9)]
        self.sketch.selected_player = "R1"
        self.sketch.frame_var = FakeVariable(10)
        self.sketch.order_var = FakeVariable(1)
        self.sketch.start_move_at_playhead_var = FakeVariable(True)
        self.sketch.timeline_speed_var = FakeVariable(1.0)
        self.sketch._preview_position = lambda _player, _frame: (0.5, 0.5)
        self.sketch._to_canvas = lambda point: (point[0] * 100, point[1] * 100)
        self.sketch._record_undo = Mock()
        self.sketch._draw = Mock()
        self.sketch._draw_timeline = Mock()
        self.sketch.status_var = Mock()

        self.sketch._finish_rotation(SimpleNamespace(x=50, y=10))
        rotation = self.sketch.moves[0]
        player_row = self.sketch._timeline_rows(self.sketch.moves)[0]
        event = player_row["events"][0]
        duration_frames = self.sketch._rotation_duration_frames(90.0)

        self.assertEqual(rotation["type"], "ROTATE")
        self.assertEqual(rotation["start_frame"], 10)
        self.assertEqual(rotation["end_frame"], 10 + duration_frames)
        self.assertAlmostEqual(rotation["rotation_delta_degrees"], 90.0)
        self.assertAlmostEqual(
            self.sketch._preview_facing_degrees(
                self.sketch.players[0],
                10 + duration_frames / 2,
            ),
            45.0,
        )
        self.assertEqual(
            (event["start"], event["end"], event["label"]),
            (10, 10 + duration_frames, "Rotate"),
        )

    def test_clicking_a_running_path_selects_it_before_the_player(self):
        movement = {
            "order": 1,
            "type": "RUN",
            "player": "R1",
            "start_frame": 1,
            "end_frame": 20,
            "points": [(0.1, 0.2), (0.8, 0.2)],
        }
        self.sketch.mode = "select"
        self.sketch._zoomed_canvas_rect = lambda: (0, 0, 100, 100)
        self.sketch._hit_equipment = Mock(return_value=None)
        self.sketch._hit_movement_path = Mock(return_value=movement)
        self.sketch._hit_facing_handle = Mock()
        self.sketch._hit_player = Mock()
        self.sketch.timeline_speed_var = FakeVariable(1.0)
        self.sketch.selected_timeline_move = None
        self.sketch.selected_timeline_moves = []
        self.sketch.status_var = Mock()
        self.sketch._update_player_ball_controls = Mock()
        self.sketch._draw_player_buttons = Mock()
        self.sketch._draw_receiver_buttons = Mock()
        self.sketch._draw = Mock()
        self.sketch._draw_timeline = Mock()

        self.sketch._mouse_down(SimpleNamespace(x=50, y=50))

        self.assertIs(self.sketch.selected_timeline_move, movement)
        self.assertEqual(self.sketch.selected_timeline_moves, [movement])
        self.assertEqual(self.sketch.selected_player, "R1")
        self.sketch._draw_timeline.assert_called_once_with()
        self.sketch._hit_facing_handle.assert_not_called()
        self.sketch._hit_player.assert_not_called()

    def test_delete_selected_timeline_movements_removes_only_selected_moves(self):
        first = {"order": 1, "type": "RUN", "player": "R1"}
        second = {"order": 2, "type": "PASS", "player": "R1"}
        remaining = {"order": 3, "type": "RUN", "player": "Coach"}
        self.sketch.moves = [first, second, remaining]
        self.sketch.selected_timeline_move = first
        self.sketch.selected_timeline_moves = [first, second]
        self.sketch.status_var = Mock()
        self.sketch._record_undo = Mock()
        self.sketch._draw = Mock()
        self.sketch._draw_timeline = Mock()

        self.sketch._delete_selected_moves()

        self.assertEqual(self.sketch.moves, [remaining])
        self.assertIsNone(self.sketch.selected_timeline_move)
        self.assertEqual(self.sketch.selected_timeline_moves, [])
        self.sketch._record_undo.assert_called_once_with()
        self.sketch._draw.assert_called_once_with()
        self.sketch._draw_timeline.assert_called_once_with()
        self.sketch.status_var.set.assert_called_once_with(
            "Removed 2 selected movements."
        )

    def test_still_pass_starts_before_pass_without_showing_idle_with_ball(self):
        move = {
            "order": 1, "type": "PASS", "player": "Coach",
            "receiver": "R1", "start_frame": 70, "end_frame": 88,
        }
        self.sketch.moves = [move]

        coach_row = next(
            row for row in self.sketch._timeline_rows(self.sketch.moves)
            if row["label"] == "Coach"
        )

        passing = next(
            event for event in coach_row["events"]
            if event["move"] is move
        )
        self.assertEqual((passing["start"], passing["end"]), (58, 88))
        self.assertFalse(any(
            event.get("label") == "IdleWithBall"
            for event in coach_row["events"]
        ))

    def test_coach_timeline_shows_only_the_actual_pass_event(self):
        self.sketch.players = [{"id": "Coach", "role": "coach"}]
        passing = {
            "order": 1, "type": "PASS", "player": "Coach",
            "receiver": "R1", "start_frame": 70, "end_frame": 90,
            "points": [(0.8, 0.3), (0.32, 0.79)],
        }
        self.sketch.moves = [passing]

        coach_row = self.sketch._timeline_rows(self.sketch.moves)[0]
        pass_events = [
            event for event in coach_row["events"]
            if event["move"] is passing
        ]

        self.assertFalse(any(
            event.get("label") == "IdleWithBall"
            for event in coach_row["events"]
        ))
        self.assertEqual(len(pass_events), 1)
        self.assertEqual((pass_events[0]["start"], pass_events[0]["end"]), (58, 90))

    def test_goalkeeper_save_is_shown_on_goalkeeper_timeline(self):
        self.sketch.players = [
            {"id": "R1", "x": 0.8, "y": 0.5},
            {"id": "RGK1", "x": 0.3, "y": 0.5, "role": "goalkeeper"},
        ]
        self.sketch.balls = [{"id": "Ball1", "player": "R1", "start_frame": 1}]
        shot = {
            "order": 1, "type": "SHOT", "player": "R1",
            "start_frame": 10, "end_frame": 30,
            "points": [(0.8, 0.5), (0.1, 0.5)],
        }
        self.sketch.moves = [shot]

        goalie_row = next(
            row for row in self.sketch._timeline_rows(self.sketch.moves)
            if row["label"] == "RGK1"
        )
        save = next(
            event for event in goalie_row["events"]
            if event.get("label") == "Goalie Save"
        )

        self.assertEqual((save["start"], save["end"]), (10, 31))
        self.assertFalse(save["interactive"])

    def test_flip_pass_preview_uses_player_positions_and_regular_pass_timing(self):
        self.sketch.players = [{"id": "R1"}, {"id": "Coach"}]
        self.sketch.moves = [{
            "order": 1, "type": "PASS", "player": "R1",
            "receiver": "Coach", "start_frame": 100, "end_frame": 120,
            "flip_pass": True,
            "points": [(0.1, 0.1), (0.11, 0.1)],
        }]
        self.sketch._preview_position = lambda player, _frame: (
            (0.2, 0.3) if player["id"] == "R1" else (0.8, 0.7)
        )
        passing = self.sketch.moves[0]
        start = self.sketch._ball_move_start_frame(passing)
        travel_end = self.sketch._ball_move_travel_end_frame(passing)

        self.assertEqual(travel_end - start, 10)
        self.assertEqual(
            self.sketch._pass_preview_points(passing),
            [(0.2, 0.3), (0.8, 0.7)],
        )
        self.assertEqual(
            self.sketch._ball_positions_at_frame(start + 5),
            [(0.5, 0.5)],
        )
        self.assertEqual(
            self.sketch._ball_positions_at_frame(travel_end),
            [(0.8, 0.7)],
        )

    def test_move_ball_to_space_uses_selected_ball_path_and_releases_possession(self):
        self.sketch.players = [{"id": "R1", "x": 0.2, "y": 0.3}]
        self.sketch.balls = [{"id": "Ball1", "player": "R1", "start_frame": 1}]
        move_ball = {
            "order": 1,
            "type": BALL_TO_SPACE,
            "player": "R1",
            "ball_id": "Ball1",
            "start_frame": 1,
            "end_frame": 11,
            "start_at_playhead": True,
            "points": [(0.2, 0.3), (0.7, 0.8)],
        }
        self.sketch.moves = [move_ball]

        self.assertEqual(self.sketch._ball_move_assignments(), {1: "Ball1"})
        position = self.sketch._ball_positions_at_frame(6)[0]
        self.assertAlmostEqual(position[0], 0.45)
        self.assertAlmostEqual(position[1], 0.55)
        self.assertEqual(
            self.sketch._ball_positions_at_frame(11),
            [(0.7, 0.8)],
        )
        self.assertEqual(
            self.sketch._ball_positions_at_frame(15),
            [(0.7, 0.8)],
        )
        self.assertFalse(self.sketch._player_has_ball_at_frame("R1", 6))
        rows = self.sketch._timeline_rows(self.sketch.moves)
        ball_row = next(row for row in rows if row["kind"] == "ball")
        self.assertEqual(ball_row["label"], "Ball1")
        self.assertTrue(
            any(event.get("label") == "Move to space" for event in ball_row["events"])
        )
        self.assertFalse(any(row["kind"] == "player" for row in rows))

    def test_move_ball_to_space_does_not_move_the_player_in_preview(self):
        player = {
            "id": "R1",
            "x": 0.2,
            "y": 0.3,
            "keyframes": [{"frame": 1, "x": 0.2, "y": 0.3}],
        }
        move_ball = {
            "order": 1,
            "type": BALL_TO_SPACE,
            "player": "R1",
            "ball_id": "Ball1",
            "start_frame": 1,
            "end_frame": 11,
            "points": [(0.2, 0.3), (0.8, 0.7)],
        }
        self.sketch._timed_moves = lambda: [move_ball]

        self.assertEqual(self.sketch._preview_position(player, 11), (0.2, 0.3))

    def test_unowned_ball_uses_its_sketch_position_before_moving(self):
        self.sketch.players = []
        self.sketch.balls = [{
            "id": "Ball1",
            "player": None,
            "start_frame": 1,
            "position": [0.2, 0.3],
        }]
        self.sketch.moves = [{
            "order": 1,
            "type": BALL_TO_SPACE,
            "player": None,
            "ball_id": "Ball1",
            "start_frame": 10,
            "end_frame": 20,
            "points": [(0.2, 0.3), (0.8, 0.7)],
        }]

        self.assertEqual(
            self.sketch._ball_positions_at_frame(5),
            [(0.2, 0.3)],
        )
        self.assertEqual(
            self.sketch._ball_positions_at_frame(15),
            [(0.5, 0.5)],
        )

    def test_move_ball_to_space_starts_from_the_selected_ball_without_a_player(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch.mode = "draw"
        sketch.current_move_type = FakeVariable(BALL_TO_SPACE)
        sketch.move_ball_var = FakeVariable("Ball1")
        sketch.balls = [{"id": "Ball1", "player": "R1", "start_frame": 1}]
        sketch.players = []
        sketch.selected_player = None
        sketch.start_move_at_playhead_var = FakeVariable(True)
        sketch._zoomed_canvas_rect = Mock(return_value=(0, 0, 100, 100))
        sketch._prepare_new_move_order = Mock(return_value=4)
        sketch._new_action_start_frame = Mock(return_value=25)
        sketch._ball_positions_at_frame = Mock(return_value=[(0.35, 0.45)])
        sketch._hit_movable_ball = Mock(return_value=None)
        sketch._hit_equipment = Mock(return_value=None)
        sketch._draw = Mock()

        sketch._mouse_down(SimpleNamespace(x=70, y=40))

        self.assertEqual(sketch.current_stroke, [(0.35, 0.45)])
        self.assertEqual(sketch._ball_to_space_pending["ball_id"], "Ball1")
        self.assertEqual(sketch._ball_to_space_pending["start_frame"], 25)
        sketch._new_action_start_frame.assert_called_once_with(4, "R1", BALL_TO_SPACE)

    def test_move_ball_to_space_starts_by_clicking_a_sketch_equipment_ball(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        equipment_ball = {"id": "E1", "type": "BALL", "x": 0.35, "y": 0.45}
        sketch.mode = "draw"
        sketch.current_move_type = FakeVariable(BALL_TO_SPACE)
        sketch.move_ball_var = FakeVariable("")
        sketch.balls = []
        sketch.equipment = [equipment_ball]
        sketch.next_ball = 1
        sketch.start_move_at_playhead_var = FakeVariable(True)
        sketch._zoomed_canvas_rect = Mock(return_value=(0, 0, 100, 100))
        sketch._prepare_new_move_order = Mock(return_value=4)
        sketch._new_action_start_frame = Mock(return_value=25)
        sketch._hit_movable_ball = Mock(return_value=None)
        sketch._hit_equipment = Mock(return_value=equipment_ball)
        sketch._canvas_scale_factor = Mock(return_value=1)
        sketch._ball_positions_at_frame = Mock(return_value=[(0.35, 0.45)])
        sketch._record_undo = Mock()
        sketch.moves = []
        sketch._placing_player = None
        sketch._placement_start = None
        sketch.path_style = FakeVariable("Smooth")
        sketch.order_var = FakeVariable(1)
        sketch.timeline_speed_var = FakeVariable(1.0)
        sketch.status_var = FakeVariable()
        sketch._to_norm = lambda x, y: (x / 100, y / 100)
        sketch._format_path = lambda points, straight=False: list(points)
        sketch._movement_duration_frames = Mock(return_value=20)
        sketch.selected_timeline_move = None
        sketch.selected_timeline_moves = []
        sketch._draw = Mock()
        sketch._draw_timeline = Mock()

        ball_click = SimpleNamespace(x=35, y=45)
        sketch._mouse_down(ball_click)

        self.assertEqual(sketch.current_stroke, [(0.35, 0.45)])
        self.assertEqual(sketch._ball_to_space_pending["ball_id"], "Ball1")
        self.assertEqual(sketch._ball_to_space_pending["equipment_id"], "E1")
        self.assertEqual(sketch._ball_to_space_pending["player"], None)
        self.assertEqual(sketch.balls, [])

        sketch._mouse_up(ball_click)

        self.assertEqual(sketch.balls[0]["id"], "Ball1")
        self.assertEqual(sketch.move_ball_var.get(), "Ball1")
        self.assertEqual(sketch.moves, [])
        sketch._draw_timeline.assert_called_once_with()

        sketch._hit_equipment.return_value = None
        sketch._mouse_down(SimpleNamespace(x=70, y=70))
        sketch._mouse_up(SimpleNamespace(x=70, y=70))

        self.assertEqual(len(sketch.moves), 1)
        self.assertEqual(sketch.moves[0]["type"], BALL_TO_SPACE)
        self.assertEqual(sketch.moves[0]["ball_id"], "Ball1")
        self.assertEqual(sketch.moves[0]["points"], [(0.35, 0.45), (0.7, 0.7)])

    def test_move_ball_to_space_records_a_straight_arrow_to_destination(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch._ball_to_space_pending = {
            "order": 1,
            "ball_id": "Ball1",
            "player": "R1",
            "start_frame": 10,
            "start_position": (0.2, 0.3),
            "start_at_playhead": True,
        }
        sketch.current_stroke = [
            (0.2, 0.3),
            (0.35, 0.4),
            (0.5, 0.6),
            (0.7, 0.8),
        ]
        sketch.path_style = FakeVariable("Smooth")
        sketch._movement_duration_frames = Mock(return_value=20)
        sketch._record_undo = Mock()
        sketch.moves = []
        sketch.balls = []
        sketch.move_ball_var = FakeVariable("")
        sketch.selected_timeline_move = None
        sketch.selected_timeline_moves = []
        sketch.timeline_speed_var = FakeVariable(1.0)
        sketch.order_var = FakeVariable(1)
        sketch.status_var = FakeVariable()
        sketch._draw = Mock()
        sketch._draw_timeline = Mock()

        sketch._finish_ball_to_space()

        self.assertEqual(sketch.moves[0]["type"], BALL_TO_SPACE)
        self.assertEqual(sketch.moves[0]["ball_id"], "Ball1")
        self.assertEqual(sketch.moves[0]["points"], [(0.2, 0.3), (0.7, 0.8)])
        self.assertTrue(sketch.moves[0]["start_at_playhead"])
        self.assertEqual(sketch.moves[0]["end_frame"], 30)

    def test_move_ball_to_space_converts_clicked_equipment_ball_on_commit(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch._ball_to_space_pending = {
            "order": 1,
            "ball_id": "Ball1",
            "player": None,
            "start_frame": 10,
            "start_position": (0.2, 0.3),
            "start_at_playhead": True,
            "equipment_id": "E1",
            "new_ball_number": 1,
        }
        sketch.current_stroke = [(0.2, 0.3), (0.7, 0.8)]
        sketch.path_style = FakeVariable("Smooth")
        sketch._format_path = lambda points, straight=False: list(points)
        sketch._movement_duration_frames = Mock(return_value=20)
        sketch._record_undo = Mock()
        sketch.equipment = [{"id": "E1", "type": "BALL", "x": 0.2, "y": 0.3}]
        sketch.balls = []
        sketch.next_ball = 1
        sketch.moves = []
        sketch.selected_timeline_move = None
        sketch.selected_timeline_moves = []
        sketch.timeline_speed_var = FakeVariable(1.0)
        sketch.order_var = FakeVariable(1)
        sketch.move_ball_var = FakeVariable("")
        sketch.status_var = FakeVariable()
        sketch._draw = Mock()
        sketch._draw_timeline = Mock()

        sketch._finish_ball_to_space()

        self.assertEqual(sketch.equipment, [])
        self.assertEqual(sketch.balls, [{
            "id": "Ball1",
            "player": None,
            "start_frame": 1,
            "position": [0.2, 0.3],
        }])
        self.assertIsNone(sketch.moves[0]["player"])
        self.assertEqual(sketch.moves[0]["ball_id"], "Ball1")
        self.assertEqual(sketch.next_ball, 2)

    def test_pass_without_receiver_or_area_choice_cannot_start_a_route(self):
        player = {"id": "R1", "x": 0.2, "y": 0.3}
        self.sketch.mode = "draw"
        self.sketch.current_move_type = FakeVariable("PASS")
        self.sketch.receiver_var = FakeVariable("—")
        self.sketch.pass_to_area_selected = False
        self.sketch.current_stroke = []
        self.sketch.selected_player = "R1"
        self.sketch.players = [player]
        self.sketch._zoomed_canvas_rect = Mock(return_value=(0, 0, 100, 100))
        self.sketch._prepare_new_move_order = Mock()
        self.sketch._previous_move_for_player = Mock(return_value=None)
        self.sketch._hit_player = Mock(return_value=player)
        self.sketch._movement_start_position = Mock(return_value=(0.2, 0.3))
        self.sketch.start_move_at_playhead_var = FakeVariable(False)
        self.sketch.status_var = FakeVariable()
        self.sketch._draw = Mock()

        self.sketch._mouse_down(SimpleNamespace(x=20, y=30))

        self.assertEqual(self.sketch.current_stroke, [])
        self.sketch._prepare_new_move_order.assert_not_called()
        self.assertIn("Choose a receiver or select Pass to area", self.sketch.status_var.get())

    def test_area_pass_can_start_a_route_without_a_receiver(self):
        player = {
            "id": "RGK1",
            "role": "goalkeeper",
            "x": 0.2,
            "y": 0.3,
        }
        self.sketch.mode = "draw"
        self.sketch.current_move_type = FakeVariable("PASS")
        self.sketch.receiver_var = FakeVariable("—")
        self.sketch.pass_to_area_selected = True
        self.sketch.current_stroke = []
        self.sketch.selected_player = "RGK1"
        self.sketch.players = [player]
        self.sketch._zoomed_canvas_rect = Mock(return_value=(0, 0, 100, 100))
        self.sketch._prepare_new_move_order = Mock()
        self.sketch._previous_move_for_player = Mock(return_value=None)
        self.sketch._hit_player = Mock(return_value=player)
        self.sketch._movement_start_position = Mock(return_value=(0.2, 0.3))
        self.sketch.start_move_at_playhead_var = FakeVariable(False)
        self.sketch.status_var = FakeVariable()
        self.sketch._draw = Mock()

        self.sketch._mouse_down(SimpleNamespace(x=20, y=30))

        self.assertEqual(self.sketch.current_stroke, [(0.2, 0.3)])
        self.sketch._prepare_new_move_order.assert_called_once()

    def test_initial_pass_lead_in_matches_normal_pass_timing(self):
        passing = {
            "order": 1, "type": "PASS", "player": "R1",
            "receiver": "Coach", "start_frame": 1, "end_frame": 17,
            "points": [(0.3, 0.4), (0.8, 0.7)],
        }
        self.sketch.moves = [passing]
        self.sketch._preview_position = lambda _player, _frame: (0.3, 0.4)
        self.sketch._add_initial_pass_lead_in()

        rows = self.sketch._timeline_rows(self.sketch.moves)
        player_event = next(event for event in rows[0]["events"] if event["track"] == "player")
        ball_event = next(event for event in rows[1]["events"] if event["track"] == "ball")

        self.assertEqual(
            (passing["start_frame"], passing["end_frame"]),
            (13, 29),
        )
        self.assertEqual((player_event["start"], player_event["end"]), (1, 29))
        self.assertEqual((ball_event["start"], ball_event["end"]), (13, 21))
        position_before_pass = self.sketch._ball_positions_at_frame(12)[0]
        self.assertAlmostEqual(position_before_pass[0], 0.312)
        self.assertAlmostEqual(position_before_pass[1], 0.412)
        self.assertEqual(self.sketch._ball_positions_at_frame(13), [(0.3, 0.4)])

    def test_new_action_can_start_at_the_current_timeline_frame(self):
        self.sketch.moves = [{
            "order": 1, "type": "RUN", "player": "R1",
            "start_frame": 10, "end_frame": 100,
        }]
        self.sketch.frame_var = FakeVariable(42)
        self.sketch.start_move_at_playhead_var.set(True)

        self.assertEqual(
            self.sketch._new_action_start_frame(2, "R1", "RUN"),
            42,
        )

        self.sketch.start_move_at_playhead_var.set(False)
        self.assertEqual(
            self.sketch._new_action_start_frame(2, "R1", "RUN"),
            101,
        )

    def test_drawing_a_move_uses_the_playhead_frame_when_enabled(self):
        self.sketch.players = [{"id": "R1"}]
        self.sketch.current_stroke = [(0.1, 0.1), (0.5, 0.5)]
        self.sketch.mode = "draw"
        self.sketch._placing_player = None
        self.sketch._placement_start = None
        self.sketch.selected_player = "R1"
        self.sketch.current_move_type = FakeVariable("RUN")
        self.sketch.path_style = FakeVariable("Smooth")
        self.sketch.order_var = FakeVariable(2)
        self.sketch.frame_var = FakeVariable(42)
        self.sketch.start_move_at_playhead_var.set(True)
        self.sketch.direct_pass_var = FakeVariable(False)
        self.sketch.shot_outcome_var = FakeVariable("Goal")
        self.sketch.timeline_speed_var = FakeVariable(1.0)
        self.sketch.selected_timeline_move = None
        self.sketch.selected_timeline_moves = []
        self.sketch._to_norm = lambda _x, _y: (0.5, 0.5)
        self.sketch._format_path = lambda points, straight=False: points
        self.sketch._anchor_locomotion_path = lambda points, *_args: points
        self.sketch._movement_duration_frames = lambda *_args: 10
        self.sketch._overlapped_action_start_frame = Mock(return_value=101)
        self.sketch._record_undo = Mock()
        self.sketch._draw = Mock()
        self.sketch._draw_timeline = Mock()
        self.sketch._ball_move_assignments = Mock(return_value={})
        self.sketch.status_var = Mock()

        self.sketch._mouse_up(SimpleNamespace(x=50, y=50))

        self.assertEqual(self.sketch.moves[-1]["start_frame"], 42)
        self.assertTrue(self.sketch.moves[-1]["start_at_playhead"])
        self.sketch._overlapped_action_start_frame.assert_not_called()

    def test_drawing_a_shot_at_playhead_uses_player_position_at_that_frame(self):
        self.sketch.players = [{"id": "R1"}]
        self.sketch.mode = "draw"
        self.sketch._placing_player = None
        self.sketch._placement_start = None
        self.sketch.selected_player = "R1"
        self.sketch.current_move_type = FakeVariable("SHOT")
        self.sketch.frame_var = FakeVariable(42)
        self.sketch.start_move_at_playhead_var.set(True)
        self.sketch._zoomed_canvas_rect = lambda: (0, 0, 100, 100)
        self.sketch._prepare_new_move_order = Mock()
        self.sketch._previous_move_for_player = Mock(return_value={"type": "RUN"})
        self.sketch._preview_position = Mock(return_value=(0.7, 0.8))
        self.sketch._movement_start_position = Mock(return_value=(0.2, 0.3))
        self.sketch._draw = Mock()

        self.sketch._mouse_down(SimpleNamespace(x=50, y=50))

        self.assertEqual(self.sketch.current_stroke, [(0.7, 0.8)])
        self.sketch._preview_position.assert_called_once_with(
            self.sketch.players[0],
            42,
        )
        self.sketch._movement_start_position.assert_not_called()

    def test_explicitly_started_initial_pass_keeps_its_timeline_frame(self):
        passing = {
            "order": 1,
            "type": "PASS",
            "player": "R1",
            "start_frame": 5,
            "end_frame": 21,
            "points": [(0.3, 0.4), (0.8, 0.7)],
            "start_at_playhead": True,
        }
        self.sketch.moves = [passing]

        self.assertEqual(self.sketch._add_initial_pass_lead_in(), 0)
        self.assertEqual((passing["start_frame"], passing["end_frame"]), (5, 21))
        self.assertEqual(self.sketch._initial_pass_extra_frames(), 0)

    def test_initial_pass_lead_in_shifts_all_moves_once(self):
        self.sketch.moves = [
            {
                "order": 1, "type": "PASS", "player": "R1",
                "receiver": "Coach", "start_frame": 1, "end_frame": 17,
                "points": [(0.3, 0.4), (0.8, 0.7)],
            },
            {
                "order": 2, "type": "RUN", "player": "R1",
                "start_frame": 20, "end_frame": 40,
                "points": [(0.8, 0.7), (0.9, 0.8)],
            },
        ]

        self.sketch._add_initial_pass_lead_in()
        self.sketch._add_initial_pass_lead_in()

        self.assertEqual(
            [(move["start_frame"], move["end_frame"]) for move in self.sketch.moves],
            [(13, 29), (32, 52)],
        )

    def test_assign_ball_now_uses_the_current_frame(self):
        self.sketch.players = [{"id": "RGK1", "role": "goalkeeper"}]
        self.sketch.balls = []
        self.sketch.selected_player = "RGK1"
        self.sketch.next_ball = 1
        self.sketch.frame_var = FakeVariable(42)
        self.sketch.status_var = Mock()
        self.sketch._record_undo = Mock()
        self.sketch._draw = Mock()
        self.sketch._draw_timeline = Mock()

        self.sketch._assign_ball_to_selected_player(from_start=False)

        self.assertEqual(
            self.sketch.balls,
            [{"id": "Ball1", "player": "RGK1", "start_frame": 42}],
        )
        self.sketch._draw_timeline.assert_called_once_with()
        self.sketch.status_var.set.assert_called_once_with(
            "Assigned a ball to RGK1 from frame 42."
        )

    def test_assign_ball_near_existing_sketch_ball_reuses_it(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch.players = [{"id": "R1", "team": "R", "x": 0.2, "y": 0.3}]
        sketch.balls = []
        sketch.equipment = [{"id": "E1", "type": "BALL", "x": 0.21, "y": 0.3}]
        sketch.moves = []
        sketch.selected_player = "R1"
        sketch.next_ball = 1
        sketch.frame_var = FakeVariable(42)
        sketch.move_ball_var = FakeVariable("")
        sketch.move_ball_combo = None
        sketch.steal_ball_combo = None
        sketch.status_var = Mock()
        sketch._record_undo = Mock()
        sketch._draw = Mock()
        sketch._draw_timeline = Mock()

        sketch._assign_ball_to_selected_player(from_start=False)

        self.assertEqual(sketch.equipment, [])
        self.assertEqual(len(sketch.balls), 1)
        self.assertEqual(sketch.balls[0]["id"], "Ball1")
        self.assertEqual(sketch.balls[0]["player"], "R1")
        self.assertEqual(sketch.balls[0]["start_frame"], 42)
        self.assertNotIn("position", sketch.balls[0])
        sketch.status_var.set.assert_called_once_with(
            "Assigned nearby ball to R1 from frame 42."
        )

    def test_assign_ball_near_existing_loose_ball_keeps_its_id(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch.players = [{"id": "R1", "team": "R", "x": 0.2, "y": 0.3}]
        ball = {
            "id": "Ball7",
            "player": None,
            "start_frame": 1,
            "position": [0.21, 0.3],
        }
        sketch.balls = [ball]
        sketch.equipment = []
        sketch.moves = []
        sketch.selected_player = "R1"
        sketch.next_ball = 8
        sketch.frame_var = FakeVariable(42)
        sketch.move_ball_var = FakeVariable("")
        sketch.move_ball_combo = None
        sketch.steal_ball_combo = None
        sketch.status_var = Mock()
        sketch._record_undo = Mock()
        sketch._draw = Mock()
        sketch._draw_timeline = Mock()

        sketch._assign_ball_to_selected_player(from_start=False)

        self.assertEqual(sketch.balls, [{
            "id": "Ball7",
            "player": "R1",
            "start_frame": 42,
        }])
        self.assertEqual(sketch.next_ball, 8)

    def test_explicit_loose_ball_assignment_reuses_a_ball_after_a_shot(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch.players = [
            {"id": "R1", "x": 0.2, "y": 0.3},
            {"id": "B1", "x": 0.22, "y": 0.3},
        ]
        ball = {
            "id": "Ball7",
            "player": "R1",
            "start_frame": 1,
        }
        sketch.balls = [ball]
        sketch.equipment = []
        sketch.moves = [{
            "order": 1,
            "type": "SHOT",
            "player": "R1",
            "start_frame": 1,
            "end_frame": 11,
            "points": [(0.2, 0.3), (0.21, 0.3)],
        }]
        sketch._timed_moves = lambda: sketch.moves
        sketch._position_at = lambda player, _frame: (
            player["x"],
            player["y"],
        )
        sketch._current_frame = lambda: 15
        sketch._prepare_new_move_order = Mock(return_value=2)
        sketch.order_var = FakeVariable(2)
        sketch.status_var = Mock()
        sketch._record_undo = Mock()
        sketch._update_steal_ball_control = Mock()
        sketch._draw = Mock()
        sketch._draw_timeline = Mock()

        self.assertEqual(
            sketch._nearby_loose_balls_for_player(sketch.players[1], 3),
            [],
        )
        candidates = sketch._nearby_loose_balls_for_player(sketch.players[1], 15)
        self.assertEqual([candidate["item"]["id"] for candidate in candidates], ["Ball7"])

        assigned = sketch._assign_loose_ball("B1", candidates[0]["key"], frame=15)

        self.assertTrue(assigned)
        self.assertEqual(sketch.balls, [ball])
        self.assertEqual(len(sketch.moves), 2)
        self.assertEqual(sketch.moves[1]["type"], BALL_PICKUP)
        self.assertEqual(sketch.moves[1]["ball_id"], "Ball7")
        self.assertEqual(sketch.moves[1]["player"], "B1")
        self.assertEqual(sketch._ball_move_assignments(), {1: "Ball7", 2: "Ball7"})
        self.assertTrue(sketch._player_has_ball_at_frame("B1", 15))
        self.assertEqual(sketch._preview_position(sketch.players[1], 15), (0.22, 0.3))

    def test_explicit_loose_ball_assignment_rejects_a_ball_out_of_range(self):
        sketch = FloorballSketch.__new__(FloorballSketch)
        sketch.players = [{"id": "R1", "x": 0.2, "y": 0.3}]
        sketch.balls = [{
            "id": "Ball1",
            "player": None,
            "start_frame": 1,
            "position": [0.8, 0.8],
        }]
        sketch.equipment = []
        sketch.moves = []
        sketch._timed_moves = lambda: sketch.moves
        sketch._preview_position = lambda _player, _frame: (0.2, 0.3)
        sketch.status_var = Mock()
        sketch._record_undo = Mock()

        assigned = sketch._assign_loose_ball(
            "R1",
            ("assigned", "Ball1"),
            frame=10,
        )

        self.assertFalse(assigned)
        self.assertEqual(sketch.moves, [])
        sketch._record_undo.assert_not_called()
        sketch.status_var.set.assert_called_once_with(
            "The selected ball is not loose and within 1.5 m of the player."
        )

    def test_assigned_ball_appears_in_timeline_and_can_be_deleted(self):
        ball = {"id": "Ball1", "player": "R1", "start_frame": 42}
        self.sketch.balls = [ball]
        rows = self.sketch._timeline_rows(self.sketch.moves)
        ball_row = next(row for row in rows if row["label"] == "Ball1")
        assignment = next(event for event in ball_row["events"] if event.get("assignment"))
        self.assertEqual(
            (assignment["start"], assignment["end"], assignment["label"]),
            (42, 43, "Assigned"),
        )

        assignment.update({"left": 180, "right": 244, "top": 35, "bottom": 50})
        ball_row.update({"top": 30, "height": 40})
        self.sketch.timeline_rows = rows
        self.sketch.timeline_canvas = FakeTimelineCanvas()
        self.sketch.frame_var = FakeVariable(42)
        self.sketch.selected_timeline_move = None
        self.sketch.selected_timeline_moves = []
        self.sketch.selected_timeline_ball = None
        self.sketch.timeline_speed_var = FakeVariable(1.0)
        self.sketch._draw_timeline = Mock()
        self.sketch._draw = Mock()
        self.sketch._record_undo = Mock()
        self.sketch.status_var = Mock()

        self.sketch._timeline_mouse_down(SimpleNamespace(x=181, y=40, state=0))
        self.assertIs(self.sketch.selected_timeline_ball, ball)
        self.sketch._delete_selected_moves()

        self.assertEqual(self.sketch.balls, [])
        self.sketch._record_undo.assert_called_once_with()
        self.sketch.status_var.set.assert_called_once_with("Removed Ball1.")

    def test_audio_sync_does_not_restart_during_uninterrupted_playback(self):
        music = Mock()
        music.get_pos.return_value = 50
        mixer = SimpleNamespace(
            get_init=Mock(return_value=(44100, -16, 2)),
            init=Mock(),
            music=music,
        )
        pygame = SimpleNamespace(error=RuntimeError, mixer=mixer)
        audio_path = __file__
        self.sketch.sound_preview_enabled = True
        self.sketch.playing = False
        self.sketch._audio_preview_backend = pygame
        self.sketch._audio_preview_path = None
        self.sketch.voice_audio_var = FakeVariable(audio_path)

        with patch.dict("sys.modules", {"pygame": pygame}):
            self.sketch._sync_audio_preview(25)
            self.sketch._sync_audio_preview(49)
            self.sketch.playing = True
            self.sketch._sync_audio_preview(50)

        music.load.assert_called_once_with(audio_path)
        self.assertEqual(
            [call.kwargs["start"] for call in music.play.call_args_list],
            [1.0, 2.0],
        )

    def test_audio_preview_initializes_a_larger_mixer_buffer(self):
        mixer = SimpleNamespace(
            get_init=Mock(return_value=None),
            init=Mock(),
        )
        pygame = SimpleNamespace(mixer=mixer)
        self.sketch._audio_preview_backend = None

        with patch.dict("sys.modules", {"pygame": pygame}):
            self.sketch._get_audio_preview_backend()

        mixer.init.assert_called_once_with(buffer=2048)

    def test_audio_preview_does_not_seek_when_starting_at_frame_one(self):
        music = Mock()
        mixer = SimpleNamespace(
            get_init=Mock(return_value=(44100, -16, 2)),
            init=Mock(),
            music=music,
        )
        pygame = SimpleNamespace(error=RuntimeError, mixer=mixer)
        self.sketch.sound_preview_enabled = True
        self.sketch.playing = True
        self.sketch._audio_preview_backend = pygame
        self.sketch._audio_preview_path = None
        self.sketch.voice_audio_var = FakeVariable(__file__)

        with patch.dict("sys.modules", {"pygame": pygame}):
            self.sketch._sync_audio_preview(1, force_restart=True)

        music.play.assert_called_once_with()

    def test_playhead_tracks_audio_position_without_restarting_audio(self):
        music = Mock()
        music.get_pos.return_value = 1000
        music.get_busy.return_value = True
        mixer = SimpleNamespace(
            get_init=Mock(return_value=(44100, -16, 2)),
            music=music,
        )
        pygame = SimpleNamespace(error=RuntimeError, mixer=mixer)
        audio_path = __file__
        self.sketch.sound_preview_enabled = True
        self.sketch.playing = True
        self.sketch._audio_preview_backend = pygame
        self.sketch._audio_preview_path = audio_path
        self.sketch._audio_preview_start_seconds = 1.0
        self.sketch.voice_audio_var = FakeVariable(audio_path)
        self.sketch.frame_var = FakeVariable(10)
        self.sketch.pause_intervals = []
        self.sketch._playback_pause_elapsed = 0
        self.sketch._playback_pause_remaining = 0
        self.sketch._playback_pause_index = 0
        self.sketch._playback_pause_seek_index = None

        with patch.dict("sys.modules", {"pygame": pygame}):
            self.assertTrue(self.sketch._sync_playhead_to_audio())

        self.assertEqual(self.sketch.frame_var.get(), 49)
        music.play.assert_not_called()

    def test_audio_clock_positions_playhead_inside_timeline_pause(self):
        music = Mock()
        music.get_pos.return_value = 500
        music.get_busy.return_value = True
        mixer = SimpleNamespace(
            get_init=Mock(return_value=(44100, -16, 2)),
            music=music,
        )
        self.sketch.sound_preview_enabled = True
        self.sketch.playing = True
        self.sketch._audio_preview_backend = SimpleNamespace(
            error=RuntimeError,
            mixer=mixer,
        )
        self.sketch._audio_preview_start_seconds = 0.0
        self.sketch.frame_var = FakeVariable(10)
        self.sketch.pause_intervals = [
            {"frame": 10, "duration_seconds": 1.0},
        ]
        self.sketch._playback_pause_elapsed = 0
        self.sketch._playback_pause_remaining = 0
        self.sketch._playback_pause_index = 0
        self.sketch._playback_pause_seek_index = None
        self.sketch._draw_timeline = Mock()
        self.sketch.root = Mock()

        self.sketch._play_next_frame()

        self.assertEqual(self.sketch.frame_var.get(), 10)
        self.assertEqual(self.sketch._playback_pause_elapsed, 3)
        self.assertEqual(self.sketch._playback_pause_remaining, 21)
        self.sketch._draw_timeline.assert_called_once_with()

    def test_audio_preview_stays_enabled_when_no_audio_file_is_selected(self):
        self.sketch.sound_preview_enabled = True
        self.sketch.voice_audio_var = FakeVariable("")
        self.sketch.sound_preview_button = Mock()
        self.sketch._stop_audio_preview = Mock()
        self.sketch._set_button_icon = Mock()

        self.sketch._update_sound_preview_button()

        self.assertTrue(self.sketch.sound_preview_enabled)
        self.sketch.sound_preview_button.configure.assert_called_once_with(
            text="Sound on",
            state="disabled",
        )

    def test_playback_waits_for_audio_to_finish_before_looping_at_animation_end(self):
        music = Mock()
        music.get_busy.return_value = True
        music.get_pos.return_value = -1
        self.sketch.sound_preview_enabled = True
        self.sketch._audio_preview_backend = SimpleNamespace(
            error=RuntimeError,
            mixer=SimpleNamespace(
                get_init=Mock(return_value=(44100, -16, 2)),
                music=music,
            ),
        )
        self.sketch.frame_var = FakeVariable(250)
        self.sketch._max_frame = Mock(return_value=250)
        self.sketch.playing = True
        self.sketch.root = Mock()
        self.sketch._sync_audio_preview = Mock()

        self.sketch._play_next_frame()

        self.assertEqual(self.sketch.frame_var.get(), 250)
        music.get_busy.assert_called()
        self.sketch._sync_audio_preview.assert_not_called()
        self.sketch.root.after.assert_called_once()

    def test_toggling_playback_pauses_and_resumes_audio_without_reseeking(self):
        music = Mock()
        mixer = SimpleNamespace(
            get_init=Mock(return_value=(44100, -16, 2)),
            music=music,
        )
        self.sketch._audio_preview_backend = SimpleNamespace(
            error=RuntimeError,
            mixer=mixer,
        )
        self.sketch._audio_preview_paused = False
        self.sketch.sound_preview_enabled = True
        self.sketch.playing = True
        self.sketch.play_after_id = "after-id"
        self.sketch._playback_pause_remaining = 0
        self.sketch._playback_pause_elapsed = 0
        self.sketch.root = Mock()
        self.sketch.frame_var = FakeVariable(10)
        self.sketch.pause_intervals = []
        self.sketch._max_frame = Mock(return_value=20)
        self.sketch._sync_audio_preview = Mock()
        self.sketch._play_next_frame = Mock()
        music.get_busy.return_value = True

        self.sketch._toggle_playback()
        self.assertTrue(self.sketch._audio_preview_paused)
        music.pause.assert_called_once_with()

        self.sketch._toggle_playback()

        music.unpause.assert_called_once_with()
        music.stop.assert_not_called()
        self.sketch._sync_audio_preview.assert_not_called()
        self.sketch._play_next_frame.assert_called_once_with()

    def test_frame_changes_only_sync_audio_while_playing(self):
        self.sketch.players = []
        self.sketch.frame_var = FakeVariable(10)
        self.sketch._draw = Mock()
        self.sketch._draw_timeline = Mock()
        self.sketch.sound_preview_enabled = True
        self.sketch.playing = False
        self.sketch._suppress_audio_frame_sync = False
        self.sketch._sync_audio_preview = Mock()

        self.sketch._frame_changed()
        self.sketch._sync_audio_preview.assert_not_called()

        self.sketch.playing = True
        self.sketch._frame_changed()
        self.sketch._sync_audio_preview.assert_called_once_with(
            10,
            force_restart=True,
        )

    def test_insert_pause_uses_current_frame_and_five_second_default(self):
        self.sketch.frame_var = FakeVariable(42)
        self.sketch.pause_intervals = []
        self.sketch.playing = False
        self.sketch.root = Mock()
        self.sketch.status_var = Mock()
        self.sketch._record_undo = Mock()
        self.sketch._draw_timeline = Mock()

        with patch(
            "floorball_sketch.simpledialog.askfloat",
            return_value=5.0,
        ) as ask_duration:
            self.sketch._insert_timeline_pause()

        ask_duration.assert_called_once()
        self.assertEqual(
            self.sketch.pause_intervals,
            [{"frame": 42, "duration_seconds": 5.0}],
        )
        self.sketch._record_undo.assert_called_once_with()
        self.sketch._draw_timeline.assert_called_once_with()

    def test_timeline_shows_pause_duration_and_shifts_later_events(self):
        self.sketch.pause_intervals = [
            {"frame": 10, "duration_seconds": 1.0},
        ]
        self.sketch.players = [{"id": "R1"}]
        self.sketch.balls = []
        move = {
            "type": "RUN",
            "order": 1,
            "player": "R1",
            "start_frame": 11,
            "end_frame": 20,
            "points": [(0.1, 0.1), (0.9, 0.9)],
        }

        rows = self.sketch._timeline_rows([move])
        pause = rows[-1]["events"][0]
        movement = next(row for row in rows if row["kind"] == "player")["events"][0]

        self.assertEqual((pause["start"], pause["end"]), (10, 34))
        self.assertEqual((movement["start"], movement["end"]), (35, 44))
        self.assertEqual(self.sketch._display_frame_to_timeline_frame(34), 10)
        self.assertEqual(self.sketch._display_frame_to_timeline_frame(35), 11)

    def test_timeline_seek_preserves_clicked_position_inside_pause(self):
        self.sketch.pause_intervals = [
            {"frame": 10, "duration_seconds": 1.0},
        ]

        self.sketch._seek_timeline_to_x(180 + (20 - 1) * 4)

        self.assertEqual(self.sketch.frame_var.get(), 10)
        self.assertEqual(self.sketch._display_playhead_frame(), 20)
        self.assertEqual(self.sketch._playback_pause_elapsed, 10)
        self.assertEqual(self.sketch._playback_pause_remaining, 14)

        self.sketch._seek_timeline_to_x(180 + (40 - 1) * 4)

        self.assertEqual(self.sketch.frame_var.get(), 16)
        self.assertEqual(self.sketch._display_playhead_frame(), 40)
        self.assertEqual(self.sketch._playback_pause_elapsed, 0)
        self.assertIsNone(self.sketch._playback_pause_seek_index)

    def test_clicking_empty_timeline_during_pause_does_not_move_playhead(self):
        self.sketch.pause_intervals = [
            {"frame": 10, "duration_seconds": 1.0},
        ]
        self.sketch.timeline_rows = []
        self.sketch.timeline_canvas = FakeTimelineCanvas()
        self.sketch._draw_timeline = Mock()
        self.sketch._draw = Mock()

        self.sketch._timeline_mouse_down(
            SimpleNamespace(x=180 + (20 - 1) * 4, y=40, state=0)
        )

        self.assertEqual(self.sketch.frame_var.get(), 1)
        self.assertEqual(self.sketch._display_playhead_frame(), 1)

    def test_timeline_seek_restarts_audio_at_playhead_position(self):
        self.sketch.sound_preview_enabled = True
        self.sketch.playing = False
        self.sketch._stop_audio_preview = Mock()
        self.sketch._seek_timeline_to_x(180 + (100 - 1) * 4)

        self.assertEqual(self.sketch.frame_var.get(), 100)
        self.sketch._stop_audio_preview.assert_called_once_with()

        self.sketch.playing = True
        self.sketch._sync_audio_preview = Mock()
        self.sketch._seek_timeline_to_x(180 + (100 - 1) * 4)

        self.sketch._sync_audio_preview.assert_called_once_with(
            100,
            force_restart=True,
        )

    def test_playback_starts_audio_from_timeline_frame_100(self):
        self.sketch.frame_var = FakeVariable(100)
        self.sketch.playing = False
        self.sketch._playback_pause_seek_index = None
        self.sketch._playback_pause_remaining = 0
        self.sketch._playback_pause_elapsed = 0
        self.sketch._max_frame = Mock(return_value=250)
        self.sketch._resume_audio_preview = Mock(return_value=False)
        self.sketch._sync_audio_preview = Mock()
        self.sketch._play_next_frame = Mock()
        self.sketch.root = Mock()

        self.sketch._toggle_playback()

        self.sketch._sync_audio_preview.assert_called_once_with(
            100,
            force_restart=True,
        )

    def test_playback_holds_at_pause_frame_before_resuming(self):
        self.sketch.frame_var = FakeVariable(10)
        self.sketch.pause_intervals = [
            {"frame": 10, "duration_seconds": 3 / 24},
        ]
        self.sketch.playing = True
        self.sketch._playback_pause_index = 0
        self.sketch._playback_pause_remaining = 0
        self.sketch._max_frame = Mock(return_value=20)
        self.sketch._sync_audio_preview = Mock()
        self.sketch._draw_timeline = Mock()
        self.sketch.root = Mock()

        self.sketch._play_next_frame()
        self.assertEqual(self.sketch.frame_var.get(), 10)
        self.assertEqual(self.sketch._playback_pause_remaining, 2)

        self.sketch._play_next_frame()
        self.assertEqual(self.sketch.frame_var.get(), 10)
        self.sketch._play_next_frame()
        self.assertEqual(self.sketch.frame_var.get(), 11)

    def test_playhead_advances_inside_pause_while_animation_frame_is_held(self):
        self.sketch.frame_var = FakeVariable(10)
        self.sketch.pause_intervals = [
            {"frame": 10, "duration_seconds": 5.0},
        ]
        self.sketch.playing = True
        self.sketch._playback_pause_remaining = 100
        self.sketch._playback_pause_elapsed = 3

        self.assertEqual(self.sketch._display_playhead_frame(), 13)
        self.assertEqual(self.sketch.frame_var.get(), 10)

    def test_pause_right_edge_resizes_duration_and_is_indicated_by_cursor(self):
        pause = {"frame": 10, "duration_seconds": 1.0}
        event_layout = {
            "move": pause,
            "start": 10,
            "end": 34,
            "left": 210,
            "right": 282,
            "top": 40,
            "bottom": 55,
            "interactive": True,
            "pause": True,
        }
        self.sketch.pause_intervals = [pause]
        self.sketch.timeline_canvas = FakeTimelineCanvas()
        self.sketch.timeline_rows = [{
            "kind": "pauses",
            "top": 35,
            "height": 30,
            "events": [event_layout],
        }]
        self.sketch.timeline_zoom = 2
        self.sketch.timeline_drag = None
        self.sketch.timeline_marquee = None
        self.sketch.frame_var = FakeVariable(1)
        self.sketch.selected_timeline_pause = None
        self.sketch.selected_timeline_label_interval = None
        self.sketch.selected_timeline_move = None
        self.sketch.selected_timeline_moves = []
        self.sketch.selected_timeline_ball = None
        self.sketch._draw_timeline = Mock()
        self.sketch._capture_undo_state = lambda: {
            "moves": [],
            "pause_intervals": [{**pause}],
            "label_intervals": [],
        }
        self.sketch._record_undo = Mock()
        self.sketch.status_var = Mock()

        self.sketch._timeline_mouse_move(SimpleNamespace(x=280, y=48))
        self.assertEqual(
            self.sketch.timeline_canvas.configuration["cursor"],
            "sb_h_double_arrow",
        )
        self.sketch._timeline_mouse_down(SimpleNamespace(x=282, y=48, state=0))
        self.sketch._timeline_mouse_drag(SimpleNamespace(x=288, y=48))
        self.sketch._timeline_mouse_up(SimpleNamespace(x=288, y=48))

        self.assertAlmostEqual(pause["duration_seconds"], 27 / 24)
        self.sketch._record_undo.assert_called_once()

    def test_repeat_selected_sequence_preserves_timing_and_assigns_new_orders(self):
        first = {
            "order": 1, "type": "PASS", "player": "R1",
            "receiver": "R2", "start_frame": 10, "end_frame": 20,
            "points": [(0.1, 0.1), (0.5, 0.5)],
        }
        second = {
            "order": 2, "type": "RUN", "player": "R2",
            "start_frame": 25, "end_frame": 40,
            "points": [(0.5, 0.5), (0.9, 0.9)],
        }
        self.sketch.moves = [first, second]
        self.sketch.selected_timeline_move = second
        self.sketch.selected_timeline_moves = [first, second]
        self.sketch.root = Mock()
        self.sketch.status_var = Mock()
        self.sketch.order_var = FakeVariable(3)
        self.sketch.timeline_speed_var = FakeVariable(1.0)
        self.sketch._record_undo = Mock()
        self.sketch._draw = Mock()
        self.sketch._draw_timeline = Mock()

        with patch("floorball_sketch.simpledialog.askinteger", return_value=2) as ask:
            self.sketch._repeat_selected_moves()

        repeated = self.sketch.moves[2:]
        self.assertEqual(
            [
                (move["order"], move["start_frame"], move["end_frame"])
                for move in repeated
            ],
            [(3, 40, 50), (4, 55, 70), (5, 70, 80), (6, 85, 100)],
        )
        self.assertIsNot(repeated[0]["points"], first["points"])
        self.assertEqual(self.sketch.order_var.get(), 7)
        self.assertEqual(self.sketch.selected_timeline_moves, repeated[-2:])
        ask.assert_called_once()
        self.sketch._record_undo.assert_called_once()

    def test_repeat_selected_sequence_ripple_shifts_later_movements(self):
        selected = {
            "order": 1, "type": "PASS", "player": "R1",
            "receiver": "R2", "start_frame": 10, "end_frame": 20,
            "points": [(0.1, 0.1), (0.5, 0.5)],
        }
        later = {
            "order": 2, "type": "RUN", "player": "R2",
            "start_frame": 21, "end_frame": 26,
            "points": [(0.5, 0.5), (0.9, 0.9)],
        }
        self.sketch.moves = [selected, later]
        self.sketch.selected_timeline_move = selected
        self.sketch.selected_timeline_moves = [selected]
        self.sketch.timeline_ripple_var = FakeVariable(True)
        self.sketch.root = Mock()
        self.sketch.status_var = Mock()
        self.sketch.order_var = FakeVariable(3)
        self.sketch.timeline_speed_var = FakeVariable(1.0)
        self.sketch._record_undo = Mock()
        self.sketch._draw = Mock()
        self.sketch._draw_timeline = Mock()

        with patch("floorball_sketch.simpledialog.askinteger", return_value=2):
            self.sketch._repeat_selected_moves()

        self.assertEqual(
            [(move["start_frame"], move["end_frame"]) for move in self.sketch.moves[2:]],
            [(20, 30), (30, 40)],
        )
        self.assertEqual((later["start_frame"], later["end_frame"]), (41, 46))

    def test_goalkeeper_can_create_a_pass(self):
        self.sketch.players = [
            {"id": "RGK1", "role": "goalkeeper"},
            {"id": "Coach"},
        ]
        self.sketch.balls = [{"id": "Ball1", "player": "RGK1", "start_frame": 1}]
        self.sketch.selected_player = "RGK1"
        self.sketch.moves = []
        self.sketch.order_var = FakeVariable(1)
        self.sketch.timeline_speed_var = FakeVariable(1.0)
        self.sketch.direct_pass_var = FakeVariable(True)
        self.sketch.flip_pass_var = FakeVariable(True)
        self.sketch.status_var = Mock()
        self.sketch._prepare_new_move_order = Mock(return_value=1)
        self.sketch._new_move_start_frame = Mock(return_value=1)
        self.sketch._movement_start_position = Mock(return_value=(0.1, 0.2))
        self.sketch._preview_position = Mock(return_value=(0.8, 0.7))
        self.sketch._movement_duration_frames = Mock(return_value=12)
        self.sketch._initial_pass_lead_in_for_candidate = Mock(return_value=0)
        self.sketch._pass_endpoint_at_arrival = Mock(return_value=(0.8, 0.7))
        self.sketch._overlapped_action_start_frame = Mock(return_value=1)
        self.sketch._record_undo = Mock()
        self.sketch._add_initial_pass_lead_in = Mock()
        self.sketch._frame_changed = Mock()

        self.sketch._create_pass_to_receiver("Coach")

        self.assertEqual(self.sketch.moves[0]["type"], "PASS")
        self.assertEqual(self.sketch.moves[0]["player"], "RGK1")
        self.assertNotIn("direct_pass", self.sketch.moves[0])
        self.assertNotIn("flip_pass", self.sketch.moves[0])

    def test_pass_to_receiver_warns_when_passer_has_no_ball(self):
        self.sketch.players = [{"id": "R1"}, {"id": "Coach"}]
        self.sketch.selected_player = "R1"
        self.sketch.moves = []
        self.sketch.order_var = FakeVariable(1)
        self.sketch.timeline_speed_var = FakeVariable(1.0)
        self.sketch.direct_pass_var = FakeVariable(False)
        self.sketch.flip_pass_var = FakeVariable(False)
        self.sketch.status_var = Mock()
        self.sketch._prepare_new_move_order = Mock(return_value=1)
        self.sketch._new_move_start_frame = Mock(return_value=1)
        self.sketch._movement_start_position = Mock(return_value=(0.1, 0.2))
        self.sketch._preview_position = Mock(return_value=(0.8, 0.7))
        self.sketch._movement_duration_frames = Mock(return_value=12)
        self.sketch._initial_pass_lead_in_for_candidate = Mock(return_value=0)
        self.sketch._pass_endpoint_at_arrival = Mock(return_value=(0.8, 0.7))
        self.sketch._overlapped_action_start_frame = Mock(return_value=1)
        self.sketch._record_undo = Mock()
        self.sketch._add_initial_pass_lead_in = Mock()
        self.sketch._frame_changed = Mock()

        with patch.object(self.sketch, "_ball_move_assignments", return_value={}):
            with patch("floorball_sketch.messagebox.showwarning") as showwarning:
                self.sketch._create_pass_to_receiver("Coach")

        showwarning.assert_called_once()

    def test_video_speed_rescales_timeline_and_player_keyframes(self):
        self.sketch._timeline_video_speed = 70
        self.sketch.video_playback_speed_var = FakeVariable("50")
        self.sketch.frame_var = FakeVariable(11)
        self.sketch.players = [{
            "id": "R1",
            "keyframes": [{"frame": 11, "x": 0.1, "y": 0.2}],
        }]
        self.sketch.balls = [{"id": "Ball1", "player": "R1", "start_frame": 11}]
        self.sketch.moves = [{
            "order": 1,
            "type": "RUN",
            "player": "R1",
            "start_frame": 3,
            "end_frame": 11,
            "points": [(0.1, 0.2), (0.8, 0.7)],
        }]
        self.sketch.label_intervals = [{
            "start_frame": 11,
            "end_frame": 20,
        }]
        self.sketch.status_var = Mock()
        self.sketch._capture_undo_state = Mock(return_value={})
        self.sketch._record_undo = Mock()
        self.sketch._frame_changed = Mock()

        self.sketch._apply_video_playback_speed()

        self.assertEqual(self.sketch.moves[0]["start_frame"], 4)
        self.assertEqual(self.sketch.moves[0]["end_frame"], 15)
        self.assertEqual(self.sketch.players[0]["keyframes"][0]["frame"], 15)
        self.assertEqual(self.sketch.balls[0]["start_frame"], 15)
        self.assertEqual(self.sketch.label_intervals[0]["end_frame"], 28)
        self.assertEqual(self.sketch.frame_var.get(), 15)
        self.assertEqual(self.sketch._timeline_video_speed, 50)
        self.sketch._record_undo.assert_called_once()
        self.sketch._frame_changed.assert_called_once()

    def test_flip_setting_updates_selected_pass(self):
        passing = {
            "order": 1,
            "type": "PASS",
            "player": "R1",
            "receiver": "Coach",
            "flip_pass": False,
        }
        self.sketch.selected_timeline_move = passing
        self.sketch.selected_timeline_moves = [passing]
        self.sketch.flip_pass_var = FakeVariable(True)
        self.sketch._record_undo = Mock()
        self.sketch._draw = Mock()
        self.sketch._draw_timeline = Mock()
        self.sketch.status_var = Mock()

        self.sketch._flip_pass_setting_changed()

        self.assertTrue(passing["flip_pass"])
        self.sketch._record_undo.assert_called_once_with()
        self.sketch._draw.assert_called_once_with()
        self.sketch._draw_timeline.assert_called_once_with()

    def test_flip_pass_is_labeled_in_player_and_ball_timeline_rows(self):
        passing = {
            "order": 1,
            "type": "PASS",
            "player": "R1",
            "receiver": "Coach",
            "start_frame": 10,
            "end_frame": 30,
            "flip_pass": True,
            "points": [(0.1, 0.2), (0.8, 0.7)],
        }
        self.sketch.moves = [passing]

        rows = self.sketch._timeline_rows(self.sketch.moves)

        player_event = next(
            event for row in rows if row["kind"] == "player"
            for event in row["events"] if event["move"] is passing
        )
        ball_event = next(
            event for row in rows if row["kind"] == "ball"
            for event in row["events"] if event["move"] is passing
        )
        self.assertEqual(player_event["label"], "Flip-pass")
        self.assertEqual(ball_event["label"], "Flip-pass")

    def test_hiding_a_ball_hides_its_pass_arrow_and_preview_marker(self):
        self.sketch.players = [
            {"id": "R1", "x": 0.1, "y": 0.1},
            {"id": "Coach", "x": 0.888, "y": 0.888},
        ]
        ball = {
            "id": "Ball1", "player": "R1", "start_frame": 1,
            "show_paths": False,
        }
        passing = {
            "order": 1, "type": "PASS", "player": "R1",
            "receiver": "Coach", "start_frame": 10, "end_frame": 30,
            "points": [(0.1, 0.1), (0.9, 0.9)],
        }
        self.sketch.balls = [ball]
        self.sketch.moves = [passing]
        assignments = self.sketch._ball_move_assignments()

        self.assertFalse(self.sketch._ball_path_visible(passing, assignments))
        ball_arrival = self.sketch._ball_move_travel_end_frame(passing)
        self.assertEqual(
            self.sketch._ball_positions_at_frame(ball_arrival, visible_only=True),
            [],
        )
        self.assertEqual(
            self.sketch._ball_positions_at_frame(ball_arrival),
            [(0.888, 0.888)],
        )

    def test_locomotion_starts_at_previous_locomotion_endpoint(self):
        endpoint = (0.72, 0.41)
        self.sketch.moves = [
            {
                "order": 1, "type": "RUN", "player": "R1",
                "start_frame": 1, "end_frame": 20,
                "points": [(0.1, 0.1), endpoint],
            },
            {
                "order": 2, "type": "PASS", "player": "R1",
                "receiver": "Coach", "start_frame": 10, "end_frame": 30,
                "points": [(0.1, 0.1), (0.9, 0.9)],
            },
        ]
        self.sketch.order_var = FakeVariable()
        self.sketch.order_var.get = lambda: 3

        self.assertEqual(self.sketch._movement_start_position({"id": "R1"}), endpoint)
        self.sketch.moves.append({
            "order": 2, "type": "PASS", "player": "Coach",
            "receiver": "R1", "start_frame": 21, "end_frame": 35,
            "points": [(0.8, 0.3), (0.32, 0.79)],
        })
        self.sketch.order_var.get = lambda: 3
        path = self.sketch._anchor_locomotion_path(
            [(0.2, 0.2), (0.8, 0.8)], "R1", 3
        )
        self.assertEqual(path[0], (0.32, 0.79))

    def test_running_after_a_pass_starts_at_the_pass_receiver_endpoint(self):
        receive_point = (0.32, 0.79)
        next_running_point = (0.71, 0.38)
        self.sketch.moves = [
            {
                "order": 4, "type": "PASS", "player": "Coach",
                "receiver": "R1", "start_frame": 42, "end_frame": 52,
                "points": [(0.8, 0.3), receive_point],
            },
            {
                "order": 5, "type": "SHOT", "player": "R1",
                "start_frame": 60, "end_frame": 76,
                "points": [receive_point, (0.1, 0.4)],
            },
        ]
        self.sketch.order_var = FakeVariable()
        self.sketch.order_var.get = lambda: 6

        self.assertEqual(
            self.sketch._movement_start_position({"id": "R1"}),
            receive_point,
        )
        self.assertEqual(
            self.sketch._anchor_locomotion_path(
                [next_running_point, (0.6, 0.5)], "R1", 6
            )[0],
            receive_point,
        )

    def test_running_after_pass_does_not_jump_back_to_earlier_receive_point(self):
        run_endpoint = (0.24, 0.49)
        receive_point = (0.264, 0.488)
        self.sketch.moves = [
            {
                "order": 3, "type": "RUN", "player": "R1",
                "start_frame": 49, "end_frame": 77,
                "points": [(0.336, 0.484), run_endpoint],
            },
            {
                "order": 4, "type": "PASS", "player": "Coach",
                "receiver": "R1", "start_frame": 60, "end_frame": 79,
                "points": [(0.16, 0.706), receive_point],
            },
            {
                "order": 5, "type": "SHOT", "player": "R1",
                "start_frame": 70, "end_frame": 89,
                "points": [receive_point, (0.1, 0.54)],
            },
        ]
        self.sketch.order_var = FakeVariable()
        self.sketch.order_var.get = lambda: 6

        self.assertEqual(
            self.sketch._movement_start_position({"id": "R1"}),
            run_endpoint,
        )
        self.assertEqual(
            self.sketch._anchor_locomotion_path(
                [(0.7, 0.4), (0.6, 0.5)], "R1", 6
            )[0],
            run_endpoint,
        )

    def test_canvas_zoom_keeps_normalized_positions_aligned(self):
        class FakeCanvas:
            def winfo_width(self):
                return 1000

            def winfo_height(self):
                return 600

        self.sketch.canvas = FakeCanvas()
        self.sketch.background_source = SimpleNamespace(width=2, height=1)
        self.sketch.view_zoom = 2.0
        point = (0.7, 0.3)

        self.assertEqual(
            self.sketch._to_norm(*self.sketch._to_canvas(point)),
            point,
        )
        left, top, right, bottom = self.sketch._zoomed_canvas_rect()
        base_left, base_top, base_right, base_bottom = self.sketch._canvas_rect()
        self.assertEqual(
            (right - left, bottom - top),
            (2 * (base_right - base_left), 2 * (base_bottom - base_top)),
        )

    def test_grouped_timeline_hit_testing_selects_without_moving_playhead(self):
        self.sketch.moves = [
            {
                "order": 1, "type": "RUN", "player": "R1",
                "start_frame": 1, "end_frame": 20,
            },
            {
                "order": 2, "type": "PASS", "player": "Coach",
                "receiver": "R1", "start_frame": 10, "end_frame": 30,
            },
        ]
        rows = self.sketch._timeline_rows(self.sketch.moves)
        top = 30
        for row in rows:
            row["top"] = top
            for event in row["events"]:
                event["left"] = 180 + (event["start"] - 1) * 2
                event["right"] = max(
                    event["left"] + 12,
                    180 + (event["end"] - 1) * 2,
                )
                event["top"] = top + 5 + event["slot"] * 18
                event["bottom"] = event["top"] + 15
            top += row["height"]
        self.sketch.timeline_rows = rows
        self.sketch.timeline_canvas = FakeTimelineCanvas()
        self.sketch.timeline_zoom = 2
        self.sketch.selected_timeline_move = None
        self.sketch.timeline_speed_var = FakeVariable()
        self.sketch._capture_undo_state = lambda: {"moves": []}
        self.sketch._draw_timeline = lambda: None

        target = self.sketch.moves[1]
        target_event = next(
            event for row in rows for event in row["events"]
            if event["move"] is target
        )
        self.sketch._timeline_mouse_down(SimpleNamespace(
            x=target_event["left"] + 10,
            y=target_event["top"] + 5,
        ))

        self.assertIs(self.sketch.selected_timeline_move, target)
        self.assertIs(self.sketch.timeline_drag["move"], target)
        self.assertEqual(self.sketch.frame_var.get(), 1)

    def test_clicking_empty_timeline_does_not_move_the_playhead(self):
        self.sketch.timeline_rows = []
        self.sketch.timeline_canvas = FakeTimelineCanvas()
        self.sketch.timeline_zoom = 2
        self.sketch._draw_timeline = lambda: None

        self.sketch._timeline_mouse_down(SimpleNamespace(x=200, y=50, state=0))

        self.assertEqual(self.sketch.frame_var.get(), 1)
        self.assertIsNotNone(self.sketch.timeline_marquee)

    def test_redrawing_movement_keeps_start_and_replaces_the_whole_path(self):
        move = {
            "order": 4,
            "type": "RUN",
            "player": "R1",
            "path_style": "SMOOTH",
            "points": [(0.1, 0.2), (0.5, 0.6)],
        }
        following_move = {
            "order": 5,
            "type": "BACKRUN",
            "player": "R1",
            "points": [(0.5, 0.6), (0.7, 0.75)],
        }
        undo_state = {
            "moves": [
                {**move, "points": list(move["points"])},
                {**following_move, "points": list(following_move["points"])},
            ]
        }
        recorded = []
        self.sketch.moves = [move, following_move]
        self.sketch._redraw_move = move
        self.sketch._redraw_start = (0.1, 0.2)
        self.sketch._redraw_undo_state = undo_state
        self.sketch.current_stroke = [(0.1, 0.2), (0.4, 0.7)]
        self.sketch.path_style = FakeVariable("Smooth")
        self.sketch._to_norm = lambda _x, _y: (0.8, 0.9)
        self.sketch._record_undo = recorded.append
        self.sketch._draw = lambda: None
        self.sketch._draw_timeline = lambda: None
        self.sketch._update_mode_buttons = lambda: None
        self.sketch.status_var = FakeVariable()
        self.sketch.mode = "redraw"

        self.sketch._finish_redraw_selected_movement(SimpleNamespace(x=0, y=0))

        self.assertEqual(move["points"][0], (0.1, 0.2))
        self.assertEqual(move["points"][-1], (0.8, 0.9))
        self.assertNotEqual(move["points"], [(0.1, 0.2), (0.5, 0.6)])
        self.assertEqual(following_move["points"], [(0.8, 0.9), (0.7, 0.75)])
        self.assertEqual(recorded, [undo_state])
        self.assertEqual(self.sketch.mode, "select")

    def test_redrawing_shot_keeps_following_player_move_and_path_is_straight(self):
        start = (0.1, 0.2)
        endpoint = (0.8, 0.9)
        move = {
            "order": 4,
            "type": "SHOT",
            "player": "R1",
            "points": [start, (0.5, 0.6)],
            "outcome": "GOAL",
        }
        following_move = {
            "order": 5,
            "type": "RUN",
            "player": "R1",
            "points": [(0.6, 0.7), (0.9, 0.95)],
        }
        self.sketch.moves = [move, following_move]
        self.sketch._redraw_move = move
        self.sketch._redraw_start = start
        self.sketch._redraw_undo_state = {"moves": [move.copy()]}
        self.sketch.current_stroke = [start, (0.4, 0.5)]
        self.sketch._to_norm = Mock(return_value=endpoint)
        self.sketch._format_path = Mock(return_value=[start, endpoint])
        self.sketch._record_undo = Mock()
        self.sketch._draw = Mock()
        self.sketch._draw_timeline = Mock()
        self.sketch._update_mode_buttons = Mock()
        self.sketch.status_var = Mock()
        self.sketch.mode = "redraw"

        self.sketch._finish_redraw_selected_movement(SimpleNamespace(x=0, y=0))

        self.sketch._format_path.assert_called_once_with(
            [start, (0.4, 0.5), endpoint],
            straight=True,
        )
        self.assertEqual(move["points"], [start, endpoint])
        self.assertEqual(move["type"], "SHOT")
        self.assertEqual(move["outcome"], "GOAL")
        self.assertEqual(following_move["points"], [(0.6, 0.7), (0.9, 0.95)])
        self.assertEqual(self.sketch.mode, "select")

    def test_timeline_mousewheel_scrolls_through_rows_faster(self):
        self.sketch.timeline_canvas = FakeTimelineCanvas()

        result = self.sketch._timeline_mousewheel(
            SimpleNamespace(delta=-120, state=0)
        )

        self.assertEqual(self.sketch.timeline_canvas.scroll, (3, "units"))
        self.assertEqual(result, "break")

    def test_space_shortcut_toggles_playback(self):
        self.sketch.root = SimpleNamespace(focus_get=lambda: None)
        toggles = []
        self.sketch._toggle_playback = lambda: toggles.append(True)

        result = self.sketch._space_playback()

        self.assertEqual(result, "break")
        self.assertEqual(toggles, [True])

    def test_shift_click_selects_and_drags_multiple_movements_together(self):
        first = {
            "order": 1, "type": "RUN", "player": "R1",
            "start_frame": 10, "end_frame": 20, "points": [(0, 0), (1, 1)],
        }
        second = {
            "order": 2, "type": "RUN", "player": "Coach",
            "start_frame": 40, "end_frame": 50, "points": [(0, 0), (1, 1)],
        }
        untouched = {
            "order": 3, "type": "RUN", "player": "R1",
            "start_frame": 70, "end_frame": 80, "points": [(0, 0), (1, 1)],
        }
        self.sketch.moves = [first, second, untouched]
        self.sketch.selected_timeline_move = None
        self.sketch.selected_timeline_moves = []
        self.sketch.timeline_ripple_var = FakeVariable(False)
        self.sketch.timeline_canvas = FakeTimelineCanvas()
        self.sketch.timeline_zoom = 4
        self.sketch.timeline_rows = [
            {
                "kind": "player", "top": 30, "height": 30,
                "events": [{
                    "left": 180, "right": 220, "top": 35, "bottom": 50,
                    "move": first,
                }],
            },
            {
                "kind": "player", "top": 60, "height": 30,
                "events": [{
                    "left": 240, "right": 280, "top": 65, "bottom": 80,
                    "move": second,
                }],
            },
        ]
        self.sketch.timeline_speed_var = FakeVariable()
        self.sketch._capture_undo_state = lambda: {"moves": []}
        self.sketch._draw_timeline = lambda: None
        self.sketch._frame_changed = lambda: None

        self.sketch._timeline_mouse_down(SimpleNamespace(x=200, y=40, state=0))
        self.sketch._timeline_mouse_down(SimpleNamespace(x=250, y=70, state=0x0001))
        self.sketch._timeline_mouse_drag(SimpleNamespace(x=262))

        self.assertEqual(self.sketch.selected_timeline_moves, [first, second])
        self.assertEqual((first["start_frame"], first["end_frame"]), (13, 23))
        self.assertEqual((second["start_frame"], second["end_frame"]), (43, 53))
        self.assertEqual((untouched["start_frame"], untouched["end_frame"]), (70, 80))

        self.sketch._timeline_mouse_down(SimpleNamespace(x=250, y=70, state=0x0004))
        self.assertEqual(self.sketch.selected_timeline_moves, [first])
        self.assertIs(self.sketch.selected_timeline_move, first)

    def test_dragging_empty_timeline_space_box_selects_intersecting_movements(self):
        first = {"order": 1, "type": "RUN", "player": "R1", "speed": 1.0}
        second = {"order": 2, "type": "PASS", "player": "Coach", "speed": 1.0}
        outside = {"order": 3, "type": "SHOT", "player": "R1", "speed": 1.0}
        self.sketch.selected_timeline_move = None
        self.sketch.selected_timeline_moves = []
        self.sketch.timeline_marquee = None
        self.sketch.timeline_canvas = FakeTimelineCanvas()
        self.sketch.timeline_speed_var = FakeVariable()
        self.sketch.timeline_rows = [
            {
                "top": 30, "height": 30,
                "events": [{
                    "left": 180, "right": 220, "top": 35, "bottom": 50,
                    "move": first,
                }],
            },
            {
                "top": 60, "height": 30,
                "events": [{
                    "left": 240, "right": 280, "top": 65, "bottom": 80,
                    "move": second,
                }],
            },
            {
                "top": 90, "height": 30,
                "events": [{
                    "left": 300, "right": 340, "top": 95, "bottom": 110,
                    "move": outside,
                }],
            },
        ]
        self.sketch._draw_timeline = lambda: None

        self.sketch._timeline_mouse_down(SimpleNamespace(x=181, y=31, state=0))
        self.sketch._timeline_mouse_drag(SimpleNamespace(x=261, y=72))
        self.sketch._timeline_mouse_up(SimpleNamespace())

        self.assertEqual(self.sketch.selected_timeline_moves, [first, second])
        self.assertIs(self.sketch.selected_timeline_move, second)

    def _resize_with_ripple(self, enabled):
        selected = {
            "order": 1, "type": "RUN", "player": "R1",
            "start_frame": 10, "end_frame": 30, "points": [(0, 0), (1, 1)],
        }
        following = {
            "order": 2, "type": "RUN", "player": "Coach",
            "start_frame": 30, "end_frame": 50, "points": [(0, 0), (1, 1)],
        }
        overlapping = {
            "order": 3, "type": "RUN", "player": "R1",
            "start_frame": 20, "end_frame": 40, "points": [(0, 0), (1, 1)],
        }
        later = {
            "order": 4, "type": "RUN", "player": "Coach",
            "start_frame": 45, "end_frame": 60, "points": [(0, 0), (1, 1)],
        }
        self.sketch.moves = [selected, following, overlapping, later]
        self.sketch.timeline_ripple_var = FakeVariable(enabled)
        self.sketch.timeline_canvas = FakeTimelineCanvas()
        self.sketch.timeline_zoom = 4
        self.sketch.timeline_rows = [{
            "kind": "player", "top": 30, "height": 40,
            "events": [{
                "left": 180, "right": 220, "top": 35, "bottom": 50,
                "move": selected,
            }],
        }]
        self.sketch.timeline_speed_var = FakeVariable()
        self.sketch._capture_undo_state = lambda: {"moves": []}
        self.sketch._draw_timeline = lambda: None
        self.sketch._frame_changed = lambda: None
        self.sketch._movement_duration_frames = lambda *_args: 100

        self.sketch._timeline_mouse_down(SimpleNamespace(x=220, y=40))
        self.sketch._timeline_mouse_drag(SimpleNamespace(x=204))
        self.sketch._timeline_mouse_drag(SimpleNamespace(x=200))
        return selected, following, overlapping, later

    def test_disabled_ripple_edit_leaves_later_movements_unchanged(self):
        selected, following, overlapping, later = self._resize_with_ripple(False)

        self.assertEqual(selected["end_frame"], 25)
        self.assertEqual((following["start_frame"], following["end_frame"]), (30, 50))
        self.assertEqual((overlapping["start_frame"], overlapping["end_frame"]), (20, 40))
        self.assertEqual((later["start_frame"], later["end_frame"]), (45, 60))

    def test_ripple_edit_shifts_later_moves_and_preserves_their_overlaps(self):
        selected, following, overlapping, later = self._resize_with_ripple(True)

        self.assertEqual(selected["end_frame"], 25)
        self.assertEqual((following["start_frame"], following["end_frame"]), (25, 45))
        self.assertEqual((overlapping["start_frame"], overlapping["end_frame"]), (15, 35))
        self.assertEqual((later["start_frame"], later["end_frame"]), (40, 55))
        self.assertEqual(
            selected["end_frame"] - overlapping["start_frame"],
            10,
        )

    def test_ripple_drag_shifts_later_blocks_for_the_same_player(self):
        selected = {
            "order": 1, "type": "RUN", "player": "B1",
            "start_frame": 25, "end_frame": 55, "points": [(0, 0), (1, 1)],
        }
        overlapping = {
            "order": 2, "type": "PASS", "player": "B1",
            "start_frame": 40, "end_frame": 60, "points": [(0, 0), (1, 1)],
        }
        following = {
            "order": 3, "type": "BACKRUN", "player": "B1",
            "start_frame": 56, "end_frame": 91, "points": [(0, 0), (1, 1)],
        }
        later = {
            "order": 4, "type": "RUN", "player": "B1",
            "start_frame": 101, "end_frame": 118, "points": [(0, 0), (1, 1)],
        }
        other_player = {
            "order": 5, "type": "RUN", "player": "R1",
            "start_frame": 70, "end_frame": 100, "points": [(0, 0), (1, 1)],
        }
        self.sketch.moves = [selected, overlapping, following, later, other_player]
        self.sketch.selected_timeline_move = None
        self.sketch.selected_timeline_moves = []
        self.sketch.timeline_ripple_var = FakeVariable(True)
        self.sketch.timeline_canvas = FakeTimelineCanvas()
        self.sketch.timeline_zoom = 4
        self.sketch.timeline_speed_var = FakeVariable(1.0)
        self.sketch.timeline_rows = [{
            "kind": "player", "top": 30, "height": 40,
            "events": [{
                "left": 276, "right": 396, "top": 35, "bottom": 50,
                "move": selected,
            }],
        }]
        self.sketch._capture_undo_state = lambda: {"moves": []}
        self.sketch._draw_timeline = lambda: None
        self.sketch._frame_changed = lambda: None

        self.sketch._timeline_mouse_down(SimpleNamespace(x=300, y=40, state=0))
        self.sketch._timeline_mouse_drag(SimpleNamespace(x=340))

        self.assertEqual((selected["start_frame"], selected["end_frame"]), (35, 65))
        self.assertEqual((following["start_frame"], following["end_frame"]), (66, 101))
        self.assertEqual((later["start_frame"], later["end_frame"]), (111, 128))
        self.assertEqual((overlapping["start_frame"], overlapping["end_frame"]), (40, 60))
        self.assertEqual((other_player["start_frame"], other_player["end_frame"]), (70, 100))


if __name__ == "__main__":
    unittest.main()
