#!/bin/sh
# /opt/q3s/hardware (q3s-hardware.service): battery, Wi-Fi and Bluetooth.
echo 500000 > /sys/class/power_supply/usb/input_current_limit   # what a PC's USB port gives; the charger starts at 100 mA
for p in /sys/devices/system/cpu/cpufreq/policy*; do echo schedutil > $p/scaling_governor; done   # it starts at full speed, always

# Android tells the Wi-Fi driver this way that its firmware can be read now
echo 1 > /sys/devices/platform/soc/b0000000.qcom,cnss-qca6490/fs_ready
i=0; until [ -e /sys/class/net/wlan0 ]; do i=$((i+1)); [ $i -gt 30 ] && { echo "no wlan0"; break; }; sleep 1; done

# Bluetooth is the other half of that chip: power it off and on, then the program that joins it to the UART stays
for r in /sys/class/rfkill/*; do [ "$(cat $r/name)" = bt_power ] && { echo 1 > $r/soft; sleep 1; echo 0 > $r/soft; sleep 1; }; done
exec /usr/bin/q3sbtattach /dev/ttyHS0 8
