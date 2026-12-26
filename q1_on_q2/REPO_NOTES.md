# Repo Layout, Prebuilt Images, and Status Notes (`q1_on_q2`)

This repository carries our current Quest 2 (`hollywood`) SteamOS + Meta Horizon OS **2.10** tracking work on top of `main` (`cdda29c1`). It combines:

- **Q1-style tracking stack** from nicolas-riera's `Quest1-SteamOS` design: a `libossdk` client (`q2track_ossdk`) plus a SteamVR Touch driver (`driver_q2hmd.so` built from `src/driver_q2hmd_q1.cpp`) with `oculus_touch` profile and native `vrcompositor` dashboard bindings (`q2_touch_*.json`).
- **Q2's own 2.10 island + display**: the `island_fix_2_10_rev2/v14` island (`q2island.sh`, `q2island-inner.sh`, `libq2island.so`, `q2islandhost`, firmware guards, read-only `ro,noload` Meta mounts, `island_nopc`) and the `5cbc` (`4.19.325-cip132-st16-g5cbc7f696921`) kernel boot image.

All workspace-relative paths from our working directory are preserved in this repo so the scripts line up without restructuring.

## Directory map

| Path | Contents |
|---|---|
| `q1_on_q2/` | Main work directory: `build.py`, `make_pkg.py`, `package_boot_a.py`, `package_boot_a_power.py`, `make_ram_serial_img.py`, `flash_boot_a.py`, `q2link.py`, `src/`, `build/` (small prebuilt ARM64 binaries + stubs), `pkg/`, `out_manifests/` (saved build manifests from `out/`) |
| `q1_on_q2/README.md`, `NOTICE.md` | Original design/usage notes and third-party notices for `q1_on_q2` |
| `island_fix_2_10_rev2/` | Island bring-up RE/generator scripts and `v2`..`v14` island payloads (**Meta `.elf` files intentionally excluded**) |
| `island_fix_2_10/` | Earlier 2.10 island fix iteration |
| `final_prod_210_20261225_152712/` | Production v14 `init` (with staged opt-in sleep support, `source_init_sha256 cec183bd...`) and `BUILD_MANIFEST.json` used by `package_boot_a.py` (`.img` excluded from git, in Release) |
| `vm_kernel_build/` | VM/kernel build scripts, patches diff and helper scripts (no QEMU binaries, `.qcow2`, `.iso` or `.exe`) |
| `HANDOFF_PROMPT.md` | Full safety rules, proven on-device recipes (device-mapper flags, chroot linker setup), Horizon OS 2.10 binary paths and live session handoff notes |
| Root `*.py` (`flash_boot_a_5cbc.py`, `flash_boot_a_steamos.py`, `return_to_quest_os.py`, `run_fetch_steamos.py`, `run_ram_rootfs_write*.py`, `write_rootfs_ram_rescue.py`) | Earlier root-level flash / RAM rootfs / rescue helpers from this work |

## Prebuilt images (GitHub Release `q1-on-q2-20261225`)

66 MB `.img` files and pulled device logs (`q1_on_q2/logs/`, which contain Meta `.so` libraries copied off the headset) are **not** committed to git. Prebuilt images are attached to the GitHub Release:

**https://github.com/Pubert-CS/quest2-steamos/releases/tag/q1-on-q2-20261225**

| Asset | sha256 | Purpose |
|---|---|---|
| `base_5cbc_db5f9c09_boot_steamos.img` | `db5f9c094f8431cc0103754aa292771e419d3d7f69dcfcf3a90bc8102b824871` | Pinned base image input for `package_boot_a.py` and known-good rollback (`final_5cbc_20261225_141941/boot_steamos.img`) |
| `final_prod_210_v14_7fbdc74f_boot_steamos.img` | `7fbdc74f9939c635e468a99c2a04646a5c1ec5af28d7320bbe6a10638d8ad938` | Production v14 island build (`final_prod_210_20261225_152712/boot_steamos.img`) |
| `boot_a_q1touch_cc13f5b5_boot_steamos.img` | `cc13f5b537c5cc8dc43208fa510855b2227cb2ee5a6d7bb3581b9af88ac4edec` | First persistent `boot_a` Q1-Touch build (flashed once to `boot_a`; lacks the `$NR` Touch-JSON copy fix — use `079e0054` or rebuild for that fix) |
| `boot_a_q1touch_jsonfix_079e0054_boot_steamos.img` | `079e0054b966d4567318af10eaf264a5cf2723cb0e046504d4d11fce491ec25e` | `boot_a` build with the `$NR` Touch-JSON copy fix (`package_boot_a.py` from this commit). **Offline-verified only, not yet flashed or live-tested; poses still gated on MemoryBroker.** Manifest attached as `boot_a_q1touch_jsonfix_079e0054_BUILD_MANIFEST.json` |
| `boot_a_power_f232c45d_boot_steamos.img` | `f232c45d0fe63cfc876d411c2bdfd9a02e4560147b4fe089ec59626fee9c46fb` | **BROKEN PRE-FIX BUILD — DO NOT FLASH OR RAM-BOOT.** Build `174236` uses the defective GPT helper and runs repair after mount moves, so it can leave `boot_a` in a fastboot loop. Historical manifest: `q1_on_q2/out_manifests/boot_a_power_20261225_174236/BUILD_MANIFEST.json`. Rebuild with the current power packer instead. |
| `boot_a_power_5ff0a989_boot_steamos.img` | `5ff0a989d5ccc4b1d6a22576514c047805b7f4f5bfb8ed6d04aaff5df05425af` | **BROKEN PRE-FIX BUILD — DO NOT FLASH OR RAM-BOOT.** Build `180845` has the same GPT helper/ordering defects. Historical manifest: `q1_on_q2/out_manifests/boot_a_power_20261225_180845/BUILD_MANIFEST.json`. Rebuild with the current power packer instead. |
| `q1q2_serial_RAM_ONLY_2537a577.img` | `2537a57773230562328b160767ae56353cf357f86cf8870b38a7763ab4fc96fc` | **RAM-ONLY (`fastboot boot`) — NEVER FLASH** serial-console diagnostic image (info in `q1_on_q2/out_manifests/ram_q1q2_serial/BUILD_INFO.json`) |

## Offline rebuild (PC, Windows + clang/lld + Git Bash)

Requires `clang` / `clang++` / `lld`, Python `pyelftools`, and Git Bash at `C:\Program Files\Git\bin\bash.exe`.

```powershell
cd q1_on_q2
python -X utf8 -B build.py all        # builds q2track_ossdk, q2mbbroker, q2islandhost, driver_q2hmd.so and q2gptfix_boot_a
# (python -X utf8 -B build.py track     # builds just the three bionic island binaries)
python -X utf8 -B make_pkg.py         # builds pkg/ram from v14 + build/ (offline)

# Persistent boot_a image (OFFLINE packer; never flashes):
# Download base_5cbc_db5f9c09_boot_steamos.img from the Release to final_5cbc_20261225_141941/boot_steamos.img
# (or point Q2_BASE_IMG at it from anywhere):
$env:Q2_BASE_IMG = "C:\path\to\final_5cbc_20261225_141941\boot_steamos.img"
python -X utf8 -B package_boot_a.py
```

Path fallbacks added in this repo copy (`Q2_IMAGE_DIR`, `Q2_BASE_IMG`, and `ROOT/image/src/...` fallback when `src_20261225_121144/quest2-steamos-main/` is not present) let the scripts run straight from a clean checkout.

### Fixed in `package_boot_a.py` for persistent `boot_a`

The first flashed persistent build (`cc13f5b5...`) copied `q2track_ossdk` to `$NR/usr/share/q2vr/island` on `userdata` but forgot to copy the Touch JSONs to `$NR`. After `switch_root`, `q2vrtest` therefore logged `Touch JSONs missing`. `patch_init` now also runs:

```sh
mkdir -p "$NR/usr/share/q2vr/q1q2_touch" && cp /usr/share/q2vr/q1q2_touch/q2_touch_*.json "$NR/usr/share/q2vr/q1q2_touch/"
```

## Non-negotiable device safety rules

- **`boot_a` only.** Never flash `boot_b`, `misc` (never flash/erase `misc`), `xbl`, `abl`, `tz`, `dtbo`, `vbmeta`, `persist`, `super`, or eFuses. Never unlock or lock the bootloader (`unlocked=yes` must stay). Never factory reset.
- Never flash `diag_boot.img` or any image named `*RAM_ONLY*`. RAM-only images are booted exclusively with `fastboot boot <image>`.
- Do **not** run `fastboot set_active` again without explicit user approval. It was already run once (`current-slot` moved from `b` to `a`); `boot_b` is untouched.
- Never write, format, mount-rw or delete `Q2LOGS` (Windows vfat partition, may appear as `D:`; dismiss Windows "format disk" prompts). Never create or delete `/var/lib/q2/nosteamframeid`.
- Keep Meta partitions strictly read-only (`ro,noload` / `losetup -r` / `dm --readonly`), `swd` `/dev/null` covers, preload stubs/watchdogs, `disable_fw_version_check=false`, `island_nopc`, and the pinned `trackingservice` sha256 `08ff4d68373903a549e0fa0908253a2bcefa5545305300688d561adfc227aaa1` checks intact. Never run Meta `init`, `fw_init`, OTA or `adb sideload`. Keep `misc` absent inside the island chroot.
- `flash_boot_a.py` refuses `diag` images and refuses to flash if no fastboot device is present.

### Critical: GPT attribute bits cleared by `flash boot_a` / `set_active a`

`fastboot flash boot_a` and `fastboot set_active a` clear `boot_a`'s GPT attribute priority/tries bits (`0x0077000000000000`, documented in `docs/DRM-MSM-PORT.md`). When those bits are zero, XBL refuses to boot slot `a` from flash and falls back to fastboot — this is **not** a bad boot image.

Fix from a booted Linux shell (after `/sys/class/block` exists — running it in early `init` at t≈2.4s failed with `cannot open /sys/class/block`) using `src/q2gptfix_boot_a.c` / `build/q2gptfix_boot_a` on the **parent whole-disk block device** (find `PARTNAME=boot_a` via `/sys/class/block/*/uevent`, strip trailing partition digits to get the whole disk such as `sde`, **not** `/dev/block/by-name/...` and **not** the `boot_a` partition node itself). It sets only `0x0077000000000000` on `boot_a`, updates primary + backup GPT CRCs, and verifies readback byte-identity everywhere outside the 8-byte attribute field. Do not run `set_active` again.

## Current tracking status (honest state at push time)

**Verified working live (RAM boot of the v14 island + `q1_on_q2`):**
- SteamOS graphical desktop on the Q2 panel at 72 Hz (`1248x2380` scaled to `1920x3664`).
- Both Touch controllers connected (`1.9.2`), all 5 `libossdk` factories non-NULL, `q2track_ossdk serve 500` running and publishing `/dev/shm/q2ossdk`.
- `driver_q2hmd.so` active as SteamVR HMD (`q2hmd.Q2HMD-0001`, IPD 63 mm), and Touch `vrcompositor` dashboard binding keys set (`err 0`).

**Pre-Option-B live state — 6DoF poses and controller input were zero until MemoryBroker is solved (Option B below is implemented offline but NOT yet live-tested):**
1. `libmemorybrokerclient.so` `ClientConnection` (`ServiceWrapper` `0x64a0`) looks up **`IMemoryBrokerService/default`**, not `/native`. `registerNativeBinder` (`0x8d70`) only feeds `HostConnection::registerRegion`, never `ClientConnection`.
2. All `libossdk` interfaces (`HeadTracker`, `InputHub`, `Controllers`, `ControllerInput`) read from `MemoryBroker_ClientConnection` shared memory (`InputHub` `acquireSubRegion` type `0xd` size `0xc8`). With no `/default` broker they fall back to private zeroed memory — explaining zero poses and `InputHub ndevs=0`.
3. `trackingservice` itself publishes via `libhzos_trackinghost.meta.so` `HostConnection` (it does **not** link `libmemorybroker.so`), and its `/native` binder (`IMemoryBrokerService`, descriptor `oculus.internal.tracking.IMemoryBrokerService`) is a **legacy ashmem endpoint**: `onTransact` (`0x357ffc`) reads only 1 byte for `code=1` and serves a static ashmem map, whereas V2 `BpMemoryBrokerService::getSharedMemoryFileDescriptor` (`memorybrokerservice-aidl-V2-ndk.so` `0x93b0`) sends an `ITrackingServiceClient` binder + 2 bytes.
4. We built `q2mbalias` (`src/q2mbalias.c`, prebuilt `build/q2mbalias`) and verified live in RAM:
   - `q2mbalias alias` (`AServiceManager_addService` of `/native` as `...IMemoryBrokerService/default`) returned `0`; `q2mbalias unregister` reverts it.
   - With the alias active, `q2track_ossdk` reached the broker and `getSharedMemoryFileDescriptor` failed with `Status(-129, EX_TRANSACTION_FAILED): 'PERMISSION_DENIED: '` (binder transaction `-EPERM` before reaching the server method) and the parcel layout mismatch above.
5. **Option B implemented (offline-verified only; hardware pose/input validation still pending):** `src/q2mbbroker.c` (prebuilt `build/q2mbbroker`) is a bionic launcher that starts the binder thread pool, registers two in-process NDK stand-ins (`vrfocus` and `interoperable_volumetric_window`) **before** calling Meta's own `/system_ext/lib64/libmemorybroker.so` `memorybroker::registerService()`, and keeps serving `oculus.internal.tracking.IMemoryBrokerService/default` until killed:
   - `interoperable_volumetric_window` answers `isFullVwrEnabled` (code 21) with `Status ok` + `false`, selecting Meta's `VrFocusMonitor` path instead of `TrackingAccessMonitor`.
   - `vrfocus` answers `registerVrFocusListener` (code 2) with `Status ok` + `true` (required: `VrFocusMonitor::addListener` asserts `!registerResult`) and `getClientFocusStatus` (code 1) with `ClientStatus{pid, focused=true}` for every requested pid so `updateAccess` sets `Client::hasAccess = 1`.
   - `src/q2islandhost.c` (built as `build/q2islandhost`) is `v14/host.c` with only `permTx` code 3 (`getPackagesForUid`) changed from 0 packages to 1 (`com.oculus.vrshell`), preventing `getCallingClient`'s fatal `!pkg` assert while keeping `permission` in long-lived `q2islandhost` so cached proxies survive broker restarts. The v14 preload library and mount helper are unchanged; its launch scripts separately carry the staged-sleep integration documented in `docs/SLEEP.md`.
   - `make_pkg.py` injects a supervised `q2mbbroker` loop into `q2island-inner` (RAM staging at `$R/q2/q2mbbroker` in tmpfs, logs `$O/mbbroker.log` + `$O/mbbroker_restarts.txt`, fresh process per `registerService()`). On broker restart it also bounces only `q2track_ossdk serve` (never `trackingservice`); `trackingservice`'s `HostConnection` switches to private memory and re-registers public regions on reconnect natively. Legacy `q2mbalias alias` is never used.
   - `package_boot_a.py` / `package_boot_a_power.py` replace `q2islandhost` (`puts`), add `q2mbbroker` (`adds`) and copy `q2mbbroker` into `$NR/usr/share/q2vr/island` in `patch_init`.
   - Also a stand-in for `appops`: `attachClient` calls `AppOpsManager::startWatchingMode`, which without the service waits 10 s per app-op with the region locked (`libpermission.so` `0x8060`). Our clients run as uid 0, which `startAppOps` (`0xed30`) exempts from the checks themselves.
   - The broker starts before `trackingservice`. If `q2track_ossdk` still sees no pose at all for 20 s, it exits and its supervisor starts it again.
6. **Spare: our own broker, `src/q2mbroker.c`** (`build/q2mbroker`), which answers the interface's three calls itself and needs none of Android's services. `touch /var/lib/q2/ownbroker` uses it instead of Meta's, `/var/lib/q2/nombroker` starts neither (RAM test: the same names in `/run/q1q2/`). `tools/test_mbroker.c` checks it on a PC.
   - After a start, look at `island/mbbroker.log`, `island/trackossdk.log` and `island/hands.txt` (Meta's `trackinginterface_cli`: hands enabled? hand and controller data).
   - Hands: `libossdk` has `createHands`, over the same broker. SteamVR gets no hands yet; `hands.txt` decides what that needs.

## Integrated latency, sleep and power work (offline-verified only)

- `q2track_ossdk.c` and `driver_q2hmd_q1.cpp` include A/B-switchable pose freshness, angular-velocity frame, publication ordering and shared-memory threading fixes. Live 6DoF latency validation remains dependent on the MemoryBroker path above.
- `docs/SLEEP.md` documents opt-in awake standby and experimental deep suspend. Defaults still refuse suspend; neither mode is hardware-verified.
- The power/GPT work repairs `boot_a` attribute restoration, raw reboot syscalls, fastboot argument handling and charger-mode parking, with hermetic tests under `q1_on_q2/tests/`. Live fastboot, charger and poweroff behavior remains unverified.
- All project-owned ARM64 binaries and RAM/persistent package artifacts are regenerated by `build.py all`, `make_pkg.py` and the two offline packers. No integrated image has been flashed.

Headset USB disconnected from the PC right before this push (no `VID_1D6B` / `VID_2833` PnP device). Any RAM-only state (including the temporary `/default` alias) is gone if the headset rebooted. Re-check physical USB connection and `fastboot devices` before any live step; re-verify serial port by `VID_1D6B&PID_0104` (ignore Bluetooth `BthModem` `COM3`/`COM4`).
