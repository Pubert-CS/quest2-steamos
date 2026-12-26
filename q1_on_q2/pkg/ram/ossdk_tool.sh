#!/bin/sh
# Run q2track_ossdk inside the running island chroot with the exact libossdk environment.
R=/run/q2island/root
[ -x "$R/data/local/tmp/q2track_ossdk" ] || { echo "q2track_ossdk not staged in chroot yet"; exit 1; }
APX=""; for a in $R/apex/*/lib64; do [ -d "$a" ] && APX="$APX:${a#$R}"; done
SYSLP=/system/lib64:/system_ext/lib64:/apex/com.android.runtime/lib64/bionic$APX
exec /usr/bin/env -i PATH=/system/bin:/system_ext/bin:/vendor/bin:/odm/bin LD_LIBRARY_PATH="$SYSLP" \
  LD_PRELOAD=/q2/libq2island.so ANDROID_ROOT=/system ANDROID_DATA=/data ANDROID_ART_ROOT=/apex/com.android.art \
  ANDROID_I18N_ROOT=/apex/com.android.i18n ANDROID_TZDATA_ROOT=/apex/com.android.tzdata \
  /usr/bin/chroot "$R" /data/local/tmp/q2track_ossdk "$@"
