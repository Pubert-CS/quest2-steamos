"""Quest 2 build 52371960023100150. Read-only SyncBoss listener.
Publish actual 0x8f Jedi accelerometer/gyro samples to the negotiated
ControllerImuData FMQ only when the Android producer is idle. No HAL calls.
"""
import os, sys, time, mmap, re, struct, hashlib, select, ctypes as C, math
from pathlib import Path
run=Path('/run/q2island')
def check(ok,msg):
    if not ok: raise RuntimeError(msg)
def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def pid(name): return Path('/proc')/str(int((run/(name+'.pid')).read_text()))
def maps(p): return (p/'maps').read_text().splitlines()
def region(l): return [int(x,16) for x in l.split()[0].split('-')]
def main():
    check(not Path('/var/lib/q2/nosteamframeid').exists(),'firmware guard')
    s=pid('sensors'); t=pid('tracking')
    check(sha(s/'exe')=='fac745f0f9d725cccd8e4f9517233ef810b4f44121048dc03103a268cfd29b2c','HAL')
    check(sha(t/'exe')=='08ff4d68373903a549e0fa0908253a2bcefa5545305300688d561adfc227aaa1','tracker')
    check(sha(s/'root/odm/lib64/libsyncboss.so')=='31030cb3506603bf2f62c77fd5dce8b0310f33909c6baacd368e3b841a23d264','stream')
    check(not (s/'root/odm/firmware/jedi_archive.bin').exists(),'archive visible')
    ids=[int(i,16) for i in re.findall(r'^[01] ([a-f0-9]{16}):', (s/'root/q2/ctl-late').read_text(), re.M)]
    check(len(set(ids))==len(ids)==2,'pair')
    sm=maps(s);tm=maps(t)
    base=region(sm[0])[0]
    fd=os.open(s/'mem',os.O_RDONLY)
    def rd(a,n): return os.pread(fd,n,a)
    def u(a): return int.from_bytes(rd(a,8),'little')
    def ptr(a): return u(a)&0xffffffffff
    # Find only the active sensor provider and verify its IMU queue descriptors.
    key=struct.pack('<Q',base+0x1e9080)
    objects=[]
    for l in sm:
        if 'rw-p' not in l or 'libc_malloc' not in l: continue
        a,b=region(l)
        for m in re.finditer(re.escape(key),rd(a,b-a)):
            try:
                obj=a+m.start()
                if u(ptr(obj+8))!=base+0x1e3a88: continue
                provider=ptr(obj+0x68)
                if u(provider)!=base+0x1e85c8: continue
                el=ptr(provider+0x168)
                if ptr(provider+0x170)!=el+72: continue
                q=ptr(el+16); flag=ptr(ptr(el)+8)
                if u(el+32)>>32!=8 or u(ptr(q)+24)&0xffffffff!=96: continue
                if struct.unpack('<9Q',rd(ptr(ptr(q)),72))!=(0,0,8,0,8,8,0,16,3072): continue
                objects.append((ptr(q+16),ptr(q+24),ptr(q+8),flag))
            except OSError: continue
    check(len(set(objects))==1,'expected one 32x96 IMU queue')
    r,w,d,e=objects[0]
    def identify(addr,name,off):
        lines=[l for l in sm if region(l)[0]==addr-off and 'rw-s' in l and '/dev/ashmem/'+name+' (deleted)' in l]
        check(len(lines)==1,'sensor mapping')
        ino=lines[0].split()[4]
        peers=[l for l in tm if l.split()[4]==ino and 'rw-s' in l and '/dev/ashmem/'+name+' (deleted)' in l]
        check(peers,'no receiver')
        return int(ino),t/'map_files'/peers[0].split()[0]
    iq,pq=identify(r,'MessageQueue',0)
    check(identify(w,'MessageQueue',8)[0]==identify(d,'MessageQueue',16)[0]==iq,'queue')
    ie,pe=identify(e,'ControllerTrackingCompositeStream',0)
    check(u(r)==u(w)==0,'queue already used')
    time.sleep(.35)
    check(u(r)==u(w)==0,'native producer active')
    os.close(fd)
    print('IMU and event queues verified',iq,ie,flush=True)
    if '--check' in sys.argv:return
    def connect(path,ino,n):
        f=os.open(path,os.O_RDWR)
        st=os.fstat(f)
        check(st.st_ino==ino and st.st_size==n and st.st_nlink==0 and st.st_dev==1,'ashmem only')
        buf=mmap.mmap(f,n,flags=mmap.MAP_SHARED,prot=mmap.PROT_READ|mmap.PROT_WRITE)
        os.close(f);return buf
    q=connect(pq,iq,4096);event=connect(pe,ie,4)
    addr=C.addressof(C.c_char.from_buffer(q))
    ev=C.addressof(C.c_char.from_buffer(event))
    atom=C.CDLL('libatomic.so.1')
    load=atom.__atomic_load_8;load.argtypes=[C.c_void_p,C.c_int];load.restype=C.c_uint64
    store=atom.__atomic_store_8;store.argtypes=[C.c_void_p,C.c_uint64,C.c_int];store.restype=None
    wake=atom.__atomic_fetch_or_4;wake.argtypes=[C.c_void_p,C.c_uint32,C.c_int];wake.restype=C.c_uint32
    syscall=C.CDLL(None).syscall
    stream=os.open('/dev/syncboss_stream0',os.O_RDONLY|os.O_NONBLOCK)
    pos=0;last={i:0 for i in ids};cnt={i:0 for i in ids}
    tick=time.monotonic()+3
    while True:
        if time.monotonic()>tick:
            if not (t/'exe').exists() or not (s/'exe').exists() or (run/'stop').exists():return
            print('Jedi IMU samples',*cnt.values(),'pending',(pos-load(addr,2))//96,flush=True)
            tick=time.monotonic()+10
        if not select.select([stream],[],[],.3)[0]:continue
        raw=os.read(stream,65536)
        arrival=time.monotonic_ns()
        while len(raw)>=15:
            check(raw[:2]==b'\x02\x0c','stream format')
            delta=struct.unpack_from('<q',raw,4)[0]
            typ,size=raw[12],raw[14]
            pkt,raw=raw[15:15+size],raw[15+size:]
            if typ!=143 or len(pkt)!=size or size<44:continue
            cid,kind=struct.unpack_from('<QI',pkt)
            if cid not in last or kind not in (0x08001401,0x08011401):continue
            tail=pkt[24:]
            while len(tail)>=2:
                tag=int.from_bytes(tail[:2],'little')
                length=(tag>>5)&127
                data,tail=tail[2:2+length],tail[2+length:]
                if tag!=0x8241 or len(data)!=18:continue
                ts=int.from_bytes(data[:6],'little')*1000
                stamp=ts+delta*1000
                if not -500000<arrival-stamp<30000000 or stamp<=last[cid]:continue
                vals=struct.unpack_from('<6h',data,6)
                acc=[v*(9.80665/1024) for v in vals[:3]]
                gyro=[math.radians(v*0.1220703050494194) for v in vals[3:]]
                check(load(addr+8,2)==pos,'native producer appeared')
                rdpos=load(addr,2)
                check(0<=pos-rdpos<=3072 and rdpos%96==0,'invalid FMQ cursor')
                if pos-rdpos==3072: continue  # Never overwrite an unconsumed sample.
                struct.pack_into('<Qqqqq7f28x',q,16+pos%3072,cid,ts,stamp,arrival,0,0.,*acc,*gyro)
                pos+=96
                store(addr+8,pos,3)
                if not wake(ev,8,5)&8:syscall(98,C.c_void_p(ev),1,2147483647,0,0,0)
                last[cid]=stamp;cnt[cid]+=1
if __name__=='__main__':main()
