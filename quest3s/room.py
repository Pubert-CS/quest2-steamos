#!/usr/bin/python3
"""/opt/q3s/room (q3s-room.service): the room around you in SteamVR, behind the menus. On while /run/user/1000/q3s-room exists.

room.c makes the pictures. Each one is hung up where the head was when the cameras looked, so the room stands still while the head turns.
  room lens [test]   the numbers room.c needs, from the headset's calibration (island-inner.sh asks for them)
"""
import ctypes as c
import json
import mmap
import os
import struct
import subprocess
import sys
import time

SWITCH, SHM, CALIBRATION = '/run/user/1000/q3s-room', '/dev/shm/q2room', '/opt/q3s/persist/calibration'
SPAN, FAR = 1.15, 2.0   # as in room.c


def lens(folder=CALIBRATION, kind='live'):
    """The two cameras in front, left eye's first. The tracker's own newer calibration wins over the factory's."""
    for name in ('online/online_calibration.json', 'camera_calibration.json'):
        try:
            cams = json.load(open(f'{folder}/{name}'))['CameraCalibration']
            break
        except (OSError, ValueError, KeyError):
            continue
    else:
        raise SystemExit('no calibration of the cameras')
    front = sorted((k for k in cams if int(k['Id']) in (0, 1)), key=lambda k: k['DeviceFromCamera'][3])
    out = [kind]
    for k in front:
        assert k['Distortion']['Model'] == 'Fisheye62' and k['Projection']['Model'] == 'PinholeSymmetric' and k['ImageSize'] == [640, 480], 'another lens model'
        out += [k['Id'], *k['Projection']['Coefficients'], *k['Distortion']['Coefficients'], *k['DeviceFromCamera'][:12]]
    assert len(out) == 1 + 2 * 24, 'two cameras expected'
    return ' '.join(map(str, out))


def hang(q, p):
    """3 x 4 matrix of a picture FAR metres straight ahead of a head with this rotation (w x y z) and place."""
    w, x, y, z = q
    r = ((1-2*(y*y+z*z), 2*(x*y-w*z), 2*(x*z+w*y)), (2*(x*y+w*z), 1-2*(x*x+z*z), 2*(y*z-w*x)), (2*(x*z-w*y), 2*(y*z+w*x), 1-2*(x*x+y*y)))
    return [v for i in range(3) for v in (*r[i], p[i] - FAR * r[i][2])]


def main():
    u, n, ptr = c.c_uint64, c.c_uint32, c.c_void_p
    vr = c.CDLL('/opt/steamvr/bin/linuxarm64/libopenvr_api.so')
    err = c.c_int()
    vr.VR_InitInternal2(c.byref(err), 2, None)   # an overlay
    if err.value:
        raise SystemExit(f'SteamVR: {err.value}')
    vr.VR_GetGenericInterface.restype = ptr
    table = c.cast(vr.VR_GetGenericInterface(b'FnTable:IVROverlay_028', c.byref(err)), c.POINTER(ptr))

    def call(i, *args, kinds=()):
        return c.CFUNCTYPE(n, *kinds)(table[i])(*args)

    def must(rc):
        if rc:
            raise SystemExit(f'overlay: {rc}')
    at = u()
    must(call(1, b'local.q3s.room', b'Room', c.byref(at), kinds=(c.c_char_p, c.c_char_p, ptr)))
    must(call(11, at, 1 << 10, True, kinds=(u, n, c.c_bool)))             # both eyes side by side
    must(call(20, at, 0, kinds=(u, n)))                                   # behind everything else
    must(call(22, at, 2 * SPAN * FAR, kinds=(u, c.c_float)))

    # the port's Vulkan layer, as in tools/q2apps/panel.py
    os.environ.update(VK_ICD_FILENAMES='/opt/q2gpu/share/vulkan/icd.d/freedreno_icd.aarch64.json', Q2VR_LAYER='1', Q2VR_LOGDIR='1', Q2VR_STATUS='0', Q2VR_EXTTRACE='0', Q2VR_EXTLINEAR='0')
    c.CDLL('libvulkan.so.1', mode=c.RTLD_GLOBAL)
    tex = c.CDLL('/usr/lib/q3sapps/libq2tex.so')
    tex.q2tex_init.argtypes = (n, n, n, ptr)
    tex.q2tex_update.argtypes = (n, ptr, n)
    shown = False
    image = m = None
    last, begun, since, made = 0, time.monotonic(), time.monotonic(), 0
    steamvr = '/proc/' + subprocess.check_output(['pgrep', '-x', 'vrcompositor'], text=True).split()[0]
    while os.path.exists(SWITCH):
        time.sleep(0.004)
        if not os.path.exists(steamvr):
            raise SystemExit('SteamVR ended')                             # started again when it is back
        if m is None:
            try:
                fd = os.open(SHM, os.O_RDONLY)
                if os.fstat(fd).st_size < 8192:
                    raise OSError
                m = mmap.mmap(fd, os.fstat(fd).st_size, access=mmap.ACCESS_COPY)   # ctypes wants a writable one
                os.close(fd)
                start = c.addressof(c.c_ubyte.from_buffer(m)) + 4096
                last = struct.unpack_from('<I', m, 4)[0]
            except OSError:
                time.sleep(0.2)
                continue
        now = time.monotonic()
        seq, number, w, h = struct.unpack_from('<4I', m)
        if seq & 1 or number == last:
            if shown and now - begun > 1:                                 # the cameras stopped: no old picture of the room
                call(44, at, kinds=(u,))
                shown = False
            continue
        head = struct.unpack_from('<7d', m, 24)
        if image is None:
            data = (u * 8)()
            must(tex.q2tex_init(0, w, h, data))
            image = (data, (u * 2)(c.addressof(data), 2))                 # Texture_t: handle, TextureType_Vulkan, auto colours
        rc = tex.q2tex_update(0, start, w * 4)
        if struct.unpack_from('<I', m)[0] != seq:
            continue                                                      # a new one came in between
        call(33, at, 2, (c.c_float * 12)(*hang(head[:4], head[4:])), kinds=(u, n, ptr))   # in the driver's own space, where the pose is from
        must(rc or call(60, at, image[1], kinds=(u, ptr)))
        last, begun, made = number, now, made + 1
        if not shown:
            must(call(43, at, kinds=(u,)))
            shown = True
        if now - since > 10:
            print(f'{made / (now - since):.1f} pictures a second', flush=True)
            since, made = now, 0
    call(3, at, kinds=(u,))


if __name__ == '__main__':
    if sys.argv[1:2] == ['lens']:
        print(lens(kind='test' if 'test' in sys.argv[2:] or 'test' in (open(SWITCH).read() if os.path.exists(SWITCH) else '') else 'live'))
    else:
        main()
