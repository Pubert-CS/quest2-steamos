#!/bin/bash
# RAM-only SteamVR launcher for Q2 with Q1 Touch model. Runs under systemd unit q2touch-vr.
set -u
if [ "$(id -u)" != 0 ]; then echo "must run as root" >&2; exit 1; fi
[ ! -e /var/lib/q2/nosteamframeid ] || { echo "nosteamframeid guard" >&2; exit 2; }
B=/opt/steamvr/bin/linuxarm64
VR=/opt/steamvr
[ -x "$B/vrserver" ] || { echo "no $B/vrserver" >&2; exit 1; }

U=steamos; id "$U" >/dev/null 2>&1 || U=deck
UIDN=$(id -u "$U"); HOMED=$(getent passwd "$U" | cut -d: -f6); SD="$HOMED/.local/share/Steam"
LOGD=/run/q1q2/vrlogs
VRCFG=/run/q1q2/vrcfg
mkdir -p "$LOGD" "$VRCFG" /run/q1q2/vk_layers /run/q1q2/lib /run/q1q2/openvr_cfg /run/q1q2/openxr_cfg/1 /run/q1q2/steam_sdk /run/q1q2/tmp
rm -f /run/q1q2/stop_vr /dev/shm/q2ctl-go

# Copy libq2vrdisplay.so into RAM (never write /var/lib/q2/vr or ~/.local/share)
LAYER_SO=""
for cand in /usr/share/q2vr/libq2vrdisplay.so /var/lib/q2/vr/libq2vrdisplay.so; do
  [ -f "$cand" ] && { LAYER_SO=$cand; break; }
done
[ -n "$LAYER_SO" ] || { echo "libq2vrdisplay.so not found" >&2; exit 1; }
cp -f "$LAYER_SO" /run/q1q2/lib/libq2vrdisplay.so && chmod 755 /run/q1q2/lib/libq2vrdisplay.so

# CAP_SYS_NICE on RAM copy of vrcompositor-launcher (bind-mounted inside private namespace only)
LCH_TARGET="$B/vrcompositor-launcher"; LCH_RAM=""
if [ -f "$LCH_TARGET" ]; then
  cp -f "$LCH_TARGET" /run/q1q2/lib/vrcompositor-launcher && chmod 755 /run/q1q2/lib/vrcompositor-launcher
  if setcap cap_sys_nice+eip /run/q1q2/lib/vrcompositor-launcher 2>/dev/null; then LCH_RAM=/run/q1q2/lib/vrcompositor-launcher; fi
fi

# Vulkan layer manifest (identical extensions to q2vrtest)
cat > /run/q1q2/vk_layers/q2vrdisplay.json <<'LJSON'
{ "file_format_version": "1.2.0", "layer": { "name": "VK_LAYER_Q2_vrdisplay", "type": "GLOBAL", "library_path": "/run/q1q2/lib/libq2vrdisplay.so",
  "api_version": "1.3.0", "implementation_version": "1", "description": "Quest 2 panel as a direct-mode display for SteamVR",
  "functions": { "vkGetInstanceProcAddr": "q2vr_GetInstanceProcAddr", "vkGetDeviceProcAddr": "q2vr_GetDeviceProcAddr" },
  "instance_extensions": [ { "name": "VK_KHR_display", "spec_version": "23" }, { "name": "VK_EXT_direct_mode_display", "spec_version": "1" },
    { "name": "VK_EXT_display_surface_counter", "spec_version": "1" }, { "name": "VK_EXT_acquire_xlib_display", "spec_version": "1" },
    { "name": "VK_EXT_acquire_drm_display", "spec_version": "1" }, { "name": "VK_KHR_get_display_properties2", "spec_version": "1" } ],
  "device_extensions": [ { "name": "VK_EXT_display_control", "spec_version": "1", "entrypoints": [ "vkDisplayPowerControlEXT", "vkRegisterDeviceEventEXT", "vkRegisterDisplayEventEXT", "vkGetSwapchainCounterEXT" ] } ],
  "enable_environment": { "Q2VR_LAYER": "1" }, "disable_environment": { "Q2VR_LAYER_DISABLE": "1" } } }
LJSON

cat > /run/q1q2/openvr_cfg/openvrpaths.vrpath <<'OVRP'
{ "config": [ "/run/q1q2/vrcfg" ], "external_drivers": [ "/run/q1q2/q2hmd" ], "jsonid": "vrpathreg", "log": [ "/run/q1q2/vrlogs" ], "runtime": [ "/opt/steamvr" ], "version": 1 }
OVRP

# OpenXR runtime json (SteamXR) in RAM
XRJ=$(ls /opt/steamvr/steamxr_linuxarm64.json /opt/steamvr/steamxr_linux*.json 2>/dev/null | head -n 1 || true)
if [ -n "$XRJ" ]; then ln -sfn "$XRJ" /run/q1q2/openxr_cfg/1/active_runtime.json; fi

# steamclient.so and steam-launch-wrapper symlinks in RAM dir
SC=$(ls "$SD"/linuxarm64/steamclient.so "$SD"/steamrtarm64/steamclient.so 2>/dev/null | head -n 1 || true)
if [ -n "$SC" ]; then
  ln -sf "$SC" /run/q1q2/steam_sdk/steamclient.so
  SLW=$(dirname "$SC")/steam-launch-wrapper
  [ -e "$SLW" ] || SLW="$SD/linuxarm64/steam-launch-wrapper"
  [ -e "$SLW" ] && ln -sf "$SLW" /run/q1q2/steam_sdk/steam-launch-wrapper
fi

# GPU ICD selection (same logic as q2vrtest: vrgpu default on -> /opt/q2gpu)
TUPRIO=$(tr -cd '0-9,' < /var/lib/q2/tuprio 2>/dev/null || true); TUPRIO=${TUPRIO:-1,1,5,9}
ICD=$(ls /opt/q2gl/share/vulkan/icd.d/freedreno_icd*.json 2>/dev/null | head -n 1 || true)
Q2TU=$(ls /opt/q2tu/share/vulkan/icd.d/freedreno_icd*.json 2>/dev/null | head -n 1 || true)
if [ -n "$Q2TU" ] && [ "$(cat /var/lib/q2/q2tu 2>/dev/null || true)" != 0 ]; then ICD=$Q2TU; fi
Q2GPUICD=/opt/q2gpu/share/vulkan/icd.d/freedreno_icd.aarch64.json
if [ -f "$Q2GPUICD" ] && [ "$(cat /var/lib/q2/vrgpu 2>/dev/null || true)" != 0 ]; then ICD=$Q2GPUICD; fi
[ -n "$ICD" ] || { echo "no freedreno ICD json found" >&2; exit 1; }

# Panel rate via q2kmsd (as in q2vrtest): 60, 72, 90; 120 only if the screen offers it, else 90
VRHZ=$(tr -cd 0-9 < /var/lib/q2/vrhz 2>/dev/null || true); VRHZ=${VRHZ:-72}
case $VRHZ in 60|72|90|120) ;; *) VRHZ=72;; esac
PANELHZ=90
if [ "$VRHZ" != 90 ] && [ -S /run/q2kms-ctl.sock ]; then
  if q2kms hz "$VRHZ" >/dev/null 2>&1; then PANELHZ=$VRHZ; else VRHZ=90; fi
elif [ -S /run/q2kms-ctl.sock ]; then
  q2kms hz 90 >/dev/null 2>&1 || true
fi
echo "$PANELHZ" > /run/q1q2/panel_hz_state
PDEF=22; [ -e /run/q2kms.ready ] && { PDEF=27; case $PANELHZ in 60) PDEF=35;; 72) PDEF=32;; 120) PDEF=24;; esac; }
PHOTON=$(tr -cd 0-9 < /var/lib/q2/photonms 2>/dev/null || true); PHOTON=${PHOTON:-$PDEF}
PSCALE=$(tr -cd 0-9 < /var/lib/q2/panelscale 2>/dev/null || true); PSCALE=${PSCALE:-65}
DW=1920; DH=3664
if [ -e /run/q2kms.scale ] && [ "$PSCALE" -ge 40 ] && [ "$PSCALE" -lt 100 ]; then
  DW=$(( 1920 * PSCALE / 100 / 4 * 4 )); DH=$(( 3664 * PSCALE / 100 / 4 * 4 ))
fi
IPDPOS=$(tr -cd 123 < /var/lib/q2/ipdpos 2>/dev/null | head -c 1 || true); IPDPOS=${IPDPOS:-2}
EYESWAP=$(tr -cd 01 < /var/lib/q2/eyeswap 2>/dev/null | head -c 1 || true); EYESWAP=${EYESWAP:-0}
SSCALE=$(tr -cd 0-9. < /var/lib/q2/vrscale 2>/dev/null || true); SSCALE=${SSCALE:-1.0}
OVLQ=$(tr -cd 0-3 < /var/lib/q2/overlayq 2>/dev/null | head -c 1 || true); OVLQ=${OVLQ:-1}
CTU=$(tr -cd 'a-z_,-' < /var/lib/q2/compositor_tu 2>/dev/null || true); CTU=${CTU:-nobin,hiprio,flushall}; [ "$CTU" = - ] && CTU=""
VB_LEAD=$(tr -cd 0-9 < /var/lib/q2/vblead 2>/dev/null || true); VB_LEAD=${VB_LEAD:-15000}
KMSTRIM=$(tr -cd 0-9 < /var/lib/q2/kmstrim 2>/dev/null || true); KMSTRIM=${KMSTRIM:-0}
VRDIRECT=$(tr -cd 01 < /var/lib/q2/vrdirect 2>/dev/null | head -c 1 || true); VRDIRECT=${VRDIRECT:-1}

# Build steamvr.vrsettings in RAM (merge non-conflicting user settings from host read-only)
python3 -B - "$VRCFG/steamvr.vrsettings" "$SD/config/steamvr.vrsettings" "$SSCALE" "$OVLQ" "$VRHZ" <<'PYSET'
import json, sys, re
new_p, old_p = sys.argv[1], sys.argv[2]
sscale, ovlq, vrhz = float(sys.argv[3]), int(sys.argv[4]), int(sys.argv[5])
cfg = {
  "steamvr": {
    "forcedDriver": "q2hmd", "activateMultipleDrivers": False, "requireHmd": True,
    "useFacetRenderer": False, "motionSmoothing": False, "enableLinuxVulkanAsync": False,
    "preferredRefreshRate": vrhz, "enableHomeApp": False, "mirrorView": 0,
    "renderSystemLayerInDistortPass": False, "enableAchromaticDistortion": False,
    "enableSimplifiedShaders": False, "supersampleManualOverride": True, "supersampleScale": sscale,
    "overlayRenderQuality_2": ovlq, "pauseCompositorOnStandby": False
  },
  "power": { "pauseCompositorOnStandby": False, "turnOffScreensTimeout": 1800 },
  "driver_q2hmd": { "enable": True, "ignoreSystemWhileMoving": True },
  "driver_cv": { "enable": False },
  "driver_lighthouse": { "enable": False },
  "driver_oculus": { "enable": False },
  "dashboard": {
    "enableDashboard": True, "steamMatchesHMDFramerate": False,
    "allowSystemShutdown": False, "allowSystemRestart": False, "allowSystemSleep": True
  },
  "openvr.component.vrcompositor": {}
}
try:
    old = json.load(open(old_p, encoding='utf-8'))
    for sec, vals in old.items():
        if not isinstance(vals, dict): continue
        if sec in ('steamvr', 'driver_q2hmd', 'driver_cv', 'driver_lighthouse', 'driver_oculus', 'power'): continue
        tgt = cfg.setdefault(sec, {})
        for k, v in vals.items():
            if sec == 'openvr.component.vrcompositor' and 'oculus_touch' in k and 'CurrentURL' in k:
                continue
            if k not in tgt: tgt[k] = v
except Exception:
    pass
# Pre-seed dashboard bindings URL for every oculus_touch CurrentURL_steamvrinput key we know or can discover on this SteamVR build.
url = 'file:///run/q1q2/q2hmd/resources/input/q2_touch_vrcompositor_bindings.json'
keys = {'oculus_touch_CurrentURL_steamvrinput', 'oculus_touch_250820_CurrentURL_steamvrinput'}
extra_lines = set()
for b in ('/opt/steamvr/bin/linuxarm64/vrserver', '/opt/steamvr/bin/linuxarm64/vrcompositor'):
    try:
        data = open(b, 'rb').read()
    except Exception:
        continue
    for m in re.finditer(rb'[ -~]{6,}', data):
        s = m.group(0).decode('ascii', 'ignore')
        if 'CurrentURL' not in s: continue
        if s.startswith('oculus_touch') and 'steamvrinput' in s and '%' not in s and len(s) < 120:
            keys.add(s)
        if '%s' in s and 'CurrentURL' in s and 'steamvrinput' in s:
            for ct in ('oculus_touch', 'oculus_touch_250820'):
                cand = s.replace('%s', ct)
                if cand.startswith('oculus_touch') and len(cand) < 120:
                    keys.add(cand)
for k in sorted(keys):
    cfg['openvr.component.vrcompositor'][k] = url
extra_lines.add('openvr.component.vrcompositor oculus_touch_250820_CurrentURL_steamvrinput')
extra_lines.add('openvr.component.vrcompositor oculus_touch_CurrentURL_steamvrinput')
for k in sorted(keys):
    extra_lines.add('openvr.component.vrcompositor ' + k)
open('/run/q1q2/binding_keys.txt', 'w', encoding='utf-8', newline='\n').write('\n'.join(sorted(extra_lines)) + '\n')
with open(new_p, 'w', encoding='utf-8', newline='\n') as f:
    json.dump(cfg, f, indent=2)
PYSET

# Environment script run by `runuser` INSIDE the private mount namespace (same as q2vrtest /tmp/q2vr-run.sh)
cat > /run/q1q2/vr_run_env.sh <<EOF
#!/bin/sh
export HOME="$HOMED" USER=$U XDG_RUNTIME_DIR=/run/user/$UIDN DISPLAY=:0 LANG=C.UTF-8
Q2EXTLIN=0; [ -e /var/lib/q2/extlinear ] && Q2EXTLIN=1
export VK_ICD_FILENAMES="$ICD" LD_LIBRARY_PATH="$B:/opt/q2gl/lib" Q2VR_LAYER=1 Q2VR_HOSTIMPORT=$VRDIRECT Q2VR_EXTTRACE=0 Q2VR_EXTLINEAR=\$Q2EXTLIN
export VK_LAYER_PATH="/run/q1q2/vk_layers" VK_ADD_LAYER_PATH="/run/q1q2/vk_layers"
export Q2VR_DISPLAY_W=$DW Q2VR_DISPLAY_H=$DH Q2VR_PANEL_HZ=$PANELHZ
export VRCOMPOSITOR_TU_DEBUG="$CTU"
export Q2VR_VBLEAD_US=$VB_LEAD Q2VR_KMSTRIM=$KMSTRIM Q2VR_TW=0 TU_KGSL_PRIO=$TUPRIO
export Q2VR_EYESWAP=$EYESWAP Q2VR_IPDPOS=$IPDPOS Q2VR_OLDLENS=0 Q2VR_HZ=$VRHZ Q2VR_PHOTON_MS=$PHOTON
export Q2VR_DRIVER_ROOT=/run/q1q2/q2hmd Q2OSSDK_SHM=/dev/shm/q2ossdk Q2VR_MESHRES=0 Q2VR_PRED_PCT=75
[ -e /var/lib/q2/vrwatchdog ] || export STEAMVR_DISABLE_THREAD_WATCHDOGS=1
[ -r /var/lib/q2/vrenv ] && . /var/lib/q2/vrenv
cd $B
exec ./vrserver --keepalive
EOF
chmod 755 /run/q1q2/vr_run_env.sh
sed 's#exec ./vrserver --keepalive#export VK_LOADER_DEBUG=error,warn; exec ./vrcompositor -debug#' /run/q1q2/vr_run_env.sh > /run/q1q2/vr_run_comp_env.sh
chmod 755 /run/q1q2/vr_run_comp_env.sh

# ns_launch config
python3 -B - <<PYNS
import json
cfg = {
    'user': '$U', 'homed': '$HOMED', 'sd': '$SD',
    'model_file': '/run/q1q2/model_sm8250',
    'openvrpaths_src': '/run/q1q2/openvr_cfg/openvrpaths.vrpath',
    'vrcfg_dir': '/run/q1q2/vrcfg',
    'lyd_dir': '$HOMED/.local/share/vulkan/implicit_layer.d',
    'vk_layers_dir': '/run/q1q2/vk_layers',
    'openxr_json': '$XRJ',
    'openxr_cfg_dir': '/run/q1q2/openxr_cfg',
    'steam_sdk_dir': '/run/q1q2/steam_sdk',
    'lch_target': '$LCH_TARGET',
    'lch_ram': '$LCH_RAM',
    'run_script': '/run/q1q2/vr_run_env.sh',
    'comp_script': '/run/q1q2/vr_run_comp_env.sh',
}
open('/run/q1q2/ns_cfg.json', 'w').write(json.dumps(cfg, indent=2))
PYNS

chmod 755 /run/q1q2 /run/q1q2/q2hmd
chmod -R a+rX /run/q1q2/q2hmd /run/q1q2/vk_layers /run/q1q2/lib /run/q1q2/openvr_cfg /run/q1q2/openxr_cfg /run/q1q2/steam_sdk
chown -R "$U":"$U" "$LOGD" "$VRCFG" /run/q1q2/openvr_cfg 2>/dev/null || chmod -R a+w "$LOGD" "$VRCFG"
chown "$U":"$U" "$VRCFG/steamvr.vrsettings" 2>/dev/null || chmod 666 "$VRCFG/steamvr.vrsettings"

if [ "$(findmnt -n -o FSTYPE -T /tmp 2>/dev/null || true)" = "tmpfs" ]; then S=/tmp/q2vr; else S=/run/q1q2/q2vr_state; fi
mkdir -p "$S"; chmod 1777 "$S"; rm -f "$S/stop" "$S/pid"
echo "running" > "$S/state"

cleanup() {
  [ "${CLEANED:-0}" = 1 ] && return 0
  CLEANED=1
  trap '' TERM INT EXIT
  echo "$(date +%T.%3N) start_vr.sh cleanup" >> "$LOGD/launcher.log"
  touch /run/q1q2/stop_vr "$S/stop" 2>/dev/null || true
  rm -f /dev/shm/q2ctl-go
  # Kill exact process names (never pkill -f patterns that could match our own shell)
  for p in vrserver vrcompositor vrmonitor vrwebhelper vrcompositor-launcher; do
    pkill -TERM -x "$p" 2>/dev/null || true
  done
  [ -n "${VRS_PID:-}" ] && kill -TERM "$VRS_PID" 2>/dev/null || true
  sleep 3
  for p in vrserver vrcompositor vrmonitor vrwebhelper vrcompositor-launcher; do
    pkill -KILL -x "$p" 2>/dev/null || true
  done
  if [ "$(cat /run/q1q2/panel_hz_state 2>/dev/null || echo 90)" != 90 ] && [ -S /run/q2kms-ctl.sock ]; then
    q2kms hz 90 >/dev/null 2>&1 && echo "$(date +%T.%3N) panel restored to 90 Hz" >> "$LOGD/launcher.log"
  fi
  rm -f "$S/pid" "$S/stop"; echo stopped > "$S/state"
}
trap cleanup EXIT
trap 'exit 0' TERM INT HUP

echo $$ > "$S/pid"
echo "$(date +%T.%3N) launching vrserver (model SM8250, RAM driver /run/q1q2/q2hmd, ICD $ICD, ${DW}x${DH} @ ${VRHZ}Hz)" >> "$LOGD/launcher.log"
unshare -m --propagation private /usr/bin/python3 -B /run/q1q2/ns_launch.py /run/q1q2/ns_cfg.json > "$LOGD/vrserver-stdout.txt" 2>&1 &
VRS_PID=$!

# Touch /dev/shm/q2ctl-go after Steam finishes SetActionManifestPath (+3 s), just like q2vrtest (driver also has ~20 s fallback).
(
  n=0
  while [ "$n" -lt 180 ]; do
    [ -e /run/q1q2/stop_vr ] && exit 0
    grep -a -q "SetActionManifestPath: Remembering call from steam.client" "$LOGD/vrserver.txt" 2>/dev/null && break
    sleep 0.5; n=$((n+1))
  done
  sleep 3
  [ -e /run/q1q2/stop_vr ] || touch /dev/shm/q2ctl-go
  echo "q2ctl-go touched after $((n/2)) s" >> "$LOGD/launcher.log"
) &

# Fallback manual vrcompositor start if vrserver didn't bring it up in 8 s
(
  sleep 8
  [ -e /run/q1q2/stop_vr ] && exit 0
  if ! pgrep -u "$U" -x vrcompositor >/dev/null 2>&1; then
    echo "$(date +%T.%3N) starting vrcompositor manually in namespace" >> "$LOGD/launcher.log"
    unshare -m --propagation private /usr/bin/python3 -B /run/q1q2/ns_launch.py /run/q1q2/ns_cfg.json --comp >> "$LOGD/vrcompositor-stdout.txt" 2>&1 &
  fi
) &

# Monitor loop: hard cap 6 h, low-battery guard (<8%), status snapshots every 15 s into RAM log.
n=0
while :; do
  sleep 5; n=$((n+5))
  [ -f /run/q1q2/stop_vr ] && { echo "stop requested" >> "$LOGD/launcher.log"; break; }
  [ "$n" -ge 21600 ] && { echo "6h safety limit reached" >> "$LOGD/launcher.log"; break; }
  if ! kill -0 "$VRS_PID" 2>/dev/null && ! pgrep -u "$U" -x vrserver >/dev/null 2>&1; then
    echo "$(date +%T.%3N) vrserver exited after ${n}s" >> "$LOGD/launcher.log"; break
  fi
  CAP=""
  for b in /sys/class/power_supply/*; do
    [ -r "$b/capacity" ] || continue
    c=$(cat "$b/capacity" 2>/dev/null || echo 100)
    case "$c" in ''|*[!0-9]*) continue;; esac
    [ "$c" -lt 8 ] && [ "$(cat "$b/status" 2>/dev/null)" = "Discharging" ] && CAP=1
  done
  [ -n "$CAP" ] && { echo "low battery guard triggered (<8%) - stopping SteamVR cleanly" >> "$LOGD/launcher.log"; break; }
  if [ $((n % 15)) = 0 ]; then
    python3 -B - "$LOGD/monitor.log" <<'PYMON' 2>/dev/null || true
import os, struct, sys
out = open(sys.argv[1], 'a', encoding='utf-8')
up = open('/proc/uptime').read().split()[0]
line = f't={up} vrserver={int(bool(os.system("pgrep -x vrserver >/dev/null 2>&1")==0))} vrcompositor={int(bool(os.system("pgrep -x vrcompositor >/dev/null 2>&1")==0))}'
p = '/dev/shm/q2ossdk'
if os.path.exists(p):
    d = open(p, 'rb').read(0x220)
    if len(d) == 0x220 and struct.unpack_from('<I', d, 0)[0] == 0x4f533251:
        hv = struct.unpack_from('<I', d, 0x30)[0]; hst = struct.unpack_from('<I', d, 0x34)[0]
        line += f' q2ossdk(head={hv}/0x{hst:x}'
        for off in (0xa0, 0x140):
            conn = struct.unpack_from('<I', d, off+8)[0]
            btn = struct.unpack_from('<I', d, off+0xc)[0]
            st = struct.unpack_from('<I', d, off+0x34)[0]
            line += f' c={conn}/0x{st:x}/btn=0x{btn:x}'
        line += ')'
else:
    line += ' q2ossdk=absent'
out.write(line + '\n'); out.close()
PYMON
  fi
done
