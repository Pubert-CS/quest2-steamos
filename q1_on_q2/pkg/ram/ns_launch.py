#!/usr/bin/env python3
# Runs inside `unshare -m --propagation private`. Sets up private bind mounts for SteamVR (device-tree model
# SM8250, cv driver hidden, RAM openvrpaths.vrpath + RAM config dir + RAM logs, RAM Vulkan layer dir) and execs
# vrserver (or vrcompositor fallback). Zero writes to host config or /opt/steamvr.
import json, os, sys, subprocess

cfg = json.load(open(sys.argv[1], encoding='utf-8'))

def run(*a, check=True):
    r = subprocess.run(list(a), capture_output=True, text=True)
    if check and r.returncode != 0:
        sys.stderr.write('ns_launch failed: %s\n%s\n' % (' '.join(a), r.stderr))
        sys.exit(1)
    return r

def mount(*a, check=True):
    return run('mount', *a, check=check)

run('mount', '--make-rprivate', '/')

model_file = cfg['model_file']
with open(model_file, 'wb') as f:
    f.write(b'SM8250\x00')
run('mount', '--bind', model_file, '/sys/firmware/devicetree/base/model')
# cv driver uses ARMv8.4 stlurb -> SIGILL on Quest 2 (SM8250). Hide with private tmpfs.
if os.path.isdir('/opt/steamvr/drivers/cv'):
    mount('-t', 'tmpfs', 'q2nocv', '/opt/steamvr/drivers/cv')

homed = cfg['homed']
sd = cfg['sd']
openvr_dir = os.path.join(homed, '.config/openvr')
ovp_target = os.path.join(openvr_dir, 'openvrpaths.vrpath')
ovp_src = cfg['openvrpaths_src']
if os.path.isfile(ovp_target):
    mount('--bind', ovp_src, ovp_target)
elif os.path.isdir(openvr_dir):
    os.makedirs(os.path.join(os.path.dirname(ovp_src), 'empty_ovp_dir'), exist_ok=True)
    mount('--bind', os.path.dirname(ovp_src), openvr_dir)
else:
    sys.stderr.write('ns_launch: no openvr config dir on host (will rely on env defaults)\n')

cfg_target = os.path.join(sd, 'config')
if os.path.isdir(cfg_target):
    mount('--bind', cfg['vrcfg_dir'], cfg_target)

lyd = cfg['lyd_dir']
if os.path.isdir(lyd):
    mount('--bind', cfg['vk_layers_dir'], lyd)

# OpenXR active_runtime.json in RAM (only bind over existing dirs)
xr1 = os.path.join(homed, '.config/openxr')
if cfg.get('openxr_json') and os.path.isdir(xr1):
    mount('--bind', cfg['openxr_cfg_dir'], xr1)

# steamclient.so dir: bind RAM dir with symlinks if dir already exists on host
sdk_dir = os.path.join(homed, '.steam/sdkarm64')
if os.path.isdir(sdk_dir) and os.path.isdir(cfg['steam_sdk_dir']):
    mount('--bind', cfg['steam_sdk_dir'], sdk_dir)

# CAP_SYS_NICE on a RAM copy of vrcompositor-launcher (never touch /opt/steamvr inode xattrs)
lch_target = cfg.get('lch_target')
lch_ram = cfg.get('lch_ram')
if lch_target and lch_ram and os.path.isfile(lch_ram) and os.path.isfile(lch_target):
    mount('--bind', lch_ram, lch_target)

script = cfg['run_script']
if '--comp' in sys.argv[1:]:
    script = cfg['comp_script']
os.execvp('prlimit', ['prlimit', '--rtprio=95:95', '--nice=40:40', 'runuser', '-u', cfg['user'], '--', script])
