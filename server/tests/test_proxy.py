import json
from pathlib import Path

from fastapi.testclient import TestClient

from server.app import main as main_module
from server.app.main import AgentConfig, Config, create_app, load_config


def test_should_reject_wrong_host_when_request_comes_from_non_loopback(monkeypatch, tmp_path):
    # Precondition.
    (tmp_path / "index.html").write_text("<html>ok</html>")
    cfg = Config(agent_url="http://agent.test:8787", token="t", host="127.0.0.1", port=8788, dist_dir=str(tmp_path))
    app = create_app(cfg)
    client = TestClient(app, base_url="http://evil.example")

    # Under test.
    response = client.get("/healthz", headers={"host": "evil.example"})

    # Postcondition.
    assert response.status_code == 403


def test_should_serve_spa_index_when_built(tmp_path):
    # Precondition.
    (tmp_path / "index.html").write_text("<html><body>dashboard</body></html>")
    cfg = Config(agent_url="http://agent.test:8787", token="t", dist_dir=str(tmp_path))
    app = create_app(cfg)
    client = TestClient(app, base_url="http://127.0.0.1:8788")

    # Under test.
    response = client.get("/containers/abc")

    # Postcondition.
    assert response.status_code == 200
    assert "dashboard" in response.text


def test_should_return_503_when_agent_token_missing(monkeypatch, tmp_path):
    # Precondition.
    cfg = Config(agent_url="http://agent.test:8787", token="", dist_dir=str(tmp_path))
    app = create_app(cfg)
    client = TestClient(app, base_url="http://127.0.0.1:8788")

    # Under test.
    response = client.get("/api/overview")

    # Postcondition.
    assert response.status_code == 503
    assert "token" in response.json()["detail"]


def test_should_allow_explicitly_configured_host_and_https_origin(tmp_path):
    # Precondition.
    host = "ugreen-nas-dns.tailfa3155.ts.net:8444"
    cfg = Config(
        agent_url="http://agent.test:8787",
        token="t",
        host="0.0.0.0",
        port=8788,
        dist_dir=str(tmp_path),
        allowed_hosts=[host],
    )
    app = create_app(cfg)
    client = TestClient(app, base_url="http://127.0.0.1:8788")

    # Under test.
    response = client.get(
        "/healthz",
        headers={"host": host, "origin": f"https://{host}"},
    )

    # Postcondition.
    assert response.status_code == 200
    assert response.json()["service"] == "nas-dashboard-ui"


def test_should_report_ui_config_and_disable_osu_when_configured(tmp_path):
    # Precondition.
    cfg = Config(
        token="t",
        dist_dir=str(tmp_path),
        enable_osu=False,
        agent_url="http://agent.invalid:8787",
    )
    app = create_app(cfg)
    client = TestClient(app, base_url="http://127.0.0.1:8788")

    # Under test.
    config_response = client.get("/api/ui-config")
    osu_response = client.get("/api/osu/status")

    # Postcondition.
    assert config_response.status_code == 200
    body = config_response.json()
    assert body["osu_enabled"] is False
    assert body["grafana_url"] == ""
    assert body["agents"] == [{"id": "nas", "label": "NAS", "default": True}]
    assert body["default_agent"] == "nas"
    assert osu_response.status_code == 404
    assert "disabled" in osu_response.json()["detail"]


def test_should_enable_osu_by_default_in_ui_config(tmp_path):
    # Precondition.
    cfg = Config(token="t", dist_dir=str(tmp_path))
    app = create_app(cfg)
    client = TestClient(app, base_url="http://127.0.0.1:8788")

    # Under test.
    response = client.get("/api/ui-config")

    # Postcondition.
    assert response.status_code == 200
    body = response.json()
    assert body["osu_enabled"] is True
    assert body["agents"][0]["id"] == "nas"
    assert body["default_agent"] == "nas"


def test_should_load_multiple_agents_from_config(tmp_path):
    # Precondition.
    cfg_file = tmp_path / "config.toml"
    cfg_file.write_text(
        """
agent_url = "http://old.invalid:8787"
token = "legacy"
default_agent = "nas"

[agents.nas]
label = "NAS"
url = "http://agent:8787"
token = "nas-token"

[agents.pc]
label = "PC"
url = "http://192.168.0.49:8787"
token = "pc-token"
"""
    )

    # Under test.
    cfg = load_config(str(cfg_file))

    # Postcondition.
    assert list(cfg.agents) == ["nas", "pc"]
    assert cfg.default_agent == "nas"
    assert cfg.agents["pc"].label == "PC"
    assert cfg.agents["pc"].url == "http://192.168.0.49:8787"
    assert cfg.agents["pc"].token == "pc-token"


def test_should_reject_unknown_dashboard_host(tmp_path):
    # Precondition.
    cfg = Config(agent_url="http://agent.test:8787", token="t", dist_dir=str(tmp_path))
    app = create_app(cfg)
    client = TestClient(app, base_url="http://127.0.0.1:8788")

    # Under test.
    response = client.get("/api/overview", headers={"X-Dashboard-Host": "wat"})

    # Postcondition.
    assert response.status_code == 404
    assert "unknown dashboard host" in response.json()["detail"]


def test_should_include_all_hosts_option_when_multiple_agents_configured(tmp_path):
    # Precondition: two real agents configured.
    cfg = Config(
        dist_dir=str(tmp_path),
        enable_osu=False,
        default_agent="nas",
        agents={
            "nas": AgentConfig(id="nas", label="NAS", url="http://nas.test:8787", token="n"),
            "pc": AgentConfig(id="pc", label="PC", url="http://pc.test:8787", token="p"),
        },
    )
    app = create_app(cfg)
    client = TestClient(app, base_url="http://127.0.0.1:8788")

    # Under test.
    response = client.get("/api/ui-config")

    # Postcondition.
    assert response.status_code == 200
    assert [a["id"] for a in response.json()["agents"]] == ["nas", "pc", "all"]
    assert response.json()["agents"][-1]["label"] == "All hosts"
    assert response.json()["default_agent"] == "nas"


def test_should_merge_containers_from_multiple_agents_with_host_prefix(tmp_path):
    # Precondition: synthetic overviews from NAS and PC agents.
    from server.app.main import AgentConfig, merge_overviews

    nas = AgentConfig(id="nas", label="NAS", url="http://nas.test:8787", token="n")
    pc = AgentConfig(id="pc", label="PC", url="http://pc.test:8787", token="p")
    base_container = {
        "id": "abc123def456",
        "name": "demo",
        "project": "media",
        "running": True,
        "attention": False,
        "inactive": False,
        "policy": {"mode": "auto"},
        "update": {"available": False, "auto_ready": False, "status": "up_to_date"},
    }
    payloads = [
        (nas, {
            "settings": {"auto_enabled": True, "window_start": "03:00", "window_end": "06:00", "major_soak_days": 7},
            "last_check": "2026-12-26T03:00:00Z",
            "counts": {"total": 1},
            "containers": [dict(base_container, name="nas-app")],
            "stacks": [],
            "active_jobs": [],
            "agent": {"version": "0.1.0"},
            "checking": False,
        }),
        (pc, {
            "settings": {"auto_enabled": True, "window_start": "03:00", "window_end": "06:00", "major_soak_days": 7},
            "last_check": "2026-12-26T03:01:00Z",
            "counts": {"total": 1},
            "containers": [dict(base_container, name="suwayomi-server")],
            "stacks": [],
            "active_jobs": [],
            "agent": {"version": "0.1.0"},
            "checking": False,
        }),
    ]

    # Under test.
    merged = merge_overviews(payloads)

    # Postcondition.
    assert merged["counts"]["total"] == 2
    by_name = {c["name"]: c for c in merged["containers"]}
    assert by_name["nas-app"]["id"] == "nas:abc123def456"
    assert by_name["suwayomi-server"]["id"] == "pc:abc123def456"
    assert by_name["suwayomi-server"]["host_id"] == "pc"
    assert by_name["suwayomi-server"]["host_label"] == "PC"
    assert merged["last_check"] == "2026-12-26T03:01:00Z"
    assert merged["agent"]["version"] == "all"


def test_should_return_hosts_array_for_skills_status_all_with_single_agent(tmp_path, monkeypatch):
    # Precondition: single-agent config with an unreachable agent.
    import httpx

    async def fake_request(self, method, url, **kwargs):
        raise httpx.ConnectError("unreachable")

    monkeypatch.setattr(httpx.AsyncClient, "request", fake_request)
    cfg = Config(agent_url="http://agent.test:8787", token="t", dist_dir=str(tmp_path))
    client = TestClient(create_app(cfg), base_url="http://127.0.0.1:8788")

    # Under test.
    response = client.get("/api/skills/status", headers={"X-Dashboard-Host": "all"})

    # Postcondition: Skills Sync gets a hosts array even without multi-agent config.
    assert response.status_code == 200
    hosts = response.json()["hosts"]
    assert len(hosts) == 1
    assert hosts[0]["id"] == "nas"
    assert hosts[0]["reachable"] is False
    assert "unreachable" in hosts[0]["error"]


def test_should_expose_grafana_url_in_ui_config(tmp_path):
    # Precondition.
    cfg_file = tmp_path / "config.toml"
    cfg_file.write_text('grafana_url = "https://grafana.example.ts.net:3000/"\n')
    cfg = load_config(str(cfg_file))
    app = create_app(cfg)
    client = TestClient(app, base_url="http://127.0.0.1:8788")

    # Under test / postcondition.
    response = client.get("/api/ui-config")
    assert response.status_code == 200
    assert response.json()["grafana_url"] == "https://grafana.example.ts.net:3000/"


def test_should_expose_default_and_custom_service_links(tmp_path):
    default_cfg = load_config(str(tmp_path / "missing.toml"))
    default_app = create_app(default_cfg)
    default_client = TestClient(default_app, base_url="http://127.0.0.1:8788")
    default_services = default_client.get("/api/ui-config").json()["services"]
    assert any(s["name"] == "Plex" and s["remote"] for s in default_services)
    assert any(s["name"] == "Syncthing" for s in default_services)

    cfg_file = tmp_path / "config.toml"
    cfg_file.write_text(
        '[[services]]\n'
        'name = "My App"\n'
        'group = "Media"\n'
        'host = "NAS"\n'
        'local = "http://192.168.0.191:9000"\n'
        'remote = "http://ugreen-nas-dns.tailfa3155.ts.net:9000"\n'
        '\n'
        '[[services]]\n'
        'name = "Plex"\n'
        'description = "Custom Plex link"\n'
    )
    cfg = load_config(str(cfg_file))
    app = create_app(cfg)
    client = TestClient(app, base_url="http://127.0.0.1:8788")
    services = client.get("/api/ui-config").json()["services"]

    # Custom entries append to the defaults, and a same-name entry overrides it.
    names = [s["name"] for s in services]
    assert "My App" in names
    assert names.count("Plex") == 1
    plex = next(s for s in services if s["name"] == "Plex")
    assert plex["description"] == "Custom Plex link"
    assert plex["local"]  # default local URL preserved


def test_should_report_service_status(tmp_path, monkeypatch):
    cfg = load_config(str(tmp_path / "missing.toml"))
    app = create_app(cfg)
    client = TestClient(app, base_url="http://127.0.0.1:8788")

    async def fake_probe(_client, service):
        status = "up" if service.get("name") == "Plex" else "down"
        return {
            "name": service.get("name"),
            "status": status,
            "http_status": 200 if status == "up" else None,
            "latency_ms": 5,
            "checked_at": "2026-01-01T00:00:00+00:00",
        }

    monkeypatch.setattr(main_module, "_probe_service", fake_probe)
    response = client.get("/api/services/status")
    assert response.status_code == 200
    payload = response.json()
    assert payload["cached"] is False
    statuses = {s["name"]: s["status"] for s in payload["services"]}
    assert statuses.get("Plex") == "up"
    assert any(v == "down" for v in statuses.values())

    # Second call is served from the short-lived cache.
    cached = client.get("/api/services/status").json()
    assert cached["cached"] is True
