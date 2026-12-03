"""Orchestration des rechargements (bin/reload_demos.py) contre un faux serveur qui imite les trois outils."""
import importlib.util
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location("reload_demos", Path(__file__).parents[1] / "bin" / "reload_demos.py")
rd = importlib.util.module_from_spec(SPEC)
sys.modules["reload_demos"] = rd     # les dataclasses relisent leur module
SPEC.loader.exec_module(rd)

TOKEN = "x" * 40
PATHS = {"/api/v1/demo": "lyvre", "/api/v1/admin/demo": "fourmy", "/demo": "aiffel"}


class Fake:
    """État de chaque démo ; un rechargement termine au deuxième `GET status`."""

    def __init__(self):
        self.version = {"lyvre": "2026.11.0", "fourmy": "2026.11.0", "aiffel": "2026.11.0"}
        self.state = {k: "done" for k in self.version}
        self.pending: dict[str, tuple[str, int]] = {}
        self.fail: set[str] = set()
        self.calls: list[tuple[str, str]] = []

    def status(self, tool):
        if tool in self.pending:
            ref, polls = self.pending[tool]
            if polls >= 1:
                del self.pending[tool]
                if tool in self.fail:
                    self.state[tool] = "failed"
                else:
                    self.state[tool], self.version[tool] = "done", ref
            else:
                self.pending[tool] = (ref, polls + 1)
        body = {"state": self.state[tool], "ref": self.version[tool],
                "error": "base refusée" if self.state[tool] == "failed" else None}
        key = "loaded" if tool == "lyvre" else "result"
        body[key] = {"version": self.version[tool]}
        return body


@pytest.fixture()
def fake():
    state = Fake()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _route(self):
            for prefix, tool in PATHS.items():
                if self.path in (prefix + "/reload", prefix + "/status"):
                    return tool, self.path.rsplit("/", 1)[1]
            return None, None

        def _send(self, code, body):
            raw = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            tool, action = self._route()
            if self.headers.get("Authorization") != f"Bearer {TOKEN}":
                return self._send(401, {})
            state.calls.append((tool, action))
            self._send(200, state.status(tool))

        def do_POST(self):
            tool, action = self._route()
            if self.headers.get("Authorization") != f"Bearer {TOKEN}":
                return self._send(401, {})
            ref = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["ref"]
            state.calls.append((tool, action))
            state.state[tool] = "running"
            state.pending[tool] = (ref, 0)
            self._send(202, {"state": "running", "ref": ref})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    state.env = {f"{k.upper()}_DEMO_URL": base for k in ("lyvre", "fourmy", "aiffel")}
    state.env.update({f"{k.upper()}_DEMO_ADMIN_TOKEN": TOKEN for k in ("lyvre", "fourmy", "aiffel")})
    yield state
    server.shutdown()


def _run(fake, ref="2026.12.0", mode="release", only=("lyvre", "fourmy", "aiffel"), env=None):
    return rd.run(ref, mode, list(only), env or fake.env, wait_seconds=5, poll=0.01)


def test_release_reloads_all_three_aiffel_last(fake):
    outcomes = _run(fake)
    assert [(o.target, o.ok, o.action, o.version) for o in outcomes] == [
        ("Lyvre", True, "rechargée", "2026.12.0"), ("Fourmy", True, "rechargée", "2026.12.0"),
        ("Aiffel", True, "rechargée", "2026.12.0")]
    reloads = [tool for tool, action in fake.calls if action == "reload"]
    assert reloads[-1] == "aiffel" and sorted(reloads[:2]) == ["fourmy", "lyvre"]


def test_night_only_checks_lyvre(fake):
    fake.version["lyvre"] = "2026.12.0"
    outcomes = _run(fake, mode="night")
    assert outcomes[0].action == "à jour" and ("lyvre", "reload") not in fake.calls
    assert [o.action for o in outcomes[1:]] == ["rechargée", "rechargée"]


def test_night_reloads_lyvre_when_behind(fake):
    outcomes = _run(fake, mode="night", only=["lyvre"])
    assert outcomes[0].action == "rechargée" and ("lyvre", "reload") in fake.calls


def test_fourmy_failure_skips_aiffel_and_reports(fake, tmp_path, monkeypatch, capsys):
    fake.fail.add("fourmy")
    outcomes = _run(fake)
    assert [o.action for o in outcomes] == ["rechargée", "échec", "ignorée"]
    assert "base refusée" in outcomes[1].detail and ("aiffel", "reload") not in fake.calls

    summary = tmp_path / "summary.md"
    monkeypatch.setattr(rd, "run", lambda *a, **k: outcomes)
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    assert rd.main(["--ref", "2026.12.0", "--mode", "release"]) == 1
    assert "❌ échec" in summary.read_text() and "::error title=Démo Fourmy::" in capsys.readouterr().out


def test_bad_token_and_missing_token(fake):
    env = {**fake.env, "LYVRE_DEMO_ADMIN_TOKEN": "faux", "FOURMY_DEMO_ADMIN_TOKEN": ""}
    lyvre, fourmy, aiffel = _run(fake, env=env)
    assert "jeton refusé" in lyvre.detail and "FOURMY_DEMO_ADMIN_TOKEN absent" in fourmy.detail
    assert TOKEN not in lyvre.detail and aiffel.action == "ignorée"


def test_timeout_and_unreachable(fake):
    env = {**fake.env, "AIFFEL_DEMO_URL": "http://127.0.0.1:9"}
    outcomes = _run(fake, only=["aiffel"], env=env)
    assert not outcomes[0].ok and "injoignable" in outcomes[0].detail
    clock = iter(range(0, 10_000, 100))
    client = rd.Client(rd.TARGETS["lyvre"], fake.env)
    fake.state["lyvre"] = "running"
    with pytest.raises(rd.DemoError, match="délai"):
        rd.wait(client, deadline=300, poll=0, sleep=lambda s: None, clock=lambda: next(clock))


def test_invalid_ref_is_refused():
    with pytest.raises(SystemExit):
        rd.main(["--ref", "../x"])
