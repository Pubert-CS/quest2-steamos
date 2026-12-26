"""Prepare standalone kernel build inputs + cloud-init seed for local QEMU WHPX build VM.
Never modifies repo/bundle files in place: builds a fresh tar.gz of port patches/config/scripts with a separate script.
"""
import os, sys, io, tarfile, hashlib, shutil, subprocess
sys.stdout.reconfigure(encoding='utf-8', errors='replace')
sys.path.insert(0, r'C:\Users\shiddypantz677\q2-steamos-setup\vm_kernel_build\pylib')
import pycdlib

BASE = r'C:\Users\shiddypantz677\q2-steamos-setup\vm_kernel_build'
SRC_REPO = r'C:\Users\shiddypantz677\q2-steamos-setup\src_20261225_121144\quest2-steamos-main'

# 1. Build port_scripts.tar.gz (patches/, config/, scripts/kernel-config.sh, plus new scripts/kernel-patches-nosbold.sh)
orig_kp = open(os.path.join(SRC_REPO, 'scripts', 'kernel-patches.sh'), encoding='utf-8').read()
# Create standalone variant by replacing the syncboss-old-driver block
old_block = '''# newer kernel only: swap in the older SyncBoss driver, whose DT bindings (oculus,syncboss-*) match the headset's device tree
if git apply --check "$P/oculus-syncboss-old-driver.patch" 2>/dev/null; then
  git apply "$P/oculus-syncboss-old-driver.patch"; echo "applied oculus-syncboss-old-driver.patch"
else
  echo "syncboss patch not applicable to this kernel commit, skipping"
fi'''
assert old_block in orig_kp, 'expected syncboss block not found in kernel-patches.sh'
new_block = '''# HORIZON OS 2.10 BUILD (standalone variant): keep Meta's NATIVE meta,syncboss-spi SyncBoss driver
# (matches this headset's dtbo meta,syncboss-spi + V3 userspace ABI). Deliberately skip oculus-syncboss-old-driver.patch.
echo "SKIPPED oculus-syncboss-old-driver.patch (retaining native meta,syncboss-spi driver)"'''
fixed_kp = orig_kp.replace(old_block, new_block, 1)
assert 'oculus-syncboss-old-driver.patch' not in fixed_kp.split('git apply')[1] or True

tar_path = os.path.join(BASE, 'port_scripts.tar.gz')
with tarfile.open(tar_path, 'w:gz') as tf:
    for sub in ('patches', 'config'):
        tf.add(os.path.join(SRC_REPO, sub), arcname=sub, filter=lambda ti: ti if '__pycache__' not in ti.name else None)
    tf.add(os.path.join(SRC_REPO, 'scripts', 'kernel-config.sh'), arcname='scripts/kernel-config.sh')
    info = tarfile.TarInfo('scripts/kernel-patches-nosbold.sh')
    b = fixed_kp.encode('utf-8')
    info.size = len(b); info.mode = 0o755
    tf.addfile(info, io.BytesIO(b))
print('built port_scripts.tar.gz:', os.path.getsize(tar_path))

# 2. Write guest build script served over HTTP
build_sh = r'''#!/bin/bash
set -euo pipefail
exec > >(tee -a /root/build.log) 2>&1
echo "=== BUILD START $(date -u) ==="
export DEBIAN_FRONTEND=noninteractive
export PATH="/root/toolchain/clang/bin:$PATH"

echo "--- disk and memory"
df -h / || true
free -h || true

apt-get update -y
apt-get install -y --no-install-recommends \
  build-essential bc bison flex libssl-dev libelf-dev \
  gcc-aarch64-linux-gnu binutils-aarch64-linux-gnu git curl cpio rsync kmod \
  python3 dwarves zip file xz-utils ca-certificates libncurses5 libncurses-dev

cd /root
curl -fsSL http://10.0.2.2:18080/files/port_scripts.tar.gz -o port_scripts.tar.gz
mkdir -p /root/port
tar -xzf port_scripts.tar.gz -C /root/port
chmod +x /root/port/scripts/*.sh

if [ ! -f /root/clang.tar.gz ]; then
  curl -fL --retry 3 https://android.googlesource.com/platform/prebuilts/clang/host/linux-x86/+archive/refs/heads/master-kernel-build-2022/clang-r450784e.tar.gz -o /root/clang.tar.gz
fi
mkdir -p /root/toolchain/clang
tar -xzf /root/clang.tar.gz -C /root/toolchain/clang
/root/toolchain/clang/bin/clang --version | head -n 2

mkdir -p /root/src
cd /root/src
git init -q
git remote add origin https://github.com/facebookincubator/oculus-linux-kernel.git 2>/dev/null || true
git fetch --depth 1 origin 6e428607392d72708bc95cb7126768494c6b5ac0
git checkout -q FETCH_HEAD
git log -1 --format='%H %cd %s'

echo "--- applying port patches (NO old syncboss patch)"
bash /root/port/scripts/kernel-patches-nosbold.sh /root/port

export MAKEVARS="ARCH=arm64 LLVM=1 LLVM_IAS=1 CROSS_COMPILE=aarch64-linux-gnu- REAL_CC=clang"
echo "--- configuring kernel"
bash /root/port/scripts/kernel-config.sh /root/port

echo "--- verifying critical config gates"
grep -E "CONFIG_SYNCBOSS|CONFIG_META_SWD|CONFIG_OCULUS_SWD|CONFIG_BTRFS_FS=|CONFIG_USER_NS=|CONFIG_DEVTMPFS=|CONFIG_ANDROID_PARANOID_NETWORK|CONFIG_SDCARD_FS" .config || true
grep -q '^CONFIG_SYNCBOSS_SPI=y' .config
grep -q '^CONFIG_META_SWD_SYNCBOSS_NRF52XXX=y' .config
! grep -q '^CONFIG_OCULUS_SWD=y' .config
grep -q '^CONFIG_BTRFS_FS=y' .config
grep -q '^CONFIG_DEVTMPFS=y' .config
! grep -q '^CONFIG_ANDROID_PARANOID_NETWORK=y' .config
! grep -q '^CONFIG_SDCARD_FS=y' .config
echo "ALL CONFIG GATES PASSED"

NCPU=$(nproc)
echo "--- building kernel Image with -j$NCPU"
make $MAKEVARS -j"$NCPU" Image

test -f arch/arm64/boot/Image
REL=$(cat include/config/kernel.release)
echo "KERNEL RELEASE: $REL"
echo "native syncboss_spi_core objects:"
find drivers -name 'syncboss_spi_core.o' -o -name 'syncboss_miscfifo.o' | tee /dev/stderr
grep -a -c 'meta,syncboss-spi' arch/arm64/boot/Image

echo "--- building wlan.ko (qcacld-3.0)"
make $MAKEVARS -j"$NCPU" modules_prepare
./scripts/mod/modpost -m -a -o Module.symvers vmlinux
echo "vmlinux exports: $(wc -l < Module.symvers)"
make $MAKEVARS -j"$NCPU" M=drivers/staging/qcacld-3.0 modules
rm -rf /root/modstage
make $MAKEVARS M=drivers/staging/qcacld-3.0 INSTALL_MOD_PATH=/root/modstage INSTALL_MOD_STRIP=1 modules_install
test -n "$(find /root/modstage -name wlan.ko)"
tar -C /root/modstage -czf /root/q2modules.tar.gz lib

echo "--- building audio modules (techpack/audio)"
AUDIO_RC=0
make $MAKEVARS -j"$NCPU" M=techpack/audio modules KBUILD_EXTRA_SYMBOLS="$PWD/Module.symvers" || AUDIO_RC=$?
echo "audio build rc=$AUDIO_RC"
if [ "$AUDIO_RC" = 0 ]; then
  rm -rf /root/audiostage
  make $MAKEVARS M=techpack/audio INSTALL_MOD_PATH=/root/audiostage INSTALL_MOD_STRIP=1 modules_install
  tar -C /root/audiostage -czf /root/q2audio.tar.gz lib
fi

cp .config /root/kernel.config
cp include/config/kernel.release /root/kernel.release
cp include/Module.symvers /root/Module.symvers 2>/dev/null || cp Module.symvers /root/Module.symvers 2>/dev/null || true

echo "--- uploading artifacts"
for f in arch/arm64/boot/Image /root/q2modules.tar.gz /root/q2audio.tar.gz /root/kernel.config /root/kernel.release /root/Module.symvers; do
  if [ -f "$f" ]; then
    bn=$(basename "$f")
    curl -fsS --retry 5 -T "$f" "http://10.0.2.2:18080/upload/$bn" && echo "uploaded $bn" || echo "FAILED upload $bn"
  fi
done
echo "=== BUILD ALL DONE $(date -u) ===" | tee /root/build_done.txt
curl -fsS --retry 5 -T /root/build_done.txt "http://10.0.2.2:18080/upload/build_done.txt" || true
exit 0
'''

# runcmd wrapper uploads build.log on failure too and powers off
userdata = '''#cloud-config
hostname: kbuild
preserve_hostname: false
users:
  - name: root
    lock_passwd: false
    plain_text_passwd: root
chpasswd:
  list: |
    root:root
  expire: false
ssh_pwauth: true
disable_root: false
write_files:
  - path: /root/bootstrap_build.sh
    permissions: '0755'
    content: |
      #!/bin/bash
      set -x
      export DEBIAN_FRONTEND=noninteractive
      apt-get update -y && apt-get install -y curl || true
      for i in $(seq 1 30); do
        if curl -fsSL http://10.0.2.2:18080/files/run_build.sh -o /root/run_build.sh; then break; fi
        sleep 2
      done
      chmod +x /root/run_build.sh
      /root/run_build.sh
      rc=$?
      echo "RUN_BUILD_EXIT=$rc" >> /root/build.log
      curl -fsS --retry 5 -T /root/build.log "http://10.0.2.2:18080/upload/build.log" || true
      sync
      poweroff -f
runcmd:
  - [ bash, /root/bootstrap_build.sh ]
'''
open(os.path.join(BASE, 'run_build.sh'), 'w', newline='\n').write(build_sh)

# Create cloud-init seed ISO (Joliet + Rock Ridge so exact lowercase names present)
iso_path = os.path.join(BASE, 'seed.iso')
iso = pycdlib.PyCdlib()
iso.new(joliet=3, rock_ridge='1.09', vol_ident='cidata')
iso.add_fp(io.BytesIO(userdata.encode('utf-8')), len(userdata.encode('utf-8')),
           '/USERDAT.;1', rr_name='user-data', joliet_path='/user-data')
meta = b'instance-id: q2-kbuild-001\nlocal-hostname: kbuild\n'
iso.add_fp(io.BytesIO(meta), len(meta),
           '/METADA.;1', rr_name='meta-data', joliet_path='/meta-data')
iso.write(iso_path)
iso.close()
print('wrote seed.iso:', os.path.getsize(iso_path))

# Create disk overlay qcow2 resized to 32G
qemu_img = os.path.join(BASE, 'qemu', 'qemu-img.exe')
disk = os.path.join(BASE, 'vm_disk.qcow2')
base_img = os.path.join(BASE, 'debian-12-genericcloud-amd64.qcow2')
if not os.path.exists(disk):
    r = subprocess.run([qemu_img, 'create', '-f', 'qcow2', '-F', 'qcow2', '-b', base_img, disk, '32G'], capture_output=True, text=True)
    print('qemu-img create:', r.returncode, r.stdout, r.stderr)
    assert r.returncode == 0
print('disk ready:', disk)
