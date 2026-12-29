#!/usr/bin/python3
"""SteamVR on 6 GB: every program with a picture in SteamVR (compositor, web pages, our panel, each game) holds a 256 MB
upload buffer that is hardly used.  It is a ring that starts over when full, so it can be smaller: 64 MB, and 128 MB in the
compositor, which loads whole environments.  Copies of buffers did not start over but wrote past the end; they do now.

Only the exact files listed are changed, and only if every instruction is the expected one; another SteamVR version is left
alone.  The original stays next to it as NAME.q2orig.  `touch /var/lib/q2/novrmem` puts the originals back."""
import hashlib,os,shutil,struct,sys
from pathlib import Path
VR=Path('/opt/steamvr/bin')
STR19,STR8,LDR8,ZERO0=0xF902967F,0xF902951F,0xF94013E8,0xD2800000   # str xzr,[x19|x8,#0x528]; ldr x8,[sp,#0x20]; mov x0,#0
def jump(a,b):return 0x14000000|(b-a>>2&0x3FFFFFF)
def linux(size,first,wrap,full,big,near):
    """size: 0x10000000 as argument; first/wrap: 0xfffffff in x1; big: in w1; full: the assertion; near: where it goes on"""
    mb,mask,movn=(0x400,0xB24067E1,0x12BF8001) if near[1]==64 else (0x800,0xB2406BE1,0x12BF0001)
    out=[(size,0x52A20002,0x52A00002|mb<<5)]
    out+=[(a,0xB2406FE1,mask) for a in (first,wrap)]+[(a,0x12BE0001,movn) for a in big]
    return out+[(full,None,STR19),(full+4,0xAA1403E6,ZERO0),(full+8,None,jump(full+8,near[0]))]
FILES={
 'linuxarm64/vrclient.so':('9ff6431d7b99add3',linux(0x3c4bf4,0x3c0738,0x3c24d0,0x3c0878,(0x3c24b4,0x3c26dc),(0x3c0748,64))),
 'linuxarm64/vrcompositor':('cb347f795c694e59',linux(0x2bc7a4,0x2b82e8,0x2ba080,0x2b8428,(0x2ba064,0x2ba28c),(0x2b82f8,128))),
 'androidarm64/vrclient.so':('3cc7dce5af5b0716',[(0xc20e8c,0x52A20002,0x52A08002),(0xc11b04,0xD2A2000A,0xD2A0800A),
   (0xc160c4,0xD2A20009,0xD2A08009),(0xc16100,0xD2A2000A,0xD2A0800A),
   (0xc11b10,None,LDR8),(0xc11b14,0xF85E03A6,STR8),(0xc11b18,None,jump(0xc11b18,0xc11b3c))])}
def digest(d):return hashlib.sha256(d).hexdigest()[:16]
def patched(data,edits):
    """The changed file as a bytearray, or ValueError.  Addresses are those of the loaded file."""
    out=bytearray(data);table,=struct.unpack_from('<Q',data,32);count,=struct.unpack_from('<H',data,56)
    code=[struct.unpack_from('<IIQQQQ',data,table+i*56) for i in range(count)]
    for address,old,new in edits:
        at=[o+address-v for kind,flags,o,v,_,size in code if kind==1 and flags&1 and v<=address<v+size]
        if len(at)!=1:raise ValueError('address %#x'%address)
        have,=struct.unpack_from('<I',data,at[0])
        if old is None and have>>26!=0x25 and not have&0x9F000000==0x90000000 or old is not None and have!=old:   # a call or adrp
            raise ValueError('%#x is %#x'%(address,have))
        struct.pack_into('<I',out,at[0],new)
    return out
def swap(path,data,like):
    new=path.with_name(path.name+'.q2new')
    caps={a:os.getxattr(like,a) for a in os.listxattr(like)} if hasattr(os,'listxattr') else {}
    info=os.stat(like)
    try:
        new.write_bytes(data)   # mode, owner and capabilities come from like; its contents are not recopied
        if hasattr(os,'chown'):os.chown(new,info.st_uid,info.st_gid)
        os.chmod(new,info.st_mode&0o7777)
        for a,v in caps.items():os.setxattr(new,a,v)
        os.replace(new,path)   # programs that run keep the old one
    except BaseException:
        try:new.unlink()
        except OSError:pass
        raise
def change(path,kept,want,edits,off):
    data=path.read_bytes()
    if off.exists():
        if kept.exists():
            original=kept.read_bytes()
            if patched(original,edits)==data:swap(path,original,kept);return ' original'
        return None
    if digest(data)==want:
        image=patched(data,edits);del data
        shutil.copy2(path,kept);swap(path,image,kept);return ''
def apply(root=VR,off=Path('/var/lib/q2/novrmem')):
    done=[]
    for name,(want,edits) in FILES.items():
        path=root/name;kept=path.with_name(path.name+'.q2orig')
        try:
            how=change(path,kept,want,edits,off)
            if how is not None:done.append(name+how)
        except (OSError,ValueError,struct.error) as e:print('SteamVR memory:',name,e,flush=True)
    if done:print('SteamVR memory: changed',', '.join(done),flush=True)
    return done
if __name__=='__main__':apply(Path(sys.argv[1])) if len(sys.argv)>1 else apply()
