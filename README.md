# Boxee Box DSM-380 Modernization — Diskless Alpine Linux (`x86`)

Non-destructive modernization port for the **D-Link Boxee Box (DSM-380)** (Intel Atom CE4100 "Sodaville", 32-bit `i386`, 1 GB DDR3 RAM, 1 GB NAND).

Instead of flashing NAND or fighting rev-2 ("hatung") CEFDK kernel signatures, this project warm-jumps in RAM from the stock Boxee Linux `2.6.28` kernel directly into a modern **diskless Alpine Linux 3.25 (`x86`, Linux 7.3 LTS)** using a freestanding `kjump.ko` kernel module. Power-cycling always returns cleanly to the stock OS.

## Architecture

```
Stock Boxee OS (Linux 2.6.28, vermagic "2.6.28 preempt mod_unload PENTIUM4 ")
  │  (Root entry on real box via /data/etc/hostname -> /etc/init.d/boxeehal)
  ▼
/tmp/kjump/ (pure RAM tmpfs, ~14 MB total)
  ├── vmlinuz        (Alpine linux-lts bzImage, ~8.9 MB)
  ├── initrd         (Self-contained diskless Alpine 3.25 x86 initramfs, ~5.1 MB)
  ├── kjump.ko       (Freestanding x86-32 warm-jump module, ~6.8 KB)
  └── kjump_boot.sh  (Extracts live /proc/iomem -> e820, quiesces eth0, insmod)
  │
  ▼  kjump.ko: PAE NX clear -> dual-mapped CR3 -> disable PG/PAE -> flat GDT -> copy -> jmp 0x01000000
Alpine Linux 3.25.0 x86 (Linux 7.3.8-0-lts, 100% Diskless RAM Mode)
  ├── DHCP on eth0 (with generic 169.254.x.y link-local fallback)
  ├── Full apk package manager in RAM (~950 MB free RAM)
  └── Optional persistence: auto-applies boxee.apkovl.tar.gz from USB/SD if present
```

## Quickstart (QEMU Emulation)

Prerequisites: Windows QEMU (`qemu-system-i386`), Python 3, WSL Ubuntu (`gcc`, `unsquashfs`, `debugfs`), and stock `boxee.iso` (v`1.5.1.23735`).

```powershell
# 1. Extract stock kernel.1 + dlink_boxee_runtime.img and build minimal QEMU initrd
python emu/extract_firmware.py --iso C:\Users\stavd\Downloads\boxee.iso

# 2. Download Alpine 3.25 x86 minirootfs + linux-lts and pack diskless initramfs
python alpine/build_diskless.py

# 3. Compile freestanding kjump.ko for stock 2.6.28 (no kernel source tree needed)
python kjump/build.py

# 4. Run end-to-end QEMU warm-jump verification (Stock 2.6.28 -> Diskless Alpine 3.25)
python emu/test_warmjump.py
```

Interactive QEMU sessions:
```powershell
python emu/run_qemu.py --mode stock    # Stock Boxee 2.6.28 + dlink_boxee_runtime.img
python emu/run_qemu.py --mode alpine   # Direct boot diskless Alpine 3.25 x86
```

## Real Hardware Notes (Next Phase)

Inspecting Alpine's stock `config-7.3.8-0-lts` revealed two important hardware flags for physical Boxee Box (Intel Atom CE4100):
- `CONFIG_E1000=m`, `CONFIG_DWMAC_INTEL=m`, `CONFIG_USB_EHCI_PCI=m`, `CONFIG_USB_STORAGE=m`, `CONFIG_MMC_SDHCI_PCI=m`, and `CONFIG_HIGHMEM4G=y` are **enabled**.
- `CONFIG_X86_INTEL_CE` and `CONFIG_STMMAC_PCI` are **not set** in Alpine's generic `linux-lts`.

Before deploying to the physical DSM-380, we will check `lspci -nn` on the real box (via Boxee+Hacks shell) and, if needed, compile a CE4100-enabled Linux LTS kernel (`CONFIG_X86_INTEL_CE=y`, `CONFIG_STMMAC_PCI=y`) while keeping the exact same diskless Alpine 3.25 userspace and `kjump.ko` loader.
