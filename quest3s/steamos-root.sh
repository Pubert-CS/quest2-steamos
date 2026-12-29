# Quest 3S: what is different in the SteamOS root. It is /etc/q3s in the boot image, and image/src/init/init sources it
# right before it hands over to systemd ($NR = the new root, log = its log function). That file is also the mark by which
# the Quest 2 scripts know that they run on a Quest 3S.
Q=$NR/opt/q3s; W=$NR/etc/systemd/system; mkdir -p $Q/firmware $Q/modules

# On a disk that cannot be written the port leaves its fix-ups out, and Valve's own hardware services would start.
[ "$ROOTMODE" = rw ] || fail "Quest 3S: the disk is not writable"
# Valve's: the USB port's functions (SteamOS's disk hangs on that cable), updates, boot partitions, swap (it would go to the PC).
for u in usb-gadget.service usb-gadget-init.service usb-gadget.target rauc.service atomupd.service steamos-boot.service \
         swapfile.service home-swapfile.swap systemd-growfs-root.service; do ln -sf /dev/null $W/$u; done

# The port's groups for programs that may use the network (Android's kernel asks for them): its desktop makes them, too late for
# the network services of the first start.
for g in 3001:aid_bt 3002:aid_bt_net 3003:aid_inet 3004:aid_net_raw 3005:aid_net_admin; do
  grep -q "^${g#*:}:" $NR/etc/group || echo "${g#*:}:x:${g%%:*}:" >> $NR/etc/group
done

# Only the services that work here. The rest drives Quest 2 hardware: cameras, SyncBoss, Meta's tracker, power button, CPU
# numbers of an 8-core chip.
for l in $W/*.wants/q2-*; do
  case "${l##*/}" in q2-kmsd.service|q2-desktop.service|q2-klog.service|q2-shmclean.service) ;; *) rm -f "$l" ;; esac
done
# The first two give the USB port a new function, and SteamOS's disk hangs on that cable. The desktop starts the others: they
# load Quest 2 drivers and firmware and set up its Bluetooth chip.
for f in q2usbpc q2pcvr q2wifi q2audio q2bt q2fw; do printf '#!/bin/sh\necho "not on the Quest 3S"\nexit 1\n' > $NR/usr/bin/$f; chmod 755 $NR/usr/bin/$f; done
rm -f /dev/mem   # nothing may read the Quest 2's register addresses here

# Nobody else may touch the link the disk is on.
mkdir -p $NR/etc/NetworkManager/conf.d $NR/etc/systemd/network
printf '[keyfile]\nunmanaged-devices=interface-name:usb0\n' > $NR/etc/NetworkManager/conf.d/q3s.conf
printf '[Match]\nName=usb0\n\n[Link]\nUnmanaged=yes\n' > $NR/etc/systemd/network/00-q3s.network
printf '[Match]\nOriginalName=usb0\n\n[Link]\nNamePolicy=keep\nMACAddressPolicy=none\n' > $NR/etc/systemd/network/00-q3s.link

# Drivers and firmware from the boot image, for what is loaded later. No /usr/lib/modules: udev would load every driver.
if [ "$(cat $Q/modules/version 2>/dev/null)" != "$(uname -r)" ]; then
  rm -f $Q/modules/*; cp /lib/modules/* $Q/modules/ && uname -r > $Q/modules/version
fi
cp -ru /lib/firmware/. $Q/firmware/
printf /opt/q3s/firmware > /sys/module/firmware_class/parameters/path   # without a line end: the kernel takes that as part of the name

# If the disk hangs, no program can be started any more. This one lives in RAM and then tells the serial port why.
mkdir -p /run/q3s; cp /bin/busybox /lib/ld-musl-aarch64.so.1 /etc/q3s-watch /run/q3s/
cat > $W/q3s-watch.service <<'UNIT'
[Unit]
Description=Quest 3S: says on the serial port why the disk hangs
DefaultDependencies=no
[Service]
ExecStart=/run/q3s/ld-musl-aarch64.so.1 /run/q3s/busybox sh /run/q3s/q3s-watch
CPUSchedulingPolicy=fifo
CPUSchedulingPriority=90
UNIT

cat > $W/q3s-console.service <<'UNIT'
[Unit]
Description=Quest 3S: root shell on the USB serial port
DefaultDependencies=no
[Service]
ExecStart=/usr/bin/agetty -L -n -l /bin/bash 115200 ttyGS0 xterm-256color
Restart=always
RestartSec=1
UNIT
mkdir -p $W/sysinit.target.wants; ln -sf ../q3s-console.service ../q3s-watch.service $W/sysinit.target.wants/
# Sound: the DSP plays only for Qualcomm's Android libraries, so a small Android root (--add, /android) holds them.
if [ -d /android ]; then
  mkdir -p $Q/android; cp -a /android/. $Q/android/; cp /etc/q3s-sound $Q/sound; chmod 755 $Q/sound
  cat > $W/q3s-sound.service <<'UNIT'
[Unit]
Description=Quest 3S: audio DSP and speakers
After=basic.target
[Service]
Type=simple
ExecStart=/opt/q3s/sound
Restart=on-failure
RestartSec=10
StartLimitBurst=3
UNIT
  ln -sf ../q3s-sound.service $W/multi-user.target.wants/
fi
log "Quest 3S: $(ls $W/*.wants | grep -c '^q[23]') services, drivers in /opt/q3s/modules"
kill $CONSOLE; pkill getty; pkill -9 bash   # the console of the boot image; q3s-console takes over
