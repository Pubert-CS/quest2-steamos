from pathlib import Path
import sys
base=Path(__file__).resolve().parent
sys.path.insert(0,str(base.parent))
from step_a_210.run_com5 import main
code=(base/'inventory_probe.py').read_text()
code=code[:code.index("    for part in ['system','system_ext','odm','vendor']:")]+r'''
    for part in parts:
        for path,dirs,files in os.walk(root/part):
            for file in files:
                if not re.search(r'ripc|runtimeipc',file,re.I): continue
                f=Path(path)/file
                if f.is_symlink() or not f.is_file(): continue
                print('IPC',str(f.relative_to(root)),f.stat().st_size)
                if file.endswith('.so') and 'lib64' in path:
                    t=out('readelf','-Ws',f)
                    print([l.split()[-1] for l in t.splitlines() if re.search('ipc_Initialize|[gG]et[A-Za-z]*[iI][pP][cC]|ipc_GetInterface',l) and len(l)<180][:12])
                if file.endswith('.rc'): print(f.read_text()[:450])
    for name in ['odm/bin/trackingservice','odm/lib64/libtrackingengines.so','system_ext/lib64/libripcclient.oculus.so','system_ext/bin/mrsystemservice']:
        f=root/name
        if not f.is_file(): continue
        b=f.read_bytes()
        print(name,sorted(set(t for t in re.findall(rb'[\x20-\x7e]{6,}',b) if re.search(rb'(?i)libripc|runtimeipc.*(socket|version|\.so)|/dev/socket/|ipc_getinterface|ipc_initialize|rpcbroker',t) and len(t)<115))[:30])
    print((root/'odm/etc/vintf/manifest/hal_tracking_manifest.xml').read_text()[:900])
'''+code[code.index("if __name__=='__main__':"):]
path=base/'ipc_probe.py'
if not path.exists(): path.write_text(code,encoding='utf8',newline='\n')
main(path)

