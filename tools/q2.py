#!/usr/bin/env python3
"""q2 - like adb, for SteamOS on the Quest 2.  Over Wi-Fi (ssh) once "setup" was done, otherwise over the USB cable
(headset in PC mode: hold both volume buttons for 2 seconds; Windows only).

  python tools/q2.py setup               once, over the cable: lets this PC in over Wi-Fi (restart the headset afterwards)
  python tools/q2.py shell [COMMAND]     a root shell, or one command
  python tools/q2.py push FILE [WHERE]   PC -> headset (default: the Downloads folder)
  python tools/q2.py pull FILE [WHERE]   headset -> PC
  python tools/q2.py log                 follow the system log (Ctrl+C ends it; over the cable: the last 200 lines)
  python tools/q2.py install GAME.apk    copy a Quest app over and start it in VR (needs "Lepton Development" from Steam)
  python tools/q2.py update IMAGE        put a new boot image on (.img or the boot-images .zip); "update undo" goes back
  python tools/q2.py reboot [bootloader]
Options: --usb = the cable even if Wi-Fi works, --host ADDRESS = another address"""
import re, shlex, subprocess as sp, sys
from pathlib import Path, PurePosixPath
HOST, DOWN = Path.home() / '.q2host', '/home/steamos/Downloads'
SSH = ['-o', 'ConnectTimeout=4', '-o', 'StrictHostKeyChecking=accept-new']

class Wifi:
    def __init__(s, host): s.to = 'root@' + host
    def run(s, cmd, tty=False): return sp.call(['ssh', *SSH, *['-t'] * tty, s.to, *[cmd] * bool(cmd)])
    def push(s, src, dst): return sp.call(['scp', *SSH, str(src), '%s:%s' % (s.to, dst)])
    def pull(s, src, dst): return sp.call(['scp', *SSH, '%s:%s' % (s.to, src), str(dst)])
class Usb:
    def __init__(s):
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'q1_on_q2')); import q2link; s.l = q2link.open_link()
    def run(s, cmd, tty=False):
        if cmd: rc, out = s.l.exec(cmd, 900); print(out.strip()); return rc
        print('Root shell over the cable, one line at a time. "exit" ends it.')
        while (c := input('q2# ').strip()) != 'exit':
            if c:
                try: s.run(c)
                except (TimeoutError, UnicodeError, AssertionError) as e: print(e)
        return 0
    def push(s, src, dst): s.l.push(Path(src), shlex.quote(dst) if re.search(r'[^\w./-]', dst) else dst, '644'); return 0
    def pull(s, src, dst): Path(dst).write_bytes(s.l.pull(shlex.quote(src), 1 << 30)); return 0

def setup(link):
    """our public key into /var/lib/q2/authorized_keys: the init opens ssh for exactly those at the next start"""
    d = Path.home() / '.ssh'; key = next((p for p in (d / 'id_ed25519.pub', d / 'id_ecdsa.pub', d / 'id_rsa.pub') if p.exists()), None)
    if not key: sys.exit('This PC has no ssh key yet. Make one with:  ssh-keygen -t ed25519')
    k = shlex.quote(' '.join(key.read_text().split()[:2])); f = '/var/lib/q2/authorized_keys'
    if link.run('touch %s && { grep -qF %s %s || echo %s >> %s; } && chmod 600 %s' % (f, k, f, k, f, f)): return 1
    ip = re.search(r'src (\d+(?:\.\d+){3})', link.l.exec('ip -4 route get 1.1.1.1')[1])
    if not ip: sys.exit('The headset is not in a Wi-Fi network yet: connect it and run setup again.')
    HOST.write_text(ip[1]); print('This PC may now control the headset (%s) over Wi-Fi. Restart the headset once.\nTo take that back: q2 shell "rm %s", then restart.' % (ip[1], f)); return 0
def main(a, link=None):
    usb = '--usb' in a; a = [x for x in a if x != '--usb']; host = HOST.read_text().strip() if HOST.exists() else ''
    if '--host' in a: i = a.index('--host'); host = a[i + 1]; del a[i:i + 2]
    if not a or a[0] not in ('setup', 'shell', 'push', 'pull', 'log', 'install', 'update', 'reboot') or a[0] in ('push', 'pull', 'install', 'update') and len(a) < 2: sys.exit(__doc__)
    if link is None:
        wifi = host and not usb and a[0] != 'setup' and sp.run(['ssh', *SSH, '-o', 'BatchMode=yes', 'root@' + host, 'true'], capture_output=True).returncode == 0
        link = Wifi(host) if wifi else Usb()
    c, a = a[0], a[1:]; q = shlex.quote
    if c == 'setup': return setup(link)
    if c == 'shell': return link.run(' '.join(a), not a)
    if c == 'log': return link.run('journalctl -f -n 50' if isinstance(link, Wifi) else 'journalctl -n 200 --no-pager')
    if c == 'pull': return link.pull(a[0], a[1] if len(a) > 1 else PurePosixPath(a[0]).name)
    if c == 'reboot': return link.run({(): 'systemctl reboot', ('bootloader',): 'systemctl reboot --force bootloader'}.get(tuple(a)) or sys.exit('reboot, or reboot bootloader'))
    if (c, a) == ('update', ['undo']): return link.run('q2update undo')
    src = Path(a[0]); at = a[1] if c == 'push' and len(a) > 1 else DOWN + '/' + src.name
    if not src.is_file(): sys.exit('%s: no such file' % src)
    if at.endswith('/'): at += src.name
    link.run('mkdir -p ' + q(str(PurePosixPath(at).parent)))
    if link.push(src, at): return 1
    if at.startswith('/home/steamos/'): link.run('chown steamos: ' + q(at))
    if c == 'install': return link.run('python3 -B /usr/lib/q2apps/apk.py ' + q(at))
    if c == 'update': return link.run('q2update ' + q(at) + ''.join(' ' + q(x) for x in a[1:]))
    print('->', at); return 0
if __name__ == '__main__':
    try: sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt: pass
    except (RuntimeError, OSError) as e: sys.exit(str(e))
