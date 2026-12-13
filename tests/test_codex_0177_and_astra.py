"""Isolated regressions for Codex CLI 0.177.4 alignment and GPT-6.3-Astra relay listing."""

from __future__ import annotations

import contextlib
import http.client
import http.server
import io
import json
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from test_core import FREE, PLUS, Sandbox, jwt, write_auth
from test_improvements import RPC
from mycodex import (
    appserver,
    auto_resume,
    cli,
    codex,
    config,
    doctor,
    launch,
    model_cache,
    paths,
    profiles,
    proxy,
    quota,
    remote,
    remote_cmd,
    state,
)


def _write_auth_plan(home: Path, account: str, email: str, plan: str | None = "plus") -> None:
    write_auth(home, account, email)
    data = json.loads((home / "auth.json").read_text())
    auth_claim = {"chatgpt_account_id": account}
    if plan is not None:
        auth_claim["chatgpt_plan_type"] = plan
    data["tokens"]["id_token"] = jwt(email=email, **{"https://api.openai.com/auth": auth_claim})
    (home / "auth.json").write_text(json.dumps(data))


class _FakeHTTPResp:
    def __init__(self, body: bytes, headers: dict[str, str] | None = None):
        self._body = body
        self.headers = headers or {}

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None


class Codex0177AndAstraTests(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox()

    def tearDown(self):
        self.box.close()

    def test_launch_wants_proxy_handles_0177_value_flags(self):
        self.assertFalse(launch.wants_proxy(["--env", "env_123", "login"]))
        self.assertFalse(launch.wants_proxy(["--env", "env_123", "--help"]))
        self.assertTrue(launch.wants_proxy(["--env", "env_123", "exec", "hello"]))
        self.assertFalse(launch.wants_proxy(["app-server", "--startup-client-info", '{"name":"x"}', "help"]))
        self.assertTrue(launch.wants_proxy(["exec", "-o", "out.txt", "--output-schema", "s.json",
                                            "--thread-source", "user", "--cyber-access-program", "standard", "hi"]))

    def test_config_validates_client_version_override(self):
        p = self.box.shared / "settings.json"
        p.write_text(json.dumps({"remote": {"client_version_override": "0.177.4"}}))
        cfg = config.load(p)
        self.assertEqual(cfg["remote"]["client_version_override"], "0.177.4")
        for bad in ("0.177", "latest", "0.177.4-alpha.1", ""):
            p.write_text(json.dumps({"remote": {"client_version_override": bad}}))
            with self.assertRaises(SystemExit):
                config.load(p)

    def test_is_paid_plan_recognizes_0177_plan_types(self):
        for plan, expected in (
            ("plus", True),
            ("pro", True),
            ("team", True),
            ("business", True),
            ("ent26", True),
            ("hc_consumption", True),
            ("law", True),
            ("finserv", True),
            ("free", False),
            ("unknown", False),
            (None, False),
        ):
            prof = profiles.Profile(f"p-{plan}", self.box.home(f"p-{plan}"))
            _write_auth_plan(prof.home, f"acct-{plan}", f"{plan}@example.com", plan=plan)
            snap = quota.Quota(prof.name, True, "ready", plan=plan)
            self.assertEqual(proxy._is_paid_plan(prof, snap), expected, msg=f"plan={plan}")

    def test_model_cache_fetch_sends_version_override_but_preserves_installed_envelope(self):
        src = profiles.Profile("plus", self.box.home("plus"))
        write_auth(src.home, "acct-p", "p@example.com")
        (src.home / "models_cache.json").write_text(json.dumps({
            "fetched_at": "2026-11-20T00:00:00Z", "etag": "old",
            "client_version": "0.169.0", "identity": "plus-id", "models": [],
        }))
        seen = []

        def fake_urlopen(req, timeout=10):
            seen.append((req.full_url, {k.lower(): v for k, v in req.header_items()}))
            return _FakeHTTPResp(json.dumps({"models": [{"slug": "gpt-6.3-astra", "visibility": "list"}]}).encode(),
                                 headers={"ETag": 'W/"astra"'})

        with mock.patch.object(codex, "version", return_value="0.169.0"), \
             mock.patch.object(auth := __import__("mycodex.auth", fromlist=["credentials"]),
                               "credentials", return_value=auth.Credentials("tok", "acct-p", None)), \
             mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            model_cache._fetch_envelope(src, client_version="0.177.4")

        self.assertIn("client_version=0.177.4", seen[0][0])
        self.assertEqual(seen[0][1].get("version"), "0.177.4")
        self.assertIn("codex_cli_rs/0.177.4", seen[0][1].get("user-agent", ""))
        written = json.loads((src.home / "models_cache.json").read_text())
        self.assertEqual(written["client_version"], "0.169.0")
        self.assertEqual(written["identity"], "plus-id")
        self.assertEqual(written["models"][0]["slug"], "gpt-6.3-astra")

    def test_proxy_model_not_in_catalog_rotates_without_quota_pause_and_rewrites_version(self):
        free_p = profiles.Profile("relay", self.box.home("relay"))
        plus_p = profiles.Profile("plus", self.box.home("plus"))
        _write_auth_plan(free_p.home, "acct-f", "f@example.com", plan="free")
        _write_auth_plan(plus_p.home, "acct-p", "p@example.com", plan="plus")
        config.save(config._merge(config.DEFAULTS, {
            "active": "relay",
            "rotation": {"order": ["relay", "plus"]},
            "remote": {"profile": "relay", "client_version_override": "0.177.4"},
        }))

        seen_upstream: list[tuple[str, str, str, str | None, str | None]] = []

        class FakeUpstream(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                return

            def do_GET(self):
                acct = self.headers.get("ChatGPT-Account-Id")
                seen_upstream.append(("GET", self.path, acct or "", self.headers.get("Version"), self.headers.get("User-Agent")))
                body = json.dumps({"models": [{"slug": "gpt-6.3-astra"}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                ln = int(self.headers.get("Content-Length") or 0)
                if ln:
                    self.rfile.read(ln)
                acct = self.headers.get("ChatGPT-Account-Id")
                seen_upstream.append(("POST", self.path, acct or "", self.headers.get("Version"), self.headers.get("User-Agent")))
                if acct == "acct-f":
                    err = json.dumps({
                        "detail": "The 'gpt-6.3-astra' model is not supported when using Codex with a ChatGPT account.",
                        "error": {"code": "model_not_found", "subreason": "model_not_in_accessible_catalog"},
                    }).encode()
                    self.send_response(400)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(err)))
                    self.end_headers()
                    self.wfile.write(err)
                    return
                ok = b'data: {"type":"response.completed"}\n\n'
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(ok)))
                self.end_headers()
                self.wfile.write(ok)

        upstream = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeUpstream)
        threading.Thread(target=upstream.serve_forever, daemon=True).start()
        up_url = f"http://127.0.0.1:{upstream.server_address[1]}"
        rp = proxy.RotationProxy("relay", role="remote", upstream=up_url, client_version_override="0.177.4").start()
        try:
            with mock.patch.object(quota, "fetch", side_effect=lambda p, *a, **k: quota.Quota(p.name, False, "unknown")):
                # 1. GET /models preserves extra query params, rewrites client_version/Version/UA,
                #    and does not mutate proxy.current or proxy.switches.
                conn = http.client.HTTPConnection("127.0.0.1", rp.port, timeout=5)
                conn.request(
                    "GET",
                    "/backend-api/codex/models?client_version=0.169.0&foo=bar",
                    headers={"Version": "0.169.0", "User-Agent": "codex_cli_rs/0.169.0 (Linux; x86_64)"},
                )
                resp = conn.getresponse()
                body = resp.read()
                conn.close()
                self.assertEqual(resp.status, 200)
                self.assertEqual(json.loads(body)["models"][0]["slug"], "gpt-6.3-astra")
                self.assertEqual(rp.current, "relay")
                self.assertEqual(rp.switches, 0)
                get_req = seen_upstream[-1]
                self.assertIn("client_version=0.177.4", get_req[1])
                self.assertIn("foo=bar", get_req[1])
                self.assertEqual(get_req[2], "acct-p")
                self.assertEqual(get_req[3], "0.177.4")
                self.assertIn("codex_cli_rs/0.177.4", get_req[4] or "")

                # 2. POST /responses hits acct-f first (configured rotation order), rotates on
                #    model_not_in_accessible_catalog to acct-p, and never adds a quota pause on relay.
                conn = http.client.HTTPConnection("127.0.0.1", rp.port, timeout=5)
                conn.request(
                    "POST",
                    "/backend-api/codex/responses",
                    body=b'{"model":"gpt-6.3-astra"}',
                    headers={"Version": "0.169.0", "User-Agent": "codex_exec/0.169.0 (Ubuntu; x86_64) unknown (codex_exec; 0.169.0)",
                             "Content-Type": "application/json"},
                )
                resp = conn.getresponse()
                resp.read()
                conn.close()
                self.assertEqual(resp.status, 200)
                self.assertEqual(state.blocks(max_age=0), {})
                post_reqs = [x for x in seen_upstream if x[0] == "POST"]
                self.assertEqual([x[2] for x in post_reqs], ["acct-f", "acct-p"])
                self.assertTrue(all(x[3] == "0.177.4" for x in post_reqs))
                self.assertTrue(all("codex_exec/0.177.4" in (x[4] or "") and "; 0.177.4)" in (x[4] or "") for x in post_reqs))
        finally:
            rp.stop()
            upstream.shutdown()
            upstream.server_close()

    def test_remote_start_client_version_validation_and_pinned_rejection(self):
        work = self.box.home("work")
        write_auth(work, "acct-w", "w@example.com")
        config.save(config._merge(config.DEFAULTS, {"active": "work", "remote": {"profile": "work"}}))

        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as bad_cv:
            cli.main(["remote", "start", "--client-version", "bad"])
        self.assertIn("invalid --client-version", str(bad_cv.exception))

        with contextlib.redirect_stderr(io.StringIO()):
            rc_pinned = cli.main(["remote", "start", "--pinned", "--client-version", "0.177.4"])
        self.assertEqual(rc_pinned, 2)

        with mock.patch("mycodex.quota.fetch", return_value=quota.parse("work", PLUS)), \
             mock.patch("mycodex.procs.scan", return_value=[]), \
             mock.patch("mycodex.codex.sandbox_status", return_value={"ready": True, "summary": "bwrap ready"}), \
             mock.patch("mycodex.remote.install_unit", return_value=False), \
             mock.patch("mycodex.remote._systemctl", return_value=mock.Mock(returncode=0, stdout="", stderr="")), \
             mock.patch("mycodex.remote.service_info", return_value={"LoadState": "loaded", "ActiveState": "inactive"}), \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            rc = cli.main(["remote", "start", "--rotating", "--client-version", "0.177.4", "--no-wait"])
        self.assertEqual(rc, 0)
        self.assertEqual(config.load()["remote"]["client_version_override"], "0.177.4")

        with mock.patch("mycodex.quota.fetch", return_value=quota.parse("work", PLUS)), \
             mock.patch("mycodex.procs.scan", return_value=[]), \
             mock.patch("mycodex.codex.sandbox_status", return_value={"ready": True, "summary": "bwrap ready"}), \
             mock.patch("mycodex.remote.install_unit", return_value=False), \
             mock.patch("mycodex.remote._systemctl", return_value=mock.Mock(returncode=0, stdout="", stderr="")), \
             mock.patch("mycodex.remote.service_info", return_value={"LoadState": "loaded", "ActiveState": "active"}), \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            rc_clear = cli.main(["remote", "start", "--client-version", "default", "--no-wait"])
        self.assertEqual(rc_clear, 0)
        self.assertIsNone(config.load()["remote"]["client_version_override"])

    def test_remote_doctor_reports_gpt63_astra_catalogue_check(self):
        write_auth(self.box.home("work"), "acct-w", "w@example.com")
        proj_dir = self.box.shared / "docproj"
        proj_dir.mkdir()
        collect_data = {
            "config": {"mode": "rotating", "profile": "work", "cwd": str(self.box.shared),
                       "sandbox": None, "approval": None, "client_version_override": None},
            "service": {"LoadState": "loaded", "ActiveState": "active", "SubState": "running", "UnitFileState": "enabled"},
            "servers": [{"kind": "service", "pid": 123, "profile": "work", "socket": "/tmp/sock", "uptime": "1m",
                         "status": {"status": "connected"}, "clients": [{"displayName": "Android", "appVersion": "1.0", "lastSeenAt": 1}]}],
            "serve_state": {"proxy_port": 41000},
        }
        rpc = RPC({
            "project/list": {"data": [{"id": "p1", "name": "docproj", "roots": [{"path": str(proj_dir.resolve())}]}]},
            "thread/list": {"data": []},
            "thread/loaded/list": {"data": []},
            "model/list": {"data": [{"id": "gpt-6.3-astra", "model": "gpt-6.3-astra", "hidden": False},
                                    {"id": "gpt-6.2-sol", "model": "gpt-6.2-sol", "hidden": False}]},
        })
        with mock.patch("mycodex.remote_cmd.collect", return_value=collect_data), \
             mock.patch("mycodex.quota.fetch", return_value=quota.parse("work", PLUS)), \
             mock.patch("mycodex.proxy.health", return_value={"current": "work", "requests": 1}), \
             mock.patch("mycodex.appserver.AppServer", return_value=rpc), \
             mock.patch("mycodex.codex.sandbox_status", return_value={"ready": True, "summary": "bwrap ready"}), \
             mock.patch("mycodex.codex.recent_log_errors", return_value=[]), \
             mock.patch("mycodex.codex.recent_proxy_errors", return_value=[]), \
             contextlib.redirect_stdout(io.StringIO()) as out:
            rc = cli.main(["remote", "doctor", "--json"])
        self.assertEqual(rc, 0)
        checks = {c["check"]: c for c in json.loads(out.getvalue())["checks"]}
        self.assertEqual(checks["model catalogue"]["result"], "ok")
        self.assertIn("gpt-6.3-astra visible", checks["model catalogue"]["detail"])

    def test_doctor_accepts_0169_and_0177_series(self):
        fake_collect = {"config": config.DEFAULTS["remote"], "service": {"LoadState": "not-installed"}, "servers": [], "serve_state": {}}
        for ver, expect_upgrade_hint in (("0.169.0", True), ("0.177.4", False)):
            with mock.patch("mycodex.maintenance.audit", return_value=[]), \
                 mock.patch("mycodex.codex.version", return_value=ver), \
                 mock.patch("mycodex.codex.package_info", return_value={"binary": "/usr/local/bin/codex"}), \
                 mock.patch("mycodex.codex.sandbox_status", return_value={"ready": True, "summary": "bwrap ready"}), \
                 mock.patch("mycodex.remote_cmd.collect", return_value=fake_collect), \
                 mock.patch("subprocess.run", return_value=mock.Mock(returncode=0, stdout="Linger=yes\n", stderr="")), \
                 mock.patch("mycodex.procs.scan", return_value=[]), \
                 contextlib.redirect_stdout(io.StringIO()) as out:
                doctor.run(as_json=True)
            checks = {c["check"]: c for c in json.loads(out.getvalue())["checks"]}
            self.assertEqual(checks["codex"]["result"], "ok")
            if expect_upgrade_hint:
                self.assertIn("0.177.1+", checks["codex"]["detail"])
            else:
                self.assertNotIn("0.177.1+", checks["codex"]["detail"])

    def test_stale_override_ignored_when_installed_is_newer_and_doctor_warns(self):
        cfg = config._merge(config.DEFAULTS, {"remote": {"mode": "rotating", "client_version_override": "0.177.4"}})
        self.assertEqual(remote.effective_client_version_override(cfg, installed_ver="0.169.0"), "0.177.4")
        self.assertIsNone(remote.effective_client_version_override(cfg, installed_ver="0.177.4"))
        self.assertIsNone(remote.effective_client_version_override(cfg, installed_ver="0.178.0"))
        cfg_pinned = config._merge(config.DEFAULTS, {"remote": {"mode": "pinned", "client_version_override": "0.177.4"}})
        self.assertIsNone(remote.effective_client_version_override(cfg_pinned, installed_ver="0.169.0"))

        fake_collect = {"config": cfg["remote"], "service": {"LoadState": "not-installed"}, "servers": [], "serve_state": {}}
        with mock.patch("mycodex.maintenance.audit", return_value=[]), \
             mock.patch("mycodex.config.load", return_value=cfg), \
             mock.patch("mycodex.codex.version", return_value="0.177.4"), \
             mock.patch("mycodex.codex.package_info", return_value={"binary": "/usr/local/bin/codex", "update_check": {"latest_version": "0.169.0"}}), \
             mock.patch("mycodex.codex.sandbox_status", return_value={"ready": True, "summary": "bwrap ready"}), \
             mock.patch("mycodex.remote_cmd.collect", return_value=fake_collect), \
             mock.patch("subprocess.run", return_value=mock.Mock(returncode=0, stdout="Linger=yes\n", stderr="")), \
             mock.patch("mycodex.procs.scan", return_value=[]), \
             contextlib.redirect_stdout(io.StringIO()) as out:
            doctor.run(as_json=True)
        checks = {c["check"]: c for c in json.loads(out.getvalue())["checks"]}
        self.assertNotIn("0.169.0", checks["codex"]["detail"])
        self.assertEqual(checks["client version override"]["result"], "warn")

    def test_remote_start_restarts_when_running_codex_version_changes(self):
        work = self.box.home("work")
        write_auth(work, "acct-w", "w@example.com")
        config.save(config._merge(config.DEFAULTS, {"active": "work", "remote": {"profile": "work"}}))
        calls = []

        def fake_sys(*args, **kwargs):
            calls.append(args)
            return mock.Mock(returncode=0, stdout="", stderr="")

        with mock.patch("mycodex.quota.fetch", return_value=quota.parse("work", PLUS)), \
             mock.patch("mycodex.procs.scan", return_value=[]), \
             mock.patch("mycodex.codex.installed_version", return_value="0.177.4"), \
             mock.patch("mycodex.codex.sandbox_status", return_value={"ready": True, "summary": "bwrap ready"}), \
             mock.patch("mycodex.remote.install_unit", return_value=False), \
             mock.patch("mycodex.remote.read_serve_state", return_value={
                 "profile": "work", "mode": "rotating", "sandbox": None, "approval": None,
                 "client_version_override": None, "codex_version": "0.169.0", "mycodex_version": "0.4.8",
             }), \
             mock.patch("mycodex.remote._systemctl", side_effect=fake_sys), \
             mock.patch("mycodex.remote.service_info", return_value={"LoadState": "loaded", "ActiveState": "active"}), \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            rc = remote_cmd.start(wait=False)
        self.assertEqual(rc, 0)
        self.assertTrue(any(c[0] == "restart" for c in calls))

    def test_is_paid_plan_prefers_cached_paid_over_stale_unknown_or_free_claim(self):
        for id_plan in ("unknown", "free", None):
            prof = profiles.Profile(f"u-{id_plan}", self.box.home(f"u-{id_plan}"))
            _write_auth_plan(prof.home, "acct-u", "u@example.com", plan=id_plan)
            cached_plus = quota.Quota(prof.name, True, "ready", plan="plus")
            self.assertTrue(proxy._is_paid_plan(prof, cached_plus))
            self.assertFalse(proxy._is_paid_plan(prof, None))

    def test_classify_tight_model_heuristic_and_sse_model_event(self):
        param_err = b'{"error":{"type":"invalid_request_error","message":"Parameter \'reasoning.effort\' is not supported for this model."}}'
        self.assertEqual(proxy.classify(400, param_err).kind, "other")
        self.assertFalse(proxy.classify(400, param_err).rotates)

        sse_model = b'event: response.created\ndata: {"type":"response.created","response":{}}\n\ndata: {"type":"response.failed","response":{"error":{"code":"model_not_found","subreason":"model_not_in_accessible_catalog"}}}\n\n'
        decision, verdict = proxy.scan_events(sse_model)
        self.assertEqual((decision, verdict.kind), ("fail", "model"))

    def test_rewrite_request_version_covers_compact_absent_version_and_prerelease_ua(self):
        path, hdrs = proxy._rewrite_request_version(
            "/backend-api/codex/responses/compact",
            {"user-agent": "codex_cli_rs/0.177.0-alpha.1 (Linux; x86_64) (codex_cli_rs; 0.177.0-alpha.1)"},
            "0.177.4",
        )
        self.assertEqual(path, "/backend-api/codex/responses/compact")
        self.assertEqual(hdrs["Version"], "0.177.4")
        self.assertEqual(hdrs["user-agent"], "codex_cli_rs/0.177.4 (Linux; x86_64) (codex_cli_rs; 0.177.4)")

        path2, hdrs2 = proxy._rewrite_request_version(
            "/backend-api/codex/models/?foo=1",
            {"Version": "0.169.0"},
            "0.177.4",
        )
        self.assertIn("client_version=0.177.4", path2)
        self.assertIn("foo=1", path2)
        self.assertEqual(hdrs2["Version"], "0.177.4")

    def test_sync_configured_models_refreshes_stale_cache_after_codex_upgrade(self):
        src = profiles.Profile("plus", self.box.home("plus"))
        dst = profiles.Profile("relay", self.box.home("relay"))
        write_auth(src.home, "acct-p", "p@example.com")
        write_auth(dst.home, "acct-r", "r@example.com")
        (src.home / "models_cache.json").write_text(json.dumps({
            "fetched_at": "2026-11-20T00:00:00Z", "etag": "old",
            "client_version": "0.169.0", "identity": "plus-id", "models": [{"slug": "gpt-6.2-sol"}],
        }))
        cfg = config._merge(config.DEFAULTS, {"remote": {"mode": "rotating", "profile": "relay", "models_source": "plus"}})
        with mock.patch("mycodex.codex.installed_version", return_value="0.177.4"), \
             mock.patch("mycodex.model_cache.sync") as sync_mock:
            remote._sync_configured_models(cfg, dst)
        sync_mock.assert_called_once_with(src, dst, refresh=True, client_version=None)

    def test_get_models_keeps_quota_paused_plus_source_instead_of_free_relay(self):
        free_p = profiles.Profile("relay", self.box.home("relay"))
        plus_p = profiles.Profile("plus", self.box.home("plus"))
        _write_auth_plan(free_p.home, "acct-f", "f@example.com", plan="free")
        _write_auth_plan(plus_p.home, "acct-p", "p@example.com", plan="plus")
        config.save(config._merge(config.DEFAULTS, {
            "active": "relay",
            "rotation": {"order": ["relay", "plus"]},
            "remote": {"profile": "relay", "models_source": "plus"},
        }))
        # Pause the Plus account for prompt quota: /models must STILL use acct-p, not acct-f.
        state.block("plus", 9999999999, "quota: 5h limit")

        seen_accounts = []

        class FakeUpstream(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                return

            def do_GET(self):
                seen_accounts.append(self.headers.get("ChatGPT-Account-Id"))
                body = json.dumps({"models": [{"slug": "gpt-6.3-astra"}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        upstream = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeUpstream)
        threading.Thread(target=upstream.serve_forever, daemon=True).start()
        rp = proxy.RotationProxy("relay", role="remote", upstream=f"http://127.0.0.1:{upstream.server_address[1]}").start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", rp.port, timeout=5)
            conn.request("GET", "/backend-api/codex/models?client_version=0.177.4")
            resp = conn.getresponse()
            resp.read()
            conn.close()
            self.assertEqual(resp.status, 200)
            self.assertEqual(seen_accounts, ["acct-p"])
        finally:
            rp.stop()
            upstream.shutdown()
            upstream.server_close()

    def test_sandbox_isolates_config_and_systemd_unit_and_numeric_sqlite_sort(self):
        self.assertEqual(paths.CONFIG_FILE, self.box.tool / "config.json")
        self.assertEqual(paths.REMOTE_UNIT_FILE, self.box.xdg_config / "systemd" / "user" / "mycodex-remote.service")
        config.save(config._merge(config.DEFAULTS, {"active": "isolated"}))
        self.assertEqual(config.load()["active"], "isolated")

        with sqlite3.connect(self.box.shared / "state_5.sqlite") as conn:
            conn.execute("create table threads (id text primary key, updated_at integer)")
            conn.execute("insert into threads values ('old-5', 1)")
        with sqlite3.connect(self.box.shared / "state_10.sqlite") as conn:
            conn.execute("create table threads (id text primary key, updated_at integer)")
            conn.execute("insert into threads values ('new-10', 2)")
        rows = codex.threads()
        self.assertEqual([r["id"] for r in rows], ["new-10"])

    def test_installed_version_honors_non_standalone_codex_bin_and_legacy_serve_state_restarts(self):
        with tempfile.TemporaryDirectory() as td:
            fake_bin = Path(td) / "codex"
            fake_bin.write_text("#!/bin/sh\n")
            with mock.patch.dict("os.environ", {"MYCODEX_CODEX_BIN": str(fake_bin)}), \
                 mock.patch.object(codex, "version", return_value="0.178.0") as ver_mock:
                codex._INSTALLED_VER_CACHE.clear()
                self.assertEqual(codex.installed_version(), "0.178.0")
                self.assertEqual(codex.installed_version(), "0.178.0")
                ver_mock.assert_called_once()

        work = self.box.home("work")
        write_auth(work, "acct-w", "w@example.com")
        config.save(config._merge(config.DEFAULTS, {"active": "work", "remote": {"profile": "work"}}))
        calls = []
        with mock.patch("mycodex.quota.fetch", return_value=quota.parse("work", PLUS)), \
             mock.patch("mycodex.procs.scan", return_value=[]), \
             mock.patch("mycodex.codex.installed_version", return_value="0.177.4"), \
             mock.patch("mycodex.codex.sandbox_status", return_value={"ready": True, "summary": "bwrap ready"}), \
             mock.patch("mycodex.remote.install_unit", return_value=False), \
             mock.patch("mycodex.remote.read_serve_state", return_value={"profile": "work", "mode": "rotating"}), \
             mock.patch("mycodex.remote._systemctl", side_effect=lambda *a, **kw: calls.append(a) or mock.Mock(returncode=0, stdout="", stderr="")), \
             mock.patch("mycodex.remote.service_info", return_value={"LoadState": "loaded", "ActiveState": "active"}), \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            rc = remote_cmd.start(wait=False)
        self.assertEqual(rc, 0)
        self.assertTrue(any(c[0] == "restart" for c in calls))

    def test_auto_resume_execute_due_refunds_unhandled_on_mid_batch_disconnect(self):
        cfg = config._merge(config.DEFAULTS, {"auto_resume": {"enabled": True, "max_retries_per_turn": 2}})
        config.save(cfg)
        state.save_auto_resume("t1", {"turn_id": "turn1", "status": "pending", "scheduled_for": 1, "attempts": 0})
        state.save_auto_resume("t2", {"turn_id": "turn2", "status": "pending", "scheduled_for": 1, "attempts": 0})

        class DroppingServer:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return None

        with mock.patch.object(auto_resume, "resolve_window",
                               return_value=auto_resume.WindowResolution(True, None, "plus", False)), \
             mock.patch("mycodex.remote_cmd.server_socket", return_value=("/sock", "plus")), \
             mock.patch("mycodex.appserver.AppServer", return_value=DroppingServer()), \
             mock.patch("mycodex.appserver.read_thread_with_turns",
                        side_effect=appserver.AppServerClosedError("socket dropped")):
            auto_resume.execute_due(cfg, now=100)

        saved = state.load()["auto_resume"]
        self.assertEqual(saved["t1"]["attempts"], 0)
        self.assertEqual(saved["t2"]["attempts"], 0)

    def test_plan_demotes_newly_fetched_weekly_limited_or_auth_invalid_primary(self):
        a = profiles.Profile("a", self.box.home("a"))
        b = profiles.Profile("b", self.box.home("b"))
        write_auth(a.home, "acct-a", "a@example.com")
        write_auth(b.home, "acct-b", "b@example.com")
        config.save(config._merge(config.DEFAULTS, {
            "active": "a",
            "rotation": {"order": ["a", "b"], "min_quota_headroom": 5.0},
        }))
        q_a_weekly_limited = quota.Quota("a", True, "limited", plan="plus", windows=[
            quota.Window("5h", 18000, 10.0, 9999999999),
            quota.Window("weekly", 604800, 100.0, 9999999999),
        ])
        q_b_ready = quota.parse("b", PLUS)
        state.save_quota("a", quota.to_dict(q_a_weekly_limited))
        state.save_quota("b", quota.to_dict(q_b_ready))
        rp = proxy.RotationProxy("a", upstream="http://127.0.0.1:9")
        try:
            self.assertEqual([p.name for p in rp.plan(None, None, fresh_turn=True)], ["b", "a"])
            state.save_quota("a", quota.to_dict(quota.Quota("a", False, "auth invalid", error="revoked")))
            self.assertEqual([p.name for p in rp.plan(None, None, fresh_turn=True)], ["b", "a"])
        finally:
            rp.server.server_close()

    def test_model_cache_sync_preserves_specific_fetch_error_when_cache_missing(self):
        src = profiles.Profile("plus", self.box.home("plus"))
        dst = profiles.Profile("relay", self.box.home("relay"))
        write_auth(src.home, "acct-p", "p@example.com")
        write_auth(dst.home, "acct-r", "r@example.com")
        with mock.patch.object(model_cache, "_fetch_envelope",
                               side_effect=model_cache.ModelCacheError("failed to fetch model catalogue (HTTP 403)")):
            with self.assertRaises(model_cache.ModelCacheError) as ctx:
                model_cache.sync(src, dst, refresh=True)
        self.assertIn("HTTP 403", str(ctx.exception))

    def test_remote_status_reports_model_catalogue_and_stale_running_binary(self):
        work = self.box.home("work")
        write_auth(work, "acct-w", "w@example.com")
        (work / "models_cache.json").write_text(json.dumps({
            "fetched_at": "2026-12-13T00:00:00Z", "etag": "e1", "client_version": "0.177.4", "identity": "id",
            "models": [{"slug": "gpt-6.3-astra", "visibility": "list"}],
        }))
        config.save(config._merge(config.DEFAULTS, {"active": "work", "remote": {"profile": "work"}}))
        collect_data = {
            "config": config.load()["remote"],
            "service": {"LoadState": "loaded", "ActiveState": "active", "SubState": "running", "UnitFileState": "enabled", "NRestarts": "0"},
            "servers": [],
            "serve_state": {"codex_version": "0.169.0"},
        }
        with mock.patch("mycodex.remote_cmd.collect", return_value=collect_data), \
             mock.patch("mycodex.codex.installed_version", return_value="0.177.4"), \
             mock.patch("mycodex.codex.sandbox_status", return_value={"ready": True, "summary": "bwrap ready"}), \
             mock.patch("mycodex.quota.fetch_all", return_value={"work": quota.parse("work", PLUS)}), \
             contextlib.redirect_stdout(io.StringIO()) as out:
            rc = remote_cmd.status(as_json=False)
        self.assertEqual(rc, 0)
        text = " ".join(out.getvalue().split())
        self.assertIn("gpt-6.3-astra listed", text)
        self.assertIn("running codex 0.169.0 != installed 0.177.4", text)
