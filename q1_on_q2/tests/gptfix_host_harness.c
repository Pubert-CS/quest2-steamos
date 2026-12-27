/*
 * Host unit-test harness for src/q2gptfix_boot_a.c (-DQ2GPTFIX_HOST_TEST).
 *
 * Freestanding Windows x86_64 executable (no CRT; links kernel32 only).
 * Usage: gptfix_host_harness.exe key1=val1,key2=val2,...
 * Runs q2gptfix_main() once against in-memory mock sysfs/dev and whole-disk GPT images,
 * then checks strict safety and byte-exactness invariants before exiting 0 (or 100 on failure).
 */
#include <stdint.h>
#include <stddef.h>

__declspec(noreturn) __declspec(dllimport) void __stdcall ExitProcess(unsigned int uExitCode);
__declspec(dllimport) void *__stdcall GetStdHandle(unsigned long nStdHandle);
__declspec(dllimport) int __stdcall WriteFile(void *hFile, const void *lpBuffer, unsigned long nNumberOfBytesToWrite,
                                             unsigned long *lpNumberOfBytesWritten, void *lpOverlapped);
__declspec(dllimport) char *__stdcall GetCommandLineA(void);

static void win_write(const void *buf, unsigned long n) {
    void *h = GetStdHandle((unsigned long)-11); /* STD_OUTPUT_HANDLE */
    unsigned long written = 0;
    if (h) WriteFile(h, buf, n, &written, 0);
}

static size_t h_strlen(const char *s) { size_t n = 0; while (s[n]) n++; return n; }
static void h_memcpy(void *d, const void *s, size_t n) {
    uint8_t *x = (uint8_t *)d; const uint8_t *y = (const uint8_t *)s;
    for (size_t i = 0; i < n; i++) x[i] = y[i];
}
static void h_memset(void *d, int v, size_t n) {
    uint8_t *x = (uint8_t *)d;
    for (size_t i = 0; i < n; i++) x[i] = (uint8_t)v;
}
static int h_memcmp(const void *a, const void *b, size_t n) {
    const uint8_t *x = (const uint8_t *)a, *y = (const uint8_t *)b;
    for (size_t i = 0; i < n; i++) if (x[i] != y[i]) return (int)x[i] - (int)y[i];
    return 0;
}
static int h_strcmp(const char *a, const char *b) {
    size_t i = 0;
    while (a[i] && a[i] == b[i]) i++;
    return (int)(uint8_t)a[i] - (int)(uint8_t)b[i];
}
static int h_streq(const char *a, const char *b) { return h_strcmp(a, b) == 0; }
static int h_strncmp(const char *a, const char *b, size_t n) {
    for (size_t i = 0; i < n; i++) {
        if (a[i] != b[i] || !a[i]) return (int)(uint8_t)a[i] - (int)(uint8_t)b[i];
    }
    return 0;
}
static int h_starts(const char *s, const char *pre) { return h_strncmp(s, pre, h_strlen(pre)) == 0; }
static const char *h_strstr(const char *hay, const char *needle) {
    size_t nl = h_strlen(needle);
    if (!nl) return hay;
    for (size_t i = 0; hay[i]; i++) if (h_strncmp(hay + i, needle, nl) == 0) return hay + i;
    return 0;
}

static uint32_t h_rd32(const uint8_t *p) { return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24); }
static uint64_t h_rd64(const uint8_t *p) { return (uint64_t)h_rd32(p) | ((uint64_t)h_rd32(p + 4) << 32); }
static void h_wr16(uint8_t *p, uint16_t v) { p[0] = (uint8_t)(v & 0xff); p[1] = (uint8_t)(v >> 8); }
static void h_wr32(uint8_t *p, uint32_t v) { p[0] = (uint8_t)(v & 0xff); p[1] = (uint8_t)((v >> 8) & 0xff); p[2] = (uint8_t)((v >> 16) & 0xff); p[3] = (uint8_t)((v >> 24) & 0xff); }
static void h_wr64(uint8_t *p, uint64_t v) { h_wr32(p, (uint32_t)v); h_wr32(p + 4, (uint32_t)(v >> 32)); }

static uint32_t h_crc32(const uint8_t *p, size_t n) {
    uint32_t c = 0xFFFFFFFFu;
    for (size_t i = 0; i < n; i++) {
        c ^= p[i];
        for (int k = 0; k < 8; k++) c = (c >> 1) ^ (0xEDB88320u & (0u - (c & 1u)));
    }
    return ~c;
}

static void u64_dec(uint64_t v, char *out) {
    char t[24]; int i = 24;
    t[--i] = 0;
    do { t[--i] = (char)('0' + (v % 10)); v /= 10; } while (v);
    size_t j = 0;
    while (t[i]) out[j++] = t[i++];
    out[j] = 0;
}
static void h_puts(const char *s) { win_write(s, (unsigned long)h_strlen(s)); }
static void h_put_u64(uint64_t v) { char b[24]; u64_dec(v, b); h_puts(b); }

static __attribute__((noreturn)) void die(const char *msg) {
    h_puts("\nHARNESS FAIL: ");
    h_puts(msg);
    h_puts("\n");
    ExitProcess(100);
}
#define CHECK(cond, msg) do { if (!(cond)) die(msg); } while (0)

static void h_cat(char *dst, const char *s) {
    size_t n = h_strlen(dst);
    while (*s) dst[n++] = *s++;
    dst[n] = 0;
}
static void make_path3(char *out, size_t cap, const char *a, const char *b, const char *c) {
    (void)cap;
    out[0] = 0;
    h_cat(out, a); h_cat(out, b); h_cat(out, c);
}

/* ---------------- scenario config ---------------- */
static struct cfg {
    uint64_t expect_ok, expect_rc;
    uint64_t attr_p, attr_b;
    uint64_t nent, esz, hdr_sz, nonzero_reserved;

    uint64_t usb_decoy, usb_only, dm_decoy, usb_part_self, part_kind_dm, part_kind_loop;
    uint64_t part_kind_ram, part_kind_zram, link_virtual, nvme_name, secondary_disk, part_uevent_dm;

    uint64_t bad_parent_dir, parent_is_part, no_partition_file, partname_not_exact;

    uint64_t devnode_not_blk, devnode_wrong_rdev, sysdev_devname_wrong, dev_missing, mknod_fail, open_rdwr_eacces;

    uint64_t sec4k, logical_sector, ioctl_ssz_fail, disk_bytes_mismatch;

    uint64_t p_corrupt_magic, p_bad_hdr_crc, p_bad_tab_crc, b_missing, b_bad_hdr_crc, b_bad_tab_crc;
    uint64_t b_wrong_my_lba, b_wrong_alt_link, b_nent_diff, b_table_overlap, alt_lba_oob;

    uint64_t sysfs_lba_mismatch, dup_boot_a_entry, dup_backup_idx, backup_guid_diff, gpt_name_boot_a_extra;

    uint64_t short_io, read_chunk, getdents_chunk, pwrite_fail_call, fsync_fail, sysfs_block_open_fails;
} G;

static const struct { const char *name; uint64_t *field; } OPTS[] = {
    {"expect_ok", &G.expect_ok}, {"expect_rc", &G.expect_rc},
    {"attr_p", &G.attr_p}, {"attr_b", &G.attr_b},
    {"nent", &G.nent}, {"esz", &G.esz}, {"hdr_sz", &G.hdr_sz}, {"nonzero_reserved", &G.nonzero_reserved},
    {"usb_decoy", &G.usb_decoy}, {"usb_only", &G.usb_only}, {"dm_decoy", &G.dm_decoy},
    {"usb_part_self", &G.usb_part_self}, {"part_kind_dm", &G.part_kind_dm}, {"part_kind_loop", &G.part_kind_loop},
    {"part_kind_ram", &G.part_kind_ram}, {"part_kind_zram", &G.part_kind_zram},
    {"link_virtual", &G.link_virtual}, {"nvme_name", &G.nvme_name}, {"secondary_disk", &G.secondary_disk},
    {"part_uevent_dm", &G.part_uevent_dm},
    {"bad_parent_dir", &G.bad_parent_dir}, {"parent_is_part", &G.parent_is_part},
    {"no_partition_file", &G.no_partition_file}, {"partname_not_exact", &G.partname_not_exact},
    {"devnode_not_blk", &G.devnode_not_blk}, {"devnode_wrong_rdev", &G.devnode_wrong_rdev},
    {"sysdev_devname_wrong", &G.sysdev_devname_wrong}, {"dev_missing", &G.dev_missing},
    {"mknod_fail", &G.mknod_fail}, {"open_rdwr_eacces", &G.open_rdwr_eacces},
    {"sec4k", &G.sec4k}, {"logical_sector", &G.logical_sector}, {"ioctl_ssz_fail", &G.ioctl_ssz_fail},
    {"disk_bytes_mismatch", &G.disk_bytes_mismatch},
    {"p_corrupt_magic", &G.p_corrupt_magic}, {"p_bad_hdr_crc", &G.p_bad_hdr_crc},
    {"p_bad_tab_crc", &G.p_bad_tab_crc}, {"b_missing", &G.b_missing}, {"b_bad_hdr_crc", &G.b_bad_hdr_crc},
    {"b_bad_tab_crc", &G.b_bad_tab_crc}, {"b_wrong_my_lba", &G.b_wrong_my_lba},
    {"b_wrong_alt_link", &G.b_wrong_alt_link}, {"b_nent_diff", &G.b_nent_diff},
    {"b_table_overlap", &G.b_table_overlap}, {"alt_lba_oob", &G.alt_lba_oob},
    {"sysfs_lba_mismatch", &G.sysfs_lba_mismatch}, {"dup_boot_a_entry", &G.dup_boot_a_entry},
    {"dup_backup_idx", &G.dup_backup_idx}, {"backup_guid_diff", &G.backup_guid_diff},
    {"gpt_name_boot_a_extra", &G.gpt_name_boot_a_extra},
    {"short_io", &G.short_io}, {"read_chunk", &G.read_chunk}, {"getdents_chunk", &G.getdents_chunk},
    {"pwrite_fail_call", &G.pwrite_fail_call}, {"fsync_fail", &G.fsync_fail},
    {"sysfs_block_open_fails", &G.sysfs_block_open_fails},
};
#define NOPTS (sizeof(OPTS) / sizeof(OPTS[0]))

static uint64_t parse_u64(const char *s, size_t n) {
    uint64_t v = 0;
    size_t i = 0;
    if (n > 2 && s[0] == '0' && (s[1] == 'x' || s[1] == 'X')) {
        i = 2;
        for (; i < n; i++) {
            char c = s[i]; int d;
            if (c >= '0' && c <= '9') d = c - '0';
            else if (c >= 'a' && c <= 'f') d = c - 'a' + 10;
            else if (c >= 'A' && c <= 'F') d = c - 'A' + 10;
            else die("bad hex digit in spec value");
            v = (v << 4) | (uint64_t)d;
        }
        return v;
    }
    for (; i < n; i++) {
        char c = s[i];
        if (c < '0' || c > '9') die("bad decimal digit in spec value");
        v = v * 10 + (uint64_t)(c - '0');
    }
    return v;
}

static void parse_spec(void) {
    char *cmd = GetCommandLineA();
    size_t len = h_strlen(cmd);
    size_t start = len;
    /* find start of last whitespace-delimited token (skip closing quote of argv[0] path) */
    while (start > 0 && cmd[start - 1] != ' ' && cmd[start - 1] != '\t') start--;
    const char *tok = cmd + start;
    size_t tn = len - start;
    if (tn >= 2 && tok[0] == '"' && tok[tn - 1] == '"') { tok++; tn -= 2; }
    if (tn == 0) return;

    size_t pos = 0;
    while (pos < tn) {
        size_t end = pos;
        while (end < tn && tok[end] != ',') end++;
        size_t eq = pos;
        while (eq < end && tok[eq] != '=') eq++;
        if (eq >= end) die("spec item missing '='");
        size_t kl = eq - pos;
        int found = 0;
        for (size_t i = 0; i < NOPTS; i++) {
            if (h_strlen(OPTS[i].name) == kl && h_strncmp(OPTS[i].name, tok + pos, kl) == 0) {
                *OPTS[i].field = parse_u64(tok + eq + 1, end - eq - 1);
                found = 1;
                break;
            }
        }
        if (!found) die("unknown spec key in harness");
        pos = end + 1;
    }
}

/* ---------------- mock disks ---------------- */
#define N_SECTORS 4096ULL
#define DISK_BYTES (N_SECTORS * 512ULL)
#define SEC (G.sec4k ? 4096ULL : 512ULL)      /* what the GPT is laid out in; sysfs always counts 512 */
#define MAX_DISKS 4
#define MAX_TAB_H 262144u
#define NEW_ATTR_H 0x0077000000000000ULL

static uint8_t disk_mem[MAX_DISKS][DISK_BYTES];
static uint8_t disk_snap[MAX_DISKS][DISK_BYTES];
static uint32_t disk_maj[MAX_DISKS], disk_min[MAX_DISKS];
static int disk_count = 0;

static struct dmeta {
    uint64_t elba, b_elba, alt_lba, tsz, boot_idx, boot_start, boot_sectors;
    uint32_t nent, esz, hdr_sz;
} dmeta[MAX_DISKS];

static uint8_t tabbuf[MAX_TAB_H];
static uint8_t tabbuf2[MAX_TAB_H];

/* ---------------- mock filesystem ---------------- */
enum { K_FILE = 1, K_DIR = 2, K_SYM = 3, K_BLKDEV = 4 };
#define MAX_ENT 1400
static struct entry {
    char path[256];
    int kind;
    char text[512];
    uint32_t maj, min;
    int disk_idx;
} ents[MAX_ENT];
static int ent_count = 0;

static int find_ent(const char *p) {
    for (int i = 0; i < ent_count; i++) if (h_streq(ents[i].path, p)) return i;
    return -1;
}

static int ensure_dir(const char *p) {
    int idx = find_ent(p);
    if (idx >= 0) return idx;
    CHECK(ent_count < MAX_ENT, "mock ent pool overflow");
    char tmp[256];
    size_t n = h_strlen(p);
    CHECK(n < sizeof(tmp), "path too long in ensure_dir");
    h_memcpy(tmp, p, n + 1);
    size_t slash = 0;
    for (size_t i = 0; i < n; i++) if (tmp[i] == '/') slash = i;
    if (slash > 0) {
        char par[256];
        h_memcpy(par, tmp, slash);
        par[slash] = 0;
        ensure_dir(par);
    }
    idx = ent_count++;
    h_memcpy(ents[idx].path, tmp, n + 1);
    ents[idx].kind = K_DIR;
    ents[idx].text[0] = 0;
    ents[idx].maj = ents[idx].min = 0;
    ents[idx].disk_idx = -1;
    return idx;
}

static int put_ent(const char *p, int kind, const char *text) {
    size_t n = h_strlen(p);
    CHECK(n < 250, "put_ent path too long");
    char par[256];
    h_memcpy(par, p, n + 1);
    size_t slash = 0;
    for (size_t i = 0; i < n; i++) if (par[i] == '/') slash = i;
    if (slash > 0) {
        par[slash] = 0;
        ensure_dir(par);
    }
    int idx = find_ent(p);
    if (idx < 0) {
        CHECK(ent_count < MAX_ENT, "mock ent pool overflow in put_ent");
        idx = ent_count++;
    }
    h_memcpy(ents[idx].path, p, n + 1);
    ents[idx].kind = kind;
    ents[idx].disk_idx = -1;
    ents[idx].maj = ents[idx].min = 0;
    const char *t = text ? text : "";
    size_t tl = h_strlen(t);
    CHECK(tl < sizeof(ents[idx].text), "ent text overflow");
    h_memcpy(ents[idx].text, t, tl + 1);
    return idx;
}

static void put_u64_file(const char *p, uint64_t v) {
    char b[32]; u64_dec(v, b); h_cat(b, "\n"); put_ent(p, K_FILE, b);
}

/* ---------------- GPT construction ---------------- */
static void utf16_name(uint8_t *entry, const char *name) {
    h_memset(entry + 56, 0, 72);
    size_t n = h_strlen(name);
    if (n > 35) n = 35;
    for (size_t i = 0; i < n; i++) {
        entry[56 + i * 2] = (uint8_t)name[i];
        entry[56 + i * 2 + 1] = 0;
    }
}

static void build_header_at(uint8_t *disk, uint64_t lba, uint64_t my_lba, uint64_t alt_lba,
                            uint64_t first_usable, uint64_t last_usable, uint64_t elba,
                            uint32_t nent, uint32_t esz, uint32_t hdr_sz, int is_backup) {
    uint8_t *h = disk + lba * SEC;
    for (int i = 0; i < 512; i++) h[i] = (uint8_t)(0x90 + (i & 0x1f)); /* nonzero sector padding */
    h_memcpy(h, "EFI PART", 8);
    h_wr32(h + 8, 0x00010000);
    h_wr32(h + 12, hdr_sz);
    h_wr32(h + 16, 0);
    h_wr32(h + 20, G.nonzero_reserved ? 0x13572468u : 0u);
    h_wr64(h + 24, my_lba);
    h_wr64(h + 32, alt_lba);
    h_wr64(h + 40, first_usable);
    h_wr64(h + 48, last_usable);
    for (int i = 0; i < 16; i++) h[56 + i] = (uint8_t)(is_backup ? (0x31 + i) : (0x21 + i));
    h_wr64(h + 72, elba);
    h_wr32(h + 80, nent);
    h_wr32(h + 84, esz);
    uint8_t *tab = disk + elba * SEC;
    h_wr32(h + 88, h_crc32(tab, (size_t)nent * esz));
    h_wr32(h + 16, 0);
    h_wr32(h + 16, h_crc32(h, hdr_sz));
}

static void init_gpt_disk(int d, int is_target) {
    uint8_t *disk = disk_mem[d];
    for (uint64_t i = 0; i < DISK_BYTES; i++) disk[i] = (uint8_t)(((i & 511) * 131u + (i >> 9) * 17u) & 0xff);

    uint32_t nent = (uint32_t)G.nent, esz = (uint32_t)G.esz, hdr_sz = (uint32_t)G.hdr_sz;
    uint64_t tsz = (uint64_t)nent * esz;
    CHECK(tsz <= MAX_TAB_H, "tsz exceeds harness MAX_TAB_H");
    uint64_t tsec = (tsz + SEC - 1) / SEC;
    uint64_t elba = 2;
    uint64_t alt_lba = DISK_BYTES / SEC - 1;
    uint64_t b_elba = alt_lba - tsec;
    uint64_t first_usable = 2 + tsec;
    uint64_t last_usable = b_elba - 1;
    uint64_t p_elba = (G.b_table_overlap && is_target) ? (b_elba - tsec / 2) : elba;

    h_memset(tabbuf, 0, MAX_TAB_H);
    uint8_t *e0 = tabbuf;
    for (int i = 0; i < 16; i++) { e0[i] = (uint8_t)(0xA0 + i); e0[16 + i] = (uint8_t)(0xB0 + i); }
    h_wr64(e0 + 32, first_usable);
    h_wr64(e0 + 40, first_usable + 3);
    h_wr64(e0 + 48, 0x1234567800000000ULL);
    utf16_name(e0, "misc");

    uint64_t bidx = dmeta[d].boot_idx;
    uint64_t bs = first_usable + 10;
    uint64_t bsec = 200;
    uint8_t *be = tabbuf + bidx * esz;
    for (int i = 0; i < 16; i++) { be[i] = (uint8_t)(0x10 + i); be[16 + i] = (uint8_t)(0x40 + i); }
    h_wr64(be + 32, bs);
    h_wr64(be + 40, bs + bsec - 1);
    h_wr64(be + 48, is_target ? G.attr_p : NEW_ATTR_H);
    utf16_name(be, is_target && G.gpt_name_boot_a_extra ? "boot_a_extra" : "boot_a");

    uint8_t *e2 = tabbuf + 2 * esz;
    for (int i = 0; i < 16; i++) { e2[i] = (uint8_t)(0x70 + i); e2[16 + i] = (uint8_t)(0x90 + i); }
    h_wr64(e2 + 32, bs + 1000);
    h_wr64(e2 + 40, bs + 1015);
    h_wr64(e2 + 48, 0x0055000000000000ULL);
    utf16_name(e2, "vbmeta_a");

    if (is_target && G.dup_boot_a_entry) h_memcpy(tabbuf + 1 * esz, be, (size_t)esz);

    h_memcpy(disk + p_elba * SEC, tabbuf, (size_t)tsz);

    h_memcpy(tabbuf2, tabbuf, (size_t)tsz);
    uint8_t *bbe = tabbuf2 + bidx * esz;
    h_wr64(bbe + 48, is_target ? G.attr_b : NEW_ATTR_H);
    if (is_target && G.backup_guid_diff) bbe[16] ^= 0xFF;
    if (is_target && G.dup_backup_idx) {
        uint8_t *e3 = tabbuf2 + 3 * esz;
        h_memset(bbe + 56, 0, 72);
        for (int i = 0; i < 16; i++) e3[i] = (uint8_t)(0x55 + i);
        utf16_name(e3, "boot_a");
    }
    h_memcpy(disk + b_elba * SEC, tabbuf2, (size_t)tsz);

    build_header_at(disk, 1, 1, alt_lba, first_usable, last_usable, p_elba, nent, esz, hdr_sz, 0);
    uint64_t bmy = (is_target && G.b_wrong_my_lba) ? (alt_lba + 1) : alt_lba;
    uint64_t balt = (is_target && G.b_wrong_alt_link) ? 2 : 1;
    uint32_t bnent = (is_target && G.b_nent_diff) ? (nent + 1) : nent;
    build_header_at(disk, alt_lba, bmy, balt, first_usable, last_usable, b_elba, bnent, esz, hdr_sz, 1);

    if (is_target) {
        if (G.alt_lba_oob) {
            uint8_t *hp = disk + SEC;
            h_wr64(hp + 32, DISK_BYTES / SEC + 50);
            h_wr32(hp + 16, 0);
            h_wr32(hp + 16, h_crc32(hp, hdr_sz));
        }
        if (G.p_corrupt_magic) disk[SEC] ^= 0xFF;
        if (G.p_bad_hdr_crc) disk[SEC + 60] ^= 0x01;
        if (G.p_bad_tab_crc) disk[p_elba * SEC + (uint64_t)(nent - 1) * esz] ^= 0x01;
        if (G.b_missing) h_memset(disk + alt_lba * SEC, 0, 8);
        if (G.b_bad_hdr_crc) disk[alt_lba * SEC + 60] ^= 0x01;
        if (G.b_bad_tab_crc) disk[b_elba * SEC + (uint64_t)(nent - 1) * esz] ^= 0x01;
    }

    dmeta[d].elba = p_elba;
    dmeta[d].b_elba = b_elba;
    dmeta[d].alt_lba = alt_lba;
    dmeta[d].tsz = tsz;
    dmeta[d].boot_idx = bidx;
    dmeta[d].nent = nent;
    dmeta[d].esz = esz;
    dmeta[d].hdr_sz = hdr_sz;
    dmeta[d].boot_start = bs;
    dmeta[d].boot_sectors = bsec;
}

static void put_dev_file(const char *p, uint32_t maj, uint32_t min) {
    char t[48]; char n1[16], n2[16];
    u64_dec(maj, n1); u64_dec(min, n2);
    t[0] = 0; h_cat(t, n1); h_cat(t, ":"); h_cat(t, n2); h_cat(t, "\n");
    put_ent(p, K_FILE, t);
}

static void add_disk_sysfs(int d, const char *disk_name, const char *part_name,
                           uint32_t maj, uint32_t dmin, uint32_t pmin,
                           uint64_t pno, int link_mode, int is_target) {
    /* link_mode: 0 = real UFS/nvme link, 1 = USB link */
    char path[256], p2[256], uev[512], link[512], dlink[512];
    make_path3(path, sizeof(path), "/sys/class/block/", disk_name, "");

    if (link_mode == 1) {
        dlink[0] = 0; h_cat(dlink, "../../devices/platform/usb1/1-1/usb-storage/block/");
        h_cat(dlink, disk_name);
    } else {
        dlink[0] = 0; h_cat(dlink, "../../devices/platform/soc/1d84000.ufshc/host0/target0:0:0/0:0:0:0/block/");
        h_cat(dlink, disk_name);
    }
    put_ent(path, K_SYM, dlink);

    make_path3(p2, sizeof(p2), path, "", "/size");
    put_u64_file(p2, N_SECTORS);
    make_path3(p2, sizeof(p2), path, "", "/dev");
    put_dev_file(p2, maj, dmin);
    uev[0] = 0;
    { char a[16], b[16]; u64_dec(maj, a); u64_dec(dmin, b);
      h_cat(uev, "MAJOR="); h_cat(uev, a); h_cat(uev, "\nMINOR="); h_cat(uev, b);
      h_cat(uev, "\nDEVNAME="); h_cat(uev, disk_name); h_cat(uev, "\nDEVTYPE=disk\n"); }
    make_path3(p2, sizeof(p2), path, "", "/uevent");
    put_ent(p2, K_FILE, uev);

    if (is_target && G.parent_is_part) {
        make_path3(p2, sizeof(p2), path, "", "/partition");
        put_u64_file(p2, 1);
    }

    /* partition /sys/class/block/<part_name> symlink */
    char pp[256];
    make_path3(pp, sizeof(pp), "/sys/class/block/", part_name, "");
    if (G.usb_part_self && is_target) {
        link[0] = 0; h_cat(link, "../../devices/usb-host/usb1/1-1/usb-storage/block/");
        h_cat(link, disk_name); h_cat(link, "/"); h_cat(link, part_name);
    } else if (G.link_virtual && is_target) {
        link[0] = 0; h_cat(link, "../../devices/virtual/block/");
        h_cat(link, disk_name); h_cat(link, "/"); h_cat(link, part_name);
    } else if (G.nvme_name && is_target) {
        link[0] = 0; h_cat(link, "../../devices/platform/nvme0/");
        h_cat(link, disk_name); h_cat(link, "/"); h_cat(link, part_name);
    } else if (link_mode == 1) {
        link[0] = 0; h_cat(link, "../../devices/usb-host/usb1/1-1/usb-storage/block/");
        h_cat(link, disk_name); h_cat(link, "/"); h_cat(link, part_name);
    } else {
        link[0] = 0; h_cat(link, "../../devices/platform/soc/1d84000.ufshc/host0/target0:0:0/0:0:0:0/block/");
        h_cat(link, disk_name); h_cat(link, "/"); h_cat(link, part_name);
    }
    put_ent(pp, K_SYM, link);

    make_path3(p2, sizeof(p2), pp, "", "/start");
    put_u64_file(p2, (is_target && G.sysfs_lba_mismatch) ? (dmeta[d].boot_start * (SEC / 512) + 1) : dmeta[d].boot_start * (SEC / 512));
    make_path3(p2, sizeof(p2), pp, "", "/size");
    put_u64_file(p2, dmeta[d].boot_sectors * (SEC / 512));
    make_path3(p2, sizeof(p2), pp, "", "/dev");
    put_dev_file(p2, maj, pmin);
    if (!(is_target && G.no_partition_file)) {
        make_path3(p2, sizeof(p2), pp, "", "/partition");
        put_u64_file(p2, pno);
    }
    uev[0] = 0;
    { char a[16], b[16]; u64_dec(maj, a); u64_dec(pmin, b);
      h_cat(uev, "MAJOR="); h_cat(uev, a); h_cat(uev, "\nMINOR="); h_cat(uev, b);
      h_cat(uev, "\nDEVNAME="); h_cat(uev, part_name); h_cat(uev, "\nDEVTYPE=partition\n");
      h_cat(uev, "PARTNAME=");
      h_cat(uev, (is_target && G.partname_not_exact) ? "boot_a_extra" : "boot_a");
      h_cat(uev, "\n");
      if (is_target && G.part_uevent_dm) h_cat(uev, "DM_UUID=dm-uuid-test\n"); }
    make_path3(p2, sizeof(p2), pp, "", "/uevent");
    put_ent(p2, K_FILE, uev);

    /* <disk>/<part> directory path (used by C O_DIRECTORY check) */
    if (!(is_target && G.bad_parent_dir)) {
        char sub[256];
        make_path3(sub, sizeof(sub), path, "/", part_name);
        put_ent(sub, K_DIR, "");
    }

    /* /sys/dev/block/<maj>:<dmin>/uevent */
    char sd[256];
    { char a[16], b[16]; u64_dec(maj, a); u64_dec(dmin, b);
      sd[0] = 0; h_cat(sd, "/sys/dev/block/"); h_cat(sd, a); h_cat(sd, ":"); h_cat(sd, b); }
    uev[0] = 0;
    { char a[16], b[16]; u64_dec(maj, a); u64_dec(dmin, b);
      h_cat(uev, "MAJOR="); h_cat(uev, a); h_cat(uev, "\nMINOR="); h_cat(uev, b);
      h_cat(uev, "\nDEVNAME=");
      h_cat(uev, (is_target && G.sysdev_devname_wrong) ? "wrongdisk" : disk_name);
      h_cat(uev, "\nDEVTYPE=disk\n"); }
    make_path3(p2, sizeof(p2), sd, "", "/uevent");
    put_ent(p2, K_FILE, uev);

    /* /dev/<disk> node */
    char dp[256];
    make_path3(dp, sizeof(dp), "/dev/", disk_name, "");
    int kind = (is_target && G.devnode_not_blk) ? K_FILE : K_BLKDEV;
    uint32_t nmin = (is_target && G.devnode_wrong_rdev) ? (dmin + 1) : dmin;
    if (!(is_target && G.dev_missing)) {
        int ei = put_ent(dp, kind, "");
        ents[ei].maj = maj; ents[ei].min = nmin; ents[ei].disk_idx = d;
    }

    disk_maj[d] = maj; disk_min[d] = dmin;
    if (d >= disk_count) disk_count = d + 1;
}

static char g_expected_disk_dev[128];
static char g_target_part_name[64];

static void setup_scenario(void) {
    ensure_dir("/sys/class/block");
    ensure_dir("/sys/dev/block");
    ensure_dir("/dev");
    for (int i = 0; i < MAX_DISKS; i++) dmeta[i].boot_idx = 6;

    const char *dname = G.nvme_name ? "nvme0n1" : "sde";
    const char *pname = G.nvme_name ? "nvme0n1p7" : "sde7";
    uint32_t maj = G.nvme_name ? 259 : 8;
    uint32_t dmin = G.nvme_name ? 0 : 32;
    uint32_t pmin = G.nvme_name ? 7 : 39;
    uint64_t pno = 7;

    if (G.part_kind_dm) { pname = "dm-0"; }
    if (G.part_kind_loop) { pname = "loop0"; }
    if (G.part_kind_ram) { pname = "ram0"; }
    if (G.part_kind_zram) { pname = "zram0"; }
    g_target_part_name[0] = 0; h_cat(g_target_part_name, pname);

    init_gpt_disk(0, 1);
    if (!G.usb_only) add_disk_sysfs(0, dname, pname, maj, dmin, pmin, pno, 0, 1);

    g_expected_disk_dev[0] = 0; h_cat(g_expected_disk_dev, "/dev/"); h_cat(g_expected_disk_dev, dname);

    if (G.usb_decoy || G.usb_only) {
        init_gpt_disk(2, 0);
        add_disk_sysfs(2, "sdb", "sdb1", 8, 16, 17, 1, 1, 0);
    }
    if (G.secondary_disk) {
        init_gpt_disk(1, 0);
        add_disk_sysfs(1, "sdf", "sdf7", 8, 48, 55, 7, 0, 0);
    }
    if (G.dm_decoy) {
        /* dm-0 has PARTNAME=boot_a uevent (and DM_UUID) alongside the real sde7 */
        put_ent("/sys/class/block/dm-0", K_SYM, "../../devices/virtual/block/dm-0");
        put_u64_file("/sys/class/block/dm-0/size", 200);
        put_u64_file("/sys/class/block/dm-0/start", 34);
        put_u64_file("/sys/class/block/dm-0/partition", 1);
        put_dev_file("/sys/class/block/dm-0/dev", 253, 0);
        put_ent("/sys/class/block/dm-0/uevent", K_FILE,
                "MAJOR=253\nMINOR=0\nDEVNAME=dm-0\nDEVTYPE=partition\nPARTNAME=boot_a\nDM_NAME=boot_a\n");
        int ei = put_ent("/dev/dm-0", K_BLKDEV, "");
        ents[ei].maj = 253; ents[ei].min = 0; ents[ei].disk_idx = 3;
        init_gpt_disk(3, 0);
    }

    for (int i = 0; i < MAX_DISKS; i++) h_memcpy(disk_snap[i], disk_mem[i], DISK_BYTES);
}

/* ---------------- mock syscall implementation ---------------- */
#define AT_FDCWD_H (-100)
#define O_RDWR_H 2
#define O_DIRECTORY_H 040000   /* arm64 */
#define BLKSSZGET_H 0x1268UL
#define BLKGETSIZE64_H 0x80081272UL
#define S_IFMT_H 0170000u
#define S_IFBLK_H 0060000u

#define MAX_FD 128
static struct fd_slot {
    int used;
    int ent_idx;      /* >=0 index into ents, -2 = /sys/class/block dir */
    int disk_idx;
    uint64_t pos;
    uint64_t dir_cursor;
} fds[MAX_FD];

static long open_fd_count = 0;
static long bad_op_count = 0;
static long partition_node_rdwr_opens = 0;
static long mknod_calls = 0;
static int mknod_bad_mode = 0;
static int mknod_bad_dev = 0;
static long pwrite_calls = 0;
static long fsync_calls = 0;
static long sync_calls = 0;
static long nanosleep_calls = 0;
static long initial_sysfs_fails = 0;

#define MAX_PW 4096
static struct { int disk_idx; uint64_t off; uint64_t req_n; uint64_t wrote; } pw_log[MAX_PW];
static long pw_log_n = 0;
static uint64_t primary_bytes_written = 0, backup_bytes_written = 0;

static uint8_t g_out_log[262144];
static size_t g_out_len = 0;

static int alloc_fd(int ent_idx, int disk_idx) {
    for (int i = 0; i < MAX_FD; i++) {
        if (!fds[i].used) {
            fds[i].used = 1;
            fds[i].ent_idx = ent_idx;
            fds[i].disk_idx = disk_idx;
            fds[i].pos = 0;
            fds[i].dir_cursor = 0;
            open_fd_count++;
            return i + 3;
        }
    }
    die("mock fd table exhausted");
}

static struct fd_slot *get_fd(long fd) {
    if (fd < 3 || fd >= 3 + MAX_FD || !fds[fd - 3].used) {
        bad_op_count++;
        return 0;
    }
    return &fds[fd - 3];
}

static uint64_t new_encode_dev_h(uint32_t maj, uint32_t min) {
    return (uint64_t)((min & 0xffu) | ((maj & 0xfffu) << 8) | ((min & 0xffffff00u) << 12));
}

long m_openat(intptr_t dfd, const char *p, long flags, long mode) {
    (void)mode;
    if (dfd != AT_FDCWD_H) { bad_op_count++; return -22; }

    if (h_streq(p, "/sys/class/block") && (flags & O_DIRECTORY_H)) {
        if (G.sysfs_block_open_fails > 0) {
            G.sysfs_block_open_fails--;
            return -2; /* -ENOENT */
        }
        return alloc_fd(-2, -1);
    }

    int idx = find_ent(p);
    if ((flags & O_RDWR_H) == O_RDWR_H) {
        if (!h_starts(p, "/dev/")) { bad_op_count++; return -13; }
        if (!h_streq(p, g_expected_disk_dev)) {
            partition_node_rdwr_opens++;
            return -13; /* opening anything else O_RDWR is forbidden */
        }
        if (idx < 0) return -2;
        if (G.open_rdwr_eacces) return -13; /* -EACCES: must NOT trigger mknod */
        return alloc_fd(idx, ents[idx].disk_idx);
    }

    if (idx < 0) return -2;
    if (flags & O_DIRECTORY_H) {
        if (ents[idx].kind == K_DIR || ents[idx].kind == K_SYM) return alloc_fd(idx, ents[idx].disk_idx);
        return -20; /* -ENOTDIR */
    }
    if (ents[idx].kind == K_DIR) return -21; /* -EISDIR */
    return alloc_fd(idx, ents[idx].disk_idx);
}

long m_close(intptr_t fd) {
    struct fd_slot *s = get_fd((long)fd);
    if (!s) return -9;
    s->used = 0;
    open_fd_count--;
    return 0;
}

long m_read(intptr_t fd, void *b, long n) {
    struct fd_slot *s = get_fd((long)fd);
    if (!s || n <= 0) return s ? 0 : -9;
    if (s->ent_idx < 0) return -21;
    const char *t = ents[s->ent_idx].text;
    uint64_t len = (uint64_t)h_strlen(t);
    uint64_t rem = s->pos < len ? (len - s->pos) : 0;
    uint64_t chunk = rem;
    if (G.read_chunk && chunk > G.read_chunk) chunk = G.read_chunk;
    if (chunk > (uint64_t)n) chunk = (uint64_t)n;
    if (chunk) h_memcpy(b, t + s->pos, (size_t)chunk);
    s->pos += chunk;
    return (long)chunk;
}

long m_write(intptr_t fd, const void *b, long n) {
    if (n <= 0) return 0;
    if (fd == 1 || fd == 2) {
        win_write(b, (unsigned long)n);
        if (fd == 1) {
            size_t room = sizeof(g_out_log) - 1 - g_out_len;
            size_t c = (size_t)n < room ? (size_t)n : room;
            if (c) { h_memcpy(g_out_log + g_out_len, b, c); g_out_len += c; g_out_log[g_out_len] = 0; }
        }
        return n;
    }
    bad_op_count++;
    return -9;
}

long m_pread64(intptr_t fd, void *b, long n, int64_t off) {
    struct fd_slot *s = get_fd((long)fd);
    if (!s || n < 0 || off < 0) return -9;
    if (off > (int64_t)DISK_BYTES || (uint64_t)n > DISK_BYTES - (uint64_t)off) { bad_op_count++; return -22; }
    if (s->disk_idx < 0 || s->disk_idx >= MAX_DISKS) { bad_op_count++; return -22; }
    uint64_t r = (uint64_t)n;
    if (G.short_io && r > 4) r = r / 3;
    if (r) h_memcpy(b, disk_mem[s->disk_idx] + (uint64_t)off, (size_t)r);
    return (long)r;
}

static int in_range(uint64_t off, uint64_t n, uint64_t lo, uint64_t len) {
    return n > 0 && off >= lo && off - lo < len && n <= len - (off - lo);
}

long m_pwrite64(intptr_t fd, const void *b, long n, int64_t off) {
    pwrite_calls++;
    struct fd_slot *s = get_fd((long)fd);
    if (!s || n <= 0 || off < 0) return -9;
    if (off > (int64_t)DISK_BYTES || (uint64_t)n > DISK_BYTES - (uint64_t)off) { bad_op_count++; return -22; }
    int d = s->disk_idx;
    if (d < 0 || d >= MAX_DISKS) { bad_op_count++; return -22; }

    if (G.pwrite_fail_call && pwrite_calls == (long)G.pwrite_fail_call) return -5; /* -EIO, 0 bytes written */

    uint64_t r = (uint64_t)n;
    if (G.short_io && r > 4) r = r / 3;
    h_memcpy(disk_mem[d] + (uint64_t)off, b, (size_t)r);

    CHECK(pw_log_n < MAX_PW, "pw_log overflow");
    pw_log[pw_log_n].disk_idx = d;
    pw_log[pw_log_n].off = (uint64_t)off;
    pw_log[pw_log_n].req_n = (uint64_t)n;
    pw_log[pw_log_n].wrote = r;
    pw_log_n++;
    if (d == 0) {
        uint64_t hp_lo = SEC, hp_len = dmeta[0].hdr_sz;
        uint64_t pt_lo = dmeta[0].elba * SEC, pt_len = dmeta[0].tsz;
        uint64_t hb_lo = dmeta[0].alt_lba * SEC, hb_len = dmeta[0].hdr_sz;
        uint64_t bt_lo = dmeta[0].b_elba * SEC, bt_len = dmeta[0].tsz;
        if (in_range((uint64_t)off, r, hp_lo, hp_len) || in_range((uint64_t)off, r, pt_lo, pt_len))
            primary_bytes_written += r;
        if (in_range((uint64_t)off, r, hb_lo, hb_len) || in_range((uint64_t)off, r, bt_lo, bt_len))
            backup_bytes_written += r;
    }
    return (long)r;
}

long m_readlinkat(intptr_t dfd, const char *p, char *b, long n) {
    if (dfd != AT_FDCWD_H || n <= 0) { bad_op_count++; return -22; }
    int idx = find_ent(p);
    if (idx < 0 || ents[idx].kind != K_SYM) return -22;
    uint64_t l = (uint64_t)h_strlen(ents[idx].text);
    uint64_t c = l < (uint64_t)n ? l : (uint64_t)n;
    h_memcpy(b, ents[idx].text, (size_t)c);
    return (long)c;
}

static void write_dirent(uint8_t *dst, const char *name, uint64_t ino, uint64_t off, uint16_t reclen, uint8_t dtype) {
    h_wr64(dst, ino);
    h_wr64(dst + 8, off);
    h_wr16(dst + 16, reclen);
    dst[18] = dtype;
    size_t nl = h_strlen(name);
    h_memcpy(dst + 19, name, nl);
    dst[19 + nl] = 0;
}

long m_getdents64(intptr_t fd, void *b, long n) {
    struct fd_slot *s = get_fd((long)fd);
    if (!s || n <= 0) return -22;
    if (s->ent_idx != -2) return -20; /* only /sys/class/block enumerated */
    uint8_t *out = (uint8_t *)b;
    long total = 0;
    long limit = n;
    if (G.getdents_chunk && (long)G.getdents_chunk < limit) limit = (long)G.getdents_chunk;

    for (;;) {
        uint64_t cur = s->dir_cursor;
        const char *name = 0;
        char nm_buf[128];
        uint8_t dtype = 4; /* DT_DIR */
        uint64_t name_idx_in_class = cur >= 2 ? (cur - 2) : 0;

        if (cur == 0) { name = "."; dtype = 4; }
        else if (cur == 1) { name = ".."; dtype = 4; }
        else {
            uint64_t k = 0;
            for (int i = 0; i < ent_count; i++) {
                if (!h_starts(ents[i].path, "/sys/class/block/")) continue;
                if (ents[i].kind != K_SYM && ents[i].kind != K_DIR) continue;
                const char *rel = ents[i].path + 17;
                if (!rel[0]) continue;
                int has_slash = 0;
                for (size_t j = 0; rel[j]; j++) if (rel[j] == '/') has_slash = 1;
                if (has_slash) continue;
                /* skip duplicate dir entries (K_DIR <disk>/<part> never matches no-slash, but be safe) */
                if (k == name_idx_in_class) {
                    size_t rl = h_strlen(rel);
                    if (rl >= sizeof(nm_buf)) rl = sizeof(nm_buf) - 1;
                    h_memcpy(nm_buf, rel, rl); nm_buf[rl] = 0;
                    name = nm_buf;
                    dtype = (ents[i].kind == K_SYM) ? 10 : 4; /* DT_LNK=10, DT_DIR=4 */
                    break;
                }
                k++;
            }
        }
        if (!name) break;
        size_t nl = h_strlen(name);
        long reclen = (long)((19 + nl + 1 + 7) & ~(size_t)7);
        if (reclen > n - total || reclen > limit - total) {
            if (total == 0) return 0; /* cannot fit a single record in budget -> end for caller */
            break;
        }
        write_dirent(out + total, name, 1000 + cur, (int64_t)(s->dir_cursor + 1), (uint16_t)reclen, dtype);
        total += reclen;
        s->dir_cursor++;
    }
    return total;
}

long m_ioctl(intptr_t fd, unsigned long req, void *arg) {
    struct fd_slot *s = get_fd((long)fd);
    if (!s) return -9;
    if (req == BLKSSZGET_H) {
        if (G.ioctl_ssz_fail) return -25;
        uint32_t v = (uint32_t)(G.logical_sector ? G.logical_sector : SEC);
        h_wr32((uint8_t *)arg, v); /* kernel BLKSSZGET writes int (4 bytes) */
        return 0;
    }
    if (req == BLKGETSIZE64_H) {
        uint64_t bytes = DISK_BYTES;
        if (G.disk_bytes_mismatch) bytes -= 512;
        h_wr64((uint8_t *)arg, bytes); /* kernel BLKGETSIZE64 writes u64 (8 bytes) */
        return 0;
    }
    return -25;
}

long m_fsync(intptr_t fd) {
    fsync_calls++;
    if (!get_fd((long)fd)) return -9;
    return G.fsync_fail ? -5 : 0;
}

void m_sync(void) { sync_calls++; }

long m_mknodat(intptr_t dfd, const char *p, long mode, unsigned int dev) {
    mknod_calls++;
    if (dfd != AT_FDCWD_H || ((uint32_t)mode & S_IFMT_H) != S_IFBLK_H) { mknod_bad_mode = 1; return -22; }
    uint32_t maj = (dev & 0xfff00u) >> 8;
    uint32_t min = (dev & 0xffu) | ((dev >> 12) & 0xfff00u);
    if (G.mknod_fail) return -1; /* -EPERM */
    int d = -1;
    for (int i = 0; i < MAX_DISKS; i++) {
        if (disk_maj[i] == maj && disk_min[i] == min) { d = i; break; }
    }
    if (d < 0) { mknod_bad_dev = 1; return -22; }
    int ei = put_ent(p, K_BLKDEV, "");
    ents[ei].maj = maj; ents[ei].min = min; ents[ei].disk_idx = d;
    return 0;
}

long m_fstat(intptr_t fd, void *st) {
    struct fd_slot *s = get_fd((long)fd);
    if (!s) return -9;
    uint8_t *p = (uint8_t *)st;
    h_memset(p, 0, 128);
    uint32_t mode = (s->ent_idx >= 0 && ents[s->ent_idx].kind == K_BLKDEV) ? (S_IFBLK_H | 0600u) : (0100000u | 0600u);
    h_wr32(p + 16, mode); /* aarch64 struct stat: st_mode u32 at +16 */
    uint32_t maj = s->ent_idx >= 0 ? ents[s->ent_idx].maj : 0;
    uint32_t min = s->ent_idx >= 0 ? ents[s->ent_idx].min : 0;
    h_wr64(p + 32, new_encode_dev_h(maj, min)); /* st_rdev u64 at +32 */
    return 0;
}

void m_nanosleep_ms(long ms) { (void)ms; nanosleep_calls++; }

/* ---------------- post-run verification ---------------- */
extern int q2gptfix_test_main(void);

static int byte_allowed_changed(uint64_t i) {
    uint64_t hdr_sz = dmeta[0].hdr_sz;
    uint64_t esz = dmeta[0].esz;
    uint64_t aoff = dmeta[0].boot_idx * esz + 48;
    /* primary header at LBA 1 */
    if (i >= SEC && i < SEC + 512) {
        uint64_t r = i - SEC;
        if (r < hdr_sz && ((r >= 16 && r < 20) || (r >= 88 && r < 92))) return 1;
        return 0;
    }
    /* backup header at alt_lba */
    uint64_t bl = dmeta[0].alt_lba * SEC;
    if (i >= bl && i < bl + 512) {
        uint64_t r = i - bl;
        if (r < hdr_sz && ((r >= 16 && r < 20) || (r >= 88 && r < 92))) return 1;
        return 0;
    }
    /* primary & backup entry tables */
    uint64_t offs[2] = { dmeta[0].elba * SEC, dmeta[0].b_elba * SEC };
    for (int k = 0; k < 2; k++) {
        if (i >= offs[k] && i - offs[k] < dmeta[0].tsz) {
            uint64_t r = i - offs[k];
            return (r >= aoff && r < aoff + 8) ? 1 : 0;
        }
    }
    return 0;
}

static void check_header_valid(const uint8_t *disk, uint64_t lba) {
    uint8_t tmp[512];
    const uint8_t *h = disk + lba * SEC;
    CHECK(h_memcmp(h, "EFI PART", 8) == 0, "post-run header magic bad");
    uint32_t hsz = h_rd32(h + 12);
    uint64_t elba = h_rd64(h + 72);
    uint32_t tsz = h_rd32(h + 80) * h_rd32(h + 84);
    h_memcpy(tmp, h, 512);
    h_wr32(tmp + 16, 0);
    CHECK(h_crc32(tmp, hsz) == h_rd32(h + 16), "post-run header CRC bad");
    CHECK(h_crc32(disk + elba * SEC, tsz) == h_rd32(h + 88), "post-run entries CRC bad");
}

static void verify_all(int c_rc) {
    CHECK(open_fd_count == 0, "leaked open mock fds after q2gptfix_main");
    CHECK(bad_op_count == 0, "invalid fd or OOB block access performed");
    CHECK(partition_node_rdwr_opens == 0, "partition/non-disk node opened O_RDWR");
    CHECK(mknod_bad_mode == 0, "mknodat called without S_IFBLK mode");
    CHECK(mknod_bad_dev == 0, "mknodat called with wrong major:minor encoding");

    /* pwrite calls form contiguous runs starting at a GPT region base with exact hdr_sz/tsz length
     * (full_pwrite continuation after short writes must advance off by prev_wrote and shrink req_n by prev_wrote). */
    uint64_t run_rem = 0, prev_end = 0;
    for (long i = 0; i < pw_log_n; i++) {
        CHECK(pw_log[i].disk_idx == 0, "pwrite targeted a non-target disk");
        uint64_t off = pw_log[i].off, req_n = pw_log[i].req_n, wrote = pw_log[i].wrote;
        if (run_rem == 0 || off != prev_end) {
            if (run_rem != 0) die("pwrite jumped offsets with unfinished region");
            uint64_t bases[4] = { SEC, dmeta[0].elba * SEC, dmeta[0].alt_lba * SEC, dmeta[0].b_elba * SEC };
            uint64_t lens[4] = { dmeta[0].hdr_sz, dmeta[0].tsz, dmeta[0].hdr_sz, dmeta[0].tsz };
            int match = -1;
            for (int k = 0; k < 4; k++) if (off == bases[k]) match = k;
            CHECK(match >= 0, "pwrite run starts outside exact GPT header/table base offsets");
            CHECK(req_n == lens[match], "pwrite run initial request is not exact hdr_sz or tsz");
            run_rem = lens[match];
        }
        CHECK(req_n == run_rem, "full_pwrite continuation req_n did not shrink by prev bytes written");
        CHECK(wrote > 0 && wrote <= req_n, "bad pwrite wrote byte count");
        run_rem -= wrote;
        prev_end = off + wrote;
    }

    /* non-target disks must ALWAYS be 100% byte-identical */
    for (int d = 1; d < MAX_DISKS; d++) {
        CHECK(h_memcmp(disk_mem[d], disk_snap[d], DISK_BYTES) == 0, "non-target mock disk modified");
    }

    if (G.expect_ok) {
        CHECK(c_rc == 0, "expected success (rc==0) from q2gptfix_main");
        CHECK(h_strstr((const char *)g_out_log, "VERIFIED OK") != 0, "VERIFIED OK missing from stdout");
        CHECK(h_strstr((const char *)g_out_log, "0x0077000000000000") != 0, "target attr hex missing from stdout");

        uint64_t aoff = dmeta[0].boot_idx * dmeta[0].esz + 48;
        uint64_t ap = h_rd64(disk_mem[0] + dmeta[0].elba * SEC + aoff);
        uint64_t ab = h_rd64(disk_mem[0] + dmeta[0].b_elba * SEC + aoff);
        CHECK(ap == NEW_ATTR_H && ab == NEW_ATTR_H, "on-disk boot_a attrs != NEW_ATTR after rc=0");
        check_header_valid(disk_mem[0], 1);
        check_header_valid(disk_mem[0], dmeta[0].alt_lba);

        /* Full 2 MiB disk byte-for-byte diff: ONLY allowed windows may differ */
        uint64_t diff_count = 0;
        for (uint64_t i = 0; i < DISK_BYTES; i++) {
            if (disk_mem[0][i] != disk_snap[0][i]) {
                diff_count++;
                if (!byte_allowed_changed(i)) {
                    h_puts("first disallowed diff at byte offset ");
                    h_put_u64(i);
                    h_puts("\n");
                    die("full-disk byte diff outside boot_a attr/CRC windows");
                }
            }
        }
        if (G.attr_p != NEW_ATTR_H || G.attr_b != NEW_ATTR_H) {
            CHECK(diff_count > 0, "attrs changed flag but zero bytes differ");
        }

        /* No-op / partial no-op guarantees */
        if (G.attr_p == NEW_ATTR_H) CHECK(primary_bytes_written == 0, "primary written despite already-target attr_p");
        if (G.attr_b == NEW_ATTR_H) CHECK(backup_bytes_written == 0, "backup written despite already-target attr_b");
        if (G.attr_p == NEW_ATTR_H && G.attr_b == NEW_ATTR_H) {
            CHECK(pwrite_calls == 0 && fsync_calls == 0 && sync_calls == 0, "no-op path issued write/sync syscalls");
        } else {
            CHECK(fsync_calls >= 1 && sync_calls >= 1, "write path missing fsync/sync");
        }
        if (G.dev_missing) CHECK(mknod_calls >= 1, "dev_missing=1 but mknodat not called");
        else CHECK(mknod_calls == 0, "mknodat called even though /dev node existed");

        CHECK(nanosleep_calls == (initial_sysfs_fails > 19 ? 19 : initial_sysfs_fails),
              "sysfs open retry sleep count mismatch");
        /* misc entry attrs never touched */
        uint64_t moff = 0 * dmeta[0].esz + 48;
        CHECK(h_rd64(disk_mem[0] + dmeta[0].elba * SEC + moff) == 0x1234567800000000ULL, "misc primary attrs changed");
        CHECK(h_rd64(disk_mem[0] + dmeta[0].b_elba * SEC + moff) == 0x1234567800000000ULL, "misc backup attrs changed");
    } else {
        CHECK(c_rc != 0, "expected refusal (nonzero rc) but got rc=0");
        CHECK(G.expect_rc == 0 || c_rc == (int)G.expect_rc, "c_rc != expected expect_rc");
        CHECK(h_strstr((const char *)g_out_log, "VERIFIED OK") == 0, "VERIFIED OK printed on refusal");

        if (G.fsync_fail) {
            /* fsync failed after writes: helper must report error (40), skip sync(), not claim VERIFIED OK */
            CHECK(c_rc == 40, "fsync_fail expected rc=40");
            CHECK(sync_calls == 0, "sync() called after failed fsync");
        } else if (G.pwrite_fail_call) {
            CHECK(c_rc == 12 || c_rc == 13 || c_rc == 18 || c_rc == 19, "pwrite failure returned unexpected rc");
            if (G.pwrite_fail_call == 1) CHECK(pwrite_calls == 1, "pwrite_fail_call=1 expected exactly 1 pwrite attempt");
        } else {
            CHECK(pwrite_calls == 0, "pwrite called during refusal path!");
            CHECK(fsync_calls == 0, "fsync called during refusal path!");
        }
        /* On preflight/refusal (non-I/O-midwrite) paths, EVERY mock disk is 100% unchanged */
        if (!G.fsync_fail && G.pwrite_fail_call != 2) {
            for (int d = 0; d < MAX_DISKS; d++) {
                CHECK(h_memcmp(disk_mem[d], disk_snap[d], DISK_BYTES) == 0, "disk modified on refusal path");
            }
        }
        if (G.open_rdwr_eacces) {
            CHECK(mknod_calls == 0, "mknodat called on EACCES (must only mknod on ENOENT)");
        }
    }
}

void mainCRTStartup(void) {
    G.expect_ok = 1;
    G.nent = 128;
    G.esz = 128;
    G.hdr_sz = 92;

    parse_spec();
    initial_sysfs_fails = (long)G.sysfs_block_open_fails;
    setup_scenario();
    int c_rc = q2gptfix_test_main();
    verify_all(c_rc);

    h_puts("\nHARNESS OK c_rc=");
    h_put_u64((uint64_t)c_rc);
    h_puts(" pwrite_calls=");
    h_put_u64((uint64_t)pwrite_calls);
    h_puts(" mknod_calls=");
    h_put_u64((uint64_t)mknod_calls);
    h_puts("\n");
    ExitProcess(0);
}
