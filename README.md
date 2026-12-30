# Govee Light Shows

Govee Light Shows is a local web app that runs scene playlists across groups of Govee lights.
For example, a net light can play a holiday scene while permanent lights and icicles show
the colors you set for that scene.

- The **lead light** plays built-in Govee scenes or scenes you create in Govee Home (DIY scenes).
- Optional **follower lights** show colors or effects you choose, or play a scene of their own.

Each light can be in only one group. Groups can run independently at the same time.

## Quick start on macOS

### Requirements

- A Mac with [Python](https://www.python.org/downloads/macos/) 3.9 or later,
  [Git](https://git-scm.com/install/mac), and a web browser. Run `python3 --version` and
  `git --version` in Terminal to check the installations. The basic app needs no Python packages.
- A Govee Home account with at least one light that supports power and scene control through
  the Govee API. A follower must support power control and either whole-light or segment
  color control. The app lists compatible lights from the account.
- Internet access on the Mac and a Govee API key for the account that owns the lights.
  You do not need LAN Control for basic playback.

### Set up your Govee API key

The key lets the app find your lights and send commands through Govee's cloud service.

1. If you do not have a key, open **Govee Home → My Profile → Settings → Apply for API Key**.
   Submit the form. Govee sends the key to your account email address. See
   [Govee's API key instructions](https://developer.govee.com/reference/apply-you-govee-api-key).
   A new key replaces the previous key for the account.
2. Open or create the plain-text file `~/.env` on the Mac that will run the app. Add this
   line and replace the example value with your key. If `GOVEE_API_KEY` is already in
   the file, update that line instead of adding a second entry.

   ```dotenv
   GOVEE_API_KEY=replace_with_your_key
   ```

The app reads the file in your **home directory**, not a `.env` file in the repository or
a shell environment variable. Keep the key out of Git.

### Start the app

1. Run these commands in Terminal from the directory where you want to put the repository:

   ```bash
   git clone https://github.com/DanWahlin/govee-app.git
   cd govee-app
   python3 app.py
   ```

2. Leave Terminal running and open <http://127.0.0.1:8787> in your browser. A new
   installation shows **Create your first group**.

### Run your first show

1. Stop any playlist that Govee Home runs on the lead light. If you want this app to
   follow the light's on/off schedule, keep that schedule in Govee Home.
2. Select **New group**. Name the group, pick a lead light and any follower lights,
   then select **Create group**.
3. In **Playlist**, select **Add scene**. Choose a scene and select **Next**.
   If the scene has the label **(Already in playlist)**, confirm that you want another copy.
   Set the follower colors and select **Save** to add the scene to the playlist.
   Select **Cancel** in the picker or the dialog to leave the playlist unchanged.
4. Select **Start show** to play the playlist on your lights. Select **Lights off**
   to stop playback and turn off the group. Press **Ctrl+C** in Terminal to close the app.

The app creates `config.json` in the repository folder to store groups and playlists.
It stores lights by device ID, so a name change in Govee Home does not break a group.
Git ignores `config.json` and the `captures/` and `backups/` directories.

### Backups

The app looks for changes when it starts and then one time each hour. It makes a backup only if a
playlist or a setting changed after the newest backup. Each backup is a folder with the date and
time as its name, for example `backups/2026-12-23_2100`. It contains `config.json` and the saved
videos. The app keeps the 30 newest backups. A video that did not change uses no more disk space.

At the same time, the app removes videos from `captures` that no scene uses, if they are more than
one day old. The videos of a deleted scene stay in the older backups until the app removes the
backups.

To restore a backup:

1. Stop the app.
2. Copy `config.json` from the backup folder into the repository folder.
3. Copy the files in the backup's `captures` folder into the `captures` folder.
4. Start the app.

The backups are on the same disk as the app, so they do not protect you from a disk failure.
Copy the `backups` folder to another computer if you want that protection. The backups do not
contain the Govee API key or the Govee account sign-in. The app does not make backups when you
start it with `--config` and a different file.

### Upgrade an existing installation

Stop the old server before starting the updated one. Use the same start command as
before, then reload each browser. The first time the app upgrades an older configuration,
it saves the original as `config.json.bak` unless that backup already exists. Each
group's playlist gets the name **Main**. Each playlist entry gets a permanent ID, so two copies of
a scene can have different colors and recordings. The app still reads existing name-based recordings. It does not rename them.

If two browsers edit the same group, the app rejects a save based on an older version.
Reopen the scene or group to see the latest settings before you edit it again.

### Troubleshooting

- **Missing or rejected key:** Check the `GOVEE_API_KEY` line in `~/.env` and restart the app.
- **Port 8787 is in use:** Run `python3 app.py --port 8788` and open <http://127.0.0.1:8788>.
- **A light is missing:** Check that the light is in the account that issued the key and that
  it supports the required controls. Restart the app after you add a light in Govee Home.

### Optional: open the app on a phone

The app has no login. Anyone who can reach the app can control the lights and view
saved captures. Do not expose the port to the internet.

On a trusted home network, run `python3 app.py --host 0.0.0.0` instead of the default
start command. On a phone on the same network, open `http://<mac-local-ip>:8787`.
Replace `<mac-local-ip>` with the Mac's local IP address. To record with the phone camera, use
[HTTPS](#optional-https-with-tailscale).

To put the app on an iPhone Home Screen, open it in Safari, select **Share → Add to Home Screen**,
and keep **Open as Web App** on if iOS shows it. The app then opens in full screen with the group that was open. It has no reload
button. After an upgrade, close the app fully and open it again.

## Quick start on Windows

Tested on Windows 11 (ARM64) with Python 3.13. Follow the macOS steps with these differences:

1. Install [Python](https://www.python.org/downloads/windows/) and
   [Git](https://git-scm.com/install/windows). In PowerShell, use `python` in place of `python3`.
2. Create the key file and add the `GOVEE_API_KEY` line to it. If the file is already there, the
   first command shows an error and does not change it.

   ```powershell
   New-Item "$HOME\.env"
   notepad "$HOME\.env"
   ```

3. Start the app:

   ```powershell
   git clone https://github.com/DanWahlin/govee-app.git
   cd govee-app
   python app.py
   ```

4. For [GIF, video, and camera setup](#gif-video-and-camera-setup), use these commands:

   ```powershell
   python -m venv .venv
   .venv\Scripts\python -m pip install -r requirements-animation.txt
   .venv\Scripts\python app.py
   ```

LAN effects do not need a change to Windows Firewall. If you use `--host 0.0.0.0` to open the app on
a phone, Windows asks for permission; allow Python on your network. To start the app automatically,
create a task in Windows Task Scheduler. This repository does not supply one.

## Run on Linux as a service

You can run the app on an always-on Linux computer, for example a small PC on the same
network as the lights. A systemd user service starts the app when the computer starts,
even if nobody logs in, and starts it again if it stops with an error. These steps were
tested on Omarchy (Arch Linux) with Python 3.13.

1. Install Git and [uv](https://docs.astral.sh/uv/), which also installs Python if necessary.
   Then put the app in `~/projects/govee-app`. The service template uses this folder.

   ```bash
   mkdir -p ~/projects && cd ~/projects
   git clone https://github.com/DanWahlin/govee-app.git
   cd govee-app
   uv venv --python 3.13
   uv pip install -r requirements-animation.txt
   ```

2. Put the API key in a separate file for the service. The service sets `HOME` to
   `~/.config/govee-app`, so the app reads `~/.config/govee-app/.env`, not `~/.env`.

   ```bash
   mkdir -p ~/.config/govee-app && chmod 700 ~/.config/govee-app
   nano ~/.config/govee-app/.env      # add: GOVEE_API_KEY=replace_with_your_key
   chmod 600 ~/.config/govee-app/.env
   ```

3. Find the network interface that connects to the lights with `ip -br link`. Copy the
   template, and change `enp0s25` in `ExecStartPre` to that interface. The service waits
   until LAN discovery uses this interface, so a VPN such as Tailscale can't take the
   discovery traffic at startup.

   ```bash
   mkdir -p ~/.config/systemd/user
   cp deploy/govee-app.service ~/.config/systemd/user/
   nano ~/.config/systemd/user/govee-app.service
   systemctl --user daemon-reload
   systemctl --user enable --now govee-app.service
   sudo loginctl enable-linger "$USER"   # start at boot without a login
   ```

4. If the computer uses a firewall, let the home network open the dashboard and send
   Govee discovery replies. For example, with UFW and a `192.168.1.0/24` network:

   ```bash
   sudo ufw allow from 192.168.1.0/24 to any port 8787 proto tcp
   sudo ufw allow from 192.168.1.0/24 to any port 4002 proto udp
   ```

5. Open `http://<computer-ip>:8787` from a browser on the same network. To see the status
   and the log, run:

   ```bash
   systemctl --user status govee-app.service --no-pager
   journalctl --user -u govee-app.service -n 50 --no-pager
   ```

Make sure that the computer does not suspend when it is idle. While a show plays, the app
holds a `systemd-inhibit` sleep lock, but the computer must be awake to start the next
scheduled show. If the disk is encrypted, the computer waits at the disk password prompt
after each restart or power loss, and the app starts only after you type that password.
A user service does not need a desktop login.
Browsers allow the camera only on `localhost` or HTTPS, so record camera
captures from a browser on the Linux computer, or turn on HTTPS.

To update the app, wait until no show plays. Then run:

```bash
cd ~/projects/govee-app
git pull --ff-only
uv pip install -r requirements-animation.txt
systemctl --user restart govee-app.service
```

### Optional: HTTPS with Tailscale

If the computer and your phone are on the same
[Tailscale](https://tailscale.com/kb/1312/serve) network, Tailscale can supply a Let's Encrypt
certificate and renew it. Turn on **HTTPS Certificates** on the **DNS** page of the Tailscale admin
console, then run:

```bash
sudo tailscale set --operator="$USER"   # one time, to use serve without sudo
tailscale serve --bg 8787               # stays on after a restart
tailscale serve status                  # shows the https:// address
```

Only devices on your Tailscale network can open this address. The `http://` address continues to
work for other devices on your home network. The certificate puts the computer's full Tailscale
name in a public log. To turn off HTTPS, run `tailscale serve --https=443 off`.

## Features

- Select **Group options** to create a group or edit the current group and its lights.
  To delete a group, select **Edit group → Delete group**.
- Start, pause, or skip scenes in each group's show. **Lights off** stops the show and turns off
  the group's lights.
- To start a scene, select the large scene title at the top and choose a scene, or select the
  colored tile on a playlist row. The tile shows the colors of the scene. An equalizer icon and
  **Playing now** mark the current scene.
- **Lights** shows the lead light and a preview of each follower. The menu below each follower sets
  its default for all scenes in the group. A note shows when the current scene uses something else.
- **Group settings** and the defaults in **Lights** save automatically. Set the scene length from 30 seconds to 1 hour.
  To override it for one item, select **Edit → Playback → Scene length** and then **Save**.
- **Follow Govee schedule**: the show starts when the lead light turns on and stops (followers
  off) when it turns off. The app checks each lead light every 60 seconds and before each automatic
  scene change, because a scene command turns on a light that is off. The app does not store the
  schedule times; set them on the lead light in Govee Home.
  After the schedule stops the show or you select **Lights off**, the show stays stopped until the lead light turns off and then on
  again, even if the lead light did not turn off. To play sooner, start the show in the app.
- If a scheduled scene change fails, the current scene and its follower effects continue. The app
  tries again after 10, 30, 60, and 120 seconds, and then every 5 minutes.
- **Season playlists**: a group can have more than one playlist. See [Season playlists](#season-playlists).
- **Shuffle**, in **Group settings**, plays all scenes one time in a random order, then makes a new order.
  The list on the page does not change its order.
- **Start all**, **Pause all**, and **All off** control all groups. They show when you have two or more
  groups. **Start all** also continues paused shows, and ignores a group with no scene to play.
- Drag the six-dot handle on the left of a playlist row to move the scene. Drop it to
  save the new order, or press **Esc** to cancel. You can also focus the handle and use
  the **Up** and **Down** arrow keys.
- Select the pencil icon (**Edit**) to open the scene dialog. Scroll inside it to change colors, playback,
  follower lights, or the video timeline. **Save** and **Cancel** stay at the bottom.
  Select **Save** to apply your edits. If you select **Cancel**, use the close button,
  or press **Esc**, the app asks before it discards unsaved changes.
  Moving a scene, removing it, or switching it in or out of rotation takes effect immediately.
- Open **Activity** to see recent events. The error count stays visible when the list is closed.
  If the page loses its connection to the app, it pauses the preview and disables controls
  until it reconnects. The last status on the page might not match the lights.
- **From photo**: in a scene's editor, choose or drop a photo of the lead light while the scene
  plays. The page finds up to 6 main colors, skips dark and dull areas, and sets each color to full
  brightness. Change the colors if necessary, then select **Save**. The photo stays in the browser.
- **Copy from…**: in a scene's editor, select a playlist item from any group to copy its colors.
  Change them if necessary, then select **Save**. The other playlist item does not change.
- **Use these colors**: if the same scene is already in a playlist with different colors, its
  editor shows those colors and the name of the group. Select **Use these colors** to copy them, then
  select **Save**. The other playlist does not change. To copy its recorded colors also, open
  **Video timeline** and select **Use this timeline**. The followers do not play the copy until you
  select **Play on followers over LAN**. The scene length and follower choices are not copied.
- While a show plays, the app prevents sleep: `caffeinate -i` on macOS, a `systemd-inhibit`
  sleep lock on Linux, and a system request on Windows. A laptop can still sleep when you close
  the lid or use battery power. If no sleep lock is available, the app logs a warning and the show
  continues.
  To turn this off, stop the app, set `"prevent_sleep_while_active": false` in `config.json`,
  and start the app again.
- Use the sun and moon switch in the top bar to change between light and dark themes. Each
  browser remembers its own choice. Dark is the default.

## Season playlists

Each group starts with one playlist, **Main**. To add one, for example for Halloween:

1. Select **•••** next to the playlist name, then select **New playlist**.
2. Enter a name. Start with no scenes, or copy the scenes of a different playlist.
3. To start the playlist by date, turn on **Use by date** and set the first day and the last day.
4. Select **Create playlist**, then add or change its scenes. The show does not change while you do this,
   unless today is in the dates.

Use the menu next to **Playlist** to look at a different playlist and to edit it. **(in use)** shows
the playlist that the show plays. To change the show by hand, select **Use this playlist**.
To rename a playlist, change its dates, or delete it, select **••• → Name and dates**.

- The dates are the same each year, include the last day, and can continue into January.
  The dates of two playlists in a group cannot overlap.
- The playlist changes at 4 AM on the computer that runs the app, so a show that continues after
  midnight does not change. If today is in the dates when you save them, the playlist changes immediately.
- After the last day, the first playlist without dates starts. Keep one playlist without dates for this.
- If you select a playlist by hand, it stays in use until the dates start or end a playlist.
- A playlist with dates but no scene to play waits. It starts when you add a scene.
- A date changes the playlist only. It does not turn on the lights. If the show is stopped, the new playlist
  plays when the show next starts.
- You can record new videos and play one scene only in the playlist that is in use.

## GIF, video, and camera setup

To analyze a GIF, video, or camera recording, install the optional Pillow and PyAV packages.
Use Python 3.12 or later for these packages. Run `python3 --version` to check the version.
If the app is running, stop it. Run these commands in Terminal from the repository folder:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-animation.txt
.venv/bin/python app.py
```

For camera capture, open the app at <http://127.0.0.1:8787> on the computer that runs it, or at an
[HTTPS address](#optional-https-with-tailscale) from another device. Allow camera access when the
browser asks. The optional packages are not required for
photo color selection or built-in LAN effects.

## Follower scenes

In a playlist row, select **Edit**. Under **Follower lights**, select a Govee scene or one of
your DIY scenes for each follower. That light then plays its own animation when the playlist
item starts. Select **Fixed colors** to use the item's colors instead. The app starts each scene
with one cloud command, so the animations start together but are not synced frame by frame.
The preview cannot show the frames of a follower scene. It shows the scene name instead.

To set a default for all playlist items, use the menu below each follower in **Lights**. Each follower can
have a default Govee scene, DIY scene, or LAN effect; **Fixed colors** is the default when you
set nothing. In an item's **Edit → Follower lights**, **Group default (…)** uses that default and
shows its name. Select **Fixed colors** or another choice to override the default for that item.
In the item, the text below each menu explains the selected choice. In **Lights**, this text shows
while you use the menu.
When you change a default, the current item starts again with the new choice.

## LAN segment effects

For a follower with segments, the same **Follower lights** list has **LAN effects**:
**Top to bottom**, **Bottom to top**, **Fade in and out**, and **Mix palette**. When the
playlist item starts, the app turns on the light's segment mode over the local network and
sends about 10 frames a second, using the item's colors. When the item ends or the show stops,
the app turns segment mode off so the light returns to normal control.

For local area network (LAN) effects, enable **LAN Control** for the light in Govee Home
and connect the computer that runs the app and the light to the same network.
If the app can't find the light, it uses fixed colors and says so under **Lights** and **Activity**.
Segment mode works on H706A permanent lights. On H80D1 icicles, it
lights only the first 30 or so strands, so icicle lights get slower **block effects** instead:
**Left to right**, **Right to left**, and **Mix palette**. A block command colors one of the
light's segments (8 strands on H80D1 and H70D1) and reaches every strand. On H80D1, block 1 is
next to the power source. The app uses block effects for H80D1, H70D1, and H70D2, and for any
other light with "icicle" in its name in Govee Home. Of the icicle models, only H80D1 had
a full test on real lights.

### Light details

The app must know how many segments each light has. Govee's public API gives the model's usual
number, which is wrong for a light that you cut or extended. For example, it lists 15 segments for
all H706A lights, but an installed light can have 8, 9, or 12. Your Govee account has the correct
number, and Govee Home uses it. To let the app read it:

1. Open **Lights → Light details** and select **Sign in to Govee**.
2. Enter the email and password of your Govee Home app.
3. If Govee sends a code by email, enter it and select **Sign in** again.

The app reads the numbers when you sign in, not on a schedule. If you cut, extend, or add a light,
select **Update from Govee**. Know these points before you sign in:

- The dashboard uses HTTP, so the password is not encrypted on your network. Sign in on a network
  that you trust, on the computer that runs the app, or through Tailscale.
- The app saves the password as plain text in `~/.govee-app/govee-account.json`, or in
  `~/.local/state/govee-light-shows/` for the Linux service. This is outside the project folder, so git
  can't include it. Only the user account that runs the app can read the file. The app sends the
  password only to Govee and never shows it. To delete the file, select **Sign out of Govee**.
- If you installed the Linux service before this feature, add the two `StateDirectory` lines from
  `deploy/govee-app.service` to your copy. Then run `systemctl --user daemon-reload` and restart
  the service.
- Govee does not document this API and can change it. If it fails, or if Govee asks for a new code,
  the app continues with the last saved numbers and **Light details** shows the reason.
- The app keeps only the segment numbers, in `light-details.json`. Without a sign-in, it uses the
  public API. For some icicle lights, that API lists 15 color segments but 10 brightness segments,
  and the app uses the smaller number.
- Govee has no information about the direction of a light.

To check a light or correct its direction, stop the show and select **Test this light** in **Light
details**. The first segment is blue and the last segment is red. If you can't see red, use a lower
number. If the light is dark after red, use a higher number. If the colors are at the wrong ends,
select **Reverse direction**. Then select **Save**. Your values have priority over Govee's values.
The test needs LAN Control, and turns the light off when it ends. A lead light has no test, because
it plays its own scenes.

The icicles fall many seconds behind if they get more than a few commands a second, so the app
sends one command every 0.3 seconds, changes only the blocks that differ, and moves a sweep one
block every 2 seconds (Mix palette every 4.5 seconds). If Wi-Fi drops a command, the next step
sends those blocks again. Top to bottom inside each strand is not possible on the icicles.
The preview shows the active effect on that light. Mix palette shifts colors every 2 seconds
on the permanent lights and every 4.5 seconds on the icicles. The preview does not show
the delay between commands to the lights.

## GIF builder

Select **GIF builder** in the top bar. Describe what should move, choose a 6- or 7-second
loop, and select **Generate GIF**. The net preview plays the same file that **Download GIF**
saves. Both settings use a 40 × 12 pixel grid and 200 ms per frame. Import the file manually
in **DIY** in Govee Home on a light that supports GIF import. The preview does not control
any lights or create a scene in Govee Home.

To base a design on an existing animation, select a **Reference GIF** of up to 2 MiB
and describe what to keep or change. Light Shows sends up to four sample frames,
in playback order, to the configured AI provider. The provider needs a model that
accepts images. Light Shows does not send the original file to the provider or save it
on the server. The result is a new design, not an edit of the original frames.
For effects such as a moving sprite eating dots, describe what should disappear on
contact. Dots that disappear this way reappear at the start of the next loop.
You can ask for two poses, such as a wing up and a wing down, as the same sprite moves.

On the server, install Pillow (included in the [optional animation dependencies](#gif-video-and-camera-setup)).
On the computer that runs Light Shows, open it through its loopback address, such as
<http://127.0.0.1:8787>. Open **GIF builder → Provider settings**. Enter the endpoint URL,
model or deployment name, API key, and key header. Select **Save settings**. The settings
take effect without a restart. When the dialog shows **API key saved**, you can change the
model without entering the key again. Select **Replace key** to enter a different key.
Enter a key when you change the endpoint or key header. Remote dashboard
users can generate GIFs with the saved provider but cannot change its settings. For a headless
server, use an SSH local port forward.

The app stores these shared settings in `~/.govee-app/gif-provider.json` under the account
that runs the server, outside the project. The file is not encrypted. On macOS and Linux,
only its owner has file access. The app does not store the key in the browser or return it
to the browser after saving. To remove the settings, delete this file on the server.

If no settings file exists, the app uses these environment variables. For a systemd
installation, use a private `EnvironmentFile` for the service, not the repository.

| Variable | Value |
|---|---|
| `OPENAI_API_KEY` | Required. The key for the configured provider, not necessarily OpenAI. |
| `OPENAI_BASE_URL` | Defaults to `https://api.openai.com/v1`. Use your provider's OpenAI-compatible base URL or full `/chat/completions` URL. Use HTTPS unless the endpoint is on the server's loopback interface. |
| `OPENAI_MODEL` | Defaults to `gpt-4.1-mini`. Set this to the model ID or deployment name for your provider. The model must be able to return the animation design as JSON. |
| `OPENAI_API_KEY_HEADER` | Defaults to `authorization` for a bearer key. Set to `api-key` if your endpoint requires that header. |

For Microsoft Foundry with Azure OpenAI, use `https://<resource>.openai.azure.com/openai/v1/`
as the base URL, set the model to your deployment name, and use the resource key with the
`api-key` header. The configured provider receives the prompt and can charge the API account.
Enable this feature only if you trust everyone who can reach the dashboard. Do not include
sensitive information in prompts.

## GIF and video timelines

To turn off LAN effects and timeline playback, set `LAN_ANIMATION_ENABLED = False` in
`config.py` and restart the server.

In a playlist row, select **Edit**, open **Video timeline**, and select **From GIF or video**. Choose an original GIF or a recording
of one full loop (MP4 or MOV, up to 60 seconds and 64 MiB). For a recording, keep the net
large in the frame and avoid other lights. Pillow and PyAV analyze the frames on the computer that
runs the app. The app discards the media after analysis. Only the colors and timing are saved.

After the analysis, **Colors in this clip** shows up to 6 main colors. Your scene colors do not
change unless you select **Use as scene colors**. The app joins colors that look almost the same and
drops colors that are less than 3% of the light. It also corrects the colors of iPhone HDR video.
If a video shows real lights, the app looks only at the LEDs, as it does for a camera capture (see
below). For a GIF, a screen recording, or a very dim video, it uses the full picture.

To use a camera instead, select **Edit → Video timeline → From camera**. Choose the camera (a computer
or phone camera, or an iPhone through Continuity Camera), point it at the lead light, and select **Play scene and
record 20 s**. The app plays that item, waits 1.5 seconds for the scene to start, records
20 seconds, and analyzes the clip the same way. The browser asks for camera permission once. Choose the camera from the list on each capture.
The app saves the clip to the `captures` folder and shows it with the old and new colors.
Select **Use these colors** to load the result in the editor; nothing changes until you select **Save**, and the scene keeps its old video until then. Camera exposure and
white balance change the colors a little, so a dark scene with the net filling the frame works best.

To capture the whole playlist, select **Colors from video** above the playlist, then select
**Record new videos**. Choose the items (enabled items are selected) and the camera, then select
**Record**. The app plays and records
each item for 20 seconds, one item at a time: it analyzes each clip and saves it to the
`captures` folder before it records the next
item, so the browser does not hold every clip in memory. **Stop** ends the run early and keeps
the finished captures. Then it shows each item's video with its old and new colors. Clear any item you want to keep, and select **Save
selected** to replace those items' palettes, timelines, and saved videos. Each item's **Play on followers over
LAN** setting stays as it is. When the run ends, the show goes back to the item that was playing.
If you use an iPhone through Continuity Camera, keep it locked and still; unlocking it pauses the video.

For a camera capture, the app looks only at the LEDs: the fully bright LED centers and the colored
glow next to them. It ignores the lit wall and floor, and shows each color at full brightness.
Other lights in the picture can still add colors, so check the review. The review starts with the
automatic colors. Select a color's **×** to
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
Through the cloud, each different color takes one request. The app limits requests to
nine per light per minute, so a large palette can take longer to appear.

Select **Preview** or drag the timeline to review the colors. Change the **Whole light**,
**Left**, **Center**, or **Right** cue, as needed. Camera exposure and framing affect
the results. The preview does not send any light commands.

The light preview shows what the app sends to each light: fixed colors, a LAN timeline, a
follower's own Govee scene, or a LAN effect (animated on screen). It shows the app's output,
not live readings from the lights. To use a LAN effect, select it below the follower in **Lights**,
or override the default in **Edit → Follower lights** on a playlist item.

To try output on real lights, enable **LAN Control** for each follower in Govee Home.
Select **Play on followers over LAN** and **Save**. Then select the scene title at the top
or the tile on its playlist row. The app sends the **Whole light** color with Govee's LAN API (UDP
ports 4001-4003) at up to two changes per second. The computer must be on the same network
as the lights. Left, center, and right are for preview only in this version.
A follower with a LAN effect or its own Govee scene ignores the timeline, from the item or
the group setting. To play the timeline on that light, set it to **Fixed colors** in the item's
**Follower lights**. The **Video timeline** heading shows whether the timeline plays and on
how many followers.
If the app cannot find a follower on the LAN, it uses that scene's fixed palette for that
light and reports the reason under **Activity**. The first search for a missing follower takes up
to 6 seconds. Until that follower answers, later searches take up to 1.5 seconds. If a LAN send
fails during playback, that light holds its last setting until the scene changes.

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

## Project structure

| File or directory | Responsibility |
| --- | --- |
| `app.py`, `server.py` | Start and stop the app, serve files, and handle HTTP requests |
| `config.py`, `groups.py`, `playlist.py` | Upgrade and store configurations, validate edits, and manage groups |
| `seasons.py` | Keep the playlists of a group and select one by date |
| `playback.py`, `effects.py` | Schedule shows, select follower output, and calculate frames |
| `power.py` | Prevent sleep while a show plays |
| `govee.py`, `follower_lan.py` | Send cloud and local network commands |
| `account.py`, `lights.py` | Read segment counts from the Govee account, save corrections, and test a light |
| `animation.py`, `captures.py` | Analyze media, and locate or remove saved clips |
| `backup.py` | Back up the playlists and saved clips after a change |
| `static/app.js`, `static/js/`, `static/css/` | Connect the dashboard to native browser modules and styles. No build step is required. |
| `static/fonts/` | The Figtree font and its license (SIL Open Font License) |
| `deploy/govee-app.service` | systemd user service template for Linux |

`GET /api/state` returns the configuration and playback status. Send the returned `version`
in the `X-Show-Version` header on the next poll to omit unchanged settings and playlists.
Use the group's `revision` for edits or deletion. A stale or missing revision returns
HTTP 409. Playlist changes use the entry ID, not the Govee scene ID or display name.
`playlist_id` selects the playlist to edit; the default is the playlist in use.
`POST /api/command` with the action `start`, `pause`, or `stop` controls all groups.

## Development and tests

Tests use simulated lights and temporary playlists. No Govee API key, physical lights,
or camera are required. Use Python 3.12 or later and Google Chrome. From the repository
folder, run:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m unittest discover -v
```

To use Playwright's Chromium instead of Chrome, run `.venv/bin/python -m playwright install chromium`
and set `PLAYWRIGHT_CHANNEL=chromium` for the test command. On Windows, use `.venv\Scripts\python`;
Microsoft Edge also works with `PLAYWRIGHT_CHANNEL=msedge`. GitHub Actions runs the tests
on Linux and Windows, and checks the browser modules, on pushes and pull requests. Run the tests on
a Mac before you push, because GitHub does not test macOS.
