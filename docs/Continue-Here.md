# Quest 3S port: continue here

Updated 2027-01-01. Branch `3S`, with `main` of 2026-12-29 (`f115c61`) merged in. Goal: everything the Quest 2 port does, on a Quest 3S (`panther`).

## State

- **SteamOS runs on the Quest 3S (2026-12-29)**, with the desktop and Steam's sign-in screen drawn by the GPU, sound, Bluetooth and Wi-Fi (connected, 5 to 10 MB/s). Battery, Wi-Fi, Bluetooth, sound, the PC window and the saved log start by themselves. What works and what does not: `docs/Quest3S-Drivers.md`.
- **Nothing has been flashed.** The kernel and the start-up image come from RAM (`fastboot boot`), the disk comes from the PC over the USB cable. A restart brings Quest OS back; SteamOS does that by itself after 240 minutes, or when the PC stops answering for 90 s. It starts straight in SteamVR (about 50 s until Steam is in it); off: `touch /var/lib/q3s/noautostart`.
- **SteamOS without a PC** (asked for again on 2027-01-01): images `look`, `copy` and `run` are built and everything up to the erase is ready; steps in "SteamOS without a PC" in `docs/Quest3S-Drivers.md`. `--storage copy` erases Quest OS's apps and data: only after a clear yes. Saves of two games are in `Downloads/SteamOS-Frame/quest-backup-2026-12-29`.
- **New on 2027-01-01:** view of the room, hand tracking, the PC's microphone, lens shaders for PC VR, Gorilla Tag's Quest version installed (it had been streamed from a PC without SteamVR), the pointer turns with the controller's own sensors when the cameras lose it, and starting SteamVR wakes a sleeping headset (before, the screen kept showing old text).
- Kernel: `build-quest3s-kernel.yml` (all 268 drivers), patches `patches/q3s-*`. In use: run 52532151147, with the packet block and `q3s-ncm-lost-timer.patch`; no USB hang seen with it so far, which does not prove the repair.
- **Names on the headset are `q3s...`, not `q2...`** ("Names" in `docs/Quest3S-Drivers.md`). Do not start an image from before the rename on this disk: the old and the new services would both run.

| File | What it does |
| --- | --- |
| `quest3s/pack_ramtest.py`, `quest3s/init-ramtest` | The image for `fastboot boot`: loads the drivers, sets up USB, gets the disk; with `--steamos` it goes on into the port's own `/init` |
| `quest3s/steamos-root.sh` | What is different in SteamOS on a 3S: services, firmware, sound output |
| `quest3s/hardware.sh`, `sound.sh`, `q3stone.c` | Start battery, Wi-Fi and Bluetooth; the speakers |
| `quest3s/q3nbd.c`, `tools/q3s_serve.py` | The disk from the PC, and the headset's log into `quest3s/logs/`. A dropped USB connection is taken up again (up to 90 s); before 2027-01-01 it sent the headset back to Quest OS. At the start it drops for 4 s when the charger's firmware (ADSP, `pmic_glink`, UCSI) comes up and takes over the USB port: log of 2027-01-01 15:00, seconds 54 to 59, and cut for 10 s on purpose with SteamVR running: 90/s and `accept.py state` 0 bad afterwards |
| `tools/q3s_start.py` | Starts SteamOS and serves its disk in one command; tries again when the boot menu loses commands |
| `quest3s/remote.py`, `tools/q3s_remote.py` | The headset's desktop in a window on the PC, with mouse and keyboard |
| `quest3s/pack_island.py`, `quest3s/island-inner.sh` | Meta's tracking services: the archive with their files, and the script that runs them, as a 75 s test or `live` |
| `quest3s/q3sdirect.c` | Vulkan layer for gamescope: its pictures go to the lens warp (`q2gpuwarp` in `image/src/init/init`) without the CPU |
| `quest3s/q3camera.c` | Asks Meta's sensors service for the colour cameras' pictures and counts them |
| `quest3s/room.c`, `room.py` | The view of the room: the cameras' half in Meta's services, SteamVR's half |
| `quest3s/hands.c`, `barehands.py`, `ctlimu.py` | Bare hands as pointers; the pointer's direction while the cameras do not see a controller |
| `quest3s/sharp.c` | OpenXR layer for Android games: no foveation |
| `quest3s/mic.py`, `tools/q3s_mic.py` | The PC's microphone over the cable |
| `quest3s/check.py` | The guided check of everything that needs hands |
| `quest3s/accept.py` | The acceptance test without a person: made-up movement and buttons through to SteamVR, sleep, Wi-Fi, restart |
| `quest3s/wear.py` | Recentering (menu button held, extra button, first time put on) and waking when it is picked up |
| `quest3s/storage.sh` | SteamOS on the headset's own storage |
| `quest3s/adb.sh`, `tools/q3s_adb.py` | adb over the cable: shell, files, a picture of the desktop ("adb" in the driver table) |
| `tools/q3s_rates.py`, `tools/q3s_gpucompare.py` | Measure all refresh rates; compare what the GPU draws with a PC graphics card |
| `tools/test_quest3s.py` | Checks all of it without a headset |

## Next steps

What works and the proof for it, row by row: [Quest3S-Acceptance.md](Quest3S-Acceptance.md). `quest3s/accept.py all` repeats it without a person (from about 15 % battery).

1. **With the owner:** look up and down and turn the head in Gorilla Tag (see "Head tracking" below); wave both controllers in view for 10 s (the pointer's correction learns from that: `/var/lib/q3s/ctlimu_*` appear); put them down and use bare hands; look at "Room view" in Quick settings. A controller that lies still sleeps after about 7 minutes ("Cam ahead of IMU" in `tracking.log` is only that); whether the left one comes back to Meta's tracking after a button press has not been seen.
   Android apps could not start at all on the 3S before 2027-01-01 18:05: Lepton's Android got no `/dev/dma_heap/system` (the Quest 2 has `/dev/ion`) and so no graphics memory. Fixed in the Lepton edits in `init`; Android starts since. `apk.py` also runs on the 3S now, and starts apps whose start screen is only an alias. Wake the headset first: asleep, gamescope is stopped and Android waits for it forever.
   **Gorilla Tag runs on the headset** (2027-01-01 19:36): in a room, 90 pictures a second, GPU 35 to 43 % at 545 MHz, about 85 s to start. Steam's "Next up" gives up after 60 s, the game comes anyway. Memory is nearly full (0.6 to 0.9 GB left, 2.3 GB swapped).
   **It was blocky, for three reasons:** Valve's foveation layer, the game's own request for foveation through OpenXR (both need eye tracking), and the port's 70 % resolution for games. Off now: the Lepton edits in `init`, `quest3s/sharp.c`, `gamescale=100`. Checked in a lens picture: small signs can be read. `touch /var/lib/q3s/fovea` brings foveation back. The driver's own switch (`TU_DEBUG=nofdm`) crashes the game in `xrDestroyFoveationProfileFB`.
   **Head tracking:** the owner said the ground comes along when looking up. The driver predicted with 75 % of the turn rate (a Quest 2 value). In 70 s of the owner's own movement (up to 292 degrees/s, 27 ms ahead) the picture trailed the head by 0.51 degrees, error 0.66; with 100 %: -0.06 and 0.40. Default on the 3S now (`/var/lib/q3s/predict`, works live). Whether it feels right: ask the owner. Not settled: `metapose.c` puts the eyes 7 cm above the tracked point, measured on a Quest 2.
   **Microphone in Gorilla Tag:** the game's recording stream is connected to `q3s_mic` (seen while it ran, not muted). It stays silent until `python tools/q3s_mic.py` runs on the PC; a voice heard by another player is still to be checked.
   **PC VR without Steam's debug port** (closed on the 3S on purpose): Steam accepts a PC's invitation by itself when no game runs on the headset (`OnVRStreamingInvitation`), and the PC seems to send it only when SteamVR starts there. Not seen working yet.
   **Discord:** Meta's Quest app (`com.discord` 357017) installs and starts, then ends at once: it needs Horizon OS's `HorizonPlatformCore`. Discord has no Linux version for ARM. Left: discord.com in a browser as an app. Flathub's list does not load ("public key not found").
2. **PC VR:** SteamVR is on the PC since 2027-01-01. `/var/lib/q3s/pcvr` is on and SteamVR's menu draws with it at 90 a second. Next, when nobody is playing: "Stream VR".
3. **No PC:** ask, then steps 2 to 4 of "SteamOS without a PC".
4. `accept.py settings` measured no picture rate because SteamVR's server often starts twice after a restart ("fatal stalled cross-thread pipe", the second one works, 90.0 a second) and then writes to `vrdash.txt`. It reads both files now; to run again. Bluetooth: 60 times off and on without a fault, and a hung chip is back after 46 s.
   Never tried: the "+" desktop, Discover, SSH, pairing something with Bluetooth, a USB device, a stronger charger. If Meta's tracker crashes it only comes back with a restart of SteamVR. In a dark room the tracker has no position ("Images too dark").
5. **Sudden restarts:** one was the PC's drive standing still (limit now 90 s; the PC's drives are 97 % full). Three older ones are not explained; since the colour cameras stay off there was none in 2838 s asleep and 2430 s with the picture on.
6. **Colour cameras** work (60 pictures a second, "Colour cameras" in the driver table). Open: look at a picture by eye (it shows the room: ask first), and give them to Linux programs as a normal camera.

Private files with this headset's calibration (serial number inside, never commit): `Downloads/SteamOS-Frame/calibration`.

## Tried, and why it failed

| What | Why |
| --- | --- |
| Wi-Fi "wrong key" | The password did not get through the headset's own window correctly; sent from the PC it worked at once |
| Wi-Fi joins but no answer from the router | Bluetooth's half of the chip was on during the first connection |
| Wi-Fi sees the network but never joins (runs 12:48 to 13:33 on 2026-12-29) | The driver made up a new address at every start, and Steam had tied the saved network to one of them (`client_networkmanager.txt`: "Upgrading connection"). `hardware.sh` now gives the driver one kept address in `wlan_mac.bin`. It must not start with `02`: the driver turns that into `00` |
| The sensors service ends when the colour cameras switch on | `libqmcl.so` and `libcamxtintlessalgo.so` were missing in the archive; `pack_island.py` now packs them |
| A program of ours stops with "Failed to clone native_handle" | `native_handle_clone()` in `shim.c` looked libcutils up, which finds nothing when the program loaded it with `dlopen()`. It now makes the copy itself; `tools/test_handle.c` fails with the old library and passes with the new one on the headset, and `q3camera` works with it |
| Making a new disk with SteamOS's `mkfs.btrfs` | Linux 5.10 mounts it read-only at best (`block-group-tree`); copy the working disk |
| 3D windows stayed black (fixed 2026-12-29) | `GALLIUM_DRIVER=zink` in this Mesa draws a frame and drops it, `MESA_LOADER_DRIVER_OVERRIDE=zink MESA_VK_WSI_DEBUG=sw` works; see "Desktop on the GPU" in the driver table |
| Steam dies at the start with the repaired OpenGL settings | Its browser must not get `MESA_LOADER_DRIVER_OVERRIDE`; the wrapper removes it |
| Cameras stay off, tracker in "Standby" | `trackingfidelityservice` was missing; see "Meta's tracking" in the driver table |
| Controllers connected, but 0 motion samples | Meta's library threw them away without its update file; see "Meta's tracking" in the driver table |
| `vkcube-wayland` in gamescope stopped after a few pictures | A bug in the Vulkan layer of gamescope 3.16.30, repaired in 3.17.4. The image brings the newer layer, only for Wayland programs (`VK_IMPLICIT_LAYER_PATH=/opt/q3s/vulkan/wayland`): with it as the normal one, Steam's desktop screen was black |
| Steam's web helper started through a link with the name gamescope looks for | Chromium takes its name from the real file, so it was `steamwebhelper.q2real` again |
| The GPU picture path falls back to the CPU | Its self-test compared the one pixel under the mouse pointer; it now looks around the middle |

## Frame rate of the desktop (goal: 60 pictures a second, reached 2026-12-29)

Steam's sign-in screen, measured for 65 s (before) and 35 s (after) with the same program. A run of 5 minutes with the PC window open stayed at 89.9, slowest 1 % 61 to 66, longest wait 33 ms, memory steady:

| | Before | After (90 Hz) | After (60 Hz) |
| --- | --- | --- | --- |
| Desktop, pictures a second | 21.7 | 89.9 | 59.9 |
| Slowest 1 % / longest wait | 14.2 / 87 ms | 66.4 / 20 ms | 39.6 / 39 ms |
| CPU, of 6 cores | 3.9 | 2.3 | 1.9 |
| GPU | 36 % at 285 MHz | 78 % at 421 MHz | 67 % at 285 MHz |
| Battery | -1.42 A | -1.63 A | -1.06 A |
| Window on the PC | 4.0 | 62.1, longest wait 29 ms | not measured |

- **Steam in gamescope** (`q2steam` in `image/src/init/init`, 3S only): a window as big as the desktop, everything on the GPU, one copy to Xvfb at the end. It needs `-cef-use-vulkan`: without it Chromium stops with `EGL_BAD_CONFIG` and Steam draws on the CPU (6.6 a second). Off: `touch /var/lib/q3s/nogsdesktop`. Rate: `/var/lib/q3s/deskhz` (90). If Steam ends within 90 s it goes back to the old way until the next boot (tested).
- **Window on the PC**: JPEG at half size, port 10812. Needs Pillow. An older window (port 10811) stays empty: close it and start `tools/q3s_remote.py` again.
- **Measuring**: `DISPLAY=:0 /opt/q3s/remote 65` on the headset, `python tools/q3s_remote.py 60` on the PC.
- Not measured: signed in to Steam, a game.

### Without the CPU (2026-12-29)

gamescope and the lens warp now open the same pictures in the GPU's memory (`quest3s/q3sdirect.c`). Same SteamOS run, 33 s each:

| | Through Xvfb | Straight |
| --- | --- | --- |
| Pictures a second | 89.9 | 89.9 |
| Slowest 1 % / longest wait | 68.8 / 20 ms | 68.5 / 22 ms |
| CPU, of 6 cores | 2.2 (without the measuring program's 0.3) | 1.7 |
| GPU | 84 % at 421 MHz | 72 % at 350 MHz |
| Battery | -1.72 A | -0.93 A |

So it is not faster, it costs less. One run each, and the chip was 12 °C cooler in the second one, so take the battery number as a rough one.

Getting from 82 to 89.9 took three things, each measured by itself:

| Change | Pictures a second | Slowest 1 % |
| --- | --- | --- |
| Nothing | 82 to 85 | 32 to 37 |
| Lens warp in the GPU's first lane (`TU_KGSL_PRIO=1,1,1,9`) | 88.6 | 40 |
| Also gamescope hears 5 ms later that its picture is shown (4 ms: the same; 7 ms: 87.4) | 89.8 | 57 |
| Also the GPU at 350 MHz or more while this is on | 89.8 | 72 |

- It goes back to Xvfb by itself with another window on top, with the window on the PC open (60.6 a second there), and when gamescope ends. Off: `touch /var/lib/q3s/nodirect`, then `q3sdisplay gpu`.
- The packed image from cold: straight from the first minute, 89.2 a second (slowest 1 % 39 to 48) in the first three minutes. After `q3ssteam restart` the same warp program took the new gamescope's pictures by itself: 89.4, then 89.9 (55, then 65). gamescope crashed once while it was being stopped for that restart, on a pointer it had already cleared, in its own code; Steam started again normally.
- `/opt/q3s/remote` sees no pictures while this is on; its "panel:" lines have the numbers.

### SteamVR (2026-12-29)

Steam's sign-in page in SteamVR at 90 Hz, pictures a second on the panel over 10 s:

| Lowest GPU speed | Picture size | Pictures a second |
| --- | --- | --- |
| 285 MHz (it chose 317) | 1248x2380 | 60 to 64 |
| 456 MHz | 1536x2928 | 82.7 |
| 545 MHz | 1536x2928 | 90.0 |
| 599 MHz | 1536x2928 | 90.0 |

- `q2gpuwarp` sets 545 MHz while SteamVR has the panel. `steamos-root.sh` writes the 3S's settings once: 90 Hz, 80 % size, Touch Plus controllers (`/var/lib/q3s/vrhz`, `panelscale`, `ctlmodel`).
- The left eye is on the lower half of the panel, as on the Quest 2. The port asked for the Quest 2's name there, so on the 3S the eyes would have been swapped.
- Wait half a minute between stopping and starting SteamVR. Steam restarts itself both times, and SteamVR ends if Steam goes away while it starts ("pipe is disconnected").
- Measuring: `grep flips/10s /var/log/q3s/vrlogs/vrserver-stdout.txt`. With `touch /var/lib/q3s/stayawake` it draws with nobody wearing the headset.

## What differs from the Quest 2

| Part | Quest 2 | Quest 3S | Work |
| --- | --- | --- | --- |
| Chip | SXR2130 (kona), 8 cores, 6 GB | SXR2230P (anorak), 6 cores: 0-1 up to 2.05 GHz, 2-5 up to 2.36 GHz, 8 GB | New CPU placement; there are no cores 6 and 7 |
| Kernel | 4.19, most drivers built in | 5.10.252, 266 modules | Stock lacks devtmpfs, user/PID namespaces, SysV IPC, file handles and btrfs, so it can't run systemd. Ours has them; output has to be built outside the source tree (`O=`) |
| Boot image | Header v2 with device tree, 80 MiB | Header v4, 96 MiB; device tree and first drivers in `vendor_boot` | `inject_boot.py`, `flatten_boot.py`, `rebase_boot.py`, `patch_dtb.py` only know v2 |
| GPU | Adreno 650 | Adreno 740v3, up to 690 MHz; `a740v3_sqe.fw`, `gmu_gen70200.bin` | Turnip patches and firmware names; `q2-dmabuf-sync-file.patch` needs a 5.10 version |
| Panel | Both eyes stacked, 4916 lines at 90 Hz | Both eyes stacked, 1920x3664, 4915 lines at 90 Hz; 72/80/90/96/100/120 Hz by front porch | `q2kmsd` timing checks. `q2-display-vtotal` is probably not needed |
| Tracking | Meta's services in `q2island` | Same services, firmware 2.10 paths (`/odm/bin/trackingservice`), slot B | Start from `island_fix_2_10_rev2/v14`. Partition names end in `_b` |
| Lenses, IPD | Quest 2 model | Same lens numbers as the Quest 2 (read from Meta's program); the desktop's formula was wrong, fixed for the 3S | New lens model in `driver_q2hmd` |
| Cameras | 4 tracking | 4 tracking + 2 colour | Later |
| Wi-Fi, Bluetooth, sound | QCA6390, Kona sound modules | `cnss2` + `wlan`, `btpower`, WCD938x/937x, MAX98388 | Rebuilt by the kernel workflow |

## Rules for the 3S

- Prefer `fastboot boot` (RAM). The bootloader allows it when unlocked. Its only write is to clear the "unbootable" flag of the active slot (read from the disassembly of `CmdBoot`).
- If something has to be flashed: `boot_b` only. Slot A is marked unbootable and holds other firmware; never switch to it.
- Never write `persist`, `keystore`, `spunvm`, `xbl`, `abl`, `tz`, `vbmeta` or `super`, and never relock. Mount `persist` read-only: it holds factory keys that can't be made again.
- Installing to `userdata` erases Quest OS data. The way back, proven on 2026-12-27: stock `boot_b`, then "Factory data reset" in stock recovery. Never `fastboot erase` or `format` on `userdata`, `metadata` or `vision`.

## Good to know

- Anything put behind `vendor_boot`'s ramdisk has to start with 4 zero bytes (or be LZ4 "legacy" itself).
- `panic=10` did not bring the headset back after that hang: hold the power button.
- Never run `q3slogo`, `q3scharge` or `qscreen -S` on a 3S as they are: they write to the Quest 2 splash address `0x9c000000`. The 3S splash is at `0xbfc00000`, 0x7e90000 bytes.
- The bootloader leaves the panel at 90 Hz. A legacy SETCRTC with exactly that mode fails with EINVAL ("active without enabled"). An atomic commit with `MODE_ID`, `ACTIVE` and both planes works, also after the output was off.
- Load drivers with their options from `/proc/cmdline`: `insmod` ignores them, `modprobe` reads them. Each headset can have another panel.
- `msm_drm` waits `/sys/class/firmware/timeout` seconds for a panel file before the display appears.
- Copying over the serial port: send at most about 24 KB at a time with a checksum; a 190 KB `base64` lost a few KB.

## Inputs

- Kernel source: `facebookincubator/oculus-linux-kernel`, branch `oculus-quest3s-kernel-master`, commit `2b9ef09509d0` (build 406924.2300.610). One firmware older than the headset's; the published config differs from the running one in 6 options.
- Stock images: firmware `4183210031400610`. The RAM test needs its `boot.img`.
- `config/quest3s-kernel.config` and `config/quest3s-modules.txt` were read from the headset.
