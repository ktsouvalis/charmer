"""check_credentials goes through Traefik (get-token is not on loopback 3001)."""
import shlex
from types import SimpleNamespace

from charmer.phases.newt_ops import credentials_verdict, get_token_command


def cfg(provider="import", hostname="pangolin.example.org"):
    return SimpleNamespace(dashboard_host=hostname,
                           public_scheme="http" if provider == "none" else "https")


def test_command_goes_through_traefik_on_loopback():
    cmd = get_token_command(cfg(), '{"newtId": "a", "secret": "b"}')
    argv = shlex.split(cmd)
    assert "https://pangolin.example.org/api/v1/auth/newt/get-token" in argv
    assert argv[argv.index("--resolve") + 1] == "pangolin.example.org:443:127.0.0.1"
    assert "127.0.0.1:3001" not in cmd
    assert "X-CSRF-Token: x-csrf-protection" in argv


def test_command_plain_http_when_tls_none():
    argv = shlex.split(get_token_command(cfg(provider="none"), "{}"))
    assert argv[argv.index("--resolve") + 1] == "pangolin.example.org:80:127.0.0.1"
    assert "http://pangolin.example.org/api/v1/auth/newt/get-token" in argv


def test_verdicts():
    assert credentials_verdict("200") is True
    assert credentials_verdict("400") is False
    assert credentials_verdict("401") is False
    # a missing route or anything unexpected is "couldn't tell", never a reason to re-mint
    for code in ("404", "403", "500", "502", "000", ""):
        assert credentials_verdict(code) is None
