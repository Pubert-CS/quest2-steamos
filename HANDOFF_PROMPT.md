# Handoff Prompt — Meta Quest 2 (`hollywood`) SteamOS + Meta `q2island` Tracking

Copy everything below the line into a new AI session opened with working directory:
`C:\Users\shiddypantz677\q2-steamos-setup`

---

You are continuing an in-progress engineering session on a **Meta Quest 2** (`hollywood`, serial `1WMHHA69DN3026`). Work directly on the connected PC (Windows, PowerShell + Python 3.14 + Git bash at `C:\Program Files\Git\bin\bash.exe` + `7z` at `C:\Program Files\7-Zip\7z.exe`). Do not use WSL (it is broken on this PC). Project root / working directory: `C:\Users\shiddypantz677\q2-steamos-setup` (referred to below as `BASE`). Do **not** work in `.t3\scratch\...`.

## 1. Mission and User Requirements

**Goal:** Run Valve's ARM64 SteamOS (`quest2-steamos`) natively from internal `userdata` (slot `_a`) with working SteamVR + Steam and **Meta's own head + Touch controller tracking via `q2island`** (running this headset's own Horizon OS 2.10 `sensors` HAL + `trackingservice` in a read-only chroot island). Standalone `q2-headtrack` cannot parse this headset's native V3 SyncBoss stream (`IMU 0 samples/s`), so `q2island` is the tracking path.

**User's exact kernel requirement (already built, do not rebuild unless strictly necessary):**
- Exact commit `5cbc7f6969214ac13a3cedab15d5000b482ff03a` (`oculus-quest2-kernel-master` HEAD, public Horizon OS 2.10 build `5237196.2310.150` = `52371960023100150`).
- Patch recipe already applied during build: `oculus-kernel-fixes.patch` via `git apply -C1`; **skip** `oculus-syncboss-old-driver.patch` (keeps native `meta,syncboss-spi` V3 driver — matches `dtbo` and Horizon OS 2.10 `sensors`); all 7 `q2-*` patches applied cleanly.
- Kernel config from port `kernel.config` + `ramonly.fragment` + `steamos.fragment`.
- Verified `kernel.release` = `4.19.325-cip132-st16-g5cbc7f696921-dirty`; `CONFIG_SYNCBOSS_SPI=y`, `SYNCBOSS_POWERSTATE/NSYNC/TIMESYNC/MISCFIFO/STANDALONE=y`, `META_SWD_SYNCBOSS_NRF52XXX=y`, no `OCULUS_SWD`, `BTRFS_FS=y`, `USER_NS=y`, `ANDROID_PARANOID_NETWORK` off, `SDCARD_FS` off. Matching `wlan.ko` (`vermagic` matches `kernel.release`) and audio modules built.

## 2. Non-Negotiable Safety Rules ("DO NOT HARD BRICK")

1. **Never flash or modify:** `xbl`, `abl`, `tz`, `dtbo`, `misc`, `boot_b` (or any slot other than `boot_a`), recovery/bootloader/PMIC partitions, or QFPROM eFuses. Only `boot_a` may ever be flashed (and `userdata` only if re-imaging SteamOS rootfs, which is already done and verified — you shouldn't need to touch it). Keep `vbmeta` `flags=3` untouched and `unlocked=yes`.
2. **Controller / SyncBoss firmware updates are strictly forbidden.** Never create `/var/lib/q2/nosteamframeid` (it unblocks Steam firmware updaters). Never allow Steam/headset/controller firmware updates. All `q2island` firmware blocks, `swd` `/dev/null` covers, `libq2island.so` preload firmware stubs, `BLOCK` regexes, and `watchdog()` checks MUST be kept intact.
3. **Stock Meta partitions are READ-ONLY forever.** Use `losetup -r`, `dmsetup create --readonly`, `mount -t ext4 -o ro,noload`. Never run Meta's `init` or `fw_init` or Meta's `.sh` init scripts on stock partitions.
4. **Never select "Factory reset" on any recovery screen.** Return to Quest OS = run `C:\Users\shiddypantz677\q2-steamos-setup\return_to_quest_os.py` (flashes stock `boot_a` + wipes `userdata` via fastboot; keeps `unlocked=yes` and Meta cloud library). Verify with the user before running it.
5. **NEVER write to or delete files on `Q2LOGS` (`D:\` on this PC).** `q2usbpc` has a manifest that deletes/truncates log files on the headset if they disappear from `D:\` after unplug. Read from `D:\` only; do not clean or create files there.
6. **Never overwrite repo originals or backups in place.** Repo is at `BASE\src_20261225_121144\quest2-steamos-main\` — import its modules (`tools/repack_init.py`, etc.) unmodified. Write new/revised standalone files in `BASE\island_fix_2_10\` (or new subfolders). Backups in `BASE\pre_install_backup_20261225_124715\` are verified — never modify them.
7. **Mount/unmount hygiene:** Never `rm -rf` a directory that may have bind/rbind mounts under it. Always kill processes rooted/cwd'd inside the chroot first, `umount -R` (non-lazy first, then `sleep 1` and retry; only use `-l` as fallback) the exact mount trees, and detach `loop`/`dm` devices **after** the private mount namespace has exited whenever possible (namespace exit destroys its mounts and guarantees 0 open holders).
8. `gh` is authenticated (`Pubert-CS`) — read-only API only. Never fork, push, or dispatch workflows on the user's account without explicit permission.

## 3. Current Device State (Live Right Now)

- **Slot:** `_a` (`current-slot: a`, `unlocked: yes`). `vbmeta` untouched.
- **Flash `boot_a` contains:** `BASE\final_5cbc_20261225_141941\boot_steamos.img` (66,400,256 bytes, sha256 `db5f9c094f8431cc0103754aa292771e419d3d7f69dcfcf3a90bc8102b824871`) — our verified `5cbc` kernel + matching modules + `init` (`fd257be8...`, has `nobench` and `island_nopc` toggles and controller seed IDs) but **rev-1 buggy island scripts**.
- **Currently running (booted via RAM-only `fastboot boot`, NOT flashed):** `BASE\diag_boot_20261225_142655\diag_boot.img` (sha256 `748c20f8778cd988983d47d8d3f2f1354cf2ac8481e2561cba0e5aaf40d355f6`). Identical kernel bytes and cmdline to `boot_a` (`q2_rootdev=userdata`, no `initcall_blacklist`), same rev-1 island scripts, plus a RAM-only `q2-diagpc.service` that loops `q2usbpc` so **`Q2LOGS` (`D:\`) and root serial `COM5` (115200 8N1) come up automatically ~70 s after boot** and re-offer themselves if USB drops. **Never flash `diag_boot.img`** — it is RAM-test only.
- `userdata` (`/dev/sda9`, btrfs) holds the verified bare Valve ARM64 SteamOS rootfs (SHA-256 `5c53ff2e...` verified after cache drop) and is shared across slots.
- **SteamOS & SteamVR status on current RAM boot:**
  - Earlier in this session SteamVR (`vrserver`/`vrcompositor`) and Steam (`-vrgamepadui -deckard -steamos3`) were running on the panels at **72.0 fps zero-copy** (`kmsd`: `VR flips 4320 in 60 s (72.0/s)`). SteamVR/Steam may be running or stopped at this moment depending on restarts; check over serial. Steam `LogonFailure No Connection` is expected until Wi-Fi + login are configured.
  - `q2-headtrack` is running (restarted automatically after `q2island` aborted). It sees the V3 SyncBoss stream but reports `IMU 0 samples/s` (expected — standalone tracker doesn't speak V3 SyncBoss). `/dev/shm/q2pose` therefore has no Meta pose yet.
- **SyncBoss & camera hardware on `5cbc` kernel (confirmed working):**
  - `/dev/syncboss0`, `/dev/syncboss_stream0`, `/dev/syncboss_control0`, `/dev/syncboss_powerstate0` exist.
  - `/dev/video0/1` and `/dev/v4l-subdev*` exist; camera HW probes fine.
  - Rev-1 `q2island` run (before aborting at `linker64`) confirmed:
    - LP metadata v10.1 on `super` has 10 logical partitions: `odm_a`, `product_a`, `system_a`, `system_ext_a`, `vendor_a` (+ `-cow` each). **`odm` is a separate logical partition `odm_a` on 2.10** (not `vendor_a/odm`, which is an absolute symlink to `/odm`).
    - All 17 `/odm/firmware` controller/SyncBoss files hidden (`syncboss.bin`, `syncboss-unwind.bin`, `jedi-*`, `lcon-*`, `coulee_archive.tar`, `unwind-coulee-app.bin`), and `/vendor/firmware` etc. checked clean.
    - All 5 entries in `/sys/devices/virtual/misc/syncboss0/swd/` (`driver_override`, `modalias`, `uevent`, `update_firmware`, `update_status`) bind-covered with `/dev/null` and verified `stat -L` == `1:3`.
    - Packed APEX loop-mounts all worked: `com.android.runtime`, `com.android.art`, `com.android.i18n`, `com.android.tzdata` from `/system/apex/*.apex`, and `com.android.vndk.current` from `$P/vendor_a/apex/com.android.vndk.current.on_vendor.apex` (bound also to `com.android.vndk.v34`; `VNDK=34`). Zero RAM extraction (loop at zip data offset, uncompressed + 4096-aligned, `ro,noload`).
    - `persist` loop-mounted read-only from `persist` partition and bound to `$R/persist` and `$R/mnt/vendor/persist`.
    - `modem_a` (`/dev/sde4`) vfat loop-mounted read-only and bound to `$R/vendor/firmware_mnt` for DSP firmware (`cdsp`) only (never matched by `BLOCK` regex).
    - `/dev/powerstate_mgr0` symlinked to `/dev/null` (sensors HAL only holds it open). `binderfs` mounted at `$R/dev/binderfs` with `/dev/binder`, `/dev/hwbinder`, `/dev/vndbinder` symlinks to `binderfs/*`. `/dev/cpuset` tmpfs populated. `q2logd.py` on `$R/dev/socket/logdw` → `$O/logcat.log` (note `libq2island.so` already redirects `__android_log_*` to stderr into per-service `.log` files).

## 4. Proven Technical Recipes (Verified Live on This Headset)

### 4.1 device-mapper on SteamOS (`DM_DISABLE_UDEV=1` + `--noudevsync` + `/dev/dm-N` lookup)
- Plain `dmsetup create --readonly <name>` in SteamOS's udev environment often returns non-zero (`Device or resource busy` / udev cookie failure) **after already creating the kernel dm device**, leaving stale `dm-X` devices with no `/dev/mapper/<name>` symlink. Repeating then gives `EBUSY`.
- **Proven working recipe (used in serial 4 and 6):**
  - `os.environ['DM_DISABLE_UDEV'] = '1'` and pass `['dmsetup', 'create', '--readonly', '--noudevsync', dmn]` with `input='\n'.join(table)+'\n'`, `subprocess.run(..., text=True, capture_output=True)`.
  - Each LP extent tuple from `parse_lp` is `(num_sectors, target_type, target_data_sector, target_source)`. Only accept `target_type == 0` and `target_source == 0`; table rows are `"{start} {nsec} linear {sup_dev} {tdata}"` with `start` accumulating `nsec`, sectors × 512 for byte offsets.
  - After `dmsetup create` succeeds, resolve the block node by scanning `/sys/class/block/dm-*` for `<sys>/dm/name` == `dmn`, then `blk = '/dev/' + basename(sysdir)`; read `<sys>/dev` (`major:minor`) and `os.mknod` / `mknod` block node if missing. Mount `blk` directly (`-t ext4 -o ro,noload`).
  - Use unique `dmn` names per attempt (or remove unmounted leftover `q2ro_*`/`q2g_*`/`q2ct_*`/`q2f_*`/`q2t_*` dm names first from main namespace: `DM_DISABLE_UDEV=1 dmsetup remove --noudevsync <name>`).
  - **Cleanup best done AFTER `unshare` exits from the outer namespace** (parent runs `q2islandmount down` or loop/dm detach loop with retries + `time.sleep`). Doing detach inside a still-mounted private namespace is why rev-1 and probes leaked `q2ro_*` / `q2f_*` / `q2g_*` devices (`dmsetup ls` on the headset right now still shows 5 leaked `q2g_14974_*` dm devices — clean them from main namespace first).

### 4.2 Chroot linker / libraries (verified `rc=0`, 0 missing libs)
- `/system/bin/linker64` inside Android is a symlink to `/apex/com.android.runtime/bin/linker64`. **Never test `[ -e "$R/system/bin/linker64" ]` on host** — host resolves `/apex` outside `$R`. Test `[ -e "$R/apex/com.android.runtime/bin/linker64" ]` and verify with `chroot $R /system/bin/linker64 --help`.
- `linkerconfig` binary is at `/apex/com.android.runtime/bin/linkerconfig` inside chroot (NOT `/system/bin/linkerconfig` which doesn't exist). Run `env -i LD_LIBRARY_PATH=/system/lib64:/apex/com.android.runtime/lib64/bionic chroot $R /apex/com.android.runtime/bin/linkerconfig` with tmpfs mounted at `$R/linkerconfig` (`|| true` — island already works with explicit `LD_LIBRARY_PATH`).
- Library path prefixes (`APX` = `:`-joined `/<apex>/lib64` for every `$R/apex/*/lib64` dir):
  - `SYSLP=/system/lib64:/system_ext/lib64:/apex/com.android.runtime/lib64/bionic$APX`
  - `VENLP=/odm/lib64:/vendor/lib64:/apex/com.android.vndk.v34/lib64:/odm/lib64/hw:/vendor/lib64/hw:/apex/com.android.runtime/lib64/bionic:/system/lib64$APX`
- Verified resolving 100% (`chroot $R /system/bin/linker64 --list <bin>`, 0 `not found`):
  - `/vendor/bin/vndservicemanager` (`VENLP`) — run with `/dev/vndbinder` arg
  - `/vendor/bin/cdsprpcd` (`VENLP`)
  - `/vendor/bin/hw/vendor.qti.hardware.display.allocator-service` (`VENLP`)
  - `/odm/bin/hw/vendor.oculus.hardware.sensors@1.0-service` (`VENLP`, all 88 libs resolved)
- **NOT yet checked** (`/system/bin/...` was wrong in rev-1, so those failed only on `exists=False`): library paths for the real 2.10 paths listed in §5.

## 5. Horizon OS 2.10 Binary Paths & `.rc` Facts (Mapped on Device)

Binaries actually present:
- **`trackingservice`** = **`/odm/bin/trackingservice`** (`odm_a/etc/init/odm.trackingservice.rc`: `service trackingservice /odm/bin/trackingservice`, `class hal`, `user system`, `group system uhid inet audio`, `capabilities SYS_NICE`, `task_profiles trackingPolicy`, `ioprio rt 4`, **no `interface` line** — registers its own binder service(s)).
- **`sensors` HAL** = `/odm/bin/hw/vendor.oculus.hardware.sensors@1.0-service` (`odm_a/etc/init/vendor.oculus.hardware.sensors@1.0-service.rc`):
  - Registers HIDL interfaces: `android.hardware.sensors@2.0::ISensors default`, `vendor.oculus.hardware.sensors@1.0::{ICameraProvider,IControllerProvider,IControllerPerceptionProvider,IExternalTimingProvider,IImu,IMag,IMotionSensorProvider,IZapper} default`, `vendor.oculus.hardware.sensors_java@1.0::IPowerstate default`.
  - `group system uhid`, `capabilities SYS_NICE IPC_LOCK`, `rlimit memlock 67108864`, `task_profiles trackingPolicy`, `onrestart restart calibration_svr / mrsystemservice / sensorproxy / trackingservice` (ignore `onrestart` — we run binaries directly).
- **`mrsystemservice`** = `/system_ext/bin/mrsystemservice` (`system_ext_a/etc/init/mrsystemservice.rc`: `class late_start`, `group system camera`, `capabilities SYS_NICE`, no `interface` line).
- **`trackingfidelityservice`** = `/system_ext/bin/trackingfidelityservice` (optional).
- **Telemetry HIDL HAL** = `/system_ext/bin/hw/vendor.oculus.hardware.telemetry@1.0-service` (interface `vendor.oculus.hardware.telemetry@1.0::IDeviceTelemetry default`).
- **Telemetry daemon** = `/system_ext/bin/telemetry` (class `main`).
- **`runtimeipcbroker`** exists at `/system_ext/bin/runtimeipcbroker` — **do NOT start it** if we use our `RuntimeIpcBroker` stand-in from `q2islandhost` (avoid binder name collision; only consider real one if stand-in proves incompatible and log it).
- **`cameramuxmodeservice` does NOT exist on Horizon OS 2.10** (grep of all `.rc` and `.sh` found zero references). Remove its `start` line and `serve_ctl` case (or make it conditional on `[ -x "$R/system/bin/cameramuxmodeservice" ]`).
- Other `/odm/bin` files: `board_init catty display_tool flashswap.sh fw_init hw set_hint syncboss_consumers_ctl trackingservice vrsensorsctl wattsup` — **never run `fw_init`, `flashswap.sh`, `board_init`, `syncboss_consumers_ctl` or any update tool.**
- `/system_ext/bin` also has `trackingservice_ctl` (just calls Android `start`/`stop trackingservice` + SIGHUP — do not run), `init.trackingmisc.sh` (symlinks `/data/misc/tracking -> /data/vendor/misc/tracking`), `calibrationserver`, `xrservice`, etc. `iad` (`/odm/bin/hw/vendor.oculus.hardware.sensors@1.0-iad`) — guard `serve_ctl` iad start on `[ -x "$R/odm/bin/hw/vendor.oculus.hardware.sensors@1.0-iad" ]`.
- On tmpfs `$R/data`: create `/data/vendor/misc/tracking` and symlink `/data/misc/tracking -> /data/vendor/misc/tracking` (matching `init.trackingmisc.sh`), in addition to existing `/data/vendor/misc/sensors/controllercal` persistence (`/var/lib/q2/metacal` on SteamOS side) and `$R/vision/insideout` tmpfs.

### VINTF manifests on 2.10 (important!)
`odm_a/etc/vintf/manifest/hal_tracking_manifest.xml` declares AIDL HALs:
- `oculus.internal.inputsettings` (`IInputSettingsService/default`)
- `oculus.internal.power` (`IDomainPowerGate/trackingserver`)  ← **2.10 power interface; rev-1 stand-in provides `vrpowermanager` (`oculus.internal.power.IVrPowerManager`) instead!**
- `oculus.internal.tracking` (`IControllerTrackingService/default`)
- `oculus.internal.virtual_input` (`IInputDataInjection/default`)
- `oculus.internal.codecavatar` (`IAssetReceiver/encoder`)

Also `odm_a/etc/vintf/manifest/perception_pal_device_manifest.xml` declares AIDL `horizonos.perception.handtracking`, `horizonos.perception.eyetracking`, native `horizonos.perception.tracking`; `system_ext_a/etc/vintf/manifest/runtimeipc_manifest.xml` declares AIDL `oculus.internal`.

**Caution:** `q2vintf.py` currently **hides ALL `format="aidl"` `<hal>` blocks in device (`vendor`/`odm`) manifests**. AIDL `servicemanager` lookups for services we register directly (`vrpowermanager`, `OVRRemoteService`, `permission`, `RuntimeIpcBroker`) do NOT need VINTF XML. But if 2.10 `trackingservice` uses AIDL VINTF-declared lookup (`AServiceManager_isDeclared` / VINTF check) for `oculus.internal.power` (`IDomainPowerGate/trackingserver`) or other `oculus.internal.*` interfaces, hiding them or lacking a stand-in may cause hangs/exits. Test first with unmodified `q2vintf.py` and inspect logs; if logs show `must be in VINTF manifest`, `not declared`, `IDomainPowerGate`, or waits on `oculus.internal.power`, investigate (e.g. keep non-firmware `oculus.internal.*` AIDL entries in `odm` manifest while still hiding all firmware/HIDL power HALs, and/or inspect strings in `/odm/bin/trackingservice`).

## 6. Stand-In & Shim Compatibility Notes (Repo Code Facts)

Read from `BASE\src_20261225_121144\quest2-steamos-main\image\src\island\`:
- `host.c` (`q2islandhost`, ramdisk binary sha prefix `d772d53baeba0eed`, 19,424 B) registers directly into `servicemanager` (`SMadd`):
  - `"vrpowermanager"` — descriptor `oculus.internal.power.IVrPowerManager` (code 1 `registerClient` binder → calls client `onStateChange(1)` then `onStateChange(2)` via callback iface `oculus.internal.power.IVrPowerManagerClient`).
  - `"OVRRemoteService"` — descriptor `oculus.internal.remote.IRemoteService` (codes 1 `getSupportedDeviceTypes`, 2, 3 `getPairedDeviceStatus`, 26 `getDeviceEventFd` socketpair, 19/21 callbacks → `IRemoteServiceStatusCallback`; late controller announce via `$R/q2/ctl-late` and `$R/q2/ctl-again` files; NO firmware/OTA/pairing code).
  - `"permission"` — descriptor `android.os.IPermissionController` (grants all checks).
  - `"RuntimeIpcBroker"` — descriptor `oculus.internal.IRuntimeIpcBroker` (in-memory key→binder/fd map, codes 1–8).
- `shim.c` (`libq2island.so`, ramdisk sha prefix `7541c54224243dff`):
  - Overrides `__android_log_*` → stderr (so `$O/<name>.log` gets logs directly), SELinux allowed, bionic properties backed by shared file `/q2/props` (`__system_property_*`; `ctl.*` writes appended to `/q2/ctl.queue` which `serve_ctl` polls — only allow-listed services started), scheduling/task-profile failures made non-fatal (`pthread_setschedparam`, `SetTaskProfiles`, `sched_setattr`, `nice`, etc.), `native_handle_clone` with dup diagnostics.
  - **Hardcoded `libtrackingengines.so` patch offsets** for an older build: `TE_CALL=0x8d5e40` (`blr x8` = `0xd63f0100`), `TE_TEST=0x8d5e44` (`tbz w0,#0,fail` = `0x36000480`), `TE_MSG=0xa8111` (`"Failed to set thread priority for thread type"`). It **verifies bytes and string before patching in RAM only**; if 2.10's `libtrackingengines.so` differs it logs `engine build differs ... - not patched` and continues unpatched (then tracker might abort on thread priority refusal). Check 2.10's `libtrackingengines.so` for these offsets/bytes in the next probe; if mismatched and tracker aborts on priority, find the matching site in this headset's own `libtrackingengines.so` and patch RAM-only (never touch partition files).
  - Firmware stubs `syncboss_input_update_firmware` and `syncboss_internal_input_force_*` return -1 and print `Q2ISLAND-BLOCKED-FW` (watchdog stops island immediately).
- `q2metapose` in ramdisk `usr/share/q2vr/island/q2metapose` (sha256 prefix `7c1f3d5731cb207f`, 36,664 B — the newer desk-420/421 build, also copied to `$NR/usr/share/q2vr/island/` by `init` line 7428) supports:
  - Named `TrackingServiceHeadTracker` shm, else after 8 s `/dev/ashmem` scan, else private `anon_rw` memory scan (`privhead=1`, `HeadTrackingStateV5` layout `+0x10` quat, `+0x20` pos, `+0x2c` ang vel, `+0x60` ns time).
  - Handles angular frame detection (head vs world), neck-pivot → eye offset for `privhead` (default 7 cm up; `/var/lib/q2/meta_eye_offset` overrides `"x y z"`), writes `/dev/shm/q2pose` (`META` magic at +96, `ACC1` at +184, controller `MCTL` blocks at +256 left / +384 right).
  - Controller poses: if `privhead==0` uses legacy `TrackingServiceController` shm matched by controller IDs from `/var/lib/q2/meta_controllers` (`init` seeds `left 0d6afd2b603545b0:1WMHCLB0TC2182:1.9.2`, `right 617bd757487796fc:1WMHCR90YA1026:1.9.0`); if `privhead==1` scans page-aligned V5 controller records (`flags=0x8f`) and assigns left/right hands by comparing positions with `/run/q2metactl.hands` (`"Right x y z\nLeft x y z\n"`).
  - **`/run/q2metactl.hands` gap:** `q2metapose` signals need by creating host file `/run/q2metactl.need` and unlinking `/run/q2metactl.hands`, **but nothing in the repo answers it**. If `privhead` is used and controller records are found, add a small background watcher loop (on SteamOS host side, alongside `q2metapose`) that polls for `/run/q2metactl.need`, runs read-only `timeout 5 env ... chroot $R /system/bin/dumpsys <tracking_service_name>` (find exact name via `dumpsys -l` in `$R`), parses Meta's `Right`/`Left` controller positions (check actual `dumpsys` text format once running; comment in `metapose.c` says `ControllerTrackerHost "Right --"` / `"Left --"` with same position), and atomically writes `/run/q2metactl.hands` then removes `/run/q2metactl.need`. `q2metapose` also writes `/run/q2metactl.state` (`left=0/1 right=0/1`) which `q2island-inner.sh` already reads for re-announce logic.
  - Note `q2metapose` runs on the **host** root (`$Q/q2metapose $(cat $RUN/tracking.pid) &`), reading `/proc/<tracker_pid>/mem` — since chroot doesn't create a PID namespace (`chroot` only, no CLONE_NEWPID), host `/proc` PIDs match. `/run/q2metactl.need` is on host `/run` (file contents on `/run` tmpfs are shared across mount namespaces even with `rprivate`; only mountpoints are private).
- `q2ctlinput` (`/usr/bin/python3 $Q/q2ctlinput` — check shebang/path on device; inner script line 301 runs `/usr/bin/python3 $Q/q2ctlinput`) listens passively on SyncBoss stream for buttons/trigger/stick → SteamVR while Meta owns SyncBoss. Keep its guard `[ -x $Q/q2ctlinput ] && [ ! -e /var/lib/q2/meta_ctlinput_off ]`.

## 7. Tools, Scripts, and How to Talk to the Headset

### Serial (`COM5`, 115200 8N1, root shell `[root@frame ~]#`)
- Helper: `C:\Users\shiddypantz677\AppData\Local\Temp\opencode\q2_run_serial.py`
  - Usage: `python "C:\Users\shiddypantz677\AppData\Local\Temp\opencode\q2_run_serial.py" <cmds.txt> <timeout_s> <out.txt>`
  - Read `q2_run_serial.py` first to see its prompt/timeout markers so you don't cut off long commands.
  - Output files can contain non-printable/control bytes that make the `read` tool fail with "Cannot read binary file". Always convert to `<name>_clean.txt` in Python first:
    `t=open(out,'rb').read().decode('utf-8','replace'); open(clean,'w',encoding='utf-8').write(''.join(c for c in t if c in '\n\t' or ord(c)>=32))`
    then `read` the `_clean.txt` file.
  - Serial has **no flow control**. Never paste a 40 KB script in one heredoc. To push rev-2 files (`q2islandmount.py` ~8 KB, `q2island-inner.sh` ~38 KB):
    - Base64-encode on PC, split into ~1500–2000 char lines, send in chunks over several serial runs (`mkdir -p /tmp/q2test; : > /tmp/q2test/q2island-inner.sh.b64` then `cat >> ... <<'EOF'`), then on device `base64 -d ... > /tmp/q2test/q2island-inner.sh` and **verify `sha256sum` matches PC sha256** before running. Also `bash -n` on PC first via `"C:\Program Files\Git\bin\bash.exe" -n` and `ast.parse` on Python.
  - `COM5` briefly drops and re-enumerates if `q2usbpc` exits/restarts (`q2-diagpc.service` loops it every few seconds). If a serial run fails to connect, retry after a few seconds.
- SteamOS clock is fake (`2026-02-23`) until NTP/Wi-Fi — use `/proc/uptime` or monotonic timestamps when correlating.

### Useful read-only serial checks
- `dmsetup ls`, clean leaked dm: `export DM_DISABLE_UDEV=1; for n in $(dmsetup ls --noheadings 2>/dev/null | awk '{print $1}'); do case "$n" in q2ro_*|q2ct_*|q2t_*|q2f_*|q2g_*) dmsetup remove --noudevsync "$n";; esac; done`
- Live processes: `ps -eo pid,args | grep -E "trackingservice|sensors@|q2metapose|vrserver|vrcompositor|steam|q2island|q2headtrack" | grep -v grep`
- Logs on device:
  - `/var/log/q2/island/run.txt`, `sensors.log`, `tracking.log`, `standins.log`, `servicemanager.log`, `hwservicemanager.log`, `telemetryhal.log`, `allocator.log`, `mrsystem.log`, `cdsprpcd.log`, `logcat.log`, `dmesg-island.txt`, `snap*/dumpsys_*.txt`
  - `/var/log/q2/metapose.txt` (q2metapose 5 s status: head age, states/5s, controller hands/records)
  - `/var/log/q2/island-test.txt`, `/var/log/q2/ctlinput.txt`, `/var/log/q2/kmsd.txt`, `/var/log/q2/vr-headtrack.txt`, `/var/log/q2/vrlogs/`
  - `/tmp/q2vr/state`
- Previous diagnostic transcripts saved in `BASE\` (`diag_serial1_clean.txt` .. `diag_serial6_clean.txt`) — read them if you need exact earlier outputs (avoid re-running expensive mounts unnecessarily).

### Island runtime files on rootfs vs ramdisk
- At boot, `init` (lines 7426–7459) copies from ramdisk `/usr/share/q2vr/island/` into rootfs `$NR`:
  - `libq2island.so`, `q2islandhost`, `q2tsfind`, `q2logd.py`, `q2vintf.py`, `q2metapose`, `q2ctlinput` → `$NR/usr/share/q2vr/island/`
  - `q2islandmount.py` → `$NR/usr/bin/q2islandmount`
  - `q2island.sh` → `$NR/usr/bin/q2island`
  - `q2island-inner.sh` → `$NR/usr/bin/q2island-inner`
  - `q2island-wait.sh` → `$NR/usr/bin/q2island-wait`
- `q2island` wrapper (`q2island.sh`) masks/stops `q2-ctltrack q2-blobs q2-camframe q2-camframe2 q2-camlive q2-camd q2-headtrack` (runtime mask), waits for `/dev/syncboss0`, `/dev/syncboss_stream0`, `/dev/video0`, `/dev/video1` to be free, runs `unshare -m --propagation private /bin/bash /usr/bin/q2island-inner live` (or `test` = 75 s via `timeout 240`), then unmasks and restarts `q2-headtrack` etc. `island_nopc` (`/var/lib/q2/island_nopc`) is already created by our `init` so it never auto-starts PC mode on island failure.
- For live testing of rev-2 scripts WITHOUT reflashing:
  - Copy `/tmp/q2test/q2islandmount.py` → `/usr/bin/q2islandmount`? Rootfs `/usr` is writable (`/dev/sda9` btrfs rw), so you CAN copy rev-2 test scripts to `/usr/bin/q2islandmount`, `/usr/bin/q2island-inner`, and `/usr/share/q2vr/island/q2vintf.py` on the live rootfs (that's fine — `init` overwrites them on next boot from ramdisk anyway, which is also why the final production `boot_steamos.img` MUST contain rev-2 via `--put`). Keep a `.rev1` backup copy in `/tmp/q2test/` if you want to diff/restore during the session.
  - Run `/usr/bin/q2island test` (75 s timed test, auto cleanup) or `/usr/bin/q2island live` in background (`systemctl start q2-island` or `nohup /usr/bin/q2island live >/tmp/q2test/live.out 2>&1 &`; stop cleanly by `touch /run/q2island/stop` then `systemctl stop ...` or killing wrapper, allowing cleanup traps to run). Using `/usr/bin/q2island` exercises the real pause/trackers-restart logic.

## 8. Exact Next Steps

### Step A — Clean stale dm devices & run one read-only pre-flight probe over `COM5`
In a single serial script:
1. Clean leaked `q2ro_*|q2ct_*|q2t_*|q2f_*|q2g_*` dm devices (`DM_DISABLE_UDEV=1`, `--noudevsync`) from main namespace. Confirm `dmsetup ls` = `No devices found`.
2. Check current processes (`vrserver`, `steam`, `q2-headtrack`), `/tmp/q2vr/state`, last lines of `/var/log/q2/vr-headtrack.txt` and `/var/log/q2/vrlogs/vrserver.txt` (know what state VR is in before starting island).
3. Inside ONE `unshare -m --propagation private python3 - <<'EOF' ... EOF` (write loop/dm lists to `/tmp/q2test/probe_clean.json`), mount `system_a`, `system_ext_a`, `vendor_a`, `odm_a`, `product_a` read-only via `DM_DISABLE_UDEV=1` + `dmsetup create --readonly --noudevsync` + `/sys/class/block/dm-*/dm/name` lookup, plus packed APEX loops (`com.android.runtime`, `art`, `i18n`, `tzdata`, `vndk.current` → `vndk.v34`), bind into `$R`, mount `tmpfs` on `$R/linkerconfig` and run `/apex/com.android.runtime/bin/linkerconfig` (`|| true`), `mount --rbind /dev $R/dev`. Do NOT start any services.
4. In that chroot, run `chroot $R /system/bin/linker64 --list <bin>` (report `rc` and any lines containing `not found`/`error`) for:
   - `/odm/bin/trackingservice` with `SYSLP`, then `VENLP`, then `SYSLP:/odm/lib64:/vendor/lib64:/apex/com.android.vndk.v$VNDK/lib64:/odm/lib64/hw:/vendor/lib64/hw` (combined) — pick the minimal set with 0 missing libs.
   - `/system_ext/bin/mrsystemservice` with `SYSLP` vs combined.
   - `/system_ext/bin/trackingfidelityservice` with `SYSLP`.
   - `/system_ext/bin/hw/vendor.oculus.hardware.telemetry@1.0-service` with `SYSLP`.
   - `/system_ext/bin/telemetry` with `SYSLP`.
   - `/system/bin/servicemanager`, `/system/bin/hwservicemanager`, `/system/bin/dumpsys` with `SYSLP` (confirm they exist on 2.10).
   - `/q2/q2islandhost` equivalent: `/usr/share/q2vr/island/q2islandhost` won't be in chroot `$R` — copy `$Q/q2islandhost` and `libq2island.so` into a tmpfs `$R/q2` in the probe and check `--list /q2/q2islandhost` and `--list` of `libq2island.so` (needed libs like `libbinder_ndk.so`, `libc.so` resolve with `SYSLP`).
5. Also in that probe (pure Python on mounted files, read-only):
   - Locate `libtrackingengines.so` (`find $R -name 'libtrackingengines.so'`): record size/sha256, find `"Failed to set thread priority for thread type"` file offset → map to vaddr via ELF program headers, and check vaddrs `0x8d5e40`, `0x8d5e44`, `0xa8111` against `shim.c` expected bytes (`0xd63f0100`, `0x36000480`, message string). If different, disassemble or scan `.text` for `blr x8` (`00 01 3f d6`) followed within a few instructions by `tbz w0, #0` and nearby ADRP/ADD reference to that string (write a small Python scanner on PC by pulling the `.text` region or relevant bytes over base64 if needed).
   - Extract ASCII strings matching `oculus\.internal\.[A-Za-z0-9_.]+`, `IVrPowerManager`, `IDomainPowerGate`, `IRemoteService`, `IRuntimeIpcBroker`, `IPermissionController`, `cameramux`, `mrsystem`, `IDeviceTelemetry`, `TrackingServiceHeadTracker`, `TrackingServiceController` from `/odm/bin/trackingservice` (and its linked Meta `.so`s if helpful) so we know which AIDL descriptors 2.10 `trackingservice` actually looks up vs our `host.c` stand-ins.
6. Exit `unshare` (namespace exit unmounts everything). Then from **outer main-namespace Python/bash** detach every loop and remove every dm device in `/tmp/q2test/probe_clean.json` with `DM_DISABLE_UDEV=1`, `--noudevsync`, retry loop + `time.sleep(0.3)`. Verify `dmsetup ls` = `No devices found` and `losetup -a` has no `q2` leftovers.

### Step B — Generate rev-2 standalone scripts in `BASE\island_fix_2_10\`
Never touch pristine repo files. Write a generator (e.g. `BASE\vm_kernel_build\make_island_fix_rev2.py`) that asserts exact string replacements on **pristine** `image/src/island/q2islandmount.py` and `q2island-inner.sh` (or extends `make_island_fix.py` cleanly with rev-1 + rev-2 patches — note `island_fix_2_10` files already exist, so write rev-2 to a NEW folder like `BASE\island_fix_2_10_rev2\` to preserve rev-1 for reference, or overwrite only files inside `island_fix_2_10` — preferring a new `island_fix_2_10_rev2` folder is cleanest).

**`q2islandmount.py` rev 2:**
- Set `os.environ["DM_DISABLE_UDEV"] = "1"` at import time; pass env with `DM_DISABLE_UDEV=1` to all `subprocess` calls; pass `--noudevsync` to `dmsetup create --readonly` and `dmsetup remove`.
- Multi-extent `attach()`: use `subprocess.run(['dmsetup', 'create', '--readonly', '--noudevsync', dmn], input=...)`; on success resolve `/dev/dm-N` via `/sys/class/block/dm-*/dm/name`, `mknod` block node from `<sys>/dev` if missing, return `/dev/dm-N` (and also try symlink `/dev/mapper/<dmn>` optional — mounting `/dev/dm-N` directly avoids udev symlink races).
- Keep `odm_a` in the partition list (`system_a`, `system_ext_a`, `vendor_a`, `odm_a`, `product_a`, plus `persist`).
- In `up()`, before creating `q2ro_<name>`, remove an unmounted leftover dm device of the same name ONLY if `q2ro_<name>` is not in `/proc/mounts` (using `--noudevsync`).
- `down()`: after mounts are gone, retry `losetup -d` and `dmsetup remove --noudevsync` up to ~10 times with `time.sleep(0.4)` between tries. Keep `/run/q2island.loops` format (`dm <name>` / `loop <dev>` — note original `down()` splits on first space, keep format compatible).
- Also record dm names and loop devs reliably in `/run/q2island.loops` even when cleanup is called from outer namespace.

**`q2island-inner.sh` rev 2 (based on rev-1's odm/apex/cleanup work, with these fixes):**
- **Cleanup & teardown correctness:**
  - Add `CLEANED=0` guard at top of `cleanup()` (`[ "$CLEANED" = 1 ] && return 0; CLEANED=1`) so `abort()` + `EXIT` trap never runs cleanup twice.
  - In `cleanup()`: kill all processes with `readlink /proc/<pid>/root` == `$R` or whose `cwd` is under `$R`/`$RUN/parts`; `umount -R "$R"` AND **`umount -R "$RUN/parts"`** (rev-1 forgot `$RUN/parts`, which is why dm/loop detach returned EBUSY); `sleep 1`; detach `/run/q2island.apexloops` loops (note: also detach modem loop recorded in `/run/q2island.loops` or track it — rev-1 appended `loop $ML` to `/run/q2island.loops` BEFORE `q2islandmount`? Check order: `q2islandmount up` runs at line 35 and writes `/run/q2island.loops` at the end; modem loop append at line 81 happens AFTER `up` returns so it appends fine — keep that ordering). Then run `python3 /usr/bin/q2islandmount down`.
  - Also make a small outer wrapper behavior (or do in `q2island` wrapper if needed) that runs `python3 /usr/bin/q2islandmount down` after `unshare` exits as a belt-and-suspenders sweep for any leftover `q2ro_*` dm devices (`DM_DISABLE_UDEV=1`). Never touch non-`q2ro_*`/`q2ct_*` dm devices.
  - Remove leftover `/dev/cpuset` mount if mounted inside `$R/dev` (it's under `$R` so `umount -R $R` covers it — original mounted tmpfs on `$R/dev/cpuset` which is a bind of host `/dev`... check `mountpoint -q /dev/cpuset` or `grep ' /dev/cpuset ' /proc/mounts` before `rmdir`, never unmount a host mount you didn't create — track `MADE_CPUSET=1` only when you mounted it).
- **Chroot root / APEX / linker:**
  - `linker64` gate: `[ -e "$R/apex/com.android.runtime/bin/linker64" ]` (plus verify `chroot $R /system/bin/linker64 --help` works).
  - `linkerconfig`: mount tmpfs on `$R/linkerconfig` (`mkdir -p $R/linkerconfig` in `$R` tmpfs first) and run `env -i LD_LIBRARY_PATH=/system/lib64:/apex/com.android.runtime/lib64/bionic chroot $R /apex/com.android.runtime/bin/linkerconfig` with `|| true` (never `abort` on `linkerconfig` failure).
  - Add `/system_ext/bin` to `start()` `PATH` (`PATH=/system/bin:/system_ext/bin:/vendor/bin:/odm/bin:/apex/com.android.runtime/bin`).
- **`/data` tracking dirs:** on tmpfs `$R/data`: `mkdir -p $R/data/vendor/misc/tracking $R/data/vendor/misc/sensors/controllercal` and `ln -sfn /data/vendor/misc/tracking $R/data/misc/tracking` (remove empty dir `$R/data/misc/tracking` first with `rmdir` — never `rm -rf`).
- **Exact 2.10 service starts and `serve_ctl`:**
  - `telemetryhal`: path `/system_ext/bin/hw/vendor.oculus.hardware.telemetry@1.0-service` with best verified LP (likely `SYSLP`).
  - `mrsystem`: `/system_ext/bin/mrsystemservice` with verified LP (start with verified LP from Step A).
  - `tracking`: `/odm/bin/trackingservice` with verified LP from Step A. Update `alive`/monitor loops and `take_snap` `TP` pid (already uses `$RUN/tracking.pid` — good). For `dumpsys` in `take_snap`, query `dumpsys -l` first or try both `tracking` and `TrackingService` (already tries both).
  - `fidelity`: `/system_ext/bin/trackingfidelityservice` (optional — only auto-start if needed by logs, or leave start out initially and only allow in `serve_ctl` on exact `trackingfidelityservice` request if binary exists).
  - Drop `cameramux` start (2.10 has none); keep `serve_ctl` case guarded by `[ -x "$R/system/bin/cameramuxmodeservice" ]` so an accidental `ctl` request is refused/logged rather than starting nonexistent path.
  - `iad` start in `serve_ctl` guarded on `[ -x "$R/odm/bin/hw/vendor.oculus.hardware.sensors@1.0-iad" ]` (and path is `/odm/bin/hw/...` — verify existence in Step A).
  - `telemetryd`: `/system_ext/bin/telemetry` (only via `serve_ctl` if requested, as original).
  - Controller late-announce logic (`ctl_from_log`, `ctl-late`, `ctl-again`, `CTLSAVED`, `CTLT`, `CTLLOGGED`, `AGAIN`) — keep as-is. Note line 243 `LS=""; RS=""` is intentional desk-251e behavior (start with empty controller list, announce once connected via stand-in callback).
  - Keep VINTF check, `ulimit -n 32768` bump, firmware blocks, `fwloader`, DSP boot (`/sys/kernel/boot_cdsp/boot` — note check whether `cdsp` is already booted before writing `1`; original writes `1` unconditionally, verify harmless or guard on `cat /sys/kernel/boot_cdsp/boot`), `watchdog()`, 40 s head-pose retry check, `q2metapose` start, `q2ctlinput` start all intact.
  - If Step A shows `privhead` layout or `q2metactl.hands` needed later, add the `dumpsys` hand-label responder loop then (test first, see `metapose.txt` output).

### Step C — Live-test on headset, read logs, iterate
1. Verify `bash -n` (Git bash) on `q2island-inner.sh` and `ast.parse` on `q2islandmount.py`.
2. Transfer via base64 chunks to `/tmp/q2test/` over `COM5`, verify `sha256sum` on device == PC.
3. Install onto live rootfs for testing (`cp` to `/usr/bin/q2islandmount`, `/usr/bin/q2island-inner`, and `$Q/q2vintf.py` only if changed). Remember `q2island-inner.sh` calls `python3 /usr/bin/q2islandmount up/down` — so replacing `/usr/bin/q2islandmount` makes `/usr/bin/q2island` use rev-2 automatically.
4. Run `q2island test` (75 s) first via serial (`timeout 280 /usr/bin/q2island test`), then read `run.txt`, `sensors.log`, `tracking.log`, `standins.log`, `metapose.txt`, `dmesg-island.txt`, and `ctl.refused` (`$RUN/ctl.refused` is `/run/q2island/ctl.refused`). Verify afterward that `dmsetup ls` is clean (no leaked `q2ro_*`) and `losetup -a` has no leftover island loops.
5. Iterate based on evidence:
   - Missing libs → adjust `LD_LIBRARY_PATH` for that specific service.
   - Binder service timeouts / `IDomainPowerGate` / `oculus.internal.*` lookups → inspect strings from Step A and `servicemanager` / `dumpsys -l` output inside the island while running; add minimal safe stand-in methods if needed (build a new `.so`/binary with a new filename or extend `host.c` into a new standalone file compiled with the local cross toolchain — check how `build_20261225_121556` compiled `host.c`/`shim.c`, e.g. clang `--target=aarch64-linux-android` or bare `-nostdlib` freestanding as `host.c`/`shim.c` are written freestanding with custom `_start`!). Never break firmware blocks in `libq2island.so`.
   - `engine build differs` + thread-priority abort → compute correct offsets for this headset's `libtrackingengines.so` and build a rev-2 `libq2island.so` (new standalone file, keep firmware stubs byte-for-byte functionally identical) and `init` `--put` it.
   - VINTF `must be in VINTF manifest` / `not declared` → adjust VINTF hide policy narrowly (never unhide firmware HALs like `arfirmware`; never start power HAL).
   - Sensors sees cameras/IMU (`sensors.log` has `Detected firmware version`, `Syncboss`, IMU rates, camera frames) → check controller connection and `ctl_from_log` parsing against 2.10's log format (adjust `ctl_from_log` awk if 2.10 formats `Syncboss input` / `handedness` differently — compare with actual `sensors.log` lines!).

### Step D — Pack final production `boot_steamos.img` and flash `boot_a` ONLY (after tracking works)
1. Start from clean verified base `BASE\final_5cbc_20261225_141941\boot_steamos.img` (NOT `diag_boot.img` — production must NOT contain `q2-diagpc.service` or `autopc`; it already has `nobench` and `island_nopc` in `init` `fd257be8...`).
2. Use unmodified `BASE\src_20261225_121144\quest2-steamos-main\tools\repack_init.py` with:
   - `--in final_5cbc_20261225_141941\boot_steamos.img`
   - `--init island_fix_2_10\init` (same verified `init` unless you intentionally add a wrapper fix; assert `nobench` and `island_nopc` present and `q2-diagpc`/`autopc` absent)
   - `--put usr/share/q2vr/island/q2islandmount.py=<rev2 file>` and `--put usr/share/q2vr/island/q2island-inner.sh=<rev2 file>` (and `--put` `q2vintf.py`, `libq2island.so`, `q2island.sh`, `q2metapose` **only** if you changed those — all must exist in ramdisk or `repack_init.py` errors on missing `--put` path; the paths listed above are all present in ramdisk as verified).
3. Write a NEW output folder (e.g. `BASE\final_prod_<timestamp>\boot_steamos.img`) — never overwrite earlier images. Verify with `pack_boot_5cbc.py` style checks: kernel bytes identical to verified `5cbc` base, `wlan.ko` vermagic match, cmdline unchanged, size ≤ 80 MiB, `sha256` recorded, unpack ramdisk cpio to verify every `--put` file hash matches inside the image and `diagpc` is absent.
4. Reboot headset to bootloader (`adb` isn't up — use root serial `reboot bootloader` via `COM5`, or `systemctl reboot` then fastboot). Verify in fastboot:
   - `fastboot devices` serial == `1WMHHA69DN3026`
   - `fastboot getvar current-slot` == `current-slot: a`
   - `fastboot getvar unlocked` == `unlocked: yes`
   - `fastboot flash boot_a <final_prod_img>` (flash **`boot_a` only** — never `boot`, never `boot_b`).
5. `fastboot continue`: **fix the assert in `flash_boot_a_5cbc.py`** (do not reuse its buggy `'Resuming boot' in out` check): accept only `rc == 0 and 'OKAY' in out and 'FAILED' not in out`, OR if `FAILED (Status read failed (Too many links))` occurs on continue, verify actual boot via USB/serial/panel re-enumeration rather than blind retry. Confirm headset boots cleanly into SteamOS from internal flash without PC cable and Meta tracking starts by itself.
6. Once booted standalone, verify Wi-Fi/Steam login (`nmcli` via serial if user provides credentials — ask user with `question` tool when credentials needed; never guess), Touch controller tracking + buttons in SteamVR, and clean reboot persistence. Review `return_to_quest_os.py` with the user so they know how to return to Quest OS.

## 9. Key File Reference (All under `C:\Users\shiddypantz677\q2-steamos-setup\`)

- `HANDOFF_PROMPT.md` — this file (saved here so you can re-read sections).
- `island_fix_2_10\` — rev-1 `q2islandmount.py`, `q2island-inner.sh`, `init` (`nobench`/`island_nopc` verified), `q2island-inner.diff`. Do not treat rev-1 scripts as correct.
- `vm_kernel_build\make_island_fix.py` — rev-1 generator with exact-match replacement assertions (useful style reference; read-only base).
- `final_5cbc_20261225_141941\boot_steamos.img` — clean verified `5cbc` kernel image currently on flash `boot_a` (rev-1 scripts inside). Use as base for final `--put` build.
- `diag_boot_20261225_142655\diag_boot.img` — RAM-only diagnostic image currently booted (never flash).
- `src_20261225_121144\quest2-steamos-main\` — pristine repo (read-only!):
  - `image\src\island\` (`q2island-inner.sh`, `q2islandmount.py`, `q2island.sh`, `q2island-wait.sh`, `q2vintf.py`, `q2ctlinput.py`, `shim.c`, `host.c`, `metapose.c`, `logd.py`/`q2logd.py`)
  - `image\src\init\init`, `tools\repack_init.py`
  - `image\prebuilt\island\` and `build_20261225_121556\image\out\island\` (built `libq2island.so`, `q2islandhost`, `q2metapose`, etc.)
- `pre_install_backup_20261225_124715\` — verified pre-install backups (`boot_a` stock etc., untouched).
- `return_to_quest_os.py` — return-to-stock script (stock `boot_a` + `userdata` wipe; refuses slot != a; never touches `misc`).
- `flash_boot_a_5cbc.py` — `boot_a`-only flasher (fix its `continue` assert before reusing).
- `vm_kernel_build\` — QEMU `whpx` local Debian 12 kernel build environment and pack scripts (if a rebuild is ever needed; already built and verified).

Now start with **Step A** (clean stale `q2g_*` dm devices + run the read-only 2.10 library/VINTF/strings/`libtrackingengines.so` probe over `COM5`). Keep the user informed concisely at each milestone, and never relax any safety guard.

---

## 10. Appendix — Where Kernel Binaries and Source Live

- **Stock Meta `boot_a` backup (contains exact stock kernel):**
  - `pre_install_backup_20261225_124715\boot_a_stock_52371960023100150.img` (83,886,080 B). Stock kernel slice = offset `4096` (`page_size`), length `30,371,856` (`kernel_size` at header offset 8), uncompressed ARM64 `Image` (`ARMd` magic at slice+56), sha256 `aa86edbaff5f58272af3be0858ba003c775b1a4c660a1c6c2565e2d7ed6f318f`.
  - Same folder has stock `vbmeta_*_stock_fullpart.bin` and `manifest.json` (never modify).
- **`stock_kernel_extracted.bin` (in `BASE`):** 30,371,856 B, sha256 `ce0d0c66...` — differs from `boot_a` slice (`ARMd` at +2104, not +56; likely dumped from the other slot `boot_b` or an alternate read earlier in session). Do not assume it equals `boot_a` kernel; use the `boot_a_stock_...img` slice above when comparing against slot `_a`.
- **`boot_dt_current.bin` (in `BASE`):** 386,037 B, starts with FDT magic `d0 0d fe ed` — live flattened device tree captured earlier (`/sys/firmware/fdt` or dtb dump).
- **Meta kernel source code (`5cbc7f6969214ac13a3cedab15d5000b482ff03a`, branch `oculus-quest2-kernel-master` HEAD):**
  - **Extracted as plain Windows files in `oculus_kernel_5cbc7f6\`** (fetched from `https://github.com/facebookincubator/oculus-linux-kernel.git`; `git ls-remote` confirmed `refs/heads/oculus-quest2-kernel-master` == `5cbc7f6969214ac13a3cedab15d5000b482ff03a`):
    - `oculus_kernel_5cbc7f6\source\` — pristine checkout at exact commit (only 3 DOS-reserved `aux.*` files in nouveau/arc excluded via sparse-checkout; 13 netfilter case-pair files share NTFS paths — none relevant to `hollywood`).
    - `oculus_kernel_5cbc7f6\patched\` — exact Horizon OS 2.10 patch recipe applied (`scripts/kernel-patches-5cbc.sh`: `oculus-kernel-fixes.patch -C1`, skip `oculus-syncboss-old-driver.patch`, all 7 `q2-*` patches) — diff on all 20 patch-touched files **verified identical** to `vm_kernel_build\patches_5cbc7f_applied.diff` from the VM build. Contains `.config` = exact build `.config`.
    - `oculus_kernel_5cbc7f6\README_WINDOWS.md` — details (incl. `core.protectNTFS=false`/`core.symlinks=false` and avoiding `git checkout -f` which bypasses sparse-checkout on Windows).
    - `oculus_kernel_5cbc7f6\config\`, `patches\`, `scripts\` — extracted from `port_5cbc_scripts.tar.gz`.
  - Also exists **built** inside the QEMU VM disk `vm_kernel_build\vm_disk_5cbc.qcow2` at `/root/src` (along with AOSP clang r450784e at `/root/toolchain/clang` and port scripts at `/root/port`).
  - On Windows host you already have:
    - Exact applied diff: `vm_kernel_build\patches_5cbc7f_applied.diff`
    - Port kernel scripts/config/fragments: `vm_kernel_build\port_5cbc_scripts.tar.gz` (`kernel.config`, fragments, `kernel-patches-5cbc.sh`, `kernel-config.sh`) and repo `patches\`.
  - To read Meta source directly on Windows: fetch individual files from `https://raw.githubusercontent.com/facebookincubator/oculus-linux-kernel/5cbc7f6969214ac13a3cedab15d5000b482ff03a/<path>` or download `https://codeload.github.com/facebookincubator/oculus-linux-kernel/tar.gz/5cbc7f6969214ac13a3cedab15d5000b482ff03a` into a NEW folder (never touch pristine port repo) and apply the verified patch recipe; or tar `/root/src` out of QEMU.
- **Our built `5cbc` kernel artifacts (on Windows host):**
  - Folder `vm_kernel_build\out_5cbc_20261225_135721\`: `Image` (26,980,368 B raw uncompressed ARM64 Image), `kernel.release` (`4.19.325-cip132-st16-g5cbc7f696921-dirty`), `kernel.config` (`.config`), `Module.symvers`, `q2modules.tar.gz` (`wlan.ko`), `q2audio.tar.gz`, `build.log`.
  - Build recipe script: `vm_kernel_build\run_build_5cbc.sh` and `build_5cbc_vm.py`.
  - Packed boot images: `final_5cbc_20261225_141941\boot_steamos.img` (flashed on `boot_a`), `diag_boot_20261225_142655\diag_boot.img` (RAM-only currently running).
  - `q2msm` CI kernel module artifact also exists at `downloads_20261225_121037\ci_artifacts_full\q2msm_13786311381\kernel` (that's the SteamOS port's CI kernel, not our `5cbc` build — do not mix their modules with our `kernel.release`).
