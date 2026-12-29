#!/bin/sh
# kjump_boot.sh — Run on stock Boxee Box OS (2.6.28) to warm-jump into
# diskless Alpine Linux x86 in RAM without touching NAND flash.
#
# Expects /tmp/kjump/{vmlinuz,initrd,kjump.ko} to be staged.
# Automatically forwards Wi-Fi credentials from /data/alpine/wifi.conf or
# stock /data/etc/boxeehal.conf into Alpine's initramfs in RAM (concatenated cpio).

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

emit_zeros() {
    ZN="$1"
    while [ "$ZN" -gt 0 ]; do
        printf '\000'
        ZN=$((ZN - 1))
    done
}

# Linux 6.x x86 requires usable low RAM above 64 KiB (< 1 MiB) for realmode trampoline;
# Boxee CE4100 /proc/iomem omits 0x00000000-0x0001ffff (below first reserved 0x20000).
# Reserve 0x00010000-0x00018fff for the persistent early-RAM flight recorder + breadcrumbs,
# and leave 0x00019000-0x0001ffff (28 KiB) usable for reserve_real_mode().
if ! grep -q '^00000000 .* 1$' "$KJ/e820"; then
    {
        echo "00000000 0000ffff 1"
        echo "00010000 00018fff 2"
        echo "00019000 0001ffff 1"
        cat "$KJ/e820"
    } > "$KJ/e820.tmp"
    mv -f "$KJ/e820.tmp" "$KJ/e820"
fi

# Pure-POSIX newc cpio emitter (works on BusyBox 1.10.2 with no cpio -o and no /dev/zero)
emit_cpio_file() {
    FNAME="$1"
    FPATH="$2"
    MODE="$3"
    INO="$4"
    if [ -n "$FPATH" ]; then
        FSZ=$(wc -c < "$FPATH" | tr -d ' ')
    else
        FSZ=0
    fi
    NSZ=$(( ${#FNAME} + 1 ))
    printf '070701%08X%08X00000000000000000000000100000000%08X00000000000000000000000000000000%08X00000000%s\000' \
        "$INO" "$MODE" "$FSZ" "$NSZ" "$FNAME"
    HPAD=$(( (4 - ((110 + NSZ) % 4)) % 4 ))
    emit_zeros "$HPAD"
    if [ -n "$FPATH" ] && [ "$FSZ" -gt 0 ]; then
        cat "$FPATH"
        DPAD=$(( (4 - (FSZ % 4)) % 4 ))
        emit_zeros "$DPAD"
    fi
}

# Forward Wi-Fi config into initrd RAM via concatenated cpio (if present)
append_wifi_cpio() {
    WPA_SRC=""
    if [ -f /data/alpine/wpa_supplicant.conf ]; then
        WPA_SRC=/data/alpine/wpa_supplicant.conf
    elif [ -f /data/etc/boxeehal.conf ]; then
        SSID=$(sed -n 's/.*"ssid":"\([^"]*\)".*/\1/p' /data/etc/boxeehal.conf | head -n 1)
        PSK=$(sed -n 's/.*"key":"\([^"]*\)".*/\1/p' /data/etc/boxeehal.conf | head -n 1)
        if [ -n "$SSID" ]; then
            WPA_SRC="$KJ/boxee_wpa.conf"
            {
                echo "ctrl_interface=/var/run/wpa_supplicant"
                echo "update_config=1"
                echo "network={"
                echo "    ssid=\"$SSID\""
                if [ -n "$PSK" ]; then
                    echo "    key_mgmt=WPA-PSK"
                    echo "    proto=RSN WPA"
                    echo "    pairwise=CCMP TKIP"
                    echo "    group=CCMP TKIP"
                    echo "    ieee80211w=0"
                    echo "    psk=\"$PSK\""
                else
                    echo "    key_mgmt=NONE"
                fi
                echo "}"
            } > "$WPA_SRC"
            echo "[kjump_boot] Extracted Wi-Fi SSID '$SSID' from /data/etc/boxeehal.conf"
        fi
    fi

    if [ -n "$WPA_SRC" ] && [ -f "$KJ/initrd" ]; then
        # Pad initrd to 4-byte boundary before appending uncompressed newc cpio
        SZ=$(wc -c < "$KJ/initrd" | tr -d ' ')
        PAD=$(( (4 - (SZ % 4)) % 4 ))
        emit_zeros "$PAD" >> "$KJ/initrd"
        {
            emit_cpio_file "etc" "" 16877 101
            emit_cpio_file "etc/wpa_supplicant" "" 16877 102
            emit_cpio_file "etc/wpa_supplicant/boxee.conf" "$WPA_SRC" 33152 103
            emit_cpio_file "TRAILER!!!" "" 0 0
        } >> "$KJ/initrd"
        echo "[kjump_boot] Appended /etc/wpa_supplicant/boxee.conf to RAM initrd"
    fi
}

append_wifi_cpio

# Auto-detect Intel Atom CE4100 SoC (PCI host bridge 8086:0708) -> X86_SUBARCH_CE4100 (4)
if [ ! -f "$KJ/subarch" ]; then
    if grep -q "80860708" /proc/bus/pci/devices 2>/dev/null; then
        echo "4" > "$KJ/subarch"
        echo "[kjump_boot] Detected Intel CE4100 SoC (subarch=4)"
    else
        echo "0" > "$KJ/subarch"
    fi
fi

if [ ! -f "$KJ/cmdline" ]; then
    echo "console=ttyS0,115200 rdinit=/init no_timer_check nokaslr panic=5 reboot=k" > "$KJ/cmdline"
fi

echo "[kjump_boot] Staged e820 entries:"
cat "$KJ/e820"
echo "[kjump_boot] subarch=$(cat "$KJ/subarch") cmdline=$(cat "$KJ/cmdline")"

# Free ~300 MB of contiguous RAM on physical Boxee Box before allocating kjump pages
killall -9 Boxee BoxeeLauncher 2>/dev/null || true
sleep 2
sync
echo 3 > /proc/sys/vm/drop_caches 2>/dev/null || true

echo "8 4 1 7" > /proc/sys/kernel/printk 2>/dev/null || true
echo "[kjump_boot] Loading kjump.ko..."

# Run dryrun while both eth0 and eth1 stay up so any insmod error is visible over Ethernet or Wi-Fi
if [ ! -f "$KJ/dryrun" ]; then
    echo "1" > "$KJ/dryrun"
    insmod "$KJ/kjump.ko" 2>/dev/null || true
    rm -f "$KJ/dryrun"
    if ! dmesg | tail -n 15 | grep -q "DRYRUN OK"; then
        echo "[kjump_boot] ERROR: kjump.ko dryrun failed!"
        dmesg | tail -n 30
        exit 1
    fi
    echo "[kjump_boot] Dryrun OK — quiescing eth0, eth1, dhd & USB mounts before live jump..."
fi

# Stop active Ethernet/Wi-Fi/USB EHCI DMA before jumping so DMA cannot corrupt kernel/initrd in RAM
ifconfig eth0 down 2>/dev/null || true
ifconfig eth1 down 2>/dev/null || true
rmmod dhd 2>/dev/null || true
sync
for m in /tmp/mnt/*; do
    [ -d "$m" ] && umount "$m" 2>/dev/null || true
done
sleep 1

if ! insmod "$KJ/kjump.ko"; then
    echo "[kjump_boot] ERROR: insmod kjump.ko failed!"
    dmesg | tail -n 30
    for m in /tmp/media/* /media/*; do
        if [ -d "$m" ]; then
            dmesg | tail -n 50 > "$m/kjump_fail.log" 2>/dev/null || true
        fi
    done
    ifconfig eth0 up 2>/dev/null || true
    ifconfig eth1 up 2>/dev/null || true
    exit 1
fi
