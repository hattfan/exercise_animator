const FPS = 24;
const DEFAULT_MOVEMENT_SPEED_METERS_PER_SECOND = 1.5;
const MIN_MOVEMENT_DURATION_FRAMES = 2 * FPS;
const LEGACY_MIN_MOVEMENT_DURATION_FRAMES = FPS;
const RINK_WIDTH_M = 29.77;
const RINK_HEIGHT_M = 14.95;
const RINK_W = 1000;
const RINK_H = 500;
const LABEL_WIDTH = 120;
const PIXELS_PER_FRAME = 3;
const MAX_MOVEMENT_POINTS = 256;
const MOVEMENT_SIMPLIFY_TOLERANCE_M = 0.35;
const MAX_UNDO_STEPS = 100;
const THEME_STORAGE_KEY = "exerciseAnimatorTheme";
const HOSTED_MODE = !["localhost", "127.0.0.1"].includes(window.location.hostname);
const BALL_MOVE_TYPES = ["PASS", "DRIBBLE", "SHOT", "STEAL"];
const BALL_REQUIRED_MOVEMENTS = {
  DRIBBLE: "dribbla",
  PASS: "passa",
  SHOT: "skjuta",
};
const rink = document.querySelector("#rink");
const context = rink.getContext("2d");
const background = new Image();
background.src = "/tom.png";

let exercise = createEmptyExercise();
let activeTool = "select";
let lastRinkPointerPoint = null;
let activeMovementType = "RUN";
let selectedPlayerId = null;
let selectedReceiverId = null;
let previousMovementTypeBeforePassDialog = "RUN";
let selectedCanvasObject = null;
let selectedBlock = null;
let drawing = false;
let drawingPoints = [];
let draggingPlayer = false;
let draggingObject = null;
let rotatingObject = null;
let timelineDrag = null;
let currentFrameValue = 1;
let timelinePlaying = false;
let playbackAnimationId = null;
let playbackLastTimestamp = null;
let playbackFrameAccumulator = 0;
let firebaseAuth = null;
let firebaseFirestore = null;
let authStateReady = Promise.resolve();
let pendingText = "";
let pendingCanvasUndoSnapshot = null;
let exerciseNameUndoSnapshot = null;
let savedExercisesCache = null;
let savedExercisesPromise = null;
let savedExercisesRequestVersion = 0;
let coneLineSpanFraction = 1;
let coneLineCount = 10;
let coneLinePlacement = null;
const undoHistory = [];
const redoHistory = [];

function captureExerciseSnapshot() {
  return JSON.stringify(exercise);
}

function commitUndoSnapshot(snapshot) {
  if (!snapshot || snapshot === captureExerciseSnapshot()) return false;
  undoHistory.push(snapshot);
  if (undoHistory.length > MAX_UNDO_STEPS) undoHistory.shift();
  redoHistory.length = 0;
  updateHistoryButtons();
  return true;
}

function commitPendingCanvasUndo() {
  if (!pendingCanvasUndoSnapshot) return false;
  const committed = commitUndoSnapshot(pendingCanvasUndoSnapshot);
  if (committed) pendingCanvasUndoSnapshot = null;
  return committed;
}

function undoLastChange() {
  const snapshot = undoHistory.pop();
  if (!snapshot) {
    setHint("Det finns inget att ångra.");
    return;
  }
  redoHistory.push(captureExerciseSnapshot());
  if (redoHistory.length > MAX_UNDO_STEPS) redoHistory.shift();
  restoreExerciseSnapshot(snapshot, "Den senaste ändringen har ångrats.");
}

function redoLastChange() {
  const snapshot = redoHistory.pop();
  if (!snapshot) {
    setHint("Det finns inget att göra om.");
    return;
  }
  undoHistory.push(captureExerciseSnapshot());
  if (undoHistory.length > MAX_UNDO_STEPS) undoHistory.shift();
  restoreExerciseSnapshot(snapshot, "Ändringen har gjorts om.");
}

function restoreExerciseSnapshot(snapshot, hint) {
  exercise = JSON.parse(snapshot);
  if (!exercise.players.some((player) => player.id === selectedReceiverId)) {
    selectedReceiverId = null;
  }
  selectedPlayerId = null;
  selectedCanvasObject = null;
  selectedBlock = null;
  draggingPlayer = false;
  draggingObject = null;
  rotatingObject = null;
  coneLinePlacement = null;
  drawing = false;
  drawingPoints = [];
  pendingCanvasUndoSnapshot = null;
  exerciseNameUndoSnapshot = null;
  timelineDrag = null;
  document.querySelector("#exerciseName").value = exercise.exercise_name || "";
  document.querySelector("#goalPlacement").value = exercise.goal_placement || "both";
  updateHistoryButtons();
  updateReceiverOptions();
  updateBallControls();
  drawRink();
  renderTimeline();
  setHint(hint);
}

function updateHistoryButtons() {
  const undoButton = document.querySelector("#undoAction");
  const redoButton = document.querySelector("#redoAction");
  if (undoButton) undoButton.disabled = undoHistory.length === 0;
  if (redoButton) redoButton.disabled = redoHistory.length === 0;
}

function updateDeleteButton() {
  const deleteButton = document.querySelector("#deleteSelected");
  if (deleteButton) {
    deleteButton.hidden = !selectedCanvasObject && !selectedBlock;
  }
}

function createEmptyExercise() {
  return {
    format: "floorball-exercise",
    version: 3,
    fps: FPS,
    exercise_name: "",
    goal_placement: "both",
    voice_audio: "",
    voice_intro: "",
    voice_audio_text_source: "",
    voice_audio_text_english: "",
    voice_intro_text_source: "",
    voice_intro_text_english: "",
    music_audio: "",
    video_playback_speed: 0.6,
    coordinate_system: {
      origin: "bottom_left",
      x_range: [0, 1],
      y_range: [0, 1],
      rink_width_m: RINK_WIDTH_M,
      rink_height_m: RINK_HEIGHT_M,
    },
    background_image: "tom.png",
    goal_positions: { left: [0.1, 0.5], right: [0.9, 0.5] },
    goal_rotations: { left: 0, right: 0 },
    custom_goals: [],
    players: [],
    queues: [],
    equipment: [],
    balls: null,
    movements: [],
    label_intervals: [],
    video_text_overlays: [],
    label_intro_duration_seconds: 3,
    label_intro_delay_applied: true,
    pause_intervals: [],
    show_movement_numbers: true,
  };
}

function currentFrame() {
  return currentFrameValue;
}

function setFrame(frame) {
  const value = Math.max(1, Math.round(Number(frame) || 1));
  currentFrameValue = value;
  drawRink();
  updateBallControls();
  updateTimelinePlayhead(value);
}

function updateTimelinePlayhead(frame) {
  const playhead = document.querySelector(".timeline-playhead");
  if (playhead) {
    playhead.style.left = `${timelinePlayheadLeft(frame)}px`;
    playhead.setAttribute("aria-valuenow", frame);
    playhead.setAttribute("aria-valuemax", maxFrame());
    playhead.setAttribute("aria-label", `Spelhuvud, bildruta ${Math.floor(frame)}`);
  }
}

function updatePlaybackControls() {
  const button = document.querySelector("#playTimeline");
  if (!button) return;
  button.classList.toggle("active", timelinePlaying);
  button.setAttribute("aria-pressed", String(timelinePlaying));
  button.setAttribute(
    "aria-label",
    timelinePlaying ? "Pausa tidslinjen" : "Spela tidslinjen",
  );
  button.querySelector("span").textContent = timelinePlaying ? "Pausa" : "Spela";
  button.querySelector("#playTimelineIcon").setAttribute(
    "d",
    timelinePlaying ? "M7 5h4v14H7zM14 5h4v14h-4z" : "M8 5v14l11-7z",
  );
}

function advanceTimelinePlayback(timestamp) {
  if (!timelinePlaying) return;
  if (playbackLastTimestamp === null) playbackLastTimestamp = timestamp;
  playbackFrameAccumulator += Math.min(timestamp - playbackLastTimestamp, 250);
  playbackLastTimestamp = timestamp;

  const frameDuration = 1000 / FPS;
  const elapsedFrames = Math.floor(playbackFrameAccumulator / frameDuration);
  if (elapsedFrames > 0) {
    playbackFrameAccumulator -= elapsedFrames * frameDuration;
    const nextFrame = currentFrame() + elapsedFrames;
    setFrame(nextFrame > maxFrame() ? 1 : nextFrame);
  }
  playbackAnimationId = requestAnimationFrame(advanceTimelinePlayback);
}

function pauseTimelinePlayback() {
  timelinePlaying = false;
  if (playbackAnimationId !== null) cancelAnimationFrame(playbackAnimationId);
  playbackAnimationId = null;
  playbackLastTimestamp = null;
  playbackFrameAccumulator = 0;
  updatePlaybackControls();
}

function toggleTimelinePlayback() {
  if (timelinePlaying) {
    pauseTimelinePlayback();
    return;
  }
  if (currentFrame() >= maxFrame()) setFrame(1);
  timelinePlaying = true;
  playbackLastTimestamp = null;
  playbackFrameAccumulator = 0;
  updatePlaybackControls();
  playbackAnimationId = requestAnimationFrame(advanceTimelinePlayback);
}

function stopTimelinePlayback() {
  pauseTimelinePlayback();
  setFrame(1);
}

function timelinePlayheadLeft(frame) {
  return LABEL_WIDTH + (frame - 1) * PIXELS_PER_FRAME - 7;
}

function normalizePoint(point) {
  const bounds = rink.getBoundingClientRect();
  return [
    Math.max(0, Math.min(1, (point.clientX - bounds.left) / bounds.width)),
    Math.max(0, Math.min(1, 1 - (point.clientY - bounds.top) / bounds.height)),
  ];
}

function canvasPoint(point) {
  return [point[0] * RINK_W, (1 - point[1]) * RINK_H];
}

function getPlayer(playerId) {
  return exercise.players.find((player) => player.id === playerId);
}

function playerColor(player) {
  if (player.team === "C") return "#25282c";
  if (player.team === "R") return "#c43232";
  if (player.team === "Y") return "#e0b400";
  return "#2463ae";
}

function playerMarkerLabel(player) {
  if (player.role === "coach") return "C";
  if (player.numbered === false || player.number === undefined) return player.id;
  return `${player.team}${player.number}`;
}

function playerStartPosition(player, frame) {
  const keyframes = [...(player.keyframes || [])].sort((a, b) => a.frame - b.frame);
  if (!keyframes.length) return { position: [player.x, player.y], frame: 1 };
  const before = [...keyframes].reverse().find((keyframe) => keyframe.frame <= frame);
  const after = keyframes.find((keyframe) => keyframe.frame > frame);
  if (!before) return { position: [keyframes[0].x, keyframes[0].y], frame: keyframes[0].frame };
  if (!after) return { position: [before.x, before.y], frame: before.frame };
  const fraction = (frame - before.frame) / (after.frame - before.frame);
  return {
    position: [
      before.x + (after.x - before.x) * fraction,
      before.y + (after.y - before.y) * fraction,
    ],
    frame: before.frame,
  };
}

function pointOnPath(points, fraction) {
  const lengths = [];
  let total = 0;
  for (let index = 1; index < points.length; index += 1) {
    const dx = (points[index][0] - points[index - 1][0]) * RINK_WIDTH_M;
    const dy = (points[index][1] - points[index - 1][1]) * RINK_HEIGHT_M;
    const length = Math.hypot(dx, dy);
    lengths.push(length);
    total += length;
  }
  if (!total) return points[points.length - 1].slice();
  let remaining = Math.max(0, Math.min(1, fraction)) * total;
  for (let index = 0; index < lengths.length; index += 1) {
    const segmentLength = lengths[index];
    if (remaining <= segmentLength || index === lengths.length - 1) {
      const factor = segmentLength ? remaining / segmentLength : 1;
      return [
        points[index][0] + (points[index + 1][0] - points[index][0]) * factor,
        points[index][1] + (points[index + 1][1] - points[index][1]) * factor,
      ];
    }
    remaining -= segmentLength;
  }
  return points[points.length - 1].slice();
}

function dribblePath(points, amplitude = 0.12, wavelength = 0.85) {
  if (points.length < 2) return points.map((point) => point.slice());
  const metricPoints = points.map((point) => [
    point[0] * RINK_WIDTH_M,
    point[1] * RINK_HEIGHT_M,
  ]);
  const segments = [];
  let totalLength = 0;
  for (let index = 1; index < metricPoints.length; index += 1) {
    const start = metricPoints[index - 1];
    const end = metricPoints[index];
    const dx = end[0] - start[0];
    const dy = end[1] - start[1];
    const length = Math.hypot(dx, dy);
    if (!length) continue;
    segments.push({ start, end, length, startDistance: totalLength });
    totalLength += length;
  }
  if (!segments.length) return points.map((point) => point.slice());

  const straightTail = Math.min(1.6, totalLength);
  const sampleCount = Math.max(2, Math.floor(totalLength * 12 / wavelength) + 1);
  const zigzag = [];
  let segmentIndex = 0;
  for (let sample = 0; sample <= sampleCount; sample += 1) {
    const distance = totalLength * sample / sampleCount;
    while (
      segmentIndex < segments.length - 1
      && distance > segments[segmentIndex].startDistance + segments[segmentIndex].length
    ) {
      segmentIndex += 1;
    }
    const segment = segments[segmentIndex];
    const factor = Math.max(0, Math.min(
      1,
      (distance - segment.startDistance) / segment.length,
    ));
    const dx = (segment.end[0] - segment.start[0]) / segment.length;
    const dy = (segment.end[1] - segment.start[1]) / segment.length;
    const tailFactor = Math.min(1, Math.max(0, (totalLength - distance) / straightTail));
    let offset = amplitude * Math.sin(2 * Math.PI * distance / wavelength) * tailFactor;
    if (sample === sampleCount - 1) offset = 0;
    zigzag.push([
      (segment.start[0] + (segment.end[0] - segment.start[0]) * factor - dy * offset)
        / RINK_WIDTH_M,
      (segment.start[1] + (segment.end[1] - segment.start[1]) * factor + dx * offset)
        / RINK_HEIGHT_M,
    ]);
  }
  zigzag[0] = points[0].slice();
  zigzag[zigzag.length - 1] = points[points.length - 1].slice();
  return zigzag;
}

function resampleMovementPoints(points) {
  if (points.length <= MAX_MOVEMENT_POINTS) return points;
  const segments = [];
  let totalLength = 0;
  for (let index = 1; index < points.length; index += 1) {
    const start = points[index - 1];
    const end = points[index];
    const length = Math.hypot(
      (end[0] - start[0]) * RINK_WIDTH_M,
      (end[1] - start[1]) * RINK_HEIGHT_M,
    );
    if (!length) continue;
    segments.push({ start, end, length });
    totalLength += length;
  }
  if (!totalLength) return [points[0].slice(), points[points.length - 1].slice()];

  const result = [points[0].slice()];
  let segmentIndex = 0;
  let traversed = 0;
  for (let index = 1; index < MAX_MOVEMENT_POINTS - 1; index += 1) {
    const target = totalLength * index / (MAX_MOVEMENT_POINTS - 1);
    while (
      segmentIndex < segments.length - 1
      && traversed + segments[segmentIndex].length < target
    ) {
      traversed += segments[segmentIndex].length;
      segmentIndex += 1;
    }
    const segment = segments[segmentIndex];
    const fraction = (target - traversed) / segment.length;
    result.push([
      segment.start[0] + (segment.end[0] - segment.start[0]) * fraction,
      segment.start[1] + (segment.end[1] - segment.start[1]) * fraction,
    ]);
  }
  result.push(points[points.length - 1].slice());
  return result;
}

function simplifyMovementPoints(points) {
  if (points.length <= 2) return points.map((point) => point.slice());
  const keep = new Uint8Array(points.length);
  const ranges = [[0, points.length - 1]];
  keep[0] = 1;
  keep[points.length - 1] = 1;

  while (ranges.length) {
    const [firstIndex, lastIndex] = ranges.pop();
    const start = points[firstIndex];
    const end = points[lastIndex];
    const dx = (end[0] - start[0]) * RINK_WIDTH_M;
    const dy = (end[1] - start[1]) * RINK_HEIGHT_M;
    const lengthSquared = dx * dx + dy * dy;
    let greatestDistance = 0;
    let splitIndex = -1;

    for (let index = firstIndex + 1; index < lastIndex; index += 1) {
      const px = (points[index][0] - start[0]) * RINK_WIDTH_M;
      const py = (points[index][1] - start[1]) * RINK_HEIGHT_M;
      const factor = lengthSquared
        ? Math.max(0, Math.min(1, (px * dx + py * dy) / lengthSquared))
        : 0;
      const distance = Math.hypot(px - factor * dx, py - factor * dy);
      if (distance > greatestDistance) {
        greatestDistance = distance;
        splitIndex = index;
      }
    }

    if (greatestDistance > MOVEMENT_SIMPLIFY_TOLERANCE_M) {
      keep[splitIndex] = 1;
      ranges.push([firstIndex, splitIndex], [splitIndex, lastIndex]);
    }
  }

  return points.filter((_point, index) => keep[index]).map((point) => point.slice());
}

function smoothMovementPoints(points) {
  let smoothed = simplifyMovementPoints(points);
  for (let pass = 0; pass < 8 && smoothed.length > 2; pass += 1) {
    const next = [smoothed[0]];
    for (let index = 0; index < smoothed.length - 1; index += 1) {
      const start = smoothed[index];
      const end = smoothed[index + 1];
      next.push([
        start[0] * 0.75 + end[0] * 0.25,
        start[1] * 0.75 + end[1] * 0.25,
      ]);
      next.push([
        start[0] * 0.25 + end[0] * 0.75,
        start[1] * 0.25 + end[1] * 0.75,
      ]);
    }
    next.push(smoothed[smoothed.length - 1]);
    smoothed = resampleMovementPoints(next);
  }
  return smoothed;
}

function drawSmoothPath(points) {
  if (points.length < 2) return;
  if (points.length === 2) {
    context.moveTo(points[0][0], points[0][1]);
    context.lineTo(points[1][0], points[1][1]);
    return;
  }
  const first = points[0];
  const last = points[points.length - 1];
  const controls = [first, first, first, ...points.slice(1, -1), last, last, last];
  context.moveTo(first[0], first[1]);
  for (let index = 0; index < controls.length - 3; index += 1) {
    const p1 = controls[index + 1];
    const p2 = controls[index + 2];
    const p3 = controls[index + 3];
    const control1 = [
      (4 * p1[0] + 2 * p2[0]) / 6,
      (4 * p1[1] + 2 * p2[1]) / 6,
    ];
    const control2 = [
      (2 * p1[0] + 4 * p2[0]) / 6,
      (2 * p1[1] + 4 * p2[1]) / 6,
    ];
    const end = [
      (p1[0] + 4 * p2[0] + p3[0]) / 6,
      (p1[1] + 4 * p2[1] + p3[1]) / 6,
    ];
    context.bezierCurveTo(...control1, ...control2, ...end);
  }
}

function ballTravelEndFrame(move) {
  const duration = Math.max(1, move.end_frame - move.start_frame);
  if (move.type === "PASS") return move.start_frame + duration;
  return move.start_frame + Math.max(1, Math.round(duration / 2));
}

function passPointsAtArrival(move) {
  const points = (move.points || []).map((point) => point.slice());
  if (move.type !== "PASS" || !move.receiver || !points.length) return points;

  const passer = getPlayer(move.player);
  const receiver = getPlayer(move.receiver);
  if (!passer || !receiver) return points;
  const travelEnd = ballTravelEndFrame(move);
  points[0] = playerPosition(passer, move.start_frame);
  points[points.length - 1] = playerPosition(receiver, travelEnd);
  return points;
}

function isStartAtPlayheadEnabled() {
  return document.querySelector("#startMovementAtPlayhead").getAttribute("aria-pressed") === "true";
}

function movementStartFrame(playerId) {
  if (isStartAtPlayheadEnabled()) return currentFrame();
  return nextMovementStartFrame(playerId);
}

function nextBallId(balls) {
  const nextNumber = Math.max(0, ...balls.map((ball) => {
    const match = /^Ball(\d+)$/.exec(ball.id);
    return match ? Number(match[1]) : 0;
  })) + 1;
  return `Ball${nextNumber}`;
}

function resolveBallState(frame, initialBalls, inferMissing = false) {
  const balls = initialBalls.map((ball) => ({ ...ball }));
  const owners = new Map(balls.map((ball, index) => [ball.id, {
    player: ball.player,
    acquired: Number(ball.start_frame) || 1,
    index,
  }]));
  const pendingTransfers = [];
  const assignments = new Map();
  let transferIndex = 0;
  const moves = [...exercise.movements].sort(
    (first, second) => first.start_frame - second.start_frame || first.order - second.order,
  );

  for (const move of moves) {
    const start = Number(move.start_frame);
    pendingTransfers.sort((first, second) => first.frame - second.frame || first.order - second.order);
    while (pendingTransfers.length && pendingTransfers[0].frame <= start) {
      const transfer = pendingTransfers.shift();
      owners.set(transfer.ballId, {
        player: transfer.receiver,
        acquired: transfer.frame,
        index: transfer.order,
      });
    }
    if (start > frame) break;
    if (!BALL_MOVE_TYPES.includes(move.type)) continue;

    const ownerPlayer = move.type === "STEAL" ? move.target_player : move.player;
    let candidates = [...owners.entries()]
      .filter(([, state]) => state.player === ownerPlayer && state.acquired <= start)
      .map(([ballId, state]) => ({ ballId, ...state }))
      .sort((first, second) => first.acquired - second.acquired
        || first.index - second.index
        || String(first.ballId).localeCompare(String(second.ballId)));

    if (!candidates.length) {
      const incomingIndex = pendingTransfers.findIndex(
        (transfer) => transfer.receiver === ownerPlayer,
      );
      if (incomingIndex !== -1) {
        const transfer = pendingTransfers.splice(incomingIndex, 1)[0];
        owners.set(transfer.ballId, {
          player: transfer.receiver,
          acquired: start,
          index: transfer.order,
        });
        candidates = [{ ballId: transfer.ballId, acquired: start, index: transfer.order }];
      } else if (inferMissing) {
        const ball = { id: nextBallId(balls), player: ownerPlayer, start_frame: start };
        balls.push(ball);
        owners.set(ball.id, { player: ownerPlayer, acquired: start, index: owners.size });
        candidates = [{ ballId: ball.id, acquired: start, index: owners.size - 1 }];
      }
    }
    if (!candidates.length) continue;

    const ballId = candidates[candidates.length - 1].ballId;
    assignments.set(move.order, ballId);
    if (move.type === "PASS" && move.receiver) {
      transferIndex += 1;
      pendingTransfers.push({
        frame: ballTravelEndFrame(move),
        order: move.order * 10000 + transferIndex,
        ballId,
        receiver: move.receiver,
      });
    } else if (move.type === "STEAL") {
      transferIndex += 1;
      pendingTransfers.push({
        frame: move.end_frame,
        order: move.order * 10000 + transferIndex,
        ballId,
        receiver: move.player,
      });
    } else if (move.type === "SHOT") {
      owners.get(ballId).player = null;
    }
  }

  pendingTransfers.sort((first, second) => first.frame - second.frame || first.order - second.order);
  while (pendingTransfers.length && pendingTransfers[0].frame <= frame) {
    const transfer = pendingTransfers.shift();
    owners.set(transfer.ballId, {
      player: transfer.receiver,
      acquired: transfer.frame,
      index: transfer.order,
    });
  }
  return { balls, owners, assignments };
}

function exerciseBalls() {
  return exercise.balls === null
    ? resolveBallState(Number.POSITIVE_INFINITY, [], true).balls
    : exercise.balls;
}

function playerHasBallAtFrame(playerId, frame, balls = exerciseBalls()) {
  const state = resolveBallState(frame, balls);
  const owners = new Map(
    balls
      .filter((ball) => frame >= (Number(ball.start_frame) || 1))
      .map((ball) => [ball.id, ball.player]),
  );
  const moves = [...exercise.movements].sort(
    (first, second) => first.start_frame - second.start_frame || first.order - second.order,
  );
  for (const move of moves) {
    if (move.start_frame > frame) break;
    const ballId = state.assignments.get(move.order);
    if (!ballId) continue;
    if (move.type === "PASS") {
      owners.set(ballId, frame > ballTravelEndFrame(move) ? move.receiver : null);
    } else if (move.type === "SHOT") {
      owners.set(ballId, null);
    } else if (move.type === "DRIBBLE" && frame <= move.end_frame) {
      owners.set(ballId, move.player);
    } else if (move.type === "STEAL" && frame >= move.end_frame) {
      owners.set(ballId, move.player);
    }
  }
  return [...owners.values()].includes(playerId);
}

function canStartBallMovement(playerId, movementType, frame) {
  const action = BALL_REQUIRED_MOVEMENTS[movementType];
  if (!action || playerHasBallAtFrame(playerId, frame)) return true;
  setHint(
    `Varning: ${playerId} saknar bollen vid bildruta ${frame}. `
    + `Tilldela boll innan du kan ${action}.`,
  );
  return false;
}

function appendDrawingPoint(point) {
  const previous = drawingPoints[drawingPoints.length - 1];
  if (previous && Math.hypot(
    (point[0] - previous[0]) * RINK_W,
    (point[1] - previous[1]) * RINK_H,
  ) < 8) return;
  drawingPoints.push(point);
}

function playerPosition(player, frame = currentFrame()) {
  const initial = playerStartPosition(player, frame);
  let position = initial.position;
  const moves = exercise.movements
    .filter((move) => move.player === player.id)
    .sort((a, b) => a.start_frame - b.start_frame || a.order - b.order);
  for (const move of moves) {
    if (move.start_frame < initial.frame) continue;
    if (frame < move.start_frame) break;
    if (move.type === "RUN" || move.type === "BACKRUN" || move.type === "DRIBBLE") {
      if (frame < move.end_frame) {
        return pointOnPath(
          move.points,
          (frame - move.start_frame) / (move.end_frame - move.start_frame),
        );
      }
      position = move.points[move.points.length - 1].slice();
    }
  }
  return position;
}

function pathDirectionDegrees(points, fraction) {
  if (!Array.isArray(points) || points.length < 2) return null;
  const segments = [];
  let totalLength = 0;
  for (let index = 1; index < points.length; index += 1) {
    const dx = points[index][0] - points[index - 1][0];
    const dy = points[index][1] - points[index - 1][1];
    const length = Math.hypot(dx, dy);
    if (!length) continue;
    segments.push({ dx, dy, length });
    totalLength += length;
  }
  if (!totalLength) return null;

  let distance = Math.max(0, Math.min(1, fraction)) * totalLength;
  for (const segment of segments) {
    if (distance <= segment.length) {
      return Math.atan2(segment.dy, segment.dx) * 180 / Math.PI;
    }
    distance -= segment.length;
  }
  const last = segments[segments.length - 1];
  return Math.atan2(last.dy, last.dx) * 180 / Math.PI;
}

function playerFacingDegrees(player, frame = currentFrame()) {
  let facing = Number(player.facing_degrees) || 0;
  const moves = exercise.movements
    .filter((move) => move.player === player.id)
    .sort((first, second) => first.start_frame - second.start_frame || first.order - second.order);

  for (const move of moves) {
    if (frame < move.start_frame) continue;
    const duration = Math.max(1, move.end_frame - move.start_frame);
    const factor = Math.min(1, (frame - move.start_frame) / duration);
    if (move.type === "ROTATE") {
      const start = Number(move.start_facing_degrees);
      const delta = Number(move.rotation_delta_degrees);
      if (Number.isFinite(start) && Number.isFinite(delta)) {
        facing = ((start + delta * factor) % 360 + 360) % 360;
      }
      continue;
    }
    if (!["RUN", "BACKRUN", "DRIBBLE", "STEAL"].includes(move.type)) continue;
    const direction = pathDirectionDegrees(move.points, factor);
    if (direction !== null) {
      facing = move.type === "BACKRUN" ? (direction + 180) % 360 : direction;
    }
  }
  return facing;
}

function nextMovementStartFrame(playerId) {
  return exercise.movements
    .filter((move) => move.player === playerId)
    .reduce((frame, move) => Math.max(frame, move.end_frame || 1), currentFrame());
}

function maxFrame() {
  return Math.max(
    250,
    ...exercise.movements.map((move) => move.end_frame || 1),
    ...(exercise.balls || []).map((ball) => ball.start_frame || 1),
    ...exercise.video_text_overlays.map((overlay) => overlay.end_frame || 1),
  );
}

function drawFallbackRink() {
  context.fillStyle = "#fff";
  context.fillRect(0, 0, RINK_W, RINK_H);
  context.lineWidth = 3;
  context.strokeStyle = "#253c58";
  context.beginPath();
  context.moveTo(44, 3);
  context.lineTo(RINK_W - 44, 3);
  context.quadraticCurveTo(RINK_W - 3, 3, RINK_W - 3, 44);
  context.lineTo(RINK_W - 3, RINK_H - 44);
  context.quadraticCurveTo(RINK_W - 3, RINK_H - 3, RINK_W - 44, RINK_H - 3);
  context.lineTo(44, RINK_H - 3);
  context.quadraticCurveTo(3, RINK_H - 3, 3, RINK_H - 44);
  context.lineTo(3, 44);
  context.quadraticCurveTo(3, 3, 44, 3);
  context.stroke();

  context.lineWidth = 2;
  context.strokeStyle = "#d29ba5";
  context.beginPath();
  context.moveTo(RINK_W / 2, 4);
  context.lineTo(RINK_W / 2, RINK_H - 4);
  context.moveTo(100, 4);
  context.lineTo(100, RINK_H - 4);
  context.moveTo(RINK_W - 100, 4);
  context.lineTo(RINK_W - 100, RINK_H - 4);
  context.stroke();
  context.beginPath();
  context.arc(RINK_W / 2, RINK_H / 2, 68, 0, Math.PI * 2);
  context.arc(205, 145, 62, 0, Math.PI * 2);
  context.arc(205, RINK_H - 145, 62, 0, Math.PI * 2);
  context.arc(RINK_W - 205, 145, 62, 0, Math.PI * 2);
  context.arc(RINK_W - 205, RINK_H - 145, 62, 0, Math.PI * 2);
  context.stroke();
}

function goalDimensions(sizeScale = 1) {
  const scale = Math.min(RINK_W / 700, RINK_H / 350);
  const depth = Math.max(
    10 * scale,
    RINK_W * 1.15 * 0.5 / RINK_WIDTH_M,
  ) * sizeScale;
  const height = Math.max(
    28 * scale,
    RINK_H * 1.6 / RINK_HEIGHT_M,
  ) * sizeScale;
  return { scale, depth, height };
}

function goalPosition(side) {
  return exercise.goal_positions?.[side]
    || (side === "left" ? [0.1, 0.5] : [0.9, 0.5]);
}

function goalBaseFacing(side) {
  return side === "left" ? 0 : 180;
}

function goalFacing(side) {
  return goalBaseFacing(side) + (exercise.goal_rotations?.[side] || 0);
}

function clampGoalPosition(point, sizeScale = 1, facingDegrees = 0) {
  const { depth, height } = goalDimensions(sizeScale);
  const angle = facingDegrees * Math.PI / 180;
  const halfWidth = (
    Math.abs(Math.cos(angle)) * depth + Math.abs(Math.sin(angle)) * height
  ) / 2;
  const halfHeight = (
    Math.abs(Math.sin(angle)) * depth + Math.abs(Math.cos(angle)) * height
  ) / 2;
  return [
    Math.max(halfWidth / RINK_W, Math.min(1 - halfWidth / RINK_W, point[0])),
    Math.max(halfHeight / RINK_H, Math.min(1 - halfHeight / RINK_H, point[1])),
  ];
}

function coneLinePositions(start, pointer, spanFraction, count) {
  const dx = (pointer[0] - start[0]) * RINK_WIDTH_M;
  const dy = (pointer[1] - start[1]) * RINK_HEIGHT_M;
  if (Math.max(Math.abs(dx), Math.abs(dy)) < 0.1) return [];

  const horizontal = Math.abs(dx) >= Math.abs(dy);
  const axisDelta = horizontal ? dx : dy;
  const direction = axisDelta > 0 ? 1 : -1;
  const axisSize = horizontal ? RINK_W : RINK_H;
  const perpendicularSize = horizontal ? RINK_H : RINK_W;
  const coneInset = 24;
  const axisInset = coneInset / axisSize;
  const axisMin = axisInset;
  const axisMax = 1 - axisInset;
  const axisSpan = (axisMax - axisMin) * spanFraction;
  let axisStart = horizontal ? start[0] : start[1];
  if (direction > 0) {
    axisStart = Math.max(axisMin, Math.min(axisMax - axisSpan, axisStart));
  } else {
    axisStart = Math.max(axisMin + axisSpan, Math.min(axisMax, axisStart));
  }
  const axisEnd = axisStart + direction * axisSpan;
  const perpendicularInset = coneInset / perpendicularSize;
  const perpendicular = Math.max(
    perpendicularInset,
    Math.min(1 - perpendicularInset, horizontal ? start[1] : start[0]),
  );
  return Array.from({ length: count }, (_value, index) => {
    const fraction = count > 1 ? index / (count - 1) : 0.5;
    const axisPosition = axisStart + (axisEnd - axisStart) * fraction;
    return horizontal
      ? [axisPosition, perpendicular]
      : [perpendicular, axisPosition];
  });
}

function drawGoalAt(
  position,
  openingSide,
  sizeScale = 1,
  selected = false,
  facingDegrees = 0,
) {
  const [x, y] = canvasPoint(position);
  const { scale, depth, height } = goalDimensions(sizeScale);
  context.save();
  context.translate(x, y);
  context.rotate(-facingDegrees * Math.PI / 180);
  const x1 = -depth / 2;
  const x2 = depth / 2;
  const y1 = -height / 2;
  const y2 = height / 2;
  const openingX = openingSide === "right" ? x2 : x1;
  const frameWidth = Math.max(1.2, 2.6 * scale * sizeScale);
  const netInset = frameWidth / 2;
  context.fillStyle = "#263c53";
  context.fillRect(x1, y1, depth, height);

  context.save();
  context.beginPath();
  context.rect(
    x1 + netInset,
    y1 + netInset,
    depth - frameWidth,
    height - frameWidth,
  );
  context.clip();
  context.strokeStyle = "rgba(211, 222, 231, 0.82)";
  context.lineWidth = Math.max(0.55, scale * 0.7 * sizeScale);
  for (let index = 1; index < 14; index += 1) {
    const netX = x1 + depth * index / 14;
    context.beginPath();
    context.moveTo(netX, y1);
    context.lineTo(netX, y2);
    context.stroke();
  }
  for (let index = 1; index < 22; index += 1) {
    const netY = y1 + height * index / 22;
    context.beginPath();
    context.moveTo(x1, netY);
    context.lineTo(x2, netY);
    context.stroke();
  }
  context.restore();

  context.save();
  context.lineCap = "round";
  context.lineJoin = "round";
  context.strokeStyle = selected ? "#e5aa28" : "#d9dce0";
  context.lineWidth = selected ? frameWidth + 2 : frameWidth;
  context.strokeRect(x1, y1, depth, height);
  context.strokeStyle = "#cf302a";
  context.beginPath();
  context.moveTo(openingX, y1);
  context.lineTo(openingX, y2);
  context.stroke();
  const postRadius = frameWidth * 0.8;
  for (const postY of [y1, y2]) {
    context.beginPath();
    context.arc(openingX, postY, postRadius, 0, Math.PI * 2);
    context.fillStyle = "#cf302a";
    context.fill();
    context.strokeStyle = "#f2f1ed";
    context.lineWidth = Math.max(0.8, scale * sizeScale);
    context.stroke();
  }
  context.restore();
  context.restore();
}

function drawGoal(side) {
  const position = goalPosition(side);
  const selected = selectedCanvasObject?.kind === "goal"
    && selectedCanvasObject.side === side;
  drawGoalAt(
    position,
    side === "left" ? "right" : "left",
    1,
    selected,
    exercise.goal_rotations?.[side] || 0,
  );
  if (selected) {
    const [x, y] = canvasPoint(position);
    const { depth, height } = goalDimensions();
    const start = Math.max(depth, height) / 2 + 5;
    drawOrientationArrow(x, y, goalFacing(side), start, start + 18, true);
  }
}

function drawSmallGoal(item, selected = false) {
  drawGoalAt([item.x, item.y], "right", 0.5, selected, item.facing_degrees || 0);
}

function drawCustomGoals() {
  for (const goal of exercise.custom_goals || []) {
    const selected = selectedCanvasObject?.kind === "custom_goal"
      && selectedCanvasObject.item === goal;
    drawGoalAt(
      [goal.x, goal.y],
      "right",
      1,
      selected,
      goal.facing_degrees || 0,
    );
    if (selected) {
      const [x, y] = canvasPoint([goal.x, goal.y]);
      const { depth, height } = goalDimensions();
      const start = Math.max(depth, height) / 2 + 5;
      drawOrientationArrow(
        x,
        y,
        goal.facing_degrees || 0,
        start,
        start + 18,
        true,
      );
    }
  }
}

function visibleGoalSides() {
  const placement = exercise.goal_placement || "both";
  return placement === "both" ? ["left", "right"]
    : placement === "left" || placement === "right" ? [placement] : [];
}

function drawGoals() {
  visibleGoalSides().forEach(drawGoal);
  drawCustomGoals();
}

function drawEquipment() {
  for (const item of exercise.equipment) {
    const [x, y] = canvasPoint([item.x, item.y]);
    const selected = selectedCanvasObject?.item === item;
    if (selected) {
      context.beginPath();
      context.arc(x, y, 14, 0, Math.PI * 2);
      context.strokeStyle = "#e5aa28";
      context.lineWidth = 2;
      context.stroke();
    }
    if (item.type === "CONE") {
      context.save();
      context.translate(x, y);
      context.rotate(-(item.facing_degrees || 0) * Math.PI / 180);
      context.beginPath();
      context.moveTo(0, -10);
      context.lineTo(9, 8);
      context.lineTo(-9, 8);
      context.closePath();
      context.fillStyle = "#ed782e";
      context.fill();
      context.strokeStyle = "#fff";
      context.lineWidth = 1.5;
      context.stroke();
      context.restore();
    } else if (item.type === "BALL") {
      drawFloorballBall(x, y, 7);
    } else if (item.type === "BALL_PILE") {
      for (const [offsetX, offsetY] of [[-5, 3], [5, 3], [0, -5]]) {
        drawFloorballBall(x + offsetX, y + offsetY, 4);
      }
    } else if (item.type === "SMALL_GOAL") {
      drawSmallGoal(item, selected);
    }
    if (selected && (item.type === "CONE" || item.type === "SMALL_GOAL")) {
      const { depth, height } = goalDimensions(item.type === "SMALL_GOAL" ? 0.5 : 1);
      const start = item.type === "CONE" ? 12 : Math.max(depth, height) / 2 + 5;
      drawOrientationArrow(
        x,
        y,
        item.facing_degrees || 0,
        start,
        start + 18,
        true,
      );
    }
  }
}

function drawConeLinePreview() {
  if (!coneLinePlacement) return;
  const positions = coneLinePositions(
    coneLinePlacement.start,
    coneLinePlacement.current,
    coneLinePlacement.spanFraction,
    coneLinePlacement.count,
  );
  if (!positions.length) return;

  const [startX, startY] = canvasPoint(positions[0]);
  const [endX, endY] = canvasPoint(positions[positions.length - 1]);
  context.save();
  context.beginPath();
  context.moveTo(startX, startY);
  context.lineTo(endX, endY);
  context.strokeStyle = "#fff";
  context.lineWidth = 2;
  context.setLineDash([6, 5]);
  context.stroke();
  context.setLineDash([]);
  for (const position of positions) {
    const [x, y] = canvasPoint(position);
    context.beginPath();
    context.moveTo(x, y - 7);
    context.lineTo(x - 6, y + 5);
    context.lineTo(x + 6, y + 5);
    context.closePath();
    context.fillStyle = "#ed782e";
    context.fill();
    context.strokeStyle = "#fff";
    context.lineWidth = 1.5;
    context.stroke();
  }
  context.restore();
}

function drawFloorballBall(x, y, radius = 6) {
  const scale = radius / 6;
  context.beginPath();
  context.arc(x, y, radius, 0, Math.PI * 2);
  context.fillStyle = "#f0529c";
  context.fill();
  context.strokeStyle = "#81264f";
  context.lineWidth = Math.max(1, scale);
  context.stroke();
  for (const [offsetX, offsetY] of [[-2, -2], [2, -1], [-1, 2], [3, 2]]) {
    context.beginPath();
    context.arc(
      x + offsetX * scale,
      y + offsetY * scale,
      Math.max(0.7, scale),
      0,
      Math.PI * 2,
    );
    context.fillStyle = "#81264f";
    context.fill();
  }
}

function drawAssignedBalls() {
  const frame = currentFrame();
  const balls = exerciseBalls();
  const state = resolveBallState(frame, balls);
  const moves = [...exercise.movements].sort(
    (first, second) => first.start_frame - second.start_frame || first.order - second.order,
  );

  for (const ball of balls) {
    if (frame < (Number(ball.start_frame) || 1)) continue;
    let owner = state.owners.get(ball.id)?.player || null;
    let position = null;
    for (const move of moves) {
      if (move.start_frame > frame || state.assignments.get(move.order) !== ball.id) continue;
      if (move.type === "PASS") {
        const travelEnd = ballTravelEndFrame(move);
        if (frame <= travelEnd) {
          position = pointOnPath(
            passPointsAtArrival(move),
            (frame - move.start_frame) / (travelEnd - move.start_frame),
          );
          owner = null;
        } else {
          owner = move.receiver || null;
        }
      } else if (move.type === "SHOT") {
        const travelEnd = ballTravelEndFrame(move);
        position = frame <= travelEnd
          ? pointOnPath(move.points, (frame - move.start_frame) / (travelEnd - move.start_frame))
          : null;
        owner = null;
      } else if (move.type === "DRIBBLE") {
        if (frame <= move.end_frame) {
          const ballPoint = pointOnPath(
            dribblePath(move.points),
            (frame - move.start_frame) / Math.max(1, move.end_frame - move.start_frame),
          );
          position = [ballPoint[0] + 0.012, ballPoint[1] + 0.012];
        }
        owner = move.player;
      } else if (move.type === "STEAL") {
        if (frame < move.end_frame) {
          const source = getPlayer(move.target_player);
          const thief = getPlayer(move.player);
          if (source && thief) {
            const sourcePoint = playerPosition(source, move.start_frame);
            const thiefPoint = playerPosition(thief, frame);
            const fraction = Math.max(0, Math.min(
              1,
              (frame - move.start_frame) / Math.max(1, move.end_frame - move.start_frame),
            ));
            position = [
              sourcePoint[0] + (thiefPoint[0] - sourcePoint[0]) * fraction + 0.012,
              sourcePoint[1] + (thiefPoint[1] - sourcePoint[1]) * fraction + 0.012,
            ];
          }
          owner = null;
        } else {
          owner = move.player;
        }
      }
    }

    if (!position && owner) {
      const player = getPlayer(owner);
      if (player) {
        const playerPoint = playerPosition(player, frame);
        position = [playerPoint[0] + 0.012, playerPoint[1] + 0.012];
      }
    }
    if (position) drawFloorballBall(...canvasPoint(position));
  }
}

function drawOrientationArrow(x, y, degrees, startOffset, endOffset, selected) {
  const angle = degrees * Math.PI / 180;
  const start = [x + startOffset * Math.cos(angle), y - startOffset * Math.sin(angle)];
  const end = [x + endOffset * Math.cos(angle), y - endOffset * Math.sin(angle)];
  const direction = Math.atan2(end[1] - start[1], end[0] - start[0]);
  const headLength = 8;
  const headHalfWidth = 4;
  const base = [
    end[0] - headLength * Math.cos(direction),
    end[1] - headLength * Math.sin(direction),
  ];
  const perpendicular = [-Math.sin(direction), Math.cos(direction)];
  const color = selected ? "#e5aa28" : "#253c58";

  context.beginPath();
  context.moveTo(...start);
  context.lineTo(...end);
  context.strokeStyle = "#fff";
  context.lineWidth = 4;
  context.lineCap = "round";
  context.stroke();
  context.beginPath();
  context.moveTo(...start);
  context.lineTo(...end);
  context.strokeStyle = color;
  context.lineWidth = 2;
  context.stroke();
  context.beginPath();
  context.moveTo(...end);
  context.lineTo(
    base[0] + headHalfWidth * perpendicular[0],
    base[1] + headHalfWidth * perpendicular[1],
  );
  context.lineTo(
    base[0] - headHalfWidth * perpendicular[0],
    base[1] - headHalfWidth * perpendicular[1],
  );
  context.closePath();
  context.fillStyle = color;
  context.fill();
  context.strokeStyle = "#fff";
  context.lineWidth = 1;
  context.stroke();
}

function drawGoalkeeperHelmet(x, y, radius, color, selected) {
  context.save();
  context.beginPath();
  context.moveTo(x - radius * 0.72, y - radius * 0.36);
  context.quadraticCurveTo(x - radius * 0.68, y - radius * 0.88, x, y - radius * 0.92);
  context.quadraticCurveTo(x + radius * 0.68, y - radius * 0.88, x + radius * 0.72, y - radius * 0.36);
  context.lineTo(x + radius * 0.67, y + radius * 0.18);
  context.quadraticCurveTo(x + radius * 0.55, y + radius * 0.68, x, y + radius * 0.74);
  context.quadraticCurveTo(x - radius * 0.55, y + radius * 0.68, x - radius * 0.67, y + radius * 0.18);
  context.closePath();
  context.fillStyle = color;
  context.fill();
  context.lineWidth = selected ? 3 : 1.5;
  context.strokeStyle = selected ? "#ffe352" : "#fff";
  context.stroke();
  context.font = "bold 10px Segoe UI, sans-serif";
  context.textAlign = "center";
  context.textBaseline = "middle";
  context.lineWidth = 2;
  context.strokeStyle = "rgba(0,0,0,.45)";
  context.strokeText("GK", x, y + radius * 0.08);
  context.fillStyle = "#fff";
  context.fillText("GK", x, y + radius * 0.08);
  context.restore();
}

function drawRink() {
  context.clearRect(0, 0, RINK_W, RINK_H);
  if (background.complete && background.naturalWidth) {
    context.drawImage(background, 0, 0, RINK_W, RINK_H);
  } else {
    drawFallbackRink();
  }

  drawGoals();

  for (const move of exercise.movements) {
    const movementPoints = move.type === "DRIBBLE"
      ? dribblePath(move.points || [])
      : move.type === "PASS"
        ? passPointsAtArrival(move)
        : move.points || [];
    const points = movementPoints.map(canvasPoint);
    if (points.length < 2) continue;
    const isActive = selectedBlock?.kind === "movement" && selectedBlock.item === move;
    const color = playerColor(getPlayer(move.player) || { team: "B" });
    context.beginPath();
    drawSmoothPath(points);
    context.strokeStyle = color;
    context.lineWidth = isActive ? 4 : 2.5;
    context.lineCap = "round";
    context.lineJoin = "round";
    context.setLineDash(move.type === "PASS" || move.type === "SHOT" ? [8, 6] : []);
    context.stroke();
    context.setLineDash([]);

    const last = points[points.length - 1];
    let previousIndex = points.length - 2;
    while (previousIndex > 0
      && Math.hypot(last[0] - points[previousIndex][0], last[1] - points[previousIndex][1]) < 0.1) {
      previousIndex -= 1;
    }
    const previous = points[previousIndex];
    const angle = Math.atan2(last[1] - previous[1], last[0] - previous[0]);
    const headLength = 16;
    const headHalfAngle = Math.PI / 6;
    context.beginPath();
    context.moveTo(last[0], last[1]);
    context.lineTo(
      last[0] - headLength * Math.cos(angle - headHalfAngle),
      last[1] - headLength * Math.sin(angle - headHalfAngle),
    );
    context.lineTo(
      last[0] - headLength * Math.cos(angle + headHalfAngle),
      last[1] - headLength * Math.sin(angle + headHalfAngle),
    );
    context.closePath();
    context.fillStyle = color;
    context.fill();
  }

  if (drawingPoints.length > 1) {
    context.beginPath();
    const previewPath = smoothMovementPoints(drawingPoints);
    const visiblePreviewPath = activeMovementType === "DRIBBLE"
      ? dribblePath(previewPath)
      : previewPath;
    drawSmoothPath(visiblePreviewPath.map(canvasPoint));
    context.strokeStyle = playerColor(getPlayer(selectedPlayerId) || { team: "B" });
    context.lineWidth = 3;
    context.setLineDash([]);
    context.stroke();
    context.setLineDash([]);
  }

  for (const queue of exercise.queues) {
    const [x, y] = canvasPoint([queue.x, queue.y]);
    const count = queue.player_count === 1 ? 1 : 3;
    for (let index = 0; index < count; index += 1) {
      const offset = count === 1 ? 0 : (index - 1) * 17;
      context.beginPath();
      context.arc(x + offset, y, 11, 0, Math.PI * 2);
      context.fillStyle = queue.team === "R" ? playerColor({ team: "R" }) : playerColor({ team: "B" });
      context.fill();
      context.strokeStyle = "#fff";
      context.lineWidth = 1.5;
      context.stroke();
    }
    if (selectedCanvasObject?.item === queue) {
      context.beginPath();
      context.arc(x, y, 25, 0, Math.PI * 2);
      context.strokeStyle = "#e5aa28";
      context.lineWidth = 2;
      context.stroke();
    }
    drawOrientationArrow(
      x,
      y,
      queue.facing_degrees || 0,
      34,
      50,
      selectedCanvasObject?.item === queue,
    );
  }

  drawEquipment();
  drawConeLinePreview();

  for (const player of exercise.players) {
    const position = playerPosition(player);
    const [x, y] = canvasPoint(position);
    const selected = player.id === selectedPlayerId || selectedCanvasObject?.item === player;
    const color = playerColor(player);
    const isGoalkeeper = player.role === "goalkeeper";
    if (isGoalkeeper) {
      drawGoalkeeperHelmet(x, y, selected ? 18 : 16, color, selected);
    } else {
      context.beginPath();
      context.arc(x, y, selected ? 15 : 13, 0, Math.PI * 2);
      context.fillStyle = color;
      context.fill();
      context.lineWidth = selected ? 3 : 1.5;
      context.strokeStyle = selected ? "#ffe352" : "#fff";
      context.stroke();
    }
    if (!isGoalkeeper) {
      context.fillStyle = player.team === "Y" ? "#20242b" : "#fff";
      context.font = "bold 10px Segoe UI, sans-serif";
      context.textAlign = "center";
      context.textBaseline = "middle";
      context.fillText(playerMarkerLabel(player), x, y);
    }
    drawOrientationArrow(
      x,
      y,
      playerFacingDegrees(player),
      16,
      30,
      selected,
    );
  }

  drawAssignedBalls();
  for (const overlay of exercise.video_text_overlays) {
    if (currentFrame() < overlay.start_frame || currentFrame() >= overlay.end_frame) continue;
    const hasPosition = Number.isFinite(overlay.x) && Number.isFinite(overlay.y);
    const alignRight = !hasPosition && overlay.quadrant?.endsWith("right");
    const alignTop = !hasPosition && overlay.quadrant?.startsWith("top");
    context.font = "bold 20px Segoe UI, sans-serif";
    const lines = overlay.text.split("\n");
    const lineHeight = 24;
    const widths = lines.map((line) => context.measureText(line).width);
    const width = Math.max(0, ...widths);
    const height = lines.length * lineHeight;
    const [positionX, positionY] = hasPosition
      ? canvasPoint([overlay.x, overlay.y])
      : [alignRight ? RINK_W - 24 : 24, alignTop ? 52 : RINK_H - 26];
    const x = hasPosition
      ? Math.min(RINK_W - width / 2 - 8, Math.max(width / 2 + 8, positionX))
      : positionX;
    const y = hasPosition
      ? Math.min(RINK_H - height / 2 - 7, Math.max(height / 2 + 7, positionY))
      : positionY;
    context.textAlign = hasPosition ? "center" : alignRight ? "right" : "left";
    context.textBaseline = hasPosition ? "middle" : alignTop ? "top" : "bottom";
    context.fillStyle = "rgba(12, 18, 24, .78)";
    context.fillRect(
      hasPosition ? x - width / 2 - 8 : alignRight ? x - width - 18 : x - 8,
      hasPosition ? y - height / 2 - 7 : alignTop ? y - 7 : y - height - 7,
      width + 16,
      height + 14,
    );
    context.fillStyle = "#fff";
    lines.forEach((line, index) => {
      const lineY = hasPosition
        ? y + (index - (lines.length - 1) / 2) * lineHeight
        : alignTop ? y + index * lineHeight : y - (lines.length - 1 - index) * lineHeight;
      context.fillText(line, x, lineY);
    });
  }
  updateDeleteButton();
}

function updateReceiverOptions() {
  const sourceSelect = document.querySelector("#passSource");
  const receiverSelect = document.querySelector("#passReceiver");
  const previousSource = sourceSelect.value;
  const previousReceiver = receiverSelect.value || selectedReceiverId || "";
  sourceSelect.replaceChildren(new Option("Välj passare", ""));
  for (const player of exercise.players) {
    sourceSelect.add(new Option(player.id, player.id));
  }
  sourceSelect.value = exercise.players.some(
    (player) => player.id === previousSource,
  ) ? previousSource : "";

  receiverSelect.replaceChildren(new Option("Välj mottagare", ""));
  for (const player of exercise.players) {
    if (player.id !== sourceSelect.value) {
      receiverSelect.add(new Option(player.id, player.id));
    }
  }
  receiverSelect.value = exercise.players.some(
    (player) => player.id === previousReceiver && player.id !== sourceSelect.value,
  ) ? previousReceiver : "";
}

function openPassDialog() {
  previousMovementTypeBeforePassDialog = activeMovementType;
  activeMovementType = "PASS";
  updateMovementButtons();
  const sourceSelect = document.querySelector("#passSource");
  sourceSelect.value = selectedPlayerId || "";
  updateReceiverOptions();
  document.querySelector("#passDialogHint").textContent = "";
  document.querySelector("#passDialog").showModal();
}

function cancelPassSetup() {
  activeMovementType = previousMovementTypeBeforePassDialog;
  updateMovementButtons();
}

function updateBallControls() {
  const actions = document.querySelector("#playerBallActions");
  const playerLabel = document.querySelector("#ballActionPlayerLabel");
  const startButton = document.querySelector("#assignBallFromStart");
  const nowButton = document.querySelector("#assignBallNow");
  const player = getPlayer(selectedPlayerId);
  const eligible = Boolean(player);
  actions.hidden = !eligible;
  startButton.disabled = !eligible || playerHasBallAtFrame(player?.id, 1);
  const currentFrameValue = Math.floor(currentFrame());
  nowButton.disabled = !eligible
    || playerHasBallAtFrame(player?.id, currentFrameValue);
  if (eligible) {
    const label = player.role === "coach" ? "Coach" : player.id;
    playerLabel.textContent = `${label} – boll`;
    startButton.title = `Ge ${player.id} bollen från bildruta 1`;
    nowButton.title = `Ge ${player.id} bollen vid bildruta ${currentFrameValue}`;
  }
}

function assignBallToSelectedPlayer(fromStart) {
  const player = getPlayer(selectedPlayerId);
  if (!player) {
    updateBallControls();
    return;
  }
  const startFrame = fromStart ? 1 : Math.floor(currentFrame());
  const balls = exerciseBalls();
  if (playerHasBallAtFrame(player.id, startFrame, balls)) {
    setHint(`${player.id} har redan boll vid bildruta ${startFrame}.`);
    return;
  }

  const undoSnapshot = captureExerciseSnapshot();
  exercise.balls = balls;
  balls.push({
    id: nextBallId(balls),
    player: player.id,
    start_frame: startFrame,
  });
  commitUndoSnapshot(undoSnapshot);
  updateBallControls();
  drawRink();
  setHint(`Boll tilldelad ${player.id} från bildruta ${startFrame}.`);
}

function addPlayer(team, position, role = "player", requestedNumber = null) {
  if (role === "goalkeeper" && exercise.players.some(
    (player) => player.team === team && player.role === "goalkeeper",
  )) {
    setHint(`Det finns redan en ${team === "R" ? "röd" : "blå"} målvakt. Markera och flytta den befintliga målvakten.`);
    return null;
  }
  const numbers = exercise.players
    .filter((player) => player.team === team
      && (role === "goalkeeper" ? player.role === "goalkeeper"
        : player.role !== "coach" && player.role !== "goalkeeper"))
    .map((player) => {
      const idNumber = String(player.id).match(new RegExp(`^${team}(\\d+)$`))?.[1];
      return Number(player.number) || Number(idNumber) || 0;
    });
  let number = requestedNumber;
  if (number === null && role === "player" && (team === "R" || team === "B")) {
    number = 1;
    while (numbers.includes(number) && number <= 5) number += 1;
    if (number > 5) {
      setHint(`Alla ${team}1–${team}5-spelarplatser används redan.`);
      return null;
    }
  } else if (number === null) {
    number = Math.max(0, ...numbers) + 1;
  } else if (numbers.includes(number)) {
    setHint(`${team}${number} finns redan. Markera den befintliga spelaren på planen.`);
    return null;
  }
  const id = role === "goalkeeper" ? `${team}GK${number}`
    : team === "C" ? `C${number}` : `${team}${number}`;
  if (exercise.players.some((player) => player.id === id)) {
    setHint(`${id} finns redan. Markera den befintliga spelaren på planen.`);
    return null;
  }
  const player = {
    id,
    team,
    number,
    numbered: true,
    x: position[0],
    y: position[1],
    facing_degrees: 0,
    keyframes: [{ frame: 1, x: position[0], y: position[1] }],
  };
  if (role === "goalkeeper") player.role = role;
  else if (team === "C") player.role = "coach";
  const undoSnapshot = captureExerciseSnapshot();
  exercise.players.push(player);
  commitUndoSnapshot(undoSnapshot);
  selectedPlayerId = id;
  selectedCanvasObject = { kind: "player", item: player };
  selectedBlock = null;
  activeTool = "select";
  updateToolButtons();
  updateReceiverOptions();
  updateBallControls();
  drawRink();
  renderTimeline();
  setHint(`${role === "goalkeeper" ? "Målvakt" : team === "C" ? "Tränare" : "Spelare"} ${id} tillagd. Dra för att flytta.`);
  return player;
}

function addEquipment(type, position) {
  const item = {
    type,
    x: position[0],
    y: position[1],
    ...(type === "CONE" || type === "SMALL_GOAL" ? { facing_degrees: 0 } : {}),
  };
  const undoSnapshot = captureExerciseSnapshot();
  exercise.equipment.push(item);
  commitUndoSnapshot(undoSnapshot);
  selectedPlayerId = null;
  selectedCanvasObject = { kind: "equipment", item };
  selectedBlock = null;
  activeTool = "select";
  updateToolButtons();
  updateBallControls();
  drawRink();
  const form = type === "SMALL_GOAL" ? "placerat" : "placerad";
  setHint(`${equipmentName(type)} ${form}. Dra i riktningspilen för att rotera.`);
}

function addCustomGoal(position) {
  const [x, y] = clampGoalPosition(position);
  const goal = { x, y, facing_degrees: 0 };
  const undoSnapshot = captureExerciseSnapshot();
  if (!Array.isArray(exercise.custom_goals)) exercise.custom_goals = [];
  exercise.custom_goals.push(goal);
  commitUndoSnapshot(undoSnapshot);
  selectedPlayerId = null;
  selectedCanvasObject = { kind: "custom_goal", item: goal };
  selectedBlock = null;
  activeTool = "select";
  updateToolButtons();
  updateBallControls();
  drawRink();
  setHint("Extra mål placerat. Dra i riktningspilen för att rotera eller i målet för att flytta.");
}

function equipmentName(type) {
  return {
    BALL: "Boll",
    BALL_PILE: "Bollhög",
    CONE: "Kon",
    SMALL_GOAL: "Småmål",
  }[type] || "Utrustning";
}

function setHint(message) {
  document.querySelector("#canvasHint").textContent = message;
}

function applyColorTheme(theme) {
  const isDark = theme === "dark";
  document.documentElement.dataset.theme = isDark ? "dark" : "light";
  const toggle = document.querySelector("#themeToggle");
  const nextThemeLabel = isDark ? "Ljust läge" : "Mörkt läge";
  toggle.querySelector("span").textContent = nextThemeLabel;
  toggle.setAttribute("aria-label", `Byt till ${nextThemeLabel.toLowerCase()}`);
  toggle.title = `Byt till ${nextThemeLabel.toLowerCase()}`;
}

function initializeColorTheme() {
  let savedTheme = "light";
  try {
    savedTheme = window.localStorage.getItem(THEME_STORAGE_KEY) || "light";
  } catch (error) {
    console.warn("Kunde inte läsa den sparade temainställningen.", error);
  }
  applyColorTheme(savedTheme === "dark" ? "dark" : "light");
}

function updateToolButtons() {
  document.querySelectorAll("[data-tool]").forEach((button) => {
    button.classList.toggle("active", button.dataset.tool === activeTool);
  });
  const names = {
    select: "Markera ett mål eller annat objekt och dra det för att flytta.",
    draw: "Dra direkt från spelaren som ska röra sig. Du kan också markera spelaren först.",
    add_R: "Klicka på planen för att placera nästa röda spelare. Dra vidare för att ange riktning.",
    add_B: "Klicka på planen för att placera nästa blå spelare. Dra vidare för att ange riktning.",
    add_C: "Klicka på planen för att lägga till en tränare.",
    add_GKR: "Klicka på planen för att placera röd målvakt.",
    add_GKB: "Klicka på planen för att placera blå målvakt.",
    add_BALL: "Klicka på planen för att placera en boll.",
    add_BALL_PILE: "Klicka på planen för att placera en bollhög.",
    add_CONE: "Klicka på planen för att placera en kon.",
    coneLine: "Dra från en startpunkt för att placera en rak linje med koner.",
    add_SMALL_GOAL: "Klicka på planen för att placera ett småmål.",
    add_CUSTOM_GOAL: "Klicka på planen för att placera ett extra mål.",
    placeText: "Klicka på planen där texten ska visas.",
  };
  const numberedPlayerTool = /^add_([RB])([1-5])$/.exec(activeTool);
  document.querySelectorAll("[data-tool]").forEach((button) => {
    button.setAttribute("aria-pressed", String(button.dataset.tool === activeTool));
  });
  setHint(numberedPlayerTool
    ? `Klicka på planen för att placera ${numberedPlayerTool[1]}${numberedPlayerTool[2]}.`
    : names[activeTool] || names.select);
  updateRinkCursor();
}

function updateRinkCursor(point) {
  if (point !== undefined) lastRinkPointerPoint = point;
  const isDragging = Boolean(draggingPlayer || draggingObject || rotatingObject);
  const isHoveringObject = activeTool === "select"
    && lastRinkPointerPoint
    && (findFacingHandle(lastRinkPointerPoint) || findCanvasObjectAt(lastRinkPointerPoint));
  rink.dataset.cursor = isDragging
    ? "dragging"
    : isHoveringObject
      ? "object"
      : activeTool === "select"
        ? "select"
        : "tool";
}

function updateMovementButtons() {
  document.querySelectorAll("[data-movement-type]").forEach((button) => {
    const active = button.dataset.movementType === activeMovementType;
    button.classList.toggle("active", active);
    button.setAttribute("aria-pressed", String(active));
  });
}

function findCanvasObjectAt(point) {
  const [x, y] = canvasPoint(point);
  let closest = null;
  let distance = 25;
  for (const player of exercise.players) {
    const [px, py] = canvasPoint(playerPosition(player));
    const candidate = Math.hypot(px - x, py - y);
    if (candidate < distance) {
      distance = candidate;
      closest = { kind: "player", item: player };
    }
  }
  for (const queue of exercise.queues) {
    const [qx, qy] = canvasPoint([queue.x, queue.y]);
    const candidate = Math.hypot(qx - x, qy - y);
    if (candidate < distance) {
      distance = candidate;
      closest = { kind: "queue", item: queue };
    }
  }
  for (const item of exercise.equipment) {
    const [ix, iy] = canvasPoint([item.x, item.y]);
    const candidate = Math.hypot(ix - x, iy - y);
    if (candidate < distance) {
      distance = candidate;
      closest = { kind: "equipment", item };
    }
  }
  for (const side of visibleGoalSides()) {
    const position = goalPosition(side);
    const candidate = distanceToGoal(
      [x, y],
      position,
      exercise.goal_rotations?.[side] || 0,
    );
    if (candidate < distance) {
      distance = candidate;
      closest = { kind: "goal", item: position, side };
    }
  }
  for (const goal of exercise.custom_goals || []) {
    const candidate = distanceToGoal(
      [x, y],
      [goal.x, goal.y],
      goal.facing_degrees || 0,
    );
    if (candidate <= distance) {
      distance = candidate;
      closest = { kind: "custom_goal", item: goal };
    }
  }
  return closest;
}

function distanceToGoal(point, position, facingDegrees, sizeScale = 1) {
  const [goalX, goalY] = canvasPoint(position);
  const angle = facingDegrees * Math.PI / 180;
  const dx = point[0] - goalX;
  const dy = point[1] - goalY;
  const localX = dx * Math.cos(angle) - dy * Math.sin(angle);
  const localY = dx * Math.sin(angle) + dy * Math.cos(angle);
  const { depth, height } = goalDimensions(sizeScale);
  const outsideX = Math.max(0, Math.abs(localX) - depth / 2);
  const outsideY = Math.max(0, Math.abs(localY) - height / 2);
  return Math.hypot(outsideX, outsideY);
}

function distanceToSegment(point, start, end) {
  const dx = end[0] - start[0];
  const dy = end[1] - start[1];
  const lengthSquared = dx * dx + dy * dy;
  const factor = Math.max(0, Math.min(1, (
    (point[0] - start[0]) * dx + (point[1] - start[1]) * dy
  ) / lengthSquared));
  return Math.hypot(
    point[0] - (start[0] + factor * dx),
    point[1] - (start[1] + factor * dy),
  );
}

function findFacingHandle(point) {
  const [x, y] = canvasPoint(point);
  for (const player of [...exercise.players].reverse()) {
    const origin = playerPosition(player);
    const [px, py] = canvasPoint(origin);
    const angle = (player.facing_degrees || 0) * Math.PI / 180;
    const start = [px + 16 * Math.cos(angle), py - 16 * Math.sin(angle)];
    const end = [px + 30 * Math.cos(angle), py - 30 * Math.sin(angle)];
    if (distanceToSegment([x, y], start, end) <= 10) {
      return { kind: "player", item: player, origin };
    }
  }
  for (const queue of [...exercise.queues].reverse()) {
    const origin = [queue.x, queue.y];
    const [qx, qy] = canvasPoint(origin);
    const angle = (queue.facing_degrees || 0) * Math.PI / 180;
    const start = [qx + 34 * Math.cos(angle), qy - 34 * Math.sin(angle)];
    const end = [qx + 50 * Math.cos(angle), qy - 50 * Math.sin(angle)];
    if (distanceToSegment([x, y], start, end) <= 10) {
      return { kind: "queue", item: queue, origin };
    }
  }
  if (selectedCanvasObject?.kind === "goal") {
    const { side } = selectedCanvasObject;
    const origin = goalPosition(side);
    const [gx, gy] = canvasPoint(origin);
    const { depth, height } = goalDimensions();
    const startOffset = Math.max(depth, height) / 2 + 5;
    const angle = goalFacing(side) * Math.PI / 180;
    const start = [
      gx + startOffset * Math.cos(angle),
      gy - startOffset * Math.sin(angle),
    ];
    const end = [
      gx + (startOffset + 18) * Math.cos(angle),
      gy - (startOffset + 18) * Math.sin(angle),
    ];
    if (distanceToSegment([x, y], start, end) <= 10) {
      return { kind: "goal", item: origin, side, origin };
    }
  }
  if (selectedCanvasObject?.kind === "custom_goal") {
    const goal = selectedCanvasObject.item;
    const origin = [goal.x, goal.y];
    const [gx, gy] = canvasPoint(origin);
    const { depth, height } = goalDimensions();
    const startOffset = Math.max(depth, height) / 2 + 5;
    const angle = (goal.facing_degrees || 0) * Math.PI / 180;
    const start = [
      gx + startOffset * Math.cos(angle),
      gy - startOffset * Math.sin(angle),
    ];
    const end = [
      gx + (startOffset + 18) * Math.cos(angle),
      gy - (startOffset + 18) * Math.sin(angle),
    ];
    if (distanceToSegment([x, y], start, end) <= 10) {
      return { kind: "custom_goal", item: goal, origin };
    }
  }
  if (selectedCanvasObject?.kind === "equipment") {
    const item = selectedCanvasObject.item;
    if (item.type === "CONE" || item.type === "SMALL_GOAL") {
      const origin = [item.x, item.y];
      const [ix, iy] = canvasPoint(origin);
      const { depth, height } = goalDimensions(item.type === "SMALL_GOAL" ? 0.5 : 1);
      const startOffset = item.type === "CONE" ? 12 : Math.max(depth, height) / 2 + 5;
      const angle = (item.facing_degrees || 0) * Math.PI / 180;
      const start = [
        ix + startOffset * Math.cos(angle),
        iy - startOffset * Math.sin(angle),
      ];
      const end = [
        ix + (startOffset + 18) * Math.cos(angle),
        iy - (startOffset + 18) * Math.sin(angle),
      ];
      if (distanceToSegment([x, y], start, end) <= 10) {
        return { kind: "equipment", item, origin };
      }
    }
  }
  return null;
}

function setCanvasObjectFacingDegrees(object, degrees) {
  if (object.kind === "goal") {
    if (!exercise.goal_rotations) exercise.goal_rotations = { left: 0, right: 0 };
    exercise.goal_rotations[object.side] = degrees - goalBaseFacing(object.side);
    if (!exercise.goal_positions) {
      exercise.goal_positions = { left: [0.1, 0.5], right: [0.9, 0.5] };
    }
    const [x, y] = clampGoalPosition(
      goalPosition(object.side),
      1,
      degrees,
    );
    exercise.goal_positions[object.side] = [x, y];
    return;
  }
  object.item.facing_degrees = degrees;
  if (object.kind === "custom_goal") {
    [object.item.x, object.item.y] = clampGoalPosition(
      [object.item.x, object.item.y],
      1,
      degrees,
    );
  } else if (object.kind === "equipment" && object.item.type === "SMALL_GOAL") {
    [object.item.x, object.item.y] = clampGoalPosition(
      [object.item.x, object.item.y],
      0.5,
      degrees,
    );
  }
}

function addKeyframe(player, position, frame) {
  const existing = player.keyframes.find((keyframe) => keyframe.frame === frame);
  if (existing) {
    existing.x = position[0];
    existing.y = position[1];
  } else {
    player.keyframes.push({ frame, x: position[0], y: position[1] });
    player.keyframes.sort((a, b) => a.frame - b.frame);
  }
  player.x = position[0];
  player.y = position[1];
}

function movementDurationFrames(points) {
  const length = points.slice(1).reduce((sum, point, index) => {
    return sum + Math.hypot(
      (point[0] - points[index][0]) * RINK_WIDTH_M,
      (point[1] - points[index][1]) * RINK_HEIGHT_M,
    );
  }, 0);
  return Math.max(
    MIN_MOVEMENT_DURATION_FRAMES,
    Math.round((length / DEFAULT_MOVEMENT_SPEED_METERS_PER_SECOND) * FPS),
  );
}

function normalizeLegacyMovementDurations(movements) {
  const movementCounts = new Map();
  for (const move of movements) {
    movementCounts.set(move.player, (movementCounts.get(move.player) || 0) + 1);
  }

  return movements.map((move) => {
    if (
      move.timing_mode
      || movementCounts.get(move.player) !== 1
      || !["RUN", "BACKRUN", "DRIBBLE"].includes(move.type)
      || !Array.isArray(move.points)
      || move.points.length < 2
      || move.end_frame - move.start_frame !== LEGACY_MIN_MOVEMENT_DURATION_FRAMES
    ) return move;

    const duration = movementDurationFrames(move.points);
    if (duration === MIN_MOVEMENT_DURATION_FRAMES) return move;
    return {
      ...move,
      end_frame: move.start_frame + duration,
      timing_mode: "distance",
    };
  });
}

function finishMovement() {
  if (drawingPoints.length < 2) {
    drawingPoints = [];
    return;
  }
  const type = activeMovementType;
  const startAtPlayhead = isStartAtPlayheadEnabled();
  const startFrame = movementStartFrame(selectedPlayerId);
  if (!canStartBallMovement(selectedPlayerId, type, startFrame)) {
    drawingPoints = [];
    drawRink();
    return;
  }
  const receiver = type === "PASS" ? selectedReceiverId : null;
  if (type === "PASS" && receiver === selectedPlayerId) {
    setHint("Passaren och mottagaren måste vara olika spelare.");
    drawingPoints = [];
    drawRink();
    return;
  }
  const points = type === "PASS" && !receiver
    ? [drawingPoints[0], drawingPoints[drawingPoints.length - 1]]
    : smoothMovementPoints(drawingPoints);
  const order = Math.max(0, ...exercise.movements.map((move) => move.order || 0)) + 1;
  const frames = movementDurationFrames(points);
  const move = {
    order,
    type,
    path_style: type === "PASS" ? "STRAIGHT" : "SMOOTH",
    player: selectedPlayerId,
    receiver,
    speed: 1,
    timing_mode: "distance",
    start_frame: startFrame,
    end_frame: startFrame + frames,
    points,
    ...(startAtPlayhead ? { start_at_playhead: true } : {}),
  };
  const undoSnapshot = captureExerciseSnapshot();
  exercise.movements.push(move);
  commitUndoSnapshot(undoSnapshot);
  selectedBlock = { kind: "movement", item: move };
  drawingPoints = [];
  drawRink();
  renderTimeline();
  setHint(type === "PASS" && !receiver
    ? `Passning från ${selectedPlayerId} till yta tillagd.`
    : `${type} tillagd för ${selectedPlayerId}. Dra blockets kant i tidslinjen för att ändra längden.`);
}

rink.addEventListener("pointerdown", (event) => {
  const point = normalizePoint(event);
  updateRinkCursor(point);
  pendingCanvasUndoSnapshot = null;
  if (activeTool === "placeText") {
    if (!pendingText) {
      setTool("select");
      return;
    }
    const startFrame = currentFrame();
    const overlay = {
      text: pendingText,
      x: point[0],
      y: point[1],
      quadrant: `${point[1] >= 0.5 ? "top" : "bottom"}_${point[0] < 0.5 ? "left" : "right"}`,
      start_frame: startFrame,
      end_frame: startFrame + 3 * FPS,
    };
    const undoSnapshot = captureExerciseSnapshot();
    exercise.video_text_overlays.push(overlay);
    commitUndoSnapshot(undoSnapshot);
    selectedBlock = { kind: "text", item: overlay };
    pendingText = "";
    setTool("select");
    renderTimeline();
    drawRink();
    setHint(`Text placerad vid bildruta ${startFrame}.`);
    return;
  }
  if (activeTool === "coneLine") {
    coneLinePlacement = {
      start: point,
      current: point,
      spanFraction: coneLineSpanFraction,
      count: coneLineCount,
      undoSnapshot: captureExerciseSnapshot(),
    };
    rink.setPointerCapture(event.pointerId);
    drawRink();
    return;
  }
  if (activeTool.startsWith("add_")) {
    if (activeTool === "add_BALL") {
      addEquipment("BALL", point);
    } else if (activeTool === "add_BALL_PILE") {
      addEquipment("BALL_PILE", point);
    } else if (activeTool === "add_CONE") {
      addEquipment("CONE", point);
    } else if (activeTool === "add_SMALL_GOAL") {
      addEquipment("SMALL_GOAL", point);
    } else if (activeTool === "add_CUSTOM_GOAL") {
      addCustomGoal(point);
    } else {
      const role = activeTool.startsWith("add_GK") ? "goalkeeper" : "player";
      const numberedPlayerTool = /^add_([RB])([1-5])$/.exec(activeTool);
      const team = numberedPlayerTool?.[1] || activeTool.slice(-1);
      const requestedNumber = numberedPlayerTool ? Number(numberedPlayerTool[2]) : null;
      const player = addPlayer(team, point, role, requestedNumber);
      if (player) {
        rotatingObject = { kind: "player", item: player, origin: point, placing: true };
        updateRinkCursor(point);
        rink.setPointerCapture(event.pointerId);
        setHint(`Dra från ${player.id} för att välja riktning. Du kan också dra i riktningspilen senare.`);
      }
    }
    return;
  }
  if (activeTool === "draw") {
    const clickedObject = findCanvasObjectAt(point);
    const player = clickedObject?.kind === "player"
      ? clickedObject.item
      : getPlayer(selectedPlayerId);
    if (!player) {
      setHint("Dra från markören för den spelare som ska röra sig, eller markera spelaren först.");
      return;
    }
    if (activeMovementType === "PASS" && player.id !== selectedPlayerId) {
      setHint(`Passaren är ${selectedPlayerId || "inte vald"}. Dra från den valda passaren.`);
      return;
    }
    selectedPlayerId = player.id;
    selectedCanvasObject = { kind: "player", item: player };
    selectedBlock = null;
    updateReceiverOptions();
    updateBallControls();
    const startFrame = movementStartFrame(player.id);
    if (!canStartBallMovement(player.id, activeMovementType, startFrame)) {
      drawRink();
      return;
    }
    if (activeMovementType === "PASS"
      && (!selectedReceiverId || selectedReceiverId === player.id)) {
      drawRink();
      setHint("Välj passare och mottagare genom att klicka på Passning.");
      return;
    }
    drawingPoints = [playerPosition(player, startFrame)];
    drawing = true;
    rink.setPointerCapture(event.pointerId);
    drawRink();
    return;
  }
  const facingHandle = activeTool === "select" ? findFacingHandle(point) : null;
  if (facingHandle) {
    pendingCanvasUndoSnapshot = captureExerciseSnapshot();
    selectedBlock = null;
    selectedCanvasObject = facingHandle;
    selectedPlayerId = facingHandle.kind === "player" ? facingHandle.item.id : null;
    draggingPlayer = false;
    draggingObject = null;
    rotatingObject = facingHandle;
    updateRinkCursor(point);
    updateReceiverOptions();
    updateBallControls();
    drawRink();
    renderTimeline();
    rink.setPointerCapture(event.pointerId);
    const target = facingHandle.kind === "player"
      ? facingHandle.item.id
      : facingHandle.kind === "queue"
        ? "kön"
        : facingHandle.kind === "goal" || facingHandle.kind === "custom_goal"
          ? "målet"
          : equipmentName(facingHandle.item.type).toLowerCase();
    setHint(`Dra i riktningspilen för att rotera ${target}.`);
    return;
  }
  const object = findCanvasObjectAt(point);
  pendingCanvasUndoSnapshot = object ? captureExerciseSnapshot() : null;
  selectedBlock = null;
  selectedCanvasObject = object;
  selectedPlayerId = object?.kind === "player" ? object.item.id : null;
  draggingPlayer = object?.kind === "player";
  draggingObject = object && object.kind !== "player" ? object : null;
  updateRinkCursor(point);
  updateReceiverOptions();
  updateBallControls();
  drawRink();
  renderTimeline();
  if (object) {
    rink.setPointerCapture(event.pointerId);
    setHint(object.kind === "player"
      ? `${object.item.id} markerad. Dra för att flytta, eller dra i riktningspilen för att vrida spelaren.`
      : object.kind === "goal"
        ? "Standardmål markerat. Dra i riktningspilen för att rotera eller i målet för att flytta."
        : object.kind === "custom_goal"
          ? "Extra mål markerat. Dra i riktningspilen för att rotera eller i målet för att flytta."
          : object.kind === "equipment"
            && (object.item.type === "CONE" || object.item.type === "SMALL_GOAL")
            ? `${equipmentName(object.item.type)} markerad. Dra i riktningspilen för att rotera eller i objektet för att flytta.`
            : `${object.kind === "queue" ? "Kö" : equipmentName(object.item.type)} markerad. Dra för att flytta.`);
  }
});

rink.addEventListener("pointermove", (event) => {
  const point = normalizePoint(event);
  updateRinkCursor(point);
  if (coneLinePlacement) {
    coneLinePlacement.current = point;
    drawRink();
    return;
  }
  if (drawing) {
    appendDrawingPoint(point);
    drawRink();
    return;
  }
  if (rotatingObject) {
    const dx = (point[0] - rotatingObject.origin[0]) * RINK_WIDTH_M;
    const dy = (point[1] - rotatingObject.origin[1]) * RINK_HEIGHT_M;
    if (rotatingObject.placing && Math.hypot(
      (point[0] - rotatingObject.origin[0]) * RINK_W,
      (point[1] - rotatingObject.origin[1]) * RINK_H,
    ) < 4) {
      return;
    }
    const degrees = (
      Math.atan2(dy, dx) * 180 / Math.PI + 360
    ) % 360;
    setCanvasObjectFacingDegrees(rotatingObject, degrees);
    if (!rotatingObject.placing) commitPendingCanvasUndo();
    if (rotatingObject.placing) rotatingObject.moved = true;
    drawRink();
    return;
  }
  if (draggingPlayer && selectedPlayerId) {
    addKeyframe(getPlayer(selectedPlayerId), point, currentFrame());
    commitPendingCanvasUndo();
    drawRink();
  } else if (draggingObject) {
    if (draggingObject.kind === "custom_goal") {
      const [x, y] = clampGoalPosition(point, 1, draggingObject.item.facing_degrees || 0);
      draggingObject.item.x = x;
      draggingObject.item.y = y;
    } else if (draggingObject.kind === "goal") {
      const [x, y] = clampGoalPosition(point, 1, goalFacing(draggingObject.side));
      exercise.goal_positions[draggingObject.side] = [x, y];
      draggingObject.item = exercise.goal_positions[draggingObject.side];
    } else if (
      draggingObject.kind === "equipment"
      && draggingObject.item.type === "SMALL_GOAL"
    ) {
      const [x, y] = clampGoalPosition(point, 0.5, draggingObject.item.facing_degrees || 0);
      draggingObject.item.x = x;
      draggingObject.item.y = y;
    } else {
      draggingObject.item.x = point[0];
      draggingObject.item.y = point[1];
    }
    commitPendingCanvasUndo();
    drawRink();
  }
});

rink.addEventListener("pointerup", (event) => {
  if (coneLinePlacement) {
    coneLinePlacement.current = normalizePoint(event);
    const placement = coneLinePlacement;
    const positions = coneLinePositions(
      placement.start,
      placement.current,
      placement.spanFraction,
      placement.count,
    );
    coneLinePlacement = null;
    pendingCanvasUndoSnapshot = null;
    if (!positions.length) {
      drawRink();
      setHint("Dra en bit vågrätt eller lodrätt för att välja riktning.");
      return;
    }

    exercise.equipment.push(...positions.map(([x, y]) => ({
      type: "CONE",
      x,
      y,
      facing_degrees: 0,
    })));
    commitUndoSnapshot(placement.undoSnapshot);
    selectedPlayerId = null;
    selectedCanvasObject = null;
    selectedBlock = null;
    updateBallControls();
    setTool("select");
    drawRink();
    setHint(
      `${positions.length} koner placerade i en ${placement.spanFraction === 1 ? "hel" : "halv"} rak linje. Dra koner individuellt för att flytta dem.`,
    );
    return;
  }
  if (drawing) {
    appendDrawingPoint(normalizePoint(event));
    drawing = false;
    finishMovement();
  }
  if (rotatingObject?.placing) {
    setHint(rotatingObject.moved
      ? `Riktning sparad för ${rotatingObject.item.id}. Dra i riktningspilen senare för att ändra den.`
      : `Spelare placerad. Dra i riktningspilen för att ändra riktningen.`);
  }
  draggingPlayer = false;
  draggingObject = null;
  rotatingObject = null;
  updateRinkCursor(normalizePoint(event));
  pendingCanvasUndoSnapshot = null;
});

rink.addEventListener("pointerleave", () => {
  updateRinkCursor(null);
});

function blockDescriptor(item, kind, index) {
  return { item, kind, index };
}

function renderTimeline() {
  const timeline = document.querySelector("#timeline");
  const end = maxFrame();
  const contentWidth = Math.max(620, LABEL_WIDTH + end * PIXELS_PER_FRAME + 60);
  timeline.style.width = `${contentWidth}px`;
  timeline.replaceChildren();

  const ruler = document.createElement("div");
  ruler.className = "timeline-ruler";
  ruler.style.width = `${contentWidth}px`;
  for (let frame = 1; frame <= end; frame += 24) {
    const tick = document.createElement("span");
    tick.className = "tick";
    tick.style.left = `${LABEL_WIDTH + (frame - 1) * PIXELS_PER_FRAME}px`;
    tick.textContent = String(frame);
    ruler.append(tick);
  }
  timeline.append(ruler);

  const lanes = exercise.players.map((player) => ({
    label: player.id,
    items: exercise.movements
      .map((move, index) => ({ move, index }))
      .filter(({ move }) => move.player === player.id)
      .map(({ move, index }) => blockDescriptor(move, "movement", index)),
  }));
  if (exercise.video_text_overlays.length) {
    lanes.push({
      label: "Video text",
      items: exercise.video_text_overlays.map((overlay, index) =>
        blockDescriptor(overlay, "text", index)),
    });
  }
  if (!lanes.length) lanes.push({ label: "Rörelser", items: [] });

  for (const lane of lanes) {
    const row = document.createElement("div");
    row.className = "timeline-row";
    row.style.width = `${contentWidth}px`;
    const label = document.createElement("span");
    label.className = "row-label";
    label.textContent = lane.label;
    row.append(label);
    for (const descriptor of lane.items) {
      const item = descriptor.item;
      const block = document.createElement("button");
      block.type = "button";
      block.className = `timeline-block${descriptor.kind === "text" ? " text-block" : ""}`;
      if (selectedBlock?.item === item) block.classList.add("selected");
      block.style.left = `${LABEL_WIDTH + (item.start_frame - 1) * PIXELS_PER_FRAME}px`;
      block.style.width = `${Math.max(18, (item.end_frame - item.start_frame) * PIXELS_PER_FRAME)}px`;
      block.textContent = descriptor.kind === "text"
        ? item.text.slice(0, 28)
        : `${item.type} ${item.start_frame}–${item.end_frame}`;
      block.title = "Dra blocket för att flytta det. Dra ett ändhandtag för att ändra längden.";
      block.addEventListener("pointerdown", (event) => {
        event.preventDefault();
        event.stopPropagation();
        selectedBlock = descriptor;
        selectedCanvasObject = null;
        if (descriptor.kind === "movement") selectedPlayerId = item.player;
        updateBallControls();
        timeline.querySelectorAll(".timeline-block.selected").forEach((selected) => {
          selected.classList.remove("selected");
        });
        block.classList.add("selected");
        const bounds = block.getBoundingClientRect();
        const leftEdge = event.clientX - bounds.left;
        const rightEdge = bounds.right - event.clientX;
        const resizeThreshold = Math.min(12, bounds.width / 2 - 1);
        timelineDrag = {
          descriptor,
          startX: event.clientX,
          initialStart: item.start_frame,
          initialEnd: item.end_frame,
          block,
          undoSnapshot: captureExerciseSnapshot(),
          undoRecorded: false,
          mode: Math.min(leftEdge, rightEdge) < resizeThreshold
            ? leftEdge <= rightEdge ? "resize-start" : "resize-end"
            : "move",
        };
        drawRink();
        document.addEventListener("pointermove", dragTimeline);
        document.addEventListener("pointerup", finishTimelineDrag, { once: true });
      });
      row.append(block);
    }
    timeline.append(row);
  }

  const playhead = document.createElement("div");
  playhead.className = "timeline-playhead";
  playhead.style.left = `${timelinePlayheadLeft(currentFrame())}px`;
  playhead.setAttribute("role", "slider");
  playhead.setAttribute("tabindex", "0");
  playhead.setAttribute("aria-valuemin", "1");
  playhead.setAttribute("aria-valuemax", end);
  playhead.setAttribute("aria-valuenow", currentFrame());
  playhead.setAttribute("aria-label", `Spelhuvud, bildruta ${currentFrame()}`);
  playhead.addEventListener("pointerdown", beginTimelineScrub);
  playhead.addEventListener("keydown", (event) => {
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    event.preventDefault();
    setFrame(currentFrame() + (event.key === "ArrowRight" ? 1 : -1));
  });
  timeline.append(playhead);
  updateDeleteButton();
}

function timelineFrameAt(clientX) {
  const bounds = document.querySelector("#timeline").getBoundingClientRect();
  return Math.min(maxFrame(), Math.max(1, Math.round(
    (clientX - bounds.left - LABEL_WIDTH) / PIXELS_PER_FRAME,
  ) + 1));
}

function dragTimelinePlayhead(event) {
  setFrame(timelineFrameAt(event.clientX));
}

function finishTimelinePlayheadDrag() {
  document.removeEventListener("pointermove", dragTimelinePlayhead);
}

function beginTimelineScrub(event) {
  event.preventDefault();
  event.stopPropagation();
  setFrame(timelineFrameAt(event.clientX));
  document.addEventListener("pointermove", dragTimelinePlayhead);
  document.addEventListener("pointerup", finishTimelinePlayheadDrag, { once: true });
}

document.querySelector("#timeline").addEventListener("pointerdown", (event) => {
  if (event.target.closest(".timeline-block") || event.target.closest(".timeline-playhead")) return;
  setFrame(timelineFrameAt(event.clientX));
});

function dragTimeline(event) {
  if (!timelineDrag) return;
  const delta = Math.round((event.clientX - timelineDrag.startX) / PIXELS_PER_FRAME);
  const { item } = timelineDrag.descriptor;
  if (timelineDrag.mode === "resize-end") {
    item.end_frame = Math.max(timelineDrag.initialStart + 1, timelineDrag.initialEnd + delta);
  } else if (timelineDrag.mode === "resize-start") {
    item.start_frame = Math.min(timelineDrag.initialEnd - 1, Math.max(1, timelineDrag.initialStart + delta));
  } else {
    const start = Math.max(1, timelineDrag.initialStart + delta);
    item.start_frame = start;
    item.end_frame = Math.max(start + 1, timelineDrag.initialEnd + delta);
  }
  if (!timelineDrag.undoRecorded) {
    timelineDrag.undoRecorded = commitUndoSnapshot(timelineDrag.undoSnapshot);
  }
  const { block, descriptor } = timelineDrag;
  block.style.left = `${LABEL_WIDTH + (item.start_frame - 1) * PIXELS_PER_FRAME}px`;
  block.style.width = `${Math.max(18, (item.end_frame - item.start_frame) * PIXELS_PER_FRAME)}px`;
  block.textContent = descriptor.kind === "text"
    ? item.text.slice(0, 28)
    : `${item.type} ${item.start_frame}–${item.end_frame}`;
  const timeline = document.querySelector("#timeline");
  const contentWidth = Math.max(620, LABEL_WIDTH + maxFrame() * PIXELS_PER_FRAME + 60);
  timeline.style.width = `${contentWidth}px`;
  timeline.querySelectorAll(".timeline-ruler, .timeline-row").forEach((row) => {
    row.style.width = `${contentWidth}px`;
  });
  drawRink();
}

function finishTimelineDrag() {
  document.removeEventListener("pointermove", dragTimeline);
  timelineDrag = null;
  renderTimeline();
}

function setTool(tool) {
  if (tool !== "coneLine" && coneLinePlacement) {
    coneLinePlacement = null;
    drawRink();
  }
  activeTool = tool;
  updateToolButtons();
}

function setExerciseStorageStatus(message, isError = false) {
  const status = document.querySelector("#exerciseStorageStatus");
  status.textContent = message;
  status.classList.toggle("error", isError);
}

async function requestJson(url, options = {}) {
  const response = await fetch(url, options);
  let result;
  try {
    result = await response.json();
  } catch {
    throw new Error("Servern svarade med ogiltig JSON.");
  }
  if (!response.ok) {
    const message = typeof result?.error === "string"
      ? result.error
      : `Serverfel (${response.status}).`;
    throw new Error(message);
  }
  return result;
}

async function requireHostedFirestore() {
  await authStateReady;
  if (!firebaseFirestore || !window.exerciseFirestoreStorage) {
    throw new Error("Firestore kunde inte starta.");
  }
  if (!firebaseAuth || !firebaseAuth.currentUser) {
    throw new Error("Firestore-sessionen kunde inte starta.");
  }
  return window.exerciseFirestoreStorage;
}

function updateHostedAuthControls(user) {
  if (!HOSTED_MODE) {
    document.querySelector("#saveWebExercise").disabled = false;
    document.querySelector("#openWebExercises").disabled = false;
    return;
  }

  document.querySelector("#saveWebExercise").disabled = !user;
  document.querySelector("#openWebExercises").disabled = !user;
}

function initializeHostedAuthentication() {
  if (!HOSTED_MODE) {
    updateHostedAuthControls(true);
    return;
  }

  updateHostedAuthControls(null);
  if (
    !window.firebase
    || typeof window.firebase.firestore !== "function"
    || !window.exerciseFirestoreStorage
    || !window.EXERCISE_ANIMATOR_FIREBASE_CONFIG
  ) {
    setExerciseStorageStatus(
      "Firebase kunde inte starta. Sparade övningar är inte tillgängliga.",
      true,
    );
    return;
  }

  if (window.firebase.apps.length === 0) {
    window.firebase.initializeApp(window.EXERCISE_ANIMATOR_FIREBASE_CONFIG);
  }
  firebaseAuth = window.firebase.auth();
  firebaseFirestore = window.firebase.firestore();
  authStateReady = new Promise((resolve) => {
    let initialState = true;
    let anonymousSignInPending = false;
    firebaseAuth.onAuthStateChanged(
      (user) => {
        updateHostedAuthControls(user);
        if (user) {
          anonymousSignInPending = false;
          loadSavedExercisesInBackground().catch((error) => {
            setExerciseStorageStatus(
              `Kunde inte förladda övningar: ${error.message}`,
              true,
            );
          });
        } else {
          savedExercisesCache = null;
          savedExercisesPromise = null;
          if (!anonymousSignInPending) {
            anonymousSignInPending = true;
            firebaseAuth.signInAnonymously().catch((error) => {
              setExerciseStorageStatus(
                `Kunde inte ansluta till Firestore: ${error.message}`,
                true,
              );
              if (initialState) {
                initialState = false;
                resolve();
              }
            });
          }
        }
        if (initialState) {
          if (user) {
            initialState = false;
            resolve();
          }
        }
      },
      (error) => {
        updateHostedAuthControls(null);
        setExerciseStorageStatus(
          `Kunde inte ansluta till Firestore: ${error.message}`,
          true,
        );
        if (initialState) {
          initialState = false;
          resolve();
        }
      },
    );
  });
}

function normalizeSavedExercise(savedExercise) {
  if (!savedExercise || savedExercise.format !== "floorball-exercise") {
    throw new Error("Den sparade filen är inte en giltig övning.");
  }
  const defaults = createEmptyExercise();
  const loaded = { ...defaults, ...savedExercise };
  for (const key of [
    "players",
    "queues",
    "equipment",
    "movements",
    "label_intervals",
    "video_text_overlays",
    "pause_intervals",
    "custom_goals",
  ]) {
    if (!Array.isArray(loaded[key])) loaded[key] = [];
  }
  loaded.movements = normalizeLegacyMovementDurations(loaded.movements);
  loaded.coordinate_system = {
    ...defaults.coordinate_system,
    ...(savedExercise.coordinate_system || {}),
  };
  loaded.goal_positions = {
    ...defaults.goal_positions,
    ...(savedExercise.goal_positions || {}),
  };
  loaded.goal_rotations = {
    ...defaults.goal_rotations,
    ...(savedExercise.goal_rotations || {}),
  };
  if (loaded.balls === undefined) loaded.balls = null;
  return loaded;
}

async function saveWebExercise() {
  const button = document.querySelector("#saveWebExercise");
  const exerciseNameInput = document.querySelector("#exerciseName");
  const exerciseName = exerciseNameInput.value.trim();
  if (!exerciseName) {
    setExerciseStorageStatus("Ange ett namn innan du sparar övningen.", true);
    exerciseNameInput.focus();
    return;
  }

  exercise.exercise_name = exerciseName;
  exerciseNameInput.value = exerciseName;
  button.disabled = true;
  setExerciseStorageStatus("Sparar övningen i Firestore…");
  try {
    let result;
    if (HOSTED_MODE) {
      const storage = await requireHostedFirestore();
      result = await storage.save(firebaseFirestore, exercise);
    } else {
      result = await requestJson("/api/web-exercises/save", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ exercise }),
      });
    }
    exercise.firestore_exercise_id = result.id;
    if (Array.isArray(savedExercisesCache)) {
      const savedSummary = { id: result.id, name: result.name || exerciseName };
      const existingIndex = savedExercisesCache.findIndex(
        (savedExercise) => savedExercise.id === result.id,
      );
      if (existingIndex < 0) savedExercisesCache.push(savedSummary);
      else savedExercisesCache[existingIndex] = savedSummary;
    } else {
      savedExercisesRequestVersion += 1;
      savedExercisesPromise = null;
    }
    setExerciseStorageStatus(`Sparad: ${result.name || exerciseName}`);
  } catch (error) {
    setExerciseStorageStatus(`Kunde inte spara: ${error.message}`, true);
  } finally {
    button.disabled = false;
  }
}

async function loadSavedExercise(documentId, button) {
  button.disabled = true;
  setExerciseStorageStatus("Hämtar övningen från Firestore…");
  try {
    let result;
    if (HOSTED_MODE) {
      const storage = await requireHostedFirestore();
      result = { exercise: await storage.get(firebaseFirestore, documentId) };
    } else {
      result = await requestJson(
        `/api/web-exercise?id=${encodeURIComponent(documentId)}`,
      );
    }
    const loaded = normalizeSavedExercise(result.exercise);
    undoHistory.length = 0;
    redoHistory.length = 0;
    currentFrameValue = 1;
    activeTool = "select";
    activeMovementType = "RUN";
    selectedReceiverId = null;
    updateToolButtons();
    updateMovementButtons();
    document.querySelector("#savedExercisesDialog").close();
    restoreExerciseSnapshot(
      JSON.stringify(loaded),
      `Övningen "${loaded.exercise_name}" öppnades.`,
    );
    setExerciseStorageStatus(`Öppnad: ${loaded.exercise_name}`);
  } catch (error) {
    setExerciseStorageStatus(`Kunde inte öppna: ${error.message}`, true);
  } finally {
    button.disabled = false;
  }
}

function loadSavedExercisesInBackground() {
  if (Array.isArray(savedExercisesCache)) {
    return Promise.resolve(savedExercisesCache);
  }
  if (savedExercisesPromise) return savedExercisesPromise;

  const requestVersion = savedExercisesRequestVersion;
  savedExercisesPromise = (HOSTED_MODE
    ? requireHostedFirestore().then((storage) => storage.list(firebaseFirestore))
    : requestJson("/api/web-exercises").then((result) => result.exercises))
    .then((exercises) => {
      if (!Array.isArray(exercises)) {
        throw new Error("Servern returnerade en ogiltig övningslista.");
      }
      if (exercises.some(
        (savedExercise) => !savedExercise || typeof savedExercise.id !== "string",
      )) {
        throw new Error("Servern returnerade en ogiltig sparad övning.");
      }
      if (requestVersion === savedExercisesRequestVersion) {
        savedExercisesCache = exercises;
      }
      return exercises;
    })
    .finally(() => {
      if (requestVersion === savedExercisesRequestVersion) {
        savedExercisesPromise = null;
      }
    });
  return savedExercisesPromise;
}

function renderSavedExercises(list, exercises) {
  list.replaceChildren();
  if (exercises.length === 0) {
    const emptyMessage = document.createElement("p");
    emptyMessage.className = "saved-exercises-empty";
    emptyMessage.textContent = "Det finns inga sparade övningar ännu.";
    list.append(emptyMessage);
    return;
  }

  for (const savedExercise of exercises) {
    const exerciseButton = document.createElement("button");
    exerciseButton.type = "button";
    exerciseButton.className = "saved-exercise-option movement-type";
    exerciseButton.textContent = savedExercise.name || "Namnlös övning";
    exerciseButton.addEventListener("click", () => {
      loadSavedExercise(savedExercise.id, exerciseButton);
    });
    list.append(exerciseButton);
  }
}

async function openSavedExercises() {
  const button = document.querySelector("#openWebExercises");
  const dialog = document.querySelector("#savedExercisesDialog");
  const list = document.querySelector("#savedExercisesList");
  dialog.showModal();
  if (Array.isArray(savedExercisesCache)) {
    renderSavedExercises(list, savedExercisesCache);
    setExerciseStorageStatus("");
    return;
  }

  button.disabled = true;
  const loadingMessage = document.createElement("div");
  loadingMessage.className = "saved-exercises-loading";
  loadingMessage.setAttribute("role", "status");
  loadingMessage.setAttribute("aria-label", "Laddar sparade övningar");
  const spinner = document.createElement("span");
  spinner.className = "loading-spinner";
  spinner.setAttribute("aria-hidden", "true");
  const loadingText = document.createElement("span");
  loadingText.textContent = "Laddar övningar…";
  loadingMessage.append(spinner, loadingText);
  list.replaceChildren(loadingMessage);
  setExerciseStorageStatus("Hämtar sparade övningar…");
  try {
    renderSavedExercises(list, await loadSavedExercisesInBackground());
    setExerciseStorageStatus("");
  } catch (error) {
    const errorMessage = document.createElement("p");
    errorMessage.className = "saved-exercises-empty";
    errorMessage.textContent = `Kunde inte hämta övningar: ${error.message}`;
    list.replaceChildren(errorMessage);
    setExerciseStorageStatus(`Kunde inte hämta övningar: ${error.message}`, true);
  } finally {
    button.disabled = false;
  }
}

document.querySelectorAll("[data-tool]").forEach((button) => {
  button.addEventListener("click", () => {
    if (button.dataset.tool === "placeText") {
      document.querySelector("#textDialog").showModal();
      document.querySelector("#textContent").focus();
      return;
    }
    if (button.dataset.tool === "coneLine") {
      document.querySelector("#coneLineDialog").showModal();
      return;
    }
    setTool(button.dataset.tool);
  });
});

document.querySelectorAll("[data-cone-line-span]").forEach((button) => {
  button.addEventListener("click", () => {
    const fullSpan = button.dataset.coneLineSpan === "full";
    coneLineSpanFraction = fullSpan ? 1 : 0.5;
    coneLineCount = fullSpan ? 10 : 5;
    document.querySelector("#coneLineDialog").close();
    setTool("coneLine");
  });
});
document.querySelector("#cancelConeLine").addEventListener("click", () => {
  document.querySelector("#coneLineDialog").close();
});

document.querySelectorAll("[data-movement-type]").forEach((button) => {
  button.addEventListener("click", () => {
    if (button.dataset.movementType === "PASS") {
      openPassDialog();
      return;
    }
    activeMovementType = button.dataset.movementType;
    updateMovementButtons();
    updateReceiverOptions();
    setTool("draw");
    const player = getPlayer(selectedPlayerId);
    if (player) {
      canStartBallMovement(
        player.id,
        activeMovementType,
        movementStartFrame(player.id),
      );
    }
  });
});
document.querySelector("#saveWebExercise").addEventListener("click", saveWebExercise);
document.querySelector("#openWebExercises").addEventListener("click", openSavedExercises);
document.querySelector("#themeToggle").addEventListener("click", () => {
  const theme = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  applyColorTheme(theme);
  try {
    window.localStorage.setItem(THEME_STORAGE_KEY, theme);
  } catch (error) {
    setExerciseStorageStatus(
      `Temat ändrades, men inställningen kunde inte sparas: ${error.message}`,
      true,
    );
  }
});
document.querySelector("#closeSavedExercises").addEventListener("click", () => {
  document.querySelector("#savedExercisesDialog").close();
});
document.querySelector("#assignBallFromStart").addEventListener("click", () => {
  assignBallToSelectedPlayer(true);
});
document.querySelector("#assignBallNow").addEventListener("click", () => {
  assignBallToSelectedPlayer(false);
});
document.querySelector("#passSource").addEventListener("change", () => {
  updateReceiverOptions();
});
document.querySelector("#passForm").addEventListener("submit", (event) => {
  event.preventDefault();
  const passerId = document.querySelector("#passSource").value;
  const receiverId = document.querySelector("#passReceiver").value;
  const passer = getPlayer(passerId);
  const receiver = getPlayer(receiverId);
  const passHint = document.querySelector("#passDialogHint");
  if (!passer || !receiver) {
    passHint.textContent = "Välj både passare och mottagare.";
    return;
  }
  if (passerId === receiverId) {
    passHint.textContent = "Passaren och mottagaren måste vara olika spelare.";
    return;
  }
  const startAtPlayhead = isStartAtPlayheadEnabled();
  const startFrame = movementStartFrame(passerId);
  if (!canStartBallMovement(passerId, "PASS", startFrame)) {
    passHint.textContent = `Tilldela ${passerId} bollen vid bildruta ${startFrame} först.`;
    return;
  }
  const points = [
    playerPosition(passer, startFrame),
    playerPosition(receiver, startFrame),
  ];
  const frames = movementDurationFrames(points);
  const move = {
    order: Math.max(0, ...exercise.movements.map((item) => item.order || 0)) + 1,
    type: "PASS",
    path_style: "STRAIGHT",
    player: passerId,
    receiver: receiverId,
    speed: 1,
    timing_mode: "distance",
    start_frame: startFrame,
    end_frame: startFrame + frames,
    points,
    ...(startAtPlayhead ? { start_at_playhead: true } : {}),
  };
  const undoSnapshot = captureExerciseSnapshot();
  exercise.movements.push(move);
  commitUndoSnapshot(undoSnapshot);
  selectedPlayerId = passerId;
  selectedReceiverId = null;
  selectedCanvasObject = { kind: "player", item: passer };
  selectedBlock = { kind: "movement", item: move };
  document.querySelector("#passDialog").close();
  updateReceiverOptions();
  updateBallControls();
  updateMovementButtons();
  setTool("select");
  drawRink();
  renderTimeline();
  setHint(`Rak passning från ${passerId} till ${receiverId} tillagd.`);
});
document.querySelector("#passToArea").addEventListener("click", () => {
  const passerId = document.querySelector("#passSource").value;
  const passer = getPlayer(passerId);
  const passHint = document.querySelector("#passDialogHint");
  if (!passer) {
    passHint.textContent = "Välj en passare först.";
    return;
  }
  selectedPlayerId = passerId;
  selectedReceiverId = null;
  selectedCanvasObject = { kind: "player", item: passer };
  selectedBlock = null;
  document.querySelector("#passReceiver").value = "";
  document.querySelector("#passDialog").close();
  updateReceiverOptions();
  updateBallControls();
  updateMovementButtons();
  setTool("draw");
  drawRink();
  renderTimeline();
  setHint(`${passerId} passar till en yta. Dra från passaren till målytan.`);
});
document.querySelector("#cancelPass").addEventListener("click", () => {
  document.querySelector("#passDialog").close();
  cancelPassSetup();
});
document.querySelector("#passDialog").addEventListener("cancel", cancelPassSetup);
document.querySelector("#goalPlacement").addEventListener("change", (event) => {
  const undoSnapshot = captureExerciseSnapshot();
  exercise.goal_placement = event.target.value;
  commitUndoSnapshot(undoSnapshot);
  drawRink();
  setHint(event.target.value === "none"
    ? "Inga standardmål är utställda. Välj Placera mål för extra mål."
    : "Standardmål kan flyttas och roteras. Välj Placera mål för att lägga till ett extra mål.");
});
document.querySelector("#exerciseName").addEventListener("focus", () => {
  exerciseNameUndoSnapshot = captureExerciseSnapshot();
});
document.querySelector("#exerciseName").addEventListener("input", (event) => {
  exercise.exercise_name = event.target.value;
});
document.querySelector("#exerciseName").addEventListener("change", () => {
  commitUndoSnapshot(exerciseNameUndoSnapshot);
  exerciseNameUndoSnapshot = null;
});
document.querySelector("#textForm").addEventListener("submit", (event) => {
  event.preventDefault();
  const text = document.querySelector("#textContent").value.trim();
  if (!text) {
    setHint("Skriv texten först.");
    return;
  }
  pendingText = text;
  document.querySelector("#textDialog").close();
  setTool("placeText");
});
document.querySelector("#cancelText").addEventListener("click", () => {
  document.querySelector("#textDialog").close();
});
document.querySelector("#deleteSelected").addEventListener("click", () => {
  const undoSnapshot = captureExerciseSnapshot();
  if (selectedBlock) {
    if (selectedBlock.kind === "movement") {
      exercise.movements = exercise.movements.filter((move) => move !== selectedBlock.item);
    } else {
      exercise.video_text_overlays = exercise.video_text_overlays
        .filter((overlay) => overlay !== selectedBlock.item);
    }
    selectedBlock = null;
  } else if (selectedCanvasObject) {
    const { kind, item } = selectedCanvasObject;
    if (kind === "player") {
      exercise.players = exercise.players.filter((player) => player !== item);
      exercise.movements = exercise.movements.filter(
        (move) => move.player !== item.id && move.receiver !== item.id,
      );
      if (selectedReceiverId === item.id) selectedReceiverId = null;
      selectedPlayerId = null;
      updateReceiverOptions();
      updateBallControls();
    } else if (kind === "queue") {
      exercise.queues = exercise.queues.filter((queue) => queue !== item);
    } else if (kind === "goal") {
      exercise.goal_placement = exercise.goal_placement === "both"
        ? (selectedCanvasObject.side === "left" ? "right" : "left")
        : "none";
      document.querySelector("#goalPlacement").value = exercise.goal_placement;
    } else if (kind === "custom_goal") {
      exercise.custom_goals = (exercise.custom_goals || [])
        .filter((goal) => goal !== item);
    } else {
      exercise.equipment = exercise.equipment.filter((equipment) => equipment !== item);
    }
    selectedCanvasObject = null;
  } else {
    setHint("Markera ett objekt på planen eller ett block i tidslinjen först.");
    return;
  }
  commitUndoSnapshot(undoSnapshot);
  renderTimeline();
  drawRink();
});
document.querySelector("#undoAction").addEventListener("click", undoLastChange);
document.querySelector("#redoAction").addEventListener("click", redoLastChange);
document.querySelector("#playTimeline").addEventListener("click", toggleTimelinePlayback);
document.querySelector("#stopTimeline").addEventListener("click", stopTimelinePlayback);
document.querySelector("#startMovementAtPlayhead").addEventListener("click", (event) => {
  const button = event.currentTarget;
  const enabled = button.getAttribute("aria-pressed") !== "true";
  button.classList.toggle("active", enabled);
  button.setAttribute("aria-pressed", String(enabled));
});
window.addEventListener("keydown", (event) => {
  const target = event.target;
  const isEditingText = ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName)
    || target.isContentEditable;
  const isButtonTarget = target && typeof target.closest === "function"
    && target.closest("button, a, [role='button']");
  if (
    (event.code === "Space" || event.key === " ")
    && !event.repeat
    && !isEditingText
    && !isButtonTarget
    && !event.altKey
    && !event.ctrlKey
    && !event.metaKey
    && !document.querySelector("dialog[open]")
  ) {
    event.preventDefault();
    toggleTimelinePlayback();
    return;
  }
  if ((event.ctrlKey || event.metaKey) && !isEditingText) {
    const key = event.key.toLowerCase();
    if (key === "z") {
      event.preventDefault();
      if (event.shiftKey) redoLastChange();
      else undoLastChange();
      return;
    }
    if (key === "y") {
      event.preventDefault();
      redoLastChange();
      return;
    }
  }
  if (event.key === "Delete" && !["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName)) {
    document.querySelector("#deleteSelected").click();
  }
});

background.addEventListener("load", drawRink);
initializeColorTheme();
updateToolButtons();
updateMovementButtons();
updateReceiverOptions();
updateBallControls();
updateHistoryButtons();
updatePlaybackControls();
drawRink();
renderTimeline();
initializeHostedAuthentication();
if (!HOSTED_MODE) {
  loadSavedExercisesInBackground().catch((error) => {
    setExerciseStorageStatus(`Kunde inte förladda övningar: ${error.message}`, true);
  });
}
