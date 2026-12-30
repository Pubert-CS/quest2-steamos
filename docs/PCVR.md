# PC VR over the USB cable

Plug the headset into a Windows PC and SteamVR on that PC shows up in it. The PC runs the game, the headset shows it: Valve's own PC streaming (the one the Steam Frame uses), over a network link on the USB cable. Nothing is installed on the PC. Off by default, and new (desk-441): see [what was tested](#what-was-tested).

## Connecting

**Once:**

1. On the headset, switch it on and restart: `sudo touch /var/lib/q2/pcvr`
2. On the PC: install Steam and SteamVR, and log in to the **same Steam account** as on the headset.
3. Plug the headset into the PC with a USB data cable and put it on. The first time, Steam shows a PIN in the headset: type it into the window Steam opens on the PC.

**From then on:** start Steam on the PC and plug in the cable. The headset asks **"Connect to SteamVR on your PC?"**: point at *Connect* or *Not now* with a controller and pull the trigger, or, without controllers, look at it and tap a volume button. A tap on the power button is *Not now*. SteamVR on the PC doesn't have to run, the headset starts it, and only after *Connect*. The picture changes from the headset's own SteamVR to the PC's within a few seconds. Wi-Fi isn't needed.

**To leave:** pull the cable, or end the stream in Steam's menu. The headset's own SteamVR is still running underneath. A stream you end yourself stays ended until the cable is plugged in again.

The question closes after 20 s, which counts as *Not now*; while the headset lies still it stays. After *Not now* it comes back when the cable is plugged in again, and Steam's menu can start the stream at any time. After *Connect* there is no new question until the cable is out or you end the stream.

Without the question, as before desk-445: `echo auto | sudo tee /var/lib/q2/pcvr`, then restart. `manual` instead of `auto`: never by itself.

While a VR game runs on the headset itself, nothing starts by itself.

**Two menus, one button each,** while the PC's picture is there:

| Button | Opens and closes |
| ------ | ---------------- |
| **Right** controller, Oculus button | the headset's own Steam menu |
| **Left** controller, Menu button | the SteamVR menu of the PC |

Opening one closes the other. Without a PC both open the headset's menu, as always. Holding either for 1.2 s recenters.

## If it doesn't start

`q2pcvr status` on the headset shows the state and the last log lines (`/var/log/q2/pcvr.txt`). `q2pcvr start` and `q2pcvr stop` do it by hand.

| The log says | Do this |
| ------------ | ------- |
| `Steam on the PC is not ready` | Steam on the PC isn't running, is offline, or has no SteamVR. Steam logs the PC out ("Session Replaced") when the same account logs in elsewhere: restart Steam on the PC |
| `Steam has not seen Steam on the PC over the cable yet` | Another account on the PC, or Remote Play is switched off in Steam's settings there |
| `no answer yet (a PIN ...)` | Type the PIN from the headset into Steam on the PC |
| `the PC did not accept the network function` | Windows 11 has the driver (`UsbNcm Host Device`). Windows 10 may not; the serial shell keeps working |

- **Colour fringes near the edge of the lenses:** with PC VR switched on, SteamVR on the headset corrects the lenses for all colours alike instead of red, green and blue separately. Its colour conversion for the PC's picture only exists in that mode; without it the picture is purple.
- **No sound:** check the headset's volume first (volume buttons).
- **Play area:** the headset driver no longer supplies a made-up play area or collision bounds; SteamVR-native room setup on the headset remains available, and the driver logs room calibration as uncalibrated. Experimental file-driven calibration is gated out of production builds. **It doesn't know your walls.** Whether PC VR activates on real hardware without a synthetic play area is unknown: the tests below used the removed fake bounds, so activation with no synthetic bounds has not been verified.
- **Security:** while PC VR is switched on, Steam on the headset opens its debug port (8080, on the headset itself only). Every program on the headset can control Steam through it.

## How it works

| Part | What it does |
| ---- | ------------ |
| `q2usbnet` | Adds a network adapter (NCM) to the USB gadget, next to the serial shell. Headset 10.86.200.233, PC 10.86.200.234 by DHCP, without a gateway, so the PC's internet stays where it is |
| `q2pcvr` | The service: follows the cable, has the question shown, asks Steam to stream (the same steps as its "Stream VR" button), ends the stream when the cable is out for 5 s, gives the user access to the decoder, sets up the microphone. When the USB network stops sending (seen after the plug was moved), it connects it again and restarts the stream. Gives the client's threads the four fast cores and real-time priority |
| `vrlink-env.sh` | Hooked into Valve's `run_vrlink.sh`: GPU driver, decoder library, and with the PC on the cable only the cable: Valve's client also sent a part of the pictures over Wi-Fi, and they waited for it |
| `libq2vdec.so` | Lets Valve's client, written for the mainline Linux video decoder interface, use the Quest's decoder (`msm_vidc`). Also starts a new decoder session underneath when the size changes or the decoder's firmware crashes; Valve's client doesn't notice. Also hides Wi-Fi from the client while the cable is used, and gives it a 32 MB receive buffer (2 MB overflowed) |
| `q2vrtest` | With the setting: SteamVR's `enableSimplifiedShaders` and `enableAchromaticDistortion`, and two lens shaders of our own. The PC's video reaches SteamVR as raw YCbCr with the sharp middle beside the coarse whole; only the lens shader turns that into a picture |
| `q2pcvr.frag` | Those two shaders. SteamVR's own ones make the picture too bright (gamma applied twice), and purple behind an open menu. Replaced only when SteamVR's files are the versions we know, and put back when the setting is off |
| `driver_q2hmd.so` | With the setting: frame rate and play area as the PC wants them. During a stream (`/dev/shm/q2pcvr.on`) SteamVR doesn't get the two menu buttons |
| `q2vrdash` | Shows the question (`q2pcvr` asks through `/run/q2req/pcvr`, the answer comes back in `/run/q2req/pcvr-answer`). During a stream: the two menu buttons. The PC's menu is opened by a message to Valve's client (`remote_dashboard_toggle`). That client also opens the PC's menu whenever the headset's opens; `q2vrdash` closes it again |
| `libq2vrdisplay.so` | Lets go of shared textures nobody uses any more. SteamVR's compositor keeps every one for good; with the decoder's pictures, the headset ran out of memory after a few streams. `/var/lib/q2/nofdclean` switches this off |

Decoder test: `image/src/pcvr/test_q2vdec.c` (run on the headset, with random restarts, lost and damaged pictures, size changes, and streams that begin in the middle). Everything that needs no headset: `tools/test_q2pcvr.py`. Shaders: `tools/build_pcvr_shaders.sh`.

## What was tested

On one Quest 2 with a Windows 11 PC, a USB 2 connection (480 Mbit/s), 72 Hz, **with the headset lying on a desk** (these runs used the driver's old made-up 4 x 4 m play area; the current driver supplies no synthetic bounds, so PC VR activation without them remains unknown on hardware):

- Starts by itself after a cold boot, after plugging in, with SteamVR closed on the PC, and with Wi-Fi off.
- The PC sees the headset with live head poses (about 400 a second) and two tracked controllers.
- Of the 451 frames in one stretch, 413 were shown without a problem (counted by SteamVR on the PC). With nobody wearing the headset, SteamVR then goes to standby.
- Cable off and on again (simulated in the headset) during a stream: ended after 5 s, the headset's SteamVR went on, streaming again 2 s after the PC was back.
- Decoding: 10 ms median for 1536 x 6144. It recovers from a crash of the decoder's firmware in about 60 ms, plus the wait for the next full picture.
- Network over the cable: 330 to 370 Mbit/s, 0.7 ms there and back.
- Colours (desk-442): a test card in the PC's SteamVR, read back from the headset's panel: white, gray, red, green, blue, yellow, cyan and magenta right, with and without the headset's menu open.
- The two menu buttons (presses written into the controllers' shared memory): each opens and closes its own menu, never both; without a stream both open the headset's.
- USB network that stops sending (blocked on purpose): connected again after 8 s, streaming again 6 s later.

- Smoothness (desk-443), over USB 3 with the head pose moved by a program: 1,081 pictures in 15 s, none lost or late, 4 with a head pose that was off (counted by SteamVR on the PC). Three starts with SteamVR closed on the PC: no decoder stop and no lost packet, where there were one or two stops of 2 s and about 4,200 lost packets each time.

**A loose or worn cable** shows as stutter with short drop-outs: `dmesg | grep USB_STATE` then lists many `DISCONNECTED` lines. Seen here with a connection that only ran at USB 2 speed. Plug it in again, or use another cable or port.

**Not tested:** the question before connecting (desk-445: only on a PC, with a simulated SteamVR), anything seen through the lenses since desk-442, a game, buttons, sticks and vibration on the PC, sound and microphone by ear, sleep during a stream, 90 Hz, Windows 10, and the delay from movement to picture.
