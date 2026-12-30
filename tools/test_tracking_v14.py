#!/usr/bin/env python3
"""v14-specific live tracking recovery: no-pose/stale/dead bridge timeout, one retry, stop and fallback."""
import os, re, shutil, subprocess, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INNER = ROOT / 'island_fix_2_10_rev2/v14_recovery/q2island-inner.sh'
WRAPPER = ROOT / 'island_fix_2_10_rev2/v14_recovery/q2island.sh'
V14_INNER = ROOT / 'island_fix_2_10_rev2/v14/q2island-inner.sh'
V14_WRAPPER = ROOT / 'island_fix_2_10_rev2/v14/q2island.sh'


def find_bash():
    if os.name == 'nt':
        git = shutil.which('git')
        if git:
            for up in Path(git).resolve().parents:
                b = up / 'bin/bash.exe'
                if b.exists():
                    return str(b)
    bash = shutil.which('bash')
    assert bash, 'no bash'
    return bash


BASH = find_bash()


def read(p):
    return Path(p).read_text(encoding='utf-8').replace('\r\n', '\n')


def write(p, text):
    Path(p).write_bytes(text.encode('utf-8'))


sh = shutil.which('sh') or next((p for p in (r'C:\Program Files\Git\bin\sh.exe',
      r'C:\Program Files\Git\usr\bin\sh.exe') if os.path.exists(p)), None)
assert sh, 'sh is needed'

# The v14-specific scripts must be real v14 descendants with the recovery, not the generic image/src/island scripts.
assert INNER.read_bytes() != V14_INNER.read_bytes() and WRAPPER.read_bytes() != V14_WRAPPER.read_bytes()
for script in (INNER, WRAPPER):
    rel = script.relative_to(ROOT).as_posix()
    subprocess.run([BASH, '-n', rel], cwd=ROOT, check=True)
subprocess.run([sh, '-n', WRAPPER.relative_to(ROOT).as_posix()], cwd=ROOT, check=True)

inner_src = read(INNER)
wrapper_src_plain = read(WRAPPER)
m = re.search(r'^check_no_pose\(\) \{\n.*?^\}\n', inner_src, re.M | re.S)
assert m, 'check_no_pose not found in v14 recovery inner script'
check_no_pose = m.group(0)
assert 'if check_no_pose; then sleep 1; break; fi' in inner_src
assert '[ -n "$LS$RS" ] &&' not in inner_src
assert 'after 40 s with the controllers listed' not in inner_src
assert 'LS=""; RS=""' in inner_src
assert 'ctl-listed' not in wrapper_src_plain
for marker in (
    '08ff4d68373903a549e0fa0908253a2bcefa5545305300688d561adfc227aaa1',
    'Q2ISLAND-BLOCKED-FW', 'syncboss_input_update_firmware', 'disable_fw_version_check=false',
    '/var/lib/q2/nosteamframeid', 'JEDI_IMU_END', 'apex_payload.img', 'odm_a', '$R/persist/$n',
):
    assert marker in inner_src, f'missing v14 recovery inner guard: {marker}'
for marker in ('flock -n 8', 'INHIBIT=', 'sleepstandby', 'allowsuspend',
               'systemd-inhibit --what=sleep --mode=block', 'q2island-retried', 'q2island/stop'):
    assert marker in wrapper_src_plain, f'missing v14 recovery wrapper marker: {marker}'
assert 'LS' not in check_no_pose and 'RS' not in check_no_pose and 'ctl-listed' not in check_no_pose
assert 'kill -0 "$MP"' in check_no_pose and 'tail -c 16384 "$METAPOSE"' in check_no_pose
assert '[ -e "$RUN/stop" ] && return 1' in check_no_pose

# The actual check_no_pose function from the v14 recovery inner script, with mocked clock/log and temporary paths.
inner_test = r'''#!/bin/bash
set -u
T=$(pwd)
RUN=$T/run/q2island
RETRY=$T/run/q2island-retry
METAPOSE=$T/var/log/q2/metapose.txt
RECOVER=$T/trackrecover; touch "$RECOVER"
MODE=live
T0=0
CLOCK=0
MP=$$
LS=""
RS=""
nows() { echo "$CLOCK"; }
log() { printf '%s\n' "$*" >> "$T/log"; }
fail() { echo "inner timeout: $*" >&2; exit 1; }
clear_case() {
  rm -f "$RUN/crashed" "$RETRY" "$METAPOSE" "$RUN/stop" "$T/log"
  mkdir -p "$RUN" "$(dirname "$METAPOSE")"
  : > "$T/log"
  MP=$$
  LS=""
  RS=""
  unset POSE_TAG POSE_LAST_NOW POSE_SEEN POSE_RESUME_TAG
}
pose_status() {   # t+ seconds, state age (ms), new states/5s; same q/p (still head is healthy)
  printf 't+%s.0s: newest state at 7f00, age %s ms, new states/5s %s (biggest gap 1.0 ms; state age avg 0.1 max 0.2 ms, 0 unstable reads), q=(1.000 0.000 0.000 0.000) p=(0.000 1.600 0.000) flags 0\n' "$1" "$2" "$3" >> "$METAPOSE"
  printf '  controllers: memory not found yet\n' >> "$METAPOSE"
}
__CHECK_NO_POSE__

clear_case
MODE=test
CLOCK=120
if check_no_pose; then fail "non-live timed out"; fi
[ ! -e "$RUN/crashed" ] && [ ! -e "$RETRY" ] && [ ! -s "$T/log" ] || fail "non-live touched markers or log"

clear_case
MODE=live
CLOCK=59
if check_no_pose; then fail "timed out before 60 s"; fi
[ ! -e "$RUN/crashed" ] && [ ! -e "$RETRY" ] || fail "early timeout touched markers"

# Startup with no controller ids known.
clear_case
MODE=live
CLOCK=60
LS=""
RS=""
if ! check_no_pose; then fail "startup without controllers did not time out"; fi
[ -e "$RUN/crashed" ] && [ -e "$RETRY" ] || fail "startup without controllers missing markers"
grep -q "after 60 s - starting it once more" "$T/log" || fail "startup without controllers log"

# Startup with controller ids known must behave the same (LS/RS are cleared for the tracker start).
clear_case
MODE=live
CLOCK=60
LS="left aaa:serial:1.0"
RS="right bbb:serial:1.0"
if ! check_no_pose; then fail "startup with controllers did not time out"; fi
[ -e "$RUN/crashed" ] && [ -e "$RETRY" ] || fail "startup with controllers missing markers"

# Startup success: fresh head status with controller sub-lines after it; still head is not loss.
clear_case
MODE=live
CLOCK=60
pose_status 60 0.2 500
if check_no_pose; then fail "timed out with a head pose"; fi
[ ! -e "$RUN/crashed" ] && [ ! -e "$RETRY" ] || fail "pose timeout touched markers"
[ ! -s "$T/log" ] || fail "healthy pose logged"

# A latest status with no valid head state fails even if an older status had a pose.
clear_case
MODE=live
CLOCK=65
pose_status 60 0.2 500
printf 't+65.0s: no valid head state yet\n' >> "$METAPOSE"
if ! check_no_pose; then fail "latest no-valid status did not time out"; fi

# Tracking worked, then Meta stopped producing new states while q2metapose stayed alive.
clear_case
MODE=live
CLOCK=120
pose_status 115 0.1 500
pose_status 120 4500.0 0
if ! check_no_pose; then fail "stopped reporting did not time out"; fi
[ -e "$RUN/crashed" ] && [ -e "$RETRY" ] || fail "stale after success missing markers"

# Zero new states alone also fails after status age grows.
clear_case
MODE=live
CLOCK=120
pose_status 120 3100.0 0
if ! check_no_pose; then fail "zero new states did not time out"; fi

# Producer signed age: a slightly future Meta state (-0.5 ms) is valid within its 20 ms clamp.
clear_case
MODE=live
CLOCK=60
pose_status 60 -0.5 500
if check_no_pose; then fail "small negative pose age timed out"; fi
[ ! -e "$RUN/crashed" ] && [ ! -e "$RETRY" ] || fail "negative pose age touched markers"

# Excessively future pose is bounded and rejected.
clear_case
MODE=live
CLOCK=60
pose_status 60 -25.0 500
if ! check_no_pose; then fail "excessively future pose did not time out"; fi

# Bridge alive but stopped writing status: local observation ages out after the grace window.
clear_case
MODE=live
CLOCK=60
pose_status 60 0.2 500
if check_no_pose; then fail "fresh bridge status timed out"; fi
for t in 63 66 69 72; do
  CLOCK=$t
  if check_no_pose; then fail "bridge status timed out before local stale window"; fi
done
CLOCK=73
if ! check_no_pose; then fail "stale bridge status did not time out"; fi

# Sleep/resume: shell uptime jumps while producer t+ (CLOCK_MONOTONIC) stays on active time.
clear_case
MODE=live
CLOCK=60
pose_status 60 0.2 500
if check_no_pose; then fail "pre-sleep pose timed out"; fi
CLOCK=3660
if check_no_pose; then fail "resume grace falsely timed out"; fi
CLOCK=3665
pose_status 62 0.2 500
if check_no_pose; then fail "post-resume progressed pose timed out"; fi
CLOCK=3670
pose_status 67 0.2 500
if check_no_pose; then fail "post-resume continuing pose timed out"; fi
[ ! -e "$RUN/crashed" ] && [ ! -e "$RETRY" ] || fail "healthy post-resume pose touched markers"
[ ! -s "$T/log" ] || fail "healthy post-resume pose logged"

# If the bridge stays stale after resume, its bounded grace expires and it still times out.
clear_case
MODE=live
CLOCK=60
pose_status 60 0.2 500
if check_no_pose; then fail "pre-sleep pose timed out"; fi
CLOCK=3700
if check_no_pose; then fail "resume grace rejected unchanged status too early"; fi
CLOCK=3710
if check_no_pose; then fail "resume grace expired before stale window"; fi
CLOCK=3713
if ! check_no_pose; then fail "stale status after resume did not time out"; fi
[ -e "$RUN/crashed" ] && [ -e "$RETRY" ] || fail "stale after resume missing markers"

# Bridge process intentionally stopped/exited, even with a fresh-looking last status.
clear_case
MODE=live
CLOCK=120
( exit 0 ) & DEAD=$!
wait "$DEAD" 2>/dev/null || true
MP=$DEAD
pose_status 120 0.2 500
if ! check_no_pose; then fail "dead pose bridge did not time out"; fi
MP=$$

# Intentional stop is preserved: no timeout markers even with no pose after the threshold.
clear_case
MODE=live
CLOCK=120
touch "$RUN/stop"
if check_no_pose; then fail "stop file still timed out"; fi
[ ! -e "$RUN/crashed" ] && [ ! -e "$RETRY" ] || fail "stop file touched timeout markers"
[ ! -s "$T/log" ] || fail "stop file logged timeout"

clear_case
MODE=live
CLOCK=60
if ! check_no_pose; then fail "first attempt did not time out"; fi
[ -e "$RUN/crashed" ] && [ -e "$RETRY" ] || fail "first timeout missing markers"
grep -q "after 60 s - starting it once more" "$T/log" || fail "first timeout log"
if grep -q "on the retry" "$T/log"; then fail "first timeout logged as retry"; fi

# Attempt two starts with the retry marker already there; inner cleanup removes crashed only.
rm -f "$RUN/crashed"
: > "$T/log"
if ! check_no_pose; then fail "retry attempt did not time out"; fi
[ -e "$RUN/crashed" ] && [ -e "$RETRY" ] || fail "retry timeout missing markers"
grep -q "after 60 s on the retry - stopping" "$T/log" || fail "retry timeout log"
if grep -q "starting it once more" "$T/log"; then fail "retry timeout still promised another start"; fi

# Retry loses its pose after working: no second retry loop, just stop.
clear_case
MODE=live
CLOCK=120
touch "$RETRY"
pose_status 115 0.1 500
pose_status 120 4000.0 0
if ! check_no_pose; then fail "retry pose loss did not time out"; fi
grep -q "on the retry - stopping" "$T/log" || fail "retry loss log"
if grep -q "starting it once more" "$T/log"; then fail "retry pose loss promised another start"; fi

clear_case
MODE=live
CLOCK=75
touch "$RETRY"
pose_status 75 0.2 500
if check_no_pose; then fail "retry with a head pose timed out"; fi
[ ! -e "$RUN/crashed" ] && [ ! -s "$T/log" ] || fail "retry with pose touched markers or log"
# One bad status between good ones (a stall, waking up) is no loss, even with the restart allowed.
clear_case
MODE=live
CLOCK=100
pose_status 100 0.2 500
if check_no_pose; then fail "good pose timed out"; fi
CLOCK=103
pose_status 105 4500.0 12
if check_no_pose; then fail "one stale status ended the tracking"; fi
CLOCK=108
pose_status 110 0.2 500
if check_no_pose; then fail "recovered pose timed out"; fi
[ ! -e "$RUN/crashed" ] && [ ! -e "$RETRY" ] || fail "one stale status touched markers"

# Without /var/lib/q2/trackrecover a tracker that worked is never restarted.
rm -f "$RECOVER"
for t in 111 114 117 120 123 126 129; do
  CLOCK=$t
  pose_status $t 9000.0 0
  if check_no_pose; then fail "restarted a tracker that worked, without the setting"; fi
done
[ ! -e "$RUN/crashed" ] || fail "markers without the setting"
touch "$RECOVER"
if ! check_no_pose; then fail "lost pose did not time out with the setting"; fi
echo "inner recovery: ok"
'''

with tempfile.TemporaryDirectory(prefix='q2retry_v14_inner_') as td:
    write(Path(td) / 'inner_test.sh', inner_test.replace('__CHECK_NO_POSE__', check_no_pose))
    r = subprocess.run([BASH, 'inner_test.sh'], cwd=td, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, (r.stdout, r.stderr)

# Run the actual v14 recovery wrapper with temp paths and host-service mocks; its unshare mock executes a temp
# inner script containing the actual check_no_pose function from the v14 recovery inner script.
wrapper_src = read(WRAPPER).replace('#!/bin/sh\n', '', 1)
for old, new in (
    ('/usr/bin/q2usbpc', '$T/usr/bin/q2usbpc'),
    ('/var/log/q2', '$T/var/log/q2'),
    ('/var/lib/q2', '$T/var/lib/q2'),
    ('/run/', '$T/run/'),
    ('/bin/bash', 'bash'),
):
    assert old in wrapper_src, old
    wrapper_src = wrapper_src.replace(old, new)

wrapper_mock = r'''#!/bin/bash
T=$(pwd)
: > "$T/calls"
systemctl() {
  printf 'systemctl %s\n' "$*" >> "$T/calls"
  case "$1" in
    is-active|is-enabled) [ "$*" = "$1 -q q2-headtrack.service" ] ;;
    list-units) return 0 ;;
    *) return 0 ;;
  esac
}
fuser() { printf 'fuser %s\n' "$*" >> "$T/calls"; return 1; }
flock() { printf 'flock %s\n' "$*" >> "$T/calls"; return 0; }
unshare() {
  printf 'unshare %s\n' "$*" >> "$T/calls"
  while [ $# -gt 0 ]; do
    case "$1" in
      -m) shift ;;
      --propagation) shift 2 ;;
      *) break ;;
    esac
  done
  "$@"
}
timeout() { printf 'timeout %s\n' "$*" >> "$T/calls"; shift; "$@"; }
systemd-inhibit() {
  printf 'systemd-inhibit %s\n' "$*" >> "$T/calls"
  while [ $# -gt 0 ]; do
    case "$1" in --what=*|--mode=*|--who=*|--why=*) shift ;; *) break ;; esac
  done
  "$@"
}
sleep() { :; }
systemd-run() { printf 'systemd-run %s\n' "$*" >> "$T/calls"; return 0; }
setsid() { printf 'setsid %s\n' "$*" >> "$T/calls"; return 0; }
'''

inner_mock = r'''#!/bin/bash
set -u
T=$(pwd)
MODE=${1:-test}
printf 'inner %s\n' "$MODE" >> "$T/calls"
RUN=$T/run/q2island
RETRY=$T/run/q2island-retry
METAPOSE=$T/var/log/q2/metapose.txt
mkdir -p "$RUN" "$(dirname "$METAPOSE")" "$T/var/log/q2/island"
rm -f "$RUN/crashed" "$RUN/stop"
n=0
[ -f "$T/attempt" ] && n=$(cat "$T/attempt")
n=$((n + 1))
echo "$n" > "$T/attempt"
T0=0
CLOCK=65
RECOVER=$T/var/lib/q2/trackrecover
MP=$$
LS=""
RS=""
nows() { echo "$CLOCK"; }
log() { printf '%s\n' "$*" >> "$T/var/log/q2/island/run.txt"; }
pose_status() {
  printf 't+%s.0s: newest state at 7f00, age %s ms, new states/5s %s (biggest gap 1.0 ms; state age avg 0.1 max 0.2 ms, 0 unstable reads), q=(1.000 0.000 0.000 0.000) p=(0.000 1.600 0.000) flags 0\n' "$1" "$2" "$3" >> "$METAPOSE"
  printf '  controllers: memory not found yet\n' >> "$METAPOSE"
}
__CHECK_NO_POSE__
SCENARIO=$(cat "$T/scenario" 2>/dev/null)
if [ -f "$T/var/lib/q2/meta_controllers" ]; then
  LS=$(awk '$1=="left"{print $2}' "$T/var/lib/q2/meta_controllers" | head -1)
  RS=$(awk '$1=="right"{print $2}' "$T/var/lib/q2/meta_controllers" | head -1)
  log "controllers known (test): left=$LS right=$RS"
else
  LS=""
  RS=""
fi
LS=""
RS=""
case "$SCENARIO" in
  retry-fails) CLOCK=65 ;;
  second-success)
    CLOCK=65
    if [ "$n" = 2 ]; then pose_status 65 0.2 500; fi ;;
  stale-second-success)
    if [ "$n" = 1 ]; then
      CLOCK=60
      pose_status 60 0.2 500
      if check_no_pose; then exit 3; fi
      for CLOCK in 62 64 66 68 70 72 74; do
        pose_status "$CLOCK" 4500.0 0
        if check_no_pose; then exit 3; fi
      done
      exit 0
    fi
    CLOCK=65
    pose_status 65 0.2 500 ;;
  stale-second-fails)
    if [ "$n" = 1 ]; then
      CLOCK=60
      pose_status 60 0.2 500
      if check_no_pose; then exit 3; fi
      for CLOCK in 62 64 66 68 70 72 74; do
        pose_status "$CLOCK" 4500.0 0
        if check_no_pose; then exit 3; fi
      done
      exit 0
    fi
    CLOCK=75 ;;
  stop)
    touch "$RUN/stop"
    CLOCK=120 ;;
  test-mode)
    MODE=test
    CLOCK=100 ;;
esac
if [ "$MODE" = live ] && [ -e "$RUN/stop" ]; then log "stop requested"; exit 0; fi
if check_no_pose; then exit 3; fi
exit 0
'''

with tempfile.TemporaryDirectory(prefix='q2retry_v14_mock_') as md:
    mock_file = Path(md) / 'inner_mock.sh'
    write(mock_file, inner_mock.replace('__CHECK_NO_POSE__', check_no_pose))
    inner_mock_text = read(mock_file)


def run_wrapper(scenario, mode='live', controllers=False, ctl_listed=False, sleep_marker=None, recover=False):
    with tempfile.TemporaryDirectory(prefix='q2retry_v14_wrap_') as td:
        t = Path(td)
        (t / 'usr/bin').mkdir(parents=True)
        write(t / 'usr/bin/q2usbpc', '#!/bin/bash\nexit 0\n')
        os.chmod(t / 'usr/bin/q2usbpc', 0o755)
        write(t / 'usr/bin/q2island-inner', inner_mock_text)
        os.chmod(t / 'usr/bin/q2island-inner', 0o755)
        write(t / 'usr/bin/q2islandmount', 'import sys\nsys.exit(0)\n')
        os.chmod(t / 'usr/bin/q2islandmount', 0o755)
        (t / 'run').mkdir()
        (t / 'dev').mkdir()
        for d in ('syncboss0', 'syncboss_stream0', 'video0', 'video1', 'null'):
            (t / 'dev' / d).write_bytes(b'')
        (t / 'var/log/q2').mkdir(parents=True)
        (t / 'var/lib/q2').mkdir(parents=True)
        write(t / 'scenario', scenario)
        if controllers:
            write(t / 'var/lib/q2/meta_controllers', 'left aaa:serial:1.0\nright bbb:serial:1.0\n')
        if ctl_listed:
            (t / 'run/q2island-ctl-listed').touch()
        if recover:
            (t / 'var/lib/q2/trackrecover').touch()
        if sleep_marker:
            (t / 'var/lib/q2' / sleep_marker).touch()
        write(t / 'usr/bin/q2island', wrapper_mock + wrapper_src)
        os.chmod(t / 'usr/bin/q2island', 0o755)
        r = subprocess.run([BASH, 'usr/bin/q2island', mode], cwd=td, capture_output=True, text=True, timeout=30)
        assert r.returncode == 0, (r.stdout, r.stderr, read(t / 'calls') if (t / 'calls').exists() else '')
        snap = {'code': r.returncode, 'out': r.stdout, 'err': r.stderr}
        for key, rel in (('calls', 'calls'), ('log', 'var/log/q2/island/run.txt'),
                         ('crashed', 'run/q2island/crashed'), ('retry', 'run/q2island-retry'),
                         ('retried', 'run/q2island-retried'), ('noctl', 'run/q2island-noctl'),
                         ('stop', 'run/q2island/stop'), ('try1', 'var/log/q2/island_try1.bin')):
            p = t / rel
            if key in ('calls', 'log'):
                snap[key] = read(p) if p.is_file() else ''
            else:
                snap[key] = (p.exists(), read(p) if p.is_file() and key != 'try1' else '')
        return snap


def calls_of(snap, prefix):
    return [x for x in snap['calls'].splitlines() if x.startswith(prefix)]


# Startup no pose twice: one retry, then existing fallback (PC mode) after the second failure.
s = run_wrapper('retry-fails')
calls, log = s['calls'], s['log']
assert calls.splitlines().count('inner live') == 2, calls
assert len(calls_of(s, 'unshare ')) == 2, calls
assert s['crashed'][0] and s['retry'][0] and s['retried'][0] and s['noctl'][0], s
assert log.count("no head pose from Meta's tracker after 60 s - starting it once more") == 1, log
assert log.count("no head pose from Meta's tracker after 60 s on the retry - stopping") == 1, log
assert log.count('Meta\'s tracker failed (rc=3) - starting it again once (until reboot)') == 1, log
assert 'island finished (rc=3)' in log, log
assert 'starting PC mode by itself' in log, log
pc = calls_of(s, 'systemd-run ')
assert len(pc) == 1 and '--unit=q2-island-pc' in pc[0] and 'q2usbpc --island' in pc[0], calls
assert 'flock -n 8' in calls_of(s, 'flock '), calls
inh = calls_of(s, 'systemd-inhibit ')
assert len(inh) == 2 and all('--what=sleep --mode=block --who=q2island --why=tracking' in x for x in inh), calls
mask = calls_of(s, 'systemctl mask --runtime ')
unmask = calls_of(s, 'systemctl unmask --runtime ')
assert len(mask) == 1 and 'q2-headtrack.service' in mask[0], calls
assert len(unmask) == 1 and 'q2-headtrack.service' in unmask[0], calls
assert 'systemctl start --no-block q2-headtrack.service' in calls, calls
print('wrapper startup retry fails/fallback: ok')

# Second attempt succeeds, with no controller ids and no legacy ctl-listed marker: no fallback, single retry.
for controllers, label in ((False, 'without controllers'), (True, 'with controllers')):
    s = run_wrapper('second-success', controllers=controllers)
    calls, log = s['calls'], s['log']
    assert calls.splitlines().count('inner live') == 2, (label, calls)
    assert len(calls_of(s, 'unshare ')) == 2, (label, calls)
    assert log.count("no head pose from Meta's tracker after 60 s - starting it once more") == 1, (label, log)
    assert 'on the retry - stopping' not in log, (label, log)
    assert 'island finished (rc=0)' in log, (label, log)
    assert s['crashed'][0] is False, (label, s)
    assert s['retry'][0] and s['retried'][0] and s['noctl'][0], (label, s)
    if controllers:
        assert 'controllers known (test): left=aaa:serial:1.0 right=bbb:serial:1.0' in log, (label, log)
    else:
        assert 'controllers known (test)' not in log, (label, log)
    assert not calls_of(s, 'systemd-run ') and not calls_of(s, 'setsid '), (label, calls)
    unmask = calls_of(s, 'systemctl unmask --runtime ')
    assert len(unmask) == 1 and 'q2-headtrack.service' in unmask[0], (label, calls)
    print(f'wrapper second success {label}: ok')

# Tracking worked, then went stale: timeout triggers the one retry, second attempt succeeds.
s = run_wrapper('stale-second-success', recover=True)
calls, log = s['calls'], s['log']
assert calls.splitlines().count('inner live') == 2, calls
assert log.count("no head pose from Meta's tracker after 60 s - starting it once more") == 1, log
assert 'on the retry - stopping' not in log, log
assert 'island finished (rc=0)' in log, log
assert s['crashed'][0] is False and s['retried'][0], s
assert not calls_of(s, 'systemd-run '), calls
print('wrapper stale after success then second success: ok')

# The same without /var/lib/q2/trackrecover: a tracker that worked is left running.
s = run_wrapper('stale-second-success')
assert s['calls'].splitlines().count('inner live') == 1, s['calls']
assert not s['crashed'][0] and not s['retry'][0] and not calls_of(s, 'systemd-run '), s
print('wrapper stale without trackrecover: ok')

# Stale after success on the retry: stop after one retry and use the existing fallback.
s = run_wrapper('stale-second-fails', recover=True)
calls, log = s['calls'], s['log']
assert calls.splitlines().count('inner live') == 2, calls
assert log.count("no head pose from Meta's tracker after 60 s - starting it once more") == 1, log
assert log.count("no head pose from Meta's tracker after 60 s on the retry - stopping") == 1, log
assert 'island finished (rc=3)' in log and 'starting PC mode by itself' in log, log
assert s['crashed'][0] and s['retried'][0], s
assert len(calls_of(s, 'systemd-run ')) == 1, calls
print('wrapper stale after success on retry/fallback: ok')

# Intentional stop: one clean attempt, no retry marker/crash and no fallback.
s = run_wrapper('stop')
calls, log = s['calls'], s['log']
assert calls.splitlines().count('inner live') == 1, calls
assert 'stop requested' in log and 'island finished (rc=0)' in log, log
assert not s['crashed'][0] and not s['retry'][0] and not s['retried'][0] and not s['noctl'][0], s
assert not calls_of(s, 'systemd-run ') and not calls_of(s, 'setsid '), calls
print('wrapper stop: ok')

# Non-live test mode: one run, no live recovery markers/fallback.
s = run_wrapper('test-mode', mode='test')
calls, log = s['calls'], s['log']
assert calls.splitlines().count('inner test') == 1 and 'inner live' not in calls.splitlines(), calls
tcl = calls_of(s, 'timeout ')
assert len(tcl) == 1 and tcl[0].startswith('timeout 240 '), calls
assert not s['crashed'][0] and not s['retry'][0] and not s['retried'][0], s
assert 'island finished (rc=0)' in log, log
assert 'no head pose from Meta' not in log, log
print('wrapper non-live: ok')

# Opt-in sleep keeps the v14 inhibitor policy: no block inhibitor when sleepstandby/allowsuspend exists.
for marker in ('sleepstandby', 'allowsuspend'):
    s = run_wrapper('second-success', sleep_marker=marker)
    assert s['calls'].splitlines().count('inner live') == 2, s['calls']
    assert not calls_of(s, 'systemd-inhibit '), (marker, s['calls'])
    assert 'flock -n 8' in calls_of(s, 'flock '), s['calls']
print('wrapper sleep inhibitor policy: ok')

print('tracking v14: ok')
