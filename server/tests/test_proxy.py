import json
from pathlib import Path

from fastapi.testclient import TestClient

from server.app.main import Config, create_app, load_config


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
