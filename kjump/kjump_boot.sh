#!/bin/sh
# kjump_boot.sh — Run on stock Boxee Box OS (2.6.28) to warm-jump into
# diskless Alpine Linux x86 in RAM without touching NAND flash.
#
# Expects /tmp/kjump/{vmlinuz,initrd,kjump.ko} to be staged.

set -e
KJ=/tmp/kjump

if [ ! -f "$KJ/vmlinuz" ] || [ ! -f "$KJ/kjump.ko" ]; then
    echo "ERROR: missing $KJ/vmlinuz or $KJ/kjump.ko"
    exit 1
fi

# Extract exact hardware e820 memory map from /proc/iomem
awk '
/^[0-9a-f]+-[0-9a-f]+ : System RAM$/ {
    split($1, a, "-"); print a[1], a[2], 1;
}
/^[0-9a-f]+-[0-9a-f]+ : reserved$/ {
    split($1, a, "-"); print a[1], a[2], 2;
}
/^[0-9a-f]+-[0-9a-f]+ : ACPI Tables$/ {
    split($1, a, "-"); print a[1], a[2], 3;
}
/^[0-9a-f]+-[0-9a-f]+ : ACPI Non-volatile Storage$/ {
    split($1, a, "-"); print a[1], a[2], 4;
}
' /proc/iomem > "$KJ/e820"

if [ ! -f "$KJ/cmdline" ]; then
    echo "console=ttyS0,115200 rdinit=/init no_timer_check" > "$KJ/cmdline"
fi

echo "[kjump_boot] Staged e820 entries:"
cat "$KJ/e820"
echo "[kjump_boot] cmdline: $(cat $KJ/cmdline)"

# Quiesce network interface DMA before warm-jump
ifconfig eth0 down 2>/dev/null || true
sync

echo "8 4 1 7" > /proc/sys/kernel/printk 2>/dev/null || true
echo "[kjump_boot] Loading kjump.ko..."
insmod "$KJ/kjump.ko" || dmesg | tail -n 20
