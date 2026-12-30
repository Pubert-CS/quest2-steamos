# Quest 2 device checkpoint

These are development sources for the Hollywood headset running the older SteamOS image. Since desk-455 the image brings the menu, the settings service and the APK starter itself, in `/usr/lib/q2apps` (`tools/q2apps_bundle.py` lists the files). The rest is not in the image: the service files here assume an installation by hand in /opt/q2apps, which then keeps its own services. The startup helpers target that image's generated launch scripts.

The optics helper expects the driver from commit 336eb3f at image/prebuilt/driver_q2hmd.so. The current branch includes a newer driver. Validate the newer driver on hardware before changing the expected hash. The web helper embeds the dashboard scripts from the earlier build.

Before publishing, test a cold boot, Steam dashboard and Touch shortcuts, capture and playback, recovery after a SteamVR restart, and frame timing in a game on Quest 2. Bare-hand tracking is unavailable. The Hands launcher needs to be checked against the new Headset tab.

`runtime.py` puts the display layer and pose reader of commit 8b25605 (copied to /opt/q2apps/runtime) in place of the image's older ones before SteamVR and the tracker start; they belong with that driver. `touch /var/lib/q2/stock-runtime` and reboot goes back. `deskidle.py` pauses the hidden desktop blitter during VR; newer images do that in q2kmsd. Neither has been through a reboot yet.

The frame timing lines in vrdash.txt repeat the last awake sample during standby. Use the "zero-copy: N flips" lines in vrserver-stdout.txt to see whether frames were shown.

`runtime.py` also makes two controller fixes the older image lacks: games on SteamVR's older input system got no input at all (SteamVR could not find `config/legacy_actions.json`), and left X/Y did nothing in games while right A also pressed X (now fed as the Frame's D-pad down/left, as in Valve's own Touch mapping). After changing it, use `q2vr stop` and `q2vr start`: with `systemctl restart q2-vr` the old Steam can start SteamVR again with the old settings.

`buttons.py` (drop-in `q2-buttons.conf` for q2-buttons.service, installed as `q2-buttons.service.d/power.conf`) makes the power button work on the older image: tap = sleep / wake, held 2 s = power menu, held 8 s = forced off. It runs `image/src/prof/q2buttons` and `q2sleep`, copied to /opt/q2apps (q2sleep executable). That image's q2kmsd cannot blank the planes and a backlight of 0 still shows a dim picture, so q2sleep switches the planes off itself through q2kmsd's own DRM file (`picture off` / `picture on again` in the log), then switches the panel off (CRTC ACTIVE=0). The backlight setting does nothing on this panel. Measured on USB: about 4.2 W awake, 2.4 to 2.7 W asleep with tracking on. Images with their own /usr/bin/q2sleep use their own.

`panel.py` shows the panel in SteamVR and `questui.py` draws its pages in the manner of the Quest's v50 menus: App Library, Quick settings, Camera, Gallery, Files and Settings. The drawing is our own, with no artwork from Meta, in Noto Sans. The picture is one permanent Vulkan image (`libq2tex.so` from image/prebuilt, source in image/src/q2tex, copied to /opt/q2apps): with `SetOverlayRaw` the panel vanished for a frame at every change. It needs the port's Vulkan layer (`Q2VR_LAYER=1`), without which SteamVR's shared semaphores crash this GPU driver. `tools/test_questui.py` checks the pages without a headset. Its Settings page writes `/run/user/1000/q2-set`; `q2-settings.path` then runs `settings.py` as root, which accepts only the listed files and values (`tools/test_settings.py`), and can restart SteamVR.

The menu has two styles, switched in Quick settings or Settings > Menu style (press twice; SteamVR restarts and closes the running game). **Quest**: our window with its title strip, plus our own bar (`local.quest.bar`, the second image of `libq2tex.so`) below it; SteamVR's bar and window buttons are hidden, and the controllers are shown as Quest 2 Touch. **Steam**: SteamVR's own bar and pages, our panel as one more tab in Steam's colours, and Steam Frame controllers. The choice is in `/var/lib/q2/uistyle` and the controller model in `/var/lib/q2/ctlmodel`. `settings.py` adds or removes one marked rule at the end of SteamVR's `systemui.css` and links the Frame models to where SteamVR looks for them; `runtime.py` repeats both at each start, since a SteamVR update undoes them. Only the models change: games see the same controller type either way.

Settings > **Headset** (the third Settings page, in either the Quest or Steam menu style) shows SteamVR Room Setup status from `room_setup.py`. The panel runs `python3 -B room_setup.py status` or `launch` only on demand, as a separate subprocess with an 8 s timeout and a single in-flight request; this is required because the helper shuts down its OpenVR client on exit, which must never touch the panel's own OpenVR session or render loop. The page reports the helper's actual availability and ARM64 state (**verified**, **unsupported** or **unverified**), scene state, and read-only Chaperone calibration. It is not a safety check, does not prove bounds match walls, assumes no walls, and is not Meta Guardian or passthrough. A status older than 30 s, a pending check, or a malformed/failed/timed-out helper result is not shown as launchable. **Launch Room Setup...** appears only when a fresh status says `launch_available`; it requires a second explicit **Confirm launch**, and the helper rechecks the current scene before LaunchApplication (refusing while a game is active). Launch errors and timeouts are shown, and launch is never automatic. `tools/test_questui.py` checks the page with mocked CLI results for failure/timeout, missing ARM, active game and both live styles; the PBR bundle already includes `room_setup.py`, and a hand installation on the older image copies it to `/opt/q2apps` beside `questui.py`.

Controller vibration: `q2haptics` in the image (docs/HISTORY.md, desk-455).

Controller models: SteamVR's Quest 2 models animate the stick from an input name our controllers do not have, so the stick never moved. `settings.py` makes copies of the models (`oculus_quest2_q2_left/right`) that listen to the right names.

`runtime.py` also replaces the silent sound output (`q2_silent`, a stand-in for before the speaker is up) that could stay the default for good.

Boot animation: `bootanim.py` (`q2-bootanim.service`) covers the flat desktop and its terminal in pure black while SteamVR starts, stops or restarts: the old Oculus logo in Quest style, the Steam Frame's film in Steam style, with their sounds. The files are made by `tools/make_bootanim.py` and belong in /var/lib/q2 (`bootanim-quest.q2a/.wav`, `bootanim-steam.q2a/.wav`); they are not in this repository because the logos and sounds are other companies'. The logo is placed at the calibrated per-eye lens centres: `q2desktop` passes the IPD slider's lens offset (82/6/-70 px) to the warp, the desktop margins are black, and `bootanim.py` raises the placement for the lens height. `q2desktop` starts Steam and writes `/tmp/q2glenv.done` before holding xterm until the animator releases the screen, so the hold cannot delay VR startup. On a normal internal desktop+VR boot the boot script also clears the bootloader splash to black with `qscreen` (without `-k`) instead of showing kernel text; USB/recovery/overlay boots, debug/test switches, desktop/Steam/VR off, and the explicit `q2_console=1` kernel command-line opt-in keep the kernel-log console. Kernel messages still go to `/dev/kmsg` and the existing USB diagnostics are unchanged. Diagnostics are in `/var/log/q2/bootanim.txt`, collected by `q2usbpc` (hold both volume buttons for 2 s or Ctrl+Alt+U, then connect USB; `Q2LOGS/0-SEND-THIS.zip`, serial 115200). If VR stays off or does not start within 150 s the desktop and recovery terminal show as before. The first seconds of a cold start before init (bootloader/kernel text from the boot image) are unchanged.

In Quest style, APKs load against a black background. Install void.png alongside loading.py and panel.py. Steam games keep their own loading screen.

`runtime.py early` (drop-in `q2-desktop-sound.conf`, installed as `q2-desktop.service.d/sound.conf`) takes out a wait that kept the speaker silent for 30 s after every start.

`runtime.py` also sets SteamVR's standby to 60 s without movement (its default of 5 s stopped the picture for a head held still, because it is not told that the headset is worn).

`scanout.py` reads the picture from memory SteamVR draws into again soon after. Black lines in captures of a moving picture went from about 80 % of the frames to between 12 and 57 %; they are only in captures, not on the display.

For the older Quest 2 image, copy the contents of the Q2VRDASH_EOF heredoc from image/src/init/init (LF, without delimiters) to /opt/q2apps/runtime/q2vrdash. The runtime hook checks both hashes before replacing the dashboard helper independently of the display and pose pair. The stock-runtime switch also disables this update.

## Touch capture shortcuts

`camera.py` reads the Touch fields that `q2headtrack` (the image init) and tracking-kit's `q2ctlinput` publish to `/dev/shm/q2ctl`: a seqlock `u32` at offset 0 and 16 little-endian doubles per hand at +8 (left) and +136 (right): counter, aim quaternion, angular velocity, trigger (0..1), grip (0..1), stick x/y, buttons (bit0 A/X, bit1 B/Y, bit2 stick, bit3 Menu/Oculus), touch bits, battery. The defaults are **Right grip + A** for a screenshot and **Right grip + B** to start or stop recording. The same labels are used by the Camera page, the desktop Camera window and the recording notification.

**Right Oculus (system) + Right trigger is not offered.** Bit3 is a real system input: the driver gives it to SteamVR as `system/click`, `q2vrdash` toggles the dashboard on a short press, and `q2headtrack` recenters the view when it is held 1.2 s. Trigger and buttons are also delivered to SteamVR and games. `camera.py` only observes `/dev/shm/q2ctl`; it cannot consume or suppress those events, and the shared buffer carries counters but no sample timestamps. So a system-button chord cannot be made safe here without changing the driver, dashboard helper or tracker.

Instead **Camera > Capture buttons** (in either menu style) lets each action be assigned any verified **grip + second input** chord: Left/Right grip with Left/Right trigger, A, B, X, Y or stick click. The choices are saved atomically to `~/.config/q2-capture-bindings.json` and picked up immediately by `camera.py`, without restarting. Guards reject duplicate chords, chords without a grip, unknown inputs, system-button tokens (shown as Oculus/Menu in the UI note) and the reserved **Left grip + X** (Files) and **Left grip + Y** (Camera) panel shortcuts; choosing the other action's chord shows a conflict message and leaves the file unchanged. `camera.py` also suppresses simultaneous or overlapping capture chords, fires only on the second input's press edge while its grip is held, and needs a release and fresh press after startup, config reload, a read error, a frozen file, a controller counter that stops changing for 1 s, or a reconnect. The panel keeps its normal navigation: Left grip + X/Y, plain A/B/X/Y, and left stick previous/next.

`camera.py` and `questui.py` import the module `capture_bindings.py`, so it must be installed beside them in both layouts: `tools/q2apps_bundle.py` includes it in the `/usr/lib/q2apps` image bundle, and a hand installation on the older image copies it to `/opt/q2apps` with `camera.py` and `questui.py`. `tools/test_q2apps_bundle.py` extracts the bundle into a clean staging directory, checks the image/build/repack wiring and the rewritten capture service paths, and checks that the staged `camera.py`, `questui.py` and `panel.py` import it without the source tree. `tools/test_capture_bindings.py` and `tools/test_questui.py` exercise the layout, detection, conflict guards, stale/duplicate/release sequences and panel labels with mocked data only; real-controller timing has not been checked on a headset. The panel and camera pages need `python3-cairo`, Noto Sans and `ffmpeg` from the SteamOS rootfs; `q2-settings` and `q2-apk` are not wired by PBR init, so the Settings page changes and the APK launcher are inert there until those hand-installed services (or a future reviewed service wiring) are added. Capture shortcuts and the Camera page's Capture buttons work without them.

## Quest APKs

Install **Lepton Development** from the Steam library once. Then open Files in the Quest panel and choose an `.apk`; it starts in VR in 30-35 s, up to a minute right after SteamVR has started or the first time (measured with one game: 34 s, 53 s right after a restart; about 140 s before). The panel shows the progress or the error, and the menu closes by itself when the game reaches SteamVR: the game loads about 10 s faster without it. From a root shell: `python3 /opt/q2apps/apk.py /home/steamos/Downloads/Game.apk`, and `systemctl stop q2-apk-game` ends it.

`apk.py` runs Valve's Lepton the way Steam does, with a private app ID per file name, so the install and the save data are kept. For these launches only:

- the app sees the real headset name (Unity's Oculus plug-in quits on anything else)
- the APK's Oculus OpenXR loader is replaced by SteamVR's, by build ID, with Lepton's own replacement list
- an OpenXR layer (`image/src/questapk`) covers what Meta's OVRPlugin expects of the runtime: its name, foveated and `RGBA8` eye images, and tracking spaces SteamVR does not have

An experimental compatibility workaround (`q2_pack_eyes`) is off by default. To opt in one app, add its decimal app ID to `/var/lib/q2/apk-pack-eyes`, one per line; it is used only if the APK's OpenXR loader also matches the known compatible build. The app ID is the number after `q2-` in `/home/steamos/Applications`, or, before the first start, can be computed from the file name:

    python3 -c 'import sys, zlib; from pathlib import Path; print(zlib.crc32(Path(sys.argv[1]).stem.encode()) | 0x80000000)' /home/steamos/Downloads/Game.apk

Remove that line (or the file) and start the app again to disable it. App IDs and save data do not change.

`lepton-patch.sh` is made from the image's `init` by `tools/make_lepton_patch.py` and redoes the port's Lepton edits, which are otherwise missing until a reboot after Steam installs or updates Lepton.

Limits: apps that need the Meta account, store or platform services do not work, nor do passthrough, hand and body tracking through Meta extensions. Memory is tight: large games swap.

Settings has three switches of their own: **Menu style**, **Controllers** (how they look) and **Quest app mode**. The last two follow the menu style unless they are set. Quest app mode decides the OpenXR an APK gets from its next start, without restarting SteamVR (`/var/lib/q2/xrmode`: match, oculus, steamvr):

- **Oculus**: SteamVR's OpenXR with a Quest 2's names, plus what Quest games expect and SteamVR lacks, done in the layer: Meta's raw and local-floor spaces, vibration envelopes and samples, aim and pinch from hand joints, colour space, timespec conversion. CPU/GPU levels and thread types are accepted, but the port sets clocks itself. This is not Meta's own runtime: passthrough, room, face and body tracking are not there
- **SteamVR**: SteamVR's OpenXR alone. Apps with Meta's OVRPlugin still get the "Oculus" name and the image fixes, since they refuse to start without, but none of the extra extensions

`tools/test_questlayer.c` tests the layer against a pretend SteamVR (build line in the file; it runs on the headset).

What makes games start faster and take input:

- `vrmem.py` (also in the image since desk-451, as `q2vrmem`) shrinks a 256 MB upload buffer that every SteamVR program holds (64 MB; 128 MB in the compositor): over 1 GB more free memory. Only the exact SteamVR files it knows are changed; `touch /var/lib/q2/novrmem` and reboot puts the originals back
- `driver_q2hmd.so` tells SteamVR whether the headset is worn (moved within the last 60 s). Without that a head held still cost the game its focus and with it the controllers. `Q2VR_WORN=0` turns it off. A headset lying on a table counts as not worn, so a game waits there
- `driver_q2hmd.so` also gives SteamVR a room calibration (floor 0, seated eyes at 1.6 m, walls 10 m away). Without one SteamVR's OpenXR LOCAL and LOCAL_FLOOR spaces were rolled by 180 degrees, so Quest games had their world upside down
- `runtime.py` keeps SteamVR from blocking the headset driver for good after one crash (`blocked_by_safe_mode`)

## Quest 2 tracker recovery on the older image

Install q2-tracking-recover.service under /etc/systemd/system and tracking-recovery.conf under /etc/systemd/system/q2-island.service.d, both mode 0644. Run systemctl daemon-reload. The older launcher returns success after cleanup even when the tracker died. The OnSuccess handler checks the crash markers, live log, fallback service and VR state before allowing one new start per boot. A manual stop, a healthy tracker and a kernel hang do not trigger recovery. The recovery can take tens of seconds while the old service releases the cameras. To disable it, remove the drop-in and reload systemd.

## Quest 2 tracking CPU test

On the older Hollywood image install tracking-cpus.conf in /etc/systemd/system/q2-island.service.d/ with mode 0644 and reload systemd. Pair it with apk.py from this revision. The service inherits CPUs 1?3 and 5 on its next start. Lepton launches with 0?4 and 6, leaving CPU 5 for tracking and 7 for SteamVR. Threads that set their own affinity can override these defaults. This is an experimental mitigation for a watchdog stall involving CPU 4. To undo it, remove only tracking-cpus.conf, restore the previous apk.py and reload systemd before the next boot.
