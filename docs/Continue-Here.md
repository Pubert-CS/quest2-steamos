# Quest 3S port: continue here

Updated 2026-12-29. Branch `3S`, made from `main` at desk-456. Goal: everything the Quest 2 port does, on a Quest 3S (`panther`).

## State

- **SteamOS runs on the Quest 3S (2026-12-29)**, with the desktop and Steam's sign-in screen drawn by the GPU, sound, Bluetooth and Wi-Fi search. What works and what does not: `docs/Quest3S-Drivers.md`.
- **Nothing has been flashed.** The kernel and the start-up image come from RAM (`fastboot boot`), the disk comes from the PC over the USB cable. A restart brings Quest OS back; SteamOS does that by itself after 60 minutes, or when the PC stops answering for 40 s.
- Kernel: `build-quest3s-kernel.yml` (all 268 drivers), patches `patches/q3s-*`. In use: run 52507694626. Newer, not tried: run 52516764957, with `q3s-ncm-lost-timer.patch`.
- **Names on the headset are `q3s...`, not `q2...`** ("Names" in `docs/Quest3S-Drivers.md`). Checked on the PC only; the first start with it is still to come. Copy the disk's `.changes` file before.

| File | What it does |
| --- | --- |
| `quest3s/pack_ramtest.py`, `quest3s/init-ramtest` | The image for `fastboot boot`: loads the drivers, sets up USB, gets the disk; with `--steamos` it goes on into the port's own `/init` |
| `quest3s/steamos-root.sh` | What is different in SteamOS on a 3S: services, firmware, sound output |
| `quest3s/hardware.sh`, `sound.sh`, `q3stone.c` | Start battery, Wi-Fi and Bluetooth; the speakers |
| `quest3s/q3nbd.c`, `tools/q3s_serve.py` | The disk from the PC, and the headset's log into `quest3s/logs/` |
| `quest3s/remote.py`, `tools/q3s_remote.py` | The headset's desktop in a window on the PC, with mouse and keyboard |
| `tools/test_quest3s.py` | Checks all of it without a headset |

## Next steps

1. Start the new image and see that Wi-Fi, Bluetooth, sound output, charging, the PC window and the log start by themselves (each was only started by hand so far).
2. Join a Wi-Fi network (the first tries ended in "wrong key"), then sign in to Steam. The owner types both passwords.
3. Steam's picture joined by the GPU instead of the CPU (`q3scomposer`), then measure the desktop's frame pacing.
4. The new kernel (USB network fix).
5. Lens model for the 3S, gamescope on the panel, SteamVR, head tracking, cameras, controllers, video decoder.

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
