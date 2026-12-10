"""push_file splits large payloads so no shell argument exceeds 128 KiB."""
import base64
import os
import shlex
import subprocess

from charmer.remote import PUSH_CHUNK, push_file

MAX_ARG_STRLEN = 128 * 1024


class Result:
    def __init__(self, rc, out="", err=""):
        self.rc, self.out, self.err = rc, out, err

    @property
    def ok(self):
        return self.rc == 0


class LocalConn:
    """Runs the commands locally with sh, the way sudo -n -- sh -c would."""
    name = "local"

    def __init__(self):
        self.cmds = []

    def run(self, cmd, sudo=None, timeout=30.0):
        self.cmds.append(cmd)
        wrapped = f"sh -c {shlex.quote(cmd)}"
        assert len(wrapped.encode()) < MAX_ARG_STRLEN, "one shell argument too long"
        p = subprocess.run(["sh", "-c", cmd], capture_output=True, text=True)
        return Result(p.returncode, p.stdout.strip(), p.stderr.strip())


def test_small_file_is_one_write(tmp_path):
    conn = LocalConn()
    target = tmp_path / "small.txt"
    assert push_file(conn, "hello\n", str(target), mode="0640")
    assert target.read_text() == "hello\n"
    assert oct(target.stat().st_mode & 0o777) == "0o640"
    assert not any(">>" in c for c in conn.cmds)


def test_large_file_is_chunked_and_exact(tmp_path):
    conn = LocalConn()
    target = tmp_path / "sub" / "index.html"
    logo = base64.b64encode(os.urandom(120_000)).decode()  # ~160 KB, like a PNG logo inlined
    page = f"<html><img src='data:image/png;base64,{logo}'></html>\n"
    assert len(base64.b64encode(page.encode())) > 2 * PUSH_CHUNK
    assert push_file(conn, page, str(target), mode="0644")
    assert target.read_text() == page
    assert oct(target.stat().st_mode & 0o777) == "0o644"
    assert not (tmp_path / "sub" / "index.html.charmer-b64").exists()
    assert sum(">>" in c for c in conn.cmds) >= 3


def test_large_file_unchanged_is_a_noop(tmp_path):
    conn = LocalConn()
    target = tmp_path / "index.html"
    page = "x" * 300_000
    push_file(conn, page, str(target))
    conn.cmds.clear()
    assert push_file(conn, page, str(target)) is False
    assert not any(">>" in c for c in conn.cmds)


def test_transcript_redacts_chunked_payload():
    from charmer.transcript import redact
    chunk = base64.b64encode(b"server_secret: hunter2-" * 10).decode()
    line = f"printf %s {shlex.quote(chunk)} >> /opt/pangolin/config/config.yml.charmer-b64"
    out = redact(line)
    assert chunk not in out and "<base64 payload redacted>" in out


def test_transcript_redacts_one_shot_payload_unquoted():
    # shlex.quote() returns plain base64 unquoted: the redaction must not need quotes.
    from charmer.transcript import redact
    b64 = base64.b64encode(b"server_secret: hunter2-" * 10).decode()
    assert shlex.quote(b64) == b64
    out = redact(f"mkdir -p /x && echo {shlex.quote(b64)} | base64 -d > /x/config.yml && chmod 0600 /x/config.yml")
    assert b64 not in out and "<base64 payload redacted>" in out


def test_transcript_redacts_short_last_chunk():
    from charmer.transcript import redact
    out = redact("printf %s c2VjcmV0 >> /x/config.yml.charmer-b64")
    assert "c2VjcmV0" not in out and "<base64 payload redacted>" in out


def test_push_file_commands_never_reach_transcript_unredacted(tmp_path):
    from charmer.transcript import redact
    conn = LocalConn()
    page = "server_secret: hunter2\n" + "x" * (2 * PUSH_CHUNK + 7)
    push_file(conn, page, str(tmp_path / "f"))
    push_file(conn, "server_secret: hunter2\n", str(tmp_path / "g"))
    b64s = [base64.b64encode(page.encode()).decode(), base64.b64encode(b"server_secret: hunter2\n").decode()]
    for cmd in conn.cmds:
        red = redact(cmd)
        for tok in cmd.split():
            if any(tok in b for b in b64s) and len(tok) > 3 and "/" not in tok:
                assert tok not in red, cmd[:80]
