#!/usr/bin/env python3
"""
Build kjump.ko for stock Boxee Box DSM-380 Linux 2.6.28.
Runs natively on Linux (including GitHub Actions) or via WSL on Windows.
No 2.6.28 kernel source tree required.
"""

import os
import platform
import subprocess
from pathlib import Path

PROJ_DIR = Path(__file__).resolve().parent.parent
KJUMP_DIR = PROJ_DIR / "kjump"
IS_WIN = platform.system() == "Windows"


def to_linux_path(p: Path) -> str:
    if not IS_WIN:
        return str(p.resolve())
    s = str(p.resolve())
    return f"/mnt/{s[0].lower()}{s[2:].replace(os.sep, '/')}"


def build_one(name: str) -> int:
    src = to_linux_path(KJUMP_DIR / f"{name}.c")
    obj = f"/tmp/{name}.o"
    out = to_linux_path(KJUMP_DIR / f"{name}.ko")

    script = f"""
set -euo pipefail
gcc -m32 -mregparm=3 -march=i686 -O2 -Wall -Wextra -Werror \\
    -ffreestanding -fno-pic -fno-pie -fno-stack-protector \\
    -fno-asynchronous-unwind-tables -fno-unwind-tables \\
    -c {src!r} -o {obj!r}
ld -m elf_i386 -r {obj!r} -o {out!r}
rm -f {obj!r}
echo "=== BUILT {name}.ko ==="
ls -lh {out!r}
modinfo {out!r}
readelf -SW {out!r} | grep -E "this_module|modinfo"
readelf -r {out!r} | grep -A4 "this_module"
"""
    cmd = ["wsl", "bash", "-s"] if IS_WIN else ["bash", "-s"]
    proc = subprocess.run(
        cmd,
        input=script.replace("\r\n", "\n").encode("utf-8"),
    )
    return proc.returncode


def main() -> int:
    for name in ("kjump", "wdt_probe"):
        rc = build_one(name)
        if rc != 0:
            return rc
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
