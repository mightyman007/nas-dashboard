import json
from pathlib import Path

from fastapi.testclient import TestClient

from server.app.main import Config, create_app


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
