# Building & QEMU Verification

## Prerequisites

- **QEMU:** `qemu-system-i386` (Windows or Linux)
- **Python 3**
- **Linux / WSL Ubuntu:** `gcc` (`gcc-multilib` for `kjump.ko`), `binutils`, `cpio`, `gzip`, `squashfs-tools` (`unsquashfs`), `e2fsprogs` (`debugfs`)
- **Stock firmware ISO** (optional, for stock QEMU warm-jump testing): `boxee.iso` (v`1.5.1.23735`)

## Build Steps

```powershell
# 1. (Optional) Extract stock kernel.1 + dlink_boxee_runtime.img for full warm-jump QEMU test
python emu/extract_firmware.py --iso C:\path\to\boxee.iso

# 2. Build diskless Alpine 3.25 x86 initramfs (includes switch_root, /usr/bin/to-stock, /usr/bin/boxee-httpd)
python alpine/build_diskless.py

# 3. Compile freestanding kjump.ko for Stock 2.6.28 ABI (no kernel source tree needed)
python kjump/build.py

# 4. Run end-to-end QEMU warm-jump verification (Stock 2.6.28 -> Diskless Alpine 3.25)
python emu/test_warmjump.py
```

## Direct QEMU Verification

Using Alpine's stock `vmlinuz-lts` (same check run by GitHub Actions CI):

```powershell
python emu/run_qemu.py --mode alpine --timeout 45 --verify-ssh
```

Using the custom CE4100 Linux `6.12.34` kernel (`CONFIG_MATOM=y` requires `-cpu max` for `movbe`):

```powershell
qemu-system-i386 -cpu max -m 512M `
  -kernel alpine/staging_kg/vmlinuz-bpf `
  -initrd alpine/staging/initramfs-alpine.cpio.gz `
  -append 'console=ttyS0 rdinit=/init no_timer_check nokaslr panic=5 reboot=k memmap=1M$0x05000000 ramoops.mem_address=0x05000000 ramoops.mem_size=0x80000 ramoops.console_size=0x40000 ramoops.record_size=0x20000 ramoops.dump_oops=1' `
  -nographic -no-reboot -net none
```

## Building the CE4100 Linux 6.12 LTS Kernel

The GitHub Actions workflow [`.github/workflows/build-ce4100-kernel.yml`](../.github/workflows/build-ce4100-kernel.yml) builds the patched CE4100 kernel with `ccache` caching using:
- [`kernel/ce4100.fragment`](../kernel/ce4100.fragment)
- [`kernel/patch_ce4100.py`](../kernel/patch_ce4100.py)

For rapid local iteration on WSL/Linux, apply `kernel/patch_ce4100.py` to Linux `6.12.34`, merge `kernel/ce4100.fragment` on top of `i386_defconfig`, and run `make ARCH=i386 -j$(nproc) bzImage`.
