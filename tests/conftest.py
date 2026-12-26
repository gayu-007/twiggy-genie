import socket, threading, time
import pytest, uvicorn
from tests.test_app import fresh  # noqa: F401  autouse database fixture

@pytest.fixture(scope="session")
def server_url(tmp_path_factory):
    """One server per run: the MCP session manager can only start once per process."""
    from app.main import app
    sock = socket.socket(); sock.bind(("127.0.0.1", 0)); port = sock.getsockname()[1]; sock.close()
    server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="warning", proxy_headers=False))
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("DB_PATH", str(tmp_path_factory.mktemp("server") / "s.db"))
        thread = threading.Thread(target=server.run, daemon=True); thread.start()
        for _ in range(200):
            if server.started or not thread.is_alive():
                break
            time.sleep(0.05)
    assert server.started, "server did not start"
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True; thread.join(5)
