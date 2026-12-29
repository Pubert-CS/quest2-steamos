#!/usr/bin/env python3
"""bootanim.py without a headset: the frame file, the frame shown at a time, when the logo comes and goes, the calibrated
per-eye lens layout, pure black compositing, and the startup display/console/ordering wiring in image/src/init/init."""
import os,shutil,struct,subprocess,sys,tempfile,zlib
from pathlib import Path
ROOT=Path(__file__).parent.parent
sys.path.insert(0,str(Path(__file__).parent/'q2apps'))
import bootanim as b
def file(p,n,loop,cut=0):
    z=[zlib.compress(bytes([i]*16)) for i in range(n)];d=b'Q2A1'+struct.pack('<5I',2,2,10,n,loop)+struct.pack('<%dI'%n,*map(len,z))+b''.join(z)
    Path(p).write_bytes(d[:len(d)-cut]);return p
with tempfile.TemporaryDirectory() as t:
    m=b.Movie(file(t+'/bootanim-quest.q2a',4,0));assert [m.index(x/10+.01) for x in range(9)]==[0,1,2,3,0,1,2,3,0] and m.frame(2)==b'\2'*16
    m=b.Movie(file(t+'/bootanim-steam.q2a',4,3));assert m.index(.31)==3 and m.index(2.9)==3 and m.index(3.41)==0
    try:b.Movie(file(t+'/x',4,0,3));raise SystemExit('cut off file accepted')
    except ValueError:pass
    Path(t,'uistyle').write_text('steam\n');assert b.movie(t).loop==3
    Path(t,'uistyle').write_text('quest\n');assert b.movie(t).loop==0
    Path(t,'bootanim-quest.q2a').unlink();assert b.movie(t).loop==3   # the other one rather than none
    Path(t,'bootanim-steam.q2a').unlink();assert b.movie(t) is None
    # calibrated lens model: +82 / +6 / -70 px and IPD selection match driver_q2hmd/q2vrd
    assert [round(b.lens_offset_px(i)) for i in (1,2,3)]==[82,6,-70]
    up,down=(300,512,800),(800000,512000,300000)
    assert [b.pick_ipd('',r,up)[0] for r in (290,405,407,640,660,810)]==[1,1,2,2,3,3]
    assert [b.pick_ipd('',r,down)[0] for r in (810000,660000,640000,407000,405000,290000)]==[1,1,2,2,3,3]
    assert b.pick_ipd('3','500',up)==(3,'override') and b.pick_ipd('','x',up)==(2,'default') and b.pick_ipd('','5000',up)==(2,'default')
    # per-eye layout: both eyes place the logo on their own lens centre; lenses are offset in opposite directions
    for pos,want in ((1,82),(2,6),(3,-70)):
        L=b.per_eye_layout(480,480,pos)
        assert L['offset_px']==want and len(L['eyes'])==2
        assert L['eyes'][0]['lens'][0]==b.EW/2+want and L['eyes'][1]['lens'][0]==b.EW/2-want
        assert (L['eyes'][0]['lens'][0]-b.EW/2)*(L['eyes'][1]['lens'][0]-b.EW/2)<0 if want else True
        for e in L['eyes']:
            sx,sy=e['source'];assert abs(sx-b.EW/2)<1e-9 and abs(sy-L['center'][1])<1e-9
        assert abs(L['origin'][0]-(b.EW-480)//2)<=1 and L['origin'][1]<(b.EH-480)//2   # lens is above eye-panel centre
        assert b.EH*0.5-100<L['center'][1]<b.EH*0.5-80   # source shift for the lens height above panel centre
    # pure black canvas outside the frame, and the frame lands at the lens-aligned origin
    frame=bytes([10,20,30,0])*16
    x,y=b.per_eye_layout(4,4,2,64,64)['origin'];c=b.compose_black(64,64,4,4,frame,x,y)
    want=bytearray(64*64*4)
    for row in range(4):want[((y+row)*64+x)*4:((y+row)*64+x+4)*4]=frame[row*16:row*16+16]
    assert c==bytes(want) and c[:(y*64+x)*4]==bytes((y*64+x)*4)   # every pixel outside the frame is pure black
    # blitargs parsing and bounded diagnostics log
    Path(t,'q2blitargs').write_text('-m 1 -w 1832 -h 1920 -b 000000 -v -s 95 -t 240 -d -70 -f rgb\n')
    assert b.read_blitargs(t+'/q2blitargs')=={'warp':True,'-w':1832,'-h':1920,'-s':95,'-t':240,'-d':-70}
    old=b.LOG_PATH;b.LOG_PATH=str(Path(t,'logs/bootanim.txt'))
    try:
        b.log('lens test');assert 'bootanim: lens test' in Path(b.LOG_PATH).read_text()
    finally:b.LOG_PATH=old
# characterisation of the startup display path: black margin/canvas, lens -d, early console policy, and xterm held until
# bootanim releases without delaying VR
init=(ROOT/'image/src/init/init').read_text(encoding='utf-8')
desk=init.split("cat > $NR/usr/bin/q2desktop <<'Q2DESK_EOF'\n",1)[1].split('\nQ2DESK_EOF\n',1)[0]
for s in ('BLITARGS="-w $VW -h $VH -b 000000"','LENSD=82','LENSD=-70','LENSD=6',
          'BLITARGS="$BLITARGS -d $LENSDARG"','/run/q2bootanim.state','xterm -fa Monospace'):
    assert s in desk,s
assert 'q2usbpc' in init and 'serial_shell' in init
# qscreen clears the panel black without kernel text on normal desktop+VR boots; debug/recovery/non-desktop/opt-in keep -k
start=init.index('boot_console() {')
policy=init[start:init.index('\n}\n',start)+2]
assert start<init.index('/usr/bin/qscreen')
for s in ('getarg q2_rootdev','getarg q2_root','q2_console=1','q2_diag=1','q2_test=1','qs_drm=1','q2_desktop=0',
          'q2_steam=0','q2_vrauto=0','q2_kms=0','q2_kmstest=1','q2_fixups=0','q2_log=0','q2_install=1','/etc/q2-kmstest'):
    assert s in policy,s
assert '/usr/bin/qscreen $QSMODE -r "$ROT" $QSK > /run/qscreen.log 2>&1 </dev/null &' in init
assert 'QSK="-k"' in init and 'QSK=""' in init and '-r "$ROT" -k ' not in init
assert 'while read -r l; do log "qscreen: $l"; done < /run/qscreen.log' in init   # qscreen startup lines still in kmsg
sh=shutil.which('sh') or next((p for p in (r'C:\Program Files\Git\bin\sh.exe',r'C:\Program Files\Git\usr\bin\sh.exe') if os.path.exists(p)),None)
if sh:
    def console(cmd):
        r=subprocess.run([sh,'-c','getarg() { for w in $CMDLINE; do case "$w" in "$1="*) echo "${w#*=}"; return 0;; esac; done; return 1; }\n'+policy+'\nif boot_console; then echo console; else echo black; fi'],
                         capture_output=True,text=True,env=dict(os.environ,CMDLINE=cmd))
        assert r.returncode==0,r.stderr
        return r.stdout.strip()
    assert console('q2_rootdev=userdata')=='black' and console('q2_rootdev=userdata q2_root=rw')=='black'
    assert console('q2_rootdev=userdata q2_console=0')=='black'
    assert console('')=='console' and console('q2_desktop=0')=='console'
    for extra in ('q2_root=ov','q2_desktop=0','q2_console=1','q2_diag=1','q2_test=1','qs_drm=1','q2_kmstest=1',
                  'q2_install=1','q2_fixups=0','q2_log=0','q2_steam=0','q2_vrauto=0','q2_kms=0'):
        cmd=extra if extra=='q2_root=ov' else 'q2_rootdev=userdata '+extra
        assert console(cmd)=='console',(extra,console(cmd))
# startup ordering: Steam and q2vrd's q2glenv.done readiness marker come before the xterm/bootanim hold; the hold only
# gates xterm and exits on desktop/non-numeric/dead state
steps=('touch /tmp/q2glenv.done','( /usr/bin/q2steam & )',
       'if [ -e /opt/q2apps/bootanim.py ] && systemctl is-active -q q2-bootanim.service',
       'while [ -s /run/q2bootanim.state ]','xterm -fa Monospace')
pos=[desk.index(s) for s in steps];assert pos==sorted(pos) and len(set(pos))==len(pos)
for s in ('kill -0 "$p" 2>/dev/null || break','*[!0-9]*) break','$n -lt 25'):
    assert s in desk,s
# shipped service wiring: q2-desktop is Type=simple; q2-bootanim and q2-vr start after it (never wait for xterm)
unit=init.split("cat > $NR/etc/systemd/system/q2-desktop.service <<'UNIT'\n",1)[1].split('\nUNIT\n',1)[0]
assert 'Type=simple' in unit and 'ExecStart=/usr/bin/q2desktop-start' in unit
vr=init.split("cat > $NR/etc/systemd/system/q2-vr.service <<'UNIT'\n",1)[1].split('\nUNIT\n',1)[0]
assert 'After=q2-desktop.service' in vr and 'ExecStart=/usr/bin/q2vrd' in vr
svc=(ROOT/'tools/q2apps/q2-bootanim.service').read_text()
assert 'After=q2-desktop.service' in svc and 'ExecStart=/usr/bin/python3 -B /opt/q2apps/bootanim.py' in svc
assert 'WantedBy=multi-user.target' in svc
persist=(ROOT/'tools/q2apps/persist.sh').read_text()
assert 'q2-bootanim.service' in persist and 'multi-user.target.wants' in persist
def run(r,steps):
    return [r.step(*s) for s in steps]
r=b.Rule(0,True)   # boot: stopped, starting, on; then a restart; then off for good
assert run(r,[(1,'stopped',False),(20,'stopped',False),(25,'starting',False),(30,'running',False),(31,'running',True)])==['logo']*4+['vr']
assert run(r,[(50,'stopping',False),(52,'stopped',False),(56,'stopped',False),(57,'stopped',False,True),(58,'starting',False),(70,'running',True)])==['logo']*5+['vr']
assert run(r,[(90,'stopped',False),(97,'stopped',False),(99,'stopped',False),(200,'stopped',False),(201,'starting',False)])==['logo','logo','desktop','desktop','logo']
assert run(r,[(300,'starting',False),(352,'starting',False),(400,'starting',False),(401,'running',False),(402,'running',True)])==['logo','desktop','desktop','logo','vr']
r=b.Rule(0,True);assert run(r,[(149,'stopped',False),(151,'stopped',False),(152,'stopped',False),(300,'stopped',False)])==['logo','desktop','desktop','desktop']   # never started
r=b.Rule(0,False);assert run(r,[(1,'stopped',False),(9,'stopped',False),(10,'starting',False)])==['desktop','desktop','logo']   # VR off on purpose
print('bootanim: ok')
