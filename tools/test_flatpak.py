#!/usr/bin/env python3
"""desk-455, Discover: who may install apps (the polkit rule, needs node) and q2flatpak with a pretend flatpak (needs sh)."""
import os, shutil, subprocess, tempfile
from pathlib import Path
INIT = (Path(__file__).resolve().parent.parent / 'image/src/init/init').read_text(encoding='utf-8')
heredoc = lambda tag: INIT.split("<<'%s'\n" % tag, 1)[1].split('\n%s\n' % tag, 1)[0] + '\n'

if shutil.which('node'):
    js = 'let r; const polkit = {Result: {YES: "yes"}, addRule: f => r = f};\n' + heredoc('Q2FPRULE') + '''
const ask = (id, user) => r({id}, {user}) || "no", F = "org.freedesktop.Flatpak.";
for (const a of ["app-install", "runtime-install", "appstream-update", "metadata-update", "modify-repo", "app-uninstall"])
  if (ask(F + a, "steamos") != "yes" || ask(F + a, "nobody") != "no") throw a;
for (const a of [F + "override-parental-controls", F + "override-parental-controls-update", "org.freedesktop.policykit.exec"])
  if (ask(a, "steamos") != "no") throw a;'''
    subprocess.run(['node', '-e', js], check=True); print('rule: ok')

FAKE = '''#!/bin/sh
echo "$*" >> calls
case "$1" in
  remotes) [ -e remote ] && echo flathub; exit 0;;
  remote-add) [ -e online ] || { [ $(wc -l < calls) -gt 4 ] && : > online; echo "no network"; exit 1; }; : > remote;;
  update) mkdir -p fp/appstream/flathub/aarch64/active; : > fp/appstream/flathub/aarch64/active/appstream.xml.gz;;
esac
'''
if os.name == 'posix':
    for start in ('offline', 'no list', 'all there'):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t); (p / 'b').mkdir(); (p / 'tmp').mkdir(); f = p / 'b/flatpak'; f.write_text(FAKE); f.chmod(0o755)
            if start != 'offline': (p / 'online').touch(); (p / 'remote').touch()
            if start == 'all there': d = p / 'fp/appstream/flathub/aarch64/active'; d.mkdir(parents=True); (d / 'appstream.xml.gz').touch()
            subprocess.run(['sh', '-c', heredoc('Q2FLATPAK_EOF')], cwd=t, timeout=20, check=True,
                           env={'PATH': t + '/b:' + os.environ['PATH'], 'Q2LOG': t + '/log', 'Q2TMP': t + '/tmp', 'Q2FP': 'fp', 'Q2WAIT': '0.05'})
            log = (p / 'log').read_text(); calls = (p / 'calls').read_text()
            assert log.endswith('list of apps are there\n') and log.count('no network') == (start == 'offline'), log   # the same error only once
            assert ('update' in calls) == (start != 'all there') and (p / 'tmp').stat().st_mode & 0o7777 == 0o1777, calls
    print('q2flatpak: ok')
