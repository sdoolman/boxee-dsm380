#!/usr/bin/env python3
"""
QEMU i386 emulation harness for Boxee Box DSM-380.

Modes:
  stock   - Boot stock Boxee Box kernel.1 (Linux 2.6.28) + dlink_boxee_runtime.img
  alpine  - Boot Alpine Linux x86 kernel + diskless initramfs directly

Supports:
  - Interactive serial console (default)
  - Automated scripted runs (--cmd "..." --expect "..." --timeout N) over TCP serial
  - Built-in HTTP staging server (--serve-dir DIR) reachable inside QEMU at 10.0.2.2:PORT
"""

import argparse
import functools
import http.server
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

PROJ_DIR = Path(__file__).resolve().parent.parent
FW_DIR = PROJ_DIR / "firmware"
ALPINE_DIR = PROJ_DIR / "alpine" / "staging"

QEMU_CANDIDATES = [
    r"C:\Program Files\qemu\qemu-system-i386.exe",
    "qemu-system-i386",
]


def find_qemu() -> str:
    for c in QEMU_CANDIDATES:
        if os.path.exists(c):
            return c
        found = shutil.which(c)
        if found:
            return found
    raise FileNotFoundError("qemu-system-i386 not found in PATH or C:\\Program Files\\qemu")


def start_http_server(serve_dir: Path, port: int) -> tuple[http.server.ThreadingHTTPServer, int]:
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(serve_dir))

    class QuietHandler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(serve_dir), **kwargs)

        def log_message(self, fmt, *args):
            sys.stderr.write(f"[http] {self.address_string()} - {fmt % args}\n")

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), QuietHandler)
    actual_port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, actual_port


def pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def build_qemu_cmd(args: argparse.Namespace, serial_arg: str) -> list[str]:
    qemu = find_qemu()
    cmd = [
        qemu,
        "-M", "pc",
        "-cpu", "n270",
        "-m", str(args.mem),
        "-netdev", "user,id=net0,hostfwd=tcp:127.0.0.1:2222-:22",
        "-device", "e1000,netdev=net0",
        "-display", "none",
        "-no-reboot",
        "-serial", serial_arg,
    ]

    if args.mode == "stock":
        kernel = FW_DIR / "kernel.1"
        initrd = FW_DIR / "initrd.cpio.gz"
        rootfs = FW_DIR / "dlink_boxee_runtime.img"
        for p in (kernel, initrd, rootfs):
            if not p.exists():
                raise FileNotFoundError(f"Missing {p} — run emu/extract_firmware.py first")
        cmd += [
            "-kernel", str(kernel),
            "-initrd", str(initrd),
            "-device", "usb-ehci,id=ehci",
            "-drive", f"if=none,id=stick,file={rootfs},format=raw,snapshot=on",
            "-device", "usb-storage,bus=ehci.0,drive=stick",
            "-append", "console=ttyS0,115200 usb-storage.delay_use=1",
        ]
    elif args.mode == "alpine":
        kernel = Path(args.kernel) if args.kernel else (ALPINE_DIR / "vmlinuz-lts")
        initrd = Path(args.initrd) if args.initrd else (ALPINE_DIR / "initramfs-alpine.cpio.gz")
        for p in (kernel, initrd):
            if not p.exists():
                raise FileNotFoundError(f"Missing {p} — run alpine/build_diskless.py first")
        cmdline = args.append or "console=ttyS0,115200 rdinit=/init"
        cmd += [
            "-kernel", str(kernel),
            "-initrd", str(initrd),
            "-append", cmdline,
        ]
    else:
        raise ValueError(f"Unknown mode: {args.mode}")

    return cmd


def run_automated(args: argparse.Namespace) -> int:
    serial_port = pick_free_port()
    srv = None
    http_port = 0
    if args.serve_dir:
        srv, http_port = start_http_server(Path(args.serve_dir), args.http_port)
        print(f"[emu] HTTP staging server listening on 127.0.0.1:{http_port} (guest: 10.0.2.2:{http_port})")

    cmd = build_qemu_cmd(args, f"tcp:127.0.0.1:{serial_port},server=on,wait=on")
    print(f"[emu] Launching QEMU ({args.mode}, {args.mem}M) on serial tcp:{serial_port}")
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)

    # Connect to QEMU TCP serial
    sock = None
    for _ in range(50):
        try:
            sock = socket.create_connection(("127.0.0.1", serial_port), timeout=1.0)
            break
        except OSError:
            if proc.poll() is not None:
                err = proc.stderr.read() if proc.stderr else ""
                print(f"[emu] QEMU exited early ({proc.returncode}): {err}", file=sys.stderr)
                return 1
            time.sleep(0.1)

    if sock is None:
        proc.terminate()
        print("[emu] ERROR: Failed to connect to QEMU serial port", file=sys.stderr)
        return 1

    sock.settimeout(0.25)
    buf = ""
    start = time.time()
    sent_enter = False
    sent_cmds = False
    sent_post = False
    passed = False

    commands = [c.replace("{HTTP_PORT}", str(http_port)) for c in (args.cmd or [])]
    post_commands = list(args.post_cmd or [])

    try:
        while time.time() - start < args.timeout:
            try:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                text = chunk.decode("utf-8", errors="replace")
                sys.stdout.write(text)
                sys.stdout.flush()
                buf += text
            except socket.timeout:
                pass

            if commands and not sent_cmds:
                ready = (
                    (args.mode == "stock" and "STOCK_BOXEE_READY" in buf)
                    or (args.mode == "alpine" and "ALPINE_DISKLESS_READY" in buf)
                )
                if ready:
                    time.sleep(0.3)
                    for c in commands:
                        sock.sendall((c + "\n").encode("utf-8"))
                        time.sleep(0.3)
                    sent_cmds = True

            if post_commands and not sent_post and "ALPINE_DISKLESS_READY" in buf:
                time.sleep(0.5)
                for c in post_commands:
                    sock.sendall((c + "\n").encode("utf-8"))
                    time.sleep(0.3)
                sent_post = True

            if args.expect and args.expect in buf:
                passed = True
                if args.verify_ssh:
                    ssh_ok = False
                    for _ in range(25):
                        try:
                            with socket.create_connection(("127.0.0.1", 2222), timeout=1.0) as ss:
                                ss.settimeout(2.0)
                                banner = ss.recv(256).decode("utf-8", errors="replace").strip()
                                if banner.startswith("SSH-2.0-dropbear"):
                                    print(f"\n[emu] SSH BANNER VERIFIED (127.0.0.1:2222): {banner}")
                                    ssh_ok = True
                                    break
                        except OSError:
                            pass
                        time.sleep(0.2)
                    if not ssh_ok:
                        print("\n[emu] ERROR: Dropbear SSH banner check on 127.0.0.1:2222 FAILED", file=sys.stderr)
                        passed = False
                break
    finally:
        try:
            sock.close()
        except Exception:
            pass
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
        if srv:
            srv.shutdown()

    if args.log:
        Path(args.log).write_text(buf, encoding="utf-8")

    if args.expect:
        print(f"\n[emu] EXPECT '{args.expect}': {'PASS' if passed else 'FAIL'}")
        return 0 if passed else 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Boxee Box DSM-380 QEMU i386 harness")
    parser.add_argument("--mode", choices=["stock", "alpine"], default="stock")
    parser.add_argument("--mem", type=int, default=1024, help="Guest RAM in MiB (default 1024)")
    parser.add_argument("--kernel", help="Override kernel path (alpine mode)")
    parser.add_argument("--initrd", help="Override initrd path (alpine mode)")
    parser.add_argument("--append", help="Override kernel cmdline (alpine mode)")
    parser.add_argument("--cmd", action="append", help="Command(s) to send after initial shell prompt")
    parser.add_argument("--post-cmd", action="append", help="Command(s) to send after ALPINE_DISKLESS_READY")
    parser.add_argument("--expect", help="String to expect in serial output for PASS/FAIL")
    parser.add_argument("--timeout", type=int, default=25, help="Timeout in seconds for automated mode")
    parser.add_argument("--serve-dir", help="Expose directory over HTTP to guest at 10.0.2.2:{HTTP_PORT}")
    parser.add_argument("--http-port", type=int, default=0, help="HTTP port (0 = ephemeral)")
    parser.add_argument("--verify-ssh", action="store_true", help="Verify live Dropbear SSH banner on 127.0.0.1:2222 after expect passes")
    parser.add_argument("--log", help="Write full serial transcript to file")
    args = parser.parse_args()

    if args.cmd or args.expect or args.log:
        return run_automated(args)

    # Interactive mode
    cmd = build_qemu_cmd(args, "mon:stdio")
    print("[emu] Starting interactive QEMU (Ctrl-A X to quit)...")
    return subprocess.call(cmd)


if __name__ == "__main__":
    raise SystemExit(main())
