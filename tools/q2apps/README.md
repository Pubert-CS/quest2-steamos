# Quest 2 device checkpoint

These are development sources for the Hollywood headset running the older SteamOS image. The image build does not install this directory. The service files assume the existing /opt/q2apps installation. The startup helpers target that image's generated launch scripts.

The optics helper expects the driver from commit 336eb3f at image/prebuilt/driver_q2hmd.so. The current branch includes a newer driver. Validate the newer driver on hardware before changing the expected hash. The web helper embeds the dashboard scripts from the earlier build.

Before publishing, test a cold boot, Steam dashboard and Touch shortcuts, capture and playback, recovery after a SteamVR restart, and frame timing in a game on Quest 2. Bare-hand tracking is unavailable. The Hands launcher needs to be checked against the new Headset tab.

`runtime.py` puts the display layer and pose reader of commit 8b25605 (copied to /opt/q2apps/runtime) in place of the image's older ones before SteamVR and the tracker start; they belong with that driver. `touch /var/lib/q2/stock-runtime` and reboot goes back. `deskidle.py` pauses the hidden desktop blitter during VR; newer images do that in q2kmsd. Neither has been through a reboot yet.

The frame timing lines in vrdash.txt repeat the last awake sample during standby. Use the "zero-copy: N flips" lines in vrserver-stdout.txt to see whether frames were shown.

`runtime.py` also makes two controller fixes the older image lacks: games on SteamVR's older input system got no input at all (SteamVR could not find `config/legacy_actions.json`), and left X/Y did nothing in games while right A also pressed X (now fed as the Frame's D-pad down/left, as in Valve's own Touch mapping). After changing it, use `q2vr stop` and `q2vr start`: with `systemctl restart q2-vr` the old Steam can start SteamVR again with the old settings.

`buttons.py` (drop-in `q2-buttons.conf` for q2-buttons.service, installed as `q2-buttons.service.d/power.conf`) makes the power button work on the older image: tap = sleep / wake, held 2 s = power menu, held 8 s = forced off. It runs `image/src/prof/q2buttons` and `q2sleep`, copied to /opt/q2apps (q2sleep executable). That image's q2kmsd cannot blank the planes and a backlight of 0 still shows a dim picture, so q2sleep switches the planes off itself through q2kmsd's own DRM file (`picture off` / `picture on again` in the log), then switches the panel off (CRTC ACTIVE=0). The backlight setting does nothing on this panel. Measured on USB: about 4.2 W awake, 2.4 to 2.7 W asleep with tracking on. Images with their own /usr/bin/q2sleep use their own.
