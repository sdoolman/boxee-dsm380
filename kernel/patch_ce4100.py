#!/usr/bin/env python3
"""
Apply Boxee Box DSM-380 (Intel Atom CE4100) kernel patches to Linux 6.12 source tree.

Fix 1: arch/x86/kernel/apic/io_apic.c — check_timer() NULL dereference on non-ACPI CE4100.
  When booting with X86_SUBARCH_CE4100 (subarch=4) + Device Tree (ce4100.dtb) and NO ACPI,
  dtb_ioapic_setup() registers IOAPIC[0..1] in dynamic OF IRQ domains without mapping legacy
  ISA IRQ 0. check_timer() then calls irqd_cfg(irq_get_irq_data(0)) -> NULL and immediately
  dereferences cfg->vector (NULL + 0x04), panicking at t=0.005s.
  Guard check_timer() so it returns cleanly when irq_data/data/cfg is NULL, leaving both
  CE4100 IOAPICs (0xfec00000 and 0xbffff000) active for PCI/USB/Ethernet OF IRQs.
"""
import sys
from pathlib import Path

src = Path(sys.argv[1])
io_apic = src / "arch/x86/kernel/apic/io_apic.c"
text = io_apic.read_text(encoding="utf-8")

old = """\tstruct irq_data *irq_data = irq_get_irq_data(0);
\tstruct mp_chip_data *data = irq_data->chip_data;
\tstruct irq_cfg *cfg = irqd_cfg(irq_data);
\tint node = cpu_to_node(0);
\tint apic1, pin1, apic2, pin2;
\tint no_pin1 = 0;

\tif (!global_clock_event)
\t\treturn;"""

new = """\tstruct irq_data *irq_data = irq_get_irq_data(0);
\tstruct mp_chip_data *data = irq_data ? irq_data->chip_data : NULL;
\tstruct irq_cfg *cfg = irq_data ? irqd_cfg(irq_data) : NULL;
\tint node = cpu_to_node(0);
\tint apic1, pin1, apic2, pin2;
\tint no_pin1 = 0;

\tif (!global_clock_event || !irq_data || !data || !cfg) {
\t\tpr_info("..TIMER: skipping legacy IRQ0 check (no IO-APIC legacy IRQ0 mapping)\\n");
\t\treturn;
\t}"""

if old not in text:
    # Print surrounding lines for diagnostics
    idx = text.find("check_timer(void)")
    sys.stderr.write(f"ERROR: expected snippet not found in {io_apic}\n")
    if idx != -1:
        sys.stderr.write(text[idx:idx+600] + "\n")
    sys.exit(1)

io_apic.write_text(text.replace(old, new, 1), encoding="utf-8")
print(f"[patch_ce4100] Patched {io_apic} (check_timer NULL cfg guard)")

# Fix 2: arch/x86/kernel/early_printk.c — tee early_serial_write into 32 KB
# persistent early-RAM flight recorder at phys 0x00010000..0x00017fff (active
# only when kjump.ko wrote magic "BLOG" = 0x474f4c42 at phys 0x00010004).
ep = src / "arch/x86/kernel/early_printk.c"
ep_text = ep.read_text(encoding="utf-8")
ep_old = """static void early_serial_write(struct console *con, const char *s, unsigned n)
{
\twhile (*s && n-- > 0) {"""
ep_new = """static void early_serial_write(struct console *con, const char *s, unsigned n)
{
\tvolatile u32 *ram_pos = (volatile u32 *)__va(0x00010000);
\tvolatile u32 *ram_mag = (volatile u32 *)__va(0x00010004);
\tchar *ram_buf = (char *)__va(0x00010008);

\tif (*ram_mag == 0x474f4c42U) {
\t\tu32 pos = *ram_pos;
\t\tunsigned i;
\t\tif (pos >= 0x7ff0U)
\t\t\tpos = 0;
\t\tfor (i = 0; i < n && s[i]; i++) {
\t\t\tram_buf[pos++] = s[i];
\t\t\tif (pos >= 0x7ff0U)
\t\t\t\tpos = 0;
\t\t}
\t\t*ram_pos = pos;
\t\treturn;
\t}
\twhile (*s && n-- > 0) {"""

if ep_old not in ep_text:
    idx = ep_text.find("early_serial_write")
    sys.stderr.write(f"ERROR: expected early_serial_write snippet not found in {ep}\n")
    if idx != -1:
        sys.stderr.write(ep_text[idx:idx+400] + "\n")
    sys.exit(1)

ep.write_text(ep_text.replace(ep_old, ep_new, 1), encoding="utf-8")
print(f"[patch_ce4100] Patched {ep} (0x00010000 early-RAM flight recorder)")

# Fix 3: arch/x86/platform/ce4100/falconfalls.dts — real Boxee Box DSM-380
# uses TransDimension TDI 192e:0101 EHCI controllers at 01:0d.0 and 01:0d.1
# rather than Intel reference 8086:2e70. Add pci192e,0101 compatible entries.
dts = src / "arch/x86/platform/ce4100/falconfalls.dts"
if dts.exists():
    import re
    dts_text = dts.read_text(encoding="utf-8")
    dts_new, n = re.subn(
        r'compatible = "pci8086,2e70[^"]*";',
        'compatible = "pci192e,0101.4", "pci192e,0101", "pci8086,2e70.2", "pci8086,2e70", "pciclass0c0320", "pciclass0c03";',
        dts_text,
    )
    if n:
        dts.write_text(dts_new, encoding="utf-8")
        print(f"[patch_ce4100] Patched {dts} ({n} USB EHCI nodes -> added pci192e,0101)")
    else:
        print(f"[patch_ce4100] NOTE: usb compatible pattern not found in {dts}; leaving unchanged")

# Fix 4: drivers/net/ethernet/intel/e1000/e1000_hw.h — upstream typo!
# RTL_PHY_CTRL_SPD_100 is defined as 0x200000 instead of 0x2000 (BMCR bit 13).
# Because phy_data is u16, `phy_data & 0x200000` is ALWAYS 0, forcing Boxee Box's
# Realtek RTL8201N 10/100 PHY MAC side to 10 Mbps while the PHY links at 100 Mbps!
e1k_h = src / "drivers/net/ethernet/intel/e1000/e1000_hw.h"
e1k_text = e1k_h.read_text(encoding="utf-8")
old_spd = "#define RTL_PHY_CTRL_SPD_100    0x200000 /* Force 100Mb */"
new_spd = "#define RTL_PHY_CTRL_SPD_100    0x2000   /* Force 100Mb (fix u16 typo 0x200000) */"
if old_spd not in e1k_text:
    sys.stderr.write(f"ERROR: expected RTL_PHY_CTRL_SPD_100 typo not found in {e1k_h}\n")
    sys.exit(1)
e1k_h.write_text(e1k_text.replace(old_spd, new_spd, 1), encoding="utf-8")
print(f"[patch_ce4100] Patched {e1k_h} (RTL_PHY_CTRL_SPD_100: 0x200000 -> 0x2000)")
