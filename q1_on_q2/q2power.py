#!/usr/bin/env python3
"""Quest 2 SteamOS power control over USB serial (the `adb reboot -p` / `adb reboot` / `adb reboot bootloader` equivalents).

Why serial instead of adb:
  This SteamOS image deliberately masks adbd.service / adbd-pre.service / adbd-post.service to /dev/null
  (desk-358): the ADB NCM USB gadget's configfs teardown oopsed in ncm_free_inst at shutdown and hung reboots.
  Root shell over USB ACM serial (ttyGS0) is already working and never touches that broken ADB gadget.

Safety:
  - PC-side only. Never flashes or writes to any partition, never touches Q2LOGS (D:\\), never touches Meta firmware.
  - Refuses to send power commands to a serial shell unless /proc/cmdline looks like our Q2 SteamOS build
    (contains `q2_rootdev=` or `hollywood`) and `id -u` is 0 (override with --allow-any).
  - Disables panic->reboot sysctls and stops q2-testguard before shutdown so a shutdown-time driver hiccup
    halts/powers off instead of immediately rebooting the headset.
  - Never opens /dev/watchdog.

Usage:
  python q2power.py off                     # clean systemctl poweroff (with kernel poweroff fallback)
  python q2power.py off --force             # immediate kernel poweroff (SysRq s -> u -> reboot(POWER_OFF)), skips userspace hangs
  python q2power.py reboot                  # adb reboot equivalent
  python q2power.py bootloader              # adb reboot bootloader equivalent (straight to fastboot)
  python q2power.py off --port COM6          # pick a specific COM port
  python q2power.py off --dry-run            # print what would run without opening serial
"""
import argparse
import ctypes
import re
import secrets
import sys
import time
import winreg
from ctypes import wintypes
from pathlib import Path

# Exact UAPI constants from include/uapi/linux/reboot.h
LINUX_REBOOT_MAGIC1 = 0xFEE1DEAD
LINUX_REBOOT_MAGIC2 = 672274793
LINUX_REBOOT_CMD_RESTART = 0x01234567
LINUX_REBOOT_CMD_POWER_OFF = 0x4321FEDC
LINUX_REBOOT_CMD_RESTART2 = 0xA1B2C3D4
SYS_REBOOT_AARCH64 = 142


class ChargeParkError(RuntimeError):
    """The serial shell belongs to the non-systemd off-mode charger park, not SteamOS."""


class DCB(ctypes.Structure):
    _fields_ = [
        ('DCBlength', wintypes.DWORD),
        ('BaudRate', wintypes.DWORD),
        ('flags', wintypes.DWORD),
        ('wReserved', wintypes.WORD),
        ('XonLim', wintypes.WORD),
        ('XoffLim', wintypes.WORD),
        ('ByteSize', ctypes.c_ubyte),
        ('Parity', ctypes.c_ubyte),
        ('StopBits', ctypes.c_ubyte),
        ('XonChar', ctypes.c_char),
        ('XoffChar', ctypes.c_char),
        ('ErrorChar', ctypes.c_char),
        ('EofChar', ctypes.c_char),
        ('EvtChar', ctypes.c_char),
        ('wReserved1', wintypes.WORD),
    ]


class COMMTIMEOUTS(ctypes.Structure):
    _fields_ = [
        ('ReadIntervalTimeout', wintypes.DWORD),
        ('ReadTotalTimeoutMultiplier', wintypes.DWORD),
        ('ReadTotalTimeoutConstant', wintypes.DWORD),
        ('WriteTotalTimeoutMultiplier', wintypes.DWORD),
        ('WriteTotalTimeoutConstant', wintypes.DWORD),
    ]


def _kernel32():
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                              wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    k.CreateFileW.restype = wintypes.HANDLE
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    k.CloseHandle.restype = wintypes.BOOL
    k.GetCommState.argtypes = [wintypes.HANDLE, ctypes.POINTER(DCB)]
    k.GetCommState.restype = wintypes.BOOL
    k.SetCommState.argtypes = [wintypes.HANDLE, ctypes.POINTER(DCB)]
    k.SetCommState.restype = wintypes.BOOL
    k.SetCommTimeouts.argtypes = [wintypes.HANDLE, ctypes.POINTER(COMMTIMEOUTS)]
    k.SetCommTimeouts.restype = wintypes.BOOL
    k.SetupComm.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD]
    k.SetupComm.restype = wintypes.BOOL
    k.PurgeComm.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k.PurgeComm.restype = wintypes.BOOL
    k.EscapeCommFunction.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k.EscapeCommFunction.restype = wintypes.BOOL
    k.ReadFile.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
                          ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
    k.ReadFile.restype = wintypes.BOOL
    k.WriteFile.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
                           ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
    k.WriteFile.restype = wintypes.BOOL
    return k


def list_serial_ports():
    """Return [(com, pnp, friendly)] for all present non-virtual COM ports via winreg (~2 ms)."""
    meta = {}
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
                up = (pnp + ' ' + str(devpath) + ' ' + str(friendly)).upper()
                if 'BTHENUM' in up or 'BTHMODEM' in up or 'BLUETOOTH' in up:
                    continue
                out.append((str(com), pnp, friendly))
    except OSError:
        pass
    out.sort(key=lambda t: int(t[0][3:]) if t[0][3:].isdigit() else 9999)
    return out


def pick_port(preferred=None):
    """Pick the Quest USB serial port.

    - Explicit `preferred` COM port is honored as requested.
    - Otherwise ONLY an exact ACM gadget port (VID_1D6B&PID_0104) is auto-selected.
    - Returns (None, ports) if no Quest ACM port is present — NEVER auto-picks another COM port
      (another COM port could belong to an unrelated USB-serial adapter).
    """
    ports = list_serial_ports()
    if preferred:
        for com, pnp, name in ports:
            if com.upper() == preferred.upper():
                return com, ports
        return preferred.upper(), ports
    for com, pnp, name in ports:
        if 'VID_1D6B&PID_0104' in pnp.upper():
            return com, ports
    return None, ports


def clean_tty(raw):
    raw = re.sub(rb'\x1b\[[0-9;?]*[a-zA-Z]', b'', raw)
    raw = re.sub(rb'\x1b\][^\x07]*\x07', b'', raw)
    raw = raw.replace(b'\r', b'')
    s = raw.decode('utf-8', 'replace')
    return ''.join(c for c in s if c in '\n\t' or ord(c) >= 32)


class SerialShell:
    def __init__(self, port):
        self.port = port
        self.k = _kernel32()
        self.h = None
        self.power_sent = False
        path = '\\\\.\\' + port if not port.startswith('\\\\') else port
        h = self.k.CreateFileW(path, 0x80000000 | 0x40000000, 0, None, 3, 0, None)
        if h == wintypes.HANDLE(-1).value or h is None or h == -1:
            err = ctypes.get_last_error() or self.k.GetLastError()
            raise OSError(f'Cannot open {port} (CreateFile error {err}: {"busy" if err == 5 else "not present"})')
        self.h = h
        dcb = DCB()
        dcb.DCBlength = ctypes.sizeof(DCB)
        if not self.k.GetCommState(h, ctypes.byref(dcb)):
            self.close(restore=False)
            raise OSError('GetCommState failed')
        dcb.BaudRate = 115200
        dcb.ByteSize = 8
        dcb.Parity = 0
        dcb.StopBits = 0
        dcb.flags = 0x1 | 0x10 | 0x1000
        if not self.k.SetCommState(h, ctypes.byref(dcb)):
            self.close(restore=False)
            raise OSError('SetCommState failed')
        self.k.EscapeCommFunction(ctypes.c_void_p(h), 3)
        self.k.EscapeCommFunction(ctypes.c_void_p(h), 5)
        to = COMMTIMEOUTS(50, 0, 200, 0, 3000)
        self.k.SetCommTimeouts(h, ctypes.byref(to))
        self.k.SetupComm(h, 65536, 65536)
        self.k.PurgeComm(h, 0x0004 | 0x0008 | 0x0001 | 0x0002)
        self._write(b'\x03\x03')
        time.sleep(0.25)
        self._read_avail()
        self._write(b'q\r')
        time.sleep(0.2)
        self._read_avail()
        self._write(b'\r')
        time.sleep(0.25)
        self._read_avail()
        self.exec('stty -echo; export PS1="$ " PAGER=cat SYSTEMD_PAGER=cat LESS=-F TERM=dumb; cd /', timeout=10)
        self._read_avail()

    def close(self, restore=None):
        if self.h:
            if restore is None:
                restore = not self.power_sent
            if restore:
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
            ok = self.k.WriteFile(ctypes.c_void_p(self.h), chunk, len(chunk), ctypes.byref(nw), None)
            if not ok:
                raise OSError(f'WriteFile failed err={ctypes.get_last_error()}')
            pos += nw.value or 0
            if nw.value == 0:
                time.sleep(0.005)

    def _read_avail(self):
        out = bytearray()
        buf = ctypes.create_string_buffer(16384)
        while True:
            nr = wintypes.DWORD(0)
            ok = self.k.ReadFile(ctypes.c_void_p(self.h), buf, len(buf), ctypes.byref(nr), None)
            if not ok or nr.value == 0:
                break
            out.extend(buf.raw[:nr.value])
            if nr.value < len(buf):
                break
        return bytes(out)

    def exec(self, cmd, timeout=15):
        assert '\n' not in cmd and '\r' not in cmd
        tag = secrets.token_hex(6)
        end = re.compile(rb'__' + tag.encode() + rb'_(\d+)__')
        payload = cmd + "; printf '\\n__%s%s_%s__\\n' " + tag[:6] + ' ' + tag[6:] + ' "$?"\r'
        assert len(payload) < 1900, f'command too long ({len(payload)})'
        self._write(payload.encode('ascii'))
        data = bytearray()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            b = self._read_avail()
            if b:
                data.extend(b)
            m = end.search(data)
            if m:
                return int(m.group(1)), clean_tty(bytes(data[:m.start()])).strip()
            time.sleep(0.03)
        raise TimeoutError(f'Timed out waiting for shell: {cmd[:60]}')


def shell_is_charge_park(sh):
    """Detect the early-init charge-park shell without sending it any power/systemd command."""
    rc, out = sh.exec("if [ -f /run/q2-charge-park ]; then echo Q2_CHARGE_PARK; fi")
    return rc == 0 and 'Q2_CHARGE_PARK' in out


def verify_q2_shell(sh, allow_any=False):
    rc, cmdline = sh.exec('cat /proc/cmdline')
    rc2, uid = sh.exec('id -u')
    is_root = uid.strip() == '0'
    looks_q2 = ('q2_rootdev=' in cmdline) or ('hollywood' in cmdline)
    if not is_root:
        raise RuntimeError(f'Serial shell is not root (id -u returned {uid!r}). Refusing to send power commands.')
    if not looks_q2 and not allow_any:
        raise RuntimeError(
            'This serial port did not report a Q2 SteamOS kernel cmdline '
            f'(got {cmdline[:120]!r}). Refusing to power it off (use --allow-any to override).'
        )
    if shell_is_charge_park(sh):
        raise ChargeParkError('Quest 2 is already in off-mode charger park; no systemd or poweroff command is needed.')
    return cmdline


def build_pre_shutdown_cmd():
    # Runtime-only hardening against "shutdown turns into a reboot":
    #  - panic=0 / panic_on_oops=0 so a driver oops during teardown does NOT panic-reboot
    #  - stop q2-testguard so its D-state sysrq-b watchdog cannot hard-reboot mid-shutdown
    #  - /tmp/q2steam-stopping tells init's Steam launcher loop NOT to relaunch Steam
    return (
        'touch /tmp/q2steam-stopping 2>/dev/null; '
        'systemctl stop q2-testguard.service >/dev/null 2>&1 || true; '
        'echo 0 > /proc/sys/kernel/panic 2>/dev/null || true; '
        'echo 0 > /proc/sys/kernel/panic_on_oops 2>/dev/null || true; '
        'echo 0 > /proc/sys/kernel/panic_on_warn 2>/dev/null || true; '
        'echo 1 > /proc/sys/kernel/sysrq 2>/dev/null || true; '
        'sync'
    )


def direct_reboot_cmd(cmd_const, arg_bytes=None):
    """Shell line running reboot(2) via raw syscall(SYS_reboot=142, magic1, magic2, cmd, arg) on aarch64.

    Target glibc's reboot() takes ONE argument (`int cmd`): disassembly at libc.so.6 0xe6c60 sets
    x0=0xFEE1DEAD, x1=0x28121969, x2=sxtw(w0), x8=142 and executes `svc #0` (x3 arg left untouched).
    So calling glibc reboot with 4 arguments put caller's 1st arg (0xFEE1DEAD) into `cmd`, which hits
    kernel `switch (cmd)` default -> -EINVAL (kernel/reboot.c:343-388), and callers ignored the return value
    (or in Q2POWER_NOW_SH bootloader exited 0 doing nothing).
    Using libc.syscall with explicit ctypes.c_long arguments passes all 5 arguments in x0..x4.

    arg_bytes: for CMD_RESTART2 pass b'bootloader' (or b'' for normal restart2). CMD_RESTART2 with None
    is normalized to b'' so strncpy_from_user never receives NULL (-EFAULT).
    """
    cmd_const = int(cmd_const)
    if cmd_const == LINUX_REBOOT_CMD_RESTART2 and arg_bytes is None:
        arg_bytes = b''
    if arg_bytes is None:
        arg_expr = 'ctypes.c_long(0)'
    else:
        b = bytes(arg_bytes)
        if len(b) > 255 or any(c < 32 or c > 126 for c in b):
            raise ValueError(f'invalid restart argument bytes: {b!r}')
        # Integer byte list -> zero quote/backslash characters inside outer "..." shell string
        arg_expr = f'ctypes.c_char_p(bytes({list(b)}))'
    py = (
        'import ctypes,sys;libc=ctypes.CDLL(None,use_errno=True);'
        'libc.syscall.restype=ctypes.c_long;'
        f'r=libc.syscall(ctypes.c_long({SYS_REBOOT_AARCH64}),ctypes.c_long({LINUX_REBOOT_MAGIC1}),'
        f'ctypes.c_long({LINUX_REBOOT_MAGIC2}),ctypes.c_long({cmd_const}),{arg_expr});'
        "r!=0 and (sys.stderr.write('reboot syscall failed errno='+str(ctypes.get_errno())+chr(10)),sys.exit(1))"
    )
    assert '"' not in py and '\\' not in py and '\n' not in py
    assert '.reboot(' not in py
    return f'/usr/bin/python3 -c "{py}"'


def kernel_sysrq_poweroff_cmd():
    # SysRq 's' syncs and 'u' remounts filesystems read-only so btrfs/ext4 are clean; then issue
    # reboot(2) LINUX_REBOOT_CMD_POWER_OFF -> kernel_power_off() -> pm_power_off (do_msm_poweroff, PS_HOLD).
    # (kernel/reboot.c:361-362 calls kernel_power_off() directly; does not depend on SysRq 'o' registration
    #  and does not depend on broken 1-arg glibc reboot().)
    return (
        'sync; '
        'echo 1 > /proc/sys/kernel/sysrq; '
        'echo s > /proc/sysrq-trigger; sleep 1; '
        'echo u > /proc/sysrq-trigger; sleep 1; '
        + direct_reboot_cmd(LINUX_REBOOT_CMD_POWER_OFF, None)
    )


def open_with_retry(port, wait_port):
    deadline = time.monotonic() + wait_port
    last_err = None
    while True:
        try:
            return SerialShell(port)
        except OSError as e:
            last_err = e
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.8)


def present_coms():
    return {c.upper() for c, _, _ in list_serial_ports()}


def find_quest_vid_ports():
    """Present USB serial ports for the booted SteamOS ACM gadget (VID_1D6B&PID_0104)."""
    return {c.upper() for c, pnp, n in list_serial_ports() if 'VID_1D6B&PID_0104' in pnp.upper()}


def find_charge_park_ports():
    """Present early-init charger-park ACM ports (VID_1D6B&PID_0105), a successful off-state endpoint."""
    return {c.upper() for c, pnp, n in list_serial_ports() if 'VID_1D6B&PID_0105' in pnp.upper()}


def watch_disconnect_and_stayoff(port, timeout_s, stayoff_s):
    """Watch winreg (no COM open) until port drops, then watch that it doesn't reappear."""
    pu = port.upper()
    t0 = time.monotonic()
    print(f'Waiting up to {timeout_s:.0f}s for {port} to drop (headset shutting down)...')
    dropped = False
    while time.monotonic() - t0 < timeout_s:
        coms = present_coms()
        if pu not in coms:
            dropped = True
            dt = time.monotonic() - t0
            print(f'[{dt:5.1f}s] USB serial {port} is gone — kernel entered device shutdown / power-off.')
            break
        time.sleep(0.5)

    if not dropped:
        return False

    t1 = time.monotonic()
    print(f'Watching {stayoff_s:.0f}s to make sure it STAYS powered off (does not re-boot)...')
    while time.monotonic() - t1 < stayoff_s:
        coms = present_coms()
        parks = find_charge_park_ports()
        if parks:
            dt = time.monotonic() - t0
            print(f'[{dt:5.1f}s] Quest 2 reached off-mode charger park ({sorted(parks)}); leaving it parked.')
            return True
        qvid = find_quest_vid_ports()
        if pu in coms or qvid:
            dt = time.monotonic() - t0
            back = sorted({pu} & coms | qvid)
            print(f'[{dt:5.1f}s] WARNING: USB serial re-appeared ({back}) — the headset restarted.')
            return False
        time.sleep(0.5)
    return True


def run_off(args):
    port, _ = pick_port(args.port)
    print(f'Target serial port: {port}')
    if args.dry_run:
        print('Pre-shutdown:', build_pre_shutdown_cmd())
        print('Clean cmd: systemctl poweroff (detached)')
        print('Force fallback cmd:', kernel_sysrq_poweroff_cmd())
        return 0
    parks = find_charge_park_ports()
    if parks and not port:
        print(f'SUCCESS: Quest 2 is already in off-mode charger park ({sorted(parks)}); no power command sent.')
        return 0
    if not port:
        print('ERROR: No Quest ACM serial port (VID_1D6B&PID_0104) present and no --port given; refusing to guess a COM port.')
        return 3

    # Step 1: clean systemd poweroff (unless --force)
    if not args.force:
        try:
            with open_with_retry(port, args.wait_port) as sh:
                verify_q2_shell(sh, args.allow_any)
                sh.exec(build_pre_shutdown_cmd(), timeout=15)
                print('Sending clean `systemctl poweroff` (lets Steam save settings & unmount btrfs)...')
                sh.power_sent = True
                sh._write(b'systemctl poweroff\r')
        except ChargeParkError as e:
            print(f'SUCCESS: {e}')
            return 0
        except Exception as e:
            print(f'Could not run systemctl poweroff cleanly over serial: {e}')
            print('Falling back to direct kernel poweroff (SysRq sync -> remount-RO -> poweroff)...')
            return do_force_poweroff(port, args)

        if watch_disconnect_and_stayoff(port, args.timeout, args.stayoff):
            print('\nSUCCESS: Quest 2 powered off cleanly and stayed off.')
            print('Tip: unplug the USB-C cable from the headset before putting it away — plugging USB power back in can wake it.')
            return 0

        # Clean poweroff either never dropped USB, or headset rebooted during shutdown.
        if not args.no_fallback:
            print('\nClean poweroff did not stay off — running direct kernel poweroff syscall fallback now.')
            print('(If it already rebooted, this will shut down the fresh boot immediately once serial is back.)')
            return do_force_poweroff(port, args, wait_boot=True)

        print('\nClean poweroff did not stay powered off. Try `POWER_OFF.bat --force` and unplug USB-C from the headset right after.')
        return 2

    return do_force_poweroff(port, args)


def do_force_poweroff(port, args, wait_boot=False):
    # Try specified port (or VID port) first, then ONLY other present Quest VID_1D6B&PID_0104 ports.
    # Never open arbitrary non-Quest COM ports (could belong to other hardware).
    deadline = time.monotonic() + (45 if wait_boot else args.wait_port)
    while time.monotonic() < deadline:
        vid_ports = sorted(find_quest_vid_ports())
        order = []
        if port:
            order.append(port.upper())
        for c in vid_ports:
            if c not in order:
                order.append(c)
        for p in order:
            try:
                with SerialShell(p) as sh:
                    verify_q2_shell(sh, args.allow_any)
                    sh.exec('touch /tmp/q2steam-stopping 2>/dev/null; '
                            'echo 0 > /proc/sys/kernel/panic 2>/dev/null || true; '
                            'echo 0 > /proc/sys/kernel/panic_on_oops 2>/dev/null || true; '
                            'systemctl stop q2-testguard.service >/dev/null 2>&1 || true', timeout=10)
                    print(f'Sending immediate kernel power-off (sync + remount RO + reboot(POWER_OFF) syscall) on {p}...')
                    sh.power_sent = True
                    sh._write(kernel_sysrq_poweroff_cmd().encode('ascii') + b'\r')
                    time.sleep(2.5)
                    port = p
                    break
            except ChargeParkError as e:
                print(f'SUCCESS: {e}')
                return 0
            except Exception:
                continue
        else:
            time.sleep(1.0)
            continue
        break
    else:
        print(f'ERROR: Could not reach a Q2 root serial shell to force power off ({port} and Quest VID ports tried).')
        print('If the headset is completely frozen: hold Power + Volume Down for ~10 s to get to the bootloader')
        print('(that is a hard reset, not a clean power-off), or unplug USB and let it sit.')
        return 3

    if watch_disconnect_and_stayoff(port, args.timeout, args.stayoff):
        print('\nSUCCESS: Quest 2 powered off via kernel power-off and stayed off.')
        print('Unplug the USB-C cable from the headset now so USB power does not turn it back on.')
        return 0
    print('\nIt still re-enumerated on USB or never dropped USB. If USB-C is plugged into a charger/PC, unplug it and tell me.')
    return 2


def run_reboot_like(args, mode):
    port, _ = pick_port(args.port)
    force = bool(getattr(args, 'force', False))
    label = 'reboot' if mode == 'reboot' else 'reboot to bootloader (fastboot)'
    print(f'Target: {label} via {port}')

    if mode == 'bootloader':
        # Clean systemd path is proven end-to-end on target systemd 257.7: systemctl writes
        # /run/systemd/reboot-param=bootloader, systemd-shutdown calls syscall(142,...,RESTART2,"bootloader").
        # Fallback (--force) uses direct raw syscall(142, MAGIC1, MAGIC2, RESTART2, "bootloader").
        cmd_str = direct_reboot_cmd(LINUX_REBOOT_CMD_RESTART2, b'bootloader') if force else 'systemctl reboot --reboot-argument=bootloader'
    else:
        cmd_str = direct_reboot_cmd(LINUX_REBOOT_CMD_RESTART, None) if force else 'systemctl reboot'

    if args.dry_run:
        print('Pre:', build_pre_shutdown_cmd())
        print('Cmd:', cmd_str)
        return 0

    if not port:
        print('ERROR: No Quest ACM serial port (VID_1D6B&PID_0104) present and no --port given; refusing to guess a COM port.')
        return 3

    fb_exe = None
    if mode == 'bootloader':
        import shutil
        import subprocess
        fb_exe = shutil.which('fastboot')
        if not fb_exe:
            print('ERROR: `fastboot` not found on PATH; refusing to reboot into bootloader without a way to verify fastboot arrival.')
            return 4

    with open_with_retry(port, args.wait_port) as sh:
        verify_q2_shell(sh, args.allow_any)
        sh.exec(build_pre_shutdown_cmd(), timeout=15)
        sh.power_sent = True
        print('Sending: ' + cmd_str)
        sh._write(cmd_str.encode('ascii') + b'\r')
        time.sleep(2.0)

    if mode == 'bootloader':
        bootloader_timeout = float(getattr(args, 'bootloader_timeout', 60.0))
        print(f'Polling `fastboot devices` for up to {bootloader_timeout:.0f}s to confirm arrival at bootloader...')
        t0 = time.monotonic()
        saw_drop = False
        while time.monotonic() - t0 < bootloader_timeout:
            try:
                r = subprocess.run([fb_exe, 'devices'], capture_output=True, text=True, timeout=5)
                out = (r.stdout or '').strip()
                if r.returncode == 0 and out:
                    print(f'Fastboot device detected:\n{out}')
                    return 0
            except Exception:
                pass
            coms = present_coms()
            if port.upper() not in coms and not saw_drop:
                saw_drop = True
                print(f'[{time.monotonic() - t0:5.1f}s] Serial {port} dropped; waiting for fastboot USB...')
            time.sleep(0.8)
        print(f'ERROR: Timed out after {bootloader_timeout:.0f}s — no fastboot device enumerated in `fastboot devices`.')
        return 1

    reboot_timeout = float(getattr(args, 'reboot_timeout', 120.0))
    print(f'Watching for {port} to drop and come back (up to {reboot_timeout:.0f}s)...')
    t0 = time.monotonic()
    saw_drop = False
    while time.monotonic() - t0 < reboot_timeout:
        coms = present_coms()
        if port.upper() not in coms:
            if not saw_drop:
                print(f'[{time.monotonic() - t0:5.1f}s] USB serial dropped.')
            saw_drop = True
        else:
            if saw_drop and time.monotonic() - t0 > 5:
                print(f'[{time.monotonic() - t0:5.1f}s] Headset is back on USB ({port}).')
                return 0
        time.sleep(0.5)
    print(f'ERROR: Timed out after {reboot_timeout:.0f}s waiting for serial to drop and return — check the headset screen.')
    return 1


def main():
    ap = argparse.ArgumentParser(
        description='Power off / reboot Quest 2 SteamOS over USB serial root shell (adb reboot -p equivalent).',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            'Examples:\n'
            '  POWER_OFF.bat                         # clean power off (double-clickable)\n'
            '  POWER_OFF.bat --force                 # instant kernel power off (sync + remount RO first)\n'
            '  POWER_OFF.bat --port COM6             # force specific COM port\n'
            '  REBOOT_Q2.bat                         # adb reboot equivalent\n'
            '  BOOTLOADER_Q2.bat                     # adb reboot bootloader equivalent\n'
        ),
    )
    ap.add_argument('action', nargs='?', default='off', choices=['off', 'poweroff', 'reboot', 'bootloader'],
                    help='off (default), reboot, or bootloader')
    ap.add_argument('--port', help='Specific COM port (default: auto-detect VID_1D6B&PID_0104 only, never guesses other COM ports)')
    ap.add_argument('--force', action='store_true',
                    help='Skip systemctl and call kernel poweroff/reboot directly via reboot(2) syscall after syncing filesystems')
    ap.add_argument('--no-fallback', action='store_true',
                    help='Do not fall back to direct kernel poweroff if systemctl poweroff hangs')
    ap.add_argument('--bootloader-timeout', type=float, default=60.0, help='Seconds to wait for fastboot device after bootloader reboot (default 60)')
    ap.add_argument('--reboot-timeout', type=float, default=120.0, help='Seconds to wait for serial drop+return after reboot (default 120)')
    ap.add_argument('--timeout', type=float, default=40.0, help='Seconds to wait for USB serial to drop (default 40)')
    ap.add_argument('--stayoff', type=float, default=40.0, help='Seconds to verify headset stays off (default 40)')
    ap.add_argument('--wait-port', type=float, default=25.0, help='Seconds to retry opening a busy serial port (default 25)')
    ap.add_argument('--allow-any', action='store_true', help='Skip Q2 cmdline check (still requires root shell)')
    ap.add_argument('--dry-run', action='store_true', help='Print commands without touching serial')
    args = ap.parse_args()

    try:
        if args.action in ('off', 'poweroff'):
            return run_off(args)
        return run_reboot_like(args, args.action)
    except KeyboardInterrupt:
        print('\nCancelled by user.')
        return 130
    except Exception as e:
        print(f'\nERROR: {e}')
        print('If no serial port is found:')
        print('  - On the current RAM boot: make sure the USB-C cable from the headset is plugged into this PC (COM6).')
        print('  - On a normal production boot: hold both volume buttons together for 2-3 s to start PC mode (root serial).')
        return 1


if __name__ == '__main__':
    sys.exit(main())
