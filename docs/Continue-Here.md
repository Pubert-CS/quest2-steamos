# Quest 3S port: continue here

Updated 2026-12-29. Branch `3S`, made from `main` at desk-456. Goal: everything the Quest 2 port does, on a Quest 3S (`panther`).

## State

- **Nothing has been flashed.** Everything so far ran from RAM with `fastboot boot`.
- **The RAM test works (2026-12-29).** Stock kernel, all 128 recovery drivers, root shell on a USB serial port, no writes to storage. The hardware report is on the PC in `quest3s/report-2026-12-29/` (not in git: it holds the serial number).
- **Screen: works (2026-12-29).** `qscreen -t -r 270` shows a clean, readable test card from our Linux at 90 Hz. The picture was scrambled until `qscreen` sent it as two planes, left and right half, like Meta's recovery and `q2kmsd`. One 1920-wide plane scrambles it, although the driver counts no underruns. `init-ramtest` also passes on the panel name from the kernel command line (`msm_drm.dsi_display0=`, "sharp EOS" here); before that the driver set up "sharp DVT".
- Quest OS starts normally after a RAM test (`reboot -f`), with nothing written to storage.
- RAM test image: `quest3s/init-ramtest` + `quest3s/pack_ramtest.py`, with the stock kernel or, with `--kernel` and `--modules`, our own. Checked offline by `tools/test_quest3s.py`.
- **Our own kernel boots (2026-12-29).** `.github/workflows/build-quest3s-kernel.yml` run 52497283596: `5.10.252-g2b9ef09509d0`, 268 drivers, none missing. From RAM all 128 recovery drivers load, the screen runs at 90 Hz without underruns, no warnings or crashes in the log, no writes to storage. devtmpfs, user/PID/IPC namespaces, cgroup2, overlayfs, SysV IPC and btrfs work, and debugfs is there. The other 140 drivers (GPU, Wi-Fi, sound, battery, cameras) have not been loaded yet.

## Next steps

1. Have the 270 degree rotation confirmed through the lenses (it is what Meta's recovery uses, `ROTATION_LEFT`). To repeat the RAM test: `fastboot boot quest3s/boot_q3s_ourkernel.img`, blue then green LED, serial port on the PC (115200). It restarts into Quest OS after 2 minutes if no PC sees it, else after 15 unless `/tmp/stay` exists.
2. Load the other drivers on our kernel, GPU (`msm_kgsl`) first. They need firmware from the stock `vendor` partition (ext4, mount read-only).
3. SteamOS from a USB drive, with `q2_rootdev` unset, before anything touches `userdata`.
4. Display (`q2kmsd`), then GPU, SteamVR, tracking, sound, Wi-Fi and Bluetooth.

## What differs from the Quest 2

| Part | Quest 2 | Quest 3S | Work |
| --- | --- | --- | --- |
| Chip | SXR2130 (kona), 8 cores, 6 GB | SXR2230P (anorak), 6 cores: 0-1 up to 2.05 GHz, 2-5 up to 2.36 GHz, 8 GB | New CPU placement; there are no cores 6 and 7 |
| Kernel | 4.19, most drivers built in | 5.10.252, 266 modules | Stock lacks devtmpfs, user/PID namespaces, SysV IPC, file handles and btrfs, so it can't run systemd. Ours has them; output has to be built outside the source tree (`O=`) |
| Boot image | Header v2 with device tree, 80 MiB | Header v4, 96 MiB; device tree and first drivers in `vendor_boot` | `inject_boot.py`, `flatten_boot.py`, `rebase_boot.py`, `patch_dtb.py` only know v2 |
| GPU | Adreno 650 | Adreno 740v3, up to 690 MHz; `a740v3_sqe.fw`, `gmu_gen70200.bin` | Turnip patches and firmware names; `q2-dmabuf-sync-file.patch` needs a 5.10 version |
| Panel | Both eyes stacked, 4916 lines at 90 Hz | Both eyes stacked, 1920x3664, 4915 lines at 90 Hz; 72/80/90/96/100/120 Hz by front porch | `q2kmsd` timing checks. `q2-display-vtotal` is probably not needed |
| Tracking | Meta's services in `q2island` | Same services, firmware 2.10 paths (`/odm/bin/trackingservice`), slot B | Start from `island_fix_2_10_rev2/v14`. Partition names end in `_b` |
| Lenses, IPD | Quest 2 model | Not looked at | New lens model in `driver_q2hmd` |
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
- Never run `q2logo`, `q2charge` or `qscreen -S` on a 3S as they are: they write to the Quest 2 splash address `0x9c000000`. The 3S splash is at `0xbfc00000`, 0x7e90000 bytes.
- The bootloader leaves the panel at 90 Hz. A legacy SETCRTC with exactly that mode fails with EINVAL ("active without enabled"). An atomic commit with `MODE_ID`, `ACTIVE` and both planes works, also after the output was off.
- Load drivers with their options from `/proc/cmdline`: `insmod` ignores them, `modprobe` reads them. Each headset can have another panel.
- `msm_drm` waits `/sys/class/firmware/timeout` seconds for a panel file before the display appears.
- Copying over the serial port: send at most about 24 KB at a time with a checksum; a 190 KB `base64` lost a few KB.

## Inputs

- Kernel source: `facebookincubator/oculus-linux-kernel`, branch `oculus-quest3s-kernel-master`, commit `2b9ef09509d0` (build 406924.2300.610). One firmware older than the headset's; the published config differs from the running one in 6 options.
- Stock images: firmware `4183210031400610`. The RAM test needs its `boot.img`.
- `config/quest3s-kernel.config` and `config/quest3s-modules.txt` were read from the headset.
