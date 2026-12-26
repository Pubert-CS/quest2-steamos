#!/bin/bash
# RAM-only island + q2track_ossdk launcher. All logs in /run/q1q2/log; no persistent writes, no PC USB mode.
set -u
if [ "$(id -u)" != 0 ]; then echo "must run as root" >&2; exit 1; fi
[ ! -e /var/lib/q2/nosteamframeid ] || { echo "nosteamframeid guard present - refusing" >&2; exit 2; }
mkdir -p /run/q1q2/log
chmod 755 /run/q1q2 /run/q1q2/island
chmod -R a+rX /run/q1q2/island
rm -f /dev/shm/q2ossdk /dev/shm/q2ctl-go
echo "$(date +%T.%3N) start_island.sh launching /run/q1q2/island/q2island live" >> /run/q1q2/log/ram_island_boot.log
/bin/sh /run/q1q2/island/q2island live
rc=$?
echo "$(date +%T.%3N) q2island exited rc=$rc" >> /run/q1q2/log/ram_island_boot.log
exit $rc
