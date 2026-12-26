import sys
from pathlib import Path
base=Path(__file__).resolve().parent
sys.path.insert(0,str(base.parent))
from step_a_210.run_com5 import main
code=(base.parent/'step_a_210/probe.py').read_text()
code=code[:code.index('    for binary, variants in checks:')]+r'''
    for part in ['system','system_ext','odm','vendor']:
        for f in (root/part/'bin').rglob('*suspend*'):
            print('suspend bin',f)
            if f.is_file() and not f.is_symlink():
                b=f.read_bytes()
                print('paths',[t for t in re.findall(rb'[\x20-\x7e]{5,}',b) if t.startswith((b'/sys/',b'/dev/',b'/proc/')) or b'fallback' in t][:25])
                p=run('/usr/bin/chroot',root,linker,'--list','/'+str(f.relative_to(root)),env={'LD_LIBRARY_PATH':system},check=False)
                print('suspend list',p.returncode,p.stderr[:240])
        for f in (root/part/'etc/init').rglob('*suspend*.rc'):
            print(f,f.read_text()[:800])
    for path in ['odm/bin/trackingservice','odm/lib64/libtrackingengines.so','system_ext/bin/mrsystemservice','system_ext/bin/runtimeipcbroker']:
        b=(root/path).read_bytes()
        print(path)
        for t in sorted(set(re.findall(rb'[\x20-\x7e]{6,}',b))):
            if re.search(rb'(?i)runtimeipcbroker|vrpowermanager|powergate|wakelock|trackingserviceheadtracker|remote(service|manager)|libtrackingengines.so|/dev/socket.*broker',t) and len(t)<110:
                print(t)
if __name__=='__main__':
    if sys.argv[1:]==['inside']:
        setup()
        link_checks()
    else: outer()
'''
path=base/'inventory_probe.py'
if not path.exists(): path.write_text(code,encoding='utf8',newline='\n')
main(path)

