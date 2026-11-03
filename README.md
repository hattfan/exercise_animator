# exercise_animator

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
from the **Ball** and **Balls** equipment markers. Older sketches without ball
assignments infer them from their dribble, pass, and shot movements when loaded.

## Reusable test exercise

`test_sequence.json` stores the R1/coach/goalkeeper test setup and its six
manually timed movements. In the sketch app, choose **Load JSON** in the
Render / export panel and open this file to restore the setup without redrawing.

## Rendering and exercise video

Install the video dependency with `python -m pip install -r requirements.txt`.
The right panel can render a top-view PNG or a perspective-view PNG. To create
a video, enter an exercise name and optionally choose an intro voice-over, a
voice-over for the exercise, and music. `music.mp3` beside the app is selected
by default when present. The app renders `OverviewCamera` and `ActionCamera`
separately, then combines them after a four-second-or-longer logo/title intro.
Music starts when the exercise voice-over ends and fills the remainder. The
final MP4 uses the exercise name and is saved with the camera clips in a
timestamped folder under `renders/`.
