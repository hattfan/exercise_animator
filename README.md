# exercise_animator

## Restarting the GUI after code changes

The Python GUI does not reload code automatically. Restart it after every code
change before testing; when a code change is made, remind the user if a restart
is needed.

## Timeline editing

The timeline groups movements into player lanes and a ball lane. Hatched regions
mark overlapping movements. Passes and shots move the ball at 2x movement speed.
Still-pass animations start 12 frames before the pass and ball movement.
Coaches play **IdleWithBall** throughout the exercise; **PassingStill** replaces
it only for a still pass. Idle animations are not displayed in the timeline.
Other players play **IdleWithBall** before a still pass.
Goalkeeper save movements appear in the goalkeeper's timeline row.
Running pass and shot animations start 13 frames before the movement and
overlap the locomotion.
New runs and dribbles start at the previous locomotion endpoint and continue
directly after that movement; passes and shots can overlap the player's
locomotion.
Use **View zoom** above the rink to zoom in or out in the sketch GUI.

When adding a pass, enable **Direct pass on receipt** to schedule the
receiver's next pass at ball arrival; otherwise the receiver can hold the ball.
New movement durations use a 1.5x time multiplier. Older sketches are scaled
once on load to the current timing, keeping frame 1 fixed.

## Ball ownership

Select a player and choose **Assign from start** in the equipment toolbar to
give that player a separate ball from frame 1. Dribbles use that ball, and a
pass transfers the same ball to its receiver. These game balls are separate
from the **Ball** and **Ball pile** equipment markers. Older sketches without ball
assignments infer them from their dribble, pass, and shot movements when loaded.

## Reusable test exercise

`tests/fixtures/test_sequence.json` stores the R1/coach/goalkeeper test setup and its six
manually timed movements. In the sketch app, choose **Load JSON** in the
Render / export panel and open this file to restore the setup without redrawing.
Choose **Save exercise** from the File menu to save the current sketch in
`exercise_json/` using its exercise name; it will then appear under **Load exercise**.

## Rendering and exercise video

Install the video dependency with `python -m pip install -r requirements.txt`.
The **Generate images** button saves `top_view.png` from `OverviewCamera` and
`action_view.png` from `ActionCamera`, both from frame 0. Player and coach labels
use the sketch's existing colors without shadows in the top-view image; the
ActionCamera image has no circular labels. Facing-direction arrows are omitted
from both images, while movement-path arrows remain.
The **Render top view (MP4)** and **Render perspective view (MP4)** buttons
render `OverviewCamera` and `ActionCamera`, respectively, at 24 fps and 70%
playback speed using a longer, denser frame sequence. The complete video has
an adjustable 10%-100% playback speed (70% by default); slower settings expand
the timeline and increase the rendered frame count. To create a complete
exercise video, enter an exercise name and optionally choose an intro
voice-over, a voice-over for the exercise, and music. `music.mp3` beside the app
is selected by default when present. The app renders `OverviewCamera` and
`ActionCamera` separately at the selected playback speed. The complete MP4
shows a five-second logo/title card, the top view, the perspective view, and a
logo outro. Audio remains at its original speed. Without voice-over, music
plays throughout; with voice-over, the narration plays first and music follows
it through the end card. The final MP4 uses the exercise name and is saved with
the camera clips in a timestamped folder under `renders/`.

## Local AI movement suggestions

Install Ollama and download the default model once:

```powershell
ollama pull qwen3:8b
```

Keep Ollama running, open the sketch app, and choose **Create from prompt** in
the **Exercise data** panel. Suggestions are generated locally through
`http://127.0.0.1:11434`; review them in the dialog before adding them to the
timeline. No cloud model or API token is used.
