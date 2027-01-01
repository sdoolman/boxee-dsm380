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


def load_apkindex(branch: str) -> dict[str, dict]:
    idx_url = f"{MIRROR}/{branch}/main/x86/APKINDEX.tar.gz"
    idx_path = download(idx_url, DL_DIR / f"APKINDEX-{branch}-main-x86.tar.gz")
    with tarfile.open(idx_path, "r:gz") as tf:
        data = tf.extractfile("APKINDEX").read().decode("utf-8", errors="replace")
    by_name: dict[str, dict] = {}
    provides: dict[str, str] = {}
    for block in data.split("\n\n"):
        d = dict(line.split(":", 1) for line in block.splitlines() if ":" in line)
        name = d.get("P")
        if not name:
            continue
        by_name[name] = d
        provides[name] = name
        for prov in d.get("p", "").split():
            key = re.split(r"[=<>~]", prov, maxsplit=1)[0]
            provides.setdefault(key, name)
    return {"by_name": by_name, "provides": provides}


def resolve_apks(index: dict, roots: list[str]) -> list[tuple[str, str]]:
    """Resolve package names + transitive shared-lib dependencies from APKINDEX."""
    by_name = index["by_name"]
    provides = index["provides"]
    # Already present in alpine-minirootfs
    skip = {"musl", "busybox", "busybox-binsh", "alpine-baselayout", "alpine-baselayout-data", "libcrypto3", "libssl3", "zlib", "apk-tools", "ca-certificates-bundle"}
    seen: set[str] = set()
    queue = list(roots)
    result: list[tuple[str, str]] = []
    while queue:
        pkg = queue.pop(0)
        if pkg in seen or pkg in skip:
            continue
        seen.add(pkg)
        info = by_name.get(pkg)
        if not info:
            raise RuntimeError(f"Package {pkg} not found in APKINDEX")
        result.append((pkg, info["V"]))
        for dep in info.get("D", "").split():
            if dep.startswith("!"):
                continue
            key = re.split(r"[=<>~]", dep, maxsplit=1)[0]
            # Follow shared library deps (so:*) and explicit package deps
            target = provides.get(key)
            if target and target not in seen and target not in skip:
                if key.startswith("so:") or target in ("libnl3", "dbus-libs", "pcsc-lite-libs", "utmps-libs", "skalibs-libs"):
                    queue.append(target)
    return result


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
    parser.add_argument(
        "--ce4100-modules",
        default="",
        help="Optional modules-ce4100.tar.gz to bundle CE4100 Linux 6.12 brcmfmac/thermal modules",
    )
    args = parser.parse_args()

    if args.latest:
        args.branch, args.version = resolve_latest_alpine()
        print(f"[alpine] Resolved latest stable x86: {args.branch} ({args.version})")

    DL_DIR.mkdir(parents=True, exist_ok=True)
    STAGING_DIR.mkdir(parents=True, exist_ok=True)

    minirootfs_name = f"alpine-minirootfs-{args.version}-x86.tar.gz"
    minirootfs_url = f"{MIRROR}/{args.branch}/releases/x86/{minirootfs_name}"
    minirootfs_path = download(minirootfs_url, DL_DIR / minirootfs_name)

    apk_index = load_apkindex(args.branch)
    lts_ver = apk_index["by_name"]["linux-lts"]["V"]
    lts_apk_name = f"linux-lts-{lts_ver}.apk"
    lts_url = f"{MIRROR}/{args.branch}/main/x86/{lts_apk_name}"
    lts_apk_path = download(lts_url, DL_DIR / lts_apk_name)

    extra_pkgs = resolve_apks(apk_index, ["dropbear", "wpa_supplicant", "wireless-regdb"])
    print(f"[alpine] Resolved userland APKs: {', '.join(f'{p}-{v}' for p, v in extra_pkgs)}")
    extra_apks = []
    for pkg, ver in extra_pkgs:
        apk_name = f"{pkg}-{ver}.apk"
        apk_url = f"{MIRROR}/{args.branch}/main/x86/{apk_name}"
        extra_apks.append(download(apk_url, DL_DIR / apk_name))

    # Assemble rootfs + selective kernel modules + diskless /init inside WSL
    # (native Linux filesystem preserves symlinks, permissions, and runs depmod/cpio cleanly)
    ce4100_mods_wsl = repr(win_to_wsl(Path(args.ce4100_modules))) if args.ce4100_modules else "''"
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
for d in bin sbin usr lib etc; do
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
    '/brcmfmac',
    '/brcmutil',
    '/rt2800usb',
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
    '/fuse.ko',
    '/veth.ko',
    '/bridge.ko',
    '/tun.ko',
    '/nf_tables.ko',
    '/nft_ct.ko',
    '/nft_nat.ko',
    '/nft_masq.ko',
    '/ip_tables.ko',
    '/iptable_nat.ko',
    '/iptable_filter.ko',
    '/xt_MASQUERADE.ko',
    '/xt_conntrack.ko',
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

# Optional CE4100 Linux 6.12 modules (brcmfmac BCDC v1 + legacy WLC_SCAN + thermal)
CE4100_MODS_TAR={ce4100_mods_wsl}
if [ -n "$CE4100_MODS_TAR" ] && [ -f "$CE4100_MODS_TAR" ]; then
    echo "[alpine] Bundling CE4100 kernel modules from $CE4100_MODS_TAR..."
    rm -rf "$WORK/ce_mods"
    mkdir -p "$WORK/ce_mods"
    tar -xzf "$CE4100_MODS_TAR" -C "$WORK/ce_mods"
    CE_KVER=$(basename "$(ls -d "$WORK/ce_mods/lib/modules/"* | head -n 1)")
    CE_DST="$WORK/rootfs/lib/modules/$CE_KVER"
    mkdir -p "$CE_DST"
    cp -a "$WORK/ce_mods/lib/modules/$CE_KVER/." "$CE_DST/"
    if command -v depmod >/dev/null 2>&1; then
        depmod -b "$WORK/rootfs" "$CE_KVER" 2>/dev/null || true
    fi
    echo "[alpine] Bundled CE4100 modules for $CE_KVER ($(du -sh "$CE_DST" | awk '{{print $1}}'))"
fi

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

# Front Boxee LED controller via PIC microcontroller on /dev/ttyS1 (9600 8N1)
mkdir -p "$WORK/rootfs/usr/bin"
cat > "$WORK/rootfs/usr/bin/boxee-led" << 'EOF'
#!/bin/sh
# Usage: boxee-led green|yellow|red|off
DEV=/dev/ttyS1
[ -c "$DEV" ] || exit 0
stty -F "$DEV" 9600 -brkint -icrnl -imaxbel -opost -onlcr -isig -icanon -iexten -echo 2>/dev/null || true
case "${{1:-green}}" in
    green)
        printf '\252\00650010051' > "$DEV" 2>/dev/null || true
        usleep 80000 2>/dev/null || true
        printf '\252\006500264B6' > "$DEV" 2>/dev/null || true
        ;;
    yellow|amber)
        printf '\252\006500364B7' > "$DEV" 2>/dev/null || true
        ;;
    red)
        printf '\252\00650020052' > "$DEV" 2>/dev/null || true
        usleep 80000 2>/dev/null || true
        printf '\252\006500164B5' > "$DEV" 2>/dev/null || true
        ;;
    off)
        printf '\252\00650030053' > "$DEV" 2>/dev/null || true
        ;;
esac
EOF
chmod +x "$WORK/rootfs/usr/bin/boxee-led"

# Minimal browser HTTP control panel on port 2324 (served via busybox nc -ll -p 2324 -e)
cat > "$WORK/rootfs/usr/bin/boxee-httpd" << 'EOF'
#!/bin/sh
read -r METHOD REQPATH PROTO || exit 0
REQPATH=$(printf '%s' "$REQPATH" | tr -d '\r')
METHOD=$(printf '%s' "$METHOD" | tr -d '\r')
while IFS= read -r HDR; do
    HDR=$(printf '%s' "$HDR" | tr -d '\r')
    [ -z "$HDR" ] && break
done

send_resp() {{
    CTYPE="$1"
    BODY="$2"
    LEN=$(printf '%s' "$BODY" | wc -c)
    printf 'HTTP/1.1 200 OK\r\nContent-Type: %s\r\nContent-Length: %s\r\nConnection: close\r\n\r\n%s' "$CTYPE" "$LEN" "$BODY"
}}

case "$METHOD $REQPATH" in
    "GET /status")
        UP=$(uptime | sed 's/^ *//')
        send_resp "text/plain; charset=utf-8" "$(printf 'os=alpine\nkernel=%s\nuptime=%s\n' "$(uname -r)" "$UP")"
        ;;
    "POST /stock-once")
        send_resp "text/html; charset=utf-8" '<!doctype html><html><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><meta http-equiv=refresh content="50;url=/"><title>Boxee Switch</title><style>body{{font-family:system-ui,sans-serif;background:#111;color:#eee;max-width:480px;margin:48px auto;padding:0 16px;text-align:center}}.badge{{display:inline-block;padding:4px 12px;border-radius:999px;background:#ca8a04;color:#111;font-weight:700}}.spin{{width:44px;height:44px;margin:24px auto;border:4px solid #2c2c2e;border-top-color:#eab308;border-radius:50%;animation:r 1s linear infinite}}@keyframes r{{to{{transform:rotate(360deg)}}}}</style></head><body><span class=badge>SWITCHING</span><div class=spin></div><h2>Booting Stock Boxee OS (One-Shot)...</h2><p style="color:#a1a1aa">LED is yellow during transition. Waiting for Stock OS to come online...</p><script>setTimeout(function p(){{fetch("/status").then(r=>r.text()).then(t=>{{if(t.indexOf("os=stock")>=0)location.href="/";else setTimeout(p,2000)}}).catch(()=>setTimeout(p,2000))}},12000);</script></body></html>'
        nohup sh -c 'sleep 1; /usr/bin/to-stock --once' </dev/null >/dev/null 2>&1 &
        ;;
    "POST /stock")
        send_resp "text/html; charset=utf-8" '<!doctype html><html><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><meta http-equiv=refresh content="50;url=/"><title>Boxee Switch</title><style>body{{font-family:system-ui,sans-serif;background:#111;color:#eee;max-width:480px;margin:48px auto;padding:0 16px;text-align:center}}.badge{{display:inline-block;padding:4px 12px;border-radius:999px;background:#ca8a04;color:#111;font-weight:700}}.spin{{width:44px;height:44px;margin:24px auto;border:4px solid #2c2c2e;border-top-color:#eab308;border-radius:50%;animation:r 1s linear infinite}}@keyframes r{{to{{transform:rotate(360deg)}}}}</style></head><body><span class=badge>SWITCHING</span><div class=spin></div><h2>Booting Stock Boxee OS (Persistent)...</h2><p style="color:#a1a1aa">LED is yellow during transition. Waiting for Stock OS to come online...</p><script>setTimeout(function p(){{fetch("/status").then(r=>r.text()).then(t=>{{if(t.indexOf("os=stock")>=0)location.href="/";else setTimeout(p,2000)}}).catch(()=>setTimeout(p,2000))}},12000);</script></body></html>'
        nohup sh -c 'sleep 1; /usr/bin/to-stock' </dev/null >/dev/null 2>&1 &
        ;;
    *)
        UP=$(uptime | sed 's/^ *//')
        MEM=$(free -m | awk '/^Mem:/{{print $7 " MiB avail / " $2 " MiB"}}')
        KVER=$(uname -r)
        HTML="<!doctype html><html><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><title>Boxee Box — Alpine</title><style>body{{font-family:system-ui,sans-serif;background:#111;color:#eee;max-width:480px;margin:36px auto;padding:0 16px}}h1{{font-size:1.4rem;margin:8px 0}}.badge{{display:inline-block;padding:4px 12px;border-radius:999px;background:#16a34a;color:#fff;font-weight:700;font-size:.85rem}}.card{{background:#1c1c1e;border:1px solid #2c2c2e;border-radius:12px;padding:18px;margin:16px 0}}button{{width:100%;padding:12px;margin:8px 0;border:0;border-radius:8px;font-size:1rem;font-weight:600;cursor:pointer}}.once{{background:#eab308;color:#111}}.perm{{background:#3f3f46;color:#fff}}.meta{{color:#a1a1aa;font-size:.9rem;line-height:1.5}}</style></head><body><span class=badge>ALPINE LINUX</span><h1>Boxee Box DSM-380</h1><div class=card><div class=meta>Kernel: $KVER<br>RAM: $MEM<br>Uptime: $UP</div></div><div class=card><form method=POST action=/stock-once><button class=once type=submit>Switch to Stock OS (One-Shot)</button></form><form method=POST action=/stock><button class=perm type=submit>Switch to Stock OS (Persistent)</button></form></div></body></html>"
        send_resp "text/html; charset=utf-8" "$HTML"
        ;;
esac
EOF
chmod +x "$WORK/rootfs/usr/bin/boxee-httpd"

# Cross-reboot RAM mailbox helper (0x050F0000 = 4 KiB slot inside memmap=1M$0x05000000,
# well above 1 MiB so CEFDK warm-reboot does not zero it, and above ramoops 0x05000000..0x0507ffff).
# Installed in /usr/bin so it is in Dropbear's default non-interactive SSH PATH.
cat > "$WORK/rootfs/usr/bin/to-stock" << 'EOF'
#!/bin/sh
# Switch Boxee Box DSM-380 from Alpine Linux back to Stock Boxee OS via the
# reserved cross-reboot RAM mailbox at physical address 0x050F0000.
# Zero NAND writes from Linux 6.12 — stock 2.6.28 persists /data/alpine/DISABLE
# using its own native NAND driver when BOXEE_STOCK_PERM is received.
#
# Usage:
#   to-stock              Persistent switch to stock OS (survives cold resets)
#   to-stock --once       One-shot switch to stock OS (next reboot returns to Alpine)
#   to-stock --status     Read current 16-byte RAM mailbox value
#   to-stock --no-reboot  Write mailbox token without rebooting (for testing)
set -e
trap "" HUP

MAILBOX_BLK=20720  # 20720 * 4096 = 84869120 = 0x050F0000
TOKEN="BOXEE_STOCK_PERM"
DO_REBOOT=1

for arg in "$@"; do
    case "$arg" in
        --once|-1)
            TOKEN="BOXEE_STOCK_ONCE"
            ;;
        --no-reboot|--dry-run)
            DO_REBOOT=0
            ;;
        --status)
            VAL=$(dd if=/dev/mem bs=4096 skip=$MAILBOX_BLK count=1 2>/dev/null | head -c 16 | tr -cd 'A-Za-z0-9_')
            echo "mailbox@0x050F0000=${{VAL:-<empty>}}"
            exit 0
            ;;
        -h|--help)
            sed -n '2,12p' "$0" | sed 's/^#//'
            exit 0
            ;;
        *)
            echo "Unknown option: $arg (use --once, --status, or --help)" >&2
            exit 1
            ;;
    esac
done

if [ ! -c /dev/mem ]; then
    echo "ERROR: /dev/mem not available" >&2
    exit 1
fi

printf '%s' "$TOKEN" | dd of=/dev/mem bs=4096 seek=$MAILBOX_BLK count=1 conv=notrunc 2>/dev/null
CHECK=$(dd if=/dev/mem bs=4096 skip=$MAILBOX_BLK count=1 2>/dev/null | head -c 16 | tr -cd 'A-Za-z0-9_')
if [ "$CHECK" != "$TOKEN" ]; then
    echo "ERROR: RAM mailbox verify failed (got '$CHECK', expected '$TOKEN')" >&2
    exit 1
fi

if [ "$TOKEN" = "BOXEE_STOCK_ONCE" ]; then
    echo "[to-stock] Armed one-shot boot to Stock Boxee OS (next reboot returns to Alpine)."
else
    echo "[to-stock] Armed persistent boot to Stock Boxee OS (survives cold resets)."
fi

if [ "$DO_REBOOT" -eq 1 ]; then
    /usr/bin/boxee-led yellow 2>/dev/null || true
    # Wake any runtime-suspended PCI devices before warm reboot so stock 2.6.28
    # brings up eth1 (Wi-Fi) and eth0 cleanly.
    for pm in /sys/bus/pci/devices/*/power/control; do
        [ -w "$pm" ] && echo on > "$pm" 2>/dev/null || true
    done
    sync
    echo "[to-stock] Rebooting into Stock Boxee OS..."
    reboot -f
fi
EOF
chmod +x "$WORK/rootfs/usr/bin/to-stock"

# Diskless /init
cat > "$WORK/rootfs/init" << 'EOF'
#!/bin/sh
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

# Move off kernel initramfs rootfs onto a real tmpfs so pivot_root() works
# natively for container runtimes (crun) and rootless networking (pasta).
if [ -z "${{BOXEE_SWITCHED_ROOT:-}}" ]; then
    mount -t proc proc /proc 2>/dev/null || true
    if mount -t tmpfs -o size=384m,mode=0755 tmpfs /mnt 2>/dev/null; then
        mkdir -p /mnt/proc /mnt/sys /mnt/dev /mnt/mnt
        for entry in /*; do
            [ "$entry" = "/proc" ] && continue
            [ "$entry" = "/mnt" ] && continue
            [ "$entry" = "/sys" ] && continue
            [ "$entry" = "/dev" ] && continue
            cp -a "$entry" /mnt/ 2>/dev/null || true
        done
        umount /proc 2>/dev/null || true
        export BOXEE_SWITCHED_ROOT=1
        exec switch_root /mnt /init "$@"
    fi
fi

mount -t proc proc /proc
mount -t sysfs sysfs /sys
mount -t devtmpfs devtmpfs /dev 2>/dev/null || mount -t tmpfs tmpfs /dev
mkdir -p /dev/pts /dev/shm /dev/net /run /tmp /mnt /sys/fs/cgroup /var/run/wpa_supplicant
chmod 1777 /dev/shm 2>/dev/null || true
[ -c /dev/net/tun ] || mknod /dev/net/tun c 10 200 2>/dev/null || true
chmod 666 /dev/net/tun 2>/dev/null || true
mount -t devpts devpts /dev/pts
mount -t tmpfs -o size=256m tmpfs /tmp
mount -t tmpfs -o size=16m tmpfs /run
mount -t cgroup2 none /sys/fs/cgroup 2>/dev/null || true

hostname -F /etc/hostname 2>/dev/null || hostname boxee-alpine

echo "=== Boxee Box DSM-380 — Alpine Linux x86 (Diskless RAM Mode) ==="
uname -a

# Power optimization: enable PCI runtime PM on all devices (verified live on CE4100)
for pm in /sys/bus/pci/devices/*/power/control; do
    [ -w "$pm" ] && echo auto > "$pm" 2>/dev/null || true
done

# Load network, Wi-Fi (BCM4319/RT5370), storage, and container modules
# (On custom CE4100 kernels brcmutil/brcmfmac/brcmfmac-wcc are built in.)
for mod in af_packet e1000 ehci-pci usb-storage rt2800usb sdhci-pci mmc_block ext4 vfat squashfs overlay veth bridge tun; do
    modprobe "$mod" 2>/dev/null || true
done

# Ensure BCM4319 (0a5c:0bdc) binds after brcmfmac-wcc registers its fwvid vendor ops
if [ ! -d /sys/class/net/wlan0 ] && [ -d /sys/bus/usb/drivers/brcmfmac ]; then
    for u in /sys/bus/usb/devices/*; do
        [ -f "$u/idVendor" ] || continue
        if [ "$(cat "$u/idVendor" 2>/dev/null)" = "0a5c" ] && [ "$(cat "$u/idProduct" 2>/dev/null)" = "0bdc" ]; then
            IF="$(basename "$u"):1.0"
            if [ -d "$u/$IF" ] && [ ! -e "$u/$IF/driver" ]; then
                echo "$IF" > /sys/bus/usb/drivers/brcmfmac/bind 2>/dev/null || true
            fi
        fi
    done
fi

ip link set lo up 2>/dev/null || ifconfig lo 127.0.0.1 up

# Wi-Fi bringup if /etc/wpa_supplicant/boxee.conf was handed off via kjump
GOT_NET=0
if [ -f /etc/wpa_supplicant/boxee.conf ] && [ -x /sbin/wpa_supplicant -o -x /usr/sbin/wpa_supplicant ]; then
    WPA_BIN=$(command -v wpa_supplicant)
    # Wait briefly for USB Wi-Fi (brcmfmac / rt2800usb) to register wlan0
    w=0
    while [ ! -d /sys/class/net/wlan0 ] && [ $w -lt 25 ]; do
        usleep 200000 2>/dev/null || sleep 1
        w=$((w+1))
    done
    if [ -d /sys/class/net/wlan0 ]; then
        echo "[alpine] Bringing up Wi-Fi wlan0 via $WPA_BIN..."
        ip link set wlan0 up 2>/dev/null || ifconfig wlan0 up
        "$WPA_BIN" -B -i wlan0 -c /etc/wpa_supplicant/boxee.conf -D nl80211 >/tmp/wpa.log 2>&1
        # Wait briefly for WPA2-PSK FWSUP association before requesting DHCP
        if command -v wpa_cli >/dev/null 2>&1; then
            aw=0
            while [ $aw -lt 15 ]; do
                ST=$(wpa_cli -i wlan0 status 2>/dev/null | grep '^wpa_state=' | cut -d= -f2)
                [ "$ST" = "COMPLETED" ] && break
                sleep 1
                aw=$((aw+1))
            done
            echo "[alpine] Wi-Fi state after ${{aw}}s: ${{ST:-unknown}}"
        fi
        if udhcpc -n -q -t 10 -T 2 -i wlan0 -s /usr/share/udhcpc/default.script; then
            GOT_NET=1
            udhcpc -b -i wlan0 -s /usr/share/udhcpc/default.script >/dev/null 2>&1 &
        fi
        ip -4 addr show wlan0 2>/dev/null || ifconfig wlan0
    else
        echo "[alpine] Wi-Fi config staged, but no wlan0 detected yet"
    fi
fi

if [ -d /sys/class/net/eth0 ]; then
    ip link set eth0 up 2>/dev/null || ifconfig eth0 up
    echo "[alpine] Requesting DHCP lease on eth0..."
    if udhcpc -n -q -t 5 -T 2 -i eth0 -s /usr/share/udhcpc/default.script; then
        GOT_NET=1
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

# Sync system clock in background (DSM-380 has no RTC battery, so TLS/apk needs NTP)
if [ "$GOT_NET" -eq 1 ] && command -v ntpd >/dev/null 2>&1; then
    ntpd -n -q -p pool.ntp.org >/dev/null 2>&1 &
fi

# Diagnostic dump + auto-reboot back to stock OS if test mode failed to get network
if grep -q "boxee_test=1" /proc/cmdline; then
    {{
        echo "=== BOXEE ALPINE DIAG ==="
        uname -a
        echo "=== CMDLINE ==="; cat /proc/cmdline
        echo "=== LSMOD ==="; lsmod
        echo "=== USB ==="; for u in /sys/bus/usb/devices/*/idVendor; do [ -f "$u" ] && d=$(dirname "$u") && echo "$(basename "$d") $(cat "$d/idVendor"):$(cat "$d/idProduct") $(cat "$d/product" 2>/dev/null)"; done
        echo "=== PCI ==="; for p in /sys/bus/pci/devices/*; do [ -d "$p" ] && echo "$(basename "$p") $(cat "$p/vendor"):$(cat "$p/device") drv=$(basename "$(readlink "$p/driver" 2>/dev/null)" 2>/dev/null)"; done
        echo "=== NET ==="; ip -4 addr 2>/dev/null || ifconfig -a
        echo "=== WPA LOG ==="; cat /tmp/wpa.log 2>/dev/null || true
        echo "=== DMESG ==="; dmesg
    }} > /tmp/boxee_diag.log 2>&1

    # Wait briefly for USB storage (/dev/sda1) to finish enumerating before saving diag log
    dw=0
    while [ ! -b /dev/sda1 ] && [ ! -b /dev/sda ] && [ ! -b /dev/mmcblk0p1 ] && [ $dw -lt 10 ]; do
        sleep 1
        dw=$((dw+1))
    done

    for dev in /dev/sd[a-z][0-9] /dev/sd[a-z] /dev/mmcblk0p[0-9]; do
        [ -b "$dev" ] || continue
        if mount -t vfat -o rw "$dev" /mnt 2>/dev/null || mount -o rw "$dev" /mnt 2>/dev/null; then
            cp -f /tmp/boxee_diag.log /mnt/boxee_diag.log 2>/dev/null || true
            sync
            umount /mnt
            echo "[alpine] Wrote /boxee_diag.log to $dev"
            break
        fi
    done

    if [ "$GOT_NET" -eq 0 ]; then
        echo "[alpine] boxee_test=1 and no network lease — auto-rebooting to stock OS in 3s..."
        sleep 3
        reboot -f
    fi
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

# Start browser HTTP control panel on port 2324
if [ -x /usr/bin/boxee-httpd ]; then
    nc -ll -p 2324 -e /usr/bin/boxee-httpd >/dev/null 2>&1 &
    echo "[alpine] HTTP control panel listening on port 2324"
fi

# Signal healthy Alpine ready state via green front LED
/usr/bin/boxee-led green 2>/dev/null || true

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
