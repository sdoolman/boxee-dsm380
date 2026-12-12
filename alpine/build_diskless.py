#!/usr/bin/env python3
"""
Download Alpine Linux x86 (32-bit) minirootfs + linux-lts kernel/modules
and assemble a self-contained diskless RAM initramfs + vmlinuz-lts in
./alpine/staging/.

Targets both:
  - QEMU i386 emulation (e1000, serial8250, ehci-pci)
  - Real Boxee Box DSM-380 hardware (Intel Atom CE4100: stmmac/dwmac-intel,
    ehci-pci, sdhci-pci, usb-storage)
"""

import argparse
import io
import os
import platform
import re
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path

IS_WIN = platform.system() == "Windows"

PROJ_DIR = Path(__file__).resolve().parent.parent
DL_DIR = PROJ_DIR / "alpine" / "dl"
STAGING_DIR = PROJ_DIR / "alpine" / "staging"

ALPINE_BRANCH = "v3.25"
ALPINE_VERSION = "3.25.0"
MIRROR = "https://dl-cdn.alpinelinux.org/alpine"


def download(url: str, dst: Path) -> Path:
    if dst.exists() and dst.stat().st_size > 0:
        print(f"[alpine] Cached: {dst.name} ({dst.stat().st_size // 1024} KB)")
        return dst
    dst.parent.mkdir(parents=True, exist_ok=True)
    print(f"[alpine] Downloading {url} ...")
    tmp = dst.with_suffix(dst.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "boxee-dsm380-builder/1.0"})
    with urllib.request.urlopen(req, timeout=60) as resp, open(tmp, "wb") as out:
        while True:
            chunk = resp.read(131072)
            if not chunk:
                break
            out.write(chunk)
    tmp.replace(dst)
    print(f"[alpine] Saved {dst.name} ({dst.stat().st_size // 1024} KB)")
    return dst


def find_apk_version(branch: str, pkg_name: str) -> str:
    idx_url = f"{MIRROR}/{branch}/main/x86/APKINDEX.tar.gz"
    idx_path = download(idx_url, DL_DIR / f"APKINDEX-{branch}-main-x86.tar.gz")
    with tarfile.open(idx_path, "r:gz") as tf:
        data = tf.extractfile("APKINDEX").read().decode("utf-8", errors="replace")
    for block in data.split("\n\n"):
        lines = dict(line.split(":", 1) for line in block.splitlines() if ":" in line)
        if lines.get("P") == pkg_name:
            return lines["V"]
    raise RuntimeError(f"{pkg_name} package not found in {branch}/main/x86 APKINDEX")


def win_to_wsl(p: Path) -> str:
    if not IS_WIN:
        return str(p.resolve())
    s = str(p.resolve())
    return f"/mnt/{s[0].lower()}{s[2:].replace(os.sep, '/')}"


def resolve_latest_alpine() -> tuple[str, str]:
    url = f"{MIRROR}/latest-stable/releases/x86/latest-releases.yaml"
    req = urllib.request.Request(url, headers={"User-Agent": "boxee-dsm380-builder/1.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        text = resp.read().decode("utf-8", errors="replace")
    branch, version = None, None
    for block in text.split("\n-\n"):
        if "flavor: alpine-minirootfs" in block:
            m_b = re.search(r"branch:\s*(\S+)", block)
            m_v = re.search(r"version:\s*(\S+)", block)
            if m_b and m_v:
                branch, version = m_b.group(1), m_v.group(1)
                break
    if not branch or not version:
        raise RuntimeError("Could not resolve latest alpine-minirootfs from latest-releases.yaml")
    return branch, version


def main() -> int:
    parser = argparse.ArgumentParser(description="Build diskless Alpine x86 kernel + initramfs")
    parser.add_argument("--branch", default=ALPINE_BRANCH)
    parser.add_argument("--version", default=ALPINE_VERSION)
    parser.add_argument("--latest", action="store_true", help="Auto-resolve latest stable Alpine x86 release")
    args = parser.parse_args()

    if args.latest:
        args.branch, args.version = resolve_latest_alpine()
        print(f"[alpine] Resolved latest stable x86: {args.branch} ({args.version})")

    DL_DIR.mkdir(parents=True, exist_ok=True)
    STAGING_DIR.mkdir(parents=True, exist_ok=True)

    minirootfs_name = f"alpine-minirootfs-{args.version}-x86.tar.gz"
    minirootfs_url = f"{MIRROR}/{args.branch}/releases/x86/{minirootfs_name}"
    minirootfs_path = download(minirootfs_url, DL_DIR / minirootfs_name)

    lts_ver = find_apk_version(args.branch, "linux-lts")
    lts_apk_name = f"linux-lts-{lts_ver}.apk"
    lts_url = f"{MIRROR}/{args.branch}/main/x86/{lts_apk_name}"
    lts_apk_path = download(lts_url, DL_DIR / lts_apk_name)

    extra_apks = []
    for pkg in ("dropbear", "utmps-libs", "skalibs-libs"):
        ver = find_apk_version(args.branch, pkg)
        apk_name = f"{pkg}-{ver}.apk"
        apk_url = f"{MIRROR}/{args.branch}/main/x86/{apk_name}"
        extra_apks.append(download(apk_url, DL_DIR / apk_name))

    # Assemble rootfs + selective kernel modules + diskless /init inside WSL
    # (native Linux filesystem preserves symlinks, permissions, and runs depmod/cpio cleanly)
    wsl_script = f"""
set -euo pipefail
WORK=~/boxee_work/alpine_build
rm -rf "$WORK"
mkdir -p "$WORK/rootfs" "$WORK/lts"

echo "[alpine] Extracting minirootfs..."
tar -xzf {win_to_wsl(minirootfs_path)!r} -C "$WORK/rootfs"

echo "[alpine] Extracting dropbear SSH + runtime libs APKs..."
mkdir -p "$WORK/extra"
for apk in {" ".join(repr(win_to_wsl(p)) for p in extra_apks)}; do
    gzip -dc "$apk" 2>/dev/null | tar -x -i -C "$WORK/extra" 2>/dev/null || true
done
for d in usr lib etc; do
    if [ -d "$WORK/extra/$d" ]; then
        cp -a "$WORK/extra/$d" "$WORK/rootfs/"
    fi
done
mkdir -p "$WORK/rootfs/etc/dropbear" "$WORK/rootfs/var/log"
touch "$WORK/rootfs/var/log/lastlog"

# Set default root password ("boxee") for plain SSH password login
ROOT_HASH=$(openssl passwd -6 "boxee")
sed -i "s|^root:[^:]*:|root:${{ROOT_HASH}}:|" "$WORK/rootfs/etc/shadow"
echo "[alpine] Configured Dropbear SSH (default login: root / boxee)"

echo "[alpine] Extracting linux-lts APK..."
# Alpine APK is concatenated gzip streams (sig + control + data); gzip -dc | tar -i unpacks all
gzip -dc {win_to_wsl(lts_apk_path)!r} 2>/dev/null | tar -x -i -C "$WORK/lts" 2>/dev/null || true

VMLINUZ=$(ls "$WORK/lts/boot/vmlinuz-lts")
KCFG=$(ls "$WORK/lts/boot/config-"*-lts)
KVER=$(basename $(ls -d "$WORK/lts/lib/modules/"*))
echo "[alpine] Kernel version: $KVER"

echo "[alpine] Checking Boxee Box / QEMU kernel config flags:"
for flag in CONFIG_X86_INTEL_CE CONFIG_E1000 CONFIG_STMMAC_ETH CONFIG_STMMAC_PCI CONFIG_DWMAC_INTEL CONFIG_USB_EHCI_PCI CONFIG_USB_STORAGE CONFIG_MMC_SDHCI_PCI CONFIG_SERIAL_8250 CONFIG_DEVTMPFS CONFIG_SQUASHFS CONFIG_OVERLAY_FS CONFIG_HIGHMEM4G CONFIG_HIGHMEM64G; do
    grep -E "^$flag=" "$KCFG" || echo "# $flag not set"
done

cp -f "$VMLINUZ" {win_to_wsl(STAGING_DIR / 'vmlinuz-lts')!r}
cp -f "$KCFG" {win_to_wsl(STAGING_DIR / 'config-lts')!r}

# Copy selected kernel modules + their dependencies via modules.dep
SRC_MOD="$WORK/lts/lib/modules/$KVER"
DST_MOD="$WORK/rootfs/lib/modules/$KVER"
mkdir -p "$DST_MOD"
cp -f "$SRC_MOD/modules.order" "$SRC_MOD/modules.builtin" "$SRC_MOD/modules.builtin.modinfo" "$DST_MOD/" 2>/dev/null || true

python3 - "$SRC_MOD" "$DST_MOD" << 'PYEOF'
import os, shutil, sys

src_mod, dst_mod = sys.argv[1], sys.argv[2]
dep_file = os.path.join(src_mod, 'modules.dep')
dep_map = {{}}
for line in open(dep_file):
    line = line.strip()
    if ':' not in line:
        continue
    k, v = line.split(':', 1)
    dep_map[k.strip()] = [x for x in v.strip().split() if x]

wanted_patterns = [
    '/af_packet.ko',
    '/e1000.ko',
    '/stmmac',
    '/dwmac',
    '/pcs_xpcs',
    '/phylink',
    '/libphy',
    '/mdio',
    '/ehci-hcd',
    '/ehci-pci',
    '/usb-storage',
    '/sd_mod',
    '/scsi_mod',
    '/scsi_common',
    '/sdhci.ko',
    '/sdhci-pci',
    '/mmc_core',
    '/mmc_block',
    '/ext4.ko',
    '/vfat.ko',
    '/fat.ko',
    '/nls_cp437',
    '/nls_iso8859-1',
    '/nls_utf8',
    '/squashfs.ko',
    '/overlay.ko',
    '/loop.ko',
]

selected = set()
queue = []
for mod in dep_map:
    if any(pat in mod for pat in wanted_patterns):
        queue.append(mod)

while queue:
    m = queue.pop()
    if m in selected:
        continue
    selected.add(m)
    for d in dep_map.get(m, []):
        if d not in selected:
            queue.append(d)

total_bytes = 0
for rel in sorted(selected):
    s = os.path.join(src_mod, rel)
    d = os.path.join(dst_mod, rel)
    if os.path.exists(s):
        os.makedirs(os.path.dirname(d), exist_ok=True)
        shutil.copy2(s, d)
        total_bytes += os.path.getsize(s)

# Write filtered modules.dep so busybox modprobe works without full depmod
with open(os.path.join(dst_mod, 'modules.dep'), 'w') as out:
    for rel in sorted(selected):
        deps = ' '.join(dep_map.get(rel, []))
        out.write(f'{{rel}}: {{deps}}\\n')

print(f'[alpine] Bundled {{len(selected)}} kernel modules ({{total_bytes // 1024}} KB)')
PYEOF

# Configure hostname, repositories, and udhcpc script
echo "boxee-alpine" > "$WORK/rootfs/etc/hostname"
cat > "$WORK/rootfs/etc/hosts" << 'EOF'
127.0.0.1 localhost boxee-alpine
::1       localhost boxee-alpine
EOF

mkdir -p "$WORK/rootfs/usr/share/udhcpc"
cat > "$WORK/rootfs/usr/share/udhcpc/default.script" << 'EOF'
#!/bin/sh
case "$1" in
    deconfig)
        ip addr flush dev "$interface" 2>/dev/null || ifconfig "$interface" 0.0.0.0
        ;;
    bound|renew)
        ip addr flush dev "$interface" 2>/dev/null || true
        ip addr add "$ip/$mask" dev "$interface" 2>/dev/null || ifconfig "$interface" "$ip" netmask "$subnet"
        if [ -n "$router" ]; then
            ip route del default 2>/dev/null || true
            for r in $router; do
                ip route add default via "$r" dev "$interface" 2>/dev/null || route add default gw "$r"
                break
            done
        fi
        if [ -n "$dns" ]; then
            : > /etc/resolv.conf
            for d in $dns; do
                echo "nameserver $d" >> /etc/resolv.conf
            done
        fi
        ;;
esac
EOF
chmod +x "$WORK/rootfs/usr/share/udhcpc/default.script"

# Diskless /init
cat > "$WORK/rootfs/init" << 'EOF'
#!/bin/sh
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

mount -t proc proc /proc
mount -t sysfs sysfs /sys
mount -t devtmpfs devtmpfs /dev 2>/dev/null || mount -t tmpfs tmpfs /dev
mkdir -p /dev/pts /dev/shm /run /tmp /mnt
mount -t devpts devpts /dev/pts
mount -t tmpfs -o size=64m tmpfs /tmp
mount -t tmpfs -o size=16m tmpfs /run

hostname -F /etc/hostname 2>/dev/null || hostname boxee-alpine

echo "=== Boxee Box DSM-380 — Alpine Linux x86 (Diskless RAM Mode) ==="
uname -a

# Load essential network & storage modules (works for both QEMU e1000 and CE4100 stmmac)
for mod in af_packet e1000 stmmac-pci dwmac-intel ehci-pci usb-storage sdhci-pci mmc_block ext4 vfat squashfs overlay; do
    modprobe "$mod" 2>/dev/null || true
done

ip link set lo up 2>/dev/null || ifconfig lo 127.0.0.1 up

if [ -d /sys/class/net/eth0 ]; then
    ip link set eth0 up 2>/dev/null || ifconfig eth0 up
    echo "[alpine] Requesting DHCP lease on eth0..."
    if udhcpc -n -q -t 5 -T 2 -i eth0 -s /usr/share/udhcpc/default.script; then
        # Keep lease renewed in background
        udhcpc -b -i eth0 -s /usr/share/udhcpc/default.script >/dev/null 2>&1 &
    else
        # Generic link-local fallback (no hardcoded LAN IP)
        R1=$(( ($(od -An -N1 -tu1 /dev/urandom 2>/dev/null | tr -d ' ') % 250) + 2 ))
        R2=$(( ($(od -An -N1 -tu1 /dev/urandom 2>/dev/null | tr -d ' ') % 250) + 2 ))
        echo "[alpine] DHCP unavailable; assigning fallback link-local 169.254.$R1.$R2/16"
        ip addr add "169.254.$R1.$R2/16" dev eth0 2>/dev/null || ifconfig eth0 "169.254.$R1.$R2" netmask 255.255.0.0
    fi
    ip -4 addr show eth0 2>/dev/null || ifconfig eth0
fi

# Optional diskless persistence: apply boxee.apkovl.tar.gz from any attached USB/SD if present
for dev in /dev/sd[a-z][0-9] /dev/mmcblk0p[0-9]; do
    [ -b "$dev" ] || continue
    if mount -o ro "$dev" /mnt 2>/dev/null; then
        if [ -f /mnt/boxee.apkovl.tar.gz ]; then
            echo "[alpine] Applying persistent overlay from $dev:/boxee.apkovl.tar.gz"
            tar -xzf /mnt/boxee.apkovl.tar.gz -C /
        fi
        umount /mnt
    fi
done

# Start Dropbear SSH server (-R auto-generates host keys in <0.2s on x86 Atom)
if [ -x /usr/sbin/dropbear ]; then
    mkdir -p /etc/dropbear
    /usr/sbin/dropbear -R -p 22
    echo "[alpine] Dropbear SSH listening on port 22 (default: root / boxee)"
fi

echo "ALPINE_DISKLESS_READY"
while true; do
    setsid sh -c 'exec /bin/sh </dev/console >/dev/console 2>&1'
    sleep 1
done
EOF
chmod +x "$WORK/rootfs/init"

echo "[alpine] Packing initramfs-alpine.cpio.gz..."
(cd "$WORK/rootfs" && find . | cpio -H newc -o --quiet | gzip -6 > {win_to_wsl(STAGING_DIR / 'initramfs-alpine.cpio.gz')!r})
ls -lh {win_to_wsl(STAGING_DIR / 'vmlinuz-lts')!r} {win_to_wsl(STAGING_DIR / 'initramfs-alpine.cpio.gz')!r}
"""
    cmd = ["wsl", "bash", "-s"] if IS_WIN else ["bash", "-s"]
    proc = subprocess.run(
        cmd,
        input=wsl_script.replace("\r\n", "\n").encode("utf-8"),
    )
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
