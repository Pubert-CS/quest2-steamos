# Building it yourself

Everything in the release images is built from this repository. You need:

- **GitHub Actions** (a fork of this repository, or the runs of this one) for the compiled parts: kernel, drivers, Mesa.
- **Linux or WSL** with `python3`, `sh` and `sha256sum` to put the boot image together (about 2 minutes).
- **The base image** `boot_steamos_desk204_phaseb4_caps_mmu.img` from the [latest release](../../releases/latest).

The result is `image/out/boot_steamos.img` (SteamOS on the internal storage) or `image/out/boot_steamos_usb.img` (SteamOS on the USB drive, for the first install). Flash it to the **boot partition only** ([INSTALL.md](INSTALL.md)).

The image won't be byte-identical to the released one: the CI builds stamp build times into the kernel and the modules. It behaves the same.

## 1. Get the build inputs

Run these workflows in the **Actions** tab (or download the artifacts of their latest runs here) and put the files in `image/art/`:

| Workflow | Artifact | File(s) for `image/art/` | What it is |
| --- | --- | --- | --- |
| `build-quest2-steamos` | `quest2-steamos` | `boot_steamos.img`, `q2modules.tar.gz` | Meta's Quest 2 kernel 4.19 with patches and config (only the kernel is used), plus the Wi-Fi driver built for it |
| `build-quest2-steamos` | `quest2-audio` | `q2audio.tar.gz` | The Kona sound modules (optional: without them there is no sound) |
| `build-q2msm` | `q2msm` | `q2msm.ko` (in `kernel/q2msm/`) | The GPU kernel driver: mainline Linux drm/msm ported to this kernel |
| `build-q2gpu` | `q2gpu-aarch64` | `q2gpu.tar.gz` | Mesa: Turnip (Vulkan) and freedreno (OpenGL) for the Adreno 650, plus zink. Run it with `debug` ticked only for crash analysis (artifact `q2gpu-aarch64-debug`: symbols kept, Mesa asserts on; not for the image) |
| `build-fuse-overlayfs` | `fuse-overlayfs-aarch64` | `fuse-overlayfs` | fuse-overlayfs 1.18 (the C version), needed by Lepton on kernel 4.19 |
| `build-q2gpu-android` | `q2gpu-android` | `q2gpu-android.tar.gz` | The same Mesa built for Android, for Android apps in Lepton (optional) |

Put the base image in `image/base/`. Its SHA-256 is in `image/inputs.sha256`; `build.sh` checks it.

## 2. Build

```
cd image
sh build.sh            # out/boot_steamos.img      (SteamOS on the internal storage)
USB=1 sh build.sh      # out/boot_steamos_usb.img  (SteamOS on the USB drive)
```

`build.sh` deletes and recreates `image/out/` every time, so copy the image somewhere else before the next run.

What it does:

1. Adds the kernel, the boot script (`image/src/init/init`), the GPU driver and the port's programs to the base image (`tools/inject_boot.py`). It also builds the Quest panel/camera bundle with `tools/q2apps_bundle.py` (`out/q2apps.tar.gz` -> `usr/share/q2vr/q2apps.tar.gz`); the boot script unpacks it to `/usr/lib/q2apps`, enables `q2-touch-tools` and `q2-scanout`, and starts `q2-panel` with SteamVR from `q2vrtest`, unless a hand install in `/opt/q2apps` is present. The settings and APK request services in the bundle are not enabled.
2. Merges all ramdisk layers into one (`tools/flatten_boot.py`); the boot partition is only 80 MiB.
3. Patches Meta's device tree for the stock 587 MHz GPU level (`tools/patch_dtb.py`, two values; it refuses any other device tree).
4. Sets the kernel command line (`tools/rebase_boot.py`): the GPU runs on Qualcomm's KGSL driver (with `Q2GPU_MSM=1` it adds `initcall_blacklist=kgsl_3d_init` and the GPU runs on q2msm instead), `loglevel=4`, SteamVR starts by itself, and for `USB=1` no `q2_rootdev=userdata`.
5. Refuses an image bigger than the 80 MiB boot partition and prints its SHA-256.

`REBUILD=1 sh build.sh` also recompiles the SteamVR driver, the pose reader and the camera tools from `image/src/` with `clang` + `lld` instead of using `image/prebuilt/`. The `build-q2tools` workflow does the same in CI.

## Which init?

`image/src/init/init` is the boot script of the release images, for both variants. Its `find_root()` uses the internal `userdata` partition when the kernel command line has `q2_rootdev=userdata` (`boot_steamos.img`), and otherwise looks for the SteamOS USB drive (`boot_steamos_usb.img`).

`initramfs/init-steamos` and `scripts/build_initramfs.sh` belong to the images that `build-quest2-steamos` packs for itself (USB only, from the early stage of the project). `build.sh` only takes the kernel from that workflow, so they are not part of the release images.

## Main images (`image/src/island/`) vs firmware 2.10 `v14` images

- `image/build.sh` (and `repack-init` when run on a release's `boot_steamos.img` / `boot_steamos_usb.img`) packs `image/src/island/q2island.sh`, `image/src/island/q2island-inner.sh` and the matching `q2islandhost` from `image/src/island/host.c` **together**, alongside `driver_q2hmd.so` and `libq2vrdisplay.so`. Single-controller announcement (each controller announced as it connects) and the one-time 60 s head-pose tracker restart (`desk-430`) are in this set, so those three tracker files must ship together.
- `tools/package_main_210.py` (and `repack-init`'s `main_210_boot_steamos.img` built from `final_prod_210_v14_*_boot_steamos.img`) replaces `init`, `usr/share/q2vr/driver_q2hmd.so`, `usr/share/q2vr/libq2vrdisplay.so` (driver and display layer always use the same lens model), the pose reader `usr/share/q2vr/island/q2metapose`, and **just the two v14 scripts** `q2island.sh` and `q2island-inner.sh` with the v14-specific recovery versions in `island_fix_2_10_rev2/v14_recovery/` (fresh/dead pose checks, bounded startup/sleep grace and one controller-independent retry from `image/src/island`'s `check_no_pose`, while keeping v14's own flock/inhibit, IMU210, ODM/APEX and firmware guards). The other v14 tracker files and `q2islandhost` from the base image stay byte for byte; it checks the pinned v14 base hashes before replacing. It also adds the slot repair (`sbin/q2gptfix_boot_a`), because `fastboot flash boot_a` clears the slot's priority. It verifies this after packing. Do not copy `image/src/island/` scripts or `q2islandhost` into a `v14` 2.10 image.

## Quest 3S: Meta's tracking test

Six small programs, built with the Android NDK (its `clang`), then the archive. `<firmware>` is the extracted Quest OS firmware. The archive holds Meta's and Qualcomm's files: keep it out of git and off the internet.

```
export MSYS_NO_PATHCONV=1    # Git Bash on Windows would change /system/bin/linker64
F="--target=aarch64-linux-android30 -O2 -w -DQ3S -nostdlib -fuse-ld=lld -Wl,-z,max-page-size=4096"
S="-Limage/src/island/stub -l:libc.so -l:libdl.so"
clang $F -fPIC -shared -Wl,-soname,libq2island.so -Wl,--hash-style=both -o libq2island.so image/src/island/shim.c $S
clang $F -fPIE -pie -Wl,-dynamic-linker,/system/bin/linker64 -Wl,-z,now -Wl,--hash-style=gnu -o q2islandhost island_fix_2_10_rev2/v14/host.c $S
clang --target=aarch64-linux-android34 -O2 -Wall -o q3camera quest3s/q3camera.c -ldl
clang --target=aarch64-linux-gnu -O2 -static -nostdlib -ffreestanding -fno-stack-protector -fno-builtin -fuse-ld=lld -fno-math-errno \
  -DQ3S -o q2metapose image/src/island/metapose.c    # -DQ3S: with recentering. Without it the Quest 2's, the same as before
clang --target=aarch64-linux-android34 -O2 -Wall -o hands quest3s/hands.c -ldl -lbinder_ndk
clang --target=aarch64-linux-android34 -O2 -Wall -o room quest3s/room.c -ldl -lm -lnativewindow
python -I quest3s/pack_island.py <firmware> libq2island.so q2islandhost q3camera q2metapose hands room q3s-meta.tar.gz
```

After a change to `native_handle_clone()` in `shim.c`: build `tools/test_handle.c` (command at its top) and run it with the new library on a headset, as the plain adb user.

What to do with it on the headset: "Meta's tracking" in `docs/Quest3S-Drivers.md`.

## Quest 3S: gamescope's pictures straight to the lens warp

A Vulkan layer for gamescope, built like the port's own ("Rebuilding the Vulkan layer by hand" below, which also explains `<vulkan headers>` and `libc.so.6`):

```
clang --target=aarch64-linux-gnu -O2 -fPIC -shared -nostdlib -ffreestanding -fno-stack-protector -fvisibility=hidden \
  -I<vulkan headers> -fuse-ld=lld -Wl,-soname,libq3sdirect.so -Wl,--no-undefined -o lib/libq3sdirect.so quest3s/q3sdirect.c libc.so.6
tar -czf direct.tgz --mode=755 lib/libq3sdirect.so
```

Give `direct.tgz` to `quest3s/pack_ramtest.py` with `--add`. Without it the desktop works too, with the pictures going through Xvfb.

gamescope's own Vulkan layer comes from the workflow `build-q3s-gamescope-layer.yml` (release 3.17.4, only the layer; SteamOS's gamescope 3.16.30 stays). Put its file into an archive as `lib/libVkLayer_FROG_gamescope_wsi_aarch64.so` and give that to `pack_ramtest.py` with `--add` too. `quest3s/steamos-root.sh` puts it into `/opt/q3s/vulkan/wayland`, only for Wayland programs, which crash with SteamOS's: `VK_IMPLICIT_LAYER_PATH=/opt/q3s/vulkan/wayland <program>`. SteamOS's stays the normal one, because Steam's desktop screen is black with the newer one. Why: the old layer handles the program's window events in the middle of `vkQueuePresentKHR`, so a program that then makes new pictures loses the ones the layer is still using.

`build-q3s-xrtest.yml` builds `hello_xr`, Khronos' OpenXR sample, to test SteamVR without a Steam account. It is in no image.

## The base image

`boot_steamos_desk204_phaseb4_caps_mmu.img` is a boot image from an earlier stage of the project. It stays frozen so builds start from the same point. It provides:

- the Android boot header and the kernel command line (which the build then edits),
- Meta's device tree (the same one as in `stock/`; the build patches the GPU levels),
- the small Alpine Linux ramdisk with busybox, bash, util-linux and the `qscreen`, `qlog`, `qrw` and `q2blit` tools,
- the Adreno 650 GPU firmware (`a650_sqe.fw`, `a650_gmu.bin`, from linux-firmware). The boot script also reads the GPU firmware from the headset's own vendor partition.

Its kernel and `init` are replaced during the build.

## What gets built where

| Part | Source | Build |
| --- | --- | --- |
| Kernel | `facebookincubator/oculus-linux-kernel` at commit `6e428607392d` + `patches/*.patch` + `config/` (see below) | `build-quest2-steamos` with AOSP clang r450784e |
| Wi-Fi driver | `qcacld-3.0` in the same kernel tree | same workflow |
| Sound modules | `techpack/audio` in the same kernel tree | same workflow |
| GPU kernel driver (`q2msm.ko`) | `kernel/q2msm/` (mainline drm/msm, adapted) | `build-q2msm` |
| Thread waits of Windows games (`ntsync-*.ko`) | `kernel/ntsync/` (Linux 6.14) | `kernel/ntsync/build.sh`, once per kernel; writes to `image/prebuilt/`. A new kernel needs a new one: check with `tools/check_module.py` |
| GPU userspace (`/opt/q2gpu`) | Mesa `4e1e46921e` + `patches/turnip-q2-drm.py` + `patches/turnip-q2-async.py` + `patches/turnip-q2-flushpass.py` + `patches/turnip-q2-querysleep.py` + `patches/turnip-q2-syncmerge.py` | `build-q2gpu` |
| Boot script | `image/src/init/init` | copied into the boot image by `build.sh` |
| SteamVR driver | `image/src/hmd/driver_q2hmd.cpp` | `build-q2tools`, or `REBUILD=1 sh build.sh` |
| SteamVR display layer | `image/src/layer/q2vrdisplay.c` + the compute shader `q2warp.comp` | `build-q2layer`; copy the result to `image/prebuilt/` |
| PC VR decoder library | `image/src/pcvr/q2vdec.c` | on the headset: `gcc -O2 -fPIC -shared -o libq2vdec.so q2vdec.c -ldl -lpthread && strip libq2vdec.so`; copy to `image/prebuilt/` |
| Quest panel picture, Quest APK layer (`tools/q2apps` only) | `image/src/q2tex/q2tex.c`, `image/src/questapk/q2quest.c` | clang; the command is at the top of each file. Copy to `image/prebuilt/` |
| Tracking helpers | `image/src/island/` | `metapose.c` and `host.c` with `build-q2tools` / `REBUILD=1`; `shim.c` needs the Android NDK |
| Ruby/Proton fix | `image/src/prof/q2rubyfix` (Python) | nothing to build |
| cabextract | [libmspack](https://github.com/kyz/libmspack) + musl, static aarch64 | prebuilt; see below |
| Bluetooth attach tool (`q2btattach`) | | prebuilt only (`image/prebuilt/q2btattach`) |

### Kernel patches

`build-quest2-steamos` applies these to Meta's tree, in this order:

| Patch | What it does |
| --- | --- |
| `oculus-kernel-fixes.patch` (or `-old`) | Build fixes so the tree builds with AOSP clang outside Meta's build system |
| `oculus-syncboss-old-driver.patch` | An older SyncBoss driver (controllers and IMU) that binds on firmware v59 |
| `q2-dmabuf-sync-file.patch` | Linux 6.0's dma-buf sync-file ioctls, needed by gamescope and Vulkan window-system code |
| `q2-audio-pinctrl-lpi-include.patch`, `q2-audio-no-pdr.patch` | The Kona sound modules build, and start without Android's PD mapper |
| `q2-bt-hci-qca-ldisc.patch` | Bluetooth (QCA6390) over the UART line discipline |
| `q2-display-vtotal.patch` | `/sys/kernel/q2display/vtotal`: the panel's frame length in lines (4916 = 90 Hz, 6145 = 72 Hz), changed without a mode set |

### Rebuilding the Vulkan layer by hand

```
cd image/src/layer
glslangValidator -V --target-env vulkan1.1 --vn q2warp_spv -o q2warp_spv.h q2warp.comp
clang --target=aarch64-linux-gnu -shared -nostdlib -fuse-ld=lld -Wl,-soname,libc.so.6 -o libc.so.6 libcstub.c
clang --target=aarch64-linux-gnu -O2 -fPIC -shared -nostdlib -ffreestanding -fno-stack-protector \
  -fvisibility=hidden -I<vulkan headers> -fuse-ld=lld -Wl,-soname,libq2vrdisplay.so \
  -o libq2vrdisplay.so q2vrdisplay.c libc.so.6
cp libq2vrdisplay.so ../../prebuilt/
```

`<vulkan headers>` is any folder with `vulkan/vulkan.h` (for example from the [Vulkan-Headers](https://github.com/KhronosGroup/Vulkan-Headers) repository), and `glslangValidator` comes with `glslang-tools`. The `build-q2layer` workflow runs exactly this.

### Rebuilding cabextract

It's a static aarch64 build of cabextract 1.11 (from libmspack) against musl libc, built with clang. Any static aarch64 cabextract works the same. Put it at `image/prebuilt/cabextract`.

## Legacy workflows

`build-quest2-ramonly`, `add-qscreen`, `repack-quest2-steamos`, `build-turnip`, `build-turnip-q2async`, `build-mesa-gl`, `fetch-quest2-kernel-parts` and `probe-steamos-rootfs` come from earlier stages of the project: the RAM-only test system, the first display tests and older GPU driver builds. The current image doesn't use them, but they still work and help when bringing up a new headset.
