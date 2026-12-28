"""The Quest panel's pages: a rounded window over a floating bar, in the manner of the Quest's own menus.

Everything is drawn here with cairo; nothing is copied from Meta.  panel.py shows the picture in SteamVR.
"""
import io,json,math,os,queue,re,shutil,struct,subprocess as sp,threading,time,zipfile
from pathlib import Path
import cairo
import camera
W,H=1440,900
WIN=780                   # height of the window; the bar floats below it
X,CW=48,W-96              # the page's left edge and width
BAR=(150,804,W-300,88)
GAP=20
CARD=(CW-2*GAP)/3
runtime=Path('/run/user/1000')
STEAM=Path.home()/'.local/share/Steam'
ENV=dict(os.environ)      # for the programs the panel starts, before panel.py adds its Vulkan settings
BG,TILE,TILE2,BARC='1c1e22','2a2d33','3b3f47','2a2d33'
BLUE,RED,GREEN,AMBER='2b7fff','f0474c','35c26b','ffc24b'
TEXT,SOFT,DIM='f3f5f8','b7bcc6','8b919c'
FONT='Noto Sans'
TABS=(('Apps','App Library'),('Camera','Camera'),('Gallery','Gallery'),('Files','Files'),('Display','Settings'))
PICTURES=('.png','.jpg','.jpeg','.webp','.mp4','.mkv','.mov')
# file in /var/lib/q2, name, note, choices, value when there is no file.  settings.py (root) writes them.
SETTINGS=(('vrscale','Game resolution','Lower runs smoother, higher looks sharper',(('1.0','100 %'),('0.85','85 %'),('0.7','70 %')),'1.0'),
          ('panelscale','Display sharpness','Size of the finished picture. 100 % costs the most speed',(('100','100 %'),('80','80 %'),('65','65 %')),'80' if Path('/run/q2-panel80').exists() else '65'),
          ('ledlevel','Charging light','Brightness of the light on the headset',(('5','Dim'),('25','Medium'),('100','Bright'),('0','Off')),'5'))

def stat(file,default='?'):
    try:return Path(file).read_text().strip()
    except OSError:return default
def size(n):
    for unit in ('B','KB','MB'):
        if n<1000:return '%.0f %s'%(n,unit)
        n/=1000
    return '%.1f GB'%n
def temperature():
    t=stat('/sys/class/power_supply/battery/temp','')
    return '%.0f °C'%(int(t)/10) if t.lstrip('-').isdigit() else 'Unknown'
def mix(a,b,f):
    return ''.join('%02x'%round(int(a[i:i+2],16)*(1-f)+int(b[i:i+2],16)*f) for i in (0,2,4))
def paint(g,color,alpha=1):
    g.set_source_rgba(*(int(color[i:i+2],16)/255 for i in (0,2,4)),alpha)
def shape(g,x,y,w,h,r):
    r=min(r,w/2,h/2);g.new_sub_path()
    for i,(cx,cy) in enumerate([(x+w-r,y+r),(x+w-r,y+h-r),(x+r,y+h-r),(x+r,y+r)]):
        g.arc(cx,cy,r,(i-1)*math.pi/2,i*math.pi/2)
    g.close_path()
def rect(g,x,y,w,h,color,r=17,alpha=1):
    paint(g,color,alpha);shape(g,x,y,w,h,r);g.fill()
def icon():
    surf=cairo.ImageSurface(cairo.FORMAT_ARGB32,160,160)
    g=cairo.Context(surf);rect(g,0,0,160,160,TILE,44)
    rect(g,24,46,112,68,'ffffff',28)
    for x in (56,104):rect(g,x-15,65,30,30,TILE,15)
    return surf
def png(args,data=None):
    """A picture through ffmpeg, as a cairo surface."""
    out=sp.run(['ffmpeg','-nostdin','-loglevel','error','-threads','1',*args,'-frames:v','1','-vcodec','png','-f','image2pipe','-'] if data is None else
               ['ffmpeg','-loglevel','error','-threads','1',*args,'-frames:v','1','-vcodec','png','-f','image2pipe','-'],input=data,stdout=sp.PIPE,timeout=6,check=True,env=ENV).stdout
    return cairo.ImageSurface.create_from_png(io.BytesIO(out))
def fill(w,h):return 'scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d'%(w,h,w,h)
def apk_icon(path):
    """The biggest square picture among an APK's resources: their names are often scrambled."""
    best=None
    with zipfile.ZipFile(path) as z:
        for i in z.infolist():
            if not i.filename.startswith('res/') or not i.filename.endswith('.png') or not 64<i.file_size<2<<20:continue
            with z.open(i) as f:head=f.read(24)
            if head[:8]!=b'\x89PNG\r\n\x1a\n':continue
            w,h=struct.unpack('>II',head[16:24])
            if w==h and 48<=w<=1024 and (best is None or w>best[0]):best=(w,i.filename)
        return z.read(best[1]) if best else None

class Panel:
    def __init__(self):
        self.folder=Path.home()
        self.page=0
        self.tab='Apps'
        self.message='';self.said=('',0)
        self.targets=[]
        self.focus=-1
        self.glow={}
        self.moving=False
        self.stamp=time.monotonic()
        self.preview=None
        self.hand=None
        self.lastpinch=False
        self.at=None
        self.listed=(-9,[])
        self.volume=None;self.muted=False;self.wifi=None
        self.cache={}
        self.asked={}
        self.awake=threading.Event()
        self.jobs=queue.Queue(maxsize=16)
        self.changed=threading.Event()
        threading.Thread(target=self.worker,daemon=True).start()
        threading.Thread(target=self.watch,daemon=True).start()
    # ---- what the panel shows about the headset, read beside the drawing
    def run(self,*args):
        try:return sp.run(args,stdout=sp.PIPE,stderr=sp.DEVNULL,timeout=4,env=ENV).stdout.decode('utf8','replace')
        except (OSError,sp.SubprocessError):return ''
    def watch(self):
        while True:
            self.awake.wait()
            old=(self.volume,self.muted,self.wifi)
            out=self.run('wpctl','get-volume','@DEFAULT_AUDIO_SINK@');m=re.search(r'([\d.]+)',out)
            if m:self.volume=min(1,float(m[1]));self.muted='MUTED' in out
            self.wifi=None
            for l in self.run('nmcli','-t','-f','ACTIVE,SIGNAL,SSID','dev','wifi','list','--rescan','no').splitlines():
                if l.startswith('yes:'):
                    s,n=l[4:].split(':',1);self.wifi=(n.replace('\\:',':'),int(s) if s.isdigit() else 0)
            if old!=(self.volume,self.muted,self.wifi):self.changed.set()
            time.sleep(5)
    def set_volume(self,v):
        self.volume=min(1,max(0,round(v,2)));self.muted=False
        self.quiet('wpctl','set-mute','@DEFAULT_AUDIO_SINK@','0');self.quiet('wpctl','set-volume','@DEFAULT_AUDIO_SINK@','%.2f'%self.volume)
    def quiet(self,*args):
        threading.Thread(target=self.run,args=args,daemon=True).start()
    def apps(self):
        """[(name, kind, action, picture key)]"""
        if time.monotonic()-self.listed[0]<3:return self.listed[1]
        out=[]
        for f in sorted((STEAM/'steamapps').glob('appmanifest_*.acf')):
            t=stat(f,'');v=dict(re.findall(r'"(appid|name|StateFlags)"\s+"([^"]*)"',t))
            if not v.get('appid','').isdigit() or re.match(r'Lepton|Proton|Steam Linux Runtime|SteamVR|Steamworks',v.get('name','')):continue
            ready=v.get('StateFlags')=='4'
            out.append((v['name'],'Steam' if ready else 'Steam, not ready',('steam','rungameid/'+v['appid'],v['name']),('art',v['appid'])))
        for d in (Path.home()/'Downloads',Path.home()/'Applications'):
            try:found=sorted(p for p in d.iterdir() if p.suffix.lower()=='.apk' and p.is_file())
            except OSError:found=[]
            for p in found:out.append((p.stem,'Quest APK',('apk',p),('apk',p,p.stat().st_mtime)))
        out.sort(key=lambda a:a[0].casefold())
        out+=[('Steam library','Steam',('steam','open/games','Steam'),'Apps'),('Steam store','Steam',('steam','store','Steam store'),'store'),
                    ('Camera','Quest 2','Camera','Camera'),('Gallery','Quest 2','Gallery','Gallery'),('Files','Quest 2','Files','Files'),
                    ('Quick settings','Quest 2','Quick','Quick'),('Settings','Quest 2','Display','Display')]
        self.listed=(time.monotonic(),out);return out
    # ---- actions
    def navigate(self,path):
        self.tab='Files';self.page=0;self.folder=path;self.preview=None;self.message=''
    def setting(self,key):
        if key=='restart':self.message='Restarting SteamVR...'
        else:
            choices,default=next(([v for v,_ in c],d) for k,_,_,c,d in SETTINGS if k==key)
            now=self.asked.get(key) or stat('/var/lib/q2/'+key,'') or default
            self.asked[key]=choices[(choices.index(now)+1)%len(choices) if now in choices else 0]
            self.message=''
        tmp=runtime/'q2-set.tmp'
        tmp.write_text(''.join('%s %s\n'%x for x in self.asked.items())+('restart now\n' if key=='restart' else ''))
        tmp.replace(runtime/'q2-set')
    def start_apk(self,path):
        if not (STEAM/'steamapps/common/Lepton/lepton').exists():self.message='Install Lepton Development in Steam first';return
        tmp=runtime/'q2-apk.tmp';tmp.write_text(str(path));tmp.replace(runtime/'q2-apk')
        self.message='Starting %s, about a minute'%path.stem[:28]
    def steam(self,url,name):
        sp.Popen(['steam','steam://'+url],env=ENV,stdout=sp.DEVNULL,stderr=sp.DEVNULL,start_new_session=True)
        self.message='Opening '+name[:40]
        if not url.startswith('rungameid') and hasattr(self,'show_steam'):self.show_steam()
    def activate(self,action):
        self.message='';self.said=('',0)
        if action=='eyes':
            try:self.eye_test();self.message='Check each eye separately. B ends the test.'
            except Exception as e:self.message='Eye test unavailable: '+str(e)[:38]
            return
        kind=action[0] if isinstance(action,tuple) else ''
        try:
            if kind=='set':self.setting(action[1]);return
            if kind=='volume':
                if action[1] is not None:self.set_volume((self.volume or 0)+action[1])
                elif self.at is not None:self.set_volume(self.at)
                return
            if kind=='steam':self.steam(*action[1:]);return
            if kind=='apk':self.start_apk(action[1]);return
            if action=='mute':
                self.muted=not self.muted;self.quiet('wpctl','set-mute','@DEFAULT_AUDIO_SINK@','1' if self.muted else '0');return
            self.focus=-1
            if kind=='preview':action=action[1]
            if isinstance(action,Path):
                if action.is_dir():self.navigate(action)
                elif action.suffix.lower() in PICTURES:
                    self.preview=png(['-i',str(action),'-vf','scale=1200:590:force_original_aspect_ratio=decrease'])
                    self.caption=action.name[:60]
                elif action.suffix.lower()=='.apk':self.start_apk(action)
                else:self.message=action.name[:44]+'   '+size(action.stat().st_size)
            elif action in ('Apps','Camera','Gallery','Files','Display','Quick'):
                self.tab=action;self.page=0;self.message='';self.preview=None
            elif action in ('photo','record'):
                camera.launch(action)
                self.message='Saving screenshot' if action=='photo' else 'Updating recording'
            elif action=='back':
                if self.preview:self.preview=None;self.message=''
                else:self.navigate(self.folder.parent)
            elif action=='next':self.page+=1
            elif action=='prev':self.page=max(0,self.page-1)
            elif action=='desktop':
                sp.Popen(['dolphin',str(self.folder)],env=ENV)
                self.message='Opened in Dolphin on desktop'
            elif action=='steam' and hasattr(self,'show_steam'):self.show_steam()
        except Exception as e:self.message=str(e)[:58]
    # ---- pictures
    def media(self):
        items=[]
        for d in (camera.PHOTO,camera.VIDEO):
            try:
                for p in d.iterdir():
                    if p.suffix.lower() in ('.png','.mp4','.mkv','.jpg') and not p.is_symlink() and p.is_file():
                        st=p.stat()
                        if st.st_size:items.append((st.st_mtime,p))
            except OSError:pass
        return sorted(items,reverse=True)
    def picture(self,k):
        """The picture for a key, or None while it is being made."""
        if k not in self.cache:
            if len(self.cache)>=32:self.cache.pop(next(iter(self.cache)))
            if self.jobs.full():return None
            self.cache[k]=None
            self.jobs.put_nowait(k)
        return self.cache[k]
    def worker(self):
        while True:
            k=self.jobs.get()
            try:
                if k not in self.cache:continue
                if k[0]=='art':
                    d=STEAM/'appcache/librarycache'/k[1]
                    f=next((p for n in ('header.jpg','library_header.jpg','library_hero.jpg') for p in [d/n,*d.glob('*/'+n)] if p.is_file()),None)
                    if not f:continue
                    img=png(['-i',str(f),'-vf',fill(480,270)])
                elif k[0]=='apk':
                    data=apk_icon(k[1])
                    if not data:continue
                    img=png(['-f','png_pipe','-i','-','-vf',fill(192,192)],data)
                else:img=png(['-i',str(k[1]),'-vf',fill(480,270)])
                if k in self.cache:self.cache[k]=img;self.changed.set()
            except Exception as e:print('picture',k,e,flush=True)
    # ---- drawing
    def draw(self):
        now=time.monotonic();step=min(.1,now-self.stamp);self.stamp=now
        self.targets=[];self.moving=False
        lit={}
        surf=cairo.ImageSurface(cairo.FORMAT_ARGB32,W,H)
        g=cairo.Context(surf)
        def face(size,weight=0):
            g.select_font_face(FONT+(' Medium' if weight==1 else ''),0,int(weight==2));g.set_font_size(size)
        def label(x,y,s,size=26,col=TEXT,weight=0,limit=0,align=0):   # align: 0 left, .5 centre, 1 right
            s=str(s).encode('utf8','replace').decode();face(size,weight)
            if limit and g.text_extents(s)[4]>limit:
                while s and g.text_extents(s+'…')[4]>limit:s=s[:-1]
                s+='…'
            w=g.text_extents(s)[4]
            paint(g,col);g.move_to(x-w*align,y);g.show_text(s)
            return w
        def hit(x,y,w,h,a):
            """Registers a target and returns how lit it is, 0 to 1."""
            on=len(self.targets)==self.focus
            self.targets.append((x,y,w,h,a))
            k=(self.tab,str(a),int(x),int(y));f=self.glow.get(k,0)
            f=min(1,f+step/.10) if on else max(0,f-step/.16)
            if f:lit[k]=f
            if f!=(1 if on else 0):self.moving=True
            return f*f*(3-2*f)
        def tile(x,y,w,h,f,color=TILE,r=22,grow=5):   # grows a little and gets an outline when lit
            e=grow*f;rect(g,x-e,y-e,w+2*e,h+2*e,mix(color,'ffffff',.10*f),r+e)
            if f:paint(g,'ffffff',.9*f);g.set_line_width(3);shape(g,x-e,y-e,w+2*e,h+2*e,r+e);g.stroke()
        def button(x,y,w,h,name,a,color=TILE):
            f=hit(x,y,w,h,a);tile(x,y,w,h,f,color,h/2,3)
            label(x+w/2,y+h/2+8,name,23,TEXT,1,w-24,.5)
        def stroke(col,width,*pts):
            paint(g,col);g.set_line_width(width);g.set_line_cap(1);g.set_line_join(1)
            g.move_to(*pts[0])
            for p in pts[1:]:g.line_to(*p)
            g.stroke()
        def circle(x,y,r,col,width=0,a=0,b=math.tau):
            paint(g,col);g.new_sub_path();g.arc(x,y,r,a,b)
            if width:g.set_line_width(width);g.set_line_cap(1);g.stroke()
            else:g.fill()
        def glyph(kind,x,y,col,back,k=1):   # 32 x 32 at k = 1, centred on x, y
            g.save();g.translate(x,y);g.scale(k,k)
            if kind=='Camera':
                rect(g,-16,-9,32,22,col,6);rect(g,-7,-14,14,8,col,3);circle(0,2,7,back);circle(0,2,4,col)
            elif kind=='Gallery':
                rect(g,-16,-13,32,26,col,6);stroke(back,3,(-11,7),(-3,-2),(2,3),(6,-1),(11,6));circle(6,-6,2.8,back)
            elif kind=='Files':
                rect(g,-16,-12,16,11,col,4);rect(g,-16,-8,32,21,col,5)
            elif kind=='Display':   # a cog
                g.save()
                for _ in range(8):rect(g,-3.6,-16,7.2,9,col,2);g.rotate(math.pi/4)
                g.restore();circle(0,0,11.5,col);circle(0,0,4.8,back)
            elif kind=='Apps':
                for i in range(9):rect(g,-14+11*(i%3),-14+11*(i//3),7,7,col,2.4)
            elif kind=='Quick':
                for y0,x0 in ((-7,6),(7,-6)):stroke(col,3.4,(-14,y0),(14,y0));circle(x0,y0,5.6,col);circle(x0,y0,2.4,back)
            elif kind=='store':
                rect(g,-13,-6,26,20,col,5);circle(0,-6,6.5,col,3.2,math.pi,math.tau)
            elif kind=='steam':
                rect(g,-16,-11,32,22,col,11);stroke(back,3,(-11,0),(-4,0));stroke(back,3,(-7.5,-3.5),(-7.5,3.5));circle(6,2.6,2.4,back);circle(10.5,-2.6,2.4,back)
            elif kind=='file':
                rect(g,-11,-14,22,28,col,4)
                for i in range(3):stroke(back,2,(-6,-6+6*i),(6,-6+6*i))
            elif kind=='sound' or kind=='mute':
                g.move_to(-14,-5);g.line_to(-8,-5);g.line_to(0,-12);g.line_to(0,12);g.line_to(-8,5);g.line_to(-14,5);g.close_path();paint(g,col);g.fill()
                if kind=='mute':stroke(col,3,(6,-5),(15,5));stroke(col,3,(15,-5),(6,5))
                else:
                    for r in (7,13):circle(1,0,r,col,3,-.8,.8)
            elif kind=='eyes':
                circle(-8,0,7,col,3);circle(8,0,7,col,3)
            elif kind=='restart':
                circle(0,0,11,col,3.4,-.4,4.6);g.move_to(4,-17);g.line_to(4,-5);g.line_to(-5,-11);g.close_path();paint(g,col);g.fill()
            elif kind=='record':circle(0,0,14,col,3);circle(0,0,8,RED)
            elif kind=='stop':circle(0,0,14,col,3);rect(g,-6,-6,12,12,RED,2)
            g.restore()
        def wave(x,y,signal,col):
            for i in range(3):circle(x,y+8,5+7*i,col if signal>25*i+5 else TILE2,3.4,-2.35,-.79)
            circle(x,y+8,2.2,col)
        def battery(x,y,level,charging,k=1):
            g.save();g.translate(x,y);g.scale(k,k)
            col=GREEN if charging else RED if level<=15 else TEXT
            paint(g,SOFT);g.set_line_width(2.4);shape(g,0,-9,36,18,5);g.stroke();rect(g,38,-4,3,8,SOFT,1.5)
            rect(g,3,-6,max(3,30*level/100),12,col,2.5);g.restore()
        def image(im,x,y,w,h,r):
            g.save();shape(g,x,y,w,h,r);g.clip();g.translate(x,y);g.scale(w/im.get_width(),h/im.get_height())
            g.set_source_surface(im,0,0);g.paint();g.restore()
        def card(x,y,w,item):
            h=w*9/16;when,p=item;f=hit(x,y,w,h+44,('preview',p))
            im=self.picture(('media',p,when));tile(x,y,w,h,f)
            e=5*f
            if im:
                image(im,x-e,y-e,w+2*e,h+2*e,22+e)
                if f:paint(g,'ffffff',.9*f);g.set_line_width(3);shape(g,x-e,y-e,w+2*e,h+2*e,22+e);g.stroke()
            else:glyph('Gallery',x+w/2,y+h/2,DIM,TILE)
            if p.suffix.lower() in ('.mp4','.mkv'):
                paint(g,'000000',.55);g.new_sub_path();g.arc(x+w/2,y+h/2,28,0,math.tau);g.fill();paint(g,'ffffff')
                g.move_to(x+w/2-8,y+h/2-13);g.line_to(x+w/2+14,y+h/2);g.line_to(x+w/2-8,y+h/2+13);g.close_path();g.fill()
            label(x+4,y+h+34,time.strftime('%b %d, %H:%M',time.localtime(when)),20,TEXT if f>.5 else SOFT,0,w)
        def title(s,note=''):
            w=label(X,86,s,38,TEXT,2)
            if note:label(X+w+20,85,note,22,DIM)
        def pager(count,per):
            if count<=per:return
            n=(count+per-1)//per
            if self.page:button(X,700,150,54,'Back','prev')
            if self.page<n-1:button(X+CW-150,700,150,54,'More','next')
            for i in range(n):circle(W/2+(i-(n-1)/2)*24,727,6 if i==self.page else 4.5,TEXT if i==self.page else TILE2)

        rect(g,0,0,W,WIN,BG,40)
        rec=camera.active()
        cap=stat('/sys/class/power_supply/battery/capacity','0');level=min(100,int(cap)) if cap.isdigit() else 0
        charging=stat('/sys/class/power_supply/battery/status','') in ('Charging','Full')
        if self.preview:
            title('Gallery',getattr(self,'caption',''));im=self.preview;k=min(CW/im.get_width(),570/im.get_height())
            w,h=im.get_width()*k,im.get_height()*k
            image(im,X+(CW-w)/2,112+(570-h)/2,w,h,22)
            button(X,700,150,54,'Back','back')
        elif self.tab=='Apps':
            items=self.apps();title('App Library');per=8;tw=(CW-3*GAP)/4;th=tw*9/16
            self.page=min(self.page,(len(items)-1)//per)
            for i,(name,kind,a,pic) in enumerate(items[self.page*per:self.page*per+per]):
                x=X+i%4*(tw+GAP);y=124+i//4*(th+104);f=hit(x,y,tw,th+76,a);e=5*f;im=None
                if isinstance(pic,tuple):im=self.picture(pic)
                tile(x,y,tw,th,f,TILE)
                if im and pic[0]=='art':image(im,x-e,y-e,tw+2*e,th+2*e,22+e)
                elif im:image(im,x+tw/2-48,y+th/2-48,96,96,24)
                elif isinstance(pic,str):
                    glyph(pic,x+tw/2,y+th/2,TEXT,mix(TILE,'ffffff',.10*f),1.7+.15*f)
                else:label(x+tw/2,y+th/2+20,name[:1].upper(),60,TEXT,2,0,.5)
                if f and im:paint(g,'ffffff',.9*f);g.set_line_width(3);shape(g,x-e,y-e,tw+2*e,th+2*e,22+e);g.stroke()
                label(x+4,y+th+36,name,24,TEXT,1,tw-8);label(x+4,y+th+64,kind,19,DIM)
            pager(len(items),per)
        elif self.tab=='Quick':
            title('Quick settings',time.strftime('%A, %B %d').replace(' 0',' '))
            half=(CW-GAP)/2
            rect(g,X,120,half,150,TILE,26);battery(X+34,195,level,charging,1.9)
            label(X+134,190,cap+' %',36,TEXT,2);label(X+134,226,'Charging' if charging else 'Headset battery',22,SOFT)
            x=X+half+GAP;rect(g,x,120,half,150,TILE,26);wave(x+66,195,self.wifi[1] if self.wifi else 0,TEXT)
            label(x+134,190,self.wifi[0] if self.wifi else 'Not connected',30,TEXT,2,half-160);label(x+134,226,'Wi-Fi, signal %d %%'%self.wifi[1] if self.wifi else 'Wi-Fi',22,SOFT)
            rect(g,X,290,CW,120,TILE,26)
            f=hit(X+20,314,72,72,'mute');tile(X+20,314,72,72,f,TILE2,36,3);glyph('mute' if self.muted else 'sound',X+56,350,TEXT,TILE2)
            f=hit(X+112,314,72,72,('volume',-.1));tile(X+112,314,72,72,f,TILE2,36,3);stroke(TEXT,4,(X+138,350),(X+158,350))
            bx,bw=X+214,CW-430;f=hit(bx,322,bw,56,('volume',None));v=self.volume or 0
            rect(g,bx,338-3*f,bw,24+6*f,TILE2,15)
            rect(g,bx,338-3*f,max(24,bw*v),24+6*f,DIM if self.muted else BLUE,15);circle(bx+max(14,min(bw-14,bw*v)),350,15+3*f,'ffffff')
            x=bx+bw+30;f=hit(x,314,72,72,('volume',.1));tile(x,314,72,72,f,TILE2,36,3);stroke(TEXT,4,(x+26,350),(x+46,350));stroke(TEXT,4,(x+36,340),(x+36,360))
            label(X+CW-26,359,'Muted' if self.muted else '%d %%'%round(100*v),24,TEXT,1,0,1)
            tw=(CW-3*GAP)/4
            for i,(name,note,kind,a) in enumerate((('Screenshot','Right grip + A','Camera','photo'),('Stop recording' if rec else 'Record video','Right grip + B','stop' if rec else 'record','record'),
                                            ('Eye test','Left and right picture','eyes','eyes'),('Restart SteamVR','If something is stuck','restart',('set','restart')))):
                x=X+i*(tw+GAP);f=hit(x,430,tw,200,a);tile(x,430,tw,200,f,TILE,26)
                circle(x+58,488,32,TILE2);glyph(kind,x+58,488,TEXT,TILE2)
                label(x+26,564,name,25,TEXT,1,tw-40);label(x+26,596,note,20,SOFT,0,tw-40)
            button(X,660,260,60,'All settings','Display')
        elif self.tab=='Camera':
            title('Camera','One eye, videos have no sound')
            for i,(name,bind,a,kind) in enumerate((('Take screenshot','Right grip + A','photo','Camera'),('Stop recording' if rec else 'Record video','Right grip + B','record','stop' if rec else 'record'))):
                w=(CW-GAP)/2;x=X+i*(w+GAP);f=hit(x,120,w,164,a);tile(x,120,w,164,f,TILE,28)
                circle(x+88,202,44,BLUE if not i else TILE2);glyph(kind,x+88,202,'ffffff',BLUE if not i else TILE2,1.35)
                label(x+158,197,name,29,TEXT,2,w-180);label(x+158,233,bind,22,SOFT)
            label(X,344,'Recent',27,TEXT,2)
            items=self.media()[:3]
            for i,item in enumerate(items):card(X+i*(CARD+GAP),370,CARD,item)
            if items:button(X,700,240,54,'View gallery','Gallery')
            else:label(X,410,'Your screenshots and recordings will appear here.',24,SOFT)
        elif self.tab=='Gallery':
            items=self.media();self.page=min(self.page,max(0,(len(items)-1)//6));w=CARD*.94
            title('Gallery','%d item%s'%(len(items),'' if len(items)==1 else 's'))
            for i,item in enumerate(items[6*self.page:6*self.page+6]):card(X+i%3*(w+(CW-3*w)/2),116+i//3*290,w,item)
            if not items:label(X,160,'No screenshots or recordings yet.',24,SOFT)
            pager(len(items),6)
        elif self.tab=='Files':
            title('Files',str(self.folder))
            for i,(name,a) in enumerate((('Up','back'),('Home',Path.home()),('Downloads',Path.home()/'Downloads'),('Pictures',camera.PHOTO),('Videos',camera.VIDEO),('Desktop','desktop'))):
                button(X+i*(CW+12)/6,116,(CW+12)/6-12,54,name,a,BLUE if a==self.folder else TILE)
            try:entries=sorted((p for p in self.folder.iterdir() if not p.name.startswith('.') and not p.is_symlink() and (p.is_file() or p.is_dir())),key=lambda p:(not p.is_dir(),p.name.casefold()))
            except OSError:entries=[];self.message='Folder unavailable'
            per=6;self.page=min(self.page,max(0,(len(entries)-1)//per))
            for i,p in enumerate(entries[self.page*per:self.page*per+per]):
                y=192+82*i;f=hit(X,y,CW,72,p);tile(X,y,CW,72,f,TILE,20,3);d=p.is_dir()
                circle(X+44,y+36,24,TILE2);glyph('Files' if d else 'file',X+44,y+36,BLUE if d else SOFT,TILE2,.8)
                label(X+88,y+45,p.name,25,TEXT,1,CW-300)
                if d:stroke(DIM,3,(X+CW-38,y+27),(X+CW-29,y+36),(X+CW-38,y+45))
                else:
                    try:label(X+CW-28,y+45,size(p.stat().st_size),21,DIM,0,0,1)
                    except OSError:pass
            if not entries:label(X,240,'This folder is empty.',24,SOFT)
            pager(len(entries),per)
        else:
            title('Settings')
            for i,(key,name,note,choices,default) in enumerate(SETTINGS):
                y=116+100*i;f=hit(X,y,CW,88,('set',key));tile(X,y,CW,88,f,TILE,24,3)
                label(X+30,y+39,name,25,TEXT,1);label(X+30,y+68,note,20,SOFT)
                v=self.asked.get(key) or stat('/var/lib/q2/'+key,'') or default
                rect(g,X+CW-210,y+18,184,52,mix(TILE2,BLUE,f),26);label(X+CW-118,y+52,dict(choices).get(v,v+' %'),23,TEXT,1,160,.5)
            y=120+100*len(SETTINGS)
            button(X,y+2,270,56,'Restart SteamVR',('set','restart'));button(X+290,y+2,230,56,'Test eye order','eyes')
            if set(self.asked)-{'ledlevel'}:label(X+548,y+38,'Restart SteamVR to apply picture changes',21,AMBER)
            pos=stat('/run/q2ipdpos');mode=hz='Unknown'
            for ln in stat('/var/log/q2/kmsd.txt').splitlines()[-180:]:
                if 'vr display connected: ' in ln:mode=ln.split('connected: ')[1].split()[0]
                if 'refresh rate ' in ln:hz=ln.split('refresh rate ')[1].split(' (')[0]
            y+=84;rect(g,X,y,CW,234,TILE,26);label(X+30,y+48,'About this headset',25,TEXT,2)
            for i,(k,v) in enumerate(row for row in (('Picture drawn at',mode.replace('x',' x ')),('Refresh rate',hz),('Lens position',pos+'   '+{'1':'58','2':'63','3':'68'}.get(pos,'?')+' mm'),
                                      ('Free storage','%.1f GB'%(shutil.disk_usage(Path.home()).free/1e9)),('Hand tracking','Not available'),('Battery heat',temperature())) if row[1]!='Unknown'):
                x=X+30+i%2*(CW/2);yy=y+98+i//2*46
                label(x,yy,k,22,DIM);label(x+220,yy,v,22,TEXT,0,CW/2-260)
        # what just happened, for six seconds
        if self.message!=self.said[0]:self.said=(self.message,now)
        if self.message and not self.preview and now-self.said[1]<6:
            face(23,1);w=min(900,g.text_extents(self.message)[4]);rect(g,W/2-w/2-34,WIN-92,w+68,62,'f3f5f8',31);label(W/2,WIN-53,self.message,23,BG,1,900,.5)
        # the floating bar: time, battery and Wi-Fi (quick settings), pages, Steam
        bx,by,bw,bh=BAR;rect(g,bx,by,bw,bh,BARC,44);rect(g,bx+1,by+1,bw-2,bh-2,BARC,43)
        paint(g,'ffffff',.10);g.set_line_width(2);shape(g,bx+1,by+1,bw-2,bh-2,43);g.stroke()
        f=hit(bx+10,by+10,286,bh-20,'Quick');q=self.tab=='Quick' and not self.preview
        tile(bx+10,by+10,286,bh-20,f,TILE2 if q else BARC,34,2);cy=by+bh/2
        label(bx+34,cy+9,time.strftime('%H:%M'),26,TEXT,2);wave(bx+140,cy-3,self.wifi[1] if self.wifi else 0,TEXT)
        battery(bx+176,cy,level,charging);label(bx+226,cy+8,cap+'%',21,SOFT)
        n=len(TABS);sx=W/2+52
        for i,(t,name) in enumerate(TABS):
            x=sx+(i-(n-1)/2)*92;f=hit(x-36,cy-36,72,72,t);on=self.tab==t;e=3*f
            c=BLUE if on else mix(TILE2,'ffffff',.12*f);circle(x,cy,33+e,c);glyph(t,x,cy,'ffffff',c,.95+.08*f)
            if f:
                circle(x,cy,33+e,'ffffff',3)
                if f>.5:face(20,1);w=g.text_extents(name)[4];rect(g,x-w/2-18,WIN-50,w+36,42,'f3f5f8',21);label(x,WIN-22,name,20,BG,1,0,.5)
        if rec:circle(bx+bw-190,cy,8,RED);label(bx+bw-174,cy+8,'REC',19,TEXT,1)
        x=bx+bw-114;f=hit(x,by+10,104,bh-20,'steam');tile(x,by+10,104,bh-20,f,TILE2,34,2);glyph('steam',x+52,cy,TEXT,TILE2,1.05)
        self.glow=lit
        if self.focus>=len(self.targets):self.focus=-1
        surf.flush();return surf
    # ---- pointing
    def point(self,x,y,click):
        old=self.focus
        self.focus=next((i for i,(a,b,w,h,_) in enumerate(self.targets) if a<=x<a+w and b<=y<b+h),-1)
        if click and self.focus>=0:
            tx,_,tw,_,target=self.targets[self.focus]
            self.at=min(1,max(0,(x-tx)/tw))
            if target in ('photo','record') and hasattr(self,'hide'):
                self.hide();time.sleep(.25)
            self.activate(target);self.at=None
        return click or old!=self.focus
    def hands(self,visible,handpath):
        try:
            data=json.loads(handpath.read_text())
            if time.monotonic()-data['monotonic']>.5 or not data['hands']:raise ValueError()
            p=data['hands'][0]
        except (OSError,ValueError,KeyError):
            self.hand=None;self.lastpinch=False
            return False
        pos=tuple(min(1,max(0,(v-.15)/.7))*s for v,s in zip(p[8],(W,H)))
        self.hand=pos if self.hand is None else tuple(.55*a+.45*b for a,b in zip(self.hand,pos))
        d=math.dist(p[4][:2],p[8][:2])/max(.01,math.dist(p[5][:2],p[17][:2]))
        click=d<.28 and not self.lastpinch
        if d<.28:self.lastpinch=True
        if d>.5:self.lastpinch=False
        if visible:self.point(*self.hand,click)
        return click
