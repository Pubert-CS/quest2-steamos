#!/usr/bin/env python3
"""Mocked tests for room_setup.py: real manifest/launcher validation, read-only Chaperone status,
fail-closed unsupported/missing paths, no game/service launches, and bundle inclusion.  No headset,
no SteamVR, no OpenVR call is made here."""
import ast
import ctypes as C
import importlib.util
import json
import struct
import sys
import tarfile
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'q2apps'))
sys.dont_write_bytecode = True
import room_setup as rs

ARM64 = 183
X86_64 = 62


def elf(machine):
    return b'\x7fELF\x02\x01\x01' + b'\x00' * 9 + struct.pack('<HH', 2, machine)


class FakeSession:
    """Only the read-only/launch surface the helper is allowed to use; forbidden calls fail as missing."""

    def __init__(self, apps=True, installed=True, scene_state=0, scene_pid=0, setup_pid=0,
                 cal_state=1, size=(3.4, 2.7), rect=None, bounds=False, driver=False,
                 launch_error=0, file_factory=None):
        self.apps_available = apps
        self.installed = installed
        self.scene_state = scene_state
        self.scene_pid = scene_pid
        self.setup_pid = setup_pid
        self.cal_state = cal_state
        self.size = size
        self.rect = rect if rect is not None else [
            [1.7, 0.0, 1.35], [1.7, 0.0, -1.35], [-1.7, 0.0, -1.35], [-1.7, 0.0, 1.35]]
        self.bounds = bounds
        self.driver = driver
        self.launch_error = launch_error
        self.calls = []
        self.closed = False
        self.file_factory = file_factory

    def close(self):
        self.closed = True

    def is_application_installed(self, app_key):
        self.calls.append(('is_application_installed', app_key))
        return self.installed if self.apps_available else None

    def get_application_process_id(self, app_key):
        self.calls.append(('get_application_process_id', app_key))
        return self.setup_pid if self.apps_available else None

    def launch_application(self, app_key):
        self.calls.append(('launch_application', app_key))
        return self.launch_error if self.apps_available else None

    def get_scene_state(self):
        self.calls.append(('get_scene_state',))
        return self.scene_state if self.apps_available else None

    def get_current_scene_process_id(self):
        self.calls.append(('get_current_scene_process_id',))
        return self.scene_pid if self.apps_available else None

    def chaperone_state(self):
        self.calls.append(('chaperone_state',))
        return self.cal_state

    def play_area_size(self):
        self.calls.append(('play_area_size',))
        return self.size

    def play_area_rect(self):
        self.calls.append(('play_area_rect',))
        return self.rect

    def bounds_visible(self):
        self.calls.append(('bounds_visible',))
        return self.bounds

    def driver_provided_chaperone(self):
        self.calls.append(('driver_provided_chaperone',))
        return self.driver


def make_tree(td, entry=None, tool_kind='elf-arm', create_tool=True, create_lib=True,
              tool_rel='steamvr_room_setup/linuxarm64/steamvr_room_setup', manifest=True):
    root = Path(td) / 'steamvr'
    tools = root / 'tools'
    tools.mkdir(parents=True)
    if manifest:
        if entry is None:
            entry = {
                'app_key': rs.APP_KEY,
                'launch_type': 'binary',
                'binary_path_linux_arm': tool_rel,
                'arguments': '-popupwindow',
                'strings': {'en_us': {'name': 'SteamVR Room Setup'}},
            }
        (tools / 'tools.vrmanifest').write_text(
            json.dumps({'source': 'builtin', 'applications': [entry]}), encoding='utf-8')
    if create_tool:
        path = tools / tool_rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if tool_kind == 'elf-arm':
            path.write_bytes(elf(ARM64))
        elif tool_kind == 'elf-x86':
            path.write_bytes(elf(X86_64))
        elif tool_kind == 'script-arm':
            path.write_text('#!/bin/sh\nexec "$(dirname "$0")/payload" "$@"\n', encoding='utf-8')
            (path.parent / 'payload').write_bytes(elf(ARM64))
        elif tool_kind == 'script-x86':
            path.write_text('#!/bin/sh\nexec "$(dirname "$0")/payload" "$@"\n', encoding='utf-8')
            (path.parent / 'payload').write_bytes(elf(X86_64))
        elif tool_kind == 'script-empty':
            path.write_text('#!/bin/sh\nexec /x86_64/thing "$@"\n', encoding='utf-8')
        else:
            raise AssertionError(tool_kind)
    if create_lib:
        lib = root / 'bin/linuxarm64/libopenvr_api.so'
        lib.parent.mkdir(parents=True, exist_ok=True)
        lib.write_bytes(elf(ARM64))
    return root


def codes(blockers):
    return {b['code'] for b in blockers}


def run_status(root, session=None, platform='linux-arm64', running=True, factory=None):
    if factory is None:
        def factory(path):
            return session
    return rs.get_status(vr_root=root, platform_name=platform, steamvr_running=running,
                         openvr_factory=factory)


def run_launch(root, session=None, platform='linux-arm64', running=True, factory=None):
    if factory is None:
        def factory(path):
            return session
    return rs.launch_room_setup(vr_root=root, platform_name=platform, steamvr_running=running,
                                openvr_factory=factory)


with mock.patch.object(rs, '_is_executable', lambda p: p.is_file()):
    # 1. Unsupported host/platform fails closed before opening SteamVR or touching files.
    called = []
    res = run_status(Path('/does/not/exist'), platform='win32-AMD64',
                     factory=lambda p: called.append(p))
    assert res['supported'] is False and res['calibrated'] is False
    assert res['setup_available'] is False and res['launch_available'] is False
    assert 'unsupported_platform' in codes(res['blockers'])
    assert 'unsupported_platform' in codes(res['setup_blockers'])
    assert 'unsupported_platform' in codes(res['launch_blockers'])
    assert not called and res['play_area'] is None and res['safety_notice']
    out = run_launch(Path('/does/not/exist'), platform='linux-x86_64',
                     factory=lambda p: called.append(p))
    assert not out['ok'] and not out['launched'] and not called
    assert 'unsupported_platform' in codes(out['blockers'])

    with tempfile.TemporaryDirectory() as td:
        root = make_tree(td, manifest=False)
        res = run_status(root, FakeSession())
        assert 'room_setup_manifest_missing' in codes(res['setup_blockers'])
        assert not res['setup_available'] and not res['launch_available']
        (root / 'tools/tools.vrmanifest').write_text('{bad json', encoding='utf-8')
        res = run_status(root, FakeSession())
        assert 'room_setup_manifest_invalid' in codes(res['setup_blockers'])

    with tempfile.TemporaryDirectory() as td:
        # 2. Real shipped tools.vrmanifest shape: only binary_path_linux (x86_64), no ARM path -> block.
        root = make_tree(td, entry={
            'app_key': rs.APP_KEY, 'launch_type': 'binary',
            'binary_path_windows': 'steamvr_room_setup/win64/steamvr_room_setup.exe',
            'binary_path_linux': 'steamvr_room_setup/linux64/steamvr_room_setup.sh',
            'arguments': '-popupwindow',
        }, create_tool=False)
        # Even if an x86 launcher is present, the ARM key is required and x86 is not executed.
        x86 = root / 'tools/steamvr_room_setup/linux64/steamvr_room_setup.sh'
        x86.parent.mkdir(parents=True)
        x86.write_text('#!/bin/sh\nexec ./x86_64\n', encoding='utf-8')
        s = FakeSession()
        res = run_status(root, s)
        assert 'room_setup_arm_path_missing' in codes(res['setup_blockers'])
        detail = next(b['detail'] for b in res['setup_blockers'] if b['code'] == 'room_setup_arm_path_missing')
        assert 'binary_path_linux_arm' in detail and 'binary_path_linux' in detail
        assert not res['setup_available'] and not res['launch_available']
        out = run_launch(root, s)
        assert not out['launched'] and 'room_setup_arm_path_missing' in codes(out['blockers'])
        assert not any(c[0] == 'launch_application' for c in s.calls)

    with tempfile.TemporaryDirectory() as td:
        # Empty/whitespace/non-string ARM path also fails closed as missing ARM.
        for index, bad_arm in enumerate(('', '   ', None, 123)):
            entry = {'app_key': rs.APP_KEY, 'launch_type': 'binary',
                     'binary_path_linux': 'steamvr_room_setup/linux64/steamvr_room_setup.sh',
                     'arguments': '-popupwindow'}
            if bad_arm is not None:
                entry['binary_path_linux_arm'] = bad_arm
            root = make_tree(Path(td) / str(index), entry=entry, create_tool=False)
            s = FakeSession()
            res = run_status(root, s)
            assert 'room_setup_arm_path_missing' in codes(res['setup_blockers'])
            assert not res['setup_available'] and not res['launch_available']
            out = run_launch(root, s)
            assert not out['launched'] and 'room_setup_arm_path_missing' in codes(out['blockers'])
            assert not any(c[0] == 'launch_application' for c in s.calls)

    with tempfile.TemporaryDirectory() as td:
        # 3. Missing/outside/non-executable/wrong-ABI ARM tools fail closed.
        root = make_tree(td, create_tool=False)
        res = run_status(root, FakeSession())
        assert 'room_setup_tool_missing' in codes(res['setup_blockers'])
        assert not res['setup_available']

    with tempfile.TemporaryDirectory() as td:
        root = make_tree(td, entry={
            'app_key': rs.APP_KEY, 'launch_type': 'binary',
            'binary_path_linux_arm': '../../outside', 'arguments': '-popupwindow'})
        (Path(td) / 'outside').write_bytes(elf(ARM64))
        res = run_status(root, FakeSession())
        assert 'room_setup_tool_outside_steamvr' in codes(res['setup_blockers'])

    with tempfile.TemporaryDirectory() as td:
        root = make_tree(td, tool_kind='elf-x86')
        res = run_status(root, FakeSession())
        assert 'room_setup_tool_unsupported_abi' in codes(res['setup_blockers'])
        root2 = make_tree(Path(td) / 'three', tool_kind='script-x86')
        res = run_status(root2, FakeSession())
        assert 'room_setup_tool_unsupported_abi' in codes(res['setup_blockers'])
        root3 = make_tree(Path(td) / 'four', tool_kind='script-empty')
        res = run_status(root3, FakeSession())
        assert 'room_setup_tool_unsupported_abi' in codes(res['setup_blockers'])
        root4 = make_tree(Path(td) / 'five', tool_kind='script-arm')
        res = run_status(root4, FakeSession())
        assert not any(b['code'].startswith('room_setup_tool') for b in res['setup_blockers'])

    with tempfile.TemporaryDirectory() as td:
        # Non-binary launch_type and duplicate declaration also fail closed.
        root = make_tree(td, entry={
            'app_key': rs.APP_KEY, 'launch_type': 'url', 'binary_path_linux_arm': 'x'})
        res = run_status(root, FakeSession())
        assert 'room_setup_not_binary' in codes(res['setup_blockers'])
        (root / 'tools/tools.vrmanifest').write_text(json.dumps({'applications': []}), encoding='utf-8')
        res = run_status(root, FakeSession())
        assert 'room_setup_not_declared' in codes(res['setup_blockers'])

    with tempfile.TemporaryDirectory() as td:
        # 4. Non-executable tool check is independent of ABI.
        root = make_tree(td)
        with mock.patch.object(rs, '_is_executable', lambda p: False):
            res = run_status(root, FakeSession())
        assert 'room_setup_tool_not_executable' in codes(res['setup_blockers'])

    with tempfile.TemporaryDirectory() as td:
        # 5. Missing/wrong-ABI OpenVR ARM64 runtime fails closed; no factory call.
        root = make_tree(td, create_lib=False)
        factory_called = []
        res = run_status(root, factory=lambda p: factory_called.append(p))
        assert 'openvr_runtime_missing' in codes(res['blockers'])
        assert 'openvr_runtime_missing' in codes(res['launch_blockers'])
        bad_lib = root / 'bin/linuxarm64/libopenvr_api.so'
        bad_lib.parent.mkdir(parents=True, exist_ok=True)
        bad_lib.write_bytes(elf(X86_64))
        res = run_status(root, factory=lambda p: factory_called.append(p))
        assert 'openvr_runtime_unsupported_abi' in codes(res['blockers'])
        assert not factory_called

    with tempfile.TemporaryDirectory() as td:
        # 6. Not running: no OpenVR session, concrete blocker, setup tool still reported but not launchable.
        root = make_tree(td)
        factory_called = []
        res = run_status(root, running=False, factory=lambda p: factory_called.append(p))
        assert 'steamvr_not_running' in codes(res['blockers'])
        assert 'steamvr_not_running' in codes(res['launch_blockers'])
        assert not factory_called and not res['calibrated'] and not res['launch_available']
        out = run_launch(root, running=False, factory=lambda p: factory_called.append(p))
        assert not out['ok'] and not out['launched'] and 'steamvr_not_running' in codes(out['blockers'])
        assert not factory_called

    with tempfile.TemporaryDirectory() as td:
        root = make_tree(td)
        # 7. Missing calibration fails closed and still allows Room Setup to fix it when no game is active.
        s = FakeSession(cal_state=203, size=None, rect=None)
        res = run_status(root, s)
        assert res['calibrated'] is False and res['calibration_state'] == 203
        assert res['calibration_state_name'].endswith('PlayAreaInvalid')
        assert 'calibration_missing' in codes(res['blockers'])
        assert res['play_area'] is None and res['setup_available'] is True and res['launch_available'] is True
        assert s.closed
        s2 = FakeSession(cal_state=1, size=(0.0, 2.0))
        res = run_status(root, s2)
        assert 'play_area_invalid' in codes(res['blockers']) and not res['calibrated']
        s3 = FakeSession(cal_state=1, size=(float('nan'), 2.0))
        res = run_status(root, s3)
        assert 'play_area_invalid' in codes(res['blockers'])

    with tempfile.TemporaryDirectory() as td:
        root = make_tree(td)
        # 8. Driver-provided Chaperone is reported as unverified (not fake or calibrated), whatever the geometry.
        square_2m = [[1.0, 0.0, 1.0], [1.0, 0.0, -1.0], [-1.0, 0.0, -1.0], [-1.0, 0.0, 1.0]]
        for size, rect in (((2.0, 2.0), square_2m),
                           ((3.4, 2.7), [[1.7, 0.0, 1.35], [1.7, 0.0, -1.35],
                                         [-1.7, 0.0, -1.35], [-1.7, 0.0, 1.35]])):
            s = FakeSession(driver=True, size=size, rect=rect)
            res = run_status(root, s)
            assert res['calibrated'] is False and 'driver_provided_chaperone' in codes(res['blockers'])
            assert res['play_area'] == {'x': float(size[0]), 'z': float(size[1])}
            detail = next(b['detail'] for b in res['blockers'] if b['code'] == 'driver_provided_chaperone')
            assert 'unverified' in detail.lower()
            for word in ('placeholder', 'fake', 'streaming', 'not real'):
                assert word not in detail.lower(), (word, detail)
            # Unverified status does not block launching Room Setup itself when nothing else blocks it.
            assert res['launch_available'] is True
        # Exact 2x2 dimensions alone do not prove the old PBR placeholder provenance; native Chaperone is accepted.
        s = FakeSession(driver=False, size=(2.0, 2.0), rect=square_2m)
        res = run_status(root, s)
        assert res['calibrated'] is True and res['blockers'] == []
        assert 'placeholder_play_area' not in codes(res['blockers'])
        # Unknown/ambiguous provenance defaults fail closed, including for an exact 2x2 area.
        for size, rect in (((3.4, 2.7), None), ((2.0, 2.0), square_2m)):
            s = FakeSession(driver=None, size=size, rect=rect)
            res = run_status(root, s)
            assert res['calibrated'] is False
            assert 'chaperone_provenance_unavailable' in codes(res['blockers'])
            assert res['launch_available'] is True

        # Low-level driver-property classification: absent is known absent; unknown errors fail closed.
        def prop_session(values):
            session = object.__new__(rs._OpenVRSession)
            def get_prop(device, prop, buf, size, err):
                value, code = values.get(prop, (None, rs.TRACKED_PROP_UNKNOWN_PROPERTY))
                C.cast(err, C.POINTER(C.c_int))[0] = code
                if value is None:
                    return 0
                raw = value.encode('utf-8')
                C.memmove(buf, raw, min(len(raw), size - 1))
                return len(raw) + 1
            session._get_string_property = get_prop
            return session
        assert prop_session({}).driver_provided_chaperone() is False
        assert prop_session({rs.PROP_DRIVER_CHAPERONE_JSON: ('', 0),
                             rs.PROP_DRIVER_CHAPERONE_PATH: ('', 0)}).driver_provided_chaperone() is False
        assert prop_session({rs.PROP_DRIVER_CHAPERONE_JSON: ('{"a":1}', 0)}).driver_provided_chaperone() is True
        assert prop_session({rs.PROP_DRIVER_CHAPERONE_PATH: ('/x', rs.TRACKED_PROP_BUFFER_TOO_SMALL)}).driver_provided_chaperone() is True
        # PermissionDenied or an unrecognized property error is ambiguous -> None, never default False.
        assert prop_session({rs.PROP_DRIVER_CHAPERONE_JSON: ('x', 10)}).driver_provided_chaperone() is None
        assert prop_session({rs.PROP_DRIVER_CHAPERONE_JSON: ('x', 999)}).driver_provided_chaperone() is None
        assert prop_session({rs.PROP_DRIVER_CHAPERONE_JSON: ('x', 0),
                             rs.PROP_DRIVER_CHAPERONE_PATH: ('y', 10)}).driver_provided_chaperone() is True

    with tempfile.TemporaryDirectory() as td:
        root = make_tree(td)
        # 9. Real calibration is reported read-only with geometry and disclaimer.
        s = FakeSession(cal_state=1, size=(3.4, 2.7), bounds=False, driver=False)
        res = run_status(root, s)
        assert res['supported'] and res['calibrated'] and res['setup_available'] and res['launch_available']
        assert res['calibration_state'] == 1 and res['play_area'] == {'x': 3.4, 'z': 2.7}
        assert res['bounds_visible'] is False and len(res['play_area_rect']) == 4
        assert res['blockers'] == [] and res['setup_blockers'] == [] and res['launch_blockers'] == []
        assert 'does not prove' in res['safety_notice'] and res['launch_closes_game'] is True
        assert 'LaunchApplication' in res['launch_closes_game_note']
        assert ('bounds_visible',) in s.calls and s.closed
        # None of the status calls launch anything.
        assert not any(c[0] == 'launch_application' for c in s.calls)

    with tempfile.TemporaryDirectory() as td:
        root = make_tree(td)
        # 10. Missing applications interface blocks launch/setup but Chaperone status still fails closed clearly.
        s = FakeSession(apps=False, installed=None)
        res = run_status(root, s)
        assert 'applications_interface_unavailable' in codes(res['setup_blockers'])
        assert 'applications_interface_unavailable' in codes(res['launch_blockers'])
        assert not res['setup_available'] and not res['launch_available']
        assert res['calibrated'] is True  # Chaperone itself can still be read; launch is blocked separately.

    with tempfile.TemporaryDirectory() as td:
        root = make_tree(td)
        # 11. Launch is refused while any scene application is active (game would exit/close).
        for state, pid in ((3, 1234), (1, 1234), (2, 1234), (4, 1234), (99, 1234), (0, 4321), (3, 0)):
            s = FakeSession(scene_state=state, scene_pid=pid)
            res = run_status(root, s)
            assert res['scene_active'] is True and res['scene_state'] == state
            assert res['launch_available'] is False
            assert 'scene_application_active' in codes(res['launch_blockers'])
            out = run_launch(root, s)
            assert not out['ok'] and not out['launched']
            assert 'scene_application_active' in codes(out['blockers'])
            assert not any(c[0] == 'launch_application' for c in s.calls)
        # Unknown scene state/PID also fails closed instead of assuming no game is active.
        for bad_state, bad_pid in ((None, 0), (0, None), (None, None)):
            s = FakeSession(scene_state=bad_state, scene_pid=bad_pid)
            res = run_status(root, s)
            assert res['scene_active'] is None and res['launch_available'] is False
            assert 'scene_state_unavailable' in codes(res['launch_blockers'])
            out = run_launch(root, s)
            assert not out['ok'] and not out['launched']
            assert 'scene_state_unavailable' in codes(out['blockers'])
            assert not any(c[0] == 'launch_application' for c in s.calls)
        s = FakeSession(installed=False, scene_state=0, scene_pid=0)
        res = run_status(root, s)
        assert 'room_setup_not_registered' in codes(res['setup_blockers'])
        assert not res['setup_available'] and not res['launch_available']
        s = FakeSession(setup_pid=9876, scene_state=0, scene_pid=0)
        res = run_status(root, s)
        assert res['setup_process_id'] == 9876 and not res['launch_available']
        assert 'room_setup_already_running' in codes(res['launch_blockers'])

    with tempfile.TemporaryDirectory() as td:
        root = make_tree(td)
        # 12. Launch calls only LaunchApplication with the manifest app key; reports API success as unverified.
        s = FakeSession(scene_state=0, scene_pid=0)
        out = run_launch(root, s)
        assert out['ok'] and out['launched'] and out['app_key'] == rs.APP_KEY
        assert out['error_code'] is None and out['blockers'] == []
        assert out['warnings'] and 'cannot verify' in out['warnings'][0]
        assert ('launch_application', rs.APP_KEY) in s.calls
        assert s.closed
        assert not any(c[0] in ('perform_application_prelaunch_check', 'reload_info', 'force_bounds_visible')
                       for c in s.calls)
        # Rejection maps the real OpenVR error name and does not claim success.
        s = FakeSession(launch_error=109)
        out = run_launch(root, s)
        assert not out['ok'] and not out['launched']
        assert out['error_code'] == 109 and out['error_name'] == 'VRApplicationError_LaunchFailed'
        assert 'steamvr_rejected_launch' in codes(out['blockers'])
        assert s.closed

    with tempfile.TemporaryDirectory() as td:
        # 13. Launcher script with only AArch64 sibling payload is accepted and manifest arguments are reported.
        root = make_tree(td, tool_kind='script-arm')
        s = FakeSession()
        res = run_status(root, s)
        assert res['setup_available'] and res['setup_tool'].endswith('steamvr_room_setup')
        assert res['setup_arguments'] == '-popupwindow'
        assert 'room_setup_tool_unsupported_abi' not in codes(res['setup_blockers'])

# 14. Source guard: no shell/service/game launching, file writes, settings, or boundary mutation APIs.
tree = ast.parse((ROOT / 'q2apps/room_setup.py').read_text(encoding='utf-8'))
names = set()
for node in ast.walk(tree):
    if isinstance(node, ast.Name):
        names.add(node.id)
    elif isinstance(node, ast.Attribute):
        names.add(node.attr)
for forbidden in ('subprocess', 'Popen', 'system', 'PerformApplicationPrelaunchCheck',
                  'ReloadInfo', 'SetSceneColor', 'ForceBoundsVisible', 'ResetZeroPose',
                  'SetWorkingPlayAreaSize', 'CommitWorkingCopy', 'AddApplicationManifest',
                  'RemoveApplicationManifest', 'LaunchTemplateApplication', 'LaunchInternalProcess',
                  'LaunchDashboardOverlay', 'SetApplicationAutoLaunch'):
    assert forbidden not in names, forbidden
source = (ROOT / 'q2apps/room_setup.py').read_text(encoding='utf-8')
assert 'LaunchApplication' in source and 'IVRApplications_007' in source and 'IVRChaperone_004' in source
assert 'IVRSystem_026' in source and 'IVRSystem_023' in source
assert 'openvr.tool.steamvr_room_setup' in source
contract = rs.integration_contract()
assert contract['setup_app_key'] == rs.APP_KEY
assert contract['read_only_status'] and contract['launch_closes_game'] is True
assert 'get_status()' in contract['status_call'] and 'launch_room_setup()' in contract['launch_call']

# 15. Bundle inclusion and clean import of the new standalone module in the q2apps archive.
spec = importlib.util.spec_from_file_location('q2apps_bundle', ROOT / 'q2apps_bundle.py')
bundle_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bundle_mod)
archive = bundle_mod.bundle()
with tarfile.open(fileobj=__import__('io').BytesIO(archive), mode='r:gz') as tar:
    members = {m.name: tar.extractfile(m).read() for m in tar if m.isfile()}
assert 'q2apps/room_setup.py' in members
assert members['q2apps/room_setup.py'] == (ROOT / 'q2apps/room_setup.py').read_bytes()
with tempfile.TemporaryDirectory() as td:
    target = Path(td) / 'room_setup.py'
    target.write_bytes(members['q2apps/room_setup.py'])
    spec2 = importlib.util.spec_from_file_location('staged_room_setup', target)
    staged = importlib.util.module_from_spec(spec2)
    spec2.loader.exec_module(staged)
    assert staged.APP_KEY == rs.APP_KEY

print('room_setup: ok')
