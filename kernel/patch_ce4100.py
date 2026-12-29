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

# Fix 5: drivers/net/wireless/broadcom/brcm80211/brcmfmac/bcdc.c — BCDC v1 support
# Boxee Box's 2009 BCM4319 firmware (4.218.116.0) speaks BCDC protocol version 1
# (flags=0x10, no data_offset header byte), confirmed by disassembling stock dhd.ko.
bcdc_c = src / "drivers/net/wireless/broadcom/brcm80211/brcmfmac/bcdc.c"
bcdc_text = bcdc_c.read_text(encoding="utf-8")
bcdc_replacements = [
    (
        "\tstruct brcmf_fws_info *fws;\n};",
        "\tstruct brcmf_fws_info *fws;\n\tu8 proto_ver;\n};",
    ),
    (
        "\th = (struct brcmf_proto_bcdc_header *)(pktbuf->data);\n\n\th->flags = (BCDC_PROTO_VER << BCDC_FLAG_VER_SHIFT);",
        "\th = (struct brcmf_proto_bcdc_header *)(pktbuf->data);\n\n\th->flags = (((struct brcmf_bcdc *)drvr->proto->pd)->proto_ver << BCDC_FLAG_VER_SHIFT);",
    ),
    (
        "\tstruct brcmf_proto_bcdc_header *h;\n\tstruct brcmf_if *tmp_if;\n\n\tbrcmf_dbg(BCDC, \"Enter\\n\");",
        "\tstruct brcmf_bcdc *bcdc = drvr->proto->pd;\n\tstruct brcmf_proto_bcdc_header *h;\n\tstruct brcmf_if *tmp_if;\n\tu8 ver;\n\n\tbrcmf_dbg(BCDC, \"Enter\\n\");",
    ),
    (
        "\tif (((h->flags & BCDC_FLAG_VER_MASK) >> BCDC_FLAG_VER_SHIFT) !=\n\t    BCDC_PROTO_VER) {\n\t\tbphy_err(drvr, \"%s: non-BCDC packet received, flags 0x%x\\n\",\n\t\t\t brcmf_ifname(tmp_if), h->flags);\n\t\treturn -EBADE;\n\t}",
        "\tver = (h->flags & BCDC_FLAG_VER_MASK) >> BCDC_FLAG_VER_SHIFT;\n\tif (ver != BCDC_PROTO_VER && ver != 1) {\n\t\tbphy_err(drvr, \"%s: non-BCDC packet received, flags 0x%x\\n\",\n\t\t\t brcmf_ifname(tmp_if), h->flags);\n\t\treturn -EBADE;\n\t}\n\tif (ver == 1)\n\t\tbcdc->proto_ver = 1;",
    ),
    (
        "\tskb_pull(pktbuf, BCDC_HEADER_LEN);\n\tif (do_fws)\n\t\tbrcmf_fws_hdrpull(tmp_if, h->data_offset << 2, pktbuf);\n\telse\n\t\tskb_pull(pktbuf, h->data_offset << 2);",
        "\tskb_pull(pktbuf, BCDC_HEADER_LEN);\n\tif (ver == 2) {\n\t\tif (do_fws)\n\t\t\tbrcmf_fws_hdrpull(tmp_if, h->data_offset << 2, pktbuf);\n\t\telse\n\t\t\tskb_pull(pktbuf, h->data_offset << 2);\n\t}",
    ),
    (
        "\tif (flags & BCDC_DCMD_ERROR)\n\t\t*fwerr = le32_to_cpu(msg->status);\ndone:",
        "\tif (flags & BCDC_DCMD_ERROR)\n\t\t*fwerr = le32_to_cpu(msg->status);\n\telse if (buf && cmd == 262 && len >= 7 && strnstr(buf, \"BCM4319\", len))\n\t\tbcdc->proto_ver = 1;\ndone:",
    ),
    (
        "\tbcdc = kzalloc(sizeof(*bcdc), GFP_ATOMIC);\n\tif (!bcdc)\n\t\tgoto fail;",
        "\tbcdc = kzalloc(sizeof(*bcdc), GFP_ATOMIC);\n\tif (!bcdc)\n\t\tgoto fail;\n\tbcdc->proto_ver = BCDC_PROTO_VER;",
    ),
]
for old_s, new_s in bcdc_replacements:
    if old_s not in bcdc_text:
        sys.stderr.write(f"ERROR: expected snippet not found in {bcdc_c}:\n{old_s}\n")
        sys.exit(1)
    bcdc_text = bcdc_text.replace(old_s, new_s, 1)
bcdc_c.write_text(bcdc_text, encoding="utf-8")
print(f"[patch_ce4100] Patched {bcdc_c} (BCDC v1 support for BCM4319)")

# Fix 6: drivers/net/wireless/broadcom/brcm80211/brcmfmac/cfg80211.c — legacy
# BRCMF_C_SCAN / BRCMF_C_SCAN_RESULTS fallback when firmware lacks 'escan' (-EBADE)
# plus allow wl_bss_info_t version 108 used by 2009 BCM4319 (4.218.116.0).
cfg_c = src / "drivers/net/wireless/broadcom/brcm80211/brcmfmac/cfg80211.c"
cfg_text = cfg_c.read_text(encoding="utf-8")
cfg_replacements = [
    (
        "\terr = brcmf_fil_iovar_data_set(ifp, \"escan\", params, params_size);\n\tif (err) {\n\t\tif (err == -EBUSY)\n\t\t\tbrcmf_dbg(INFO, \"system busy : escan canceled\\n\");\n\t\telse\n\t\t\tbphy_err(drvr, \"error (%d)\\n\", err);\n\t}",
        "\terr = brcmf_fil_iovar_data_set(ifp, \"escan\", params, params_size);\n\tif (err == -EBADE || err == -EOPNOTSUPP) {\n\t\tstruct brcmf_scan_params_le *sp = &params->params_le;\n\t\tint sp_len = params_size - offsetof(struct brcmf_escan_params_le, params_le);\n\t\tbrcmf_dbg(SCAN, \"escan unsupported (%d), falling back to legacy WLC_SCAN\\n\", err);\n\t\terr = brcmf_fil_cmd_data_set(ifp, BRCMF_C_SCAN, sp, sp_len);\n\t\tif (!err)\n\t\t\tcfg->escan_info.escan_state = WL_ESCAN_STATE_SCANNING | 0x40000000;\n\t\telse\n\t\t\tbphy_err(drvr, \"legacy WLC_SCAN error (%d)\\n\", err);\n\t} else if (err) {\n\t\tif (err == -EBUSY)\n\t\t\tbrcmf_dbg(INFO, \"system busy : escan canceled\\n\");\n\t\telse\n\t\t\tbphy_err(drvr, \"error (%d)\\n\", err);\n\t}",
    ),
    (
        "\t/* Arm scan timeout timer */\n\tmod_timer(&cfg->escan_timeout,\n\t\t  jiffies + msecs_to_jiffies(BRCMF_ESCAN_TIMER_INTERVAL_MS));",
        "\t/* Arm scan timeout timer (shorter for legacy WLC_SCAN polling) */\n\tmod_timer(&cfg->escan_timeout,\n\t\t  jiffies + msecs_to_jiffies((cfg->escan_info.escan_state & 0x40000000) ? 2500 : BRCMF_ESCAN_TIMER_INTERVAL_MS));",
    ),
    (
        "\tbss_list = (struct brcmf_scan_results *)cfg->escan_info.escan_buf;\n\tif (bss_list->count != 0 &&\n\t    bss_list->version != BRCMF_BSS_INFO_VERSION) {",
        "\tbss_list = (struct brcmf_scan_results *)cfg->escan_info.escan_buf;\n\tif (bss_list->count != 0 &&\n\t    bss_list->version != BRCMF_BSS_INFO_VERSION &&\n\t    bss_list->version != 108) {",
    ),
    (
        "static void brcmf_cfg80211_escan_timeout_worker(struct work_struct *work)\n{\n\tstruct brcmf_cfg80211_info *cfg =\n\t\t\tcontainer_of(work, struct brcmf_cfg80211_info,\n\t\t\t\t     escan_timeout_work);\n\n\tbrcmf_inform_bss(cfg);\n\tbrcmf_notify_escan_complete(cfg, cfg->escan_info.ifp, true, true);\n}",
        "static void brcmf_cfg80211_escan_timeout_worker(struct work_struct *work)\n{\n\tstruct brcmf_cfg80211_info *cfg =\n\t\t\tcontainer_of(work, struct brcmf_cfg80211_info,\n\t\t\t\t     escan_timeout_work);\n\n\tif (cfg->escan_info.escan_state & 0x40000000) {\n\t\tstruct brcmf_scan_results *res = (struct brcmf_scan_results *)cfg->escan_info.escan_buf;\n\t\ts32 err;\n\t\tcfg->escan_info.escan_state &= ~0x40000000;\n\t\tres->buflen = BRCMF_DCMD_MAXLEN;\n\t\tres->version = BRCMF_BSS_INFO_VERSION;\n\t\tres->count = 0;\n\t\terr = brcmf_fil_cmd_data_get(cfg->escan_info.ifp, BRCMF_C_SCAN_RESULTS,\n\t\t\t\t\t     cfg->escan_info.escan_buf, BRCMF_DCMD_MAXLEN);\n\t\tbrcmf_dbg(SCAN, \"legacy WLC_SCAN_RESULTS err=%d count=%u ver=%u\\n\", err, res->count, res->version);\n\t\tif (!err)\n\t\t\tbrcmf_inform_bss(cfg);\n\t\tbrcmf_notify_escan_complete(cfg, cfg->escan_info.ifp, false, false);\n\t\treturn;\n\t}\n\tbrcmf_inform_bss(cfg);\n\tbrcmf_notify_escan_complete(cfg, cfg->escan_info.ifp, true, true);\n}",
    ),
    (
        "\t\tcfg80211_connect_done(ndev, &conn_params, GFP_KERNEL);\n\t\tbrcmf_dbg(CONN, \"Report connect result - connection %s\\n\",\n\t\t\t  completed ? \"succeeded\" : \"failed\");",
        "\t\tcfg80211_connect_done(ndev, &conn_params, GFP_KERNEL);\n\t\tif (completed && profile->use_fwsup == BRCMF_PROFILE_FWSUP_PSK) {\n\t\t\tcfg80211_port_authorized(ndev, profile->bssid, NULL, 0, GFP_KERNEL);\n\t\t\tbrcmf_dbg(CONN, \"Report port authorized (FWSUP PSK)\\n\");\n\t\t}\n\t\tbrcmf_dbg(CONN, \"Report connect result - connection %s\\n\",\n\t\t\t  completed ? \"succeeded\" : \"failed\");",
    ),
]
for old_s, new_s in cfg_replacements:
    if old_s not in cfg_text:
        sys.stderr.write(f"ERROR: expected snippet not found in {cfg_c}:\n{old_s}\n")
        sys.exit(1)
    cfg_text = cfg_text.replace(old_s, new_s, 1)
cfg_c.write_text(cfg_text, encoding="utf-8")
print(f"[patch_ce4100] Patched {cfg_c} (legacy WLC_SCAN fallback + BSS info v108 for BCM4319)")
