#!/usr/bin/python3
import socket,datetime,fcntl,mmap,os,shutil,signal,struct,subprocess as sp,sys,time
from pathlib import Path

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

def notify(text):
    sp.Popen(['timeout','5','notify-send','Quest Camera',text],stdout=sp.DEVNULL,stderr=sp.DEVNULL)   # waits for ever when no desktop answers

def active():
    with LOCK.open('a') as f:
        try: fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError: return True
    return False

def launch(action):
    sp.Popen([sys.executable,__file__,action])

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
        if video: notify('Recording | Right grip + B to stop')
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

def binding(left,right):
    l,r=int(left[12])&3,int(right[12])&3
    if right[9]>.8 and r:return {1:'photo',2:'record'}.get(r)
    if left[9]>.8 and l:return {1:'Files',2:'Camera'}.get(l)
    if r:return {1:'select',2:'close'}.get(r)
    return {1:'prev',2:'next'}.get(l)

def pressed(left,right,previous):
    # Grip release while A/B/X/Y is held must not trigger a second action.
    current=(int(left[12])&3,int(right[12])&3)
    if previous is None:return current,None
    l,r=(v & ~old for v,old in zip(current,previous))
    if not (l or r) or 3 in current:return current,None
    return current,binding(left[:12]+(l,),right[:12]+(r,))

def ask(action):
    (RUN/'quest-panel.tmp').write_text(action)
    (RUN/'quest-panel.tmp').replace(RUN/'quest-panel')

def buttons():
    previous=None
    while True:
        try:
            with CTL.open('rb',buffering=0) as f:
                data=f.read(264)
                if len(data)!=264 or data[0]&1:continue
                f.seek(0)
                if f.read(4)!=data[:4]:continue
            left,right=[struct.unpack_from('<16d',data,n) for n in (8,136)]
            previous,action=pressed(left,right,previous)
            if action:
                if action in ('photo','record'):
                    if (RUN/'quest-visible').exists():
                        ask('close')
                        time.sleep(.25)
                    launch(action)
                elif action in ('Files','Camera') or (RUN/'quest-visible').exists():
                    ask(action)
        except (OSError,ValueError,OverflowError):previous=None
        finally:time.sleep(.025)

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
    button('Screenshot     |     Right grip + A',lambda:launch('photo')).set_name('primary')
    record=button('',lambda:launch('record'))
    def browse(folder):
        folder.mkdir(parents=True,exist_ok=True)
        sp.Popen(['dolphin',str(folder)])
    button('Screenshots',lambda:browse(PHOTO))
    button('Recordings',lambda:browse(VIDEO))
    button('Files',lambda:browse(HOME))
    def tick():
        r=active()
        status.set_text('[REC]   Recording' if r else 'Quest Camera   /   Single eye   |   Silent video')
        record.set_label(('Stop recording' if r else 'Record video')+'     |     Right grip + B')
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
