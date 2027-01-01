<p align="center">
  <img src="docs/assets/banner.svg" alt="Boxee Box DSM-380 — Diskless Alpine Linux" width="100%"/>
</p>

<p align="center">
  <a href="https://github.com/sdoolman/boxee-dsm380/actions/workflows/ci.yml"><img src="https://github.com/sdoolman/boxee-dsm380/actions/workflows/ci.yml/badge.svg" alt="CI"/></a>
  <a href="https://github.com/sdoolman/boxee-dsm380/releases/latest"><img src="https://img.shields.io/github/v/release/sdoolman/boxee-dsm380" alt="Latest Release"/></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-green.svg" alt="MIT License"/></a>
</p>

Turn a 2010 **D-Link Boxee Box (DSM-380)** (Intel Atom CE4110, 1 GB DDR3 RAM) into a modern, low-power **Alpine Linux 3.25 (`Linux 6.12.34 LTS`)** micro-server and container host — **without flashing NAND, without buying a Wi-Fi dongle, and without losing Stock Boxee OS**.

Instead of fighting rev-2 ("hatung") CEFDK boot signatures, this project warm-jumps in RAM from Stock Linux `2.6.28` directly into diskless Alpine Linux via a freestanding `kjump.ko` loader.

## Highlights (Verified on Real Hardware)

- **Zero NAND risk:** Alpine runs 100% in RAM (`tmpfs /`, ~565 MiB free) and never mounts or writes to internal NAND flash.
- **Internal Wi-Fi works out of the box:** Built-in Broadcom BCM4319 (`0a5c:0bdc`) runs natively on patched mainline `brcmfmac` (zero out-of-tree `dhd.ko`). Wired `eth0` (`100 Mbps Full Duplex`) and USB 2.0 EHCI also work natively.
- **Network-isolated containers:** Full `tmpfs /` via `switch_root`, BPF cgroup2, and rootless **Podman + `crun` + `--network=pasta`** (no `--network=host`).
- **One-click OS switching:** Switch between Alpine and Stock Boxee OS from any browser at **`http://<box-ip>:2324/`** — or via `to-stock`, `to-stock --once`, and `to-alpine` — with **no USB drives** and full cold-reset persistence.
- **Auto-NTP & Power Management:** Background `ntpd` syncs the clock on boot (so `apk` / TLS works immediately), and PCI runtime PM (`power/control=auto`) lowers idle draw.

## Quickstart

### 1. Install on Stock Boxee OS (`1.5.1.23735`)
```sh
# Non-persistent RAM test (power-cycle returns to Stock OS):
sh install.sh test http://<host>:<port>

# Standalone install to /data/alpine/ + unattended autoboot:
sh install.sh install http://<host>:<port>

# Cleanly remove Alpine hooks & /data/alpine/:
sh install.sh uninstall
```

### 2. Switch Between Alpine and Stock OS
Open **`http://<box-ip>:2324/`** in any browser (works in **both** Alpine and Stock OS, with a live wait spinner and auto-reload), or use the CLI:

| Where | Command | Behavior | Survives Cold Reset? |
|---|---|---|---|
| **Alpine** | `to-stock` | Persistent switch to Stock OS | **Yes** |
| **Alpine** | `to-stock --once` | One-shot switch (next reboot returns to Alpine) | **No** |
| **Stock** | `to-alpine` | Immediate warm-jump back to Alpine | **Yes** |

> **Headless Cabinet Note:** Alpine itself has zero HDMI dependency (you can unplug HDMI once Alpine is running). However, a bug in Stock `2.6.28`'s read-only init (`U69boxee_vid`) stalls cold boots until an HDMI EDID responds. For unattended cold-boot recovery with no TV attached, plug in a **\$2–\$3 passive HDMI dummy plug** — see [Hardware & Stock Firmware Bugs](docs/hardware-and-stock-bugs.md) for the full root-cause analysis.

## Documentation & Contributor Guides

| Guide | What's Inside |
|---|---|
| **[Architecture & Kernel Patches](docs/architecture.md)** | Boot flow, `kjump.ko` warm-jump mechanics, `0x050F0000` cross-reboot RAM mailbox, `memmap` `ramoops` reservation, and Linux 6.12 CE4100 patches (`brcmfmac`, `e1000`, EHCI TT). |
| **[Running Containers (Podman + `pasta`)](docs/containers.md)** | Rootless network-isolated Podman containers on `i686` Alpine in RAM, BPF cgroup2, and `switch_root` / `pivot_root` details. |
| **[Hardware, Persistence & Stock Firmware Bugs](docs/hardware-and-stock-bugs.md)** | Persistence model, proven root cause of Stock's `U69boxee_vid` headless hang, `Stage4Verifier` RSA-2048 signature chain, and Stock Wireless DHCP fix. |
| **[Building & QEMU Verification](docs/building-and-qemu.md)** | Building `initramfs`, `kjump.ko`, and the CE4100 Linux 6.12 kernel, plus offline QEMU testing. |

## Contributing

Contributions are welcome! Please read [CONTRIBUTING.md](CONTRIBUTING.md) before opening a pull request (QEMU-first testing, ShellCheck, and zero Linux 6.12 NAND writes).

## License

Licensed under the [MIT License](LICENSE). Kernel patches in `kernel/` and the `kjump/` Linux kernel module are GPL-2.0-compatible.

*Unofficial community project — not affiliated with D-Link, Boxee, or Samsung.*
