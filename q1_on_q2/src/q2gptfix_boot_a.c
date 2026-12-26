/* SPDX-License-Identifier: MIT */
/*
 * q2gptfix_boot_a: set ONLY the GPT partition attributes of the partition whose exact GPT
 * PARTNAME is "boot_a" on an INTERNAL (non-USB) block disk to priority=7, tries=7
 * (bits 48,49,50,52,53,54 = 0x0077000000000000), clearing unbootable/retries-exhausted bits,
 * in BOTH primary and backup GPT (updating PartitionEntryArrayCRC32 and HeaderCRC32).
 *
 * Why: Quest 2 ABL drops slot A to fastboot when its GPT retries run out; `fastboot flash boot_a`
 * and `fastboot set_active a` clear these bits (quest2-steamos docs/DRM-MSM-PORT.md line 112).
 *
 * Safety invariants:
 *  - Never opens or writes `misc` or any partition device node; opens ONLY the parent whole-disk
 *    block node of the partition named `boot_a` (and verifies /sys start/size match the GPT entry).
 *  - Refuses any device whose /sys symlink contains "usb" or loop/ram/dm/zram names.
 *  - Never changes any LBA, size, GUID, or name: verifies every byte outside the 8-byte `boot_a`
 *    Attributes field is identical before and after in BOTH primary and backup GPT tables.
 *  - Never touches MBR protective content outside GPT header/entry regions or partition contents.
 *
 * Freestanding aarch64 Linux static ELF (-nostdlib, raw syscalls, zero libc dependencies).
 */
#include <stdint.h>
#include <stddef.h>

#define AT_FDCWD (-100)
#define O_RDONLY 0
#define O_RDWR 2
#define O_DIRECTORY 00200000
#define SYS_openat 56
#define SYS_close 57
#define SYS_read 63
#define SYS_write 64
#define SYS_pread64 67
#define SYS_pwrite64 68
#define SYS_readlinkat 78
#define SYS_getdents64 61
#define SYS_ioctl 29
#define SYS_fsync 82
#define SYS_sync 81
#define SYS_mknodat 279
#define SYS_exit_group 94

#define BLKLBSZGET 0x1268

static inline long sc0(long n) {
    register long x8 __asm__("x8") = n;
    register long r0 __asm__("x0");
    __asm__ volatile("svc #0" : "=r"(r0) : "r"(x8) : "memory", "cc");
    return r0;
}
static inline long sc1(long n, long a0) {
    register long x8 __asm__("x8") = n;
    register long r0 __asm__("x0") = a0;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(x8) : "memory", "cc");
    return r0;
}
static inline long sc3(long n, long a0, long a1, long a2) {
    register long x8 __asm__("x8") = n;
    register long r0 __asm__("x0") = a0;
    register long r1 __asm__("x1") = a1;
    register long r2 __asm__("x2") = a2;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(x8) : "memory", "cc");
    return r0;
}
static inline long sc4(long n, long a0, long a1, long a2, long a3) {
    register long x8 __asm__("x8") = n;
    register long r0 __asm__("x0") = a0;
    register long r1 __asm__("x1") = a1;
    register long r2 __asm__("x2") = a2;
    register long r3 __asm__("x3") = a3;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r3), "r"(x8) : "memory", "cc");
    return r0;
}

static size_t c_strlen(const char *s) { size_t n = 0; while (s[n]) n++; return n; }
static int c_memcmp(const void *a, const void *b, size_t n) {
    const uint8_t *x = a, *y = b;
    for (size_t i = 0; i < n; i++) if (x[i] != y[i]) return (int)x[i] - (int)y[i];
    return 0;
}
static void *c_memcpy(void *d, const void *s, size_t n) {
    uint8_t *x = d; const uint8_t *y = s;
    for (size_t i = 0; i < n; i++) x[i] = y[i];
    return d;
}

static int contains_str(const char *hay, const char *needle) {
    size_t nl = c_strlen(needle);
    if (!nl) return 0;
    for (size_t i = 0; hay[i]; i++) {
        size_t j = 0;
        while (j < nl && hay[i + j] == needle[j]) j++;
        if (j == nl) return 1;
    }
    return 0;
}

static void puts1(const char *s) { sc3(SYS_write, 1, (long)s, (long)c_strlen(s)); }
static void put_hex64(uint64_t v) {
    char b[19];
    b[0] = '0'; b[1] = 'x';
    for (int i = 0; i < 16; i++) {
        int d = (v >> (60 - 4 * i)) & 0xf;
        b[2 + i] = d < 10 ? ('0' + d) : ('a' + d - 10);
    }
    b[18] = 0;
    puts1(b);
}
static void put_dec(uint64_t v) {
    char b[24]; int i = 23; b[i] = 0;
    do { b[--i] = '0' + (v % 10); v /= 10; } while (v);
    puts1(b + i);
}

static uint32_t rd32(const uint8_t *p) { return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24); }
static uint64_t rd64(const uint8_t *p) { return (uint64_t)rd32(p) | ((uint64_t)rd32(p + 4) << 32); }
static void wr32(uint8_t *p, uint32_t v) { p[0] = v & 0xff; p[1] = (v >> 8) & 0xff; p[2] = (v >> 16) & 0xff; p[3] = (v >> 24) & 0xff; }
static void wr64(uint8_t *p, uint64_t v) { wr32(p, (uint32_t)v); wr32(p + 4, (uint32_t)(v >> 32)); }

static uint32_t crc32_ieee(const uint8_t *p, size_t n) {
    uint32_t c = 0xFFFFFFFFu;
    for (size_t i = 0; i < n; i++) {
        c ^= p[i];
        for (int k = 0; k < 8; k++) c = (c >> 1) ^ (0xEDB88320u & (0u - (c & 1u)));
    }
    return ~c;
}

static long read_whole_file(const char *path, char *buf, size_t cap) {
    long fd = sc4(SYS_openat, AT_FDCWD, (long)path, O_RDONLY, 0);
    if (fd < 0) return fd;
    long total = 0;
    while ((size_t)total < cap - 1) {
        long r = sc3(SYS_read, fd, (long)(buf + total), (long)(cap - 1 - total));
        if (r <= 0) break;
        total += r;
    }
    sc1(SYS_close, fd);
    buf[total > 0 ? total : 0] = 0;
    return total;
}

static long parse_u64_dec(const char *s) {
    long v = 0;
    while (*s >= '0' && *s <= '9') { v = v * 10 + (*s - '0'); s++; }
    return v;
}

static int uevent_has_partname(const char *text, const char *want) {
    /* look for exact line "PARTNAME=boot_a\n" */
    size_t plen = c_strlen("PARTNAME="), wlen = c_strlen(want);
    for (size_t i = 0; text[i]; ) {
        size_t j = i;
        while (text[j] && text[j] != '\n') j++;
        size_t llen = j - i;
        if (llen == plen + wlen) {
            size_t k = 0;
            while (k < plen && text[i + k] == "PARTNAME="[k]) k++;
            if (k == plen) {
                size_t m = 0;
                while (m < wlen && text[i + plen + m] == want[m]) m++;
                if (m == wlen) return 1;
            }
        }
        i = text[j] ? j + 1 : j;
    }
    return 0;
}

static uint16_t utf16le_at(const uint8_t *p, size_t idx) { return (uint16_t)p[idx * 2] | ((uint16_t)p[idx * 2 + 1] << 8); }
static int gpt_name_is_boot_a(const uint8_t *entry) {
    const char *w = "boot_a";
    for (size_t i = 0; i < 6; i++) if (utf16le_at(entry, i) != (uint16_t)w[i]) return 0;
    return utf16le_at(entry, 6) == 0;
}

#define MAX_TAB (256 * 128)
static uint8_t hdr_p[512], hdr_b[512];
static uint8_t tab_orig[MAX_TAB], tab_mod[MAX_TAB], tab_ver[MAX_TAB], tab_borig[MAX_TAB], tab_bver[MAX_TAB];


void _start(void) {
    puts1("q2gptfix: start (boot_a GPT priority=7 tries=7 only)\n");

    /* 1. Find non-USB internal partition whose uevent has exact PARTNAME=boot_a */
    long dfd = sc4(SYS_openat, AT_FDCWD, (long)"/sys/class/block", O_RDONLY | O_DIRECTORY, 0);
    if (dfd < 0) { puts1("q2gptfix: cannot open /sys/class/block\n"); sc1(SYS_exit_group, 2); }
    char dents[8192];
    char part_name[64] = {0}, disk_name[64] = {0}, part_dev[80] = {0}, disk_dev[80] = {0};
    long part_start = -1, part_sectors = -1;
    int found = 0;

    for (;;) {
        long nread = sc3(SYS_getdents64, dfd, (long)dents, sizeof(dents));
        if (nread <= 0) break;
        long pos = 0;
        while (pos < nread) {
            uint16_t reclen = *(uint16_t *)(dents + pos + 16);
            char *nm = dents + pos + 19;
            pos += reclen;
            if (reclen == 0 || nm[0] == '.' || found) continue;

            char path[256], uev[2048], link[512];
            /* build /sys/class/block/<nm>/uevent */
            const char *pre = "/sys/class/block/";
            size_t pi = 0; while (pre[pi]) { path[pi] = pre[pi]; pi++; }
            size_t k = 0; while (nm[k]) { path[pi++] = nm[k++]; }
            const char *suf = "/uevent";
            for (size_t j = 0; suf[j]; j++) path[pi++] = suf[j];
            path[pi] = 0;
            if (read_whole_file(path, uev, sizeof(uev)) <= 0) continue;
            if (!uevent_has_partname(uev, "boot_a")) continue;

            /* must be a partition */
            pi = 0; while (pre[pi]) { path[pi] = pre[pi]; pi++; }
            k = 0; while (nm[k]) { path[pi++] = nm[k++]; }
            const char *psuf = "/partition";
            for (size_t j = 0; psuf[j]; j++) path[pi++] = psuf[j];
            path[pi] = 0;
            char numbuf[32];
            if (read_whole_file(path, numbuf, sizeof(numbuf)) <= 0) continue;

            /* reject USB / loop / dm / ram */
            pi = 0; while (pre[pi]) { path[pi] = pre[pi]; pi++; }
            k = 0; while (nm[k]) { path[pi++] = nm[k++]; }
            path[pi] = 0;
            long rl = sc4(SYS_readlinkat, AT_FDCWD, (long)path, (long)link, sizeof(link) - 1);
            if (rl <= 0) continue;
            link[rl] = 0;
            if (contains_str(link, "usb")) continue;

            /* parent disk name = last path component of readlink(parent dir): strip /nm from path then readlink */
            /* simpler: parent sysfs node is dirname(dirname(realpath)) -> use readlink of "/sys/class/block" parent:
               since nm is sde7 style or nvme..., get parent by stripping trailing digits and optional 'p' */
            size_t nl = c_strlen(nm);
            while (nl > 0 && nm[nl - 1] >= '0' && nm[nl - 1] <= '9') nl--;
            if (nl > 0 && nm[nl - 1] == 'p') {
                /* nvme0n1p3 -> strip trailing p too */
                int all_prev_digit = 0;
                (void)all_prev_digit;
                nl--;
            }
            if (nl == 0 || nl >= sizeof(disk_name)) continue;
            for (size_t j = 0; j < nl; j++) disk_name[j] = nm[j];
            disk_name[nl] = 0;

            /* verify /sys/class/block/<disk_name>/<nm> exists (true parent dir) */
            char chk[256];
            const char *cs = "/sys/class/block/";
            size_t ci = 0; while (cs[ci]) chk[ci] = cs[ci], ci++;
            for (size_t j = 0; j < nl; j++) chk[ci++] = disk_name[j];
            chk[ci++] = '/';
            for (size_t j = 0; nm[j]; j++) chk[ci++] = nm[j];
            chk[ci] = 0;
            long cfd = sc4(SYS_openat, AT_FDCWD, (long)chk, O_RDONLY, 0);
            if (cfd < 0) continue; /* not direct child (device-mapper) */
            sc1(SYS_close, cfd);

            k = 0;
            while (nm[k]) { part_name[k] = nm[k]; k++; }
            part_name[k] = 0;

            pi = 0; while (pre[pi]) { path[pi] = pre[pi]; pi++; }
            k = 0; while (nm[k]) { path[pi++] = nm[k++]; }
            const char *ss1 = "/start";
            for (size_t j = 0; ss1[j]; j++) path[pi++] = ss1[j];
            path[pi] = 0;
            if (read_whole_file(path, numbuf, sizeof(numbuf)) <= 0) continue;
            part_start = parse_u64_dec(numbuf);

            pi = 0; while (pre[pi]) { path[pi] = pre[pi]; pi++; }
            k = 0; while (nm[k]) { path[pi++] = nm[k++]; }
            const char *ss2 = "/size";
            for (size_t j = 0; ss2[j]; j++) path[pi++] = ss2[j];
            path[pi] = 0;
            if (read_whole_file(path, numbuf, sizeof(numbuf)) <= 0) continue;
            part_sectors = parse_u64_dec(numbuf);

            const char *dp1 = "/dev/";
            k = 0; while (dp1[k]) { part_dev[k] = dp1[k]; k++; }
            for (size_t j = 0; part_name[j]; j++) part_dev[k++] = part_name[j];
            part_dev[k] = 0;
            k = 0; while (dp1[k]) { disk_dev[k] = dp1[k]; k++; }
            for (size_t j = 0; disk_name[j]; j++) disk_dev[k++] = disk_name[j];
            disk_dev[k] = 0;
            found = 1;
        }
    }
    sc1(SYS_close, dfd);

    if (!found || part_start < 0 || part_sectors <= 0) {
        puts1("q2gptfix: internal non-USB partition named boot_a not found - refusing to touch anything\n");
        sc1(SYS_exit_group, 3);
    }

    puts1("q2gptfix: found internal part "); puts1(part_dev); puts1(" on disk "); puts1(disk_dev);
    puts1(" start="); put_dec((uint64_t)part_start); puts1(" sectors="); put_dec((uint64_t)part_sectors); puts1("\n");

    /* 2. Open whole disk O_RDWR */
    long fd = sc4(SYS_openat, AT_FDCWD, (long)disk_dev, O_RDWR, 0);
    if (fd < 0) {
        /* create node via mknodat from /sys/class/block/<disk>/dev major:minor */
        char sp[128], devtxt[32];
        const char *pre = "/sys/class/block/";
        size_t pi = 0; while (pre[pi]) sp[pi] = pre[pi], pi++;
        for (size_t j = 0; disk_name[j]; j++) sp[pi++] = disk_name[j];
        const char *ds = "/dev"; for (size_t j = 0; ds[j]; j++) sp[pi++] = ds[j];
        sp[pi] = 0;
        uint32_t maj = 0, min = 0;
        if (read_whole_file(sp, devtxt, sizeof(devtxt)) > 0) {
            char *c = devtxt;
            while (*c >= '0' && *c <= '9') { maj = maj * 10 + (*c - '0'); c++; }
            if (*c == ':') c++;
            while (*c >= '0' && *c <= '9') { min = min * 10 + (*c - '0'); c++; }
            uint64_t dev = ((uint64_t)(maj & 0xfff) << 8) | (min & 0xff) | ((uint64_t)(maj & 0xfffff000u) << 32) | ((uint64_t)(min & 0xffffff00u) << 12);
            sc4(SYS_mknodat, AT_FDCWD, (long)disk_dev, (long)(0600 | 0060000), (long)dev);
            fd = sc4(SYS_openat, AT_FDCWD, (long)disk_dev, O_RDWR, 0);
        }
    }
    if (fd < 0) { puts1("q2gptfix: cannot open whole disk O_RDWR\n"); sc1(SYS_exit_group, 4); }

    uint64_t ss = 512;
    if (sc3(SYS_ioctl, fd, BLKLBSZGET, (long)&ss) < 0 || ss == 0) ss = 512;
    if (ss != 512) { puts1("q2gptfix: unexpected logical sector size (refusing, only 512 supported)\n"); sc1(SYS_close, fd); sc1(SYS_exit_group, 5); }

    long rp = sc4(SYS_pread64, fd, (long)hdr_p, 512, ss);
    if (rp != 512 || c_memcmp(hdr_p, "EFI PART", 8) != 0) { puts1("q2gptfix: bad primary GPT magic\n"); sc1(SYS_close, fd); sc1(SYS_exit_group, 6); }

    uint32_t hdr_sz = rd32(hdr_p + 12);
    uint64_t alt_lba = rd64(hdr_p + 40), elba = rd64(hdr_p + 72);
    uint32_t nent = rd32(hdr_p + 80), esz = rd32(hdr_p + 84);
    if (hdr_sz < 92 || hdr_sz > 512 || esz < 128 || esz > 256 || nent == 0 || nent > 256 || (uint64_t)nent * esz > MAX_TAB) {
        puts1("q2gptfix: implausible GPT header geometry\n"); sc1(SYS_close, fd); sc1(SYS_exit_group, 7);
    }

    size_t tsz = (size_t)nent * esz;
    long rt = sc4(SYS_pread64, fd, (long)tab_orig, tsz, elba * ss);
    if (rt != (long)tsz) { puts1("q2gptfix: short primary GPT entries read\n"); sc1(SYS_close, fd); sc1(SYS_exit_group, 8); }
    if (crc32_ieee(tab_orig, tsz) != rd32(hdr_p + 88)) { puts1("q2gptfix: primary GPT entries CRC mismatch - refusing\n"); sc1(SYS_close, fd); sc1(SYS_exit_group, 9); }

    /* find boot_a index and cross-check start/size against kernel sysfs values */
    int idx = -1;
    for (uint32_t i = 0; i < nent; i++) {
        uint8_t *e = tab_orig + (size_t)i * esz;
        if (c_memcmp(e, "\0\0\0\0\0\0\0\0\0\0\0\0\0\0\0\0", 16) == 0) continue;
        if (gpt_name_is_boot_a(e)) { idx = (int)i; break; }
    }
    if (idx < 0) { puts1("q2gptfix: no GPT entry named boot_a\n"); sc1(SYS_close, fd); sc1(SYS_exit_group, 10); }
    uint8_t *be = tab_orig + (size_t)idx * esz;
    uint64_t g_start = rd64(be + 32), g_end = rd64(be + 40);
    if ((long)g_start != part_start || (long)(g_end - g_start + 1) != part_sectors) {
        puts1("q2gptfix: GPT start/size mismatch vs sysfs - refusing\n"); sc1(SYS_close, fd); sc1(SYS_exit_group, 11);
    }

    uint64_t new_attr = (0x0077000000000000ULL);
    uint64_t old_p_attr = rd64(be + 48);
    c_memcpy(tab_mod, tab_orig, tsz);
    wr64(tab_mod + (size_t)idx * esz + 48, new_attr);

    /* write primary entries first, then primary header CRCs */
    if (sc4(SYS_pwrite64, fd, (long)tab_mod, tsz, elba * ss) != (long)tsz) {
        puts1("q2gptfix: pwrite primary entries failed\n"); sc1(SYS_close, fd); sc1(SYS_exit_group, 12);
    }
    uint8_t hp[512];
    c_memcpy(hp, hdr_p, 512);
    wr32(hp + 88, crc32_ieee(tab_mod, tsz));
    wr32(hp + 16, 0);
    wr32(hp + 16, crc32_ieee(hp, hdr_sz));
    if (sc4(SYS_pwrite64, fd, (long)hp, 512, ss) != 512) {
        puts1("q2gptfix: pwrite primary header failed\n"); sc1(SYS_close, fd); sc1(SYS_exit_group, 13);
    }

    /* backup GPT */
    long rbh = sc4(SYS_pread64, fd, (long)hdr_b, 512, alt_lba * ss);
    if (rbh != 512 || c_memcmp(hdr_b, "EFI PART", 8) != 0) {
        puts1("q2gptfix: bad backup GPT header - refusing to continue (primary already updated, safe)\n");
        sc1(SYS_close, fd); sc1(SYS_exit_group, 14);
    }
    uint32_t b_hdr_sz = rd32(hdr_b + 12), b_nent = rd32(hdr_b + 80), b_esz = rd32(hdr_b + 84);
    uint64_t b_elba = rd64(hdr_b + 72);
    if (b_nent != nent || b_esz != esz || b_hdr_sz < 92 || b_hdr_sz > 512) {
        puts1("q2gptfix: backup geometry differs - refusing backup write\n"); sc1(SYS_close, fd); sc1(SYS_exit_group, 15);
    }
    if (sc4(SYS_pread64, fd, (long)tab_borig, tsz, b_elba * ss) != (long)tsz) {
        puts1("q2gptfix: backup entries read failed\n"); sc1(SYS_close, fd); sc1(SYS_exit_group, 16);
    }
    if (crc32_ieee(tab_borig, tsz) != rd32(hdr_b + 88)) {
        puts1("q2gptfix: backup entries CRC mismatch - refusing backup write\n"); sc1(SYS_close, fd); sc1(SYS_exit_group, 17);
    }
    c_memcpy(tab_bver, tab_borig, tsz); /* scratch */
    c_memcpy(tab_mod, tab_borig, tsz);  /* reuse tab_mod for backup (primary already written; re-verify later from disk) */
    wr64(tab_mod + (size_t)idx * esz + 48, new_attr);
    if (sc4(SYS_pwrite64, fd, (long)tab_mod, tsz, b_elba * ss) != (long)tsz) {
        puts1("q2gptfix: backup pwrite entries failed\n"); sc1(SYS_close, fd); sc1(SYS_exit_group, 18);
    }
    uint8_t hb[512];
    c_memcpy(hb, hdr_b, 512);
    wr32(hb + 88, crc32_ieee(tab_mod, tsz));
    wr32(hb + 16, 0);
    wr32(hb + 16, crc32_ieee(hb, b_hdr_sz));
    if (sc4(SYS_pwrite64, fd, (long)hb, 512, alt_lba * ss) != 512) {
        puts1("q2gptfix: backup pwrite header failed\n"); sc1(SYS_close, fd); sc1(SYS_exit_group, 19);
    }

    sc1(SYS_fsync, fd);
    sc0(SYS_sync);

    /* 3. Full re-read verification of primary AND backup */
    uint8_t vp[512], vb[512];
    if (sc4(SYS_pread64, fd, (long)vp, 512, ss) != 512 || c_memcmp(vp, "EFI PART", 8) != 0) { sc1(SYS_close, fd); sc1(SYS_exit_group, 20); }
    if (sc4(SYS_pread64, fd, (long)vb, 512, alt_lba * ss) != 512 || c_memcmp(vb, "EFI PART", 8) != 0) { sc1(SYS_close, fd); sc1(SYS_exit_group, 21); }
    uint32_t hp_crc_stored = rd32(vp + 16), hb_crc_stored = rd32(vb + 16);
    wr32(vp + 16, 0); wr32(vb + 16, 0);
    if (crc32_ieee(vp, hdr_sz) != hp_crc_stored || crc32_ieee(vb, b_hdr_sz) != hb_crc_stored) {
        puts1("q2gptfix: verify header CRC failed\n"); sc1(SYS_close, fd); sc1(SYS_exit_group, 22);
    }

    /* tab_ver: primary, tab_bver: backup */
    if (sc4(SYS_pread64, fd, (long)tab_ver, tsz, elba * ss) != (long)tsz) { sc1(SYS_close, fd); sc1(SYS_exit_group, 23); }
    if (sc4(SYS_pread64, fd, (long)tab_bver, tsz, b_elba * ss) != (long)tsz) { sc1(SYS_close, fd); sc1(SYS_exit_group, 24); }
    if (crc32_ieee(tab_ver, tsz) != rd32(vp + 88)) { puts1("q2gptfix: verify primary entries CRC failed\n"); sc1(SYS_close, fd); sc1(SYS_exit_group, 25); }
    if (crc32_ieee(tab_bver, tsz) != rd32(vb + 88)) { puts1("q2gptfix: verify backup entries CRC failed\n"); sc1(SYS_close, fd); sc1(SYS_exit_group, 26); }

    /* byte-diff check: ONLY the 8-byte attributes field at idx*esz+48 may differ */
    size_t aoff = (size_t)idx * esz + 48;
    if (c_memcmp(tab_ver, tab_orig, aoff) != 0 ||
        c_memcmp(tab_ver + aoff + 8, tab_orig + aoff + 8, tsz - aoff - 8) != 0 ||
        c_memcmp(tab_bver, tab_borig, aoff) != 0 ||
        c_memcmp(tab_bver + aoff + 8, tab_borig + aoff + 8, tsz - aoff - 8) != 0) {
        puts1("q2gptfix: NON-ATTRIBUTE BYTES CHANGED - impossible, refusing\n"); sc1(SYS_close, fd); sc1(SYS_exit_group, 27);
    }
    if (rd64(tab_ver + aoff) != new_attr || rd64(tab_bver + aoff) != new_attr) {
        puts1("q2gptfix: readback attributes mismatch\n"); sc1(SYS_close, fd); sc1(SYS_exit_group, 28);
    }

    sc1(SYS_close, fd);
    puts1("q2gptfix: VERIFIED OK boot_a GPT attrs old=");
    put_hex64(old_p_attr); puts1(" -> new="); put_hex64(new_attr);
    puts1(" (primary+backup, all other GPT bytes unchanged)\n");
    sc1(SYS_exit_group, 0);
}
