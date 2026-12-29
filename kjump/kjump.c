/*
 * kjump.c — Freestanding x86-32 warm-jump kernel module for Boxee Box DSM-380
 *           stock Linux 2.6.28 (vermagic: "2.6.28 preempt mod_unload PENTIUM4 ").
 *
 * Reads staged boot artifacts from /tmp/kjump/:
 *   /tmp/kjump/vmlinuz   — Modern Linux x86 relocatable bzImage (e.g. Alpine linux-lts)
 *   /tmp/kjump/initrd    — Diskless initramfs (cpio.gz)
 *   /tmp/kjump/cmdline   — Kernel command line (optional; defaults to ttyS0)
 *   /tmp/kjump/e820      — Text e820 table ("start_hex end_hex type_dec" per line,
 *                          parsed from /proc/iomem by kjump_boot.sh; optional fallback)
 *
 * Allocates collision-free 4 KB pages in 2.6.28 lowmem, switches CR3 to a temporary
 * dual-mapped (identity + 0xC0000000) PAE/PSE page table, jumps to physical address,
 * disables paging + PAE, loads a flat 32-bit GDT, copies kernel payload to 0x01000000
 * and initrd to 0x04000000, populates Linux x86 Boot Protocol boot_params, and jumps
 * directly to the modern kernel's 32-bit protected-mode entry point (0x01000000).
 *
 * Zero NAND writes. Power-cycling always returns cleanly to stock OS.
 */

typedef unsigned char      u8;
typedef unsigned short     u16;
typedef unsigned int       u32;
typedef unsigned long long u64;
typedef int                s32;

/* Stock 2.6.28 exported kernel symbols (-mregparm=3) */
extern int printk(const char *fmt, ...);
extern void *filp_open(const char *filename, int flags, int mode);
extern int filp_close(void *filp, void *id);
extern int kernel_read(void *file, unsigned long offset, char *addr, unsigned long count);
extern unsigned long __get_free_pages(unsigned int gfp_mask, unsigned int order);
extern void free_pages(unsigned long addr, unsigned int order);

#define PAGE_OFFSET   0xC0000000UL
#define PAGE_SIZE     4096UL
#define GFP_KERNEL    0xD0U
#define IS_ERR_PTR(p) ((unsigned long)(p) >= (unsigned long)-4095L)

/* Target physical addresses (16 MiB aligned; clear of lowmem/APIC) */
#define KERNEL_DST_PHYS  0x02000000U  /* 32 MiB */
#define KERNEL_RES_END   0x03000000U  /* 48 MiB (16 MiB reserved for kernel payload) */
#define INITRD_DST_PHYS  0x04000000U  /* 64 MiB */
#define INITRD_RES_END   0x05000000U  /* 80 MiB (16 MiB reserved for initrd) */

#define MAX_K_PAGES      4096         /* up to 16 MiB compressed kernel */
#define MAX_I_PAGES      4096         /* up to 16 MiB initrd */
#define MAX_REJECT_PAGES 16384        /* covers up to 64 MiB of excluded pages without recycling */
#define MAX_E820         32

/* Minimal helpers (freestanding, no libc) */
static void k_memset(void *dst, int c, u32 n)
{
    u8 *p = (u8 *)dst;
    while (n--) *p++ = (u8)c;
}

static void k_memcpy(void *dst, const void *src, u32 n)
{
    u8 *d = (u8 *)dst;
    const u8 *s = (const u8 *)src;
    while (n--) *d++ = *s++;
}

static inline u32 virt_to_phys(void *v)
{
    return (u32)((unsigned long)v - PAGE_OFFSET);
}

static int collides(u32 phys, u32 size)
{
    u32 end = phys + size;
    if (end > KERNEL_DST_PHYS && phys < KERNEL_RES_END) return 1;
    if (end > INITRD_DST_PHYS && phys < INITRD_RES_END) return 1;
    /* Also keep away from first 1 MiB (BIOS/BDA/VGA/EBDA) */
    if (phys < 0x00100000U) return 1;
    return 0;
}

/* e820 entry (Linux x86 boot_params offset 0x2d0, 20 bytes packed) */
struct __attribute__((packed)) e820_entry {
    u64 addr;
    u64 size;
    u32 type;
};

/*
 * Physically contiguous staging block (order 4 = 64 KB, 4 KB aligned):
 *   +0x0000 (4 KB):  boot_params (zero page)
 *   +0x1000 (4 KB):  cmdline (null-terminated)
 *   +0x2000 (4 KB):  PAE pd0 (512 x 8B = 4096B, 2 MiB PSE pages)
 *   +0x3000 (4 KB):  non-PAE pd (1024 x 4B = 4096B, 4 MiB PSE pages)
 *   +0x4000 (4 KB):  trampoline code + GDT + PDPT + stack (top at +0x5000)
 *   +0x5000 (16 KB): k_pages[4096] (phys addrs of kernel payload pages)
 *   +0x9000 (32 KB): i_pages[8192] (phys addrs of initrd pages)
 * Total = 0x11000? Wait: 64 KB = 0x10000, so order 5 = 128 KB (0x20000) gives plenty!
 */
#define STAGE_ORDER  5   /* 128 KB physically contiguous */
#define STAGE_SIZE   (PAGE_SIZE << STAGE_ORDER)

/* Linux x86 Boot Protocol setup_data header (SETUP_DTB = 2) */
struct __attribute__((packed)) x86_setup_data {
    u64 next;
    u32 type;
    u32 len;
};

#define MAX_DTB_SIZE 32768

struct __attribute__((aligned(4096))) kjump_stage {
    u8  boot_params[4096];        /* +0x0000 */
    char cmdline[4096];           /* +0x1000 */
    u64 pae_pd0[512];             /* +0x2000 (4 KB aligned) */
    u32 pse_pd[1024];             /* +0x3000 (4 KB aligned) */
    u64 pae_pdpt[4] __attribute__((aligned(32))); /* +0x4000 (32B aligned) */
    u64 gdt[4]      __attribute__((aligned(8)));  /* +0x4020 */
    u16 gdt_limit;
    u32 gdt_base __attribute__((packed));
    u32 k_count;
    u32 k_tail_bytes;             /* bytes in last kernel page (or 4096) */
    u32 i_count;
    u32 i_tail_bytes;
    u32 kernel_entry;             /* 0x02000000 */
    u32 boot_params_phys;
    u32 stage_phys;
    u32 pae_pdpt_phys;
    u32 pse_pd_phys;
    u32 k_pages_phys;
    u32 i_pages_phys;
    u32 stack_phys;
    u8  tramp_code[2048] __attribute__((aligned(64)));
    u8  tramp_stack[4096] __attribute__((aligned(16)));
    u32 k_pages[MAX_K_PAGES];
    u32 i_pages[MAX_I_PAGES];
    struct x86_setup_data dtb_hdr __attribute__((aligned(16)));
    u8  dtb_data[MAX_DTB_SIZE];
};

static u32 reject_list[MAX_REJECT_PAGES];
static u32 reject_cnt = 0;

static unsigned long alloc_clean_page(void)
{
    int tries;
    for (tries = 0; tries < 2048; tries++) {
        unsigned long v = __get_free_pages(GFP_KERNEL, 0);
        if (!v) return 0;
        u32 p = virt_to_phys((void *)v);
        if (!collides(p, PAGE_SIZE))
            return v;
        if (reject_cnt < MAX_REJECT_PAGES)
            reject_list[reject_cnt++] = (u32)v;
        else
            free_pages(v, 0);
    }
    return 0;
}

static void free_rejects(void)
{
    u32 i;
    for (i = 0; i < reject_cnt; i++)
        free_pages(reject_list[i], 0);
    reject_cnt = 0;
}

/*
 * Parse simple hex/decimal lines from /tmp/kjump/e820:
 *   "<start_hex> <end_hex_inclusive> <type_dec>\n"
 */
static int parse_hex64(const char **pp, u64 *out)
{
    const char *p = *pp;
    u64 v = 0;
    int any = 0;
    while (*p == ' ' || *p == '\t') p++;
    if (p[0] == '0' && (p[1] == 'x' || p[1] == 'X')) p += 2;
    while (1) {
        char c = *p;
        if (c >= '0' && c <= '9') { v = (v << 4) | (u64)(c - '0'); any = 1; }
        else if (c >= 'a' && c <= 'f') { v = (v << 4) | (u64)(c - 'a' + 10); any = 1; }
        else if (c >= 'A' && c <= 'F') { v = (v << 4) | (u64)(c - 'A' + 10); any = 1; }
        else break;
        p++;
    }
    *pp = p;
    *out = v;
    return any;
}

static int load_e820(struct kjump_stage *st)
{
    struct e820_entry *map = (struct e820_entry *)(st->boot_params + 0x2d0);
    u8 *nr_ptr = st->boot_params + 0x1e8;
    void *f = filp_open("/tmp/kjump/e820", 0, 0);
    int n = 0;

    if (!IS_ERR_PTR(f)) {
        char buf[2048];
        int rd = kernel_read(f, 0, buf, sizeof(buf) - 1);
        filp_close(f, 0);
        if (rd > 0) {
            buf[rd] = 0;
            const char *p = buf;
            while (*p && n < MAX_E820) {
                u64 s = 0, e = 0, t = 0;
                while (*p == '\n' || *p == '\r' || *p == ' ' || *p == '\t') p++;
                if (!*p) break;
                if (parse_hex64(&p, &s) && parse_hex64(&p, &e) && parse_hex64(&p, &t)) {
                    if (e >= s) {
                        map[n].addr = s;
                        map[n].size = (e - s) + 1ULL;
                        map[n].type = (u32)t;
                        n++;
                    }
                }
                while (*p && *p != '\n') p++;
            }
        }
    }

    if (n == 0) {
        /* Safe fallback for 1024 MiB x86 / Boxee Box */
        map[0].addr = 0x00000000ULL; map[0].size = 0x0009FC00ULL; map[0].type = 1;
        map[1].addr = 0x0009FC00ULL; map[1].size = 0x00000400ULL; map[1].type = 2;
        map[2].addr = 0x000F0000ULL; map[2].size = 0x00010000ULL; map[2].type = 2;
        map[3].addr = 0x00100000ULL; map[3].size = 0x3FEE0000ULL; map[3].type = 1;
        n = 4;
    }

    *nr_ptr = (u8)n;
    return n;
}

/*
 * Position-independent 32-bit trampoline (copied into st->tramp_code).
 * Called with EBX = st->stage_phys, interrupts disabled, paging still ON.
 *
 * Uses pure PC-relative + EBX-relative addressing so it works both before
 * and after disabling paging!
 */
extern void kjump_trampoline_start(void);
extern void kjump_trampoline_end(void);

/*
 * Offsets inside struct kjump_stage passed in registers/memory:
 * To keep asm 100% immune to C struct padding, we pass a tiny packed struct
 * tramp_args at the very end of the trampoline or in registers!
 * Even simpler: put a packed 32-bit struct at st->tramp_code - 64? No, pass
 * a pointer to a packed struct kjump_regs in EBX!
 */
struct __attribute__((packed)) tramp_info {
    u32 pae_pdpt_phys;     /* +0x00 */
    u32 pse_pd_phys;       /* +0x04 */
    u32 gdt_desc_phys;     /* +0x08 (points to 6-byte lgdt descriptor) */
    u32 stack_phys;        /* +0x0c */
    u32 k_pages_phys;      /* +0x10 */
    u32 k_count;           /* +0x14 */
    u32 k_dst;             /* +0x18 */
    u32 i_pages_phys;      /* +0x1c */
    u32 i_count;           /* +0x20 */
    u32 i_dst;             /* +0x24 */
    u32 boot_params_phys;  /* +0x28 */
    u32 kernel_entry;      /* +0x2c */
    u32 tramp_phys;        /* +0x30 (physical base of kjump_trampoline_start) */
};

__asm__(
".section .text\n"
".align 16\n"
"kjump_trampoline_start:\n"
"    cli\n"
/* Mask 8259 PICs */
"    movb $0xff, %al\n"
"    outb %al, $0x21\n"
"    outb %al, $0xa1\n"
/* Quiesce Boxee CE4100 bus-1 DMA masters (e1000 01:0c.0, TDI EHCI 01:0d.0/.1)
 * by clearing PCI_COMMAND_MASTER so in-flight RX/USB DMA cannot corrupt copied
 * kernel/initrd pages. Leave INTx enabled (PICs are already masked) because
 * legacy drivers like e1000 do not clear PCI_COMMAND_INTX_DISABLE on probe.
 * Verified by PCI VID:DID before touching PCI_COMMAND (no-op on QEMU). */
"    movl $0x80016000, %eax\n"
"    movw $0x0cf8, %dx\n"
"    outl %eax, %dx\n"
"    movw $0x0cfc, %dx\n"
"    inl %dx, %eax\n"
"    cmpl $0x2e6e8086, %eax\n"
"    jne 10f\n"
"    movl $0x80016004, %eax\n"
"    movw $0x0cf8, %dx\n"
"    outl %eax, %dx\n"
"    movw $0x0cfc, %dx\n"
"    inl %dx, %eax\n"
"    andl $0x0000fffb, %eax\n"
"    outl %eax, %dx\n"
"10:\n"
"    movl $0x80016800, %eax\n"
"    movw $0x0cf8, %dx\n"
"    outl %eax, %dx\n"
"    movw $0x0cfc, %dx\n"
"    inl %dx, %eax\n"
"    cmpl $0x0101192e, %eax\n"
"    jne 11f\n"
"    movl $0x80016804, %eax\n"
"    movw $0x0cf8, %dx\n"
"    outl %eax, %dx\n"
"    movw $0x0cfc, %dx\n"
"    inl %dx, %eax\n"
"    andl $0x0000fffb, %eax\n"
"    outl %eax, %dx\n"
"11:\n"
"    movl $0x80016900, %eax\n"
"    movw $0x0cf8, %dx\n"
"    outl %eax, %dx\n"
"    movw $0x0cfc, %dx\n"
"    inl %dx, %eax\n"
"    cmpl $0x0101192e, %eax\n"
"    jne 12f\n"
"    movl $0x80016904, %eax\n"
"    movw $0x0cf8, %dx\n"
"    outl %eax, %dx\n"
"    movw $0x0cfc, %dx\n"
"    inl %dx, %eax\n"
"    andl $0x0000fffb, %eax\n"
"    outl %eax, %dx\n"
"12:\n"
/* EBX = phys addr of tramp_info, EDI = virt addr of tramp_info */
/* Check if PAE is currently enabled (CR4 bit 5) */
"    movl %cr4, %eax\n"
"    testl $0x20, %eax\n"
"    jz 1f\n"
/* PAE ON: load our dual-mapped PAE PDPT into CR3 */
"    movl 0x00(%edi), %eax\n"
"    movl %eax, %cr3\n"
"    jmp 2f\n"
"1:\n"
/* PAE OFF: ensure PSE (CR4 bit 4) is on, load dual-mapped 4MB PSE PD */
"    orl $0x10, %eax\n"
"    movl %eax, %cr4\n"
"    movl 0x04(%edi), %eax\n"
"    movl %eax, %cr3\n"
"2:\n"
/* Compute physical address of label 3f: tramp_phys + (3f - kjump_trampoline_start) */
"    movl 0x30(%edi), %eax\n"
"    addl $(3f - kjump_trampoline_start), %eax\n"
"    jmp *%eax\n"
"3:\n"
/* Now executing at identity-mapped physical EIP! Turn off paging (CR0.PG = 0) */
"    movl %cr0, %eax\n"
"    andl $0x7fffffff, %eax\n"
"    movl %eax, %cr0\n"
"    jmp 4f\n"
"4:\n"
/* Clear CR4.PAE (bit 5) and CR3 so new kernel starts in clean 32-bit flat mode */
"    xorl %eax, %eax\n"
"    movl %eax, %cr3\n"
"    movl %cr4, %eax\n"
"    andl $~0x20, %eax\n"
"    movl %eax, %cr4\n"
/* Load flat 32-bit GDT (EBX = physical addr of tramp_info) */
"    movl 0x08(%ebx), %eax\n"
"    lgdt (%eax)\n"
/* Far-jump to reload CS = 0x10 (flat 4GB code) using push/lret */
"    movl 0x0c(%ebx), %esp\n"
"    movl 0x30(%ebx), %eax\n"
"    addl $(5f - kjump_trampoline_start), %eax\n"
"    pushl $0x10\n"
"    pushl %eax\n"
"    lret\n"
"5:\n"
/* Reload DS, ES, FS, GS, SS = 0x18 (flat 4GB data) */
"    movw $0x18, %ax\n"
"    movw %ax, %ds\n"
"    movw %ax, %es\n"
"    movw %ax, %fs\n"
"    movw %ax, %gs\n"
"    movw %ax, %ss\n"
"    cld\n"
/* Flight-recorder breadcrumb KJ01 + reset 0x00010000 early-RAM log header */
"    movl $0x31304a4b, 0x00018000\n"
"    movl $0x00000000, 0x00018004\n"
"    movl $0x00000000, 0x00018008\n"
"    movl $0x00000000, 0x0001800c\n"
"    movl $0x00000000, 0x00010000\n"
"    movl $0x474f4c42, 0x00010004\n"
/* Quiesce Local APIC to BIOS-reset state (prevents stale timer/ISR vector races) */
"    movl $0x1b, %ecx\n"
"    rdmsr\n"
"    testl $0x800, %eax\n"
"    jz 55f\n"
"    andl $0xfffff000, %eax\n"
"    movl $0x00010000, 0x320(%eax)\n" /* Mask LVT Timer */
"    movl $0x00000000, 0x380(%eax)\n" /* Stop Timer Initial Count */
"    movl $0x00010000, 0x350(%eax)\n" /* Mask LVT LINT0 */
"    movl $0x00010000, 0x360(%eax)\n" /* Mask LVT LINT1 */
"    movl $0x00010000, 0x370(%eax)\n" /* Mask LVT Error */
"    movl $0x00000000, 0x0b0(%eax)\n" /* Drain EOI */
"    movl $0x00000000, 0x0b0(%eax)\n" /* Drain EOI */
"    movl 0x0f0(%eax), %edx\n"
"    andl $~0x100, %edx\n"           /* Soft-disable LAPIC in SVR */
"    movl %edx, 0x0f0(%eax)\n"
"55:\n"
/* Drain any pending 8259 PIC ISR and re-arm 8254 PIT ch0 (periodic ~1kHz)
 * so the new kernel's setup_IO_APIC check_timer() always sees IRQ0 ticks. */
"    movb $0x20, %al\n"
"    outb %al, $0xa0\n"
"    outb %al, $0x20\n"
"    movb $0x34, %al\n"              /* PIT ch0, lo/hi, Mode 2 periodic */
"    outb %al, $0x43\n"
"    movb $0xa9, %al\n"              /* divisor 1193 (0x04a9) ~ 1000 Hz */
"    outb %al, $0x40\n"
"    movb $0x04, %al\n"
"    outb %al, $0x40\n"
/* Copy kernel payload pages -> k_dst */
"    movl 0x10(%ebx), %edx\n"   /* edx = &k_pages[0] */
"    movl 0x14(%ebx), %ebp\n"   /* ebp = k_count */
"    movl 0x18(%ebx), %edi\n"   /* edi = k_dst */
"6:\n"
"    testl %ebp, %ebp\n"
"    jz 7f\n"
"    movl (%edx), %esi\n"
"    movl $1024, %ecx\n"
"    rep movsl\n"
"    addl $4, %edx\n"
"    decl %ebp\n"
"    jmp 6b\n"
"7:\n"
"    movl $0x32304a4b, 0x00018004\n" /* KJ02: kernel payload copied */
/* Copy initrd pages -> i_dst */
"    movl 0x1c(%ebx), %edx\n"   /* edx = &i_pages[0] */
"    movl 0x20(%ebx), %ebp\n"   /* ebp = i_count */
"    movl 0x24(%ebx), %edi\n"   /* edi = i_dst */
"8:\n"
"    testl %ebp, %ebp\n"
"    jz 9f\n"
"    movl (%edx), %esi\n"
"    movl $1024, %ecx\n"
"    rep movsl\n"
"    addl $4, %edx\n"
"    decl %ebp\n"
"    jmp 8b\n"
"9:\n"
"    movl $0x33304a4b, 0x00018008\n" /* KJ03: initrd copied, jumping to bzImage */
/* Linux x86 32-bit Boot Protocol entry:
 *   ESI = phys(boot_params), EBP = EDI = EBX = 0, jmp kernel_entry
 */
"    movl 0x28(%ebx), %esi\n"
"    movl 0x2c(%ebx), %eax\n"
"    xorl %ebp, %ebp\n"
"    xorl %edi, %edi\n"
"    xorl %ebx, %ebx\n"
"    jmp *%eax\n"
"kjump_trampoline_end:\n"
);

static int read_file_to_pages(const char *path, u32 skip_bytes, u32 *pages_phys,
                              u32 max_pages, u32 *out_count, u32 *out_total_bytes)
{
    void *f = filp_open(path, 0, 0);
    unsigned long off = skip_bytes;
    u32 count = 0;
    u32 total = 0;

    if (IS_ERR_PTR(f)) {
        printk("<3>kjump: failed to open %s\n", path);
        return -2;
    }

    while (count < max_pages) {
        unsigned long pg = alloc_clean_page();
        if (!pg) {
            printk("<3>kjump: out of clean pages reading %s (got %u)\n", path, count);
            filp_close(f, 0);
            return -12;
        }
        k_memset((void *)pg, 0, PAGE_SIZE);
        int rd = kernel_read(f, off, (char *)pg, PAGE_SIZE);
        if (rd <= 0) {
            free_pages(pg, 0);
            break;
        }
        pages_phys[count++] = virt_to_phys((void *)pg);
        off += (unsigned long)rd;
        total += (u32)rd;
        if (rd < (int)PAGE_SIZE)
            break;
    }

    filp_close(f, 0);
    *out_count = count;
    *out_total_bytes = total;
    return 0;
}

int init_module(void)
{
    struct kjump_stage *st = 0;
    unsigned long st_virt = 0;
    int tries;

    printk("<6>kjump: Boxee Box DSM-380 x86 warm-jump starting...\n");

    /* Allocate collision-free physically contiguous staging area (128 KB) */
    for (tries = 0; tries < 64; tries++) {
        unsigned long v = __get_free_pages(GFP_KERNEL, STAGE_ORDER);
        if (!v) break;
        u32 p = virt_to_phys((void *)v);
        if (!collides(p, STAGE_SIZE)) {
            st_virt = v;
            break;
        }
        free_pages(v, STAGE_ORDER);
    }
    if (!st_virt) {
        printk("<3>kjump: failed to allocate 128KB staging block\n");
        return -12;
    }
    st = (struct kjump_stage *)st_virt;
    k_memset(st, 0, sizeof(*st));

    /* Read bzImage first 4 KB header */
    void *kf = filp_open("/tmp/kjump/vmlinuz", 0, 0);
    if (IS_ERR_PTR(kf)) {
        printk("<3>kjump: cannot open /tmp/kjump/vmlinuz\n");
        free_pages(st_virt, STAGE_ORDER);
        return -2;
    }
    u8 hdr_buf[4096];
    int hrd = kernel_read(kf, 0, (char *)hdr_buf, sizeof(hdr_buf));
    filp_close(kf, 0);
    if (hrd < 1024 || hdr_buf[0x202] != 'H' || hdr_buf[0x203] != 'd' ||
        hdr_buf[0x204] != 'r' || hdr_buf[0x205] != 'S') {
        printk("<3>kjump: invalid bzImage header (read=%d)\n", hrd);
        free_pages(st_virt, STAGE_ORDER);
        return -22;
    }

    u32 setup_sects = hdr_buf[0x1f1] ? hdr_buf[0x1f1] : 4;
    u32 payload_off = (setup_sects + 1) * 512;
    /* Copy setup_header [0x1f1 .. 0x290] into boot_params */
    k_memcpy(st->boot_params + 0x1f1, hdr_buf + 0x1f1, 0x290 - 0x1f1);

    /* Read kernel protected-mode payload into clean pages */
    u32 k_bytes = 0, i_bytes = 0;
    if (read_file_to_pages("/tmp/kjump/vmlinuz", payload_off, st->k_pages,
                           MAX_K_PAGES, &st->k_count, &k_bytes) != 0) {
        free_rejects();
        free_pages(st_virt, STAGE_ORDER);
        return -5;
    }
    printk("<6>kjump: loaded kernel payload %u bytes (%u pages, off=0x%x)\n",
           k_bytes, st->k_count, payload_off);

    /* Read initrd (optional, but normally present for diskless Alpine) */
    if (read_file_to_pages("/tmp/kjump/initrd", 0, st->i_pages,
                           MAX_I_PAGES, &st->i_count, &i_bytes) != 0) {
        printk("<4>kjump: no /tmp/kjump/initrd, continuing without initrd\n");
        st->i_count = 0;
        i_bytes = 0;
    } else {
        printk("<6>kjump: loaded initrd %u bytes (%u pages)\n", i_bytes, st->i_count);
    }

    free_rejects();

    /* Read cmdline */
    k_memcpy(st->cmdline, "console=ttyS0,115200 rdinit=/init no_timer_check", 49);
    void *cf = filp_open("/tmp/kjump/cmdline", 0, 0);
    if (!IS_ERR_PTR(cf)) {
        int crd = kernel_read(cf, 0, st->cmdline, sizeof(st->cmdline) - 1);
        filp_close(cf, 0);
        if (crd > 0) {
            st->cmdline[crd] = 0;
            while (crd > 0 && (st->cmdline[crd - 1] == '\n' || st->cmdline[crd - 1] == '\r'))
                st->cmdline[--crd] = 0;
        }
    }

    /* Populate boot_params fields */
    st->boot_params[0x210] = 0xFF;  /* type_of_loader = undefined/custom */
    st->boot_params[0x211] |= 0x81; /* loadflags: LOADED_HIGH | CAN_USE_HEAP */
    *(u32 *)(st->boot_params + 0x214) = KERNEL_DST_PHYS; /* code32_start */
    *(u32 *)(st->boot_params + 0x218) = i_bytes ? INITRD_DST_PHYS : 0; /* ramdisk_image */
    *(u32 *)(st->boot_params + 0x21c) = i_bytes; /* ramdisk_size */
    *(u16 *)(st->boot_params + 0x224) = 0xDE00;  /* heap_end_ptr */
    *(u32 *)(st->boot_params + 0x228) = virt_to_phys(st->cmdline); /* cmd_line_ptr */

    /* Optional hardware_subarch (0 = PC/QEMU, 4 = X86_SUBARCH_CE4100) */
    u32 subarch = 0;
    void *sf = filp_open("/tmp/kjump/subarch", 0, 0);
    if (!IS_ERR_PTR(sf)) {
        char sbuf[16];
        int srd = kernel_read(sf, 0, sbuf, sizeof(sbuf) - 1);
        filp_close(sf, 0);
        if (srd > 0 && sbuf[0] >= '0' && sbuf[0] <= '9')
            subarch = (u32)(sbuf[0] - '0');
    }
    *(u32 *)(st->boot_params + 0x23c) = subarch;

    /* Optional Device Tree Blob (SETUP_DTB = 2) for Intel CE4100 */
    u32 dtb_len = 0;
    void *df = filp_open("/tmp/kjump/ce4100.dtb", 0, 0);
    if (!IS_ERR_PTR(df)) {
        int drd = kernel_read(df, 0, (char *)st->dtb_data, MAX_DTB_SIZE);
        filp_close(df, 0);
        if (drd > 64) {
            dtb_len = (u32)drd;
            st->dtb_hdr.next = 0;
            st->dtb_hdr.type = 2; /* SETUP_DTB */
            st->dtb_hdr.len = dtb_len;
            *(u64 *)(st->boot_params + 0x250) = (u64)virt_to_phys(&st->dtb_hdr);
        }
    }

    int n_e820 = load_e820(st);
    printk("<6>kjump: e820=%d subarch=%u dtb=%u cmdline='%s'\n", n_e820, subarch, dtb_len, st->cmdline);

    /* Build dual-mapped PAE page tables (0..1GB identity AND 0xC0000000..0xFFFFFFFF -> 0..1GB) */
    u32 j;
    for (j = 0; j < 512; j++)
        st->pae_pd0[j] = ((u64)j << 21) | 0x83ULL; /* P | RW | PS(2MB) */
    st->pae_pdpt[0] = (u64)virt_to_phys(st->pae_pd0) | 0x01ULL;
    st->pae_pdpt[1] = 0;
    st->pae_pdpt[2] = 0;
    st->pae_pdpt[3] = (u64)virt_to_phys(st->pae_pd0) | 0x01ULL;

    /* Build dual-mapped non-PAE 4MB PSE page directory */
    for (j = 0; j < 768; j++)
        st->pse_pd[j] = (j << 22) | 0x83U;
    for (j = 768; j < 1024; j++)
        st->pse_pd[j] = ((j - 768) << 22) | 0x83U;

    /* Build flat 32-bit GDT (0x10 = 4GB code, 0x18 = 4GB data) */
    st->gdt[0] = 0x0000000000000000ULL;
    st->gdt[1] = 0x0000000000000000ULL;
    st->gdt[2] = 0x00CF9A000000FFFFULL; /* 0x10: ring-0 flat 32-bit code */
    st->gdt[3] = 0x00CF92000000FFFFULL; /* 0x18: ring-0 flat 32-bit data */
    st->gdt_limit = sizeof(st->gdt) - 1;
    st->gdt_base = virt_to_phys(st->gdt);

    /* Copy trampoline code into physically contiguous staging area */
    u32 tramp_len = (u32)((unsigned long)kjump_trampoline_end - (unsigned long)kjump_trampoline_start);
    k_memcpy(st->tramp_code, (const void *)kjump_trampoline_start, tramp_len);

    /* Place tramp_info right after tramp_code (at +1536 inside tramp_code buffer) */
    struct tramp_info *ti = (struct tramp_info *)(st->tramp_code + 1536);
    ti->pae_pdpt_phys    = virt_to_phys(st->pae_pdpt);
    ti->pse_pd_phys      = virt_to_phys(st->pse_pd);
    ti->gdt_desc_phys    = virt_to_phys(&st->gdt_limit);
    ti->stack_phys       = virt_to_phys(st->tramp_stack + sizeof(st->tramp_stack) - 16);
    ti->k_pages_phys     = virt_to_phys(st->k_pages);
    ti->k_count          = st->k_count;
    ti->k_dst            = KERNEL_DST_PHYS;
    ti->i_pages_phys     = virt_to_phys(st->i_pages);
    ti->i_count          = st->i_count;
    ti->i_dst            = INITRD_DST_PHYS;
    ti->boot_params_phys = virt_to_phys(st->boot_params);
    ti->kernel_entry     = KERNEL_DST_PHYS;
    ti->tramp_phys       = virt_to_phys(st->tramp_code);

    printk("<6>kjump: JUMPING! stage=0x%08x tramp=0x%08x entry=0x%08x initrd=0x%08x\n",
           virt_to_phys(st), ti->tramp_phys, KERNEL_DST_PHYS, INITRD_DST_PHYS);

    /* Dry-run mode: verify all allocations, e820, subarch, DTB without jumping */
    void *drf = filp_open("/tmp/kjump/dryrun", 0, 0);
    if (!IS_ERR_PTR(drf)) {
        filp_close(drf, 0);
        printk("<6>kjump: DRYRUN OK — freeing pages and returning cleanly to stock OS!\n");
        for (j = 0; j < st->k_count; j++)
            free_pages(st->k_pages[j] + PAGE_OFFSET, 0);
        for (j = 0; j < st->i_count; j++)
            free_pages(st->i_pages[j] + PAGE_OFFSET, 0);
        free_pages(st_virt, STAGE_ORDER);
        return -11;
    }

    /* Clear NX bit (bit 63) on st->tramp_code's PAE PTE so we can jump to it */
    {
        u32 cr3, cr4;
        u32 va = (u32)(unsigned long)st->tramp_code;
        __asm__ __volatile__ ("movl %%cr3, %0; movl %%cr4, %1" : "=r"(cr3), "=r"(cr4));
        if (cr4 & 0x20U) {
            u64 *pdpt = (u64 *)(unsigned long)((cr3 & ~0x1FU) + PAGE_OFFSET);
            u64 pdpte = pdpt[va >> 30];
            if (pdpte & 1ULL) {
                u64 *pd = (u64 *)(unsigned long)((u32)(pdpte & 0x000FFFFFFFFFF000ULL) + PAGE_OFFSET);
                u32 pdi = (va >> 21) & 0x1FFU;
                if (pd[pdi] & 0x80ULL) {
                    pd[pdi] &= ~(1ULL << 63);
                } else if (pd[pdi] & 1ULL) {
                    u64 *pt = (u64 *)(unsigned long)((u32)(pd[pdi] & 0x000FFFFFFFFFF000ULL) + PAGE_OFFSET);
                    pt[(va >> 12) & 0x1FFU] &= ~(1ULL << 63);
                }
                __asm__ __volatile__ ("invlpg (%0)" :: "r"(va) : "memory");
            }
        }
    }

    /* Point of no return */
    __asm__ __volatile__ (
        "jmp *%%eax\n"
        :
        : "b"(virt_to_phys(ti)), "D"(ti), "a"(st->tramp_code)
        : "memory"
    );

    return 0;
}

void cleanup_module(void)
{
}

/* Exact Linux 2.6.28 struct module layout (size 0x200, name@0x0c, init@0xb4, exit@0x110) */
struct __attribute__((aligned(128))) boxee_module_2628 {
    u8   pad0[0x0c];
    char name[0xa8];
    int  (*init)(void);
    u8   pad1[0x58];
    void (*exit)(void);
    u8   pad2[0x200 - 0x114];
};

__attribute__((section(".gnu.linkonce.this_module"), used))
struct boxee_module_2628 __this_module = {
    .name = "kjump",
    .init = init_module,
    .exit = cleanup_module,
};

__attribute__((section(".modinfo"), used))
static const char __mod_license[]  = "license=GPL";
__attribute__((section(".modinfo"), used))
static const char __mod_vermagic[] = "vermagic=2.6.28 preempt mod_unload PENTIUM4 ";
__attribute__((section(".modinfo"), used))
static const char __mod_depends[]  = "depends=";
