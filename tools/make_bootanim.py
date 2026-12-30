#!/usr/bin/env python3
"""Makes the files bootanim.py plays (OUT.q2a and OUT.wav).  They stay on the headset: other companies' logos, films and
sounds do not belong in this repository.

  make_bootanim.py quest oculus.svg startup_sound.wav OUT      (needs numpy; the outline of the old Oculus logo as an SVG path, and the
        headset's own sound: res/raw/startup_sound.wav in the firmware's framework-res.apk; the moves follow its notes)
  make_bootanim.py steam steamframe_startup_450x450.webm OUT   (needs ffmpeg; Steam's folder steamui/movies)

.q2a: "Q2A1", then u32 width, height, frames per second, frames, first frame of the loop; the frames' u32 sizes; then the
frames, each zlib of width x height x 4 bytes (B, G, R, 0)."""
import math,re,shutil,struct,subprocess as sp,sys,zlib
SIZE=480;FPS=30
def write(path,frames,loop):
    data=[zlib.compress(f,6) for f in frames]
    with open(path+'.q2a','wb') as f:
        f.write(b'Q2A1'+struct.pack('<5I',SIZE,SIZE,FPS,len(data),loop)+struct.pack('<%dI'%len(data),*map(len,data)));f.writelines(data)
    print(path,len(data),'frames',sum(map(len,data))//1024,'KB')
def steam(src,path):
    n=SIZE*SIZE*4
    raw=sp.run(['ffmpeg','-v','error','-i',src,'-vf','fps=%d,scale=%d:%d'%(FPS,SIZE,SIZE),'-f','rawvideo','-pix_fmt','bgr0','-'],stdout=sp.PIPE,check=True).stdout
    sp.run(['ffmpeg','-v','error','-y','-i',src,'-vn','-c:a','pcm_s16le','-ar','48000',path+'.wav'],check=True)
    frames=[raw[i:i+n] for i in range(0,len(raw)-n+1,n)]
    while len(frames)>1 and not any(frames[-1]):frames.pop()   # never end on black: the last picture is held
    write(path,frames,len(frames)-1)
def outline(svg):
    """The path's closed curves as point lists (M L H V C S Z, either case)."""
    d=re.search(r'\sd="([^"]+)"',svg)[1];tok=re.findall(r'[A-Za-z]|[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:e[-+]?\d+)?',d);out=[];i=0;p=(0,0);last=None;cmd=None
    def num(n):
        nonlocal i
        v=[float(x) for x in tok[i:i+n]];i+=n;return v
    while i<len(tok):
        if tok[i].isalpha():cmd=tok[i];i+=1
        c=cmd.upper();r=cmd.islower();ox,oy=p if r else (0,0)
        if c=='Z':p=out[-1][0];last=None;continue
        if c=='M':x,y=num(2);p=(x+ox,y+oy);out.append([p]);cmd='l' if r else 'L';last=None;continue
        if c in 'LHV':
            if c=='L':x,y=num(2);q=(x+ox,y+oy)
            elif c=='H':q=(num(1)[0]+ox,p[1])
            else:q=(p[0],num(1)[0]+oy)
            if len(out[-1])==0 or p!=q:out[-1].append(q)
            p=q;last=None;continue
        if c=='C':v=num(6);a=(v[0]+ox,v[1]+oy);v=v[2:]
        elif c=='S':v=num(4);a=(2*p[0]-last[0],2*p[1]-last[1]) if last else p
        else:raise ValueError('path command '+cmd)
        b=(v[0]+ox,v[1]+oy);e=(v[2]+ox,v[3]+oy)
        for k in range(1,17):
            t=k/16;u=1-t;out[-1].append(tuple(u*u*u*p[j]+3*u*u*t*a[j]+3*u*t*t*b[j]+t*t*t*e[j] for j in (0,1)))
        p=e;last=b
    return out
def quest(svg,sound,path):
    import numpy as np
    curves=[np.array(c,np.float32) for c in outline(open(svg).read())]
    curves.sort(key=lambda c:-np.ptp(c[:,0]));outer,inner=curves[:2];mid=(outer.max(0)+outer.min(0))/2;S=330/np.ptp(outer[:,0])
    outer=(outer-mid)*S;inner=(inner-mid)*S
    n=SIZE+120;g=np.arange(n,dtype=np.float32)-n/2+.5;X,Y=np.meshgrid(g,g)
    def field(c):
        """Distance to the curve, negative inside it."""
        best=np.full(X.shape,1e9,np.float32);inside=np.zeros(X.shape,bool)
        for a,b in zip(c,np.roll(c,-1,0)):
            e=b-a;l=float(e@e)
            if l<1e-6:continue
            t=(((X-a[0])*e[0]+(Y-a[1])*e[1])/l).clip(0,1);best=np.minimum(best,(X-a[0]-t*e[0])**2+(Y-a[1]-t*e[1])**2)
            if a[1]!=b[1]:inside^=((a[1]>Y)!=(b[1]>Y))&(X<e[0]*(Y-a[1])/e[1]+a[0])
        return np.where(inside,-1,1)*np.sqrt(best)
    do,di=field(outer),field(inner);solid=np.maximum(do,-di);line=np.abs(do+di)/2   # line: distance from the middle of the band
    turn=np.abs(np.arctan2(X/1.6,Y))/math.pi   # 0 at the bottom middle, 1 at the top: how far the two lights must run
    ease=lambda x:1-(1-min(max(x,0),1))**3
    def look(F,cos,shift):
        """The field seen from the side: narrower, and moved for the depth."""
        x=((np.arange(SIZE)-SIZE/2+.5-shift)/cos+n/2-.5);i=x.astype(int).clip(0,n-2);f=(x-i).clip(0,1).astype(np.float32);R=F[60:60+SIZE]
        return R[:,i]*(1-f)+R[:,i+1]*f
    XS=X[60:60+SIZE,60:60+SIZE];frames=[];intro=2.0;loop=4.0
    for k in range(int((intro+loop)*FPS)):
        t=k/FPS;run=.36*ease(t/.3)+.33*ease((t-.3)/.3)+.33*ease((t-.6)/.25)   # one step for each of the three notes
        fill=ease((t-.62)/.4);flash=math.exp(-((t-.72)/.16)**2) if t<.72 else math.exp(-(t-.72)/.35)
        idle=max(t-1.2,0);grow=min(idle/.8,1);ang=math.radians(24)*math.sin(2*math.pi*(t-intro)/loop)*grow
        cos=math.cos(ang);sin=math.sin(ang);a=np.zeros((SIZE,SIZE),np.float32);z=1+.02*flash
        for d in range(9,0,-1):   # the sides, back to front
            if fill>.98 and abs(sin)>.01:
                s=(.5-look(solid,cos,-d*3*sin)).clip(0,1);a=a*(1-s)+s*(.2+.18*(1-d/9))
        body=look(solid,cos*z,0);mask=(.5-body).clip(0,1);ln=look(line,cos*z,0)
        band=(.5-(ln-(1.6+26*fill))).clip(0,1)*(mask if fill>.02 else 1)
        reach=((run-look(turn,cos*z,0))*60).clip(0,1);head=np.exp(-((run-look(turn,cos*z,0))/.035)**2)*(ln<14)*np.exp(-(ln/5)**2)*(1-ease((t-.72)/.12))
        face=band*reach*(.9+.1*flash)
        g=((t-1.2)/.55 if t<intro else ((t-intro)/.7-2.2))   # the glint: on the echo, then once a turn
        if 0<=g<=1:face=face+band*.3*np.exp(-((XS+look(Y,1,0)*.45-(-260+520*g))/34)**2)
        front=band*reach;a=a*(1-front)+face
        soft=((run-look(turn,cos*z,0))/.09).clip(0,1) if run<1 else 1
        glow=np.exp(-np.maximum(ln-(1.6+26*fill),0)/13)*soft*(.10+.45*flash+.05*math.sin(2*math.pi*(t-intro)/loop)**2)*(1-front)
        a=(a+head*1.2).clip(0,1);out=np.zeros((SIZE,SIZE,4),np.uint8)
        for ch,(w,h) in enumerate(((1,.95),(1,.62),(1,.38))):   # B G R: white, with a cool glow around it
            out[...,ch]=((a*w+(glow+head*.4)*h).clip(0,1)*255).astype(np.uint8)
        frames.append(out.tobytes())
    shutil.copyfile(sound,path+'.wav');write(path,frames,int(intro*FPS))
if __name__=='__main__':
    if len(sys.argv)<4 or sys.argv[1] not in ('quest','steam') or len(sys.argv)!=(5 if sys.argv[1]=='quest' else 4):sys.exit(__doc__)
    globals()[sys.argv[1]](*sys.argv[2:])
