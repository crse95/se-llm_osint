import http.client
import json
import threading
from http.server import ThreadingHTTPServer

import pytest

from llm_osint import cache_utils, cli, web
from llm_osint.console import ui


@pytest.fixture
def server(monkeypatch, tmp_path):
    monkeypatch.setitem(cache_utils.cache_options, "cache_dir", str(tmp_path))
    monkeypatch.setattr(cli, "missing_settings", lambda: [])
    web.Handler.app = web.App(str(tmp_path / "reports"))
    srv = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def _req(port, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    hdrs = {"Host": f"127.0.0.1:{port}", **(headers or {})}
    data = None
    if body is not None:
        data = json.dumps(body)
        hdrs.setdefault("Content-Type", "application/json")
    conn.request(method, path, body=data, headers=hdrs)
    resp = conn.getresponse()
    return resp.status, resp.read().decode("utf-8")


def test_page_and_state(server):
    status, page = _req(server, "GET", "/")
    assert status == 200 and "<title>llm-osint</title>" in page
    status, body = _req(server, "GET", "/api/state")
    assert status == 200 and json.loads(body)["subjects"] == []


def test_rejects_other_hosts_and_origins(server):
    assert _req(server, "GET", "/api/state", headers={"Host": "evil.example"})[0] == 403
    assert _req(server, "POST", "/api/jobs", {"name": "x"}, {"Origin": "http://evil.example"})[0] == 403


def test_post_needs_json_and_valid_limits(server):
    assert _req(server, "POST", "/api/jobs", {"name": "x"}, {"Content-Type": "text/plain"})[0] == 400
    status, body = _req(server, "POST", "/api/jobs", {"name": "Jane", "topics": 500})
    assert status == 400 and "topics" in json.loads(body)["error"]
    assert _req(server, "POST", "/api/jobs", {"name": "  "})[0] == 400


def test_job_streams_events_until_end(server, monkeypatch):
    seen = {}

    def fake_run(args):
        seen["argv"] = (args.name, args.topics, args.yes, args.no_chat)
        ui.step("Plan")
        ui.count("pages")
        return 0

    monkeypatch.setattr(cli, "run", fake_run)
    status, body = _req(server, "POST", "/api/jobs", {"name": "Jane Doe", "topics": 2, "rounds": 1})
    assert status == 201
    job_id = json.loads(body)["id"]
    status, stream = _req(server, "GET", f"/api/jobs/{job_id}/events")
    events = [json.loads(line[6:]) for line in stream.splitlines() if line.startswith("data: ")]
    assert [e["kind"] for e in events] == ["step", "counts", "end"]
    assert events[-1]["status"] == "done"
    assert seen["argv"] == ("Jane Doe", 2, True, True)

