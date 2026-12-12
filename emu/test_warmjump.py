#!/usr/bin/env python3
"""
End-to-end QEMU verification of the complete Boxee Box DSM-380 flow:
  1. Boots stock Boxee Box Linux 2.6.28 (kernel.1 + dlink_boxee_runtime.img)
  2. Runs standalone `install.sh install http://10.0.2.2:{HTTP_PORT}` (which stages
     vmlinuz-lts, initramfs-alpine.cpio.gz, kjump.ko, kjump_boot.sh, autoboot.sh
     into /data/alpine/, writes the standalone /data/etc/hostname hook, and runs autoboot.sh)
  3. Warm-jumps in RAM from stock 2.6.28 -> Linux 7.3.8-0-lts (Alpine 3.25 diskless)
  4. Verifies DHCP lease (10.0.2.15), ALPINE_DISKLESS_READY, and live Dropbear SSH
     banner on 127.0.0.1:2222 (forwarded to guest port 22).
"""

import shutil
import subprocess
import sys
from pathlib import Path

PROJ_DIR = Path(__file__).resolve().parent.parent
STAGING = PROJ_DIR / "alpine" / "staging"
KJUMP = PROJ_DIR / "kjump"
INSTALLER = PROJ_DIR / "installer"


def main() -> int:
    for src in (
        KJUMP / "kjump.ko",
        KJUMP / "kjump_boot.sh",
        INSTALLER / "install.sh",
        INSTALLER / "autoboot.sh",
    ):
        shutil.copy2(src, STAGING / src.name)

    cmd = [
        sys.executable,
        str(PROJ_DIR / "emu" / "run_qemu.py"),
        "--mode", "stock",
        "--serve-dir", str(STAGING),
        "--timeout", "40",
        "--verify-ssh",
        "--log", str(PROJ_DIR / "emu" / "warmjump_test.log"),
        "--cmd", (
            "ifconfig eth0 10.0.2.15 netmask 255.255.255.0 up; "
            "route add default gw 10.0.2.2; "
            "wget -q -O /tmp/install.sh http://10.0.2.2:{HTTP_PORT}/install.sh && "
            "sh /tmp/install.sh install http://10.0.2.2:{HTTP_PORT}"
        ),
        "--expect", "ALPINE_DISKLESS_READY",
    ]
    return subprocess.call(cmd)


if __name__ == "__main__":
    raise SystemExit(main())
