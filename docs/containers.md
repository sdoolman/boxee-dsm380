# Running Containers (Docker)

Alpine `3.25` (`i686`) on the Boxee Box boots via `switch_root` onto a real `tmpfs /` (`384 MiB`), with `/tmp` (`256 MiB`), `overlay2`, `veth`, `bridge`, `cgroup2`, BPF cgroup2 (`CONFIG_BPF_SYSCALL=y`, `CONFIG_CGROUP_BPF=y`), and full `nftables` / `iptables` NAT support built into the CE4100 Linux `6.12.34` kernel.

That means **standard Docker Engine** works out of the box with full `docker0` bridge network isolation (`172.17.0.0/16`), outbound NAT, and `-p` port forwarding — no `--network=host`, no rootless `subuid`/`subgid` boilerplate, and no `--cgroups=disabled`.

## Quickstart (3 Commands in RAM)

```sh
# 1. Install Docker Engine & nftables (clock auto-syncs via ntpd on boot)
apk update && apk add --no-cache docker nftables

# 2. Start dockerd storing layers in RAM (/tmp/docker)
mkdir -p /tmp/docker
dockerd --data-root /tmp/docker --storage-driver overlay2 >/tmp/dockerd.log 2>&1 &

# 3. Run a standard bridge-isolated container
docker run --rm alpine:latest sh -c 'ip -4 addr; wget -qO- http://1.1.1.1/cdn-cgi/trace | head -n 4'
```

## Notes
- **Available RAM:** With `dockerd` running and `alpine:latest` pulled in `/tmp/docker`, ~`285 MiB` of RAM remains available.
- **Persistent storage:** To avoid using RAM for larger images/volumes, mount a USB flash drive or SD card and point `--data-root /mnt/usb/docker` at it.
- **Architecture:** Containers must support 32-bit `linux/386` (`i686`) images (e.g., `alpine`, `busybox`, `nginx`, `python`, `debian`, `redis`).
