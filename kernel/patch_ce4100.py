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
