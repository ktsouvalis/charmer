"""charmer: provision a single self-hosted Pangolin CE node + separate
Newt agents over SSH.

    charm init                         interactive wizard -> config.<site>.yml
    charm provision config.yml         phase runner (resumable)
    charm provision config.yml --only preflight
    charm shutdown config.yml          stop pangolin (gerbil + traefik + maintenance page stay up)
    charm start config.yml             start them again (refuses without a prior shutdown)
    charm clean config.yml             tear the site down to a bare host
    charm status config.yml            phase progress + pinned state, local only (no SSH)
    charm state encrypt config.yml     encrypt an old plaintext state file
    charm state set config.yml KEY     re-pin one value (hidden prompt)
    charm monitor config.<site>.monitor.yml     real-time health dashboard
    charm logs config.<site>.monitor.yml        cluster-wide log viewer (SSH), --save to download
    charm update                       install the latest release (zipapp binary only)
    charm check-update                 check for a newer release without installing it
    charm whats-new                    show the changelog for the installed version
    charm licenses                     show third-party license info
"""

from __future__ import annotations

import argparse
import getpass
import json
import sys
import time
from pathlib import Path

from rich.markdown import Markdown

from . import __version__, changelog
from .config import ConfigError, SiteConfig, load
from .phases.adopt_newt_phase import AdoptNewtPhase
from .phases.base import PhaseContext, console, run_phases
from .phases.clean_phase import CleanPhase
from .phases.handoff_phase import HandoffPhase
from .phases.lifecycle import ShutdownPhase, StartPhase
from .phases.newt_phase import NewtPhase
from .phases.pangolin_phase import PangolinPhase
from .phases.base_setup import BasePhase
from .phases.preflight import PreflightPhase
from .phases.restore_phase import RestorePhase
from .sshexec import Fleet, NodeConn, NoTerminalError, ask_secret, ask_sudo_password
from .state import State, passphrase_source
from .update import check_for_update, check_update_now, self_update

PIPELINE = [
    PreflightPhase(), BasePhase(), PangolinPhase(),
    RestorePhase(), AdoptNewtPhase(), NewtPhase(), HandoffPhase(),
]


def _transcript_path(cfg: SiteConfig, command: str) -> Path:
    ts = time.strftime("%Y%m%dT%H%M%S")
    return cfg.state_file.parent / f"{cfg.name}.{command}.{ts}.transcript.log"


def _build_fleet(cfg: SiteConfig, transcript) -> Fleet:
    conns: list[NodeConn] = []

    password = None
    if cfg.ssh.auth == "password":
        password = ask_secret(f"SSH password for {cfg.ssh.user}@{cfg.host_ip}: ")
    sudo_password = ask_sudo_password(cfg.host_ip, cfg.host_ip, cfg.ssh, password)
    conns.append(NodeConn("pangolin-host", cfg.host_ip, cfg.ssh, password, sudo_password))

    for agent in cfg.newt_agents:
        a_password = None
        if agent.ssh.auth == "password":
            a_password = ask_secret(f"SSH password for {agent.ssh.user}@{agent.name}: ")
        a_sudo = ask_sudo_password(agent.name, agent.ip, agent.ssh, a_password)
        conns.append(NodeConn(agent.name, agent.ip, agent.ssh, a_password, a_sudo))

    return Fleet(conns, transcript=transcript)


def _preauth(fleet: Fleet) -> bool:
    """Prove SSH + sudo work on every host BEFORE the first phase runs.

    Without this the credential is first exercised wherever a phase happens
    to need root, which for `restore` is right before the destructive part.
    A mistyped password there aborts a run that already reported progress.
    """
    bad: list[str] = []
    for conn in fleet:
        try:
            conn.connect()
        except Exception as exc:  # noqa: BLE001
            console.print(f"[red]cannot reach {conn.name} ({conn.ip}):[/red] {exc}")
            bad.append(conn.name)
            continue
        if conn.run("id -u").out == "0":
            continue
        if conn.cfg.become and not conn.run("true", sudo=True).ok:
            bad.append(conn.name)
    if bad:
        console.print(f"[red]SSH/sudo check failed on: {', '.join(bad)}[/red]")
        return False
    return True


def _load_or_die(config_path: str) -> SiteConfig:
    try:
        return load(config_path)
    except ConfigError as exc:
        console.print("[red]config problems:[/red]")
        for p in exc.problems:
            console.print(f"  ✘ {p}")
        raise SystemExit(2)


PASSPHRASE_HELP = ("read the state passphrase from FILE (default: the "
                   "CHARM_STATE_PASSPHRASE env var, else a prompt)")


def _state_or_die(cfg: SiteConfig, unlock: bool = False,
                  passphrase_file: str | None = None) -> State:
    """Load the site state. With `unlock`, also decrypt its pinned values
    (asks for the passphrase, or a new one on a site with nothing encrypted
    yet); without it, `generated` stays locked and only phases are usable."""
    try:
        state = State(cfg.state_file, cfg.name, passphrase_source(passphrase_file, cfg.name))
        if unlock:
            state.unlock()
        return state
    except (RuntimeError, OSError) as exc:
        console.print(f"[red]state problem:[/red] {exc}")
        raise SystemExit(2)


def _connected_command(config_path: str, command: str, unlock: bool = False,
                       passphrase_file: str | None = None):
    """Shared setup for provision/shutdown/start: load config, open a
    transcript, build the fleet, pre-authenticate. Returns (cfg, state,
    fleet, transcript) or raises SystemExit(2) on failure. Only provision
    needs the pinned values (`unlock`); shutdown/start touch phases only."""
    from .transcript import Transcript

    cfg = _load_or_die(config_path)
    state = _state_or_die(cfg, unlock, passphrase_file)
    transcript = Transcript(_transcript_path(cfg, command))
    console.print(f"[dim]transcript: {transcript.path} (every command run on every host this "
                 "session, mode 0600)[/dim]")
    fleet = _build_fleet(cfg, transcript)
    if not _preauth(fleet):
        fleet.close()
        transcript.close()
        raise SystemExit(2)
    return cfg, state, fleet, transcript


def cmd_init(args: argparse.Namespace) -> int:
    from .init_wizard import run_wizard
    path = run_wizard(args.output)
    console.print(f"wrote {path} (mode 0600), read it, then: charm provision {path} --only preflight")
    return 0


def cmd_provision(args: argparse.Namespace) -> int:
    all_names = {p.name for p in PIPELINE}
    for flag, names in (("--only", args.only), ("--replay", args.replay)):
        missing = set(names or []) - all_names
        if missing:
            console.print(f"[red]unknown phase(s) for {flag}: {', '.join(sorted(missing))}[/red]")
            return 2

    cfg, state, fleet, transcript = _connected_command(
        args.config, "provision", unlock=True, passphrase_file=args.passphrase_file)
    ctx = PhaseContext(cfg=cfg, state=state, fleet=fleet, config_path=Path(args.config))
    if args.replay:
        for name in args.replay:
            state.mark_phase(name, "pending")
    phases = PIPELINE
    if args.only:
        selected = set(args.only)
        phases = [p for p in PIPELINE if p.name in selected]
    try:
        ok = run_phases(phases, ctx, replay=bool(args.only))
    finally:
        fleet.close()
        transcript.close()
    return 0 if ok else 1


def _lifecycle(args: argparse.Namespace, phase, command: str) -> int:
    cfg, state, fleet, transcript = _connected_command(args.config, command)
    ctx = PhaseContext(cfg=cfg, state=state, fleet=fleet)
    try:
        ok = run_phases([phase], ctx, replay=True)
    finally:
        fleet.close()
        transcript.close()
    return 0 if ok else 1


def cmd_shutdown(args: argparse.Namespace) -> int:
    return _lifecycle(args, ShutdownPhase(), "shutdown")


def cmd_start(args: argparse.Namespace) -> int:
    return _lifecycle(args, StartPhase(), "start")


def cmd_clean(args: argparse.Namespace) -> int:
    cfg = _load_or_die(args.config)
    if cfg.environment == "production" and not args.i_know_this_is_production:
        console.print("[red]refusing to clean a production site.[/red] If this really is a "
                      "teardown of production, add --i-know-this-is-production.")
        return 2

    from .transcript import Transcript

    state = _state_or_die(cfg)
    transcript = Transcript(_transcript_path(cfg, "clean"))
    console.print(f"[dim]transcript: {transcript.path} (mode 0600)[/dim]")
    fleet = _build_fleet(cfg, transcript)
    if not _preauth(fleet):
        fleet.close()
        transcript.close()
        return 2
    ctx = PhaseContext(cfg=cfg, state=state, fleet=fleet)
    phase = CleanPhase()
    fleet.current_phase = phase.name
    transcript.note(f"phase: {phase.name}")

    console.rule("clean")
    console.print("[bold]plan:[/bold]")
    for line in phase.plan(ctx):
        console.print(f"  • {line}")
    console.print("[bold red]type the site name to tear it down:[/bold red]")
    if input("> ").strip() != cfg.name:
        console.print("[yellow]not confirmed, nothing touched.[/yellow]")
        fleet.close()
        transcript.close()
        return 1

    try:
        phase.apply(ctx)
        ok = phase.verify(ctx)
    finally:
        ctx.end_status()
        fleet.close()
        transcript.close()
    if ok:
        archived = cfg.state_file.with_suffix(f".cleaned-{time.strftime('%Y%m%dT%H%M%S')}.json")
        if cfg.state_file.exists():
            cfg.state_file.rename(archived)
            archived.chmod(0o600)
            console.print(f"[dim]state archived to {archived}[/dim]")
    return 0 if ok else 1


_PHASE_STYLE = {"done": "green", "failed": "red", "declined": "red", "skipped": "yellow", "pending": "dim"}


def cmd_status(args: argparse.Namespace) -> int:
    """Local-only: no SSH, no fleet, just config + the state file on disk.
    Answers "where is this site in the pipeline" without touching the network."""
    cfg = _load_or_die(args.config)
    state = _state_or_die(cfg, unlock=args.unlock and cfg.state_file.exists(),
                          passphrase_file=args.passphrase_file)
    # locked: names only (membership checks below still work), no values
    generated = (dict.fromkeys(state.generated_keys(), None) if state.locked
                 else state.data["generated"])

    console.print(f"[bold]{cfg.name}[/bold] ({cfg.environment}) - {cfg.dashboard_host} @ {cfg.host_ip}")
    hostname = cfg.host_hostname or generated.get("host_hostname", "")
    if hostname:
        console.print(f"[dim]OS hostname: {hostname}[/dim]")
    exists = cfg.state_file.exists()
    console.print(f"[dim]state file: {cfg.state_file}{'' if exists else ' (not created yet, nothing applied)'}[/dim]")
    if state.plaintext_on_disk:
        console.print("[yellow]pinned secrets are in plain text: run "
                      f"`charm state encrypt {args.config}`[/yellow]")
    elif state.locked:
        console.print("[dim]pinned values encrypted; restore time, cert expiry and "
                      "hostname from state show with --unlock[/dim]")

    console.print("\n[bold]phases:[/bold]")
    for phase in PIPELINE:
        entry = state.data["phases"].get(phase.name, {})
        status = entry.get("status", "pending")
        style = _PHASE_STYLE.get(status, "white")
        when = f"  [dim]{entry['updated_at']}[/dim]" if entry.get("updated_at") else ""
        console.print(f"  [{style}]{status:<9}[/{style}] {phase.name}{when}")
        if status == "failed" and entry.get("error"):
            console.print(f"      [red]{entry['error']}[/red]")

    pinned = [
        ("pangolin server secret", "pangolin_server_secret"),
        ("postgres password", "pangolin_postgres_password"),
        ("smtp password", "pangolin_smtp_pass"),
        ("root API key", "pangolin_root_api_key"),
        ("org ID", "pangolin_org_id"),
    ]
    have = [label for label, key in pinned if key in generated]
    if have:
        console.print(f"\n[bold]pinned in state[/bold] (values not shown): {', '.join(have)}")
        console.print(f"  [dim]names for `charm state get/set`: {', '.join(sorted(generated))}[/dim]")

    if cfg.newt_agents:
        console.print(f"\n[bold]newt agents[/bold] ({len(cfg.newt_agents)} configured):")
        for agent in cfg.newt_agents:
            minted = f"newt_id_{agent.name}" in generated
            adopted = state.data.get("adopted", {}).get(agent.name)
            if adopted:
                mark = f"[green]credentials adopted[/green] [dim](site {adopted.get('site', '?')!r})[/dim]"
            else:
                mark = "[green]credentials minted[/green]" if minted else "[dim]not minted yet[/dim]"
            console.print(f"  {agent.name} ({agent.ip}) - {mark}")

    if cfg.restore_dump:
        flag = "" if cfg.restore_destructive else " [red](restore.destructive not set, apply would be refused)[/red]"
        console.print(f"\n[bold]restore.postgres_dump:[/bold] {cfg.restore_dump}{flag}")
        last = generated.get("restore_at")
        if last:
            console.print(f"  [dim]last loaded: {last} (sha256 {(generated.get('restore_sha256') or '?')[:12]}...)[/dim]")

    cert_expiry = generated.get("tls_cert_expiry")
    console.print(f"\n[bold]tls:[/bold] provider={cfg.tls.provider}" +
                 (f", cert expiry {cert_expiry}" if cert_expiry else ""))

    return 0


def cmd_state(args: argparse.Namespace) -> int:
    """encrypt / passwd / set / get on the pinned values of one site."""
    cfg = _load_or_die(args.config)
    if not cfg.state_file.exists():
        console.print(f"[red]no state file at {cfg.state_file}[/red]")
        return 2
    state = _state_or_die(cfg, unlock=True, passphrase_file=args.passphrase_file)
    gen = state.data["generated"]

    if args.action == "encrypt":
        state.save()
        console.print(f"[green]{cfg.state_file}: {len(gen)} pinned value(s) encrypted.[/green] "
                      "Delete or encrypt any plain copies (.bak, .cleaned-*), and "
                      "remember older copies stay in backups until they expire.")
        return 0
    if args.action == "passwd":
        state.change_passphrase()
        console.print("[green]passphrase changed.[/green]")
        return 0

    if args.key not in gen:
        console.print(f"[red]no pinned value {args.key!r}.[/red] Pinned: " + ", ".join(sorted(gen)))
        return 2
    if args.action == "get":
        value = gen[args.key]
        print(value if isinstance(value, str) else json.dumps(value))
        return 0
    # set
    if not isinstance(gen[args.key], str):
        console.print(f"[red]{args.key} is not a plain string value; refusing to "
                      "overwrite it from a prompt.[/red]")
        return 2
    value = getpass.getpass(f"new value for {args.key}: ")
    if not value or getpass.getpass("repeat it: ") != value:
        console.print("[yellow]empty or not matching, nothing changed.[/yellow]")
        return 1
    gen[args.key] = value
    state.save()
    console.print(f"[green]{args.key} re-pinned.[/green] Replay the phase that renders it "
                  "(e.g. `--replay pangolin`) to apply it on the host.")
    return 0


def cmd_monitor(args: argparse.Namespace) -> int:
    from .monitor.dashboard import run as monitor_run
    monitor_run(args.config, once=args.once, interval=args.interval)
    return 0


def cmd_logs(args: argparse.Namespace) -> int:
    from .monitor.logs import run as logs_run
    logs_run(args.config, args.last, args.save, args.level)
    return 0


def cmd_update(args: argparse.Namespace) -> int:
    return self_update(__version__)


def cmd_check_update(args: argparse.Namespace) -> int:
    return check_update_now(__version__)


def cmd_licenses(args: argparse.Namespace) -> int:
    from . import licenses
    console.print(Markdown(licenses.report()))
    return 0


def cmd_whats_new(args: argparse.Namespace) -> int:
    text = changelog.load()
    if args.all:
        console.print(Markdown(text))
        return 0

    version = args.version or __version__
    entry = changelog.entry_for(version, text)
    if entry is None:
        console.print(f"[yellow]no changelog entry for {version}.[/yellow] "
                      "Run `charm whats-new --all` for the full history.")
        return 1
    console.print(Markdown(entry))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="charm", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", action="version", version=f"charmer {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="interactive wizard -> write a site config file")
    p_init.add_argument("-o", "--output", help="output path (default: config.<site>.yml)")
    p_init.set_defaults(func=cmd_init)

    p_prov = sub.add_parser("provision", help="run the phase pipeline against a site")
    p_prov.add_argument("config", help="path to config.<site>.yml")
    p_prov.add_argument("--only", nargs="+", metavar="PHASE", help="run only the named phase(s)")
    p_prov.add_argument("--replay", nargs="+", metavar="PHASE", help="re-run specific completed phase(s)")
    p_prov.add_argument("--passphrase-file", metavar="FILE", help=PASSPHRASE_HELP)
    p_prov.set_defaults(func=cmd_provision)

    p_shutdown = sub.add_parser("shutdown", help="stop pangolin (postgres, newt agents, gerbil, traefik, "
                                "and the maintenance page left running)")
    p_shutdown.add_argument("config")
    p_shutdown.set_defaults(func=cmd_shutdown)

    p_start = sub.add_parser("start", help="start pangolin/gerbil again, requires a prior graceful shutdown")
    p_start.add_argument("config")
    p_start.set_defaults(func=cmd_start)

    p_clean = sub.add_parser("clean", help="tear the site down to a bare host (typed-name confirmation)")
    p_clean.add_argument("config")
    p_clean.add_argument("--i-know-this-is-production", action="store_true",
                         help="required additionally when site.environment is production")
    p_clean.set_defaults(func=cmd_clean)

    p_status = sub.add_parser("status", help="show phase progress + pinned state for a config file (local only, no SSH)")
    p_status.add_argument("config")
    p_status.add_argument("--unlock", action="store_true",
                          help="decrypt the state to show restore time, cert expiry and hostname")
    p_status.add_argument("--passphrase-file", metavar="FILE", help=PASSPHRASE_HELP)
    p_status.set_defaults(func=cmd_status)

    p_state = sub.add_parser("state", help="manage the encrypted pinned values of a site: encrypt "
                             "an old plaintext file, change the passphrase, re-pin or show one value")
    p_state.add_argument("action", choices=["encrypt", "passwd", "set", "get"])
    p_state.add_argument("config")
    p_state.add_argument("key", nargs="?", help="pinned value name (set / get)")
    p_state.add_argument("--passphrase-file", metavar="FILE", help=PASSPHRASE_HELP)
    p_state.set_defaults(func=cmd_state)

    p_mon = sub.add_parser("monitor", help="real-time health dashboard")
    p_mon.add_argument("config", help="config.<site>.monitor.yml (emitted by provision's handoff phase)")
    p_mon.add_argument("--once", action="store_true")
    p_mon.add_argument("--interval", type=int, default=15)
    p_mon.set_defaults(func=cmd_monitor)

    p_logs = sub.add_parser("logs", help="cluster-wide log viewer over SSH")
    p_logs.add_argument("config", help="config.<site>.monitor.yml (emitted by provision's handoff phase)")
    p_logs.add_argument("--last", type=int, default=24, metavar="HOURS")
    p_logs.add_argument("--level", default="warning", choices=["debug", "info", "warning", "error"])
    p_logs.add_argument("--save", metavar="FILE")
    p_logs.set_defaults(func=cmd_logs)

    p_update = sub.add_parser("update", help="download and install the latest charmer "
                              "release (zipapp binary only)")
    p_update.set_defaults(func=cmd_update)

    p_check_update = sub.add_parser("check-update", help="check (bypassing the cache) "
                                    "whether a newer charmer release exists, without "
                                    "installing it; exit 1 if one is available")
    p_check_update.set_defaults(func=cmd_check_update)

    p_licenses = sub.add_parser("licenses", help="show third-party license info for "
                                "every package actually bundled/installed right now")
    p_licenses.set_defaults(func=cmd_licenses)

    p_whats_new = sub.add_parser("whats-new", help="show the CHANGELOG.md entry for "
                                 "the installed version")
    p_whats_new.add_argument("--all", action="store_true",
                             help="show the full changelog instead of just this version")
    p_whats_new.add_argument("--version", metavar="VERSION",
                             help="show the entry for a specific version instead of "
                             "the one installed")
    p_whats_new.set_defaults(func=cmd_whats_new)

    args = parser.parse_args(argv)
    if args.command == "state" and args.action in ("set", "get") and not args.key:
        parser.error(f"state {args.action} needs a KEY (see `charm status` for the names)")

    if args.command not in ("update", "check-update"):
        try:
            latest = check_for_update(__version__)
        except Exception:  # noqa: BLE001, a version check must never break a real command
            latest = None
        if latest:
            console.print(
                f"[yellow]a new charmer release is available: "
                f"{__version__} -> {latest}[/yellow] [dim](run `charm update`)[/dim]"
            )

    try:
        return args.func(args)
    except NoTerminalError as exc:
        console.print(f"[red]{exc}[/red] (run charm in an interactive terminal)")
        return 2
    except EOFError:
        console.print("[red]charmer needed an answer, but there is no terminal to ask on[/red] "
                      "(stdin is closed or not a terminal: run charm in an interactive terminal)")
        return 2


if __name__ == "__main__":
    sys.exit(main())
