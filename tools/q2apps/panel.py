import ctypes as c,struct,os,time,sys
from pathlib import Path
import cairo,socket,base64
import camera
from questui import Panel,W,H,runtime,rect,paint,icon
HERE=Path(__file__).resolve().parent
ICD='/opt/q2gpu/share/vulkan/icd.d/freedreno_icd.aarch64.json'
request=runtime/'quest-panel'
handpath=runtime/'q2-hands.json'
key=b'local.quest.tools'
u=c.c_uint64
ptr=c.c_void_p
integer=c.c_uint32
class Overlay:
    def __init__(self):
        self.lib=lib=c.CDLL('/opt/steamvr/bin/linuxarm64/libopenvr_api.so')
        err=c.c_int()
        lib.VR_InitInternal2(c.byref(err),2,None)
        if err.value:raise RuntimeError(('OpenVR init',err.value))
        lib.VR_GetGenericInterface.restype=ptr
        addr=lib.VR_GetGenericInterface(b'FnTable:IVROverlay_028',c.byref(err))
        if not addr or err.value:raise RuntimeError('No overlay interface 028')
        tbl=c.cast(addr,c.POINTER(ptr))
        def fn(i,ret,*args):return c.CFUNCTYPE(ret,*args)(tbl[i])
        self.fn=fn
        self.test_handle=None
        self.main=u()
        self.thumb=u()
        self.check(fn(67,integer,c.c_char_p,c.c_char_p,ptr,ptr)(key,b'Quest 2',c.byref(self.main),c.byref(self.thumb)))
        self.dashboard=fn(68,c.c_bool)
        self.selected=fn(69,c.c_bool,u)
        self.visible=lambda handle:self.dashboard() and self.selected(handle)
        self.show=fn(72,None,c.c_char_p)
        self.find=fn(0,integer,c.c_char_p,ptr)
        self.steam=b'valve.steam.gamepadui.main'
        self.hide=lambda _:hide() if self.visible(self.main) else None
        self.poll=fn(48,c.c_bool,u,ptr,integer)
        self.settex=fn(60,integer,u,ptr)
        self.vk=self.texture()
        self.raw=fn(62,integer,u,ptr,integer,integer,integer)
        self.submit(self.thumb,icon())
        self.check(fn(22,integer,u,c.c_float)(self.main,1.64))
        self.check(fn(50,integer,u,integer)(self.main,1))
        self.check(fn(52,integer,u,ptr)(self.main,(c.c_float*2)(W,H)))
        self.check(fn(11,integer,u,integer,c.c_bool)(self.main,1<<21,True))   # cairo's colours are multiplied by alpha
        self.scale=fn(66,integer,u,ptr,ptr)
    def texture(self):
        # One permanent GPU image for the panel.  SetOverlayRaw drops the old picture before the new one is there, so the
        # panel vanished for a frame at every change.  Without Vulkan it still works, with that flicker.
        try:
            # The port's Vulkan layer: this GPU driver cannot share SteamVR's semaphores by itself and would crash.
            os.environ.update(VK_ICD_FILENAMES=ICD,Q2VR_LAYER='1',Q2VR_LOGDIR='1',Q2VR_STATUS='0',Q2VR_EXTTRACE='0',Q2VR_EXTLINEAR='0')
            c.CDLL('libvulkan.so.1',mode=c.RTLD_GLOBAL)
            lib=c.CDLL(str(HERE/'libq2tex.so'))
            data=(c.c_uint64*8)()   # VRVulkanTextureData_t
            rc=lib.q2tex_init(W,H,data)
            if rc:raise OSError('q2tex_init %d'%rc)
            lib.q2tex_update.argtypes=(ptr,integer)
            self.vkdata=data;self.tex=(c.c_uint64*2)(c.addressof(data),2|0<<32)   # Texture_t: handle, TextureType_Vulkan, auto colours
            print('Panel picture: Vulkan image',flush=True)
            return lib
        except (OSError,AttributeError) as e:
            print('Panel picture: SetOverlayRaw,',e,flush=True);return None
    def check(self,rc):
        if rc:raise RuntimeError(('overlay error',rc))
    def submit(self,handle,surf):
        surf.flush()
        if self.vk and handle is self.main:
            buf=surf.get_data()
            rc=self.vk.q2tex_update(c.addressof(c.c_ubyte.from_buffer(buf)),surf.get_stride()) or self.settex(handle,self.tex)
            if not rc:return
            print('Panel picture: back to SetOverlayRaw,',rc,flush=True);self.vk=None
        data=bytearray(surf.get_data())
        data[0::4],data[2::4]=data[2::4],data[0::4]
        self.check(self.raw(handle,(c.c_ubyte*len(data)).from_buffer(data),surf.get_width(),surf.get_height(),4))
    def end_eye_test(self):
        if self.test_handle is not None:
            self.fn(44,integer,u)(self.test_handle)
            self.fn(3,integer,u)(self.test_handle)
            self.test_handle=None
    def eye_test(self):
        # IVROverlay_028 SideBySide_Parallel. Do not change the dashboard's own texture flags.
        self.end_eye_test()
        h=u()
        self.check(self.fn(1,integer,c.c_char_p,c.c_char_p,ptr)(b'local.quest.eyes',b'Eye order',c.byref(h)))
        self.test_handle=h
        try:
            self.check(self.fn(11,integer,u,integer,c.c_bool)(h,1<<10,True))
            self.check(self.fn(22,integer,u,c.c_float)(h,.46))
            pose=(c.c_float*12)(1,0,0,0, 0,1,0,0, 0,0,1,-1)
            self.check(self.fn(35,integer,u,integer,ptr)(h,0,pose))
            surf=cairo.ImageSurface(cairo.FORMAT_ARGB32,1024,512)
            g=cairo.Context(surf)
            for i,letter in enumerate(('L','R')):
                x=512*i
                rect(g,x+8,8,496,496,'172330',32)
                g.select_font_face('Noto Sans',0,1)
                g.set_font_size(196)
                paint(g,'edf5ff')
                g.move_to(x+256-g.text_extents(letter)[4]/2,300)
                g.show_text(letter)
                g.set_font_size(27)
                g.move_to(x+56,402)
                g.show_text('Close one eye at a time')
            self.submit(h,surf)
            self.check(self.fn(43,integer,u)(h))
            self.test_until=time.monotonic()+10
        except Exception:
            self.end_eye_test()
            raise
    def confirm(self):
        x,y=integer(),integer()
        time.sleep(.8);print("texture query",self.scale(self.main,c.byref(x),c.byref(y)),self.main.value,flush=True)
        print('Quest 2 texture',x.value,y.value,flush=True)
    def events(self):
        buf=c.create_string_buffer(128)
        while self.poll(self.main,buf,64):
            typ=struct.unpack_from('<I',buf)[0]
            if typ==700:sys.exit()
            if typ in (300,301):
                x,y=struct.unpack_from('<ff',buf,12)
                yield x,H-y,typ==301

def hide():
    # desk-438: ShowDashboard(NULL) closed the menu in older SteamVR; 2.17 only ever opens with it.  Its own dashboard page
    # closes on this message, sent the way that page's scripts do: the web socket of vrserver on this machine
    try:
        with socket.create_connection(('127.0.0.1', 27062), 1) as c:
            c.sendall(b'GET / HTTP/1.1\r\nHost: 127.0.0.1:27062\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 13\r\n'
                      b'Sec-WebSocket-Key: ' + base64.b64encode(os.urandom(16)) + b'\r\nOrigin: http://127.0.0.1:27062\r\n\r\n')
            a = c.recv(600)
            if b' 101 ' not in a: raise OSError('answer %r' % a[:40])
            m = b'mailbox_send vrwebui_dashboard {"type":"hide_dashboard_requested","reason":"q2vrdash"}'; k = os.urandom(4)
            c.sendall(bytes([0x81, 0x80 | len(m)]) + k + bytes(x ^ k[i % 4] for i, x in enumerate(m))); time.sleep(0.1)
    except OSError as e: print('Dashboard close failed',e,flush=True)

def main():
    api=Overlay();ui=Panel();ui.hide=lambda:api.hide(api.main)
    ui.eye_test=api.eye_test;ui.show_steam=lambda:api.show(api.steam)
    ui.focus=0
    api.submit(api.main,ui.draw());api.confirm()   # a real page from the start: an empty one showed as a gap at the first opening
    oldvis=None;oldrec=None;minute=None;was_open=False;manual_until=0
    again=0;retry=0   # SteamVR ignores a request to open that comes while the menu is still closing
    clicked=selected=0   # one press of A can arrive both as a laser click and as the shortcut
    while Path('/tmp/q2vr/pid').exists():
        opened=api.dashboard()
        visible=opened and api.selected(api.main)
        if api.test_handle is not None and (not visible or time.monotonic()>=api.test_until):
            api.end_eye_test();ui.message=''
            oldvis=None
        if opened and not was_open and visible and time.monotonic()>manual_until:
            h=u()
            if api.find(api.steam,c.byref(h))==0 and h.value:
                api.show(api.steam)
                visible=False
        was_open=opened
        if opened:manual_until=0
        if visible:again=0
        elif again and time.monotonic()>retry:
            again-=1;retry=time.monotonic()+.7;manual_until=time.monotonic()+3;api.show(key)
        dirty=visible!=oldvis
        if dirty:
            flag=runtime/'quest-visible'
            if visible:flag.touch()
            else:flag.unlink(missing_ok=True)
            oldvis=visible
            print("Dashboard active",visible,flush=True)
        for x,y,click in api.events():
            if click and time.monotonic()-selected<.35:continue
            if visible and api.test_handle is None:
                dirty|=ui.point(x,y,click)
                if click:clicked=time.monotonic()
        try:action=request.read_text().strip();request.unlink()
        except OSError:action=''
        if api.test_handle is not None and action:
            if action=='close':
                api.end_eye_test();ui.message='';dirty=True
            action=''
        if action=='Hands':action='Display'   # its page went; the Headset page shows the hand tracking state
        if action:
            if action in ('Apps','Quick','Camera','Gallery','Files','Display'):
                manual_until=time.monotonic()+3;ui.activate(action);ui.focus=0;api.show(key);again=3;retry=time.monotonic()+.7
                print('Shown',action,api.visible(api.main),flush=True)
            elif action=='close':again=0;api.hide(api.main)
            elif action=='prev' and visible and ui.targets:ui.focus=(ui.focus-1)%len(ui.targets)
            elif action=='next':
                if not visible:api.show(key)
                elif ui.targets:ui.focus=(ui.focus+1)%len(ui.targets)
            elif action=='select' and visible and 0<=ui.focus<len(ui.targets) and time.monotonic()-clicked>=.35:
                selected=time.monotonic()
                a=ui.targets[ui.focus][-1]
                if a in ('photo','record'):api.hide(api.main);time.sleep(.25)
                ui.activate(a)
                if ui.focus<0:ui.focus=0
            dirty=True
        if visible and handpath.exists():
            if ui.hands(visible,handpath) and not visible:api.show(key)
            dirty|=visible and ui.hand is not None
        if visible:
            ui.awake.set()
            rec=camera.active()
            now=int(time.time()//60)
            if dirty or rec!=oldrec or ui.changed.is_set() or ui.moving or (ui.said[1] and time.monotonic()-ui.said[1]>6) or now!=minute:
                ui.changed.clear();minute=now
                if ui.said[1] and time.monotonic()-ui.said[1]>6:ui.said=(ui.message,0)   # the note has had its time
                api.submit(api.main,ui.draw())
            oldrec=rec
        else:ui.awake.clear()
        time.sleep(.004 if visible and ui.moving else .03 if visible else .12)   # quick while something fades or grows
    api.end_eye_test()
if __name__=='__main__':
    try:main()
    finally:(runtime/'quest-visible').unlink(missing_ok=True)
