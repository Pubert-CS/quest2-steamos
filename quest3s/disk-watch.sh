# /run/q3s/q3s-watch (q3s-watch.service): when requests to SteamOS's disk stay unanswered for 10 s, writes to the serial port
# what the headset is doing. Everything it uses is in /run, which is RAM. q3nbd restarts the headset after 40 s.
bb() { /run/q3s/ld-musl-aarch64.so.1 /run/q3s/busybox "$@"; }
dump() {
  echo "=== q3s-watch: the disk hangs, up $(bb cat /proc/uptime)"
  echo "-- connection"; bb cat /proc/net/tcp6
  echo "-- firewall tables"; bb cat /proc/net/ip6_tables_names /proc/net/ip_tables_names
  echo "-- interfaces"; bb ip addr show usb0; bb cat /proc/net/dev
  echo "-- counters"; bb grep -vE ' 0$' /proc/net/snmp6
  echo "-- programs"; bb top -b -n 1 | bb head -n 25
  echo "-- kernel"; bb dmesg | bb tail -n 150
  echo "=== end"
}
n=0; old=
while bb sleep 2; do
  read -r r _ _ _ w _ _ _ open _ < /sys/block/nbd0/stat
  if [ "$open" != 0 ] && [ "$r $w" = "$old" ]; then n=$((n + 1)); else n=0; fi
  old="$r $w"
  [ $n = 5 ] && { echo w > /proc/sysrq-trigger; dump > /run/q3s/stall.txt 2>&1; }
  [ $n -ge 5 ] && [ $((n % 5)) = 0 ] && bb timeout 8 /run/q3s/ld-musl-aarch64.so.1 /run/q3s/busybox cat /run/q3s/stall.txt > /dev/ttyGS0
done
