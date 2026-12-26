from pathlib import Path
import ast, hashlib, subprocess, sys
base=Path(__file__).resolve().parent
rev=base.parent/'island_fix_2_10'
src=base.parent/'src_20261225_121144/quest2-steamos-main/image/src/island'
out=base/sys.argv[1]
out.mkdir(exist_ok=True)
def load(p,digest):
    b=p.read_bytes()
    assert hashlib.sha256(b).hexdigest()==digest
    return b.decode()
def replace(s,x,y,count=1):
    assert s.count(x)==count,(x,s.count(x))
    return s.replace(x,y)
def write(name,s):
    p=out/name
    b=s.encode()
    if p.exists(): assert p.read_bytes()==b,name
    else: p.write_bytes(b)
    if name.endswith('.sh'): subprocess.run([r'C:\Program Files\Git\bin\bash.exe','-n',p.name],cwd=out,check=True)
    if name.endswith('.py'): ast.parse(s)
    print(name,len(b),hashlib.sha256(b).hexdigest())
mount=load(rev/'q2islandmount.py','0a61f696cd3ce45195815123988c46066e7caa5f5fc4f67598615f63c03082e2')
mount=mount[:mount.index('mounted = []')]+(base/'mount_body.txt').read_text()
write('q2islandmount.py',mount)
w=load(src/'q2island.sh','ef52a6c9f928ff5920e638dc5c358d5c57e314c6351ad72d6e9a9b0cfc801221')
w=replace(w,'rm -rf $O; mkdir -p $O','''exec 8>/run/q2island.lock
flock -n 8 || exit 2
BIN=$(dirname "$(readlink -f "$0")")
[ ! -e /var/lib/q2/nosteamframeid ] || exit 2
if [ -d "$O" ]; then
  prev=$(mktemp -d /var/log/q2/island-previous.XXXXXXXX) || exit 2
  mv "$O" "$prev/island" || exit 2
fi
mkdir -p "$O" || exit 2''')
w=replace(w,'/bin/bash /usr/bin/q2island-inner','/bin/bash "$BIN/q2island-inner"',3)
w=replace(w,'  log "island finished','''  python3 "$BIN/q2islandmount" down >> "$O/run.txt" 2>&1 || log "outer cleanup incomplete"
  log "island finished''')
write('q2island.sh',w)
s=original=load(rev/'q2island-inner.sh','88ca1d8b4183fbfd4d5be4904afd1e60a0905ca2d51ccff0d65649b3a17b5c4a')
def r(a,b,n=1):
    global s
    s=replace(s,a,b,n)
r('PIDS=""','''PIDS=""
BIN=$(dirname "$(readlink -f "$0")")
CLEANED=0; MADE_CPUSET=0; APEX_SKIP_DIR=""''')
r('/usr/bin/q2islandmount','"$BIN/q2islandmount"',2)
r('cleanup() {','''cleanup() {
  [ "$CLEANED" = 0 ] || return 0
  CLEANED=1; trap '' TERM INT HUP''')
i=s.index('  # Kill any process')
j=s.index('  for n in binder',i)
s=s[:i]+'''  [ -z "${LOGD:-}" ] || kill "$LOGD" 2>/dev/null
  for d in /proc/[0-9]*; do
    for field in root cwd; do
      case "$(readlink "$d/$field" 2>/dev/null)" in
        "$R"|"$R"/*|"$RUN/parts"|"$RUN/parts"/*) kill -KILL "${d#/proc/}" 2>/dev/null; break;;
      esac
    done
  done
  for mp in "$R" "$RUN/parts" "$RUN"/fw_*; do
    mountpoint -q "$mp" || continue
    umount -R "$mp" || { sleep 1; umount -R "$mp" || umount -R -l "$mp"; }
  done
  sleep 1
  python3 "$BIN/q2islandmount" down >> "$O/run.txt" 2>&1
'''+s[j:]
r('  rmdir /dev/cpuset 2>/dev/null','  [ "$MADE_CPUSET" = 1 ] && ! mountpoint -q /dev/cpuset && rmdir /dev/cpuset 2>/dev/null')
r('  [ -n "${LOGD:-}" ] && kill $LOGD 2>/dev/null; ','  ')
r('python3 "$BIN/q2islandmount" up','''[ ! -e /var/lib/q2/nosteamframeid ] || abort "Steam firmware guard missing"
mkdir -p "$RUN/parts" && mount -t tmpfs tmpfs "$RUN/parts" || abort "parts tmpfs"
python3 "$BIN/q2islandmount" up''')
r("for opts in ('ro,noload', 'ro'):","for opts in ('ro,noload',):")
r('  "$R/system/apex/com.android.art.apex|com.android.art"', '  "$R/system/apex/com.android.os.statsd.apex|com.android.os.statsd" \\\n  "$R/system/apex/com.android.art.apex|com.android.art"')
r('mount --rbind /dev $R/dev; mount --rbind /proc $R/proc; mount --rbind /sys $R/sys','mount --rbind /dev $R/dev && mount --rbind /proc $R/proc && mount --rbind /sys $R/sys || abort "virtual filesystems"')
r('mkdir -p /dev/cpuset 2>/dev/null; mount -t tmpfs -o mode=755 tmpfs $R/dev/cpuset && \\','''if [ ! -d /dev/cpuset ]; then mkdir /dev/cpuset || abort "cpuset"; MADE_CPUSET=1; fi
mount -t tmpfs -o mode=755 tmpfs $R/dev/cpuset || abort "cpuset tmpfs"''')
r('$R/data/misc/tracking $R/data/local/tmp','$R/data/vendor/misc/tracking $R/data/misc $R/data/local/tmp')
r('chmod -R 777 $R/data;', 'ln -s /data/vendor/misc/tracking "$R/data/misc/tracking" || abort "tracking dir"\nchmod -R 777 $R/data;')
r('if [ -d $SW ]; then','[ -f "$SW/update_firmware" ] || abort "swd layout"\nif [ -d $SW ]; then')
r('if [ ! -e "$R/system/bin/linker64" ]','if [ ! -x "$R/apex/com.android.runtime/bin/linker64" ]')
r('log "  linker64 present','chroot "$R" /system/bin/linker64 --help >/dev/null 2>&1 || abort "linker64 failed"\nlog "  linker64 present')
r('/system/bin/linkerconfig','/apex/com.android.runtime/bin/linkerconfig')
r('PATH=/system/bin:/vendor','PATH=/system/bin:/system_ext/bin:/vendor')
r('/system/bin/hw/vendor.oculus.hardware.telemetry','/system_ext/bin/hw/vendor.oculus.hardware.telemetry',2)
r('/system/bin/telemetry','/system_ext/bin/telemetry')
r('/system/bin/mrsystemservice','/system_ext/bin/mrsystemservice',2)
r('/system/bin/trackingservice','/odm/bin/trackingservice')
r('/system/bin/trackingfidelityservice','/system_ext/bin/trackingfidelityservice')
r('start cameramux "$SYSLP" /system/bin/cameramuxmodeservice\n','')
for name,path in [('iad','/odm/bin/hw/vendor.oculus.hardware.sensors@1.0-iad'),('cameramux','/system/bin/cameramuxmodeservice'),('fidelity','/system_ext/bin/trackingfidelityservice')]:
    a=s.index('alive '+name+' || start ')
    b=s.index(' ;;',a)
    r(s[a:b],'if [ -x "$R'+path+'" ]; then '+s[a:b]+'; else echo "$req" >> "$RUN/ctl.refused"; fi')
r('if [ -e /sys/kernel/boot_cdsp/boot ]; then','''cdsp_state=""
for sub in /sys/bus/msm_subsys/devices/*; do
  [ "$(cat "$sub/name" 2>/dev/null)" = cdsp ] && cdsp_state=$(cat "$sub/state")
done
if [ "$cdsp_state" = ONLINE ]; then log "  cdsp already online"
elif [ -e /sys/kernel/boot_cdsp/boot ]; then''')
r('2>>$O/run.txt\nwhile read -r orig copy','2>>$O/run.txt || abort "manifest filtering"\nwhile read -r orig copy')
r('&& log "  manifest copy in use: /$orig"','|| abort "manifest cover $orig"; log "  manifest copy in use: /$orig"')
r('for svc in tracking TrackingService; do','for svc in tracking TrackingService oculus.internal.tracking.ITrackingService/default; do')
r('dumpsys_$svc.txt','dumpsys_${svc//\\//_}.txt')
r('  /usr/bin/env -i PATH=', '''  watchdog || abort "watchdog before $name"
  /usr/bin/env -i PATH=''')
r('cp $Q/libq2island.so $Q/q2islandhost $R/q2/','''cp "$Q/libq2island.so" "$Q/q2islandhost" "$R/q2/"''')
r('grep -q "syncboss_input_update_firmware"', '''for sym in syncboss_input_update_firmware syncboss_internal_input_force_spl_update syncboss_internal_input_force_peripheral_spl_update syncboss_internal_input_force_peripheral_app_update Q2ISLAND-BLOCKED-FW; do
  grep -aq "$sym" "$R/q2/libq2island.so" || abort "missing guard $sym"
done
grep -q "syncboss_input_update_firmware"''')
for a,b in [('FWPAT=', 'waitfor()'),('BLOCK=', '# DSP firmware'),('fwloader()','fwloader &'),('  for f in $SW/', 'cp $Q/libq2island.so')]:
    assert original[original.index(a):original.index(b)] in s
write('q2island-inner.sh',s)

