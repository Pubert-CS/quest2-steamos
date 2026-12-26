"""Build production image from verified boot_a, with independently verified ramdisk contents."""
import gzip, hashlib, io, json, struct, subprocess, sys, tarfile, time
from pathlib import Path
here=Path(__file__).resolve().parent
base=here.parent
orig=base/'final_5cbc_20261225_141941/boot_steamos.img'
repack=base/'src_20261225_121144/quest2-steamos-main/tools/repack_init.py'
sha=lambda b:hashlib.sha256(b).hexdigest()
release='4.19.325-cip132-st16-g5cbc7f696921-dirty'
def unpack(img):
    assert img[:8]==b'ANDROID!' and len(img)<=80*1024*1024
    ps,ver=struct.unpack_from('<II',img,36)
    assert ps==4096 and ver==2
    ks,_,rs=struct.unpack_from('<III',img,8)
    pad=lambda n: (n+ps-1)//ps*ps
    ro=ps+pad(ks)
    data=gzip.decompress(img[ro:ro+rs])
    files={};o=0
    while True:
        assert data[o:o+6]==b'070701'
        size=int(data[o+54:o+62],16);n=int(data[o+94:o+102],16)
        name=data[o+110:o+109+n].decode()
        start=(o+110+n+3)&~3
        assert name not in files
        files[name]=(data[o+6:o+54]+data[o+62:o+110],data[start:start+size])
        o=(start+size+3)&~3
        if name=='TRAILER!!!':break
    return img[ps:ps+ks],img[ro+pad(rs):],files
def build(revision):
    assert __debug__
    v=here/revision
    raw=orig.read_bytes()
    assert sha(raw)=='db5f9c094f8431cc0103754aa292771e419d3d7f69dcfcf3a90bc8102b824871'
    kernel,tail,old=unpack(raw)
    assert sha(kernel)=='42d5ec7dc6a15ad4d1fe81c9a970fe3407f65c4e627f43385a9d086f81b5fcd9'
    init=old['init'][1]
    assert sha(init)=='fd257be8d85b6678af3c1959afc7c5698f5567868d6d99a7dbbc1585061c9cb0'
    a=init.index(b'  # desk-334: touch /var/lib/q2/autopc')
    b=init.index(b'  # desk-358:',a)
    # The earlier RAM diagnostic created persistent wants links on the SteamOS filesystem.
    # Retire exactly those launch links. Leave both USB mode and the stored marker alone.
    init=init[:a]+b'''  # Production starts PC mode only on request. Preserve diagnostic links outside wants.
  for pcunit in q2-autopc.service q2-diagpc.service; do
    pclink="$NR/etc/systemd/system/multi-user.target.wants/$pcunit"
    if [ -L "$pclink" ] && [ "$(readlink "$pclink")" = "../$pcunit" ]; then
      mkdir -p "$NR/var/lib/q2/retired-pc-links"
      mv "$pclink" "$NR/var/lib/q2/retired-pc-links/$pcunit" || log "failed to retire $pcunit"
    fi
  done
'''+init[b:]
    a=init.index(b'  if [ ! -s "$NR/var/lib/q2/meta_controllers" ]; then')
    b=init.index(b'  cp /usr/share/q2vr/island/q2islandmount.py',a)
    init=init[:a]+b'  # Only announce controllers actually identified in this session by the HAL.\n'+init[b:]
    assert all(x in init for x in [b'nobench',b'island_nopc',b'q2island-wait'])
    assert all(x not in init for x in [b'/var/lib/q2/autopc',b'Q2DIAGPC_EOF',b'ln -sf ../q2-autopc',b'ln -sf ../q2-diagpc',b'0d6afd2b603545b0'])
    names=['q2islandmount.py','q2island-inner.sh','q2island.sh','q2vintf.py','q2islandhost','q2ctlinput','libq2island.so']
    puts={'usr/share/q2vr/island/'+name:v/name for name in names}
    assert set(puts)<=old.keys()
    out=base/time.strftime('final_prod_210_%Y%m%d_%H%M%S')
    out.mkdir();(out/'init').write_bytes(init)
    subprocess.run([r'C:\Program Files\Git\bin\bash.exe','-n','init'],cwd=out,check=True)
    img=out/'boot_steamos.img'
    args=[sys.executable,'-B',str(repack),'--in',str(orig),'--init',str(out/'init'),'--out',str(img)]
    for k,p in puts.items():args+=['--put',k+'='+str(p)]
    subprocess.run(args,cwd=out,check=True)
    new=img.read_bytes();k2,t2,files=unpack(new)
    assert k2==kernel and tail==t2 and new[:16]==raw[:16] and new[20:576]==raw[20:576] and new[608:1636]==raw[608:1636] and new[1644:4096]==raw[1644:4096]
    assert files.keys()==old.keys() and b'q2_rootdev=userdata' in new[:4096]
    puts['init']=out/'init'
    for k,(hdr,payload) in files.items():
        assert hdr==old[k][0] and payload==(puts[k].read_bytes() if k in puts else old[k][1]),k
        assert 'diagpc' not in k and 'autopc' not in k
    with tarfile.open(fileobj=io.BytesIO(files['usr/share/q2modules.tar.gz'][1]),mode='r:gz') as tf:
        wlan=[m for m in tf if m.name.split('/')[-1]=='wlan.ko']
        assert len(wlan)==1 and b'vermagic='+release.encode()+b' ' in tf.extractfile(wlan[0]).read()
    manifest=dict(base_sha256=sha(raw),boot_img_sha256=sha(new),boot_img_size=len(new),kernel_release=release,kernel_sha256=sha(kernel),revision=revision,puts={k:sha(files[k][1]) for k in puts},files_verified=len(files))
    (out/'BUILD_MANIFEST.json').write_text(json.dumps(manifest,indent=2))
    print('VERIFIED',img,sha(new),len(files))
if __name__=='__main__':build(sys.argv[1])
