#!/usr/bin/env python3
"""Isolated Linux regressions for camera.py capture interruptions.

Uses temp dirs, a fake AF_UNIX capture server and tiny fake encoders. No
services, ADB, hardware or network. Optional last check uses a locally
installed ffmpeg (including a Windows ffmpeg.exe through WSL interop).
"""
import json, os, re, shutil, signal, socket, struct, subprocess, sys, tempfile, threading, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
BASE = Path(tempfile.mkdtemp(prefix='q2cam-tests-', dir='/tmp'))
IMPORT_HOME = BASE / 'home-import'
IMPORT_HOME.mkdir()
os.environ['HOME'] = str(IMPORT_HOME)
sys.path.insert(0, str(ROOT / 'q2apps'))
import capture_bindings as cb
import camera

FAKE_ENCODER = r'''#!/usr/bin/env python3
import os, signal, sys, time
mode = os.environ.get('Q2_FAKE_MODE', 'normal')
out = sys.argv[-1]
marker_dir = os.environ.get('Q2_FAKE_DIR')
def touch(name):
    if marker_dir:
        with open(os.path.join(marker_dir, name), 'w') as f:
            f.write(str(os.getpid()))
def frame_bytes():
    return int(os.environ.get('Q2_FRAME_BYTES', '1') or 1)
if mode == 'normal':
    data = sys.stdin.buffer.read()
    fb = frame_bytes()
    with open(out, 'wb') as f:
        f.write(b'Q2CLIP\n')
        f.write(('bytes=%d frames=%d\n' % (len(data), len(data) // fb)).encode())
        f.write(('args=%s\n' % ' '.join(sys.argv[1:-1])).encode())
        f.write(data)
        f.write(b'\nEND\n')
    touch('normal_done')
elif mode == 'slow':
    data = sys.stdin.buffer.read()
    touch('closing_started')
    with open(out, 'wb') as f:
        f.write(b'UNFINALIZED')
    rel = os.environ.get('Q2_FAKE_RELEASE')
    deadline = time.time() + float(os.environ.get('Q2_FAKE_RELEASE_TIMEOUT', '10'))
    while not (rel and os.path.exists(rel)) and time.time() < deadline:
        time.sleep(0.01)
    fb = frame_bytes()
    with open(out, 'wb') as f:
        f.write(b'Q2CLIP\n')
        f.write(('bytes=%d frames=%d\n' % (len(data), len(data) // fb)).encode())
        f.write(b'END\n')
    touch('slow_done')
elif mode == 'fail':
    with open(out, 'wb') as f:
        f.write(b'JUNK-NOT-FINALIZED')
    touch('fail_ready')
    sys.exit(int(os.environ.get('Q2_FAKE_RC', '1')))
elif mode == 'hung':
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    with open(out, 'wb') as f:
        f.write(b'JUNK-HUNG')
    touch('hung_started')
    while True:
        time.sleep(0.5)
elif mode == 'early0':
    n = int(os.environ.get('Q2_EARLY_BYTES', '1'))
    data = b''
    while len(data) < n:
        chunk = os.read(0, n - len(data))
        if not chunk:
            break
        data += chunk
    with open(out, 'wb') as f:
        f.write(b'Q2CLIP\n')
        f.write(('bytes=%d frames=1\n' % len(data)).encode())
        f.write(b'END\n')
    touch('early0_done')
    sys.exit(0)
else:
    sys.exit(4)
'''

WORKER = r'''
import json, os, sys
from pathlib import Path
repo, cfg_path = sys.argv[1], sys.argv[2]
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(repo) / 'q2apps'))
import camera
cfg = json.loads(Path(cfg_path).read_text())
root = Path(cfg['root'])
camera.RUN = root / 'run'
camera.PHOTO = root / 'Pictures' / 'Quest'
camera.VIDEO = root / 'Videos' / 'Quest'
camera.STOP = root / 'run' / 'q2-stop'
camera.LOCK = root / 'run' / 'q2-record'
camera.CAPTURE_SOCKET = cfg['socket']
camera.FFMPEG = cfg['ffmpeg']
for key, value in cfg.get('timeouts', {}).items():
    setattr(camera, key, value)
log = cfg['notify_log']
def notify(text):
    fd = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    try:
        os.write(fd, (text + '\n').encode('utf-8'))
    finally:
        os.close(fd)
camera.notify = notify
try:
    camera.capture(bool(cfg.get('video', True)))
except BaseException as exc:
    notify('ERROR %s: %s' % (type(exc).__name__, exc))
    sys.exit(3)
'''

ENV_KEYS = ('Q2_FAKE_MODE', 'Q2_FAKE_DIR', 'Q2_FRAME_BYTES', 'Q2_FAKE_RELEASE',
            'Q2_FAKE_RELEASE_TIMEOUT', 'Q2_FAKE_RC', 'Q2_EARLY_BYTES')
ATTR_KEYS = ('PHOTO', 'VIDEO', 'RUN', 'STOP', 'LOCK', 'CAPTURE_SOCKET', 'FFMPEG',
             'notify', 'WRITE_TIMEOUT', 'REAP_TIMEOUT', 'TERM_TIMEOUT',
             'SOCKET_TIMEOUT', 'POLL', 'MAX_RECORD', 'MIN_FREE')


def wait_for(pred, timeout=3.0, what='condition'):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.01)
    raise AssertionError('timed out waiting for ' + what)


def body_for(size):
    return (bytes(range(256)) * (size // 256 + 1))[:size]


class CaptureServer(threading.Thread):
    def __init__(self, path, w=16, h=16, max_frames=None, after=None, partial=37):
        super().__init__(daemon=True)
        self.path = str(path)
        self.w, self.h = w, h
        self.p = w * 4
        self.body = body_for(self.p * h)
        self.max_frames = max_frames
        self.after = after
        self.partial = min(partial, len(self.body) - 1) if self.body else 0
        self.requests = []
        self.frames_sent = 0
        self.stalled = threading.Event()
        self.release = threading.Event()
        self._stop = threading.Event()
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(self.path)
        self.sock.listen(4)
        self.sock.settimeout(0.05)
        self.start()

    def run(self):
        try:
            while not self._stop.is_set():
                try:
                    conn, _ = self.sock.accept()
                except socket.timeout:
                    continue
                except OSError:
                    break
                try:
                    self.serve(conn)
                except OSError:
                    pass
                finally:
                    try:
                        conn.close()
                    except OSError:
                        pass
        finally:
            self.close_socket()

    def serve(self, conn):
        conn.settimeout(0.25)
        sent_here = 0
        while not self._stop.is_set():
            try:
                req = conn.recv(1)
            except socket.timeout:
                continue
            if not req:
                return
            self.requests.append(req)
            if self.max_frames is not None and sent_here >= self.max_frames:
                if self.after == 'size_change':
                    w, h = self.w + 4, self.h
                    p = w * 4
                    conn.sendall(struct.pack('<III', w, h, p) + body_for(p * h))
                    sent_here += 1
                    self.frames_sent += 1
                    continue
                if self.after in ('midframe_close', 'midframe_stall'):
                    header = struct.pack('<III', self.w, self.h, self.p)
                    conn.sendall(header + self.body[:self.partial])
                    if self.after == 'midframe_stall':
                        self.stalled.set()
                        self.release.wait(5.0)
                    return
                return
            conn.sendall(struct.pack('<III', self.w, self.h, self.p) + self.body)
            sent_here += 1
            self.frames_sent += 1

    def close_socket(self):
        try:
            self.sock.close()
        except OSError:
            pass

    def close(self):
        self._stop.set()
        self.release.set()
        self.close_socket()
        self.join(timeout=2.0)


class Sandbox:
    def __init__(self, name):
        self.root = Path(tempfile.mkdtemp(prefix='q2cam-%s-' % name, dir=str(BASE)))
        self.run = self.root / 'run'
        self.run.mkdir()
        self.photo = self.root / 'Pictures' / 'Quest'
        self.video = self.root / 'Videos' / 'Quest'
        self.photo.mkdir(parents=True)
        self.video.mkdir(parents=True)
        self.markers = self.root / 'markers'
        self.markers.mkdir()
        self.sock = str(self.run / 'cap.sock')
        self.stop = self.run / 'q2-stop'
        self.lock = self.run / 'q2-record'
        self.notify_log = self.root / 'notify.log'
        self.notifications = []
        self.server = None
        self.children = []
        self.encoder = self.root / 'fake_encoder.py'
        self.encoder.write_text(FAKE_ENCODER)
        self.encoder.chmod(0o755)
        self.worker = self.root / 'worker.py'
        self.worker.write_text(WORKER)
        self.cfg_path = self.root / 'cfg.json'
        self._attrs = {}
        self._env = {}

    def __enter__(self):
        for key in ATTR_KEYS:
            self._attrs[key] = getattr(camera, key)
        for key in ENV_KEYS:
            self._env[key] = os.environ.get(key)
        camera.RUN = self.run
        camera.PHOTO = self.photo
        camera.VIDEO = self.video
        camera.STOP = self.stop
        camera.LOCK = self.lock
        camera.CAPTURE_SOCKET = self.sock
        camera.FFMPEG = str(self.encoder)
        camera.notify = self.notifications.append
        os.environ['Q2_FAKE_DIR'] = str(self.markers)
        return self

    def __exit__(self, *exc):
        if self.server is not None:
            self.server.close()
        for proc in self.children:
            if proc.poll() is None:
                proc.kill()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    pass
        for key, value in self._attrs.items():
            setattr(camera, key, value)
        for key, value in self._env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(self.root, ignore_errors=True)
        return False

    def env(self, **values):
        os.environ.update({k: str(v) for k, v in values.items()})

    def times(self, **values):
        for key, value in values.items():
            setattr(camera, key, value)

    def start_server(self, name='cap', **kwargs):
        path = self.run / (name + '.sock')
        camera.CAPTURE_SOCKET = str(path)
        self.server = CaptureServer(path, **kwargs)
        return self.server

    def config(self, **timeouts):
        cfg = {
            'root': str(self.root),
            'socket': str(self.run / 'cap.sock'),
            'ffmpeg': str(self.encoder),
            'notify_log': str(self.notify_log),
            'timeouts': timeouts,
            'video': True,
        }
        self.cfg_path.write_text(json.dumps(cfg))
        return cfg

    def spawn_worker(self, cfg_path=None):
        proc = subprocess.Popen(
            [sys.executable, str(self.worker), str(ROOT), str(cfg_path or self.cfg_path)],
            env=os.environ.copy(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.children.append(proc)
        return proc

    def log_lines(self):
        try:
            return self.notify_log.read_text().splitlines()
        except FileNotFoundError:
            return []


def capture_in_thread(video=True):
    result = {}

    def run():
        try:
            camera.capture(video)
            result['exc'] = None
        except BaseException as exc:
            result['exc'] = exc

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, result


def assert_lock_free(sb):
    with camera.LOCK.open('a') as f:
        try:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(f, fcntl.LOCK_UN)
        except BlockingIOError:
            raise AssertionError('q2-record lock still held')


def pid_gone(pid):
    try:
        return not Path('/proc/%d' % pid).exists()
    except OSError:
        return True


def marker_pid(sb, name):
    return int((sb.markers / name).read_text())


def parse_clip(path):
    raw = path.read_bytes()
    assert raw.startswith(b'Q2CLIP\n'), raw[:80]
    assert raw.endswith(b'\nEND\n'), raw[-80:]
    head = raw[:600].decode('latin1')
    fields = {key: int(value) for key, value in re.findall(r'(bytes|frames)=(\d+)', head)}
    assert 'bytes' in fields and 'frames' in fields, head
    return fields, raw


def test_normal_video_and_photo():
    with Sandbox('normal') as sb:
        sb.env(Q2_FAKE_MODE='normal', Q2_FRAME_BYTES=8 * 8 * 4)
        server = sb.start_server(w=8, h=8)
        thread, result = capture_in_thread(True)
        wait_for(lambda: any(x.startswith('Recording |') for x in sb.notifications), what='recording notice')
        wait_for(lambda: server.frames_sent >= 3, what='video frames')
        sb.stop.touch()
        thread.join(3.0)
        assert not thread.is_alive() and result['exc'] is None, result
        saved = [x for x in sb.notifications if x.startswith('Saved ')]
        assert len(saved) == 1 and saved[0].startswith('Saved Quest-') and saved[0].endswith('.mp4'), saved
        out = sb.video / saved[0].split(' ', 1)[1]
        fields, raw = parse_clip(out)
        assert fields['frames'] >= 2 and fields['bytes'] == fields['frames'] * 256, fields
        assert b'-use_wallclock_as_timestamps 1' in raw and b'-framerate 15' in raw, raw[:600]
        assert b'-movflags +frag_keyframe+empty_moov' in raw and b'fps=15' in raw, raw[:600]
        assert all(req == b'V' for req in server.requests), server.requests
        assert_lock_free(sb)
        assert not camera.active()

        sb.notifications.clear()
        before_requests = len(server.requests)
        camera.capture(False)
        assert any(x.startswith('Saved Quest-') and x.endswith('.png') for x in sb.notifications), sb.notifications
        png = next(sb.photo.glob('Quest-*.png'))
        pf, praw = parse_clip(png)
        assert b'-frames:v 1' in praw and b'transpose=clock,format=rgb24' in praw, praw[:600]
        assert b'libx264' not in praw, praw[:600]
        assert server.requests[before_requests:] == [b'F'], server.requests[before_requests:]
        assert_lock_free(sb)
    print('normal video/photo: ok')


def test_capture_drop_partial_notice():
    for mode, expected in (('drop', 'Capture server disconnected'),
                           ('midframe_close', 'Capture server disconnected'),
                           ('size_change', 'frame size changed')):
        with Sandbox('drop-' + mode) as sb:
            sb.env(Q2_FAKE_MODE='normal', Q2_FRAME_BYTES=16 * 16 * 4)
            other = sb.video / 'Quest-earlier.mp4'
            other.write_bytes(b'OTHER-RECORDING')
            server = sb.start_server(w=16, h=16, max_frames=2, after=mode, partial=37)
            camera.capture(True)
            partial = [x for x in sb.notifications if x.startswith('Saved partial')]
            assert len(partial) == 1, sb.notifications
            msg = partial[0]
            assert msg.startswith('Saved partial Quest-'), msg
            assert expected in msg, msg
            name = msg.split()[2]
            out = sb.video / name
            fields, _ = parse_clip(out)
            assert fields['frames'] == 2 and fields['bytes'] == 2 * 16 * 16 * 4, fields
            assert len(server.requests) == 3, server.requests
            assert other.read_bytes() == b'OTHER-RECORDING'
            assert sorted(p.name for p in sb.video.glob('*.mp4')) == sorted(['Quest-earlier.mp4', name])
            assert_lock_free(sb)
        print('capture drop (%s): ok' % mode)


def test_delayed_frame_stop_and_socket_timeout():
    with Sandbox('delayed') as sb:
        frame_bytes = 32 * 32 * 4
        sb.env(Q2_FAKE_MODE='normal', Q2_FRAME_BYTES=frame_bytes)
        server = sb.start_server(w=32, h=32, max_frames=3, after='midframe_stall', partial=50)
        thread, result = capture_in_thread(True)
        assert server.stalled.wait(3.0), 'server never stalled midframe'
        wait_for(lambda: any(x.startswith('Recording |') for x in sb.notifications), what='recording notice')
        assert thread.is_alive()
        t0 = time.monotonic()
        sb.stop.touch()
        thread.join(3.0)
        elapsed = time.monotonic() - t0
        assert not thread.is_alive(), 'capture did not stop on a delayed frame'
        assert result['exc'] is None, result
        assert elapsed < 1.5, elapsed
        assert sb.notifications[-1].startswith('Saved Quest-'), sb.notifications
        out = sb.video / sb.notifications[-1].split(' ', 1)[1]
        fields, _ = parse_clip(out)
        assert fields['frames'] == 3 and fields['bytes'] == 3 * frame_bytes, fields
        assert_lock_free(sb)
        server.release.set()
    print('delayed frame prompt stop: ok')

    with Sandbox('socktimeout') as sb:
        frame_bytes = 16 * 16 * 4
        sb.env(Q2_FAKE_MODE='normal', Q2_FRAME_BYTES=frame_bytes)
        sb.times(SOCKET_TIMEOUT=0.2, POLL=0.02)
        sb.start_server(w=16, h=16, max_frames=2, after='midframe_stall', partial=30)
        t0 = time.monotonic()
        camera.capture(True)
        elapsed = time.monotonic() - t0
        assert elapsed < 1.5, elapsed
        partial = [x for x in sb.notifications if x.startswith('Saved partial')]
        assert len(partial) == 1 and partial[0].startswith('Saved partial Quest-'), sb.notifications
        assert 'timed out' in partial[0], sb.notifications
        out = sb.video / partial[0].split()[2]
        fields, _ = parse_clip(out)
        assert fields['frames'] == 2, fields
        assert_lock_free(sb)
    print('socket timeout partial: ok')


def test_hung_encoder_stop_and_write_timeout():
    with Sandbox('hungstop') as sb:
        frame_bytes = 512 * 64 * 4
        sb.env(Q2_FAKE_MODE='hung', Q2_FRAME_BYTES=frame_bytes)
        sb.times(WRITE_TIMEOUT=5.0, REAP_TIMEOUT=0.35, TERM_TIMEOUT=0.15, POLL=0.02)
        keep = sb.video / 'Quest-keep.mp4'
        keep.write_bytes(b'KEEP-ME')
        sb.start_server(w=512, h=64)
        thread, result = capture_in_thread(True)
        wait_for(lambda: any(x.startswith('Recording |') for x in sb.notifications), what='recording notice')
        wait_for(lambda: (sb.markers / 'hung_started').exists(), what='hung encoder start')
        time.sleep(0.05)
        assert thread.is_alive(), 'hung encoder test did not block'
        pid = marker_pid(sb, 'hung_started')
        t0 = time.monotonic()
        sb.stop.touch()
        thread.join(3.0)
        elapsed = time.monotonic() - t0
        assert not thread.is_alive(), 'hung encoder held q2-record after STOP'
        assert elapsed < 2.0, elapsed
        assert isinstance(result['exc'], RuntimeError) and 'Encoder failed' in str(result['exc']), result
        assert keep.read_bytes() == b'KEEP-ME'
        assert [p.name for p in sb.video.iterdir()] == ['Quest-keep.mp4']
        assert pid_gone(pid), 'hung encoder was not reaped'
        assert_lock_free(sb)
        assert not camera.active()
    print('hung encoder STOP releases lock: ok')

    with Sandbox('writetimeout') as sb:
        frame_bytes = 512 * 64 * 4
        sb.env(Q2_FAKE_MODE='hung', Q2_FRAME_BYTES=frame_bytes)
        sb.times(WRITE_TIMEOUT=0.2, REAP_TIMEOUT=0.2, TERM_TIMEOUT=0.1, POLL=0.02)
        keep = sb.video / 'Quest-keep.mp4'
        keep.write_bytes(b'KEEP-ME')
        sb.start_server(w=512, h=64)
        t0 = time.monotonic()
        thread, result = capture_in_thread(True)
        thread.join(3.0)
        elapsed = time.monotonic() - t0
        assert not thread.is_alive(), 'bounded encoder write hung'
        assert elapsed < 2.0, elapsed
        assert isinstance(result['exc'], RuntimeError) and 'Encoder failed' in str(result['exc']), result
        wait_for(lambda: (sb.markers / 'hung_started').exists(), timeout=1.0, what='hung start marker')
        pid = marker_pid(sb, 'hung_started')
        assert pid_gone(pid), 'timed-out encoder was not reaped'
        assert keep.read_bytes() == b'KEEP-ME'
        assert [p.name for p in sb.video.iterdir()] == ['Quest-keep.mp4']
        assert_lock_free(sb)
    print('bounded encoder write timeout: ok')


def test_exiting_encoder_broken_pipe_and_cleanup():
    with Sandbox('exitfail') as sb:
        sb.env(Q2_FAKE_MODE='fail', Q2_FAKE_RC='1', Q2_FRAME_BYTES=256 * 256 * 4)
        keep = sb.video / 'Quest-existing.mp4'
        keep.write_bytes(b'PRESERVE')
        sb.start_server(w=256, h=256)
        try:
            camera.capture(True)
        except RuntimeError as exc:
            assert str(exc) == 'Encoder failed', exc
        else:
            raise AssertionError('failing encoder was reported as saved')
        wait_for(lambda: (sb.markers / 'fail_ready').exists(), timeout=1.0, what='fail marker')
        pid = marker_pid(sb, 'fail_ready')
        assert pid_gone(pid), 'exiting encoder was not reaped'
        assert keep.read_bytes() == b'PRESERVE'
        assert [p.name for p in sb.video.iterdir()] == ['Quest-existing.mp4']
        assert not any(x.startswith('Saved') for x in sb.notifications), sb.notifications
        assert_lock_free(sb)
    print('exiting encoder broken pipe cleanup: ok')

    # Simulate a buffered stdin close that raises BrokenPipeError. wait() must
    # still be called and the partly written output must be removed.
    with Sandbox('closefail') as sb:
        keep = sb.video / 'Quest-existing.mp4'
        keep.write_bytes(b'PRESERVE')
        sb.start_server(w=16, h=16)
        instances = []

        class FakeStdin:
            def __init__(self):
                r, w = os.pipe()
                os.close(r)
                self.fd = w
                self.closed = False

            def fileno(self):
                return self.fd

            def close(self):
                try:
                    os.close(self.fd)
                finally:
                    self.closed = True
                    raise BrokenPipeError('simulated buffered close failure')

        class FakeProc:
            def __init__(self, args, stdin=None, bufsize=None):
                self.args = args
                self.out = Path(args[-1])
                self.out.write_bytes(b'JUNK-MP4')
                self.stdin = FakeStdin()
                self.waits = []
                self.terminated = False
                self.killed = False
                instances.append(self)

            def wait(self, timeout=None):
                self.waits.append(timeout)
                return 1

            def terminate(self):
                self.terminated = True

            def kill(self):
                self.killed = True

        import types
        old_sp = camera.sp
        camera.sp = types.SimpleNamespace(Popen=FakeProc, PIPE=subprocess.PIPE,
                                          TimeoutExpired=subprocess.TimeoutExpired,
                                          DEVNULL=subprocess.DEVNULL)
        try:
            try:
                camera.capture(True)
            except RuntimeError as exc:
                assert str(exc) == 'Encoder failed', exc
            else:
                raise AssertionError('close-failing encoder was reported as saved')
        finally:
            camera.sp = old_sp
        assert len(instances) == 1
        proc = instances[0]
        assert proc.waits, 'wait() was skipped when stdin.close() raised'
        assert not proc.terminated and not proc.killed, 'unexpected escalation for already exited fake'
        assert not proc.out.exists(), 'junk output from failed encoder was left behind'
        assert keep.read_bytes() == b'PRESERVE'
        assert [p.name for p in sb.video.iterdir()] == ['Quest-existing.mp4']
        assert_lock_free(sb)
    print('broken pipe during close still reaps and cleans: ok')

    with Sandbox('early0') as sb:
        frame_bytes = 64 * 64 * 4
        sb.env(Q2_FAKE_MODE='early0', Q2_EARLY_BYTES=frame_bytes, Q2_FRAME_BYTES=frame_bytes)
        sb.start_server(w=64, h=64)
        camera.capture(True)
        partial = [x for x in sb.notifications if x.startswith('Saved partial')]
        assert len(partial) == 1 and partial[0].startswith('Saved partial Quest-'), sb.notifications
        assert 'Encoder closed input' in partial[0], sb.notifications
        out = sb.video / partial[0].split()[2]
        fields, _ = parse_clip(out)
        assert fields['frames'] == 1 and fields['bytes'] == frame_bytes, fields
        assert_lock_free(sb)
    print('early-exit valid partial retained with notice: ok')


def test_rapid_toggles_during_shutdown_and_stop_race():
    with Sandbox('slowstop') as sb:
        frame_bytes = 32 * 32 * 4
        release = sb.root / 'release'
        sb.env(Q2_FAKE_MODE='slow', Q2_FRAME_BYTES=frame_bytes,
               Q2_FAKE_RELEASE=str(release), Q2_FAKE_RELEASE_TIMEOUT='8')
        sb.start_server(w=32, h=32)
        sb.config(REAP_TIMEOUT=5.0, TERM_TIMEOUT=0.3, WRITE_TIMEOUT=5.0, SOCKET_TIMEOUT=2.0)
        main = sb.spawn_worker()
        wait_for(lambda: any(x.startswith('Recording |') for x in sb.log_lines()), what='main recording notice')
        wait_for(lambda: sb.server.frames_sent >= 1, what='main frame')
        assert main.poll() is None

        stopper = sb.spawn_worker()
        assert stopper.wait(timeout=2.0) == 0
        assert sb.stop.exists()
        wait_for(lambda: (sb.markers / 'closing_started').exists(), what='slow encoder shutdown start')
        assert main.poll() is None, 'main recording exited before release'

        before_saved = [x for x in sb.log_lines() if x.startswith('Saved')]
        assert not before_saved
        toggles = [sb.spawn_worker() for _ in range(8)]
        started = time.monotonic()
        for proc in toggles:
            assert proc.wait(timeout=2.0) == 0, 'rapid toggle did not exit promptly'
        elapsed = time.monotonic() - started
        assert elapsed < 3.0, elapsed
        lines = sb.log_lines()
        already = [x for x in lines if x == 'Already stopping recording']
        assert len(already) == 8, lines
        assert sum(x.startswith('Recording |') for x in lines) == 1, lines
        assert len(list(sb.video.glob('*.mp4'))) == 1, list(sb.video.iterdir())
        assert main.poll() is None

        release.touch()
        assert main.wait(timeout=3.0) == 0
        lines = sb.log_lines()
        saved = [x for x in lines if x.startswith('Saved Quest-') and x.endswith('.mp4')]
        assert len(saved) == 1, lines
        first_name = saved[0].split(' ', 1)[1]
        first_fields, _ = parse_clip(sb.video / first_name)
        assert first_fields['frames'] >= 1 and first_fields['bytes'] >= frame_bytes, first_fields
        assert not [x for x in lines if x.startswith('ERROR')], lines
        assert_lock_free(sb)
        assert sb.stop.exists(), 'stop request should be consumed by the next start'

        # A stale STOP left from the stopped recording must not kill the next one.
        sb.env(Q2_FAKE_MODE='normal')
        second = sb.spawn_worker()
        wait_for(lambda: sum(x.startswith('Recording |') for x in sb.log_lines()) == 2,
                 what='second recording notice')
        base_frames = sb.server.frames_sent
        wait_for(lambda: sb.server.frames_sent >= base_frames + 3, what='second recording frames')
        sb.stop.touch()
        assert second.wait(timeout=3.0) == 0
        lines = sb.log_lines()
        saved = [x for x in lines if x.startswith('Saved Quest-') and x.endswith('.mp4')]
        assert len(saved) == 2, lines
        second_name = saved[1].split(' ', 1)[1]
        second_fields, _ = parse_clip(sb.video / second_name)
        assert second_fields['frames'] >= 2, second_fields
        assert not [x for x in lines if x.startswith('ERROR')], lines
        assert_lock_free(sb)
    print('rapid toggles during shutdown + stale STOP race: ok')


def test_crashed_lock_recovery():
    with Sandbox('lockrecover') as sb:
        code = (
            'import fcntl, os, sys, time\n'
            'f = open(sys.argv[1], "a+")\n'
            'fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)\n'
            'open(sys.argv[2], "w").write("locked")\n'
            'time.sleep(30)\n')
        marker = sb.markers / 'lock_held'
        holder = subprocess.Popen([sys.executable, '-c', code, str(sb.lock), str(marker)])
        sb.children.append(holder)
        wait_for(lambda: marker.exists(), what='lock holder')
        assert camera.active()
        holder.kill()
        holder.wait(timeout=2.0)
        assert not camera.active()
        assert_lock_free(sb)

        sb.env(Q2_FAKE_MODE='normal', Q2_FRAME_BYTES=8 * 8 * 4)
        server = sb.start_server(w=8, h=8)
        thread, result = capture_in_thread(True)
        wait_for(lambda: any(x.startswith('Recording |') for x in sb.notifications), what='recording notice')
        wait_for(lambda: server.frames_sent >= 1, what='frames')
        sb.stop.touch()
        thread.join(3.0)
        assert not thread.is_alive() and result['exc'] is None, result
        assert any(x.startswith('Saved Quest-') for x in sb.notifications), sb.notifications
        assert_lock_free(sb)
    print('lock recovery after crashed holder: ok')


def find_ffmpeg():
    """Return (command_wrapper_path, ffmpeg_exe) for a real local ffmpeg, or None."""
    linux = shutil.which('ffmpeg')
    if linux:
        return linux, linux
    where = Path('/mnt/c/Windows/System32/where.exe')
    if not where.exists():
        return None
    try:
        out = subprocess.check_output([str(where), 'ffmpeg'], stderr=subprocess.DEVNULL, timeout=5)
        win = out.decode('utf-8', 'replace').splitlines()[0].strip()
        exe = subprocess.check_output(['wslpath', '-u', win], stderr=subprocess.DEVNULL,
                                      timeout=5).decode().strip()
    except Exception:
        return None
    if not exe or not Path(exe).exists():
        return None
    return exe, exe


def interop_wrapper(directory, name, exe):
    wrapper = Path(directory) / name
    wrapper.write_text('#!/bin/bash\nargs=()\nfor a in "$@"; do\n'
                       '  if [[ "$a" == /* ]]; then args+=("$(wslpath -w -- "$a")"); '
                       'else args+=("$a"); fi\ndone\nexec "%s" "${args[@]}"\n' % exe)
    wrapper.chmod(0o755)
    return wrapper


def test_real_ffmpeg_optional():
    found = find_ffmpeg()
    if not found:
        print('real ffmpeg: skipped (none installed)')
        return
    exe, _ = found
    if exe.lower().endswith('.exe'):
        # WSL interop: Windows ffmpeg/ffprobe cannot open /tmp paths directly.
        wrapper_dir = Path(tempfile.mkdtemp(prefix='q2cam-ffmpeg-', dir=str(BASE)))
        ffmpeg_cmd = str(interop_wrapper(wrapper_dir, 'ffmpeg-interop.sh', exe))
        probe_exe = interop_wrapper(wrapper_dir, 'ffprobe-interop.sh',
                                    str(Path(exe).with_name('ffprobe.exe')))
    else:
        ffmpeg_cmd = exe
        probe_exe = str(Path(exe).with_name('ffprobe')) if (Path(exe).with_name('ffprobe')).exists() else None
    try:
        smoke = subprocess.run([ffmpeg_cmd, '-version'], stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=10)
        if smoke.returncode != 0:
            print('real ffmpeg: skipped (wrapper smoke failed)')
            return
    except Exception as exc:
        print('real ffmpeg: skipped (%s)' % exc)
        return
    with Sandbox('realfmpeg') as sb:
        sb.root.chmod(0o755)
        sb.env(Q2_FRAME_BYTES=64 * 64 * 4)
        sb.times(SOCKET_TIMEOUT=5.0, POLL=0.025)
        sb.start_server(w=64, h=64)
        camera.FFMPEG = ffmpeg_cmd
        sb.encoder = None
        thread, result = capture_in_thread(True)
        wait_for(lambda: any(x.startswith('Recording |') for x in sb.notifications), timeout=8.0,
                 what='real ffmpeg recording notice')
        wait_for(lambda: sb.server.frames_sent >= 3, timeout=8.0, what='real ffmpeg frames')
        sb.stop.touch()
        thread.join(10.0)
        assert not thread.is_alive(), 'real ffmpeg video capture did not stop'
        assert result['exc'] is None, result
        saved = [x for x in sb.notifications if x.startswith('Saved Quest-')]
        out = sb.video / saved[0].split(' ', 1)[1]
        assert out.stat().st_size > 100, out.stat().st_size
        probe = subprocess.run([ffmpeg_cmd, '-v', 'error', '-i', str(out), '-f', 'null', '-'],
                               stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=15)
        assert probe.returncode == 0, probe.stderr.decode('utf-8', 'replace')
        if probe_exe and Path(str(probe_exe)).exists():
            pr = subprocess.run([str(probe_exe), '-v', 'error', '-select_streams', 'v:0',
                                 '-show_entries', 'stream=codec_name,width,height',
                                 '-of', 'default=nw=1', str(out)],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
            assert pr.returncode == 0, pr.stderr.decode('utf-8', 'replace')
            info = pr.stdout.decode('utf-8', 'replace')
            assert 'codec_name=h264' in info and 'width=916' in info and 'height=960' in info, info
        assert_lock_free(sb)

        sb.notifications.clear()
        camera.capture(False)
        saved = [x for x in sb.notifications if x.startswith('Saved Quest-') and x.endswith('.png')]
        assert len(saved) == 1, sb.notifications
        png = sb.photo / saved[0].split(' ', 1)[1]
        assert png.stat().st_size > 50, png.stat().st_size
        probe = subprocess.run([ffmpeg_cmd, '-v', 'error', '-i', str(png), '-f', 'null', '-'],
                               stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=15)
        assert probe.returncode == 0, probe.stderr.decode('utf-8', 'replace')
        if probe_exe and Path(str(probe_exe)).exists():
            pr = subprocess.run([str(probe_exe), '-v', 'error', '-select_streams', 'v:0',
                                 '-show_entries', 'stream=codec_name,width,height',
                                 '-of', 'default=nw=1', str(png)],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
            assert pr.returncode == 0, pr.stderr.decode('utf-8', 'replace')
            info = pr.stdout.decode('utf-8', 'replace')
            assert 'codec_name=png' in info, info
        assert_lock_free(sb)

    with Sandbox('realfmpegpartial') as sb:
        sb.env(Q2_FRAME_BYTES=64 * 64 * 4)
        sb.start_server(w=64, h=64, max_frames=3, after='midframe_close', partial=999)
        camera.FFMPEG = ffmpeg_cmd
        camera.capture(True)
        partial = [x for x in sb.notifications if x.startswith('Saved partial Quest-')]
        assert len(partial) == 1 and 'Capture server disconnected' in partial[0], sb.notifications
        out = sb.video / partial[0].split()[2]
        assert out.stat().st_size > 100, out.stat().st_size
        probe = subprocess.run([ffmpeg_cmd, '-v', 'error', '-i', str(out), '-f', 'null', '-'],
                               stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=15)
        assert probe.returncode == 0, probe.stderr.decode('utf-8', 'replace')
        assert_lock_free(sb)
    print('real ffmpeg: ok')


def main():
    assert sys.platform.startswith('linux'), 'run these Linux regression tests in WSL/Linux'
    try:
        test_normal_video_and_photo()
        test_capture_drop_partial_notice()
        test_delayed_frame_stop_and_socket_timeout()
        test_hung_encoder_stop_and_write_timeout()
        test_exiting_encoder_broken_pipe_and_cleanup()
        test_rapid_toggles_during_shutdown_and_stop_race()
        test_crashed_lock_recovery()
        test_real_ffmpeg_optional()
    finally:
        shutil.rmtree(BASE, ignore_errors=True)
    print('camera interruptions: ok')


if __name__ == '__main__':
    main()
