#!/usr/bin/python3
import socket,datetime,fcntl,mmap,os,shutil,signal,struct,subprocess as sp,sys,time
from pathlib import Path
import capture_bindings as cb

HOME=Path.home()
RUN=Path('/run/user/1000')
PHOTO=HOME/'Pictures'/'Quest'
VIDEO=HOME/'Videos'/'Quest'
FLAG=HOME/'.config'/'q2-hand-mode'
PANEL=Path('/dev/shm/q2warp')
CTL=Path('/dev/shm/q2ctl')
STOP=RUN/'q2-stop'
LOCK=RUN/'q2-record'
FPS=15
STALE=1.0
POLL=.025

def notify(text):
    sp.Popen(['timeout','5','notify-send','Quest Camera',text],stdout=sp.DEVNULL,stderr=sp.DEVNULL)   # waits for ever when no desktop answers

def active():
    with LOCK.open('a') as f:
        try: fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError: return True
    return False

def launch(action):
    sp.Popen([sys.executable,__file__,action])

def stop_hint():
    return cb.chord_label(cb.load_bindings()['record'])+' to stop'

def capture(video):
    directory=VIDEO if video else PHOTO
    directory.mkdir(parents=True,exist_ok=True)
    name=datetime.datetime.now().strftime('Quest-%Y%m%d-%H%M%S-%f')
    out=directory/(name+('.mp4' if video else '.png'))
    if video:
        lock=LOCK.open('a')
        try: fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            STOP.touch()
            return
        STOP.unlink(missing_ok=True)
    with socket.socket(socket.AF_UNIX) as source:
        source.settimeout(5)
        source.connect('/run/q2-capture.sock')
        def readexact(n):
            data=bytearray(n)
            view=memoryview(data)
            while view:
                got=source.recv_into(view)
                if not got:raise OSError('Capture server disconnected')
                view=view[got:]
            return data
        def getframe():
            source.sendall(b'V' if video else b'F')
            w,h,p=struct.unpack('<III',readexact(12))
            if not (0<w<=1920 and 0<h<=1832 and w*4<=p<=8192):raise ValueError('Invalid frame')
            frame=readexact(p*h)
            if len(frame)!=p*h:raise OSError('Display disconnected')
            if p!=w*4:frame=b''.join(frame[i:i+w*4] for i in range(0,len(frame),p))
            return (w,h),frame
        size,frame=getframe()
        args=['ffmpeg','-nostdin','-loglevel','error','-f','rawvideo','-pix_fmt','bgra',
              '-s','%dx%d'%size,'-framerate',str(FPS),'-use_wallclock_as_timestamps','1','-i','pipe:0','-an']
        if video:
            args+=['-vf','scale=960:916:flags=fast_bilinear,setsar=1,transpose=clock,fps=15','-c:v','libx264',
                   '-threads','3','-preset','ultrafast','-crf','23','-pix_fmt','yuv420p',
                   '-movflags','+frag_keyframe+empty_moov','-g','30']
        else: args+=['-vf','transpose=clock,format=rgb24','-frames:v','1']
        proc=sp.Popen(args+[str(out)],stdin=sp.PIPE)
        start=time.monotonic()
        if video: notify('Recording | '+stop_hint())
        try:
            while True:
                now=time.monotonic()
                if video and (STOP.exists() or now-start>=1800 or shutil.disk_usage(directory).free<512*1024**2): break
                proc.stdin.write(frame)
                if not video: break
                newsize,frame=getframe()
                if newsize!=size:break
                # Budget capture and pipe writes together. Never queue catch-up frames.
                time.sleep(max(0,1/FPS-(time.monotonic()-now)))
        finally:
            proc.stdin.close()
            rc=proc.wait()
        if rc or not out.exists() or not out.stat().st_size: raise RuntimeError('Encoder failed')
        notify('Saved '+out.name)

def read_sample(f):
    data=f.read(cb.SAMPLE_SIZE)
    if len(data)!=cb.SAMPLE_SIZE or data[0]&1:return None
    f.seek(0)
    if f.read(4)!=data[:4]:return None
    return cb.parse_sample(data)

def panel_action(ev):
    l,r=ev.left_new&3,ev.right_new&3
    if not (l or r) or 3 in (ev.left_buttons&3,ev.right_buttons&3):return None
    if r:
        if ev.right_grip:return None
        return {1:'select',2:'close'}.get(r)
    if l:
        if ev.left_grip:return {1:'Files',2:'Camera'}.get(l)
        return {1:'prev',2:'next'}.get(l)
    return None

def ask(action):
    (RUN/'quest-panel.tmp').write_text(action)
    (RUN/'quest-panel.tmp').replace(RUN/'quest-panel')

class Watcher:
    """One poll of the q2ctl seqlock buffer and one dispatched shortcut."""
    def __init__(self, ctl=None, config=None, launch=None, ask=None, visible=None, clock=time.monotonic, sleep=time.sleep, stale=STALE):
        self.ctl=Path(ctl) if ctl else CTL
        self.config=Path(config) if config else None
        self.launch=launch if launch is not None else globals()['launch']
        self.ask=ask if ask is not None else globals()['ask']
        self.visible=visible if visible is not None else (lambda:(RUN/'quest-visible').exists())
        self.clock=clock
        self.sleep=sleep
        self.detector=cb.Detector(cb.load_bindings(self.config),stale=stale,clock=clock)
        self._sig=object()
        self.reload()

    def reload(self):
        sig=cb.file_signature(self.config)
        if sig==self._sig:return
        self._sig=sig
        bindings=cb.load_bindings(self.config)
        if bindings!=self.detector.bindings:self.detector.set_bindings(bindings)

    def step(self, now=None):
        if now is None:now=self.clock()
        self.reload()
        try:
            with self.ctl.open('rb',buffering=0) as f:
                sample=read_sample(f)
        except (OSError,ValueError,OverflowError,struct.error):
            sample=None
        if sample is None:
            self.detector.reset()
            return None
        self.detector.expire(now)
        ev=self.detector.observe(sample,now)
        if ev.action in ('photo','record'):
            if self.visible():
                self.ask('close')
                self.sleep(.25)
            self.launch(ev.action)
            return ev.action
        action=panel_action(ev)
        if action and (action in ('Files','Camera') or self.visible()):
            self.ask(action)
            return action
        return None

def buttons():
    watcher=Watcher()
    while True:
        try:watcher.step(time.monotonic())
        except (OSError,ValueError,OverflowError,struct.error):
            watcher.detector.reset()
        finally:time.sleep(POLL)

def ui():
    import gi
    gi.require_version('Gtk','3.0')
    from gi.repository import Gtk,GLib,Gdk
    win=Gtk.Window(title='Quest Camera')
    win.set_default_size(600,440)
    win.connect('destroy',Gtk.main_quit)
    css=Gtk.CssProvider()
    css.load_from_data(b'window {background:#101923;color:#fff} button {background:#243746;color:#fff;border:none;border-radius:14px;padding:16px;font-size:18px} button:hover {background:#236ba5} #primary {background:#0969bf} label {font-size:16px}')
    Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(),css,600)
    box=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=12,margin=24)
    win.add(box)
    status=Gtk.Label()
    box.add(status)
    def button(title,fn):
        b=Gtk.Button(label=title)
        b.connect('clicked',lambda *_:fn())
        box.add(b)
        return b
    shot=button('',lambda:launch('photo'))
    shot.set_name('primary')
    record=button('',lambda:launch('record'))
    def browse(folder):
        folder.mkdir(parents=True,exist_ok=True)
        sp.Popen(['dolphin',str(folder)])
    button('Screenshots',lambda:browse(PHOTO))
    button('Recordings',lambda:browse(VIDEO))
    button('Files',lambda:browse(HOME))
    def tick():
        binds=cb.load_bindings()
        r=active()
        status.set_text('[REC]   Recording' if r else 'Quest Camera   /   Single eye   |   Silent video')
        shot.set_label('Screenshot     |     '+cb.chord_label(binds['photo']))
        record.set_label(('Stop recording' if r else 'Record video')+'     |     '+cb.chord_label(binds['record']))
        return True
    tick()
    GLib.timeout_add(500,tick)
    win.show_all()
    Gtk.main()

if __name__=='__main__':
    action=sys.argv[1] if len(sys.argv)>1 else 'ui'
    try:
        if action=='buttons':buttons()
        elif action in ('photo','record'):capture(action=='record')
        else:ui()
    except Exception as exc:
        notify(str(exc))
        raise
