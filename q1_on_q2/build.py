#!/usr/bin/env python3
"""Cross-build island bionic helpers (q2track_ossdk, q2mbbroker, q2islandhost), freestanding glibc
driver_q2hmd.so, and the static aarch64 q2gptfix_boot_a helper on Windows with clang + lld.
Run via: python -X utf8 -B build.py [all|track|driver|gptfix]
"""
import os
import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
ROOT = BASE.parent
SRC = BASE / 'src'
OUT = BASE / 'build'
OUT.mkdir(exist_ok=True)

Q2_IMAGE = Path(os.environ.get('Q2_IMAGE_DIR', '')) if os.environ.get('Q2_IMAGE_DIR') else (ROOT / 'src_20261225_121144/quest2-steamos-main/image')
if not (Q2_IMAGE / 'src/hmd').is_dir() and (ROOT / 'image/src/hmd').is_dir():
    Q2_IMAGE = ROOT / 'image'


def run(args):
    print('+', ' '.join(str(a) for a in args), flush=True)
    r = subprocess.run([str(a) for a in args], capture_output=True, text=True)
    if r.stdout.strip():
        print(r.stdout.rstrip())
    if r.stderr.strip():
        print(r.stderr.rstrip())
    if r.returncode != 0:
        raise SystemExit(f'command failed ({r.returncode})')


def resource_inc():
    r = subprocess.run(['clang', '-print-resource-dir'], capture_output=True, text=True, check=True)
    return str(Path(r.stdout.strip()) / 'include')


BIONIC_LIBC_SYMS = [
    'vsnprintf', 'write', 'open', 'close', 'read', 'ftruncate', 'mmap', 'munmap', 'rename', 'unlink',
    'mkdir', 'fchmod', 'getpid', 'usleep', 'clock_gettime', 'clock_nanosleep', 'sched_setscheduler',
    'signal', 'getenv', 'exit', 'memcpy', 'memset', 'strlen', 'strcmp', 'strncmp', '__libc_init', 'abort',
    # q2islandhost (v14 host.c) and q2mbbroker additions
    'dprintf', 'socketpair', 'recv', 'pause',
    'syscall',   # q2mbroker
]
BIONIC_LIBDL_SYMS = ['dlopen', 'dlsym', 'dlerror', 'android_dlopen_ext', '__loader_android_get_exported_namespace']


def build_bionic_c(src_file, out_name, libc_so, libdl_so):
    out = OUT / out_name
    run([
        'clang', '--target=aarch64-linux-gnu', '-std=gnu11', '-O2', '-Wall', '-Wextra',
        '-Wno-unused-parameter', '-nostdinc', '-isystem', resource_inc(),
        '-I', str(SRC),
        '-fPIE', '-pie', '-mno-outline-atomics', '-nostdlib', '-nostartfiles', '-ffreestanding',
        '-fno-stack-protector', '-fno-builtin', '-fno-math-errno', '-U_FORTIFY_SOURCE',
        '-fuse-ld=lld', '-Wl,--dynamic-linker=/system/bin/linker64',
        '-Wl,-z,now', '-Wl,-z,max-page-size=4096', '-Wl,--hash-style=both',
        '-Wl,--no-undefined', '-Wl,--allow-shlib-undefined',
        '-o', out, SRC / src_file, libc_so, libdl_so,
    ])
    verify_bionic(out, ['libc.so', 'libdl.so'])
    print('BUILT OK:', out, out.stat().st_size, 'bytes')


def build_track():
    stub_c = OUT / 'bionic_libc_stub.c'
    stub_dl = OUT / 'bionic_libdl_stub.c'
    stub_c.write_text('\n'.join(f'void {s}(void) {{}}' for s in BIONIC_LIBC_SYMS) + '\n', newline='\n')
    stub_dl.write_text('\n'.join(f'void {s}(void) {{}}' for s in BIONIC_LIBDL_SYMS) + '\n', newline='\n')
    libc_so = OUT / 'stub_bionic_libc.so'
    libdl_so = OUT / 'stub_bionic_libdl.so'
    run(['clang', '--target=aarch64-linux-gnu', '-shared', '-nostdlib', '-fuse-ld=lld', '-fno-stack-protector',
         '-fno-builtin', '-Wl,-soname,libc.so', '-o', libc_so, stub_c])
    run(['clang', '--target=aarch64-linux-gnu', '-shared', '-nostdlib', '-fuse-ld=lld', '-fno-stack-protector',
         '-fno-builtin', '-Wl,-soname,libdl.so', '-o', libdl_so, stub_dl])

    build_bionic_c('q2track_ossdk.c', 'q2track_ossdk', libc_so, libdl_so)
    build_bionic_c('q2mbbroker.c', 'q2mbbroker', libc_so, libdl_so)
    build_bionic_c('q2mbroker.c', 'q2mbroker', libc_so, libdl_so)
    build_bionic_c('q2islandhost.c', 'q2islandhost', libc_so, libdl_so)


def verify_bionic(path, expected_needed):
    from elftools.elf.elffile import ELFFile
    with open(path, 'rb') as f:
        e = ELFFile(f)
        assert e['e_machine'] == 'EM_AARCH64', e['e_machine']
        assert e['e_type'] == 'ET_DYN', e['e_type']
        interp = None
        needed = []
        for seg in e.iter_segments():
            if seg['p_type'] == 'PT_INTERP':
                interp = seg.get_interp_name()
        dyn = e.get_section_by_name('.dynamic')
        for t in dyn.iter_tags():
            if t.entry.d_tag == 'DT_NEEDED':
                needed.append(t.needed)
        print('  ELF check: PT_INTERP =', interp, 'DT_NEEDED =', needed)
        assert interp == '/system/bin/linker64', interp
        assert set(needed) <= set(expected_needed), needed
        ds = e.get_section_by_name('.dynsym')
        undef = [s.name for s in ds.iter_symbols() if s.name and s['st_shndx'] == 'SHN_UNDEF']
        print('  undefined dynamic syms (resolved from bionic libc/libdl):', undef)
        for bad in ('__libc_start_main', 'stderr', 'stdout', 'stdin'):
            assert bad not in undef, f'unexpected symbol {bad}'


DRIVER_LIBC_SYMS = sorted(set([
    'strlen', 'strstr', 'strncmp', 'memcmp', 'memcpy', 'memmove', 'memset', 'strcmp', 'vsnprintf', 'snprintf',
    'getenv', 'open', 'close', 'mmap', 'munmap', 'ftruncate', 'nanosleep', 'clock_gettime',
    'pthread_create', 'read', 'write', 'malloc', 'free', 'dladdr', 'usleep', 'getpid', 'fstat', 'rename',
    '__cxa_atexit', '__cxa_finalize',
]))


def build_driver():
    libcstub = OUT / 'libcstub_q2.c'
    src = '\n'.join(f'void {s}(void) {{}}' for s in DRIVER_LIBC_SYMS) + '\n'
    libcstub.write_text(src, newline='\n')
    libcso = OUT / 'libc.so.6'
    run(['clang', '--target=aarch64-linux-gnu', '-shared', '-nostdlib', '-fuse-ld=lld', '-fno-builtin',
         '-Wl,-soname,libc.so.6', '-o', libcso, libcstub])

    q2hmd = Q2_IMAGE / 'src/hmd'
    out = OUT / 'driver_q2hmd.so'
    expmap = BASE / 'exports.map'
    expmap.write_text('{ global: HmdDriverFactory; local: *; };\n', newline='\n')
    run([
        'clang++', '--target=aarch64-linux-gnu', '-O2', '-Wall', '-Wextra',
        '-Wno-unused-parameter', '-Wno-missing-field-initializers',
        '-fPIC', '-shared', '-nostdlib', '-ffreestanding',
        '-fno-exceptions', '-fno-rtti', '-fno-threadsafe-statics', '-fno-math-errno', '-fno-stack-protector',
        '-fno-use-cxa-atexit', '-fno-builtin',
        '-fvisibility=hidden', '-std=c++17',
        '-isystem', str(q2hmd / 'stub'), '-I', str(q2hmd), '-I', str(SRC),
        '-fuse-ld=lld', '-Wl,--version-script=' + str(expmap), '-Wl,--no-undefined',
        '-Wl,-soname,driver_q2hmd.so', '-Wl,-z,max-page-size=4096', '-Wl,-z,now',
        '-o', out, SRC / 'driver_q2hmd_q1.cpp', libcso,
    ])
    from elftools.elf.elffile import ELFFile
    with open(out, 'rb') as f:
        e = ELFFile(f)
        assert e['e_machine'] == 'EM_AARCH64'
        dyn = e.get_section_by_name('.dynamic')
        needed = [t.needed for t in dyn.iter_tags() if t.entry.d_tag == 'DT_NEEDED']
        ds = e.get_section_by_name('.dynsym')
        exp = [s.name for s in ds.iter_symbols() if s['st_shndx'] != 'SHN_UNDEF' and s.name]
        undef = [s.name for s in ds.iter_symbols() if s['st_shndx'] == 'SHN_UNDEF' and s.name]
        print('  driver DT_NEEDED:', needed)
        print('  driver exported syms:', exp)
        print('  driver undefined syms count:', len(undef), undef)
        assert needed == ['libc.so.6'], needed
        assert exp == ['HmdDriverFactory'], exp
        assert set(undef) <= set(DRIVER_LIBC_SYMS), set(undef) - set(DRIVER_LIBC_SYMS)
    print('BUILT DRIVER OK:', out, out.stat().st_size, 'bytes')


GPTFIX_FLAGS = [
    '--target=aarch64-linux-gnu', '-O2', '-nostdlib', '-static', '-ffreestanding',
    '-fno-stack-protector', '-fno-builtin', '-fuse-ld=lld',
]


def build_gptfix(out_path=None):
    """Deterministically cross-build static freestanding aarch64 q2gptfix_boot_a and verify ELF headers."""
    import hashlib
    from elftools.elf.elffile import ELFFile

    out = Path(out_path) if out_path is not None else (OUT / 'q2gptfix_boot_a')
    out.parent.mkdir(parents=True, exist_ok=True)
    run(['clang'] + GPTFIX_FLAGS + [SRC / 'q2gptfix_boot_a.c', '-o', out])
    with open(out, 'rb') as f:
        e = ELFFile(f)
        assert e['e_machine'] == 'EM_AARCH64', e['e_machine']
        assert e['e_type'] == 'ET_EXEC', e['e_type']
        assert not any(seg['p_type'] == 'PT_INTERP' for seg in e.iter_segments()), 'unexpected PT_INTERP'
        dyn = e.get_section_by_name('.dynamic')
        needed = [t.needed for t in dyn.iter_tags() if t.entry.d_tag == 'DT_NEEDED'] if dyn is not None else []
        assert needed == [], f'unexpected DT_NEEDED: {needed}'
    b = out.read_bytes()
    print('BUILT GPTFIX OK:', out, len(b), 'bytes sha256=' + hashlib.sha256(b).hexdigest())
    return out


if __name__ == '__main__':
    what = sys.argv[1] if len(sys.argv) > 1 else 'all'
    if what in ('all', 'track'):
        build_track()
    if what in ('all', 'driver'):
        build_driver()
    if what in ('all', 'gptfix'):
        build_gptfix()
