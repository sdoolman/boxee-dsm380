# Boxee Box DSM-380 Modernization — Diskless Alpine Linux (`x86`)

Non-destructive modernization port for the **D-Link Boxee Box (DSM-380)** (Intel Atom CE4110 "Sodaville", 32-bit `i686`, 1 GB DDR3 RAM / 640 MiB usable lowmem, 1 GB NAND).

Instead of flashing NAND or fighting rev-2 ("hatung") CEFDK kernel signatures, this project warm-jumps in RAM from the stock Boxee Linux `2.6.28` kernel directly into a modern **diskless Alpine Linux 3.25 (`x86`, Linux 6.12.34 LTS)** using a freestanding `kjump.ko` kernel module. Stock Boxee OS remains completely intact on NAND as an eternal fallback.

## Verified Hardware Support (Real DSM-380)

- **Kernel:** Linux `6.12.34` LTS (`i686`, `CONFIG_X86_INTEL_CE=y`, `CONFIG_MATOM=y`, `CONFIG_BPF_SYSCALL=y`, `CONFIG_CGROUP_BPF=y`)
- **Internal Wi-Fi (Zero New Hardware):** Broadcom BCM4319 USB (`0a5c:0bdc`) on **mainline `brcmfmac` + `brcmfmac-wcc`** (built-in, zero out-of-tree `dhd.ko`) — patched in [`kernel/patch_ce4100.py`](kernel/patch_ce4100.py) for BCDC v1 framing, legacy `BRCMF_C_SCAN` / `wl_bss_info_t` v108, and FWSUP PSK `cfg80211_port_authorized`.
- **Wired Ethernet (`eth0`):** `100 Mbps Full Duplex` via Intel CE4100 `e1000` (with upstream `RTL_PHY_CTRL_SPD_100` `0x200000` → `0x2000` fix in [`kernel/patch_ce4100.py`](kernel/patch_ce4100.py)).
- **USB 2.0 EHCI:** Full enumeration via `CONFIG_USB_EHCI_ROOT_HUB_TT=y` (internal hub, Boxee RF Remote `1915:20d9`, Alcor SD reader `058f:6366`, BCM4319 Wi-Fi `0a5c:0bdc`).
- **Power Management:** PCI runtime PM (`power/control=auto`) enabled across all CE4100 PCI devices at boot.
- **Flight Recorder:** `ramoops` at `0x05000000` (`1 MiB`), cleanly reserved via `memmap=1M$0x05000000`.
- **Containers:** Real `tmpfs /` via `switch_root` (`384 MiB`), native `pivot_root()`, BPF cgroup2, and rootless **Podman + `crun` + `--network=pasta`** isolated networking (no `--network=host`).

## Architecture

```
Stock Boxee OS (Linux 2.6.28, vermagic "2.6.28 preempt mod_unload PENTIUM4 ")
  │  (/data/hack/init.d/99alpine.sh -> /data/alpine/autoboot.sh)
  │  1. Checks 16-byte cross-reboot RAM mailbox @ 0x050F0000 (to-stock / to-stock --once)
  │  2. Checks persistent /data/alpine/DISABLE on NAND
  │  3. Waits for BCM4319 firmware handoff (0a5c:bd16 -> 0a5c:0bdc)
  ▼
/tmp/kjump/ (pure RAM tmpfs)
  ├── vmlinuz        (CE4100 Linux 6.12.34 LTS bzImage, ~9.6 MB, built-in brcmfmac + BPF)
  ├── initrd         (Self-contained diskless Alpine 3.25 x86 initramfs, ~9.5 MB)
  ├── ce4100.dtb     (CE4100 Device Tree Blob)
  ├── kjump.ko       (Freestanding x86-32 warm-jump module, ~6.8 KB)
  └── kjump_boot.sh  (Extracts /proc/iomem -> e820, appends Wi-Fi cpio, quiesces DMA, insmod)
  │
  ▼  kjump.ko: PAE NX clear -> dual-mapped CR3 -> disable PG/PAE -> flat GDT -> copy -> jmp 0x01000000
Alpine Linux 3.25.0 x86 (Linux 6.12.34 LTS, 100% Diskless RAM Mode)
  ├── switch_root onto real tmpfs / (~565 MiB free RAM)
  ├── Auto-connects Wi-Fi (wlan0) and/or Ethernet (eth0) + Dropbear SSH (:22)
  ├── /usr/bin/to-stock [--once] (zero-NAND-write switch back to stock OS)
  └── Full apk + rootless Podman/crun/pasta container runtime in RAM
```

## Switching Between Alpine and Stock Boxee OS

Switching requires **no USB drives, no Ethernet cable, and zero NAND writes from Linux 6.12**.

It uses a **Hybrid RAM Mailbox → Stock NAND** handoff:
- Physical address `0x050F0000` (inside the `memmap=1M$0x05000000` reserved window, above `ramoops` `0x05000000-0x0507ffff` so CEFDK warm resets preserve it) carries a one-time token across a warm `reboot -f`.
- When Stock `2.6.28` boots, [`installer/autoboot.sh`](installer/autoboot.sh) reads and clears the mailbox, and uses stock's own native NAND driver to persist `/data/alpine/DISABLE` when requested.

| Where | Command | Behavior | Survives Cold Reset? |
|---|---|---|---|
| **Alpine** | `to-stock` | Writes `BOXEE_STOCK_PERM` to `0x050F0000` and reboots. Stock clears it, creates `/data/alpine/DISABLE`, and stays in Stock OS. | **Yes** (stays in Stock until `to-alpine`) |
| **Alpine** | `to-stock --once` | Writes `BOXEE_STOCK_ONCE` to `0x050F0000` and reboots. Stock clears it and stays in Stock **for this boot only**. | **No** (next reboot returns to Alpine) |
| **Alpine** | `to-stock --status` | Prints the current 16-byte value at `0x050F0000`. | — |
| **Stock** | `to-alpine` | Removes `/data/alpine/DISABLE`, clears any stale mailbox token, and warm-jumps immediately into Alpine. | **Yes** (cold boots auto-launch Alpine) |

### Browser Control Panel & Front LED Status
- **Web UI (`http://<box-ip>:2324/`):** Runs automatically in **both** Alpine and Stock OS (pure BusyBox HTTP, zero extra packages) with one-click buttons for `Switch to Stock (One-Shot)`, `Switch to Stock (Persistent)`, and `Jump to Alpine`, plus a plain-text `GET /status` endpoint.
- **Front Boxee LED (`/dev/ttyS1` PIC):**
  - **Green** — healthy running state (`boxee-led green` at end of Alpine `/init`).
  - **Yellow** — jump / OS transition in progress (`to-stock`, `autoboot.sh`).

> **Tip:** Configure your Wi-Fi network in stock Boxee OS (UI or `/data/etc/boxeehal.conf`) so both Stock OS and Alpine are reachable over Wi-Fi without ever plugging in Ethernet.
>
> **Headless Operation Note:** Alpine Linux itself has zero HDMI dependency (you can unplug HDMI once Alpine is running). However, stock `BoxeeHal` (`2.6.28`) waits for an HDMI EDID during boot before initializing networking and `smbd.config` → `boot.sh`. For unattended cold/warm boots with no TV/monitor attached, plug in a cheap passive **HDMI dummy plug (EDID emulator)**.

## Running Network-Isolated Containers (Podman + `pasta`)

On `i686` Alpine 3.25 (`Podman 6.2.1` + `crun` + `passt`), rootless `--network=pasta` provides full network namespace isolation and outbound connectivity without `--network=host`:

```sh
# 1. Sync clock (Boxee Box has no RTC battery) and install container stack in RAM
ntpd -n -q -p pool.ntp.org
apk update && apk add --no-cache crun podman passt

# 2. Configure rootless user (boxee)
adduser -D -s /bin/sh boxee
echo 'boxee:100000:65536' > /etc/subuid
echo 'boxee:100000:65536' > /etc/subgid
mkdir -p /tmp/pod-u/home /tmp/pod-u/store /tmp/pod-u/run
chown -R boxee:boxee /tmp/pod-u
chmod 4755 /usr/bin/newuidmap /usr/bin/newgidmap

# 3. Run an isolated container with its own netns via pasta
su -s /bin/sh boxee -c '
export HOME=/tmp/pod-u/home XDG_RUNTIME_DIR=/tmp/pod-u/run
podman --root /tmp/pod-u/store --runroot /tmp/pod-u/run --storage-driver overlay \
    run --rm --cgroups=disabled --network=pasta docker.io/library/alpine:latest \
    sh -c "ip addr; wget -qO- http://1.1.1.1/cdn-cgi/trace | head -n 4"
'
```

Rootful containers also work with full **BPF cgroup2** (no `--cgroups=disabled` needed) thanks to `CONFIG_BPF_SYSCALL=y` and `CONFIG_CGROUP_BPF=y`.

## Building & QEMU Verification

Prerequisites: Windows QEMU (`qemu-system-i386`), Python 3, WSL Ubuntu (`gcc`, `unsquashfs`, `debugfs`), and stock `boxee.iso` (v`1.5.1.23735`).

```powershell
# 1. Extract stock kernel.1 + dlink_boxee_runtime.img and build minimal QEMU initrd
python emu/extract_firmware.py --iso C:\Users\stavd\Downloads\boxee.iso

# 2. Build diskless Alpine 3.25 x86 initramfs (includes switch_root + /usr/bin/to-stock)
python alpine/build_diskless.py

# 3. Compile freestanding kjump.ko for stock 2.6.28 (no kernel source tree needed)
python kjump/build.py

# 4. Run end-to-end QEMU warm-jump verification (Stock 2.6.28 -> Diskless Alpine 3.25)
python emu/test_warmjump.py
```

When booting the custom CE4100 kernel (`CONFIG_MATOM=y`) directly in QEMU, pass `-cpu max` (for `movbe`) and reserve both the mailbox and `ramoops` windows:

```powershell
qemu-system-i386 -cpu max -m 512M `
  -kernel alpine/staging_kg/vmlinuz-bpf `
  -initrd alpine/staging/initramfs-alpine.cpio.gz `
  -append 'console=ttyS0 rdinit=/init no_timer_check nokaslr panic=5 reboot=k memmap=1M$0x05000000 ramoops.mem_address=0x05000000 ramoops.mem_size=0x80000 ramoops.console_size=0x40000 ramoops.record_size=0x20000 ramoops.dump_oops=1' `
  -nographic -no-reboot -net none
```

## Installer Usage (on Stock Boxee OS)

```sh
# Non-persistent one-shot RAM test (power-cycle returns to stock):
sh install.sh test http://<host>:<port>

# Persistent standalone install to /data/alpine/ + autoboot:
sh install.sh install http://<host>:<port>

# Cleanly remove Alpine hooks & /data/alpine/:
sh install.sh uninstall
```
