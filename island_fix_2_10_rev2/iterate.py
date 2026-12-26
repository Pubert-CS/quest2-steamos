from pathlib import Path
import hashlib,ast,subprocess,sys
base=Path(__file__).resolve().parent
src=base.parent/'src_20261225_121144/quest2-steamos-main/image/src/island'
v=base/'v2'
p=base/sys.argv[1]
p.mkdir(exist_ok=True)
def save(name,data):
    if isinstance(data,str): data=data.encode()
    path=p/name
    if path.exists(): assert path.read_bytes()==data,name
    else: path.write_bytes(data)
    if name.endswith('.py'): ast.parse(data)
    if name.endswith('.sh'): subprocess.run([r'C:\Program Files\Git\bin\bash.exe','-n',name],cwd=p,check=True)
def rep(s,a,b,n=1):
    assert s.count(a)==n,(a,s.count(a))
    return s.replace(a,b)
s=(v/'q2island-inner.sh').read_text()
w=(v/'q2island.sh').read_text()
m=(v/'q2islandmount.py').read_text()
vintf=(src/'q2vintf.py').read_text()
vintf=rep(vintf,'                if \'format="aidl"\' in attrs:', '''                if name == 'android.system.suspend' and not matrix:
                    hidden.add(name)
                    return ""
                if 'format="aidl"' in attrs:''')
s=rep(s,'python3 $Q/q2vintf.py','python3 "$VF"')
s=rep(s,'mkdir -p $RUN/vintf','''VF=$Q/q2vintf.py
[ ! -f "$BIN/q2vintf.py" ] || VF=$BIN/q2vintf.py
mkdir -p $RUN/vintf''')
s=rep(s,'for svc in tracking TrackingService oculus.internal.tracking.ITrackingService/default; do','''for svc in tracking TrackingService oculus.internal.tracking.ITrackingService/default; do
      grep -qF "$svc" "$S/services.txt" || continue''')
s=rep(s,'  echo "ro.hardware=hollywood"', '''  # Canonical properties normally synthesized by Android init, verified against stock getprop.
  echo "ro.product.device=hollywood"; echo "ro.product.name=hollywood"; echo "ro.product.model=Quest 2"
  echo "ro.product.brand=oculus"; echo "ro.product.manufacturer=Oculus"; echo "ro.build.product=hollywood"
  echo "ro.build.fingerprint=oculus/hollywood/hollywood:14/UP1A.231005.007.A1/52371960023100150:user/abl_signing_keys:release,amss_signing_keys:release,release-keys"
  echo "ro.hardware=hollywood"''')
s=rep(s,'  for mp in "$R" "$RUN/parts"', '''  # APEX loops hold the underlying system/vendor mounts open until detached.
  if [ -s /run/q2island.apexloops ]; then
    for ap in "$R"/apex/com.android.vndk.v34 "$R"/apex/*; do
      mountpoint -q "$ap" && umount "$ap"
    done
    python3 "$BIN/q2islandmount" apex-down >> "$O/run.txt" 2>&1
  fi
  for mp in "$R" "$RUN/parts"''')
m=rep(m,'def down():','def down(files=(apex,ledger)):')
m=rep(m,'for f in [apex,ledger]:','for f in files:')
m=rep(m,"    if sys.argv[1:]==['down']:", "    if sys.argv[1:]==['apex-down']: sys.exit(down((apex,)))\n    if sys.argv[1:]==['down']:")
s=rep(s,'LS=""; RS=""\n[ -z "$LS$RS" ] && log "  WARNING:', '[ -z "$LS$RS" ] && log "  WARNING:')
s=rep(s,'CTLSAVED=""; CTLLOGGED=', 'LS=""; RS=""\nCTLSAVED=""; CTLLOGGED=')
shim=(src/'shim.c').read_text()
s=rep(s,'cp "$Q/libq2island.so" "$Q/q2islandhost"', '''PRE=$Q/libq2island.so
[ ! -f "$BIN/libq2island.so" ] || PRE=$BIN/libq2island.so
cp "$PRE" "$Q/q2islandhost"''')
s=rep(s,'watchdog || return 2; serve_ctl;', 'watchdog || return 2; alive "$1" || return 1; serve_ctl;')
w=rep(w,'unshare -m --propagation private','systemd-inhibit --what=sleep --mode=block --who=q2island --why=tracking unshare -m --propagation private',3)
# shim options
save('shim.c',shim)
flags=['clang','--target=aarch64-linux-android30','-nostdlib','-ffreestanding','-fno-stack-protector','-mno-outline-atomics','-O2','-fuse-ld=lld','-Wl,--hash-style=both','-Wl,-z,max-page-size=4096','-Wl,--no-as-needed','-L'+str(src/'stub')]
if not (p/'libq2island.so').exists():
    subprocess.run(flags+['-fPIC','-shared','-Wl,-soname,libq2island.so','shim.c','-lc','-ldl','-o','libq2island.so'],cwd=p,check=True)
def exports(path):
    return {line.split()[-1] for line in subprocess.check_output(['llvm-objdump','-T',path],text=True).splitlines() if ' .text' in line or '\t.text' in line}
old=exports(base.parent/'build_20261225_121556/image/out/island/libq2island.so')
new=exports(p/'libq2island.so')
assert len(old)>12 and not old-new,(old-new,len(old),len(new))
vintf=rep(vintf,'            if t != s:', '''            if d == 'odm/etc/vintf' and f == 'vendor.oculus.hardware.sensors@1.0-service.xml':
                if '<name>ISensorsMiscDebug</name>' not in t:
                    assert t.count('<name>vendor.oculus.hardware.sensors</name>') == 1
                    t=t.replace('<name>vendor.oculus.hardware.sensors</name>',
                        '<name>vendor.oculus.hardware.sensors</name>',1)
                    pos=t.index('</hal>',t.index('<name>vendor.oculus.hardware.sensors</name>'))
                    t=t[:pos]+'<interface><name>ISensorsMiscDebug</name><instance>default</instance></interface>'+t[pos:]
            if t != s:''')
s=rep(s,'mkdir -p $R/data/vendor/misc/sensors/controllercal','mkdir -p $R/data/vendor/misc/sensors/batteryinfo $R/data/vendor/misc/sensors/controllercal')
s=rep(s,'start sensors "$VENLP"', 'ulimit -Sl 65536 2>/dev/null || log "memlock limit unchanged"\nstart sensors "$VENLP"')
vintf=rep(vintf,'''                if name == 'android.system.suspend' and not matrix:
                    hidden.add(name)
                    return ""
''','')
s=rep(s,'start vndservicemanager "$VENLP"', '''# Provide Android framework wake-lock IPC with only RAM stand-ins for power files.
# No vendor power HAL. The host sleep inhibitor covers the session.
watchdog || abort "watchdog"
unshare -m --propagation private /bin/bash -ec '
  R=$1
  mount -t tmpfs -o size=1m,mode=755 tmpfs "$R/sys"
  mkdir -p "$R/sys/power/suspend_stats" "$R/sys/class/wakeup" "$R/sys/kernel/wakeup_reasons"
  for f in state wake_lock wake_unlock wakeup_count; do echo 0 > "$R/sys/power/$f"; done
  echo unknown > "$R/sys/kernel/wakeup_reasons/last_resume_reason"
  echo "0 0" > "$R/sys/kernel/wakeup_reasons/last_suspend_time"
  test "$(findmnt -n -o FSTYPE -T "$R/sys/power/state")" = tmpfs
  exec /usr/bin/env -i PATH=/system/bin LD_LIBRARY_PATH="$2" LD_PRELOAD=/q2/libq2island.so ANDROID_ROOT=/system ANDROID_DATA=/data /usr/bin/chroot "$R" /system/bin/hw/android.system.suspend-service
' q2suspend "$R" "$SYSLP" > "$O/wakelock.log" 2>&1 &
p=$!; PIDS="$PIDS $p"; echo "$p" > "$RUN/wakelock.pid"; sleep .6
alive wakelock || abort "framework wake lock IPC failed"
start vndservicemanager "$VENLP"''')
s=rep(s,'for n in servicemanager hwservicemanager telemetryhal','for n in servicemanager hwservicemanager wakelock telemetryhal')
s=rep(s,'  mkdir -p "$R/sys/power/suspend_stats"', '''  test "$(stat -f -c %T "$R/sys")" = tmpfs
  mkdir -p "$R/sys/power/suspend_stats"''')
s=rep(s,'findmnt -n -o FSTYPE -T "$R/sys/power/state"','stat -f -c %T "$R/sys/power/state"')
s=rep(s,'private /bin/bash -ec','private /bin/bash -exc')
vintf=rep(vintf,'                    if device and not matrix and name:', '''                    if d == "odm/etc/vintf" and f == "hal_tracking_manifest.xml" and name in (
                        "oculus.internal.tracking", "oculus.internal.inputsettings", "oculus.internal.virtual_input",
                        "oculus.internal.codecavatar", "oculus.internal.power"):
                        if name != "oculus.internal.power" or ("IDomainPowerGate/trackingserver" in body and body.count("<fqname>")==1):
                            return m.group(0)
                    if device and not matrix and name:''')
s=rep(s,'start tracking "$SYSLP" /odm/bin/trackingservice','''mkdir "$R/q2/tracklib" || abort "tracklib"
ln -s /system_ext/lib64/libripcclient.oculus.so "$R/q2/tracklib/libripcsystem.so" || abort "RuntimeIPC alias"
start tracking "$SYSLP:/q2/tracklib:/odm/lib64:/vendor/lib64" /odm/bin/trackingservice''')
s=rep(s,'private /bin/bash -exc','private /bin/bash -ec')
vintf=rep(vintf,'                    if device and not matrix and name:', '''                    if d == 'odm/etc/vintf' and f == 'perception_pal_device_manifest.xml' and name in (
                        'horizonos.perception.handtracking','horizonos.perception.eyetracking',
                        'horizonos.perception.surfacekeyboard','horizonos.perception.surfacetouchpad',
                        'horizonos.perception.mixedreality','horizonos.perception.virtualgamepad'):
                        return m.group(0)
                    if device and not matrix and name:''')
w=rep(w,'for s in $SV; do systemctl mask --runtime $s.service >/dev/null 2>&1; systemctl stop $s.service 2>/dev/null; done','''units=""
for s in $SV; do units="$units $s.service"; done
systemctl mask --runtime $units >/dev/null 2>&1
systemctl stop $units 2>/dev/null''')
w=rep(w,'for s in $SV; do systemctl unmask --runtime $s.service >/dev/null 2>&1; done','systemctl unmask --runtime $units >/dev/null 2>&1')
s=rep(s,'grep -qF "$svc" "$S/services.txt"', 'grep -qxF "  $svc" "$S/services.txt"')
host=(src/'host.c').read_text()
host=rep(host,'\tstatic char buf[4096];',r'''    // On 52371960023100150, the tracking process publishes its own domain gate.
    // One-way, empty parcels. Method 2 enters standby, then method 1 starts tracking.
    AIBinder *(*check)(const char *);
    G(check, "AServiceManager_checkService");
    AIBinder_Class *gateClass=Cdef("oculus.internal.power.IDomainPowerGate",noc,nod,dummyTx);
    AIBinder *gate=0;
    int phase=0, next=0;
    static char buf[4096];''')
host=rep(host,'\t\tif (powerClient && sent',r'''        if (!powerClient && phase<2 && t>=next && t<400) {
            next=t+4;
            if (!gate) gate=check("oculus.internal.power.IDomainPowerGate/trackingserver");
            if (gate && Bassoc(gate,gateClass)) {
                AParcel *in=0,*out=0;
                int r=Bprep(gate,&in);
                if (!r) r=Btrans(gate,phase?1:2,&in,&out,1);
                if (out) Pdel(out);
                dprintf(1,"tracking gate %s rc=%d\n",phase?"running":"standby",r);
                if (!r) phase++;
            }
        }
        if (powerClient && sent''')
host=rep(host,'static int notify(struct ctl *c)',r'''// Horizon 2.10. Only the tracker is given the two already-connected devices.
static AIBinder *client, *ct;
static AIBinder_Class *ctClass;
static AIBinder *(*check)(const char *);
static int (*pos)(const AParcel *);
static int (*seek)(AParcel *,int);
static int report(struct ctl *c) {
    int idx=(int)(c-C);
    if (idx<0 || idx>=2 || evfd[idx][1]<0 || !c->id || !c->serial[0]) return -1;
    if (!ct) ct=check("oculus.internal.tracking.IControllerTrackingService/default");
    if (!ct || !Bassoc(ct,ctClass)) return -1;
    AParcel *a=0,*out=0;
    if (Bprep(ct,&a)) return -1;
    int r=Wbinder(a,client);
    r|=Wi32(a,c->type); r|=Wi32(a,1);
    int start=pos(a);
    r|=Wi32(a,0); r|=Wi64(a,(i64)c->id);
    r|=Wstr(a,c->fw,(int)__builtin_strlen(c->fw));
    r|=Wstr(a,"0x08",4);
    r|=Wstr(a,c->serial,(int)__builtin_strlen(c->serial));
    r|=Wstr(a,"",0);
    r|=Wi32(a,100); r|=Wi32(a,1); r|=Wi32(a,1); r|=Wi32(a,0);
    int end=pos(a);
    r|=seek(a,start); r|=Wi32(a,end-start); r|=seek(a,end);
    r|=Wpfd(a,evfd[idx][1]);
    if (!r) r=Btrans(ct,1,&a,&out,1);
    if (a) Pdel(a);
    if (out) Pdel(out);
    dprintf(1,"controller status hand=%d id=%s rc=%d\n",c->type,c->sid,r);
    return r;
}
static int notify(struct ctl *c)''')
host=rep(host,'if (!statusCb) return -1;', 'if (!statusCb) return report(c);')
host=rep(host,'    AIBinder *(*check)(const char *);', '''    G(pos,"AParcel_getDataPosition"); G(seek,"AParcel_setDataPosition");
    ctClass=Cdef("oculus.internal.tracking.IControllerTrackingService",noc,nod,dummyTx);
    client=Bnew(Cdef("oculus.internal.tracking.IControllerTrackingClient",noc,nod,dummyTx),0);
    if (!client || !ctClass) return 1;''')
host=rep(host,'sent >= 2 && statusCb && t % 4','((sent >= 2 && statusCb) || phase==2) && t % 4')
host=rep(host,'r|=Wi32(a,100); r|=Wi32(a,1); r|=Wi32(a,1); r|=Wi32(a,0);','r|=Wi32(a,100); r|=Wi32(a,1); r|=Wi32(a,0); r|=Wi32(a,0); // CONNECTED_ACTIVE, JEDI, detached')
save('host.c',host)
if not (p/'q2islandhost').exists():
    subprocess.run(flags+['-fPIE','-pie','-Wl,-e,_start','-Wl,--dynamic-linker=/system/bin/linker64','host.c','-lc','-ldl','-o','q2islandhost'],cwd=p,check=True)
s=rep(s,'cp "$PRE" "$Q/q2islandhost"', '''HOST=$Q/q2islandhost
[ ! -f "$BIN/q2islandhost" ] || HOST=$BIN/q2islandhost
echo "08ff4d68373903a549e0fa0908253a2bcefa5545305300688d561adfc227aaa1  $R/odm/bin/trackingservice" | sha256sum -c - || abort "unrecognized tracker"
cp "$PRE" "$HOST"''')
ctl=(src/'q2ctlinput.py').read_text()
ctl=rep(ctl,'''        while len(buf) >= 3:
            ty, l = buf[0], buf[2]
            if len(buf) < 3 + l: break
            d = buf[3:3 + l]; buf = buf[3 + l:]''','''        # Native SyncBoss prefixes each message with version and header length.
        while len(buf) >= 2:
            hdr = buf[1]
            if buf[0] != 2 or hdr != 12:
                log('unrecognized header '+buf[:24].hex())
                buf = b''
                break
            if len(buf) < hdr+3: break
            ty, l = buf[hdr], buf[hdr+2]
            if len(buf) < hdr+3+l: break
            d = buf[hdr+3:hdr+3+l]; buf = buf[hdr+3+l:]''')
s=rep(s,'if [ -x $Q/q2ctlinput ]', '''CTLREADER=$Q/q2ctlinput
[ ! -f "$BIN/q2ctlinput" ] || CTLREADER=$BIN/q2ctlinput
if [ -x "$CTLREADER" ]''')
s=rep(s,'/usr/bin/python3 $Q/q2ctlinput','/usr/bin/python3 "$CTLREADER"')
s=rep(s,'$Q/q2metapose $(cat',r'''# Resolve private controller records against fresh, valid tracker coordinates.
rm -f /run/q2metactl.need /run/q2metactl.hands
(
  while [ ! -e "$RUN/stop" ]; do
    sleep .2
    [ -e /run/q2metactl.need ] || continue
    rm -f /run/q2metactl.need
    timeout 3 /usr/bin/env -i LD_LIBRARY_PATH="$SYSLP" LD_PRELOAD=/q2/libq2island.so /usr/bin/chroot "$R" /system/bin/dumpsys tracking 2>/dev/null |
      awk '/^ +[LR][a-z]+ --/ { hand=$1; valid=0; next }
           /Tracking Level:/ { valid=($0 ~ /PosTracked=1, PosValid=1/ && $0 ~ /Valid: Yes/); next }
           /Pose: .*trans=\(/ {
             if ((hand=="Left" || hand=="Right") && valid) {
               sub(/^.*trans=\(/,""); sub(/\).*/,""); gsub(/,/," ")
               if (NF==3 && $0 ~ /^[-.0-9 ]+$/) print hand, $1, $2, $3
             }
             hand=""; valid=0
           }' > "$RUN/hands.new"
    if [ -s "$RUN/hands.new" ]; then mv "$RUN/hands.new" /run/q2metactl.hands; fi
  done
) &
PIDS="$PIDS $!"
$Q/q2metapose $(cat''')
s=rep(s,'    TP=$(cat $RUN/tracking.pid 2>/dev/null); cat', '''    if [ "$MODE" = live ]; then
      log "snapshot $1: $(grep -h 'Tracking Level:' "$S"/dumpsys_* 2>/dev/null | head -3 | cut -c1-130 | tr '\\n' '|')"
      return 0
    fi
    TP=$(cat $RUN/tracking.pid 2>/dev/null); cat''')
imu=(base/'imu210.py').read_text()
imu=rep(imu,"check(0<=pos-rdpos<3072 and rdpos%96==0,'receiver stalled')","""check(0<=pos-rdpos<=3072 and rdpos%96==0,'invalid FMQ cursor')
                if pos-rdpos==3072: continue  # Never overwrite an unconsumed sample.""")
ast.parse(imu)
save('imu210.py',imu)
s=rep(s,'      log "controllers connected:', '''      # Read only the incoming native stream. Keep firmware archives hidden and all
      # version checks intact. Feed only the empty tracking-service IMU queue.
      watchdog || abort "watchdog before Jedi receiver"
      cat > "$RUN/imu210.py" <<'JEDI_IMU_END'
'''+imu+'''JEDI_IMU_END
      /usr/bin/python3 -Bu "$RUN/imu210.py" > "$O/jedi-imu.log" 2>&1 &
      imupid=$!; PIDS="$PIDS $imupid"; echo "$imupid" > "$RUN/jediimu.pid"
      log "controllers connected:''')
s=rep(s,'mrsystem standins tracking fidelity iad; do','mrsystem standins tracking fidelity iad jediimu; do')
s=rep(s,'if [ -n "$CTLSAVED" ] && [ -z "$CTLLOGGED" ] && grep -q "onStatus"', 'if [ -n "$CTLSAVED" ] && [ -z "$CTLLOGGED" ] && grep -qE "onStatus|controller status hand="')
s=rep(s,'controller connected|onStatus|callback','controller connected|onStatus|controller status hand=|callback')
ctl=rep(ctl,'s.inv = tr > 0.5 and gr > 0.5;', 's.inv = True;') # Both verified Jedi controllers use active-low triggers.

# next revision
save('q2ctlinput',ctl)
ast.parse(ctl)
save('q2islandmount.py',m)
save('q2island-inner.sh',s)
save('q2island.sh',w)
save('q2vintf.py',vintf)

