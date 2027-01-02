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

# The port's names: q2... is q3s... here (pack_ramtest.py). On a disk from before that, what the port wrote again under a new
# name goes under its old one. Compiled programs still open the three folders by the old names.
find $NR/etc $NR/usr/bin $NR/usr/lib/q3s $NR/usr/share/q3s* $NR/usr/local/bin $NR/home/.steamos/offload/usr/local/bin ! -type d -name '*q3s*' 2>/dev/null | while read -r f; do
  n=${f##*/}; rm -f "${f%/*}/${n%%q3s*}q2${n#*q3s}"
done
for n in neofetch fastfetch; do [ "$(readlink $NR/usr/bin/$n)" != q2fetch ] || ln -sf q3sfetch $NR/usr/bin/$n; done
for o in var/lib/q2 var/log/q2 usr/share/q2vr; do [ -e $NR/$o ] || ln -s q3s${o##*q2} $NR/$o; done
mkdir -p $W/q3s-klog.service.d   # SteamOS mounts its own /var/log later, and this is the first program of the port that uses it
cat > $W/q3s-klog.service.d/q3s.conf <<'CONF'
[Service]
ExecStartPre=-/bin/sh -c 'cd /var/log; [ -L q2 ] || [ ! -d q2 ] || [ -e q3s ] || mv q2 q3s; mkdir -p q3s; [ -e q2 ] || ln -s q3s q2'
CONF

# Only the services that work here. The rest drives Quest 2 hardware: cameras, SyncBoss, Meta's tracker, CPU
# numbers of an 8-core chip. q3s-flatpak fills the app store; q3s-leptonlog also connects Android apps to SteamVR.
for l in $W/*.wants/q3s-*; do
  case "${l##*/}" in q3s-kmsd.service|q3s-desktop.service|q3s-klog.service|q3s-shmclean.service|q3s-buttons.service|q3s-vr.service|q3s-settings.path|q3s-apk.path|q3s-flatpak.service|q3s-leptonlog.service) ;; *) rm -f "$l" ;; esac
done
# The first two give the USB port a new function, and SteamOS's disk hangs on that cable. The desktop starts the others: they
# load Quest 2 drivers and firmware and set up its Bluetooth chip.
for f in q3susbpc q3spcvr q3swifi q3saudio q3sbt q3sfw; do printf '#!/bin/sh\necho "not on the Quest 3S"\n' > $NR/usr/bin/$f; chmod 755 $NR/usr/bin/$f; done
mkdir -p $NR/var/lib/q3s; : > $NR/var/lib/q3s/nometabus   # the port's VR profile never lets the GPU sleep
# SteamVR: 90 Hz, a sharper picture (the Quest 2 has 72 Hz and 65 %) and the 3S's own controllers. Who chose something else keeps it.
# defaults185 and defaults268 are the port's marks: without them its first start deletes panelscale. sleepnomute: a restart during
# sleep left the sound off for good. meta_ctl_vel: the tracker's speed of the hands as it is predicts best here (the Quest 2 takes half). predict: the same for the head; with the Quest 2's 75 % the picture trailed it by 0.5 degrees.
M=$NR/var/lib/q3s/ctlmodel; ! grep -qx oculus_quest_plus_controller_ $M 2>/dev/null || rm $M   # the first default: its sticks do not move
for d in vrhz=90 panelscale=80 ctlmodel=oculus_quest_plus_q3s_ defaults185= defaults268= sleepnomute= meta_ctl_vel=1 gamescale=100 predict=100; do
  [ -e $NR/var/lib/q3s/${d%%=*} ] || echo ${d#*=} > $NR/var/lib/q3s/${d%%=*}
done
rm -f /dev/mem   # nothing may read the Quest 2's register addresses here

# Nobody else may touch the link the disk is on.
mkdir -p $NR/etc/NetworkManager/conf.d $NR/etc/systemd/network
# ... and Wi-Fi keeps one address: changing it takes the driver down and up at every search.
printf '[keyfile]\nunmanaged-devices=interface-name:usb0\n\n[device]\nwifi.scan-rand-mac-address=no\n' > $NR/etc/NetworkManager/conf.d/q3s.conf
printf '[Match]\nName=usb0\n\n[Link]\nUnmanaged=yes\n' > $NR/etc/systemd/network/00-q3s.network
printf '[Match]\nOriginalName=usb0\n\n[Link]\nNamePolicy=keep\nMACAddressPolicy=none\n' > $NR/etc/systemd/network/00-q3s.link

# Drivers and firmware from the boot image, for what is loaded later. No /usr/lib/modules: udev would load every driver.
if [ "$(cat $Q/modules/version 2>/dev/null)" != "$(uname -r)" ]; then
  rm -f $Q/modules/*; cp /lib/modules/* $Q/modules/ && uname -r > $Q/modules/version
fi
cp -ru /lib/firmware/. $Q/firmware/
ln -sf hpbtfw21.tlv $Q/firmware/qca/htbtfw21.tlv; ln -sf hpnv21.bin $Q/firmware/qca/htnv21.bin   # the names the driver asks for
# Steam's sign-in by phone wants to advertise. When it cannot, it switches Bluetooth off and on every 20 s and can leave it off.
# Two of SteamOS's settings stop it on Linux 5.10: with "LL privacy" advertising is off, and with Privacy the kernel gives this chip an
# address type without the address ("Invalid Parameters"; later kernels do).
for f in $NR/etc $NR/var/lib/overlays/etc/upper; do   # the second: SteamOS's own copy of a file in /etc that was changed on the headset
  [ ! -f $f/bluetooth/main.conf ] || sed -i -E 's/^(KernelExperimental|Privacy) /#&/' $f/bluetooth/main.conf
done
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
for d in dev proc sys; do mount --bind /$d $NR/$d; done   # the disk may have become bigger (tools/q3s_serve.py)
log "disk: $(chroot $NR /usr/bin/btrfs filesystem resize max / 2>&1 | tail -n 1)"
for d in dev proc sys; do umount $NR/$d; done
# PC VR: Valve's streaming client with the 3S's video decoder
P=$NR/usr/share/q3spcvr; R=$NR/opt/steamvr/tools/vrlink/bin/linuxarm64/run_vrlink.sh
mkdir -p $P/bin; cp /usr/share/q3svr/libq3vdec.so /usr/share/q3svr/vrlink-env.sh $P/; for f in se2 layered; do cp /etc/pcvr_$f.spv $P/q3spcvr_$f.spv; done
[ ! -f $R ] || grep -q vrlink-env $R || sed -i 's#^cd "${SCRIPT_DIR}"#&\n[ ! -r /usr/share/q3spcvr/vrlink-env.sh ] || . /usr/share/q3spcvr/vrlink-env.sh   \# Quest 3S#' $R
mkdir -p $Q/sharp; cp /etc/*XrApiLayer_Q3S_sharp.* $Q/sharp/   # sharp.c; the Lepton edits in init hand it to Android games
cp /etc/q3s-hardware $Q/hardware; cp /etc/q3s-remote $Q/remote; cp /etc/q3s-check $Q/check; cp /etc/q3s-storage $Q/storage; cp /etc/q3s-wear $Q/wear; cp /etc/q3s-mic $Q/mic; cp /etc/q3s-room $Q/room
if [ -f /lib/libq3sdirect.so ]; then   # gamescope's pictures straight to the lens warp; without it they go through Xvfb
  mkdir -p $Q/vulkan; cp /lib/libq3sdirect.so $Q/vulkan/
  cat > $Q/vulkan/q3sdirect.json <<'JSON'
{ "file_format_version": "1.2.0", "layer": { "name": "VK_LAYER_Q3S_direct", "type": "GLOBAL", "library_path": "./libq3sdirect.so",
  "api_version": "1.3.0", "implementation_version": "1", "description": "gamescope's pictures straight to the lens warp" } }
JSON
fi
L=libVkLayer_FROG_gamescope_wsi_aarch64.so
if [ -f /lib/$L ]; then   # gamescope's own layer from a newer release, only for Wayland programs: they crash with SteamOS's, and Steam's desktop
  # screen stays black with the newer one. Use: VK_IMPLICIT_LAYER_PATH=/opt/q3s/vulkan/wayland <program>
  mkdir -p $Q/vulkan/wayland; cp /lib/$L $Q/vulkan/wayland/
  sed "s|\"library_path\".*|\"library_path\": \"/opt/q3s/vulkan/wayland/$L\",|" $NR/usr/share/vulkan/implicit_layer.d/VkLayer_FROG_gamescope_wsi.aarch64.json > $Q/vulkan/wayland/gamescope.json
  # an earlier image had put the newer one in SteamOS's place
  [ ! -e $Q/vulkan/$L.steamos ] || { cp -p $Q/vulkan/$L.steamos $NR/usr/lib/$L.new && mv $NR/usr/lib/$L.new $NR/usr/lib/$L && rm $Q/vulkan/$L.steamos; }
fi
cat > $W/q3s-hardware.service <<'UNIT'
[Unit]
Description=Quest 3S: battery, Wi-Fi and Bluetooth
[Service]
ExecStart=/opt/q3s/hardware
Restart=on-failure
RestartSec=10
UNIT
cat > $W/q3s-remote.service <<'UNIT'
[Unit]
Description=Quest 3S: the desktop in a window on the PC (tools/q3s_remote.py)
[Service]
Environment=DISPLAY=:0
ExecStart=/opt/q3s/remote
Restart=on-failure
RestartSec=5
UNIT
cat > $W/q3s-wear.service <<'UNIT'
[Unit]
Description=Quest 3S: recentering, and waking when the headset is picked up
[Service]
ExecStart=/opt/q3s/wear
Restart=always
RestartSec=5
UNIT
cat > $W/q3s-mic.service <<'UNIT'
[Unit]
Description=Quest 3S: the PC's microphone over the USB cable (tools/q3s_mic.py)
[Service]
ExecStart=/opt/q3s/mic
Restart=always
RestartSec=5
UNIT
cat > $W/q3s-room.path <<'UNIT'
[Unit]
Description=Quest 3S: the view of the room is switched on
[Path]
PathExists=/run/user/1000/q3s-room
UNIT
cat > $W/q3s-room.service <<'UNIT'
[Unit]
Description=Quest 3S: the view of the room in SteamVR
StartLimitIntervalSec=0
[Service]
User=steamos
Environment=HOME=/home/steamos DISPLAY=:0 XDG_RUNTIME_DIR=/run/user/1000
ExecStartPre=/bin/sh -c 'until pgrep -x vrcompositor >/dev/null && test -e /tmp/q3svr/pid; do [ -e /run/user/1000/q3s-room ] || exit 0; sleep 2; done'
ExecStart=/opt/q3s/room
Restart=on-failure
RestartSec=3
TimeoutStartSec=infinity
NoNewPrivileges=yes
UNIT
# WirePlumber gives Bluetooth sound only to somebody who sits at a login screen; there is none here
mkdir -p $NR/etc/wireplumber/wireplumber.conf.d
echo 'wireplumber.profiles = { main = { monitor.bluez.seat-monitoring = disabled } }' > $NR/etc/wireplumber/wireplumber.conf.d/90-q3s-bluetooth.conf
ln -sf ../q3s-hardware.service ../q3s-remote.service ../q3s-wear.service ../q3s-mic.service ../q3s-room.path $W/multi-user.target.wants/
cp /etc/q3s-adb $Q/adb
if grep -q q3s_storage=run /proc/cmdline; then
  cat > $W/q3s-adb.service <<'UNIT'
[Unit]
Description=Quest 3S: adb over the USB cable
[Service]
Environment=ADB_USER=steamos ADB_ALLOW_ROOT=true
ExecStartPre=/opt/q3s/adb pre
ExecStart=/usr/lib/android-sdk/platform-tools/adbd
ExecStartPost=/opt/q3s/adb on
ExecStopPost=-/opt/q3s/adb off
Restart=always
RestartSec=1
UNIT
else   # the disk is on the cable, and a new USB device would interrupt it
  cat > $W/q3s-adb.service <<'UNIT'
[Unit]
Description=Quest 3S: adb over the network of the USB cable
[Service]
Environment=ADB_USER=steamos ADB_ALLOW_ROOT=true ADBD_PORT=5555
ExecStartPre=/opt/q3s/adb net
ExecStart=/usr/lib/android-sdk/platform-tools/adbd
Restart=always
RestartSec=1
UNIT
fi
ln -sf ../q3s-adb.service $W/multi-user.target.wants/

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
  # the speakers as SteamOS's output; the pipe has to be there before the desktop's sound server
  mkfifo -m 666 /run/q3s-sound /run/q3s-mic
  mkdir -p $NR/etc/pipewire/pipewire-pulse.conf.d
  cat > $NR/etc/pipewire/pipewire-pulse.conf.d/q3s.conf <<'CONF'
pulse.cmd = [ { cmd = "load-module" args = "module-pipe-sink file=/run/q3s-sound sink_name=q3s_speakers format=s16le rate=48000 channels=2 sink_properties=device.description=Quest3S-speakers" flags = [ ] }
  { cmd = "load-module" args = "module-pipe-source file=/run/q3s-mic source_name=q3s_mic format=s16le rate=48000 channels=1 source_properties=device.description=PC-microphone" flags = [ ] }
  { cmd = "set-default-source" args = "q3s_mic" flags = [ nofail ] } ]
CONF
fi
log "Quest 3S: $(ls $W/*.wants | grep -c '^q3s') services, drivers in /opt/q3s/modules"
kill $CONSOLE; pkill getty; pkill -9 bash   # the console of the boot image; q3s-console takes over
