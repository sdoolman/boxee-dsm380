# Architecture & CE4100 Kernel Patches

## Boot & Warm-Jump Flow

```
Stock Boxee OS (Linux 2.6.28, vermagic "2.6.28 preempt mod_unload PENTIUM4 ")
  │  (smbd.config -> /data/alpine/boot.sh -> /data/alpine/autoboot.sh)
  │  1. Reads & clears 16-byte cross-reboot RAM mailbox @ 0x050F0000
  │  2. Checks persistent /data/alpine/DISABLE on NAND
  │  3. Waits for BCM4319 firmware handoff (0a5c:bd16 -> 0a5c:0bdc)
  ▼
/tmp/kjump/ (pure RAM tmpfs)
  ├── vmlinuz        (CE4100 Linux 6.12.34 LTS bzImage, ~9.6 MB, built-in brcmfmac + BPF)
  ├── initrd         (Self-contained diskless Alpine 3.25 x86 initramfs, ~9.5 MB)
  ├── ce4100.dtb     (CE4100 Device Tree Blob)
  ├── kjump.ko       (Freestanding x86-32 warm-jump module, ~6.8 KB)
  └── kjump_boot.sh  (Extracts /proc/iomem -> e820, appends Wi-Fi cpio, quiesces DMA, insmod)
  │
  ▼  kjump.ko: PAE NX clear -> dual-mapped CR3 -> disable PG/PAE -> flat GDT -> copy -> jmp 0x01000000
Alpine Linux 3.25.0 x86 (Linux 6.12.34 LTS, 100% Diskless RAM Mode)
  ├── switch_root onto real tmpfs / (384 MiB, enables native pivot_root for Docker/runc)
  ├── Auto-connects Wi-Fi (wlan0) and/or Ethernet (eth0) via DHCP + background ntpd
  ├── Dropbear SSH (:22) + Browser Control Panel (:2324)
  ├── /usr/bin/to-stock (zero-NAND-write switch back to Stock OS)
  └── Full apk + standard Docker Engine (docker0 bridge + overlay2 + BPF cgroup2)
```

## Cross-Reboot RAM Mailbox (`0x050F0000`) & `ramoops` Reservation

The kernel command line reserves a 1 MiB physical RAM window at `0x05000000`:

```
memmap=1M$0x05000000 ramoops.mem_address=0x05000000 ramoops.mem_size=0x80000 ramoops.console_size=0x40000 ramoops.record_size=0x20000 ramoops.dump_oops=1
```

- **Why `memmap=1M$0x05000000` is mandatory:** Without reserving `0x05000000-0x050fffff` in `e820`, Linux hands pages inside that range to `tmpfs` (e.g. `libcrypto.so.3` during `switch_root`), and the `ramoops` legacy console overwrites executable code with `dmesg` text.
- **Why the mailbox is at `0x050F0000` (not `< 1 MiB`):** CEFDK zeroes low memory below `1 MiB` on warm reset, whereas memory at `80 MiB` (`0x05000000+`) survives warm `reboot -f`. Placing the 16-byte mailbox at `0x050F0000` (`bs=4096 seek=20720`) keeps it inside the reserved `1 MiB` window and well above `ramoops` (`0x05000000-0x0507ffff`).
- **Tokens:**
  - `BOXEE_STOCK_PERM`: Stock clears `0x050F0000`, creates `/data/alpine/DISABLE` using its own native NAND driver (survives cold resets), and stays in Stock OS.
  - `BOXEE_STOCK_ONCE`: Stock clears `0x050F0000`, leaves `DISABLE` absent, and stays in Stock OS for that boot only.

## Linux 6.12.34 LTS CE4100 Patches

All kernel patches live in [`kernel/patch_ce4100.py`](../kernel/patch_ce4100.py) and [`kernel/ce4100.fragment`](../kernel/ce4100.fragment):

1. **Mainline `brcmfmac` for 2009 Broadcom BCM4319 (`0a5c:0bdc`, firmware `4.218.116.0`):**
   - **BCDC v1 framing (`bcdc.c`):** Stock `dhd.ko` firmware uses BCDC v1 (`flags=0x10`, no `data_offset` byte).
   - **Legacy scan fallback (`cfg80211.c`):** Falls back to `BRCMF_C_SCAN` (`50`) / `BRCMF_C_SCAN_RESULTS` (`51`) and accepts `wl_bss_info_t` v108.
   - **FWSUP PSK port authorization (`cfg80211.c`):** Calls `cfg80211_port_authorized()` on FWSUP PSK connect completion so `wpa_supplicant` reaches `COMPLETED`.
   - **Built-in (`CONFIG_BRCMUTIL=y`, `CONFIG_BRCMFMAC=y`):** Eliminates the 180s `request_module("brcmfmac-wcc")` deadlock at early boot.
2. **CE4100 `e1000` 100 Mbps fix:** Fixes upstream `RTL_PHY_CTRL_SPD_100` (`0x200000` → `0x2000`) so `eth0` links cleanly at `100 Mbps Full Duplex`.
3. **USB 2.0 EHCI (`CONFIG_USB_EHCI_ROOT_HUB_TT=y`, `CONFIG_USB_EHCI_TT_NEWSCHED=y`):** Enables the CE4100 TDI integrated root-hub transaction translator so all internal USB devices enumerate cleanly (`1a40:0101` hub, `1915:20d9` RF remote, `058f:6366` SD reader, `0a5c:0bdc` BCM4319 Wi-Fi).
4. **Docker Engine & BPF cgroup2 (`CONFIG_BPF_SYSCALL=y`, `CONFIG_CGROUP_BPF=y`, `CONFIG_NFT_FIB_*=y`, `CONFIG_NETFILTER_XT_MATCH_ADDRTYPE=y`, `CONFIG_BRIDGE_NETFILTER=y`):** Enables standard rootful Docker with `docker0` bridge NAT and full cgroup2 support out of the box.
