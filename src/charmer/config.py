"""Site configuration: load, validate, and expose as typed objects.

The file is the record; prompts (in the phases that need them) are the
fallback for the handful of settings that have no safe file-wide default:
see ``phases/pangolin_phase.py``'s OIDC and SMTP-password handling.
Everything else is validated here, in one pass, so problems are reported
together instead of one SSH connection at a time.
"""

from __future__ import annotations

import ipaddress
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

_HOSTNAME_LABEL_RE = re.compile(r"^[a-zA-Z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?$")


def _valid_hostname(v: str) -> bool:
    return bool(v) and len(v) <= 253 and all(_HOSTNAME_LABEL_RE.match(label) for label in v.split("."))

VALID_ENVIRONMENTS = {"lab", "production"}
VALID_TLS_PROVIDERS = {"none", "self_signed", "acme", "import"}
VALID_SSH_AUTH = {"agent", "key", "password"}
VALID_DATABASES = {"postgres", "sqlite"}
VALID_MAINTENANCE_LOGO_SUFFIXES = {".png", ".jpg", ".jpeg", ".svg"}

# Bump whenever a config-file change needs operator action to carry forward:
# a renamed/removed key, a default that would silently change behavior, a key
# that becomes required. `load()` refuses to run against a config whose
# site.config_version doesn't match this, pointing at CHANGELOG.md instead of
# guessing intent from a stale file. Record what each bump was about there.
CONFIG_SCHEMA_VERSION = 1

# The Newt tag charmer proposes when it has nothing better to go on (charm
# init, adopting a Pangolin CLI container or an unpinned Newt). Bump it with
# each Newt release charmer has been run against.
DEFAULT_NEWT_TAG = "1.22.1"


def suggested_newt_tag(agents) -> str:
    """The tag most of the configured agents pin (ties: the first seen), so a
    new or adopted agent matches the fleet; DEFAULT_NEWT_TAG with no agents."""
    counts: dict[str, int] = {}
    for a in agents:
        tag = getattr(a, "image_tag", None) or (a.get("image_tag") if isinstance(a, dict) else None)
        if tag and tag != "latest":
            counts[tag] = counts.get(tag, 0) + 1
    if not counts:
        return DEFAULT_NEWT_TAG
    return max(counts, key=lambda t: counts[t])

# TCP ports that must be free on the Pangolin host before provisioning
# (SSH excluded; preflight checks that separately). 80/443 are Gerbil's own
# public listeners (wildcard-published, Traefik riding along via
# network_mode: service:gerbil; see pangolin-compose.yml.j2 and README
# "Ingress"). Pangolin/Postgres never leave the compose network at all,
# except for charmer's own loopback-only publishes (pangolin-compose.yml.j2);
# of those, only pangolin.postgres_loopback_port is checked by
# preflight, since it's the one likely to clash with a host-level Postgres.
REQUIRED_FREE_TCP_PORTS = [80, 443]
# Gerbil's WireGuard ports, host-published wildcard, exactly as the
# official compose does it. See README "Ingress".
REQUIRED_FREE_UDP_PORTS = [51820, 21820]


# Pangolin's own defaults for the address pools (server/lib/readConfigFile.ts,
# the same in 1.23.0 and 1.27.2). gerbil.block_size is the size of each exit
# node's address (one /30 per site or client tunnel comes out of it, so a /22
# holds 255); org subnet_group is handed whole to every new org (one address
# per site and client); utility_subnet_group gives each org its resource
# alias range.
PANGOLIN_POOL_DEFAULTS = {
    "gerbil_subnet_group": "100.89.137.0/18",
    "gerbil_block_size": 22,
    "org_subnet_group": "100.90.128.0/20",
    "org_utility_subnet_group": "100.96.128.0/20",
}
# gerbil.site_block_size, which charmer doesn't set: a pool block must be
# wider than one tunnel block.
PANGOLIN_SITE_BLOCK_SIZE = 30


class ConfigError(Exception):
    """Raised with a list of human-readable validation problems."""

    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("\n".join(problems))


@dataclass
class SSHTarget:
    user: str = "root"
    auth: str = "agent"
    key_file: str | None = None
    port: int = 22
    become: bool = True
    # Opt-in, per-host: once this host's key/agent auth is proven (preflight
    # already gates the whole pipeline on that), the `base` phase locks sshd
    # to key-only. Refused at config-load time when auth == "password":
    # that combination would lock the operator out on the very apply that
    # turns it on.
    disable_password_auth: bool = False


@dataclass
class NewtAgent:
    name: str
    ip: str
    ssh: SSHTarget
    image_tag: str = "latest"
    tun_device: str = "/dev/net/tun"
    docker_socket: bool = False
    # Pin the dashboard domain to pangolin.host.ip inside this agent's newt
    # container (compose `extra_hosts`), for agents that reach the Pangolin
    # host privately while its public address is only reachable through NAT.
    pangolin_via_host_ip: bool = False


@dataclass
class TLSConfig:
    provider: str = "self_signed"
    hostname: str = ""
    acme: dict = field(default_factory=dict)
    import_: dict = field(default_factory=dict)


@dataclass
class PangolinConfig:
    tag: str = "1.22.0"
    gerbil_tag: str = "1.5.0"
    traefik_tag: str = "v3.7.12"
    postgres_tag: str = "17"
    database: str = "postgres"
    postgres_user: str = "pangolin"
    base_domain: str | None = None
    # Pangolin's integration API (config.yml's `flags.enable_integration_api`
    # / `server.integration_port`, see pangolin_api.py). On by default, port
    # 3003, whether or not newt_agents are configured: the newt phase mints
    # credentials through it, and external tooling (e.g. a resource importer) uses
    # it too. integration_api.enabled: false turns it off (refused when
    # newt_agents are configured); integration_api.port overrides 3003.
    # Always published loopback-only
    # (127.0.0.1:<port>) on the Pangolin host either way -- charmer never
    # routes it through Traefik or any public interface, see README
    # "Ingress"; exposing it beyond the host is on you (e.g. an SSH tunnel),
    # not something charmer's managed Traefik config will do.
    integration_api_enabled: bool = True
    integration_api_port: int = 3003
    # Loopback-only host publish of the postgres container
    # (`127.0.0.1:<port>:5432`), for host-side tooling that can't just
    # `docker exec postgres psql` (e.g. a tool's SSH tunnel, a GUI
    # client over `ssh -L`). Defaults to 5432 with `database: postgres`;
    # an explicit null keeps the official layout's never-published postgres.
    # Never anything but 127.0.0.1: charmer has no knob for a wildcard publish.
    postgres_loopback_port: int | None = None
    # Pangolin's address pools (config.yml's `gerbil.subnet_group` /
    # `gerbil.block_size` and `orgs.subnet_group` /
    # `orgs.utility_subnet_group`). None = not rendered, Pangolin's own
    # default applies (see PANGOLIN_POOL_DEFAULTS). Pangolin reads them only
    # when it creates an exit node or an org, so they matter before the
    # first start; on a running site (or after a restore) they change
    # nothing already in the database.
    gerbil_subnet_group: str | None = None
    gerbil_block_size: int | None = None
    org_subnet_group: str | None = None
    org_utility_subnet_group: str | None = None


@dataclass
class MaintenanceConfig:
    """The Traefik-served "we'll be back" page shown for the dashboard host
    only (not resource subdomains, see README "Ingress") while `charmer
    shutdown` has pangolin/gerbil stopped. `logo` is a local file on the
    workstation, inlined as a data URI so the page needs no other assets."""

    logo: str | None = None
    message: str = "We'll be back shortly."


@dataclass
class SMTPConfig:
    """Pangolin config.yml's top-level `email:` section (confirmed against
    docs.pangolin.net; real schema key, unlike OIDC), used for password
    reset / invite / verification emails. `password` is deliberately not a
    field here: like the Newt Root API key, it is prompted once during the
    `pangolin` phase and pinned in state, never written to the config file
    (see pangolin_phase.py)."""

    enabled: bool = False
    host: str = ""
    port: int = 587
    user: str = ""
    no_reply: str = ""
    secure: bool = False
    tls_reject_unauthorized: bool = True


@dataclass
class SiteConfig:
    name: str
    environment: str
    config_version: int
    state_file: Path
    refuse_existing: bool
    host_ip: str
    host_hostname: str
    ssh: SSHTarget
    pangolin: PangolinConfig
    tls: TLSConfig
    maintenance: MaintenanceConfig
    smtp: SMTPConfig
    newt_agents: list[NewtAgent]
    restore_dump: str | None
    restore_destructive: bool
    # Optional: after a restore, widen any org's utilitySubnet narrower than
    # this prefix (see restore_phase.py). None = check and warn only.
    restore_utility_subnet_prefix: int | None
    monitor_ips: list[str]
    unattended_upgrades: bool
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def dashboard_host(self) -> str:
        """The host/IP the dashboard and Traefik's cert are named for.

        Falls back to the Pangolin host's own IP, valid only for
        provider self_signed (config.py enforces that elsewhere), so the
        rest of the pipeline (Pangolin's own base_url, the cert's CN/SAN,
        the handoff landing card) all agree on one answer instead of
        drifting.
        """
        return self.tls.hostname or self.host_ip

    @property
    def public_scheme(self) -> str:
        return "http" if self.tls.provider == "none" else "https"

    @property
    def base_url(self) -> str:
        return f"{self.public_scheme}://{self.dashboard_host}"


_MISSING = object()


def _address_pools(raw: dict, problems: list[str]) -> dict:
    """pangolin.address_pools.*: each key optional; checked alone and, with
    Pangolin's defaults filled in for the unset ones, for overlaps."""
    out: dict = {}
    nets: dict[str, ipaddress.IPv4Network] = {}
    for key in ("gerbil_subnet_group", "org_subnet_group", "org_utility_subnet_group"):
        val = _get(raw, f"pangolin.address_pools.{key}")
        out[key] = None
        if val is None:
            nets[key] = ipaddress.ip_network(PANGOLIN_POOL_DEFAULTS[key], strict=False)
            continue
        try:
            net = ipaddress.ip_network(str(val), strict=True)
        except ValueError as e:
            problems.append(f"pangolin.address_pools.{key} must be an IPv4 network like "
                            f"{PANGOLIN_POOL_DEFAULTS[key].replace('137', '128')}, got {val!r} ({e})")
            continue
        if net.version != 4 or not (8 <= net.prefixlen <= 28):
            problems.append(f"pangolin.address_pools.{key} must be an IPv4 network from /8 to /28, got {val}")
            continue
        out[key] = str(net)
        nets[key] = net

    bs = _get(raw, "pangolin.address_pools.gerbil_block_size")
    out["gerbil_block_size"] = None
    if bs is not None:
        if isinstance(bs, bool) or not isinstance(bs, int) or not (8 <= bs < PANGOLIN_SITE_BLOCK_SIZE):
            problems.append("pangolin.address_pools.gerbil_block_size must be a prefix length from 8 to "
                            f"{PANGOLIN_SITE_BLOCK_SIZE - 1} (each exit node's address; one "
                            f"/{PANGOLIN_SITE_BLOCK_SIZE} per tunnel comes out of it), got {bs!r}")
        else:
            out["gerbil_block_size"] = bs
            group = nets.get("gerbil_subnet_group")
            if group is not None and bs < group.prefixlen:
                problems.append(f"pangolin.address_pools.gerbil_block_size /{bs} is wider than "
                                f"gerbil_subnet_group {group}: no exit node address fits in it")

    names = list(nets)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            if nets[a].overlaps(nets[b]):
                problems.append(f"pangolin.address_pools: {a} {nets[a]} overlaps {b} {nets[b]} "
                                "(unset keys count as Pangolin's defaults)")
    return out


def _get(d: dict, path: str, default=None):
    cur = d
    for key in path.split("."):
        if not isinstance(cur, dict) or key not in cur:
            return default
        cur = cur[key]
    return cur


def _anchor(d: dict, key: str, base: Path) -> None:
    """Rewrite d[key] (a local file path) to be absolute: `~` expanded, and a
    relative path taken relative to the config file's directory, not the
    working directory. Otherwise running charm from another directory reads
    (or, for the state file, writes) a different file than the one the config
    means, e.g. another tool's `.state/<site>.json` in that directory."""
    if isinstance(d, dict) and d.get(key):
        d[key] = str(base / Path(os.path.expanduser(str(d[key]))))


def _anchor_local_paths(raw: dict, base: Path) -> None:
    for sect, key in (("provision", "state_file"), ("restore", "postgres_dump"),
                      ("maintenance", "logo"), ("ssh", "key_file")):
        _anchor(raw.get(sect), key, base)
    tls_import = (raw.get("tls") or {}).get("import") if isinstance(raw.get("tls"), dict) else None
    for key in ("fullchain", "privkey"):
        _anchor(tls_import, key, base)
    for a in raw.get("newt_agents") or []:
        if isinstance(a, dict):
            _anchor(a.get("ssh"), "key_file", base)


def _validate_ssh(raw: dict, label: str, problems: list[str]) -> SSHTarget:
    auth = _get(raw, "auth", "agent")
    key_file = _get(raw, "key_file")
    disable_password_auth = bool(_get(raw, "disable_password_auth", False))
    target = SSHTarget(
        user=_get(raw, "user", "root"),
        auth=auth,
        key_file=key_file,
        port=int(_get(raw, "port", 22)),
        become=bool(_get(raw, "become", True)),
        disable_password_auth=disable_password_auth,
    )
    if auth not in VALID_SSH_AUTH:
        problems.append(f"{label}.auth must be one of {sorted(VALID_SSH_AUTH)}, got {auth!r}")
    if auth == "key":
        if not key_file:
            problems.append(f"{label}.auth is 'key' but {label}.key_file is not set")
        elif not Path(os.path.expanduser(key_file)).exists():
            problems.append(f"{label}.key_file does not exist: {key_file}")
    if disable_password_auth and auth == "password":
        problems.append(
            f"{label}.disable_password_auth is true but {label}.auth is 'password'. "
            "That combination would lock the operator out on the apply that turns it "
            "on; set auth to 'key' or 'agent' first, confirm SSH works, then enable this")
    return target


def load(path: str | Path) -> SiteConfig:
    path = Path(path)
    if not path.exists():
        raise ConfigError([f"Config file not found: {path}"])

    with open(path) as f:
        raw = yaml.safe_load(f) or {}

    raw_version = _get(raw, "site.config_version")
    if raw_version is None:
        raise ConfigError([
            "site.config_version is missing. This config predates charmer's "
            "config-version tracking. Check CHANGELOG.md for any config-affecting "
            "changes, update the file to match config.example.yml's current shape, "
            f"then add `config_version: {CONFIG_SCHEMA_VERSION}` to the site: block."
        ])
    if not isinstance(raw_version, int) or isinstance(raw_version, bool) or raw_version < 0:
        raise ConfigError([f"site.config_version must be a non-negative integer, got {raw_version!r}"])
    if raw_version < CONFIG_SCHEMA_VERSION:
        raise ConfigError([
            f"site.config_version is {raw_version}, charmer expects {CONFIG_SCHEMA_VERSION}. "
            "Config-affecting changes landed between those versions; check CHANGELOG.md, "
            f"update the file accordingly, then bump config_version to {CONFIG_SCHEMA_VERSION}."
        ])
    if raw_version > CONFIG_SCHEMA_VERSION:
        raise ConfigError([
            f"site.config_version is {raw_version}, this charmer only understands up to "
            f"{CONFIG_SCHEMA_VERSION}. This config was written for a newer charmer release."
        ])

    _anchor_local_paths(raw, path.resolve().parent)

    problems: list[str] = []

    # --- site ---
    name = _get(raw, "site.name")
    if not name:
        problems.append("site.name is required")
    environment = _get(raw, "site.environment", "lab")
    if environment not in VALID_ENVIRONMENTS:
        problems.append(f"site.environment must be one of {sorted(VALID_ENVIRONMENTS)}, got {environment!r}")

    # --- ssh (pangolin host) ---
    ssh = _validate_ssh(raw.get("ssh") or {}, "ssh", problems)

    # --- pangolin host + app ---
    host_ip = str(_get(raw, "pangolin.host.ip", ""))
    try:
        ipaddress.ip_address(host_ip)
    except ValueError:
        problems.append(f"pangolin.host.ip: invalid or placeholder IP: {host_ip!r}")

    # Optional: the OS-level hostname `base` sets on the Pangolin host
    # (hostnamectl + /etc/hosts), unrelated to tls.hostname/dashboard_host
    # (the DNS name Traefik's cert and Pangolin's base_url use) or host_ip
    # (what charmer connects to). Omit to leave the host's current hostname
    # untouched; `base` then falls back to an interactive prompt instead
    # (Enter to skip), same shape as monitor.ips. See README "base".
    host_hostname = str(_get(raw, "pangolin.host.hostname", "") or "").strip()
    if host_hostname and not _valid_hostname(host_hostname):
        problems.append(f"pangolin.host.hostname: invalid hostname: {host_hostname!r}")

    database = _get(raw, "pangolin.database", "postgres")
    if database not in VALID_DATABASES:
        problems.append(f"pangolin.database must be one of {sorted(VALID_DATABASES)}, got {database!r}")
    if environment == "production" and database == "sqlite":
        problems.append("sqlite is lab-only; production requires postgres")

    base_domain = _get(raw, "pangolin.base_domain")
    if not base_domain:
        problems.append(
            "pangolin.base_domain is required: Pangolin CE refuses to start "
            "('Validation error: At least one domain must be defined') without "
            "at least one domain configured; it cannot be added later from the "
            "dashboard before first boot")

    for tag_key in ("tag", "gerbil_tag", "traefik_tag", "postgres_tag"):
        raw_tag = _get(raw, f"pangolin.{tag_key}")
        if raw_tag is not None and not isinstance(raw_tag, str):
            problems.append(
                f"pangolin.{tag_key} must be quoted; YAML read it as the "
                f"{type(raw_tag).__name__} {raw_tag!r}, not a version string. "
                f"Quote it: pangolin.{tag_key}: \"{raw_tag}\"")

    integration_api_enabled = bool(_get(raw, "pangolin.integration_api.enabled", True))
    integration_api_port = int(_get(raw, "pangolin.integration_api.port", 3003))
    # 3001/8091 are charmer's other loopback-only publishes on this same host
    # (Pangolin's own API, the maintenance page; see pangolin-compose.yml.j2)
    # -- keep this pair in sync with pangolin_phase.py's MAINTENANCE_PORT.
    if not (1 <= integration_api_port <= 65535):
        problems.append(f"pangolin.integration_api.port must be 1-65535, got {integration_api_port}")
    elif integration_api_port in (3001, 8091):
        problems.append(
            f"pangolin.integration_api.port {integration_api_port} collides with a port charmer "
            "already publishes loopback-only on the Pangolin host (3001 Pangolin's own API, 8091 "
            "the maintenance page)")

    # Absent -> 5432 whenever postgres is the database; an explicit null
    # opts out of the publish entirely.
    postgres_loopback_port_raw = _get(raw, "pangolin.postgres_loopback_port", _MISSING)
    if postgres_loopback_port_raw is _MISSING:
        postgres_loopback_port_raw = 5432 if database == "postgres" else None
    postgres_loopback_port: int | None = None
    if postgres_loopback_port_raw is not None:
        if isinstance(postgres_loopback_port_raw, bool) or not isinstance(postgres_loopback_port_raw, int):
            problems.append(f"pangolin.postgres_loopback_port must be a port number (or null), "
                            f"got {postgres_loopback_port_raw!r}")
        elif not (1 <= postgres_loopback_port_raw <= 65535):
            problems.append(f"pangolin.postgres_loopback_port must be 1-65535, got {postgres_loopback_port_raw}")
        elif database != "postgres":
            problems.append("pangolin.postgres_loopback_port is set but pangolin.database is not postgres")
        elif postgres_loopback_port_raw in (3001, 8091, integration_api_port):
            problems.append(
                f"pangolin.postgres_loopback_port {postgres_loopback_port_raw} collides with a port "
                "charmer already publishes loopback-only on the Pangolin host (3001 Pangolin's own "
                f"API, 8091 the maintenance page, {integration_api_port} the integration API)")
        else:
            postgres_loopback_port = postgres_loopback_port_raw

    pools = _address_pools(raw, problems)

    pangolin = PangolinConfig(
        tag=str(_get(raw, "pangolin.tag", "1.22.0")),
        gerbil_tag=str(_get(raw, "pangolin.gerbil_tag", "1.5.0")),
        traefik_tag=str(_get(raw, "pangolin.traefik_tag", "v3.7.12")),
        postgres_tag=str(_get(raw, "pangolin.postgres_tag", "17")),
        database=database,
        postgres_user=_get(raw, "pangolin.postgres_user", "pangolin"),
        base_domain=base_domain,
        integration_api_enabled=integration_api_enabled,
        integration_api_port=integration_api_port,
        postgres_loopback_port=postgres_loopback_port,
        **pools,
    )

    # --- tls ---
    tls = TLSConfig(
        provider=_get(raw, "tls.provider", "self_signed"),
        hostname=_get(raw, "tls.hostname", ""),
        acme=_get(raw, "tls.acme", {}) or {},
        import_=_get(raw, "tls.import", {}) or {},
    )
    if tls.provider not in VALID_TLS_PROVIDERS:
        problems.append(f"tls.provider must be one of {sorted(VALID_TLS_PROVIDERS)}, got {tls.provider!r}")
    if tls.provider == "none" and environment == "production":
        problems.append("tls.provider 'none' is refused when site.environment is 'production'")
    hostname_optional = tls.provider == "self_signed"
    if tls.provider in {"self_signed", "acme", "import"} and not tls.hostname and not hostname_optional:
        problems.append(f"tls.hostname is required for provider {tls.provider!r}")
    if tls.provider == "acme":
        if not tls.acme.get("directory_url"):
            problems.append("tls.acme.directory_url is required for provider 'acme'")
        if not tls.acme.get("email"):
            problems.append("tls.acme.email is required for provider 'acme'")
    if tls.provider == "import":
        for k in ("fullchain", "privkey"):
            p = tls.import_.get(k)
            if not p:
                problems.append(f"tls.import.{k} is required for provider 'import'")
            elif not Path(os.path.expanduser(p)).exists():
                problems.append(f"tls.import.{k} does not exist: {p}")

    # --- newt agents ---
    agents_raw = raw.get("newt_agents") or []
    agents: list[NewtAgent] = []
    seen_names: set[str] = set()
    seen_ips: set[str] = set()
    for i, a in enumerate(agents_raw):
        aname = a.get("name") or f"newt-{i + 1}"
        aip = str(a.get("ip", ""))
        try:
            ipaddress.ip_address(aip)
        except ValueError:
            problems.append(f"newt_agents[{i}] ({aname}): invalid or placeholder IP: {aip!r}")
        if aname in seen_names:
            problems.append(f"newt_agents[{i}]: duplicate name {aname!r}")
        if aip in seen_ips or aip == host_ip:
            problems.append(f"newt_agents[{i}] ({aname}): IP {aip} collides with another host")
        seen_names.add(aname)
        seen_ips.add(aip)
        agent_ssh = _validate_ssh(a.get("ssh") or {}, f"newt_agents[{i}].ssh", problems)
        image_tag = a.get("image_tag", "latest")
        if image_tag in (None, "", "latest"):
            problems.append(
                f"newt_agents[{i}] ({aname}): image_tag must be a pinned version, not "
                "'latest' or empty; an unpinned Newt can outrun the server-side "
                "Pangolin/Gerbil version and break compatibility silently")
        via_host_ip = a.get("pangolin_via_host_ip")
        if via_host_ip is None:
            via_host_ip = False
        if not isinstance(via_host_ip, bool):
            problems.append(f"newt_agents[{i}] ({aname}): pangolin_via_host_ip must be true or false, "
                            f"got {via_host_ip!r}")
            via_host_ip = False
        elif via_host_ip and not tls.hostname:
            problems.append(
                f"newt_agents[{i}] ({aname}): pangolin_via_host_ip needs tls.hostname: without it "
                "the Pangolin endpoint is already pangolin.host.ip, there's no name to pin")
        agents.append(NewtAgent(
            name=aname, ip=aip, ssh=agent_ssh, image_tag=str(image_tag),
            tun_device=a.get("tun_device", "/dev/net/tun"),
            docker_socket=bool(a.get("docker_socket", False)),
            pangolin_via_host_ip=via_host_ip,
        ))

    if agents and integration_api_enabled is False:
        problems.append(
            "pangolin.integration_api.enabled is false but newt_agents are configured: "
            "the newt phase needs the integration API to mint their credentials")

    # --- maintenance page ---
    logo = _get(raw, "maintenance.logo")
    if logo:
        logo_path = Path(os.path.expanduser(str(logo)))
        if not logo_path.exists():
            problems.append(f"maintenance.logo does not exist: {logo}")
        elif logo_path.suffix.lower() not in VALID_MAINTENANCE_LOGO_SUFFIXES:
            problems.append(
                f"maintenance.logo must be one of {sorted(VALID_MAINTENANCE_LOGO_SUFFIXES)}, "
                f"got {logo_path.suffix!r}")
    maintenance = MaintenanceConfig(
        logo=logo,
        message=_get(raw, "maintenance.message", "We'll be back shortly."),
    )

    # --- smtp (Pangolin config.yml's `email:` section: password reset /
    # invite emails; smtp_pass is prompted + pinned in state at provision
    # time, never stored here; see pangolin_phase.py) ---
    smtp_enabled = bool(_get(raw, "smtp.enabled", False))
    smtp = SMTPConfig(
        enabled=smtp_enabled,
        host=_get(raw, "smtp.host", ""),
        port=int(_get(raw, "smtp.port", 587)),
        user=_get(raw, "smtp.user", ""),
        no_reply=_get(raw, "smtp.no_reply", ""),
        secure=bool(_get(raw, "smtp.secure", False)),
        tls_reject_unauthorized=bool(_get(raw, "smtp.tls_reject_unauthorized", True)),
    )
    if smtp_enabled:
        for field_name in ("host", "user", "no_reply"):
            if not getattr(smtp, field_name):
                problems.append(f"smtp.{field_name} is required when smtp.enabled is true")

    # --- restore ---
    restore_dump = _get(raw, "restore.postgres_dump")
    if restore_dump and not str(restore_dump).endswith(".sql.gz"):
        problems.append("restore.postgres_dump must be a .sql.gz PostgreSQL dump")

    utility_prefix_raw = _get(raw, "restore.utility_subnet_prefix")
    restore_utility_subnet_prefix: int | None = None
    if utility_prefix_raw is not None:
        if (isinstance(utility_prefix_raw, bool) or not isinstance(utility_prefix_raw, int)
                or not (16 <= utility_prefix_raw <= 29)):
            problems.append(f"restore.utility_subnet_prefix must be an integer prefix length 16-29, "
                            f"got {utility_prefix_raw!r}")
        else:
            restore_utility_subnet_prefix = utility_prefix_raw

    # --- monitor (optional) ---
    # Admin/monitoring source IPs the `base` phase scopes ssh to, on both the
    # Pangolin host and every Newt agent, instead of leaving it open to
    # anywhere; see base_setup.py. Omit entirely (or leave the list empty)
    # to keep today's behavior (ssh open to all sources).
    monitor_ips_raw = _get(raw, "monitor.ips") or []
    monitor_ips: list[str] = []
    if not isinstance(monitor_ips_raw, list):
        problems.append("monitor.ips must be a list of IP addresses or CIDR ranges")
    else:
        for i, ip in enumerate(monitor_ips_raw):
            ip = str(ip).strip()
            try:
                ipaddress.ip_network(ip, strict=False)
            except ValueError:
                problems.append(f"monitor.ips[{i}]: invalid IP or CIDR: {ip!r}")
                continue
            monitor_ips.append(ip)

    # --- base (optional) ---
    # Defaults to True (leave the OS's own unattended-upgrades/apt-daily-
    # upgrade.timer alone) so an existing config's behavior doesn't change
    # under it; set base.unattended_upgrades: false to have `base` mask both
    # units instead, closing the same package-drift-outside-the-provisioner's-
    # control gap on the OS's own silent schedule. Purely additive and
    # optional, so no config_version bump.
    unattended_upgrades = bool(_get(raw, "base.unattended_upgrades", True))

    if problems:
        raise ConfigError(problems)

    state_file = Path(_get(raw, "provision.state_file") or path.resolve().parent / ".state" / f"{name}.json")

    return SiteConfig(
        name=name,
        environment=environment,
        config_version=raw_version,
        state_file=state_file,
        refuse_existing=bool(_get(raw, "provision.refuse_existing", True)),
        host_ip=host_ip,
        host_hostname=host_hostname,
        ssh=ssh,
        pangolin=pangolin,
        tls=tls,
        maintenance=maintenance,
        smtp=smtp,
        newt_agents=agents,
        restore_dump=restore_dump,
        restore_destructive=bool(_get(raw, "restore.destructive", False)),
        restore_utility_subnet_prefix=restore_utility_subnet_prefix,
        monitor_ips=monitor_ips,
        unattended_upgrades=unattended_upgrades,
        raw=raw,
    )
