#!/usr/bin/env python3
"""Build (OFFLINE ONLY - never flashes) a boot_a-only persistent image with full power-button / shutdown fixes.

Base = exact same inputs as package_boot_a.py:
  final_5cbc_20261225_141941/boot_steamos.img (sha256 db5f9c09...) + final_prod_210 init (sha256 de36986d...)
  + package_boot_a.patch_init (Q1-Touch driver/JSONs + island scripts).

Additional fixes layered ONLY in `init` (+ /sbin/q2gptfix_boot_a binary inside ramdisk):
  1. Power button (`q2buttons` on userdata, written by init every boot):
       - hold 3.5 s (while still held, well below the 10 s PMIC hard-reset) -> `systemctl poweroff` with ONE direct
         reboot(2) POWER_OFF syscall fallback (no SysRq 'o' loops, NOT Steam power menu / sleep).
       - short press (<3.5 s) -> Steam power menu (steam://longpowerpress), never the broken sleep path.
       - force our handler instead of Valve's steamos-powerbuttond (opt back in via /var/lib/q2/use_valve_powerbuttond).
       - volume buttons +-5% and both-volume-buttons-2s PC mode (q2usbpc) completely untouched.
  2. Steam's own power menu Shut Down / Restart actually power off / reboot:
       - /var/lib/q2/steamsentinel enabled by default (opt out: /var/lib/q2/nosteamsentinel).
  3. Shutdown hooks (`q2-powerguard.service`) so power-off never turns into a reboot:
       - stops q2-testguard (its D-state sysrq-b watchdog could hard-reboot mid-shutdown),
       - sets panic=0 / panic_on_oops=0 / panic_on_warn=0, touches /tmp/q2steam-stopping, syncs,
       - leaves stock systemd watchdog settings completely untouched (and removes any v1 q2-powerguard.conf drop-in).
       - /tmp/q2steam-stopping explicitly removed at every boot in init so it can never block Steam autostart.
  4. Always-on USB ACM serial root shell (`q1q2-serial.service`, VID_1D6B&PID_0104 on ttyGS0):
       - pure serial gadget (NO Q2LOGS mass storage, never writes D:\\, adbd stays masked),
       - POWER_OFF.bat / REBOOT_Q2.bat / BOOTLOADER_Q2.bat work without holding volume buttons,
       - re-binds UDC automatically if q2usbpc borrows the port and releases it.
  5. GPT `boot_a` attribute fix (verified q2gptfix_boot_a helper, sha256 2156e4cf...):
       - runs late in init (after UFS probe, with 15x1s retry loop - NOT at t=2s before `/sys/class/block` exists!) AND via
         `q2-gptfix.service` after boot: sets ONLY boot_a's 8-byte GPT Attributes field to 0x0077000000000000
         (prio=7, tries=7, bits 48,49,50,52,53,54) in primary + backup GPT.
       - Hardened freestanding helper: full primary+backup preflight (magic, hdr size, header & table CRC32, LBA links
         incl. alternate_lba at +32, non-overlap, exact UTF-16 `boot_a` name at entry+56, sysfs LBA/size cross-check)
         BEFORE any pwrite; refuses on duplicate/ambiguous internal boot_a or USB/dm/virtual candidates; verifies
         fstat S_IFBLK and st_rdev major:minor against parent whole disk; mknodat uses __NR_mknodat=33; no-op makes
         zero writes; readback verifies ONLY the 8-byte attr field and header/table CRC32 fields changed.
         Never touches misc, never changes LBA/size/GUID/name.
  6. Fix Q1-Touch `Touch JSONs missing` packaging bug seen live: copy /usr/share/q2vr/q1q2_touch/*.json from initramfs
     into $NR/usr/share/q2vr/q1q2_touch/ (on userdata rootfs) so q2vrtest finds them after switch_root.
  7. On-headset convenience command `/usr/local/bin/q2power-now` (off | reboot | bootloader) for the xterm root shell:
       - clean `systemctl poweroff` / `systemctl reboot` / `systemctl reboot --reboot-argument=bootloader` first;
       - single raw `syscall(142, MAGIC1, MAGIC2, CMD, arg)` fallback (glibc `reboot` is 1-arg: it put `0xFEE1DEAD` into `cmd` and failed `-EINVAL`).
  8. Off-mode charge park for `androidboot.mode=charger` (bootloader boots kernel on USB VBUS insertion after poweroff):
       - exact-token match early in init BEFORE display/rootfs mount: blanks backlight/fb, stays in USB peripheral mode
         with ACM serial console (VID_1D6B&PID_0104 on ttyGS0), never switch_roots and never power-cycles/reboots.
       - Explicit opt-in to boot SteamOS anyway: cmdline token `q2_boot_charger_os=1` or file `/tmp/q2-force-boot-os`.

Safety invariants preserved & asserted: kernel/cmdline/tail byte-identical, all untouched cpio entries byte-identical,
nobench & island_nopc kept, no autopc/diagpc/Q2DIAGPC, no nosteamframeid, adbd stays masked, pinned trackingservice sha256,
firmware guard strings in libq2island.so, wlan.ko vermagic matches kernel, size <= 80 MiB.
"""
import argparse
import ast
import gzip
import hashlib
import io
import json
import subprocess
import sys
import tarfile
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
ROOT = BASE.parent
sys.path.insert(0, str(BASE))
import package_boot_a as pba
from make_pkg import sh_check
# Use the EXACT serial script proven live on this headset (bound UDC -> COM6 at kernel t=10.47s in ram_q1q2_serial):
from make_ram_serial_img import SERIAL_SH as _PROVEN_SERIAL_SH

BASH = r'C:\Program Files\Git\bin\bash.exe'
sha = lambda b: hashlib.sha256(b).hexdigest()

GPTFIX_BIN = pba.GPTFIX_BIN
GPTFIX_SHA = pba.GPTFIX_SHA

SERIAL_SH = _PROVEN_SERIAL_SH

POWERGUARD_SH = r"""#!/bin/sh
# Runs on shutdown/reboot/halt via q2-powerguard.service (ExecStop before shutdown.target).
# Stops testguard and panic->reboot paths so a shutdown-time driver hiccup halts/powers off instead of rebooting.
/usr/bin/systemctl stop q2-testguard.service >/dev/null 2>&1 || true
echo 0 > /proc/sys/kernel/panic 2>/dev/null || true
echo 0 > /proc/sys/kernel/panic_on_oops 2>/dev/null || true
echo 0 > /proc/sys/kernel/panic_on_warn 2>/dev/null || true
echo 1 > /proc/sys/kernel/sysrq 2>/dev/null || true
touch /tmp/q2steam-stopping 2>/dev/null || true
sync
exit 0
"""

def _raw_reboot_py(cmd_const, arg_bytes=None):
    """Self-contained python3 -c body calling libc.syscall(142, ...) (glibc reboot() is 1-arg, broken for 4 args)."""
    if arg_bytes is None:
        arg_expr = 'ctypes.c_long(0)'
    else:
        b = bytes(arg_bytes)
        assert len(b) <= 255 and all(32 <= c <= 126 for c in b)
        arg_expr = f'ctypes.c_char_p(bytes({list(b)}))'
    py = (
        'import ctypes,sys;libc=ctypes.CDLL(None,use_errno=True);'
        'libc.syscall.restype=ctypes.c_long;'
        f'r=libc.syscall(ctypes.c_long(142),ctypes.c_long(4276215469),ctypes.c_long(672274793),'
        f'ctypes.c_long({int(cmd_const)}),{arg_expr});'
        "r!=0 and (sys.stderr.write('reboot syscall failed errno='+str(ctypes.get_errno())+chr(10)),sys.exit(1))"
    )
    assert '"' not in py and '\\' not in py and '.reboot(' not in py
    return py


Q2POWER_NOW_SH = (
    '#!/bin/sh\n'
    '# On-headset power command for xterm root shell: q2power-now [off|reboot|bootloader]\n'
    'ACT="${1:-off}"\n'
    '_prep() {\n'
    '  touch /tmp/q2steam-stopping 2>/dev/null || true\n'
    '  systemctl stop q2-testguard.service >/dev/null 2>&1 || true\n'
    '  echo 0 > /proc/sys/kernel/panic 2>/dev/null || true\n'
    '  echo 0 > /proc/sys/kernel/panic_on_oops 2>/dev/null || true\n'
    '  echo 0 > /proc/sys/kernel/panic_on_warn 2>/dev/null || true\n'
    '  sync\n'
    '}\n'
    'case "$ACT" in\n'
    '  off|poweroff)\n'
    '    _prep\n'
    '    systemctl poweroff && exit 0\n'
    '    exec /usr/bin/python3 -c "' + _raw_reboot_py(0x4321FEDC, None) + '"\n'
    '    ;;\n'
    '  reboot)\n'
    '    _prep\n'
    '    systemctl reboot && exit 0\n'
    '    exec /usr/bin/python3 -c "' + _raw_reboot_py(0x01234567, None) + '"\n'
    '    ;;\n'
    '  bootloader)\n'
    '    _prep\n'
    '    systemctl reboot --reboot-argument=bootloader && exit 0\n'
    '    exec /usr/bin/python3 -c "' + _raw_reboot_py(0xA1B2C3D4, b"bootloader") + '"\n'
    '    ;;\n'
    '  *)\n'
    '    echo "usage: q2power-now [off|reboot|bootloader]" >&2\n'
    '    exit 2\n'
    '    ;;\n'
    'esac\n'
)

# Off-mode charge park block: inserted before `# 1. display` in `init` (after log(), getarg(), M are defined).
# POSIX sh (busybox ash compatible), LF only, exact-token cmdline matching, zero writes outside sysfs/configfs/tmpfs.
CHARGER_PARK_BEGIN = '# ---- q1q2 off-mode charge park (androidboot.mode=charger) BEGIN ----'
CHARGER_PARK_END = '# ---- q1q2 off-mode charge park (androidboot.mode=charger) END ----'
CHARGER_PARK_SH = CHARGER_PARK_BEGIN + '\n' + r"""# Bootloader passes androidboot.mode=charger when PMIC turns on from USB VBUS insertion after poweroff.
# Park in a low-power off-mode-charge state: never switch_root to SteamOS and never power-cycle/reboot loop.
# Screen/backlight blanked, USB kept in peripheral mode with ACM serial recovery console (VID_1D6B&PID_0105).
# PID_0105 plus /run/q2-charge-park distinguishes this non-systemd shell from the real SteamOS PID_0104 console.
# Explicit opt-out to boot SteamOS anyway: cmdline token `q2_boot_charger_os=1` or file `/tmp/q2-force-boot-os`.
_Q2P_CMDLINE="${Q2_PARK_CMDLINE_FILE:-/proc/cmdline}"
_Q2P_FLAG="${Q2_PARK_FLAG_FILE:-/tmp/q2-force-boot-os}"
_Q2P_MARKER="${Q2_PARK_MARKER_FILE:-/run/q2-charge-park}"
_Q2P_SYS="${Q2_PARK_SYS_ROOT:-/sys}"
_Q2P_PROC="${Q2_PARK_PROC_ROOT:-/proc}"
_Q2P_DEV="${Q2_PARK_DEV_ROOT:-/dev}"
case " $(cat "$_Q2P_CMDLINE" 2>/dev/null) " in
  *" androidboot.mode=charger "*)
    case " $(cat "$_Q2P_CMDLINE" 2>/dev/null) " in
      *" q2_boot_charger_os=1 "*) log "androidboot.mode=charger overridden by q2_boot_charger_os=1 -> booting OS" ;;
      *)
        log "androidboot.mode=charger: off-mode charge park (screen blank, ACM serial ttyGS0; touch /tmp/q2-force-boot-os to boot OS)"
        mkdir -p "${_Q2P_MARKER%/*}" 2>/dev/null || true
        _Q2P_DISPLAY_STATE="${_Q2P_MARKER}.display"
        : > "$_Q2P_DISPLAY_STATE" 2>/dev/null || true
        echo 0 > "$_Q2P_PROC/sys/kernel/panic" 2>/dev/null || true
        echo 0 > "$_Q2P_PROC/sys/kernel/panic_on_oops" 2>/dev/null || true
        echo 0 > "$_Q2P_PROC/sys/kernel/panic_on_warn" 2>/dev/null || true
        for _b in "$_Q2P_SYS"/class/backlight/*/brightness; do
          [ -e "$_b" ] || continue
          printf '%s %s\n' "$_b" "$(cat "$_b" 2>/dev/null)" >> "$_Q2P_DISPLAY_STATE" 2>/dev/null || true
          echo 0 > "$_b" 2>/dev/null || true
        done
        for _f in "$_Q2P_SYS"/class/graphics/fb*/blank; do
          [ -e "$_f" ] || continue
          printf '%s %s\n' "$_f" "$(cat "$_f" 2>/dev/null)" >> "$_Q2P_DISPLAY_STATE" 2>/dev/null || true
          echo 1 > "$_f" 2>/dev/null || true
        done
        echo 3 > "$_Q2P_PROC/sys/kernel/printk" 2>/dev/null || true
        _Q2P_M="$_Q2P_SYS/devices/platform/soc/a600000.ssusb/mode"
        mount -t configfs none "$_Q2P_SYS/kernel/config" 2>/dev/null || true
        _Q2P_G="$_Q2P_SYS/kernel/config/usb_gadget/q1q2park"
        mkdir -p "$_Q2P_G" 2>/dev/null || true
        echo 0x1d6b > "$_Q2P_G/idVendor" 2>/dev/null || true
        echo 0x0105 > "$_Q2P_G/idProduct" 2>/dev/null || true
        echo 0x0200 > "$_Q2P_G/bcdUSB" 2>/dev/null || true
        echo 0x02 > "$_Q2P_G/bDeviceClass" 2>/dev/null || true
        mkdir -p "$_Q2P_G/strings/0x409" "$_Q2P_G/configs/c.1/strings/0x409" "$_Q2P_G/functions/acm.usb0" 2>/dev/null || true
        echo q2-steamos > "$_Q2P_G/strings/0x409/serialnumber" 2>/dev/null || true
        echo "Quest 2 Charge Park" > "$_Q2P_G/strings/0x409/product" 2>/dev/null || true
        ln -s "$_Q2P_G/functions/acm.usb0" "$_Q2P_G/configs/c.1/" 2>/dev/null || true
        echo peripheral > "$_Q2P_M" 2>/dev/null || true
        echo "androidboot.mode=charger" > "$_Q2P_MARKER" 2>/dev/null || true
        (
          while [ ! -e "$_Q2P_FLAG" ]; do
            if [ -c "$_Q2P_DEV/ttyGS0" ]; then
              getty -L -n -l /bin/bash 115200 ttyGS0 xterm-256color || sleep 2
            else
              sleep 2
            fi
          done
        ) &
        _Q2P_BG=$!
        while :; do
          # dwc3 peripheral mode and /sys/class/udc appear asynchronously. Retry until the ACM gadget binds.
          if [ -z "$(cat "$_Q2P_G/UDC" 2>/dev/null)" ]; then
            _Q2P_UDC="$(ls "$_Q2P_SYS/class/udc" 2>/dev/null | head -n 1)"
            if [ -n "$_Q2P_UDC" ] && echo "$_Q2P_UDC" > "$_Q2P_G/UDC" 2>/dev/null; then
              log "charger park ACM bound to $_Q2P_UDC"
            fi
          fi
          if [ -e "$_Q2P_FLAG" ]; then
            log "found $_Q2P_FLAG during charger park -> cleaning up console before normal SteamOS boot"
            # Kill the respawning parent first. Interactive bash ignores SIGTERM, so also SIGKILL every
            # non-init process holding ttyGS0 and require two clear /proc scans before switch_root.
            kill "$_Q2P_BG" 2>/dev/null || true
            kill -KILL "$_Q2P_BG" 2>/dev/null || true
            _Q2P_CLEAR=0
            for _Q2P_TRY in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do
              _Q2P_HOLDERS=0
              for _Q2P_FD in "$_Q2P_PROC"/[0-9]*/fd/*; do
                { [ -e "$_Q2P_FD" ] || [ -L "$_Q2P_FD" ]; } || continue
                [ "$(readlink "$_Q2P_FD" 2>/dev/null)" = "$_Q2P_DEV/ttyGS0" ] || continue
                _Q2P_PID="${_Q2P_FD#$_Q2P_PROC/}"
                _Q2P_PID="${_Q2P_PID%%/*}"
                case "$_Q2P_PID" in ''|*[!0-9]*|1|"$$") continue ;; esac
                _Q2P_HOLDERS=1
                kill -KILL "$_Q2P_PID" 2>/dev/null || true
              done
              if [ "$_Q2P_HOLDERS" -eq 0 ]; then
                _Q2P_CLEAR=$((_Q2P_CLEAR + 1))
                [ "$_Q2P_CLEAR" -ge 2 ] && break
              else
                _Q2P_CLEAR=0
              fi
              sleep 0.1
            done
            if [ "$_Q2P_CLEAR" -ge 2 ]; then
              wait "$_Q2P_BG" 2>/dev/null || true
              echo "" > "$_Q2P_G/UDC" 2>/dev/null || true
              # Remove only our park gadget so its ACM function cannot reserve ttyGS0 from the SteamOS gadget.
              rm -f "$_Q2P_G/configs/c.1/acm.usb0" 2>/dev/null || true
              rmdir "$_Q2P_G/functions/acm.usb0" "$_Q2P_G/configs/c.1/strings/0x409" \
                "$_Q2P_G/configs/c.1" "$_Q2P_G/strings/0x409" "$_Q2P_G" 2>/dev/null || true
              if [ -r "$_Q2P_DISPLAY_STATE" ]; then
                while read -r _Q2P_NODE _Q2P_VALUE; do
                  [ -n "$_Q2P_NODE" ] && echo "$_Q2P_VALUE" > "$_Q2P_NODE" 2>/dev/null || true
                done < "$_Q2P_DISPLAY_STATE"
              fi
              rm -f "$_Q2P_DISPLAY_STATE" "$_Q2P_MARKER" 2>/dev/null || true
              log "charger park console released; display restored -> continuing normal SteamOS boot"
              break
            fi
            log "charger park escape deferred: a ttyGS0 holder has not exited"
          fi
          for _b in "$_Q2P_SYS"/class/backlight/*/brightness; do
            [ -e "$_b" ] || continue
            echo 0 > "$_b" 2>/dev/null || true
          done
          sleep 1
        done
        ;;
    esac
    ;;
esac
""" + '\n' + CHARGER_PARK_END + '\n'


def _patch_q2buttons(s):
    """Surgically patch the q2buttons Python heredoc inside `init`."""
    t0 = s.index('cat > "$NR/usr/bin/q2buttons" <<\'Q2BUTTONS\'')
    t1 = s.index('\nQ2BUTTONS\n', t0)
    blk = s[t0:t1]

    old_stock = "if os.path.exists(STOCK) and not os.path.exists('/var/lib/q2/ownpower'):"
    assert blk.count(old_stock) == 1
    blk = blk.replace(
        old_stock,
        "if os.path.exists(STOCK) and os.path.exists('/var/lib/q2/use_valve_powerbuttond'):",
        1,
    )

    anchor_fds = "fds = {}\ndef reopen():"
    assert blk.count(anchor_fds) == 1
    poweroff_fn = f'''def poweroff_now(why):
    log('POWER OFF requested: ' + why)
    try: subprocess.run(['systemctl', 'stop', 'q2-testguard.service'], capture_output=True, timeout=5)
    except Exception as e: log('testguard stop err: %s' % e)
    for pf in ('/proc/sys/kernel/panic', '/proc/sys/kernel/panic_on_oops', '/proc/sys/kernel/panic_on_warn'):
        try:
            with open(pf, 'w') as fh: fh.write('0')
        except OSError: pass
    try: open('/tmp/q2steam-stopping', 'w').close()
    except OSError: pass
    try: subprocess.run(['sync'], timeout=10)
    except Exception: pass
    rc = None
    try:
        r = subprocess.run(['systemctl', 'poweroff'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
        rc = r.returncode
    except Exception as e:
        log('systemctl poweroff error (%s)' % e)
    if rc == 0:
        log('systemctl poweroff accepted')
        return
    log('systemctl poweroff rc=%s -> single direct reboot(2) POWER_OFF syscall fallback' % rc)
    try:
        import ctypes
        libc = ctypes.CDLL(None, use_errno=True)
        libc.syscall.restype = ctypes.c_long
        r = libc.syscall(ctypes.c_long(142), ctypes.c_long({0xFEE1DEAD}), ctypes.c_long({0x28121969}), ctypes.c_long({0x4321FEDC}), ctypes.c_long(0))
        log('direct poweroff syscall returned r=%s errno=%s' % (r, ctypes.get_errno()))
    except Exception as e:
        log('direct poweroff syscall exception: %s' % e)

'''
    blk = blk.replace(anchor_fds, poweroff_fn + anchor_fds, 1)

    # Production uses the PID-guarded timers; accepting the legacy lines too keeps this patcher
    # usable for baseline comparison tooling without weakening the production guards.
    guarded = "if not ignoring and pressed and not long_sent and stock is None" in blk
    prefix = 'not ignoring and ' if guarded else ''
    old_to = f"if {prefix}pressed and not long_sent and stock is None: timeout = max(0.0, pressed + 1.0 - time.time())"
    assert blk.count(old_to) == 1
    blk = blk.replace(
        old_to,
        f"if {prefix}pressed and not long_sent and stock is None: timeout = max(0.0, pressed + 3.5 - time.time())",
        1,
    )

    old_lp = (
        f"    if {prefix}pressed and not long_sent and stock is None and time.time() - pressed >= 1.0:\n"
        "        long_sent = True; log('power button held 1 s -> long press'); steam_url('steam://longpowerpress')"
    )
    assert blk.count(old_lp) == 1
    blk = blk.replace(
        old_lp,
        f"    if {prefix}pressed and not long_sent and stock is None and time.time() - pressed >= 3.5:\n"
        "        long_sent = True; poweroff_now('power button held 3.5 s')",
        1,
    )

    old_sp = "if not long_sent: log('power button short press (%.1f s)' % held); steam_url('steam://shortpowerpress')"
    assert blk.count(old_sp) == 1
    blk = blk.replace(
        old_sp,
        "if not long_sent: log('power button short press (%.1f s) -> power menu' % held); steam_url('steam://longpowerpress')",
        1,
    )

    # Preserve volume buttons & 2s both-volume PC mode intact (assert untouched)
    assert "if vheld[KEY_VOLUP] and vheld[KEY_VOLDOWN]:" in blk
    assert f"if {prefix}both_since and not combo_done and time.time() - both_since >= 2.0:" in blk
    assert "def poweroff_now(why):" in blk and "pressed + 3.5" in blk

    # Python syntax check of embedded q2buttons body (between first line after <<'Q2BUTTONS' and end)
    body = blk.split("<<'Q2BUTTONS'\n", 1)[1]
    assert body.startswith('#!/usr/bin/python3\n')
    ast.parse(body, filename='q2buttons')
    return s[:t0] + blk + s[t1:]


def patch_power_init(s):
    orig_nsf_count = s.count('nosteamframeid')

    # 0. Off-mode charge park BEFORE `# 1. display` (before qscreen, before switching USB to host, before rootfs mount)
    anchor_disp = '# 1. display'
    assert s.count(anchor_disp) == 1, 'display anchor count != 1'
    assert '# 1. display' not in CHARGER_PARK_SH
    s = s.replace(anchor_disp, CHARGER_PARK_SH + anchor_disp, 1)
    assert s.index(CHARGER_PARK_BEGIN) < s.index(anchor_disp)
    # 1. Touch JSONs onto $NR rootfs alongside island files (fixes q2vrtest 'Touch JSONs missing')
    anchor_json = "  cp /usr/share/q2vr/island/q2track_ossdk \"$NR/usr/share/q2vr/island/q2track_ossdk\" && chmod 755 \"$NR/usr/share/q2vr/island/q2track_ossdk\"\n"
    assert s.count(anchor_json) == 1, 'island q2track_ossdk copy anchor missing'
    s = s.replace(
        anchor_json,
        anchor_json +
        '  if [ -d /usr/share/q2vr/q1q2_touch ]; then\n'
        '    mkdir -p "$NR/usr/share/q2vr/q1q2_touch"\n'
        '    cp /usr/share/q2vr/q1q2_touch/*.json "$NR/usr/share/q2vr/q1q2_touch/" 2>/dev/null || true\n'
        '    chmod 644 "$NR/usr/share/q2vr/q1q2_touch/"* 2>/dev/null || true\n'
        '  fi\n',
        1,
    )

    # 2. Persistent power + serial + GPT-guard installation just before switch_root anchor
    anchor_sw = 'log "switching root (mode=$ROOTMODE); init=$INIT"'
    assert s.count(anchor_sw) == 1

    block = (
        '# ---- Q1Q2 persistent power / serial / boot_a GPT guard (installed by init every boot) ----\n'
        'mkdir -p "$NR/var/lib/q2" "$NR/usr/lib/q1q2" "$NR/usr/local/bin" "$NR/etc/systemd/system/multi-user.target.wants"\n'
        'rm -f "$NR/tmp/q2steam-stopping" "$NR/tmp/q2-steam-shutdown" "$NR/tmp/q2-steam-reboot"\n'
        '# Enable Steam power-menu Shut Down / Restart sentinel bridge (opt-out: /var/lib/q2/nosteamsentinel)\n'
        'if [ -e "$NR/var/lib/q2/nosteamsentinel" ]; then rm -f "$NR/var/lib/q2/steamsentinel"; else touch "$NR/var/lib/q2/steamsentinel"; fi\n'
        '# Clean up v1 experiment drop-in from userdata before systemd starts (leave stock watchdog settings untouched)\n'
        'rm -f "$NR/etc/systemd/system.conf.d/q2-powerguard.conf"\n'
        # q2-powerguard shutdown service
        "cat > \"$NR/usr/lib/q1q2/q2-powerguard.sh\" <<'Q2PGSH_EOF'\n" + POWERGUARD_SH + "Q2PGSH_EOF\n"
        'chmod 755 "$NR/usr/lib/q1q2/q2-powerguard.sh"\n'
        "cat > \"$NR/etc/systemd/system/q2-powerguard.service\" <<'Q2PGUNIT_EOF'\n"
        '[Unit]\n'
        'Description=Quest 2: prevent shutdown/power-off from turning into panic or testguard reboot\n'
        'DefaultDependencies=no\n'
        'Before=shutdown.target\n\n'
        '[Service]\n'
        'Type=oneshot\n'
        'RemainAfterExit=yes\n'
        'ExecStart=/bin/true\n'
        'ExecStop=/usr/lib/q1q2/q2-powerguard.sh\n'
        'TimeoutStopSec=15\n\n'
        '[Install]\n'
        'WantedBy=multi-user.target\n'
        'Q2PGUNIT_EOF\n'
        'ln -sfn ../q2-powerguard.service "$NR/etc/systemd/system/multi-user.target.wants/q2-powerguard.service"\n'
        # Pure ACM serial service (no Q2LOGS, adbd remains masked)
        "cat > \"$NR/usr/lib/q1q2/q1q2_serial.sh\" <<'Q2SERSH_EOF'\n" + SERIAL_SH + "Q2SERSH_EOF\n"
        'chmod 755 "$NR/usr/lib/q1q2/q1q2_serial.sh"\n'
        "cat > \"$NR/etc/systemd/system/q1q2-serial.service\" <<'Q2SERUNIT_EOF'\n"
        '[Unit]\n'
        'Description=Quest 2 USB ACM serial root shell (pure serial, POWER_OFF.bat ready)\n'
        'After=local-fs.target\n\n'
        '[Service]\n'
        'Type=simple\n'
        'ExecStart=/bin/sh /usr/lib/q1q2/q1q2_serial.sh\n'
        'Restart=always\n'
        'RestartSec=3\n\n'
        '[Install]\n'
        'WantedBy=multi-user.target\n'
        'Q2SERUNIT_EOF\n'
        'ln -sfn ../q1q2-serial.service "$NR/etc/systemd/system/multi-user.target.wants/q1q2-serial.service"\n'
        # GPT helper/service and pre-mount restore are shared from package_boot_a.patch_gpt_init.
        # On-headset CLI helper for xterm root shell
        "cat > \"$NR/usr/local/bin/q2power-now\" <<'Q2PNOW_EOF'\n" + Q2POWER_NOW_SH + "Q2PNOW_EOF\n"
        'chmod 755 "$NR/usr/local/bin/q2power-now"\n'
        'log "q1q2 power/serial guards installed (hold power 3.5s=poweroff, short press=power menu, steamsentinel=on, ACM serial=on)"\n\n'
        + anchor_sw
    )
    s = s.replace(anchor_sw, block, 1)

    # package_boot_a.patch_gpt_init already installed the shared helper/service and pre-mount restore.
    assert 'q2-gptfix.service' in s and '# Restore boot_a GPT priority=7 / tries=7' in s
    p_gpt = s.index('# Restore boot_a GPT priority=7 / tries=7')
    for move in ('mount --move /proc /mnt/newroot/proc', 'mount --move /sys /mnt/newroot/sys',
                 'mount --move /dev /mnt/newroot/dev', 'mount --move /run /mnt/newroot/run'):
        assert p_gpt < s.index(move), f'GPT repair must run before {move}'

    s = _patch_q2buttons(s)

    # Original package_boot_a safety invariants (must still hold!)
    assert all(x in s for x in ['nobench', 'island_nopc', 'q2island-wait', 'q2track_ossdk', 'q2_touch_profile.json'])
    assert all(x not in s for x in ['/var/lib/q2/autopc', 'Q2DIAGPC_EOF', 'ln -sf ../q2-autopc', 'ln -sf ../q2-diagpc', '0d6afd2b603545b0'])
    assert 'diag_boot' not in s
    # Never create or touch nosteamframeid; base's read-only opt-out check stays untouched
    assert s.count('nosteamframeid') == orig_nsf_count
    import re as _re
    assert not _re.search(r'\btouch\b', '\n'.join(l for l in s.splitlines() if 'nosteamframeid' in l))
    # adbd stays masked
    assert 'for u in adbd-pre.service adbd-post.service adbd.service; do ln -sfn /dev/null $NR/etc/systemd/system/$u; done' in s
    # Never write RuntimeWatchdogSec=0 or create watchdog drop-ins (removal of v1 drop-in only)
    assert 'RuntimeWatchdogSec=0' not in s
    # No 4-arg glibc libc.reboot anywhere in installed shell snippets (glibc reboot takes 1 arg)
    assert '.reboot(' not in s
    assert '\r' not in s
    return s


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default=None)
    args = ap.parse_args()

    if (not (BASE / 'build/driver_q2hmd.so').exists() or not (BASE / 'build/q2track_ossdk').exists()
            or not (BASE / 'build/q2mbbroker').exists() or not (BASE / 'build/q2islandhost').exists()):
        subprocess.run([sys.executable, '-X', 'utf8', '-B', str(BASE / 'build.py'), 'all'], check=True)

    raw = pba.ORIG.read_bytes()
    assert sha(raw) == pba.BASE_IMG_SHA, 'base image sha256 mismatch'
    kernel, tail, old_rd_raw, ps = pba.unpack_boot(raw)
    assert sha(kernel) == pba.BASE_KERN_SHA
    old_ents, _ = pba.cpio_entries(old_rd_raw)

    prod_init = pba.PROD_INIT.read_bytes()
    pm = json.loads(pba.PROD_MANIFEST.read_text())
    assert sha(prod_init) == pm['source_init_sha256'] == 'de36986df93e5e6516c41ec009a44343fb298fe6d0fe5da29ca112a682e58bb1'

    tmp = BASE / 'build/persistent_island_power'
    tmp.mkdir(parents=True, exist_ok=True)
    w, s = pba.patch_island_texts(persistent=True)
    (tmp / 'q2island.sh').write_text(w, encoding='utf-8', newline='\n')
    (tmp / 'q2island-inner.sh').write_text(s, encoding='utf-8', newline='\n')
    sh_check(tmp / 'q2island.sh', 'sh')
    sh_check(tmp / 'q2island-inner.sh', 'bash')

    libshim = (pba.V14 / 'libq2island.so').read_bytes()
    for sym in (b'syncboss_input_update_firmware', b'syncboss_internal_input_force_spl_update',
                b'syncboss_internal_input_force_peripheral_spl_update', b'syncboss_internal_input_force_peripheral_app_update',
                b'Q2ISLAND-BLOCKED-FW'):
        assert sym in libshim, f'missing firmware guard string in libq2island.so: {sym}'
    assert b'08ff4d68373903a549e0fa0908253a2bcefa5545305300688d561adfc227aaa1' in s.encode()

    assert GPTFIX_BIN.exists() and sha(GPTFIX_BIN.read_bytes()) == GPTFIX_SHA
    _gb = GPTFIX_BIN.read_bytes()
    assert _gb[:4] == b'\x7fELF' and _gb[18:20] == b'\xb7\x00', 'q2gptfix_boot_a is not EM_AARCH64 ELF'

    puts = {
        'usr/share/q2vr/driver_q2hmd.so': (BASE / 'build/driver_q2hmd.so').read_bytes(),
        'usr/share/q2vr/island/q2island.sh': w.encode('utf-8'),
        'usr/share/q2vr/island/q2island-inner.sh': s.encode('utf-8'),
        'usr/share/q2vr/island/libq2island.so': libshim,
        'usr/share/q2vr/island/q2islandhost': (pba.BASE / 'build/q2islandhost').read_bytes(),
        'usr/share/q2vr/island/q2islandmount.py': (pba.V14 / 'q2islandmount.py').read_bytes(),
        'usr/share/q2vr/island/q2vintf.py': (pba.V14 / 'q2vintf.py').read_bytes(),
    }
    adds = {
        'usr/share/q2vr/island/q2track_ossdk': ((BASE / 'build/q2track_ossdk').read_bytes(), 0o100755),
        'usr/share/q2vr/island/q2mbbroker': ((BASE / 'build/q2mbbroker').read_bytes(), 0o100755),
        'usr/share/q2vr/q1q2_touch': (b'', 0o40755),
        'usr/share/q2vr/q1q2_touch/q2_touch_profile.json': ((BASE / 'src/resources/input/q2_touch_profile.json').read_bytes(), 0o100644),
        'usr/share/q2vr/q1q2_touch/q2_touch_vrcompositor_bindings.json': ((BASE / 'src/resources/input/q2_touch_vrcompositor_bindings.json').read_bytes(), 0o100644),
        'usr/share/q2vr/q1q2_touch/q2_touch_legacy_bindings.json': ((BASE / 'src/resources/input/q2_touch_legacy_bindings.json').read_bytes(), 0o100644),
        'sbin/q2gptfix_boot_a': (GPTFIX_BIN.read_bytes(), 0o100755),
    }

    init_base = pba.patch_init(prod_init.decode('utf-8'))
    init_new_s = patch_power_init(init_base)
    init_new = init_new_s.encode('utf-8')

    out = Path(args.out) if args.out else BASE / 'out' / f'boot_a_power_{datetime.now().strftime("%Y%m%d_%H%M%S")}'
    out.mkdir(parents=True, exist_ok=True)
    (out / 'init').write_bytes(init_new)
    (out / 'q1q2_serial.sh').write_text(SERIAL_SH, encoding='utf-8', newline='\n')
    (out / 'q2-powerguard.sh').write_text(POWERGUARD_SH, encoding='utf-8', newline='\n')
    (out / 'q2power-now').write_text(Q2POWER_NOW_SH, encoding='utf-8', newline='\n')

    for sh_name in ('init', 'q1q2_serial.sh', 'q2-powerguard.sh', 'q2power-now'):
        r = subprocess.run([BASH, '-n', sh_name], cwd=str(out), capture_output=True, text=True)
        assert r.returncode == 0, f'bash -n failed on {sh_name}:\n{r.stderr}'

    new_img = pba.repack_boot(raw, init_new, puts, adds)
    (out / 'boot_steamos.img').write_bytes(new_img)
    (out / 'flash_boot_a_only.img').write_bytes(new_img)

    k2, t2, new_rd_raw, _ = pba.unpack_boot(new_img)
    assert k2 == kernel and t2 == tail and sha(k2) == pba.BASE_KERN_SHA
    assert new_img[:16] == raw[:16] and new_img[20:576] == raw[20:576] and new_img[608:1636] == raw[608:1636] and new_img[1644:4096] == raw[1644:4096]
    assert b'q2_rootdev=userdata' in new_img[:4096] and len(new_img) <= pba.LIMIT
    nent = pba.verify_cpio_integrity(old_rd_raw, new_rd_raw, init_new, puts, adds)

    # Verify GPT attrs cpio binary sha
    m2 = {e['name']: e for e in pba.cpio_entries(new_rd_raw)[0]}
    assert sha(m2['sbin/q2gptfix_boot_a']['payload']) == GPTFIX_SHA

    qmods = next(e['payload'] for e in old_ents if e['name'] == 'usr/share/q2modules.tar.gz')
    with tarfile.open(fileobj=io.BytesIO(qmods), mode='r:gz') as tf:
        wlan = [m for m in tf if m.name.split('/')[-1] == 'wlan.ko']
        assert len(wlan) == 1 and b'vermagic=' + pba.EXPECTED_KERNEL_RELEASE.encode() + b' ' in tf.extractfile(wlan[0]).read()

    manifest = {
        'purpose': 'Persistent Q1-Touch + full power-button/shutdown/serial/GPT-attrs fix - BOOT_A ONLY',
        'base_sha256': pba.BASE_IMG_SHA,
        'previous_q1touch_boot_a_sha256': 'cc13f5b537c5cc8dc43208fa510855b2227cb2ee5a6d7bb3581b9af88ac4edec',
        'boot_img_sha256': sha(new_img),
        'boot_img_size': len(new_img),
        'kernel_sha256': sha(k2),
        'kernel_release': pba.EXPECTED_KERNEL_RELEASE,
        'kernel_unchanged': k2 == kernel,
        'cmdline_unchanged': True,
        'tail_unchanged': t2 == tail,
        'cpio_entries_verified': nent,
        'puts_sha256': {k: sha(v) for k, v in puts.items()},
        'adds_sha256': {k: sha(v[0]) for k, v in adds.items() if v[0]},
        'gptfix_sha256': GPTFIX_SHA,
        'source_init_sha256': pm['source_init_sha256'],
        'init_sha256': sha(init_new),
        'flash_target_partition_only': 'boot_a',
        'gpt_attr_note': 'fastboot flash boot_a clears boot_a GPT prio/tries bits; init restores 0x0077000000000000 via verified q2gptfix_boot_a on boot',
    }
    (out / 'BUILD_MANIFEST.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8', newline='\n')
    print('VERIFIED OFFLINE power+Touch boot_a image:', out / 'boot_steamos.img')
    print('  sha256:', manifest['boot_img_sha256'], 'size:', len(new_img), 'cpio entries verified:', nent)


if __name__ == '__main__':
    main()
