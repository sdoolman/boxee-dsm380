#!/usr/bin/env python3
"""
End-to-end QEMU verification:
  1. Boots stock Boxee Box DSM-380 Linux 2.6.28 (kernel.1 + dlink_boxee_runtime.img)
  2. Fetches diskless Alpine 3.25 x86 (vmlinuz-lts + initramfs) + kjump.ko over HTTP
  3. Warm-jumps in RAM from stock 2.6.28 -> Linux 7.3.8-0-lts (Alpine 3.25 diskless)
  4. Verifies DHCP lease (10.0.2.15) and ALPINE_DISKLESS_READY
"""

import shutil
import subprocess
import sys
from pathlib import Path

PROJ_DIR = Path(__file__).resolve().parent.parent
STAGING = PROJ_DIR / "alpine" / "staging"
KJUMP = PROJ_DIR / "kjump"


def main() -> int:
    for f in ("kjump.ko", "kjump_boot.sh"):
        shutil.copy2(KJUMP / f, STAGING / f)

    cmd = [
        sys.executable,
        str(PROJ_DIR / "emu" / "run_qemu.py"),
        "--mode", "stock",
        "--serve-dir", str(STAGING),
        "--timeout", "35",
        "--log", str(PROJ_DIR / "emu" / "warmjump_test.log"),
        "--cmd", (
            "ifconfig eth0 10.0.2.15 netmask 255.255.255.0 up; "
            "route add default gw 10.0.2.2; "
            "mkdir -p /tmp/kjump && cd /tmp/kjump && "
            "wget -q -O vmlinuz http://10.0.2.2:{HTTP_PORT}/vmlinuz-lts && "
            "wget -q -O initrd http://10.0.2.2:{HTTP_PORT}/initramfs-alpine.cpio.gz && "
            "wget -q -O kjump.ko http://10.0.2.2:{HTTP_PORT}/kjump.ko && "
            "wget -q -O kjump_boot.sh http://10.0.2.2:{HTTP_PORT}/kjump_boot.sh && "
            "sh kjump_boot.sh"
        ),
        "--expect", "ALPINE_DISKLESS_READY",
    ]
    return subprocess.call(cmd)


if __name__ == "__main__":
    raise SystemExit(main())
