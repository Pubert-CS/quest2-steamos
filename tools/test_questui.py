#!/usr/bin/env python3
"""The Quest panel's pages without a headset: every target can be reached, clicks do what they say, lists and messages behave."""
import json, os, sys, tempfile, time, types, zipfile, struct
from pathlib import Path

home = Path(tempfile.mkdtemp()); os.environ['HOME'] = os.environ['USERPROFILE'] = str(home)
texts = []
class Ctx:   # a cairo context that draws nothing, but keeps the labels for checks
    def __init__(s, *a): s.size = 10
    def set_font_size(s, n): s.size = n
    def text_extents(s, t): return (0, 0, 0, 0, .55 * s.size * len(t), 0)
    def show_text(s, t): texts.append(t)
    def __getattr__(s, n): return lambda *a: None
class Surf:
    def __init__(s, f, w, h): s.w, s.h = w, h
    def get_width(s): return s.w
    def get_height(s): return s.h
    def flush(s): pass
sys.modules['cairo'] = types.SimpleNamespace(Context=Ctx, ImageSurface=Surf, FORMAT_ARGB32=0)
shots = []
sys.modules['camera'] = types.SimpleNamespace(PHOTO=home / 'Pictures', VIDEO=home / 'Videos', active=lambda: False, launch=shots.append)
sys.path.insert(0, str(Path(__file__).parent / 'q2apps')); sys.dont_write_bytecode = True
import questui as q

(home / 'run').mkdir(); q.runtime = home / 'run'
apps = home / '.local/share/Steam/steamapps'; (apps / 'common/Lepton').mkdir(parents=True)
for i, (n, f) in enumerate((('Beat Saber', 4), ('Half Done', 1026), ('Lepton 11', 4), ('Proton 10', 4))):
    (apps / ('appmanifest_%d.acf' % (100 + i))).write_text('"AppState"\n{\n\t"appid"\t\t"%d"\n\t"name"\t\t"%s"\n\t"StateFlags"\t\t"%d"\n}\n' % (100 + i, n, f))
(home / 'Downloads').mkdir(); apk = home / 'Downloads/My Game.apk'
png = lambda n: b'\x89PNG\r\n\x1a\n' + struct.pack('>I4sII', 13, b'IHDR', n, n) + b'x' * 200
with zipfile.ZipFile(apk, 'w') as z:
    for n, d in (('res/a.png', png(96)), ('res/b.png', png(192)), ('res/c.png', b'junk' * 50), ('assets/d.png', png(512))): z.writestr(n, d)

q.png = lambda *a: Surf(0, 8, 8)
ui = q.Panel(); ran = []; ui.run = lambda *a: ran.append(a) or ''; ui.steam_calls = []
q.sp.Popen = lambda a, **k: ran.append(tuple(a))
def click(action):
    ui.draw(); x, y, w, h, _ = next(t for t in ui.targets if t[4] == action); ui.point(x + w / 2, y + h / 2, True); ui.draw()

for style in ('steam', 'quest'):
  ui.style = style
  for tab in ('Apps', 'Quick', 'Camera', 'Gallery', 'Files', 'Display'):
    ui.activate(tab); ui.draw()
    for i, (x, y, w, h, a) in enumerate(ui.targets):
        assert 0 <= x and 0 <= y and x + w <= q.W and y + h <= q.H, (tab, a)
        ui.point(x + w / 2, y + h / 2, False); assert ui.focus == i, ('covered by another target', tab, a)
    ui.draw_bar(); where = ui.bar[0] if style == 'quest' else ui.targets
    assert {'Apps', 'Camera', 'Gallery', 'Files', 'Display', 'Quick'} <= {t[4] for t in where if isinstance(t[4], str)}, (style, tab)
    for i, (x, y, w, h, a) in enumerate(ui.bar[0]):
        assert 0 <= x and 0 <= y and x + w <= q.DW and y + h <= q.DH, a
        ui.point_bar(x + w / 2, y + h / 2, False); assert ui.bar[1] == i and ui.focus == -1, a
    ui.bar[1] = -1

# the Quest bar: opens pages also after the window was closed; the buttons walk through the window, then the bar, and around
ui.activate('Files'); ui.draw(); ui.draw_bar(); ui.activate('shut'); assert ui.shut and not ui.point(100, 100, True); ui.want = False
x, y, w, h, _ = next(t for t in ui.bar[0] if t[4] == 'Camera'); ui.point_bar(x + 5, y + 5, True); assert ui.tab == 'Camera' and not ui.shut and ui.want
ui.draw(); ui.draw_bar(); ui.focus, ui.bar[1] = 0, -1; seen = []
for _ in range(len(ui.targets) + len(ui.bar[0])): seen.append(ui.chosen()); ui.move(1)
assert seen == [t[4] for t in ui.targets + ui.bar[0]] and ui.focus == 0 and ui.bar[1] == -1; ui.move(-1); assert ui.chosen() == ui.bar[0][-1][4]
ui.bar[1] = -1

# the style changes only when it is asked for twice, with a restart, and the other settings stay
click('Display') if ui.style == 'steam' else ui.activate('Display'); click(('set', 'uistyle')); assert not (q.runtime / 'q2-set').exists() and 'Press again' in ui.message
click(('set', 'uistyle')); assert (q.runtime / 'q2-set').read_text() == 'uistyle steam\nrestart now\n'; ui.asked.clear()

names = [a[0] for a in ui.apps()]
assert names[:3] == ['Beat Saber', 'Half Done', 'My Game'] and 'Lepton 11' not in names and 'Proton 10' not in names, names
assert q.apk_icon(apk) == png(192)
ui.activate('Apps'); click(('steam', 'rungameid/100', 'Beat Saber')); assert ran[-1] == ('steam', 'steam://rungameid/100')
click(('apk', apk)); assert 'Install Lepton' in ui.message and not (q.runtime / 'q2-apk').exists()
(apps / 'common/Lepton/lepton').write_text(''); click(('apk', apk)); assert (q.runtime / 'q2-apk').read_text() == str(apk)

# the volume bar goes where it is clicked, the buttons step it, A without a pointer leaves it
ui.activate('Quick'); ui.volume = .5; ui.draw(); x, y, w, h, _ = next(t for t in ui.targets if t[4] == ('volume', None))
ui.point(x + w * .25, y + 5, True); assert ui.volume == .25
click(('volume', .1)); assert ui.volume == .35
for _ in range(9): click(('volume', .1))
assert ui.volume == 1; ui.activate(('volume', None)); assert ui.volume == 1
click('mute'); assert ui.muted; click(('volume', .1)); assert not ui.muted

# a note shows again when the same thing is done twice, and lighting up settles
ui.hide = lambda: None; click('photo'); click('photo'); assert shots == ['photo'] * 2 and ui.said[0] == 'Saving screenshot'
ui.point(-1, -1, False)
for _ in range(12): time.sleep(.03); ui.draw()
assert not ui.moving
click(('set', 'restart')); assert (q.runtime / 'q2-set').read_text().endswith('restart now\n')
print('questui: ok')
# every setting on the first page, about on the second; the mode of the apps needs no restart
ui.asked.clear(); ui.activate('Display'); ui.draw(); have = [t[4][1] for t in ui.targets if isinstance(t[4], tuple) and t[4][0] == 'set']
assert set(have) == {s[0] for s in q.SETTINGS} | {'restart'}, have
(q.runtime / 'q2-set').unlink(); click(('set', 'xrmode')); assert (q.runtime / 'q2-set').read_text() == 'xrmode oculus\n'
click('next'); assert ui.page == 1 and not any(isinstance(t[4], tuple) for t in ui.targets); click('prev'); assert ui.page == 0
print('settings page: ok')

# Camera page shows the saved capture chords; the binding editor saves, guards conflicts and updates both labels.
def drawn():
    texts.clear(); ui.draw(); return list(texts)
ui.activate('Camera'); page = drawn()
assert 'Right grip + A' in page and 'Right grip + B' in page and 'Capture buttons' in page, page
click('bindings'); assert ui.tab == 'Camera' and ui.page == 1
editor = drawn()
for i, (x, y, w, h, a) in enumerate(ui.targets):
    assert 0 <= x and 0 <= y and x + w <= q.W and y + h <= q.H, a
    ui.point(x + w / 2, y + h / 2, False); assert ui.focus == i, ('covered bind target', a)
choices = [t[4] for t in ui.targets if isinstance(t[4], tuple) and t[4][0] == 'bind']
assert ('bind', 'photo', 'right_grip+right_trigger') in choices and len(choices) == 2 * len(q.cb.CHORDS)
assert not any(('left_grip+left_x' in a or 'left_grip+left_y' in a or 'oculus' in a or 'menu' in a) for _, _, a in choices)
assert 'Left grip + Right trigger' in editor and 'Oculus / Menu stay system buttons: a short press toggles the dashboard, a 1.2 s hold recenters.' in editor, editor
cfg = home / '.config/q2-capture-bindings.json'
assert not cfg.exists()
click(('bind', 'photo', 'right_grip+right_trigger'))
assert json.loads(cfg.read_text())['photo'] == 'right_grip+right_trigger' and 'Right grip + Right trigger' in ui.message
click(('bind', 'record', 'right_grip+right_trigger'))   # collision with Screenshot
assert 'already used by Screenshot' in ui.message, ui.message
assert json.loads(cfg.read_text())['record'] == 'right_grip+right_b', cfg.read_text()
click(('bind', 'record', 'left_grip+left_trigger'))
assert json.loads(cfg.read_text())['record'] == 'left_grip+left_trigger'
click('bindings_back'); assert ui.page == 0
page = drawn()
assert 'Right grip + Right trigger' in page and 'Left grip + Left trigger' in page, page
assert 'Right grip + A' not in page and 'Right grip + B' not in page, page
# a malformed config falls back to the defaults
cfg.write_text('{broken'); page = drawn()
assert 'Right grip + A' in page and 'Right grip + B' in page, page

# Re-selecting an unchanged, already running APK should dismiss the menu.
from panel import Launch
def rewrite(path,data):
    st=path.stat();path.write_bytes(data);os.utime(path,ns=(st.st_atime_ns,st.st_mtime_ns+1_000_000))
pkg=home/'fast.apk';pkg.write_bytes(b'one')
unit=home/'unit';game=Launch(unit,home/'missing-error')
game.start('fast',1,0,pkg)
assert game.same_game(pkg,0)   # repeated select while the launch is still pending
unit.mkdir()
assert game.step(2,123,True)==(True,'')
assert game.same_game(pkg,123) and not game.same_game(pkg,0) and not game.same_game(pkg,124)
unit.rmdir();assert not game.same_game(pkg,123)
unit.mkdir();assert not game.same_game(pkg,123)   # stale scene with a new unit
unit.rmdir()

# A fresh launch of the same APK must not mistake the old scene for ready.
again=home/'again.apk';again.write_bytes(b'game')
u2=home/'unit2';g2=Launch(u2,home/'missing-error2')
g2.start('again',1,0,again);u2.mkdir();assert g2.step(2,123,True)==(True,'')
g2.start('again',3,123,again);u2.rmdir();u2.mkdir()
assert g2.step(4,123,True)==(False,'Starting again, 0 s')
assert g2.step(5,456,True)==(True,'') and g2.same_game(again,456) and not g2.same_game(again,123)
u2.rmdir()

# Changing the APK, even to one of the same size, must not reuse the running game.
changed=home/'changed.apk';changed.write_bytes(b'game')
u3=home/'unit3';g3=Launch(u3,home/'missing-error3')
g3.start('changed',1,0,changed);u3.mkdir();assert g3.step(2,321,True)==(True,'')
rewrite(changed,b'next');assert not g3.same_game(changed,321)
u3.rmdir()

# A failed launch is reported and is not treated as resumable.
bad=home/'bad.apk';bad.write_bytes(b'bad');err=home/'error'
fg=Launch(home/'no-unit',err);fg.start('bad',1,0,bad);assert fg.same_game(bad,0)
err.write_text('boom');assert not fg.same_game(bad,0)
assert fg.step(2,0,False)==(False,'boom') and not fg.same_game(bad,0)
err.unlink();fg.start('bad',3,0,bad);assert fg.same_game(bad,0)
print('resume: ok')

# The panel hooks skip launching and writing a request when resuming.
launched=[]
ui.resume=lambda path:path==apk;ui.launched=lambda *a:launched.append(a)
(q.runtime/'q2-apk').unlink(missing_ok=True);ui.start_apk(apk)
assert not (q.runtime/'q2-apk').exists() and not launched
ui.resume=lambda path:False;ui.start_apk(apk)
assert (q.runtime/'q2-apk').read_text()==str(apk) and launched[-1][1]==apk
(q.runtime/'q2-apk').unlink();print('panel resume: ok')
