#!/usr/bin/env python3
"""Checks kgsl_syncobj_merge() of a Mesa tree (patches/turnip-q2-syncmerge.py) with fake fences: every combination of up
to four waits must give a result that waits for exactly the fences asked for, with no descriptor leaked or closed twice.

    python tools/test_syncmerge.py <mesa source dir> [compiler]
"""
import os, re, subprocess, sys, tempfile

src = open(os.path.join(sys.argv[1], "src/freedreno/vulkan/tu_knl_kgsl.cc"), encoding="utf-8").read()
def part(a, b):
    i = src.index(a); return src[i:src.index(b, i)]
code = (part("enum kgsl_syncobj_state {", "static int\ntimestamp_to_fd(") + part("static int\nkgsl_syncobj_ts_to_fd(", "static uint32_t\nmin_ts(")
        + part("static int\nsync_merge_close(" if "sync_merge_close(" in src else "/* q2 (turnip-q2-syncmerge.py)", "struct vk_kgsl_syncobj\n{"))
HEAD = r"""
#include <cerrno>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <set>
#include <vector>
#define assert(x) do { if (!(x)) { printf("assert %s\n", #x); exit(1); } } while (0)
#define ASSERTED
#define UNREACHABLE(x) abort()
#define mesa_loge(...) ((void)0)
#define close fake_close
#define dup fake_dup
struct vk_object_base { int x; };
struct tu_queue { int id; };
typedef std::map<int, uint32_t> fence;              // queue (100+n: the n-th plain fence) -> timestamp
static std::map<int, fence> fds; static int next_fd = 3, fail_merge; static fence cpu;
static int mk(const fence &f) { fds[next_fd] = f; return next_fd++; }
static int fake_close(int fd) { assert(fds.erase(fd) == 1); return 0; }
static int fake_dup(int fd) { return fds.count(fd) ? mk(fds[fd]) : -1; }
static int os_dupfd_cloexec(int fd) { return fake_dup(fd); }
static void join(fence &a, const fence &b) { for (auto &x : b) if (!a.count(x.first) || a[x.first] < x.second) a[x.first] = x.second; }
static int sync_merge(const char *, int a, int b) { if (fail_merge || !fds.count(a) || !fds.count(b)) { errno = EMFILE; return -1; } fence f = fds[a]; join(f, fds[b]); return mk(f); }
static int sync_wait(int fd, int) { assert(fds.count(fd)); join(cpu, fds[fd]); return 0; }
static int timestamp_to_fd(tu_queue *q, uint32_t ts) { return mk(fence{{q->id, ts}}); }
static int kgsl_queue_wait_fence(tu_queue *q, uint32_t ts, uint64_t) { join(cpu, fence{{q->id, ts}}); return 0; }
"""
MAIN = r"""
int main()
{
   static tu_queue q[2] = { { 1 }, { 2 } }; int cases = 0;
   // kinds: 0 signalled, 1 q0@5, 2 q0@9, 3 q1@7, 4 fence A, 5 fence B, 6 unsignalled
   for (fail_merge = 0; fail_merge < 2; fail_merge++) for (int n = 0; n <= 4; n++) {
      int total = 1; for (int i = 0; i < n; i++) total *= 7;
      for (int c = 0; c < total; c++, cases++) {
         fds.clear(); cpu.clear(); fence want; bool uns = false; std::vector<kgsl_syncobj> o(n); std::vector<const kgsl_syncobj *> p(n);
         for (int i = 0, v = c; i < n; i++, v /= 7) {
            int k = v % 7; kgsl_syncobj_init(&o[i], k != 6); o[i].queue = nullptr; p[i] = &o[i];
            if (k >= 1 && k <= 3) { o[i].state = KGSL_SYNCOBJ_STATE_TS; o[i].queue = &q[k == 3]; o[i].timestamp = k == 1 ? 5 : k == 2 ? 9 : 7; join(want, fence{{o[i].queue->id, o[i].timestamp}}); }
            if (k == 4 || k == 5) { o[i].state = KGSL_SYNCOBJ_STATE_FD; o[i].fd = mk(fence{{100 + k, 1}}); join(want, fds[o[i].fd]); }
            if (k == 6) uns = true;
         }
         size_t before = fds.size(); kgsl_syncobj r = kgsl_syncobj_merge(p.data(), n);
         fence got = cpu;
         if (r.state == KGSL_SYNCOBJ_STATE_TS) join(got, fence{{r.queue->id, r.timestamp}});
         if (r.state == KGSL_SYNCOBJ_STATE_FD) { assert(fds.count(r.fd)); join(got, fds[r.fd]); }
         if (uns) assert(r.state == KGSL_SYNCOBJ_STATE_UNSIGNALED); else { assert(r.state != KGSL_SYNCOBJ_STATE_UNSIGNALED); assert(got == want); }
         kgsl_syncobj_destroy(&r); assert(fds.size() == before);
      }
   }
   printf("kgsl_syncobj_merge: %d cases OK\n", cases); return 0;
}
"""
with tempfile.TemporaryDirectory() as d:
    f, exe = os.path.join(d, "t.cpp"), os.path.join(d, "t.exe")
    open(f, "w", encoding="utf-8").write(HEAD + code + MAIN)
    subprocess.run([sys.argv[2] if len(sys.argv) > 2 else "g++", "-std=c++20", "-O1", "-w", "-o", exe, f], check=True)
    sys.exit(subprocess.run([exe]).returncode)
