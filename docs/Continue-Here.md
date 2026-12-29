# Quest 3S port: continue here

Updated 2026-12-29. Branch `3S`, made from `main` at desk-456. Goal: everything the Quest 2 port does, on a Quest 3S (`panther`).

## State

- **Nothing has been flashed.** One RAM test so far (2026-12-29): the bootloader accepted the image, but the headset hung without USB and needed the power button. Cause: our gzip ramdisk came straight after the LZ4 one of `vendor_boot`, so the kernel never found our `init`. Fixed and reproduced offline; the fixed image has not run yet.
- RAM test image: `quest3s/init-ramtest` + `quest3s/pack_ramtest.py`. Built and checked offline (`tools/test_quest3s.py`).
- Kernel build: `.github/workflows/build-quest3s-kernel.yml`. Starts when `3S` is pushed; not known to finish yet.

## Next steps

1. RAM test: `fastboot boot quest3s/boot_q3s_ramtest.img`. Expect a blue, then a green LED and a serial port on the PC (115200). Get `/tmp/report.tgz` (`base64 /tmp/report.tgz`): merged device tree, bootconfig, display modes, kernel log. It restarts into Quest OS after 2 minutes if no PC sees it, else after 15 unless `/tmp/stay` exists.
2. Run the kernel workflow and fix what doesn't build. Then the same RAM test with the new `Image` and `q3smodules.tar.gz`.
3. SteamOS from a USB drive, with `q2_rootdev` unset, before anything touches `userdata`.
4. Display (`q2kmsd`), then GPU, SteamVR, tracking, sound, Wi-Fi and Bluetooth.

## What differs from the Quest 2

| Part | Quest 2 | Quest 3S | Work |
| --- | --- | --- | --- |
| Chip | SXR2130 (kona), 8 cores, 6 GB | SXR2230P (anorak), 6 cores: 0-1 up to 2.05 GHz, 2-5 up to 2.36 GHz, 8 GB | New CPU placement; there are no cores 6 and 7 |
| Kernel | 4.19, most drivers built in | 5.10.252, 266 modules | Stock lacks devtmpfs, user/PID namespaces, SysV IPC, file handles and btrfs, so it can't run systemd. Rebuild all of it |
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
- `fastboot boot` ends with "Status read failed (Too many links)" even when the image was accepted.

## Inputs

- Kernel source: `facebookincubator/oculus-linux-kernel`, branch `oculus-quest3s-kernel-master`, commit `2b9ef09509d0` (build 406924.2300.610). One firmware older than the headset's; the published config differs from the running one in 6 options.
- Stock images: firmware `4183210031400610`. The RAM test needs its `boot.img`.
- `config/quest3s-kernel.config` and `config/quest3s-modules.txt` were read from the headset.
