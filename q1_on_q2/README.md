# Quest 2 SteamOS — Q1-SteamOS `libossdk` tracking + Touch model (`q1_on_q2`)

This folder is the standalone Quest 2 implementation built from **`nicolas-riera/Quest1-SteamOS`**'s
design and code (not a port of the Frame's `frame_controller` hacks):

- **Tracking daemon `q2track_ossdk`** (port of Q1's `q1trackd`, bionic `linker64` client): runs inside
  the Quest 2 Horizon OS 2.10 island chroot and talks directly to Meta's 2.10 `libossdk` /
  `libtrackingserviceclients` / `libheadtracker` — the same native API Meta's own apps use — for
  **head 6DoF pose**, **Touch 6DoF poses**, **buttons, touch, triggers, grip, thumbsticks**, and **haptics**.
  Publishes everything to `/dev/shm/q2ossdk` (tmpfs shared with SteamOS via the island's `/dev` rbind).
- **SteamVR driver `driver_q2hmd.so`**: Q2's panel/lens display model + Q1's `oculus_touch` controller model
  (`{q2hmd}/input/q2_touch_profile.json`, Q2 Touch render models, `ModelPose` offsets, Q1's `RotX(39.4)` +
  `(±0.7, 3.5, -4.0)` cm driver-from-head offset, local-frame angular velocity `vs=0.5`, `IgnoreSystemWhileMoving`).
- **Native SteamVR dashboard button** (Menu on left, Oculus logo on right — no `q2vrdash` helper needed):
  `/input/system/click` bound via our `q2_touch_vrcompositor_bindings.json` generated from **Q2's live SteamVR
  2.15.6** bindings (`ToggleDashboard` on click, `ToggleRoomView` on double click, `SystemButtonChord` on hold,
  `Recenter` on ~1 s hold, laser pointer on `/pose/tip`, trigger click, stick scroll, A/X home, B/Y back).
  Bindings are also selected automatically by the driver via `IVRSettings` (`SelectDashboardBindings`).

## Status — read this first (honest readiness)

| Piece | Offline build / RE status | Live-verified on Quest 2 hardware? |
|---|---|---|
| 2.10 `libossdk` ABI (`InputHub(2)`, `HeadTracker(8)`, `Controllers(6)`, `ControllerInput(1)`, `Haptics(1)`, `dlextinfo` loader) | Cross-checked directly against exact extracted 2.10 `.so` binaries and `trackinginterface_cli` (including `enumerateAll` deleter cleanup, `x8` sret rules, `Haptics` `s0` amplitude and no sret) | **Not yet** (USB data link was unplugged during preparation) |
| `build/q2track_ossdk` (25 KB, bionic `PT_INTERP=/system/bin/linker64`, `DT_NEEDED=libc.so,libdl.so`) | Compiles warning-free, ELF symbols/layouts `static_assert`-checked | **Not yet** |
| `build/driver_q2hmd.so` (42 KB, freestanding glibc, exports **only** `HmdDriverFactory`, links **only** `libc.so.6`, no libm/libstdc++) | Compiles warning-free with `-Wl,--no-undefined`, all 20 undefined symbols verified present in `libc.so.6` | **Not yet** |
| Touch profile / dashboard / legacy binding JSONs | Generated from Q1's Touch profile + Q2's live SteamVR 2.15.6 `vrcompositor` bindings; every path validated against `input_source` with 0 dangling or wrong-hand references | **Not yet** |
| RAM-only sideload package (`pkg/ram/`, 21 files), one-command `.bat` scripts, on-cue button/stick analyzer | Built; all shell scripts pass `bash -n`/`sh -n`, Python `ast.parse`, LF endings; on-device sha256 manifest verified at upload time | **Not yet** |
| Persistent `boot_a` image (`out/boot_a_q1touch_*/boot_steamos.img`) | Built **offline only**; kernel, cmdline, tail and all 887 untouched cpio entries byte-identical to pinned base `db5f9c09…`; ≤80 MiB | **Not flashed, not booted yet** |

**Bottom line:** Everything you need to sideload and try it is prepared and packaged, and the RAM-only path
cannot permanently change or brick anything (reboot reverts 100%). Because USB was unplugged while building,
**nothing has run on live hardware yet** — so please run the RAM-only tests below first and send back the log
folder (or tell me what happened) before flashing `boot_a`.

## What you need

1. Quest 2 booted into your **5cbc7f6 SteamOS** image (`kernel 4.19.325-cip132-st16-g5cbc7f696921-dirty`).
2. A **USB-C data cable** connecting the headset to this Windows PC (so the root serial console works —
   on your setup that's a `COM` port such as `COM5`, USB gadget `VID_1D6B&PID_0104`). Only Bluetooth COM ports
   exist while the USB data cable is unplugged, and the scripts will tell you if the Quest serial port isn't there.
3. Both Touch controllers woken up and paired. Never run controller/headset firmware updates or pairing tools.

## Step-by-step (recommended order)

All scripts are in `q1_on_q2\`. Double-click or run them in a terminal. Optional flags (e.g. `--port COM6`) are
passed through by every `.bat` (`RUN_RAM_TEST.bat --port COM5`).

### 0. Check connection (100% read-only)
```
CHECK_CONNECTION.bat
```
Confirms root shell, correct kernel, `/run` is tmpfs, `/var/lib/q2/nosteamframeid` absent, and shows unit states.
(If auto-detect picks the wrong COM port, pass `--port COM5` — or the port shown in Device Manager under Ports.)

### 1. RAM-only tracker + button/stick/haptic probe (no SteamVR, ~2–3 min)
```
LIVE_PROBE_BUTTONS.bat
```
What it does:
- Stops competing stock `q2-vr`/`q2-island` and stale `q2test-*` units and applies **runtime-only** masks to
  `q2-vr` and `q2-island` so they don't steal SyncBoss mid-test.
- Uploads `pkg/ram` to tmpfs `/run/q1q2`, verifies every file's sha256 on device plus `bash -n`/`ast.parse`.
- Starts the v14-based 2.10 island (`q2touch-island.service`) with all firmware blocks/watchdogs intact, and runs
  `q2track_ossdk serve 500` inside it. `q2metapose`, `hands.new` and `q2ctlinput` are disabled so nothing fights
  native libossdk poses/inputs. `imu210.py` (controller IMU FMQ feeder), stand-ins `report()` and
  `IDomainPowerGate` transitions are kept intact.
- Prints a native `probe` dump (raw bytes + decoded state for every interface, `InputHub` device IDs, handedness
  enums, button slots, stick `maxX/maxY`, IPD raw value).
- Runs **12 timed on-screen cues (~74 s)** — hold A, B, X, Y, Menu, Oculus, right trigger, left grip, right/left
  stick up, touch test — sampling `/dev/shm/q2ossdk` at **50 Hz on-device** and automatically checking which
  button bits / analog axes responded (`PASS`/`CHECK` per cue, plus observed bit numbers). If any bit differs on
  2.10, the exact bit number is printed right there.
- Sends a short haptic buzz to left then right controller through the live `/dev/shm/q2ossdk` → libossdk `Haptics(1)`
  path so you can confirm rumble by feel.
- Pulls all logs and `btn_cue_report.txt` into `q1_on_q2\logs\<timestamp>_probe\`. Leaves the RAM island running
  (or stops it with `STOP_RAM_TEST.bat`).

### 2. Full RAM SteamVR test (no flashing, reboot-reversible)
```
RUN_RAM_TEST.bat
```
What it does:
- Ensures RAM package is on `/run/q1q2`, starts the RAM island and waits for live libossdk head pose in
  `/dev/shm/q2ossdk` (does not blindly start SteamVR if head tracking never comes up unless `--force-vr` is passed).
- Starts SteamVR in a private mount namespace (`q2touch-vr.service`):
  - RAM `openvrpaths.vrpath` with `external_drivers: ["/run/q1q2/q2hmd"]`, RAM `steamvr.vrsettings` (user non-conflicting
    settings merged read-only; `oculus_touch` `CurrentURL_steamvrinput` keys pre-seeded), RAM `config` bind over
    `$SD/config`, RAM logs in `/run/q1q2/vrlogs` — **zero persistent config or log writes**.
  - SM8250 device-tree model bind, `cv` tracking driver tmpfs-hidden (its ARMv8.4 `stlurb` SIGILLs on Q2),
    `VK_LAYER_Q2_vrdisplay` Vulkan layer from RAM, `/opt/q2gpu` Turnip ICD (vrgpu default), `Q2VR_PHOTON_MS=32`,
    `Q2VR_VBLEAD_US=15000`, panel switched to **72 Hz** via `q2kms hz 72` (`PSCALE` scaling as in `q2vrtest`).
  - Touch controllers added **only after** Steam's `SetActionManifestPath` completes (+3 s via `/dev/shm/q2ctl-go`,
    fallback ~20 s) to avoid Steam's 1 s `SetActionManifestPath` timeout (`Failed to initialize SteamVR Input`).
  - `q2vrdash` is never started; native `/input/system/click` dashboard bindings do Menu/Oculus → dashboard.
- Monitors for 90 s (`--monitor N` to change), pulls `vrserver.txt` / `vrcompositor.txt` / monitor log into
  `q1_on_q2\logs\<timestamp>_ram_vr\`, and **leaves SteamVR running in RAM so you can use it**.

**In the headset, check:**
1. Smooth 6DoF head tracking (lean side to side, duck — not just turn your head).
2. Both Touch controllers appear as Touch controllers, aligned with your real hands. Live offset/pitch/velocity
   knobs if you want to fine-tune without rebooting (run from a second serial shell or PC):
   - Write `"<pitch_deg> <dx_cm> <dy_cm> <dz_cm> <vs>"` to `/dev/shm/q2-touch-fix` on device
     (defaults `39.4 0.7 3.5 -4.0 0.5`; e.g. `echo "39.4 0.7 3.5 -4.0 0.5" > /dev/shm/q2-touch-fix`).
   - If a button bit differed in the probe report, write 10 space-separated bit numbers
     (`AX AXtouch BY BYtouch sysL sysR stickClick stickTouch trigTouch thumbrest`, `-1` = default) to `/dev/shm/q2-btn-bits`.
   - Prediction lead: write microseconds to `/dev/shm/q2ossdk_ahead_us` (read by `q2track_ossdk` every 1 s).
3. Short-press **Menu** (left) or **Oculus** (right): SteamVR dashboard opens; press again: closes.
4. Double-click Menu/Oculus: room view; hold ~1 s: quick recenter.
5. Triggers, grips, A/B/X/Y, thumbsticks, thumbstick click, and dashboard hover/click haptics.

**To stop:**
- `STOP_RAM_TEST.bat` — stops our two RAM systemd units cleanly (panel restored to 90 Hz, island unmounts its
  read-only Meta dm/loop devices and APEX loops), and removes runtime masks so stock services are unmasked again.
- **Or simply reboot the headset** — every change from RAM mode is in tmpfs or runtime-only systemd state, so a
  reboot restores the headset **100% to its exact pre-test boot state**.

### 3. Persistent install (ONLY after the RAM test works)
Nothing in Steps 0–2 ever writes a partition. If and only if Step 2 works well on your headset:
1. Rebuild the offline `boot_a` image (optional — one is already prebuilt under `out\boot_a_q1touch_*`):
   `BUILD_BOOT_A.bat` (runs `build.py all`, `make_pkg.py`, `package_boot_a.py`; never flashes anything).
2. Reboot the headset into **fastboot bootloader mode on USB** (power off, hold Power + Volume Down; confirm
   `fastboot devices` lists it).
3. Run `FLASH_BOOT_A_AFTER_RAM_TEST.bat`:
   - Requires typing `FLASH-BOOT_A-AFTER-RAM-TEST` and then `FLASH BOOT_A`.
   - Verifies image sha256 against its `BUILD_MANIFEST.json` and bootloader `unlocked=yes`.
   - Runs **only** `fastboot flash boot_a <image>` — never `boot`, never `boot_b`, never `misc`/`xbl`/`abl`/`tz`/
     `dtbo`/`vbmeta`/`persist`/`super`, never erase/format/unlock/factory-reset.
   - Reboot yourself afterwards (`fastboot reboot`).
4. Once booted from persistent `boot_a`, the normal boot chain runs the Q1-Touch island (`libossdk` poses + inputs
   into `/dev/shm/q2ossdk` at boot) and your normal SteamVR launch (`q2vrtest` → updated `driver_q2hmd.so` with
   Touch JSONs installed into `/var/lib/q2/vr/q2hmd/resources/input/` and `q2vrdash` disabled unless
   `/var/lib/q2/enable_legacy_q2vrdash` is manually created).

**Rollback to previous `boot_a`:** in fastboot, flash your previous image back to `boot_a`:
```
fastboot flash boot_a "C:\Users\shiddypantz677\q2-steamos-setup\final_5cbc_20261225_141941\boot_steamos.img"
```
Never touch `misc` or Factory reset to roll back.

## Using ADB transport instead of serial COM (optional)
If you have ADB enabled on the SteamOS rootfs: pass `--adb` (and `--adb-serial <id>` if needed) to any command, e.g.
`python -X utf8 -B sideload_q2.py probe --adb`. Default is serial COM (`--port COM5` or auto-detected non-Bluetooth
USB serial port, preferring `VID_1D6B&PID_0104`).

## Files in this folder
- `build.py` — cross-builds both ARM64 ELFs on Windows with clang/lld and verifies their dynamic linking.
- `src/q2track_ossdk.c`, `src/q2ossdk_shm.h` — bionic `libossdk` client + seqlock shared-memory ABI.
- `src/driver_q2hmd_q1.cpp` — freestanding SteamVR driver (`Q2Hmd` + `Q2Touch` + Newton lens inverse + haptics).
- `src/resources/input/` — `q2_touch_profile.json`, `q2_touch_vrcompositor_bindings.json`, `q2_touch_legacy_bindings.json`.
- `make_pkg.py` — generates `pkg/ram/` (RAM island + VR scripts) and shared `patch_island_texts(persistent=...)`.
- `sideload_q2.py` — PC orchestrator (`check`, `probe`, `run`, `stop`, `pull-logs`, `haptic`).
- `q2link.py` — self-contained serial + adb transport (sha256-verified push/pull).
- `package_boot_a.py`, `flash_boot_a.py` — offline `boot_a` builder and guarded `boot_a`-only flash helper.
- `pkg/ram/` — ready-to-upload RAM package (21 files, `MANIFEST.sha256`).
- `logs/` — per-run pulled device logs and button-cue reports land here.
- `NOTICE.md` — full attribution, licences, and safety invariants.
