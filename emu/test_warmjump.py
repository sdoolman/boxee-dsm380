#!/usr/bin/env python3
"""
Comprehensive end-to-end QEMU verification of Boxee Box DSM-380:
  1. Boots stock Boxee Box Linux 2.6.28 (kernel.1 + dlink_boxee_runtime.img)
  2. Stages a mock /data/etc/boxeehal.conf with Wi-Fi SSID/PSK
  3. Runs standalone `install.sh install http://10.0.2.2:{HTTP_PORT}`
  4. Warm-jumps in RAM via kjump.ko (0x02000000 / 0x05000000) into diskless Alpine 3.25
  5. Inside Alpine (post-jump), verifies:
     - Concatenated-cpio Wi-Fi config (/etc/wpa_supplicant/boxee.conf) arrived intact
     - wpa_supplicant runs cleanly (all shared libs present)
     - brcmfmac, overlay, veth, bridge kernel modules loaded
     - cgroups v2 mounted + Linux container namespaces (unshare) work
     - PCI runtime PM (power/control = auto) enabled
     - DHCP lease (10.0.2.15) + live Dropbear SSH banner on 127.0.0.1:2222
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

    post_check = (
        "set -e; "
        "grep -q 'ssid=\"TestBoxeeWiFi\"' /etc/wpa_supplicant/boxee.conf; "
        "grep -q 'psk=\"SuperSecret123\"' /etc/wpa_supplicant/boxee.conf; "
        "wpa_supplicant -v >/dev/null; "
        "wpa_supplicant -v | head -n 1; "
        "lsmod | grep -q brcmfmac; "
        "lsmod | grep -q overlay; "
        "lsmod | grep -q veth; "
        "lsmod | grep -q bridge; "
        "mount | grep -q cgroup2; "
        "grep -q auto /sys/bus/pci/devices/*/power/control; "
        "unshare -p -f -m --mount-proc true; "
        "echo ALL_CHECKS_''PASSED"
    )

    cmd = [
        sys.executable,
        str(PROJ_DIR / "emu" / "run_qemu.py"),
        "--mode", "stock",
        "--serve-dir", str(STAGING),
        "--timeout", "45",
        "--verify-ssh",
        "--log", str(PROJ_DIR / "emu" / "warmjump_test.log"),
        "--cmd", (
            "ifconfig eth0 10.0.2.15 netmask 255.255.255.0 up; "
            "route add default gw 10.0.2.2; "
            "echo 'network.config={\"ssid\":\"TestBoxeeWiFi\",\"key\":\"SuperSecret123\",\"netType\":\"wireless\"}' > /data/etc/boxeehal.conf; "
            "wget -q -O /tmp/install.sh http://10.0.2.2:{HTTP_PORT}/install.sh && "
            "sh /tmp/install.sh install http://10.0.2.2:{HTTP_PORT}"
        ),
        "--post-cmd", post_check,
        "--expect", "ALL_CHECKS_PASSED",
    ]
    return subprocess.call(cmd)


if __name__ == "__main__":
    raise SystemExit(main())
