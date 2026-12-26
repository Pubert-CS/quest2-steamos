#!/bin/bash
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
