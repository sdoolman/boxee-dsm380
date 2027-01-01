#!/bin/sh
# install.sh — Unified installer & non-persistent tester for Boxee Box DSM-380.
# Works identically on 100% stock Boxee OS or boxes with Boxee+Hacks installed.
# Replaces Boxee+Hacks cleanly with a standalone /data/alpine/ boot hook.
#
# Usage:
#   sh install.sh test    <BASE_URL>   # One-shot RAM jump (power-cycle = stock)
#   sh install.sh install <BASE_URL>   # Cache to /data/alpine/ + enable autoboot
#   sh install.sh uninstall            # Restore stock /data/etc/hostname & clean up

set -e

MODE="${1:-}"
BASE_URL="${2:-}"
ALPINE_DIR=/data/alpine
HOSTNAME_FILE=/data/etc/hostname
KJ=/tmp/kjump

usage() {
    echo "Usage:"
    echo "  sh install.sh test    <BASE_URL>"
    echo "  sh install.sh install <BASE_URL>"
    echo "  sh install.sh uninstall"
    exit 1
}

fetch_bundle() {
    DEST="$1"
    mkdir -p "$DEST"
    echo "[install] Downloading diskless Alpine bundle from $BASE_URL ..."
    wget -q -O "$DEST/vmlinuz"       "$BASE_URL/vmlinuz-lts"
    wget -q -O "$DEST/initrd"        "$BASE_URL/initramfs-alpine.cpio.gz"
    wget -q -O "$DEST/kjump.ko"      "$BASE_URL/kjump.ko"
    wget -q -O "$DEST/kjump_boot.sh" "$BASE_URL/kjump_boot.sh"
    wget -q -O "$DEST/ce4100.dtb"    "$BASE_URL/ce4100.dtb" 2>/dev/null || rm -f "$DEST/ce4100.dtb"

    # Optional checksum verification if SHA256SUMS.txt + sha256sum are available
    if command -v sha256sum >/dev/null 2>&1; then
        if wget -q -O "$DEST/SHA256SUMS.txt" "$BASE_URL/SHA256SUMS.txt" 2>/dev/null; then
            echo "[install] Verifying SHA-256 checksums..."
            for pair in "vmlinuz:vmlinuz-lts" "initrd:initramfs-alpine.cpio.gz" "kjump.ko:kjump.ko" "kjump_boot.sh:kjump_boot.sh"; do
                local_f="${pair%%:*}"
                remote_f="${pair#*:}"
                expected=$(awk -v f="$remote_f" '$2 == f {print $1}' "$DEST/SHA256SUMS.txt")
                if [ -n "$expected" ]; then
                    actual=$(sha256sum "$DEST/$local_f" | awk '{print $1}')
                    if [ "$actual" != "$expected" ]; then
                        echo "[install] ERROR: checksum mismatch for $local_f!"
                        exit 1
                    fi
                fi
            done
            echo "[install] Checksums OK."
        fi
    fi
}

case "$MODE" in
    test)
        [ -n "$BASE_URL" ] || usage
        echo "[install] === TEST MODE (non-persistent; ramoops @ 0x05000000 + auto-reboot) ==="
        fetch_bundle "$KJ"
        echo 'rdinit=/init lapic irqpoll no_timer_check nokaslr panic=5 reboot=k boxee_test=1 memmap=1M$0x05000000 ramoops.mem_address=0x05000000 ramoops.mem_size=0x80000 ramoops.console_size=0x40000 ramoops.record_size=0x20000 ramoops.dump_oops=1' > "$KJ/cmdline"
        exec sh "$KJ/kjump_boot.sh"
        ;;

    install)
        [ -n "$BASE_URL" ] || usage
        echo "[install] === INSTALL MODE (standalone /data/alpine, replaces Boxee+Hacks) ==="
        fetch_bundle "$ALPINE_DIR"
        wget -q -O "$ALPINE_DIR/autoboot.sh"    "$BASE_URL/autoboot.sh"
        wget -q -O "$ALPINE_DIR/to-alpine"      "$BASE_URL/to-alpine" 2>/dev/null || true
        wget -q -O "$ALPINE_DIR/stock-httpd.sh" "$BASE_URL/stock-httpd.sh" 2>/dev/null || true
        chmod +x "$ALPINE_DIR/autoboot.sh" "$ALPINE_DIR/kjump_boot.sh"
        [ -f "$ALPINE_DIR/to-alpine" ] && chmod +x "$ALPINE_DIR/to-alpine"
        [ -f "$ALPINE_DIR/stock-httpd.sh" ] && chmod +x "$ALPINE_DIR/stock-httpd.sh"

        if [ -d /data/hack/init.d ]; then
            cat > /data/hack/init.d/99alpine.sh << 'EOF'
#!/bin/sh
if [ -f /data/alpine/autoboot.sh ]; then
    sh /data/alpine/autoboot.sh >/tmp/autoboot.log 2>&1 &
fi
EOF
            chmod +x /data/hack/init.d/99alpine.sh
            if [ -d /data/hack/bin ] && [ -f "$ALPINE_DIR/to-alpine" ]; then
                ln -sf "$ALPINE_DIR/to-alpine" /data/hack/bin/to-alpine
            fi
        else
            # Back up original hostname once
            mkdir -p /data/etc
            if [ -f "$HOSTNAME_FILE" ] && [ ! -f "$ALPINE_DIR/hostname.bak" ]; then
                cp -f "$HOSTNAME_FILE" "$ALPINE_DIR/hostname.bak"
            fi
            printf 'boxeebox;sh %s/autoboot.sh &\n' "$ALPINE_DIR" > "$HOSTNAME_FILE"
        fi
        rm -f "$ALPINE_DIR/DISABLE"
        sync
        echo "[install] Installed standalone Alpine autoboot."
        echo "[install] Switch back anytime from Alpine via: to-stock (persistent) or to-stock --once."
        echo "[install] Launching diskless Alpine now..."
        exec sh "$ALPINE_DIR/autoboot.sh"
        ;;

    uninstall)
        echo "[install] === UNINSTALL MODE ==="
        rm -f /data/hack/init.d/99alpine.sh /data/hack/bin/to-alpine
        if [ -f "$ALPINE_DIR/hostname.bak" ]; then
            cp -f "$ALPINE_DIR/hostname.bak" "$HOSTNAME_FILE"
        fi
        rm -rf "$ALPINE_DIR"
        sync
        echo "[install] Removed Alpine autoboot hooks and $ALPINE_DIR."
        ;;

    *)
        usage
        ;;
esac
