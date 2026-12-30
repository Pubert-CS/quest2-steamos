#!/usr/bin/python3
"""Use the display layer and pose reader that belong with the installed headset driver (commit 8b25605).

The older image unpacks its own copies at every boot. Only those exact files are replaced, before SteamVR and
Meta's tracker start. Touch /var/lib/q2/stock-runtime and reboot to go back to the image's own.
"""
import hashlib,os,sys
from pathlib import Path
SRC=Path('/opt/q2apps/runtime')
DST=Path('/usr/share/q2vr')
FILES={ # installed path: (sha256 of the image's own file, sha256 of the matched one)
    'libq2vrdisplay.so':('28e35c227c2fd1bff2d06487ec53639ad4f18b6b8c74727888c770c7a4e045ac',
                         'c8aecd6da7972c2b625bd26f4652e80ef5e19b67da9adf43e2afc36dfefaad77'),
    'island/q2metapose':('7c1f3d5731cb207f8a7c62ce4206c0a77039c6ae0087bf5a829d71e3b3cb1231',
                         'ecf1c0c5e9a398e1fd385743fa1f49dd41e9dae60101ecd13bdead6a14e2f84c'),
}
# Independent of the display/pose pair. Never overwrite a newer image's helper.
DASHBOARD={'q2vrdash':('b92134d575896e2cb9acd3c412127566b838850d51a5b562fd10f44576ac2ad3',
                       'e2e8d8454940c954d47597ba3d8c9046523ff8a0939bd9e7ebbfaf4e8eaeac26')}
DRIVER={'driver_q2hmd.so':('ea9c648ac89cdd43f64298415d3d863d5ae8ba5f48c024f611c6c55ec0dfb019',
                            '01ca6593cf1566a0050c4459933a9fdbb56f40a544bebe61aea64bddf334de7e')}   # tells SteamVR whether the headset is worn; without it games get no controllers
def install(src=SRC,dst=DST,files=FILES):
    """All of them or none: a new display layer with an old pose reader (or the other way round) does not match."""
    todo=[]
    try:
        for name,(old,new) in files.items():
            target=dst/name
            have=target.read_bytes();h=hashlib.sha256(have).hexdigest()
            if h==new:continue
            data=(src/Path(name).name).read_bytes()
            if h!=old or hashlib.sha256(data).hexdigest()!=new:return []
            todo.append((name,target,have,data))
        for _,target,_,data in todo:
            tmp=target.with_name(target.name+'.new')
            tmp.write_bytes(data);tmp.chmod(0o755)
    except OSError as e:
        print('Quest runtime left alone:',e,flush=True);return []
    done=[]
    try:
        for name,target,have,_ in todo:
            os.replace(target.with_name(target.name+'.new'),target)   # the running program keeps the file it has open
            done.append((target,have))
    except OSError as e:
        print('Quest runtime put back:',e,flush=True)
        for target,have in done:
            tmp=target.with_name(target.name+'.new');tmp.write_bytes(have);tmp.chmod(0o755);os.replace(tmp,target)
        return []
    return [t[0] for t in todo]
STICK="    stick = any(isinstance(d, dict) and d.get('type') == 'joystick' for d in isrc.values())\n"
XY="""    if (isrc.get('/input/dpad_down') or {}).get('side') == 'left':
        for n in 'xy': src.pop(n)
        src.update(dpad_down='a', dpad_left='b')
"""
def buttons(path=Path('/usr/bin/q2vrtest')):
    # The Frame has A, B, X and Y on the right and a D-pad on the left; Valve's own Touch mapping is X = down, Y = left.
    # The older image feeds x/y: the left buttons then do nothing in games and the right A also presses X.
    try:
        s=path.read_text()
        if XY in s or 'src.update(dpad_down=' in s or s.count(STICK)!=1:return False
        tmp=path.with_name(path.name+'.new')
        tmp.write_text(s.replace(STICK,STICK+XY));tmp.chmod(path.stat().st_mode&0o777);os.replace(tmp,path)
        return True
    except OSError as e:print('Left X/Y:',e,flush=True);return False
STILL="""else sed -i '/^  POWERJSON$/d' "$CFG/steamvr.vrsettings"; fi"""
STILL60="""else sed -i 's/^  POWERJSON$/  "power": { "turnOffScreensTimeout": 60 },/' "$CFG/steamvr.vrsettings"; fi"""
def standby(path=Path('/usr/bin/q2vrtest')):
    # SteamVR is not told that the headset is worn: after 5 s with the head held still it stopped the picture.
    try:
        s=path.read_text()
        if s.count(STILL)!=1:return False
        tmp=path.with_name(path.name+'.new')
        tmp.write_text(s.replace(STILL,STILL60));tmp.chmod(path.stat().st_mode&0o777);os.replace(tmp,path)
        return True
    except OSError as e:print('Standby time:',e,flush=True);return False
KEPT='        if k not in tgt: tgt[k] = v; kept += 1\n'
def safe_mode(path=Path('/usr/bin/q2vrtest')):
    # After a crash SteamVR blocks the headset driver.  It is the only one: SteamVR then never found a headset again.
    try:
        s=path.read_text()
        if s.count(KEPT)!=1:return False
        tmp=path.with_name(path.name+'.new')
        tmp.write_text(s.replace(KEPT,KEPT.replace('in tgt:',"in tgt and k != 'blocked_by_safe_mode':")));tmp.chmod(path.stat().st_mode&0o777);os.replace(tmp,path)
        return True
    except OSError as e:print('Safe mode:',e,flush=True);return False
def legacy_input(vr=Path('/opt/steamvr')):
    # SteamVR looks for config/legacy_actions.json from its program folder: without it, games on the older input
    # system get no buttons, triggers or sticks at all.
    link=vr/'bin/linuxarm64/config'
    if link.exists() or not (vr/'resources/config/legacy_actions.json').is_file():return False
    try:
        if link.is_symlink():link.unlink()
        link.symlink_to('../../resources/config');return True
    except OSError as e:print('Legacy input:',e,flush=True);return False
SINK="  if pactl list short sinks 2>/dev/null | grep -v -e q2_silent -e auto_null -q; then"
SPEAKER=('  # the speaker can come up after Steam (after the desktop restarts): the silent output then became the saved default for good\n'
        '  i=0; while [ $i -lt 30 ] && grep -q \'\\[\' /proc/asound/cards && ! pactl list short sinks 2>/dev/null | grep -v -e q2_silent -e auto_null -q; do sleep 1; i=$((i+1)); done\n'
        '  S=$(pactl list short sinks 2>/dev/null | awk \'$2!="q2_silent" && $2!="auto_null"{print $2; exit}\')\n'
        '  if [ -n "$S" ] && [ "$(pactl get-default-sink 2>/dev/null)" = q2_silent ]; then\n'
        '    pactl set-default-sink "$S"; M=$(pactl list short modules 2>/dev/null | awk \'/module-null-sink/ && /q2_silent/{print $1}\'); [ -n "$M" ] && pactl unload-module "$M"\n'
        '    echo "$(date +%T) audio: $S instead of the silent output"\n'
        '  fi\n')
OLDSPEAKER=SPEAKER;SPEAKER=SPEAKER.replace('$','\\$')   # it stands in a here-document of q2steam
def speaker(path=Path('/usr/bin/q2steam')):
    # No sound anywhere: the older image's silent output, made when the speaker is late, stayed the default.
    try:
        s=path.read_text()
        s=s.replace(OLDSPEAKER,'')   # without the backslashes, for a few hours
        if SPEAKER in s or s.count(SINK)!=1:return False
        tmp=path.with_name(path.name+'.new')
        tmp.write_text(s.replace(SINK,SPEAKER+SINK));tmp.chmod(path.stat().st_mode&0o777);os.replace(tmp,path)
        return True
    except OSError as e:print('Speaker:',e,flush=True);return False
WAIT='BI=$(P list short sinks 2>/dev/null | awk \'$2 ~ /cm710x|q6core|msm-audio/ {print $2; exit}\'); [ -n "$BI" ] && break; sleep 1;'
EARLY='BI=$(P list short sinks 2>/dev/null | awk \'$2 ~ /cm710x|q6core|msm-audio/ {print $2; exit}\'); [ -n "$BI" ] && break;\n        # no output profile on the card: it will not come (20 s of silence after every start)\n        [ $n -ge 2 ] && [ -n "$CARD" ] && ! P list cards 2>/dev/null | grep -qE \'^[[:space:]]+(output|pro-audio)\' && break; sleep 1;'
def late(path=Path('/usr/bin/q2audio')):
    """The speaker came half a minute late: the older image waits for an output that this sound card never gets."""
    try:
        s=path.read_text()
        if s.count(WAIT)!=1:return False
        tmp=path.with_name(path.name+'.new');tmp.write_text(s.replace(WAIT,EARLY));tmp.chmod(path.stat().st_mode&0o777);os.replace(tmp,path)
        return True
    except OSError as e:print('Speaker:',e,flush=True);return False
PULSE="""# Android's sound service (Lepton) writes 120 frames at a time.  With the usual 256 it never slept: 80 to 90 % of a core.
pulse.rules = [
    {   matches = [ { application.name = "Waydroid" } ]
        actions = { update-props = { pulse.min.req = 120/48000, pulse.min.quantum = 256/48000 } }
    }
]
"""
def android_sound(path=Path('/etc/pipewire/pipewire-pulse.conf.d/50-q2-android.conf')):
    try:
        if path.exists() and path.read_text()==PULSE:return False
        path.parent.mkdir(parents=True,exist_ok=True)
        tmp=path.with_name(path.name+'.new');tmp.write_text(PULSE);tmp.chmod(0o644);os.replace(tmp,path)
        return True
    except OSError as e:print('Android sound:',e,flush=True);return False
def tracker_status(path=Path('/usr/bin/q2island-inner')):
    """Record the dead child's shell status on the older Hollywood image."""
    try:
        data=path.read_bytes()
        if hashlib.sha256(data).hexdigest()!='d2bbed87588f66ee742ef4be958d808a4d76a68bf94220fced2a914ab19015e4':
            return False
        old=b'touch $RUN/$n.dead; log "$n EXITED: '
        new=b'touch $RUN/$n.dead\n      # The child is already gone. Preserve its exit status before cleanup.\n      rc=0\n      wait "$(cat "$RUN/$n.pid")" 2>/dev/null || rc=$?\n      log "$n EXITED: status=$rc '
        if data.count(old)!=1:return False
        tmp=path.with_name(path.name+'.status-'+str(os.getpid()))
        tmp.write_bytes(data.replace(old,new));tmp.chmod(0o755);os.replace(tmp,path)
        return True
    except OSError as e:print('Tracker status:',e,flush=True);return False

def quiet():
    """The cleaner of shared memory reads every process's tables once a minute: a hitch in a game.  Now only in idle time."""
    for p in Path('/proc').glob('[0-9]*'):
        try:
            if b'/usr/bin/q2shmclean' in (p/'cmdline').read_bytes().split(b'\0'):os.sched_setscheduler(int(p.name),os.SCHED_IDLE,os.sched_param(0))
        except OSError:pass
def main():
    if 'androidboot.hardware=hollywood' not in Path('/proc/cmdline').read_text().split():return
    if late():print('Speaker: no longer 30 s late',flush=True)
    if android_sound():print('Android sound: no longer busy all the time',flush=True)
    if len(sys.argv)>1 and sys.argv[1]=='early':return   # before the desktop, which starts the sound
    if tracker_status():print('Tracker exit status enabled',flush=True)
    quiet()
    if legacy_input():print('Legacy input: linked',flush=True)
    if buttons():print('Left X/Y: mapped',flush=True)
    if standby():print('Standby: after 60 s without movement',flush=True)
    if safe_mode():print('Safe mode: no longer blocks the headset driver',flush=True)
    if speaker():print('Speaker: wins over the silent output',flush=True)
    try:
        import vrmem;vrmem.apply()
    except Exception as e:print('SteamVR memory:',e,flush=True)
    try:
        import settings
        settings.controllers('/var/lib/q2')   # also moves an older setting to the model that shows the stick
        f=Path('/var/lib/q2/uistyle')
        if settings.menu_css(f.read_text().strip() if f.exists() else 'quest'):print('Menu style: SteamVR window buttons set',flush=True)
    except Exception as e:print('Menu style:',e,flush=True)
    if Path('/var/lib/q2/stock-runtime').exists():return
    if install(dst=Path('/usr/bin'),files=DASHBOARD):print('Quest 2 dashboard updated',flush=True)
    if install(files=DRIVER):print('Headset driver updated',flush=True)
    print('Quest runtime:',', '.join(install()) or 'nothing to replace',flush=True)
if __name__=='__main__':main()
