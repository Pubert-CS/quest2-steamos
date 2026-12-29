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

q.STYLE_PATH = home / '.config/q2/uistyle'; q.LEGACY_STYLE = home / 'legacy-uistyle'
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

# Menu style switches live on one press, saves per user, and asks for no SteamVR restart or settings request.
ui.style = 'quest'; ui.activate('Display'); ui.draw(); ui.asked.clear(); (q.runtime / 'q2-set').unlink(missing_ok=True)
for target in ('steam', 'quest'):
    click(('set', 'uistyle'))
    assert ui.style == target and (q.STYLE_PATH.read_text() == target + '\n')
    assert not (q.runtime / 'q2-set').exists() and 'uistyle' not in ui.asked
    assert not any(w in ui.message.lower() for w in ('restart', 'press again', 'minute')), ui.message
assert q.STYLE_PATH == home / '.config/q2/uistyle'
assert 'Restart' not in q.SETTINGS[0][2] and 'restart' not in q.SETTINGS[0][2].lower()
# A fresh start reads the saved preference, and invalid/missing user files fall back to the legacy path, then quest.
ui.set_style('steam'); assert q.Panel().style == 'steam'
user = home / 'style-case/uistyle'; legacy = home / 'style-case/legacy'
q.save_style('quest', user); assert user.read_text() == 'quest\n' and not list(user.parent.glob('.*.tmp'))
legacy.write_text('steam\n'); assert q.read_style(user, legacy) == 'quest' and q.read_style(user.parent / 'missing', legacy) == 'steam'
user.write_text('bogus\n'); assert q.read_style(user, legacy) == 'steam'
legacy.write_text('bogus\n'); assert q.read_style(user, legacy) == 'quest'
bad_dir = home / 'style-dir'; bad_dir.mkdir(); assert q.read_style(bad_dir, legacy) == 'quest'
# Failed atomic replace leaves the previous preference intact and no temporary file behind.
user.write_text('steam\n'); real_replace = q.os.replace
def no_replace(a, b): raise OSError('disk full')
q.os.replace = no_replace
try:
    try: q.save_style('quest', user); assert False
    except OSError as e: assert 'disk full' in str(e)
finally: q.os.replace = real_replace
assert user.read_text() == 'steam\n' and not list(user.parent.glob('.*.tmp'))
# A write failure in the panel reports it and leaves the live style alone.
old_path = q.STYLE_PATH; bad_parent = home / 'not-a-directory'; bad_parent.write_text('x')
q.STYLE_PATH = bad_parent / 'uistyle'; ui.style = 'quest'
try:
    assert ui.set_style('steam') is False and ui.style == 'quest' and 'Could not save menu style' in ui.message
    assert not (q.runtime / 'q2-set').exists()
finally: q.STYLE_PATH = old_path
assert ui.set_style('not-a-style') is False and ui.style == 'quest'
ui.style = 'quest'; ui.activate('Display'); ui.asked.clear()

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

# ---- Live Menu style switching in the running panel overlays (mocked OpenVR table).
import panel as pv
class FakeSurface:
    def __init__(s, w, h): s.w, s.h = w, h; s.data = bytearray(w * h * 4)
    def get_width(s): return s.w
    def get_height(s): return s.h
    def get_stride(s): return s.w * 4
    def get_data(s): return s.data
    def flush(s): pass
class FakeVk:
    def __init__(s): s.inits = []; s.updates = []; s.error = 0
    def q2tex_init(s, slot, w, h, data):
        if slot in s.inits: return -3
        s.inits.append(slot); return s.error
    def q2tex_update(s, slot, ptr, stride):
        s.updates.append(slot); return s.error
class FakeOverlay(pv.Overlay):
    def __init__(s):
        s.main = pv.u(1); s.bar = None; s.vk = FakeVk(); s.slots = {}
        s.placed = 0; s.wide = .67; s.others = {}; s.looked = 0
        s.test_handle = None; s.steam = b'valve.steam.gamepadui.main'
        s.created = []; s.destroyed = []; s.shows = []; s.alpha_calls = []
        s.alpha = {}; s.vis = set(); s.placed_calls = 0
        s.next = 20
        s._by_key = {pv.key: 1, s.steam: 90, b'valve.steam.gamepadui.bar': 91, b'valve.steam.gamepadui.floatingfooter': 92}
        s._by_handle = {v: k for k, v in s._by_key.items()}
        s.alpha = {1: 1.0, 90: 1.0, 91: 1.0, 92: 1.0}; s.vis = {91, 92}
        s.raw = lambda *a: 0
        s.settex = lambda h, t: 0
    def _h(s, x): return getattr(x, 'value', x)
    def fn(s, index, ret, *types):
        def call(*args):
            if index == 0:
                k = args[0].encode() if isinstance(args[0], str) else args[0]
                h = s._by_key.get(k)
                if h is None: return 2
                pv.c.cast(args[1], pv.c.POINTER(pv.c.c_uint64))[0] = h; return 0
            if index == 1:
                k = args[0].encode() if isinstance(args[0], str) else args[0]
                if k in s._by_key: return 8
                h = s.next; s.next += 1
                s._by_key[k] = h; s._by_handle[h] = k; s.created.append(k); s.alpha[h] = 1.0
                pv.c.cast(args[2], pv.c.POINTER(pv.c.c_uint64))[0] = h; return 0
            if index == 3:
                h = s._h(args[0]); k = s._by_handle.pop(h, None)
                if k is None: return 2
                del s._by_key[k]; s.destroyed.append(k); s.alpha.pop(h, None); s.vis.discard(h); return 0
            if index == 11: return 0
            if index == 16:
                h = s._h(args[0]); v = float(args[1]); s.alpha[h] = v; s.alpha_calls.append((h, v)); return 0
            if index == 22: return 0
            if index == 43:
                h = s._h(args[0]); s.vis.add(h); s.shows.append(h); return 0
            if index == 44:
                h = s._h(args[0]); s.vis.discard(h); return 0
            if index == 45: return s._h(args[0]) in s.vis
            if index in (50, 52): return 0
            raise AssertionError(index)
        return call
    def place_bar(s): s.placed_calls += 1; return True
    def confirm(s): pass
    def show(s, name):
        name = name.encode() if isinstance(name, str) else name
        s.shows.append(name)
    def submit(s, handle, surf): pv.Overlay.submit(s, handle, FakeSurface(16, 16))
    def events(s, handle=None, height=None): return iter(())
    def dashboard(s): return True
    def selected(s, h): return False
    def handle(s, name): return pv.Overlay.handle(s, name)

# Both styles expose Menu style as a reachable UI target; switching resets stale focus and bar state.
q.save_style('quest', q.STYLE_PATH)
vui = q.Panel(); assert vui.style == 'quest'
api = FakeOverlay(); view = pv.PanelView(api, vui); view.start()
assert api.bar is not None and api._by_key[pv.BARKEY] == api.bar.value
assert api.created == [pv.BARKEY] and len(api._by_key) == 5
assert api.vk.inits == [1, 0] and api.vk.updates == [1, 0]
view.update(True, time.monotonic())
assert api.bar.value in api.vis
# stale pointer/bar focus must not carry into the other interface
vui.focus = 1; vui.bar[1] = 2; vui.shut = True
for tab in ('Quick', 'Display'):
    vui.activate(tab); vui.draw()
    assert any(t[4] == ('set', 'uistyle') for t in vui.targets), tab
# Live Quest -> Steam: destroy the Quest bar exactly once, restore Steam's bar, show Steam's dashboard,
# keep our panel overlay registered as the return tab and redraw it in Steam colours.
vui.activate(('set', 'uistyle'))
assert vui.style == 'steam' and vui.focus == -1 and vui.bar[1] == -1 and not vui.shut
assert view.switch(True, time.monotonic()) is True
assert not view.quest and api.bar is None and pv.BARKEY not in api._by_key
assert api.destroyed == [pv.BARKEY] and api.created == [pv.BARKEY]
assert api._by_key[pv.key] == 1 and api._by_key[api.steam] == 90
assert api.shows and api.shows[-1] == api.steam
assert api.alpha[1] == 1.0 and api.alpha[91] == 1.0 and api.alpha[92] == 1.0
assert 91 in api.vis and 92 in api.vis
assert len(api.vk.inits) == 2
# Steam mode still exposes our Steam-styled panel tab's Menu style target to return to Quest.
vui.draw(); assert any(t[4] == ('set', 'uistyle') for t in vui.targets)
vui.activate('Quick'); vui.draw(); assert any(t[4] == ('set', 'uistyle') for t in vui.targets)
x, y, w, h, _ = next(t for t in vui.targets if t[4] == ('set', 'uistyle')); vui.point(x + w / 2, y + h / 2, True)
assert vui.style == 'quest' and q.STYLE_PATH.read_text() == 'quest\n'
assert view.switch(True, time.monotonic()) is True
assert view.quest and api.bar is not None and api._by_key[pv.BARKEY] == api.bar.value
assert api.created == [pv.BARKEY, pv.BARKEY] and api.destroyed == [pv.BARKEY] and api._by_key[pv.key] == 1
assert api.shows[-1] == pv.key
assert api.alpha[91] == 0.0 and api.alpha[92] == 0.0 and 91 not in api.vis and 92 not in api.vis
assert len(api.vk.inits) == 2 and api.vk.updates.count(1) >= 2   # the bar's Vulkan slot is reused, not leaked
view.update(True, time.monotonic()); assert api.bar.value in api.vis
# Repeated bidirectional switches: one bar overlay at most, same main overlay, no extra Vulkan slots.
for target in ('steam', 'quest', 'steam', 'quest', 'steam', 'quest'):
    assert vui.set_style(target) is True
    assert view.switch(True, time.monotonic()) is True
    if target == 'quest': view.update(True, time.monotonic())
    assert sum(1 for k in api._by_key if k == pv.BARKEY) == (1 if target == 'quest' else 0)
    assert api._by_key[pv.key] == 1
    assert len(api.vk.inits) == 2
assert api.created.count(pv.BARKEY) == 1 + 1 + 3 and api.destroyed.count(pv.BARKEY) == 1 + 3
# Closing the Quest dashboard hides its bar without destroying it; reopening shows the same overlay.
view.update(False, time.monotonic()); assert api.bar.value not in api.vis and view.shown is False
view.update(True, time.monotonic()); assert api.bar.value in api.vis and view.shown is True
# A stale overlay left under our key is replaced, never duplicated.
stale = FakeOverlay(); stale._by_key[pv.BARKEY] = 77; stale._by_handle[77] = pv.BARKEY
stale.make_bar(); assert stale.destroyed == [pv.BARKEY] and len([k for k in stale._by_key if k == pv.BARKEY]) == 1
assert stale._by_key[pv.BARKEY] != 77 and stale.bar.value == stale._by_key[pv.BARKEY]
# Panel shutdown tears the Quest bar down too.
view.close(); assert api.bar is None and pv.BARKEY not in api._by_key
# Restart in Steam mode: no Quest bar exists yet, but the Steam-styled panel tab still reaches Menu style
# and creates the Quest UI live when selected.
q.save_style('steam', q.STYLE_PATH); sui = q.Panel(); assert sui.style == 'steam'
sapi = FakeOverlay(); sview = pv.PanelView(sapi, sui); sview.start()
assert sapi.bar is None and sapi.created == [] and sapi.vk.inits == [0]
sui.activate('Quick'); sui.draw(); x, y, w, h, _ = next(t for t in sui.targets if t[4] == ('set', 'uistyle'))
sui.point(x + w / 2, y + h / 2, True); assert sui.style == 'quest'
assert sview.switch(True, time.monotonic()) and sview.quest
assert sapi.created == [pv.BARKEY] and sapi._by_key[pv.BARKEY] == sapi.bar.value
assert sapi.alpha[91] == 0.0 and sapi.alpha[92] == 0.0 and 91 not in sapi.vis
assert len(sapi.vk.inits) == 2
# On a fresh guest, monotonic() can still be below 2 s when the live switch happens.  Routine tidy calls stay
# throttled, but the switch must explicitly discover and hide Steam's bars instead of skipping them because
# looked started at zero.
q.save_style('steam', q.STYLE_PATH)
clock = [0.25]; real_monotonic = time.monotonic
time.monotonic = lambda: clock[0]
try:
    cold_ui = q.Panel(); assert cold_ui.style == 'steam'
    cold = FakeOverlay(); cold.looked = 0; lookups = []
    cold.handle = lambda name: lookups.append(name) or pv.Overlay.handle(cold, name)
    cold.tidy()
    assert lookups == [] and cold.alpha[91] == 1.0 and cold.alpha[92] == 1.0
    coldview = pv.PanelView(cold, cold_ui); coldview.start()
    cold_ui.activate('Quick'); cold_ui.draw()
    x, y, w, h, _ = next(t for t in cold_ui.targets if t[4] == ('set', 'uistyle'))
    cold_ui.point(x + w / 2, y + h / 2, True); assert cold_ui.style == 'quest'
    assert coldview.switch(True, time.monotonic()) and coldview.quest
    assert len(lookups) == 2 and cold.looked == 0.25
    assert cold.alpha[91] == 0.0 and cold.alpha[92] == 0.0 and 91 not in cold.vis and 92 not in cold.vis
    cold.tidy(); assert len(lookups) == 2   # still throttled right after the forced refresh
    clock[0] = 2.3; cold.tidy(); assert len(lookups) == 4
finally:
    time.monotonic = real_monotonic
print('panel live style: ok')
