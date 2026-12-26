#!/bin/bash
# Stop the RAM Q1-Touch session cleanly and unmask stock runtime units (nothing persistent changed).
set -u
touch /run/q1q2/stop_vr 2>/dev/null || true
systemctl stop q2touch-vr.service 2>/dev/null || true
sleep 1
# Make sure no vrserver / vrcompositor survived outside unit cgroup
for p in vrserver vrcompositor vrmonitor vrwebhelper; do
  pkill -TERM -x "$p" 2>/dev/null || true
done
sleep 2
for p in vrserver vrcompositor vrmonitor vrwebhelper; do
  pkill -KILL -x "$p" 2>/dev/null || true
done
if [ -S /run/q2kms-ctl.sock ]; then q2kms hz 90 >/dev/null 2>&1 || true; fi
rm -f /dev/shm/q2ctl-go /dev/shm/q2tw 2>/dev/null || true
# Stop our RAM island (inner trap unmounts APEX loops, dm/loop read-only devices and chroot mounts)
systemctl stop q2touch-island.service 2>/dev/null || true
sleep 2
# Clean up any leftover chroot processes rooted at the island root (RAM test cleanup only)
for d in /proc/[0-9]*; do
  r=$(readlink "$d/root" 2>/dev/null || true)
  case "$r" in /run/q2island/root|/run/q2island/root/*) kill -KILL "${d#/proc/}" 2>/dev/null || true;; esac
done
# Remove runtime systemd masks placed during RAM test so stock units behave as before
systemctl unmask --runtime q2-vr.service q2-island.service q2-headtrack.service q2-ctltrack.service q2-blobs.service \
  q2-camframe.service q2-camframe2.service q2-camlive.service q2-camd.service >/dev/null 2>&1 || true
echo "RAM Q1-Touch session stopped. (Reboot returns headset to exact pre-test state.)"
