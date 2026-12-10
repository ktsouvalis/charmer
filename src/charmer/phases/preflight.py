"""Preflight: read-only validation of the Pangolin host and every Newt
agent before anything is changed. Safe to run against any host at any time,
including production, where it should refuse on existing artifacts.
"""

from __future__ import annotations

import ipaddress
import shlex

from ..config import REQUIRED_FREE_TCP_PORTS, REQUIRED_FREE_UDP_PORTS
from ..hostchecks import (DOCKER_DAEMON_JSON_PROBE, DOCKER_TCP_PORTS, DOCKERD_CMDLINE_PROBE,
                          SSH_SOCKET_CONFLICT_FIX, docker_tcp_findings, ssh_socket_conflict,
                          tcp_probe_verdict)
from .base import Phase, PhaseContext
from .pangolin_phase import MAINTENANCE_TAG, pangolin_image_tag

# What each completed phase legitimately occupies, so a resumed run doesn't
# flag its own footprint as a problem. Coarse (port number only, not bind
# address); same simplification akropolis's preflight makes.
PHASE_TCP_PORTS: dict[str, set[int]] = {"pangolin": {80, 443}}
PHASE_UDP_PORTS: dict[str, set[int]] = {"pangolin": {51820, 21820}}
PHASE_CONTAINERS: dict[str, tuple[str, ...]] = {"pangolin": ("pangolin", "gerbil", "traefik", "postgres")}

MIN_FREE_GB = 10

TUN_LXC_HINT = (
    "if this host is an unprivileged LXC container, the fix is on the "
    "hypervisor side, not here: add `lxc.cgroup2.devices.allow: c 10:200 rwm` "
    "and `lxc.mount.entry: /dev/net/tun dev/net/tun none bind,create=file` to "
    "its <id>.conf, or make the container privileged / use a VM instead"
)

def image_refs(cfg) -> list[tuple[str, str, str]]:
    """Every (namespace, repository, tag) the pangolin and newt phases will
    pull from Docker Hub, deduplicated, in pull order."""
    refs = [("fosrl", "pangolin", pangolin_image_tag(cfg)),
            ("fosrl", "gerbil", cfg.pangolin.gerbil_tag),
            ("library", "traefik", cfg.pangolin.traefik_tag)]
    if cfg.pangolin.database == "postgres":
        refs.append(("library", "postgres", cfg.pangolin.postgres_tag))
    refs.append(("library", "nginx", MAINTENANCE_TAG))
    refs += [("fosrl", "newt", a.image_tag) for a in cfg.newt_agents]
    seen: set = set()
    return [r for r in refs if not (r in seen or seen.add(r))]


def image_ref_name(ref: tuple[str, str, str]) -> str:
    ns, repo, tag = ref
    return f"{repo}:{tag}" if ns == "library" else f"{ns}/{repo}:{tag}"


def tag_check_verdict(code: str) -> bool | None:
    """Docker Hub's answer for one tag: 200 exists, 404 doesn't, anything
    else (no internet, rate limit, curl missing) means it couldn't be told."""
    code = (code or "").strip()
    if code == "200":
        return True
    if code == "404":
        return False
    return None


# Distros base's Docker CE repo setup knows (download.docker.com/linux/<ID>).
AGENT_DISTROS = {"ubuntu", "debian"}


class PreflightPhase(Phase):
    name = "preflight"
    read_only = True

    def plan(self, ctx: PhaseContext) -> list[str]:
        cfg = ctx.cfg
        pg_port = cfg.pangolin.postgres_loopback_port
        pg_note = f" + {pg_port} (Postgres, loopback publish)" if pg_port else ""
        lines = [
            f"SSH to the Pangolin host ({cfg.host_ip}) as {cfg.ssh.user!r} (auth: {cfg.ssh.auth}) "
            "and run read-only checks: reachability + sudo, OS release, free disk, required ports",
            f"required TCP ports free: {', '.join(map(str, REQUIRED_FREE_TCP_PORTS))} "
            f"(Gerbil/Traefik){pg_note} / UDP: {', '.join(map(str, REQUIRED_FREE_UDP_PORTS))} (Gerbil/WireGuard)",
        ]
        if cfg.refuse_existing:
            lines.append("REFUSE the host if it already carries pangolin/gerbil/traefik/postgres containers")
        lines.append("state-aware: footprint of already-completed phases is expected, not a failure")
        docker_tcp = ("REFUSE (production)" if cfg.environment == "production" else "warn (lab)")
        lines.append(f"every host: {docker_tcp} if a Docker API is reachable over TCP (a listener on "
                     f"{'/'.join(map(str, DOCKER_TCP_PORTS))}, dockerd on any other non-Swarm TCP port, or a tcp:// host "
                     "in daemon.json / dockerd's args): report only, nothing is changed")
        lines.append("every host: warn if ssh.socket owns the ssh port alongside an enabled ssh.service "
                     "(any sshd reload/restart there kills the listener)")
        if cfg.tls.provider != "none" and cfg.tls.hostname:
            note = "hard requirement" if cfg.tls.provider == "acme" else "warning only"
            lines.append(f"DNS: {cfg.tls.hostname} resolves to *something* ({note}); NAT/firewalling "
                         "beyond that is yours to verify by hand")
        lines.append("every pinned image tag (Pangolin, Gerbil, Traefik, Postgres, the maintenance page, "
                     "each agent's Newt) exists on Docker Hub, asked from the Pangolin host: a missing tag "
                     "fails, an unanswered check is a warning")
        if cfg.newt_agents:
            lines.append(f"for each of {len(cfg.newt_agents)} Newt agent(s): SSH reachability + sudo, "
                         "OS release (warn unless Ubuntu/Debian), Docker presence, and a REAL TUN "
                         "capability test (create + delete a probe WireGuard-capable tun interface as root, not just checking the device file exists)")
            if any(a.pangolin_via_host_ip for a in cfg.newt_agents):
                lines.append(f"for agents with pangolin_via_host_ip: {cfg.host_ip} is a private address "
                             "and reachable on 443 from the agent (warn only)")
        return lines

    def apply(self, ctx: PhaseContext) -> None:
        cfg = ctx.cfg
        done = {"pangolin"} if ctx.state.phase_status("pangolin") == "done" else set()
        midlife = bool(done)
        expected_tcp: set[int] = set()
        expected_udp: set[int] = set()
        for p in done:
            expected_tcp |= PHASE_TCP_PORTS.get(p, set())
            expected_udp |= PHASE_UDP_PORTS.get(p, set())
        if "pangolin" in done and cfg.pangolin.postgres_loopback_port:
            expected_tcp.add(cfg.pangolin.postgres_loopback_port)

        host = ctx.host
        self._check_host(ctx, host, cfg, done, midlife, expected_tcp, expected_udp)
        self._check_images(ctx, host)

        for agent in ctx.agents:
            self._check_agent(ctx, agent)

    def _check_host(self, ctx: PhaseContext, conn, cfg, done, midlife, expected_tcp, expected_udp) -> None:
        node = conn.name
        try:
            conn.connect()
            r = conn.run("id -u")
            if r.ok and r.out == "0":
                ctx.record(node, "ssh + root/sudo", True, f"uid 0 as {cfg.ssh.user}")
            elif cfg.ssh.become:
                r2 = conn.run("id -u", sudo=True)
                ctx.record(node, "ssh + root/sudo", r2.ok and r2.out == "0",
                           "sudo -n works" if r2.ok else f"sudo failed: {r2.err}")
            else:
                ctx.record(node, "ssh + root/sudo", False, f"connected as uid {r.out} without become=true")
                return
        except Exception as exc:  # noqa: BLE001
            ctx.record(node, "ssh + root/sudo", False, str(exc))
            return

        r = conn.run(". /etc/os-release && echo $ID $VERSION_ID")
        expected = "ubuntu 24.04"
        ctx.record(node, "os release", r.out == expected, r.out or r.err, warn=(r.out != expected))

        r = conn.run("df --output=avail -BG / | tail -1 | tr -dc 0-9")
        if r.ok and r.out:
            free_gb = int(r.out)
            low = free_gb < MIN_FREE_GB
            ctx.record(node, "free disk on /", not low,
                       f"{free_gb} GB free (need >= {MIN_FREE_GB}"
                       + (", warning only; already provisioned)" if low and midlife else ")"),
                       warn=(low and midlife))
        else:
            ctx.record(node, "free disk on /", False, r.err or "df failed")

        r = conn.run("ss -Htln | awk '{print $4}'")
        listening_tcp: set[int] = set()
        for addr in r.out.splitlines():
            try:
                listening_tcp.add(int(addr.rsplit(":", 1)[-1]))
            except ValueError:
                pass
        required_tcp = set(REQUIRED_FREE_TCP_PORTS)
        if cfg.pangolin.postgres_loopback_port:
            required_tcp.add(cfg.pangolin.postgres_loopback_port)
        occupied = sorted((required_tcp & listening_tcp) - expected_tcp)
        owned = sorted(required_tcp & listening_tcp & expected_tcp)
        detail = f"occupied: {occupied}" if occupied else "all free"
        if owned:
            detail += f" (ignoring {owned}, owned by completed phases)"
        ctx.record(node, "required TCP ports free", not occupied, detail)

        r = conn.run("ss -Hulnp | awk '{print $5}'")
        listening_udp: set[int] = set()
        for addr in r.out.splitlines():
            try:
                listening_udp.add(int(addr.rsplit(":", 1)[-1]))
            except ValueError:
                pass
        occupied_udp = sorted((set(REQUIRED_FREE_UDP_PORTS) & listening_udp) - expected_udp)
        ctx.record(node, "required UDP ports free", not occupied_udp,
                   f"occupied: {occupied_udp}" if occupied_udp else "all free")

        if cfg.refuse_existing:
            artifacts: list[str] = []
            r = conn.run("command -v docker >/dev/null && "
                         "docker ps --format '{{.Names}}' | grep -Ei 'pangolin|gerbil|traefik|postgres' || true")
            owned_names = PHASE_CONTAINERS.get("pangolin", ()) if "pangolin" in done else ()
            foreign = [n for n in r.out.splitlines() if n and not any(pat in n for pat in owned_names)]
            if foreign:
                artifacts.append(f"containers: {', '.join(foreign)}")
            ctx.record(node, "no existing pangolin artifacts", not artifacts,
                       "; ".join(artifacts) if artifacts else "clean host",
                       warn=(bool(artifacts) and midlife))

        if cfg.tls.provider != "none" and cfg.tls.hostname:
            hard = cfg.tls.provider == "acme"
            try:
                r = conn.run(f"getent ahostsv4 {cfg.tls.hostname} | awk '{{print $1}}' | sort -u")
                resolved = r.out.splitlines() if r.ok else []
                ctx.record(node, f"DNS {cfg.tls.hostname} resolves", bool(resolved),
                           f"resolves to {resolved or 'nothing'}", warn=(not resolved and not hard))
            except Exception as exc:  # noqa: BLE001
                ctx.record(node, f"DNS {cfg.tls.hostname} resolves", False, str(exc), warn=not hard)

        self._check_hazards(ctx, conn)

    def _check_images(self, ctx: PhaseContext, conn) -> None:
        """Ask Docker Hub, from the Pangolin host, whether every pinned tag
        exists, so a typo (or Pangolin's `postgresql-<version>` naming) fails
        here instead of halfway through a pull."""
        node = conn.name
        missing, unknown = [], []
        for ref in image_refs(ctx.cfg):
            ns, repo, tag = ref
            url = f"https://hub.docker.com/v2/namespaces/{ns}/repositories/{repo}/tags/{tag}"
            r = conn.run(f"command -v curl >/dev/null && curl -s -o /dev/null -m 10 -w '%{{http_code}}' "
                         f"{shlex.quote(url)}", sudo=False)
            verdict = tag_check_verdict(r.out if r.ok else "")
            if verdict is False:
                missing.append(image_ref_name(ref))
            elif verdict is None:
                unknown.append(image_ref_name(ref))
        if missing:
            ctx.record(node, "image tags exist on Docker Hub", False, "not found: " + ", ".join(missing))
        elif unknown:
            ctx.record(node, "image tags exist on Docker Hub", False,
                       "couldn't check (no curl, no internet or rate-limited): " + ", ".join(unknown), warn=True)
        else:
            ctx.record(node, "image tags exist on Docker Hub", True, f"{len(image_refs(ctx.cfg))} images")

    def _check_agent(self, ctx: PhaseContext, conn) -> None:
        node = conn.name
        try:
            conn.connect()
            r = conn.run("id -u")
            ok = r.ok
            ctx.record(node, "ssh reachable", ok, "" if ok else r.err)
            if not ok:
                return
        except Exception as exc:  # noqa: BLE001
            ctx.record(node, "ssh reachable", False, str(exc))
            return

        r = conn.run(". /etc/os-release && echo $ID $VERSION_ID")
        distro = r.out.split()[0] if r.out else ""
        supported = distro in AGENT_DISTROS
        ctx.record(node, "os release", supported,
                   (r.out or r.err) + ("" if supported else
                                       "; base can only install Docker CE on ubuntu/debian, so Docker "
                                       "must already be present here"),
                   warn=not supported)

        r = conn.run("command -v docker && docker compose version", sudo=False)
        ctx.record(node, "docker present", r.ok, "will be installed by the base phase" if not r.ok else r.out, warn=not r.ok)

        # Real capability test, not just `test -c /dev/net/tun`: a device
        # node can exist and still be blocked at the cgroup layer (this is
        # exactly the failure mode of an unprivileged LXC container without
        # the tun device passed through: the node is there, opening it
        # isn't permitted). Creating and tearing down an actual tun
        # interface proves the whole path end to end.
        probe = "chrmr0"
        r = conn.run(f"ip tuntap add dev {probe} mode tun && ip link delete {probe}", sudo=True)
        if r.ok:
            ctx.record(node, "TUN device capability", True, "created + tore down a probe tun interface")
        else:
            ctx.record(node, "TUN device capability", False, f"{r.err or r.out}; {TUN_LXC_HINT}")

        agent_cfg = next((a for a in ctx.cfg.newt_agents if a.name == node), None)
        if agent_cfg and agent_cfg.pangolin_via_host_ip:
            self._check_host_ip_route(ctx, conn)

        self._check_hazards(ctx, conn)

    def _check_host_ip_route(self, ctx: PhaseContext, conn) -> None:
        """pangolin_via_host_ip pins tls.hostname to pangolin.host.ip inside
        newt, so that address has to be the private one and reachable from
        here. Never blocking: on a new site a refused 443 is shown as info
        (network OK, nothing listening yet); a refusal once pangolin is done,
        or any timeout, is a warning (see tcp_probe_verdict)."""
        node, host_ip = conn.name, ctx.cfg.host_ip
        private = ipaddress.ip_address(host_ip).is_private
        ctx.record(node, "pangolin.host.ip is private", private,
                   "" if private else f"{host_ip} is public: pangolin_via_host_ip would still take "
                                      "the public path", warn=not private)
        r = conn.run(f"timeout 5 bash -c '</dev/tcp/{host_ip}/443'")
        level, detail = tcp_probe_verdict(r.rc, r.err, ctx.state.phase_status("pangolin") == "done")
        ok = level != "warn"
        ctx.record(node, f"reaches {host_ip}:443", ok,
                   detail if ok else f"{detail}; newt can't reach Pangolin at this address",
                   warn=not ok, info=level == "info")

    def _check_hazards(self, ctx: PhaseContext, conn) -> None:
        """Read-only hazard checks run on every host alike (see hostchecks.py
        for what each one means and how it was found)."""
        node = conn.name
        ss_out = conn.run("ss -Htlnp").out

        findings = docker_tcp_findings(ss_out, conn.run(DOCKER_DAEMON_JSON_PROBE).out,
                                       conn.run(DOCKERD_CMDLINE_PROBE).out)
        production = ctx.cfg.environment == "production"
        ctx.record(node, "no Docker API on TCP", not findings,
                   ("; ".join(findings) + ": anyone who can reach it is root on this host (and, if this "
                    "is a privileged container, on its hypervisor too); remove the tcp:// entry from "
                    "daemon.json `hosts` / dockerd's -H args and restart docker"
                    + ("" if production else " (warning only in lab; refused in production)"))
                   if findings else "unix socket only",
                   warn=bool(findings) and not production)

        port = conn.cfg.port
        conflict = ssh_socket_conflict(ss_out, port,
                                       conn.run("systemctl is-active ssh.socket").out,
                                       conn.run("systemctl is-enabled ssh.service").out)
        ctx.record(node, "sshd not fighting ssh.socket for its port", not conflict,
                   (f"systemd (ssh.socket) owns :{port} while ssh.service is also enabled: any sshd "
                    "reload/restart (e.g. an openssh upgrade) dies with 'Cannot bind any address' and "
                    "new logins fail. base's ssh.disable_password_auth switches this for you; by hand: "
                    f"`{SSH_SOCKET_CONFLICT_FIX}`") if conflict else "",
                   warn=conflict)

    def verify(self, ctx: PhaseContext) -> bool:
        failures = [c for c in ctx.checks if not c.ok and not c.warn]
        warnings = [c for c in ctx.checks if not c.ok and c.warn]
        if warnings:
            print(f"\npreflight warnings: {len(warnings)} (review above)")
        if failures:
            print(f"preflight FAILED: {len(failures)} blocking problem(s):")
            for c in failures:
                print(f"  ✘ [{c.host}] {c.name}: {c.detail}")
            return False
        print(f"\npreflight passed: {len(ctx.checks)} checks, {len(warnings)} warning(s).")
        return True
