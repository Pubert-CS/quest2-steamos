from pathlib import Path
import subprocess as sp,os
if 'androidboot.hardware=hollywood' not in Path('/proc/cmdline').read_text().split() or not Path('/proc/device-tree/model').read_bytes().startswith(b'Hollywood'):raise SystemExit()
p=Path('/usr/bin/q2vrtest')
s=p.read_text()
old=next((l for l in s.splitlines() if l.startswith('IPDPOS=$(cat ') and l.endswith('IPDPOS=${IPDPOS:-2}')),None)
if not old:raise SystemExit()
new='IPDRAW=$(cat /sys/bus/i2c/devices/2-0056/adc_raw_value /sys/bus/iio/devices/iio:device*/in_voltage_ipd_sensor_input 2>/dev/null | head -n 1)\nIPDAUTO=$(cd /var/lib/q2/ipdcal 2>/dev/null && awk -v r="$IPDRAW" \'FNR == 1 { a[++n] = $1 + 0 }\n  END { if (n < 3 || r !~ /^[0-9]+$/ || (a[2] - a[1]) * (a[3] - a[2]) <= 0) exit\n        t = (r - a[1]) / (a[3] - a[1]); if (t < -0.25 || t > 1.25) exit\n        print (r - (a[1] + a[2]) / 2) * (a[3] - a[1]) < 0 ? 1 : (r - (a[2] + a[3]) / 2) * (a[3] - a[1]) < 0 ? 2 : 3 }\' IPD_MIN_ADC IPD_MID_ADC IPD_MAX_ADC 2>/dev/null)\nIPDPOS=$(cat /var/lib/q2/ipdpos 2>/dev/null | tr -cd 123 | head -c 1); IPDPOS=${IPDPOS:-${IPDAUTO:-2}}; echo "$IPDPOS" > /run/q2ipdpos'
tmp=p.with_suffix('.lensnew')
tmp.write_text(s.replace(old,new))
tmp.chmod(0o755)
sp.run(['/bin/sh','-n',str(tmp)],check=True)
os.replace(tmp,p)
