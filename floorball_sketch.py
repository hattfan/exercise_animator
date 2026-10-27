import json
import math
import os
from copy import deepcopy
from pathlib import Path
import shutil
import subprocess
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageTk


APP_TITLE = "Floorball Exercise Sketch"
RINK_WIDTH_M = 29.77
RINK_HEIGHT_M = 14.95
FRAME_RATE = 24
FULL_RINK_RUN_SECONDS = 8
MARGIN = 32
DEFAULT_BACKGROUND = Path(__file__).with_name("tom.jpg")
BLENDER_TEMPLATE = Path(__file__).with_name("template.blend")


class FloorballSketch:
    def __init__(self, root):
        self.root = root
        self.root.title(APP_TITLE)
        self.root.geometry("1120x760")
        self.players = []
        self.queues = []
        self.moves = []
        self.undo_stack = []
        self.background_path = DEFAULT_BACKGROUND
        self.background_source = Image.open(self.background_path).convert("RGB")
        self.background_photo = None
        self.background_size = None
        self.mode = "select"
        self.next_player = {"R": 1, "B": 1}
        self.next_goalkeeper = {"R": 1, "B": 1}
        self.next_coach = 1
        self.next_queue = {"R": 1, "B": 1}
        self.selected_player = None
        self.selected_queue = None
        self.current_stroke = []
        self._placing_player = None
        self._placement_start = None
        self.path_style = tk.StringVar(value="Smooth")
        self.frame_var = tk.IntVar(value=1)
        self.show_movement_numbers_var = tk.BooleanVar(value=True)
        self.sequence_by_order_var = tk.BooleanVar(value=True)
        self.timeline_canvas = None
        self.timeline_zoom = 4
        self.timeline_drag = None
        self.selected_timeline_move = None
        self.timeline_speed_var = tk.DoubleVar(value=1.0)
        self.playing = False
        self.play_after_id = None
        self.preview_ball = None
        self.current_move_type = tk.StringVar(value="RUN")
        self.shot_outcome_var = tk.StringVar(value="Goal")
        self.receiver_var = tk.StringVar(value="—")
        self.order_var = tk.IntVar(value=1)
        self.status_var = tk.StringVar(value="Select or place players, then draw a movement path.")

        self._apply_dark_theme()
        self._build_ui()
        self._bind_canvas()
        self.root.bind_all("<space>", self._space_playback)
        self.root.bind_all("<Control-z>", self._undo)
        self.root.bind_all("<Control-Z>", self._undo)
        self.frame_var.trace_add("write", self._frame_changed)
        self._draw()

    def _apply_dark_theme(self):
        self.root.configure(background="#20242b")
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(".", background="#20242b", foreground="#e7eaf0", fieldbackground="#303640")
        style.configure("TFrame", background="#20242b")
        style.configure("TLabel", background="#20242b", foreground="#e7eaf0")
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
        style.configure("TCombobox", background="#303640", foreground="#f2f4f8",
                        fieldbackground="#303640", arrowcolor="#e7eaf0", bordercolor="#4a5360")
        style.map("TCombobox", fieldbackground=[("readonly", "#303640")],
                  foreground=[("readonly", "#f2f4f8")], selectbackground=[("readonly", "#536b88")])
        style.configure("TSpinbox", background="#303640", foreground="#f2f4f8",
                        fieldbackground="#303640", arrowcolor="#e7eaf0", bordercolor="#4a5360")
        style.configure("TSeparator", background="#454d58")
        self.root.option_add("*TCombobox*Listbox.background", "#303640")
        self.root.option_add("*TCombobox*Listbox.foreground", "#f2f4f8")
        self.root.option_add("*TCombobox*Listbox.selectBackground", "#536b88")
        self.root.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")

    def _build_ui(self):
        toolbar = ttk.Frame(self.root, padding=8)
        toolbar.pack(fill="x")

        self.mode_buttons = {
            "add_R": ttk.Button(toolbar, text="Add red", style="Tool.TButton",
                                command=lambda: self._set_mode("add_R")),
            "add_B": ttk.Button(toolbar, text="Add blue", style="Tool.TButton",
                                command=lambda: self._set_mode("add_B")),
            "add_GK": ttk.Button(toolbar, text="Add goalkeeper", style="Tool.TButton",
                                 command=self._show_goalkeeper_menu),
            "add_C": ttk.Button(toolbar, text="Add coach", style="Tool.TButton",
                                command=lambda: self._set_mode("add_C")),
            "add_QR": ttk.Button(toolbar, text="Add red queue", style="Tool.TButton",
                                 command=lambda: self._set_mode("add_QR")),
            "add_QB": ttk.Button(toolbar, text="Add blue queue", style="Tool.TButton",
                                 command=lambda: self._set_mode("add_QB")),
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
            label="Red team goalkeeper",
            command=lambda: self._set_mode("add_GKR"),
        )
        self.goalkeeper_menu.add_command(
            label="Blue team goalkeeper",
            command=lambda: self._set_mode("add_GKB"),
        )
        for button_mode, button in self.mode_buttons.items():
            if button_mode not in ("add_QR", "add_QB"):
                button.pack(side="left", padx=3)
        self._update_mode_buttons()
        ttk.Label(toolbar, text="Path:").pack(side="left", padx=(8, 0))
        ttk.Combobox(toolbar, textvariable=self.path_style, values=("Straight", "Smooth"),
                     width=9, state="readonly").pack(side="left", padx=4)
        ttk.Separator(toolbar, orient="vertical").pack(side="left", fill="y", padx=8)
        ttk.Label(toolbar, text="Order:").pack(side="left", padx=(8, 0))
        ttk.Spinbox(toolbar, from_=1, to=999, textvariable=self.order_var, width=5).pack(side="left", padx=4)
        ttk.Checkbutton(
            toolbar,
            text="Show movement numbers",
            variable=self.show_movement_numbers_var,
            command=self._draw,
        ).pack(side="left", padx=4)
        ttk.Label(toolbar, text="Pass/shot: 2× speed").pack(side="left", padx=(2, 8))

        queue_toolbar = ttk.Frame(self.root, padding=(8, 0, 8, 8))
        queue_toolbar.pack(fill="x")
        ttk.Label(queue_toolbar, text="Queues:").pack(side="left", padx=(0, 4))
        self.mode_buttons["add_QR"].pack(side="left", padx=3)
        self.mode_buttons["add_QB"].pack(side="left", padx=3)

        timeline = ttk.Frame(self.root, padding=(8, 0, 8, 8))
        timeline.pack(fill="x")
        ttk.Button(timeline, text="Play", style="Tool.TButton", command=self._toggle_playback).pack(side="left", padx=3)
        ttk.Button(timeline, text="Stop", style="Tool.TButton", command=self._stop_playback).pack(side="left", padx=3)
        ttk.Label(timeline, text="Frame:").pack(side="left")
        ttk.Spinbox(timeline, from_=1, to=9999, textvariable=self.frame_var, width=7).pack(side="left", padx=4)
        self.timeline_scale = ttk.Scale(timeline, from_=1, to=250, command=self._scale_frame_changed)
        self.timeline_scale.pack(side="left", fill="x", expand=True, padx=8)
        ttk.Label(
            timeline,
            text="Drag players or queues to reposition; press Space to play/pause.",
        ).pack(side="left", padx=8)

        guidance = ttk.Frame(self.root, padding=(12, 0, 12, 6))
        guidance.pack(fill="x")
        ttk.Label(guidance, textvariable=self.status_var, anchor="w").pack(fill="x")

        body = ttk.Frame(self.root, padding=(8, 0, 8, 8))
        body.pack(fill="both", expand=True)
        action_panel = ttk.LabelFrame(body, text="Actions", padding=8)
        action_panel.pack(side="left", fill="y", padx=(0, 8))
        action_labels = (
            ("RUN", "Springa"),
            ("PASS", "Passa"),
            ("DRIBBLE", "Dribbla"),
            ("SHOT", "Skjuta"),
        )
        self.action_buttons = {}
        for action_type, label in action_labels:
            button = ttk.Button(
                action_panel,
                text=label,
                style="Tool.TButton",
                command=lambda value=action_type: self._set_move_type(value),
            )
            button.pack(fill="x", pady=3)
            self.action_buttons[action_type] = button

        player_controls = ttk.LabelFrame(body, text="Players", padding=6)
        player_controls.pack(side="left", fill="y", padx=(0, 8))
        player_controls.configure(width=138)
        player_controls.pack_propagate(False)
        ttk.Label(player_controls, text="Player").pack(anchor="w")
        self.player_buttons_canvas = tk.Canvas(
            player_controls, width=120, height=36, background="#20242b", highlightthickness=0
        )
        self.player_buttons_canvas.pack(fill="x", pady=(2, 6))
        self.player_buttons_canvas.bind("<Button-1>", self._player_button_clicked)
        self.player_buttons_canvas.bind("<Configure>", lambda _event: self._draw_player_buttons())
        ttk.Label(player_controls, text="Receiver (click to pass)").pack(anchor="w")
        self.receiver_buttons_canvas = tk.Canvas(
            player_controls, width=120, height=36, background="#20242b", highlightthickness=0
        )
        self.receiver_buttons_canvas.pack(fill="x", pady=(2, 0))
        self.receiver_buttons_canvas.bind("<Button-1>", self._receiver_button_clicked)
        self.receiver_buttons_canvas.bind("<Configure>", lambda _event: self._draw_receiver_buttons())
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
        self.canvas = tk.Canvas(body, background="#20242b", highlightthickness=0)
        self.canvas.pack(side="left", fill="both", expand=True)
        self._draw_player_buttons()
        self._draw_receiver_buttons()
        self._update_action_buttons()
        self._update_receiver_state()
        self._update_shot_outcome_state()

        footer = ttk.Frame(self.root, padding=(8, 0, 8, 8))
        footer.pack(fill="x")
        ttk.Button(footer, text="Delete last path", style="Danger.TButton",
                   command=self._delete_move).pack(side="left")
        self.sequence_checkbutton = ttk.Checkbutton(
            footer,
            text="Sequence by order",
            variable=self.sequence_by_order_var,
            command=self._timing_changed,
        )
        self.sequence_checkbutton.pack(side="left", padx=(8, 4))
        ttk.Button(footer, text="Export JSON", style="Tool.TButton",
                   command=self._export).pack(side="right", padx=3)
        ttk.Button(footer, text="Open in Blender", style="Tool.TButton",
                   command=self._launch_blender).pack(side="right", padx=3)

        timeline_panel = ttk.LabelFrame(self.root, text="Movement timeline", padding=(8, 4))
        timeline_panel.pack(fill="x", padx=8, pady=(0, 6))
        timeline_controls = ttk.Frame(timeline_panel)
        timeline_controls.pack(fill="x")
        ttk.Button(timeline_controls, text="−", width=3,
                   command=lambda: self._zoom_timeline(-1)).pack(side="left")
        ttk.Button(timeline_controls, text="+", width=3,
                   command=lambda: self._zoom_timeline(1)).pack(side="left", padx=(3, 8))
        ttk.Label(
            timeline_controls,
            text="Drag blocks to move; drag right edge to change duration. Overlapping blocks run together.",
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
            style="Tool.TButton",
            command=self._apply_selected_move_speed,
        ).pack(side="left", padx=4)

        timeline_frame = ttk.Frame(timeline_panel)
        timeline_frame.pack(fill="x", expand=True)
        self.timeline_canvas = tk.Canvas(
            timeline_frame,
            background="#252b34",
            highlightthickness=1,
            highlightbackground="#465263",
            height=150,
        )
        horizontal_scroll = ttk.Scrollbar(
            timeline_frame, orient="horizontal", command=self.timeline_canvas.xview
        )
        vertical_scroll = ttk.Scrollbar(
            timeline_frame, orient="vertical", command=self.timeline_canvas.yview
        )
        self.timeline_canvas.configure(
            xscrollcommand=horizontal_scroll.set,
            yscrollcommand=vertical_scroll.set,
        )
        self.timeline_canvas.grid(row=0, column=0, sticky="ew")
        vertical_scroll.grid(row=0, column=1, sticky="ns")
        horizontal_scroll.grid(row=1, column=0, sticky="ew")
        timeline_frame.grid_columnconfigure(0, weight=1)
        self.timeline_canvas.bind("<ButtonPress-1>", self._timeline_mouse_down)
        self.timeline_canvas.bind("<B1-Motion>", self._timeline_mouse_drag)
        self.timeline_canvas.bind("<ButtonRelease-1>", self._timeline_mouse_up)
        self.timeline_canvas.bind("<MouseWheel>", self._timeline_mousewheel)
        self.timeline_canvas.bind("<Button-4>", lambda event: self._timeline_mousewheel(event, -1))
        self.timeline_canvas.bind("<Button-5>", lambda event: self._timeline_mousewheel(event, 1))
        self._draw_timeline()

    def _bind_canvas(self):
        self.canvas.bind("<Configure>", lambda _event: self._draw())
        self.canvas.bind("<Button-1>", self._mouse_down)
        self.canvas.bind("<B1-Motion>", self._mouse_drag)
        self.canvas.bind("<ButtonRelease-1>", self._mouse_up)
        self.root.bind("<Delete>", lambda _event: self._delete_move())

    def _capture_undo_state(self):
        return {
            "players": deepcopy(self.players),
            "queues": deepcopy(self.queues),
            "moves": deepcopy(self.moves),
            "next_player": self.next_player.copy(),
            "next_goalkeeper": self.next_goalkeeper.copy(),
            "next_coach": self.next_coach,
            "next_queue": self.next_queue.copy(),
            "selected_player": self.selected_player,
            "selected_queue": self.selected_queue,
            "order": self.order_var.get(),
            "sequence_by_order": self.sequence_by_order_var.get(),
        }

    def _record_undo(self, state=None):
        self.undo_stack.append(state if state is not None else self._capture_undo_state())

    def _undo(self, _event=None):
        if not self.undo_stack:
            self.status_var.set("Nothing to undo.")
            return "break"

        state = self.undo_stack.pop()
        self.players = state["players"]
        self.queues = state.get("queues", [])
        self.moves = state["moves"]
        self.selected_timeline_move = None
        self.next_player = state["next_player"]
        self.next_goalkeeper = state["next_goalkeeper"]
        self.next_coach = state["next_coach"]
        self.next_queue = state.get("next_queue", {"R": 1, "B": 1})
        self.selected_player = state["selected_player"]
        self.selected_queue = state.get("selected_queue")
        self.order_var.set(state["order"])
        self.sequence_by_order_var.set(state["sequence_by_order"])
        self._refresh_players()
        self._frame_changed()
        self.status_var.set("Undid the last action.")
        return "break"

    def _set_mode(self, mode):
        self.mode = mode
        self._update_mode_buttons()
        if mode == "select":
            self.status_var.set(
                "Drag players or queues to reposition; drag a direction arrow to rotate."
            )
        elif mode.startswith("add_"):
            if mode == "add_C":
                self.status_var.set("Click and drag to place a coach and set the direction they face.")
            elif mode in ("add_QR", "add_QB"):
                color = "red" if mode == "add_QR" else "blue"
                self.status_var.set(f"Click and drag to place a {color} queue and set its direction.")
            else:
                color = "red" if mode.endswith("R") else "blue"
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

    def _update_mode_buttons(self):
        for button_mode, button in self.mode_buttons.items():
            selected = (
                self.mode.startswith("add_GK")
                if button_mode == "add_GK"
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

    def _to_norm(self, x, y):
        left, top, right, bottom = self._canvas_rect()
        return (
            max(0.0, min(1.0, (x - left) / (right - left))),
            max(0.0, min(1.0, (bottom - y) / (bottom - top))),
        )

    def _to_canvas(self, point):
        left, top, right, bottom = self._canvas_rect()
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

    def _draw(self):
        if not hasattr(self, "canvas"):
            return
        self.canvas.delete("all")
        left, top, right, bottom = self._canvas_rect()
        image_size = (max(1, round(right - left)), max(1, round(bottom - top)))
        if self.background_size != image_size:
            resized = self.background_source.resize(image_size, Image.Resampling.LANCZOS)
            self.background_photo = ImageTk.PhotoImage(resized)
            self.background_size = image_size
        self.canvas.create_image(left, top, anchor="nw", image=self.background_photo)

        for player in self.players:
            x, y = self._to_canvas((player["x"], player["y"]))
            radius = 14
            facing = math.radians(player.get("facing_degrees", 0.0))
            start = (x + (radius + 2) * math.cos(facing), y - (radius + 2) * math.sin(facing))
            end = (x + (radius + 16) * math.cos(facing), y - (radius + 16) * math.sin(facing))
            self.canvas.create_line(
                *start, *end, fill="white", width=2, arrow=tk.LAST,
                arrowshape=(5, 6, 2),
            )
        for queue in self.queues:
            x, y = self._to_canvas((queue["x"], queue["y"]))
            facing = math.radians(queue.get("facing_degrees", 0.0))
            dx, dy = math.cos(facing), -math.sin(facing)
            self.canvas.create_line(
                x + 24 * dx, y + 24 * dy, x + 40 * dx, y + 40 * dy,
                fill="white", width=2, arrow=tk.LAST, arrowshape=(5, 6, 2),
            )

        frame = self._current_frame()
        for move in self._timed_moves():
            path_points = move["points"]
            if move["type"] == "DRIBBLE":
                path_points = self._dribble_path(path_points)
            points = [self._to_canvas(p) for p in path_points]
            if len(points) >= 2:
                is_shot = move["type"] == "SHOT"
                is_dribble = move["type"] == "DRIBBLE"
                if is_shot:
                    points = [points[0], points[-1]]
                color = "#f0529c" if is_shot else self._player_color(move["player"])
                dash = (5, 4) if move["type"] == "PASS" else None
                flat = [coordinate for point in points for coordinate in point]
                active = move["start_frame"] <= frame <= move["end_frame"]
                width = 4 if active else 2
                if is_shot or is_dribble:
                    self.canvas.create_line(
                        *flat, fill=color, width=width,
                        dash=(5, 4) if is_shot else None,
                    )
                    arrow_points = (
                        points[-2:]
                        if is_dribble else points
                    )
                    arrowhead = self._shot_arrowhead(*arrow_points)
                    if arrowhead:
                        for wing in arrowhead:
                            self.canvas.create_line(
                                *wing, *arrow_points[-1], fill=color, width=width,
                                dash=(5, 4) if is_shot else None,
                            )
                else:
                    self.canvas.create_line(*flat, fill=color, width=width, dash=dash, arrow=tk.LAST,
                                            arrowshape=(12, 14, 5))
                if self.show_movement_numbers_var.get():
                    mx, my = points[len(points) // 2]
                    self.canvas.create_oval(mx - 11, my - 11, mx + 11, my + 11, fill="white", outline=color)
                    self.canvas.create_text(mx, my, text=str(move["order"]), fill=color,
                                            font=("Segoe UI", 9, "bold"))

        if len(self.current_stroke) > 1:
            move_type = self.current_move_type.get()
            preview = self._format_path(self.current_stroke, straight=move_type == "PASS")
            if self.current_move_type.get() == "DRIBBLE":
                preview = self._dribble_path(preview)
            points = [self._to_canvas(point) for point in preview]
            if self.current_move_type.get() == "SHOT":
                points = [points[0], points[-1]]
                color = "#f0529c"
                self.canvas.create_line(
                    *points[0], *points[-1], fill=color, width=3, dash=(5, 4)
                )
                arrowhead = self._shot_arrowhead(*points)
                if arrowhead:
                    for wing in arrowhead:
                        self.canvas.create_line(
                            *wing, *points[-1], fill=color, width=3, dash=(5, 4)
                        )
            elif self.current_move_type.get() == "DRIBBLE":
                flat = [coordinate for point in points for coordinate in point]
                color = self._player_color(self.selected_player)
                self.canvas.create_line(*flat, fill=color, width=3)
                arrow_points = points[-2:]
                arrowhead = self._shot_arrowhead(*arrow_points)
                if arrowhead:
                    for wing in arrowhead:
                        self.canvas.create_line(*wing, *arrow_points[-1], fill=color, width=3)
            else:
                flat = [coordinate for point in points for coordinate in point]
                self.canvas.create_line(*flat, fill=self._player_color(self.selected_player), width=3, arrow=tk.LAST,
                                        arrowshape=(12, 14, 5))

        self.canvas.create_text(left + 8, top + 8, anchor="nw", text=f"Frame {self._current_frame()}",
                                fill="#102a36", font=("Segoe UI", 10, "bold"))
        for player in self.players:
            x, y = self._to_canvas((player["x"], player["y"]))
            color = (
                "#111111" if player.get("role") == "coach"
                else "#c43232" if player["team"] == "R"
                else "#2463ae"
            )
            radius = 14
            outline = "#fff15a" if player["id"] == self.selected_player else "white"
            if player.get("role") == "goalkeeper":
                self._draw_goalkeeper_icon(
                    self.canvas, x, y, radius, color, outline, 3, ("Segoe UI", 8, "bold")
                )
            elif player.get("role") == "coach":
                self.canvas.create_oval(x - radius, y - radius, x + radius, y + radius,
                                        fill=color, outline=outline, width=3)
                self.canvas.create_text(x, y, text=player["id"], fill="white",
                                        font=("Segoe UI", 8, "bold"))
            else:
                self.canvas.create_oval(x - radius, y - radius, x + radius, y + radius,
                                        fill=color, outline=outline, width=3)
                self.canvas.create_text(x, y, text=player["id"], fill="white",
                                        font=("Segoe UI", 9, "bold"))
        for queue in self.queues:
            x, y = self._to_canvas((queue["x"], queue["y"]))
            color = "#c43232" if queue["team"] == "R" else "#2463ae"
            facing = math.radians(queue.get("facing_degrees", 0.0))
            dx, dy = math.cos(facing), -math.sin(facing)
            radius = 11
            for offset in (-13, 0, 13):
                cx, cy = x + offset * dx, y + offset * dy
                self.canvas.create_oval(
                    cx - radius, cy - radius, cx + radius, cy + radius,
                    fill=color,
                    outline="#fff15a" if queue["id"] == self.selected_queue else "white",
                    width=2,
                )
        self._draw_preview_ball()

    def _current_frame(self):
        try:
            return max(1, int(self.frame_var.get()))
        except (tk.TclError, ValueError):
            return 1

    def _max_frame(self):
        movement_end = max((move["end_frame"] for move in self._timed_moves()), default=1)
        keyframe_end = max(
            (keyframe["frame"] for player in self.players for keyframe in player.get("keyframes", [])),
            default=1,
        )
        return max(250, movement_end, keyframe_end)

    def _timed_moves(self):
        if not self.moves:
            return []
        if not self.sequence_by_order_var.get():
            return sorted(self.moves, key=lambda item: (item["start_frame"], item["order"]))

        scheduled = []
        cursor = min(move["start_frame"] for move in self.moves)
        ordered = sorted(self.moves, key=lambda item: (item["order"], item["start_frame"]))
        index = 0
        while index < len(ordered):
            order = ordered[index]["order"]
            group = []
            while index < len(ordered) and ordered[index]["order"] == order:
                move = ordered[index]
                duration = max(1, move["end_frame"] - move["start_frame"])
                timed_move = dict(move, start_frame=cursor, end_frame=cursor + duration)
                group.append(timed_move)
                scheduled.append(timed_move)
                index += 1
            cursor += max(move["end_frame"] - move["start_frame"] for move in group)
        return sorted(scheduled, key=lambda item: (item["start_frame"], item["order"]))

    def _timing_changed(self):
        if self.sequence_by_order_var.get():
            self._materialize_sequence()
            self.status_var.set("Moves with the same order start together; higher orders follow.")
        else:
            self.status_var.set("Moves use their manually selected start frames.")
        self._frame_changed()

    def _materialize_sequence(self):
        if not self.moves:
            return
        cursor = min(move["start_frame"] for move in self.moves)
        ordered = sorted(self.moves, key=lambda item: (item["order"], item["start_frame"]))
        index = 0
        while index < len(ordered):
            order = ordered[index]["order"]
            group = []
            while index < len(ordered) and ordered[index]["order"] == order:
                move = ordered[index]
                duration = max(1, move["end_frame"] - move["start_frame"])
                move["start_frame"] = cursor
                move["end_frame"] = cursor + duration
                group.append(move)
                index += 1
            cursor += max(move["end_frame"] - move["start_frame"] for move in group)

    def _zoom_timeline(self, direction):
        self.timeline_zoom = max(1, min(16, self.timeline_zoom + direction))
        self._draw_timeline()

    def _draw_timeline(self):
        canvas = self.timeline_canvas
        if canvas is None or not canvas.winfo_exists():
            return
        canvas.delete("all")
        label_width = 190
        header_height = 42
        row_height = 38
        moves = sorted(self.moves, key=lambda item: (item["order"], item["start_frame"], item["player"]))
        last_frame = max(self._max_frame(), max((move["end_frame"] for move in moves), default=1))
        content_width = label_width + (last_frame + 30) * self.timeline_zoom
        content_height = header_height + max(1, len(moves)) * row_height + 8
        canvas.configure(scrollregion=(0, 0, content_width, content_height))

        for frame in range(0, last_frame + 31, 24):
            x = label_width + frame * self.timeline_zoom
            canvas.create_line(x, header_height, x, content_height, fill="#3a424e")
            canvas.create_text(x + 3, 7, anchor="nw", text=str(frame + 1), fill="#aab4c2")
        canvas.create_line(0, header_height, content_width, header_height, fill="#566171")

        if not moves:
            canvas.create_text(label_width + 12, header_height + 18, anchor="w",
                               text="Draw a movement to add it to the timeline.", fill="#c3cad4")

        for index, move in enumerate(moves):
            top = header_height + index * row_height
            bottom = top + row_height
            canvas.create_rectangle(0, top, content_width, bottom, fill="#2a3039", outline="#3a424e")
            label = f"#{move['order']}  {move['player']}  {move['type']}"
            if move["type"] == "SHOT":
                label += " - " + ("SAVED" if move.get("outcome") == "SAVE" else "GOAL")
            canvas.create_text(8, top + row_height / 2, anchor="w", text=label, fill="#e7eaf0")
            start = max(1, int(move["start_frame"]))
            end = max(start + 1, int(move["end_frame"]))
            left = label_width + (start - 1) * self.timeline_zoom
            right = max(left + 12, label_width + (end - 1) * self.timeline_zoom)
            team_color = "#c34a4a" if move["player"].startswith("R") else "#3975b7"
            fill = "#685c85" if move["type"] == "PASS" else team_color
            canvas.create_rectangle(
                left, top + 5, right, bottom - 5,
                fill=fill,
                outline="#fff15a" if move is self.selected_timeline_move else "#f3d76b",
                width=3 if move is self.selected_timeline_move else 2,
                tags=("timeline_move",),
            )
            canvas.create_text(
                left + 5,
                top + row_height / 2,
                anchor="w",
                text=f"{start}-{end}",
                fill="white",
                tags=("timeline_move",),
            )

        playhead_x = label_width + (self._current_frame() - 1) * self.timeline_zoom
        canvas.create_line(
            playhead_x, 0, playhead_x, content_height,
            fill="#ffe34d",
            width=2,
        )

    def _timeline_mouse_down(self, event):
        canvas = self.timeline_canvas
        x = canvas.canvasx(event.x)
        y = canvas.canvasy(event.y)
        label_width = 190
        header_height = 42
        row_height = 38
        if y < header_height and x >= label_width:
            frame = max(1, round((x - label_width) / self.timeline_zoom) + 1)
            self.frame_var.set(frame)
            return

        row_index = int((y - header_height) // row_height)
        moves = sorted(self.moves, key=lambda item: (item["order"], item["start_frame"], item["player"]))
        if not 0 <= row_index < len(moves):
            return
        move = moves[row_index]
        self.selected_timeline_move = move
        self.timeline_speed_var.set(float(move.get("speed", 1.0)))
        self._draw_timeline()
        undo_state = self._capture_undo_state()
        start = int(move["start_frame"])
        end = int(move["end_frame"])
        right = max(label_width + (end - 1) * self.timeline_zoom,
                    label_width + (start - 1) * self.timeline_zoom + 12)
        mode = "resize" if abs(x - right) <= 8 else "move"
        self.timeline_drag = {
            "move": move,
            "mode": mode,
            "x": x,
            "start": start,
            "end": end,
            "undo_state": undo_state,
        }

    def _timeline_mouse_drag(self, event):
        if not self.timeline_drag:
            return
        drag = self.timeline_drag
        x = self.timeline_canvas.canvasx(event.x)
        delta = round((x - drag["x"]) / self.timeline_zoom)
        if delta and self.sequence_by_order_var.get():
            self.sequence_by_order_var.set(False)
            self.status_var.set("Timeline editing enabled; blocks can overlap or be moved independently.")
        if drag["mode"] == "resize":
            drag["move"]["end_frame"] = max(drag["start"] + 1, drag["end"] + delta)
            duration = drag["move"]["end_frame"] - drag["move"]["start_frame"]
            base_duration = self._movement_duration_frames(drag["move"]["points"], drag["move"]["type"])
            drag["move"]["speed"] = base_duration / max(1, duration)
            self.timeline_speed_var.set(drag["move"]["speed"])
        else:
            start = max(1, drag["start"] + delta)
            drag["move"]["start_frame"] = start
            drag["move"]["end_frame"] = max(start + 1, drag["end"] + delta)
        self._frame_changed()

    def _timeline_mouse_up(self, _event):
        if self.timeline_drag:
            state = self.timeline_drag["undo_state"]
            self.timeline_drag = None
            if state["moves"] != self.moves or state["sequence_by_order"] != self.sequence_by_order_var.get():
                self._record_undo(state)
                self.status_var.set("Timeline updated; movement timing will be used in preview and Blender.")

    def _timeline_mousewheel(self, event, x11_direction=None):
        if x11_direction is not None:
            steps = x11_direction
        else:
            steps = -int(event.delta / 120)
            if steps == 0:
                steps = -1 if event.delta > 0 else 1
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
        duration = self._movement_duration_frames(move["points"], move["type"], speed)
        move["end_frame"] = move["start_frame"] + duration
        if self.sequence_by_order_var.get():
            self._materialize_sequence()
        self._frame_changed()
        self.status_var.set(
            f"Set {move['type'].lower()} #{move['order']} speed to {speed:g}×."
        )

    def _frame_changed(self, *_args):
        frame = self._current_frame()
        if hasattr(self, "timeline_scale"):
            self.timeline_scale.configure(to=self._max_frame())
            self.timeline_scale.set(frame)
        for player in self.players:
            player["x"], player["y"] = self._preview_position(player, frame)
        self._draw()
        self._draw_timeline()

    def _scale_frame_changed(self, value):
        frame = max(1, round(float(value)))
        if self._current_frame() != frame:
            self.frame_var.set(frame)

    def _toggle_playback(self):
        if self.playing:
            self.playing = False
            self.root.after_cancel(self.play_after_id)
            self.play_after_id = None
            return
        self.playing = True
        self._play_next_frame()

    def _space_playback(self, _event=None):
        self._toggle_playback()
        return "break"

    def _play_next_frame(self):
        if not self.playing:
            return
        if self._current_frame() >= self._max_frame():
            self.frame_var.set(1)
        else:
            self.frame_var.set(self._current_frame() + 1)
        self.play_after_id = self.root.after(round(1000 / 24), self._play_next_frame)

    def _stop_playback(self):
        self.playing = False
        if self.play_after_id is not None:
            self.root.after_cancel(self.play_after_id)
            self.play_after_id = None
        self.frame_var.set(1)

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
                if move["player"] == player["id"] and move["type"] not in ("PASS", "SHOT")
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

    def _preview_ball_position(self, frame):
        ball_moves = sorted(
            (move for move in self._timed_moves() if move["type"] in ("PASS", "DRIBBLE", "SHOT")),
            key=lambda move: (move["start_frame"], move["order"]),
        )
        position = None
        for move in ball_moves:
            if frame < move["start_frame"]:
                continue
            duration = max(1, move["end_frame"] - move["start_frame"])
            factor = min(1.0, (frame - move["start_frame"]) / duration)
            position = self._point_along_path(move["points"], factor)
        return position

    def _draw_preview_ball(self):
        frame = self._current_frame()
        position = self._preview_ball_position(frame)
        if position is None:
            return
        x, y = self._to_canvas(position)
        last_ball_move = max(
            (
                move for move in self._timed_moves()
                if move["type"] in ("PASS", "DRIBBLE", "SHOT")
                and move["start_frame"] <= frame
            ),
            key=lambda move: (move["start_frame"], move["order"]),
            default=None,
        )
        if last_ball_move and last_ball_move["type"] == "DRIBBLE":
            x += 12
            y -= 12
        radius = 6
        self.canvas.create_oval(x - radius, y - radius, x + radius, y + radius,
                                fill="#f0529c", outline="#81264f", width=1)
        for hole_x, hole_y in ((-2, -2), (2, -1), (-1, 2), (3, 2)):
            self.canvas.create_oval(
                x + hole_x - 1, y + hole_y - 1,
                x + hole_x + 1, y + hole_y + 1,
                fill="#81264f", outline="",
            )

    @staticmethod
    def _position_at(player, frame):
        keyframes = sorted(player.get("keyframes", []), key=lambda key: key["frame"])
        if not keyframes:
            return player["x"], player["y"]
        if frame <= keyframes[0]["frame"]:
            return keyframes[0]["x"], keyframes[0]["y"]
        if frame >= keyframes[-1]["frame"]:
            return keyframes[-1]["x"], keyframes[-1]["y"]
        for before, after in zip(keyframes, keyframes[1:]):
            if before["frame"] <= frame <= after["frame"]:
                span = after["frame"] - before["frame"]
                factor = (frame - before["frame"]) / span
                return (
                    before["x"] + (after["x"] - before["x"]) * factor,
                    before["y"] + (after["y"] - before["y"]) * factor,
                )
        return keyframes[-1]["x"], keyframes[-1]["y"]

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
            return "#d94a4a"
        if player.get("role") == "coach":
            return "#111111"
        return "#d94a4a" if player["team"] == "R" else "#4d8fe0"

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
            label = "GK" if player.get("role") == "goalkeeper" else player["id"]
            canvas.create_text(
                x + diameter / 2, y + diameter / 2,
                text=label, fill="white", font=("Segoe UI", 7, "bold"),
                tags=("player_select", "player:" + player["id"]),
            )

    def _player_button_clicked(self, event):
        for item in reversed(self.player_buttons_canvas.find_overlapping(event.x, event.y, event.x, event.y)):
            tags = self.player_buttons_canvas.gettags(item)
            player_tag = next((tag for tag in tags if tag.startswith("player:")), None)
            if player_tag:
                self.selected_player = player_tag.split(":", 1)[1]
                if self.mode == "draw":
                    self._update_action_guidance()
                self._draw_player_buttons()
                self._draw_receiver_buttons()
                self._draw()
                break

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
                text=player["id"], fill="white", font=("Segoe UI", 7, "bold"),
                tags=("receiver_select", "receiver:" + player["id"]),
            )

    def _receiver_button_clicked(self, event):
        if self.current_move_type.get() != "PASS":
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
                self.receiver_var.set(receiver_id)
                self._draw_receiver_buttons()
                self._create_pass_to_receiver(receiver_id)
                return

    def _create_pass_to_receiver(self, receiver_id):
        passer = next((p for p in self.players if p["id"] == self.selected_player), None)
        receiver = next((p for p in self.players if p["id"] == receiver_id), None)
        if passer is None or receiver is None:
            self.status_var.set("Select a passer and receiver before creating a pass.")
            return
        start = self._movement_start_position(passer)
        order = int(self.order_var.get())
        if self.sequence_by_order_var.get():
            earlier_moves = [move for move in self._timed_moves() if move["order"] < order]
            start_frame = max(
                (move["end_frame"] for move in earlier_moves),
                default=self._current_frame(),
            )
        else:
            start_frame = self._current_frame()

        end = self._preview_position(receiver, start_frame + 1)
        duration_frames = self._movement_duration_frames([start, end], "PASS")
        for _ in range(3):
            end = self._preview_position(receiver, start_frame + duration_frames)
            duration_frames = self._movement_duration_frames([start, end], "PASS")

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
        })
        self.selected_timeline_move = self.moves[-1]
        self.timeline_speed_var.set(1.0)
        if self.sequence_by_order_var.get():
            self._materialize_sequence()
        self.order_var.set(int(self.order_var.get()) + 1)
        self.status_var.set(f"Added PASS from {passer['id']} to {receiver_id}.")
        self._frame_changed()

    def _set_move_type(self, move_type):
        self.current_move_type.set(move_type)
        self._update_action_buttons()
        self.mode = "draw"
        self._update_mode_buttons()
        self._update_receiver_state()
        self._update_shot_outcome_state()
        self._update_action_guidance()

    def _update_action_buttons(self):
        for move_type, button in self.action_buttons.items():
            button.configure(style="Primary.TButton" if move_type == self.current_move_type.get() else "Tool.TButton")

    def _update_action_guidance(self):
        action = self.current_move_type.get()
        if not self.players:
            self.status_var.set(f"{action.title()}: add a player first, then select who performs the action.")
        elif not self.selected_player:
            self.status_var.set(f"{action.title()}: select the player who performs this action.")
        elif action == "PASS" and self.receiver_var.get() == "—":
            self.status_var.set(f"Pass by {self.selected_player}: choose a receiver, then draw from the passer.")
        elif action == "PASS":
            if self.receiver_var.get() == "—":
                self.status_var.set(
                    f"Pass by {self.selected_player}: click a receiver icon to create the pass."
                )
            else:
                self.status_var.set(
                    f"Pass by {self.selected_player} to {self.receiver_var.get()}: "
                    "click a receiver icon to create the pass."
                )
        elif action == "SHOT":
            start = self._previous_move_for_player(self.selected_player)
            prompt = "continue from the last endpoint" if start else "start at the player"
            self.status_var.set(
                f"Shot by {self.selected_player} ({self.shot_outcome_var.get()}): "
                f"{prompt} and draw the shot."
            )
        else:
            labels = {"RUN": "Run", "DRIBBLE": "Dribble", "SHOT": "Shot"}
            start = self._previous_move_for_player(self.selected_player)
            prompt = "continue from the last endpoint" if start else "start at the player"
            self.status_var.set(f"{labels.get(action, action)} by {self.selected_player}: {prompt} and draw the path.")

    def _update_receiver_state(self):
        if self.current_move_type.get() == "PASS":
            self._draw_receiver_buttons()
        else:
            self.receiver_var.set("—")
            self._draw_receiver_buttons()

    def _update_shot_outcome_state(self):
        self.shot_outcome_combo.configure(
            state="readonly" if self.current_move_type.get() == "SHOT" else "disabled"
        )

    def _hit_player(self, x, y):
        for player in reversed(self.players):
            px, py = self._to_canvas((player["x"], player["y"]))
            if (px - x) ** 2 + (py - y) ** 2 < 22 ** 2:
                return player
        return None

    def _hit_facing_handle(self, x, y):
        for player in reversed(self.players):
            px, py = self._to_canvas((player["x"], player["y"]))
            facing = math.radians(player.get("facing_degrees", 0.0))
            start = (px + 15 * math.cos(facing), py - 15 * math.sin(facing))
            end = (px + 30 * math.cos(facing), py - 30 * math.sin(facing))
            dx, dy = end[0] - start[0], end[1] - start[1]
            length_squared = dx * dx + dy * dy
            factor = max(0.0, min(1.0, ((x - start[0]) * dx + (y - start[1]) * dy) / length_squared))
            nearest = (start[0] + factor * dx, start[1] + factor * dy)
            if (nearest[0] - x) ** 2 + (nearest[1] - y) ** 2 <= 10 ** 2:
                return player
        return None

    def _hit_queue(self, x, y):
        for queue in reversed(self.queues):
            qx, qy = self._to_canvas((queue["x"], queue["y"]))
            facing = math.radians(queue.get("facing_degrees", 0.0))
            dx, dy = math.cos(facing), -math.sin(facing)
            if any(
                (qx + offset * dx - x) ** 2 + (qy + offset * dy - y) ** 2 < 19 ** 2
                for offset in (-13, 0, 13)
            ):
                return queue
        return None

    def _hit_queue_facing_handle(self, x, y):
        for queue in reversed(self.queues):
            qx, qy = self._to_canvas((queue["x"], queue["y"]))
            facing = math.radians(queue.get("facing_degrees", 0.0))
            start = (qx + 24 * math.cos(facing), qy - 24 * math.sin(facing))
            end = (qx + 40 * math.cos(facing), qy - 40 * math.sin(facing))
            dx, dy = end[0] - start[0], end[1] - start[1]
            length_squared = dx * dx + dy * dy
            factor = max(
                0.0,
                min(1.0, ((x - start[0]) * dx + (y - start[1]) * dy) / length_squared),
            )
            nearest = (start[0] + factor * dx, start[1] + factor * dy)
            if (nearest[0] - x) ** 2 + (nearest[1] - y) ** 2 <= 10 ** 2:
                return queue
        return None

    def _movement_start_position(self, player):
        previous_move = self._previous_move_for_player(player["id"])
        if previous_move:
            return tuple(previous_move["points"][-1])
        return self._position_at(player, self._current_frame())

    def _previous_move_for_player(self, player_id):
        current_order = int(self.order_var.get())
        return max(
            (
                move for move in self.moves
                if move["player"] == player_id
                and move["order"] < current_order
                and move["type"] not in ("PASS", "SHOT")
                and move.get("points")
            ),
            key=lambda move: move["order"],
            default=None,
        )

    def _mouse_down(self, event):
        left, top, right, bottom = self._canvas_rect()
        if not (left <= event.x <= right and top <= event.y <= bottom):
            return
        if self.mode.startswith("add_"):
            self._record_undo()
            is_queue = self.mode in ("add_QR", "add_QB")
            team = self.mode[-1]
            is_goalkeeper = self.mode.startswith("add_GK")
            is_coach = self.mode == "add_C"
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
            else:
                number = self.next_player[team]
                self.next_player[team] += 1
                player_id = f"{team}{number}"
            nx, ny = self._to_norm(event.x, event.y)
            if is_queue:
                queue = {
                    "id": marker_id,
                    "team": team,
                    "number": number,
                    "x": nx,
                    "y": ny,
                    "facing_degrees": 0.0,
                }
                self.queues.append(queue)
                self.selected_queue = marker_id
                self._placing_player = queue
                self._placement_start = (event.x, event.y)
                self.mode = "place_facing"
                self._update_mode_buttons()
                self._draw()
                return
            player = {
                "id": player_id,
                "team": "C" if is_coach else team,
                "number": number,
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
            self.selected_player = player_id
            self._placing_player = self.players[-1]
            self._placement_start = (event.x, event.y)
            self.mode = "place_facing"
            self._update_mode_buttons()
            self._refresh_players()
            self._draw()
            return
        if self.mode == "select":
            facing_player = self._hit_facing_handle(event.x, event.y)
            if facing_player:
                self.selected_player = facing_player["id"]
                self._drag_undo_state = self._capture_undo_state()
                self._rotate_player = facing_player
                self._draw_player_buttons()
                self._draw_receiver_buttons()
                self._draw()
                return
            facing_queue = self._hit_queue_facing_handle(event.x, event.y)
            if facing_queue:
                self.selected_queue = facing_queue["id"]
                self._drag_undo_state = self._capture_undo_state()
                self._rotate_queue = facing_queue
                self._draw()
                return
            player = self._hit_player(event.x, event.y)
            if player:
                self.selected_player = player["id"]
                self._drag_undo_state = self._capture_undo_state()
                self._drag_player = player
                self._draw_player_buttons()
                self._draw_receiver_buttons()
                self._draw()
                return
            queue = self._hit_queue(event.x, event.y)
            if queue:
                self.selected_queue = queue["id"]
                self._drag_undo_state = self._capture_undo_state()
                self._drag_queue = queue
                self._draw()
                return
            self._drag_player = None
            self._drag_queue = None
            return
        if self.mode == "draw":
            if self.current_move_type.get() == "PASS" and self.receiver_var.get() == "—":
                self.status_var.set("Choose a receiver for the pass before drawing its path.")
                return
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
        if self.mode == "select" and getattr(self, "_drag_queue", None):
            self._drag_queue["x"], self._drag_queue["y"] = self._to_norm(event.x, event.y)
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
            previous = self.current_stroke[-1]
            left, top, right, bottom = self._canvas_rect()
            threshold_squared = (8 / max(right - left, bottom - top)) ** 2
            if ((point[0] - previous[0]) ** 2 + (point[1] - previous[1]) ** 2) > threshold_squared:
                self.current_stroke.append(point)
                self._draw()

    def _mouse_up(self, event):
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
        if self.mode == "select":
            undo_state = getattr(self, "_drag_undo_state", None)
            if undo_state and (
                undo_state["players"] != self.players or undo_state.get("queues", []) != self.queues
            ):
                self._record_undo(undo_state)
            self._drag_undo_state = None
            self._drag_player = None
            self._rotate_player = None
            self._drag_queue = None
            self._rotate_queue = None
            return
        if not self.current_stroke:
            return
        end = self._to_norm(event.x, event.y)
        if len(self.current_stroke) == 1 or (
            (end[0] - self.current_stroke[-1][0]) ** 2 + (end[1] - self.current_stroke[-1][1]) ** 2 > 0.000001
        ):
            self.current_stroke.append(end)
        if len(self.current_stroke) >= 2:
            self._record_undo()
            move_type = self.current_move_type.get()
            formatted_path = self._format_path(self.current_stroke, straight=move_type == "PASS")
            receiver = self.receiver_var.get() if move_type == "PASS" and self.receiver_var.get() != "—" else None
            speed = 1.0
            duration_frames = self._movement_duration_frames(formatted_path, move_type, speed)
            self.moves.append({
                "order": int(self.order_var.get()),
                "type": move_type,
                "path_style": "STRAIGHT" if move_type == "PASS" else self.path_style.get().upper(),
                "player": self.selected_player,
                "receiver": receiver,
                "speed": speed,
                **(
                    {"outcome": "SAVE" if self.shot_outcome_var.get() == "Saved" else "GOAL"}
                    if move_type == "SHOT" else {}
                ),
                "start_frame": self._current_frame(),
                "end_frame": self._current_frame() + duration_frames,
                "points": formatted_path,
            })
            self.selected_timeline_move = self.moves[-1]
            self.timeline_speed_var.set(speed)
            if self.sequence_by_order_var.get():
                self._materialize_sequence()
            self.order_var.set(int(self.order_var.get()) + 1)
            duration_seconds = duration_frames / FRAME_RATE
            self.status_var.set(
                f"Added {move_type} {self.moves[-1]['order']} for {self.selected_player} "
                f"({duration_frames} frames, {duration_seconds:.1f} s)."
            )
        self.current_stroke = []
        self._draw()
        self._draw_timeline()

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
        return max(1, round(duration_seconds * FRAME_RATE / max(0.01, speed)))

    def _delete_move(self):
        if self.moves:
            self._record_undo()
            self.moves.pop()
            self.status_var.set("Removed the most recent movement.")
            self._draw()
            self._draw_timeline()

    def _export(self):
        if not self.players and not self.queues:
            messagebox.showwarning(APP_TITLE, "Place at least one player or queue before exporting.")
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
        self.status_var.set(f"Exported sketch to {path}")

    def _exercise_data(self):
        return {
            "format": "floorball-exercise",
            "version": 1,
            "fps": FRAME_RATE,
            "coordinate_system": {
                "origin": "bottom_left",
                "x_range": [0.0, 1.0],
                "y_range": [0.0, 1.0],
                "rink_width_m": RINK_WIDTH_M,
                "rink_height_m": RINK_HEIGHT_M,
            },
            "background_image": self.background_path.name,
            "players": self.players,
            "queues": self.queues,
            "movements": sorted(self._timed_moves(), key=lambda item: item["order"]),
        }

    def _write_exercise(self, path):
        with open(path, "w", encoding="utf-8") as exercise_file:
            json.dump(self._exercise_data(), exercise_file, ensure_ascii=False, indent=2)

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

    def _launch_blender(self):
        if not self.players and not self.queues:
            messagebox.showwarning(APP_TITLE, "Place at least one player or queue before launching Blender.")
            return
        blend_path = BLENDER_TEMPLATE
        if not blend_path.is_file():
            messagebox.showerror(
                APP_TITLE,
                f"Could not find the Blender template:\n{blend_path}\n\n"
                "Place template.blend beside floorball_sketch.py.",
            )
            return
        exercise_path = blend_path.with_name("floorball_exercise.json")
        if exercise_path.exists() and not messagebox.askyesno(
            APP_TITLE,
            f"{exercise_path.name} already exists beside the Blender file. Replace it?",
        ):
            return
        script_path = Path(__file__).with_name("apply_sketch_in_blender.py")
        if not script_path.is_file():
            messagebox.showerror(APP_TITLE, f"Could not find the Blender import script:\n{script_path}")
            return

        blender_executable = self._find_blender_executable()
        if blender_executable is None:
            selected_executable = filedialog.askopenfilename(
                title="Locate Blender",
                filetypes=(("Blender executable", "blender.exe"),),
            )
            if not selected_executable:
                return
            blender_executable = Path(selected_executable)

        try:
            self._write_exercise(exercise_path)
        except OSError as error:
            messagebox.showerror(APP_TITLE, f"Could not write the exercise file:\n{error}")
            return
        try:
            subprocess.Popen(
                [str(blender_executable), str(blend_path), "--python", str(script_path)],
                cwd=str(blend_path.parent),
            )
        except OSError as error:
            messagebox.showerror(APP_TITLE, f"Could not start Blender:\n{error}")
            return
        self.status_var.set(f"Opened {blend_path.name} in Blender with the exercise applied.")


def main():
    root = tk.Tk()
    FloorballSketch(root)
    root.mainloop()


if __name__ == "__main__":
    main()
