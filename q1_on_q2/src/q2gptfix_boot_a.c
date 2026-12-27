/* SPDX-License-Identifier: MIT */
/*
 * q2gptfix_boot_a: set ONLY the GPT partition attribute field (8 bytes) of the single
 * internal (non-USB, non-virtual) partition whose exact GPT name is "boot_a" to
 * 0x0077000000000000 (priority=7, tries=7: bits 48,49,50,52,53,54), in BOTH primary and
 * backup GPT (updating only PartitionEntryArrayCRC32 and HeaderCRC32).
 *
 * Why: Quest 2 XBL/ABL drops slot A to fastboot when `fastboot flash boot_a` or
 * `fastboot set_active a` clears the GPT priority/tries attributes
 * (quest2-steamos docs/DRM-MSM-PORT.md, q1_on_q2/REPO_NOTES.md).
 *
 * Safety invariants:
 *  - Read-only preflight of BOTH primary and backup GPT (magic, header size, header CRC32,
 *    entry count/size, entry table CRC32, LBA geometry and non-overlap, exact cross-links
 *    my_lba/alternate_lba, usable-LBA bounds) and of `boot_a` identity in BOTH tables BEFORE
 *    any pwrite() happens. A bad or missing backup GPT therefore NEVER leaves primary GPT
 *    modified on its own.
 *  - Refuses if zero or MORE THAN ONE distinct internal non-USB partition named `boot_a` is
 *    visible in sysfs, if parent-disk sysfs topology or name cross-check fails, or if the
 *    opened /dev node is not a block device (fstat S_IFBLK) whose rdev major:minor differs
 *    from the parent disk's sysfs major:minor (also cross-checked via
 *    /sys/dev/block/<maj>:<min>/uevent DEVNAME=). Only the parent whole-disk node is ever
 *    opened O_RDWR; never opens `misc` or any partition node for write.
 *  - No-op fast path: when BOTH primary and backup `boot_a` attributes are already
 *    0x0077000000000000 and all CRCs/readback checks pass, performs ZERO pwrite/fsync/sync
 *    writes and exits 0 printing old=0x0077000000000000 -> new=0x0077000000000000.
 *  - When writing, only `boot_a`'s 8-byte attribute field in each entry table and the two
 *    4-byte CRC32 fields (+16, +88) in each header are changed; header writes cover exactly
 *    hdr_sz bytes (not trailing sector padding). Post-write readback verifies full tables
 *    and headers (first 512 bytes) are byte-identical everywhere else.
 *
 * Freestanding aarch64 Linux static ELF (-nostdlib, raw syscalls, zero libc dependencies).
 * Q2GPTFIX_HOST_TEST builds the exact same logic for host unit tests with mocked k_* calls.
 */
#include <stdint.h>
#include <stddef.h>

#define AT_FDCWD (-100)
#define O_RDONLY 0
#define O_RDWR 2
#define O_DIRECTORY 040000       /* arm64: 0x4000 (00200000 is O_DIRECT there, which /sys refuses with EINVAL) */
#define O_CLOEXEC 02000000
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
#define SYS_mknodat 33       /* asm-generic __NR_mknodat = 33 (NOT 279) */
#define SYS_exit_group 94
#define SYS_nanosleep 101
#define SYS_fstat 80         /* asm-generic __NR_fstat (__NR3264_fstat) = 80 */

#define BLKSSZGET 0x1268UL        /* _IO(0x12,104): logical block size, writes int */
#define BLKGETSIZE64 0x80081272UL /* _IOR(0x12,114,size_t) on 64-bit: u64 bytes */

#define S_IFMT 0170000u
#define S_IFBLK 0060000u

/* GPT on-disk offsets (verified against Linux block/partitions/efi.h):
 * gpt_header: +8 revision, +12 header_size, +16 header_crc32, +20 reserved1, +24 my_lba,
 *             +32 alternate_lba, +40 first_usable_lba, +48 last_usable_lba, +56 disk_guid,
 *             +72 partition_entry_lba, +80 num_partition_entries,
 *             +84 sizeof_partition_entry, +88 partition_entry_array_crc32
 * gpt_entry:  +0 partition_type_guid(16), +16 unique_partition_guid(16), +32 starting_lba,
 *             +40 ending_lba, +48 attributes(8), +56 partition_name(72 = 36 UTF-16LE chars)
 */
#define GPT_HDR_SZ 12
#define GPT_HDR_CRC 16
#define GPT_MY_LBA 24
#define GPT_ALT_LBA 32
#define GPT_FIRST_USABLE 40
#define GPT_LAST_USABLE 48
#define GPT_ELBA 72
#define GPT_NENT 80
#define GPT_ESZ 84
#define GPT_ECRC 88

#define GPT_ENT_TYPE 0
#define GPT_ENT_START 32
#define GPT_ENT_END 40
#define GPT_ENT_ATTR 48
#define GPT_ENT_NAME 56

#define NEW_ATTR 0x0077000000000000ULL
#define MAX_TAB 131072u
#define MAX_CANDS 8
#define SYS_SECTOR 512ULL        /* unit of sysfs start and size, whatever the disk uses */

#ifndef Q2GPTFIX_HOST_TEST
static inline intptr_t sc1(long n, intptr_t a0) {
    register long x8 __asm__("x8") = n;
    register intptr_t r0 __asm__("x0") = a0;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(x8) : "memory", "cc");
    return r0;
}
static inline intptr_t sc3(long n, intptr_t a0, intptr_t a1, intptr_t a2) {
    register long x8 __asm__("x8") = n;
    register intptr_t r0 __asm__("x0") = a0;
    register intptr_t r1 __asm__("x1") = a1;
    register intptr_t r2 __asm__("x2") = a2;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(x8) : "memory", "cc");
    return r0;
}
static inline intptr_t sc4(long n, intptr_t a0, intptr_t a1, intptr_t a2, intptr_t a3) {
    register long x8 __asm__("x8") = n;
    register intptr_t r0 __asm__("x0") = a0;
    register intptr_t r1 __asm__("x1") = a1;
    register intptr_t r2 __asm__("x2") = a2;
    register intptr_t r3 __asm__("x3") = a3;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r3), "r"(x8) : "memory", "cc");
    return r0;
}

static intptr_t k_openat(intptr_t dfd, const char *p, long flags, long mode) { return sc4(SYS_openat, dfd, (intptr_t)p, flags, mode); }
static intptr_t k_close(intptr_t fd) { return sc1(SYS_close, fd); }
static intptr_t k_read(intptr_t fd, void *b, intptr_t n) { return sc3(SYS_read, fd, (intptr_t)b, n); }
static intptr_t k_write(intptr_t fd, const void *b, intptr_t n) { return sc3(SYS_write, fd, (intptr_t)b, n); }
static intptr_t k_pread64(intptr_t fd, void *b, intptr_t n, int64_t off) { return sc4(SYS_pread64, fd, (intptr_t)b, n, off); }
static intptr_t k_pwrite64(intptr_t fd, const void *b, intptr_t n, int64_t off) { return sc4(SYS_pwrite64, fd, (intptr_t)b, n, off); }
static intptr_t k_readlinkat(intptr_t dfd, const char *p, char *b, intptr_t n) { return sc4(SYS_readlinkat, dfd, (intptr_t)p, (intptr_t)b, n); }
static intptr_t k_getdents64(intptr_t fd, void *b, intptr_t n) { return sc3(SYS_getdents64, fd, (intptr_t)b, n); }
static intptr_t k_ioctl(intptr_t fd, unsigned long req, void *arg) { return sc3(SYS_ioctl, fd, (intptr_t)req, (intptr_t)arg); }
static intptr_t k_fsync(intptr_t fd) { return sc1(SYS_fsync, fd); }
static void k_sync(void) { (void)sc1(SYS_sync, 0); }
static intptr_t k_mknodat(intptr_t dfd, const char *p, long mode, unsigned int dev) { return sc4(SYS_mknodat, dfd, (intptr_t)p, mode, (intptr_t)dev); }
static intptr_t k_fstat(intptr_t fd, void *st) { return sc3(SYS_fstat, fd, (intptr_t)st, 0); }
static void k_nanosleep_ms(long ms) {
    struct ts { long tv_sec; long tv_nsec; } t;
    t.tv_sec = ms / 1000;
    t.tv_nsec = (ms % 1000) * 1000000L;
    (void)sc3(SYS_nanosleep, (intptr_t)&t, 0, 0);
}
static __attribute__((noreturn)) void k_exit(int code) {
    (void)sc1(SYS_exit_group, code);
    for (;;) { }
}
#else
long m_openat(intptr_t dfd, const char *p, long flags, long mode);
long m_close(intptr_t fd);
long m_read(intptr_t fd, void *b, long n);
long m_write(intptr_t fd, const void *b, long n);
long m_pread64(intptr_t fd, void *b, long n, int64_t off);
long m_pwrite64(intptr_t fd, const void *b, long n, int64_t off);
long m_readlinkat(intptr_t dfd, const char *p, char *b, long n);
long m_getdents64(intptr_t fd, void *b, long n);
long m_ioctl(intptr_t fd, unsigned long req, void *arg);
long m_fsync(intptr_t fd);
void m_sync(void);
long m_mknodat(intptr_t dfd, const char *p, long mode, unsigned int dev);
long m_fstat(intptr_t fd, void *st);
void m_nanosleep_ms(long ms);
#define k_openat m_openat
#define k_close m_close
#define k_read m_read
#define k_write m_write
#define k_pread64 m_pread64
#define k_pwrite64 m_pwrite64
#define k_readlinkat m_readlinkat
#define k_getdents64 m_getdents64
#define k_ioctl m_ioctl
#define k_fsync m_fsync
#define k_sync m_sync
#define k_mknodat m_mknodat
#define k_fstat m_fstat
#define k_nanosleep_ms m_nanosleep_ms
#endif

static size_t c_strlen(const char *s) { size_t n = 0; while (s[n]) n++; return n; }
static int c_memcmp(const void *a, const void *b, size_t n) {
    const uint8_t *x = (const uint8_t *)a, *y = (const uint8_t *)b;
    for (size_t i = 0; i < n; i++) if (x[i] != y[i]) return (int)x[i] - (int)y[i];
    return 0;
}
static void *c_memcpy(void *d, const void *s, size_t n) {
    uint8_t *x = (uint8_t *)d; const uint8_t *y = (const uint8_t *)s;
    for (size_t i = 0; i < n; i++) x[i] = y[i];
    return d;
}
static void c_memset(void *d, int v, size_t n) {
    uint8_t *x = (uint8_t *)d;
    for (size_t i = 0; i < n; i++) x[i] = (uint8_t)v;
}

static int copy_str(char *dst, size_t cap, const char *src) {
    size_t n = c_strlen(src);
    if (n >= cap) return -1;
    for (size_t i = 0; i < n; i++) dst[i] = src[i];
    dst[n] = 0;
    return 0;
}

static int streq(const char *a, const char *b) { return c_memcmp(a, b, c_strlen(a) + 1) == 0; }

static int starts_with(const char *s, const char *pre) {
    size_t n = c_strlen(pre);
    for (size_t i = 0; i < n; i++) if (s[i] != pre[i]) return 0;
    return 1;
}

static char ascii_lower(char c) { return (c >= 'A' && c <= 'Z') ? (char)(c + ('a' - 'A')) : c; }

static int contains_str(const char *hay, const char *needle) {
    size_t nl = c_strlen(needle);
    if (!nl) return 0;
    for (size_t i = 0; hay[i]; i++) {
        size_t j = 0;
        while (j < nl && hay[i + j] && hay[i + j] == needle[j]) j++;
        if (j == nl) return 1;
    }
    return 0;
}

static int contains_ci(const char *hay, const char *needle) {
    size_t nl = c_strlen(needle);
    if (!nl) return 0;
    for (size_t i = 0; hay[i]; i++) {
        size_t j = 0;
        while (j < nl && hay[i + j] && ascii_lower(hay[i + j]) == ascii_lower(needle[j])) j++;
        if (j == nl) return 1;
    }
    return 0;
}

static void puts1(const char *s) {
    intptr_t n = (intptr_t)c_strlen(s);
    while (n > 0) {
        intptr_t w = k_write(1, s, n);
        if (w <= 0) return;
        s += w; n -= w;
    }
}
static void put_hex64(uint64_t v) {
    char b[19];
    b[0] = '0'; b[1] = 'x';
    for (int i = 0; i < 16; i++) {
        int d = (int)((v >> (60 - 4 * i)) & 0xf);
        b[2 + i] = d < 10 ? (char)('0' + d) : (char)('a' + d - 10);
    }
    b[18] = 0;
    puts1(b);
}
static void put_dec(uint64_t v) {
    char b[24]; int i = 23; b[i] = 0;
    do { b[--i] = (char)('0' + (v % 10)); v /= 10; } while (v);
    puts1(b + i);
}
static void put_sdec(int64_t v) {
    if (v < 0) {
        puts1("-");
        put_dec((uint64_t)(-(v + 1)) + 1ULL);
    } else {
        put_dec((uint64_t)v);
    }
}
static void put_err(const char *what, intptr_t err) {
    puts1("q2gptfix: ");
    puts1(what);
    puts1(" (err=");
    put_sdec((int64_t)err);
    puts1(")\n");
}

static uint16_t rd16(const uint8_t *p) { return (uint16_t)((uint16_t)p[0] | ((uint16_t)p[1] << 8)); }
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

static intptr_t read_whole_file(const char *path, char *buf, size_t cap) {
    intptr_t fd = k_openat(AT_FDCWD, path, O_RDONLY | O_CLOEXEC, 0);
    if (fd < 0) return fd;
    intptr_t total = 0;
    while ((size_t)total < cap - 1) {
        intptr_t r = k_read(fd, buf + total, (intptr_t)(cap - 1 - (size_t)total));
        if (r < 0) { k_close(fd); return r; }
        if (r == 0) break;
        total += r;
    }
    k_close(fd);
    buf[total] = 0;
    return total;
}

/* Parse non-negative decimal with overflow check; require at least one digit, trailing whitespace only. */
static int parse_u64_dec(const char *s, uint64_t *out) {
    uint64_t v = 0;
    int digits = 0;
    while (*s >= '0' && *s <= '9') {
        uint64_t d = (uint64_t)(*s - '0');
        if (v > (0xFFFFFFFFFFFFFFFFULL - d) / 10ULL) return -1;
        v = v * 10ULL + d;
        s++;
        digits++;
    }
    while (*s == ' ' || *s == '\t' || *s == '\n' || *s == '\r') s++;
    if (!digits || *s != 0) return -1;
    *out = v;
    return 0;
}

/* Parse "major:minor" sysfs dev file. */
static int parse_dev_num(const char *s, uint32_t *maj, uint32_t *min) {
    uint64_t ma = 0, mi = 0;
    int d1 = 0, d2 = 0;
    while (*s >= '0' && *s <= '9') {
        ma = ma * 10 + (uint64_t)(*s - '0');
        if (ma > 0xfffffULL) return -1;
        s++; d1++;
    }
    if (!d1 || *s != ':') return -1;
    s++;
    while (*s >= '0' && *s <= '9') {
        mi = mi * 10 + (uint64_t)(*s - '0');
        if (mi > 0xfffffULL) return -1;
        s++; d2++;
    }
    while (*s == ' ' || *s == '\t' || *s == '\n' || *s == '\r') s++;
    if (!d2 || *s != 0) return -1;
    *maj = (uint32_t)ma;
    *min = (uint32_t)mi;
    return 0;
}

/* Kernel stat rdev uses new_encode_dev/huge_encode_dev (include/linux/kdev_t.h). */
static void decode_stat_rdev(uint64_t enc, uint32_t *maj, uint32_t *min) {
    *maj = (uint32_t)((enc & 0xfff00ULL) >> 8);
    *min = (uint32_t)((enc & 0xffULL) | ((enc >> 12) & 0xfff00ULL));
}
/* mknodat(2) dev argument is decoded by kernel new_decode_dev(u32). */
static uint32_t encode_mknod_dev(uint32_t maj, uint32_t min) {
    return (uint32_t)((min & 0xffu) | ((maj & 0xfffu) << 8) | ((min & 0xffffff00u) << 12));
}

static int uevent_has_kv(const char *text, const char *key, const char *val) {
    size_t kl = c_strlen(key), vl = c_strlen(val);
    for (size_t i = 0; text[i]; ) {
        size_t j = i;
        while (text[j] && text[j] != '\n') j++;
        size_t llen = j - i;
        if (llen == kl + 1 + vl) {
            size_t k = 0;
            while (k < kl && text[i + k] == key[k]) k++;
            if (k == kl && text[i + kl] == '=') {
                size_t m = 0;
                while (m < vl && text[i + kl + 1 + m] == val[m]) m++;
                if (m == vl) return 1;
            }
        }
        i = text[j] ? j + 1 : j;
    }
    return 0;
}

static uint16_t utf16le_at(const uint8_t *p, size_t idx) { return (uint16_t)p[idx * 2] | ((uint16_t)p[idx * 2 + 1] << 8); }
static int gpt_name_is_boot_a(const uint8_t *entry) {
    const char *w = "boot_a";
    const uint8_t *name = entry + GPT_ENT_NAME;
    for (size_t i = 0; i < 6; i++) if (utf16le_at(name, i) != (uint16_t)w[i]) return 0;
    return utf16le_at(name, 6) == 0;
}
static int entry_type_used(const uint8_t *entry) {
    static const uint8_t z[16] = {0};
    return c_memcmp(entry + GPT_ENT_TYPE, z, 16) != 0;
}
static int find_boot_a(const uint8_t *tab, uint32_t nent, uint32_t esz) {
    int found = -1;
    for (uint32_t i = 0; i < nent; i++) {
        const uint8_t *e = tab + (size_t)i * esz;
        if (!entry_type_used(e)) continue;
        if (gpt_name_is_boot_a(e)) {
            if (found >= 0) return -2; /* duplicate boot_a entries -> refuse */
            found = (int)i;
        }
    }
    return found;
}

static int full_pread(intptr_t fd, uint8_t *buf, size_t n, uint64_t off) {
    size_t done = 0;
    while (done < n) {
        intptr_t r = k_pread64(fd, buf + done, (intptr_t)(n - done), (int64_t)(off + done));
        if (r <= 0) return -1;
        done += (size_t)r;
    }
    return 0;
}
static int full_pwrite(intptr_t fd, const uint8_t *buf, size_t n, uint64_t off) {
    size_t done = 0;
    while (done < n) {
        intptr_t r = k_pwrite64(fd, buf + done, (intptr_t)(n - done), (int64_t)(off + done));
        if (r <= 0) return -1;
        done += (size_t)r;
    }
    return 0;
}

static int bad_dev_name(const char *nm) {
    return starts_with(nm, "loop") || starts_with(nm, "ram") || starts_with(nm, "zram") ||
           starts_with(nm, "dm-") || starts_with(nm, "nbd") || starts_with(nm, "rbd") ||
           starts_with(nm, "sr") || starts_with(nm, "fd");
}

struct candidate {
    char part_name[64];
    char disk_name[64];
    uint64_t part_start;
    uint64_t part_sectors;
    uint64_t disk_sectors;
    uint32_t maj, min;
};

struct gpt_info {
    uint32_t hdr_sz, nent, esz;
    size_t tsz;
    uint64_t my_lba, alt_lba, first_usable, last_usable, elba;
};

static uint8_t hdr_p[512], hdr_b[512], hp_mod[512], hb_mod[512], vp[512], vb[512], hchk[512];
static uint8_t tab_p[MAX_TAB], tab_b[MAX_TAB], tab_mp[MAX_TAB], tab_mb[MAX_TAB];
static uint8_t tab_vp[MAX_TAB], tab_vb[MAX_TAB];
static struct gpt_info g_pi, g_bi;
static size_t g_idx;
static uint64_t g_old_p, g_old_b;
static uint64_t g_ss = 512;      /* the disk's logical sector size: 4096 on the Quest 2's UFS */

/* Extract parent whole-disk name from /sys/class/block/<part> readlink target
 * (.../block/<disk>/<part>) and cross-check against stripped partition name. */
static int parent_disk_from_link(const char *nm, const char *link, char *out_disk, size_t cap) {
    size_t ll = c_strlen(link);
    if (ll < 4 || ll >= 511) return -1;
    while (ll > 0 && link[ll - 1] == '/') ll--;
    if (ll == 0) return -1;
    size_t s1 = ll;
    while (s1 > 0 && link[s1 - 1] != '/') s1--;
    if (s1 == 0) return -1;
    size_t part_len = ll - s1;
    if (part_len != c_strlen(nm) || c_memcmp(link + s1, nm, part_len) != 0) return -1;
    size_t p_end = s1 - 1;
    size_t s0 = p_end;
    while (s0 > 0 && link[s0 - 1] != '/') s0--;
    size_t disk_len = p_end - s0;
    if (disk_len == 0 || disk_len >= 63 || disk_len >= cap) return -1;
    for (size_t i = 0; i < disk_len; i++) out_disk[i] = link[s0 + i];
    out_disk[disk_len] = 0;

    char strip[64];
    size_t sl = c_strlen(nm);
    if (sl >= sizeof(strip)) return -1;
    for (size_t i = 0; i < sl; i++) strip[i] = nm[i];
    while (sl > 0 && strip[sl - 1] >= '0' && strip[sl - 1] <= '9') sl--;
    if (sl > 0 && strip[sl - 1] == 'p') sl--;
    strip[sl] = 0;
    if (!streq(strip, out_disk)) return -1;
    if (bad_dev_name(out_disk)) return -1;
    return 0;
}

static int build_path(char *dst, size_t cap, const char *base, const char *nm, const char *suffix) {
    size_t a = c_strlen(base), b = c_strlen(nm), c = c_strlen(suffix);
    if (a + b + c + 1 > cap) return -1;
    size_t k = 0;
    for (size_t i = 0; i < a; i++) dst[k++] = base[i];
    for (size_t i = 0; i < b; i++) dst[k++] = nm[i];
    for (size_t i = 0; i < c; i++) dst[k++] = suffix[i];
    dst[k] = 0;
    return 0;
}

static int sys_read_u64(const char *nm, const char *leaf, uint64_t *out) {
    char path[256], buf[64];
    if (build_path(path, sizeof(path), "/sys/class/block/", nm, leaf) < 0) return -1;
    if (read_whole_file(path, buf, sizeof(buf)) < 0) return -1;
    return parse_u64_dec(buf, out);
}

/* Full read-only preflight of GPT headers, tables, CRCs, geometry, and boot_a identity
 * in BOTH primary and backup. Returns 0 on success (and fills g_pi, g_bi, g_idx, g_old_*),
 * or nonzero error code with NOTHING written to the disk. */
static int preflight_gpt(intptr_t fd, const struct candidate *c) {
    uint32_t ss32 = 0;
    if (k_ioctl(fd, BLKSSZGET, &ss32) < 0 || (ss32 != 512 && ss32 != 4096)) {
        puts1("q2gptfix: logical sector size ioctl failed or is not 512 or 4096 - refusing (nothing written)\n");
        return 5;
    }
    uint64_t ss = g_ss = ss32;
    uint64_t dbytes = 0;
    if (k_ioctl(fd, BLKGETSIZE64, &dbytes) < 0) {
        puts1("q2gptfix: BLKGETSIZE64 failed - refusing (nothing written)\n");
        return 34;
    }
    if (dbytes != c->disk_sectors * SYS_SECTOR || dbytes % ss != 0) {
        puts1("q2gptfix: BLKGETSIZE64 differs from sysfs disk size - refusing (nothing written)\n");
        return 35;
    }

    if (full_pread(fd, hdr_p, 512, 1 * ss) != 0 || c_memcmp(hdr_p, "EFI PART", 8) != 0) {
        puts1("q2gptfix: bad primary GPT magic/read - refusing (nothing written)\n");
        return 6;
    }
    struct gpt_info pi;
    pi.hdr_sz = rd32(hdr_p + GPT_HDR_SZ);
    pi.nent = rd32(hdr_p + GPT_NENT);
    pi.esz = rd32(hdr_p + GPT_ESZ);
    pi.my_lba = rd64(hdr_p + GPT_MY_LBA);
    pi.alt_lba = rd64(hdr_p + GPT_ALT_LBA);
    pi.first_usable = rd64(hdr_p + GPT_FIRST_USABLE);
    pi.last_usable = rd64(hdr_p + GPT_LAST_USABLE);
    pi.elba = rd64(hdr_p + GPT_ELBA);
    if (pi.hdr_sz < 92 || pi.hdr_sz > 512 || pi.esz < 128 || pi.esz > 256 || (pi.esz % 8) != 0 ||
        pi.nent == 0 || pi.nent > 512 || (uint64_t)pi.nent * pi.esz > MAX_TAB) {
        puts1("q2gptfix: implausible primary GPT header geometry - refusing (nothing written)\n");
        return 7;
    }
    pi.tsz = (size_t)pi.nent * pi.esz;
    if (pi.my_lba != 1 || pi.alt_lba < 2 || pi.alt_lba >= dbytes / ss ||
        pi.first_usable >= pi.last_usable || pi.last_usable >= pi.alt_lba) {
        puts1("q2gptfix: primary GPT LBA links out of range vs disk - refusing (nothing written)\n");
        return 7;
    }
    c_memcpy(hchk, hdr_p, 512);
    uint32_t hp_stored_crc = rd32(hchk + GPT_HDR_CRC);
    wr32(hchk + GPT_HDR_CRC, 0);
    if (crc32_ieee(hchk, pi.hdr_sz) != hp_stored_crc) {
        puts1("q2gptfix: primary GPT header CRC32 mismatch - refusing (nothing written)\n");
        return 36;
    }
    uint64_t tsec = (pi.tsz + (size_t)ss - 1) / (size_t)ss;
    if (pi.elba < 2 || pi.elba >= pi.alt_lba || tsec > pi.alt_lba - pi.elba) {
        puts1("q2gptfix: primary GPT entries LBA range invalid - refusing (nothing written)\n");
        return 7;
    }
    if (full_pread(fd, tab_p, pi.tsz, pi.elba * ss) != 0) {
        puts1("q2gptfix: short primary GPT entries read - refusing (nothing written)\n");
        return 8;
    }
    if (crc32_ieee(tab_p, pi.tsz) != rd32(hdr_p + GPT_ECRC)) {
        puts1("q2gptfix: primary GPT entries CRC mismatch - refusing (nothing written)\n");
        return 9;
    }

    /* Backup header MUST be preflighted BEFORE touching primary */
    if (full_pread(fd, hdr_b, 512, pi.alt_lba * ss) != 0 || c_memcmp(hdr_b, "EFI PART", 8) != 0) {
        puts1("q2gptfix: bad backup GPT header at alternate_lba - refusing (nothing written)\n");
        return 14;
    }
    struct gpt_info bi;
    bi.hdr_sz = rd32(hdr_b + GPT_HDR_SZ);
    bi.nent = rd32(hdr_b + GPT_NENT);
    bi.esz = rd32(hdr_b + GPT_ESZ);
    bi.my_lba = rd64(hdr_b + GPT_MY_LBA);
    bi.alt_lba = rd64(hdr_b + GPT_ALT_LBA);
    bi.first_usable = rd64(hdr_b + GPT_FIRST_USABLE);
    bi.last_usable = rd64(hdr_b + GPT_LAST_USABLE);
    bi.elba = rd64(hdr_b + GPT_ELBA);
    if (bi.hdr_sz != pi.hdr_sz || bi.nent != pi.nent || bi.esz != pi.esz ||
        bi.my_lba != pi.alt_lba || bi.alt_lba != 1 ||
        bi.first_usable != pi.first_usable || bi.last_usable != pi.last_usable) {
        puts1("q2gptfix: backup GPT geometry/cross-link differs from primary - refusing (nothing written)\n");
        return 15;
    }
    bi.tsz = pi.tsz;
    c_memcpy(hchk, hdr_b, 512);
    uint32_t hb_stored_crc = rd32(hchk + GPT_HDR_CRC);
    wr32(hchk + GPT_HDR_CRC, 0);
    if (crc32_ieee(hchk, bi.hdr_sz) != hb_stored_crc) {
        puts1("q2gptfix: backup GPT header CRC32 mismatch - refusing (nothing written)\n");
        return 37;
    }
    if (bi.elba < 2 || bi.elba >= pi.alt_lba || tsec > pi.alt_lba - bi.elba ||
        !(pi.elba + tsec <= bi.elba || bi.elba + tsec <= pi.elba)) {
        puts1("q2gptfix: backup GPT entries LBA range invalid/overlapping - refusing (nothing written)\n");
        return 15;
    }
    if (full_pread(fd, tab_b, bi.tsz, bi.elba * ss) != 0) {
        puts1("q2gptfix: backup GPT entries read failed - refusing (nothing written)\n");
        return 16;
    }
    if (crc32_ieee(tab_b, pi.tsz) != rd32(hdr_b + GPT_ECRC)) {
        puts1("q2gptfix: backup GPT entries CRC mismatch - refusing (nothing written)\n");
        return 17;
    }

    int idx = find_boot_a(tab_p, pi.nent, pi.esz);
    if (idx == -2) {
        puts1("q2gptfix: multiple GPT entries named boot_a in primary - refusing (nothing written)\n");
        return 38;
    }
    if (idx < 0) {
        puts1("q2gptfix: no GPT entry named boot_a in primary - refusing (nothing written)\n");
        return 10;
    }
    int bidx = find_boot_a(tab_b, bi.nent, bi.esz);
    if (bidx < 0 || bidx != idx) {
        puts1("q2gptfix: backup GPT boot_a missing, duplicate, or at different slot index - refusing (nothing written)\n");
        return 39;
    }
    const uint8_t *be_p = tab_p + (size_t)idx * pi.esz;
    const uint8_t *be_b = tab_b + (size_t)idx * pi.esz;
    if (c_memcmp(be_p, be_b, GPT_ENT_ATTR) != 0) {
        puts1("q2gptfix: boot_a GUID/LBA fields differ between primary and backup - refusing (nothing written)\n");
        return 11;
    }
    uint64_t g_start = rd64(be_p + GPT_ENT_START), g_end = rd64(be_p + GPT_ENT_END);
    if (g_end < g_start || g_start < pi.first_usable || g_end > pi.last_usable ||
        g_start * (ss / SYS_SECTOR) != c->part_start || (g_end - g_start + 1ULL) * (ss / SYS_SECTOR) != c->part_sectors) {
        puts1("q2gptfix: GPT boot_a start/size mismatch vs sysfs or usable range - refusing (nothing written)\n");
        return 11;
    }

    g_pi = pi;
    g_bi = bi;
    g_idx = (size_t)idx;
    g_old_p = rd64(be_p + GPT_ENT_ATTR);
    g_old_b = rd64(be_b + GPT_ENT_ATTR);
    return 0;
}

/* Build expected modified tables/headers in memory and verify our transform touches ONLY
 * the allowed bytes BEFORE writing anything. */
static int prepare_modified_buffers(void) {
    size_t tsz = g_pi.tsz;
    size_t aoff = g_idx * (size_t)g_pi.esz + GPT_ENT_ATTR;
    if (aoff + 8 > tsz) return -1;

    c_memcpy(tab_mp, tab_p, tsz);
    wr64(tab_mp + aoff, NEW_ATTR);
    c_memcpy(tab_mb, tab_b, tsz);
    wr64(tab_mb + aoff, NEW_ATTR);

    c_memcpy(hp_mod, hdr_p, 512);
    wr32(hp_mod + GPT_ECRC, crc32_ieee(tab_mp, tsz));
    wr32(hp_mod + GPT_HDR_CRC, 0);
    wr32(hp_mod + GPT_HDR_CRC, crc32_ieee(hp_mod, g_pi.hdr_sz));

    c_memcpy(hb_mod, hdr_b, 512);
    wr32(hb_mod + GPT_ECRC, crc32_ieee(tab_mb, tsz));
    wr32(hb_mod + GPT_HDR_CRC, 0);
    wr32(hb_mod + GPT_HDR_CRC, crc32_ieee(hb_mod, g_bi.hdr_sz));

    /* In-memory byte-window invariants before any pwrite */
    if (c_memcmp(tab_mp, tab_p, aoff) != 0 || c_memcmp(tab_mp + aoff + 8, tab_p + aoff + 8, tsz - aoff - 8) != 0 ||
        c_memcmp(tab_mb, tab_b, aoff) != 0 || c_memcmp(tab_mb + aoff + 8, tab_b + aoff + 8, tsz - aoff - 8) != 0) {
        puts1("q2gptfix: internal transform touched non-attribute table bytes - aborting before write\n");
        return -1;
    }
    for (int h = 0; h < 2; h++) {
        const uint8_t *orig = h == 0 ? hdr_p : hdr_b;
        const uint8_t *mod = h == 0 ? hp_mod : hb_mod;
        if (c_memcmp(mod, orig, GPT_HDR_CRC) != 0 ||
            c_memcmp(mod + GPT_HDR_CRC + 4, orig + GPT_HDR_CRC + 4, GPT_ECRC - (GPT_HDR_CRC + 4)) != 0 ||
            c_memcmp(mod + GPT_ECRC + 4, orig + GPT_ECRC + 4, 512 - (GPT_ECRC + 4)) != 0) {
            puts1("q2gptfix: internal transform touched non-CRC header bytes - aborting before write\n");
            return -1;
        }
    }
    return 0;
}

/* Re-read both GPT copies from disk and verify CRCs, exact expected values, and that ONLY
 * boot_a's 8-byte attribute field and the two header CRC32 fields differ from original. */
static int verify_on_disk(intptr_t fd) {
    uint64_t ss = g_ss;
    uint64_t alt_lba = g_pi.alt_lba;
    size_t tsz = g_pi.tsz;
    size_t aoff = g_idx * (size_t)g_pi.esz + GPT_ENT_ATTR;

    if (full_pread(fd, vp, 512, 1 * ss) != 0 || c_memcmp(vp, "EFI PART", 8) != 0) return 20;
    if (full_pread(fd, vb, 512, alt_lba * ss) != 0 || c_memcmp(vb, "EFI PART", 8) != 0) return 21;
    if (full_pread(fd, tab_vp, tsz, g_pi.elba * ss) != 0) return 23;
    if (full_pread(fd, tab_vb, tsz, g_bi.elba * ss) != 0) return 24;

    uint32_t hp_crc = rd32(vp + GPT_HDR_CRC), hb_crc = rd32(vb + GPT_HDR_CRC);
    if (rd32(vp + GPT_HDR_SZ) != g_pi.hdr_sz || rd32(vb + GPT_HDR_SZ) != g_bi.hdr_sz) return 22;
    c_memcpy(hchk, vp, 512);
    wr32(hchk + GPT_HDR_CRC, 0);
    if (crc32_ieee(hchk, g_pi.hdr_sz) != hp_crc) {
        puts1("q2gptfix: verify primary header CRC failed\n");
        return 22;
    }
    c_memcpy(hchk, vb, 512);
    wr32(hchk + GPT_HDR_CRC, 0);
    if (crc32_ieee(hchk, g_bi.hdr_sz) != hb_crc) {
        puts1("q2gptfix: verify backup header CRC failed\n");
        return 22;
    }
    if (crc32_ieee(tab_vp, tsz) != rd32(vp + GPT_ECRC)) { puts1("q2gptfix: verify primary entries CRC failed\n"); return 25; }
    if (crc32_ieee(tab_vb, tsz) != rd32(vb + GPT_ECRC)) { puts1("q2gptfix: verify backup entries CRC failed\n"); return 26; }

    if (c_memcmp(tab_vp, tab_mp, tsz) != 0 || c_memcmp(tab_vb, tab_mb, tsz) != 0) {
        puts1("q2gptfix: readback table content mismatch vs expected\n");
        return 28;
    }
    if (c_memcmp(tab_vp, tab_p, aoff) != 0 || c_memcmp(tab_vp + aoff + 8, tab_p + aoff + 8, tsz - aoff - 8) != 0 ||
        c_memcmp(tab_vb, tab_b, aoff) != 0 || c_memcmp(tab_vb + aoff + 8, tab_b + aoff + 8, tsz - aoff - 8) != 0) {
        puts1("q2gptfix: NON-ATTRIBUTE GPT ENTRY BYTES CHANGED - verification failed\n");
        return 27;
    }

    for (int h = 0; h < 2; h++) {
        const uint8_t *orig = h == 0 ? hdr_p : hdr_b;
        const uint8_t *cur = h == 0 ? vp : vb;
        if (c_memcmp(cur, orig, GPT_HDR_CRC) != 0 ||
            c_memcmp(cur + GPT_HDR_CRC + 4, orig + GPT_HDR_CRC + 4, GPT_ECRC - (GPT_HDR_CRC + 4)) != 0 ||
            c_memcmp(cur + GPT_ECRC + 4, orig + GPT_ECRC + 4, 512 - (GPT_ECRC + 4)) != 0) {
            puts1("q2gptfix: NON-CRC GPT HEADER BYTES CHANGED - verification failed\n");
            return 29;
        }
    }
    if (rd64(tab_vp + aoff) != NEW_ATTR || rd64(tab_vb + aoff) != NEW_ATTR) {
        puts1("q2gptfix: readback attributes mismatch\n");
        return 28;
    }
    return 0;
}

static void print_ok_line(void) {
    puts1("q2gptfix: VERIFIED OK boot_a GPT attrs old=");
    put_hex64(g_old_p);
    puts1(" -> new=");
    put_hex64(NEW_ATTR);
    puts1(" (backup old=");
    put_hex64(g_old_b);
    puts1(", primary+backup");
    if (g_old_p == NEW_ATTR && g_old_b == NEW_ATTR) puts1(", already-set no-op");
    puts1(", all other GPT bytes unchanged)\n");
}

static void u32_to_str(uint32_t v, char *out) {
    char tmp[12]; int i = 12;
    tmp[--i] = 0;
    do { tmp[--i] = (char)('0' + (v % 10)); v /= 10; } while (v);
    int j = 0;
    while (tmp[i]) out[j++] = tmp[i++];
    out[j] = 0;
}

static int sys_dev_uevent_path(uint32_t maj, uint32_t min, char *out, size_t cap) {
    char a[16], b[16];
    u32_to_str(maj, a);
    u32_to_str(min, b);
    const char *p1 = "/sys/dev/block/";
    size_t k = 0;
    while (p1[k]) { if (k + 1 >= cap) return -1; out[k] = p1[k]; k++; }
    for (size_t i = 0; a[i]; i++) { if (k + 1 >= cap) return -1; out[k++] = a[i]; }
    if (k + 1 >= cap) return -1;
    out[k++] = ':';
    for (size_t i = 0; b[i]; i++) { if (k + 1 >= cap) return -1; out[k++] = b[i]; }
    const char *s = "/uevent";
    for (size_t i = 0; s[i]; i++) { if (k + 1 >= cap) return -1; out[k++] = s[i]; }
    out[k] = 0;
    return 0;
}

static int q2gptfix_main(void) {
    puts1("q2gptfix: start (boot_a GPT priority=7 tries=7 only; whole-disk preflight, attr-field-only)\n");

    /* 1. Open /sys/class/block (short bounded retry in case of early-boot sysfs timing) */
    intptr_t dfd = -1;
    for (int attempt = 0; attempt < 20; attempt++) {
        dfd = k_openat(AT_FDCWD, "/sys/class/block", O_RDONLY | O_DIRECTORY | O_CLOEXEC, 0);
        if (dfd >= 0) break;
        if (attempt < 19) k_nanosleep_ms(250);
    }
    if (dfd < 0) {
        put_err("cannot open /sys/class/block after retries - refusing", dfd);
        return 2;
    }

    struct candidate cands[2];
    int distinct = 0;

    for (;;) {
        char dents[8192];
        intptr_t nread = k_getdents64(dfd, dents, sizeof(dents));
        if (nread <= 0) break;
        intptr_t pos = 0;
        while (pos < nread) {
            if (nread - pos < 20) { pos = nread; break; }
            uint16_t reclen = rd16((const uint8_t *)(dents + pos + 16));
            if (reclen < 20 || pos + reclen > nread) break;
            char nm[64];
            size_t max_nl = (size_t)(reclen - 19);
            size_t ni = 0;
            while (ni < max_nl && ni < sizeof(nm) - 1 && dents[pos + 19 + (intptr_t)ni] != 0) {
                nm[ni] = dents[pos + 19 + (intptr_t)ni];
                ni++;
            }
            nm[ni] = 0;
            pos += reclen;

            if (nm[0] == 0 || nm[0] == '.') continue;
            if (contains_str(nm, "/")) continue;
            if (bad_dev_name(nm)) continue;

            char path[256], uev[2048], link[512];
            if (build_path(path, sizeof(path), "/sys/class/block/", nm, "/uevent") < 0) continue;
            if (read_whole_file(path, uev, sizeof(uev)) <= 0) continue;
            if (!uevent_has_kv(uev, "PARTNAME", "boot_a")) continue;
            if (contains_str(uev, "\nDM_") || starts_with(uev, "DM_")) continue;

            /* Must be a partition (has numeric /partition file) */
            if (build_path(path, sizeof(path), "/sys/class/block/", nm, "/partition") < 0) continue;
            if (read_whole_file(path, uev, sizeof(uev)) <= 0) continue;
            uint64_t pno = 0;
            if (parse_u64_dec(uev, &pno) < 0 || pno == 0) continue;

            /* Sysfs symlink must be real hardware topology (not virtual/loop/dm and not USB) */
            if (build_path(path, sizeof(path), "/sys/class/block/", nm, "") < 0) continue;
            intptr_t rl = k_readlinkat(AT_FDCWD, path, link, sizeof(link) - 1);
            if (rl <= 0) continue;
            link[rl] = 0;
            if (contains_ci(link, "usb")) continue;
            if (contains_ci(link, "/virtual")) continue;

            char p_disk[64];
            if (parent_disk_from_link(nm, link, p_disk, sizeof(p_disk)) < 0) continue;

            /* Parent must be a real whole disk: <disk>/<part> dir exists, and <disk> has no /partition */
            if (build_path(path, sizeof(path), "/sys/class/block/", p_disk, "/") < 0) continue;
            size_t plen = c_strlen(path);
            size_t nml = c_strlen(nm);
            if (plen + nml + 1 > sizeof(path)) continue;
            for (size_t i = 0; i <= nml; i++) path[plen + i] = nm[i];
            intptr_t cfd = k_openat(AT_FDCWD, path, O_RDONLY | O_DIRECTORY | O_CLOEXEC, 0);
            if (cfd < 0) continue;
            k_close(cfd);

            char ppart[256];
            if (build_path(ppart, sizeof(ppart), "/sys/class/block/", p_disk, "/partition") < 0) continue;
            intptr_t ppfd = k_openat(AT_FDCWD, ppart, O_RDONLY | O_CLOEXEC, 0);
            if (ppfd >= 0) { k_close(ppfd); continue; } /* parent itself a partition -> reject */

            uint64_t ps = 0, psz = 0, dsz = 0;
            if (sys_read_u64(nm, "/start", &ps) < 0) continue;
            if (sys_read_u64(nm, "/size", &psz) < 0) continue;
            if (sys_read_u64(p_disk, "/size", &dsz) < 0) continue;
            if (psz == 0 || ps == 0 || ps > dsz || psz > dsz - ps) continue;
            if (dsz > (0xFFFFFFFFFFFFFFFFULL / g_ss)) continue;

            char devpath[256], devtxt[64];
            if (build_path(devpath, sizeof(devpath), "/sys/class/block/", p_disk, "/dev") < 0) continue;
            if (read_whole_file(devpath, devtxt, sizeof(devtxt)) <= 0) continue;
            uint32_t dmaj = 0, dmin = 0;
            if (parse_dev_num(devtxt, &dmaj, &dmin) < 0) continue;

            char pdevpath[256], pdevtxt[64];
            uint32_t pmaj = 0, pmin = 0;
            if (build_path(pdevpath, sizeof(pdevpath), "/sys/class/block/", nm, "/dev") < 0) continue;
            if (read_whole_file(pdevpath, pdevtxt, sizeof(pdevtxt)) <= 0) continue;
            if (parse_dev_num(pdevtxt, &pmaj, &pmin) < 0 || pmaj != dmaj || pmin < dmin) continue;

            int dup = 0;
            for (int i = 0; i < distinct; i++) if (streq(cands[i].part_name, nm)) dup = 1;
            if (dup) continue;
            if (distinct >= 1) {
                k_close(dfd);
                puts1("q2gptfix: more than one distinct internal partition named boot_a - refusing to touch anything\n");
                return 3;
            }
            struct candidate *c = &cands[distinct];
            copy_str(c->part_name, sizeof(c->part_name), nm);
            copy_str(c->disk_name, sizeof(c->disk_name), p_disk);
            c->part_start = ps;
            c->part_sectors = psz;
            c->disk_sectors = dsz;
            c->maj = dmaj;
            c->min = dmin;
            distinct++;
        }
    }
    k_close(dfd);

    if (distinct != 1) {
        puts1("q2gptfix: internal non-USB partition named boot_a not found uniquely - refusing to touch anything\n");
        return 3;
    }

    const struct candidate *c = &cands[0];
    puts1("q2gptfix: found unique internal part ");
    puts1(c->part_name);
    puts1(" on parent whole disk ");
    puts1(c->disk_name);
    puts1(" start=");
    put_dec(c->part_start);
    puts1(" sectors=");
    put_dec(c->part_sectors);
    puts1("\n");

    /* 2. Open ONLY parent whole-disk node O_RDWR (never a partition node, never misc) */
    char disk_dev[80] = "/dev/";
    for (size_t i = 0; i < 64 && c->disk_name[i]; i++) { disk_dev[5 + i] = c->disk_name[i]; disk_dev[5 + i + 1] = 0; }
    intptr_t fd = k_openat(AT_FDCWD, disk_dev, O_RDWR | O_CLOEXEC, 0);
    if (fd == -2) { /* -ENOENT: create missing devtmpfs node via mknodat(S_IFBLK|0600, new_encode_dev) */
        intptr_t mr = k_mknodat(AT_FDCWD, disk_dev, (long)(S_IFBLK | 0600u), (unsigned int)encode_mknod_dev(c->maj, c->min));
        if (mr < 0) put_err("mknodat whole-disk node returned error (will still try open)", mr);
        fd = k_openat(AT_FDCWD, disk_dev, O_RDWR | O_CLOEXEC, 0);
    }
    if (fd < 0) {
        put_err("cannot open parent whole disk O_RDWR - refusing", fd);
        return 4;
    }

    /* Verify opened object is really the expected block device (guards against wrong/replaced node) */
    uint64_t st[16];
    c_memset(st, 0, sizeof(st));
    if (k_fstat(fd, st) < 0) {
        k_close(fd);
        puts1("q2gptfix: fstat on opened disk failed - refusing\n");
        return 31;
    }
    uint32_t st_mode = rd32((const uint8_t *)st + 16);
    if ((st_mode & S_IFMT) != S_IFBLK) {
        k_close(fd);
        puts1("q2gptfix: opened /dev node is NOT a block device (S_IFBLK check) - refusing\n");
        return 31;
    }
    uint32_t rmaj = 0, rmin = 0;
    decode_stat_rdev(rd64((const uint8_t *)st + 32), &rmaj, &rmin);
    if (rmaj != c->maj || rmin != c->min) {
        k_close(fd);
        puts1("q2gptfix: opened node st_rdev major:minor does not match parent disk sysfs dev - refusing\n");
        return 32;
    }
    char sysdev_path[128], sysdev_uev[1024];
    if (sys_dev_uevent_path(c->maj, c->min, sysdev_path, sizeof(sysdev_path)) < 0 ||
        read_whole_file(sysdev_path, sysdev_uev, sizeof(sysdev_uev)) <= 0 ||
        !uevent_has_kv(sysdev_uev, "DEVNAME", c->disk_name)) {
        k_close(fd);
        puts1("q2gptfix: /sys/dev/block/<maj>:<min> DEVNAME does not match parent disk - refusing\n");
        return 33;
    }

    /* 3. Read-only preflight of BOTH primary and backup GPT before ANY pwrite */
    int rc = preflight_gpt(fd, c);
    if (rc != 0) {
        k_close(fd);
        return rc;
    }
    if (prepare_modified_buffers() != 0) {
        k_close(fd);
        return 41;
    }

    /* 4. No-op fast path when both primary and backup already have the exact target attrs */
    if (g_old_p == NEW_ATTR && g_old_b == NEW_ATTR) {
        rc = verify_on_disk(fd);
        k_close(fd);
        if (rc != 0) {
            puts1("q2gptfix: already-set readback verification failed (nothing written)\n");
            return rc;
        }
        print_ok_line();
        return 0;
    }

    /* 5. Write only the GPT copies whose attribute field differs (tables first, then hdr_sz header bytes) */
    if (g_old_p != NEW_ATTR) {
        if (full_pwrite(fd, tab_mp, g_pi.tsz, g_pi.elba * g_ss) != 0) {
            k_close(fd);
            puts1("q2gptfix: pwrite primary entries failed\n");
            return 12;
        }
        if (full_pwrite(fd, hp_mod, g_pi.hdr_sz, 1 * g_ss) != 0) {
            k_close(fd);
            puts1("q2gptfix: pwrite primary header failed\n");
            return 13;
        }
    }
    if (g_old_b != NEW_ATTR) {
        if (full_pwrite(fd, tab_mb, g_bi.tsz, g_bi.elba * g_ss) != 0) {
            k_close(fd);
            puts1("q2gptfix: pwrite backup entries failed\n");
            return 18;
        }
        if (full_pwrite(fd, hb_mod, g_bi.hdr_sz, g_pi.alt_lba * g_ss) != 0) {
            k_close(fd);
            puts1("q2gptfix: pwrite backup header failed\n");
            return 19;
        }
    }

    if (k_fsync(fd) < 0) {
        k_close(fd);
        puts1("q2gptfix: fsync after GPT write failed - refusing to claim verified\n");
        return 40;
    }
    k_sync();

    /* 6. Full readback verification of primary + backup */
    rc = verify_on_disk(fd);
    k_close(fd);
    if (rc != 0) return rc;

    print_ok_line();
    return 0;
}

#ifndef Q2GPTFIX_HOST_TEST
void _start(void) {
    int rc = q2gptfix_main();
    k_exit(rc);
}
#else
int q2gptfix_test_main(void) { return q2gptfix_main(); }
#endif
