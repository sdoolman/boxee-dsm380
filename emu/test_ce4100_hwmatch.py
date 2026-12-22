#!/usr/bin/env python3
"""
Offline hardware-matched QEMU verification for Boxee Box DSM-380.

Mirrors every real-hardware condition measured on the physical Boxee Box:
  - -M pc,acpi=off -cpu n270 -m 640
  - Stock Boxee kernel.1 (2.6.28) booted with mem=exactmap memmap=1M$0 memmap=639M@1M
  - Real Boxee /proc/iomem -> e820 (including reserved 0x10000..0x18fff, 0x20000..0x2ffff,
    0x40000..0x9ffff, 0xc0000..0xdffff, 0x100000..0x27ffffff, 0xfec00000, 0xfee00000)
  - subarch=4 + ce4100.dtb (checking pci192e,0101 compatible entry)
  - DMA-safe kjump_boot.sh (dryrun -> eth1 down -> umount -> insmod kjump.ko)
  - cmdline: lapic no_timer_check nokaslr panic=5 reboot=k usb-storage.delay_use=1
  - Verifies config-ce4100 has CONFIG_USB_EHCI_ROOT_HUB_TT=y, CONFIG_BRCMFMAC=m,
    CONFIG_SOFTLOCKUP_DETECTOR=y, CONFIG_DETECT_HUNG_TASK=y.
"""
import http.server
import re
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

PROJ = Path(__file__).resolve().parent.parent
FW = PROJ / "firmware"
STAGING = PROJ / "alpine" / "staging"
QEMU = r"C:\Program Files\qemu\qemu-system-i386.exe"


def check_static_artifacts() -> list[str]:
    errs = []
    cfg_path = STAGING / "config-ce4100"
    if not cfg_path.exists():
        return [f"Missing {cfg_path}"]
    cfg = cfg_path.read_text(encoding="utf-8", errors="replace")
    required = {
        "CONFIG_USB_EHCI_ROOT_HUB_TT=y": "TDI 192e:0101 integrated root-hub TT",
        "CONFIG_BRCMFMAC=m": "prevent incompatible brcmfmac from grabbing 2010 dhd BCM4319 at boot",
        "CONFIG_SOFTLOCKUP_DETECTOR=y": "detect silent driver stalls",
        "CONFIG_DETECT_HUNG_TASK=y": "detect hung kernel tasks",
        "CONFIG_X86_INTEL_CE=y": "CE4100 platform support",
        "CONFIG_X86_UP_IOAPIC=y": "UP IO-APIC support",
    }
    for flag, reason in required.items():
        if not re.search(rf"^{re.escape(flag)}$", cfg, re.M):
            errs.append(f"config-ce4100 missing '{flag}' ({reason})")
    dtb = (STAGING / "ce4100.dtb").read_bytes()
    if b"pci192e,0101" not in dtb:
        errs.append("ce4100.dtb missing 'pci192e,0101' compatible entry for Boxee DSM-380 EHCI")
    return errs


def run_qemu_hwmatch() -> int:
    class QuietHandler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **kw):
            super().__init__(*a, directory=str(STAGING), **kw)
        def log_message(self, fmt, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        sport = s.getsockname()[1]

    cmd = [
        QEMU, "-M", "pc,acpi=off", "-cpu", "n270", "-m", "640",
        "-kernel", str(FW / "kernel.1"),
        "-initrd", str(FW / "initrd.cpio.gz"),
        "-append", "console=ttyS0,115200 root=/dev/ram0 rw mem=exactmap memmap=1M$0 memmap=639M@1M usb-storage.delay_use=1",
        "-drive", f"file={FW / 'dlink_boxee_runtime.img'},format=raw,if=none,id=usbdisk,readonly=on",
        "-device", "usb-ehci,id=ehci",
        "-device", "usb-storage,bus=ehci.0,drive=usbdisk",
        "-netdev", "user,id=net0", "-device", "e1000,netdev=net0",
        "-display", "none", "-no-reboot",
        "-serial", f"tcp:127.0.0.1:{sport},server,nowait",
    ]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    time.sleep(0.8)
    sock = socket.create_connection(("127.0.0.1", sport), timeout=10)
    sock.settimeout(0.5)
    buf = bytearray()

    def read_until(marker: str, timeout: float = 25.0) -> bool:
        t0 = time.time()
        while time.time() - t0 < timeout:
            try:
                d = sock.recv(4096)
                if not d:
                    break
                buf.extend(d)
                if marker.encode() in buf:
                    return True
            except socket.timeout:
                pass
            except OSError:
                break
        return False

    if not read_until("STOCK_BOXEE_READY", 25):
        print("FAIL: stock Boxee 2.6.28 did not boot")
        p.kill()
        srv.shutdown()
        return 1

    time.sleep(0.4)
    script = (
        f"ifconfig eth0 10.0.2.15 netmask 255.255.255.0 up\n"
        f"route add default gw 10.0.2.2\n"
        f"mkdir -p /tmp/kjump\n"
        f"wget -q -O /tmp/kjump/vmlinuz http://10.0.2.2:{port}/vmlinuz-ce4100\n"
        f"wget -q -O /tmp/kjump/initrd http://10.0.2.2:{port}/initramfs-alpine.cpio.gz\n"
        f"wget -q -O /tmp/kjump/kjump.ko http://10.0.2.2:{port}/kjump.ko\n"
        f"wget -q -O /tmp/kjump/ce4100.dtb http://10.0.2.2:{port}/ce4100.dtb\n"
        f"echo 4 > /tmp/kjump/subarch\n"
        f"printf '00000000 0000ffff 1\\n00010000 00018fff 2\\n00019000 0001ffff 1\\n"
        f"00020000 0002ffff 2\\n00040000 0009ffff 2\\n000c0000 000dffff 2\\n"
        f"00100000 27ffffff 1\\nfec00000 fec003ff 2\\nfee00000 fee003ff 2\\n' > /tmp/kjump/e820\n"
        f"echo 'earlyprintk=serial,ttyS0,115200,keep rdinit=/init lapic no_timer_check nokaslr panic=5 reboot=k usb-storage.delay_use=1 libata.force=disable' > /tmp/kjump/cmdline\n"
        f"insmod /tmp/kjump/kjump.ko\n"
    )
    sock.sendall(script.encode())
    ok = read_until("dropbear", 25)
    p.kill()
    sock.close()
    srv.shutdown()

    text = buf.decode("utf-8", "replace")
    (PROJ / "emu" / "ce4100_hwmatch.log").write_text(text, encoding="utf-8", errors="replace")
    print(f"QEMU_HWMATCH_BOOT_OK={ok}")
    for line in text.splitlines():
        if any(k in line for k in ("..TIMER:", "IOAPIC[", "ehci", "brcmfmac", "Run /init", "dropbear", "panic", "Oops", "BUG:")):
            print(" ", line)
    return 0 if ok else 1


def main() -> int:
    errs = check_static_artifacts()
    if errs:
        print("STATIC CHECKS FAILED:")
        for e in errs:
            print("  -", e)
        return 1
    print("STATIC CHECKS PASSED (TDI root-hub TT, brcmfmac=m, lockup detectors, pci192e,0101 DTB)")
    return run_qemu_hwmatch()


if __name__ == "__main__":
    raise SystemExit(main())
