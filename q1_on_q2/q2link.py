#!/usr/bin/env python3
"""Self-contained Quest 2 serial (COM5 / auto-detected USB ACM) and adb transport for Q1-on-Q2 sideloading.

Serial implementation embeds the Win32 DCB/COMMTIMEOUTS setup proven on q2-diagpc's USB serial
(115200 8N1, DTR/RTS on, 64 KB buffers) so nothing depends on files in Temp directories.
"""
import base64
import ctypes
import gzip
import hashlib
import re
import secrets
import subprocess
import time
from ctypes import wintypes
from pathlib import Path


class DCB(ctypes.Structure):
    _fields_ = [
        ('DCBlength', wintypes.DWORD), ('BaudRate', wintypes.DWORD), ('flags', wintypes.DWORD),
        ('wReserved', wintypes.WORD), ('XonLim', wintypes.WORD), ('XoffLim', wintypes.WORD),
        ('ByteSize', wintypes.BYTE), ('Parity', wintypes.BYTE), ('StopBits', wintypes.BYTE),
        ('XonChar', ctypes.c_char), ('XoffChar', ctypes.c_char), ('ErrorChar', ctypes.c_char),
        ('EofChar', ctypes.c_char), ('EvtChar', ctypes.c_char), ('wReserved1', wintypes.WORD),
    ]


class COMMTIMEOUTS(ctypes.Structure):
    _fields_ = [
        ('ReadIntervalTimeout', wintypes.DWORD), ('ReadTotalTimeoutMultiplier', wintypes.DWORD),
        ('ReadTotalTimeoutConstant', wintypes.DWORD), ('WriteTotalTimeoutMultiplier', wintypes.DWORD),
        ('WriteTotalTimeoutConstant', wintypes.DWORD),
    ]


def _kernel32():
    k = ctypes.windll.kernel32
    k.CreateFileW.restype = ctypes.c_void_p
    k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
    k.WriteFile.argtypes = [ctypes.c_void_p, ctypes.c_char_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    k.ReadFile.argtypes = [ctypes.c_void_p, ctypes.c_char_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    k.GetCommState.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    k.SetCommState.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    k.SetCommTimeouts.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    k.SetupComm.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD]
    k.PurgeComm.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    k.EscapeCommFunction.argtypes = [ctypes.c_void_p, ctypes.c_int]
    k.EscapeCommFunction.restype = wintypes.BOOL
    return k


def list_serial_ports():
    """Return [(DeviceID, PNPDeviceID_or_devpath, Name)] for all PRESENT COM ports via winreg (no PowerShell).

    Uses HKLM\\HARDWARE\\DEVICEMAP\\SERIALCOMM (authoritative, includes USB CDC ACM gadget ports that
    Win32_SerialPort misses) and enriches with HKLM\\SYSTEM\\CurrentControlSet\\Enum\\USB metadata so
    VID_1D6B&PID_0104 is recognized and Bluetooth (BTHENUM / \\Device\\BthModem*) is filtered reliably.
    """
    import winreg

    meta = {}  # upper(com) -> (pnp, friendly)
    for bus in ('USB', 'FTDIBUS'):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, rf'SYSTEM\CurrentControlSet\Enum\{bus}') as bk:
                nv = 0
                while True:
                    try:
                        vid = winreg.EnumKey(bk, nv)
                    except OSError:
                        break
                    nv += 1
                    try:
                        with winreg.OpenKey(bk, vid) as vk:
                            ni = 0
                            while True:
                                try:
                                    inst = winreg.EnumKey(vk, ni)
                                except OSError:
                                    break
                                ni += 1
                                pnp = f'{bus}\\{vid}\\{inst}'
                                friendly = ''
                                port = None
                                try:
                                    with winreg.OpenKey(vk, inst) as ik:
                                        try:
                                            friendly = winreg.QueryValueEx(ik, 'FriendlyName')[0]
                                        except OSError:
                                            pass
                                        try:
                                            with winreg.OpenKey(ik, 'Device Parameters') as dp:
                                                port = winreg.QueryValueEx(dp, 'PortName')[0]
                                        except OSError:
                                            pass
                                except OSError:
                                    pass
                                if port and str(port).upper().startswith('COM'):
                                    meta[str(port).upper()] = (pnp, friendly or f'USB Serial ({port})')
                    except OSError:
                        pass
        except OSError:
            pass

    out = []
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r'HARDWARE\DEVICEMAP\SERIALCOMM') as k:
            i = 0
            while True:
                try:
                    devpath, com, _ = winreg.EnumValue(k, i)
                except OSError:
                    break
                i += 1
                if not com or not str(com).upper().startswith('COM'):
                    continue
                cu = str(com).upper()
                pnp, friendly = meta.get(cu, (str(devpath), str(devpath)))
                out.append((str(com), pnp, friendly))
    except OSError:
        pass
    out.sort(key=lambda t: int(t[0][3:]) if t[0][3:].isdigit() else 9999)
    return out


def find_quest_port(preferred='COM5', ports=None):
    """Prefer the Quest USB serial (Linux gadget VID_1D6B&PID_0104 or non-Bluetooth USB serial), else preferred COMx."""
    ports = list_serial_ports() if ports is None else ports
    non_bt = [p for p in ports if not p[1].upper().startswith('BTHENUM') and 'BTHMODEM' not in p[1].upper()]
    for dev, pnp, name in non_bt:
        if 'VID_1D6B&PID_0104' in pnp.upper():
            return dev, non_bt
    for dev, pnp, name in non_bt:
        if dev.upper() == preferred.upper():
            return dev, non_bt
    if non_bt:
        return non_bt[0][0], non_bt
    return preferred, non_bt


def clean_tty_bytes(raw):
    raw = re.sub(rb'\x1b\[[0-9;?]*[a-zA-Z]', b'', raw)
    raw = re.sub(rb'\x1b\][^\x07]*\x07', b'', raw)
    raw = raw.replace(b'\r', b'')
    s = raw.decode('utf-8', 'replace')
    return ''.join(c for c in s if c in '\n\t' or ord(c) >= 32)


class SerialLink:
    def __init__(self, port='COM5'):
        self.port = port
        self.k = _kernel32()
        path = '\\\\.\\' + port if not port.startswith('\\\\') else port
        h = self.k.CreateFileW(path, 0x80000000 | 0x40000000, 0, None, 3, 0, None)
        if h == wintypes.HANDLE(-1).value or h is None:
            raise OSError(f'Cannot open {port} (CreateFile err {self.k.GetLastError()})')
        self.h = h
        dcb = DCB()
        dcb.DCBlength = ctypes.sizeof(DCB)
        if not self.k.GetCommState(h, ctypes.byref(dcb)):
            self.close()
            raise OSError('GetCommState failed')
        dcb.BaudRate = 115200
        dcb.ByteSize = 8
        dcb.Parity = 0
        dcb.StopBits = 0
        dcb.flags = 0x1 | 0x10 | 0x1000  # fBinary=1, fDtrControl=ENABLE (bits 4-5), fRtsControl=ENABLE (bits 12-13)
        if not self.k.SetCommState(h, ctypes.byref(dcb)):
            self.close()
            raise OSError('SetCommState failed')
        # EscapeCommFunction: SETRTS=3, SETDTR=5
        self.k.EscapeCommFunction(ctypes.c_void_p(h), 3)
        self.k.EscapeCommFunction(ctypes.c_void_p(h), 5)
        to = COMMTIMEOUTS(50, 0, 200, 0, 3000)
        self.k.SetCommTimeouts(h, ctypes.byref(to))
        self.k.SetupComm(h, 65536, 65536)
        self.k.PurgeComm(h, 0x0004 | 0x0008 | 0x0001 | 0x0002)
        # Reset shell state (Ctrl-C twice, quit pager if in one), then disable echo + pager prompts
        self._write(b'\x03\x03')
        time.sleep(0.25)
        self._read_avail()
        self._write(b'q\r')
        time.sleep(0.2)
        self._read_avail()
        self._write(b'\r')
        time.sleep(0.25)
        self._read_avail()
        rc, out = self.exec('stty -echo; export PS1="$ " PAGER=cat SYSTEMD_PAGER=cat LESS=-F TERM=dumb; cd /', timeout=10)
        self._read_avail()

    def close(self):
        if getattr(self, 'h', None):
            try:
                self.exec('stty echo; stty icanon', timeout=3)
            except Exception:
                pass
            try:
                self.k.CloseHandle(ctypes.c_void_p(self.h))
            except Exception:
                pass
            self.h = None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    def _write(self, data):
        mv = memoryview(data)
        pos = 0
        while pos < len(mv):
            nw = wintypes.DWORD(0)
            chunk = bytes(mv[pos:pos + 16384])
            ok = self.k.WriteFile(self.h, chunk, len(chunk), ctypes.byref(nw), None)
            if not ok:
                raise OSError(f'WriteFile failed err={self.k.GetLastError()}')
            if nw.value == 0:
                time.sleep(0.005)
            pos += nw.value

    def _read_avail(self):
        out = bytearray()
        buf = ctypes.create_string_buffer(16384)
        while True:
            nr = wintypes.DWORD(0)
            ok = self.k.ReadFile(self.h, buf, len(buf), ctypes.byref(nr), None)
            if not ok or nr.value == 0:
                break
            out.extend(buf.raw[:nr.value])
            if nr.value < len(buf):
                break
        return bytes(out)

    def exec(self, cmd, timeout=25):
        """Run one line on the serial root shell. Returns (rc, text); never raises on nonzero rc."""
        assert '\n' not in cmd and '\r' not in cmd, 'command must be single-line'
        tag = secrets.token_hex(6)
        end = re.compile(rb'__' + tag.encode() + rb'_(\d+)__')
        payload = cmd + "; printf '\\n__%s%s_%s__\\n' " + tag[:6] + ' ' + tag[6:] + ' "$?"\r'
        assert len(payload) < 2000, f'command line too long ({len(payload)})'
        self._write(payload.encode('ascii'))
        data = bytearray()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            b = self._read_avail()
            if b:
                data.extend(b)
            m = end.search(data)
            if m:
                # tiny grace period to drain any trailing line before prompt
                return int(m.group(1)), clean_tty_bytes(bytes(data[:m.start()]))
            time.sleep(0.03)
        tail = clean_tty_bytes(bytes(data[-400:]))
        raise TimeoutError(f'Serial command timed out ({timeout}s): {cmd[:80]} | last: {tail!r}')

    def push_slow(self, data, dest, mode='755'):
        if isinstance(data, (Path, str)):
            data = Path(data).read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        packed = base64.b64encode(gzip.compress(data, mtime=0)).decode()
        rc, out = self.exec(f'rm -f {dest}.b64 && : > {dest}.b64', 15)
        if rc != 0:
            raise IOError(f'push_slow init failed for {dest}: rc={rc} {out[-200:]}')
        for i in range(0, len(packed), 1200):
            part = packed[i:i + 1200]
            rc, out = self.exec(f"printf '%s' '{part}' >> {dest}.b64 && test $(wc -c < {dest}.b64) = {i + len(part)}", 20)
            if rc != 0:
                raise IOError(f'push_slow chunk {i} failed for {dest}: rc={rc} {out[-200:]}')
        rc, out = self.exec(f'base64 -d {dest}.b64 | gzip -d > {dest}.new && echo "{sha}  {dest}.new" | sha256sum -c - && chmod {mode} {dest}.new && mv -f {dest}.new {dest} && rm -f {dest}.b64', 30)
        if rc != 0:
            raise IOError(f'push_slow verify/mv failed for {dest}: rc={rc} {out[-300:]}')
        return sha

    def push(self, data, dest, mode='755', try_fast=True):
        """Atomic push with sha256 verification. Fast raw-byte stream first, base64 fallback on any issue."""
        if isinstance(data, Path):
            data = data.read_bytes()
        elif isinstance(data, str):
            data = data.encode('utf-8')
        else:
            data = bytes(data)
        sha = hashlib.sha256(data).hexdigest()
        packed = gzip.compress(bytes(data), mtime=0)
        if try_fast:
            tmp = f'{dest}.rawtmp'
            token = 'PYDONE_' + secrets.token_hex(6)
            pyexpr = ("import sys;d=sys.stdin.buffer.read(%d);"
                      "open('%s','wb').write(d);sys.stdout.write('%s\\n');sys.stdout.flush()"
                      ) % (len(packed), tmp, token)
            line = f"stty raw -echo; python3 -c \"{pyexpr}\"; stty -raw echo\r"
            try:
                self.exec('rm -f ' + tmp, 10)
                self._write(line.encode('ascii'))
                time.sleep(0.35)
                # Drain any shell prompt / output emitted before Python starts reading raw stdin
                self._read_avail()
                mv = memoryview(packed)
                for i in range(0, len(mv), 8192):
                    self._write(mv[i:i + 8192])
                    time.sleep(0.005)
                # Wait until Python itself confirms it read all N bytes and wrote the file.
                # Only THEN send another command line (no risk of verify command being read into stdin).
                rx = bytearray()
                deadline = time.monotonic() + 25
                found = False
                while time.monotonic() < deadline:
                    b = self._read_avail()
                    if b:
                        rx.extend(b)
                        if token.encode() in rx:
                            found = True
                            break
                    else:
                        time.sleep(0.02)
                if not found:
                    raise TimeoutError(f'raw push token not seen for {dest} (got {len(rx)} bytes back)')
                time.sleep(0.2)
                self._read_avail()  # drain trailing `stty -raw echo` + prompt
                self.exec('stty -echo', timeout=15)
                rc, out = self.exec(f'echo "{sha}  {tmp}" | sha256sum -c - && chmod {mode} {tmp} && mv -f {tmp} {dest} && rm -f {tmp}', timeout=25)
                if rc != 0:
                    raise IOError(f'raw push verify failed rc={rc}: {out[-200:]}')
                # confirm dest actually exists with expected sha before returning success
                rc, out = self.exec(f'test -f {dest} && sha256sum {dest}', timeout=15)
                if rc != 0 or sha not in out:
                    raise IOError(f'raw push post-check failed for {dest}: {out[-200:]}')
                return sha
            except Exception:
                try:
                    self._write(b'\x03\x03\r')
                    time.sleep(0.2)
                    self.exec('stty -raw echo 2>/dev/null; stty echo icanon; rm -f ' + tmp, timeout=10)
                except Exception:
                    pass
        return self.push_slow(bytes(data), dest, mode)

    def pull(self, path, maxbytes=16 << 20):
        rc, out = self.exec(f'test -f {path} && sha256sum {path}', 20)
        if rc != 0 or not out.strip():
            raise FileNotFoundError(f'remote file missing: {path}')
        sha = out.strip().split()[0]
        rc, out = self.exec(f'stat -c %s {path}', 20)
        size = int(out.strip().splitlines()[-1].strip())
        if size > maxbytes:
            # pull last maxbytes only
            out_rc, b64 = self.exec(f'tail -c {maxbytes} {path} | base64 -w 96', 90)
        else:
            out_rc, b64 = self.exec(f'base64 -w 96 {path}', max(60, int(size / 8000) + 30))
        lines = [l.strip() for l in b64.splitlines() if re.fullmatch(r'[A-Za-z0-9+/]{2,96}={0,2}', l.strip())]
        data = base64.b64decode(''.join(lines))
        if size <= maxbytes:
            if len(data) != size or hashlib.sha256(data).hexdigest() != sha:
                raise IOError(f'pull sha/size mismatch for {path} (got {len(data)} expected {size})')
        return data


class AdbLink:
    """Fallback transport when headset exposes ADB instead of COM5 serial."""
    def __init__(self, serial=None):
        self.serial = serial
        self.base = ['adb'] + (['-s', serial] if serial else [])
        r = subprocess.run(self.base + ['get-state'], capture_output=True, text=True, timeout=15)
        if r.returncode != 0:
            raise OSError('adb device not reachable: ' + r.stderr)
        self.exec('id -u')

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    def exec(self, cmd, timeout=25):
        wrapped = cmd + "; echo __ADBRC__$?__"
        r = subprocess.run(self.base + ['shell', wrapped], capture_output=True, timeout=timeout)
        out = r.stdout.decode('utf-8', 'replace').replace('\r', '')
        m = re.search(r'__ADBRC__(\d+)__', out)
        if m:
            return int(m.group(1)), out[:m.start()]
        return r.returncode, out

    def push(self, data, dest, mode='755', try_fast=True):
        if isinstance(data, str):
            data = data.encode('utf-8')
        elif isinstance(data, Path):
            data = data.read_bytes()
        data = bytes(data)
        sha = hashlib.sha256(data).hexdigest()
        b64 = base64.b64encode(gzip.compress(data, mtime=0)).decode()
        tmp = f'{dest}.push'
        self.exec(f': > {tmp}.b64')
        for i in range(0, len(b64), 4000):
            part = b64[i:i + 4000]
            self.exec(f"printf '%s' '{part}' >> {tmp}.b64")
        rc, out = self.exec(f'base64 -d {tmp}.b64 | gzip -d > {tmp} && echo "{sha}  {tmp}" | sha256sum -c - && chmod {mode} {tmp} && mv -f {tmp} {dest} && rm -f {tmp}.b64', 60)
        if rc != 0:
            raise IOError(f'adb push verify failed for {dest}: {out}')
        return sha

    def pull(self, path, maxbytes=16 << 20):
        rc, out = self.exec(f'test -f {path} && stat -c %s {path} && sha256sum {path}', 30)
        if rc != 0:
            raise FileNotFoundError(path)
        lines = out.strip().splitlines()
        size = int(lines[0].strip())
        sha = lines[1].split()[0]
        cmd = f'tail -c {maxbytes} {path} | base64' if size > maxbytes else f'base64 {path}'
        r = subprocess.run(self.base + ['exec-out', cmd], capture_output=True, timeout=120)
        data = base64.b64decode(re.sub(rb'[^A-Za-z0-9+/=]', b'', r.stdout))
        if size <= maxbytes and hashlib.sha256(data).hexdigest() != sha:
            raise IOError('adb pull sha mismatch')
        return data


def open_link(port=None, adb=False, adb_serial=None):
    if adb:
        try:
            return AdbLink(adb_serial)
        except (OSError, RuntimeError, subprocess.SubprocessError) as e:
            raise RuntimeError(
                f'Could not connect over ADB: {e}\n'
                'Check that `adb devices` lists the headset, or omit --adb to use the USB serial console.'
            ) from None
    all_ports = list_serial_ports()
    chosen = port
    if not chosen or chosen.upper() == 'AUTO':
        chosen, non_bt = find_quest_port('COM5', all_ports)
        if not non_bt:
            present = ', '.join(f'{d} ({n})' for d, _, n in all_ports) or 'none'
            raise RuntimeError(
                'No Quest USB serial port found on this PC.\n'
                f'  Present COM ports: {present}\n'
                '  Only Bluetooth COM ports exist while the USB-C DATA cable is unplugged.\n'
                '  Fix: boot the headset into your 5cbc7f6 SteamOS image, plug a USB-C data cable\n'
                '  between the headset and this PC, check Device Manager for the new COM port,\n'
                '  then re-run (or pass --port COMx explicitly, or --adb if ADB is enabled).'
            )
        print(f'[link] serial ports (non-Bluetooth): {[(p[0], p[2]) for p in non_bt]} -> using {chosen}', flush=True)
    try:
        return SerialLink(chosen)
    except OSError as e:
        present = ', '.join(d for d, _, _ in all_ports) or 'none'
        raise RuntimeError(
            f'Could not open serial port {chosen}: {e}\n'
            f'  Present COM ports: {present}\n'
            '  Pass the right port with --port COMx (e.g. --port COM5), or omit --port for auto-detect.'
        ) from None
