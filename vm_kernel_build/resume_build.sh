#!/bin/bash
set -euo pipefail
exec > >(tee -a /root/build.log) 2>&1
echo "=== RESUME BUILD START $(date -u) ==="
export PATH="/root/toolchain/clang/bin:$PATH"
export DEBIAN_FRONTEND=noninteractive
export MAKEVARS="ARCH=arm64 LLVM=1 LLVM_IAS=1 CROSS_COMPILE=aarch64-linux-gnu- REAL_CC=clang"

cd /root/src
# Sanity: .config exists with required gates and old syncboss patch is NOT applied
grep -q '^CONFIG_SYNCBOSS_SPI=y' .config
! grep -q '^CONFIG_OCULUS_SWD=y' .config
grep -q 'meta,syncboss-spi' drivers/staging/oculus/mcu/syncboss/syncboss_spi_core.c
echo "Existing tree & .config verified (patches applied, native syncboss intact)."

/root/toolchain/clang/bin/clang --version | head -n 1
NCPU=$(nproc)
echo "--- resuming kernel Image build with -j$NCPU"
make $MAKEVARS -j"$NCPU" Image

test -f arch/arm64/boot/Image
REL=$(cat include/config/kernel.release)
echo "KERNEL RELEASE: $REL"
echo "native syncboss objects:"
find drivers -name 'syncboss_spi_core.o' -o -name 'syncboss_miscfifo.o' | tee /dev/stderr
grep -a -c 'meta,syncboss-spi' arch/arm64/boot/Image

echo "--- building wlan.ko"
make $MAKEVARS -j"$NCPU" modules_prepare
./scripts/mod/modpost -m -a -o Module.symvers vmlinux
make $MAKEVARS -j"$NCPU" M=drivers/staging/qcacld-3.0 modules
rm -rf /root/modstage
make $MAKEVARS M=drivers/staging/qcacld-3.0 INSTALL_MOD_PATH=/root/modstage INSTALL_MOD_STRIP=1 modules_install
test -n "$(find /root/modstage -name wlan.ko)"
tar -C /root/modstage -czf /root/q2modules.tar.gz lib

echo "--- building audio modules"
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
cp Module.symvers /root/Module.symvers

echo "--- uploading artifacts"
for f in arch/arm64/boot/Image /root/q2modules.tar.gz /root/q2audio.tar.gz /root/kernel.config /root/kernel.release /root/Module.symvers; do
  if [ -f "$f" ]; then
    bn=$(basename "$f")
    curl -fsS --retry 10 --retry-delay 2 -T "$f" "http://10.0.2.2:18080/upload/$bn" && echo "uploaded $bn" || echo "FAILED upload $bn"
  fi
done
echo "=== BUILD ALL DONE $(date -u) ===" | tee /root/build_done.txt
curl -fsS --retry 10 --retry-delay 2 -T /root/build_done.txt "http://10.0.2.2:18080/upload/build_done.txt" || true
exit 0
