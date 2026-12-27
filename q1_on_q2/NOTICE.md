# Attribution and licences

This directory contains original work plus code adapted from two open-source projects.
No Meta or Valve binaries/libraries are redistributed in this folder; Meta's libraries and
trackingservice are used read-only from the headset's own partitions at runtime, and SteamVR
is loaded from the headset's own `/opt/steamvr`.

## Quest1-SteamOS (nicolas-riera/Quest1-SteamOS)

- Source: https://github.com/nicolas-riera/Quest1-SteamOS
  (`src/q1track/q1trackd.c`, `src/q1track/q1track_shm.h`, `src/q1track/q1_stick.h`,
  `src/steamvr-quest1/controllers.cpp`, `controllers_update.cpp`, `controllers_xr.cpp`,
  `driver_quest1.cpp`, `controller_kind.h`,
  `quest1/resources/input/quest1_touch_profile.json`,
  `quest1/resources/input/quest1_touch_legacy_bindings.json`,
  `quest1/resources/input/quest1_touch_vrcompositor_bindings.json`,
  `src/monado/quest1-monado.patch` (button-bit semantics reference only),
  `docs/controllers-native.md`, `docs/tracking-ipc.md`).
- Licences (per upstream `README.md` "License" and file SPDX tags):
  - Upstream is **MIT**, except `kernel/` (GPL-2.0-only) and `src/monado/`, `src/qbridge/monado/`
    (**BSL-1.0**). Nothing from `kernel/` or Encore is used here.
  - `src/q1track/q1trackd.c` carries `SPDX-License-Identifier: MIT` (Copyright (c) Quest1-SteamOS contributors).
    `q2track_ossdk.c` and `q2ossdk_shm.h` are MIT.
  - `src/steamvr-quest1/*` controller model, pose conventions (`ModelPose`, `qDriverFromHead`),
    button mapping, `IgnoreSystemWhileMoving`, `SelectDashboardBindings` are **MIT**
    (Copyright (c) Quest1-SteamOS contributors); attribution kept in `driver_q2hmd_q1.cpp`.
- Local changes for Quest 2 (Horizon OS 2.10, build 52371960023100150):
  - `q2track_ossdk.c` replaces Q1's `q1trackd`: targets 2.10's exact `libossdk`/`libtrackingserviceclients`
    ABI (`InputHub(2)` battery slot 2 returning packed `uint16_t` percent/has_value; `enumerateAll`
    32-byte result struct released via its embedded deleter `(data, count, ctrl)` exactly as 2.10
    `trackinginterface_cli` `0x1ba64` does; `libheadtracker.oculus.so` / `libossdk.oculus.so` /
    `libtrackingserviceclients.so` loaded into the exported `"default"` namespace via
    `android_dlopen_ext` with 48-byte `dlextinfo` `flags=0x200`, namespace at `+0x28`, mode `RTLD_LAZY`,
    copied from `trackinginterface_cli` `0x1d8bc`; `Haptics(1)` `vt[0]` verified at `0x991a4` -> `0x98300`
    taking `(self, id, float amp in s0)` with no caller `x8` sret). Publishes to `/dev/shm/q2ossdk`
    (shared with SteamOS via the island's `/dev` rbind), drops `q1room` map/anchor relocation
    (Q2 `trackingservice` serves head and controllers in one world space), uses liveness with
    300 ms grace and per-ID 100 ms stick hold, and runs a 500 Hz `serve` loop supervised by the island.
  - `driver_q2hmd_q1.cpp` combines Q2's lens/display model with Q1's Touch model (`oculus_touch` +
    `{q2hmd}/input/q2_touch_profile.json` + `Q2TOUCH-LEFT`/`Q2TOUCH-RIGHT` serials + `ModelPose` pose
    offsets + `RotX(39.4)` / `(±0.7, 3.5, -4.0)` cm `dfh` defaults + local-frame angular velocity at `vs=0.5`)
    reading `/dev/shm/q2ossdk`, plus Newton `ComputeInverseDistortion` for Meta's CatmullRom10 lens model.
  - Touch profile and legacy bindings are adapted from Q1's Touch profile/legacy JSONs (driver
    `q2hmd`, skeleton entries omitted because we do not create skeleton components, `/pose/grip`
    added and explicitly created). Dashboard bindings are generated from Q2's live SteamVR
    **2.15.6** `vrcompositor` bindings so they use 2.15.6's exact action paths and CamelCase actions
    (`/actions/system/in/ToggleDashboard`, `ToggleRoomView`, `SystemButtonChord`, `/actions/quickrecenter/in/Recenter`),
    remapped to Touch `joystick`/`system`/`trigger`/`grip`/`x`/`y`/`a`/`b` inputs with zero dangling references.

## quest2-steamos (URFAVF3MBOY/quest2-steamos)

- Source: local pristine `src_20261225_121144/quest2-steamos-main/image/src/hmd/driver_q2hmd.cpp`
  (Q2 `Q2Display` `meta_distort`/`cr10`/`set_ipdpos` lens model, `DW/DH` panel scaling, `PollHz`,
  `pred_poll`, `tw_held` timewarp handshake, `VRNS` SM8250 model + `cv` tmpfs hide, `q2vrtest`
  72 Hz `q2kms` switch + `q2ctl-go` delayed controller gate, Vulkan layer manifest) and
  `image/src/init/init` (`q2vrtest` base for persistent `boot_a` variant).
- Also `island_fix_2_10_rev2/v14/` island scripts and prebuilt island helpers (`libq2island.so`,
  `q2vintf.py`, `q2islandmount.py`, `imu210.py` embedded heredoc, plus `q2islandhost` as source)
  from this workspace's own island-fix work.
  - `src/q2islandhost.c` is a source copy of `island_fix_2_10_rev2/v14/host.c` (v14 left untouched on
    disk) with one local change: `permTx` code 3 (`getPackagesForUid`) returns 1 package string
    (`com.oculus.vrshell`) instead of 0 so Meta's `libmemorybroker.so` `getCallingClient` does not hit
    its fatal `!pkg` assert. `build/q2islandhost` (and `pkg/ram/island/q2islandhost`) is built from this
    source rather than copied from v14's prebuilt binary.
  - `src/q2mbbroker.c` (MIT, original code) / `build/q2mbbroker` is an original launcher that `dlopen`s
    the headset's own read-only `/system_ext/lib64/libmemorybroker.so` and calls its exported
    `memorybroker::registerService()`, hosting two minimal local NDK binder stand-ins (`vrfocus` and
    `interoperable_volumetric_window`) in its own process. No Meta `libmemorybroker` or `libossdk`
    binaries are redistributed.
- Reused with the author's permission (Q1's `AGENTS.md` notes Q2 code reuse is allowed by its
  author with credit). Nothing in `src_20261225_121144/` or `island_fix_2_10_rev2/v14/` is modified in place.

## OpenVR header

- `openvr_driver.h` from Q2's `image/src/hmd/openvr_driver.h` (Valve OpenVR SDK header, MIT-like OpenVR
  SDK license), referenced at compile time only; no Valve binaries are distributed.

## Safety invariants

- No Meta firmware, pairing, unpairing, OTA, or `fw_init` calls are made by anything here.
- Meta partitions are attached strictly `losetup -r` / `dmsetup --readonly` / `mount -o ro,noload`
  (`q2islandmount.py` verifies `blockdev --getro == 1` and `ST_RDONLY`). `persist` is loop-mounted read-only too.
- Nothing writes to `Q2LOGS` (`D:\` / vfat log partition), and nothing creates or deletes
  `/var/lib/q2/nosteamframeid` (its presence is a refusal guard in both inner and outer scripts).
- Pinned `trackingservice` SHA256 `08ff4d68373903a549e0fa0908253a2bcefa5545305300688d561adfc227aaa1`,
  SyncBoss/controller firmware image hiding, `swd` `/dev/null` covers, preload firmware-refusal strings,
  `disable_fw_version_check=false` / `fw_update_complete=true` props, and the firmware watchdog all remain intact.
- RAM tests write only to tmpfs (`/run/q1q2`, `/run/q2island`, `/tmp/q2vr` only if tmpfs, `/dev/shm`) and
  use runtime-only systemd masks/unmasks. Reboot returns the headset 100% to its pre-test boot state.
  `q2usbpc` / USB PC-mode auto-export is disabled in RAM runs (`PCMODE` block removed; `island_nopc` untouched).
- Persistent images (`package_boot_a.py`) build offline from pinned base `boot_steamos.img`
  (`sha256 db5f9c094f8431cc0103754aa292771e419d3d7f69dcfcf3a90bc8102b824871`, kernel
  `sha256 42d5ec7dc6a15ad4d1fe81c9a970fe3407f65c4e627f43385a9d086f81b5fcd9`), keep kernel/cmdline/dtbo/dtb
  byte-identical, and keep all `init` production cleanups (`nobench`, `island_nopc`, no autopc/diagpc links).
  `flash_boot_a.py` writes **`boot_a` only**, requires `unlocked=yes`, and never touches any other partition.
