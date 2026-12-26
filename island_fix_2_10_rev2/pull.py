import sys,hashlib,gzip,base64,ctypes,re
from pathlib import Path
base=Path(__file__).resolve().parent
sys.path.insert(0,str(base.parent))
from step_a_210.run_com5 import command,open_serial,write_all,read_avail,kernel32,time
kernel32.CreateFileW.restype=ctypes.c_void_p
h=open_serial('COM5')
try:
    write_all(h,b'\r')
    time.sleep(.4)
    read_avail(h)
    name=sys.argv[1]
    assert re.fullmatch('[a-z0-9_]+',name)
    path='/run/q2elf210/'+name+'.gz'
    digest=re.search(r'^([a-f0-9]{64})  ',command(h,'sha256sum '+path),re.M)[1]
    raw=command(h,'base64 -w 96 '+path,100)
    data=base64.b64decode(''.join(re.findall(r'^[A-Za-z0-9+/]{2,96}={0,2}$',raw,re.M)),validate=True)
    assert hashlib.sha256(data).hexdigest()==digest
    b=gzip.decompress(data)
    print(name,len(b),hashlib.sha256(b).hexdigest())
    with (base/(name+'.elf')).open('xb') as f: f.write(b)
finally:
    kernel32.CloseHandle(h)
