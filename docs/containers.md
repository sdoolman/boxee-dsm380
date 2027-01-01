# Running Network-Isolated Containers (Podman + `pasta`)

Alpine `3.25` (`i686`) on the Boxee Box boots via `switch_root` onto a real `tmpfs /` (`384 MiB`), with `/tmp` (`256 MiB`), `/dev/shm` (`1777`), `/dev/net/tun` (`666`), `overlay`, `veth`, `bridge`, `cgroup2`, and `CONFIG_BPF_SYSCALL=y` + `CONFIG_CGROUP_BPF=y` all ready out of the box.

## Rootless Network-Isolated Containers (`--network=pasta`)

On `i686` Podman `6.2.1`:
- `netavark` hits a 32-bit `netlink-packet-route` bug (`Invalid IFLA_MAP value ... Expected at least 32 bytes, received 28 bytes`).
- `slirp4netns` was removed in Podman `6.2.1`.
- **`--network=pasta`** (`passt`) provides full isolated network namespaces, outbound NAT, and port forwarding without `--network=host` and without any `crun --no-pivot` wrapper.

```sh
# 1. Install container stack in RAM (clock auto-syncs via ntpd on boot)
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

## Rootful BPF cgroup2

With `CONFIG_BPF_SYSCALL=y` and `CONFIG_CGROUP_BPF=y` enabled in `kernel/ce4100.fragment`, rootful Podman runs with full cgroup2 support (no `--cgroups=disabled` required):

```sh
podman --root /tmp/pod-r/store --runroot /tmp/pod-r/run --storage-driver overlay \
    run --rm --network=none docker.io/library/alpine:latest \
    sh -c "uname -r; cat /proc/self/cgroup"
```
