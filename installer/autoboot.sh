#!/bin/sh
# autoboot.sh — Standalone Boxee Box DSM-380 diskless Alpine Linux launcher.
# Invoked on stock Linux 2.6.28 via /data/hack/init.d/99alpine.sh (or /data/etc/hostname).
#
# Switching between Alpine and Stock Boxee OS (zero USB drives, zero 6.12 NAND writes):
#   - From Alpine: `to-stock`        -> writes BOXEE_STOCK_PERM to 0x00018F00 -> stock creates /data/alpine/DISABLE (persists across cold resets)
#   - From Alpine: `to-stock --once` -> writes BOXEE_STOCK_ONCE to 0x00018F00 -> stock boots once, next reboot returns to Alpine
#   - From Stock:  `to-alpine`       -> removes /data/alpine/DISABLE and warm-jumps back into Alpine

ALPINE_DIR=/data/alpine
KJ=/tmp/kjump
MAILBOX_BLK=20720  # 20720 * 4096 = 84869120 = 0x050F0000 (inside memmap=1M$0x05000000, above ramoops 0x80000)

clear_mailbox() {
    if [ -c /dev/mem ]; then
        printf '\000\000\000\000\000\000\000\000\000\000\000\000\000\000\000\000' \
            | dd of=/dev/mem bs=4096 seek=$MAILBOX_BLK count=1 conv=notrunc 2>/dev/null || true
    fi
}

# 1. Check cross-reboot RAM mailbox (0x050F0000) written by Alpine's `to-stock`
if [ -c /dev/mem ]; then
    MAILBOX=$(dd if=/dev/mem bs=4096 skip=$MAILBOX_BLK count=1 2>/dev/null | head -c 16 | tr -cd 'A-Za-z0-9_')
    case "$MAILBOX" in
        BOXEE_STOCK_PERM)
            clear_mailbox
            mkdir -p "$ALPINE_DIR"
            touch "$ALPINE_DIR/DISABLE"
            sync
            echo "[autoboot] Received BOXEE_STOCK_PERM — persisted $ALPINE_DIR/DISABLE; staying in stock Boxee OS"
            exit 0
            ;;
        BOXEE_STOCK_ONCE)
            clear_mailbox
            echo "[autoboot] Received BOXEE_STOCK_ONCE — staying in stock Boxee OS for this boot only"
            exit 0
            ;;
    esac
fi

# 2. Persistent disable flag on /data NAND (survives cold power resets)
if [ -f "$ALPINE_DIR/DISABLE" ]; then
    echo "[autoboot] $ALPINE_DIR/DISABLE present — booting stock Boxee OS"
    exit 0
fi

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
# Signal jump phase via yellow front LED on PIC (/dev/ttyS1)
if [ -c /dev/ttyS1 ]; then
    stty -F /dev/ttyS1 9600 -brkint -icrnl -imaxbel -opost -onlcr -isig -icanon -iexten -echo 2>/dev/null || true
    printf '\252\006500364B7' > /dev/ttyS1 2>/dev/null || true
fi
exec sh -c 'trap "" HUP; exec sh /tmp/kjump/kjump_boot.sh' </dev/null
