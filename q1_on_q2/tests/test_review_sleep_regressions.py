#!/usr/bin/env python3
"""Regression tests for the combined-review sleep, manifest, and blanking findings.

All tests execute offline against the real scripts embedded in the production init.  No device is contacted.
"""
import builtins
import errno
import importlib.machinery
import importlib.util
import io
import json
import os
import struct
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

Q1 = Path(__file__).resolve().parents[1]
REPO = Q1.parent
sys.path.insert(0, str(Q1))
import package_boot_a as pba
import package_boot_a_power as pbap

TMP_BASE = Q1 / 'tests/.test_tmp'
TMP_BASE.mkdir(parents=True, exist_ok=True)
INIT_TEXT = (REPO / 'final_prod_210_20261225_152712/init').read_text(encoding='utf-8')


def heredoc(text, tag):
    t0 = text.index("<<'%s'\n" % tag)
    line_end = text.index('\n', t0)
    t1 = text.index('\n%s\n' % tag, line_end)
    return text[line_end + 1:t1] + '\n'


Q2BUTTONS_SRC = heredoc(INIT_TEXT, 'Q2BUTTONS')
Q2KMS_SRC = heredoc(INIT_TEXT, 'Q2KMS_EOF')
Q2SLEEP_SRC = (REPO / 'image/src/prof/q2sleep').read_text(encoding='utf-8')   # merge_main_init puts it in every image


def load_q2sleep():
    """Load the real q2sleep with tiny Windows compatibility stubs, then remove its temp file."""
    saved = {k: sys.modules.get(k) for k in ('fcntl', 'pwd')}
    fcntl = types.ModuleType('fcntl')
    fcntl.LOCK_SH, fcntl.LOCK_EX, fcntl.LOCK_NB, fcntl.LOCK_UN = 1, 2, 4, 8
    fcntl.flock = lambda *a: 0
    fcntl.ioctl = lambda *a, **k: 0
    pwd = types.ModuleType('pwd')
    pwd.getpwnam = lambda name: types.SimpleNamespace(pw_uid=1000, pw_dir='/home/steamos')
    sys.modules['fcntl'] = fcntl
    sys.modules['pwd'] = pwd
    try:
        with tempfile.TemporaryDirectory(dir=TMP_BASE) as td:
            path = Path(td) / 'q2sleep'
            path.write_text(Q2SLEEP_SRC, encoding='utf-8', newline='\n')
            name = 'q2sleep_review_regressions'
            loader = importlib.machinery.SourceFileLoader(name, str(path))
            spec = importlib.util.spec_from_loader(name, loader)
            mod = importlib.util.module_from_spec(spec)
            loader.exec_module(mod)
            return mod
    finally:
        for key, value in saved.items():
            if value is None:
                sys.modules.pop(key, None)
            else:
                sys.modules[key] = value


QS = load_q2sleep()


class StopButtons(BaseException):
    pass


def run_buttons(src, script_events):
    """Run real q2buttons with scripted input, time, and live/dead q2sleep PID markers.

    Each event is (advance_seconds, input_events, ignore_pid, ignore_pid_is_live).
    input_events are (type, code, value), using Linux input_event fields.
    """
    import select as real_select
    import subprocess as real_subprocess
    import time as real_time

    calls_run, calls_popen, kernel_off = [], [], []
    fake_os = types.ModuleType('os')
    for attr in dir(os):
        if not attr.startswith('__'):
            setattr(fake_os, attr, getattr(os, attr))
    fake_os.path = types.ModuleType('posixpath')
    fake_os.path.exists = lambda p: p == '/usr/bin/steam'
    if not hasattr(fake_os, 'O_NONBLOCK'):
        fake_os.O_NONBLOCK = 0x800
    if not hasattr(fake_os, 'O_CLOEXEC'):
        fake_os.O_CLOEXEC = 0x80000
    fake_os.open = lambda path, flags: 555
    fake_os.close = lambda fd: None
    fake_os.unlink = lambda p: None
    fake_os.makedirs = fake_os.chmod = lambda *a, **k: None
    fake_os.environ = {}
    state_ev = {'buf': b''}

    def consume_read(fd, n):
        data = state_ev['buf']
        state_ev['buf'] = b''
        return data

    fake_os.read = consume_read
    cur_t = {'t': 100000.0, 'frozen': 0.0}
    fake_time = types.ModuleType('time')
    fake_time.time = lambda: cur_t['t'] + cur_t['frozen']
    fake_time.monotonic = lambda: cur_t['t']
    fake_time.CLOCK_BOOTTIME = 7
    fake_time.clock_gettime = lambda clock: cur_t['t'] + cur_t['frozen']
    fake_time.sleep = lambda seconds: cur_t.__setitem__('t', cur_t['t'] + seconds)
    fake_time.strftime = lambda fmt: '12:00:00'
    ignore = {'pid': None, 'live': False}

    steps = []
    for advance, events, pid, live in script_events:
        raw = b''.join(struct.pack('llHHi', 0, 0, typ, code, val) for typ, code, val in events)
        steps.append((advance, raw, pid, live))
    index = {'i': 0}
    fake_select = types.ModuleType('select')

    def select_fn(rfds, w, x, timeout):
        i = index['i']
        if i >= len(steps):
            raise StopButtons()
        index['i'] += 1
        advance, raw, pid, live = steps[i]
        ignore['pid'], ignore['live'] = pid, live
        cur_t['frozen' if advance >= 60 else 't'] += advance   # a minute and more = suspended, monotonic stands still
        state_ev['buf'] = raw
        return ([555], [], []) if raw else ([], [], [])

    fake_select.select = select_fn

    class Result:
        returncode = 0
        stderr = ''
        stdout = ''

    fake_sub = types.ModuleType('subprocess')
    fake_sub.run = lambda args, **k: (calls_run.append(list(args)) or Result())
    fake_sub.Popen = lambda args, **k: (calls_popen.append(list(args)) or Result())
    fake_sub.DEVNULL = -3
    fake_sub.STDOUT = -2
    fake_pwd = types.ModuleType('pwd')
    fake_pwd.getpwnam = lambda name: types.SimpleNamespace(pw_uid=1000, pw_dir='/home/steamos')
    fake_glob = types.ModuleType('glob')
    fake_glob.glob = lambda p: []
    # threads run on the spot (all but the endless log writer); reboot(2) ends the run
    import threading as real_threading
    fake_threading = types.ModuleType('threading')
    fake_threading.__dict__.update({k: v for k, v in vars(real_threading).items() if not k.startswith('__')})
    fake_threading.Thread = lambda target, args=(), daemon=None: types.SimpleNamespace(
        start=lambda: None if target.__name__ == 'logger' else target(*args))

    def reboot(cmd):
        kernel_off.append(cmd)
        raise StopButtons()
    fake_ctypes = types.ModuleType('ctypes')
    fake_ctypes.CDLL = lambda name: types.SimpleNamespace(mlockall=lambda flags: 0, reboot=reboot)

    saved = {k: sys.modules.get(k) for k in ('os', 'select', 'subprocess', 'time', 'pwd', 'glob', 'threading', 'ctypes')}
    sys.modules.update({'os': fake_os, 'select': fake_select, 'subprocess': fake_sub,
                        'time': fake_time, 'pwd': fake_pwd, 'glob': fake_glob,
                        'threading': fake_threading, 'ctypes': fake_ctypes})

    def fake_open(file, mode='r', *args, **kwargs):
        name = str(file)
        if name == '/proc/bus/input/devices':
            return io.StringIO('N: Name="qpnp_pon"\nH: Handlers=event0 \n')
        if name == '/run/q2sleep/ignore':
            if ignore['pid'] is None:
                raise OSError(errno.ENOENT, 'no ignore marker')
            return io.StringIO('%d\n' % ignore['pid'])
        if name == '/proc/%s/cmdline' % ignore['pid']:
            if not ignore['live']:
                raise OSError(errno.ENOENT, 'dead q2sleep pid')
            return io.BytesIO(b'/usr/bin/python3\0/usr/bin/q2sleep\0deep\0')
        if name.startswith('/var/log/'):
            return io.StringIO()
        raise OSError(errno.EACCES, 'blocked', name)

    try:
        with mock.patch.object(builtins, 'open', fake_open):
            exec(compile(src, 'q2buttons', 'exec'), {'__name__': '__main__'})
    except StopButtons:
        pass
    finally:
        for key, value in saved.items():
            if value is not None:
                sys.modules[key] = value
            else:
                sys.modules.pop(key, None)
    return calls_run, calls_popen, kernel_off


# image/src's button script, as every image but package_boot_a.py's has it (that one keeps the production init's)
OUR_BUTTONS = (REPO / 'image/src/prof/q2buttons').read_text(encoding='utf-8')
PRESS, RELEASE = [(1, 116, 1)], [(1, 116, 0)]


class TestButtonPidIgnore(unittest.TestCase):
    def steam(self, runs):
        return ['sleep' if args[:2] == ['systemctl', 'suspend'] else args[-1] for args in runs
                if args[-1].startswith('steam://') or args[:2] == ['systemctl', 'suspend']]

    def test_pre_sleep_press_and_long_frozen_suspend_never_power_off(self):
        # The press starts before the marker, then 180 s frozen in systemd-sleep: no timer may fire on waking.
        events = [(0.0, PRESS, None, False), (0.2, [], 4242, True), (180.0, [(0, 0, 0)], 4242, True), (9.5, [], 4242, True)]
        runs, pops, off = run_buttons(OUR_BUTTONS, events)
        self.assertEqual((self.steam(runs), off), ([], []))

    def test_wake_press_does_nothing_else(self):
        events = [(0.0, PRESS, 4242, True), (0.3, RELEASE, 4242, True), (1.0, PRESS, 4242, True), (1.0, [], None, False),
                  (2.0, RELEASE, None, False), (1.0, [], None, False)]
        runs, pops, off = run_buttons(OUR_BUTTONS, events)
        self.assertEqual((self.steam(runs), pops, off), ([], [], []))

    def test_forced_power_off_still_works_in_standby(self):
        events = [(0.0, PRESS, 4242, True), (7.8, [], 4242, True), (0.4, [], 4242, True), (0.8, [], 4242, True), (0.2, [], 4242, True)]
        self.assertEqual(run_buttons(OUR_BUTTONS, events)[2], [0x4321FEDC])
        self.assertEqual(run_buttons(OUR_BUTTONS, events[:2])[2], [])

    def test_dead_pid_is_not_trusted_negative_control(self):
        # A stale marker whose process is gone: the button works as always.
        tap = [(0.0, PRESS, 4242, False), (0.3, RELEASE, 4242, False), (0.1, [], 4242, False)]
        self.assertEqual(self.steam(run_buttons(OUR_BUTTONS, tap)[0]), ['sleep'])
        hold = [(0.0, PRESS, 4242, False), (2.2, [], 4242, False), (0.1, [], 4242, False)]
        self.assertEqual(self.steam(run_buttons(OUR_BUTTONS, hold)[0]), ['steam://longpowerpress'])

    def test_ignore_clears_preexisting_volume_combo_timer(self):
        both = [(1, 115, 1), (1, 114, 1)]
        for src in (Q2BUTTONS_SRC, OUR_BUTTONS):
            for live in (True, False):
                runs, pops, _ = run_buttons(src, [(0.0, both, None, False), (0.1, [], 4242, live), (3.0, [], 4242, live), (0.1, [], 4242, live)])
                pc = any('q2usbpc' in ' '.join(args) for args in runs + pops)
                self.assertEqual(pc, not live, (runs, pops))


class TestSignals(unittest.TestCase):
    def test_only_the_first_signal_interrupts_and_never_the_restore(self):
        with tempfile.TemporaryDirectory(dir=TMP_BASE) as td:
            for state, raises in (('standby', True), ('standby-restore', False), ('deep-restore', False)):
                s = QS.SleepSession.__new__(QS.SleepSession)
                s.stop_requested, s.state, s._old_sig, got = False, state, {}, {}
                with mock.patch.object(QS, 'signal', types.SimpleNamespace(SIGTERM=15, SIGINT=2, SIGHUP=1, signal=lambda n, h: got.update({n: h}))):
                    s.install_signals()
                if raises:
                    self.assertRaises(QS.SleepInterrupted, got[15], 15, None)
                got[15](15, None)


class TestRealTtyHsScan(unittest.TestCase):
    def make_session(self, td, flag=False):
        session = QS.SleepSession(root=str(td), run_cmd=lambda *a, **k: (0, '', ''),
                                  sleep_fn=lambda seconds: None, mono_fn=lambda: 1000.0)
        session.flag_on = lambda name: flag and name == 'sleepbt_off'
        return session

    def proc_mocks(self, td, state):
        proc = os.path.normpath(str(Path(td) / 'proc'))
        fd = os.path.normpath(os.path.join(proc, '4321', 'fd'))

        def listdir(path):
            normalized = os.path.normpath(str(path))
            if normalized == proc:
                return ['4321']
            if normalized == fd:
                return ['7']
            raise OSError(errno.ENOENT, str(path))

        def readlink(path):
            if os.path.normpath(str(path)) == os.path.normpath(os.path.join(fd, '7')):
                return state['target']
            raise OSError(errno.ENOENT, str(path))

        return mock.patch('os.listdir', side_effect=listdir), mock.patch('os.readlink', side_effect=readlink)

    def test_real_holder_triggers_default_refusal(self):
        with tempfile.TemporaryDirectory(dir=TMP_BASE) as td:
            session = self.make_session(td, flag=False)
            state = {'target': '/dev/ttyHS0'}
            p1, p2 = self.proc_mocks(td, state)
            with p1, p2, mock.patch('os.kill') as kill:
                with self.assertRaises(QS.PreflightError):
                    session.handle_bt_preflight()
                kill.assert_not_called()

    def test_sleepbt_off_real_holder_is_detached(self):
        with tempfile.TemporaryDirectory(dir=TMP_BASE) as td:
            session = self.make_session(td, flag=True)
            state = {'target': '/dev/ttyHS0'}
            p1, p2 = self.proc_mocks(td, state)

            def terminate(pid, sig):
                state['target'] = '/dev/null'

            with p1, p2, mock.patch('os.kill', side_effect=terminate) as kill:
                self.assertTrue(session.handle_bt_preflight())
                kill.assert_called_once()
            self.assertEqual(session.ttyhs_holders(), [])


class TestSinglePlaneBlankRefusal(unittest.TestCase):
    def test_blank_refuses_before_atomic_without_split(self):
        start = Q2KMS_SRC.index('    def blank_panel():')
        end = Q2KMS_SRC.index('    def unblank_panel():', start)
        function_src = Q2KMS_SRC[start:end]
        wrapper = (
            'def make_blank():\n'
            '    blanked = False\n'
            '    pending = queued = onscreen = hz_req = vr = vcl = None\n'
            '    split = False\n'
            + function_src +
            '    return blank_panel, (lambda: blanked)\n'
        )
        calls = []
        namespace = {
            'pls': {}, 'fd': None, 'P': lambda *a: None, 'save': lambda: None,
            'atomic': lambda *a: calls.append(a),
        }
        exec(compile(wrapper, 'q2kms_blank_regression', 'exec'), namespace)
        blank, get_blanked = namespace['make_blank']()
        self.assertEqual(blank(), 'ERR blank unsupported (no split planes)')
        self.assertFalse(get_blanked())
        self.assertEqual(calls, [])


class TestVrEndBlankGuard(unittest.TestCase):
    def run_vr_end(self, initially_blanked):
        start = Q2KMS_SRC.index('    def vr_end(why):')
        end = Q2KMS_SRC.index('    def flip(k):', start)
        function_src = Q2KMS_SRC[start:end]
        wrapper = (
            'def make_vr_end(blank_initial):\n'
            '    vcl = None\n'
            '    pending = queued = onscreen = None\n'
            "    vbuf = b''\n"
            "    vr = {'pair': (2, 3), 'first': False}\n"
            '    blanked = blank_initial\n'
            + function_src +
            '    return vr_end, (lambda: (vcl, vr, blanked))\n'
        )
        calls, logs = [], []
        namespace = {
            'fd': None, 'split': (0, 1), 'fb': 99, 'W': 1920, 'H': 3664,
            'pair_req': lambda *a: {'desktop': True}, 'off_req': lambda *a, **k: {},
            'atomic': lambda *a: calls.append(a), 'P': lambda msg: logs.append(msg),
            'save': lambda: None,
        }
        exec(compile(wrapper, 'q2kms_vr_end_regression', 'exec'), namespace)
        end_vr, get_state = namespace['make_vr_end'](initially_blanked)
        end_vr('test disconnect')
        return calls, logs, get_state()

    def test_disconnect_during_standby_never_reenables_planes(self):
        calls, logs, state = self.run_vr_end(True)
        self.assertEqual(calls, [])
        self.assertTrue(state[2])
        self.assertIsNone(state[1])
        self.assertIn('standby blank preserved', logs[-1])

    def test_normal_disconnect_restores_desktop_negative_control(self):
        calls, logs, state = self.run_vr_end(False)
        self.assertEqual(len(calls), 1)
        self.assertFalse(state[2])
        self.assertIn('desktop shown again', logs[-1])


class TestManifestSourcePin(unittest.TestCase):
    def test_prebuilt_and_source_hashes_are_separate(self):
        manifest = json.loads((REPO / 'final_prod_210_20261225_152712/BUILD_MANIFEST.json').read_text())
        import hashlib
        init_sha = hashlib.sha256((REPO / 'final_prod_210_20261225_152712/init').read_bytes()).hexdigest()
        self.assertEqual(manifest['source_init_sha256'], init_sha)
        self.assertEqual(manifest['puts']['init'], 'c6e8415130bee69ff9469c28d513686b2145b4cd8d2c0e10d1480b8a7a677ca1')
        self.assertEqual(manifest['boot_img_sha256'], '7fbdc74f9939c635e468a99c2a04646a5c1ec5af28d7320bbe6a10638d8ad938')


if __name__ == '__main__':
    unittest.main(verbosity=2)
