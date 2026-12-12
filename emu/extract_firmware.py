#!/usr/bin/env python3
"""
Extract stock Boxee Box DSM-380 firmware components from boxee.iso
and build the minimal initrd.cpio.gz needed to boot stock kernel.1 +
dlink_boxee_runtime.img in QEMU i386.

Runs unsquashfs/debugfs inside WSL and places output in ./firmware/
(which is gitignored).
"""

import argparse
import os
import subprocess
import sys
from pathlib import Path

PROJ_DIR = Path(__file__).resolve().parent.parent
FW_DIR = PROJ_DIR / "firmware"


def win_to_wsl(p: Path) -> str:
    s = str(p.resolve())
    drive = s[0].lower()
    rest = s[2:].replace("\\", "/")
    return f"/mnt/{drive}{rest}"


def main() -> int:
    parser = argparse.ArgumentParser(description="Extract boxee.iso for QEMU emulation")
    parser.add_argument(
        "--iso",
        default=r"C:\Users\stavd\Downloads\boxee.iso",
        help="Path to Boxee Box firmware image (boxee.iso)",
    )
    args = parser.parse_args()

    iso_path = Path(args.iso)
    if not iso_path.exists():
        print(f"ERROR: ISO not found: {iso_path}", file=sys.stderr)
        return 1

    FW_DIR.mkdir(parents=True, exist_ok=True)
    iso_wsl = win_to_wsl(iso_path)
    fw_wsl = win_to_wsl(FW_DIR)

    wsl_py = f"""
import gzip, os, shutil, subprocess

iso_wsl = {iso_wsl!r}
fw_wsl = {fw_wsl!r}
work = os.path.expanduser('~/boxee_work')
iso_dir = os.path.join(work, 'iso')
rootfs_dir = os.path.join(work, 'rootfs')
runtime_img = os.path.join(work, 'dlink_boxee_runtime.img')

os.makedirs(work, exist_ok=True)

if not os.path.exists(os.path.join(iso_dir, 'normal.img')):
    print('[extract] Unpacking boxee.iso SquashFS...')
    subprocess.run(['rm', '-rf', iso_dir], check=True)
    subprocess.run(['unsquashfs', '-d', iso_dir, iso_wsl], check=True, stdout=subprocess.DEVNULL)

if not os.path.exists(runtime_img):
    print('[extract] Extracting dlink_boxee_runtime.img from normal.img...')
    subprocess.run(
        ['debugfs', '-R', f'dump /dlink_boxee_runtime.img {{runtime_img}}', os.path.join(iso_dir, 'normal.img')],
        check=True, stderr=subprocess.DEVNULL,
    )

if not os.path.exists(os.path.join(rootfs_dir, 'bin/busybox')):
    print('[extract] Unpacking dlink_boxee_runtime.img...')
    subprocess.run(['rm', '-rf', rootfs_dir], check=True)
    subprocess.run(['unsquashfs', '-d', rootfs_dir, runtime_img], check=True, stdout=subprocess.DEVNULL)

for src, name in [
    (os.path.join(iso_dir, 'kernel.1'), 'kernel.1'),
    (os.path.join(iso_dir, 'kernel.2'), 'kernel.2'),
    (runtime_img, 'dlink_boxee_runtime.img'),
]:
    dst = os.path.join(fw_wsl, name)
    if not os.path.exists(dst) or os.path.getsize(dst) != os.path.getsize(src):
        print(f'[extract] Copying {{name}} -> {{dst}}')
        shutil.copy2(src, dst)

# Build minimal initrd.cpio.gz from stock static busybox
busybox_data = open(os.path.join(rootfs_dir, 'bin/busybox'), 'rb').read()
init_script = b'''#!/bin/busybox sh
/bin/busybox mount -t proc proc /proc
/bin/busybox mount -t sysfs sysfs /sys
echo "[initrd] Waiting for /sys/block/sda (dlink_boxee_runtime.img)..."
i=0
while [ ! -d /sys/block/sda ] && [ $i -lt 50 ]; do
    /bin/busybox usleep 100000
    i=$((i+1))
done
if [ ! -d /sys/block/sda ]; then
    echo "[initrd] ERROR: /sys/block/sda not found!"
    exec /bin/busybox sh
fi
/bin/busybox mkdir -p /newroot
/bin/busybox mount -t squashfs -o ro /dev/sda /newroot || exec /bin/busybox sh
if [ -d /sys/block/sdb ]; then
    /bin/busybox mount /dev/sdb /newroot/data
else
    /bin/busybox mount -t tmpfs -o size=32m tmpfs /newroot/data
    /bin/busybox mkdir -p /newroot/data/etc /newroot/data/.boxee /newroot/data/.persistent
    echo "boxeebox" > /newroot/data/etc/hostname
fi
/bin/busybox mount -t tmpfs -o size=8m tmpfs /newroot/dev
/bin/busybox mknod -m 600 /newroot/dev/console c 5 1
/bin/busybox mknod -m 666 /newroot/dev/null c 1 3
/bin/busybox mknod -m 660 /newroot/dev/ttyS0 c 4 64
/bin/busybox umount /proc
/bin/busybox umount /sys
echo "[initrd] Starting stock Boxee Box 2.6.28 userspace (system_setup + network + osal)..."
exec /bin/busybox chroot /newroot /bin/sh -c '
/etc/init.d/system_setup start
/etc/init.d/network start
/etc/init.d/osal start
echo "STOCK_BOXEE_READY"
exec /bin/sh
' </newroot/dev/console >/newroot/dev/console 2>&1
'''

def cpio_entry(name, mode, data=b'', rdev_maj=0, rdev_min=0, ino=1):
    name_b = name.encode('utf-8') + b'\\x00'
    hdr = (
        f'070701{{ino:08x}}{{mode:08x}}{{0:08x}}{{0:08x}}{{1:08x}}{{0:08x}}'
        f'{{len(data):08x}}{{0:08x}}{{0:08x}}{{rdev_maj:08x}}{{rdev_min:08x}}'
        f'{{len(name_b):08x}}{{0:08x}}'
    ).encode('ascii')
    out = hdr + name_b
    out += b'\\x00' * ((4 - (len(out) % 4)) % 4)
    out += data
    out += b'\\x00' * ((4 - (len(out) % 4)) % 4)
    return out

entries = []
ino = 1
for d in ['bin', 'dev', 'proc', 'sys', 'newroot']:
    entries.append(cpio_entry(d, 0o040755, ino=ino)); ino += 1
entries.append(cpio_entry('dev/console', 0o020600, rdev_maj=5, rdev_min=1, ino=ino)); ino += 1
entries.append(cpio_entry('dev/null', 0o020666, rdev_maj=1, rdev_min=3, ino=ino)); ino += 1
entries.append(cpio_entry('dev/sda', 0o060660, rdev_maj=8, rdev_min=0, ino=ino)); ino += 1
entries.append(cpio_entry('dev/sdb', 0o060660, rdev_maj=8, rdev_min=16, ino=ino)); ino += 1
entries.append(cpio_entry('bin/busybox', 0o100755, busybox_data, ino=ino)); ino += 1
entries.append(cpio_entry('init', 0o100755, init_script, ino=ino)); ino += 1
entries.append(cpio_entry('TRAILER!!!', 0, ino=0))

initrd_dst = os.path.join(fw_wsl, 'initrd.cpio.gz')
with gzip.open(initrd_dst, 'wb') as f:
    f.write(b''.join(entries))
print(f'[extract] Wrote {{initrd_dst}} ({{os.path.getsize(initrd_dst)}} bytes)')
"""
    proc = subprocess.run(["wsl", "python3", "-"], input=wsl_py, text=True)
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
