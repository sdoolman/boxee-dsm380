# Hardware, Persistence & Stock Firmware Bugs

## Persistence & Safety Model

- **Alpine runs 100% disklessly in RAM (`tmpfs /`):** Linux `6.12` has no MTD/NAND driver enabled for the CE4100 Spectra NAND controller (`0000:01:0f.0`, `8086:0701`), eliminating any risk of ECC/OOB/BBT mismatch or `/data` corruption. Cutting power cannot corrupt Alpine.
- **Persistent OS selection across cold resets:** Running `to-stock` in Alpine writes `BOXEE_STOCK_PERM` to reserved RAM (`0x050F0000`) and triggers a warm reboot. Stock `2.6.28` reads and clears the mailbox, then writes `/data/alpine/DISABLE` using its own native Intel Spectra NAND driver. Cold power-offs stay in Stock OS until `to-alpine` removes `/data/alpine/DISABLE`.
- **Optional Alpine overlay:** Place a standard `boxee.apkovl.tar.gz` on any attached USB/SD drive to auto-apply configs on boot.
- **Eternal hardware fallback:** Holding the front power button for ~5–10s on power-on always enters the read-only signed **Boxee Recovery Menu** (Factory Restore / USB `boxee.iso` upgrade).

## Stock Firmware Bug #1 — Headless Boot Hang (`U69boxee_vid`)

Alpine Linux itself has **zero HDMI dependency** (you can unplug HDMI as soon as Alpine is running and it stays online indefinitely). However, during Stock `2.6.28`'s handoff on cold/warm boot, **headless boot stalls indefinitely unless an HDMI EDID responds**.

### Root Cause (Proven via Live Process Start Timestamps)
`/etc/rc3.d/` runs `U*` scripts synchronously in order. When booted headless for ~15 minutes and then plugged into HDMI without power-cycling, every process from `U80dbus` onward shifted by the exact duration HDMI was unplugged:

| Process | Init Script | With HDMI | Headless → HDMI Plugged |
|---|---|---|---|
| `syslogd` | `S02system_setup` | `24.9s` | `24.8s` |
| `gdl_server` | `T28display` | `28.6s` | `28.7s` |
| `dbus-daemon` | `U80dbus` | `30.4s` | **`737.8s`** (+707s) |
| `BoxeeHal` | `U94boxeehal` | `36.7s` | **`743.5s`** (+707s) |
| `smbd` | `U97smbd` | `38.1s` | **`745.1s`** (+707s) |

The exact culprit is `/etc/rc3.d/U69boxee_vid` → `/opt/boxee/set_preferred_tvmode.sh`:
1. It first tries `/opt/boxee/get_boxee_resolution.sh` (reads `/data/.boxee/UserData/guisettings.xml`), which **always fails during boot** because `/data` is not mounted until `U91oem`.
2. It then loops calling `get_native_resolution`:
   ```sh
   /opt/boxee/get_hdmi_native > /tmp/hdmi_native_resolutions.xml
   if [ $? != "0" ]; then
     return $?   # BUG: $? is the exit status of `[` (0), not get_hdmi_native (1)!
   fi
   ```
3. Without HDMI, `get_hdmi_native` returns `1` (`EDID can not be read`), `return $?` returns `0` instead of `1`, and the outer `while :` loop (which only breaks on `1`) spins forever until an HDMI sink answers I2C EDID reads on address `0x50`.

### Why It Cannot Be Patched on NAND
Inspecting `/dev/ram0` → `/sbin/init` confirms a full hardware-rooted signature chain:
`Silicon ROM → CEFDK (hardware-fused RSA) → kernel.1 + /dev/ram0 → /sbin/Stage4Verifier (OpenSSL RSA-SHA256 against NAND block 70) → dlink_boxee_runtime.img`.

Modifying even 1 byte of `dlink_boxee_runtime.img` fails `Stage4Verifier` and halts boot in an infinite LED-blink loop.

### Workaround
For unattended headless cold/warm boots in a closed cabinet, plug a **\$2–\$3 passive HDMI dummy plug (EDID emulator)** into the HDMI port.

## Stock Firmware Bug #2 — Wireless DHCP & `/data/etc/hostname`

Stock's `/opt/boxee/hal/scripts/dynamic_net_config` runs:
```sh
/sbin/udhcpc --retries=2 --timeout=5 ... --hostname=$(cat /data/etc/hostname)
```
If `/data/etc/hostname` contains spaces or semicolons (for example from a hostname command-injection string), `udhcpc` fails on invalid arguments and leaves `eth1` at `0.0.0.0`.

**Fix:** Keep `/data/etc/hostname` clean (`boxeebox`), trigger `/data/alpine/boot.sh` from `smbd.config` instead, and run a persistent `/sbin/udhcpc -b -i eth1 -s /opt/boxee/hal/scripts/udhcpc.script -H boxeebox` fallback in `boot.sh`. Both Stock OS and Alpine then run 100% DHCP over Wi-Fi with zero static-IP lock-in.

## No HDMI Desktop in Alpine

The Intel Atom CE4110 uses Intel's proprietary CEFDK / GDL / PowerVR SGX535 display pipeline (not standard VGA/VESA/i915). Mainline Linux `6.12` has no DRM/KMS driver for CE4100, so Alpine is strictly headless — use Stock Boxee OS (`to-stock --once`) whenever you want HDMI output.
