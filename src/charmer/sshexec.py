"""Thin SSH execution layer.

One `NodeConn` per host (the Pangolin host, or one Newt agent); `Fleet` is
just an ordered collection of them. Unlike a uniform akropolis-style
cluster, charmer's hosts are heterogeneously configured: each Newt agent
carries its own `ssh:` block, so `Fleet` takes pre-built connections
instead of stamping out one shared `SSHTarget` across every host.
"""

from __future__ import annotations

import getpass
import shlex
from dataclasses import dataclass

import paramiko

from .config import SSHTarget


def prompt_node_credentials(host_label: str, ssh: SSHTarget,
                            ip: str | None = None) -> tuple[str | None, str | None]:
    """Interactively prompt for whatever SSH/sudo password a NodeConn against
    `ssh` will need, same logic as cli.py's `_build_fleet`, factored out here
    so `monitor`/`logs` (which build NodeConns outside the provisioning
    pipeline, against a host they never authenticated to this run) get the
    same passwordless-sudo handling instead of silently failing every
    `sudo -n` check."""
    password = None
    if ssh.auth == "password":
        password = ask_secret(f"SSH password for {ssh.user}@{host_label}: ")
    return password, ask_sudo_password(host_label, ip or host_label, ssh, password)


def ask_secret(prompt: str) -> str:
    """getpass, with a clear error instead of an EOFError traceback when
    there's no terminal to ask on (a pipe, cron, a non-interactive ssh)."""
    try:
        return getpass.getpass(prompt)
    except EOFError:
        raise NoTerminalError(f"charmer needs a terminal to ask: {prompt.strip()}") from None


class NoTerminalError(RuntimeError):
    pass


def passwordless_sudo(ip: str, ssh: SSHTarget, password: str | None = None) -> bool:
    """True if `sudo -n true` works on the host. A host that can't be reached
    yet returns False: the caller then asks for a password as before, and
    the unreachable host is reported by the pre-run check."""
    conn = NodeConn("probe", ip, ssh, password)
    try:
        conn.connect()
        return conn.run("true", sudo=True).ok
    except Exception:  # noqa: BLE001
        return False
    finally:
        conn.close()


def ask_sudo_password(label: str, ip: str, ssh: SSHTarget, password: str | None) -> str | None:
    """The sudo password for a host, asked only if it needs one: passwordless
    sudo is tried first, so a fleet set up with NOPASSWD asks nothing."""
    if not ssh.become or ssh.user == "root":
        return None
    if passwordless_sudo(ip, ssh, password):
        return None
    hint = "Enter = reuse SSH password" if password else "Enter = try passwordless sudo"
    return ask_secret(f"sudo password for {ssh.user}@{label} ({hint}): ") or password


@dataclass
class Result:
    rc: int
    out: str
    err: str

    @property
    def ok(self) -> bool:
        return self.rc == 0


class NodeConn:
    def __init__(self, name: str, ip: str, ssh: SSHTarget,
                 password: str | None = None, sudo_password: str | None = None):
        self.name = name
        self.ip = ip
        self.cfg = ssh
        self._password = password
        self._sudo_password = sudo_password
        self._client: paramiko.SSHClient | None = None
        self.fleet: "Fleet | None" = None  # set by Fleet.__init__; reaches its transcript

    def connect(self, timeout: float = 10.0) -> None:
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())  # TOFU; known_hosts respected first
        client.load_system_host_keys()
        kwargs: dict = {
            "hostname": self.ip,
            "port": self.cfg.port,
            "username": self.cfg.user,
            "timeout": timeout,
            "auth_timeout": timeout,
            "allow_agent": self.cfg.auth in ("agent", "key"),
            "look_for_keys": self.cfg.auth in ("agent", "key"),
        }
        if self.cfg.auth == "key" and self.cfg.key_file:
            import os
            kwargs["key_filename"] = os.path.expanduser(self.cfg.key_file)
        if self.cfg.auth == "password":
            kwargs["password"] = self._password
            kwargs["allow_agent"] = False
            kwargs["look_for_keys"] = False
        import os
        if self.cfg.auth == "agent" and not os.environ.get("SSH_AUTH_SOCK"):
            raise ConnectionError(
                f"{self.name}: ssh auth is 'agent', but this session has no SSH agent (SSH_AUTH_SOCK is "
                "unset). Start one and ssh-add the key, forward one (ssh -A), or set auth: key with key_file")
        try:
            client.connect(**kwargs)
        except paramiko.SSHException as exc:
            if "No authentication methods available" in str(exc):
                raise ConnectionError(
                    f"{self.name}: no SSH key to offer {self.cfg.user}@{self.ip} (auth: {self.cfg.auth}): "
                    "the agent holds no keys, or key_file is missing. Check ssh-add -l, or set "
                    "auth: key with key_file") from exc
            raise
        self._client = client

    def close(self) -> None:
        if self._client:
            self._client.close()
            self._client = None

    def run(self, cmd: str, sudo: bool | None = None, timeout: float = 30.0) -> Result:
        if self._client is None:
            self.connect()
        use_sudo = self.cfg.become if sudo is None else sudo
        feed_sudo_pw = False
        if use_sudo and self.cfg.user != "root":
            if self._sudo_password:
                # -S reads the password from stdin; -p '' keeps the prompt out of
                # stderr; -k forces a fresh authentication so a stale timestamp
                # can't make the stdin line leak into the command.
                cmd = f"sudo -S -k -p '' -- sh -c {shlex.quote(cmd)}"
                feed_sudo_pw = True
            else:
                cmd = f"sudo -n -- sh -c {shlex.quote(cmd)}"
        stdin, stdout, stderr = self._client.exec_command(cmd, timeout=timeout)  # type: ignore[union-attr]
        if feed_sudo_pw:
            stdin.write(self._sudo_password + "\n")
            stdin.flush()
            stdin.channel.shutdown_write()
        out = stdout.read().decode(errors="replace")
        err = stderr.read().decode(errors="replace")
        rc = stdout.channel.recv_exit_status()
        result = Result(rc=rc, out=out.strip(), err=err.strip())
        if self.fleet is not None and self.fleet.transcript is not None:
            self.fleet.transcript.record(self.name, self.fleet.current_phase, cmd, result.rc, result.out, result.err)
        return result

    def put(self, local_path: str, remote_path: str, callback=None) -> None:
        """SFTP upload, for payloads too large for the base64 push_file pipe
        (SQL dumps, imported certs). Writes as the SSH user; chmod/chown
        afterwards via run(). `callback(transferred, total)` streams progress."""
        if self._client is None:
            self.connect()
        sftp = self._client.open_sftp()  # type: ignore[union-attr]
        try:
            sftp.put(local_path, remote_path, callback=callback)
        finally:
            sftp.close()
        if self.fleet is not None and self.fleet.transcript is not None:
            self.fleet.transcript.note(f"[{self.name}] ({self.fleet.current_phase}) SFTP put {local_path} -> {remote_path}")


class Fleet:
    """An ordered set of already-constructed connections, iterated in order."""

    def __init__(self, conns: list[NodeConn], transcript=None):
        self.transcript = transcript
        self.current_phase = ""  # set by run_phases()/lifecycle commands as phases start
        self.conns = conns
        for c in self.conns:
            c.fleet = self

    def __iter__(self):
        return iter(self.conns)

    def __len__(self) -> int:
        return len(self.conns)

    def close(self) -> None:
        for c in self.conns:
            c.close()
