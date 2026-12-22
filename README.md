# Light Shows

A local web app for synced Govee light shows. Put your lights in **groups**. Each group has:

- A **lead light** that plays the scenes in a playlist: your DIY scenes or Govee's built-in scenes.
- **Follower lights** that show the colors you pick for each scene. Segmented lights, such as
  icicles and permanent lights, show the colors as stripes. Other lights show the first color.

Each light can be in only one group. Groups run at the same time and independently.

The Govee API can't report which scene a Govee app playlist is playing, so this app runs the
playlist itself. Stop the Govee app playlist on each lead light. Keep only the on/off schedule.

## Start

```bash
python3 app.py
```

Open <http://127.0.0.1:8787>. No packages are needed (Python 3.9+).

The app reads `GOVEE_API_KEY` from `~/.env`.

To use the app from a phone on your home network, run `python3 app.py --host 0.0.0.0`
and open `http://<your-mac-name>.local:8787`. The app has no login, so don't expose it
to the internet.

## Features

- Create, edit, and delete groups (**New group**, **Edit group**).
- Start, pause, skip, or stop each group's show. **Stop** turns off the group's lights.
- Select a title under **Now playing**, or select **Play** on a playlist row, to start that scene.
- Set the scene length for each group, from 30 seconds to 1 hour. A playlist item can
  set its own length in **Edit → Scene length**; it overrides the group length.
- **Follow Govee schedule**: the show starts when the lead light turns on and stops (followers
  off) when it turns off. The app checks each lead light every 60 seconds.
- Edit the colors for each scene, reorder scenes, turn scenes on or off, and add scenes.
- **From photo**: in a scene's editor, choose or drop a photo of the lead light while the scene
  plays. The page finds up to 6 main colors, skips dark and dull areas, and sets each color to full
  brightness. Change the colors if necessary, then select **Save**. The photo stays in the browser.
- While a show plays, the app keeps the Mac awake (`caffeinate -i`).

Changes are saved to `config.json`. Lights are saved by device ID, so renaming a light in the
Govee app doesn't break a group.

## Follower animation prototype

Install the optional packages with Python 3.12 or later and start the app in that environment:

```bash
python3.13 -m venv .venv
.venv/bin/python -m pip install -r requirements-animation.txt
.venv/bin/python app.py
```

## Follower scenes

In a playlist row, select **Edit**. Under **Follower lights**, select a Govee scene or one of
your DIY scenes for each follower. That light then plays its own animation when the playlist
item starts. Select **Fixed colors** to use the item's colors instead. The app starts each scene
with one cloud command, so the animations start together but are not synced frame by frame.
The preview cannot show the frames of a follower scene. It shows the scene name instead.

To set a default for all playlist items, use **Settings → Follower lights**. Each follower can
have a default Govee scene, DIY scene, or LAN effect; **Fixed colors** is the default when you
set nothing. In an item's **Edit → Follower lights**, **Group default (…)** uses that default and
shows its name. Select **Fixed colors** or another choice to override the default for that item.
The text below each dropdown explains the selected choice, including the group choice an item uses.
A playlist row shows **Fixed followers** when the item overrides a follower with fixed colors.
When you change a default, the current item starts again with the new choice.

## LAN segment effects

For a follower with segments, the same **Follower lights** list has **LAN effects**:
**Top to bottom**, **Bottom to top**, **Fade in and out**, and **Mix palette**. When the
playlist item starts, the app turns on the light's segment mode over the local network and
sends about 10 frames a second, using the item's colors. When the item ends or the show stops,
the app turns segment mode off so the light returns to normal control.

Enable **LAN Control** for the light in Govee Home, and keep the Mac on the same network.
If the app can't find the light, it uses fixed colors and reports why under **Activity**.
Segment mode works on the Ramada permanent lights (H706A). On the Ramada icicles (H80D1), it
lights only the first 30 or so strands, so icicles get slower **block effects** instead:
**Left to right**, **Right to left**, and **Mix palette**. A block command colors 8 strands
(one of the light's 10 segments) and reaches every strand. Block 1 is next to the power source.
The icicles fall many seconds behind if they get more than a few commands a second, so the app
sends one command every 0.3 seconds, changes only the blocks that differ, and moves a sweep one
block every 2 seconds (Mix palette every 4.5 seconds). If Wi-Fi drops a command, the next step
sends those blocks again. Top to bottom inside each strand is not possible on the icicles.
The preview shows the active effect on that light. Mix palette shifts colors every 2 seconds
on the permanent lights and every 4.5 seconds on the icicles. The preview does not show
the delay between commands to the lights.

## GIF and video timelines

To turn off the LAN timeline option, set `LAN_ANIMATION_ENABLED = False` in `app.py`.

In a playlist row, select **Edit → From GIF or video**. Choose an original GIF or a recording
of one full loop (MP4 or MOV, up to 60 seconds and 64 MiB). For a recording, keep the net
large in the frame and avoid other lights. Pillow and PyAV analyze the frames on the Mac.
The app discards the media after analysis. Only the colors and timing are saved.

To use a camera instead, select **Edit → From camera**. Choose the camera (a Mac camera, or
an iPhone through Continuity Camera), point it at the lead light, and select **Play scene and
record 20 s**. The app plays that item, waits 1.5 seconds for the scene to start, records
20 seconds, and analyzes the clip the same way. The browser asks for camera permission once. Choose the camera from the list on each capture.
The app saves the clip to the `captures` folder and shows it with the old and new colors.
Select **Use these colors** to load the result in the editor; nothing changes until you select **Save**. Camera exposure and
white balance change the colors a little, so a dark scene with the net filling the frame works best.

To capture the whole playlist, select **Colors from video** above the playlist, then select
**Record new videos**. Choose the items (enabled items are selected) and the camera, then select
**Record**. The app plays and records
each item for 20 seconds, one item at a time: it analyzes each clip and saves it to the
`captures` folder (one file per item, replaced by the next capture) before it records the next
item, so the browser does not hold every clip in memory. **Stop** ends the run early and keeps
the finished captures. Then it shows each item's video with its old and new colors. Clear any item you want to keep, and select **Save
selected** to replace those items' palettes and timelines. Each item's **Play on followers over
LAN** setting stays as it is. When the run ends, the show goes back to the item that was playing.
If you use an iPhone through Continuity Camera, keep it locked and still; unlocking it pauses the video.

For a camera capture, the app looks only at the LEDs: the fully bright LED centers and the colored
glow next to them. It ignores the lit wall and floor. Other lights in the picture can still add
colors, so check the review. The review starts with the automatic colors. Select a color's **×** to
remove it, click a color to change it, or select **Clear** to remove all of them. To add a color,
pause the video on a good frame, select **Pick colors**, and click the lights. A small box shows the
color under the pointer. Each click adds a color, and you can add as many as you want. The app uses
the average of the lit pixels near the pointer, at full brightness. If you remove all colors, the
automatic colors are used.

To change the colors again without the camera or the lights, select **Colors from video**. If
saved videos exist, **Use saved videos** is selected, and each item with a video shows a
**Saved video** tag. Choose the items and select **Review**. The app analyzes each item's video in
the `captures` folder again and shows the same review. An item with no saved video shows "No saved
video for this item." The color timeline for LAN playback stays as recorded.
A follower shows one color per segment, so it shows only as many colors as it has segments.
Through the cloud, each different color is one request, and Govee allows 9 requests per light per
minute, so many colors make the colors change more slowly.

Select **Preview** or drag the timeline to review the colors. Change the **Whole light**,
**Left**, **Center**, or **Right** cue, as needed. The detected palette can include short
accents that do not appear in the quarter-second timeline. Camera exposure and framing affect
the results. The preview does not send any light commands.

The light preview shows what the app sends to each light: fixed colors, a LAN timeline, a
follower's own Govee scene, or a LAN effect (animated on screen). It shows the app's output,
not live readings from the lights. To animate a real light, set a LAN effect on a playlist
item in **Edit → Follower lights**.

To try output on real lights, enable **LAN Control** for each follower in Govee Home.
Select **Play on followers over LAN** and **Save**. Then select the scene under **Now playing**
or on its playlist row. The app sends the **Whole light** color with Govee's LAN API (UDP
ports 4001-4003) at up to two changes per second. The Mac must be on the same network as the
lights. Left, center, and right are for preview only in this version.
If the app cannot find a follower on the LAN, it uses that scene's fixed palette for that
light and reports the reason under **Activity**. If a LAN send fails during playback, that
light holds its last setting until the scene changes.

The app starts the follower timeline when Govee accepts the lead scene command. It does not
read the live animation position or change the saved DIY scene. Sync is approximate. **Pause**
holds the playlist on the current scene; the lead and follower loops continue. Timeline
edits apply the next time the scene starts.

## Limits

- The preview shows the app's color settings, not live readings from the lights.
  The icicle drawing uses vertical strands with 3, 5, 7, 5, and 3 LEDs in a loop.
  The drawing shows one strand per control segment, not every physical strand.
  When the app sets one color, all strands show that color.
- Govee allows about 10 calls per device per minute and about 10,000 calls per day. The app
  waits when it reaches the per-minute limit, and the header shows today's count. Each group
  uses about 60 calls per hour while idle and about 400 to 600 calls per hour while it plays
  1-minute scenes. Use longer scenes if you run many groups for many hours.
