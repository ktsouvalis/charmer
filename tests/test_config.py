from pathlib import Path

import pytest

from charmer.config import ConfigError, load

EXAMPLE = Path(__file__).parents[1] / "config.example.yml"


def test_example_config_loads():
    cfg = load(EXAMPLE)
    assert cfg.name == "pangolin-example"
    assert cfg.host_ip == "192.0.2.10"
    assert len(cfg.newt_agents) == 1
    assert cfg.newt_agents[0].name == "edge-1"


def test_missing_config_version_is_rejected(tmp_path):
    import re
    path = tmp_path / "config.yml"
    text = re.sub(r"^\s*config_version:\s*1\s*(#.*)?$", "", EXAMPLE.read_text(), flags=re.MULTILINE)
    path.write_text(text)
    with pytest.raises(ConfigError, match="config_version is missing"):
        load(path)


def test_production_rejects_sqlite(tmp_path):
    path = tmp_path / "config.yml"
    path.write_text(EXAMPLE.read_text()
                    .replace("environment: lab", "environment: production")
                    .replace("database: postgres", "database: sqlite"))
    with pytest.raises(ConfigError, match="sqlite is lab-only"):
        load(path)


def test_base_domain_is_required(tmp_path):
    path = tmp_path / "config.yml"
    path.write_text(EXAMPLE.read_text().replace("base_domain: example.org", "base_domain: null"))
    with pytest.raises(ConfigError, match="pangolin.base_domain is required"):
        load(path)


def test_production_rejects_tls_none(tmp_path):
    path = tmp_path / "config.yml"
    path.write_text(EXAMPLE.read_text()
                    .replace("environment: lab", "environment: production")
                    .replace("provider: self_signed", "provider: none"))
    with pytest.raises(ConfigError, match="tls.provider 'none' is refused"):
        load(path)


def test_newt_agent_rejects_latest_tag(tmp_path):
    path = tmp_path / "config.yml"
    path.write_text(EXAMPLE.read_text().replace('image_tag: "1.17.0"', 'image_tag: "latest"'))
    with pytest.raises(ConfigError, match="image_tag must be a pinned version"):
        load(path)


def test_disable_password_auth_rejected_with_password_auth(tmp_path):
    path = tmp_path / "config.yml"
    text = EXAMPLE.read_text()
    text = text.replace(
        "  auth: agent                     # agent | key | password (password is prompted, never stored)",
        "  auth: password                  # agent | key | password (password is prompted, never stored)")
    text = text.replace(
        "  disable_password_auth: false    # opt-in: once you're sure key/agent auth works, set true",
        "  disable_password_auth: true     # opt-in: once you're sure key/agent auth works, set true")
    path.write_text(text)
    with pytest.raises(ConfigError, match="ssh.disable_password_auth is true but ssh.auth is 'password'"):
        load(path)


def test_disable_password_auth_accepted_with_key_or_agent_auth(tmp_path):
    path = tmp_path / "config.yml"
    text = EXAMPLE.read_text().replace(
        "  disable_password_auth: false    # opt-in: once you're sure key/agent auth works, set true",
        "  disable_password_auth: true     # opt-in: once you're sure key/agent auth works, set true")
    path.write_text(text)
    cfg = load(path)
    assert cfg.ssh.disable_password_auth is True


def test_smtp_enabled_requires_host_user_no_reply(tmp_path):
    path = tmp_path / "config.yml"
    path.write_text(EXAMPLE.read_text() + "\nsmtp:\n  enabled: true\n")
    with pytest.raises(ConfigError, match="smtp.host is required"):
        load(path)


def test_smtp_disabled_by_default():
    cfg = load(EXAMPLE)
    assert cfg.smtp.enabled is False


def test_key_auth_requires_key_file(tmp_path):
    import re
    path = tmp_path / "config.yml"
    # First `auth: agent` in the file is the top-level ssh: block.
    text = re.sub(r"auth: agent(\s*#[^\n]*)?", "auth: key", EXAMPLE.read_text(), count=1)
    path.write_text(text)
    with pytest.raises(ConfigError, match="key_file is not set"):
        load(path)


def test_dashboard_host_falls_back_to_ip(tmp_path):
    path = tmp_path / "config.yml"
    path.write_text(EXAMPLE.read_text().replace("hostname: pangolin.example.org", "hostname: ''"))
    cfg = load(path)
    assert cfg.dashboard_host == cfg.host_ip
    assert cfg.base_url == f"https://{cfg.host_ip}"


def test_maintenance_defaults_to_no_logo():
    cfg = load(EXAMPLE)
    assert cfg.maintenance.logo is None
    assert cfg.maintenance.message == "We'll be back shortly."


def test_maintenance_logo_must_exist(tmp_path):
    path = tmp_path / "config.yml"
    path.write_text(EXAMPLE.read_text() + "\nmaintenance:\n  logo: ./nope.png\n")
    with pytest.raises(ConfigError, match="maintenance.logo does not exist"):
        load(path)


def test_maintenance_logo_rejects_unsupported_suffix(tmp_path):
    path = tmp_path / "config.yml"
    logo = tmp_path / "logo.gif"
    logo.write_bytes(b"GIF89a")
    path.write_text(EXAMPLE.read_text() + f"\nmaintenance:\n  logo: {logo}\n")
    with pytest.raises(ConfigError, match=r"maintenance.logo must be one of"):
        load(path)


def test_maintenance_accepts_configured_logo_and_message(tmp_path):
    path = tmp_path / "config.yml"
    logo = tmp_path / "logo.png"
    logo.write_bytes(b"\x89PNG\r\n\x1a\n")
    path.write_text(EXAMPLE.read_text() + f"\nmaintenance:\n  logo: {logo}\n  message: Back soon\n")
    cfg = load(path)
    assert cfg.maintenance.logo == str(logo)
    assert cfg.maintenance.message == "Back soon"


def test_monitor_ips_defaults_to_empty():
    cfg = load(EXAMPLE)
    assert cfg.monitor_ips == []


def test_monitor_ips_accepts_ips_and_cidrs(tmp_path):
    path = tmp_path / "config.yml"
    path.write_text(EXAMPLE.read_text() + "\nmonitor:\n  ips:\n    - 203.0.113.5\n    - 10.0.0.0/24\n")
    cfg = load(path)
    assert cfg.monitor_ips == ["203.0.113.5", "10.0.0.0/24"]


def test_monitor_ips_rejects_invalid_entry(tmp_path):
    path = tmp_path / "config.yml"
    path.write_text(EXAMPLE.read_text() + "\nmonitor:\n  ips:\n    - not-an-ip\n")
    with pytest.raises(ConfigError, match=r"monitor.ips\[0\]: invalid IP or CIDR"):
        load(path)


def test_integration_api_defaults_to_on_and_3003():
    cfg = load(EXAMPLE)
    assert cfg.pangolin.integration_api_enabled is True
    assert cfg.pangolin.integration_api_port == 3003


def test_integration_api_custom_port(tmp_path):
    path = tmp_path / "config.yml"
    path.write_text(EXAMPLE.read_text().replace(
        "base_domain: example.org", "base_domain: example.org\n  integration_api:\n    port: 9000"))
    cfg = load(path)
    assert cfg.pangolin.integration_api_enabled is True
    assert cfg.pangolin.integration_api_port == 9000


def test_integration_api_explicit_disable_conflicts_with_newt_agents(tmp_path):
    path = tmp_path / "config.yml"
    path.write_text(EXAMPLE.read_text().replace(
        "base_domain: example.org", "base_domain: example.org\n  integration_api:\n    enabled: false"))
    with pytest.raises(ConfigError, match="integration_api.enabled is false"):
        load(path)


def test_integration_api_port_out_of_range_rejected(tmp_path):
    path = tmp_path / "config.yml"
    path.write_text(EXAMPLE.read_text().replace(
        "base_domain: example.org", "base_domain: example.org\n  integration_api:\n    port: 70000"))
    with pytest.raises(ConfigError, match="port must be 1-65535"):
        load(path)


def test_integration_api_port_collision_rejected(tmp_path):
    path = tmp_path / "config.yml"
    path.write_text(EXAMPLE.read_text().replace(
        "base_domain: example.org", "base_domain: example.org\n  integration_api:\n    port: 3001"))
    with pytest.raises(ConfigError, match="collides with a port charmer already publishes"):
        load(path)


def test_postgres_loopback_port_defaults_to_5432():
    assert load(EXAMPLE).pangolin.postgres_loopback_port == 5432


def test_postgres_loopback_port_null_opts_out(tmp_path):
    path = tmp_path / "config.yml"
    path.write_text(EXAMPLE.read_text().replace(
        "base_domain: example.org", "base_domain: example.org\n  postgres_loopback_port: null"))
    assert load(path).pangolin.postgres_loopback_port is None


def test_postgres_loopback_port_unset_with_sqlite(tmp_path):
    path = tmp_path / "config.yml"
    path.write_text(EXAMPLE.read_text().replace("database: postgres", "database: sqlite"))
    assert load(path).pangolin.postgres_loopback_port is None


def test_postgres_loopback_port_accepted(tmp_path):
    path = tmp_path / "config.yml"
    path.write_text(EXAMPLE.read_text().replace(
        "base_domain: example.org", "base_domain: example.org\n  postgres_loopback_port: 15432"))
    assert load(path).pangolin.postgres_loopback_port == 15432


@pytest.mark.parametrize("value, match", [
    ("70000", "must be 1-65535"),
    ('"5432"', "must be a port number"),
    ("3001", "collides with a port charmer already publishes"),
    ("3003", "collides with a port charmer already publishes"),
])
def test_postgres_loopback_port_rejected(tmp_path, value, match):
    path = tmp_path / "config.yml"
    path.write_text(EXAMPLE.read_text().replace(
        "base_domain: example.org", f"base_domain: example.org\n  postgres_loopback_port: {value}"))
    with pytest.raises(ConfigError, match=match):
        load(path)


def test_postgres_loopback_port_requires_postgres(tmp_path):
    path = tmp_path / "config.yml"
    path.write_text(EXAMPLE.read_text().replace(
        "database: postgres", "database: sqlite").replace(
        "base_domain: example.org", "base_domain: example.org\n  postgres_loopback_port: 5432"))
    with pytest.raises(ConfigError, match="database is not postgres"):
        load(path)


def test_restore_utility_subnet_prefix_off_by_default():
    assert load(EXAMPLE).restore_utility_subnet_prefix is None


def test_restore_utility_subnet_prefix_accepted(tmp_path):
    path = tmp_path / "config.yml"
    path.write_text(EXAMPLE.read_text().replace(
        "  destructive: false", "  destructive: false\n  utility_subnet_prefix: 21", 1))
    assert load(path).restore_utility_subnet_prefix == 21


@pytest.mark.parametrize("value", ["8", "30", '"20"', "true"])
def test_restore_utility_subnet_prefix_rejected(tmp_path, value):
    path = tmp_path / "config.yml"
    path.write_text(EXAMPLE.read_text().replace(
        "  destructive: false", f"  destructive: false\n  utility_subnet_prefix: {value}", 1))
    with pytest.raises(ConfigError, match="utility_subnet_prefix must be"):
        load(path)


def test_local_paths_resolve_against_config_dir_not_cwd(tmp_path, monkeypatch):
    site = tmp_path / "site"
    site.mkdir()
    path = site / "config.yml"
    path.write_text(EXAMPLE.read_text().replace(
        "postgres_dump: null", "postgres_dump: ./backups/pangolin.sql.gz"))
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    cfg = load(Path("../site/config.yml"))
    assert cfg.state_file == site / ".state" / "pangolin-example.json"
    assert cfg.restore_dump == str(site / "backups" / "pangolin.sql.gz")


def test_absolute_state_file_is_kept(tmp_path):
    path = tmp_path / "config.yml"
    path.write_text(EXAMPLE.read_text().replace(
        "state_file: .state/pangolin-example.json", "state_file: /var/lib/charmer/pangolin-example.json"))
    assert load(path).state_file == Path("/var/lib/charmer/pangolin-example.json")


def test_newt_agent_pangolin_via_host_ip_defaults_off():
    assert load(EXAMPLE).newt_agents[0].pangolin_via_host_ip is False


def test_newt_agent_pangolin_via_host_ip(tmp_path):
    path = tmp_path / "config.yml"
    path.write_text(EXAMPLE.read_text().replace("    # pangolin_via_host_ip: true ", "    pangolin_via_host_ip: true "))
    assert load(path).newt_agents[0].pangolin_via_host_ip is True


def test_newt_agent_pangolin_via_host_ip_must_be_bool(tmp_path):
    path = tmp_path / "config.yml"
    path.write_text(EXAMPLE.read_text().replace("    # pangolin_via_host_ip: true ", "    pangolin_via_host_ip: 10.0.0.5 "))
    with pytest.raises(ConfigError, match="pangolin_via_host_ip must be true or false"):
        load(path)


def test_newt_agent_pangolin_via_host_ip_needs_tls_hostname(tmp_path):
    path = tmp_path / "config.yml"
    path.write_text(EXAMPLE.read_text()
                    .replace("    # pangolin_via_host_ip: true ", "    pangolin_via_host_ip: true ")
                    .replace("hostname: pangolin.example.org", "hostname: ''"))
    with pytest.raises(ConfigError, match="pangolin_via_host_ip needs tls.hostname"):
        load(path)


def _with_pools(tmp_path, body: str) -> Path:
    path = tmp_path / "config.yml"
    path.write_text(EXAMPLE.read_text().replace(
        "base_domain: example.org", "base_domain: example.org\n  address_pools:\n" + body, 1))
    return path


def test_address_pools_unset_by_default():
    p = load(EXAMPLE).pangolin
    assert (p.gerbil_subnet_group, p.gerbil_block_size, p.org_subnet_group,
            p.org_utility_subnet_group) == (None, None, None, None)


def test_address_pools_accepted(tmp_path):
    p = load(_with_pools(tmp_path, "    gerbil_block_size: 20\n"
                                   "    org_utility_subnet_group: 100.96.0.0/19\n")).pangolin
    assert p.gerbil_block_size == 20
    assert p.org_utility_subnet_group == "100.96.0.0/19"
    assert p.gerbil_subnet_group is None and p.org_subnet_group is None


@pytest.mark.parametrize("body, match", [
    ("    gerbil_block_size: 30\n", "gerbil_block_size must be a prefix length"),
    ("    gerbil_block_size: true\n", "gerbil_block_size must be a prefix length"),
    ("    gerbil_block_size: 16\n", "wider than gerbil_subnet_group"),
    ("    org_subnet_group: 100.90.128.1/20\n", "must be an IPv4 network"),
    ("    org_subnet_group: 10.0.0.0/30\n", "from /8 to /28"),
    ("    org_utility_subnet_group: 100.89.140.0/22\n", "overlaps"),
])
def test_address_pools_rejected(tmp_path, body, match):
    with pytest.raises(ConfigError, match=match):
        load(_with_pools(tmp_path, body))
