import sys,hashlib,gzip,base64,secrets,ctypes,re
from pathlib import Path
base=Path(__file__).resolve().parent
sys.path.insert(0,str(base.parent))
from step_a_210.run_com5 import command,open_serial,write_all,read_avail,kernel32,time
p=base/sys.argv[1]
mode=sys.argv[2]
assert mode in ('test','live','stage')
kernel32.CreateFileW.restype=ctypes.c_void_p
h=open_serial('COM5')
def c(s):
    return command(h,s,25)
try:
    write_all(h,b'\r')
    time.sleep(.4)
    read_avail(h)
    c('test "$(uname -r)" = 4.19.325-cip132-st16-g5cbc7f696921-dirty && test "$(id -u)" = 0 && test "$(findmnt -n -o FSTYPE -T /run)" = tmpfs && test ! -e /var/lib/q2/nosteamframeid && systemctl is-active q2-diagpc && ! pgrep -x q2island-inner && ! pgrep -x trackingservice && test -e /var/lib/q2/island_nopc && test "$(sha256sum /usr/share/q2vr/island/libq2island.so | cut -d" " -f1)" = 7541c54224243dffd4937640eea968ec30741a09b9e568915d4a1640669e12fa')
    work='/run/q2test_'+secrets.token_hex(4)
    print(work,flush=True)
    c('mkdir -m 700 '+work)
    for src,dst in [('q2islandmount.py','q2islandmount'),('q2island-inner.sh','q2island-inner'),('q2island.sh','q2island'),('libq2island.so','libq2island.so'),('q2islandhost','q2islandhost'),('q2metapose','q2metapose'),('q2vintf.py','q2vintf.py'),('hands.py','hands.py'),('q2ctlinput','q2ctlinput')]:
        if not (p/src).exists():
            assert not src.endswith(('.sh','mount.py'))
            continue
        data=(p/src).read_bytes()
        sha=hashlib.sha256(data).hexdigest()
        enc=base64.b64encode(gzip.compress(data,mtime=0)).decode()
        dest=work+'/'+dst
        for i in range(0,len(enc),1536):
            chunk=enc[i:i+1536]
            c(f"printf '%s' '{chunk}' >> {dest}.b64 && test $(wc -c < {dest}.b64) = {i+len(chunk)}")
        c(f"base64 -d {dest}.b64 | gzip -d > {dest} && echo '{sha}  {dest}' | sha256sum -c - && chmod 755 {dest}")
        print('verified',dst,sha,flush=True)
    c(f'bash -n {work}/q2island-inner && sh -n {work}/q2island && python3 -B -c "import ast;ast.parse(open(\'{work}/q2islandmount\').read())"')
    if mode!='stage':
        prefix="timeout 280 " if mode=='test' else ""
        print(c(f'systemd-run --unit=q2test-{work[-8:]} -p TimeoutStopSec=80s -p KillMode=mixed -p LimitCORE=0 {prefix}/bin/sh {work}/q2island {mode}'))
finally:
    kernel32.CloseHandle(h)

