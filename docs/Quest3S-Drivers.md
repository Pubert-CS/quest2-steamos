# Quest 3S: what works

Updated 2026-12-29. Own kernel 5.10.252 (`build-quest3s-kernel.yml`), started from RAM. Nothing on the headset was written.

- **Works**: measured on the headset, the result is in the table.
- **Partly**: the driver runs and something was measured, but a part is missing or wrong.
- **Loads only**: the driver found its hardware. Nobody has seen it do its job yet.
- **Not supported**: tried and failed, or left out on purpose.

## Hardware

| Part | State | What was measured, what is missing | Needs |
| --- | --- | --- | --- |
| GPU, Vulkan | Works | Vulkan 1.4 on "Turnip Adreno (TM) 740v3"; memory shared with the CPU reads back right | `msm_kgsl`, `gpucc-anorak`, `a740v3_*`, `gmu_gen70200.bin`, the port's Mesa |
| GPU, OpenGL ES | Works | OpenGL ES 3.2 through zink. glmark2 at 5120x2560, off screen: score 221 | same |
| GPU and display sharing buffers | Works | GBM buffers accepted by the display driver (PRIME, ADDFB2) | same |
| GPU sync files | Not tested | The first kernel lacked the call; `q3s-dmabuf-sync-file.patch` adds it | new kernel |
| Screen | Works | GPU picture for 12 s: 1082 frames, 90.00 per second, none late. Needs two planes | `msm_drm` with the panel name as option |
| Rotation and lenses | Not tested | 270 degrees, like Meta's recovery; not confirmed by eye with the GPU picture. No lens correction | |
| 72/80/96/100/120 Hz | Not tested | The modes are listed | |
| GPU clock and heat | Works | 285 MHz with a light picture, 690 MHz under load, 55 °C at most | |
| CPU clock | Partly | The scaling drivers are there; no load test | |
| Fan | Works | Levels 0-5, 3000-4400 rpm. It speeds up by 150 rpm a second | `pwm-tach-fan` |
| Battery level | Works | Level, temperature, current, charge cycles | `bq27z561` |
| Charging | Partly | The charger answers once the ADSP runs. On the PC's cable the battery went down: the port asked for 2 mA. Now 500 mA, not measured yet | `qti_battery_charger_main`, `adsp.*` |
| USB-C, device mode | Works | Serial console and network to the PC at once: 14 MB/s on a USB 2 cable, checksum right | `dwc3-msm` |
| USB-C, host mode | Not tested | Type-C port 0 appears | |
| Wi-Fi | Loads only | Firmware runs, `wlan0` is there. No scan, and the address is a placeholder | `cnss2`, `wlan`, `qca6490` files |
| Bluetooth | Not supported yet | The chip answers, but in a format the driver did not know: `q3s-bluetooth-qca6490.patch`, not tried yet | `btpower`, `qca/` files |
| Speakers | Partly | Meta's audio graph loads and plays: 3.00 s of a test tone went out in 2.91 s, and both amplifiers switched on for it and off again (register 0x210F). Nobody has listened yet. At most 10 % loud on purpose: the stream that measures the speakers' heat is not set up. SteamOS's own sound is not connected yet | ADSP; a small Android root with `libagm`, `audioadsprpcd`, `pd-mapper`; `quest3s/q3stone.c`, `quest3s/sound.sh` |
| Microphones | Not supported | Their power switch belongs to the TrustZone app `sensorlock`, which does not load outside Quest OS. Left alone on purpose | |
| Head motion sensor | Partly | 490 samples a second, 1.003 g at rest, no bad packets. Closing it: the SyncBoss does not go to sleep within 5 s (a kernel warning) | `meta_swd`, `syncboss_*`, `transaction_length` 248 |
| Controllers, vibration | Not tested | The radio is in the SyncBoss | |
| Cameras (6) | Loads only | `cam-sensor0` to `5`. No picture taken | `camera` |
| Video decoder and encoder | Loads only | `video32`, `video33`. Nothing decoded | `msm_video`, `vpu33_4v` |
| Light sensor | Loads only | No reading taken | `vd6281_adapter` |
| ADSP, CDSP | Works | Both report "running"; the ADSP restarts cleanly | their firmware |
| Built-in storage | Partly | The partitions can be seen. Never written. SteamOS mode leaves the driver out | `ufs_qcom` |
| Head tracking (6DoF) | Not tested | Meta's tracking services, as on the Quest 2 | |

## Drivers left out on purpose

| Driver | Why |
| --- | --- |
| `qcom_spss`, `spcom`, `spss_utils` | Secure processor: it holds keys |
| `pdfu_initiator` | Updates the charger's firmware |
| `sensorlock` | See Microphones |
| `ufs_qcom` (SteamOS mode only) | Without it nothing can write to the headset's storage |
| `sched-walt`, `llcc_perfmon` | Quest OS does not load them either |
| `usb_f_ccid/cdev/diag/gsi/qdss`, `dcc_v2`, `core_hang_detect`, `qcom_soc_wdt`, `gh_virt_wdt` | Debugging and watchdogs, not looked at |

## Changes to the kernel

| Change | Why | Tested |
| --- | --- | --- |
| `config/quest3s.fragment` | What systemd and SteamOS need; no LTO; network block device; game controllers | Boots; the last two not yet |
| `q3s-dmabuf-sync-file.patch` | Linux 6.0's sync-file calls, which gamescope and Vulkan windows use | No |
| `q3s-no-mcu-flashing.patch` | Refuses firmware updates of the SyncBoss and the controllers | No |
| `q3s-bluetooth-qca6490.patch` | Bluetooth setup in the newer chips' format | No |

## Things that went wrong, and the fix

- **Sound card missing, "apm is not up".** The ADSP's audio part starts only when two of Meta's programs run first: `pd-mapper` and `audioadsprpcd audiopd`. `pd-mapper` drops its rights, so `/dev/urandom` has to be readable for everybody.
- **The DSP refuses the audio graph (error 1), then crashes on it.** Meta's plug-ins `xra_render_capi.so` and `xra_capture_capi.so` come from `/vendor/lib/rfsa/adsp`, not from `/vendor/dsp`, and need the `xra_resources` folder next to them. Without that folder the ADSP crashes; it restarts by itself in 0.15 s.
- **Sound card waits for ever.** The kernel holds it back until `sensorlock` has a driver. Giving that device any driver (`driver_override`) lets the speakers start; the microphones stay without power.
- **`/dev/syncboss0`: ENODEV, then EINVAL.** Load `meta_swd` first, then set `transaction_length`.
- **Screen scrambled.** One plane cannot feed 1920 pixels of width: two planes, left and right half.
- **Windows keeps the driver for the console alone** when the network link is added. The link has its own USB product number.
