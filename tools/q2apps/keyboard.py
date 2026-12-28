#!/usr/bin/python3
import os,sys,struct,time,ctypes as C,subprocess as sp,fcntl
from pathlib import Path
import gi
gi.require_version('Gtk','3.0')
from gi.repository import Gtk,GLib,Gdk
X=C.CDLL('libX11.so.6')
T=C.CDLL('libXtst.so.6')
X.XOpenDisplay.restype=C.c_void_p
D=C.c_void_p(X.XOpenDisplay(None))
if not D:sys.exit(1)
def tap(label):
    symbol=ord(label) if len(label)==1 else X.XStringToKeysym(label.encode())
    code=X.XKeysymToKeycode(D,symbol)
    if not code:return
    shift=X.XkbKeycodeToKeysym(D,code,0,1)==symbol
    if shift:T.XTestFakeKeyEvent(D,50,1,0)
    for state in (1,0):T.XTestFakeKeyEvent(D,code,state,0)
    if shift:T.XTestFakeKeyEvent(D,50,0,0)
    X.XFlush(D)
rows=[list('1234567890'),list('qwertyuiop'),list('asdfghjkl'),list('zxcvbnm'),list('-_./:@+!?'),['Shift','Space','Back','Enter','Tab','Esc'],['Files','Camera','Hide']]
win=Gtk.Window(title='Quest Keyboard')
win.set_accept_focus(False)
win.set_focus_on_map(False)
win.set_decorated(False)
win.set_keep_above(True)
win.set_skip_taskbar_hint(True)
win.set_type_hint(Gdk.WindowTypeHint.UTILITY)
box=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=5,margin=12)
win.add(box)
hint=Gtk.Label(label='Volume +   Next      /      Volume −   Select      /      Both   Hide')
box.add(hint)
css=Gtk.CssProvider()
css.load_from_data(b'window {background:#101924;color:white} button {background:#223447;color:#fff;border:0;border-radius:8px;font-size:21px;min-width:48px;min-height:38px} button:hover,button.pick {background:#0677cf} label {font-size:18px}')
Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(),css,600)
widgets=[]
row=0
col=-1
upper=False
fds=[int(a) for a in sys.argv[1:]]
def draw():
    for i,line in enumerate(widgets):
        for j,b in enumerate(line):
            l=rows[i][j]
            b.set_label(l.upper() if upper and len(l)==1 else l)
            ctx=b.get_style_context()
            (ctx.add_class if i==row and col in (-1,j) else ctx.remove_class)('pick')
def in_vr():
    try:return Path('/tmp/q2vr/state').read_text().strip() in ('running','starting')
    except OSError:return False
def toggle():
    global row,col
    show=not win.get_visible()
    # In VR this window would open on the hidden desktop, out of sight, and keep volume up to itself.
    if show and in_vr():return
    if fds:
        # Only volume up is taken over: volume down shares its device with the power button.
        try:fcntl.ioctl(fds[0],0x40044590,int(show))
        except OSError:pass
    if show:
        row,col=0,-1
        draw()
        win.show_all()
        screen=win.get_screen()
        w,h=win.get_size()
        win.move(max(0,(screen.get_width()-w)//2),max(0,screen.get_height()*3//4-h//2))
    else:win.hide()
def action(l):
    global upper,col
    col=-1
    if l=='Hide':toggle()
    elif l=='Shift':upper=not upper
    elif l in ('Camera','Files'):
        toggle()
        sp.Popen(['/opt/q2apps/camera.py'] if l=='Camera' else ['dolphin',str(Path.home())])
    else:
        key={'Space':'space','Back':'BackSpace','Enter':'Return','Esc':'Escape'}.get(l,l)
        tap(key.upper() if upper and len(key)==1 else key)
    draw()
for line in rows:
    strip=Gtk.Box(spacing=5,homogeneous=True)
    box.add(strip)
    widgets.append([])
    for l in line:
        b=Gtk.Button(label=l)
        b.set_can_focus(False)
        b.connect('clicked',lambda button,key=l:action(key))
        widgets[-1].append(b)
        strip.pack_start(b,True,True,0)
down=set()
chord=None
def events(fd,_):
    global row,col,chord
    for _,_,kind,k,v in struct.iter_unpack('llHHi',os.read(fd,24*32)):
        if kind!=1 or k not in (114,115) or v==2:continue
        if v:
            down.add(k)
            if len(down)==2:chord=time.monotonic()
        else:
            down.discard(k)
            if chord is not None:
                if not down:
                    if time.monotonic()-chord<1:toggle()
                    chord=None
            elif win.get_visible():
                if k==115:
                    if col<0:row=(row+1)%len(rows)
                    else:col=(col+1)%len(rows[row])
                elif col<0:col=0
                else:action(rows[row][col])
                draw()
    return True
def leave():
    if win.get_visible() and in_vr():toggle()
    return True
if fds:
    for fd in fds:GLib.io_add_watch(fd,GLib.IO_IN,events)
    GLib.timeout_add_seconds(2,leave)
else:toggle()
Gtk.main()
