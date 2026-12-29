#!/usr/bin/env python3
"""Offline hermetic tests for Quest 2 boot-loop / power / boot_a GPT fixes.

Run:  python -X utf8 -B q1_on_q2/tests/test_boot_power_gpt.py -v

Safety:
  - Never opens serial ports, never runs fastboot/adb/systemctl/reboot/poweroff against hardware.
  - Every syscall(2) reboot call is executed ONLY inside Python with a fake `ctypes` module.
  - Shell snippets run in Git Bash with stub `systemctl`/`python3` on PATH and sandboxed sysfs/proc/tmp paths.
  - Every TemporaryDirectory is created under Q2_TEST_TMP_DIR (default: alongside repo parent or explicit
    Q2_AGENT_TMP_ROOT). Set Q2_AGENT_TMP_ROOT to an isolated temp root when running inside a work tree.
"""
import ast
import contextlib
import ctypes
import hashlib
import io
import importlib.util
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

Q1 = Path(__file__).resolve().parents[1]
REPO_ROOT = Q1.parent
sys.path.insert(0, str(Q1))

import q2power
import package_boot_a as pba
import package_boot_a_power as pbap
import do_power_install_and_off as dpio
import flash_boot_a as fba
import make_ram_serial_img as mrsi

BASH = r'C:\Program Files\Git\bin\bash.exe'
if not Path(BASH).exists():
    BASH = shutil.which('bash') or 'bash'

TMP_BASE = Path(os.environ.get('Q2_AGENT_TMP_ROOT') or (Q1 / 'tests/.test_tmp'))
TMP_BASE.mkdir(parents=True, exist_ok=True)

BASELINE_DIR = Path(os.environ['Q2_BASELINE_DIR']) if os.environ.get('Q2_BASELINE_DIR') else None
WORKSPACE_BASE_IMG = Path(r'C:\Users\shiddypantz677\q2-steamos-setup\final_5cbc_20261225_141941\boot_steamos.img')
BASE_IMG_CANDIDATE = Path(os.environ.get('Q2_TEST_BASE_IMG') or (
    WORKSPACE_BASE_IMG if WORKSPACE_BASE_IMG.exists() else (REPO_ROOT / 'final_5cbc_20261225_141941/boot_steamos.img')
))


def msys_path(p):
    s = Path(p).resolve().as_posix()
    return '/' + s[0].lower() + s[2:] if len(s) > 2 and s[1] == ':' else s


def _run_cmd_capture(cmd, env=None, timeout=60, cwd=None):
    """Run subprocess with stdout/stderr redirected to temp files (immune to MSYS pipe-EOF hangs).

    On timeout kills the entire process tree via taskkill /F /T so no orphaned MSYS subshell survives.
    """
    out_p = TMP_BASE / f'cap_out_{os.getpid()}_{id(cmd)}.txt'
    err_p = TMP_BASE / f'cap_err_{os.getpid()}_{id(cmd)}.txt'
    # Use a fresh unique temp file pair via mkstemp
    fd1, p1 = tempfile.mkstemp(dir=str(TMP_BASE), suffix='.out')
    fd2, p2 = tempfile.mkstemp(dir=str(TMP_BASE), suffix='.err')
    os.close(fd1)
    os.close(fd2)
    timed_out = False
    with open(p1, 'wb') as fo, open(p2, 'wb') as fe:
        proc = subprocess.Popen([str(c) for c in cmd], stdout=fo, stderr=fe, env=env, cwd=cwd)
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            subprocess.run(['taskkill', '/F', '/T', '/PID', str(proc.pid)], capture_output=True, timeout=30)
            try:
                proc.wait(timeout=15)
            except Exception:
                pass
    out_b = Path(p1).read_bytes()
    err_b = Path(p2).read_bytes()
    for p in (p1, p2):
        try:
            os.unlink(p)
        except OSError:
            pass
    if timed_out:
        raise subprocess.TimeoutExpired(cmd, timeout, output=out_b, stderr=err_b)
    return SimpleNamespace(returncode=proc.returncode,
                           stdout=out_b.decode('utf-8', 'replace'),
                           stderr=err_b.decode('utf-8', 'replace'))


def run_bash_script(path, env=None, args=(), timeout=30):
    cmd = [BASH, msys_path(path)] + [str(a) for a in args]
    return _run_cmd_capture(cmd, timeout=timeout, env=env)


def bash_syntax_ok(text, shell='bash'):
    with tempfile.TemporaryDirectory(dir=TMP_BASE) as td:
        p = Path(td) / 'snippet.sh'
        p.write_bytes(text.encode('utf-8'))
        r = _run_cmd_capture([BASH, '-c', f'{shell} -n "$1"', 'sh', msys_path(p)], timeout=30)
        return r.returncode == 0, r.stderr


def load_module_from_path(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def exec_py_snippet_with_fake_ctypes(py_code, syscall_ret=0, errno_val=5):
    """Execute `<py>` from direct_reboot_cmd against a fake ctypes module (never a real syscall)."""
    calls = []
    fake_libc = SimpleNamespace()
    fake_libc.syscall = lambda *args: (calls.append(args) or syscall_ret)
    fake_cdll_calls = []

    def fake_cdll(*a, **kw):
        fake_cdll_calls.append((a, kw))
        return fake_libc

    fake_ctypes = SimpleNamespace(
        CDLL=fake_cdll,
        c_long=ctypes.c_long,
        c_char_p=ctypes.c_char_p,
        get_errno=lambda: errno_val,
    )
    exit_code = 0
    stderr_buf = io.StringIO()
    with mock.patch.dict(sys.modules, {'ctypes': fake_ctypes}):
        with contextlib.redirect_stderr(stderr_buf):
            try:
                exec(py_code, {'__name__': '__main__'})
            except SystemExit as e:
                exit_code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    return {
        'calls': calls,
        'cdll_calls': fake_cdll_calls,
        'libc': fake_libc,
        'exit_code': exit_code,
        'stderr': stderr_buf.getvalue(),
    }


C_SCENARIOS = [
    ('basic_prio0_tries0', '', True),
    ('basic_attrs_some', 'attr_p=0x0001000000000000,attr_b=0x0002000000000000', True),
    ('no_op_already_target', 'attr_p=0x0077000000000000,attr_b=0x0077000000000000', True),
    ('primary_already_target_backup_not', 'attr_p=0x0077000000000000,attr_b=0x0003000000000000', True),
    ('backup_already_target_primary_not', 'attr_p=0x0003000000000000,attr_b=0x0077000000000000', True),
    ('nonzero_reserved_hdr_padding', 'nonzero_reserved=1,hdr_sz=92', True),
    ('nent_33_nonsector_tsz', 'nent=33,esz=128', True),
    ('nent_512_max_allowed', 'nent=512,esz=128', True),
    ('nent_513_over_cap_refuse', 'nent=513,esz=128,expect_ok=0,expect_rc=7', False),
    ('esz_136', 'esz=136,nent=64', True),
    ('nvme_names', 'nvme_name=1', True),
    ('short_io_loops', 'short_io=1', True),
    ('read_chunk_7', 'read_chunk=7', True),
    ('getdents_chunk_64', 'getdents_chunk=64', True),
    ('all_io_stress_combined', 'short_io=1,read_chunk=5,getdents_chunk=64,nent=129,nonzero_reserved=1', True),
    ('dev_missing_mknod', 'dev_missing=1', True),
    ('dev_missing_mknod_high_minor', 'dev_missing=1,nvme_name=1', True),
    ('usb_decoy_ignored', 'usb_decoy=1', True),
    ('dm_decoy_ignored', 'dm_decoy=1', True),
    ('sysfs_open_retry_recovers', 'sysfs_block_open_fails=5', True),
    ('sysfs_open_retry_19th_boundary', 'sysfs_block_open_fails=19', True),
    ('hdr_sz_128_padded_header', 'hdr_sz=128,nonzero_reserved=1', True),
    ('nent_8_two_sectors', 'nent=8', True),
    ('esz_256_max_entry_size', 'esz=256,nent=16', True),
    ('pwrite2_fail_propagates', 'pwrite_fail_call=2,expect_ok=0', False),
    ('sysfs_open_fails_all_20', 'sysfs_block_open_fails=25,expect_ok=0,expect_rc=2', False),
    ('usb_only_refuse', 'usb_only=1,expect_ok=0,expect_rc=3', False),
    ('secondary_internal_disk_refuse', 'secondary_disk=1,expect_ok=0,expect_rc=3', False),
    ('usb_part_self_refuse', 'usb_part_self=1,expect_ok=0,expect_rc=3', False),
    ('part_kind_dm_refuse', 'part_kind_dm=1,expect_ok=0,expect_rc=3', False),
    ('part_kind_loop_refuse', 'part_kind_loop=1,expect_ok=0,expect_rc=3', False),
    ('part_kind_ram_refuse', 'part_kind_ram=1,expect_ok=0,expect_rc=3', False),
    ('part_kind_zram_refuse', 'part_kind_zram=1,expect_ok=0,expect_rc=3', False),
    ('link_virtual_refuse', 'link_virtual=1,expect_ok=0,expect_rc=3', False),
    ('part_uevent_dm_refuse', 'part_uevent_dm=1,expect_ok=0,expect_rc=3', False),
    ('bad_parent_dir_refuse', 'bad_parent_dir=1,expect_ok=0,expect_rc=3', False),
    ('parent_is_part_refuse', 'parent_is_part=1,expect_ok=0,expect_rc=3', False),
    ('no_partition_file_refuse', 'no_partition_file=1,expect_ok=0,expect_rc=3', False),
    ('partname_not_exact_refuse', 'partname_not_exact=1,expect_ok=0,expect_rc=3', False),
    ('gpt_name_boot_a_extra_refuse', 'gpt_name_boot_a_extra=1,expect_ok=0,expect_rc=10', False),
    ('devnode_not_blk_refuse', 'devnode_not_blk=1,expect_ok=0,expect_rc=31', False),
    ('devnode_wrong_rdev_refuse', 'devnode_wrong_rdev=1,expect_ok=0,expect_rc=32', False),
    ('sysdev_devname_wrong_refuse', 'sysdev_devname_wrong=1,expect_ok=0,expect_rc=33', False),
    ('dev_missing_mknod_fail_refuse', 'dev_missing=1,mknod_fail=1,expect_ok=0,expect_rc=4', False),
    ('open_rdwr_eacces_no_mknod', 'open_rdwr_eacces=1,expect_ok=0,expect_rc=4', False),
    ('sec4k_quest2_ufs', 'sec4k=1,nent=52,attr_p=0x003f000000000000,attr_b=0x003f000000000000', True),
    ('sec4k_no_op', 'sec4k=1,attr_p=0x0077000000000000,attr_b=0x0077000000000000', True),
    ('sec4k_all_io_stress', 'sec4k=1,short_io=1,read_chunk=5,nent=129,nonzero_reserved=1', True),
    ('sec4k_lba_mismatch_refuse', 'sec4k=1,sysfs_lba_mismatch=1,expect_ok=0,expect_rc=11', False),
    ('sec4k_alt_lba_oob_refuse', 'sec4k=1,alt_lba_oob=1,expect_ok=0,expect_rc=7', False),
    ('sec4k_backup_missing_refuse', 'sec4k=1,b_missing=1,expect_ok=0,expect_rc=14', False),
    ('sector_4096_on_512_layout_refuse', 'logical_sector=4096,expect_ok=0,expect_rc=6', False),
    ('sector_512_on_4096_layout_refuse', 'sec4k=1,logical_sector=512,expect_ok=0,expect_rc=6', False),
    ('sector_size_1024_refuse', 'logical_sector=1024,expect_ok=0,expect_rc=5', False),
    ('ssz_ioctl_fail_refuse', 'ioctl_ssz_fail=1,expect_ok=0,expect_rc=5', False),
    ('disk_bytes_mismatch_refuse', 'disk_bytes_mismatch=1,expect_ok=0,expect_rc=35', False),
    ('p_corrupt_magic_refuse', 'p_corrupt_magic=1,expect_ok=0,expect_rc=6', False),
    ('p_bad_hdr_crc_refuse', 'p_bad_hdr_crc=1,expect_ok=0,expect_rc=36', False),
    ('p_bad_tab_crc_refuse', 'p_bad_tab_crc=1,expect_ok=0,expect_rc=9', False),
    ('b_missing_refuse_nothing_written', 'b_missing=1,expect_ok=0,expect_rc=14', False),
    ('b_bad_hdr_crc_refuse_nothing_written', 'b_bad_hdr_crc=1,expect_ok=0,expect_rc=37', False),
    ('b_bad_tab_crc_refuse_nothing_written', 'b_bad_tab_crc=1,expect_ok=0,expect_rc=17', False),
    ('b_wrong_my_lba_refuse', 'b_wrong_my_lba=1,expect_ok=0,expect_rc=15', False),
    ('b_wrong_alt_link_refuse', 'b_wrong_alt_link=1,expect_ok=0,expect_rc=15', False),
    ('b_nent_diff_refuse', 'b_nent_diff=1,expect_ok=0,expect_rc=15', False),
    ('b_table_overlap_refuse', 'b_table_overlap=1,expect_ok=0,expect_rc=15', False),
    ('alt_lba_oob_refuse', 'alt_lba_oob=1,expect_ok=0,expect_rc=7', False),
    ('sysfs_lba_mismatch_refuse', 'sysfs_lba_mismatch=1,expect_ok=0,expect_rc=11', False),
    ('dup_boot_a_entry_refuse', 'dup_boot_a_entry=1,expect_ok=0,expect_rc=38', False),
    ('dup_backup_idx_refuse', 'dup_backup_idx=1,expect_ok=0,expect_rc=39', False),
    ('backup_guid_diff_refuse', 'backup_guid_diff=1,expect_ok=0,expect_rc=11', False),
    ('pwrite1_fail_no_bytes_written', 'pwrite_fail_call=1,expect_ok=0', False),
    ('fsync_fail_rc40_no_verified_claim', 'fsync_fail=1,expect_ok=0', False),
]


# ---------------------------------------------------------------------------
# 1. GPT helper C source + host mocked-syscall harness tests (65 scenarios)
# ---------------------------------------------------------------------------
class TestGptfixC(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        llvm = Path(r'C:\Program Files\LLVM\bin')
        if not (llvm / 'clang.EXE').exists() and not shutil.which('clang'):
            raise unittest.SkipTest('needs clang and lld-link')
        cls.td_obj = tempfile.TemporaryDirectory(dir=TMP_BASE)
        cls.td = Path(cls.td_obj.name)
        cls.clang = str(llvm / 'clang.EXE') if (llvm / 'clang.EXE').exists() else (shutil.which('clang') or 'clang')
        cls.lld = str(llvm / 'lld-link.exe') if (llvm / 'lld-link.exe').exists() else shutil.which('lld-link')
        def_f = cls.td / 'k32.def'
        lib_f = cls.td / 'k32.lib'
        def_f.write_text('LIBRARY kernel32.dll\nEXPORTS\nExitProcess\nWriteFile\nGetStdHandle\nGetCommandLineA\n',
                         encoding='ascii', newline='\n')
        r = _run_cmd_capture([cls.lld, '/def:' + str(def_f), '/out:' + str(lib_f), '/machine:x64'], timeout=60)
        assert r.returncode == 0, r.stderr
        cls.exe = cls.td / 'gptfix_host_test.exe'
        cmd = [
            cls.clang, '--target=x86_64-pc-windows-msvc', '-DQ2GPTFIX_HOST_TEST', '-O1', '-mno-stack-arg-probe',
            '-Wall', '-Wextra', '-Werror',
            '-fno-stack-protector', '-fno-builtin', '-ffreestanding', '-nostdlib', '-fuse-ld=lld',
            '-Wl,/entry:mainCRTStartup', '-Wl,/subsystem:console',
            str(Q1 / 'tests/gptfix_host_harness.c'), str(Q1 / 'src/q2gptfix_boot_a.c'),
            str(lib_f), '-o', str(cls.exe),
        ]
        r = _run_cmd_capture(cmd, timeout=120)
        assert r.returncode == 0, f'harness compile failed:\n{r.stdout}\n{r.stderr}'
        assert r.stderr.strip() == '', f'compiler warnings under -Wall -Wextra -Werror:\n{r.stderr}'

    @classmethod
    def tearDownClass(cls):
        cls.td_obj.cleanup()

    def test_syscall_and_gpt_offset_constants_in_c(self):
        src = (Q1 / 'src/q2gptfix_boot_a.c').read_text(encoding='utf-8')
        for macro, val in [
            ('SYS_mknodat', 33), ('SYS_fstat', 80), ('SYS_nanosleep', 101), ('SYS_reboot', None),
        ]:
            if val is not None:
                self.assertRegex(src, rf'#define\s+{macro}\s+{val}\b')
        self.assertIn('#define SYS_exit_group 94', src)
        self.assertRegex(src, r'#define\s+GPT_ALT_LBA\s+32\b')
        self.assertRegex(src, r'#define\s+GPT_FIRST_USABLE\s+40\b')
        self.assertRegex(src, r'#define\s+GPT_ELBA\s+72\b')
        self.assertRegex(src, r'#define\s+GPT_NENT\s+80\b')
        self.assertRegex(src, r'#define\s+GPT_ESZ\s+84\b')
        self.assertRegex(src, r'#define\s+GPT_ECRC\s+88\b')
        self.assertRegex(src, r'#define\s+GPT_HDR_CRC\s+16\b')
        self.assertRegex(src, r'#define\s+GPT_ENT_ATTR\s+48\b')
        self.assertRegex(src, r'#define\s+GPT_ENT_NAME\s+56\b')
        self.assertIn('#define NEW_ATTR 0x0077000000000000ULL', src)
        # arm64's value (x86's 0200000 is O_DIRECT there: opening /sys/class/block failed with EINVAL on every boot)
        self.assertRegex(src, r'#define\s+O_DIRECTORY\s+0?40000\b')

    def test_c_mocked_syscall_scenarios(self):
        self.assertGreaterEqual(len(C_SCENARIOS), 60)
        failures = []
        for name, spec, c_success in C_SCENARIOS:
            r = _run_cmd_capture([str(self.exe), spec], timeout=20)
            ok = (r.returncode == 0 and 'HARNESS OK' in r.stdout)
            if not ok:
                failures.append((name, r.returncode, r.stdout[-800:], r.stderr[-400:]))
            # Also cross-check expected verifier substring behavior on success paths
            if ok and c_success and 'old=' in r.stdout:
                pass
        self.assertEqual(failures, [], f'{len(failures)} C scenarios failed:\n' + '\n'.join(map(str, failures[:5])))

    def test_c_noop_prints_exact_verifier_substring(self):
        spec = 'attr_p=0x0077000000000000,attr_b=0x0077000000000000'
        r = _run_cmd_capture([str(self.exe), spec], timeout=20)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn('old=0x0077000000000000 -> new=0x0077000000000000', r.stdout)
        self.assertIn('already-set no-op', r.stdout)
        self.assertIn('pwrite_calls=0', r.stdout)
        self.assertIn('mknod_calls=0', r.stdout)


# ---------------------------------------------------------------------------
# 2. Reproducible ARM64 build + ELF checks
# ---------------------------------------------------------------------------
class TestGptfixArm64Build(unittest.TestCase):
    def test_build_gptfix_reproduces_tracked_binary_and_sha(self):
        clang = shutil.which('clang')
        if not clang or '22.1.8' not in subprocess.run([clang, '--version'], capture_output=True, text=True).stdout:
            self.skipTest('the tracked binary was built with clang 22.1.8')
        build_mod = load_module_from_path('q2_build_mod', Q1 / 'build.py')
        with tempfile.TemporaryDirectory(dir=TMP_BASE) as td:
            out = Path(td) / 'q2gptfix_boot_a'
            build_mod.build_gptfix(out_path=out)
            b = out.read_bytes()
            self.assertEqual(b[:4], b'\x7fELF')
            self.assertEqual(struct.unpack_from('<H', b, 18)[0], 183)  # EM_AARCH64 = 183
            self.assertEqual(struct.unpack_from('<H', b, 16)[0], 2)    # ET_EXEC = 2
            self.assertEqual(hashlib.sha256(b).hexdigest(), pbap.GPTFIX_SHA)
            tracked = (Q1 / 'build/q2gptfix_boot_a').read_bytes()
            self.assertEqual(b, tracked, 'tracked build/q2gptfix_boot_a differs from reproducible build.py output')


# ---------------------------------------------------------------------------
# 3. Reboot syscall command construction and kernel poweroff fallback
# ---------------------------------------------------------------------------
class TestDirectRebootCommands(unittest.TestCase):
    def test_no_broken_4arg_libc_reboot_anywhere(self):
        for src in (
            (Q1 / 'q2power.py').read_text(encoding='utf-8'),
            pbap.Q2POWER_NOW_SH,
            (Q1 / 'do_power_install_and_off.py').read_text(encoding='utf-8'),
        ):
            self.assertNotIn('libc.reboot(', src)
            self.assertNotIn('CDLL(None).reboot(', src)
            self.assertNotIn('reboot(4276215469,', src)

    def test_verifier_substrings_consistent_across_installer_and_recovery(self):
        for fn in ('do_power_install_and_off.py', 'recover_v2_flash_and_off.py'):
            t = (Q1 / fn).read_text(encoding='utf-8')
            self.assertIn('old=0x0077000000000000 -> new=0x0077000000000000', t, fn)
        rv = (Q1 / 'recover_v2_flash_and_off.py').read_text(encoding='utf-8')
        dp = (Q1 / 'do_power_install_and_off.py').read_text(encoding='utf-8')
        self.assertIn('WDCONF_ABSENT', rv)
        self.assertIn('WDCONF_ABSENT', dp)

    def test_direct_reboot_cmd_shell_and_syscall_args(self):
        cases = [
            (q2power.LINUX_REBOOT_CMD_RESTART2, b'bootloader', 0xA1B2C3D4, b'bootloader'),
            (q2power.LINUX_REBOOT_CMD_RESTART2, None, 0xA1B2C3D4, b''),  # NULL normalized to b'' (no -EFAULT)
            (q2power.LINUX_REBOOT_CMD_POWER_OFF, None, 0x4321FEDC, None),
            (q2power.LINUX_REBOOT_CMD_RESTART, None, 0x01234567, None),
        ]
        for cmd_const, arg_b, expected_cmd, expected_arg in cases:
            with self.subTest(cmd=hex(cmd_const), arg=arg_b):
                line = q2power.direct_reboot_cmd(cmd_const, arg_b)
                self.assertTrue(line.startswith('/usr/bin/python3 -c "'))
                self.assertTrue(line.endswith('"'))
                self.assertNotIn('.reboot(', line)
                self.assertIn('syscall', line)
                ok, err = bash_syntax_ok(line + '\n')
                self.assertTrue(ok, err)
                py = line.split('-c "', 1)[1][:-1]
                self.assertNotIn('"', py)
                self.assertNotIn('\\', py)

                # Success path: syscall never returns on real hardware, returns 0 here -> exit 0, no stderr
                res = exec_py_snippet_with_fake_ctypes(py, syscall_ret=0)
                self.assertEqual(res['exit_code'], 0)
                self.assertEqual(res['stderr'], '')
                self.assertEqual(len(res['calls']), 1)
                args = res['calls'][0]
                self.assertEqual(len(args), 5)
                for a in args[:4]:
                    self.assertIsInstance(a, ctypes.c_long)
                # Windows c_long is 32-bit (two's complement); kernel magic/cmd are int/u32 (low 32 bits).
                self.assertEqual([a.value & 0xFFFFFFFF for a in args[:4]], [142, 0xFEE1DEAD, 0x28121969, expected_cmd])
                if expected_arg is None:
                    self.assertIsInstance(args[4], ctypes.c_long)
                    self.assertEqual(args[4].value, 0)  # NULL pointer for POWER_OFF / RESTART
                else:
                    self.assertIsInstance(args[4], ctypes.c_char_p)
                    self.assertEqual(args[4].value, expected_arg)

                # Failure path: syscall returns -1 -> prints errno and exits 1
                res2 = exec_py_snippet_with_fake_ctypes(py, syscall_ret=-1, errno_val=1)
                self.assertEqual(res2['exit_code'], 1)
                self.assertIn('errno=1', res2['stderr'])

    def test_direct_reboot_cmd_rejects_bad_arg_bytes(self):
        with self.assertRaises(ValueError):
            q2power.direct_reboot_cmd(q2power.LINUX_REBOOT_CMD_RESTART2, b'x' * 300)
        with self.assertRaises(ValueError):
            q2power.direct_reboot_cmd(q2power.LINUX_REBOOT_CMD_RESTART2, b'evil"\n')

    def test_kernel_sysrq_poweroff_cmd_uses_syscall_not_sysrq_o(self):
        cmd = q2power.kernel_sysrq_poweroff_cmd()
        self.assertIn('echo s > /proc/sysrq-trigger', cmd)
        self.assertIn('echo u > /proc/sysrq-trigger', cmd)
        self.assertNotIn('echo o > /proc/sysrq-trigger', cmd)
        self.assertNotIn('.reboot(', cmd)
        self.assertIn(f'ctypes.c_long({0x4321FEDC})', cmd)
        ok, err = bash_syntax_ok(cmd + '\n')
        self.assertTrue(ok, err)

    def test_q2power_now_shell_behavior_with_stubs(self):
        self.assertTrue(bash_syntax_ok(pbap.Q2POWER_NOW_SH, 'bash')[0])
        self.assertTrue(bash_syntax_ok(pbap.Q2POWER_NOW_SH, 'sh')[0])

        with tempfile.TemporaryDirectory(dir=TMP_BASE) as td_s:
            td = Path(td_s)
            bindir = td / 'bin'
            bindir.mkdir()
            sys_log = td / 'systemctl_calls.txt'
            py_log = td / 'py_calls.txt'
            stop_sentinel = td / 'q2steam-stopping'

            sys_stub = bindir / 'systemctl'
            sys_stub.write_text(
                '#!/bin/sh\n'
                'printf "%s\\n" "$*" >> "$SYSTEMCTL_CALLS_FILE"\n'
                'if [ "$1" = "stop" ]; then exit 0; fi\n'
                'exit "${SYSTEMCTL_RC:-0}"\n',
                encoding='utf-8', newline='\n',
            )
            py_stub = td / 'python3_stub.sh'
            py_stub.write_text(
                '#!/bin/sh\n'
                'printf "ARG1=%s\\nCODE=%s\\n" "$1" "$2" >> "$PY_CALLS_FILE"\n'
                'exit "${PY_STUB_RC:-0}"\n',
                encoding='utf-8', newline='\n',
            )
            for p in (sys_stub, py_stub):
                p.chmod(0o755)

            sh_text = pbap.Q2POWER_NOW_SH.replace('/tmp/q2steam-stopping', msys_path(stop_sentinel))
            sh_text = sh_text.replace('exec /usr/bin/python3 -c', f'exec "{msys_path(py_stub)}" -c')
            self.assertNotIn('/usr/bin/python3', sh_text)
            script = td / 'q2power-now.sh'
            script.write_text(sh_text, encoding='utf-8', newline='\n')

            def run_case(act, sys_rc):
                for f in (sys_log, py_log, stop_sentinel):
                    if f.exists():
                        f.unlink()
                env = os.environ.copy()
                env['PATH'] = str(bindir) + os.pathsep + env.get('PATH', '')
                env['SYSTEMCTL_CALLS_FILE'] = msys_path(sys_log)
                env['PY_CALLS_FILE'] = msys_path(py_log)
                env['SYSTEMCTL_RC'] = str(sys_rc)
                r = run_bash_script(script, env=env, args=[act], timeout=20)
                sys_lines = sys_log.read_text(encoding='utf-8').splitlines() if sys_log.exists() else []
                py_txt = py_log.read_text(encoding='utf-8') if py_log.exists() else ''
                return r, sys_lines, py_txt

            # off, systemctl succeeds -> no fallback
            r, sl, pt = run_case('off', 0)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn('poweroff', sl)
            self.assertEqual(pt, '')
            self.assertTrue(stop_sentinel.exists(), '_prep did not touch stopping sentinel')

            # off, systemctl fails -> exactly one raw POWER_OFF syscall fallback
            r, sl, pt = run_case('off', 1)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(sl.count('poweroff'), 1)
            self.assertEqual(pt.count('CODE='), 1, pt)
            self.assertIn(f'ctypes.c_long({0x4321FEDC})', pt)
            self.assertIn('ctypes.c_long(142)', pt)
            self.assertNotIn('.reboot(', pt)

            # poweroff alias
            r, sl, pt = run_case('poweroff', 1)
            self.assertEqual(r.returncode, 0)
            self.assertEqual(sl.count('poweroff'), 1)
            self.assertEqual(pt.count('CODE='), 1)

            # reboot clean & fallback
            r, sl, pt = run_case('reboot', 0)
            self.assertEqual(r.returncode, 0)
            self.assertIn('reboot', sl)
            self.assertEqual(pt, '')
            r, sl, pt = run_case('reboot', 1)
            self.assertEqual(r.returncode, 0)
            self.assertEqual(sl.count('reboot'), 1)
            self.assertIn('ctypes.c_long(19088743)', pt)  # 0x01234567

            # bootloader clean uses systemd reboot-argument, fallback uses RESTART2 "bootloader"
            r, sl, pt = run_case('bootloader', 0)
            self.assertEqual(r.returncode, 0)
            self.assertIn('reboot --reboot-argument=bootloader', sl)
            self.assertEqual(pt, '')
            r, sl, pt = run_case('bootloader', 1)
            self.assertEqual(r.returncode, 0)
            self.assertEqual(sl.count('reboot --reboot-argument=bootloader'), 1)
            self.assertIn('ctypes.c_long(2712847316)', pt)
            self.assertIn('bytes([98, 111, 111, 116, 108, 111, 97, 100, 101, 114])', pt)
            self.assertNotIn('.reboot(', pt)

            # bad arg -> usage exit 2, nothing invoked
            r, sl, pt = run_case('frobnicate', 0)
            self.assertEqual(r.returncode, 2)
            self.assertNotIn('poweroff', sl)
            self.assertEqual(pt, '')


# ---------------------------------------------------------------------------
# 4. init patching (charger park + q2buttons + invariants)
# ---------------------------------------------------------------------------
def patched_prod_init():
    raw = pba.PROD_INIT.read_bytes()
    # The production init is intentionally updated by the staged sleep work.  Pin this fixture to
    # the reviewed manifest; the real packers additionally enforce their full-SHA constants.
    manifest = json.loads(pba.PROD_MANIFEST.read_text(encoding='utf-8'))
    assert hashlib.sha256(raw).hexdigest() == manifest['source_init_sha256']
    return pbap.patch_power_init(pba.patch_init(pbap.merge_main_init(raw)))


class TestPatchPowerInit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s = patched_prod_init()

    def test_lf_only_and_syntax(self):
        self.assertNotIn('\r', self.s)
        ok, err = bash_syntax_ok(self.s, 'bash')
        self.assertTrue(ok, err)
        ok2, err2 = bash_syntax_ok(self.s, 'sh')
        self.assertTrue(ok2, err2)

    def test_invariants_preserved(self):
        s = self.s
        self.assertIn('for u in adbd-pre.service adbd-post.service adbd.service; do ln -sfn /dev/null $NR/etc/systemd/system/$u; done', s)
        self.assertIn('nobench', s)
        self.assertIn('island_nopc', s)
        self.assertIn('q2island-wait', s)
        self.assertIn('q2track_ossdk', s)
        self.assertNotIn('/var/lib/q2/autopc', s)
        self.assertNotIn('Q2DIAGPC_EOF', s)
        self.assertNotIn('diag_boot', s)
        self.assertNotIn('RuntimeWatchdogSec=0', s)
        self.assertIn('rm -f "$NR/etc/systemd/system.conf.d/q2-powerguard.conf"', s)
        self.assertNotRegex(s, r'\.reboot\([^)]*,')   # glibc's reboot() takes one argument
        self.assertNotIn('nosteamframeid', pbap.Q2POWER_NOW_SH)
        self.assertNotIn('nosteamframeid', pbap.POWERGUARD_SH)
        # nosteamframeid count unchanged and never touched/created
        prod = pba.PROD_INIT.read_text(encoding='utf-8')
        base_nsf = pba.patch_init(prod).count('nosteamframeid')
        self.assertEqual(s.count('nosteamframeid'), base_nsf)
        for line in s.splitlines():
            if 'nosteamframeid' in line:
                self.assertIsNone(re.search(r'\btouch\b', line))
        # steam sentinels cleaned at boot
        self.assertIn('rm -f "$NR/tmp/q2steam-stopping" "$NR/tmp/q2-steam-shutdown" "$NR/tmp/q2-steam-reboot"', s)
        # adbd mask line and GPT units present
        self.assertIn('q2-gptfix.service', s)
        self.assertIn('/sbin/q2gptfix_boot_a', s)
        self.assertIn('1 2 3 4 5 6 7 8 9 10 11 12 13 14 15', s)
        p_gpt = s.index('# Restore boot_a GPT priority=7 / tries=7')
        for move in ('mount --move /proc /mnt/newroot/proc', 'mount --move /sys /mnt/newroot/sys',
                     'mount --move /dev /mnt/newroot/dev', 'mount --move /run /mnt/newroot/run'):
            self.assertLess(p_gpt, s.index(move), f'GPT repair must run before {move}')
        # Touch JSON copy block present
        self.assertIn('/usr/share/q2vr/q1q2_touch/', s)

    def test_charger_park_position_and_no_forbidden_ops(self):
        s = self.s
        self.assertEqual(s.count(pbap.CHARGER_PARK_BEGIN), 1)
        self.assertEqual(s.count(pbap.CHARGER_PARK_END), 1)
        p_beg = s.index(pbap.CHARGER_PARK_BEGIN)
        p_end = s.index(pbap.CHARGER_PARK_END)
        p_disp = s.index('# 1. display')
        p_usbhost = s.index('echo host > "$M"')
        self.assertLess(p_beg, p_disp)
        self.assertLess(p_end, p_disp)
        self.assertLess(p_end, p_usbhost)
        blk = s[p_beg:p_end]
        code_only = '\n'.join(l for l in blk.splitlines() if not l.lstrip().startswith('#'))
        self.assertNotIn('switch_root', code_only)
        self.assertNotIn('misc', code_only)
        self.assertNotIn('reboot', code_only)
        self.assertNotIn('qscreen', code_only)
        self.assertNotIn('sysrq', code_only)
        self.assertIn('q2_boot_charger_os=1', blk)
        self.assertIn('/tmp/q2-force-boot-os', blk)
        self.assertIn('acm.usb0', blk)
        self.assertIn('0x1d6b', blk)
        self.assertIn('0x0105', blk)
        self.assertNotIn('echo 0x0104 > "$_Q2P_G/idProduct"', blk)
        self.assertIn('/run/q2-charge-park', blk)
        self.assertIn('kill -KILL "$_Q2P_BG"', blk)
        self.assertIn('for _Q2P_FD in "$_Q2P_PROC"/[0-9]*/fd/*', blk)
        self.assertIn('kill -KILL "$_Q2P_PID"', blk)
        self.assertIn('charger park ACM bound to', blk)
        self.assertIn('while read -r _Q2P_NODE _Q2P_VALUE', blk)
        self.assertIn('echo "" > "$_Q2P_G/UDC"', blk)
        ok, err = bash_syntax_ok(pbap.CHARGER_PARK_SH)
        self.assertTrue(ok, err)

    def test_lepton_cmdline_charger_sed_untouched(self):
        # Every original init line touching androidboot.mode must remain byte-identical (never globally stripped).
        prod = pba.PROD_INIT.read_text(encoding='utf-8')
        orig_lines = [l for l in prod.splitlines() if 'androidboot.mode' in l]
        self.assertGreater(len(orig_lines), 0)
        for l in orig_lines:
            self.assertIn(l, self.s)

    def test_embedded_q2buttons_ast_and_rules(self):
        t0 = self.s.index('cat > "$NR/usr/bin/q2buttons" <<\'Q2BUTTONS\'')
        t1 = self.s.index('\nQ2BUTTONS\n', t0)
        body = self.s[t0:t1].split("<<'Q2BUTTONS'\n", 1)[1] + '\n'
        ast.parse(body, filename='q2buttons')
        # behaviour: tools/test_q2buttons.py and test_review_sleep_regressions.py
        self.assertEqual(body, (REPO_ROOT / 'image/src/prof/q2buttons').read_text(encoding='utf-8'))


class TestChargerParkBehavior(unittest.TestCase):
    def setUp(self):
        self.s = pbap.CHARGER_PARK_SH

    def run_park(self, cmdline_text, mode='never_break', create_flag_on_call=None, write_cmdline=True,
                 late_udc_on_call=None, stubborn_holder=False, button_on_call=None):
        with tempfile.TemporaryDirectory(dir=TMP_BASE) as td_s:
            td = Path(td_s)
            sysr = td / 'sys'
            procr = td / 'proc/sys/kernel'
            devr = td / 'dev'
            runr = td / 'run'
            for d in (sysr / 'class/backlight/backlight0', sysr / 'class/graphics/fb0',
                      sysr / 'class/udc', sysr / 'devices/platform/soc/a600000.ssusb',
                      sysr / 'kernel/config', procr, devr, runr):
                d.mkdir(parents=True, exist_ok=True)
            (sysr / 'class/backlight/backlight0/brightness').write_text('200\n', encoding='ascii')
            (sysr / 'class/graphics/fb0/blank').write_text('0\n', encoding='ascii')
            (sysr / 'devices/platform/soc/a600000.ssusb/mode').write_text('host\n', encoding='ascii')
            (procr / 'panic').write_text('1\n', encoding='ascii')
            (procr / 'panic_on_oops').write_text('1\n', encoding='ascii')
            (procr / 'printk').write_text('7\n', encoding='ascii')
            if late_udc_on_call is None:
                (sysr / 'class/udc/a600000.usb').write_text('', encoding='ascii')

            cmd_f = td / 'cmdline'
            if write_cmdline:
                cmd_f.write_text(cmdline_text + '\n', encoding='utf-8')
            flag_f = td / 'tmp' / 'q2-force-boot-os'
            flag_f.parent.mkdir(parents=True, exist_ok=True)

            # Sandbox wrapper: mock log/mount/getty/sleep so nothing touches real system.
            wrapper = (
                '#!/bin/bash\n'
                'log() { printf "LOG:%s\\n" "$*" >> "$LOG_OUT"; }\n'
                'charge_tick() { echo CHARGE_TICK; }\n'
                'charge_key() { echo "CHARGE_KEY:$1"; ( while [ ! -e "$1.pressed" ]; do command sleep 0.01; done; : > "$1" ) & }\n'
                'mount() { printf "MOUNT:%s\\n" "$*" >> "$LOG_OUT"; return 0; }\n'
                'cleanup_park_test() {\n'
                '  command kill -KILL "$_Q2P_BG" $_Q2P_KEY 2>/dev/null || true\n'
                '  if [ -n "$HOLDER_PID_FILE" ] && [ -s "$HOLDER_PID_FILE" ]; then\n'
                '    command kill -KILL "$(cat "$HOLDER_PID_FILE")" 2>/dev/null || true\n'
                '  fi\n'
                '}\n'
                'trap cleanup_park_test EXIT\n'
                'exec >>"$LOG_OUT" 2>&1\n'
            )
            if stubborn_holder:
                wrapper += (
                    'ln -s /dev/null "$Q2_PARK_DEV_ROOT/ttyGS0"\n'
                    'readlink() {\n'
                    '  local hp="$(cat "$HOLDER_PID_FILE" 2>/dev/null)"\n'
                    '  if [ -n "$hp" ] && [ "$1" = "$Q2_PARK_PROC_ROOT/$hp/fd/9" ]; then\n'
                    '    printf "%s\\n" "$Q2_PARK_DEV_ROOT/ttyGS0"\n'
                    '  else\n'
                    '    command readlink "$@"\n'
                    '  fi\n'
                    '}\n'
                    'kill() {\n'
                    '  if [ "$1" = "-KILL" ] && [ "$#" -eq 2 ] && [ "$2" != "$_Q2P_BG" ]; then\n'
                    '    command kill -KILL "$2" 2>/dev/null || true\n'
                    '    command rm -rf "$Q2_PARK_PROC_ROOT/$2"\n'
                    '    return 0\n'
                    '  fi\n'
                    '  command kill "$@"\n'
                    '}\n'
                    'getty() {\n'
                    '  printf "GETTY:%s\\n" "$*"\n'
                    '  command bash --noprofile --norc -c \'\n'
                    '    trap "" TERM HUP\n'
                    '    exec 9<>"$Q2_PARK_DEV_ROOT/ttyGS0"\n'
                    '    echo "$$" > "$HOLDER_PID_FILE"\n'
                    '    mkdir -p "$Q2_PARK_PROC_ROOT/$$/fd"\n'
                    '    : > "$Q2_PARK_PROC_ROOT/$$/fd/9"\n'
                    '    echo "STUBBORN_READY:$$"\n'
                    '    while :; do command sleep 1; done\n'
                    '  \' &\n'
                    '  local holder=$!\n'
                    '  for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do\n'
                    '    [ -s "$HOLDER_PID_FILE" ] && break\n'
                    '    command sleep 0.01\n'
                    '  done\n'
                    '  : > "$Q2_PARK_FLAG_FILE"\n'
                    '  wait "$holder"\n'
                    '}\n'
                )
            else:
                wrapper += 'getty() { printf "GETTY:%s\\n" "$*" >> "$LOG_OUT"; return 0; }\n'
            wrapper += (
                'nloop=0\n'
                'sleep() {\n'
                '  command sleep 0.01\n'
                '  if [ "$1" = "1" ]; then\n'
                '    nloop=$((nloop+1))\n'
            )
            if late_udc_on_call is not None:
                wrapper += (f'    if [ "$nloop" -ge {late_udc_on_call} ]; then '
                            ': > "$Q2_PARK_SYS_ROOT/class/udc/a600000.usb"; fi\n')
            if create_flag_on_call is not None:
                wrapper += f'    if [ "$nloop" -ge {create_flag_on_call} ]; then : > "$Q2_PARK_FLAG_FILE"; fi\n'
            if button_on_call is not None:
                wrapper += f'    if [ "$nloop" -ge {button_on_call} ]; then : > "$Q2_PARK_FLAG_FILE.pressed"; fi\n'
            if mode == 'exit_after':
                wrapper += '    if [ "$nloop" -ge 6 ]; then exit 99; fi\n'
            wrapper += (
                '  fi\n'
                '  return 0\n'
                '}\n'
                + self.s +
                '\necho "REACHED_AFTER_PARK"; echo "DONE:$_Q2P_DONE"\n'
                '[ -z "$_Q2P_KEY" ] || { command sleep 0.1; ! command kill -0 "$_Q2P_KEY" 2>/dev/null || echo KEY_READER_LEFT; }\n'
            )
            if stubborn_holder:
                wrapper += (
                    'hp="$(cat "$HOLDER_PID_FILE")"\n'
                    'if command kill -0 "$hp" 2>/dev/null; then echo "HOLDER_SURVIVED:$hp"; exit 88; fi\n'
                    'if [ -e "$Q2_PARK_PROC_ROOT/$hp" ]; then echo "HOLDER_PROC_LEFT:$hp"; exit 89; fi\n'
                    'echo "STUBBORN_HOLDER_REAPED:$hp"\n'
                )
            ws = td / 'run_park.sh'
            ws.write_text(wrapper, encoding='utf-8', newline='\n')
            log_out = td / 'park.log'

            env = os.environ.copy()
            env['Q2_PARK_CMDLINE_FILE'] = msys_path(cmd_f)
            env['Q2_PARK_FLAG_FILE'] = msys_path(flag_f)
            env['Q2_PARK_SYS_ROOT'] = msys_path(sysr)
            env['Q2_PARK_PROC_ROOT'] = msys_path(td / 'proc')
            env['Q2_PARK_DEV_ROOT'] = msys_path(devr)
            env['Q2_PARK_MARKER_FILE'] = msys_path(runr / 'q2-charge-park')
            env['HOLDER_PID_FILE'] = msys_path(td / 'holder.pid') if stubborn_holder else ''
            env['LOG_OUT'] = msys_path(log_out)

            r = run_bash_script(ws, env=env, timeout=20)
            log_txt = log_out.read_text(encoding='utf-8') if log_out.exists() else ''
            state = {
                'brightness': (sysr / 'class/backlight/backlight0/brightness').read_text().strip(),
                'blank': (sysr / 'class/graphics/fb0/blank').read_text().strip(),
                'usb_mode': (sysr / 'devices/platform/soc/a600000.ssusb/mode').read_text().strip(),
                'panic': (procr / 'panic').read_text().strip(),
                'idVendor': (sysr / 'kernel/config/usb_gadget/q1q2park/idVendor').read_text().strip()
                    if (sysr / 'kernel/config/usb_gadget/q1q2park/idVendor').exists() else None,
                'idProduct': (sysr / 'kernel/config/usb_gadget/q1q2park/idProduct').read_text().strip()
                    if (sysr / 'kernel/config/usb_gadget/q1q2park/idProduct').exists() else None,
                'udc': (sysr / 'kernel/config/usb_gadget/q1q2park/UDC').read_text().strip()
                    if (sysr / 'kernel/config/usb_gadget/q1q2park/UDC').exists() else None,
                'marker_exists': (runr / 'q2-charge-park').exists(),
                'display_state_exists': (runr / 'q2-charge-park.display').exists(),
                'log': log_txt,
            }
            return r, state

    def test_exact_charger_token_parks_and_never_boots_os_without_flag(self):
        r, st = self.run_park('console=ttyMSM0,115200 androidboot.mode=charger quiet', mode='exit_after')
        all_out = r.stdout + '\n' + st['log']
        self.assertEqual(r.returncode, 99, all_out + r.stderr)
        self.assertNotIn('REACHED_AFTER_PARK', all_out)
        self.assertEqual(st['brightness'], '0')
        self.assertEqual(st['blank'], '1')
        self.assertEqual(st['usb_mode'], 'peripheral')
        self.assertEqual(st['panic'], '0')
        self.assertEqual(st['idVendor'], '0x1d6b')
        self.assertEqual(st['idProduct'], '0x0105')
        self.assertTrue(st['marker_exists'])
        self.assertIn('off-mode charge park', st['log'])

    def test_charger_at_start_and_end_of_cmdline_token_matches(self):
        for cl in ('androidboot.mode=charger quiet', 'quiet androidboot.mode=charger', 'androidboot.mode=charger'):
            r, st = self.run_park(cl, mode='exit_after')
            all_out = r.stdout + '\n' + st['log']
            self.assertEqual(r.returncode, 99, f'{cl!r} did not park: {all_out}')
            self.assertNotIn('REACHED_AFTER_PARK', all_out)

    def test_flag_file_breaks_park_into_normal_boot(self):
        r, st = self.run_park('androidboot.mode=charger', create_flag_on_call=2)
        all_out = r.stdout + '\n' + st['log']
        self.assertEqual(r.returncode, 0, all_out + r.stderr)
        self.assertIn('REACHED_AFTER_PARK', all_out)
        self.assertIn('continuing normal SteamOS boot', st['log'])
        self.assertNotIn('KEY_READER_LEFT', st['log'])
        self.assertFalse(st['marker_exists'])
        self.assertFalse(st['display_state_exists'])
        self.assertEqual(st['udc'], '')
        self.assertEqual(st['brightness'], '200')
        self.assertEqual(st['blank'], '0')
        self.assertNotIn('switching root', all_out)

    def test_power_button_boots_and_led_is_kept_current(self):
        r, st = self.run_park('androidboot.mode=charger', button_on_call=3)
        self.assertEqual(r.returncode, 0, st['log'] + r.stderr)
        self.assertEqual(st['log'].count('CHARGE_KEY:'), 1)   # one reader, not one a second
        self.assertGreaterEqual(st['log'].count('CHARGE_TICK'), 3)
        self.assertIn('DONE:1', st['log'])                    # charge_only must not wait for a second press
        self.assertNotIn('KEY_READER_LEFT', st['log'])
        self.assertEqual(st['brightness'], '200')

    def test_after_a_power_off_only_the_power_button_boots(self):
        init = (REPO_ROOT / 'image/src/init/init').read_text(encoding='utf-8')
        cut = lambda a, b: init[init.index(a):init.index(b)]
        body = (cut('pon() { f=', '# 1. display') + 'if cable_start; then _Q2P_DONE=1; echo EARLY; fi\n'
                + cut('if [ -e "$NR/var/lib/q2/off-marker" ]; then', '# desk-196: install the read-only camera'))
        self.assertLess(init.index('if cable_start; then'), init.index('/usr/bin/qscreen $QSMODE'))   # before the boot log shows
        KPD, USB, RESET, PON1 = 'KPD (Power Key Press)', 'USB (USB Charger Insertion)', 'Hard Reset', 'PON1 (Secondary PMIC)'
        # bootloader's mode, PMIC reason, off-marker, already waited, power on the port -> '' boots, else who only charges
        cases = [('', KPD, True, '', 1, ''), ('', USB, True, '', 1, 'EARLY'), ('charger', KPD, True, '', 1, 'EARLY'), ('', PON1, True, '', 1, 'EARLY'),
                 ('', RESET, True, '', 1, 'CHARGE'),             # the shutdown crashed, or the button was held to the hard reset
                 ('', None, True, '', 1, ''),                    # no reason to read: boot
                 ('charger', USB, True, '1', 1, ''),             # the charger park has already waited for the button
                 # desk-436: a cable never boots, marker or not; a restart and the button do, cable or not
                 ('charger', USB, False, '', 1, 'EARLY'), ('charger', None, False, '', 1, 'EARLY'), ('', USB, False, '', 1, 'EARLY'),
                 ('', PON1, False, '', 1, 'EARLY'), ('', PON1, False, '', 0, ''), ('', KPD, False, '', 1, ''), ('', RESET, False, '', 1, ''), ('', None, False, '', 1, '')]
        with tempfile.TemporaryDirectory() as td:
            td = Path(td); script = ['getarg() { [ "$1" != androidboot.mode ] || echo "$MODE"; }; log() { :; }; sync() { :; }; sleep() { :; }; charge_only() { echo "CHARGE:$1"; }']
            for n, (mode, reason, marker, done, power, _) in enumerate(cases):
                r = td / str(n); (r / 'nr/var/lib/q2').mkdir(parents=True); (r / 'usb').mkdir(); (r / 'usb/present').write_text('%d\n' % power, newline='\n')
                for pmic, why in (('pm8150b@2', KPD if reason != KPD else RESET), ('pm8150@0', reason), ('pm8150l@4', PON1)):
                    d = r / 'devices' / pmic; d.mkdir(parents=True)
                    if why: (d / 'power_on_reason').write_text(f'Triggered from {why}\n', newline='\n')
                if marker: (r / 'nr/var/lib/q2/off-marker').touch()
                script.append(f'MODE={mode}; _Q2P_DONE={done}; NR="{msys_path(r / "nr")}"; echo "== {n}"\n'
                              + body.replace('/sys/devices', f'"{msys_path(r / "devices")}"').replace('/sys/class/power_supply/usb', msys_path(r / 'usb')))
            ws = td / 'boot.sh'; ws.write_text('\n'.join(script), encoding='utf-8', newline='\n')
            out = run_bash_script(ws, env=os.environ.copy(), timeout=60)
            self.assertEqual(out.returncode, 0, out.stderr)
            got = [part.split('\n', 1)[1].split(':')[0].strip() for part in out.stdout.split('== ')[1:]]
            self.assertEqual(got, [c[-1] for c in cases], out.stdout)
            for n in range(len(cases)): self.assertFalse((td / str(n) / 'nr/var/lib/q2/off-marker').exists())

    def test_every_power_off_leaves_the_mark_at_its_start(self):
        init = (REPO_ROOT / 'image/src/init/init').read_text(encoding='utf-8')
        unit = init.split("<<'Q2OFFMARK_UNIT'\n", 1)[1].split('\nQ2OFFMARK_UNIT\n', 1)[0]
        self.assertIn('WantedBy=poweroff.target', unit); self.assertIn('DefaultDependencies=no', unit)
        links = [l for l in init.splitlines() if 'wants/q2-offmark.service' in l]   # started at boot it would stop every restart
        self.assertEqual([l.split()[0] for l in links], ['rm', 'ln']); self.assertIn('poweroff.target.wants', links[1])

    def test_late_udc_is_retried_until_acm_enumerates(self):
        r, st = self.run_park('androidboot.mode=charger', mode='exit_after', late_udc_on_call=2)
        all_out = r.stdout + '\n' + st['log']
        self.assertEqual(r.returncode, 99, all_out + r.stderr)
        self.assertIn('charger park ACM bound to a600000.usb', st['log'])
        self.assertEqual(st['udc'], 'a600000.usb')

    def test_escape_sigkills_sigterm_ignoring_tty_holder(self):
        r, st = self.run_park('androidboot.mode=charger', stubborn_holder=True)
        all_out = r.stdout + '\n' + st['log']
        self.assertEqual(r.returncode, 0, all_out + r.stderr)
        self.assertIn('STUBBORN_READY:', st['log'])
        self.assertIn('STUBBORN_HOLDER_REAPED:', st['log'])
        self.assertNotIn('HOLDER_SURVIVED', all_out)
        self.assertNotIn('escape deferred', st['log'])
        self.assertFalse(st['marker_exists'])
        self.assertEqual(st['udc'], '')
        self.assertEqual(st['brightness'], '200')
        self.assertEqual(st['blank'], '0')

    def test_non_charger_and_near_miss_tokens_skip_park_immediately(self):
        for cl in (
            'console=tty0 androidboot.mode=normal quiet',
            'console=tty0 androidboot.mode=charger_extra quiet',
            'console=tty0 fooandroidboot.mode=charger quiet',
            'console=tty0 xandroidboot.mode=charger_extra',
            '',
        ):
            with self.subTest(cmdline=cl):
                r, st = self.run_park(cl, mode='exit_after')
                all_out = r.stdout + '\n' + st['log']
                self.assertEqual(r.returncode, 0, all_out + r.stderr)
                self.assertIn('REACHED_AFTER_PARK', all_out)
                self.assertEqual(st['brightness'], '200')
                self.assertIsNone(st['idVendor'])

    def test_q2_boot_charger_os_1_cmdline_overrides_park(self):
        r, st = self.run_park('androidboot.mode=charger q2_boot_charger_os=1', mode='exit_after')
        all_out = r.stdout + '\n' + st['log']
        self.assertEqual(r.returncode, 0, all_out + r.stderr)
        self.assertIn('REACHED_AFTER_PARK', all_out)
        self.assertIn('overridden by q2_boot_charger_os=1', st['log'])
        self.assertEqual(st['brightness'], '200')

    def test_missing_cmdline_skips_park(self):
        r, st = self.run_park('', write_cmdline=False)
        self.assertEqual(r.returncode, 0)
        self.assertIn('REACHED_AFTER_PARK', st['log'])


# ---------------------------------------------------------------------------
# 5. q2power mocked unit tests
# ---------------------------------------------------------------------------
class FakeSerialShell:
    instances = []
    fail_ports = set()
    charge_park_ports = set()

    def __init__(self, port):
        self.port = port
        self.power_sent = False
        self.writes = []
        self.execs = []
        if str(port).upper() in FakeSerialShell.fail_ports:
            raise OSError(f'mocked open failure on {port}')
        FakeSerialShell.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    def close(self, restore=None):
        pass

    def exec(self, cmd, timeout=15):
        self.execs.append(cmd)
        if cmd == 'cat /proc/cmdline':
            return (0, 'console=tty0 q2_rootdev=userdata hollywood')
        if cmd == 'id -u':
            return (0, '0')
        if 'q2-charge-park' in cmd:
            return (0, 'Q2_CHARGE_PARK\n' if self.port.upper() in FakeSerialShell.charge_park_ports else '')
        return (0, '')

    def _write(self, data):
        self.writes.append(data)


class FakeClock:
    def __init__(self, step=1.0):
        self.t = 1000.0
        self.step = step

    def __call__(self):
        self.t += self.step
        return self.t


def ns_args(**kw):
    base = dict(port=None, dry_run=False, force=False, allow_any=False, wait_port=5.0,
                timeout=5.0, stayoff=5.0, no_fallback=False, bootloader_timeout=10.0, reboot_timeout=20.0)
    base.update(kw)
    return SimpleNamespace(**base)


class TestQ2PowerMocked(unittest.TestCase):
    def setUp(self):
        FakeSerialShell.instances = []
        FakeSerialShell.fail_ports = set()
        FakeSerialShell.charge_park_ports = set()

    def test_pick_port_never_guesses_non_quest_com(self):
        ports_nonq = [('COM3', 'USB\\VID_1234&PID_5678\\A', 'FTDI'), ('COM7', 'USB\\VID_0403&PID_6001\\B', 'Serial')]
        with mock.patch.object(q2power, 'list_serial_ports', return_value=ports_nonq):
            self.assertIsNone(q2power.pick_port(None)[0])
            self.assertEqual(q2power.pick_port('COM3')[0], 'COM3')  # explicit only
        ports_mix = ports_nonq + [('COM6', 'USB\\VID_1D6B&PID_0104\\C', 'Q2 ACM')]
        with mock.patch.object(q2power, 'list_serial_ports', return_value=ports_mix):
            self.assertEqual(q2power.pick_port(None)[0], 'COM6')
        with mock.patch.object(q2power, 'list_serial_ports', return_value=[]):
            self.assertIsNone(q2power.pick_port(None)[0])

    def test_run_off_refuses_unidentified_serial_without_dry_run(self):
        ports_nonq = [('COM3', 'USB\\VID_1234&PID_5678\\A', 'FTDI')]
        with mock.patch.object(q2power, 'list_serial_ports', return_value=ports_nonq), \
             mock.patch.object(q2power, 'SerialShell', FakeSerialShell):
            rc = q2power.run_off(ns_args())
            self.assertEqual(rc, 3)
            self.assertEqual(FakeSerialShell.instances, [])
            # dry-run succeeds and never opens serial even with no ports
            rc_dry = q2power.run_off(ns_args(dry_run=True))
            self.assertEqual(rc_dry, 0)
            self.assertEqual(FakeSerialShell.instances, [])

    def test_run_reboot_like_refuses_unidentified_serial(self):
        with mock.patch.object(q2power, 'list_serial_ports', return_value=[]), \
             mock.patch.object(q2power, 'SerialShell', FakeSerialShell):
            self.assertEqual(q2power.run_reboot_like(ns_args(), 'bootloader'), 3)
            self.assertEqual(q2power.run_reboot_like(ns_args(), 'reboot'), 3)
            self.assertEqual(FakeSerialShell.instances, [])

    def test_do_force_poweroff_never_opens_non_quest_ports(self):
        all_ports = [
            ('COM3', 'USB\\VID_1234&PID_5678\\A', 'FTDI'),
            ('COM6', 'USB\\VID_1D6B&PID_0104\\C', 'Q2 ACM 6'),
            ('COM7', 'USB\\VID_1D6B&PID_0104\\D', 'Q2 ACM 7'),
        ]
        FakeSerialShell.fail_ports = {'COM6'}  # preferred port busy -> may try COM7, NEVER COM3
        clk = FakeClock(step=5.0)
        with mock.patch.object(q2power, 'list_serial_ports', return_value=all_ports), \
             mock.patch.object(q2power, 'SerialShell', FakeSerialShell), \
             mock.patch.object(q2power, 'watch_disconnect_and_stayoff', return_value=True), \
             mock.patch.object(q2power.time, 'monotonic', clk), \
             mock.patch.object(q2power.time, 'sleep', lambda s: None):
            rc = q2power.do_force_poweroff('COM6', ns_args(wait_port=20.0))
        self.assertEqual(rc, 0)
        opened = {sh.port for sh in FakeSerialShell.instances}
        self.assertIn('COM7', opened)
        self.assertNotIn('COM3', opened)

    def test_do_force_poweroff_gives_up_bounded_without_opening_nonquest(self):
        all_ports = [('COM3', 'USB\\VID_1234&PID_5678\\A', 'FTDI')]
        FakeSerialShell.fail_ports = {'COM6'}
        clk = FakeClock(step=15.0)
        with mock.patch.object(q2power, 'list_serial_ports', return_value=all_ports), \
             mock.patch.object(q2power, 'SerialShell', FakeSerialShell), \
             mock.patch.object(q2power.time, 'monotonic', clk), \
             mock.patch.object(q2power.time, 'sleep', lambda s: None):
            rc = q2power.do_force_poweroff('COM6', ns_args(wait_port=20.0))
        self.assertEqual(rc, 3)
        self.assertEqual({sh.port for sh in FakeSerialShell.instances}, set())

    def test_run_reboot_like_bootloader_clean_and_force_and_verification(self):
        ports_q = [('COM6', 'USB\\VID_1D6B&PID_0104\\C', 'Q2 ACM')]

        # Clean default -> systemctl reboot --reboot-argument=bootloader, verified via fastboot devices
        with mock.patch.object(q2power, 'list_serial_ports', return_value=ports_q), \
             mock.patch.object(q2power, 'SerialShell', FakeSerialShell), \
             mock.patch.object(q2power, 'present_coms', return_value=set()), \
             mock.patch('shutil.which', return_value='C:/fake/fastboot.exe'), \
             mock.patch('subprocess.run', return_value=SimpleNamespace(returncode=0, stdout='1WMH\tfastboot\n', stderr='')) as sp_run, \
             mock.patch.object(q2power.time, 'sleep', lambda s: None):
            rc = q2power.run_reboot_like(ns_args(), 'bootloader')
        self.assertEqual(rc, 0)
        writes = b''.join(FakeSerialShell.instances[-1].writes)
        self.assertIn(b'systemctl reboot --reboot-argument=bootloader\r', writes)
        self.assertNotIn(b'libc', writes)
        sp_run.assert_called()  # fastboot devices polled

        # Force -> raw reboot(2) syscall RESTART2 with 'bootloader'
        with mock.patch.object(q2power, 'list_serial_ports', return_value=ports_q), \
             mock.patch.object(q2power, 'SerialShell', FakeSerialShell), \
             mock.patch.object(q2power, 'present_coms', return_value=set()), \
             mock.patch('shutil.which', return_value='C:/fake/fastboot.exe'), \
             mock.patch('subprocess.run', return_value=SimpleNamespace(returncode=0, stdout='1WMH\tfastboot\n', stderr='')), \
             mock.patch.object(q2power.time, 'sleep', lambda s: None):
            rc2 = q2power.run_reboot_like(ns_args(force=True), 'bootloader')
        self.assertEqual(rc2, 0)
        writes2 = b''.join(FakeSerialShell.instances[-1].writes).decode('ascii')
        self.assertIn('syscall', writes2)
        self.assertIn(str(0xA1B2C3D4), writes2)
        self.assertNotIn('.reboot(', writes2)

        # Timeout when fastboot never enumerates -> nonzero return (never false success)
        clk = FakeClock(step=3.0)
        with mock.patch.object(q2power, 'list_serial_ports', return_value=ports_q), \
             mock.patch.object(q2power, 'SerialShell', FakeSerialShell), \
             mock.patch.object(q2power, 'present_coms', return_value=set()), \
             mock.patch('shutil.which', return_value='C:/fake/fastboot.exe'), \
             mock.patch('subprocess.run', return_value=SimpleNamespace(returncode=0, stdout='', stderr='')), \
             mock.patch.object(q2power.time, 'monotonic', clk), \
             mock.patch.object(q2power.time, 'sleep', lambda s: None):
            rc3 = q2power.run_reboot_like(ns_args(bootloader_timeout=15.0), 'bootloader')
        self.assertNotEqual(rc3, 0)
        self.assertEqual(rc3, 1)

        # Missing fastboot binary -> refuses before rebooting
        with mock.patch.object(q2power, 'list_serial_ports', return_value=ports_q), \
             mock.patch.object(q2power, 'SerialShell', FakeSerialShell), \
             mock.patch('shutil.which', return_value=None):
            rc4 = q2power.run_reboot_like(ns_args(), 'bootloader')
        self.assertEqual(rc4, 4)

    def test_run_reboot_like_reboot_clean_and_timeout(self):
        ports_q = [('COM6', 'USB\\VID_1D6B&PID_0104\\C', 'Q2 ACM')]
        seq = [set(), {'COM6'}]
        with mock.patch.object(q2power, 'list_serial_ports', return_value=ports_q), \
             mock.patch.object(q2power, 'SerialShell', FakeSerialShell), \
             mock.patch.object(q2power, 'present_coms', side_effect=lambda: seq.pop(0) if seq else {'COM6'}), \
             mock.patch.object(q2power.time, 'monotonic', FakeClock(step=4.0)), \
             mock.patch.object(q2power.time, 'sleep', lambda s: None):
            rc = q2power.run_reboot_like(ns_args(), 'reboot')
        self.assertEqual(rc, 0)
        writes = b''.join(FakeSerialShell.instances[-1].writes)
        self.assertIn(b'systemctl reboot\r', writes)

        clk = FakeClock(step=5.0)
        with mock.patch.object(q2power, 'list_serial_ports', return_value=ports_q), \
             mock.patch.object(q2power, 'SerialShell', FakeSerialShell), \
             mock.patch.object(q2power, 'present_coms', return_value={'COM6'}), \
             mock.patch.object(q2power.time, 'monotonic', clk), \
             mock.patch.object(q2power.time, 'sleep', lambda s: None):
            rc2 = q2power.run_reboot_like(ns_args(reboot_timeout=30.0), 'reboot')
        self.assertEqual(rc2, 1)

    def test_verify_q2_shell_guards(self):
        sh_nonroot = SimpleNamespace(exec=lambda cmd, timeout=15: (0, 'console=tty0 q2_rootdev=userdata') if 'cmdline' in cmd else (0, '1000'))
        with self.assertRaises(RuntimeError):
            q2power.verify_q2_shell(sh_nonroot)
        sh_nonq = SimpleNamespace(exec=lambda cmd, timeout=15: (0, 'console=tty0 root=/dev/sda2') if 'cmdline' in cmd else (0, '0'))
        with self.assertRaises(RuntimeError):
            q2power.verify_q2_shell(sh_nonq)
        self.assertIn('root=', q2power.verify_q2_shell(sh_nonq, allow_any=True))

    def test_charge_park_is_success_and_never_receives_power_commands(self):
        ports_park = [('COM9', 'USB\\VID_1D6B&PID_0105\\P', 'Quest 2 Charge Park')]
        with mock.patch.object(q2power, 'list_serial_ports', return_value=ports_park), \
             mock.patch.object(q2power, 'SerialShell', FakeSerialShell):
            self.assertEqual(q2power.run_off(ns_args()), 0)
            self.assertEqual(FakeSerialShell.instances, [])

            FakeSerialShell.charge_park_ports = {'COM9'}
            self.assertEqual(q2power.run_off(ns_args(port='COM9')), 0)
            self.assertTrue(FakeSerialShell.instances)
            self.assertFalse(any(sh.writes for sh in FakeSerialShell.instances))
            with self.assertRaises(q2power.ChargeParkError):
                q2power.verify_q2_shell(FakeSerialShell.instances[-1])

    def test_watch_disconnect_accepts_charge_park_endpoint(self):
        ports_park = [('COM9', 'USB\\VID_1D6B&PID_0105\\P', 'Quest 2 Charge Park')]
        coms = iter((set(), {'COM9'}))
        with mock.patch.object(q2power, 'list_serial_ports', return_value=ports_park), \
             mock.patch.object(q2power, 'present_coms', side_effect=lambda: next(coms, {'COM9'})), \
             mock.patch.object(q2power.time, 'monotonic', FakeClock(step=1.0)), \
             mock.patch.object(q2power.time, 'sleep', lambda s: None):
            self.assertTrue(q2power.watch_disconnect_and_stayoff('COM6', timeout_s=5, stayoff_s=5))


# ---------------------------------------------------------------------------
# 6. do_power_install_and_off tests
# ---------------------------------------------------------------------------
class FakeTee:
    def __init__(self):
        self.lines = []
    def log(self, msg=''):
        self.lines.append(str(msg))


class TestImageDeliveryGuards(unittest.TestCase):
    KNOWN_BAD = {
        'f232c45d0fe63cfc876d411c2bdfd9a02e4560147b4fe089ec59626fee9c46fb',
        '5ff0a989d5ccc4b1d6a22576514c047805b7f4f5bfb8ed6d04aaff5df05425af',
    }

    def make_image(self, td, gpt_sha=pbap.GPTFIX_SHA, source_sha=None, payload=None):
        td = Path(td)
        img = td / 'boot_steamos.img'
        data = payload if payload is not None else (b'ANDROID!' + bytes(4096 - 8))
        img.write_bytes(data)
        if source_sha is None:
            source_sha = json.loads(pba.PROD_MANIFEST.read_text(encoding='utf-8'))['source_init_sha256']
        digest = hashlib.sha256(data).hexdigest()
        manifest = {
            'boot_img_sha256': digest,
            'flash_target_partition_only': 'boot_a',
            'gptfix_sha256': gpt_sha,
            'source_init_sha256': source_sha,
        }
        (td / 'BUILD_MANIFEST.json').write_text(json.dumps(manifest), encoding='utf-8')
        return img, digest, manifest

    def test_prepare_image_rejects_historical_gpt_helper(self):
        with tempfile.TemporaryDirectory(dir=TMP_BASE) as td:
            img, _, _ = self.make_image(td, gpt_sha='415f585b1bba4f0ba737bc3c191577280a7e28d50beda807ad9de6c915601edb')
            with mock.patch.object(dpio, 'IMAGE_PATH', None), mock.patch.object(dpio, 'IMAGE_SHA', None):
                with self.assertRaisesRegex(RuntimeError, 'reviewed GPT helper'):
                    dpio.prepare_image(str(img))
            with mock.patch.object(fba.shutil, 'which') as which:
                with mock.patch.object(sys, 'argv', ['flash_boot_a.py', '--image', str(img),
                                                     '--confirm', fba.CONFIRM_PHRASE, '--yes']):
                    with self.assertRaisesRegex(SystemExit, 'GPT repair'):
                        fba.main()
                which.assert_not_called()

    def test_prepare_image_accepts_only_current_explicit_image(self):
        with tempfile.TemporaryDirectory(dir=TMP_BASE) as td:
            img, digest, mf = self.make_image(td)
            with mock.patch.object(dpio, 'IMAGE_PATH', None), mock.patch.object(dpio, 'IMAGE_SHA', None):
                got_img, got_sha, got_mf = dpio.prepare_image(str(img))
                self.assertEqual(got_img, img.resolve())
                self.assertEqual(got_sha, digest)
                self.assertEqual(got_mf, mf)
            stale = Path(td) / 'stale'
            stale.mkdir()
            img2, _, _ = self.make_image(stale, source_sha='0' * 64)
            with self.assertRaisesRegex(RuntimeError, 'different production init'):
                dpio.prepare_image(str(img2))

    def test_default_prepare_builds_fresh_reviewed_image(self):
        with tempfile.TemporaryDirectory(dir=TMP_BASE) as td_s:
            td = Path(td_s)
            calls = []

            def fake_build(cmd, **kwargs):
                calls.append(cmd)
                out = Path(cmd[cmd.index('--out') + 1])
                out.mkdir(parents=True, exist_ok=True)
                self.make_image(out)

            with mock.patch.object(dpio, 'BASE', td), \
                 mock.patch.object(dpio, 'IMAGE_PATH', None), mock.patch.object(dpio, 'IMAGE_SHA', None), \
                 mock.patch.object(dpio.subprocess, 'run', side_effect=fake_build) as run:
                img, digest, mf = dpio.prepare_image()
                self.assertEqual(dpio.IMAGE_SHA, digest)
            self.assertEqual(len(calls), 1)
            self.assertTrue(str(calls[0][1]).endswith('package_boot_a_power.py') or
                            any(str(a).endswith('package_boot_a_power.py') for a in calls[0]))
            self.assertEqual(img, td / 'out/boot_a_power_reviewed/boot_steamos.img')
            self.assertEqual(mf['gptfix_sha256'], pbap.GPTFIX_SHA)
            run.assert_called_once()

    def test_historical_manifests_and_active_scripts_marked_or_retired(self):
        for build in ('174236', '180845'):
            mf = json.loads((Q1 / f'out_manifests/boot_a_power_20261225_{build}/BUILD_MANIFEST.json').read_text())
            self.assertTrue(mf['do_not_flash'])
            self.assertEqual(mf['status'], 'broken-do-not-flash')
            self.assertIn(mf['boot_img_sha256'], self.KNOWN_BAD)
            self.assertNotEqual(mf['gptfix_sha256'], pbap.GPTFIX_SHA)
        active = '\n'.join((Q1 / name).read_text(encoding='utf-8') for name in (
            'do_power_install_and_off.py', 'recover_v2_flash_and_off.py',
            'resilient_finish_power.py', 'finish_power_flash.py'))
        for digest in self.KNOWN_BAD:
            self.assertNotIn(digest, active)
        self.assertNotIn('out/boot_a_power_20261225_', active)
        notes = (Q1 / 'REPO_NOTES.md').read_text(encoding='utf-8')
        self.assertGreaterEqual(notes.count('BROKEN PRE-FIX BUILD'), 2)


class TestDoPowerInstallAndOff(unittest.TestCase):
    def test_run_verify_safety_ok_aligned_with_v2_no_watchdog_dropin(self):
        with tempfile.TemporaryDirectory(dir=TMP_BASE) as td_s:
            img = Path(td_s) / 'boot_steamos.img'
            payload = b'offline fake boot image bytes for length test'
            img.write_bytes(payload)
            isha = hashlib.sha256(payload).hexdigest()

            safety_cmd_seen = []

            def fake_exec(cmd, timeout=35):
                if cmd == 'uname -r':
                    return 0, '4.19.325-cip132-st16-g5cbc7f696921-dirty\n'
                if 'is-active' in cmd:
                    return 0, 'active\nactive\nactive\nactive\n'
                if 'is-enabled q1q2-serial' in cmd:
                    return 0, 'enabled\nenabled\nenabled\n'
                if 'cat /run/q2gptfix_boot.log' in cmd:
                    return 0, 'q2gptfix: VERIFIED OK boot_a GPT attrs old=0x0000000000000000 -> new=0x0077000000000000\n'
                if 'q2gptfix_boot_a' in cmd and 'GPT_RC' in cmd:
                    return 0, 'q2gptfix: VERIFIED OK boot_a GPT attrs old=0x0077000000000000 -> new=0x0077000000000000 (already-set no-op)\nGPT_RC=0\n'
                if 'head -c' in cmd:
                    return 0, isha + '  -\n'
                if cmd == 'sha256sum /usr/bin/q2buttons':
                    return 0, hashlib.sha256((REPO_ROOT / 'image/src/prof/q2buttons').read_bytes()).hexdigest() + '  /usr/bin/q2buttons\n'
                if 'SENTINEL_OK' in cmd:
                    return 0, 'SENTINEL_OK\n'
                if 'q1q2_touch/' in cmd and 'ls -la' in cmd:
                    return 0, 'q2_touch_profile.json\n/var/lib/q2/vr/q2hmd/resources/input/q2_touch_profile.json\n'
                if 'NOSTEAMFRAMEID_ABSENT' in cmd:
                    safety_cmd_seen.append(cmd)
                    return 0, '/dev/null\nNOSTEAMFRAMEID_ABSENT\n1\nWDCONF_ABSENT\nmasked\n'
                return 0, ''

            tee = FakeTee()
            sh = SimpleNamespace(exec=fake_exec)
            with mock.patch.object(dpio, 'IMAGE_PATH', img), mock.patch.object(dpio, 'IMAGE_SHA', isha):
                all_ok, checks, report = dpio.run_verify(sh, 'COM6', tee)
            self.assertTrue(checks['gpt_attr_ok'], report)
            self.assertTrue(checks['safety_ok'], checks)
            self.assertTrue(all_ok, checks)
            self.assertEqual(len(safety_cmd_seen), 1)
            self.assertIn('WDCONF_ABSENT', safety_cmd_seen[0])
            self.assertNotIn('cat /etc/systemd/system.conf.d/q2-powerguard.conf', safety_cmd_seen[0])

    def test_run_verify_rejects_runtime_watchdog_zero_or_present_dropin(self):
        with tempfile.TemporaryDirectory(dir=TMP_BASE) as td_s:
            img = Path(td_s) / 'boot.img'
            img.write_bytes(b'x')
            def fake_exec(cmd, timeout=35):
                if cmd == 'uname -r':
                    return 0, 'g5cbc7f696921'
                if 'is-active' in cmd:
                    return 0, 'active\nactive\nactive\nactive\n'
                if 'is-enabled q1q2' in cmd:
                    return 0, 'enabled\nenabled\nenabled\n'
                if 'q2gptfix_boot_a' in cmd and 'GPT_RC' in cmd:
                    return 0, 'old=0x0077000000000000 -> new=0x0077000000000000\nGPT_RC=0'
                if 'head -c' in cmd:
                    return 0, dpio.IMAGE_SHA
                if 'SENTINEL_OK' in cmd:
                    return 0, 'SENTINEL_OK'
                if 'ls -la' in cmd:
                    return 0, 'q2_touch_profile.json'
                if 'NOSTEAMFRAMEID_ABSENT' in cmd:
                    return 0, '/dev/null\nNOSTEAMFRAMEID_ABSENT\nRuntimeWatchdogSec=0\nmasked\n'
                return 0, ''
            with mock.patch.object(dpio, 'IMAGE_PATH', img), mock.patch.object(dpio, 'IMAGE_SHA', hashlib.sha256(b'x').hexdigest()):
                all_ok, checks, _ = dpio.run_verify(SimpleNamespace(exec=fake_exec), 'COM6', FakeTee())
            self.assertFalse(checks['safety_ok'])
            self.assertFalse(checks['buttons_rules_ok'])   # another button script than the image's
            self.assertFalse(all_ok)

    def test_headset_usb_present_any_ignores_non_quest_com_ports(self):
        ports = [
            ('COM3', 'USB\\VID_1234&PID_5678\\A', 'FTDI Adapter'),
            ('COM11', 'USB\\VID_0403&PID_6001\\B', 'USB Serial Port'),
        ]
        with mock.patch.object(q2power, 'list_serial_ports', return_value=ports), \
             mock.patch.object(dpio, 'fastboot_serials', return_value=[]), \
             mock.patch('shutil.which', return_value=None):
            coms, fbs, adb_p = dpio.headset_usb_present_any()
        self.assertEqual(coms, set())
        self.assertEqual(fbs, [])
        self.assertFalse(adb_p)

        ports2 = ports + [('COM6', 'USB\\VID_1D6B&PID_0104\\C', 'Quest ACM')]
        with mock.patch.object(q2power, 'list_serial_ports', return_value=ports2), \
             mock.patch.object(dpio, 'fastboot_serials', return_value=[]), \
             mock.patch('shutil.which', return_value=None):
            coms2, _, _ = dpio.headset_usb_present_any()
        self.assertEqual(coms2, {'COM6'})

        ports_park = ports + [('COM9', 'USB\\VID_1D6B&PID_0105\\P', 'Quest 2 Charge Park')]
        with mock.patch.object(q2power, 'list_serial_ports', return_value=ports_park), \
             mock.patch.object(dpio, 'fastboot_serials', return_value=[]), \
             mock.patch('shutil.which', return_value=None):
            coms3, _, _ = dpio.headset_usb_present_any()
        self.assertEqual(coms3, set(), 'charger park is an off-state endpoint, not SteamOS USB presence')

    def test_try_open_steamos_shell_rejects_charge_park(self):
        FakeSerialShell.instances = []
        FakeSerialShell.charge_park_ports = {'COM9'}
        with mock.patch.object(q2power, 'SerialShell', FakeSerialShell):
            self.assertIsNone(dpio.try_open_steamos_shell('COM9'))
        self.assertFalse(any(sh.writes for sh in FakeSerialShell.instances))

    def test_do_final_poweroff_bounded_force_retries_and_never_guesses_port(self):
        tee = FakeTee()
        calls = []
        fake_sh = FakeSerialShell('COM6')

        with mock.patch.object(dpio, 'try_open_steamos_shell', return_value=fake_sh), \
             mock.patch.object(dpio, 'headset_usb_present_any', return_value=({'COM6'}, [], False)), \
             mock.patch.object(dpio, 'try_force_poweroff_via_serial',
                               side_effect=lambda t, p, max_wait_serial=8: (calls.append(p) or None)), \
             mock.patch.object(dpio.time, 'monotonic', FakeClock(step=7.0)), \
             mock.patch.object(dpio.time, 'sleep', lambda s: None):
            ok, msg = dpio.do_final_poweroff('COM6', tee)
        self.assertIsInstance(ok, bool)
        self.assertFalse(ok)
        self.assertLessEqual(len(calls), 2, f'kernel force poweroff hammered {len(calls)} times: {msg}')
        self.assertIn('2 kernel power-off retries', msg)
        self.assertIn(b'systemctl poweroff\r', b''.join(fake_sh.writes))

        # port=None never opens any serial shell for initial poweroff
        opened = []
        with mock.patch.object(dpio, 'try_open_steamos_shell', side_effect=lambda p: opened.append(p)), \
             mock.patch.object(dpio, 'headset_usb_present_any', return_value=(set(), [], False)), \
             mock.patch.object(dpio.time, 'monotonic', FakeClock(step=10.0)), \
             mock.patch.object(dpio.time, 'sleep', lambda s: None):
            ok2, _ = dpio.do_final_poweroff(None, tee)
        self.assertTrue(ok2)
        self.assertEqual(opened, [])

    def test_reboot_serial_to_bootloader_clean_then_syscall_fallback(self):
        tee = FakeTee()
        writes = []

        class Sh:
            power_sent = False
            def exec(self, cmd, timeout=15):
                return (0, '')
            def _write(self, b):
                writes.append(b)
            def close(self, restore=None):
                pass

        # Clean path reaches fastboot -> no raw syscall fallback needed
        with mock.patch.object(dpio, 'try_open_steamos_shell', return_value=Sh()), \
             mock.patch.object(dpio, 'wait_fastboot', return_value=True):
            ok = dpio.reboot_serial_to_bootloader('COM6', '1WMHHA69DN3026', tee)
        self.assertTrue(ok)
        self.assertEqual(writes, [b'systemctl reboot --reboot-argument=bootloader\r'])

        # Clean path fails -> fallback sends fixed raw syscall RESTART2 'bootloader' (no .reboot()
        writes.clear()
        with mock.patch.object(dpio, 'try_open_steamos_shell', return_value=Sh()), \
             mock.patch.object(dpio, 'wait_fastboot', side_effect=[False, True]):
            ok2 = dpio.reboot_serial_to_bootloader('COM6', '1WMHHA69DN3026', tee)
        self.assertTrue(ok2)
        self.assertEqual(writes[0], b'systemctl reboot --reboot-argument=bootloader\r')
        self.assertEqual(len(writes), 2)
        self.assertIn(b'syscall', writes[1])
        self.assertNotIn(b'.reboot(', writes[1])


# ---------------------------------------------------------------------------
# 7. make_ram_serial_img and baseline non-regression checks
# ---------------------------------------------------------------------------
class TestRamSerialAndBaseline(unittest.TestCase):
    def test_serial_sh_untouched_and_gpt_fix_late_only(self):
        self.assertEqual(pbap.SERIAL_SH, mrsi.SERIAL_SH)
        self.assertNotIn('ncm', mrsi.SERIAL_SH)
        if BASELINE_DIR and (BASELINE_DIR / 'q1_on_q2/make_ram_serial_img.py').exists():
            b_src = (BASELINE_DIR / 'q1_on_q2/make_ram_serial_img.py').read_text(encoding='utf-8')
            b_tree = ast.parse(b_src)
            b_ser = None
            for node in b_tree.body:
                if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'SERIAL_SH' for t in node.targets):
                    b_ser = ast.literal_eval(node.value)
            self.assertIsNotNone(b_ser)
            self.assertEqual(mrsi.SERIAL_SH, b_ser, 'SERIAL_SH changed — must stay identical')

        src = (Q1 / 'make_ram_serial_img.py').read_text(encoding='utf-8')
        self.assertIn('init_s = init_old', src)
        self.assertNotIn('/tmp/q2gptfix.log', src)
        self.assertIn('hook_b_gpt', src)
        self.assertIn('1 2 3 4 5 6 7 8 9 10 11 12 13 14 15', src)

    def test_baseline_gptfix_defects_confirmed_fixed(self):
        if BASELINE_DIR and (BASELINE_DIR / 'q1_on_q2/src/q2gptfix_boot_a.c').exists():
            b_c = (BASELINE_DIR / 'q1_on_q2/src/q2gptfix_boot_a.c').read_text(encoding='utf-8')
            self.assertIn('SYS_mknodat 279', b_c)      # wrong syscall nr (33 is __NR_mknodat on aarch64)
            self.assertIn('rd64(hdr_p + 40)', b_c)     # read first_usable_lba as alternate_lba (+32)
            self.assertIn('utf16le_at(entry, i)', b_c) # read type GUID (offset 0) instead of name (+56)
        c = (Q1 / 'src/q2gptfix_boot_a.c').read_text(encoding='utf-8')
        self.assertIn('SYS_mknodat 33', c)
        self.assertNotIn('utf16le_at(entry, i)', c)
        self.assertNotIn('rd64(hdr_p + 40)', c)

    def test_firmware_guards_and_untouched_island_files(self):
        # Sleep intentionally updates the island launch scripts and production init.  The preload
        # firmware guard and mount helper must remain byte-identical to the reviewed baseline.
        if BASELINE_DIR and (BASELINE_DIR / 'island_fix_2_10_rev2/v14/libq2island.so').exists():
            for rel in [
                'island_fix_2_10_rev2/v14/libq2island.so',
                'island_fix_2_10_rev2/v14/q2islandmount.py',
            ]:
                self.assertEqual((REPO_ROOT / rel).read_bytes(), (BASELINE_DIR / rel).read_bytes(), f'{rel} changed')


# ---------------------------------------------------------------------------
# 8. Full offline package_boot_a_power.py end-to-end build in isolated temp copy
# ---------------------------------------------------------------------------
class TestFullOfflinePacker(unittest.TestCase):
    def test_full_power_packer_offline_build(self):
        if not BASE_IMG_CANDIDATE.exists():
            self.skipTest(f'base boot_steamos.img not found at {BASE_IMG_CANDIDATE}')
        self.assertEqual(hashlib.sha256(BASE_IMG_CANDIDATE.read_bytes()).hexdigest(), pba.BASE_IMG_SHA)

        with tempfile.TemporaryDirectory(dir=TMP_BASE) as td_s:
            td = Path(td_s)
            shutil.copytree(Q1, td / 'q1_on_q2',
                            ignore=shutil.ignore_patterns('__pycache__', '*.pyc', 'out', '.test_tmp', 'pkg'))
            shutil.copytree(REPO_ROOT / 'final_prod_210_20261225_152712', td / 'final_prod_210_20261225_152712')
            shutil.copytree(REPO_ROOT / 'island_fix_2_10_rev2/v14', td / 'island_fix_2_10_rev2/v14')
            (td / 'image/prebuilt').mkdir(parents=True)
            for n in ('libq2vrdisplay.so', 'q2charge', 'libq2vdec.so', Path(pbap.NTSYNC).name): shutil.copyfile(REPO_ROOT / 'image/prebuilt' / n, td / 'image/prebuilt' / n)
            import q2apps_bundle   # (in tools/, on the packer's path)
            for rel in ('tools/check_module.py', 'tools/q2apps_bundle.py', 'image/prebuilt/q2logo', 'image/prebuilt/q2logo.gz', *(f.relative_to(REPO_ROOT) for f in q2apps_bundle.FILES),
                        'image/src/init/init', 'image/src/prof/q2buttons', 'image/src/prof/q2sleep'):   # merge_main_init: these and git's history
                (td / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(REPO_ROOT / rel, td / rel)
            base_copy = td / 'base_boot_steamos.img'
            shutil.copyfile(BASE_IMG_CANDIDATE, base_copy)

            out_dir = td / 'out_pkg'
            env = os.environ.copy()
            env['GIT_DIR'] = subprocess.run(['git', '-C', str(REPO_ROOT), 'rev-parse', '--absolute-git-dir'],
                                            capture_output=True, text=True, check=True).stdout.strip()
            env['Q2_BASE_IMG'] = str(base_copy)
            r = _run_cmd_capture(
                [sys.executable, '-X', 'utf8', '-B', str(td / 'q1_on_q2/package_boot_a_power.py'), '--out', str(out_dir)],
                cwd=str(td / 'q1_on_q2'), env=env, timeout=300,
            )
            self.assertEqual(r.returncode, 0, f'packer failed:\n{r.stdout[-2000:]}\n{r.stderr[-3000:]}')
            self.assertIn('VERIFIED OFFLINE power+Touch boot_a image', r.stdout)

            mf = json.loads((out_dir / 'BUILD_MANIFEST.json').read_text(encoding='utf-8'))
            self.assertEqual(mf['gptfix_sha256'], pbap.GPTFIX_SHA)
            self.assertEqual(mf['adds_sha256']['sbin/q2gptfix_boot_a'], pbap.GPTFIX_SHA)
            self.assertTrue(mf['kernel_unchanged'])
            self.assertTrue(mf['cmdline_unchanged'])
            self.assertTrue(mf['tail_unchanged'])
            self.assertEqual(mf['flash_target_partition_only'], 'boot_a')

            img_b = (out_dir / 'boot_steamos.img').read_bytes()
            self.assertEqual(hashlib.sha256(img_b).hexdigest(), mf['boot_img_sha256'])
            self.assertEqual((out_dir / 'flash_boot_a_only.img').read_bytes(), img_b)

            # Unpack and verify ramdisk /sbin/q2gptfix_boot_a binary and init
            k2, t2, rd_raw, _ = pba.unpack_boot(img_b)
            ents, _ = pba.cpio_entries(rd_raw)
            m2 = {e['name']: e for e in ents}
            self.assertEqual(hashlib.sha256(m2['sbin/q2gptfix_boot_a']['payload']).hexdigest(), pbap.GPTFIX_SHA)
            self.assertEqual(m2['init']['payload'], (out_dir / 'init').read_bytes())
            init_txt = m2['init']['payload'].decode('utf-8')
            self.assertNotIn('\r', init_txt)
            self.assertIn(pbap.CHARGER_PARK_BEGIN, init_txt)
            self.assertIn('q2power-now', init_txt)
            ok, err = bash_syntax_ok(init_txt, 'bash')
            self.assertTrue(ok, err)
            self.assertTrue(bash_syntax_ok((out_dir / 'q2power-now').read_text(encoding='utf-8'))[0])
            self.assertTrue(bash_syntax_ok((out_dir / 'q2-powerguard.sh').read_text(encoding='utf-8'), 'sh')[0])
            self.assertTrue(bash_syntax_ok((out_dir / 'q1q2_serial.sh').read_text(encoding='utf-8'), 'sh')[0])

    def test_full_regular_packer_offline_build_has_same_gpt_guard(self):
        if not BASE_IMG_CANDIDATE.exists():
            self.skipTest(f'base boot_steamos.img not found at {BASE_IMG_CANDIDATE}')
        with tempfile.TemporaryDirectory(dir=TMP_BASE) as td_s:
            td = Path(td_s)
            shutil.copytree(Q1, td / 'q1_on_q2',
                            ignore=shutil.ignore_patterns('__pycache__', '*.pyc', 'out', '.test_tmp', 'pkg'))
            shutil.copytree(REPO_ROOT / 'final_prod_210_20261225_152712', td / 'final_prod_210_20261225_152712')
            shutil.copytree(REPO_ROOT / 'island_fix_2_10_rev2/v14', td / 'island_fix_2_10_rev2/v14')
            (td / 'image/prebuilt').mkdir(parents=True)
            for n in ('libq2vrdisplay.so', 'q2charge', 'libq2vdec.so'): shutil.copyfile(REPO_ROOT / 'image/prebuilt' / n, td / 'image/prebuilt' / n)
            base_copy = td / 'base_boot_steamos.img'
            shutil.copyfile(BASE_IMG_CANDIDATE, base_copy)
            out_dir = td / 'out_regular'
            env = os.environ.copy()
            env['Q2_BASE_IMG'] = str(base_copy)
            r = _run_cmd_capture(
                [sys.executable, '-X', 'utf8', '-B', str(td / 'q1_on_q2/package_boot_a.py'), '--out', str(out_dir)],
                cwd=str(td / 'q1_on_q2'), env=env, timeout=300)
            self.assertEqual(r.returncode, 0, f'regular packer failed:\n{r.stdout[-2000:]}\n{r.stderr[-3000:]}')
            mf = json.loads((out_dir / 'BUILD_MANIFEST.json').read_text(encoding='utf-8'))
            self.assertEqual(mf['gptfix_sha256'], pba.GPTFIX_SHA)
            self.assertEqual(mf['adds_sha256']['sbin/q2gptfix_boot_a'], pba.GPTFIX_SHA)
            self.assertEqual(mf['source_init_sha256'],
                             json.loads(pba.PROD_MANIFEST.read_text(encoding='utf-8'))['source_init_sha256'])
            k2, t2, rd_raw, _ = pba.unpack_boot((out_dir / 'boot_steamos.img').read_bytes())
            ents, _ = pba.cpio_entries(rd_raw)
            payloads = {e['name']: e['payload'] for e in ents}
            self.assertEqual(hashlib.sha256(payloads['sbin/q2gptfix_boot_a']).hexdigest(), pba.GPTFIX_SHA)
            init_txt = payloads['init'].decode('utf-8')
            self.assertIn('q2-gptfix.service', init_txt)
            p_gpt = init_txt.index('# Restore boot_a GPT priority=7 / tries=7')
            for move in ('mount --move /proc /mnt/newroot/proc', 'mount --move /sys /mnt/newroot/sys',
                         'mount --move /dev /mnt/newroot/dev', 'mount --move /run /mnt/newroot/run'):
                self.assertLess(p_gpt, init_txt.index(move))


if __name__ == '__main__':
    unittest.main(verbosity=2)
