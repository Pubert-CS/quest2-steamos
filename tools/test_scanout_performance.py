#!/usr/bin/env python3
"""Checks tools/q2apps/scanout.py frame copying and cached mapping lifetime without DRM."""
import importlib.util, struct, sys, types
from pathlib import Path

if 'fcntl' not in sys.modules:
    try:
        import fcntl
    except ImportError:
        sys.modules['fcntl'] = types.ModuleType('fcntl')
root = Path(__file__).resolve().parent.parent
sp = importlib.util.spec_from_file_location('scanout', root / 'tools/q2apps/scanout.py')
sc = importlib.util.module_from_spec(sp); sp.loader.exec_module(sc)


def test_copy_frame():
    # Native video gathers every other row, preserving pitch/padding and the eye row order.
    w, h, p = 1920, 1832, 7680
    buf = bytearray(p * h)
    for i in range(h):
        buf[i * p] = i & 255
        buf[i * p + p // 2] = (i * 3 + 1) & 255
        buf[i * p + p - 1] = (i ^ 0xA5) & 255
    rows, data = sc.copy_frame(buf, w, h, p, True)
    assert rows == h // 2 and len(data) == rows * p
    for k in range(rows):
        i = 2 * k
        assert data[k * p] == (i & 255)
        assert data[k * p + p // 2] == ((i * 3 + 1) & 255)
        assert data[k * p + p - 1] == ((i ^ 0xA5) & 255)
    # Photo/native full read is unchanged: all rows and the full stride are returned.
    rows, data = sc.copy_frame(buf, w, h, p, False)
    assert rows == h and len(data) == len(buf) and data[:p] == buf[:p] and data[-p:] == buf[-p:]
    del data

    # Non-native video keeps the full frame too, and the result is a detached snapshot like mmap[:].
    class SliceBytes:
        def __init__(self, data): self.data = bytearray(data)
        def __getitem__(self, key): return bytes(self.data[key])

    w, h, p = 8, 5, 40
    small = SliceBytes(range(h * p))
    for video in (False, True):
        rows, data = sc.copy_frame(small, w, h, p, video)
        assert rows == h and data == bytes(small.data) and isinstance(data, bytes)
        small.data[0] ^= 0xff
        assert data[0] != small.data[0]
        small.data[0] ^= 0xff
    print('ok: copy_frame rows, stride and snapshot')


class FakeBuf:
    def __init__(self, fb, data, live, created):
        self.fb, self.data, self.closed = fb, data, 0
        self._live = live; live.add(self); created.append(self)

    def __getitem__(self, key):
        if self.closed: raise ValueError('closed mapping')
        return self.data[key]

    def close(self):
        self.closed += 1; self._live.discard(self)


class FakeDev:
    def __init__(self, opened): self.opened = opened
    def __enter__(self): return self
    def __exit__(self, *exc): return False
    def fileno(self): return 7


class Clock:
    def __init__(self): self.t = 0.0
    def monotonic(self): self.t += .001; return self.t
    def sleep(self, s): self.t += s


class Conn:
    def __init__(self, requests, fail_send=None):
        self.requests = requests; self.timeout = None; self.sent = []
        self.fail_send = fail_send; self.sends = 0

    def recv(self, n):
        chunk, self.requests = self.requests[:n], self.requests[n:]
        return chunk

    def sendall(self, data):
        self.sends += 1
        if self.fail_send is not None and self.sends == self.fail_send: raise OSError('client gone')
        self.sent.append(bytes(data))

    def settimeout(self, timeout): self.timeout = timeout


def run_serve(fbs, requests=None, fail_send=None, fail_map=None):
    requests = (b'F' * len(fbs)) if requests is None else requests
    clock, opened, live, created, max_live = Clock(), [], set(), [], [0]
    mapping_calls = {}

    def fake_open(path, mode, buffering):
        opened.append((path, mode, buffering)); return FakeDev(opened)

    active_fbs = []
    for fb in fbs:
        active_fbs.extend((999, fb))             # one poll: old plane, then a fresh frame
    active_iter = iter(active_fbs)

    def fake_active(fd):
        try: return next(active_iter)
        except StopIteration: raise AssertionError('unexpected extra active() poll')

    w, h, p = 8, 4, 32
    def fake_mapping(fd, fb):
        mapping_calls[fb] = mapping_calls.get(fb, 0) + 1
        if fail_map is not None and fb == fail_map: raise RuntimeError('unsupported scanout format')
        data = bytes([fb & 255]) * (h * p)
        buf = FakeBuf(fb, data, live, created)
        max_live[0] = max(max_live[0], len(live))
        return w, h, p, buf

    ioctls = []
    def fake_ioctl(fd, nr, arg):
        ioctls.append((fd, nr, arg))

    had_open, old_open = hasattr(sc, 'open'), getattr(sc, 'open', None)
    saved = sc.active, sc.mapping, sc.fcntl, sc.time
    sc.open, sc.active, sc.mapping = fake_open, fake_active, fake_mapping
    sc.fcntl = types.SimpleNamespace(ioctl=fake_ioctl)
    sc.time = clock
    conn, error = Conn(requests, fail_send), None
    try:
        sc.serve(conn)
    except Exception as exc:
        error = exc
    finally:
        if had_open: sc.open = old_open
        else: del sc.open
        sc.active, sc.mapping, sc.fcntl, sc.time = saved
    return error, (conn, created, live, max_live[0], mapping_calls, opened, ioctls)


def check_frames(conn, fbs):
    assert len(conn.sent) == 2 * len(fbs), (len(conn.sent), len(fbs))
    for i, fb in enumerate(fbs):
        assert conn.sent[2 * i] == struct.pack('<III', 8, 4, 32)
        assert conn.sent[2 * i + 1] == bytes([fb & 255]) * (4 * 32)


def test_serve_cache():
    # Cycling through the four scanout buffers reuses mappings and closes all on disconnect.
    cycle = [101, 102, 103, 104] * 5
    error, (conn, created, live, max_live, calls, opened, ioctls) = run_serve(cycle)
    assert error is None
    check_frames(conn, cycle)
    assert conn.timeout == 4
    assert opened == [('/dev/dri/card0', 'rb+', 0)]
    assert (7, 0x4010640d, struct.pack('<QQ', 2, 1)) in ioctls
    assert calls == {fb: 1 for fb in (101, 102, 103, 104)}, calls
    assert len(created) == 4 and max_live == 4 and not live
    assert all(b.closed == 1 for b in created)

    # Resolution/display changes must not pin old mappings, cap live maps or disconnect the client.
    fbs = list(range(201, 218))
    error, (conn, created, live, max_live, calls, _, _) = run_serve(fbs)
    assert error is None
    check_frames(conn, fbs)
    assert calls == {fb: 1 for fb in fbs}
    assert max_live <= sc.CACHE_LIMIT == 4 and not live
    assert all(b.closed == 1 for b in created)
    print('ok: serve keeps mappings bounded, reuses the scanout set and closes them')


def test_serve_error_cleanup():
    error, (conn, created, live, _, _, _, _) = run_serve([301, 302], fail_send=3)
    assert isinstance(error, OSError), error
    assert len(created) == 2 and created[0].closed == 1 and created[1].closed == 1 and not live, \
        (len(created), [b.closed for b in created], len(live))
    assert len(conn.sent) == 2
    error, (_, created, live, _, calls, _, _) = run_serve([401, 402], fail_map=402)
    assert isinstance(error, RuntimeError) and 'unsupported scanout format' in str(error), error
    assert [b.fb for b in created] == [401] and created[0].closed == 1 and not live, \
        ([(b.fb, b.closed) for b in created], len(live))
    assert set(calls) == {401, 402}
    print('ok: serve closes cached mappings on send and mapping errors')


test_copy_frame()
test_serve_cache()
test_serve_error_cleanup()
print('scanout performance: ok')
