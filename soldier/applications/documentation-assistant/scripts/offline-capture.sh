#!/usr/bin/env bash
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
# Offline check: records every network connection that the app containers open
# to anything outside the compose networks while you run `make run` and a demo session.
#
#   scripts/offline-capture.sh [seconds]      default 600; Ctrl-C ends early
#
# Disconnect the device from all networks first. Without root it samples each
# container's /proc/<pid>/net/{tcp,tcp6,udp,udp6} every second (connections that live
# < 1 s can be missed); as root it also runs tcpdump on all interfaces when available.
# Exit code 1 if any outbound connection was seen. Output: reports/offline-<ts>/.
. "$(dirname "$0")/lib.sh"
load_env
duration="${1:-600}"
out="$APP_DIR/reports/offline-$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p "$out"

tcpdump_pid=""
if [[ $EUID -eq 0 ]] && command -v tcpdump >/dev/null; then
  # Everything except loopback and the docker bridges' internal traffic is written to the pcap.
  tcpdump -i any -n -w "$out/capture.pcap" 'not net 127.0.0.0/8 and not net 172.16.0.0/12' >/dev/null 2>&1 &
  tcpdump_pid=$!
  log "tcpdump running (pid $tcpdump_pid) -> $out/capture.pcap"
fi

log "sampling container connections for ${duration} s (Ctrl-C to stop) -> $out"
python3 - "$duration" "$out" <<'PY'
import ipaddress, json, signal, subprocess, sys, time
duration, out = float(sys.argv[1]), sys.argv[2]
STATES = {"01": "ESTABLISHED", "02": "SYN_SENT", "03": "SYN_RECV", "04": "FIN_WAIT1", "05": "FIN_WAIT2", "06": "TIME_WAIT",
          "07": "CLOSE", "08": "CLOSE_WAIT", "09": "LAST_ACK", "0A": "LISTEN", "0B": "CLOSING"}

def sh(*cmd):
    return subprocess.run(cmd, capture_output=True, text=True).stdout.split()

def networks():
    nets = [ipaddress.ip_network("127.0.0.0/8"), ipaddress.ip_network("::1/128")]
    for nid in sh("docker", "network", "ls", "-q", "--filter", "label=com.docker.compose.project=doc-assistant"):
        for subnet in sh("docker", "network", "inspect", "-f", "{{range .IPAM.Config}}{{.Subnet}} {{end}}", nid):
            nets.append(ipaddress.ip_network(subnet))
    return nets

def containers():
    out = {}
    for cid in sh("docker", "ps", "-q", "--filter", "label=com.docker.compose.project=doc-assistant"):
        info = subprocess.run(["docker", "inspect", "-f", "{{.Name}} {{.State.Pid}}", cid], capture_output=True, text=True).stdout.split()
        if len(info) == 2 and info[1] != "0":
            out[info[0].lstrip("/")] = info[1]
    return out

def addr(hexaddr):
    ip, port = hexaddr.split(":")
    raw = bytes.fromhex(ip)
    if len(raw) == 4:
        return ipaddress.IPv4Address(raw[::-1]), int(port, 16)
    words = [raw[i:i + 4][::-1] for i in range(0, 16, 4)]
    a = ipaddress.IPv6Address(b"".join(words))
    return (a.ipv4_mapped or a), int(port, 16)

nets, seen, stop = networks(), {}, False
signal.signal(signal.SIGINT, lambda *_: globals().__setitem__("stop", True))
names = containers()
end = time.time() + duration
samples = 0
while not stop and time.time() < end:
    for name, pid in list(names.items()):
        for proto in ("tcp", "tcp6", "udp", "udp6"):
            try:
                lines = open(f"/proc/{pid}/net/{proto}").read().splitlines()[1:]
            except OSError:
                continue
            for line in lines:
                f = line.split()
                rip, rport = addr(f[2])
                if rip.is_unspecified or any(rip in n for n in nets if n.version == rip.version):
                    continue
                key = (name, proto, f"{rip}:{rport}", STATES.get(f[3], f[3]) if proto.startswith("tcp") else "udp")
                seen.setdefault(key, time.strftime("%H:%M:%S"))
    samples += 1
    if samples % 30 == 0:
        names = containers()  # containers restarted by a settings switch get new PIDs
    time.sleep(1)

rows = [{"container": k[0], "proto": k[1], "remote": k[2], "state": k[3], "first_seen": v} for k, v in sorted(seen.items())]
json.dump({"samples": samples, "networks": [str(n) for n in nets], "outbound": rows}, open(f"{out}/connections.json", "w"), indent=2)
print(f"samples: {samples}; containers: {', '.join(sorted(names))}")
print(f"outbound connections: {len(rows)}")
for r in rows:
    print(f"  {r['first_seen']} {r['container']:<34} {r['proto']:<5} {r['remote']:<40} {r['state']}")
sys.exit(1 if rows else 0)
PY
rc=$?
[[ -n "$tcpdump_pid" ]] && kill "$tcpdump_pid" 2>/dev/null || true
exit $rc
