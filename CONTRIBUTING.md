# Contributing to `boxee-dsm380`

Contributions, hardware reports, and kernel/userspace improvements are very welcome!

## Core Safety Rules
1. **Never write to internal CE4100 NAND from Linux 6.12.** Alpine must remain 100% diskless in RAM (`tmpfs /`) so Stock Boxee OS stays intact as an eternal fallback.
2. **Never break the Stock OS escape path.** Any changes to `autoboot.sh`, `to-stock`, or `to-alpine` must preserve the `0x050F0000` RAM mailbox and `/data/alpine/DISABLE` fallback.
3. **Verify in QEMU before touching real hardware.** Always test initramfs and kernel changes offline first.

## Local Checks Before Opening a PR
```bash
# 1. Python syntax check
python3 -m py_compile emu/*.py alpine/*.py kjump/*.py

# 2. ShellCheck on all shell scripts
shellcheck -S warning kjump/kjump_boot.sh installer/install.sh installer/autoboot.sh installer/to-alpine installer/stock-httpd.sh

# 3. Rebuild kjump.ko and verify 2.6.28 ABI
python3 kjump/build.py

# 4. Rebuild diskless Alpine initramfs and boot-test in QEMU
python3 alpine/build_diskless.py
python3 emu/run_qemu.py --mode alpine --timeout 45 --verify-ssh
```

## Pull Requests
- Keep commits focused and well-scoped.
- Document any new kernel config flags in `kernel/ce4100.fragment` and hardware findings in `docs/`.
- Ensure GitHub Actions CI (`Lint Python & Shell`, `Build & Verify kjump.ko`, `Build Diskless Alpine x86 & Boot in QEMU`) passes before merging.
