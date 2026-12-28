#!/bin/sh
# Run as root after adding or changing a unit of ours.  /etc is an overlay that is mounted after systemd has read its units:
# what is only in the overlay is not started at boot.  So our units also go into the /etc below it, where init writes the image's.
set -eu
U=/var/lib/overlays/etc/upper/systemd/system; M=/run/q2lower
[ -d "$U" ] || { echo "no /etc overlay"; exit 0; }
mkdir -p $M; mount --bind / $M; trap 'umount $M; rmdir $M' EXIT
L=$M/etc/systemd/system
cd "$U"
for f in q2-apk.path q2-apk.service q2-bootanim.service q2-cable-watch.service q2-deskidle.service q2-keys.service q2-metaio.service q2-panel.service q2-scanout.service q2-settings.path \
         q2-settings.service q2-steamguard.service q2-touch-tools.service q2-buttons.service.d q2-desktop.service.d \
         q2-island.service.d q2-vr.service.d; do
  [ -e "$f" ] || continue
  cp -r "$f" "$L/"
done
find "$L" -path '*/q2-*' -name '*.conf' -exec chmod 644 {} +
mkdir -p "$L/multi-user.target.wants"
for f in multi-user.target.wants/q2-*; do
  n=${f##*/}; [ -e "$U/$n" ] && ln -sfn "../$n" "$L/multi-user.target.wants/$n"
done
sync; ls "$L/multi-user.target.wants" | grep -cE 'q2-(apk|cable-watch|deskidle|keys|panel|scanout|settings|steamguard|touch-tools)'
