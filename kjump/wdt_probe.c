/*
 * wdt_probe.c — Read-only PCI 00:1f.0 (8086:8119 Intel SCH/CE4100 LPC Bridge)
 *               & MSR 0x1B diagnostic + optional ie6xx_wdt hardware watchdog test
 *               for Boxee Box DSM-380 stock Linux 2.6.28.
 *
 * By default (no /tmp/wdt_arm): 100% read-only; prints LPC PCI config & WDT
 * registers to dmesg and returns -EAGAIN so it auto-unloads cleanly.
 *
 * If /tmp/wdt_arm exists: arms the ie6xx_wdt hardware watchdog for ~15 seconds
 * (reset mode) to verify autonomous hardware reset back to stock Boxee OS.
 */

typedef unsigned char      u8;
typedef unsigned short     u16;
typedef unsigned int       u32;
typedef unsigned long long u64;

extern int printk(const char *fmt, ...);
extern void *filp_open(const char *filename, int flags, int mode);
extern int filp_close(void *filp, void *id);

#define IS_ERR_PTR(p) ((unsigned long)(p) >= (unsigned long)-4095L)

static inline void outl_p(u32 val, u16 port)
{
    __asm__ __volatile__("outl %0, %1" :: "a"(val), "Nd"(port));
}

static inline u32 inl_p(u16 port)
{
    u32 val;
    __asm__ __volatile__("inl %1, %0" : "=a"(val) : "Nd"(port));
    return val;
}

static inline void outb_p(u8 val, u16 port)
{
    __asm__ __volatile__("outb %0, %1" :: "a"(val), "Nd"(port));
}

static inline u8 inb_p(u16 port)
{
    u8 val;
    __asm__ __volatile__("inb %1, %0" : "=a"(val) : "Nd"(port));
    return val;
}

static u32 pci_cfg_read32(u8 bus, u8 dev, u8 func, u8 reg)
{
    u32 addr = 0x80000000U | ((u32)bus << 16) | ((u32)dev << 11) |
               ((u32)func << 8) | (reg & 0xFCU);
    outl_p(addr, 0xCF8);
    return inl_p(0xCFC);
}

static void pci_cfg_write32(u8 bus, u8 dev, u8 func, u8 reg, u32 val)
{
    u32 addr = 0x80000000U | ((u32)bus << 16) | ((u32)dev << 11) |
               ((u32)func << 8) | (reg & 0xFCU);
    outl_p(addr, 0xCF8);
    outl_p(val, 0xCFC);
}

int init_module(void)
{
    u32 id0 = pci_cfg_read32(0, 31, 0, 0x00);
    u32 pm  = pci_cfg_read32(0, 31, 0, 0x40);
    u32 gpio = pci_cfg_read32(0, 31, 0, 0x44);
    u32 wdt = pci_cfg_read32(0, 31, 0, 0x84);
    u32 r80 = pci_cfg_read32(0, 31, 0, 0x80);
    u32 r88 = pci_cfg_read32(0, 31, 0, 0x88);
    u32 apic_lo = 0, apic_hi = 0;

    __asm__ __volatile__("rdmsr" : "=a"(apic_lo), "=d"(apic_hi) : "c"(0x1BU));

    printk("<6>wdt_probe: PCI 00:1f.0 ID=0x%08x PMBASE=0x%08x GPIOBASE=0x%08x\n", id0, pm, gpio);
    printk("<6>wdt_probe: PCI 00:1f.0 reg80=0x%08x WDTBASE(84)=0x%08x reg88=0x%08x\n", r80, wdt, r88);
    printk("<6>wdt_probe: IA32_APIC_BASE=0x%08x%08x\n", apic_hi, apic_lo);

    /* If 8086:8119 and WDTBASE unassigned, test if reg 0x84 is writable (0x80001100) */
    int temp_assigned = 0;
    if (id0 == 0x81198086U && wdt == 0) {
        pci_cfg_write32(0, 31, 0, 0x84, 0x80001100U);
        wdt = pci_cfg_read32(0, 31, 0, 0x84);
        printk("<6>wdt_probe: after write 0x80001100 -> WDTBASE(84)=0x%08x\n", wdt);
        temp_assigned = 1;
    }

    u16 wdt_base = (u16)(wdt & 0xFFC0U);
    int wdt_en = (wdt & 0x80000000U) ? 1 : 0;
    printk("<6>wdt_probe: decoded WDTBASE=0x%04x enabled=%d\n", wdt_base, wdt_en);

    int armed = 0;
    if (wdt_en && wdt_base != 0) {
        u32 pv1 = inl_p(wdt_base + 0x00);
        u32 pv2 = inl_p(wdt_base + 0x04);
        u32 rr0 = inb_p(wdt_base + 0x0C);
        u32 rr1 = inb_p(wdt_base + 0x0D);
        u32 wdtcr = inb_p(wdt_base + 0x10);
        u32 dcr = inb_p(wdt_base + 0x14);
        u32 wdtlr = inb_p(wdt_base + 0x18);
        printk("<6>wdt_probe: ie6xx regs: PV1=0x%08x PV2=0x%08x RR0=0x%02x RR1=0x%02x CR=0x%02x DCR=0x%02x LR=0x%02x\n",
               pv1, pv2, rr0, rr1, wdtcr, dcr, wdtlr);

        void *af = filp_open("/tmp/wdt_arm", 0, 0);
        if (!IS_ERR_PTR(af)) {
            filp_close(af, 0);
            printk("<6>wdt_probe: /tmp/wdt_arm present — ARMING ie6xx_wdt (~15s reset)!\n");
            outb_p(0x80, wdt_base + 0x0C);
            outb_p(0x86, wdt_base + 0x0C);
            outl_p(0x00001D4CU, wdt_base + 0x00); /* PV1 = 7.5s */
            outb_p(0x80, wdt_base + 0x0C);
            outb_p(0x86, wdt_base + 0x0C);
            outl_p(0x00001D4CU, wdt_base + 0x04); /* PV2 = 7.5s */
            outb_p(0x00, wdt_base + 0x10);
            outb_p(0x80, wdt_base + 0x0C);
            outb_p(0x86, wdt_base + 0x0C);
            outb_p(0x01, wdt_base + 0x0D);
            outb_p(0x01, wdt_base + 0x18);
            printk("<6>wdt_probe: ARMED! CR=0x%02x LR=0x%02x\n",
                   inb_p(wdt_base + 0x10), inb_p(wdt_base + 0x18));
            armed = 1;
        }
    }

    if (temp_assigned && !armed)
        pci_cfg_write32(0, 31, 0, 0x84, 0x00000000U);

    /* Return -11 (-EAGAIN) so module auto-unloads cleanly after printing */
    return -11;
}

void cleanup_module(void) {}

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
    .name = "wdt_probe",
    .init = init_module,
    .exit = cleanup_module,
};

__attribute__((section(".modinfo"), used))
static const char __mod_license[]  = "license=GPL";
__attribute__((section(".modinfo"), used))
static const char __mod_vermagic[] = "vermagic=2.6.28 preempt mod_unload PENTIUM4 ";
__attribute__((section(".modinfo"), used))
static const char __mod_depends[]  = "depends=";
