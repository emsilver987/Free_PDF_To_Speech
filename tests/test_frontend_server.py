import threading
import urllib.error
import urllib.request

import pytest

from backend import frontend_server


@pytest.fixture
def serve():
    servers = []

    def _serve(api_port):
        server = frontend_server.make_server(0, api_port, host="127.0.0.1")  # port 0 = any free port
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return f"http://127.0.0.1:{server.server_address[1]}"

    yield _serve
    for server in servers:
        server.shutdown()
        server.server_close()


def get(url):
    with urllib.request.urlopen(url, timeout=5) as r:
        return r.status, r.headers, r.read().decode()


def test_serves_generated_config_js(serve):
    status, headers, body = get(serve(5001) + "/config.js?cachebust=1")
    assert status == 200
    assert headers["Content-Type"] == "application/javascript"
    assert headers["Cache-Control"] == "no-store"
    assert body == 'window.DTS_CONFIG = {"apiPort": 5001};\n'


def test_each_server_has_its_own_config(serve):
    a, b = serve(5000), serve(5002)
    assert "5000" in get(a + "/config.js")[2]
    assert "5002" in get(b + "/config.js")[2]


def test_serves_the_ui_files(serve):
    base = serve(5000)
    status, _, body = get(base + "/")
    assert status == 200 and "<title>Document to Speech Converter</title>" in body
    assert get(base + "/app.js")[0] == 200
    with pytest.raises(urllib.error.HTTPError) as err:
        get(base + "/nope.txt")
    assert err.value.code == 404


def test_main_parses_args_and_shuts_down_cleanly(monkeypatch, caplog):
    created = {}

    class FakeServer:
        def serve_forever(self):
            raise KeyboardInterrupt  # simulate Ctrl+C

        def server_close(self):
            created["closed"] = True

    def fake_make_server(port, api_port, host):
        created.update(port=port, api_port=api_port, host=host)
        return FakeServer()

    monkeypatch.setattr(frontend_server, "make_server", fake_make_server)
    monkeypatch.setenv("LOG_FILE", "")
    monkeypatch.setenv("HOST", "0.0.0.0")
    with caplog.at_level("INFO"):
        frontend_server.main(["--port", "8081", "--api-port", "5001"])
    assert created == {"port": 8081, "api_port": 5001, "host": "0.0.0.0", "closed": True}
    assert "http://0.0.0.0:8081" in caplog.text


def test_main_defaults_come_from_settings(monkeypatch):
    created = {}

    class FakeServer:
        def serve_forever(self):
            raise KeyboardInterrupt

        def server_close(self):
            pass

    monkeypatch.setenv("LOG_FILE", "")
    monkeypatch.setenv("FRONTEND_PORT", "8123")
    monkeypatch.setenv("BACKEND_PORT", "5123")
    monkeypatch.setattr(frontend_server, "make_server",
                        lambda port, api_port, host: created.update(port=port, api_port=api_port) or FakeServer())
    frontend_server.main([])
    assert created == {"port": 8123, "api_port": 5123}
