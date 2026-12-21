"""Local web UI for llm_osint. Standard library only.

    llm-osint-web              # http://127.0.0.1:8765
    python -m llm_osint.web --port 9000 --no-browser

The server listens on 127.0.0.1 only. It runs one research job at a time and
streams its progress to the page with server-sent events.
"""

from importlib import resources
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import List, Optional
from urllib.parse import parse_qs, urlparse
import argparse
import itertools
import json
import os
import re
import threading
import time
import traceback
import webbrowser

from llm_osint import cache_utils, cli, console, facts, link_scraping, passages
from llm_osint.console import RunStopped, ui

DEFAULT_PORT = 8765
MAX_BODY = 64 * 1024
KEEPALIVE_SECONDS = 15

# Limits for one job from the web form, so a typo cannot start thousands of agents.
LIMITS = dict(topics=(1, 30), rounds=(1, 5), workers=(1, 10), max_iterations=(5, 60))


class Job:
    """One research run. Collects the console events for the page."""

    _ids = itertools.count(1)

    def __init__(self, name: str, anchor: str, options: dict):
        self.id = str(next(self._ids))
        self.name = name
        self.anchor = anchor
        self.subject = cli.subject_name(name, anchor)
        self.options = options
        self.status = "running"
        self.events: List[dict] = []
        self.counts = {}
        self.started = time.time()
        self._cond = threading.Condition()

    def add(self, event: dict) -> None:
        with self._cond:
            if event["kind"] == "counts":
                self.counts = event["counts"]
            self.events.append(event)
            self._cond.notify_all()

    def finish(self, status: str, message: str = "") -> None:
        with self._cond:
            self.status = status
            self.events.append(dict(kind="end", status=status, text=message, time=round(time.time() - self.started, 1)))
            self._cond.notify_all()

    def wait(self, index: int, timeout: float) -> List[dict]:
        """Events from `index` on. Waits up to `timeout` seconds for a new one."""
        with self._cond:
            if index >= len(self.events) and self.status == "running":
                self._cond.wait(timeout)
            return self.events[index:]

    def summary(self) -> dict:
        return dict(
            id=self.id,
            name=self.name,
            anchor=self.anchor,
            subject=facts._norm(self.subject),
            status=self.status,
            counts=self.counts,
            options=self.options,
            started=self.started,
        )


class App:
    def __init__(self, out_dir: str):
        self.out_dir = out_dir
        self.jobs = {}
        self.current: Optional[Job] = None
        self.lock = threading.Lock()

    # Jobs

    def start_job(self, data: dict) -> Job:
        name = " ".join(str(data.get("name", "")).split())
        if not name:
            raise ValueError("Enter a name.")
        anchor = " ".join(str(data.get("anchor", "")).split())
        options = {}
        for key, (low, high) in LIMITS.items():
            value = int(data.get(key, getattr(cli.build_parser().parse_args(["x"]), key)))
            if not low <= value <= high:
                raise ValueError(f"{key.replace('_', ' ')} must be from {low} to {high}.")
            options[key] = value
        options["refresh"] = bool(data.get("refresh"))
        problems = cli.missing_settings()
        if problems:
            raise ValueError(" ".join(problems))
        with self.lock:
            if self.current is not None and self.current.status == "running":
                raise RuntimeError("A run is still active. Wait for it to end, or stop it.")
            job = Job(name, anchor, options)
            self.jobs[job.id] = job
            self.current = job
        threading.Thread(target=self._run_job, args=(job,), daemon=True).start()
        return job

    def _run_job(self, job: Job) -> None:
        argv = [job.name, "--anchor", job.anchor, "--yes", "--no-chat", "--out", self.out_dir]
        for key in LIMITS:
            argv += [f"--{key.replace('_', '-')}", str(job.options[key])]
        if job.options["refresh"]:
            argv.append("--refresh")
        ui.listeners.append(job.add)
        try:
            code = cli.run(cli.build_parser().parse_args(argv))
            job.finish("done" if code == 0 else "failed", "" if code == 0 else "The run did not start.")
        except RunStopped:
            job.finish("stopped", "Stopped. This run saved no new facts.")
        except Exception as e:
            traceback.print_exc()
            job.finish("failed", f"{type(e).__name__}: {e}")
        finally:
            ui.listeners.remove(job.add)

    def stop_job(self, job_id: str) -> None:
        job = self.jobs.get(job_id)
        if job is None or job.status != "running":
            raise LookupError("This run is not active.")
        ui.cancelled.set()

    # Data

    def state(self) -> dict:
        provider = (os.environ.get("LLM_OSINT_SEARCH_PROVIDER") or "serper").lower()
        return dict(
            subjects=facts.list_subjects(),
            job=self.current.summary() if self.current else None,
            problems=cli.missing_settings(),
            search=provider,
            fetchers=link_scraping.fetchers(),
            limits={k: list(v) for k, v in LIMITS.items()},
        )

    def _subject(self, subject: str) -> dict:
        for s in facts.list_subjects():
            if s["subject"] == facts._norm(subject):
                return s
        raise LookupError("No stored facts for this subject.")

    def _claims(self, info: dict):
        fact_list = facts.load_facts(info["subject"])
        return fact_list, facts.verify_facts(fact_list, subject=info["name"], anchor=info["anchor"])

    def report(self, subject: str) -> dict:
        info = self._subject(subject)
        fact_list, claims = self._claims(info)
        links = sorted({f.value for f in fact_list if f.field == facts.LINK_FIELD})
        return dict(
            **info,
            passages=passages.count(info["subject"]),
            claims=[
                dict(
                    field=c.field,
                    value=c.value,
                    status=c.status,
                    note=c.note,
                    sources=c.sources,
                    domains=c.domains,
                )
                for c in sorted(claims, key=lambda c: (c.field, -len(c.domains), c.value.casefold()))
            ],
            links=links[:200],
        )

    def ask(self, data: dict) -> dict:
        question = str(data.get("question", "")).strip()
        if not question:
            raise ValueError("Enter a question.")
        info = self._subject(str(data.get("subject", "")))
        n_passages = max(0, min(int(data.get("passages", 12)), 40))
        _, claims = self._claims(info)
        report = facts.format_report(claims, cli.subject_name(info["name"], info["anchor"]))
        text, found = cli.answer_with_passages(info["subject"], report, question, n_passages)
        return dict(
            answer=text,
            passages=[dict(url=p.url, text=p.text, score=round(score, 3)) for score, p in found],
        )


def _page() -> bytes:
    return resources.files("llm_osint").joinpath("web_ui.html").read_bytes()


class Handler(BaseHTTPRequestHandler):
    app: App = None
    server_version = "llm-osint"

    def log_message(self, fmt, *args):
        if ui.level >= console.VERBOSE:
            super().log_message(fmt, *args)

    # Helpers

    def _host_ok(self) -> bool:
        """Accept only requests for this local server (blocks DNS rebinding)."""
        port = self.server.server_address[1]
        host = self.headers.get("Host", "")
        if host not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            return False
        origin = self.headers.get("Origin")
        return origin is None or origin in (f"http://127.0.0.1:{port}", f"http://localhost:{port}")

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if content_type.startswith("text/html"):
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
                "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
            )
        self.end_headers()
        self.wfile.write(body)

    def _json(self, data, status: int = 200) -> None:
        self._send(status, json.dumps(data).encode("utf-8"), "application/json; charset=utf-8")

    def _error(self, status: int, message: str) -> None:
        self._json(dict(error=message), status)

    def _body(self) -> dict:
        if not self.headers.get("Content-Type", "").startswith("application/json"):
            raise ValueError("Send JSON.")
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            raise ValueError("The request is too large.")
        data = json.loads(self.rfile.read(length) or b"{}")
        if not isinstance(data, dict):
            raise ValueError("Send a JSON object.")
        return data

    def _handle(self, func) -> None:
        try:
            func()
        except (ValueError, TypeError, json.JSONDecodeError) as e:
            self._error(HTTPStatus.BAD_REQUEST, str(e))
        except LookupError as e:
            self._error(HTTPStatus.NOT_FOUND, str(e))
        except RuntimeError as e:
            self._error(HTTPStatus.CONFLICT, str(e))
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            traceback.print_exc()
            self._error(HTTPStatus.INTERNAL_SERVER_ERROR, f"{type(e).__name__}: {e}")

    # Routes

    def do_GET(self):
        if not self._host_ok():
            return self._error(HTTPStatus.FORBIDDEN, "Open the UI at http://127.0.0.1.")
        url = urlparse(self.path)
        query = parse_qs(url.query)
        if url.path == "/":
            return self._send(200, _page(), "text/html; charset=utf-8")
        if url.path == "/api/state":
            return self._handle(lambda: self._json(self.app.state()))
        if url.path == "/api/report":
            return self._handle(lambda: self._json(self.app.report(query.get("subject", [""])[0])))
        match = re.fullmatch(r"/api/jobs/(\d+)/events", url.path)
        if match:
            return self._handle(lambda: self._events(match.group(1), int(query.get("from", ["0"])[0])))
        self._error(HTTPStatus.NOT_FOUND, "Not found.")

    def do_POST(self):
        if not self._host_ok():
            return self._error(HTTPStatus.FORBIDDEN, "Open the UI at http://127.0.0.1.")
        url = urlparse(self.path)
        if url.path == "/api/jobs":
            return self._handle(lambda: self._json(self.app.start_job(self._body()).summary(), 201))
        if url.path == "/api/ask":
            return self._handle(lambda: self._json(self.app.ask(self._body())))
        match = re.fullmatch(r"/api/jobs/(\d+)/stop", url.path)
        if match:
            return self._handle(lambda: (self._body(), self.app.stop_job(match.group(1)), self._json(dict(ok=True))))
        self._error(HTTPStatus.NOT_FOUND, "Not found.")

    def _events(self, job_id: str, index: int) -> None:
        job = self.app.jobs.get(job_id)
        if job is None:
            raise LookupError("Unknown run.")
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        while True:
            events = job.wait(index, KEEPALIVE_SECONDS)
            if not events:
                if job.status != "running":
                    return
                self.wfile.write(b": keepalive\n\n")
                self.wfile.flush()
                continue
            for event in events:
                index += 1
                self.wfile.write(f"id: {index}\ndata: {json.dumps(event)}\n\n".encode("utf-8"))
            self.wfile.flush()
            if events[-1]["kind"] == "end":
                return


def serve(port: int = DEFAULT_PORT, out_dir: str = "reports", open_browser: bool = True) -> None:
    os.makedirs(out_dir, exist_ok=True)
    Handler.app = App(out_dir)
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    ui.title("llm-osint web UI")
    ui.info(f"Open {ui.style(url, 'cyan')}")
    ui.detail(f"Reports go to {os.path.abspath(out_dir)}. Cache: {cache_utils.db_path()}")
    ui.detail("Push Ctrl+C to stop the server.")
    if open_browser:
        threading.Timer(0.5, webbrowser.open, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        ui.cancelled.set()
        ui._print()
        ui.ok("Server stopped.")
    finally:
        server.server_close()


def main(argv=None):
    parser = argparse.ArgumentParser(prog="llm-osint-web", description="Start the local llm_osint web UI.")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"port on 127.0.0.1 (default: {DEFAULT_PORT})")
    parser.add_argument("--out", default="reports", metavar="DIR", help="folder for report files (default: reports)")
    parser.add_argument("--no-browser", action="store_true", help="do not open the browser")
    parser.add_argument("-q", "--quiet", action="store_true", help="do not print each search and page in the terminal")
    args = parser.parse_args(argv)
    ui.level = console.QUIET if args.quiet else console.NORMAL
    serve(args.port, args.out, not args.no_browser)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
