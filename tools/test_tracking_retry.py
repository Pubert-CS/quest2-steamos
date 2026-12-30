#!/usr/bin/env python3
"""q2island live no-pose timeout: both attempts time out; the wrapper retries once, then falls back."""
import os, re, shutil, subprocess, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INNER = ROOT / 'image/src/island/q2island-inner.sh'
WRAPPER = ROOT / 'image/src/island/q2island.sh'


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


for script in (INNER, WRAPPER):
    subprocess.run([BASH, '-n', str(script.relative_to(ROOT))], cwd=ROOT, check=True)

inner_src = read(INNER)
m = re.search(r'^check_no_pose\(\) \{\n.*?^\}\n', inner_src, re.M | re.S)
assert m, 'check_no_pose not found in q2island-inner.sh'
check_no_pose = m.group(0)
assert '[ ! -e /run/q2island-retry ]' not in inner_src
assert 'if [ "$MODE" = live ] && [ ! -e /run/q2island-retry ]' not in inner_src
assert 'if check_no_pose; then sleep 1; break; fi' in inner_src

# The real timeout function from q2island-inner.sh, with mocked clock/log and temporary paths.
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
nows() { echo "$CLOCK"; }
log() { printf '%s\n' "$*" >> "$T/log"; }
fail() { echo "inner timeout: $*" >&2; exit 1; }
clear_case() {
  rm -f "$RUN/crashed" "$RETRY" "$METAPOSE" "$T/log"
  mkdir -p "$RUN" "$(dirname "$METAPOSE")"
  : > "$T/log"
  MP=$$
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
[ -e "$RUN/crashed" ] && [ -e "$RETRY" ] || fail "stopped reporting missing markers"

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

clear_case
MODE=live
CLOCK=60
if ! check_no_pose; then fail "first attempt did not time out"; fi
[ -e "$RUN/crashed" ] && [ -e "$RETRY" ] || fail "first timeout missing markers"
grep -q "no head pose from Meta's tracker after 60 s - starting it once more" "$T/log" || fail "first timeout log"
if grep -q "on the retry" "$T/log"; then fail "first timeout logged as retry"; fi

# Attempt two starts with the retry marker already there; inner cleanup removes crashed only.
rm -f "$RUN/crashed"
: > "$T/log"
if ! check_no_pose; then fail "retry attempt did not time out"; fi
[ -e "$RUN/crashed" ] && [ -e "$RETRY" ] || fail "retry timeout missing markers"
grep -q "no head pose from Meta's tracker after 60 s on the retry - stopping" "$T/log" || fail "retry timeout log"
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
echo "inner timeout: ok"
'''.replace('__CHECK_NO_POSE__', check_no_pose)

with tempfile.TemporaryDirectory(prefix='q2retry_inner_') as td:
    write(Path(td) / 'inner_test.sh', inner_test)
    r = subprocess.run([BASH, 'inner_test.sh'], cwd=td, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, (r.stdout, r.stderr)

# Run the real q2island wrapper with temp paths and mocks for host services; its unshare mock
# executes the temp inner script, which runs the real check_no_pose function against a scenario.
wrapper_src = read(WRAPPER).replace('#!/bin/sh\n', '', 1)
for old, new in (
    ('/usr/bin/q2island-inner', '$T/usr/bin/q2island-inner'),
    ('/usr/bin/q2usbpc', '$T/usr/bin/q2usbpc'),
    ('/var/log/q2', '$T/var/log/q2'),
    ('/var/lib/q2', '$T/var/lib/q2'),
    ('/run/', '$T/run/'),
    ('/dev/', '$T/dev/'),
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
    *) return 0 ;;
  esac
}
fuser() { printf 'fuser %s\n' "$*" >> "$T/calls"; return 1; }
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
mkdir -p "$RUN" "$(dirname "$METAPOSE")"
rm -f "$RUN/crashed"
n=0
[ -f "$T/attempt" ] && n=$(cat "$T/attempt")
n=$((n + 1))
echo "$n" > "$T/attempt"
T0=0
CLOCK=65
MP=$$
nows() { echo "$CLOCK"; }
log() { printf '%s\n' "$*" >> "$T/var/log/q2/island/run.txt"; }
pose_status() {
  printf 't+%s.0s: newest state at 7f00, age %s ms, new states/5s %s (biggest gap 1.0 ms; state age avg 0.1 max 0.2 ms, 0 unstable reads), q=(1.000 0.000 0.000 0.000) p=(0.000 1.600 0.000) flags 0\n' "$1" "$2" "$3" >> "$METAPOSE"
  printf '  controllers: memory not found yet\n' >> "$METAPOSE"
}
__CHECK_NO_POSE__
SCENARIO=$(cat "$T/scenario" 2>/dev/null)
case "$SCENARIO" in
  retry-fails) CLOCK=65 ;;
  second-success)
    CLOCK=65
    if [ "$n" = 2 ]; then pose_status 65 0.2 500; fi ;;
  test-mode) CLOCK=100; MODE=test ;;
esac
if check_no_pose; then exit 3; fi
exit 0
'''.replace('__CHECK_NO_POSE__', check_no_pose)


def run_wrapper(scenario, mode='live'):
    with tempfile.TemporaryDirectory(prefix='q2retry_wrap_') as td:
        t = Path(td)
        (t / 'usr/bin').mkdir(parents=True)
        write(t / 'usr/bin/q2usbpc', '#!/bin/bash\n')
        os.chmod(t / 'usr/bin/q2usbpc', 0o755)
        write(t / 'usr/bin/q2island-inner', inner_mock)
        os.chmod(t / 'usr/bin/q2island-inner', 0o755)
        (t / 'dev').mkdir()
        for d in ('syncboss0', 'syncboss_stream0', 'video0', 'video1', 'null'):
            (t / 'dev' / d).write_bytes(b'')
        write(t / 'scenario', scenario)
        write(t / 'q2island.sh', wrapper_mock + wrapper_src)
        r = subprocess.run([BASH, 'q2island.sh', mode], cwd=td, capture_output=True, text=True, timeout=30)
        assert r.returncode == 0, (r.stdout, r.stderr)
        snap = {'code': r.returncode, 'out': r.stdout, 'err': r.stderr}
        for key, rel in (('calls', 'calls'), ('log', 'var/log/q2/island/run.txt'),
                         ('crashed', 'run/q2island/crashed'), ('retry', 'run/q2island-retry'),
                         ('retried', 'run/q2island-retried'), ('try1', 'var/log/q2/island_try1.bin')):
            p = t / rel
            if key in ('calls', 'log'):
                snap[key] = read(p) if p.is_file() else ''
            else:
                snap[key] = (p.exists(), read(p) if p.is_file() and key != 'try1' else '')
        return snap


# Retry fails: one retry, both attempts time out with crash markers and accurate logs, then fallback.
s = run_wrapper('retry-fails')
calls, log = s['calls'], s['log']
assert calls.splitlines().count('inner live') == 2, calls
assert len([x for x in calls.splitlines() if x.startswith('unshare ')]) == 2, calls
assert s['crashed'] == (True, ''), s
assert s['retry'][0] and s['retried'][0], s
assert log.count("no head pose from Meta's tracker after 60 s - starting it once more") == 1, log
assert log.count("no head pose from Meta's tracker after 60 s on the retry - stopping") == 1, log
assert log.count('starting it once more') == 1, log
assert 'island finished (rc=3)' in log, log
assert 'systemctl mask --runtime q2-headtrack.service' in calls, calls
assert 'systemctl unmask --runtime q2-headtrack.service' in calls, calls
assert 'systemctl start --no-block q2-headtrack.service' in calls, calls
assert 'systemd-run --no-block --collect --unit=q2-island-pc ' in calls, calls
assert len([x for x in calls.splitlines() if x.startswith('systemd-run ')]) == 1, calls
print('wrapper retry fails: ok')

# Second attempt succeeds: no third start, crash marker cleared, no fallback PC mode.
s = run_wrapper('second-success')
calls, log = s['calls'], s['log']
assert calls.splitlines().count('inner live') == 2, calls
assert len([x for x in calls.splitlines() if x.startswith('unshare ')]) == 2, calls
assert log.count("no head pose from Meta's tracker after 60 s - starting it once more") == 1, log
assert 'on the retry - stopping' not in log, log
assert 'island finished (rc=0)' in log, log
assert not s['crashed'][0], s
assert s['retry'][0] and s['retried'][0], s
assert 'systemd-run' not in calls and 'setsid' not in calls, calls
assert 'systemctl unmask --runtime q2-headtrack.service' in calls, calls
assert 'systemctl start --no-block q2-headtrack.service' in calls, calls
print('wrapper second success: ok')

# Non-live test mode: one run, no live timeout/retry markers.
s = run_wrapper('test-mode', 'test')
calls, log = s['calls'], s['log']
assert calls.splitlines().count('inner test') == 1 and 'inner live' not in calls.splitlines(), calls
assert len([x for x in calls.splitlines() if x.startswith('unshare ')]) == 1, calls
assert 'timeout 240 ' in calls, calls
assert not s['crashed'][0] and not s['retry'][0] and not s['retried'][0], s
assert 'island finished (rc=0)' in log, log
assert 'no head pose from Meta' not in log, log
print('wrapper non-live: ok')

print('tracking retry: ok')
