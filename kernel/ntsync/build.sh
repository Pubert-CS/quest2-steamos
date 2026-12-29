#!/bin/bash
# Builds ntsync.ko.  Run inside a patched and configured kernel tree (scripts/kernel-patches.sh, scripts/kernel-config.sh, then
# "make $MAKEVARS modules_prepare"; for firmware 2.10: vm_kernel_build/run_build_5cbc.sh):
#   bash <repo>/kernel/ntsync/build.sh <repo>        -> <repo>/image/prebuilt/ntsync-<kernel release>.ko
# Only the kernel files whose functions the module uses are compiled (about a minute): that gives their versions (CRCs), without which
# the headset's kernel refuses the module.  tools/check_module.py compares them with the finished kernel.
set -euo pipefail
R=$(cd "$1" && pwd); M=$(mktemp -d); trap 'rm -r "$M"' EXIT; cp "$R"/kernel/ntsync/{ntsync.c,ntsync.h,Makefile} "$M"
export MAKEVARS="ARCH=arm64 LLVM=1 LLVM_IAS=1 CROSS_COMPILE=aarch64-linux-gnu- REAL_CC=clang"
O="arch/arm64/kernel/arm64ksyms.o arch/arm64/kernel/process.o arch/arm64/kernel/cpufeature.o arch/arm64/lib/atomic_ll_sc.o
 drivers/char/misc.o fs/anon_inodes.o fs/file.o fs/file_table.o fs/open.o kernel/locking/mutex.o kernel/locking/spinlock.o kernel/module.o
 kernel/panic.o kernel/sched/core.o kernel/time/hrtimer.o lib/list_debug.o mm/slab_common.o mm/slub.o mm/usercopy.o"
make $MAKEVARS -j"$(nproc)" $O
[ -f vmlinux ] || for o in $O; do llvm-nm $o | awk '$3 ~ /^__crc_/ {printf "0x%s\t%s\tvmlinux\tEXPORT_SYMBOL\n", substr($1,9), substr($3,7)}'; done | sort -u > Module.symvers
make $MAKEVARS M="$M" KCFLAGS="-fmacro-prefix-map=$M/=" modules      # no folder names of this PC in the file
llvm-strip --strip-debug "$M/ntsync.ko"; cp "$M/ntsync.ko" "$R/image/prebuilt/ntsync-$(cat include/config/kernel.release).ko"
