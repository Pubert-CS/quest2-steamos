#!/bin/bash
# Runs q2metaio (image/src/island/metaio.c: controller vibration) next to Meta's tracker, inside q2island's Android root.
R=/run/q2island/root; HERE=$(dirname "$(readlink -f "$0")")
while :; do
  P=$(pgrep -of /odm/bin/trackingservice)
  if [ -n "$P" ] && LP=$(tr '\0' '\n' < /proc/$P/environ | sed -n 's/^LD_LIBRARY_PATH=//p') && [ -n "$LP" ] &&
     nsenter -t $P -m install -m 755 "$HERE/q2metaio" $R/q2/q2metaio; then
    nsenter -t $P -m /usr/bin/env -i PATH=/system/bin LD_LIBRARY_PATH="$LP" LD_PRELOAD=/q2/libq2island.so ANDROID_ROOT=/system \
      ANDROID_DATA=/data /usr/bin/chroot $R /q2/q2metaio 2>&1 | grep --line-buffered -E '^q2metaio|Failed'
  fi
  sleep 5   # the tracker starts late, and once more after a failure
done
