#!/bin/sh
# autoboot.sh — Standalone Boxee Box DSM-380 diskless Alpine Linux launcher.
# Invoked from /data/etc/hostname on stock Linux 2.6.28 (no Boxee+Hacks needed).
#
# Safety escape hatches (skip warm-jump and boot stock Boxee OS normally):
#   - Create /data/alpine/DISABLE
#   - Plug in any USB stick or SD card containing a file named STOCK_BOOT

ALPINE_DIR=/data/alpine
KJ=/tmp/kjump

# 1. Explicit disable flag on /data
if [ -f "$ALPINE_DIR/DISABLE" ]; then
    echo "[autoboot] $ALPINE_DIR/DISABLE present — booting stock Boxee OS"
    exit 0
fi

# 2. External USB/SD emergency escape hatch
for f in /tmp/media/*/STOCK_BOOT /media/*/STOCK_BOOT /tmp/mnt/*/STOCK_BOOT; do
    if [ -f "$f" ]; then
        echo "[autoboot] Escape hatch $f detected — booting stock Boxee OS"
        exit 0
    fi
done

# 3. Wait briefly for stock S16boxee_wifi to finish uploading BCM4319 firmware
#    (0a5c:bd16 bootloader -> 0a5c:0bdc operational) before warm-jumping.
if ls /sys/bus/usb/devices/*/idProduct >/dev/null 2>&1; then
    bw=0
    while [ "$bw" -lt 20 ]; do
        grep -qi '^0bdc$' /sys/bus/usb/devices/*/idProduct 2>/dev/null && break
        sleep 1
        bw=$((bw + 1))
    done
fi

# 4. Verify required staged files exist on /data/alpine
for req in vmlinuz initrd kjump.ko kjump_boot.sh; do
    if [ ! -f "$ALPINE_DIR/$req" ]; then
        echo "[autoboot] Missing $ALPINE_DIR/$req — falling back to stock Boxee OS"
        exit 0
    fi
done

# 5. Copy payload to RAM (/tmp/kjump) and warm-jump
mkdir -p "$KJ"
cp -f "$ALPINE_DIR/vmlinuz" "$KJ/vmlinuz"
cp -f "$ALPINE_DIR/initrd" "$KJ/initrd"
cp -f "$ALPINE_DIR/kjump.ko" "$KJ/kjump.ko"
cp -f "$ALPINE_DIR/kjump_boot.sh" "$KJ/kjump_boot.sh"
if [ -f "$ALPINE_DIR/ce4100.dtb" ]; then
    cp -f "$ALPINE_DIR/ce4100.dtb" "$KJ/ce4100.dtb"
fi
if [ -f "$ALPINE_DIR/cmdline" ]; then
    cp -f "$ALPINE_DIR/cmdline" "$KJ/cmdline"
fi

echo "[autoboot] Warm-jumping from stock 2.6.28 into diskless Alpine Linux..."
exec sh -c 'trap "" HUP; exec sh /tmp/kjump/kjump_boot.sh' </dev/null
