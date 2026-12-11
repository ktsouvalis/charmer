<p align="center">
<img src="./assets/charmer-logo-no-bg.png" width="30%" />
</p>

Provision a single self-hosted [Pangolin](https://pangolin.net) Community
Edition node and separate [Newt](https://docs.pangolin.net) site agents over
SSH: a reviewable config file, a resumable
plan/confirm/apply/verify phase pipeline, pinned-secret state, a full
transcript of every command run, and matching `monitor`/`logs` tooling.

Charmer is its own small app: one Pangolin
host, no etcd/Patroni/HAProxy/keepalived (official Pangolin CE has no
self-hosted HA at all, that's an Enterprise-only capability, see
[Roadmap](#roadmap)), plus however many independently-addressed Newt agents
you point it at.

## Stack

Charmer orchestrates the following open-source technologies over SSH; it
doesn't bundle, modify, or redistribute any of them.

| Component | Role | Link |
| :--- | :--- | :--- |
| <img src="https://cdn.jsdelivr.net/gh/homarr-labs/dashboard-icons/png/pangolin.png" width="24" /> **Pangolin CE** | Identity-aware reverse proxy / dashboard | [pangolin.net](https://pangolin.net) |
| <img src="https://cdn.jsdelivr.net/gh/homarr-labs/dashboard-icons/png/pangolin.png" width="24" /> **Newt** | Site agent, outbound-only tunnel to Pangolin | [docs.pangolin.net](https://docs.pangolin.net) |
| <img src="https://cdn.jsdelivr.net/gh/homarr-labs/dashboard-icons/png/pangolin.png" width="24" /> **Gerbil** | WireGuard exit node, public ingress | [docs.pangolin.net](https://docs.pangolin.net) |
| <img src="https://cdn.jsdelivr.net/gh/homarr-labs/dashboard-icons/png/traefik.png" width="24" /> **Traefik** | TLS/ACME termination, all routing | [traefik.io](https://traefik.io/) |
| <img src="https://cdn.jsdelivr.net/gh/homarr-labs/dashboard-icons/png/postgresql.png" width="24" /> **PostgreSQL** | Database backend (production default) | [postgresql.org](https://www.postgresql.org/) |
| <img src="https://cdn.jsdelivr.net/gh/homarr-labs/dashboard-icons/png/wireguard.png" width="24" /> **WireGuard** | The tunnel protocol under Gerbil/Newt | [wireguard.com](https://www.wireguard.com/) |
| <img src="https://cdn.jsdelivr.net/gh/homarr-labs/dashboard-icons/png/docker.png" width="24" /> **Docker** | Container runtime | [docker.com](https://www.docker.com/) |
| <img src="https://cdn.jsdelivr.net/gh/homarr-labs/dashboard-icons/png/python.png" width="24" /> **Python** | CLI automation engine | [python.org](https://www.python.org/) |
| <img src="https://cdn.jsdelivr.net/gh/homarr-labs/dashboard-icons/svg/ubuntu-linux.svg" width="24" /> **Ubuntu** | Base OS (24.04) | [ubuntu.com](https://ubuntu.com/) |

*All trademarks are the property of their respective owners.*

## Status

| Phase | Status |
|---|---|
| preflight | read-only, implemented, verified (Docker-API-on-TCP + ssh.socket checks new in 0.9.0, unit-tested only) |
| base | implemented, verified |
| pangolin | implemented, verified, official Compose layout, exercised with `acme` (staging, then real Let's Encrypt production) |
| restore | implemented, verified, both the skipped path (no dump configured) and a real destructive restore |
| adopt_newt | implemented, verified (1.0.0: a hand-installed Pangolin CLI connector adopted and replaced by charmer's Newt, same site and credentials); runs only after a restore |
| newt | implemented, verified, credentials minted automatically via the Pangolin API; agent provisioned, connected, and a private resource published through it and reached from outside |
| handoff | implemented, verified, read-only, emits the monitor config |

`shutdown` / `start` / `clean` lifecycle commands and `charm monitor` /
`charm logs` are implemented and have all been run end-to-end against a
real lab deployment, see [Verification status](#verification-status).

## Install

Download the single-file executable from the
[latest release](https://github.com/ktsouvalis/charmer/releases/latest):

```bash
sudo apt install python3-cryptography python3-bcrypt python3-nacl
curl -fLO https://github.com/ktsouvalis/charmer/releases/latest/download/charm
chmod +x charm
./charm --version
```

That's the whole installation. The file is a self-contained
[zipapp](https://docs.python.org/3/library/zipapp.html) carrying charmer and
its pure-Python dependencies, no virtualenv, no `pip`, no root, nothing to
uninstall later. Drop it in `~/.local/bin` or `/usr/local/bin` if you want it
on `PATH`. Later, `charm check-update` / `charm update` / `charm
whats-new` manage upgrades from there.

The three apt packages are paramiko's compiled dependencies; they're
deliberately *not* bundled, `zipimport` cannot load extension modules out of
a zip, and freezing a crypto library inside a release artifact is the wrong
posture for a tool that manages SSH credentials. `python3-cryptography` is
usually present already on a server install.

Prefer to run from source instead:

```bash
git clone https://github.com/ktsouvalis/charmer.git && cd charmer
python3 -m venv .venv && .venv/bin/pip install -e .
```

### Agent skill (optional)

An agent skill for Claude Code ships in [`skills/charmer/`](skills/charmer/SKILL.md). It reads your own config and `charm status` first, runs preflight before any apply, never answers confirmation prompts for you and never prints the state file. Install it from the [ktsouvalis/skills](https://github.com/ktsouvalis/skills) marketplace:

```
/plugin install charmer --marketplace ktsouvalis/skills
```

## Quickstart

```bash
charm init                                # → config.<site>.yml

# read the file. this is the review-before-touching-anything step.

charm provision config.<site>.yml --only preflight     # read-only
charm provision config.<site>.yml                      # the full pipeline
```

(Running from source instead of the zipapp: use `.venv/bin/charm` in place
of `charm` above.)

Charmer keeps its state next to the config file: a relative
`provision.state_file` (default `.state/<site>.json`, mode `0600`), and
every other local path in the config (`restore.postgres_dump`,
`maintenance.logo`, `tls.import.*`, ssh `key_file`), resolves against the
directory `config.<site>.yml` lives in, not the working directory, so
`charm status /path/to/config.<site>.yml` works from anywhere. A state file
charmer didn't write (e.g. akropolis's, which uses the same layout) is
refused rather than read or overwritten.

## Commands

```
charm init [-o FILE]                interactive wizard, writes config.<site>.yml

charm provision CONFIG              run the phase pipeline (resumable)
  --only PHASE [PHASE...]              run only the named phase(s)
  --replay PHASE [PHASE...]            re-run specific completed phase(s)
  --passphrase-file FILE               state passphrase from FILE (default: the
                                        CHARM_STATE_PASSPHRASE env var, else a prompt)

charm shutdown CONFIG               stop pangolin (postgres, newt agents, gerbil,
                                       traefik, and the maintenance page left
                                       running, see "Maintenance page")
charm start CONFIG                  start it again, refuses without a prior
                                       graceful shutdown

charm clean CONFIG                  tear the site down to a bare host (typed-name
                                       confirmation, every environment)
  --i-know-this-is-production          required additionally in production

charm status CONFIG                 phase progress + pinned state for a config file,
                                       local only (reads config + state file, no SSH)
  --unlock                             decrypt the state to also show restore time,
                                        cert expiry and hostname (asks the passphrase)

charm state {encrypt,passwd} CONFIG encrypt an old plaintext state file / change
                                       the state passphrase
charm state {get,set} CONFIG KEY    show one pinned value / re-pin it from a hidden
                                       prompt (names: `charm status`)

charm monitor CONFIG.monitor.yml    real-time health dashboard
charm logs CONFIG.monitor.yml       cluster-wide log viewer (SSH)
  --last HOURS / --level LEVEL / --save FILE

charm update                        install the latest release (zipapp binary only)
charm check-update                  check for a newer release without installing it
charm whats-new [--all] [--version V]     show the changelog for the installed version
charm licenses                      show third-party license info
```

`CONFIG` means `config.<site>.yml` for every command except `monitor` and
`logs`, which take `config.<site>.monitor.yml` instead, the separate file
`handoff` emits at the end of a successful `provision` run, scoped to
exactly what monitoring needs (host/agent IPs + SSH, no secrets).

## The phase model

Every phase runs **plan → confirm → apply → verify**:

- **plan** prints exactly what apply will do, before anything happens.
- **confirm**: `lab` sites ask `y/N`; `production` sites require typing the
  site name. Read-only phases (`preflight`, `handoff`) skip this.
- **apply** does the work, streaming per-host ✔/✘/⚠ lines, with a live
  status line for anything that takes a while (image pulls, health waits).
- **verify** is a health gate. A phase that applies but fails verify is
  marked `failed` and the runner **stops**; it never builds on an
  unhealthy foundation.

Progress is recorded in a per-site state file, so a re-run skips completed
phases and resumes at the frontier. `--replay PHASE` marks exactly the
named phase(s) pending; `--only PHASE` runs just the named phase(s)
regardless of prior status (useful for `--only preflight` on a live site,
or re-running `newt` after adding an agent).

`charm status CONFIG` reads that state file (plus the config) and prints
each phase's status/timestamp, which secrets are pinned (names only, never
values), per-agent Newt credential-minting status, and the `restore`/`tls`
summary, without opening any SSH connection. Useful for "where did the last
run stop" without re-running `--only preflight` or waiting on `monitor` to
connect.

## Phases

### preflight *(read-only)*

SSH reachability + sudo, OS release (warn if not Ubuntu 24.04), free disk,
required ports free (`80`/`443` TCP for Gerbil/Traefik, `51820`/`21820` UDP
for Gerbil), and, if `provision.refuse_existing`, refuses a host that
already carries pangolin/gerbil/traefik/postgres containers. State-aware:
the footprint of already-completed phases is expected on a resumed run, not
a failure.

Every pinned image tag (Pangolin, which is `postgresql-<tag>` with Postgres,
Gerbil, Traefik, Postgres, the maintenance page's nginx, and each agent's
Newt) is looked up on Docker Hub from the Pangolin host: a tag that doesn't
exist fails preflight, so a typo can't stop a run halfway through a pull. If
Docker Hub can't be asked (no curl yet, no internet, rate limit), it's a
warning.

For each Newt agent: SSH reachability, OS release (Ubuntu or Debian is
fine; anything else is a warning, since `base` can only install Docker CE
from download.docker.com on those two), whether Docker is already present,
and a **real** TUN capability test: `ip tuntap add ... && ip link delete`
as root, not just `test -c /dev/net/tun`. A device node can exist and still
be blocked at the cgroup layer, which is exactly the failure mode of an
unprivileged LXC container without `/dev/net/tun` passed through. Charmer
never assumes an agent's host type (VM/LXC/physical; see `pangolin.net`
config comments and the config schema), but if the probe fails, the detail
line spells out the fix *if* it turns out to be an unprivileged LXC:

```
lxc.cgroup2.devices.allow: c 10:200 rwm
lxc.mount.entry: /dev/net/tun dev/net/tun none bind,create=file
```

For an agent with `pangolin_via_host_ip`, preflight also checks that
`pangolin.host.ip` is a private address and that the agent can open TCP
443 on it. Neither ever blocks. On a new site (the `pangolin` phase
hasn't run) nothing listens on 443 yet, so a refused connection is shown as
info: the network is fine, Pangolin just isn't installed. On later runs
(`--replay`, `--only preflight` on a running site) a refusal means Traefik
isn't listening on 443, and is a warning. A timeout is always a warning: a
firewall is dropping the traffic.

added to the container's `<id>.conf` on the **hypervisor**, or make it
privileged / use a VM instead. Charmer has no SSH path to the hypervisor
to fix this itself.

On **every** host (Pangolin host and each Newt agent), two more read-only
checks, both found for real on Proxmox community-scripts "Docker LXC"
templates (Debian 13). Preflight only reports them and changes nothing:

- **Docker API on TCP:** a listener on `2375`/`2376`, dockerd listening on
  any other TCP port (its Swarm ports `2377`/`7946` excepted), or any
  `tcp://` entry in `/etc/docker/daemon.json`'s `hosts` or on dockerd's own
  `-H`/`--host` args. That template ships `"hosts": [..., "tcp://0.0.0.0:2375"]`
  with no TLS or auth, i.e. root on the host for anyone who can reach it
  (and, on a privileged container, on the hypervisor too). **Refused in
  `production`, a warning in `lab`.** The fix is yours: drop the `tcp://`
  entry and restart docker.
- **ssh.socket fighting sshd for the ssh port** (warning only): systemd
  owning the port through `ssh.socket` while `ssh.service` is *also*
  enabled. In that state any sshd reload/restart, including a routine
  openssh upgrade, dies with `fatal: Cannot bind any address.` and new
  logins fail while open sessions carry on as if nothing happened. `base`
  fixes this itself when `ssh.disable_password_auth` is on (below); by hand
  it's `systemctl disable --now ssh.socket && systemctl enable ssh.service
  && systemctl restart ssh.service`. Ubuntu 24.04's default socket
  activation (`ssh.socket` enabled, `ssh.service` disabled) is **not** this
  and isn't flagged.

### base

Baseline packages, Docker CE from Docker's own repo, on every host
(Pangolin host + every Newt agent). The repo is picked from
`/etc/os-release`'s `ID` (`download.docker.com/linux/ubuntu` or
`/linux/debian`, so Debian Newt agents work too); any other distro fails
that step with a clear message. A host that already has `docker` +
`docker compose` is left alone; one with `docker` but no `docker compose`
(e.g. the distro's own `docker.io`) is reported as a failure instead of
getting Docker CE installed over it, which apt would refuse anyway. The Pangolin host additionally gets
`chrony`. UFW: the Pangolin host gets `ssh`/`80`/`443` plus
`51820/udp`/`21820/udp` for Gerbil (host-published
wildcard, exactly as the official compose does it: its WireGuard handshake
and holepunch/relay ports need an explicit allow rule or every Newt/client
P2P connection fails with `HOLEPUNCH_MISSING`); Newt agents get `ssh` only. Newt only ever makes an
**outbound** connection to Pangolin, so there's nothing else to open.
`apt upgrade` is deliberately not run: package drift belongs to your
patching policy, not the provisioner.

UFW works inside LXC containers too, unprivileged ones included (verified
on a real unprivileged Debian 13 LXC, see [Verification
status](#verification-status)): `deny incoming` doesn't break Newt, since
Docker's own `FORWARD` rules come ahead of UFW's for container traffic.

**Unattended upgrades, optional `base.unattended_upgrades`:** defaults to
`true` (leave the OS's own `unattended-upgrades.service` +
`apt-daily-upgrade.timer` alone, today's behavior). Set it to `false` and
this phase masks both units on every host instead — not just disables, so a
package's postinst can't silently re-enable the timer on its own upgrade.
Same concern as `apt upgrade` never running automatically here, just on the
OS's own silent schedule instead of yours.

**SSH hardening, opt-in:** set `ssh.disable_password_auth: true` (top-level
`ssh:` block, and/or per-agent `newt_agents[].ssh:`) once you're confident
key/agent auth works against that host, and this phase locks its sshd to
key-only. `config.py` refuses the combination with `auth: password` at
config-load time, since that would lock you out on the very apply that
turns it on. Defaults to `false`; nothing changes unless you opt in.

What it does, in order, per host:

1. Writes `/etc/ssh/sshd_config.d/01-charmer-hardening.conf`:
   ```
   PasswordAuthentication no
   KbdInteractiveAuthentication no
   PermitRootLogin prohibit-password
   PubkeyAuthentication yes
   ```
   sshd keeps the **first** value it reads for an option, and reads
   `sshd_config.d/*.conf` in lexical order through the `Include` at the top
   of `sshd_config`, so the `01-` prefix is what makes it win over e.g.
   Ubuntu's `50-cloud-init.conf` (`PasswordAuthentication yes`) or a
   template's `PermitRootLogin yes`. `PermitRootLogin` is
   `prohibit-password`, never `no` (you may well be SSHing in as root with
   a key), and the line is left out entirely if the current effective value
   is already stricter (`no`/`forced-commands-only`), so charmer never
   loosens it. (Before 0.9.0 this was `60-charmer-key-only.conf`, which
   could lose to `50-cloud-init.conf`; it's removed.)
2. `sshd -t`, then checks `sshd -T`'s **effective** values. If either
   fails (e.g. a value set in `sshd_config` *before* its `Include` line
   still wins), the drop-in is removed again and nothing is reloaded.
3. If `ssh.socket` owns the ssh port alongside an enabled `ssh.service`
   (see preflight above), a reload would kill sshd, so this switches the
   host to plain `ssh.service` instead (`systemctl disable --now
   ssh.socket && systemctl enable ssh.service && systemctl restart
   ssh.service`). Otherwise, including Ubuntu 24.04's default socket
   activation, it's a plain `systemctl reload ssh`.
4. Confirms **sshd itself** (not only systemd) holds a listener on the ssh
   port and `ssh.service` is active. A reload job can report success while
   sshd dies right after re-exec, so neither `sshd -t` nor the reload's
   exit status proves anything here. If sshd isn't back, the phase fails
   loudly with the last journal lines and the fix; if that happened on the
   socket-switch path, `ssh.socket` is re-enabled first so new logins keep
   working as they did before. `verify()` repeats the effective-config and
   listener checks.

**SSH source scoping, opt-in:** set `monitor.ips` (a list of admin/monitoring
IPs or CIDRs) to scope `ssh` on every host (Pangolin and every Newt agent
alike) to that allow-list instead of leaving it open to anywhere, which is
what an empty/omitted list still does. Omit it and this phase asks
interactively instead (Enter to skip), pinning the answer in state so a
`--replay` never re-asks. This is deliberately unlike [Monitoring](#monitoring)
below: `charm monitor`/`logs` already reuse whatever SSH access you have,
so there's no separate exposed port to scope: `monitor.ips` scopes SSH
itself, the one channel that access runs over. UFW here stays additive, not
reconciling: switching from no `monitor.ips` to a populated list clears the
old wide-open `ssh` rule first (otherwise it would coexist with, and defeat,
the new per-IP rules), but swapping one IP for another later leaves the old
IP's rule in place: clear it by hand (`ufw status numbered` + `ufw delete
<n>`) on the affected host.

`monitor.ips` is operator-typed and answers "what should stay allowed
long-term" (typically a separate admin/monitoring box), not "what IP is
charmer connecting from right now." If those diverge (you provision from
your own workstation but only list a separate monitoring host), this phase
still folds each host's own currently-connected source IP into its
allow-list automatically, alongside `monitor.ips`: read off sshd's
`$SSH_CLIENT` for the connection already in hand, so it costs nothing extra
and needs no config. Without it, the already-open connection survives the
apply that scopes ssh down (UFW doesn't tear down established connections),
so the run itself finishes looking clean, but the next connection attempt,
even charmer's own on a later `--only`/`--replay`, would otherwise time out
with no indication why.

**OS hostname, Pangolin host only, optional `pangolin.host.hostname`:**
same resolution shape as `monitor.ips` — config value first; if unset, an
interactive prompt the first time `base` runs against a site (Enter to
leave the host's current hostname alone), pinned in state so `--replay
base` never re-asks or drifts from what the file says. Runs `hostnamectl
set-hostname` and, if that succeeds, also rewrites `/etc/hosts`'s `127.0.1.1`
line to match (skipped otherwise): `hostnamectl` alone only updates
`/etc/hostname`, and a stale `127.0.1.1 <old-name>` line left behind is
exactly what makes `sudo` print `unable to resolve host <old-name>` on
every subsequent command — cosmetic, not a functional break, but cheap to
avoid outright.

Changing the OS hostname on an **already-running** site is safe: nothing
charmer renders or Pangolin itself needs is keyed off it. Pangolin's
`config.yml` (`base_url`/`dashboard_host`) and the self-signed/imported
cert's CN/SAN come from `tls.hostname`/`host_ip`, a DNS name or IP charmer
tracks separately; Gerbil/Traefik/Postgres talk to each other over Docker
Compose's own service-name DNS (`pangolin`, `gerbil`, `postgres`), which
has nothing to do with the host's `hostname(1)`; and charmer's own SSH
targeting is always `pangolin.host.ip`, never the hostname. The only actual
side effect anywhere in this stack is the `/etc/hosts` cosmetic warning
above, which this phase avoids by fixing it in the same step.

### pangolin

Renders and pushes the **official Compose layout verbatim**: bridge
networking on pangolin/gerbil/postgres, `network_mode: service:gerbil` on
traefik, Gerbil host-publishing `80`/`443` on the wildcard address, exactly
as
[docs.pangolin.net/self-host/manual/docker-compose](https://docs.pangolin.net/self-host/manual/docker-compose)
lays it out, plus `config.yml`. See [Ingress](#ingress) below for why
there's no reverse proxy or passthrough layer in front of any of this.
`server.secret` and the Postgres password are generated once and pinned in
state. Postgres, when used, is a plain
container on the compose bridge network, reachable from pangolin as
`postgres:5432`, and also published as `127.0.0.1:5432` on the Pangolin
host (`pangolin.postgres_loopback_port` changes the port, `null` drops the
publish and restores the official never-published layout). That publish
is for host-side tools that need a stable TCP port: an external tool's SSH
tunnel (see "Newt credential automation"), or a GUI client over `ssh -L`.
It's loopback-only by construction: there's no
knob for a wider bind, `preflight` checks the port is free, and this
phase's `verify()` fails if anything listens on it beyond loopback. SQLite
is accepted for `lab` only (`config.py` refuses it in production).

Charmer's own SSH-based tooling (this phase's `verify()`, and the `newt`
phase's calls into the integration API: see
[pangolin_api.py](src/charmer/pangolin_api.py)) needs to reach Pangolin's
API from the host over loopback, which the official layout never exposes
(it's bridge-internal only, reachable by Traefik as `pangolin:3001`). So
Pangolin's compose block additionally publishes `127.0.0.1:3001` always,
and `127.0.0.1:<port>` (`3003` by default, or whatever
`pangolin.integration_api.port` sets) while the integration API is on,
which is the default (`pangolin.integration_api.enabled: false` drops it),
both loopback bound, invisible off-host, and irrelevant to the official layout's own
container-to-container traffic.

Gerbil's `start_port` is hardcoded to `51820`, never a config knob: setting
it to `21820` (Gerbil's separate hole-punch/relay port) sends every
WireGuard handshake to the wrong listener: every site shows Disconnected
with `RELAY=true`, and Gerbil logs `No proxy mapping found` for every
packet. This is a real, previously-hit failure mode, not a hypothetical.

**`51820/udp` can be squatted by something charmer never touched.**
`preflight` only checks that port at the *start* of a run; on a reused host,
anything already bound to it (most concretely hit so far: a pre-existing,
unrelated `wg0` WireGuard interface with its own peers, nothing to do with
this deployment) makes `docker compose up` fail on Gerbil specifically
with `failed to bind host port 0.0.0.0:51820/udp: address already in use`,
after Postgres/Pangolin/maintenance have already come up healthy. Since
Gerbil's port is hardcoded (see above), this can't be worked around by
remapping the Docker host-side publish: the port has to actually be free.
Find the owner by hand (`sudo ss -ulnp | grep 51820`, `sudo wg show`,
`docker ps -a`, `systemctl list-timers`) and stop/disable it: `charmer
clean` deliberately will not do this for you, since it only reverses what
charmer itself provisioned (see `clean_phase.py`'s module docstring), and a
teardown command reaching outside its own footprint to kill an unrelated
host service on a shared box is exactly the kind of surprise it's designed
never to spring. Once the port is free, re-run `--only pangolin`: `docker
compose up -d` is idempotent, so the already-healthy containers are left
alone and only Gerbil/Traefik are retried.

Also renders whatever the configured `tls.provider` needs on Traefik's
side (see [Ingress](#ingress)) and turns on Pangolin's integration API
(`flags.enable_integration_api`, loopback-only) by default, whether or not
any Newt agents are configured, so external tooling (for example, a tool
that imports and manages resources) can use it (see "Newt credential automation" for
`pangolin.integration_api.enabled` / `.port`).

**Pangolin has no OIDC config.yml key.** Confirmed against
docs.pangolin.net: setting up an external identity provider (Authentik,
Google, Azure, ...) is a **Server-Admin-dashboard-only** operation
(Identity Providers → Add Identity Provider) after the instance is up.
There is nothing to template here, and this repo doesn't pretend otherwise
by inventing a config key that doesn't exist.

**SMTP, optional:** Pangolin config.yml's real `email:` section (confirmed
against docs.pangolin.net; unlike OIDC, this key genuinely exists), used
for password reset / invite emails. Set `smtp.enabled: true` plus
`host`/`port`/`user`/`no_reply`/`secure`/`tls_reject_unauthorized` in the
config file; `smtp_pass` is deliberately **not** a config-file field: this
phase prompts for it once (hidden) the first time it runs and pins it in
local state, the same treatment as the Newt Root API key.

Verify: Pangolin's own API answers on loopback, so does the integration
API (unless `pangolin.integration_api.enabled: false`), and an end-to-end request over the
actual public interface (Gerbil/Traefik) reaches Pangolin's API.

#### Which restarts need the Newt agents redialed

Only a **gerbil** restart strands them: each agent's WireGuard tunnel is to
gerbil's process, and a new process means a stale tunnel. A pangolin,
traefik, postgres or maintenance restart only drops Newt's websocket
control channel, which Newt redials by itself every 3s (fosrl/newt
`websocket/client.go`).

| What happened | Newt redial? |
|---|---|
| `config.yml` changed → pangolin restarted | no |
| postgres recreated → pangolin restarted | no |
| Traefik config/cert changed → traefik restarted | no |
| `gerbil_tag` changed, or gerbil crash-looping → gerbil recreated/restarted (traefik force-recreated with it) | **yes** |
| `up -d` failed → whole-stack `--force-recreate` fallback | **yes** |
| `restore` (always recreates gerbil) | **yes** |
| `shutdown`/`start` had to (re)start gerbil (e.g. after a host reboot) | **yes**, done by `start` |

When it's a yes, charmer recreates the Newt container (`docker compose down
&& docker compose up -d` in `/opt/newt`) on every configured agent that
has a bundle, once pangolin is healthy again. A failed redial is a warning,
not a phase failure. It can't reach connectors it doesn't manage, so it
reads Pangolin's `newt`/`sites` tables and names every site whose `newtId`
isn't pinned for a configured agent (added later from the dashboard, or
brought in by a restore). Those need `docker compose down && docker compose
up -d` on their own host (or `systemctl restart` for a service install).
With SQLite the list can't be read, so the notice is generic.

#### Address pools

Pangolin hands out tunnel and client addresses from pools set in
`config.yml`, and reads them **only when it creates the exit node or the
org**. Set them in `pangolin.address_pools` before a new site's first start;
on a running site, or after a restore, changing them changes nothing already
in the database (widening an existing pool is a manual DB change). Unset keys
are not rendered, so Pangolin's own defaults apply (`readConfigFile.ts`, the
same in 1.23.0 and 1.27.2):

| Key | Pangolin key | Default | What it limits |
|---|---|---|---|
| `gerbil_subnet_group` | `gerbil.subnet_group` | `100.89.137.0/18` | where exit node addresses come from |
| `gerbil_block_size` | `gerbil.block_size` | `22` | each exit node's address. Every site and every client that registers takes one `/30` from it, and offline clients keep theirs: /22 = 255 tunnels, /21 = 511, /20 = 1023. Usually the first limit a site hits |
| `org_subnet_group` | `orgs.subnet_group` | `100.90.128.0/20` | each new org's subnet (the whole range; one address per site and client) |
| `org_utility_subnet_group` | `orgs.utility_subnet_group` | `100.96.128.0/20` | each new org's private-resource alias range (one address per alias) |

`config.py` refuses malformed networks, a `gerbil_block_size` outside /8–/29
or wider than its group, and pools that overlap (unset keys count as their
defaults). Keep all of them clear of any range used on the networks your
Newt agents route to.

### restore *(optional)*

Runs **before** `newt` on purpose: see below. Set `restore.postgres_dump`
(a `.sql.gz`) and `restore.destructive: true` and the freshly-bootstrapped
database is replaced by a `pg_dump` from elsewhere. Without a dump
configured, or if you decline the confirmation, the phase records "skipped"
and the pipeline moves straight on to `newt`: it's optional by design, not
a required step you're expected to always answer.

**Taking the dump:** `pg_dump -U <user> -d pangolin | gzip` (plain), or
with `--clean --if-exists`; both work. A dump taken with `--clean` but
*without* `--if-exists` is refused before anything stops: its `DROP`
statements fail on the empty database restore loads into.

When it runs: pangolin/gerbil/traefik stop first; the current database is
saved to `/opt/pangolin/restore-backups/pangolin-<time>.sql.gz` (root-only,
`--clean --if-exists`), then dropped and created again empty, because a
dump can't load over the database Pangolin bootstrapped (the first
statement, `CREATE SCHEMA drizzle`, already exists). Then the dump is uploaded and
sha256-verified; loaded with `ON_ERROR_STOP=1` (a couple of known
version-skew `SET` lines are stripped from the header first: a dump from a
newer `pg_dump` can carry GUCs an older server rejects); the dump is
**deleted from the host immediately after loading**, since it holds every
secret Pangolin has; the stack restarts and health-gates before the phase
is marked done. Any failure along the way leaves the stack stopped rather
than half-up on half-data; the error names the saved file and the command to
load it back. The saved files stay until you delete them: each holds every
secret Pangolin has.

Restoring a dump taken from a *different* Pangolin deployment overwrites
this host's `exitNodes` row (Gerbil's registered identity) with the source
deployment's `publicKey`/`reachableAt`. Gerbil's own WireGuard key on disk
(`/opt/pangolin/config/key`) is a host bind mount restore never touches, so
after the load it no longer matches what's in the database. Pangolin's own
reconciliation (`createExitNode()`) can't recover from this by itself: its
update path matches on `publicKey`, which can never equal the *incoming*
key when the stored row already belongs to someone else, so it silently
updates zero rows every time Gerbil retries, and Gerbil crash-loops trying
to parse the blank CIDR address it gets back. `restore` works around this
by snapshotting this host's own `exitNodeId`/`publicKey`/`reachableAt`
before the load and patching them back onto that same `exitNodeId` row
afterward, keyed on the primary key, not `publicKey`, which is exactly
what Pangolin's own logic can't do. Everything else on that row (address,
name) comes from the dump untouched. See `phases/restore_phase.py`.

**Org `utilitySubnet` after a restore.** Each org's `utilitySubnet` is the
range Pangolin hands out site-resource alias addresses from. Orgs created
before Pangolin 1.13 were migrated to a `/24` there, and a restore carries
that forward; 1.22 gives new orgs a `/20`. A `/24` eventually fails with
"No available subnets remaining in space". After the load, `restore`
reads every org's `utilitySubnet` and warns if one is narrower than `/20`.
With `restore.utility_subnet_prefix` set (e.g. `22`), it instead widens it
in place, while pangolin is still stopped, to the aligned block of that
size containing the current one, so every existing alias stays valid. It
does this only if the widened block overlaps neither any org's `subnet` nor
Gerbil's network (Pangolin's default `gerbil.subnet_group`, which charmer
never overrides, plus every `exitNodes.address`); otherwise it leaves the
value alone with a warning. It never narrows, and the dump just loaded is
the backup. Clients only get the wider route after they reconnect, and
anything real on your network inside the new range becomes unreachable for
connected clients (it's CGNAT space, so unlikely, but check).

**Exit node capacity after a multi-exit-node restore.** Every Newt site
and every client that tunnels through an exit node takes a
`gerbil.site_block_size` block (a `/30`, Pangolin's default, which charmer
doesn't override) out of that exit node's `exitNodes.address`, and
Gerbil's own address takes the first block. A `/24` holds 63 tunnels, a
`/20` holds 1023. A charmer host runs one Gerbil, so after loading a dump
from a deployment with several exit nodes, everything the others carried
re-registers against this one. When the dump has more than one
`exitNodes` row, `restore` counts the sites and clients that hold a block
and warns if that's more than this host's exit node address has room for:
the overflow would fail to connect with "No available subnets found for
exit node". It's only a warning. Nothing is changed and the phase doesn't
fail, because that address is Gerbil's WireGuard network, and widening it
or pruning unused sites/clients is for you to decide.

**Migrating an existing (non-charmer) Pangolin deployment onto a fresh
charmer-provisioned host:** `server.secret` is what Pangolin uses to
encrypt/sign data that ends up in Postgres (sessions, 2FA, stored resource
passwords, ...). If the dump you're about to load was produced by a
*different* installation, restoring it onto a site whose own
`server.secret` doesn't match leaves that data undecryptable. The first
time the `pangolin` phase runs for a site, it asks (hidden input, before
rendering `config.yml`): Enter generates a new random secret, same as
before this prompt existed, for a normal fresh install; pasting the **old**
deployment's `server.secret` here instead pins that value in state
(`generated.pangolin_server_secret`) and Pangolin is rendered to use it
from the very first boot. Like every other pinned value, it's asked
**once ever** — get this one right before the `pangolin` phase's first
apply, since a later `--replay pangolin` reuses whatever got pinned, not a
second chance to answer differently. (The one thing not automated: getting
the old secret off the source deployment in the first place — read it out
of that install's own `config.yml`/`SERVER_SECRET` env var.)

Recreating gerbil above restarts its WireGuard process, which drops any
Newt agent that was already tunneled in. So `restore` finishes by
recreating the newt container (`docker compose down && docker compose up
-d`) on every configured agent that already has a bundle at `/opt/newt`.
No credentials are re-minted and no compose file is rewritten. An agent
with no bundle yet is skipped; one that doesn't come back is a warning, not
a phase failure, since the restore itself already succeeded by then.
Every other site in the restored database is listed by name for a manual
redial (see [Which restarts need the Newt agents
redialed](#which-restarts-need-the-newt-agents-redialed)). `adopt_newt`,
next, offers to bring their hosts under charmer.

`charm provision config.yml --only restore` scopes a run to just this
phase regardless of `newt_agents`: `pangolin_phase` doesn't run, so
`config.yml` is never re-rendered/re-pushed and nothing else
force-recreates. That's the right way to do a DB-only restore whether or
not you use `newt_agents` at all.

### adopt_newt *(optional, only after a restore)*

Runs between `restore` and `newt`, and only once a restore has actually
loaded a dump (`restore_at` in state). Each new load resets it to pending.
Typical case: you provision with 0 agents so you can restore, and the
restored database holds 3 sites whose connectors run on hosts charmer has
never heard of.

The phase lists those sites, then asks whether the old installation had
connectors to take over. For each host it asks the same questions as
`charm init` (name, IP, SSH auth/user/sudo). None of that comes from the
database. It connects and finds the connector container (`fosrl/newt`, or
`fosrl/pangolin-cli` since Pangolin 1.23), reads its `newtId`/secret from
`docker inspect` (`NEWT_ID`/`NEWT_SECRET`, `SITE_ID`/`SITE_SECRET`, or the
`--id`/`--secret` args), and checks them against this Pangolin the way the
connector itself does: `POST /api/v1/auth/newt/get-token` through Traefik on the Pangolin host. It
proposes the old Newt tag as the pin (for a Pangolin CLI container, or a
Newt on `latest`, the tag most configured agents pin), shows the site name and whether the
endpoint changes, then asks y/N.

Adopting pins the credentials in state (`newt_id_<name>`/`newt_secret_<name>`,
exactly what `newt` would have minted) and appends the agent to the config
file. That edit is textual, so your comments survive. The file is then
re-validated and rolled back if it doesn't load. The host also joins this
run's fleet. Nothing on the agent changes yet: `newt` then removes the old
container (only that container, not the rest of its compose project) and
starts charmer's `/opt/newt` bundle with the same credentials. The site and
its resources stay exactly as they were, with no re-mint, and the endpoint
becomes this site's `base_url`. If the old container pinned the dashboard
name to `pangolin.host.ip` in `extra_hosts`, the agent is written with
`pangolin_via_host_ip: true`. A pin to any other address is reported and
dropped. The old compose file still defines the
container, so remove it there; charmer warns about this.

Reported and skipped: a connector charmer can't read credentials from (a
systemd service install, or a Newt reading a `CONFIG_FILE`), credentials
this Pangolin rejects, and credentials that already belong to a configured
agent. Adopted hosts skipped `preflight`/`base`, so run `--replay preflight
base` afterwards. An actual adoption (not a declined or empty one) marks
`newt` and `handoff` pending: in a full run they come next anyway; after
`--only adopt_newt` the phase says so, and the next plain `charm provision`
swaps the old connector for charmer's bundle and re-emits
`config.<site>.monitor.yml` with the adopted agents. Otherwise charmer
would hold credentials for an agent whose host still runs the old
connector. Re-running `newt` leaves the other agents alone: their compose
file is checksummed and `docker compose up -d` runs only on a change or a
stopped container, never a `down`. `--only adopt_newt` asks again at any time. Verify: every
adopted pair is still accepted by Pangolin.

### newt

Comes **after** `restore` and `adopt_newt` in the pipeline. Credentials
already pinned in state (minted earlier, or adopted) are checked against
Pangolin first (get-token): after a restore they may belong to a database
that's gone. A rejected pair is re-minted only if you answer y. The same
applies to an agent with nothing pinned right after a restore, whose dump
may already have a site for it; declining skips that agent. The Root API
key / org ID are asked for only when a site actually gets minted.

When it does run: for each configured agent, mint its Pangolin site
credentials via the integration API (see [Newt credential
automation](#newt-credential-automation)), push its Compose bundle (image
pinned: `config.py` refuses `latest`, since an unpinned Newt can outrun
the server-side Pangolin/Gerbil version and break compatibility silently),
`docker compose up -d`. Credentials are minted **once ever** per agent:
pinned in state, never re-created or rotated by a re-run. If the Root API
key / organization ID aren't pinned yet, the phase prints the one-time
manual bootstrap (`/auth/initial-setup`, create an org, mint a Root API
Key) before prompting for them.

An agent with `pangolin_via_host_ip: true` gets an `extra_hosts` entry
in its Compose bundle that resolves the dashboard name (`tls.hostname`,
the host in `PANGOLIN_ENDPOINT`) to `pangolin.host.ip` inside the newt
container. Gerbil advertises that same name as its WireGuard endpoint
(`gerbil.base_endpoint`), so both the HTTPS control channel and the tunnel
go over the private path. Use it when the agent can reach the Pangolin
host privately and the public address is only reachable through NAT. In
one real deployment, agents resolved the public IP, left through the
campus gateway (source NAT) and came back in through a 1:1 NAT (hairpin). The NAT
re-mapped the source port every ~2 minutes, which logged ~30 "Site N
endpoint changed" per hour per site and aborted SSH sessions. With the
private IP pinned there were 0 endpoint changes in 44h. It's off by
default, refused without `tls.hostname` (the endpoint is then already
`pangolin.host.ip`), and toggling it only recreates that agent's newt.

Verify: each agent's `newt` container is in the `running` state.

Pangolin 1.23 introduced a unified **Pangolin CLI** (`fosrl/cli`) that
bundles Newt's site-connector code together with client/SSH/SCP/AI-gateway
tooling, and made it the dashboard's default for *new* sites. Newt itself
is unaffected: per Pangolin's own 1.23 release notes, "Newt will continue
to be provided in all of its current forms for the foreseeable future,"
and is called out as the right choice specifically "if you need the
smallest possible binary or container." Since `newt_agents` targets
arbitrary, possibly resource-constrained SSH hosts (see the LXC/TUN note
above), charmer deliberately stays on Newt directly rather than the
heavier all-in-one CLI: there's no client/SSH/SCP use case here that CLI
would add value for. Revisit only if Newt's own support status changes.

### handoff *(read-only)*

Like `preflight`, runs without the confirmation gate: nothing here is
irreversible. Prints the dashboard URL and next steps (no secrets), and
writes `config.<site>.monitor.yml` on the workstation (mode `0600`) for
`charm monitor`/`charm logs`.

## Ingress

**The constraint:** Pangolin's whole point is publishing arbitrary internal
resources under their own subdomains: new ones, minted whenever an admin
adds a resource, long after `charm provision` has finished. An ingress that pre-decides which certificates exist can't serve
domains it doesn't know about yet. So: **Traefik does all TLS/ACME itself,
for the dashboard domain and every future resource domain, exactly as the
official Compose does it**: `network_mode: service:gerbil`, wildcard
`web`/`websecure` entryPoints, no changes from upstream in
`traefik-config.yml.j2` at all.

**No reverse proxy or passthrough layer in front of it.** Gerbil itself
host-publishes `80:80`/`443:443` on the wildcard address (Traefik shares
its netns via `network_mode: service:gerbil`, so it inherits whatever
Gerbil publishes), exactly as
[docs.pangolin.net/self-host/manual/docker-compose](https://docs.pangolin.net/self-host/manual/docker-compose)
lays it out, with zero deviation on the port-publishes. Traefik is the
literal first hop on the wire and the only thing that ever holds a
certificate. (Earlier revisions of this project ran a host nginx in front
of it as a bare-metal L4/SNI passthrough, and before that mistakenly tried
`network_mode: host` on pangolin/gerbil/traefik: neither is present here
anymore; see CHANGELOG.md. Following the official layout verbatim means
real client IPs already reach Traefik/Pangolin directly, no PROXY protocol
or trusted-IP unwrapping needed.)

## Maintenance page

`charm shutdown` stops only `pangolin`: `gerbil`, `traefik` (and a tiny
new always-on `maintenance` container, both in
[pangolin-compose.yml.j2](src/charmer/templates/pangolin-compose.yml.j2))
are deliberately left running. Gerbil in particular has to stay up: Traefik
runs `network_mode: service:gerbil` (see "Ingress" above), so it borrows
Gerbil's network namespace and loopback port-publish wholesale instead of
having one of its own: stopping Gerbil would silently take Traefik's
connectivity down with it (it would still show as "running" in `docker
compose ps`, just unreachable), which defeats the maintenance page this
phase exists to serve. So every `shutdown` run unconditionally brings
Gerbil up with `--no-deps` (so that never implicitly restarts `pangolin`
too) and then force-recreates `traefik`: Docker never migrates a
`network_mode: service:X` container when `X` restarts, so a Traefik that
never stopped can be left silently pinned to Gerbil's dead old network
namespace, and there's no cheap way to tell from the outside whether that
happened. A brief, sub-second reachability blip on every deliberate
`shutdown` is the trade for not needing to detect that (see CHANGELOG for
why the earlier "only recreate traefik if gerbil was found down" version
was wrong). Traefik's own `errors` middleware
([traefik-dynamic-config.yml.j2](src/charmer/templates/traefik-dynamic-config.yml.j2))
is wired onto the dashboard's routers to catch 502/503/504 (exactly what
a dead `pangolin` backend produces) and fall back to a static "we'll be
back" page served by `maintenance` instead, optionally with your own logo
(`maintenance.logo` in the config, inlined as a data URI so the page needs
no other assets, see `config.example.yml`). `charm init` asks for an
organization name and then for `maintenance.message`, in any language,
defaulting to `{org} will be back shortly.`; it's plain text in the
generated config file, so edit it freely afterward.

**Re-running the `pangolin` phase on a live stack** (`--only pangolin`,
`--replay`, a config change) keeps gerbil and traefik up whenever it can,
so the maintenance page covers pangolin's own restart and Newt tunnels
don't drop. It never blanket-recreates the stack. `docker compose up -d`
recreates only the services whose compose definition changed (compose's
own config-hash). Bind-mounted file changes, which compose can't see, get a
targeted `restart`: `config.yml` restarts pangolin *before* the `up`
(traefik's `depends_on: service_healthy` makes compose fail the `up`
while pangolin is unhealthy, even with traefik untouched), and Traefik's
config/certs restart traefik after it. A recreated postgres also restarts
pangolin, once postgres is healthy again. Traefik is force-recreated only
when gerbil was recreated or restarted, for the namespace reason above;
that's the one case with a brief gap on 80/443. If the `up` fails
regardless, the phase falls back to `--force-recreate` on the whole stack.
See `restart_pangolin_first()`/`rollout_actions()` in
[pangolin_phase.py](src/charmer/phases/pangolin_phase.py).

**Scope, explicitly:** this covers the dashboard host only. Resource
subdomains aren't in charmer's static Traefik config: they're pushed live
by Pangolin's own backend via the `http` provider
([traefik-config.yml.j2](src/charmer/templates/traefik-config.yml.j2))
polling `127.0.0.1:3001`, which goes unreachable and stale the moment
`pangolin` stops. Charmer has no router to attach `errors` to for routes it
doesn't define, so visitors to resource subdomains during a `shutdown`
still see a hard failure, not the maintenance page. Closing that gap would
require Pangolin itself to support a maintenance mode: out of charmer's
hands.

`charm start` brings `pangolin`/`gerbil` back (and is idempotent on
`traefik`/`maintenance`, so it self-heals either one if they'd gone down
for an unrelated reason too).

## Newt credential automation

Every Newt agent needs a Pangolin "site": an id + secret pair the Newt
container authenticates with. Doing this by hand (create a site in the
dashboard, copy the id/secret into the config) doesn't scale past one
agent and invites drift between what's configured and what's deployed, so
the `newt` phase mints it automatically:

```
GET  /org/{orgId}/pick-site-defaults   → a fresh {newtId, newtSecret, clientAddress}
PUT  /org/{orgId}/site                 → {name, type: "newt", newtId, secret} → the created site
```

confirmed against
[docs.pangolin.net/manage/common-api-routes](https://docs.pangolin.net/manage/common-api-routes).
Every call runs **over the existing SSH connection to the Pangolin host**,
against the integration API on loopback (`127.0.0.1:3003` by default): never
over the public internet, never routed through Traefik. It's charmer's
own tool for minting credentials, not a public interface, so it's
deliberately never exposed.

The port and whether it's on at all are optional config knobs
(`pangolin.integration_api.port`, default `3003`; `pangolin.integration_api.enabled`,
default `true`). It's on regardless of whether any `newt_agents` are
configured, because external tooling (for example, a tool that imports and
normalizes private resources) may use it too. Such a tool should reach it, and
Postgres's `127.0.0.1:5432` publish, through an SSH local-forward to those
loopback ports on the Pangolin host, never to container bridge IPs, which
change whenever the containers are recreated. `enabled: false` turns it off,
refused at config-load time if `newt_agents` are configured, since the
`newt` phase needs it. Either way it's still only ever published loopback-only
(`127.0.0.1:<port>`) on the Pangolin host, same as today: charmer's own
managed Traefik config never routes it anywhere, so reaching it from off-host
is on you (e.g. an SSH tunnel), not something this repo wires up.

Pangolin CE has no way to seed an API key at deploy time so there is one
genuinely irreducible manual step: complete `/auth/initial-setup` in a
browser once, then mint a **Root API Key** (Server Admin → API Keys) once.
`charm provision` asks for that key (hidden input) and your organization
ID (Organization Settings → General) the first time the `newt` phase runs,
pins both in state (`0600`, never written to the config file), and never
asks again: every agent after that is fully automatic.

The Root API Key only ever needs one permission: **Create Site**. That's
the single action gating both `pick-site-defaults` and `PUT .../site`
(confirmed against fosrl/pangolin's route table, `server/routers/
integration.ts`): nothing else charmer calls needs a broader key. The
"Site Provisioning Keys" category in the permission selector is a Fossorial
Commercial License feature (`server/private/routers/siteProvisioning`) with
no route wired into self-hosted CE's integration API at all; granting it is
a no-op there.

**`tls.provider: self_signed`:** Newt (a Go TLS client) validates the
dashboard's cert against the system trust store like anything else: a
self-signed leaf was never in it, so every agent fails with `x509:
certificate signed by unknown authority` and retries forever, while the
container itself stays "running" (so `verify()`'s running-state check alone
doesn't catch it: this looked like success). fosrl/newt does have a
`TLS_CLIENT_CAS` env var for exactly this, but it's a dead end in the
current release: in `websocket/client.go`'s `setupTLS()`, the block that
loads `CAFiles` into `RootCAs` is nested *inside* `if ClientCertFile != ""
&& ClientKeyFile != ""`, i.e. it only takes effect alongside a client
cert/key pair for mTLS, which charmer has no reason to set up. Set
`TLS_CLIENT_CAS` alone and `setupTLS()` falls through every branch and
returns `(nil, nil)`: the file gets read and logged, never applied to the
handshake. Confirmed against fosrl/newt's source, not a guess from the
symptom. The mechanism that *does* work standalone, checked independently
at every TLS call site (`getToken`, the provisioning POST, the WebSocket
dial), is `SKIP_TLS_VERIFY=true`, which the `newt` phase now sets for
every agent whenever `tls.provider: self_signed`. `acme`/`import` need no
such step: real CA chains Newt's default trust store already recognizes.
Because `newt`'s phase state was already marked `done` (the container was
"running", just crash-retry-looping) before this fix existed, picking it up
on an already-provisioned site needs `charm provision <config> --only
newt` to force a re-apply.

## Monitoring

`charm monitor`/`charm logs` read `config.<site>.monitor.yml` (from
`handoff`), not the site's own config. Charmer's whole footprint is small enough
that the same SSH access `provision` used is what monitoring uses too:
`docker inspect` over SSH, not extra public HTTP ports (stub_status, stats
pages) opened just for a dashboard to poll. One less thing exposed to the
internet, one less UFW rule to keep in sync.

`charm monitor` is a Textual TUI: a "PANGOLIN HOST" panel (per-container
health: Pangolin/Gerbil/Traefik/Postgres) and a "NEWT AGENTS" panel (each
agent's `newt` container state), each with a live status dot in its border
title, refreshed every `--interval` seconds (default 15). `r` forces an
immediate refresh, `q` quits. Internally the Pangolin host is a one-element
list rather than a hardcoded single host, so adding real multi-node
Pangolin support later is a config/loader change, not a UI rewrite.
`--once`, or stdout piped to something that isn't a terminal, prints a
single plain `rich` table snapshot instead (no Textual screen). `charmer
logs` pulls `docker logs` from every container on every host in parallel,
`--level`-filtered the same way `journalctl -p` filters, `--save` to write
a plain-text report instead of printing.

`charm logs` also always writes `<site>_access.csv` (or
`<save-file>_access.csv` with `--save`): resolved user<->resource
connection history, one row per session (Agent, Agent IP, Started, Ended,
Duration, Who, Where, Proto, Destination). Source: each Newt agent's own
`ACCESS START`/`END` log lines (fetched unfiltered, bypassing `--level`,
since Newt logs these at INFO and Pangolin CE has no server-side handler
for the `newt/access-log` message that would otherwise centralize them —
see fosrl/pangolin#3695 — so per-agent SSH is the only way to reach this
data at all), cross-referenced against Pangolin's Postgres (`resources`,
`clients`, `user`) via `docker exec postgres psql` on the host — a local
Unix-socket connection (`initdb`'s default `local ... trust`, never
touched by the Docker entrypoint's TCP-only auth setup), so no Postgres
password is ever needed or stored for this. Only Newt agents listed in
that site's `newt_agents:` are reachable this way; since `monitor.yml` is
plain, standalone YAML (not tied to provisioning state), hand-add an entry
there to cover a Newt agent this site didn't provision itself (e.g. one
introduced by restoring a dump from elsewhere). SQLite deployments (lab-
only, see "Rules") get the plain per-agent log dump but no resolved CSV
rows: no Postgres to query.

## State file & secrets

One JSON state file per site (default `.state/<site>.json`, mode `0600`):
phase completion, and **pinned generate-once values**: the Pangolin server
secret, the Postgres password, the Root API key, each Newt agent's minted
id/secret, and (when `smtp.enabled`) the SMTP password. Pinning is what
makes re-runs safe: a completed phase can never be re-bootstrapped, and a
re-render can never rotate a password out from under a running stack.

- The site config file (`config.<site>.yml`) contains **no secrets** and is
  safe to commit: it's git-ignored by default anyway, except
  `config.example.yml`.
- SSH/sudo passwords, when used, are prompted at runtime and never stored.
  charmer first tries passwordless sudo on each host and asks for a sudo
  password only where that fails. With no terminal to ask on, it stops with
  a clear message instead of a traceback.
- Pinned values are **encrypted** in the state file (since 0.17.0): scrypt
  derives a key from a passphrase, AES-256-GCM seals the whole `generated`
  map. Only the site, the phase statuses, adopted-agent metadata and the
  *names* of the pinned values stay readable, so `charm status`, `shutdown`,
  `start` and `clean` need no passphrase. Nothing on disk can decrypt the
  file, so a copy of the working directory (a VM backup, a `clean` archive)
  gives away no secret. The blob is bound to its tool and site name: pasted
  into another site's file it fails to decrypt.
- The passphrase comes from `CHARM_STATE_PASSPHRASE`, else
  `--passphrase-file FILE`, else a prompt. The first `provision` of a new site
  (or the first save of an old plaintext file) asks you to choose one, twice.
  Keep it in your password manager: a lost passphrase means re-pinning every
  secret by hand (including the old `server.secret`) or rebuilding the site.
- Old plaintext state files (0.16.x and earlier) still load. `charm status`
  flags them; `charm state encrypt CONFIG` (or the next `provision`) rewrites
  them encrypted. Delete any plain copies yourself (`.bak`, older
  `.cleaned-*` archives), and remember older backups keep the plaintext until
  they expire.
- To change one pinned value (e.g. the SMTP password rotated upstream):
  `charm state set CONFIG KEY`, then `--replay` the phase that renders it.
  Never hand-edit the file.
- `.state/` is git-ignored; keep it that way.
- Every command run on every host during `provision`/`clean`/`shutdown`/
  `start` is logged to a `0600` transcript file next to the state file,
  with best-effort secret redaction (see `transcript.py`'s docstring for
  exactly what is and isn't caught): useful for reconstructing what
  happened without re-reading the source or trusting memory months later.

## Verification status

Every phase has been exercised against config validation, template
rendering (every TLS/database combination: `pytest`), and the CLI's
connection/error-handling paths (a real SSH timeout against a placeholder
IP, config errors, unknown `--only`/`--replay` names).

Beyond that, the full pipeline has been run end-to-end against a real lab
deployment: `preflight` through `handoff` on a real Ubuntu host plus a real
Newt agent, `restore` exercised both without a dump configured (the skip
path) and with a real destructive restore, `tls.provider: acme` exercised
first against Let's Encrypt's staging directory and then against the real
production directory, the maintenance page checked both without and with a
custom `maintenance.logo`, the Newt agent provisioned and connected with a
private resource published through it and reached from outside, and
`shutdown`/`start`/`clean`/`monitor`/`logs` all run against that same live
site. Not yet exercised for real: multiple Newt agents in the same run,
`tls.provider: self_signed`/`import`, SQLite, the `monitor.ips`/
`base.unattended_upgrades` opt-ins, the newt-agent redial after a gerbil
restart (`restore`, `pangolin`, `start`; added after the fact, from a
real-world report of agents left disconnected post-restore; not yet run
against a live agent), and `adopt_newt` (simulated against fake hosts
only).

**Hardening on real Debian 13 LXC Newt agents** (three Proxmox
community-scripts "Docker LXC" containers, two privileged and one
unprivileged, provisioned outside charmer and hardened **by hand**):

- UFW (`0.36.2`, iptables `1.8.11` nf_tables) with `deny incoming` /
  `allow outgoing` / `deny routed` and ssh scoped to two admin IPs works
  inside the **unprivileged** container too. All three sites stayed Online
  and resources behind each agent kept loading.
- The sshd hardening path now in `base` was exercised step by step on all
  three: the `ssh.socket`/`ssh.service` conflict reproduced for real (a
  reload killed sshd's listener on every host), the socket-to-service
  switch fixed it, and the `01-` drop-in with `PermitRootLogin
  prohibit-password` was confirmed through `sshd -T`.
- The Docker-API-on-TCP finding (`tcp://0.0.0.0:2375` in `daemon.json`) was
  present on all three.

Charmer's own automation of these (`base`'s `ssh.disable_password_auth`,
the new preflight checks, the Debian Docker CE repo) is covered by unit
tests against canned `ss`/`systemctl`/`sshd -T` output, but has **not yet
run end-to-end against a live host**, and neither has the unchanged
reload path on Ubuntu 24.04's default socket activation.

## Roadmap

- HA is explicitly out of scope for the pipeline: official Pangolin CE has
  no self-hosted HA topology (it's an Enterprise-only capability). If that changes upstream, or if a
  warm-standby pattern similar to what a 3-node Pangolin HA deployment would need, becomes worth building by hand, it's a separate future project, not an assumption baked into this pipeline.
- `charm clean`'s Newt-side teardown removes the agent's container and
  compose bundle but does not delete its Pangolin site server-side (the
  integration API can do this; not wired up yet).

## License

Charmer itself is [MIT licensed](LICENSE).

Charmer orchestrates, but never bundles, modifies, or redistributes, the
following separately licensed projects:

- **Pangolin CE**, **Newt** and **Gerbil** ([fosrl/pangolin](https://github.com/fosrl/pangolin),
  [fosrl/newt](https://github.com/fosrl/newt), [fosrl/gerbil](https://github.com/fosrl/gerbil))
  are dual licensed under AGPL-3.0 and the Fossorial Commercial License.
  Charmer only pulls their published container images and drives them over
  SSH/Docker Compose and the integration API; it contains none of their code.
- **Traefik** is [MIT licensed](https://github.com/traefik/traefik/blob/master/LICENSE.md).
- **PostgreSQL** is under the [PostgreSQL License](https://www.postgresql.org/about/licence/),
  a permissive MIT-style license.
- **Docker Engine** is [Apache-2.0 licensed](https://github.com/moby/moby/blob/master/LICENSE).

Charmer's own Python dependencies (paramiko, PyYAML, Jinja2, rich,
cryptography, textual and their own dependencies) are each MIT/BSD/Apache-2.0,
except paramiko, which is LGPL-2.1. The `charm` release zipapp bundles the
pure-Python ones (paramiko among them) with their source and license text
included; each release publishes a `THIRD_PARTY_LICENSES.md` alongside the
binary indexing every bundled package's license. `charm licenses` prints
the same listing from whatever is actually installed/bundled in the copy
you're running.
