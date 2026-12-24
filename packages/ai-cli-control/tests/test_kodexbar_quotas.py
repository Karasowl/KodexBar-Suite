from __future__ import annotations

import contextlib
from datetime import datetime, timezone
import importlib.machinery
import importlib.util
import io
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.request import ProxyHandler
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import sqlite3
import struct
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "kodexbar-quotas"
FIXTURES = ROOT / "tests" / "fixtures"
loader = importlib.machinery.SourceFileLoader("kodexbar_quotas", str(ENGINE))
spec = importlib.util.spec_from_loader(loader.name, loader)
quotas = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(quotas)

# Synthetic secrets used only in hermetic tests. Must never appear in engine output.
TEST_CODEX_TOKEN = "test-codex-access-token-SECRET-do-not-leak"
TEST_GROK_KEY = "test-grok-key-SECRET-do-not-leak"
TEST_CURSOR_TOKEN = "test-cursor-token-SECRET-do-not-leak"
TEST_HERMES_TOKEN = "test-hermes-token-SECRET-do-not-leak"
TEST_DEVIN_KEY = "test-devin-windsurf-key-SECRET-do-not-leak"


def _encode_varint(value: int) -> bytes:
    parts: list[int] = []
    while True:
        bits = value & 0x7F
        value >>= 7
        parts.append(bits | (0x80 if value else 0))
        if not value:
            break
    return bytes(parts)


def _protobuf_key(field: int, wire_type: int) -> bytes:
    return _encode_varint((field << 3) | wire_type)


def encode_wire_fixture(rows: list[dict]) -> bytes:
    body = b""
    for row in rows:
        wire = row["wire"]
        body += _protobuf_key(row["field"], wire)
        if wire == 0:
            body += _encode_varint(row["value"])
        elif wire in (1, 5):
            body += struct.pack("<d" if wire == 1 else "<f", row["value"])
        elif wire == 2:
            value = (encode_wire_fixture(row["message"]) if "message" in row
                     else row.get("text", "").encode("utf-8"))
            body += _encode_varint(len(value)) + value
    return body


def build_grok_surface_entry(surface_id: int, used_percent: float | None = None) -> bytes:
    """One repeated field-7 surface: id (field 1 varint) + optional percent (field 2 fixed32)."""
    body = _protobuf_key(1, 0) + _encode_varint(surface_id)
    if used_percent is not None:
        body += _protobuf_key(2, 5) + struct.pack("<f", used_percent)
    return body


def build_minimal_grok_billing_message(
    used_percent: float,
    reset_unix: int,
    surfaces: list[tuple[int, float]] | None = None,
) -> bytes:
    """Protobuf body with percent at path [1,1] and timestamp at preferred [1,5,1]."""
    # field 1 fixed32 percent (path ends with field 1 — normative candidate)
    percent_field = _protobuf_key(1, 5) + struct.pack("<f", used_percent)
    # field 5 / field 1 varint timestamp → path [1, 5, 1]
    ts_inner = _protobuf_key(1, 0) + _encode_varint(reset_unix)
    field5 = _protobuf_key(5, 2) + _encode_varint(len(ts_inner)) + ts_inner
    nested = percent_field + field5
    for surface_id, surface_percent in surfaces or []:
        surface = build_grok_surface_entry(surface_id, surface_percent)
        nested += _protobuf_key(7, 2) + _encode_varint(len(surface)) + surface
    return _protobuf_key(1, 2) + _encode_varint(len(nested)) + nested


def build_minimal_grok_billing_frame(
    used_percent: float,
    reset_unix: int,
    surfaces: list[tuple[int, float]] | None = None,
) -> bytes:
    """Build a gRPC-web data frame with normative percent and timestamp paths."""
    message = build_minimal_grok_billing_message(used_percent, reset_unix, surfaces=surfaces)
    return b"\x00" + len(message).to_bytes(4, "big") + message


def build_grpc_web_trailer_frame(status: int, message: str = "") -> bytes:
    """gRPC-web trailer frame (flag 0x80) with grpc-status and optional grpc-message."""
    lines = [f"grpc-status: {status}\r\n"]
    if message:
        lines.append(f"grpc-message: {message}\r\n")
    payload = "".join(lines).encode("utf-8")
    return b"\x80" + len(payload).to_bytes(4, "big") + payload


def build_cursor_plan_usage_message(
    total_percent: float,
    auto_percent: float | None = None,
    api_percent: float | None = None,
) -> bytes:
    """GetCurrentPeriodUsageResponse.PlanUsage: doubles at fields 12/13/14."""
    body = b""
    if auto_percent is not None:
        body += _protobuf_key(12, 1) + struct.pack("<d", auto_percent)
    if api_percent is not None:
        body += _protobuf_key(13, 1) + struct.pack("<d", api_percent)
    body += _protobuf_key(14, 1) + struct.pack("<d", total_percent)
    return body


def build_cursor_period_usage_message(
    start_ms: int,
    end_ms: int,
    total_percent: float,
    auto_percent: float | None = None,
    api_percent: float | None = None,
    *,
    included_display: str | None = None,
    total_display: str | None = None,
    api_display: str | None = None,
) -> bytes:
    """GetCurrentPeriodUsageResponse: cycle ms at fields 1/2, plan usage at field 3."""
    body = _protobuf_key(1, 0) + _encode_varint(start_ms)
    body += _protobuf_key(2, 0) + _encode_varint(end_ms)
    plan_usage = build_cursor_plan_usage_message(total_percent, auto_percent, api_percent)
    body += _protobuf_key(3, 2) + _encode_varint(len(plan_usage)) + plan_usage
    for field, text in (
        (7, included_display),
        (11, total_display),
        (12, api_display),
    ):
        if not text:
            continue
        encoded = text.encode("utf-8")
        body += _protobuf_key(field, 2) + _encode_varint(len(encoded)) + encoded
    return body


def build_cursor_period_usage_frame(
    start_ms: int,
    end_ms: int,
    total_percent: float,
    auto_percent: float | None = None,
    api_percent: float | None = None,
    *,
    included_display: str | None = None,
    total_display: str | None = None,
    api_display: str | None = None,
) -> bytes:
    """gRPC-web data frame for GetCurrentPeriodUsageResponse."""
    message = build_cursor_period_usage_message(
        start_ms,
        end_ms,
        total_percent,
        auto_percent,
        api_percent,
        included_display=included_display,
        total_display=total_display,
        api_display=api_display,
    )
    return b"\x00" + len(message).to_bytes(4, "big") + message


def build_cursor_plan_info_frame(plan: str, display_name: str | None = None) -> bytes:
    """gRPC-web data frame for GetPlanInfoResponse with a nested plan entry."""
    entry = _protobuf_key(1, 2) + _encode_varint(len(plan.encode("utf-8"))) + plan.encode("utf-8")
    entry += _protobuf_key(2, 0) + _encode_varint(6000)
    entry += _protobuf_key(6, 0) + _encode_varint(1)
    message = _protobuf_key(1, 2) + _encode_varint(len(entry)) + entry
    return b"\x00" + len(message).to_bytes(4, "big") + message


def sample_codex_usage_payload() -> dict:
    """Shape aligned with CodexUsageResponse / dossier (weekly + spark weekly)."""
    return {
        "plan_type": "pro",
        "rate_limit": {
            "primary_window": None,
            "secondary_window": {
                "used_percent": 33,
                "reset_at": 1782600000,
                "limit_window_seconds": 10080 * 60,
            },
        },
        "additional_rate_limits": [
            {
                "limit_id": "codex-spark-weekly",
                "limit_name": "Spark Weekly",
                "used_percent": 0,
                "reset_at": 1782700000,
                "limit_window_seconds": 10080 * 60,
            }
        ],
        "credits": {"has_credits": True, "balance": 663.3},
    }


class QuotasEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        cli = patch.object(quotas, "claude_cli_executable", return_value=None)
        cli.start()
        self.addCleanup(cli.stop)
        isolated = tempfile.TemporaryDirectory()
        self.addCleanup(isolated.cleanup)
        home = patch.object(quotas, "home_directory", return_value=Path(isolated.name))
        home.start()
        self.addCleanup(home.stop)

    def test_http_redirects_never_forward_credentials_to_another_origin(self) -> None:
        requests = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append((self.path, self.headers.get("Authorization")))
                if self.path in ("/cross", "/same"):
                    self.send_response(302)
                    host = "localhost" if self.path == "/cross" else "127.0.0.1"
                    self.send_header("Location", f"http://{host}:{self.server.server_port}/usage")
                    self.end_headers()
                else:
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"{}")

            def log_message(self, *_args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=0.01), daemon=True)
        thread.start()
        try:
            # Ignore the host's proxy settings for this hermetic loopback test.
            opener = quotas.build_opener(quotas.SameOriginRedirectHandler(), ProxyHandler({}))
            with patch.object(quotas, "urlopen", opener.open):
                url = f"http://127.0.0.1:{server.server_port}"
                self.assertEqual(quotas.http_request("GET", url + "/cross", {"Authorization": "Bearer test-secret"})[0], 302)
                self.assertEqual(requests, [("/cross", "Bearer test-secret")])
                self.assertEqual(quotas.http_request("GET", url + "/same", {"Authorization": "Bearer test-secret"})[0], 200)
                self.assertEqual(requests[-1], ("/usage", "Bearer test-secret"))
        finally:
            server.shutdown()
            thread.join(timeout=2)
            server.server_close()

    def test_incremental_binary_search_keeps_first_record_after_anchor(self) -> None:
        path = quotas.home_directory() / "rollout.jsonl"
        rows = [json.dumps({
            "timestamp": f"2026-10-16T00:{index // 60:02}:{index % 60:02}Z",
            "payload": {"type": "token_count"},
        }).encode() + b"\n" for index in range(300)]
        path.write_bytes(b"".join(rows))
        with patch.object(quotas, "COST_INCREMENTAL_MAX_LINE_BYTES", 160):
            expected = 0
            for index, row in enumerate(rows):
                expected += len(row)
                with self.subTest(anchor=index):
                    anchor = quotas._incremental_record_timestamp(json.loads(row))
                    actual, _ = quotas._find_incremental_start(path, anchor)
                    self.assertEqual(actual, expected)

    def test_version_is_the_public_suite_release(self) -> None:
        result = subprocess.run([str(ENGINE), "--version"], text=True, capture_output=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "kodexbar-quotas 0.12.20")

    def test_maps_claude_oauth_shape_to_widget_envelope(self) -> None:
        response = json.loads((FIXTURES / "claude-oauth-usage.json").read_text(encoding="utf-8"))
        expected = json.loads((FIXTURES / "claude-widget-entry.json").read_text(encoding="utf-8"))
        entry = quotas.map_claude_usage(response, updated_at="2026-07-14T23:08:40Z")
        self.assertEqual(entry["provider"], "claude")
        self.assertEqual(entry["source"], "claude")
        self.assertEqual(entry["engine"], "kodexbar")
        self.assertEqual(entry["usage"]["primary"], expected["usage"]["primary"])
        self.assertEqual(entry["usage"]["secondary"], expected["usage"]["secondary"])
        self.assertEqual(entry["usage"]["tertiary"]["usedPercent"], 8)
        self.assertIn("extraUsage", entry["usage"])
        self.assertEqual(entry["usage"]["extraUsage"]["enabled"], False)
        self.assertNotIn("credits", entry)

    def test_uses_weekly_window_when_claude_has_no_session(self) -> None:
        entry = quotas.map_claude_usage({"seven_day": {"utilization": 4}})
        self.assertEqual(entry["usage"]["primary"], {"usedPercent": 4, "windowMinutes": 10080})
        self.assertEqual(entry["usage"]["secondary"], {"usedPercent": 4, "windowMinutes": 10080})

    def test_claude_limits_array_maps_session_weekly_and_scoped_fable(self) -> None:
        payload = {
            "limits": [
                {
                    "kind": "session",
                    "group": "session",
                    "percent": 12.5,
                    "resets_at": "2026-07-22T01:00:00Z",
                    "is_active": True,
                    "scope": None,
                },
                {
                    "kind": "weekly_all",
                    "group": "weekly",
                    "percent": 40,
                    "resets_at": "2026-07-28T07:00:00Z",
                    "is_active": False,
                    "scope": None,
                },
                {
                    "kind": "weekly_scoped",
                    "group": "weekly",
                    "percent": 3,
                    "resets_at": "2026-07-28T07:00:00Z",
                    "is_active": False,
                    "scope": {"model": {"id": "fable", "display_name": "Fable"}},
                },
            ],
            "extra_usage": {"is_enabled": False},
            # Legacy keys present but must not override limits[].
            "five_hour": {"utilization": 99, "resets_at": "2099-01-01T00:00:00Z"},
        }
        entry = quotas.map_claude_usage(payload, updated_at="2026-07-21T12:00:00Z")
        self.assertEqual(entry["usage"]["primary"]["usedPercent"], 12.5)
        self.assertEqual(entry["usage"]["primary"]["windowMinutes"], 300)
        self.assertEqual(entry["usage"]["primary"]["resetsAt"], "2026-07-22T01:00:00Z")
        self.assertEqual(entry["usage"]["secondary"]["usedPercent"], 40)
        self.assertEqual(entry["usage"]["secondary"]["windowMinutes"], 10080)
        self.assertIsNone(entry["usage"]["tertiary"])
        extras = entry["usage"]["extraRateWindows"]
        self.assertEqual(len(extras), 1)
        self.assertEqual(extras[0]["title"], "Fable")
        self.assertEqual(extras[0]["window"]["usedPercent"], 3)
        self.assertTrue(extras[0]["window"]["usageKnown"])
        self.assertNotIn("credits", entry)

    def test_claude_extra_usage_enabled_balance_and_disabled(self) -> None:
        disabled = quotas.map_claude_usage({
            "five_hour": {"utilization": 1},
            "extra_usage": {"is_enabled": False, "monthly_limit": None, "used_credits": None},
        })
        self.assertEqual(
            disabled["usage"]["extraUsage"],
            {"enabled": False, "balance": None, "currency": None},
        )

        enabled = quotas.map_claude_usage({
            "five_hour": {"utilization": 1},
            "extra_usage": {
                "is_enabled": True,
                "monthly_limit": 100,
                "used_credits": 35.5,
                "currency": "USD",
            },
        })
        self.assertEqual(enabled["usage"]["extraUsage"]["enabled"], True)
        # balance is remaining = monthly_limit - used_credits, never raw consumption.
        self.assertAlmostEqual(enabled["usage"]["extraUsage"]["balance"], 64.5)
        self.assertEqual(enabled["usage"]["extraUsage"]["currency"], "USD")

        # used_credits alone is consumption, not remaining balance.
        used_only = quotas.map_claude_usage({
            "five_hour": {"utilization": 1},
            "extra_usage": {
                "is_enabled": True,
                "monthly_limit": None,
                "used_credits": 12.0,
                "currency": "USD",
            },
        })
        self.assertEqual(used_only["usage"]["extraUsage"]["enabled"], True)
        self.assertIsNone(used_only["usage"]["extraUsage"]["balance"])

        # Explicit remaining/balance key from the API is preferred when present.
        explicit = quotas.map_claude_usage({
            "five_hour": {"utilization": 1},
            "extra_usage": {
                "is_enabled": True,
                "remaining": 22.5,
                "monthly_limit": 100,
                "used_credits": 80,
                "currency": "USD",
            },
        })
        self.assertAlmostEqual(explicit["usage"]["extraUsage"]["balance"], 22.5)

        # Over-limit used_credits yields no non-negative remaining.
        over = quotas.map_claude_usage({
            "five_hour": {"utilization": 1},
            "extra_usage": {
                "is_enabled": True,
                "monthly_limit": 10,
                "used_credits": 15,
            },
        })
        self.assertIsNone(over["usage"]["extraUsage"]["balance"])

        # Balance must not surface as top-level credits (Claude rule).
        self.assertNotIn("credits", enabled)

    def test_claude_legacy_shape_without_limits_still_works(self) -> None:
        entry = quotas.map_claude_usage({
            "five_hour": {"utilization": 10, "resets_at": "2026-07-22T00:00:00Z"},
            "seven_day": {"utilization": 20, "resets_at": "2026-07-28T00:00:00Z"},
            "seven_day_sonnet": {"utilization": 5, "resets_at": "2026-07-28T00:00:00Z"},
        })
        self.assertEqual(entry["usage"]["primary"]["usedPercent"], 10)
        self.assertEqual(entry["usage"]["secondary"]["usedPercent"], 20)
        self.assertEqual(entry["usage"]["tertiary"]["usedPercent"], 5)
        self.assertNotIn("extraRateWindows", entry["usage"])
        self.assertIn("extraUsage", entry["usage"])

    def test_invalid_shape_requests_upstream_fallback(self) -> None:
        with self.assertRaises(quotas.FetchFallback):
            quotas.map_claude_usage({"five_hour": {"resets_at": "2026-07-15T03:29:00Z"}})

    def test_claude_429_is_a_provider_error_not_a_fallback(self) -> None:
        with patch.object(quotas, "claude_access_token", return_value="token"), patch.object(
            quotas, "http_get", return_value=(429, b"{}")
        ):
            entry = quotas.fetch_claude()
        self.assertEqual(entry["error"]["kind"], "provider")
        self.assertIn("rate limiting", entry["error"]["message"])
        self.assertNotIn("Refresh", entry["error"]["message"])
        self.assertEqual(entry["error"]["category"], "rate_limit")
        self.assertFalse(entry["error"]["retryable"])
        self.assertEqual(entry["engine"], "kodexbar")

    def test_claude_429_waits_as_long_as_retry_after_asks(self) -> None:
        cases = (
            ("1036", 1036),
            ("30", quotas.CLAUDE_USAGE_POLL_COOLDOWN_SECONDS),
            ("999999", quotas.CLAUDE_USAGE_RETRY_AFTER_MAX_SECONDS),
            ("soon", quotas.CLAUDE_USAGE_POLL_COOLDOWN_SECONDS),
            (None, quotas.CLAUDE_USAGE_POLL_COOLDOWN_SECONDS),
        )
        for retry_after, expected_wait in cases:
            def fake_get(url, headers, *, response_headers=None, value=retry_after):
                if response_headers is not None and value is not None:
                    response_headers["retry-after"] = value
                return 429, b'{"error":{"type":"rate_limit_error"}}'

            with self.subTest(retry_after=retry_after), tempfile.TemporaryDirectory() as directory, patch.object(
                quotas, "claude_access_token", return_value="token"
            ), patch.object(quotas, "refresh_claude_credentials", return_value=None), patch.object(
                quotas, "http_get", side_effect=fake_get
            ) as http:
                home = Path(directory)
                before = time.time()
                first = quotas.fetch_claude(home)
                until = float(quotas.claude_usage_poll_path(home).read_text(encoding="utf-8"))
                self.assertGreaterEqual(until, before + expected_wait)
                self.assertLessEqual(until, time.time() + expected_wait + 1)
                clock = datetime.fromtimestamp(until).strftime("%H:%M")
                self.assertIn(f"at {clock}", first["error"]["message"])
                second = quotas.fetch_claude(home)
                self.assertEqual(second["error"]["category"], "rate_limit")
                self.assertIn(f"at {clock}", second["error"]["message"])
                self.assertEqual(http.call_count, 1)

    def test_retry_after_reads_seconds_and_http_dates(self) -> None:
        now = datetime(2026, 11, 26, 21, 40, 36, tzinfo=timezone.utc).timestamp()
        self.assertEqual(quotas.retry_after_seconds({"Retry-After": "1036"}, now), 1036)
        self.assertEqual(quotas.retry_after_seconds({"retry-after": " 60 "}, now), 60)
        self.assertEqual(
            quotas.retry_after_seconds({"Retry-After": "Thu, 26 Nov 2026 21:57:52 GMT"}, now),
            1036,
        )
        self.assertEqual(
            quotas.retry_after_seconds({"Retry-After": "Thu, 26 Nov 2026 21:00:00 GMT"}, now),
            0,
        )
        for value in ("", "soon", "-5", "1.5", "²"):
            with self.subTest(value=value):
                self.assertIsNone(quotas.retry_after_seconds({"Retry-After": value}, now))
        self.assertIsNone(quotas.retry_after_seconds({}, now))

    def test_claude_usage_cooldown_ignores_an_unreadable_wait(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            path = quotas.claude_usage_poll_path(home)
            path.parent.mkdir(parents=True)
            for value in ("inf", "nan", "garbage", str(int(time.time()) - 5)):
                with self.subTest(value=value):
                    path.write_text(value, encoding="utf-8")
                    self.assertIsNone(quotas.claude_usage_poll_until(home))
                    self.assertFalse(quotas.claude_usage_poll_cooling(home))

    def test_claude_usage_cooldown_without_saved_usage_stops_polling(self) -> None:
        for statuses in ((429,), (401, 429)):
            with self.subTest(statuses=statuses), tempfile.TemporaryDirectory() as directory, patch.object(
                quotas, "claude_access_token", return_value="old"
            ), patch.object(quotas, "refresh_claude_credentials", side_effect=["old", "new"]), patch.object(
                quotas, "http_get", side_effect=[(status, b"{}") for status in statuses]
            ) as http:
                home = Path(directory)
                first = quotas.fetch_claude(home)
                second = quotas.fetch_claude(home)
                self.assertEqual(first["error"]["category"], "rate_limit")
                self.assertEqual(second["error"]["category"], "rate_limit")
                self.assertEqual(http.call_count, len(statuses))

    def test_claude_auth_and_entitlement_errors_are_not_retryable(self) -> None:
        for status, category in ((401, "authentication"), (403, "entitlement")):
            with self.subTest(status=status), patch.object(
                quotas, "claude_access_token", return_value="token"
            ), patch.object(quotas, "http_get", return_value=(status, b"{}")), patch.object(
                quotas, "refresh_claude_credentials", return_value=None
            ):
                entry = quotas.fetch_claude()
            self.assertEqual(entry["error"]["category"], category)
            self.assertFalse(entry["error"]["retryable"])
            self.assertIn(f"HTTP {status}", entry["error"]["message"])

    # --- Claude Desktop fallback: synthetic HOME, mocked HTTP, invented organizations ---

    DESKTOP_ORG = "a1b2c3d4-e5f6-4a7b-8c9d-0e1f2a3b4c5d"
    OTHER_ORG = "f0e1d2c3-b4a5-4968-8776-5a4b3c2d1e0f"
    FORBIDDEN_ORG_BODY = json.dumps({
        "type": "error",
        "error": {
            "type": "permission_error",
            "message": "OAuth authentication is currently not allowed for this organization.",
            "details": {"error_visibility": "user_facing", "error_code": "oauth_not_allowed_for_organization"},
        },
        "request_id": "req_synthetic",
    }).encode("utf-8")

    @staticmethod
    def _write_claude_account(directory: Path, account: dict | None) -> None:
        """Write the .claude.json that Claude Code keeps for one sign-in."""
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / ".claude.json"
        if account is None:
            path.unlink(missing_ok=True)
            return
        path.write_text(json.dumps({"oauthAccount": account}), encoding="utf-8")

    @staticmethod
    def _write_desktop_history(home: Path, folder: str, samples: list, version: object = 2) -> Path:
        path = home / ".config" / folder / "plan-usage-history.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"version": version, "samples": samples}), encoding="utf-8")
        return path

    @staticmethod
    def _desktop_sample(organization: str, minutes_ago: float, weekly: object, five_hour: object = None) -> dict:
        usage = {"sd": weekly}
        if five_hour is not None:
            usage["fh"] = five_hour
        return {"t": int((time.time() - minutes_ago * 60) * 1000), "org": organization, "u": usage}

    @staticmethod
    def _fetch_claude_answering(status: int, body: bytes = b"{}") -> dict:
        with patch.object(quotas, "claude_access_token", return_value="token"), patch.object(
            quotas, "refresh_claude_credentials", return_value=None
        ), patch.object(quotas, "http_get", return_value=(status, body)):
            return quotas.fetch_claude()

    def test_rate_limited_claude_account_shows_claude_desktop_usage(self) -> None:
        home = quotas.home_directory()
        self._write_claude_account(home, {"organizationUuid": self.DESKTOP_ORG})
        newest = self._desktop_sample(self.DESKTOP_ORG, 10, 23)
        self._write_desktop_history(home, "Claude", [
            self._desktop_sample(self.DESKTOP_ORG, 40, 21, 50),
            newest,
            self._desktop_sample(self.OTHER_ORG, 1, 88, 99),
        ])

        def fake_get(url, headers, *, response_headers=None):
            if response_headers is not None:
                response_headers["retry-after"] = "1036"
            return 429, b'{"error":{"type":"rate_limit_error"}}'

        with patch.object(quotas, "claude_access_token", return_value="token"), patch.object(
            quotas, "refresh_claude_credentials", return_value=None
        ), patch.object(quotas, "http_get", side_effect=fake_get) as http:
            first = quotas.fetch_claude()
            second = quotas.fetch_claude()
        # The Retry-After wait still holds the endpoint while Desktop data is shown.
        self.assertEqual(http.call_count, 1)
        until = float(quotas.claude_usage_poll_path(home).read_text(encoding="utf-8"))
        self.assertGreaterEqual(until, time.time() + 1000)
        for entry in (first, second):
            self.assertNotIn("error", entry)
            self.assertEqual(entry["provider"], "claude")
            self.assertEqual(entry["source"], "claude-desktop")
            self.assertEqual(entry["engine"], "kodexbar")
            self.assertEqual(entry["usage"]["secondary"], {"usedPercent": 23, "windowMinutes": 10080})
            # Only the newest sample counts, and it carries no five-hour figure.
            self.assertIsNone(entry["usage"]["primary"])
            self.assertIsNone(entry["usage"]["tertiary"])
            self.assertEqual(entry["usage"]["updatedAt"], quotas.unix_seconds_to_iso(newest["t"] / 1000))
            self.assertEqual(entry["fallback"]["source"], "claude-desktop")
            reason = entry["fallback"]["reason"]
            self.assertEqual(reason["category"], "rate_limit")
            self.assertFalse(reason["retryable"])
            self.assertIn("rate limiting", reason["message"])
            self.assertIn(datetime.fromtimestamp(until).strftime("%H:%M"), reason["message"])
        # Desktop data never becomes a saved OAuth reading.
        self.assertFalse(quotas.claude_saved_usage_path(home).exists())

    def test_forbidden_claude_organization_shows_its_own_desktop_usage(self) -> None:
        home = quotas.home_directory()
        work = home / ".claude-work"
        self._write_claude_account(home, {"organizationUuid": self.OTHER_ORG})
        self._write_claude_account(work, {"organizationUuid": self.DESKTOP_ORG})
        self._write_desktop_history(home, "Claude", [self._desktop_sample(self.OTHER_ORG, 2, 67, 5)])
        self._write_desktop_history(home, "Claude-work", [self._desktop_sample(self.DESKTOP_ORG, 20, 62, 30)])
        profile = quotas.ProviderProfile(
            "claude", "work", "Work",
            quotas.CredentialSource(kind="claude-config-dir", config_dir=work),
            0, 1,
        )
        with patch.object(quotas, "claude_access_token", return_value="token"), patch.object(
            quotas, "refresh_claude_credentials", return_value=None
        ), patch.object(quotas, "http_get", return_value=(403, self.FORBIDDEN_ORG_BODY)), patch.object(
            quotas, "upstream_entries", side_effect=AssertionError("ambient account queried")
        ):
            entry = quotas.fetch_provider("claude", None, home, profile=profile)[0]
        self.assertEqual(entry["profileId"], "work")
        self.assertEqual(entry["profileLabel"], "Work")
        self.assertEqual(entry["source"], "claude-desktop")
        self.assertEqual(entry["usage"]["primary"], {"usedPercent": 30, "windowMinutes": 300})
        self.assertEqual(entry["usage"]["secondary"], {"usedPercent": 62, "windowMinutes": 10080})
        reason = entry["fallback"]["reason"]
        self.assertEqual(reason["category"], "entitlement")
        self.assertFalse(reason["retryable"])
        self.assertIn("HTTP 403", reason["message"])
        self.assertIn("oauth_not_allowed_for_organization", reason["message"])

    def test_claude_403_names_an_organization_that_refuses_oauth(self) -> None:
        entry = self._fetch_claude_answering(403, self.FORBIDDEN_ORG_BODY)
        self.assertEqual(entry["error"]["category"], "entitlement")
        self.assertIn("does not allow OAuth sign-in", entry["error"]["message"])
        self.assertIn("HTTP 403, oauth_not_allowed_for_organization", entry["error"]["message"])
        self.assertNotIn("fallback", entry)
        for body in (b"{}", b"not json", b"\xff\xfe", b"[1]", b'{"error":{"details":{"error_code":"other_code"}}}'):
            with self.subTest(body=body):
                entry = self._fetch_claude_answering(403, body)
                self.assertEqual(entry["error"]["message"], "Claude OAuth denied access to usage data (HTTP 403)")

    def test_claude_desktop_usage_never_mixes_accounts(self) -> None:
        home = quotas.home_directory()
        self._write_desktop_history(home, "Claude", [
            self._desktop_sample(self.OTHER_ORG, 1, 88, 99),
            self._desktop_sample(self.DESKTOP_ORG.upper(), 1, 77),
            self._desktop_sample(" " + self.DESKTOP_ORG, 1, 66),
        ])
        # A folder outside Claude Desktop's naming is never read.
        self._write_desktop_history(home, "Other", [self._desktop_sample(self.DESKTOP_ORG, 1, 55)])
        accounts = (
            None,
            {},
            {"organizationUuid": ""},
            {"organizationUuid": "   "},
            {"organizationUuid": 7},
            {"organizationUuid": self.DESKTOP_ORG},
        )
        poll = quotas.claude_usage_poll_path(home)
        for account in accounts:
            with self.subTest(account=account):
                self._write_claude_account(home, account)
                for status, category in ((429, "rate_limit"), (403, "entitlement")):
                    poll.unlink(missing_ok=True)
                    entry = self._fetch_claude_answering(status)
                    self.assertEqual(entry["error"]["category"], category)
                    self.assertNotIn("fallback", entry)

    def test_claude_desktop_usage_needs_a_recent_valid_sample(self) -> None:
        home = quotas.home_directory()
        self._write_claude_account(home, {"organizationUuid": self.DESKTOP_ORG})
        org = self.DESKTOP_ORG
        now_ms = int(time.time() * 1000)
        rejected = {
            "older than an hour": ([self._desktop_sample(org, 61, 10)], 2),
            "unknown version": ([self._desktop_sample(org, 5, 10)], 3),
            "version as text": ([self._desktop_sample(org, 5, 10)], "2"),
            "weekly missing": ([{"t": now_ms, "org": org, "u": {"fh": 10}}], 2),
            "weekly as text": ([self._desktop_sample(org, 5, "10")], 2),
            "weekly as a boolean": ([self._desktop_sample(org, 5, True)], 2),
            "weekly above 100": ([self._desktop_sample(org, 5, 101)], 2),
            "weekly below 0": ([self._desktop_sample(org, 5, -1)], 2),
            "weekly huge integer": ([self._desktop_sample(org, 5, 10 ** 400)], 2),
            "time as a boolean": ([{"t": True, "org": org, "u": {"sd": 10}}], 2),
            "time as text": ([{"t": str(now_ms), "org": org, "u": {"sd": 10}}], 2),
            "time huge integer": ([{"t": 10 ** 400, "org": org, "u": {"sd": 10}}], 2),
            "far in the future": ([self._desktop_sample(org, -10, 10)], 2),
            "usage not an object": ([{"t": now_ms, "org": org, "u": [10]}], 2),
            "sample not an object": (["sample"], 2),
        }
        for name, (samples, version) in rejected.items():
            with self.subTest(name):
                self._write_desktop_history(home, "Claude", samples, version=version)
                self.assertIsNone(quotas.read_claude_desktop_usage(home))
        path = home / ".config" / "Claude" / "plan-usage-history.json"
        for text in ("{not json", "[]", '{"version": 2, "samples": {}}', '{"version": 2}'):
            with self.subTest(text=text):
                path.write_text(text, encoding="utf-8")
                self.assertIsNone(quotas.read_claude_desktop_usage(home))
        path.write_bytes(b"\xff\xfe")
        self.assertIsNone(quotas.read_claude_desktop_usage(home))
        self._write_desktop_history(home, "Claude", [self._desktop_sample(org, 5, 10)])
        with patch.object(quotas, "CLAUDE_DESKTOP_USAGE_MAX_BYTES", 10):
            self.assertIsNone(quotas.read_claude_desktop_usage(home))

        # A damaged five-hour figure is dropped and the weekly one is kept.
        self._write_desktop_history(home, "Claude", [self._desktop_sample(org, 5, 10, "50")])
        sample = quotas.read_claude_desktop_usage(home)
        self.assertEqual(sample[1:], (10, None))
        # The newest valid sample wins across Desktop folders. A small clock skew is tolerated.
        self._write_desktop_history(home, "Claude", [
            self._desktop_sample(org, 30, 31, 41),
            self._desktop_sample(org, 2, "bad"),
        ])
        skewed = self._desktop_sample(org, -2, 33, 43)
        self._write_desktop_history(home, "Claude-second", [self._desktop_sample(org, 50, 32), skewed])
        self.assertEqual(quotas.read_claude_desktop_usage(home), (skewed["t"] / 1000, 33, 43))
        entry = self._fetch_claude_answering(429)
        self.assertEqual(entry["usage"]["primary"]["usedPercent"], 43)
        # The reported time never lies in the future.
        self.assertLessEqual(datetime.fromisoformat(entry["usage"]["updatedAt"].replace("Z", "+00:00")).timestamp(), time.time())

    def test_claude_desktop_fallback_stays_off_on_windows(self) -> None:
        home = quotas.home_directory()
        self._write_claude_account(home, {"organizationUuid": self.DESKTOP_ORG})
        self._write_desktop_history(home, "Claude", [self._desktop_sample(self.DESKTOP_ORG, 5, 40)])
        self.assertIsNotNone(quotas.read_claude_desktop_usage(home))
        # Even with Desktop data where %APPDATA% points, Windows keeps the fallback off.
        with patch.object(quotas, "IS_WINDOWS", True), patch.dict(os.environ, {"APPDATA": str(home / ".config")}):
            self.assertEqual(quotas.claude_desktop_data_directories(home), [])
            self.assertIsNone(quotas.read_claude_desktop_usage(home))
            entry = self._fetch_claude_answering(429)
        self.assertEqual(entry["error"]["category"], "rate_limit")
        self.assertNotIn("fallback", entry)

    def test_claude_desktop_does_not_replace_readings_or_other_failures(self) -> None:
        home = quotas.home_directory()
        self._write_claude_account(home, {"organizationUuid": self.DESKTOP_ORG})
        self._write_desktop_history(home, "Claude", [self._desktop_sample(self.DESKTOP_ORG, 5, 40, 20)])
        poll = quotas.claude_usage_poll_path(home)
        saved = quotas.claude_saved_usage_path(home)

        def reset() -> None:
            poll.unlink(missing_ok=True)
            saved.unlink(missing_ok=True)

        payload = (FIXTURES / "claude-oauth-usage.json").read_bytes()
        entry = self._fetch_claude_answering(200, payload)
        self.assertEqual(entry["source"], "claude")
        self.assertNotIn("fallback", entry)

        # A reading saved earlier still answers a rate limit before Desktop does.
        reset()
        saved.parent.mkdir(parents=True, exist_ok=True)
        saved.write_text(json.dumps({
            "fetchedAtMs": int((time.time() - 2 * 3600) * 1000),
            "utilization": {"five_hour": {"utilization": 12}},
        }), encoding="utf-8")
        entry = self._fetch_claude_answering(429)
        self.assertEqual(entry["source"], "claude")
        self.assertEqual(entry["usage"]["primary"]["usedPercent"], 12)
        self.assertNotIn("fallback", entry)

        # A sign-in problem keeps its own message, so the user knows to sign in again.
        reset()
        entry = self._fetch_claude_answering(401)
        self.assertEqual(entry["error"]["category"], "authentication")
        self.assertNotIn("fallback", entry)

        # Network failures keep the existing retry and companion handling.
        reset()
        with patch.object(quotas, "claude_access_token", return_value="token"), patch.object(
            quotas, "refresh_claude_credentials", return_value=None
        ), patch.object(quotas, "http_get", side_effect=quotas.FetchFallback("offline", "network", True)):
            with self.assertRaises(quotas.FetchFallback) as failure:
                quotas.fetch_claude()
        self.assertEqual(failure.exception.category, "network")

    def test_engine_command_shows_claude_desktop_usage_when_rate_limited(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            env = self._synthetic_env(Path(directory), with_claude_credentials=True)
            env["KODEXBAR_QUOTAS_FIXTURE_429"] = "1"
            for key in ("CLAUDE_CONFIG_DIR", "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
                env.pop(key, None)
            home = Path(env["HOME"])
            config = home / ".config/codexbar/config.json"
            config.parent.mkdir(parents=True)
            config.write_text(json.dumps({"providers": [{"id": "claude", "enabled": True}]}), encoding="utf-8")
            self._write_claude_account(home, {"organizationUuid": self.DESKTOP_ORG})
            sample = self._desktop_sample(self.DESKTOP_ORG, 3, 23, 41)
            self._write_desktop_history(home, "Claude", [sample])
            result = subprocess.run(
                [os.sys.executable, str(ENGINE), "usage", "--format", "json", "--json-only", "--provider", "claude"],
                env=env,
                text=True,
                capture_output=True,
                check=True,
                timeout=60,
            )
        entries = json.loads(result.stdout)
        self.assertEqual(len(entries), 1)
        entry = entries[0]
        self.assertEqual(entry["source"], "claude-desktop")
        self.assertEqual(entry["profileId"], "default")
        self.assertEqual(entry["usage"]["primary"]["usedPercent"], 41)
        self.assertEqual(entry["usage"]["secondary"]["usedPercent"], 23)
        self.assertEqual(entry["usage"]["updatedAt"], quotas.unix_seconds_to_iso(sample["t"] / 1000))
        self.assertEqual(entry["fallback"]["reason"]["category"], "rate_limit")
        self.assertNotIn("synthetic-token", result.stdout)
        self.assertNotIn("synthetic-token", result.stderr)

    def test_transient_claude_failures_keep_exact_retry_metadata(self) -> None:
        cases = (
            (quotas.FetchFallback("socket offline", "network", True), "network"),
            (quotas.FetchFallback("request timed out", "timeout", True), "timeout"),
            (quotas.FetchFallback("invalid payload", "invalid_response", True), "invalid_response"),
        )
        for failure, category in cases:
            with self.subTest(category=category), patch.object(
                quotas, "fetch_claude", side_effect=failure
            ), patch.object(
                quotas, "upstream_entries", side_effect=quotas.FetchFallback("upstream also failed", "timeout", True)
            ):
                entry = quotas.fetch_provider("claude", None)[0]
            self.assertEqual(entry["error"]["category"], category)
            self.assertTrue(entry["error"]["retryable"])
            self.assertIn(str(failure), entry["error"]["message"])
            self.assertIn("Fallback failed: upstream also failed", entry["error"]["message"])

    def test_claude_refreshes_an_empty_access_token_before_failing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            path = home / ".claude" / ".credentials.json"
            path.parent.mkdir(parents=True)
            path.write_text(
                json.dumps({"claudeAiOauth": {"accessToken": "", "refreshToken": "refresh-1", "expiresAt": 0}}),
                encoding="utf-8",
            )
            fresh = json.dumps(
                {"access_token": "access-2", "refresh_token": "refresh-2", "expires_in": 3600}
            ).encode("utf-8")
            posted = {}

            def fake_request(method, url, headers=None, body=None, timeout=15):
                posted["method"] = method
                posted["url"] = url
                posted["headers"] = headers
                posted["body"] = body
                return 200, {}, fresh

            payload = (FIXTURES / "claude-oauth-usage.json").read_bytes()
            with patch.object(quotas, "http_request", side_effect=fake_request), patch.object(
                quotas, "http_get", return_value=(200, payload)
            ):
                entry = quotas.fetch_claude(home=home)
            self.assertEqual(posted["method"], "POST")
            self.assertEqual(posted["url"], "https://platform.claude.com/v1/oauth/token")
            self.assertEqual(posted["headers"]["Content-Type"], "application/json")
            posted_body = json.loads(posted["body"].decode("utf-8"))
            self.assertEqual(posted_body["grant_type"], "refresh_token")
            self.assertEqual(posted_body["refresh_token"], "refresh-1")
            self.assertEqual(posted_body["client_id"], quotas.CLAUDE_OAUTH_CLIENT_ID)
            self.assertIn("user:inference", posted_body["scope"])
            self.assertNotIn("error", entry)
            stored = json.loads(path.read_text(encoding="utf-8"))["claudeAiOauth"]
            self.assertEqual(stored["accessToken"], "access-2")
            self.assertEqual(stored["refreshToken"], "refresh-2")
            self.assertGreater(stored["expiresAt"], 0)

    def test_claude_dead_refresh_token_keeps_the_relogin_message(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            path = home / ".claude" / ".credentials.json"
            path.parent.mkdir(parents=True)
            path.write_text(
                json.dumps({"claudeAiOauth": {"accessToken": "", "refreshToken": "dead", "expiresAt": 0}}),
                encoding="utf-8",
            )
            with patch.object(quotas, "http_request", return_value=(400, {}, b"{}")):
                with self.assertRaises(quotas.FetchFallback) as failure:
                    quotas.fetch_claude(home=home)
            self.assertIn("run: claude", str(failure.exception))
            stored = json.loads(path.read_text(encoding="utf-8"))["claudeAiOauth"]
            self.assertEqual(stored["accessToken"], "")

    def test_claude_token_rate_limit_does_not_ask_again_immediately(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            path = home / ".claude" / ".credentials.json"
            path.parent.mkdir(parents=True)
            path.write_text(
                json.dumps({"claudeAiOauth": {"accessToken": "", "refreshToken": "refresh-1", "expiresAt": 0}}),
                encoding="utf-8",
            )
            calls = {"n": 0}

            def fake_request(method, url, headers=None, body=None, timeout=15):
                calls["n"] += 1
                return 429, {}, b'{"error":{"type":"rate_limit_error","message":"Rate limited"}}'

            with patch.object(quotas, "http_request", side_effect=fake_request):
                first = quotas.fetch_claude(home=home)
                second = quotas.fetch_claude(home=home)
            self.assertEqual(first["error"]["category"], "rate_limit")
            self.assertEqual(second["error"]["category"], "rate_limit")
            self.assertEqual(calls["n"], 1)
            self.assertTrue(quotas.claude_refresh_cooldown_active(path))

    def test_claude_expired_token_is_renewed_by_claude_code_first(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            path = home / ".claude" / ".credentials.json"
            path.parent.mkdir(parents=True)
            path.write_text(
                json.dumps({"claudeAiOauth": {
                    "accessToken": "old",
                    "refreshToken": "refresh-1",
                    "expiresAt": int((time.time() - 3600) * 1000),
                }}),
                encoding="utf-8",
            )
            runs = []

            def fake_cli(command, **kwargs):
                runs.append(command[1:])
                path.write_text(
                    json.dumps({"claudeAiOauth": {
                        "accessToken": "cli-fresh",
                        "refreshToken": "refresh-2",
                        "expiresAt": int((time.time() + 8 * 3600) * 1000),
                    }}),
                    encoding="utf-8",
                )
                return subprocess.CompletedProcess(command, 0)

            def fail_request(*args, **kwargs):
                raise AssertionError("Claude Code renewed the token, so the engine must not refresh it")

            payload = (FIXTURES / "claude-oauth-usage.json").read_bytes()
            with patch.object(quotas, "claude_cli_executable", return_value="/usr/bin/claude"), patch.object(
                quotas.subprocess, "run", side_effect=fake_cli
            ), patch.object(quotas, "http_request", side_effect=fail_request), patch.object(
                quotas, "http_get", return_value=(200, payload)
            ) as usage:
                entry = quotas.fetch_claude(home=home)
                self.assertFalse(quotas.claude_cli_refresh(path))
            self.assertEqual(runs, [["-p", "/cost", "--no-session-persistence"]])
            self.assertEqual(usage.call_args.args[1]["Authorization"], "Bearer cli-fresh")
            self.assertNotIn("error", entry)

    def test_claude_reads_header_usage_without_calling_the_usage_endpoint(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            resets = "2099-01-01T00:00:00Z"
            (home / ".claude.json").write_text(
                json.dumps({
                    "cachedUsageUtilization": {
                        "fetchedAtMs": time.time() * 1000,
                        "accountUuid": "account",
                        "utilization": {
                            "five_hour": {"utilization": 41, "resets_at": resets},
                            "seven_day": {"utilization": 17, "resets_at": resets},
                            "limits": [
                                {"kind": "session", "percent": 41, "resets_at": resets},
                                {"kind": "weekly_all", "percent": 17, "resets_at": resets},
                            ],
                        },
                    }
                }),
                encoding="utf-8",
            )

            def fail_request(*args, **kwargs):
                raise AssertionError("Claude header usage must not call the network")

            with patch.object(quotas, "http_request", side_effect=fail_request), patch.object(
                quotas, "http_get", side_effect=fail_request
            ):
                entry = quotas.fetch_claude(home=home)
            self.assertNotIn("error", entry)
            self.assertEqual(entry["usage"]["primary"]["usedPercent"], 41)
            self.assertEqual(entry["usage"]["secondary"]["usedPercent"], 17)

    def test_claude_retries_a_401_with_a_fresh_token_once(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            path = home / ".claude" / ".credentials.json"
            path.parent.mkdir(parents=True)
            path.write_text(
                json.dumps({"claudeAiOauth": {"accessToken": "stale", "refreshToken": "refresh-1"}}),
                encoding="utf-8",
            )
            fresh = json.dumps({"access_token": "access-2", "expires_in": 3600}).encode("utf-8")
            payload = (FIXTURES / "claude-oauth-usage.json").read_bytes()
            calls = []

            def fake_get(url, headers, **_kwargs):
                calls.append(headers["Authorization"])
                return (401, b"{}") if len(calls) == 1 else (200, payload)

            with patch.object(quotas, "http_request", return_value=(200, {}, fresh)), patch.object(
                quotas, "http_get", side_effect=fake_get
            ):
                entry = quotas.fetch_claude(home=home)
            self.assertEqual(calls, ["Bearer stale", "Bearer access-2"])
            self.assertNotIn("error", entry)

    def test_claude_401_adopts_a_token_written_by_a_sibling(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            path = home / ".claude" / ".credentials.json"
            path.parent.mkdir(parents=True)
            path.write_text(
                json.dumps({"claudeAiOauth": {"accessToken": "stale", "refreshToken": "refresh-1"}}),
                encoding="utf-8",
            )
            payload = (FIXTURES / "claude-oauth-usage.json").read_bytes()
            calls = []

            def fake_request(method, url, headers=None, body=None, timeout=15):
                path.write_text(
                    json.dumps({"claudeAiOauth": {"accessToken": "access-2", "refreshToken": "refresh-2"}}),
                    encoding="utf-8",
                )
                return 400, {}, b"{}"

            def fake_get(url, headers, **_kwargs):
                calls.append(headers["Authorization"])
                return (401, b"{}") if len(calls) == 1 else (200, payload)

            with patch.object(quotas, "http_request", side_effect=fake_request), patch.object(
                quotas, "http_get", side_effect=fake_get
            ):
                entry = quotas.fetch_claude(home=home)
            self.assertEqual(calls, ["Bearer stale", "Bearer access-2"])
            self.assertNotIn("error", entry)

    def test_claude_token_refresh_blip_stays_retryable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            path = home / ".claude" / ".credentials.json"
            path.parent.mkdir(parents=True)
            path.write_text(
                json.dumps({"claudeAiOauth": {"accessToken": "stale", "refreshToken": "refresh-1"}}),
                encoding="utf-8",
            )
            with patch.object(quotas, "http_get", return_value=(401, b"{}")), patch.object(
                quotas, "http_request", return_value=(503, {}, b"{}")
            ):
                with self.assertRaises(quotas.FetchFallback) as failure:
                    quotas.fetch_claude(home=home)
            self.assertTrue(failure.exception.retryable)
            self.assertEqual(failure.exception.category, "network")

    def test_claude_expiry_parsing_accepts_seconds_and_milliseconds(self) -> None:
        now = 1758320000.0
        self.assertEqual(
            quotas.claude_oauth_expiry_epoch_seconds({"expiresAt": 1758323600000}), 1758323600.0
        )
        self.assertEqual(
            quotas.claude_oauth_expiry_epoch_seconds({"expiresAt": 1758323600}), 1758323600.0
        )
        self.assertIsNone(quotas.claude_oauth_expiry_epoch_seconds({"expiresAt": 0}))
        self.assertTrue(quotas.claude_oauth_needs_refresh({"accessToken": ""}, now=now))
        self.assertFalse(
            quotas.claude_oauth_needs_refresh(
                {"accessToken": "x", "expiresAt": 1758323600000}, now=now
            )
        )
        self.assertTrue(
            quotas.claude_oauth_needs_refresh({"accessToken": "x", "expiresAt": 1758320000000}, now=now)
        )

    def test_muse_counts_today_messages_from_the_local_database(self) -> None:
        import sqlite3
        import time

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            db_dir = home / ".local" / "share" / "opencode"
            db_dir.mkdir(parents=True)
            connection = sqlite3.connect(db_dir / "opencode.db")
            connection.execute(
                "CREATE TABLE message (id TEXT PRIMARY KEY, session_id TEXT, "
                "time_created INTEGER, time_updated INTEGER, data TEXT)"
            )
            now_ms = int(time.time() * 1000)
            rows = [
                ("m1", "s1", now_ms, {"modelID": "muse-spark-1.3", "tokens": {"input": 1500, "output": 60}}),
                ("m2", "s1", now_ms, {"modelID": "muse-spark-1.2", "tokens": {"input": 500, "output": 40}}),
                ("m3", "s1", now_ms - 48 * 3600 * 1000, {"modelID": "muse-spark-1.3", "tokens": {"input": 9, "output": 9}}),
                ("m4", "s1", now_ms, {"modelID": "other-model", "tokens": {"input": 7, "output": 7}}),
            ]
            for message_id, session_id, created, data in rows:
                connection.execute(
                    "INSERT INTO message VALUES (?, ?, ?, ?, ?)",
                    (message_id, session_id, created, created, json.dumps(data)),
                )
            connection.commit()
            connection.close()
            entry = quotas.fetch_muse(home=home)
        self.assertEqual(entry["provider"], "muse")
        self.assertEqual(entry["messagesToday"], 2)
        self.assertIn("2 msgs", entry["usage"]["primary"]["resetDescription"])
        self.assertIn("2K in", entry["usage"]["primary"]["resetDescription"])
        self.assertFalse(entry["usage"]["primary"]["usageKnown"])

    def test_muse_absent_database_yields_no_entry(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(quotas.fetch_muse(home=Path(directory)), {})
            self.assertFalse(quotas.detect_muse_installed(home=Path(directory)))

    def test_claude_request_uses_the_upstream_oauth_headers(self) -> None:
        payload = (FIXTURES / "claude-oauth-usage.json").read_bytes()
        with patch.object(quotas, "claude_access_token", return_value="token") as token, patch.object(
            quotas, "http_get", return_value=(200, payload)
        ) as request:
            quotas.fetch_claude()
        token.assert_called_once()
        url, headers = request.call_args.args
        self.assertEqual(url, "https://api.anthropic.com/api/oauth/usage")
        self.assertEqual(headers["Authorization"], "Bearer token")
        self.assertEqual(headers["anthropic-beta"], "oauth-2025-04-20")
        self.assertEqual(headers["Accept"], "application/json")

    def test_reads_only_explicitly_enabled_providers(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            config = home / ".config/codexbar/config.json"
            config.parent.mkdir(parents=True)
            config.write_text(json.dumps({"providers": [
                {"id": "codex", "enabled": True},
                {"id": "claude", "enabled": False},
                {"id": "grok", "enabled": True},
            ]}), encoding="utf-8")
            with patch.dict(os.environ, {"PATH": ""}):
                self.assertEqual(quotas.enabled_providers(home), ["codex", "grok"])

    def test_cli_aggregates_native_auth_and_antigravity_upstream(self) -> None:
        """Claude uses fixture, Codex/Grok missing auth stay native, Antigravity still upstream."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home = root / "home"
            bin_dir = root / "bin"
            config = home / ".config/codexbar/config.json"
            config.parent.mkdir(parents=True)
            config.write_text(json.dumps({"providers": [
                {"id": "claude", "enabled": True},
                {"id": "codex", "enabled": True},
                {"id": "grok", "enabled": True},
                {"id": "antigravity", "enabled": True},
            ]}), encoding="utf-8")
            credentials = home / ".claude/.credentials.json"
            credentials.parent.mkdir(parents=True)
            credentials.write_text(json.dumps({"claudeAiOauth": {"accessToken": "test"}}), encoding="utf-8")
            bin_dir.mkdir()
            upstream = bin_dir / "codexbar"
            upstream.write_text("#!" + os.sys.executable + "\n" + textwrap.dedent("""\
                import json, sys
                provider = sys.argv[sys.argv.index("--provider") + 1]
                print(json.dumps([{"provider": provider, "source": "upstream", "usage": {"primary": None}}]))
            """), encoding="utf-8")
            upstream.chmod(0o755)
            env = os.environ.copy()
            env.update({"HOME": str(home), "PATH": str(bin_dir), "KODEXBAR_QUOTAS_FIXTURE_429": "1"})
            result = subprocess.run(
                [os.sys.executable, str(ENGINE), "usage", "--format", "json", "--json-only", "--provider", "all"],
                env=env,
                text=True,
                capture_output=True,
                check=True,
            )
            entries = json.loads(result.stdout)
            self.assertEqual(
                [entry["provider"] for entry in entries],
                ["claude", "codex", "grok", "antigravity"],
            )
            self.assertIn("error", entries[0])
            self.assertEqual(entries[1]["error"]["category"], "authentication")
            self.assertEqual(entries[2]["error"]["category"], "authentication")
            self.assertEqual(entries[3]["source"], "upstream")
            self.assertNotIn(TEST_CODEX_TOKEN, result.stdout)
            self.assertNotIn(TEST_GROK_KEY, result.stdout)

    def test_missing_or_corrupt_claude_credentials_fallback_without_losing_other_providers(self) -> None:
        for credentials_text in (None, "{corrupt json"):
            with self.subTest(credentials_text=credentials_text), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                home = root / "home"
                bin_dir = root / "bin"
                config = home / ".config/codexbar/config.json"
                config.parent.mkdir(parents=True)
                config.write_text(json.dumps({"providers": [
                    {"id": "claude", "enabled": True},
                    {"id": "codex", "enabled": True},
                    {"id": "grok", "enabled": True},
                    {"id": "antigravity", "enabled": True},
                ]}), encoding="utf-8")
                if credentials_text is not None:
                    credentials = home / ".claude/.credentials.json"
                    credentials.parent.mkdir(parents=True)
                    credentials.write_text(credentials_text, encoding="utf-8")
                bin_dir.mkdir()
                upstream = bin_dir / "codexbar"
                upstream.write_text("#!" + os.sys.executable + "\n" + textwrap.dedent("""\
                    import json, sys
                    provider = sys.argv[sys.argv.index("--provider") + 1]
                    print(json.dumps([{"provider": provider, "source": "upstream", "usage": {"primary": None}}]))
                """), encoding="utf-8")
                upstream.chmod(0o755)
                env = os.environ.copy()
                env.update({"HOME": str(home), "PATH": str(bin_dir)})
                result = subprocess.run(
                    [os.sys.executable, str(ENGINE), "usage", "--format", "json", "--json-only", "--provider", "all"],
                    env=env,
                    text=True,
                    capture_output=True,
                    check=True,
                )
                entries = json.loads(result.stdout)
                self.assertEqual(
                    [entry["provider"] for entry in entries],
                    ["claude", "codex", "grok", "antigravity"],
                )
                # Claude falls back to companion (sanitized source). Codex/Grok stay native auth.
                # Antigravity is passthrough and keeps the companion source as-is.
                self.assertEqual(entries[0]["source"], "auto")
                self.assertEqual(entries[0]["engine"], "kodexbar")
                self.assertEqual(entries[1]["error"]["category"], "authentication")
                self.assertEqual(entries[2]["error"]["category"], "authentication")
                self.assertEqual(entries[3]["source"], "upstream")

    def test_missing_upstream_reports_not_installed(self) -> None:
        """Antigravity still depends on upstream when the companion CLI is absent."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home = root / "home"
            bin_dir = root / "bin"
            config = home / ".config/codexbar/config.json"
            config.parent.mkdir(parents=True)
            config.write_text(
                json.dumps({"providers": [{"id": "antigravity", "enabled": True}]}),
                encoding="utf-8",
            )
            bin_dir.mkdir()
            env = os.environ.copy()
            env.update({"HOME": str(home), "PATH": str(bin_dir)})
            result = subprocess.run(
                [os.sys.executable, str(ENGINE), "usage", "--format", "json", "--json-only", "--provider", "antigravity"],
                env=env,
                text=True,
                capture_output=True,
                check=True,
            )
        entry = json.loads(result.stdout)[0]
        self.assertEqual(entry["error"]["message"], "upstream codexbar is not installed")

    def test_help_names_the_providers_that_need_no_other_program(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "bin").mkdir()
            env = {"HOME": str(root / "home"), "PATH": str(root / "bin")}

            def run(*arguments: str) -> subprocess.CompletedProcess[str]:
                return subprocess.run(
                    [sys.executable, str(ENGINE), *arguments],
                    env=env, text=True, capture_output=True, check=False,
                )

            for arguments in (["--help"], ["-h"], ["usage", "--help"], ["cost", "-h"]):
                with self.subTest(arguments=arguments):
                    result = run(*arguments)
                    self.assertEqual((result.returncode, result.stdout, result.stderr), (0, quotas.HELP_TEXT, ""))
            listed = re.search(
                r"need no other program: (.+?)\. Every other provider, such as (.+?), needs the CodexBar CLI",
                " ".join(quotas.HELP_TEXT.split()),
            )
            self.assertIsNotNone(listed)
            alone, companion = (set(re.findall(r"[a-z]{3,}", group)) - {"and"} for group in listed.groups())
            self.assertEqual(alone | companion, quotas.SUPPORTED_PROVIDERS)
            # The help must agree with what a real read does without the companion.
            for provider in sorted(quotas.SUPPORTED_PROVIDERS):
                with self.subTest(provider=provider):
                    entries = json.loads(run("usage", "--json-only", "--provider", provider).stdout)
                    messages = [entry["error"]["message"] for entry in entries if entry.get("error")]
                    self.assertEqual("upstream codexbar is not installed" in messages, provider in companion)
            unknown = run("--unknown-option")
            self.assertEqual(unknown.returncode, 127)
            self.assertIn("upstream codexbar is not installed", unknown.stderr)

    def test_help_does_not_depend_on_the_installed_upstream(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            upstream = root / "bin" / "codexbar"
            upstream.parent.mkdir()
            # Like a build that needs a newer glibc: it is there, but it cannot start.
            upstream.write_text('#!/bin/sh\necho "called: $*"\nexit 1\n', encoding="utf-8")
            upstream.chmod(0o755)

            def run(*arguments: str) -> subprocess.CompletedProcess[str]:
                return subprocess.run(
                    [sys.executable, str(ENGINE), *arguments],
                    env={"HOME": str(root / "home"), "PATH": str(upstream.parent)},
                    text=True, capture_output=True, check=False,
                )

            for option in ("--help", "-h"):
                with self.subTest(option=option):
                    result = run(option)
                    self.assertEqual((result.returncode, result.stdout), (0, quotas.HELP_TEXT))
            # The help of a command still comes from upstream, which knows all its options.
            self.assertEqual(run("usage", "--help").stdout, "called: usage --help\n")

    def test_broken_upstream_reports_failed_without_exposing_output(self) -> None:
        cases = {
            "exit-nonzero": "raise SystemExit(7)",
            "invalid-json": "print('not json')",
        }
        for name, body in cases.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                home = root / "home"
                bin_dir = root / "bin"
                config = home / ".config/codexbar/config.json"
                config.parent.mkdir(parents=True)
                config.write_text(
                    json.dumps({"providers": [{"id": "antigravity", "enabled": True}]}),
                    encoding="utf-8",
                )
                bin_dir.mkdir()
                upstream = bin_dir / "codexbar"
                upstream.write_text(
                    "#!" + os.sys.executable + "\n" + body + "\n",
                    encoding="utf-8",
                )
                upstream.chmod(0o755)
                env = os.environ.copy()
                env.update({"HOME": str(home), "PATH": str(bin_dir)})
                result = subprocess.run(
                    [
                        os.sys.executable,
                        str(ENGINE),
                        "usage",
                        "--format",
                        "json",
                        "--json-only",
                        "--provider",
                        "antigravity",
                    ],
                    env=env,
                    text=True,
                    capture_output=True,
                    check=True,
                )
                entry = json.loads(result.stdout)[0]
                expected = (
                    "upstream codexbar exited with status 7"
                    if name == "exit-nonzero"
                    else "upstream codexbar returned invalid JSON at column 1"
                )
                self.assertEqual(entry["error"]["message"], expected)
                self.assertNotIn("not installed", entry["error"]["message"])
                self.assertNotIn("not json", entry["error"]["message"])
                self.assertEqual(entry["error"]["retryable"], name == "invalid-json")

    def test_nonzero_upstream_exit_preserves_provider_error_json(self) -> None:
        expected = [{
            "provider": "openai",
            "source": "auto",
            "error": {
                "kind": "provider",
                "message": "No available fetch strategy for openai.",
            },
        }]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home = root / "home"
            bin_dir = root / "bin"
            config = home / ".config/codexbar/config.json"
            config.parent.mkdir(parents=True)
            config.write_text(
                json.dumps({"providers": [{"id": "openai", "enabled": True}]}),
                encoding="utf-8",
            )
            bin_dir.mkdir()
            upstream = bin_dir / "codexbar"
            upstream.write_text(
                "#!" + os.sys.executable + "\n"
                + "import json\n"
                + "print(json.dumps(" + repr(expected) + "))\n"
                + "raise SystemExit(1)\n",
                encoding="utf-8",
            )
            upstream.chmod(0o755)
            env = os.environ.copy()
            env.update({"HOME": str(home), "PATH": str(bin_dir)})
            result = subprocess.run(
                [os.sys.executable, str(ENGINE), "usage", "--format", "json", "--json-only", "--provider", "openai"],
                env=env,
                text=True,
                capture_output=True,
                check=True,
            )
        entries = json.loads(result.stdout)
        self.assertEqual(
            entries,
            [{**expected[0], "profileId": "default"}],
        )
        self.assertNotEqual(entries[0]["error"]["message"], "upstream codexbar failed to provide usage data")

    def test_cost_is_empty_without_upstream(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            env = os.environ.copy()
            env["PATH"] = directory
            result = subprocess.run(
                [os.sys.executable, str(ENGINE), "cost", "--format", "json", "--json-only"],
                env=env,
                text=True,
                capture_output=True,
                check=True,
            )
        self.assertEqual(json.loads(result.stdout), [])

    def _cost_test_environment(
        self,
        root: Path,
        *,
        payload: object,
        delay_seconds: float = 0,
        fail: bool = False,
        with_systemd_run: bool = False,
        systemd_probe_fails: bool = False,
    ) -> tuple[dict[str, str], Path, Path]:
        """Create an upstream that records exact invocations outside the real home."""
        bin_dir = root / "bin"
        cache_root = root / "cache"
        calls_path = root / "cost-calls.jsonl"
        bin_dir.mkdir()
        upstream = bin_dir / "codexbar"
        upstream.write_text(
            "#!" + os.sys.executable + "\n"
            "import json, os, sys, time\n"
            "with open(os.environ['COST_CALLS'], 'a', encoding='utf-8') as handle:\n"
            "    handle.write(json.dumps(sys.argv[1:]) + '\\n')\n"
            "time.sleep(float(os.environ.get('COST_DELAY_SECONDS', '0')))\n"
            "if os.environ.get('COST_FAIL') == '1':\n"
            "    print('synthetic cost failure', file=sys.stderr)\n"
            "    raise SystemExit(1)\n"
            "print(os.environ['COST_PAYLOAD'])\n",
            encoding="utf-8",
        )
        upstream.chmod(0o755)
        if with_systemd_run:
            systemd_run = bin_dir / "systemd-run"
            systemd_run.write_text(
                "#!" + os.sys.executable + "\n"
                "import os, subprocess, sys\n"
                "arguments = sys.argv[1:]\n"
                "with open(os.environ['SYSTEMD_CALLS'], 'a', encoding='utf-8') as handle:\n"
                "    handle.write(__import__('json').dumps(arguments) + '\\n')\n"
                "separator = arguments.index('--')\n"
                "command = arguments[separator + 1:]\n"
                "if command[0].endswith('/true') or command[0] == 'true':\n"
                "    raise SystemExit(1 if os.environ.get('SYSTEMD_PROBE_FAIL') == '1' else 0)\n"
                "completed = subprocess.run(command, text=True, capture_output=True, check=False)\n"
                "sys.stdout.write(completed.stdout)\n"
                "sys.stderr.write(completed.stderr)\n"
                "raise SystemExit(completed.returncode)\n",
                encoding="utf-8",
            )
            systemd_run.chmod(0o755)
        env = os.environ.copy()
        env.update({
            "HOME": str(root / "home"),
            "PATH": str(bin_dir),
            "XDG_CACHE_HOME": str(cache_root),
            "COST_CALLS": str(calls_path),
            "COST_PAYLOAD": json.dumps(payload),
            "COST_DELAY_SECONDS": str(delay_seconds),
            "SYSTEMD_CALLS": str(root / "systemd-calls.jsonl"),
        })
        if fail:
            env["COST_FAIL"] = "1"
        else:
            env.pop("COST_FAIL", None)
        if systemd_probe_fails:
            env["SYSTEMD_PROBE_FAIL"] = "1"
        else:
            env.pop("SYSTEMD_PROBE_FAIL", None)
        return env, cache_root / "kodexbar-suite" / "cost.json", calls_path

    def _run_cost(self, env: dict[str, str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [os.sys.executable, str(ENGINE), "cost", "--format", "json", "--json-only"],
            env=env,
            text=True,
            capture_output=True,
            check=check,
        )

    def _wait_for_cost_calls(self, calls_path: Path, expected: int) -> list[list[str]]:
        deadline = time.monotonic() + 5
        calls: list[list[str]] = []
        while time.monotonic() < deadline:
            if calls_path.exists():
                calls = [json.loads(line) for line in calls_path.read_text(encoding="utf-8").splitlines()]
            if len(calls) >= expected:
                return calls
            time.sleep(0.05)
        self.fail(f"timed out waiting for {expected} upstream cost calls")

    def _wait_for_systemd_calls(self, root: Path, expected: int) -> list[list[str]]:
        calls_path = root / "systemd-calls.jsonl"
        deadline = time.monotonic() + 5
        calls: list[list[str]] = []
        while time.monotonic() < deadline:
            if calls_path.exists():
                calls = [json.loads(line) for line in calls_path.read_text(encoding="utf-8").splitlines()]
            if len(calls) >= expected:
                return calls
            time.sleep(0.05)
        self.fail(f"timed out waiting for {expected} systemd-run calls")

    def _incremental_fixture_home(self, root: Path) -> tuple[Path, Path, Path]:
        home = root / "home"
        codex = home / ".codex" / "sessions" / "2026" / "07" / "24" / "codex.jsonl"
        claude = home / ".claude" / "projects" / "synthetic" / "claude.jsonl"
        codex.parent.mkdir(parents=True)
        claude.parent.mkdir(parents=True)
        codex.write_text(
            (FIXTURES / "cost-incremental-codex.jsonl").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        claude.write_text(
            (FIXTURES / "cost-incremental-claude.jsonl").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        return home, codex, claude

    def test_incremental_scanner_extracts_real_codex_and_claude_shapes(self) -> None:
        anchor = quotas._incremental_timestamp("2026-07-24T07:59:00Z")
        assert anchor is not None
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home, _codex, claude_path = self._incremental_fixture_home(root)
            with claude_path.open("a", encoding="utf-8") as handle:
                handle.write("{unreadable\n")
            started = time.monotonic()
            state = quotas.refresh_cost_incremental_state(anchor, None, home=home, now=anchor + 600)
            elapsed = time.monotonic() - started
        aggregate = quotas._aggregate_incremental_contributions(state)
        codex = aggregate["codex"]["2026-07-24"]["gpt-synthetic"]
        claude = aggregate["claude"]["2026-07-24"]["claude-synthetic"]
        unknown = aggregate["claude"]["2026-07-24"]["claude-unknown"]
        self.assertEqual(
            codex,
            {
                "inputTokens": 160,
                "outputTokens": 30,
                "cacheReadTokens": 60,
                "cacheCreationTokens": 10,
                "totalTokens": 190,
            },
        )
        self.assertEqual(claude["totalTokens"], 120, "the final cumulative Claude chunk replaces the first")
        self.assertEqual(unknown["totalTokens"], 10)
        self.assertEqual(state["unreadableLines"], 1)
        self.assertLess(state["bytesRead"], 50 * 1024 * 1024)
        self.assertLess(elapsed, 5)

    def test_incremental_scanner_resumes_from_saved_offset(self) -> None:
        anchor = quotas._incremental_timestamp("2026-07-24T07:59:00Z")
        assert anchor is not None
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home, codex_path, _claude = self._incremental_fixture_home(root)
            first = quotas.refresh_cost_incremental_state(anchor, None, home=home, now=anchor + 600)
            first_offset = first["files"][str(codex_path)]["offset"]
            appended = json.dumps({
                "timestamp": "2026-07-24T08:04:00Z",
                "type": "event_msg",
                "payload": {
                    "type": "token_count",
                    "info": {
                        "total_token_usage": {
                            "input_tokens": 170,
                            "cached_input_tokens": 65,
                            "output_tokens": 35,
                        },
                        "last_token_usage": {
                            "input_tokens": 10,
                            "cached_input_tokens": 5,
                            "output_tokens": 5,
                        },
                    },
                },
            }) + "\n"
            with codex_path.open("a", encoding="utf-8") as handle:
                handle.write(appended)
            second = quotas.refresh_cost_incremental_state(anchor, first, home=home, now=anchor + 1200)
        file_state = second["files"][str(codex_path)]
        usage = quotas._aggregate_incremental_contributions(second)["codex"]["2026-07-24"]["gpt-synthetic"]
        self.assertEqual(first_offset + len(appended.encode()), file_state["offset"])
        self.assertEqual(usage["inputTokens"], 170)
        self.assertEqual(usage["outputTokens"], 35)
        self.assertLess(second["bytesRead"], 64 * 1024)

    def test_incremental_scanner_deduplicates_claude_rows_across_files(self) -> None:
        anchor = quotas._incremental_timestamp("2026-07-24T07:59:00Z")
        assert anchor is not None
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home, _codex, claude_path = self._incremental_fixture_home(root)
            duplicate = claude_path.with_name("claude-copy.jsonl")
            duplicate.write_text(claude_path.read_text(encoding="utf-8"), encoding="utf-8")
            state = quotas.refresh_cost_incremental_state(anchor, None, home=home, now=anchor + 600)
        aggregate = quotas._aggregate_incremental_contributions(state)
        claude = aggregate["claude"]["2026-07-24"]
        self.assertEqual(claude["claude-synthetic"]["totalTokens"], 120)
        self.assertEqual(claude["claude-unknown"]["totalTokens"], 10)
        self.assertEqual(len(state["claudeRows"]), 2)

    def test_incremental_scanner_detects_truncation_and_replaces_file_contribution(self) -> None:
        anchor = quotas._incremental_timestamp("2026-07-24T07:59:00Z")
        assert anchor is not None
        replacement = "\n".join([
            json.dumps({
                "timestamp": "2026-07-24T08:05:00Z",
                "type": "turn_context",
                "payload": {"model": "gpt-replaced"},
            }),
            json.dumps({
                "timestamp": "2026-07-24T08:05:01Z",
                "type": "event_msg",
                "payload": {
                    "type": "token_count",
                    "info": {
                        "total_token_usage": {
                            "input_tokens": 7,
                            "cached_input_tokens": 2,
                            "output_tokens": 3,
                        },
                        "last_token_usage": {
                            "input_tokens": 7,
                            "cached_input_tokens": 2,
                            "output_tokens": 3,
                        },
                    },
                },
            }),
        ]) + "\n"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home, codex_path, _claude = self._incremental_fixture_home(root)
            first = quotas.refresh_cost_incremental_state(anchor, None, home=home, now=anchor + 600)
            codex_path.write_text(replacement, encoding="utf-8")
            second = quotas.refresh_cost_incremental_state(anchor, first, home=home, now=anchor + 1200)
        models = quotas._aggregate_incremental_contributions(second)["codex"]["2026-07-24"]
        self.assertNotIn("gpt-synthetic", models)
        self.assertEqual(models["gpt-replaced"]["totalTokens"], 10)

    def test_incremental_rate_fit_uses_real_anchor_shape(self) -> None:
        known = [0.00001, 0.00002, 0.000003, 0.000015]
        usages = [
            (5000, 1000, 2000, 500),
            (4000, 2000, 3000, 100),
            (8000, 500, 1000, 2000),
            (3000, 3000, 4000, 600),
            (7000, 1500, 500, 1000),
            (2500, 2500, 6000, 300),
            (9000, 800, 1200, 700),
            (4500, 1800, 3500, 1200),
        ]
        daily = []
        for index, components in enumerate(usages, 1):
            usage = dict(zip(
                ("inputTokens", "outputTokens", "cacheReadTokens", "cacheCreationTokens"),
                components,
            ))
            total_tokens = sum(components)
            model_a_tokens = int(total_tokens * (0.35 + 0.05 * (index % 4)))
            model_b_tokens = total_tokens - model_a_tokens
            component_cost = sum(feature * rate for feature, rate in zip(components, known))
            unit_cost = component_cost / total_tokens
            breakdowns = [
                {
                    "modelName": "model-a",
                    "cost": unit_cost * model_a_tokens * 1.4,
                    "totalTokens": model_a_tokens,
                },
                {
                    "modelName": "model-b",
                    "cost": unit_cost * model_b_tokens * 0.7,
                    "totalTokens": model_b_tokens,
                },
            ]
            daily.append({
                "date": f"2026-07-{index:02d}",
                **usage,
                "totalTokens": total_tokens,
                "totalCost": sum(item["cost"] for item in breakdowns),
                "modelBreakdowns": breakdowns,
            })
        rates = quotas.fit_cost_rates_from_anchor([{"provider": "claude", "daily": daily}])
        self.assertEqual(rates["claude"]["__global__"]["kind"], "components")
        self.assertEqual(rates["claude"]["model-a"]["kind"], "scaled-components")
        self.assertEqual(rates["claude"]["model-b"]["kind"], "scaled-components")
        errors = []
        for day in daily:
            for breakdown in day["modelBreakdowns"]:
                share = breakdown["totalTokens"] / day["totalTokens"]
                usage = {
                    key: round(day[key] * share)
                    for key in (
                        "inputTokens",
                        "outputTokens",
                        "cacheReadTokens",
                        "cacheCreationTokens",
                    )
                }
                usage["totalTokens"] = sum(usage.values())
                _model, cost = quotas.incremental_usage_cost(
                    "claude",
                    breakdown["modelName"],
                    usage,
                    rates,
                )
                assert cost is not None
                errors.append(abs(cost - breakdown["cost"]) / breakdown["cost"])
        self.assertLess(max(errors), 0.001)

    def test_unknown_incremental_model_contributes_tokens_without_cost(self) -> None:
        usage = {
            "inputTokens": 10,
            "outputTokens": 5,
            "cacheReadTokens": 0,
            "cacheCreationTokens": 0,
            "totalTokens": 15,
        }
        model, cost = quotas.incremental_usage_cost(
            "codex",
            "gpt-unknown",
            usage,
            {"codex": {"gpt-known": {"kind": "effective", "total": 0.01}}},
        )
        self.assertEqual(model, "gpt-unknown")
        self.assertIsNone(cost)

    def test_incremental_composition_merges_anchor_day_and_recalculates_totals(self) -> None:
        anchor_time = quotas._incremental_timestamp("2026-07-24T07:59:00Z")
        assert anchor_time is not None
        anchor = [{
            "provider": "codex",
            "updatedAt": "2026-07-24T07:59:00Z",
            "daily": [{
                "date": "2026-07-24",
                "inputTokens": 100,
                "outputTokens": 10,
                "cacheReadTokens": 50,
                "totalTokens": 110,
                "totalCost": 1.0,
                "modelsUsed": ["gpt-known"],
                "modelBreakdowns": [{"modelName": "gpt-known", "totalTokens": 110, "cost": 1.0}],
            }],
            "totals": {
                "inputTokens": 100,
                "outputTokens": 10,
                "cacheReadTokens": 50,
                "totalTokens": 110,
                "totalCost": 1.0,
            },
            "sessionTokens": 110,
            "sessionCostUSD": 1.0,
            "last30DaysTokens": 110,
            "last30DaysCostUSD": 1.0,
        }]
        state = {
            "version": quotas.COST_INCREMENTAL_STATE_VERSION,
            "anchorFetchedAt": anchor_time,
            "refreshedAt": anchor_time + 900,
            "files": {
                "/synthetic": {
                    "provider": "codex",
                    "contributions": {
                        "2026-07-24": {
                            "gpt-known": {
                                "inputTokens": 40,
                                "outputTokens": 10,
                                "cacheReadTokens": 20,
                                "cacheCreationTokens": 0,
                                "totalTokens": 50,
                            },
                            "gpt-unknown": {
                                "inputTokens": 20,
                                "outputTokens": 0,
                                "cacheReadTokens": 0,
                                "cacheCreationTokens": 0,
                                "totalTokens": 20,
                            },
                        }
                    },
                }
            },
        }
        composed = quotas.compose_incremental_cost_payload(anchor, anchor_time, state)[0]
        today = composed["daily"][0]
        self.assertEqual(today["totalTokens"], 180)
        self.assertEqual(composed["sessionTokens"], 180)
        self.assertEqual(composed["last30DaysTokens"], 180)
        self.assertGreater(composed["sessionCostUSD"], 1.0)
        unknown = next(item for item in today["modelBreakdowns"] if item["modelName"] == "gpt-unknown")
        self.assertNotIn("cost", unknown)

    def test_incremental_composition_trims_history_and_preserves_codex_day_shape(self) -> None:
        anchor_time = quotas._incremental_timestamp("2026-07-24T07:59:00Z")
        assert anchor_time is not None
        old_day = {
            "date": "2026-07-23",
            "inputTokens": 10,
            "outputTokens": 2,
            "cacheReadTokens": 3,
            "totalTokens": 12,
            "totalCost": 0.1,
            "modelsUsed": ["gpt-known"],
            "modelBreakdowns": [{"modelName": "gpt-known", "totalTokens": 12, "cost": 0.1}],
        }
        anchor = [{
            "provider": "codex",
            "historyDays": 1,
            "daily": [old_day],
            "totals": {
                "inputTokens": 10,
                "outputTokens": 2,
                "cacheReadTokens": 3,
                "totalTokens": 12,
                "totalCost": 0.1,
            },
        }]
        state = {
            "version": quotas.COST_INCREMENTAL_STATE_VERSION,
            "anchorFetchedAt": anchor_time,
            "refreshedAt": anchor_time + 900,
            "files": {
                "/synthetic": {
                    "provider": "codex",
                    "contributions": {
                        "2026-07-24": {
                            "gpt-known": {
                                "inputTokens": 20,
                                "outputTokens": 5,
                                "cacheReadTokens": 8,
                                "cacheCreationTokens": 4,
                                "totalTokens": 25,
                            },
                        },
                    },
                },
            },
        }
        composed = quotas.compose_incremental_cost_payload(anchor, anchor_time, state)[0]
        self.assertEqual(len(composed["daily"]), 1)
        self.assertEqual(composed["daily"][0]["date"], "2026-07-24")
        self.assertNotIn("cacheCreationTokens", composed["daily"][0])
        self.assertEqual(composed["last30DaysTokens"], 25)
        self.assertEqual(composed["totals"]["totalTokens"], 25)

    def test_incremental_refresh_uses_persisted_state_while_cost_lock_is_taken(self) -> None:
        anchor_time = quotas._incremental_timestamp("2026-07-24T07:59:00Z")
        assert anchor_time is not None
        anchor = [{"provider": "codex", "daily": [], "totals": {}}]
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            state_path = quotas.cost_incremental_state_path(home)
            state = {
                "version": quotas.COST_INCREMENTAL_STATE_VERSION,
                "anchorFetchedAt": anchor_time,
                "refreshedAt": anchor_time,
                "files": {},
            }
            quotas.write_cost_incremental_state_atomic(state_path, state)
            _cache_path, lock_path = quotas.cost_cache_paths(home)
            lock = quotas.acquire_cost_lock(lock_path, blocking=False)
            assert lock is not None
            try:
                with patch.object(
                    quotas,
                    "refresh_cost_incremental_state",
                    side_effect=AssertionError("incremental scan must not run"),
                ):
                    composed = quotas.incremental_cost_payload(anchor, anchor_time, home=home)
            finally:
                quotas.release_cost_lock(lock)
        assert composed is not None
        self.assertEqual(composed[0]["daily"], [])
        self.assertEqual(composed[0]["updatedAt"], "2026-07-24T07:59:00Z")

    def test_corrupt_incremental_state_degrades_to_exact_anchor(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env, cache_path, calls_path = self._cost_test_environment(
                root,
                payload=[{"provider": "unused"}],
            )
            anchor = [{"provider": "codex", "daily": [], "totals": {}}]
            cache_path.parent.mkdir(parents=True)
            cache_path.write_text(
                json.dumps({"fetchedAt": time.time(), "payload": anchor}),
                encoding="utf-8",
            )
            (cache_path.parent / "cost-incremental.json").write_text("{broken", encoding="utf-8")
            result = self._run_cost(env)
        self.assertEqual(json.loads(result.stdout), anchor)
        self.assertFalse(calls_path.exists())

    def test_first_incremental_start_records_old_file_at_end_without_history_scan(self) -> None:
        anchor = quotas._incremental_timestamp("2026-07-24T07:59:00Z")
        assert anchor is not None
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home, codex_path, _claude = self._incremental_fixture_home(root)
            old = anchor - 1
            os.utime(codex_path, (old, old))
            state = quotas.refresh_cost_incremental_state(anchor, None, home=home, now=anchor + 600)
            file_size = codex_path.stat().st_size
        file_state = state["files"][str(codex_path)]
        self.assertEqual(file_state["offset"], file_size)
        self.assertEqual(file_state["contributions"], {})
        self.assertFalse(file_state["parser"]["seeded"])
        self.assertLessEqual(state["bytesRead"], 32 * 1024)

    def test_cost_fresh_cache_skips_upstream(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env, cache_path, calls_path = self._cost_test_environment(root, payload=[{"provider": "new"}])
            cache_path.parent.mkdir(parents=True)
            cache_path.write_text(json.dumps({"fetchedAt": time.time(), "payload": [{"provider": "cached"}]}), encoding="utf-8")
            result = self._run_cost(env)
        self.assertEqual(json.loads(result.stdout), [{"provider": "cached"}])
        self.assertFalse(calls_path.exists())

    def test_cost_anchor_younger_than_6_hours_never_runs_upstream(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env, cache_path, calls_path = self._cost_test_environment(root, payload=[{"provider": "new"}])
            cache_path.parent.mkdir(parents=True)
            cache_path.write_text(
                json.dumps({
                    "fetchedAt": time.time() - quotas.COST_ANCHOR_TTL_SECONDS + 1,
                    "payload": [{"provider": "cached"}],
                }),
                encoding="utf-8",
            )
            result = self._run_cost(env)
        self.assertEqual(json.loads(result.stdout), [{"provider": "cached"}])
        self.assertFalse(calls_path.exists())

    def test_cost_day_old_anchor_returns_immediately_and_refreshes_in_background(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env, cache_path, calls_path = self._cost_test_environment(
                root, payload=[{"provider": "new"}], delay_seconds=0.5,
            )
            cache_path.parent.mkdir(parents=True)
            cache_path.write_text(
                json.dumps({"fetchedAt": time.time() - quotas.COST_ANCHOR_TTL_SECONDS - 1, "payload": [{"provider": "old"}]}),
                encoding="utf-8",
            )
            started = time.monotonic()
            result = self._run_cost(env)
            elapsed = time.monotonic() - started
            self._wait_for_cost_calls(calls_path, 1)
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                cached = json.loads(cache_path.read_text(encoding="utf-8"))
                if cached["payload"] == [{"provider": "new"}]:
                    break
                time.sleep(0.05)
            else:
                self.fail("background cost refresh did not update the cache")
        self.assertEqual(json.loads(result.stdout), [{"provider": "old"}])
        self.assertLess(elapsed, 0.4)

    def test_cost_without_cache_runs_upstream_and_writes_atomic_cache(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            payload = [{"provider": "codex", "totalCost": 1.25}]
            env, cache_path, calls_path = self._cost_test_environment(root, payload=payload)
            result = self._run_cost(env)
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            temporary_files = list(cache_path.parent.glob(".cost.*.tmp"))
            calls = self._wait_for_cost_calls(calls_path, 1)
        self.assertEqual(json.loads(result.stdout), payload)
        self.assertEqual(calls, [["cost", "--format", "json", "--json-only"]])
        self.assertIsInstance(cached["fetchedAt"], (int, float))
        self.assertEqual(cached["payload"], payload)
        self.assertEqual(temporary_files, [])

    def test_cost_upstream_failure_keeps_stale_cache(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env, cache_path, calls_path = self._cost_test_environment(root, payload=[], fail=True)
            old_payload = [{"provider": "old"}]
            cache_path.parent.mkdir(parents=True)
            cache_path.write_text(
                json.dumps({"fetchedAt": time.time() - quotas.COST_ANCHOR_TTL_SECONDS - 1, "payload": old_payload}),
                encoding="utf-8",
            )
            result = self._run_cost(env)
            self._wait_for_cost_calls(calls_path, 1)
            time.sleep(0.1)
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
        self.assertEqual(json.loads(result.stdout), old_payload)
        self.assertEqual(cached["payload"], old_payload)

    def test_cost_background_lock_allows_only_one_upstream_scan(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env, cache_path, calls_path = self._cost_test_environment(
                root, payload=[{"provider": "new"}], delay_seconds=0.6,
            )
            cache_path.parent.mkdir(parents=True)
            cache_path.write_text(
                json.dumps({"fetchedAt": time.time() - quotas.COST_ANCHOR_TTL_SECONDS - 1, "payload": [{"provider": "old"}]}),
                encoding="utf-8",
            )
            self._run_cost(env)
            self._wait_for_cost_calls(calls_path, 1)
            second = self._run_cost(env)
            time.sleep(0.8)
            calls = [json.loads(line) for line in calls_path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(json.loads(second.stdout), [{"provider": "old"}])
        self.assertEqual(calls, [["cost", "--format", "json", "--json-only"]])

    def test_cost_falls_back_to_niced_direct_process_without_systemd_run(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            payload = [{"provider": "direct"}]
            env, _cache_path, calls_path = self._cost_test_environment(root, payload=payload)
            result = self._run_cost(env)
            calls = self._wait_for_cost_calls(calls_path, 1)
        self.assertEqual(json.loads(result.stdout), payload)
        self.assertEqual(calls, [["cost", "--format", "json", "--json-only"]])

    def test_cost_uses_viable_systemd_scope_with_exact_properties(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            payload = [{"provider": "scoped"}]
            env, _cache_path, calls_path = self._cost_test_environment(
                root, payload=payload, with_systemd_run=True,
            )
            result = self._run_cost(env)
            cost_calls = self._wait_for_cost_calls(calls_path, 1)
            scope_calls = self._wait_for_systemd_calls(root, 2)
        true_command = "/bin/true" if os.path.isfile("/bin/true") else "true"
        expected_prefix = [
            "--user", "--scope", "--quiet", "--collect",
            "-p", "MemoryHigh=512M",
            "-p", "MemoryMax=2G",
            "-p", "IOWeight=20",
            "--",
        ]
        self.assertEqual(json.loads(result.stdout), payload)
        self.assertEqual(scope_calls[0], [*expected_prefix, true_command])
        self.assertEqual(
            scope_calls[1],
            [*expected_prefix, str(root / "bin" / "codexbar"), "cost", "--format", "json", "--json-only"],
        )
        self.assertNotIn("--pipe", scope_calls[1])
        self.assertNotIn("--wait", scope_calls[1])
        self.assertFalse(any(argument == "Nice=10" for argument in scope_calls[1]))
        self.assertEqual(cost_calls, [["cost", "--format", "json", "--json-only"]])

    def test_cost_uses_direct_once_when_systemd_scope_probe_fails(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            payload = [{"provider": "direct-after-probe"}]
            env, _cache_path, calls_path = self._cost_test_environment(
                root, payload=payload, with_systemd_run=True, systemd_probe_fails=True,
            )
            result = self._run_cost(env)
            cost_calls = self._wait_for_cost_calls(calls_path, 1)
            scope_calls = self._wait_for_systemd_calls(root, 1)
        self.assertEqual(json.loads(result.stdout), payload)
        self.assertEqual(len(scope_calls), 1)
        self.assertEqual(cost_calls, [["cost", "--format", "json", "--json-only"]])

    def test_cost_scope_failure_never_retries_upstream_directly(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env, _cache_path, calls_path = self._cost_test_environment(
                root, payload=[], fail=True, with_systemd_run=True,
            )
            result = self._run_cost(env, check=False)
            cost_calls = self._wait_for_cost_calls(calls_path, 1)
            scope_calls = self._wait_for_systemd_calls(root, 2)
        self.assertEqual(result.returncode, 1)
        self.assertIn("upstream cost scan failed", result.stderr)
        self.assertEqual(len(scope_calls), 2)
        self.assertEqual(cost_calls, [["cost", "--format", "json", "--json-only"]])

    def test_noncanonical_cost_arguments_delegate_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            upstream = bin_dir / "codexbar"
            upstream.write_text(
                "#!" + os.sys.executable + "\nimport json, sys\nprint(json.dumps(sys.argv[1:]))\n",
                encoding="utf-8",
            )
            upstream.chmod(0o755)
            env = os.environ.copy()
            env["PATH"] = str(bin_dir)
            result = subprocess.run(
                [os.sys.executable, str(ENGINE), "cost", "--format", "json", "--pretty"],
                env=env,
                text=True,
                capture_output=True,
                check=True,
            )
        self.assertEqual(json.loads(result.stdout), ["cost", "--format", "json", "--pretty"])

    def test_unknown_usage_combination_delegates_whole_call(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            upstream = bin_dir / "codexbar"
            upstream.write_text("#!" + os.sys.executable + "\nimport json, sys\nprint(json.dumps(sys.argv[1:]))\n", encoding="utf-8")
            upstream.chmod(0o755)
            env = os.environ.copy()
            env["PATH"] = str(bin_dir)
            result = subprocess.run(
                [os.sys.executable, str(ENGINE), "usage", "--status"],
                env=env,
                text=True,
                capture_output=True,
                check=True,
            )
        self.assertEqual(json.loads(result.stdout), ["usage", "--status"])

    def _synthetic_env(self, root: Path, *, with_upstream: bool = False, with_claude_credentials: bool = False) -> dict[str, str]:
        """HOME and PATH that never touch the real home or real provider CLIs/browsers."""
        home = root / "home"
        bin_dir = root / "bin"
        home.mkdir(parents=True, exist_ok=True)
        bin_dir.mkdir(parents=True, exist_ok=True)
        if with_upstream:
            upstream = bin_dir / "codexbar"
            upstream.write_text(
                "#!" + os.sys.executable + "\n"
                "import json, sys\n"
                "print(json.dumps({\"delegated\": sys.argv[1:]}))\n",
                encoding="utf-8",
            )
            upstream.chmod(0o755)
        if with_claude_credentials:
            credentials = home / ".claude" / ".credentials.json"
            credentials.parent.mkdir(parents=True)
            credentials.write_text(
                json.dumps({"claudeAiOauth": {"accessToken": "synthetic-token"}}),
                encoding="utf-8",
            )
        env = os.environ.copy()
        env.update({"HOME": str(home), "PATH": str(bin_dir)})
        # Drop variables that could pull real tooling into subprocesses.
        for key in ("BROWSER", "DISPLAY", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR"):
            env.pop(key, None)
        return env

    def test_malformed_config_keeps_native_codex_grok(self) -> None:
        """Malformed config must not whole-delegate codex/grok (that was the H3 bug)."""
        cases = {
            "invalid-json": "{not json",
            "no-providers-array": json.dumps({"other": True}),
            "root-array": "[]",
            "root-null": "null",
        }
        for name, body in cases.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                env = self._synthetic_env(root, with_upstream=True)
                home = Path(env["HOME"])
                bin_dir = Path(env["PATH"])
                log_path = bin_dir / "upstream-calls.log"
                # Recording upstream: only antigravity/unknowns should hit it for codex/grok absence.
                upstream = bin_dir / "codexbar"
                upstream.write_text(
                    "#!" + os.sys.executable + "\n"
                    + textwrap.dedent(f"""\
                        import json, sys
                        from pathlib import Path
                        log = Path({str(log_path)!r})
                        provider = "unknown"
                        if "--provider" in sys.argv:
                            provider = sys.argv[sys.argv.index("--provider") + 1]
                        with log.open("a", encoding="utf-8") as handle:
                            handle.write(provider + "\\n")
                        print(json.dumps([{{"provider": provider, "source": "upstream", "usage": {{"primary": None}}}}]))
                    """),
                    encoding="utf-8",
                )
                upstream.chmod(0o755)
                config = home / ".config" / "codexbar" / "config.json"
                config.parent.mkdir(parents=True)
                config.write_text(body, encoding="utf-8")
                result = subprocess.run(
                    [os.sys.executable, str(ENGINE), "usage", "--format", "json", "--json-only", "--provider", "all"],
                    env=env,
                    text=True,
                    capture_output=True,
                    check=True,
                )
                entries = json.loads(result.stdout)
                self.assertIsInstance(entries, list)
                by_provider = {entry["provider"]: entry for entry in entries}
                self.assertIn("codex", by_provider)
                self.assertIn("grok", by_provider)
                self.assertEqual(by_provider["codex"]["error"]["category"], "authentication")
                self.assertEqual(by_provider["grok"]["error"]["category"], "authentication")
                if log_path.is_file():
                    called = log_path.read_text(encoding="utf-8").split()
                    self.assertNotIn("codex", called)
                    self.assertNotIn("grok", called)

    def test_missing_config_with_upstream_keeps_native_codex_grok(self) -> None:
        """No config + upstream: codex/grok re-login natively, zero codex/grok upstream calls."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = self._synthetic_env(root, with_upstream=True)
            home = Path(env["HOME"])
            bin_dir = Path(env["PATH"])
            log_path = bin_dir / "upstream-calls.log"
            upstream = bin_dir / "codexbar"
            upstream.write_text(
                "#!" + os.sys.executable + "\n"
                + textwrap.dedent(f"""\
                    import json, sys
                    from pathlib import Path
                    log = Path({str(log_path)!r})
                    provider = "unknown"
                    if "--provider" in sys.argv:
                        provider = sys.argv[sys.argv.index("--provider") + 1]
                    with log.open("a", encoding="utf-8") as handle:
                        handle.write(provider + "\\n")
                    print(json.dumps([{{"provider": provider, "source": "upstream", "usage": {{"primary": None}}}}]))
                """),
                encoding="utf-8",
            )
            upstream.chmod(0o755)

            # Explicit codex without credentials: re-login, stub never called for codex.
            codex_result = subprocess.run(
                [os.sys.executable, str(ENGINE), "usage", "--format", "json", "--json-only", "--provider", "codex"],
                env=env,
                text=True,
                capture_output=True,
                check=True,
            )
            codex_entry = json.loads(codex_result.stdout)[0]
            self.assertEqual(codex_entry["provider"], "codex")
            self.assertEqual(codex_entry["error"]["category"], "authentication")
            self.assertIn("codex", codex_entry["error"]["message"].lower())
            self.assertFalse(log_path.exists() or (log_path.is_file() and "codex" in log_path.read_text(encoding="utf-8")))

            # Explicit grok likewise.
            grok_result = subprocess.run(
                [os.sys.executable, str(ENGINE), "usage", "--format", "json", "--json-only", "--provider", "grok"],
                env=env,
                text=True,
                capture_output=True,
                check=True,
            )
            grok_entry = json.loads(grok_result.stdout)[0]
            self.assertEqual(grok_entry["error"]["category"], "authentication")
            if log_path.is_file():
                self.assertNotIn("grok", log_path.read_text(encoding="utf-8"))

            # --provider all still walks native codex/grok (no whole-call argv dump).
            all_result = subprocess.run(
                [os.sys.executable, str(ENGINE), "usage", "--format", "json", "--json-only", "--provider", "all"],
                env=env,
                text=True,
                capture_output=True,
                check=True,
            )
            all_entries = json.loads(all_result.stdout)
            self.assertIsInstance(all_entries, list)
            by_provider = {entry["provider"]: entry for entry in all_entries}
            self.assertEqual(by_provider["codex"]["error"]["category"], "authentication")
            self.assertEqual(by_provider["grok"]["error"]["category"], "authentication")
            if log_path.is_file():
                called = log_path.read_text(encoding="utf-8").split()
                self.assertNotIn("codex", called)
                self.assertNotIn("grok", called)

    def test_missing_config_without_upstream_uses_claude_when_credentials_exist(self) -> None:
        """Matrix row 4: no config, no upstream, Claude credentials enable auto-config Claude."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = self._synthetic_env(root, with_claude_credentials=True)
            env["KODEXBAR_QUOTAS_FIXTURE_429"] = "1"
            # Auto-config detects Claude credentials and enables only Claude.
            result = subprocess.run(
                [os.sys.executable, str(ENGINE), "usage", "--format", "json", "--json-only", "--provider", "all"],
                env=env,
                text=True,
                capture_output=True,
                check=True,
            )
            entries = json.loads(result.stdout)
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0]["provider"], "claude")
            self.assertEqual(entries[0]["engine"], "kodexbar")
            self.assertIn("rate limiting", entries[0]["error"]["message"])

            claude_only = subprocess.run(
                [os.sys.executable, str(ENGINE), "usage", "--format", "json", "--json-only", "--provider", "claude"],
                env=env,
                text=True,
                capture_output=True,
                check=True,
            )
            claude_entries = json.loads(claude_only.stdout)
            self.assertEqual(claude_entries[0]["provider"], "claude")
            self.assertIn("rate limiting", claude_entries[0]["error"]["message"])

            grok = subprocess.run(
                [os.sys.executable, str(ENGINE), "usage", "--format", "json", "--json-only", "--provider", "grok"],
                env=env,
                text=True,
                capture_output=True,
                check=True,
            )
            grok_entry = json.loads(grok.stdout)[0]
            self.assertEqual(grok_entry["error"]["category"], "authentication")
            self.assertIn("grok login", grok_entry["error"]["message"].lower())

    def test_missing_config_without_upstream_or_claude_emits_first_run_guidance(self) -> None:
        """Matrix row 5: no config, no upstream, no usable Claude credentials -> guidance error."""
        credential_cases = {
            "absent": None,
            "root-array": "[]",
            "oauth-not-object": json.dumps({"claudeAiOauth": "bad"}),
        }
        for name, credentials_body in credential_cases.items():
            with self.subTest(credentials=name), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                env = self._synthetic_env(root)
                if credentials_body is not None:
                    credentials = Path(env["HOME"]) / ".claude" / ".credentials.json"
                    credentials.parent.mkdir(parents=True)
                    credentials.write_text(credentials_body, encoding="utf-8")
                result = subprocess.run(
                    [os.sys.executable, str(ENGINE), "usage", "--format", "json", "--json-only", "--provider", "all"],
                    env=env,
                    text=True,
                    capture_output=True,
                    check=True,
                )
                entries = json.loads(result.stdout)
                self.assertEqual(len(entries), 1)
                entry = entries[0]
                self.assertEqual(entry["provider"], "claude")
                self.assertEqual(entry["error"]["kind"], "provider")
                self.assertEqual(entry["error"]["category"], "authentication")
                self.assertEqual(entry["error"]["message"], quotas.FIRST_RUN_CLAUDE_GUIDANCE)
                self.assertIn("Claude Code", entry["error"]["message"])
                self.assertIn("config.json", entry["error"]["message"])

                # Explicit non-Claude provider still reports the honest upstream-missing fallback.
                grok = subprocess.run(
                    [os.sys.executable, str(ENGINE), "usage", "--format", "json", "--json-only", "--provider", "grok"],
                    env=env,
                    text=True,
                    capture_output=True,
                    check=True,
                )
                grok_entry = json.loads(grok.stdout)[0]
                self.assertEqual(grok_entry["error"]["category"], "authentication")
                self.assertIn("grok login", grok_entry["error"]["message"].lower())

    # --- Auto-config first-run matrix (brainless): synthetic HOME/PATH only, never real HOME/CLIs ---

    def _place_fake_cli(self, bin_dir: Path, name: str) -> None:
        path = bin_dir / name
        path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        path.chmod(0o755)

    def test_auto_config_detection_helpers_are_local_and_pure(self) -> None:
        """Detection uses only HOME layout and PATH names (no network)."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home = root / "home"
            bin_dir = root / "bin"
            home.mkdir()
            bin_dir.mkdir()
            env_path = str(bin_dir)
            with patch.dict(os.environ, {"HOME": str(home), "PATH": env_path}, clear=False):
                self.assertFalse(quotas.detect_claude_installed(home))
                self.assertFalse(quotas.detect_codex_installed(home))
                self.assertFalse(quotas.detect_grok_installed(home))
                self.assertFalse(quotas.detect_antigravity_installed(home))
                self.assertFalse(quotas.detect_opencodego_installed(home))
                self.assertFalse(quotas.detect_hermes_installed(home))
                self.assertFalse(quotas.detect_devin_installed(home))

                credentials = home / ".claude" / ".credentials.json"
                credentials.parent.mkdir(parents=True)
                credentials.write_text(
                    json.dumps({"claudeAiOauth": {"accessToken": "tok"}}),
                    encoding="utf-8",
                )
                self.assertTrue(quotas.detect_claude_installed(home))

                (home / ".codex").mkdir()
                (home / ".codex" / "auth.json").write_text("{}", encoding="utf-8")
                self.assertTrue(quotas.detect_codex_installed(home))

                (home / ".grok").mkdir()
                self.assertTrue(quotas.detect_grok_installed(home))

                self._place_fake_cli(bin_dir, "agy")
                self.assertTrue(quotas.detect_antigravity_installed(home))

                opencode_auth = home / ".local" / "share" / "opencode" / "auth.json"
                opencode_auth.parent.mkdir(parents=True)
                opencode_auth.write_text(
                    json.dumps({"opencode-go": {"type": "oauth", "key": "synthetic-opencode-key"}}),
                    encoding="utf-8",
                )
                self.assertTrue(quotas.detect_opencodego_installed(home))

                hermes_auth = home / ".hermes" / "auth.json"
                hermes_auth.parent.mkdir(parents=True)
                hermes_auth.write_text(
                    json.dumps({"providers": {"nous": {"access_token": TEST_HERMES_TOKEN}}}),
                    encoding="utf-8",
                )
                self.assertTrue(quotas.detect_hermes_installed(home))

                devin_auth = home / ".local" / "share" / "devin" / "credentials.toml"
                devin_auth.parent.mkdir(parents=True)
                devin_auth.write_text(
                    f'windsurf_api_key = "{TEST_DEVIN_KEY}"\n',
                    encoding="utf-8",
                )
                self.assertTrue(quotas.detect_devin_installed(home))

                # PATH-only signals (no home side effects beyond what we set).
                self._place_fake_cli(bin_dir, "claude")
                self._place_fake_cli(bin_dir, "codex")
                self._place_fake_cli(bin_dir, "grok")
                self._place_fake_cli(bin_dir, "antigravity")
                self._place_fake_cli(bin_dir, "hermes")
                self._place_fake_cli(bin_dir, "devin")
                empty_home = root / "empty-home"
                empty_home.mkdir()
                self.assertTrue(quotas.detect_claude_installed(empty_home))
                self.assertTrue(quotas.detect_codex_installed(empty_home))
                self.assertTrue(quotas.detect_grok_installed(empty_home))
                self.assertTrue(quotas.detect_antigravity_installed(empty_home))
                self.assertTrue(quotas.detect_hermes_installed(empty_home))
                self.assertTrue(quotas.detect_devin_installed(empty_home))

    def test_build_auto_config_includes_version_and_nine_ids(self) -> None:
        payload = quotas.build_auto_config({
            "claude": True,
            "codex": False,
            "grok": True,
            "antigravity": False,
            "opencodego": True,
            "cursor": True,
            "hermes": True,
            "devin": True,
        })
        self.assertEqual(payload["version"], 1)
        self.assertEqual(
            [item["id"] for item in payload["providers"]],
            ["claude", "codex", "grok", "antigravity", "opencodego", "cursor", "hermes", "devin", "muse"],
        )
        self.assertEqual(
            [item["enabled"] for item in payload["providers"]],
            [True, False, True, False, True, True, True, True, False],
        )

    def test_existing_config_adds_detected_opencodego_without_writing_config(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home = root / "home"
            config = home / ".config/codexbar/config.json"
            auth = home / ".local/share/opencode/auth.json"
            config.parent.mkdir(parents=True)
            auth.parent.mkdir(parents=True)
            config.write_text(json.dumps({"providers": [
                {"id": "claude", "enabled": True},
                {"id": "codex", "enabled": True},
            ]}), encoding="utf-8")
            auth.write_text(
                json.dumps({"opencode-go": {"type": "oauth", "key": "synthetic-opencode-key"}}),
                encoding="utf-8",
            )
            original = config.read_text(encoding="utf-8")

            with patch.dict(os.environ, {"PATH": ""}):
                self.assertEqual(quotas.enabled_providers(home), ["claude", "codex", "opencodego"])
            self.assertEqual(config.read_text(encoding="utf-8"), original)

    def test_explicitly_disabled_opencodego_stays_disabled(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            config = home / ".config/codexbar/config.json"
            auth = home / ".local/share/opencode/auth.json"
            config.parent.mkdir(parents=True)
            auth.parent.mkdir(parents=True)
            config.write_text(json.dumps({"providers": [
                {"id": "claude", "enabled": True},
                {"id": "opencodego", "enabled": False},
            ]}), encoding="utf-8")
            auth.write_text(
                json.dumps({"opencode-go": {"type": "oauth", "key": "synthetic-opencode-key"}}),
                encoding="utf-8",
            )

            with patch.dict(os.environ, {"PATH": ""}):
                self.assertEqual(quotas.enabled_providers(home), ["claude"])

    def test_opencodego_normalizes_subscription_identity_without_changing_limits(self) -> None:
        fixture = json.loads((FIXTURES / "opencodego-widget-entry.json").read_text(encoding="utf-8"))
        entry = quotas.normalize_opencodego_entry(fixture)
        self.assertEqual(entry["usage"]["identity"], {
            "providerID": "opencodego",
            "loginMethod": "OpenCode Go",
        })
        self.assertEqual(entry["usage"]["primary"]["usedPercent"], 1.9)
        self.assertEqual(entry["usage"]["secondary"]["usedPercent"], 7.1)
        self.assertEqual(entry["usage"]["tertiary"]["usedPercent"], 3.5)

    def test_existing_config_is_never_overwritten_byte_for_byte(self) -> None:
        """Config present (valid): remains intact after a full usage invoke."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = self._synthetic_env(root)
            home = Path(env["HOME"])
            config = home / ".config" / "codexbar" / "config.json"
            config.parent.mkdir(parents=True)
            original = '{"version":1,"providers":[{"id":"codex","enabled":true}]}\n'
            config.write_text(original, encoding="utf-8")
            # Detection would otherwise try to enable other providers if we rewrote.
            self._place_fake_cli(Path(env["PATH"]), "claude")
            self._place_fake_cli(Path(env["PATH"]), "grok")
            result = subprocess.run(
                [os.sys.executable, str(ENGINE), "usage", "--format", "json", "--json-only", "--provider", "all"],
                env=env,
                text=True,
                capture_output=True,
                check=True,
            )
            self.assertEqual(config.read_text(encoding="utf-8"), original)
            # Output remains parseable JSON and only reflects the existing enabled list.
            entries = json.loads(result.stdout)
            self.assertEqual([entry["provider"] for entry in entries], ["codex"])

    def test_malformed_existing_config_is_not_repaired_or_overwritten(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = self._synthetic_env(root, with_upstream=True)
            home = Path(env["HOME"])
            config = home / ".config" / "codexbar" / "config.json"
            config.parent.mkdir(parents=True)
            original = "{not-valid-json"
            config.write_text(original, encoding="utf-8")
            self._place_fake_cli(Path(env["PATH"]), "claude")
            subprocess.run(
                [os.sys.executable, str(ENGINE), "usage", "--format", "json", "--json-only", "--provider", "all"],
                env=env,
                text=True,
                capture_output=True,
                check=True,
            )
            self.assertEqual(config.read_text(encoding="utf-8"), original)

    def test_auto_config_generates_versioned_json_for_detected_clis(self) -> None:
        """Config absent + CLIs detected → atomic write with version 1 and enabled only for detected."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = self._synthetic_env(root)
            home = Path(env["HOME"])
            bin_dir = Path(env["PATH"])
            self._place_fake_cli(bin_dir, "claude")
            self._place_fake_cli(bin_dir, "codex")
            # grok via home directory signal
            (home / ".grok").mkdir()
            # antigravity not present

            result = subprocess.run(
                [os.sys.executable, str(ENGINE), "usage", "--format", "json", "--json-only", "--provider", "all"],
                env=env,
                text=True,
                capture_output=True,
                check=True,
            )
            config_path = home / ".config" / "codexbar" / "config.json"
            self.assertTrue(config_path.is_file())
            raw = config_path.read_text(encoding="utf-8")
            # Literal acceptance: generated JSON includes version 1 (stdlib dumps uses ": ").
            self.assertIn('"version": 1', raw)
            payload = json.loads(raw)
            self.assertEqual(payload["version"], 1)
            by_id = {item["id"]: item["enabled"] for item in payload["providers"]}
            self.assertEqual(
                by_id,
                {"claude": True, "codex": True, "grok": True, "antigravity": False, "opencodego": False, "cursor": False, "hermes": False, "devin": False, "muse": False},
            )
            # Normal path: only detected/enabled providers are queried.
            entries = json.loads(result.stdout)
            self.assertEqual(
                sorted(entry["provider"] for entry in entries),
                ["claude", "codex", "grok"],
            )
            # Codex/Grok native auth fails honestly without credentials (no upstream install).
            by_provider = {entry["provider"]: entry for entry in entries}
            self.assertEqual(by_provider["codex"]["error"]["category"], "authentication")
            self.assertIn("codex", by_provider["codex"]["error"]["message"].lower())
            self.assertEqual(by_provider["grok"]["error"]["category"], "authentication")
            self.assertIn("grok login", by_provider["grok"]["error"]["message"].lower())
            # stdout must stay pure JSON (auto-config is silent).
            self.assertEqual(result.stderr.strip(), "")

    def test_auto_config_zero_clis_writes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = self._synthetic_env(root)
            home = Path(env["HOME"])
            config_path = home / ".config" / "codexbar" / "config.json"
            result = subprocess.run(
                [os.sys.executable, str(ENGINE), "usage", "--format", "json", "--json-only", "--provider", "all"],
                env=env,
                text=True,
                capture_output=True,
                check=True,
            )
            self.assertFalse(config_path.exists())
            entries = json.loads(result.stdout)
            self.assertEqual(entries[0]["error"]["message"], quotas.FIRST_RUN_CLAUDE_GUIDANCE)

    def test_auto_config_write_failure_does_not_break_call(self) -> None:
        """If the config directory cannot be created/written, keep absent-config behavior."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = self._synthetic_env(root)
            home = Path(env["HOME"])
            bin_dir = Path(env["PATH"])
            self._place_fake_cli(bin_dir, "codex")
            # Block writing config: create a file where the config directory should be.
            blocker = home / ".config"
            blocker.write_text("not-a-directory", encoding="utf-8")
            result = subprocess.run(
                [os.sys.executable, str(ENGINE), "usage", "--format", "json", "--json-only", "--provider", "all"],
                env=env,
                text=True,
                capture_output=True,
                check=True,
            )
            # No config.json created under the blocked tree.
            self.assertFalse((home / ".config" / "codexbar" / "config.json").exists())
            # Call still succeeds with the legacy absent-config guidance (codex on PATH is not
            # credentials for Claude, and write failed so enabled list was never established).
            entries = json.loads(result.stdout)
            self.assertEqual(entries[0]["provider"], "claude")
            self.assertEqual(entries[0]["error"]["message"], quotas.FIRST_RUN_CLAUDE_GUIDANCE)

    def test_auto_config_codex_auth_json_without_cli_enables_codex(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = self._synthetic_env(root)
            home = Path(env["HOME"])
            auth = home / ".codex" / "auth.json"
            auth.parent.mkdir(parents=True)
            auth.write_text("{}", encoding="utf-8")
            result = subprocess.run(
                [os.sys.executable, str(ENGINE), "usage", "--format", "json", "--json-only", "--provider", "all"],
                env=env,
                text=True,
                capture_output=True,
                check=True,
            )
            payload = json.loads((home / ".config" / "codexbar" / "config.json").read_text(encoding="utf-8"))
            self.assertEqual(payload["version"], 1)
            self.assertEqual(
                {item["id"]: item["enabled"] for item in payload["providers"]},
                {"claude": False, "codex": True, "grok": False, "antigravity": False, "opencodego": False, "cursor": False, "hermes": False, "devin": False, "muse": False},
            )
            entries = json.loads(result.stdout)
            self.assertEqual([entry["provider"] for entry in entries], ["codex"])
            self.assertEqual(entries[0]["error"]["category"], "authentication")
            self.assertEqual(entries[0]["error"]["message"], quotas.CODEX_AUTH_RELOGIN)

    def test_write_auto_config_exclusive_concurrent_publish(self) -> None:
        """Two concurrent publishers: only one wins, the loser never alters winner content."""
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "config.json"
            payload_a = quotas.build_auto_config(
                {"claude": True, "codex": False, "grok": False, "antigravity": False}
            )
            payload_b = quotas.build_auto_config(
                {"claude": False, "codex": True, "grok": False, "antigravity": False}
            )
            barrier = threading.Barrier(2)
            outcomes: list[tuple[str, bool]] = []
            lock = threading.Lock()

            def publish(label: str, payload: dict) -> None:
                barrier.wait(timeout=5)
                won = quotas.write_auto_config_atomic(config_path, payload)
                with lock:
                    outcomes.append((label, won))

            threads = [
                threading.Thread(target=publish, args=("a", payload_a)),
                threading.Thread(target=publish, args=("b", payload_b)),
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=10)
            self.assertEqual(len(outcomes), 2)
            wins = [label for label, won in outcomes if won]
            losses = [label for label, won in outcomes if not won]
            self.assertEqual(len(wins), 1, f"exactly one publisher must win: {outcomes}")
            self.assertEqual(len(losses), 1, f"exactly one publisher must lose: {outcomes}")
            self.assertTrue(config_path.is_file())
            winner_payload = payload_a if wins[0] == "a" else payload_b
            raw = config_path.read_text(encoding="utf-8")
            self.assertEqual(json.loads(raw), winner_payload)
            # Loser must not have replaced or concatenated content.
            self.assertEqual(raw.count('"version"'), 1)

    # --- Native Codex / Grok (hermetic: synthetic HOME/PATH, monkeypatched http_request) ---

    def _write_codex_auth(self, home: Path, token: str = TEST_CODEX_TOKEN, account_id: str = "acct-test") -> None:
        path = home / ".codex" / "auth.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({
                "auth_mode": "chatgpt",
                "OPENAI_API_KEY": None,
                "tokens": {
                    "access_token": token,
                    "refresh_token": "refresh-not-used",
                    "account_id": account_id,
                },
            }),
            encoding="utf-8",
        )

    def _write_grok_auth(self, home: Path, key: str = TEST_GROK_KEY) -> None:
        path = home / ".grok" / "auth.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({
                "https://auth.x.ai::client": {
                    "key": key,
                    "auth_mode": "oidc",
                    "team_id": "team-1",
                    "expires_at": "2099-01-01T00:00:00Z",
                }
            }),
            encoding="utf-8",
        )

    def _write_cursor_state_db(self, home: Path, token: str = TEST_CURSOR_TOKEN) -> None:
        path = quotas.cursor_state_db_path(home)
        path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(path)
        try:
            connection.execute("CREATE TABLE ItemTable (key TEXT, value TEXT)")
            connection.execute(
                "INSERT INTO ItemTable (key, value) VALUES (?, ?)",
                ("cursorAuth/accessToken", token),
            )
            connection.commit()
        finally:
            connection.close()

    def test_codex_native_oauth_maps_weekly_and_spark(self) -> None:
        payload = sample_codex_usage_payload()
        response_body = json.dumps(payload).encode("utf-8")
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_codex_auth(home)

            def fake_http(method, url, headers=None, body=None, timeout=None):
                self.assertEqual(method.upper(), "GET")
                self.assertIn("/wham/usage", url)
                self.assertEqual(headers["User-Agent"], "CodexBar")
                self.assertEqual(headers["Authorization"], f"Bearer {TEST_CODEX_TOKEN}")
                self.assertEqual(headers["ChatGPT-Account-Id"], "acct-test")
                return 200, {"Content-Type": "application/json"}, response_body

            with patch.object(quotas, "http_request", side_effect=fake_http):
                entry = quotas.fetch_codex(home)

        self.assertEqual(entry["provider"], "codex")
        self.assertEqual(entry["source"], "oauth")
        self.assertEqual(entry["engine"], "kodexbar")
        self.assertIsNone(entry["usage"]["primary"])
        self.assertEqual(entry["usage"]["secondary"]["usedPercent"], 33)
        self.assertEqual(entry["usage"]["secondary"]["windowMinutes"], 10080)
        self.assertIn("resetsAt", entry["usage"]["secondary"])
        extras = entry["usage"]["extraRateWindows"]
        self.assertEqual(extras[0]["id"], "codex-spark-weekly")
        self.assertEqual(extras[0]["window"]["usedPercent"], 0)
        # sample payload has credits.balance > 0 → top-level credits
        self.assertEqual(entry["credits"]["remaining"], 663.3)
        dumped = json.dumps(entry)
        self.assertNotIn(TEST_CODEX_TOKEN, dumped)

    def test_codex_credits_and_reset_credits_gates(self) -> None:
        base = sample_codex_usage_payload()
        # balance > 0 (number)
        positive = quotas.map_codex_usage({
            **base,
            "credits": {"has_credits": True, "balance": 12.5},
            "rate_limit_reset_credits": {"available_count": 2, "credits": [
                {"expires_at": "2026-08-01T00:00:00Z"},
            ]},
        })
        self.assertEqual(positive["credits"]["remaining"], 12.5)
        self.assertEqual(positive["usage"]["codexResetCredits"]["availableCount"], 2)
        self.assertEqual(
            positive["usage"]["codexResetCredits"]["credits"][0]["expires_at"],
            "2026-08-01T00:00:00Z",
        )

        # string balance (live API) also coerced when > 0
        as_string = quotas.map_codex_usage({
            **base,
            "credits": {"balance": "9.25"},
            "rate_limit_reset_credits": {"available_count": 1},
        })
        self.assertEqual(as_string["credits"]["remaining"], 9.25)
        self.assertEqual(as_string["usage"]["codexResetCredits"]["availableCount"], 1)
        self.assertEqual(as_string["usage"]["codexResetCredits"]["credits"], [])

        # A reported zero is real data the widget shows. Presence decides, not value.
        zero = quotas.map_codex_usage({**base, "credits": {"balance": 0}})
        self.assertEqual(zero["credits"]["remaining"], 0.0)
        zero_resets = quotas.map_codex_usage({
            **base,
            "rate_limit_reset_credits": {"available_count": 0},
        })
        self.assertEqual(zero_resets["usage"]["codexResetCredits"]["availableCount"], 0)

        # Only a field the provider never sends disappears from the envelope.
        missing = quotas.map_codex_usage({
            k: v for k, v in base.items() if k != "credits"
        })
        self.assertNotIn("credits", missing)
        no_resets = quotas.map_codex_usage({
            k: v for k, v in base.items() if k != "rate_limit_reset_credits"
        })
        self.assertNotIn("codexResetCredits", no_resets["usage"])
        # Unusable values are dropped too, they are not data.
        unusable = quotas.map_codex_usage({**base, "credits": {"balance": "n/a"}})
        self.assertNotIn("credits", unusable)

    def test_codex_401_is_auth_relogin_without_upstream_delegation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_codex_auth(home)
            upstream_calls: list[str] = []

            def fake_http(method, url, headers=None, body=None, timeout=None):
                return 401, {}, b"{}"

            def fake_upstream(provider, source):
                upstream_calls.append(provider)
                return [{"provider": provider, "source": "upstream"}]

            with patch.object(quotas, "http_request", side_effect=fake_http), patch.object(
                quotas, "upstream_entries", side_effect=fake_upstream
            ), patch.object(quotas, "upstream_path", return_value="/fake/codexbar"):
                entries = quotas.fetch_provider("codex", None, home)

        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["error"]["category"], "authentication")
        self.assertFalse(entries[0]["error"]["retryable"])
        self.assertEqual(entries[0]["error"]["message"], quotas.CODEX_AUTH_RELOGIN)
        self.assertEqual(upstream_calls, [])
        self.assertNotIn(TEST_CODEX_TOKEN, json.dumps(entries))

    def test_codex_500_without_upstream_is_retryable_honest(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_codex_auth(home)

            def fake_http(method, url, headers=None, body=None, timeout=None):
                return 500, {}, b"error"

            with patch.object(quotas, "http_request", side_effect=fake_http), patch.object(
                quotas, "upstream_path", return_value=None
            ):
                entries = quotas.fetch_provider("codex", None, home)

        self.assertEqual(entries[0]["error"]["category"], "network")
        self.assertTrue(entries[0]["error"]["retryable"])
        self.assertEqual(entries[0]["error"]["message"], quotas.CODEX_NETWORK)
        self.assertNotIn(TEST_CODEX_TOKEN, json.dumps(entries))

    def test_codex_500_with_upstream_delegates(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_codex_auth(home)

            def fake_http(method, url, headers=None, body=None, timeout=None):
                return 500, {}, b"error"

            with patch.object(quotas, "http_request", side_effect=fake_http), patch.object(
                quotas, "upstream_path", return_value="/fake/codexbar"
            ), patch.object(
                quotas,
                "upstream_entries",
                return_value=[{"provider": "codex", "source": "upstream", "usage": {"primary": None}}],
            ):
                entries = quotas.fetch_provider("codex", None, home)

        self.assertEqual(entries[0]["source"], "auto")
        self.assertEqual(entries[0]["engine"], "kodexbar")
        self.assertEqual(entries[0]["provider"], "codex")

    def test_codex_alt_usage_path_when_base_url_lacks_backend_api(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_codex_auth(home)
            config = home / ".codex" / "config.toml"
            config.write_text('chatgpt_base_url = "https://example.test/codex"\n', encoding="utf-8")
            seen: list[str] = []

            def fake_http(method, url, headers=None, body=None, timeout=None):
                seen.append(url)
                return 200, {}, json.dumps(sample_codex_usage_payload()).encode()

            with patch.object(quotas, "http_request", side_effect=fake_http):
                quotas.fetch_codex(home)
        self.assertEqual(seen, ["https://example.test/codex/api/codex/usage"])

    def test_grok_native_grpc_web_maps_weekly_secondary(self) -> None:
        frame = build_minimal_grok_billing_frame(57.0, 1784733973)
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_grok_auth(home)

            def fake_http(method, url, headers=None, body=None, timeout=None):
                if url.endswith("/GetUser"):
                    return 404, {}, b""
                self.assertEqual(method.upper(), "POST")
                self.assertEqual(url, quotas.GROK_CREDITS_URL)
                self.assertEqual(body, quotas.GROK_EMPTY_FRAME)
                self.assertEqual(headers["Content-Type"], "application/grpc-web+proto")
                self.assertEqual(headers["Authorization"], f"Bearer {TEST_GROK_KEY}")
                self.assertEqual(headers["User-Agent"], "CodexBar")
                return 200, {"content-type": "application/grpc-web+proto"}, frame

            with patch.object(quotas, "http_request", side_effect=fake_http):
                entry = quotas.fetch_grok(home)

        self.assertEqual(entry["provider"], "grok")
        self.assertEqual(entry["source"], "grok-web")
        self.assertEqual(entry["engine"], "kodexbar")
        # Weekly aggregate is secondary so the popup labels it Weekly, not Session.
        self.assertIsNone(entry["usage"]["primary"])
        self.assertAlmostEqual(entry["usage"]["secondary"]["usedPercent"], 57.0, places=3)
        self.assertEqual(entry["usage"]["secondary"]["resetsAt"], "2026-07-22T15:26:13Z")
        self.assertNotIn("windowMinutes", entry["usage"]["secondary"])
        self.assertNotIn(TEST_GROK_KEY, json.dumps(entry))

    def test_grok_surfaces_map_to_weekly_segments(self) -> None:
        # Composition of one weekly pool: points sum to usedPercent, not independent budgets.
        surfaces = [(2, 81.0), (1, 5.0), (5, 1.0), (4, 0.0)]
        message = build_minimal_grok_billing_message(87.0, 1784733973, surfaces=surfaces)
        used, resets, scanned = quotas.scan_grok_billing_protobuf(message)
        self.assertAlmostEqual(used, 87.0, places=3)
        self.assertIsNotNone(resets)
        # Scanner still sees the zero-points surface; mapper drops points <= 0 from legend.
        self.assertEqual(len(scanned), 4)
        self.assertTrue(quotas._grok_surface_components_valid(scanned))
        entry = quotas.map_grok_usage(used, resets, surfaces=scanned)
        self.assertIsNone(entry["usage"]["primary"])
        secondary = entry["usage"]["secondary"]
        self.assertAlmostEqual(secondary["usedPercent"], 87.0, places=3)
        segments = secondary["segments"]
        self.assertEqual(
            [(item["title"], item["points"]) for item in segments],
            [("Grok Build", 81.0), ("API", 5.0), ("Imagine", 1.0)],
        )
        segment_sum = sum(item["points"] for item in segments)
        self.assertAlmostEqual(segment_sum, 87.0, places=3)
        self.assertTrue(
            abs(segment_sum - secondary["usedPercent"]) <= quotas.GROK_SEGMENTS_FLOAT_ABS_TOL
        )
        self.assertNotIn("extraRateWindows", entry["usage"])
        # This fixture does not include a prepaid_balance message.
        self.assertNotIn("credits", entry)

    def test_map_grok_usage_omits_segments_when_sum_mismatches_weekly(self) -> None:
        # 81+10+5=96 vs weekly 87 → outside GROK_SEGMENTS_FLOAT_ABS_TOL.
        # Aggregate stays; composition is dropped so the widget keeps a simple bar.
        entry = quotas.map_grok_usage(
            87.0,
            "2026-07-22T15:26:13Z",
            surfaces=[(2, 81.0), (1, 10.0), (5, 5.0)],
        )
        secondary = entry["usage"]["secondary"]
        self.assertAlmostEqual(secondary["usedPercent"], 87.0, places=3)
        self.assertEqual(secondary["resetsAt"], "2026-07-22T15:26:13Z")
        self.assertNotIn("segments", secondary)
        # Built segments would sum to 96; invariant must reject them.
        built = quotas.map_grok_segments([(2, 81.0), (1, 10.0), (5, 5.0)])
        self.assertAlmostEqual(sum(item["points"] for item in built), 96.0, places=3)
        self.assertFalse(quotas._grok_segments_match_weekly(built, 87.0))

    def test_map_grok_usage_omits_segments_when_sum_exceeds_100(self) -> None:
        # 60+50=110 > 100. Weekly 100 stays, no composition. No upward-rounding slack.
        entry = quotas.map_grok_usage(
            100.0,
            "2026-07-22T15:26:13Z",
            surfaces=[(2, 60.0), (1, 50.0)],
        )
        secondary = entry["usage"]["secondary"]
        self.assertAlmostEqual(secondary["usedPercent"], 100.0, places=3)
        self.assertEqual(secondary["resetsAt"], "2026-07-22T15:26:13Z")
        self.assertNotIn("segments", secondary)
        built = quotas.map_grok_segments([(2, 60.0), (1, 50.0)])
        self.assertAlmostEqual(sum(item["points"] for item in built), 110.0, places=3)
        self.assertFalse(quotas._grok_segments_match_weekly(built, 100.0))
        # Former 0.5 upward slack: 50+50.25=100.25 vs weekly 100 must still reject.
        entry_slack = quotas.map_grok_usage(
            100.0,
            "2026-07-22T15:26:13Z",
            surfaces=[(2, 50.0), (1, 50.25)],
        )
        self.assertAlmostEqual(entry_slack["usage"]["secondary"]["usedPercent"], 100.0, places=3)
        self.assertEqual(entry_slack["usage"]["secondary"]["resetsAt"], "2026-07-22T15:26:13Z")
        self.assertNotIn("segments", entry_slack["usage"]["secondary"])
        built_slack = quotas.map_grok_segments([(2, 50.0), (1, 50.25)])
        self.assertAlmostEqual(sum(item["points"] for item in built_slack), 100.25, places=3)
        self.assertFalse(quotas._grok_segments_match_weekly(built_slack, 100.0))

    def test_map_grok_usage_omits_segments_on_visible_weekly_gap(self) -> None:
        # 0.8pp gap is product-visible, not float32 noise — omit composition.
        entry = quotas.map_grok_usage(
            87.0,
            "2026-07-22T15:26:13Z",
            surfaces=[(2, 80.0), (1, 5.0), (5, 1.2)],
        )
        secondary = entry["usage"]["secondary"]
        self.assertAlmostEqual(secondary["usedPercent"], 87.0, places=3)
        self.assertEqual(secondary["resetsAt"], "2026-07-22T15:26:13Z")
        self.assertNotIn("segments", secondary)
        built = quotas.map_grok_segments([(2, 80.0), (1, 5.0), (5, 1.2)])
        self.assertAlmostEqual(sum(item["points"] for item in built), 86.2, places=3)
        self.assertFalse(quotas._grok_segments_match_weekly(built, 87.0))

    def test_map_grok_usage_keeps_float32_representation_composition(self) -> None:
        # float32 of 0.1+0.2+99.7 sums to ~99.99999695 (below 100) and still matches weekly.
        raw = (0.1, 0.2, 99.7)
        surfaces = [
            (2, struct.unpack("<f", struct.pack("<f", raw[0]))[0]),
            (1, struct.unpack("<f", struct.pack("<f", raw[1]))[0]),
            (5, struct.unpack("<f", struct.pack("<f", raw[2]))[0]),
        ]
        weekly = struct.unpack("<f", struct.pack("<f", 100.0))[0]
        segment_sum = sum(item[1] for item in surfaces)
        self.assertLessEqual(segment_sum, 100.0)
        self.assertGreater(abs(segment_sum - weekly), 0.0)
        self.assertLess(abs(segment_sum - weekly), quotas.GROK_SEGMENTS_FLOAT_ABS_TOL)
        entry = quotas.map_grok_usage(weekly, "2026-07-22T15:26:13Z", surfaces=surfaces)
        secondary = entry["usage"]["secondary"]
        self.assertAlmostEqual(secondary["usedPercent"], weekly, places=5)
        self.assertEqual(secondary["resetsAt"], "2026-07-22T15:26:13Z")
        segments = secondary["segments"]
        self.assertEqual(
            [item["title"] for item in segments],
            ["Imagine", "API", "Grok Build"],
        )
        published_sum = sum(item["points"] for item in segments)
        self.assertLessEqual(published_sum, 100.0)
        self.assertTrue(
            abs(published_sum - weekly) <= quotas.GROK_SEGMENTS_FLOAT_ABS_TOL
        )

    def test_map_grok_usage_omits_segments_when_float32_sum_barely_above_100(self) -> None:
        # float32 of 12.345+34.567+53.088 ≈ 100.000002861: barely above 100, must omit.
        raw = (12.345, 34.567, 53.088)
        surfaces = [
            (2, struct.unpack("<f", struct.pack("<f", raw[0]))[0]),
            (1, struct.unpack("<f", struct.pack("<f", raw[1]))[0]),
            (5, struct.unpack("<f", struct.pack("<f", raw[2]))[0]),
        ]
        weekly = struct.unpack("<f", struct.pack("<f", 100.0))[0]
        segment_sum = sum(item[1] for item in surfaces)
        self.assertGreater(segment_sum, 100.0)
        self.assertLess(segment_sum - 100.0, quotas.GROK_SEGMENTS_FLOAT_ABS_TOL)
        entry = quotas.map_grok_usage(weekly, "2026-07-22T15:26:13Z", surfaces=surfaces)
        secondary = entry["usage"]["secondary"]
        self.assertAlmostEqual(secondary["usedPercent"], weekly, places=5)
        self.assertEqual(secondary["resetsAt"], "2026-07-22T15:26:13Z")
        self.assertNotIn("segments", secondary)
        built = quotas.map_grok_segments(surfaces)
        self.assertFalse(quotas._grok_segments_match_weekly(built, weekly))

    def test_grok_invalid_surface_component_omits_segments_protobuf_path(self) -> None:
        # Invalid second component must not collapse into a partial 80% composition.
        resets_iso = "2026-07-22T15:26:13Z"
        for label, bad_percent in (
            ("neg", -1.0),
            ("nan", float("nan")),
            ("inf", float("inf")),
            ("over", 101.0),
        ):
            with self.subTest(label=label):
                surfaces = [(2, 80.0), (1, bad_percent)]
                message = build_minimal_grok_billing_message(
                    80.0, 1784733973, surfaces=surfaces
                )
                used, resets, scanned = quotas.scan_grok_billing_protobuf(message)
                self.assertAlmostEqual(used, 80.0, places=3)
                self.assertEqual(resets, resets_iso)
                self.assertEqual(len(scanned), 2)
                self.assertFalse(quotas._grok_surface_components_valid(scanned))
                entry = quotas.map_grok_usage(used, resets, surfaces=scanned)
                secondary = entry["usage"]["secondary"]
                self.assertAlmostEqual(secondary["usedPercent"], 80.0, places=3)
                self.assertEqual(secondary["resetsAt"], resets_iso)
                self.assertNotIn("segments", secondary)
                self.assertNotIn("extraRateWindows", entry["usage"])
                self.assertNotIn("credits", entry)

    def test_map_grok_usage_omits_segments_when_any_direct_component_invalid(self) -> None:
        # Direct path: do not filter the bad row and accept the rest.
        resets_iso = "2026-07-22T15:26:13Z"
        for label, surfaces in (
            ("neg", [(2, 80.0), (1, -1.0)]),
            ("nan", [(2, 80.0), (1, float("nan"))]),
            ("inf", [(2, 80.0), (1, float("inf"))]),
            ("over", [(2, 80.0), (1, 101.0)]),
            ("bad_id", [(2, 80.0), ("x", 5.0)]),  # type: ignore[list-item]
        ):
            with self.subTest(label=label):
                entry = quotas.map_grok_usage(80.0, resets_iso, surfaces=surfaces)
                secondary = entry["usage"]["secondary"]
                self.assertAlmostEqual(secondary["usedPercent"], 80.0, places=3)
                self.assertEqual(secondary["resetsAt"], resets_iso)
                self.assertNotIn("segments", secondary)

    def test_map_grok_segments_order_and_unknown_title(self) -> None:
        # Order: points desc, surface_id asc as tiebreaker. Unknown id → generic title.
        segments = quotas.map_grok_segments([(9, 10.0), (3, 10.0), (2, 50.0), (1, 0.0)])
        self.assertEqual(
            [(item["title"], item["points"]) for item in segments],
            [("Grok Build", 50.0), ("Grok Plugins", 10.0), ("Grok Bot", 10.0)],
        )

    def test_map_grok_usage_credits_are_separate_from_quota(self) -> None:
        """Optional USD credits never create another included-quota window."""
        surfaces = [(2, 79.0)]
        message = build_minimal_grok_billing_message(85.0, 1784733973, surfaces=surfaces)
        used, resets, scanned = quotas.scan_grok_billing_protobuf(message)
        # Scanner returns three values only (no balance).
        self.assertIsInstance(used, float)
        self.assertIsInstance(scanned, list)

        with_credits = quotas.map_grok_usage(
            used, resets, surfaces=scanned, credits_remaining=3.5
        )
        self.assertEqual(with_credits["credits"]["remaining"], 3.5)
        no_credits = quotas.map_grok_usage(
            used, resets, surfaces=scanned, credits_remaining=0
        )
        self.assertNotIn("credits", no_credits)
        missing = quotas.map_grok_usage(used, resets, surfaces=scanned)
        self.assertNotIn("credits", missing)

        # fetch_grok path must not invent credits from the synthetic frame either.
        frame = build_minimal_grok_billing_frame(85.0, 1784733973, surfaces=surfaces)
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_grok_auth(home)

            def fake_http(method, url, headers=None, body=None, timeout=None):
                return 200, {"content-type": "application/grpc-web+proto"}, frame

            with patch.object(quotas, "http_request", side_effect=fake_http):
                fetched = quotas.fetch_grok(home)
        self.assertNotIn("credits", fetched)
        self.assertIsNone(fetched["usage"]["primary"])
        self.assertAlmostEqual(fetched["usage"]["secondary"]["usedPercent"], 85.0, places=3)

    def test_grok_current_period_and_cent_follow_current_schema(self) -> None:
        fixture = json.loads((FIXTURES / "grok-current-weekly.json").read_text())
        billing = quotas.parse_grok_billing(encode_wire_fixture(fixture["protobuf"]))
        self.assertEqual(billing["periodType"], "weekly")
        self.assertEqual(billing["usedPercent"], 0)
        self.assertEqual(billing["resetsAt"], "2026-10-21T15:26:13.089456Z")
        self.assertEqual(billing["prepaidBalanceCents"], 0)
        mapped = quotas.map_grok_usage(0, billing["resetsAt"], {"auth_mode": "oidc"}, billing=billing)
        self.assertEqual(mapped["usage"]["planName"], "The X Subscription")
        self.assertEqual(mapped["usage"]["identity"]["loginMethod"], "oidc")
        self.assertEqual(mapped["usage"]["prepaidBalance"], {"amount": 0, "unit": "cent", "currency": "USD"})
        self.assertNotIn("credits", mapped)

        config = fixture["protobuf"][0]["message"]
        current = next(row for row in config if row["field"] == 8)["message"]
        current[0]["value"] = 1  # MONTHLY
        current[2]["message"][0]["value"] += 24 * 86400
        balance = next(row for row in config if row["field"] == 12)
        balance.pop("text", None)
        balance["message"] = [{"field": 1, "wire": 0, "value": 1250}]
        config.append({"field": 1, "wire": 5, "value": 31.0})
        config.extend({"field": 7, "wire": 2, "message": [
            {"field": 1, "wire": 0, "value": product},
            {"field": 2, "wire": 5, "value": points}]} for product, points in [(10, 20), (9, 5), (4, 6)])
        billing = quotas.parse_grok_billing(encode_wire_fixture(fixture["protobuf"]))
        self.assertEqual(billing["periodType"], "monthly")
        self.assertEqual(billing["resetsAt"], "2026-11-14T15:26:13.089456Z")
        mapped = quotas.map_grok_usage(31, billing["resetsAt"], billing=billing, surfaces=billing["surfaces"])
        self.assertEqual(mapped["credits"], {"remaining": 12.5, "currency": "USD"})
        self.assertEqual([(x["productId"], x["title"]) for x in mapped["usage"]["secondary"]["segments"]],
                         [(10, "Cursor"), (4, "Grok Chat"), (9, "Grok Bot")])
        self.assertNotIn("extraRateWindows", mapped["usage"])

    def test_grok_absent_config_or_unrelated_timestamp_never_becomes_zero(self) -> None:
        timestamp = [{"field": 1, "wire": 0, "value": 1990000000}]
        cases = [[], [{"field": 1, "wire": 2, "message": []}],
                 [{"field": 2, "wire": 2, "message": timestamp}],
                 [{"field": 1, "wire": 2, "message": [{"field": 5, "wire": 2, "message": timestamp}]}],
                 [{"field": 1, "wire": 2, "message": [{"field": 8, "wire": 2, "message": []}]}]]
        for rows in cases:
            with self.subTest(rows=rows), self.assertRaises(quotas.FetchFallback):
                quotas.parse_grok_billing(encode_wire_fixture(rows))

    def test_grok_product_default_zero_is_distinct_from_truncation(self) -> None:
        self.assertEqual(quotas._parse_grok_surface_submessage(memoryview(build_grok_surface_entry(10))), (10, 0.0))
        self.assertEqual(quotas._parse_grok_surface_submessage(memoryview(build_grok_surface_entry(10) + b"\x15\x00")), (None, None))
        self.assertEqual(quotas.map_grok_segments([(99, 1)])[0],
                         {"productId": 99, "title": "Other surface", "points": 1.0})
        self.assertFalse(quotas._grok_surface_components_valid([(10, 5), (10, 5)]))

    def test_shared_quota_requires_verified_account_and_team(self) -> None:
        user = "11111111-1111-1111-1111-111111111111"
        team = "22222222-2222-2222-2222-222222222222"
        def text(field, value):
            return {"field": field, "wire": 2, "text": value}
        responses = {
            "GetUser": [text(1, user), text(44, team)],
            "GetMe": [text(1, "cursor-private-account")],
            "GetSandMarketingIdentity": [{"field": 2, "wire": 0, "value": 3}, text(3, user)],
            "GetIndividualUnificationPrepaidPreview": [{"field": 1, "wire": 0, "value": 1}, text(4, team)],
        }
        def fake_http(method, url, headers, body, timeout):
            payload = encode_wire_fixture(responses[url.rsplit("/", 1)[-1]])
            return 200, {}, b"\x00" + len(payload).to_bytes(4, "big") + payload + build_grpc_web_trailer_frame(0)
        def blank(provider):
            return {"provider": provider, "usage": {"isUnified": True, "identity": {}}}
        with patch.object(quotas, "http_request", side_effect=fake_http):
            grok, cursor = blank("grok"), blank("cursor")
            quotas.enrich_grok_identity(grok, {})
            quotas.enrich_cursor_identity(cursor, {})
            self.assertEqual(grok["usage"]["sharedQuota"]["id"], cursor["usage"]["sharedQuota"]["id"])
            self.assertEqual(grok["usage"]["identity"]["accountId"], cursor["usage"]["identity"]["accountId"])
            self.assertNotIn(user, json.dumps(grok))
            self.assertNotIn(team, json.dumps(cursor))
            mismatched = blank("grok")
            quotas.enrich_grok_identity(mismatched, {}, {"team_id": "another-team"})
            self.assertNotIn("sharedQuota", mismatched["usage"])
            # A different authenticated team must never be deduplicated.
            responses["GetUser"][1] = text(44, "different-team")
            other = blank("grok")
            quotas.enrich_grok_identity(other, {})
            self.assertNotEqual(other["usage"]["sharedQuota"]["id"], cursor["usage"]["sharedQuota"]["id"])
            # Incomplete proof keeps identity, but no shared key.
            responses["GetIndividualUnificationPrepaidPreview"] = []
            incomplete = blank("cursor")
            quotas.enrich_cursor_identity(incomplete, {})
            self.assertNotIn("sharedQuota", incomplete["usage"])
        with patch.object(quotas, "http_request", return_value=(200, {}, build_grpc_web_trailer_frame(16))):
            error = blank("grok")
            quotas.enrich_grok_identity(error, {})
            self.assertNotIn("sharedQuota", error["usage"])

    def test_all_accounts_stays_native_and_read_only(self) -> None:
        args = ["usage", "--provider", "grok", "--json", "--all-accounts"]
        self.assertEqual(quotas.parse_usage(args[1:]), ("grok", None, False))
        profiles = [quotas.synthetic_default_profile("grok")]
        with patch.dict(os.environ, {"KODEXBAR_QUOTAS_READ_ONLY": "1"}), \
             patch.object(quotas, "ensure_auto_config") as auto_config, \
             patch.object(quotas, "enabled_providers", return_value=["grok"]), \
             patch.object(quotas, "resolve_provider_profiles", return_value=profiles), \
             patch.object(quotas, "fetch_profiles", return_value=[]) as fetch, \
             patch.object(quotas, "print_json"), \
             patch.object(quotas.subprocess, "call") as delegate:
            self.assertEqual(quotas.main(args), 0)
            fetch.assert_called_once_with(profiles, None)
            auto_config.assert_not_called()
            delegate.assert_not_called()
            with patch.object(quotas.sys, "stderr"):
                self.assertEqual(quotas.delegate_whole_call(["usage", "--unknown"]), 2)
            delegate.assert_not_called()
            with patch.object(quotas.sys, "stderr"), patch.object(quotas, "profiles_command") as profiles_write, \
                 patch.object(quotas, "refresh_cost_cache_nonblocking") as cache_write:
                for denied in [["profiles", "add", "--provider", "grok"], ["--refresh-cost-cache"],
                               ["cost", "--format", "json", "--json-only"], ["usage", "--provider", "claude"]]:
                    self.assertEqual(quotas.main(denied), 2)
                profiles_write.assert_not_called()
                cache_write.assert_not_called()

    def test_cursor_incomplete_or_conflicting_identity_never_groups(self) -> None:
        responses = {
            "GetMe": [(1, 2, b"cursor-account")],
            "GetSandMarketingIdentity": [(1, 2, b"xai-user")],
            "GetIndividualUnificationPrepaidPreview": [(1, 0, 1), (4, 2, b"xai-team")],
        }
        cases = [
            ("GetMe", []),
            ("GetMe", [(1, 2, b"cursor-account"), (7, 0, 42)]),
            ("GetMe", [(1, 2, b"cursor-account"), (9, 0, 1)]),
            ("GetSandMarketingIdentity", [(1, 2, b"xai-user"), (2, 0, 3), (3, 2, b"other-user")]),
            ("GetSandMarketingIdentity", [(2, 0, 2), (3, 2, b"xai-user")]),
        ]
        for method, value in cases:
            with self.subTest(method=method, value=value):
                current = {**responses, method: value}
                entry = {"provider": "cursor", "usage": {"isUnified": True, "identity": {},
                                                        "secondary": {"usedPercent": 23}}}
                with patch.object(quotas, "_read_identity_message", side_effect=lambda url, headers: current[url.rsplit("/", 1)[-1]]):
                    quotas.enrich_cursor_identity(entry, {})
                self.assertNotIn("sharedQuota", entry["usage"])
                self.assertEqual(entry["usage"]["secondary"]["usedPercent"], 23)

    def test_all_accounts_preserves_delegated_provider_arguments(self) -> None:
        for provider, source in [("antigravity", None), ("codex", None), ("all", None),
                                 ("grok", "cli"), ("cursor", "web")]:
            args = ["usage", "--provider", provider, "--json", "--all-accounts"]
            if source:
                args += ["--source", source]
            with self.subTest(provider=provider, source=source), \
                 patch.dict(os.environ, {"KODEXBAR_QUOTAS_READ_ONLY": ""}), \
                 patch.object(quotas, "delegate_whole_call", return_value=0) as delegate, \
                 patch.object(quotas, "ensure_auto_config") as auto_config, \
                 patch.object(quotas, "fetch_profiles", return_value=[]) as fetch, \
                 patch.object(quotas, "print_json"):
                self.assertEqual(quotas.main(args), 0)
                delegate.assert_called_once_with(args)
                auto_config.assert_not_called()
                fetch.assert_not_called()

    def test_grok_read_only_never_refreshes_or_falls_back(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_grok_refresh_auth(home, expires_at="2020-01-01T00:00:00Z")
            before = (home / ".grok" / "auth.json").read_bytes()
            with patch.dict(os.environ, {"KODEXBAR_QUOTAS_READ_ONLY": "1"}), \
                 patch.object(quotas, "refresh_grok_credentials") as refresh, \
                 patch.object(quotas, "http_request", return_value=(401, {}, b"")), \
                 patch.object(quotas, "fallback_entry") as fallback:
                result = quotas.fetch_provider("grok", None, home)
                self.assertEqual(result[0]["error"]["category"], "authentication")
                refresh.assert_not_called()
                fallback.assert_not_called()
            self.assertEqual((home / ".grok" / "auth.json").read_bytes(), before)

    def _claude_rows(self, second_folder: Path) -> list:
        default = quotas.ProviderProfile(
            provider="claude", profile_id="default", profile_label="First", enabled=True,
            credential_source=quotas.CredentialSource(kind="default"),
            provider_order=0, profile_order=0)
        second = quotas.ProviderProfile(
            provider="claude", profile_id="second", profile_label="Second", enabled=True,
            credential_source=quotas.CredentialSource(kind="claude-config-dir", config_dir=second_folder),
            provider_order=0, profile_order=1)
        return [default, second]

    def test_claude_row_sign_in_writes_only_to_that_rows_folder(self) -> None:
        second_folder = Path("/accounts/claude-second")
        inherited = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": "/accounts/home",
            "CLAUDE_CONFIG_DIR": "/accounts/claude-third",
            "CLAUDE_CODE_OAUTH_TOKEN": "inherited-token",
            "CLAUDE_CODE_SDK_HAS_HOST_AUTH_REFRESH": "1",
            "ANTHROPIC_API_KEY": "inherited-key",
            "ANTHROPIC_AUTH_TOKEN": "inherited-auth",
        }
        with patch.dict(os.environ, inherited, clear=True), \
             patch.object(quotas, "resolve_provider_profiles", return_value=self._claude_rows(second_folder)), \
             patch.object(quotas, "command_on_path", return_value=True), \
             patch.object(quotas, "IS_WINDOWS", False), \
             patch.object(quotas.subprocess, "Popen") as launch:
            quotas.open_login_terminal("claude", "second")
            second_call = launch.call_args
            quotas.open_login_terminal("claude", "default")
            default_call = launch.call_args
        # Without --separate, a Konsole that runs as a single process gives the new window the
        # environment of the one already open, and the session lands in that window's folder.
        self.assertEqual(second_call.args[0], ["konsole", "--separate", "--hold", "-e", "claude", "auth", "login"])
        self.assertEqual(second_call.kwargs["env"]["CLAUDE_CONFIG_DIR"], str(second_folder))
        # The first row reads ~/.claude, so its sign-in must not follow an inherited folder.
        self.assertNotIn("CLAUDE_CONFIG_DIR", default_call.kwargs["env"])
        for call in (second_call, default_call):
            env = call.kwargs["env"]
            self.assertEqual(env["HOME"], "/accounts/home")
            for key in ("CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_SDK_HAS_HOST_AUTH_REFRESH",
                        "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
                self.assertNotIn(key, env)
        launch.return_value.wait.assert_not_called()

    def test_login_environment_keeps_other_providers_folders(self) -> None:
        env = quotas.login_environment("codex", {}, base={"CODEX_HOME": "/accounts/codex", "CLAUDE_CONFIG_DIR": "/x"})
        self.assertEqual(env, {"CODEX_HOME": "/accounts/codex", "CLAUDE_CONFIG_DIR": "/x"})

    def test_profiles_login_wait_returns_after_the_terminal_closes(self) -> None:
        import contextlib
        import io

        with patch.object(quotas, "resolve_provider_profiles", return_value=self._claude_rows(Path("/accounts/c2"))), \
             patch.object(quotas, "command_on_path", return_value=True), \
             patch.object(quotas, "IS_WINDOWS", False), \
             patch.object(quotas.subprocess, "Popen") as launch, \
             contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(
                quotas.profiles_command(["login", "--provider", "claude", "--id", "second", "--wait"]), 0)
            launch.return_value.wait.assert_called_once_with()
            launch.reset_mock()
            self.assertEqual(quotas.profiles_command(["login", "--provider", "claude", "--id", "second"]), 0)
            launch.return_value.wait.assert_not_called()
        self.assertIn("Opened sign-in for claude/second", output.getvalue())

    def test_claude_cli_refresh_for_the_first_row_ignores_an_inherited_folder(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".claude" / ".credentials.json"
            path.parent.mkdir()
            with patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": "/accounts/claude-third"}), \
                 patch.object(quotas, "claude_cli_executable", return_value="/usr/bin/claude"), \
                 patch.object(quotas.subprocess, "run") as run:
                self.assertTrue(quotas.claude_cli_refresh(path))
            self.assertNotIn("CLAUDE_CONFIG_DIR", run.call_args.kwargs["env"])

    def test_grok_managed_second_profile_preserves_default_and_does_not_login(self) -> None:
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"XDG_CONFIG_HOME": "", "APPDATA": directory}):
            home = Path(directory)
            self._write_grok_auth(home)
            original = (home / ".grok" / "auth.json").read_bytes()
            with patch.object(quotas.subprocess, "Popen") as launch:
                added = quotas.add_managed_profile("grok", "The X Subscription", home)
                launch.assert_not_called()
            profiles = quotas.resolve_provider_profiles(["grok"], home)
            self.assertEqual([p.profile_id for p in profiles], ["default", "the-x-subscription"])
            self.assertEqual(added.credential_source.kind, "grok-auth")
            self.assertFalse(added.credential_source.auth_file.exists())
            with patch.object(quotas, "command_on_path", return_value=True):
                argv, env, _ = quotas.login_argv_for_profile("grok", added.profile_id, home)
            self.assertEqual(argv, ["grok", "login"])
            self.assertEqual(env, {"GROK_HOME": str(added.credential_source.auth_file.parent)})
            with patch.object(quotas, "fallback_entry") as fallback:
                result = quotas.fetch_provider("grok", None, home, profile=added)
                self.assertEqual(result[0]["profileId"], added.profile_id)
                self.assertEqual(result[0]["error"]["category"], "authentication")
                fallback.assert_not_called()
            self.assertEqual((home / ".grok" / "auth.json").read_bytes(), original)

    def test_grok_guided_login_never_targets_another_auth_filename(self) -> None:
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"APPDATA": directory}):
            home = Path(directory)
            self._write_grok_auth(home)
            primary = home / ".grok" / "auth.json"
            secondary = home / ".grok" / "second-account.json"
            secondary.write_bytes(primary.read_bytes())
            before = primary.read_bytes()
            profile = quotas.ProviderProfile(
                provider="grok", profile_id="second", profile_label="Second", enabled=True,
                credential_source=quotas.CredentialSource(kind="grok-auth", auth_file=secondary),
                provider_order=0, profile_order=1)
            with patch.object(quotas, "resolve_provider_profiles", return_value=[profile]), \
                 patch.object(quotas, "command_on_path", return_value=True), \
                 patch.object(quotas.subprocess, "Popen") as launch:
                with self.assertRaisesRegex(ValueError, "writes auth.json"):
                    quotas.open_login_terminal("grok", "second", home)
                launch.assert_not_called()
                token, _ = quotas.grok_access_credentials(home, auth_file=secondary)
                self.assertTrue(token)
            self.assertEqual(primary.read_bytes(), before)
            self.assertEqual(secondary.read_bytes(), before)

    def test_codex_guided_login_never_targets_another_auth_filename(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)

            def codex_row(name: str) -> quotas.ProviderProfile:
                return quotas.ProviderProfile(
                    provider="codex", profile_id="second", profile_label="Second", enabled=True,
                    credential_source=quotas.CredentialSource(kind="codex-auth", auth_file=home / ".codex" / name),
                    provider_order=0, profile_order=1)

            with patch.object(quotas, "command_on_path", return_value=True), \
                 patch.object(quotas.subprocess, "Popen") as launch:
                with patch.object(quotas, "resolve_provider_profiles", return_value=[codex_row("auth-work.json")]):
                    with self.assertRaisesRegex(ValueError, "writes auth.json"):
                        quotas.open_login_terminal("codex", "second", home)
                    launch.assert_not_called()
                with patch.object(quotas, "resolve_provider_profiles", return_value=[codex_row("auth.json")]):
                    argv, env, _ = quotas.login_argv_for_profile("codex", "second", home)
        self.assertEqual(argv, ["codex", "login"])
        self.assertEqual(env, {"CODEX_HOME": str(home / ".codex")})

    def test_grok_missing_key_is_auth_relogin(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            # No auth.json
            with patch.object(quotas, "upstream_path", return_value="/fake/codexbar"), patch.object(
                quotas, "upstream_entries", side_effect=AssertionError("must not delegate on auth")
            ):
                entries = quotas.fetch_provider("grok", None, home)
        self.assertEqual(entries[0]["error"]["category"], "authentication")
        self.assertFalse(entries[0]["error"]["retryable"])
        self.assertEqual(entries[0]["error"]["message"], quotas.GROK_AUTH_RELOGIN)
        self.assertIn("grok login", entries[0]["error"]["message"].lower())

    def test_grok_timeout_is_retryable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_grok_auth(home)
            calls = {"n": 0}

            def fake_http(method, url, headers=None, body=None, timeout=None):
                calls["n"] += 1
                raise quotas.FetchFallback("HTTP timeout failure for POST", "timeout", True)

            with patch.object(quotas, "http_request", side_effect=fake_http), patch.object(
                quotas, "upstream_path", return_value=None
            ):
                entries = quotas.fetch_provider("grok", None, home)

        self.assertEqual(calls["n"], 2)  # one retry on timeout
        self.assertEqual(entries[0]["error"]["category"], "timeout")
        self.assertTrue(entries[0]["error"]["retryable"])
        self.assertEqual(entries[0]["error"]["message"], quotas.GROK_TIMEOUT)
        self.assertNotIn(TEST_GROK_KEY, json.dumps(entries))

    def _write_grok_refresh_auth(self, home: Path, *, expires_at: str, key: str = "old-key") -> None:
        path = home / ".grok" / "auth.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({
                "https://auth.x.ai::client": {
                    "key": key,
                    "refresh_token": "refresh-1",
                    "oidc_client_id": "client-1",
                    "expires_at": expires_at,
                }
            }),
            encoding="utf-8",
        )

    def test_grok_401_refreshes_the_bearer_and_retries(self) -> None:
        frame = build_minimal_grok_billing_frame(85.0, 1784733973)
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_grok_refresh_auth(home, expires_at="2099-01-01T00:00:00Z")
            seen = []

            def fake_http(method, url, headers=None, body=None, timeout=None):
                seen.append((url, (headers or {}).get("Authorization")))
                if url == quotas.GROK_TOKEN_URL:
                    return 200, {}, json.dumps({
                        "access_token": "new-key",
                        "refresh_token": "refresh-2",
                        "expires_in": 3600,
                    }).encode("utf-8")
                billing_calls = [item for item in seen if item[0] == quotas.GROK_CREDITS_URL]
                if len(billing_calls) == 1:
                    return 401, {}, b""
                return 200, {"content-type": "application/grpc-web+proto"}, frame

            with patch.object(quotas, "http_request", side_effect=fake_http):
                entry = quotas.fetch_grok(home)
            self.assertNotIn("error", entry)
            self.assertEqual(seen[0], (quotas.GROK_CREDITS_URL, "Bearer old-key"))
            self.assertEqual(seen[1][0], quotas.GROK_TOKEN_URL)
            self.assertEqual(seen[2], (quotas.GROK_CREDITS_URL, "Bearer new-key"))
            stored = json.loads((home / ".grok" / "auth.json").read_text(encoding="utf-8"))
            saved = stored["https://auth.x.ai::client"]
            self.assertEqual(saved["key"], "new-key")
            self.assertEqual(saved["refresh_token"], "refresh-2")

    def test_grok_refresh_blip_stays_retryable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_grok_refresh_auth(home, expires_at="2020-01-01T00:00:00Z")

            def fake_http(method, url, headers=None, body=None, timeout=None):
                return 503, {}, b""

            with patch.object(quotas, "http_request", side_effect=fake_http), patch.object(
                quotas, "upstream_path", return_value=None
            ):
                entries = quotas.fetch_provider("grok", None, home)
        self.assertEqual(entries[0]["error"]["category"], "network")
        self.assertTrue(entries[0]["error"]["retryable"])
        self.assertNotEqual(entries[0]["error"]["message"], quotas.GROK_AUTH_RELOGIN)

    def test_cursor_detection_requires_a_nonempty_state_db_token(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.assertFalse(quotas.detect_cursor_installed(home))
            self._write_cursor_state_db(home)
            self.assertTrue(quotas.detect_cursor_installed(home))
            self.assertEqual(quotas.cursor_access_token(home), TEST_CURSOR_TOKEN)
            # Missing key behaves like no sign-in, not like a permanent failure.
            empty = quotas.cursor_state_db_path(home)
            empty.unlink()
            empty.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(empty)
            try:
                connection.execute("CREATE TABLE ItemTable (key TEXT, value TEXT)")
                connection.commit()
            finally:
                connection.close()
            self.assertFalse(quotas.detect_cursor_installed(home))

    def test_cursor_corrupt_state_db_is_permanent_not_auth(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            path = quotas.cursor_state_db_path(home)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"this is not a sqlite database")
            with self.assertRaises(quotas.FetchFallback) as raised:
                quotas.cursor_access_token(home)
            self.assertEqual(raised.exception.category, "permanent")
            self.assertFalse(raised.exception.retryable)
            self.assertEqual(raised.exception.args[0], quotas.CURSOR_AUTH_UNREADABLE)

    def test_cursor_native_grpc_web_maps_monthly_secondary(self) -> None:
        start_ms = 1784733973000
        end_ms = start_ms + 31 * 24 * 3600 * 1000
        frame = build_cursor_period_usage_frame(start_ms, end_ms, 12.5, auto_percent=8.0, api_percent=4.5)
        plan_frame = build_cursor_plan_info_frame("Free", "Free") + build_grpc_web_trailer_frame(0)
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_cursor_state_db(home)
            urls: list[str] = []

            def fake_http(method, url, headers=None, body=None, timeout=None):
                urls.append(url)
                self.assertEqual(method.upper(), "POST")
                self.assertEqual(body, quotas.CURSOR_EMPTY_FRAME)
                self.assertEqual(headers["Content-Type"], "application/grpc-web+proto")
                self.assertEqual(headers["Authorization"], f"Bearer {TEST_CURSOR_TOKEN}")
                if url == quotas.CURSOR_USAGE_URL:
                    return 200, {"content-type": "application/grpc-web+proto"}, frame
                return 200, {"content-type": "application/grpc-web+proto"}, plan_frame

            with patch.object(quotas, "http_request", side_effect=fake_http):
                entry = quotas.fetch_cursor(home)

        self.assertEqual(entry["provider"], "cursor")
        self.assertEqual(entry["source"], "cursor")
        self.assertEqual(entry["engine"], "kodexbar")
        self.assertIsNone(entry["usage"]["primary"])
        self.assertEqual(entry["usage"]["identity"]["loginMethod"], "Free")
        secondary = entry["usage"]["secondary"]
        # secondary is Cursor Models (plan double f12); Other Models / Total are extras.
        self.assertAlmostEqual(secondary["usedPercent"], 8.0, places=6)
        self.assertEqual(secondary["windowMinutes"], 31 * 24 * 60)
        self.assertEqual(secondary["resetsAt"], "2026-08-22T15:26:13Z")
        extras = {item["title"]: item["window"]["usedPercent"] for item in entry["usage"]["extraRateWindows"]}
        self.assertEqual(extras, {"Other Models": 4.5})
        self.assertNotIn(TEST_CURSOR_TOKEN, json.dumps(entry))
        self.assertEqual(urls, [quotas.CURSOR_USAGE_URL, quotas.CURSOR_PLAN_URL,
                                "https://api2.cursor.sh/aiserver.v1.DashboardService/GetMe"])

    def test_cursor_plan_doubles_match_website_pools(self) -> None:
        """Website Cursor Models / Other Models follow PlanUsage doubles, not the 42% included banner."""
        start_ms = 1784733973000
        end_ms = start_ms + 31 * 24 * 3600 * 1000
        frame = build_cursor_period_usage_frame(
            start_ms,
            end_ms,
            3.234065934065934,
            auto_percent=1.0175,
            api_percent=19.354545454545455,
            included_display="You've used 42% of your included usage",
            total_display="You've used 3% of your included total usage",
            api_display="You've used 19% of your included API usage",
        )
        period = quotas.parse_cursor_period_usage(frame[5:])
        self.assertAlmostEqual(period["autoPercent"], 1.0175, places=6)
        self.assertAlmostEqual(period["apiPercent"], 19.354545454545455, places=6)
        self.assertAlmostEqual(period["totalPercent"], 3.234065934065934, places=6)
        mapped = quotas.map_cursor_usage(period, {"plan": "Pro+", "isMerged": False})
        self.assertAlmostEqual(mapped["usage"]["secondary"]["usedPercent"], 1.0175, places=6)
        extras = {
            item["title"]: item["window"]["usedPercent"]
            for item in mapped["usage"]["extraRateWindows"]
        }
        self.assertAlmostEqual(extras["Other Models"], 19.354545454545455, places=6)
        self.assertNotIn("Total", extras)
        self.assertNotIn("Auto", extras)

    def test_cursor_tiny_total_double_falls_back_to_banner(self) -> None:
        start_ms = 1784733973000
        end_ms = start_ms + 31 * 24 * 3600 * 1000
        frame = build_cursor_period_usage_frame(
            start_ms,
            end_ms,
            0.021978021978021976,
            auto_percent=0.025,
            api_percent=0.0,
            included_display="You've used 0% of your included usage",
            total_display="You've used 1% of your included total usage",
            api_display="You've used 0% of your included API usage",
        )
        period = quotas.parse_cursor_period_usage(frame[5:])
        # Tiny models double kept; total uses rounded banner when double is sub-0.5 noise.
        self.assertAlmostEqual(period["autoPercent"], 0.025, places=6)
        self.assertEqual(period["apiPercent"], 0.0)
        self.assertEqual(period["totalPercent"], 1.0)

    def test_cursor_plan_failure_keeps_quota_data(self) -> None:
        start_ms = 1784733973000
        end_ms = start_ms + 30 * 24 * 3600 * 1000
        frame = build_cursor_period_usage_frame(start_ms, end_ms, 0.0)
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_cursor_state_db(home)

            def fake_http(method, url, headers=None, body=None, timeout=None):
                if url == quotas.CURSOR_USAGE_URL:
                    return 200, {"content-type": "application/grpc-web+proto"}, frame
                raise quotas.FetchFallback("HTTP network failure for POST", "network", True)

            with patch.object(quotas, "http_request", side_effect=fake_http):
                entry = quotas.fetch_cursor(home)
        self.assertAlmostEqual(entry["usage"]["secondary"]["usedPercent"], 0.0, places=6)
        self.assertNotIn("loginMethod", entry["usage"]["identity"])

    def test_cursor_merged_and_legacy_schema_fixtures(self) -> None:
        for name, kind, percent, extras in [
            ("cursor-merged-weekly.json", "weekly", 0, False),
            ("cursor-legacy-monthly.json", "monthly", 8, True),
        ]:
            with self.subTest(name=name):
                fixture = json.loads((FIXTURES / name).read_text())
                plan = quotas.parse_cursor_plan_info(encode_wire_fixture(fixture["plan"]))
                period = quotas.parse_cursor_period_usage(encode_wire_fixture(fixture["period"]))
                mapped = quotas.map_cursor_usage(period, plan)["usage"]
                self.assertEqual(mapped["secondary"]["periodType"], kind)
                self.assertEqual(mapped["secondary"]["usedPercent"], percent)
                self.assertEqual("extraRateWindows" in mapped, extras)
                self.assertNotIn("displayName", plan)
                if kind == "weekly":
                    self.assertEqual(mapped["planName"], "The X Subscription")
                    self.assertEqual(mapped["secondary"]["resetsAt"], "2026-10-23T15:54:47.025000Z")
                    self.assertEqual(plan["billingCycleEnd"], 1794844149383)
                    period.update(autoPercent=91, apiPercent=80, totalPercent=24)
                    period["billingCycleEndMs"] = plan["billingCycleEnd"]
                    mapped = quotas.map_cursor_usage(period, plan)["usage"]
                    self.assertEqual(mapped["secondary"]["usedPercent"], 24)
                    self.assertEqual(mapped["secondary"]["resetsAt"], "2026-10-23T15:54:47.025000Z")
                    self.assertNotIn("extraRateWindows", mapped)

    def test_cursor_plan_trailer_failure_keeps_unknown_modality(self) -> None:
        fixture = json.loads((FIXTURES / "cursor-merged-weekly.json").read_text())
        def frame(rows):
            body = encode_wire_fixture(rows)
            return b"\x00" + len(body).to_bytes(4, "big") + body
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_cursor_state_db(home)
            for broken in [frame(fixture["plan"]) + build_grpc_web_trailer_frame(16),
                           frame(fixture["plan"]),
                           frame([]), b"\x00\x00\x00\x00\x02\x0a\x01"]:
                def fake_http(method, url, *args):
                    return 200, {}, frame(fixture["period"]) if url == quotas.CURSOR_USAGE_URL else broken
                with patch.object(quotas, "http_request", side_effect=fake_http):
                    usage = quotas.fetch_cursor(home)["usage"]
                self.assertEqual(usage["secondary"]["usedPercent"], 0)
                self.assertEqual(usage["secondary"]["periodType"], "unknown")
                self.assertIsNone(usage["isUnified"])
                self.assertNotIn("extraRateWindows", usage)

    def test_cursor_401_is_auth_relogin_without_upstream_delegation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_cursor_state_db(home)

            def fake_http(method, url, headers=None, body=None, timeout=None):
                return 401, {}, b""

            with patch.object(quotas, "http_request", side_effect=fake_http), patch.object(
                quotas, "upstream_path", return_value="/fake/codexbar"
            ), patch.object(
                quotas, "upstream_entries", side_effect=AssertionError("must not delegate on auth")
            ):
                entries = quotas.fetch_provider("cursor", None, home)
        self.assertEqual(entries[0]["error"]["category"], "authentication")
        self.assertFalse(entries[0]["error"]["retryable"])
        self.assertEqual(entries[0]["error"]["message"], quotas.CURSOR_AUTH_RELOGIN)
        self.assertNotIn(TEST_CURSOR_TOKEN, json.dumps(entries))

    def test_cursor_timeout_is_retryable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_cursor_state_db(home)
            calls = {"n": 0}

            def fake_http(method, url, headers=None, body=None, timeout=None):
                calls["n"] += 1
                raise quotas.FetchFallback("HTTP timeout failure for POST", "timeout", True)

            with patch.object(quotas, "http_request", side_effect=fake_http), patch.object(
                quotas, "upstream_path", return_value=None
            ):
                entries = quotas.fetch_provider("cursor", None, home)

        self.assertEqual(calls["n"], 2)  # one retry on timeout
        self.assertEqual(entries[0]["error"]["category"], "timeout")
        self.assertTrue(entries[0]["error"]["retryable"])
        self.assertEqual(entries[0]["error"]["message"], quotas.CURSOR_TIMEOUT)
        self.assertNotIn(TEST_CURSOR_TOKEN, json.dumps(entries))

    def test_cursor_invalid_percent_raises_invalid_response(self) -> None:
        start_ms = 1784733973000
        end_ms = start_ms + 30 * 24 * 3600 * 1000
        frame = build_cursor_period_usage_frame(start_ms, end_ms, 250.0)
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_cursor_state_db(home)

            def fake_http(method, url, headers=None, body=None, timeout=None):
                return 200, {"content-type": "application/grpc-web+proto"}, frame

            with patch.object(quotas, "http_request", side_effect=fake_http), patch.object(
                quotas, "upstream_path", return_value=None
            ):
                entries = quotas.fetch_provider("cursor", None, home)
        self.assertEqual(entries[0]["error"]["category"], "invalid_response")
        self.assertTrue(entries[0]["error"]["retryable"])
        self.assertEqual(entries[0]["error"]["message"], quotas.CURSOR_INVALID_RESPONSE)

    def test_cursor_grpc_status_16_is_auth(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_cursor_state_db(home)

            def fake_http(method, url, headers=None, body=None, timeout=None):
                if url == quotas.CURSOR_USAGE_URL:
                    trailer = build_grpc_web_trailer_frame(16, "token expired")
                    return 200, {"content-type": "application/grpc-web+proto"}, trailer
                return 500, {}, b""

            with patch.object(quotas, "http_request", side_effect=fake_http), patch.object(
                quotas, "upstream_path", return_value=None
            ):
                entries = quotas.fetch_provider("cursor", None, home)
        self.assertEqual(entries[0]["error"]["category"], "authentication")
        self.assertEqual(entries[0]["error"]["message"], quotas.CURSOR_AUTH_RELOGIN)

    def test_cursor_missing_state_db_is_auth_relogin(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            with patch.object(quotas, "upstream_path", return_value="/fake/codexbar"), patch.object(
                quotas, "upstream_entries", side_effect=AssertionError("must not delegate on auth")
            ):
                entries = quotas.fetch_provider("cursor", None, home)
        self.assertEqual(entries[0]["error"]["category"], "authentication")
        self.assertFalse(entries[0]["error"]["retryable"])
        self.assertEqual(entries[0]["error"]["message"], quotas.CURSOR_AUTH_RELOGIN)

    def _write_hermes_auth(
        self,
        home: Path,
        token: str = TEST_HERMES_TOKEN,
        **extra: object,
    ) -> Path:
        path = quotas.hermes_auth_path(home)
        path.parent.mkdir(parents=True, exist_ok=True)
        state = {"access_token": token, **extra}
        path.write_text(
            json.dumps({"version": 1, "providers": {"nous": state}}),
            encoding="utf-8",
        )
        return path

    def test_hermes_detection_requires_nous_tokens_or_cli(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            with patch.dict(os.environ, {"PATH": ""}):
                self.assertFalse(quotas.detect_hermes_installed(home))
                (home / ".hermes").mkdir()
                self.assertFalse(quotas.detect_hermes_installed(home))
                self._write_hermes_auth(home)
                self.assertTrue(quotas.detect_hermes_installed(home))
                self.assertEqual(quotas.hermes_access_credentials(home)[0], TEST_HERMES_TOKEN)

    def test_hermes_legacy_systems_nous_portal_is_accepted(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            path = quotas.hermes_auth_path(home)
            path.parent.mkdir(parents=True)
            path.write_text(
                json.dumps({"systems": {"nous_portal": {"access_token": TEST_HERMES_TOKEN}}}),
                encoding="utf-8",
            )
            token, state = quotas.hermes_access_credentials(home)
            self.assertEqual(token, TEST_HERMES_TOKEN)
            self.assertEqual(state["access_token"], TEST_HERMES_TOKEN)

    def test_hermes_maps_monthly_remaining_and_spendable_credits(self) -> None:
        mapped = quotas.map_hermes_usage({
            "subscription": {
                "plan": "Super",
                "monthly_credits": 110.0,
                "current_period_end": "2026-10-01T00:00:00Z",
                "credits_remaining": 88.42,
            },
            "paid_service_access": {
                "subscription_credits_remaining": 88.42,
                "purchased_credits_remaining": 5.0,
                "total_usable_credits": 93.42,
            },
        })
        self.assertEqual(mapped["provider"], "hermes")
        self.assertEqual(mapped["source"], "nous-portal")
        self.assertEqual(mapped["usage"]["identity"], {
            "providerID": "hermes",
            "loginMethod": "Super",
        })
        self.assertIsNone(mapped["usage"]["primary"])
        self.assertAlmostEqual(mapped["usage"]["secondary"]["usedPercent"], (110.0 - 88.42) / 110.0 * 100.0)
        self.assertEqual(mapped["usage"]["secondary"]["resetsAt"], "2026-10-01T00:00:00Z")
        self.assertEqual(mapped["credits"]["remaining"], 93.42)
        self.assertEqual(mapped["usage"]["extraUsage"], {
            "enabled": True,
            "balance": 5.0,
            "currency": "USD",
        })

    def test_hermes_bonus_remaining_is_zero_used_not_negative(self) -> None:
        mapped = quotas.map_hermes_usage({
            "subscription": {"monthly_credits": 100.0},
            "paid_service_access": {"subscription_credits_remaining": 125.0},
        })
        self.assertEqual(mapped["usage"]["secondary"]["usedPercent"], 0.0)
        self.assertEqual(mapped["credits"]["remaining"], 125.0)

    def test_hermes_credits_only_when_monthly_cap_is_missing(self) -> None:
        mapped = quotas.map_hermes_usage({
            "paid_service_access": {"total_usable_credits": 12.5},
        })
        self.assertIsNone(mapped["usage"]["secondary"])
        self.assertEqual(mapped["credits"]["remaining"], 12.5)
        self.assertEqual(mapped["usage"]["identity"]["loginMethod"], "Nous Portal")

    def test_hermes_rejects_payload_without_remaining(self) -> None:
        with self.assertRaises(quotas.FetchFallback) as raised:
            quotas.map_hermes_usage({"subscription": {"plan": "Super"}})
        self.assertEqual(raised.exception.category, "invalid_response")

    def test_hermes_does_not_refresh_tokens(self) -> None:
        account = {
            "subscription": {"monthly_credits": 100.0, "plan": "Builder"},
            "paid_service_access": {
                "subscription_credits_remaining": 40.0,
                "total_usable_credits": 40.0,
            },
        }
        urls: list[str] = []
        methods: list[str] = []

        def fake_http(method, url, headers, body, timeout):
            urls.append(url)
            methods.append(method)
            self.assertEqual(headers["Authorization"], f"Bearer {TEST_HERMES_TOKEN}")
            self.assertIsNone(body)
            return 200, {}, json.dumps(account).encode("utf-8")

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_hermes_auth(home, portal_base_url="https://portal.nousresearch.com")
            with patch.object(quotas, "http_request", side_effect=fake_http):
                entry = quotas.fetch_hermes(home)
        self.assertEqual(entry["usage"]["secondary"]["usedPercent"], 60.0)
        self.assertEqual(urls, [quotas.HERMES_DEFAULT_PORTAL_URL + quotas.HERMES_ACCOUNT_PATH])
        self.assertEqual(methods, ["GET"])
        self.assertNotIn(TEST_HERMES_TOKEN, json.dumps(entry))
        self.assertTrue(all("/api/oauth/token" not in url for url in urls))

    def test_hermes_401_is_auth_relogin_without_upstream_or_refresh(self) -> None:
        urls: list[str] = []

        def fake_http(method, url, headers, body, timeout):
            urls.append(url)
            return 401, {}, b"{}"

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_hermes_auth(home)
            with patch.object(quotas, "http_request", side_effect=fake_http), patch.object(
                quotas, "upstream_path", return_value="/fake/codexbar"
            ), patch.object(
                quotas, "upstream_entries", side_effect=AssertionError("must not delegate on auth")
            ):
                entries = quotas.fetch_provider("hermes", None, home)
        self.assertEqual(entries[0]["error"]["category"], "authentication")
        self.assertEqual(entries[0]["error"]["message"], quotas.HERMES_AUTH_RELOGIN)
        self.assertNotIn(TEST_HERMES_TOKEN, json.dumps(entries))
        self.assertTrue(all("/api/oauth/token" not in url for url in urls))

    def test_hermes_http_portal_override_is_ignored(self) -> None:
        def fake_http(method, url, headers, body, timeout):
            self.assertEqual(url, quotas.HERMES_DEFAULT_PORTAL_URL + quotas.HERMES_ACCOUNT_PATH)
            return 200, {}, json.dumps({
                "paid_service_access": {"total_usable_credits": 1.0},
            }).encode("utf-8")

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_hermes_auth(home, portal_base_url="http://evil.example")
            with patch.object(quotas, "http_request", side_effect=fake_http):
                entry = quotas.fetch_hermes(home)
        self.assertEqual(entry["credits"]["remaining"], 1.0)

    def test_hermes_missing_auth_is_relogin(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            with patch.object(quotas, "upstream_path", return_value="/fake/codexbar"), patch.object(
                quotas, "upstream_entries", side_effect=AssertionError("must not delegate on auth")
            ):
                entries = quotas.fetch_provider("hermes", None, home)
        self.assertEqual(entries[0]["error"]["category"], "authentication")
        self.assertEqual(entries[0]["error"]["message"], quotas.HERMES_AUTH_RELOGIN)

    def test_existing_config_adds_detected_hermes_without_writing_config(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            config = home / ".config/codexbar/config.json"
            config.parent.mkdir(parents=True)
            config.write_text(json.dumps({"providers": [
                {"id": "claude", "enabled": True},
                {"id": "codex", "enabled": True},
            ]}), encoding="utf-8")
            self._write_hermes_auth(home)
            original = config.read_text(encoding="utf-8")
            with patch.dict(os.environ, {"PATH": ""}):
                self.assertEqual(quotas.enabled_providers(home), ["claude", "codex", "hermes"])
            self.assertEqual(config.read_text(encoding="utf-8"), original)

    def test_explicitly_disabled_hermes_stays_disabled(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            config = home / ".config/codexbar/config.json"
            config.parent.mkdir(parents=True)
            config.write_text(json.dumps({"providers": [
                {"id": "claude", "enabled": True},
                {"id": "hermes", "enabled": False},
            ]}), encoding="utf-8")
            self._write_hermes_auth(home)
            with patch.dict(os.environ, {"PATH": ""}):
                self.assertEqual(quotas.enabled_providers(home), ["claude"])

    def _write_devin_credentials(
        self,
        home: Path,
        key: str = TEST_DEVIN_KEY,
        **extra: object,
    ) -> Path:
        path = quotas.devin_credentials_path(home)
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = [f'windsurf_api_key = "{key}"']
        for name, value in extra.items():
            if isinstance(value, bool):
                lines.append(f"{name} = {'true' if value else 'false'}")
            elif isinstance(value, str):
                lines.append(f'{name} = "{value}"')
            else:
                lines.append(f"{name} = {value}")
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    def test_devin_detection_requires_api_key_or_cli(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            with patch.dict(os.environ, {"PATH": ""}):
                self.assertFalse(quotas.detect_devin_installed(home))
                (home / ".local" / "share" / "devin").mkdir(parents=True)
                self.assertFalse(quotas.detect_devin_installed(home))
                self._write_devin_credentials(home)
                self.assertTrue(quotas.detect_devin_installed(home))
                self.assertEqual(quotas.devin_access_credentials(home)[0], TEST_DEVIN_KEY)

    def test_devin_maps_daily_weekly_remaining_and_extra(self) -> None:
        mapped = quotas.map_devin_usage({
            "userStatus": {
                "planStatus": {
                    "planInfo": {"planName": "Core", "hideDailyQuota": False},
                    "dailyQuotaRemainingPercent": 60.0,
                    "weeklyQuotaRemainingPercent": 80.0,
                    "dailyQuotaResetAtUnix": 1789290000,
                    "weeklyQuotaResetAtUnix": 1789808400,
                    "overageBalanceMicros": 2500000,
                }
            }
        })
        self.assertEqual(mapped["provider"], "devin")
        self.assertEqual(mapped["source"], "devin-status")
        self.assertEqual(mapped["usage"]["identity"], {
            "providerID": "devin",
            "loginMethod": "Core",
        })
        self.assertEqual(mapped["usage"]["primary"]["usedPercent"], 40.0)
        self.assertEqual(mapped["usage"]["primary"]["resetsAt"], quotas.unix_seconds_to_iso(1789290000))
        self.assertEqual(mapped["usage"]["secondary"]["usedPercent"], 20.0)
        self.assertEqual(mapped["usage"]["secondary"]["resetsAt"], quotas.unix_seconds_to_iso(1789808400))
        self.assertEqual(mapped["usage"]["extraUsage"], {
            "enabled": True,
            "balance": 2.5,
            "currency": "USD",
        })
        self.assertNotIn("credits", mapped)

    def test_devin_hidden_daily_uses_weekly_or_daily_fallback(self) -> None:
        weekly = quotas.map_devin_usage({
            "userStatus": {
                "planStatus": {
                    "planInfo": {"planName": "Max", "hideDailyQuota": True},
                    "dailyQuotaRemainingPercent": 55.0,
                    "weeklyQuotaRemainingPercent": 70.0,
                }
            }
        })
        self.assertIsNone(weekly["usage"]["primary"])
        self.assertEqual(weekly["usage"]["secondary"]["usedPercent"], 30.0)

        fallback = quotas.map_devin_usage({
            "userStatus": {
                "planStatus": {
                    "planInfo": {"hideDailyQuota": True},
                    "dailyQuotaRemainingPercent": 55.0,
                }
            }
        })
        self.assertIsNone(fallback["usage"]["primary"])
        self.assertEqual(fallback["usage"]["secondary"]["usedPercent"], 45.0)
        self.assertEqual(fallback["usage"]["identity"]["loginMethod"], "Devin")

    def test_devin_extra_only_is_real_remaining(self) -> None:
        mapped = quotas.map_devin_usage({
            "userStatus": {
                "planStatus": {
                    "overageBalanceMicros": 0,
                }
            }
        })
        self.assertIsNone(mapped["usage"]["primary"])
        self.assertIsNone(mapped["usage"]["secondary"])
        self.assertEqual(mapped["usage"]["extraUsage"]["balance"], 0.0)

    def test_devin_rejects_payload_without_remaining(self) -> None:
        with self.assertRaises(quotas.FetchFallback) as raised:
            quotas.map_devin_usage({"userStatus": {"planStatus": {"planInfo": {"planName": "Core"}}}})
        self.assertEqual(raised.exception.category, "invalid_response")

    def test_devin_posts_status_without_refresh(self) -> None:
        payload = {
            "userStatus": {
                "planStatus": {
                    "planInfo": {"planName": "Teams"},
                    "weeklyQuotaRemainingPercent": 90.0,
                }
            }
        }
        urls: list[str] = []
        methods: list[str] = []
        bodies: list[bytes] = []

        def fake_http(method, url, headers, body, timeout):
            urls.append(url)
            methods.append(method)
            bodies.append(body)
            self.assertEqual(headers["Connect-Protocol-Version"], "1")
            self.assertNotIn("Authorization", headers)
            return 200, {}, json.dumps(payload).encode("utf-8")

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_devin_credentials(home, api_server_url="https://server.codeium.com")
            with patch.object(quotas, "http_request", side_effect=fake_http):
                entry = quotas.fetch_devin(home)
        self.assertEqual(entry["usage"]["secondary"]["usedPercent"], 10.0)
        self.assertEqual(urls, [quotas.DEVIN_DEFAULT_API_SERVER + quotas.DEVIN_STATUS_PATH])
        self.assertEqual(methods, ["POST"])
        request = json.loads(bodies[0].decode("utf-8"))
        self.assertEqual(request["metadata"]["apiKey"], TEST_DEVIN_KEY)
        self.assertNotIn(TEST_DEVIN_KEY, json.dumps(entry))

    def test_devin_401_is_auth_relogin_without_upstream(self) -> None:
        def fake_http(method, url, headers, body, timeout):
            return 401, {}, b"{}"

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_devin_credentials(home)
            with patch.object(quotas, "http_request", side_effect=fake_http), patch.object(
                quotas, "upstream_path", return_value="/fake/codexbar"
            ), patch.object(
                quotas, "upstream_entries", side_effect=AssertionError("must not delegate on auth")
            ):
                entries = quotas.fetch_provider("devin", None, home)
        self.assertEqual(entries[0]["error"]["category"], "authentication")
        self.assertEqual(entries[0]["error"]["message"], quotas.DEVIN_AUTH_RELOGIN)
        self.assertNotIn(TEST_DEVIN_KEY, json.dumps(entries))

    def test_devin_http_api_override_is_ignored(self) -> None:
        def fake_http(method, url, headers, body, timeout):
            self.assertEqual(url, quotas.DEVIN_DEFAULT_API_SERVER + quotas.DEVIN_STATUS_PATH)
            return 200, {}, json.dumps({
                "userStatus": {
                    "planStatus": {"weeklyQuotaRemainingPercent": 25.0},
                }
            }).encode("utf-8")

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_devin_credentials(home, api_server_url="http://evil.example")
            with patch.object(quotas, "http_request", side_effect=fake_http):
                entry = quotas.fetch_devin(home)
        self.assertEqual(entry["usage"]["secondary"]["usedPercent"], 75.0)

    def test_devin_missing_auth_is_relogin(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            with patch.object(quotas, "upstream_path", return_value="/fake/codexbar"), patch.object(
                quotas, "upstream_entries", side_effect=AssertionError("must not delegate on auth")
            ):
                entries = quotas.fetch_provider("devin", None, home)
        self.assertEqual(entries[0]["error"]["category"], "authentication")
        self.assertEqual(entries[0]["error"]["message"], quotas.DEVIN_AUTH_RELOGIN)

    def test_existing_config_adds_detected_devin_without_writing_config(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            config = home / ".config/codexbar/config.json"
            config.parent.mkdir(parents=True)
            config.write_text(json.dumps({"providers": [
                {"id": "claude", "enabled": True},
                {"id": "codex", "enabled": True},
            ]}), encoding="utf-8")
            self._write_devin_credentials(home)
            original = config.read_text(encoding="utf-8")
            with patch.dict(os.environ, {"PATH": ""}):
                self.assertEqual(quotas.enabled_providers(home), ["claude", "codex", "devin"])
            self.assertEqual(config.read_text(encoding="utf-8"), original)

    def test_explicitly_disabled_devin_stays_disabled(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            config = home / ".config/codexbar/config.json"
            config.parent.mkdir(parents=True)
            config.write_text(json.dumps({"providers": [
                {"id": "claude", "enabled": True},
                {"id": "devin", "enabled": False},
            ]}), encoding="utf-8")
            self._write_devin_credentials(home)
            with patch.dict(os.environ, {"PATH": ""}):
                self.assertEqual(quotas.enabled_providers(home), ["claude"])

    def test_antigravity_still_delegates_to_upstream(self) -> None:
        with patch.object(
            quotas,
            "upstream_entries",
            return_value=[{"provider": "antigravity", "source": "cli", "usage": {"primary": None}}],
        ) as upstream, patch.object(quotas, "upstream_path", return_value="/fake/codexbar"):
            entries = quotas.fetch_provider("antigravity", None)
        upstream.assert_called_once_with("antigravity", None)
        self.assertEqual(entries[0]["source"], "cli")
        self.assertEqual(entries[0]["provider"], "antigravity")

    def test_antigravity_normalizes_agy_model_windows_without_primary_secondary_labels(self) -> None:
        entry = json.loads((FIXTURES / "antigravity-usage-2026-07-22.json").read_text(encoding="utf-8"))[0]
        normalized = quotas.normalize_antigravity_entry(entry)
        windows = normalized["usage"]["antigravityRateWindows"]
        self.assertEqual(
            [item["key"] for item in windows],
            ["gemini-weekly", "gemini-5h", "claude-gpt-weekly", "claude-gpt-5h"],
        )
        self.assertEqual([item["window"]["usedPercent"] for item in windows], [0.05672599999999761, 0.3403599999999898, 34.175825, 100])
        self.assertEqual([item["window"]["windowMinutes"] for item in windows], [10080, 300, 10080, 300])
        self.assertTrue(all(item["title"] not in ("Session", "Weekly") for item in windows))

    def test_native_errors_never_include_secrets_in_messages(self) -> None:
        """Adversarial non-leak coverage for stdout-equivalent blobs (H1/H2/H4/H5/H8)."""
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_codex_auth(home, token=TEST_CODEX_TOKEN)
            self._write_grok_auth(home, key=TEST_GROK_KEY)

            def boom_500(method, url, headers=None, body=None, timeout=None):
                return 500, {}, b"fail"

            def boom_trailer_auth(method, url, headers=None, body=None, timeout=None):
                data = build_minimal_grok_billing_frame(12.0, 1784733973)
                trailer = build_grpc_web_trailer_frame(16, f"token={TEST_GROK_KEY}")
                return 200, {"content-type": "application/grpc-web+proto"}, data + trailer

            def boom_protobuf_garbage(method, url, headers=None, body=None, timeout=None):
                # Valid percent then truncated varint (must not succeed or leak).
                percent = _protobuf_key(1, 5) + struct.pack("<f", 57.0)
                nested = percent + b"\x80"  # truncated varint tag
                message = _protobuf_key(1, 2) + _encode_varint(len(nested)) + nested
                frame = b"\x00" + len(message).to_bytes(4, "big") + message
                return 200, {}, frame

            def boom_deep_payload(method, url, headers=None, body=None, timeout=None):
                # Deeply nested empty length-delimited fields to exercise depth limits.
                blob = b""
                for _ in range(quotas.PROTOBUF_MAX_DEPTH + 8):
                    blob = _protobuf_key(1, 2) + _encode_varint(len(blob)) + blob
                frame = b"\x00" + len(blob).to_bytes(4, "big") + blob
                return 200, {}, frame

            def boom_zero_percent(method, url, headers=None, body=None, timeout=None):
                frame = build_minimal_grok_billing_frame(0.0, 1784733973)
                return 200, {}, frame

            def fake_urlopen_invalid_header(request, timeout=None):
                # Real seam path: urllib-style ValueError that embeds the secret.
                raise ValueError(f"Invalid header value b'Bearer {TEST_CODEX_TOKEN}\\n'")

            blobs: list[str] = []

            with patch.object(quotas, "upstream_path", return_value=None):
                with patch.object(quotas, "http_request", side_effect=boom_500):
                    blobs.append(json.dumps(quotas.fetch_provider("codex", None, home)))
                    blobs.append(json.dumps(quotas.fetch_provider("grok", None, home)))

                # H1: exercise real http_request (do not mock the seam away).
                with patch.object(quotas, "urlopen", side_effect=fake_urlopen_invalid_header):
                    blobs.append(json.dumps(quotas.fetch_provider("codex", None, home)))

                with patch.object(quotas, "http_request", side_effect=boom_trailer_auth):
                    blobs.append(json.dumps(quotas.fetch_provider("grok", None, home)))

                with patch.object(quotas, "http_request", side_effect=boom_protobuf_garbage):
                    blobs.append(json.dumps(quotas.fetch_provider("grok", None, home)))

                with patch.object(quotas, "http_request", side_effect=boom_deep_payload):
                    blobs.append(json.dumps(quotas.fetch_provider("grok", None, home)))

                with patch.object(quotas, "http_request", side_effect=boom_zero_percent):
                    zero_entries = quotas.fetch_provider("grok", None, home)
                    blobs.append(json.dumps(zero_entries))
                    self.assertAlmostEqual(zero_entries[0]["usage"]["secondary"]["usedPercent"], 0.0)

            combined = "\n".join(blobs)
            self.assertNotIn(TEST_CODEX_TOKEN, combined)
            self.assertNotIn(TEST_GROK_KEY, combined)
            self.assertNotIn("refresh-not-used", combined)

    def test_http_request_swallows_header_value_exceptions(self) -> None:
        """H1: ValueError embedding Bearer token must become a fixed sanitized error."""
        secret = TEST_CODEX_TOKEN + "\n"

        def fake_urlopen(request, timeout=None):
            raise ValueError(f"Invalid header value b'Bearer {secret}'")

        with patch.object(quotas, "urlopen", side_effect=fake_urlopen):
            with self.assertRaises(quotas.FetchFallback) as raised:
                quotas.http_request(
                    "GET",
                    "https://example.test/usage",
                    {"Authorization": f"Bearer {TEST_CODEX_TOKEN}"},
                )
        err = raised.exception
        self.assertEqual(str(err), quotas.HTTP_REQUEST_FAILED)
        self.assertNotIn(TEST_CODEX_TOKEN, str(err))
        self.assertIsNone(err.__cause__)

    def test_malformed_codex_token_is_auth_without_leak(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            bad = TEST_CODEX_TOKEN + "\nextra"
            self._write_codex_auth(home, token=bad)
            entry = quotas.fetch_codex(home)
        self.assertEqual(entry["error"]["category"], "authentication")
        self.assertEqual(entry["error"]["message"], quotas.CODEX_CREDENTIAL_MALFORMED)
        self.assertNotIn(TEST_CODEX_TOKEN, json.dumps(entry))
        self.assertNotIn("extra", entry["error"]["message"])

    def test_codex_corrupt_json_is_permanent_not_auth(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            path = home / ".codex" / "auth.json"
            path.parent.mkdir(parents=True)
            path.write_text("{not-json", encoding="utf-8")
            with self.assertRaises(quotas.FetchFallback) as raised:
                quotas.codex_access_credentials(home)
        self.assertEqual(raised.exception.category, "permanent")
        self.assertEqual(str(raised.exception), quotas.CODEX_AUTH_INVALID_JSON)

    def test_codex_missing_auth_is_authentication(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            with self.assertRaises(quotas.FetchFallback) as raised:
                quotas.codex_access_credentials(home)
        self.assertEqual(raised.exception.category, "authentication")
        self.assertEqual(str(raised.exception), quotas.CODEX_AUTH_NOT_FOUND)

    def test_invalid_toml_fails_closed_without_default_host(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            config = home / ".codex" / "config.toml"
            config.parent.mkdir(parents=True)
            # Inline comment would fool a naive regex into dropping the real URL.
            config.write_text(
                'chatgpt_base_url = "https://custom.example/backend-api" # note\n'
                "this is not valid toml {{{{\n",
                encoding="utf-8",
            )
            with self.assertRaises(quotas.FetchFallback) as raised:
                quotas.read_chatgpt_base_url(home)
        self.assertEqual(raised.exception.category, "permanent")
        self.assertEqual(str(raised.exception), quotas.CODEX_CONFIG_TOML_INVALID)

    def test_valid_toml_reads_chatgpt_base_url(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            config = home / ".codex" / "config.toml"
            config.parent.mkdir(parents=True)
            config.write_text(
                'chatgpt_base_url = "https://custom.example/backend-api"\n',
                encoding="utf-8",
            )
            self.assertEqual(
                quotas.read_chatgpt_base_url(home),
                "https://custom.example/backend-api",
            )

    def test_grok_trailer_status_16_is_auth_even_with_data(self) -> None:
        data = build_minimal_grok_billing_frame(57.0, 1784733973)
        trailer = build_grpc_web_trailer_frame(16, "unauthenticated")
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_grok_auth(home)

            def fake_http(method, url, headers=None, body=None, timeout=None):
                return 200, {}, data + trailer

            with patch.object(quotas, "http_request", side_effect=fake_http), patch.object(
                quotas, "upstream_path", return_value=None
            ):
                entries = quotas.fetch_provider("grok", None, home)
        self.assertEqual(entries[0]["error"]["category"], "authentication")
        self.assertNotIn(TEST_GROK_KEY, json.dumps(entries))

    def test_grok_trailer_status_7_without_credential_evidence_is_permanent(self) -> None:
        """Status 7 without credential-shaped message: identity/plan denial → permanent.

        Dossier: x.ai often returns 7 for accounts without a personal team. That is not
        fixed by re-login, so it must not be authentication and must not fall back.
        """
        trailer = build_grpc_web_trailer_frame(7, "resource exhausted region")
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_grok_auth(home)

            def fake_http(method, url, headers=None, body=None, timeout=None):
                return 200, {}, trailer

            with patch.object(quotas, "http_request", side_effect=fake_http), patch.object(
                quotas, "upstream_path", return_value="/fake/codexbar"
            ), patch.object(
                quotas, "upstream_entries", side_effect=AssertionError("status 7 permanent must not fall back")
            ):
                entries = quotas.fetch_provider("grok", None, home)
        err = entries[0]["error"]
        self.assertEqual(err["category"], "permanent")
        self.assertEqual(err["message"], quotas.GROK_PERMISSION_DENIED)
        self._assert_human_user_message(err["message"])

    def test_grok_trailer_status_7_with_credential_evidence_is_authentication(self) -> None:
        """Status 7 with credential-shaped grpc-message → authentication / re-login.

        Same code path as the permanent case above: only the message evidence flips the
        category. Companion must not be consulted (auth is never a fallback category).
        """
        trailer = build_grpc_web_trailer_frame(7, "invalid credential token expired")
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_grok_auth(home)

            def fake_http(method, url, headers=None, body=None, timeout=None):
                return 200, {}, trailer

            with patch.object(quotas, "http_request", side_effect=fake_http), patch.object(
                quotas, "upstream_path", return_value="/fake/codexbar"
            ), patch.object(
                quotas, "upstream_entries", side_effect=AssertionError("status 7 auth must not fall back")
            ):
                entries = quotas.fetch_provider("grok", None, home)
        err = entries[0]["error"]
        self.assertEqual(err["category"], "authentication")
        self.assertEqual(err["message"], quotas.GROK_AUTH_RELOGIN)
        self._assert_human_user_message(err["message"])

    def test_grok_status_7_permission_denied_alone_is_permanent(self) -> None:
        """F2: stock gRPC status-7 text is not credential evidence → permanent."""
        trailer = build_grpc_web_trailer_frame(7, "permission denied")
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_grok_auth(home)

            def fake_http(method, url, headers=None, body=None, timeout=None):
                return 200, {}, trailer

            with patch.object(quotas, "http_request", side_effect=fake_http), patch.object(
                quotas, "upstream_path", return_value="/fake/codexbar"
            ), patch.object(
                quotas,
                "upstream_entries",
                side_effect=AssertionError("status 7 permanent must not fall back"),
            ):
                entries = quotas.fetch_provider("grok", None, home)
        err = entries[0]["error"]
        self.assertEqual(err["category"], "permanent")
        self.assertEqual(err["message"], quotas.GROK_PERMISSION_DENIED)
        self.assertFalse(quotas._grpc_message_suggests_invalid_credentials("permission denied"))

    def test_grok_status_7_invalid_token_is_authentication(self) -> None:
        """F2: strong credential signal on status 7 → authentication / re-login."""
        trailer = build_grpc_web_trailer_frame(7, "invalid token")
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_grok_auth(home)

            def fake_http(method, url, headers=None, body=None, timeout=None):
                return 200, {}, trailer

            with patch.object(quotas, "http_request", side_effect=fake_http), patch.object(
                quotas, "upstream_path", return_value="/fake/codexbar"
            ), patch.object(
                quotas, "upstream_entries", side_effect=AssertionError("status 7 auth must not fall back")
            ):
                entries = quotas.fetch_provider("grok", None, home)
        err = entries[0]["error"]
        self.assertEqual(err["category"], "authentication")
        self.assertEqual(err["message"], quotas.GROK_AUTH_RELOGIN)
        self.assertTrue(quotas._grpc_message_suggests_invalid_credentials("invalid token"))

    def test_grok_trailer_status_8_resource_exhausted_is_permanent_no_fallback(self) -> None:
        """Status 8 RESOURCE_EXHAUSTED: permanent rate-limit, never companion fallback."""
        trailer = build_grpc_web_trailer_frame(8, "resource exhausted")
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_grok_auth(home)

            def fake_http(method, url, headers=None, body=None, timeout=None):
                return 200, {}, trailer

            with patch.object(quotas, "http_request", side_effect=fake_http), patch.object(
                quotas, "upstream_path", return_value="/fake/codexbar"
            ), patch.object(
                quotas,
                "upstream_entries",
                side_effect=AssertionError("status 8 must not fall back to companion"),
            ):
                entries = quotas.fetch_provider("grok", None, home)
        err = entries[0]["error"]
        self.assertEqual(err["category"], "permanent")
        self.assertEqual(err["message"], quotas.GROK_PERMANENT)
        self._assert_human_user_message(err["message"])

    def test_grok_transient_grpc_statuses_delegate_to_upstream_stub(self) -> None:
        """H2: DEADLINE_EXCEEDED(4), UNAVAILABLE(14), INTERNAL(13) fall back when companion present."""
        cases = (
            (4, "timeout"),
            (14, "network"),
            (13, "network"),
        )
        for status, expected_category in cases:
            with self.subTest(status=status), tempfile.TemporaryDirectory() as directory:
                home = Path(directory)
                self._write_grok_auth(home)
                trailer = build_grpc_web_trailer_frame(status, f"grpc-status-{status}")
                upstream_calls: list[str] = []

                def fake_http(method, url, headers=None, body=None, timeout=None):
                    return 200, {}, trailer

                def fake_upstream(provider, source):
                    upstream_calls.append(provider)
                    return [{"provider": "grok", "source": "upstream", "usage": {"primary": None}}]

                with patch.object(quotas, "http_request", side_effect=fake_http), patch.object(
                    quotas, "upstream_path", return_value="/fake/codexbar"
                ), patch.object(quotas, "upstream_entries", side_effect=fake_upstream):
                    entries = quotas.fetch_provider("grok", None, home)

                self.assertEqual(upstream_calls, ["grok"])
                self.assertEqual(entries[0]["source"], "auto")
                self.assertEqual(entries[0]["engine"], "kodexbar")
                self.assertNotIn("error", entries[0])

    def test_grok_transient_grpc_statuses_without_upstream_are_network_or_timeout(self) -> None:
        """H2: without companion, 4/14/13 are human network/timeout, never re-login."""
        cases = (
            (4, "timeout", quotas.GROK_TIMEOUT),
            (14, "network", quotas.GROK_NETWORK),
            (13, "network", quotas.GROK_NETWORK),
        )
        for status, category, message in cases:
            with self.subTest(status=status), tempfile.TemporaryDirectory() as directory:
                home = Path(directory)
                self._write_grok_auth(home)
                trailer = build_grpc_web_trailer_frame(status, f"grpc-status-{status}")

                def fake_http(method, url, headers=None, body=None, timeout=None):
                    return 200, {}, trailer

                with patch.object(quotas, "http_request", side_effect=fake_http), patch.object(
                    quotas, "upstream_path", return_value=None
                ), patch.object(
                    quotas, "upstream_entries", side_effect=AssertionError("must not call without stub")
                ):
                    entries = quotas.fetch_provider("grok", None, home)

                err = entries[0]["error"]
                self.assertEqual(err["category"], category)
                self.assertEqual(err["message"], message)
                self.assertNotEqual(err["category"], "authentication")
                self.assertNotIn("Sign in", err["message"])
                self._assert_human_user_message(err["message"])

    def test_grok_percent_ignores_alien_path_and_rejects_truncated(self) -> None:
        # Alien fixed32 99.0 at path [2] must not beat real 57.0 at [1,1].
        alien = _protobuf_key(2, 5) + struct.pack("<f", 99.0)
        real = build_minimal_grok_billing_message(57.0, 1784733973)
        used, resets, surfaces = quotas.scan_grok_billing_protobuf(alien + real)
        self.assertAlmostEqual(used, 57.0, places=3)
        self.assertIsNotNone(resets)
        self.assertEqual(surfaces, [])

        # Truncated varint after a valid percent must fail closed.
        percent_only = _protobuf_key(1, 5) + struct.pack("<f", 57.0)
        nested = percent_only + b"\x80"
        truncated = _protobuf_key(1, 2) + _encode_varint(len(nested)) + nested
        with self.assertRaises(quotas.FetchFallback):
            quotas.scan_grok_billing_protobuf(truncated)

    def test_http_body_limit_rejects_oversized_payload(self) -> None:
        class HugeStream:
            def read(self, n: int = -1) -> bytes:
                return b"x" * n

        with self.assertRaises(quotas.FetchFallback) as raised:
            quotas.read_http_body_limited(HugeStream(), max_bytes=64)
        self.assertEqual(raised.exception.category, "invalid_response")
        self.assertIn("size limit", str(raised.exception).lower())

    # --- Resilience: schema-drift fallback + human error messages ---

    _USER_JARGON = ("protobuf", "gRPC", "invalid_response", "OSError", "traceback")
    # Widget purge regex from packages/kodexbar/contents/code/providerLogic.js
    # (isUnfetchableProviderError). Native human errors must not match it.
    _UNFETCHABLE_PURGE = re.compile(
        r"\bno\s+(?:available\s+)?fetch\s+strategy\b|"
        r"\bunfetchable\s+provider\b|"
        r"\bprovider\s+cannot\s+be\s+fetched\b",
        re.I,
    )

    def _assert_human_user_message(self, message: str) -> None:
        lowered = message.lower()
        for word in self._USER_JARGON:
            self.assertNotIn(word.lower(), lowered, f"user message must not include {word!r}: {message}")
        self.assertIsNone(
            self._UNFETCHABLE_PURGE.search(message),
            f"user message must not match unfetchable purge regex: {message}",
        )

    def test_codex_schema_drift_delegates_to_upstream_stub(self) -> None:
        """HTTP 200 with unmappable JSON falls back to codexbar when installed."""
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_codex_auth(home)
            upstream_calls: list[tuple[str, str | None]] = []

            def fake_http(method, url, headers=None, body=None, timeout=None):
                return 200, {"Content-Type": "application/json"}, b'{"plan_type":"pro","rate_limit":{}}'

            def fake_upstream(provider, source):
                upstream_calls.append((provider, source))
                return [{"provider": "codex", "source": "upstream", "usage": {"primary": None}}]

            with patch.object(quotas, "http_request", side_effect=fake_http), patch.object(
                quotas, "upstream_path", return_value="/fake/codexbar"
            ), patch.object(quotas, "upstream_entries", side_effect=fake_upstream):
                entries = quotas.fetch_provider("codex", None, home)

        self.assertEqual(upstream_calls, [("codex", None)])
        self.assertEqual(entries[0]["source"], "auto")
        self.assertEqual(entries[0]["engine"], "kodexbar")
        self.assertNotIn("error", entries[0])

    def test_codex_schema_drift_without_upstream_is_human(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_codex_auth(home)

            def fake_http(method, url, headers=None, body=None, timeout=None):
                return 200, {"Content-Type": "application/json"}, b'{"unexpected": true}'

            with patch.object(quotas, "http_request", side_effect=fake_http), patch.object(
                quotas, "upstream_path", return_value=None
            ), patch.object(
                quotas, "upstream_entries", side_effect=AssertionError("must not call without stub")
            ):
                entries = quotas.fetch_provider("codex", None, home)

        err = entries[0]["error"]
        self.assertEqual(err["category"], "invalid_response")
        self.assertEqual(err["message"], quotas.CODEX_INVALID_RESPONSE)
        self.assertIn("codexbar-cli-bin", err["message"])
        self._assert_human_user_message(err["message"])

    def _codex_corrupt_numeric_payload(self, **window_overrides: object) -> bytes:
        """Sample Codex JSON with secondary_window numeric fields overridden (allows NaN/Inf)."""
        payload = sample_codex_usage_payload()
        window = payload["rate_limit"]["secondary_window"]
        assert isinstance(window, dict)
        window.update(window_overrides)
        # Python json allows NaN/Infinity (non-standard) which mirrors corrupt upstream values.
        return json.dumps(payload, allow_nan=True).encode("utf-8")

    def test_codex_corrupt_numerics_delegate_to_upstream_stub(self) -> None:
        """H1: NaN/Inf/out-of-range Codex numerics become invalid_response and delegate."""
        cases = (
            ("reset_at_nan", {"reset_at": float("nan")}),
            ("timestamp_huge", {"reset_at": 1e100}),
            ("window_infinity", {"limit_window_seconds": float("inf")}),
            ("used_percent_negative", {"used_percent": -1}),
            ("used_percent_over_100", {"used_percent": 101}),
            ("used_percent_huge", {"used_percent": 1e308}),
        )
        for name, overrides in cases:
            with self.subTest(case=name), tempfile.TemporaryDirectory() as directory:
                home = Path(directory)
                self._write_codex_auth(home)
                response_body = self._codex_corrupt_numeric_payload(**overrides)
                upstream_calls: list[str] = []

                def fake_http(method, url, headers=None, body=None, timeout=None, _payload=response_body):
                    return 200, {"Content-Type": "application/json"}, _payload

                def fake_upstream(provider, source):
                    upstream_calls.append(provider)
                    return [{"provider": "codex", "source": "upstream", "usage": {"primary": None}}]

                with patch.object(quotas, "http_request", side_effect=fake_http), patch.object(
                    quotas, "upstream_path", return_value="/fake/codexbar"
                ), patch.object(quotas, "upstream_entries", side_effect=fake_upstream):
                    entries = quotas.fetch_provider("codex", None, home)

                self.assertEqual(upstream_calls, ["codex"], msg=name)
                self.assertEqual(entries[0]["source"], "auto", msg=name)
                self.assertEqual(entries[0]["engine"], "kodexbar", msg=name)
                self.assertNotIn("error", entries[0], msg=name)

    def test_codex_corrupt_numerics_without_upstream_are_human_drift(self) -> None:
        """H1: without companion, corrupt numerics surface human schema-drift text."""
        cases = (
            {"reset_at": float("nan")},
            {"reset_at": 1e100},
            {"limit_window_seconds": float("inf")},
            {"used_percent": -1},
            {"used_percent": 101},
            {"used_percent": 1e308},
        )
        for overrides in cases:
            with self.subTest(overrides=overrides), tempfile.TemporaryDirectory() as directory:
                home = Path(directory)
                self._write_codex_auth(home)
                response_body = self._codex_corrupt_numeric_payload(**overrides)

                def fake_http(method, url, headers=None, body=None, timeout=None, _payload=response_body):
                    return 200, {"Content-Type": "application/json"}, _payload

                with patch.object(quotas, "http_request", side_effect=fake_http), patch.object(
                    quotas, "upstream_path", return_value=None
                ), patch.object(
                    quotas, "upstream_entries", side_effect=AssertionError("must not call without stub")
                ):
                    entries = quotas.fetch_provider("codex", None, home)

                err = entries[0]["error"]
                self.assertEqual(err["category"], "invalid_response")
                self.assertEqual(err["message"], quotas.CODEX_INVALID_RESPONSE)
                self.assertIn("codexbar-cli-bin", err["message"])
                self._assert_human_user_message(err["message"])

    def test_grok_out_of_range_used_percent_is_invalid_response(self) -> None:
        """F1: Grok map_grok_usage rejects usedPercent outside [0, 100]."""
        for percent in (-1.0, 101.0, 1e308):
            with self.subTest(percent=percent):
                with self.assertRaises(quotas.FetchFallback) as raised:
                    quotas.map_grok_usage(percent, None, None)
                self.assertEqual(raised.exception.category, "invalid_response")

    def test_grok_protobuf_garbage_delegates_to_upstream_stub(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_grok_auth(home)
            upstream_calls: list[str] = []

            def fake_http(method, url, headers=None, body=None, timeout=None):
                return 200, {}, b"\x00\x00\x00\x00\x04notp"

            def fake_upstream(provider, source):
                upstream_calls.append(provider)
                return [{"provider": "grok", "source": "upstream", "usage": {"primary": None}}]

            with patch.object(quotas, "http_request", side_effect=fake_http), patch.object(
                quotas, "upstream_path", return_value="/fake/codexbar"
            ), patch.object(quotas, "upstream_entries", side_effect=fake_upstream):
                entries = quotas.fetch_provider("grok", None, home)

        self.assertEqual(upstream_calls, ["grok"])
        self.assertEqual(entries[0]["source"], "auto")
        self.assertEqual(entries[0]["engine"], "kodexbar")

    def test_grok_protobuf_garbage_without_upstream_is_human(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_grok_auth(home)

            def fake_http(method, url, headers=None, body=None, timeout=None):
                # Truncated varint after a valid percent path: invalid_response.
                percent = _protobuf_key(1, 5) + struct.pack("<f", 57.0)
                nested = percent + b"\x80"
                message = _protobuf_key(1, 2) + _encode_varint(len(nested)) + nested
                frame = b"\x00" + len(message).to_bytes(4, "big") + message
                return 200, {}, frame

            with patch.object(quotas, "http_request", side_effect=fake_http), patch.object(
                quotas, "upstream_path", return_value=None
            ):
                entries = quotas.fetch_provider("grok", None, home)

        err = entries[0]["error"]
        self.assertEqual(err["category"], "invalid_response")
        self.assertEqual(err["message"], quotas.GROK_INVALID_RESPONSE)
        self.assertIn("codexbar-cli-bin", err["message"])
        self._assert_human_user_message(err["message"])

    def test_codex_missing_token_never_delegates(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            # No auth.json
            with patch.object(quotas, "upstream_path", return_value="/fake/codexbar"), patch.object(
                quotas, "upstream_entries", side_effect=AssertionError("must not delegate on auth")
            ):
                entries = quotas.fetch_provider("codex", None, home)
        self.assertEqual(entries[0]["error"]["category"], "authentication")
        self.assertEqual(entries[0]["error"]["message"], quotas.CODEX_AUTH_RELOGIN)
        self._assert_human_user_message(entries[0]["error"]["message"])

    def test_network_and_timeout_still_delegate_with_stub(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_codex_auth(home)
            self._write_grok_auth(home)

            def boom_network(method, url, headers=None, body=None, timeout=None):
                raise quotas.FetchFallback(quotas.HTTP_REQUEST_FAILED, "network", True)

            def boom_timeout(method, url, headers=None, body=None, timeout=None):
                raise quotas.FetchFallback("HTTP timeout failure for POST", "timeout", True)

            def companion_for_provider(provider, source):
                return [
                    {
                        "provider": provider,
                        "source": "upstream",
                        "usage": {"primary": None},
                    }
                ]

            with patch.object(quotas, "upstream_path", return_value="/fake/codexbar"), patch.object(
                quotas,
                "upstream_entries",
                side_effect=companion_for_provider,
            ) as upstream:
                with patch.object(quotas, "http_request", side_effect=boom_network):
                    codex_entries = quotas.fetch_provider("codex", None, home)
                with patch.object(quotas, "http_request", side_effect=boom_timeout):
                    grok_entries = quotas.fetch_provider("grok", None, home)

        self.assertEqual(codex_entries[0]["source"], "auto")
        self.assertEqual(codex_entries[0]["engine"], "kodexbar")
        self.assertEqual(codex_entries[0]["provider"], "codex")
        self.assertEqual(grok_entries[0]["source"], "auto")
        self.assertEqual(grok_entries[0]["engine"], "kodexbar")
        self.assertEqual(grok_entries[0]["provider"], "grok")
        self.assertGreaterEqual(upstream.call_count, 2)

    def test_network_without_stub_is_human(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_codex_auth(home)
            self._write_grok_auth(home)

            def boom(method, url, headers=None, body=None, timeout=None):
                raise quotas.FetchFallback(quotas.HTTP_REQUEST_FAILED, "network", True)

            with patch.object(quotas, "http_request", side_effect=boom), patch.object(
                quotas, "upstream_path", return_value=None
            ):
                codex = quotas.fetch_provider("codex", None, home)
                grok = quotas.fetch_provider("grok", None, home)

        self.assertEqual(codex[0]["error"]["message"], quotas.CODEX_NETWORK)
        self.assertEqual(grok[0]["error"]["message"], quotas.GROK_NETWORK)
        self._assert_human_user_message(codex[0]["error"]["message"])
        self._assert_human_user_message(grok[0]["error"]["message"])

    def test_permanent_no_plan_style_never_delegates(self) -> None:
        """Non-parse permanent failures must not fall back to codexbar."""
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_codex_auth(home)

            def fake_http(method, url, headers=None, body=None, timeout=None):
                return 404, {}, b"not found"

            with patch.object(quotas, "http_request", side_effect=fake_http), patch.object(
                quotas, "upstream_path", return_value="/fake/codexbar"
            ), patch.object(
                quotas, "upstream_entries", side_effect=AssertionError("must not delegate permanent")
            ):
                entries = quotas.fetch_provider("codex", None, home)

        self.assertEqual(entries[0]["error"]["category"], "permanent")
        self.assertEqual(entries[0]["error"]["message"], quotas.CODEX_PERMANENT)
        self._assert_human_user_message(entries[0]["error"]["message"])

    def test_native_and_companion_both_fail_uses_dual_failure_message(self) -> None:
        """H3: when companion was tried and also failed, do not advise installing it."""
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_codex_auth(home)
            self._write_grok_auth(home)

            def fake_codex_http(method, url, headers=None, body=None, timeout=None):
                return 200, {"Content-Type": "application/json"}, b'{"unexpected": true}'

            def boom_upstream(provider, source):
                raise quotas.FetchFallback(
                    "upstream codexbar returned secret-should-not-leak TOKEN=abc",
                    "timeout",
                    True,
                )

            with patch.object(quotas, "http_request", side_effect=fake_codex_http), patch.object(
                quotas, "upstream_path", return_value="/fake/codexbar"
            ), patch.object(quotas, "upstream_entries", side_effect=boom_upstream):
                codex_entries = quotas.fetch_provider("codex", None, home)

            trailer = build_grpc_web_trailer_frame(14, "unavailable")
            with patch.object(
                quotas, "http_request", side_effect=lambda *a, **k: (200, {}, trailer)
            ), patch.object(quotas, "upstream_path", return_value="/fake/codexbar"), patch.object(
                quotas, "upstream_entries", side_effect=boom_upstream
            ):
                grok_entries = quotas.fetch_provider("grok", None, home)

        codex_err = codex_entries[0]["error"]
        self.assertEqual(codex_err["message"], quotas.CODEX_BOTH_FAILED)
        self.assertEqual(codex_err["category"], "invalid_response")
        self.assertNotIn("Install the codexbar-cli-bin", codex_err["message"])
        self.assertNotIn("secret-should-not-leak", codex_err["message"])
        self.assertNotIn("TOKEN=abc", codex_err["message"])
        self._assert_human_user_message(codex_err["message"])

        grok_err = grok_entries[0]["error"]
        self.assertEqual(grok_err["message"], quotas.GROK_BOTH_FAILED)
        self.assertEqual(grok_err["category"], "network")
        self.assertNotIn("Install the codexbar-cli-bin", grok_err["message"])
        self.assertNotIn("secret-should-not-leak", grok_err["message"])
        self._assert_human_user_message(grok_err["message"])

    def test_fallback_companion_structured_error_does_not_leak_upstream_text(self) -> None:
        """F3: companion error entry on FALLBACK path → BOTH_FAILED, no TOKEN leak."""
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_codex_auth(home)

            def fake_codex_http(method, url, headers=None, body=None, timeout=None):
                return 200, {"Content-Type": "application/json"}, b'{"unexpected": true}'

            def companion_error_entry(provider, source):
                # Valid JSON companion response with a structured error (not a raised FetchFallback).
                return [
                    {
                        "provider": provider,
                        "source": "upstream",
                        "error": {
                            "message": "upstream blew up TOKEN=abc do-not-leak",
                            "category": "timeout",
                            "retryable": True,
                        },
                    }
                ]

            with patch.object(quotas, "http_request", side_effect=fake_codex_http), patch.object(
                quotas, "upstream_path", return_value="/fake/codexbar"
            ), patch.object(quotas, "upstream_entries", side_effect=companion_error_entry):
                entries = quotas.fetch_provider("codex", None, home)

        dumped = json.dumps(entries)
        self.assertNotIn("TOKEN=abc", dumped)
        self.assertNotIn("do-not-leak", dumped)
        err = entries[0]["error"]
        self.assertEqual(err["message"], quotas.CODEX_BOTH_FAILED)
        self.assertEqual(err["category"], "invalid_response")
        self._assert_human_user_message(err["message"])

    def test_fallback_companion_usable_usage_still_passthrough(self) -> None:
        """F3: companion usage success on FALLBACK path is deep-sanitized, not raw passthrough."""
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_codex_auth(home)

            def fake_codex_http(method, url, headers=None, body=None, timeout=None):
                return 200, {"Content-Type": "application/json"}, b'{"unexpected": true}'

            def companion_usage(provider, source):
                return [{"provider": "codex", "source": "upstream", "usage": {"primary": {"usedPercent": 12}}}]

            with patch.object(quotas, "http_request", side_effect=fake_codex_http), patch.object(
                quotas, "upstream_path", return_value="/fake/codexbar"
            ), patch.object(quotas, "upstream_entries", side_effect=companion_usage):
                entries = quotas.fetch_provider("codex", None, home)

        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["source"], "auto")
        self.assertEqual(entries[0]["engine"], "kodexbar")
        self.assertNotIn("error", entries[0])
        self.assertEqual(entries[0]["usage"]["primary"]["usedPercent"], 12.0)

    def test_fallback_mixed_list_other_provider_usage_is_dual_failure(self) -> None:
        """F3 root: mixed [codex error TOKEN=mixed, grok usage] for codex → dual fail, no leak."""
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_codex_auth(home)

            def fake_codex_http(method, url, headers=None, body=None, timeout=None):
                return 200, {"Content-Type": "application/json"}, b'{"unexpected": true}'

            def companion_mixed(provider, source):
                return [
                    {
                        "provider": "codex",
                        "source": "upstream",
                        "error": {
                            "message": "codex failed TOKEN=mixed",
                            "category": "timeout",
                            "retryable": True,
                        },
                    },
                    {
                        "provider": "grok",
                        "source": "upstream",
                        "usage": {"primary": {"usedPercent": 40}},
                    },
                ]

            with patch.object(quotas, "http_request", side_effect=fake_codex_http), patch.object(
                quotas, "upstream_path", return_value="/fake/codexbar"
            ), patch.object(quotas, "upstream_entries", side_effect=companion_mixed):
                entries = quotas.fetch_provider("codex", None, home)

        dumped = json.dumps(entries)
        self.assertNotIn("TOKEN=mixed", dumped)
        self.assertNotIn("grok", dumped.lower())
        self.assertEqual(len(entries), 1)
        err = entries[0]["error"]
        self.assertEqual(err["message"], quotas.CODEX_BOTH_FAILED)
        self.assertEqual(err["category"], "invalid_response")
        self._assert_human_user_message(err["message"])

    def test_fallback_mixed_list_keeps_only_requested_provider_usage(self) -> None:
        """F3 root: mixed [codex error TOKEN=mixed, codex usage] → only sanitized usage."""
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_codex_auth(home)

            def fake_codex_http(method, url, headers=None, body=None, timeout=None):
                return 200, {"Content-Type": "application/json"}, b'{"unexpected": true}'

            def companion_mixed(provider, source):
                return [
                    {
                        "provider": "codex",
                        "source": "upstream",
                        "error": {
                            "message": "codex failed TOKEN=mixed",
                            "category": "timeout",
                            "retryable": True,
                        },
                    },
                    {
                        "provider": "codex",
                        "source": "upstream",
                        "usage": {"primary": {"usedPercent": 22}},
                        "engine": "codexbar",
                    },
                ]

            with patch.object(quotas, "http_request", side_effect=fake_codex_http), patch.object(
                quotas, "upstream_path", return_value="/fake/codexbar"
            ), patch.object(quotas, "upstream_entries", side_effect=companion_mixed):
                entries = quotas.fetch_provider("codex", None, home)

        dumped = json.dumps(entries)
        self.assertNotIn("TOKEN=mixed", dumped)
        self.assertEqual(len(entries), 1)
        self.assertNotIn("error", entries[0])
        self.assertEqual(entries[0]["provider"], "codex")
        self.assertEqual(entries[0]["usage"]["primary"]["usedPercent"], 22.0)
        self.assertEqual(entries[0]["source"], "auto")
        self.assertEqual(entries[0]["engine"], "kodexbar")
        self.assertEqual(set(entries[0].keys()), {"provider", "source", "usage", "engine", "profileId"})

    def test_fallback_usage_null_is_not_usable(self) -> None:
        """F3 root: usage: null for requested provider → dual failure."""
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_codex_auth(home)

            def fake_codex_http(method, url, headers=None, body=None, timeout=None):
                return 200, {"Content-Type": "application/json"}, b'{"unexpected": true}'

            def companion_null_usage(provider, source):
                return [{"provider": "codex", "source": "upstream", "usage": None}]

            with patch.object(quotas, "http_request", side_effect=fake_codex_http), patch.object(
                quotas, "upstream_path", return_value="/fake/codexbar"
            ), patch.object(quotas, "upstream_entries", side_effect=companion_null_usage):
                entries = quotas.fetch_provider("codex", None, home)

        self.assertEqual(entries[0]["error"]["message"], quotas.CODEX_BOTH_FAILED)

    def test_fallback_strips_sibling_secret_fields(self) -> None:
        """F3 root: valid usage for provider + sibling secret → secret discarded."""
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_codex_auth(home)

            def fake_codex_http(method, url, headers=None, body=None, timeout=None):
                return 200, {"Content-Type": "application/json"}, b'{"unexpected": true}'

            def companion_with_secret(provider, source):
                return [
                    {
                        "provider": "codex",
                        "source": "upstream",
                        "usage": {"primary": {"usedPercent": 5}},
                        "secret": "do-not-propagate-secret",
                        "engine": "codexbar",
                    }
                ]

            with patch.object(quotas, "http_request", side_effect=fake_codex_http), patch.object(
                quotas, "upstream_path", return_value="/fake/codexbar"
            ), patch.object(quotas, "upstream_entries", side_effect=companion_with_secret):
                entries = quotas.fetch_provider("codex", None, home)

        dumped = json.dumps(entries)
        self.assertNotIn("do-not-propagate-secret", dumped)
        self.assertNotIn("secret", dumped)
        self.assertEqual(entries[0]["usage"]["primary"]["usedPercent"], 5.0)
        self.assertEqual(entries[0]["source"], "auto")
        self.assertEqual(entries[0]["engine"], "kodexbar")
        self.assertEqual(set(entries[0].keys()), {"provider", "source", "usage", "engine", "profileId"})

    def test_fallback_used_percent_out_of_range_is_not_usable(self) -> None:
        """F3 root: usedPercent 101 in companion usage → dual failure."""
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_codex_auth(home)

            def fake_codex_http(method, url, headers=None, body=None, timeout=None):
                return 200, {"Content-Type": "application/json"}, b'{"unexpected": true}'

            def companion_bad_percent(provider, source):
                return [
                    {
                        "provider": "codex",
                        "source": "upstream",
                        "usage": {"primary": {"usedPercent": 101}},
                    }
                ]

            with patch.object(quotas, "http_request", side_effect=fake_codex_http), patch.object(
                quotas, "upstream_path", return_value="/fake/codexbar"
            ), patch.object(quotas, "upstream_entries", side_effect=companion_bad_percent):
                entries = quotas.fetch_provider("codex", None, home)

        self.assertEqual(entries[0]["error"]["message"], quotas.CODEX_BOTH_FAILED)
        self.assertEqual(entries[0]["error"]["category"], "invalid_response")

    def test_fallback_deep_sanitize_strips_nested_tokens(self) -> None:
        """F3: nested usage.token/raw and token-like source/engine never leave the fallback path."""
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_codex_auth(home)

            def fake_codex_http(method, url, headers=None, body=None, timeout=None):
                return 200, {"Content-Type": "application/json"}, b'{"unexpected": true}'

            def companion_deep_tokens(provider, source):
                return [
                    {
                        "provider": "codex",
                        "source": "TOKEN=source",
                        "engine": "TOKEN=engine",
                        "usage": {
                            "token": "TOKEN=deep",
                            "raw": {"leak": "TOKEN=raw"},
                            "primary": {
                                "usedPercent": 33,
                                "resetsAt": "2026-07-21T12:00:00Z",
                                "token": "TOKEN=window",
                                "raw": "TOKEN=winraw",
                            },
                            "secondary": None,
                        },
                        "secret": "TOKEN=sibling",
                    }
                ]

            with patch.object(quotas, "http_request", side_effect=fake_codex_http), patch.object(
                quotas, "upstream_path", return_value="/fake/codexbar"
            ), patch.object(quotas, "upstream_entries", side_effect=companion_deep_tokens):
                entries = quotas.fetch_provider("codex", None, home)

        dumped = json.dumps(entries)
        self.assertNotIn("TOKEN=", dumped)
        self.assertEqual(len(entries), 1)
        entry = entries[0]
        self.assertNotIn("error", entry)
        self.assertEqual(entry["provider"], "codex")
        self.assertEqual(entry["source"], "auto")
        self.assertEqual(entry["engine"], "kodexbar")
        self.assertEqual(set(entry.keys()), {"provider", "source", "usage", "engine", "profileId"})
        self.assertEqual(set(entry["usage"].keys()), {"primary", "secondary"})
        self.assertEqual(
            entry["usage"]["primary"],
            {"usedPercent": 33.0, "resetsAt": "2026-07-21T12:00:00Z"},
        )
        self.assertIsNone(entry["usage"]["secondary"])

    def test_fallback_giant_used_percent_integer_is_not_usable(self) -> None:
        """F1: companion usedPercent as a 310-digit integer is unusable without OverflowError."""
        giant = int("9" * 310)
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self._write_codex_auth(home)

            def fake_codex_http(method, url, headers=None, body=None, timeout=None):
                return 200, {"Content-Type": "application/json"}, b'{"unexpected": true}'

            def companion_giant(provider, source):
                return [
                    {
                        "provider": "codex",
                        "source": "oauth",
                        "usage": {"primary": {"usedPercent": giant}},
                    }
                ]

            with patch.object(quotas, "http_request", side_effect=fake_codex_http), patch.object(
                quotas, "upstream_path", return_value="/fake/codexbar"
            ), patch.object(quotas, "upstream_entries", side_effect=companion_giant):
                entries = quotas.fetch_provider("codex", None, home)

        self.assertEqual(entries[0]["error"]["message"], quotas.CODEX_BOTH_FAILED)
        self.assertEqual(entries[0]["error"]["category"], "invalid_response")

    def test_codex_finite_number_rejects_giant_integer(self) -> None:
        """F1: native numeric path treats giant ints as non-finite without crashing."""
        giant = int("1" * 310)
        self.assertIsNone(quotas._codex_finite_number(giant))
        with self.assertRaises(quotas.FetchFallback) as raised:
            quotas.map_codex_window({"used_percent": giant})
        self.assertEqual(raised.exception.category, "invalid_response")
        with self.assertRaises(quotas.FetchFallback) as raised_grok:
            quotas.map_grok_usage(giant, None, None)
        self.assertEqual(raised_grok.exception.category, "invalid_response")

    def test_passthrough_delegation_still_propagates_companion_error(self) -> None:
        """F3: normal (non-fallback) passthrough keeps companion error text contract."""
        def companion_error(provider, source):
            return [
                {
                    "provider": "antigravity",
                    "source": "auto",
                    "error": {
                        "message": "antigravity TOKEN=passthrough-ok",
                        "category": "permanent",
                        "retryable": False,
                    },
                }
            ]

        with patch.object(quotas, "upstream_path", return_value="/fake/codexbar"), patch.object(
            quotas, "upstream_entries", side_effect=companion_error
        ):
            entries = quotas.fetch_provider("antigravity", None)

        self.assertIn("TOKEN=passthrough-ok", entries[0]["error"]["message"])

    # Suffixes (and _MISSING_* pattern) that mark user-visible message constants.
    # Discover automatically so a new constant fails this test if unsanitized.
    _VISIBLE_MESSAGE_SUFFIXES = (
        "_RELOGIN",
        "_NETWORK",
        "_TIMEOUT",
        "_INVALID_RESPONSE",
        "_PERMANENT",
        "_BOTH_FAILED",
        "_FAILED",
        "_MALFORMED",
        "_UNREADABLE",
        "_INVALID_JSON",
        "_NOT_FOUND",
        "_CONFIG_TOML_INVALID",
        "_GUIDANCE",
        "_PERMISSION_DENIED",
        "_AUTH_EXPIRED",
        "_EXPIRED",
    )
    _VISIBLE_MISSING_NAME = re.compile(r"_MISSING_[A-Z0-9_]+$")

    @classmethod
    def _iter_visible_message_constants(cls) -> list[tuple[str, str]]:
        """All module string constants that match visible-message name conventions."""
        found: list[tuple[str, str]] = []
        for name in dir(quotas):
            if name.startswith("_"):
                continue
            if not (
                any(name.endswith(suffix) for suffix in cls._VISIBLE_MESSAGE_SUFFIXES)
                or cls._VISIBLE_MISSING_NAME.search(name)
            ):
                continue
            value = getattr(quotas, name)
            if isinstance(value, str):
                found.append((name, value))
        return sorted(found)

    def test_user_visible_native_errors_have_no_technical_jargon(self) -> None:
        """H4: every user-visible message constant is free of jargon and purge phrases."""
        named = self._iter_visible_message_constants()
        self.assertTrue(named, "expected at least one visible message constant by name convention")
        names = [name for name, _ in named]
        # Core providers must contribute constants; missing discovery is a test bug.
        self.assertTrue(any(n.startswith("CODEX_") for n in names), names)
        self.assertTrue(any(n.startswith("GROK_") for n in names), names)
        self.assertIn("FIRST_RUN_CLAUDE_GUIDANCE", names)
        self.assertIn("CODEX_CONFIG_TOML_INVALID", names)
        self.assertIn("GROK_PERMISSION_DENIED", names)
        self.assertIn("CODEX_AUTH_MISSING_TOKENS", names)
        self.assertIn("GROK_AUTH_MISSING_KEY", names)
        self.assertIn("HTTP_REQUEST_FAILED", names)
        self.assertIn("CODEX_AUTH_EXPIRED", names)

        for name, message in named:
            with self.subTest(constant=name):
                self._assert_human_user_message(message)
        # TOML invalid must be actionable (not "were ignored").
        self.assertNotIn("were ignored", quotas.CODEX_CONFIG_TOML_INVALID.lower())
        self.assertIn("fix or remove", quotas.CODEX_CONFIG_TOML_INVALID.lower())




    def test_profiles_missing_sidecar_yields_synthetic_default(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            profiles = quotas.resolve_provider_profiles(["codex", "claude"], home)
            self.assertEqual([p.profile_id for p in profiles], ["default", "default"])
            self.assertTrue(all(p.allows_upstream_fallback for p in profiles))

    def test_profiles_json_two_codex_accounts(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            suite = home / ".config" / "kodexbar-suite"
            suite.mkdir(parents=True)
            auth_a = home / "a" / "auth.json"
            auth_b = home / "b" / "auth.json"
            auth_a.parent.mkdir()
            auth_b.parent.mkdir()
            auth_a.write_text("{}", encoding="utf-8")
            auth_b.write_text("{}", encoding="utf-8")
            (suite / "profiles.json").write_text(
                json.dumps(
                    {
                        "version": 1,
                        "providers": {
                            "codex": {
                                "profiles": [
                                    {
                                        "id": "work",
                                        "label": "Trabajo",
                                        "credentialSource": {
                                            "kind": "codex-auth",
                                            "authFile": str(auth_a),
                                        },
                                    },
                                    {
                                        "id": "personal",
                                        "label": "Personal",
                                        "credentialSource": {
                                            "kind": "codex-auth",
                                            "authFile": str(auth_b),
                                        },
                                    },
                                ]
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )
            profiles = quotas.resolve_provider_profiles(["codex"], home)
            self.assertEqual([p.profile_id for p in profiles], ["work", "personal"])
            self.assertEqual(profiles[0].profile_label, "Trabajo")
            self.assertFalse(profiles[0].allows_upstream_fallback)
            self.assertEqual(profiles[0].credential_source.auth_file, auth_a.resolve())

    def test_profiles_invalid_json_is_config_error(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            suite = home / ".config" / "kodexbar-suite"
            suite.mkdir(parents=True)
            (suite / "profiles.json").write_text("{not-json", encoding="utf-8")
            with self.assertRaises(quotas.ProfilesConfigError):
                quotas.load_profiles_document(home)

    def test_multi_profile_codex_two_auth_files(self) -> None:
        """Two codex-auth profiles produce two stamped entries with independent credentials."""
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            suite = home / ".config" / "kodexbar-suite"
            suite.mkdir(parents=True)
            work_auth = home / "work" / "auth.json"
            personal_auth = home / "personal" / "auth.json"
            work_auth.parent.mkdir()
            personal_auth.parent.mkdir()
            work_auth.write_text(
                json.dumps({"tokens": {"access_token": TEST_CODEX_TOKEN, "account_id": "acct-work"}}),
                encoding="utf-8",
            )
            personal_auth.write_text(
                json.dumps({"tokens": {"access_token": TEST_CODEX_TOKEN + "-2", "account_id": "acct-personal"}}),
                encoding="utf-8",
            )
            (suite / "profiles.json").write_text(
                json.dumps(
                    {
                        "version": 1,
                        "providers": {
                            "codex": {
                                "profiles": [
                                    {
                                        "id": "work",
                                        "label": "Trabajo",
                                        "credentialSource": {
                                            "kind": "codex-auth",
                                            "authFile": str(work_auth),
                                        },
                                    },
                                    {
                                        "id": "personal",
                                        "label": "Personal",
                                        "credentialSource": {
                                            "kind": "codex-auth",
                                            "authFile": str(personal_auth),
                                        },
                                    },
                                ]
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )
            seen_account_headers: list[str | None] = []

            def fake_http(method, url, headers, body, timeout):
                seen_account_headers.append(headers.get("ChatGPT-Account-Id"))
                payload = {
                    "rate_limit": {
                        "primary_window": {
                            "used_percent": 10 if headers.get("ChatGPT-Account-Id") == "acct-work" else 40,
                            "reset_at": 1_800_000_000,
                            "limit_window_seconds": 18000,
                        },
                        "secondary_window": {
                            "used_percent": 20,
                            "reset_at": 1_800_100_000,
                            "limit_window_seconds": 604800,
                        },
                    },
                    "plan_type": "pro",
                }
                return 200, {}, json.dumps(payload).encode("utf-8")

            with patch.object(quotas, "http_request", side_effect=fake_http):
                profiles = quotas.resolve_provider_profiles(["codex"], home)
                entries = quotas.fetch_profiles(profiles, "auto", home)
            self.assertEqual(len(entries), 2)
            self.assertEqual([e["profileId"] for e in entries], ["work", "personal"])
            self.assertEqual([e.get("profileLabel") for e in entries], ["Trabajo", "Personal"])
            # Parallel workers may complete out of order; identity of both accounts still fetched.
            self.assertEqual(set(seen_account_headers), {"acct-work", "acct-personal"})
            self.assertNotIn(TEST_CODEX_TOKEN, json.dumps(entries))
            self.assertNotIn(str(work_auth), json.dumps(entries))

    def test_secondary_profile_skips_unscoped_upstream_fallback(self) -> None:
        profile = quotas.ProviderProfile(
            provider="codex",
            profile_id="personal",
            profile_label="Personal",
            credential_source=quotas.CredentialSource(kind="default"),
            provider_order=0,
            profile_order=1,
        )
        with patch.object(
            quotas,
            "fetch_codex",
            side_effect=quotas.FetchFallback("network boom", "network", True),
        ), patch.object(quotas, "upstream_path", return_value="/fake/codexbar") as upstream:
            entries = quotas.fetch_provider("codex", "auto", profile=profile)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["profileId"], "personal")
        self.assertIn("error", entries[0])
        upstream.assert_not_called()

    def test_claude_profiles_keep_usage_and_cooldowns_separate(self) -> None:
        home = quotas.home_directory()
        secondary = home / "accounts/claude/work"
        secondary.mkdir(parents=True)
        principal_payload = {"five_hour": {"utilization": 10}}
        work_payload = {"five_hour": {"utilization": 70}}
        quotas.remember_claude_usage(home, principal_payload)
        with patch.object(quotas, "claude_access_token", return_value="work-token"), patch.object(
            quotas, "refresh_claude_credentials", return_value="work-token"
        ), patch.object(quotas, "http_get", return_value=(200, json.dumps(work_payload).encode())) as http:
            work = quotas.fetch_claude(home, config_dir=secondary)
            again = quotas.fetch_claude(home, config_dir=secondary)
        self.assertEqual(http.call_count, 1)
        self.assertEqual(work["usage"]["primary"]["usedPercent"], 70)
        self.assertEqual(again["usage"]["primary"]["usedPercent"], 70)
        self.assertEqual(quotas.fetch_claude(home)["usage"]["primary"]["usedPercent"], 10)
        quotas.note_claude_usage_poll(home, config_dir=secondary)
        self.assertTrue(quotas.claude_usage_poll_cooling(home, config_dir=secondary))
        self.assertFalse(quotas.claude_usage_poll_cooling(home))

    def test_explicit_profiles_never_use_ambient_upstream_sources(self) -> None:
        for profile_id in ("work", "default"):
            profile = quotas.ProviderProfile(
                "codex", profile_id, "Work",
                quotas.CredentialSource(kind="codex-auth", auth_file=Path("/accounts/work/auth.json")),
                0, 0,
            )
            with self.subTest(profile_id=profile_id), patch.object(
                quotas, "upstream_entries", side_effect=AssertionError("ambient account queried")
            ), patch.object(quotas, "fetch_codex", side_effect=quotas.FetchFallback("offline", "network", True)):
                for source in ("auto", "cli", "web"):
                    result = quotas.fetch_provider("codex", source, profile=profile)
                    self.assertEqual(result[0]["profileId"], profile_id)
                    self.assertIn("error", result[0])

    def test_profiles_validate_and_list_commands(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            env = os.environ.copy()
            env["HOME"] = str(home)
            result = subprocess.run(
                [os.sys.executable, str(ENGINE), "profiles", "validate"],
                env=env,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0)
            self.assertIn("no profiles.json", result.stdout)
            result_list = subprocess.run(
                [os.sys.executable, str(ENGINE), "profiles", "list", "--json"],
                env=env,
                text=True,
                capture_output=True,
                check=True,
            )
            rows = json.loads(result_list.stdout)
            self.assertTrue(any(row.get("profileId") == "default" for row in rows))


    def test_add_managed_profile_writes_sidecar_and_login_skips_secondary_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            with patch.object(quotas, "home_directory", return_value=home), patch.dict(
                os.environ, {"HOME": str(home)}, clear=False
            ):
                profile = quotas.add_managed_profile("codex", "Personal", home)
                self.assertEqual(profile.profile_id, "personal")
                self.assertEqual(profile.credential_source.kind, "codex-auth")
                self.assertTrue(profile.credential_source.auth_file.parent.is_dir())
                document = quotas.load_profiles_document(home)
                self.assertIsNotNone(document)
                assert document is not None
                ids = [item.profile_id for item in document["codex"]]
                self.assertEqual(ids[0], "default")
                self.assertIn("personal", ids)
                # Secondary profile must not use ambient upstream fallback.
                self.assertFalse(
                    next(item for item in document["codex"] if item.profile_id == "personal").allows_upstream_fallback
                )
                quotas.remove_managed_profile("codex", "personal", home)
                remaining = quotas.load_profiles_document(home)
                self.assertTrue(remaining is None or "codex" not in remaining)

    def test_profile_file_deletion_rejects_traversal_and_symlinked_provider(self) -> None:
        home = quotas.home_directory()
        outside = home / "outside"
        victim = outside / "work"
        victim.mkdir(parents=True)
        (victim / "keep.txt").write_text("valuable data")
        root = quotas.accounts_root_path(home)
        root.mkdir(parents=True)
        (root / "codex").symlink_to(outside, target_is_directory=True)
        for provider in ("codex", "../../../outside"):
            with self.subTest(provider=provider):
                profile = quotas.ProviderProfile(provider, "work", None, quotas.CredentialSource("default"), 0, 0)
                quotas.write_profiles_document({provider: [profile]}, home)
                before = quotas.profiles_config_path(home).read_bytes()
                with self.assertRaises(ValueError):
                    quotas.remove_managed_profile(provider, "work", home, delete_files=True)
                self.assertEqual((victim / "keep.txt").read_text(), "valuable data")
                self.assertEqual(quotas.profiles_config_path(home).read_bytes(), before)

    def test_profile_file_deletion_removes_only_requested_managed_account(self) -> None:
        home = quotas.home_directory()
        profile = quotas.add_managed_profile("claude", "Work", home)
        account = profile.credential_source.config_dir
        (account / ".credentials.json").write_text("test-token")
        quotas.remove_managed_profile("claude", profile.profile_id, home, delete_files=True)
        self.assertFalse(account.exists())

    def test_profiles_add_cli_creates_profile(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            env = os.environ.copy()
            env["HOME"] = str(home)
            result = subprocess.run(
                [
                    os.sys.executable,
                    str(ENGINE),
                    "profiles",
                    "add",
                    "--provider",
                    "claude",
                    "--label",
                    "Work",
                ],
                env=env,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            payload = json.loads(result.stdout.strip().splitlines()[0])
            self.assertEqual(payload["provider"], "claude")
            self.assertEqual(payload["profileId"], "work")


@unittest.skipUnless(Path("/proc/self/stat").is_file(), "needs Linux /proc")
class BrowserGuardTests(unittest.TestCase):
    """Background quota reads never open a browser, even when agy asks for a sign-in."""

    # Like agy without internet: the silent token refresh fails, so it opens a
    # browser sign-in and waits for a callback that never comes.
    FAKE_AGY = textwrap.dedent(
        """
        import subprocess, sys, time
        subprocess.run(["xdg-open", "https://accounts.example.invalid/o/oauth2/auth"], check=False)
        if sys.argv[1] == "sign-in":
            time.sleep(60)
        """
    )
    # Like codexbar: agy runs in a process group of its own and codexbar waits for it.
    FAKE_UPSTREAM = textwrap.dedent(
        """
        import json, os, subprocess, sys
        mode = os.environ["FAKE_AGY_MODE"]
        agy = subprocess.Popen([sys.executable, "-c", AGY, mode], start_new_session=True)
        raw = open(f"/proc/{agy.pid}/stat", "rb").read()
        with open(os.environ["FAKE_AGY_PID_FILE"], "w", encoding="utf-8") as handle:
            handle.write(f"{agy.pid} {raw[raw.rfind(b')') + 2:].split()[19].decode()}")
        agy.wait()
        if mode == "page-then-data":
            print(json.dumps([{"provider": "antigravity", "source": "cli", "usage": {"identity": {}}}]))
            raise SystemExit(0)
        print(json.dumps([{"provider": "antigravity", "error": {"message": "auth timed out"}}]))
        raise SystemExit(1)
        """
    )

    def _env(self, root: Path, mode: str) -> dict[str, str]:
        home = root / "home"
        bin_dir = root / "bin"
        runtime = root / "run"
        config = home / ".config/codexbar/config.json"
        config.parent.mkdir(parents=True)
        config.write_text(
            json.dumps({"providers": [{"id": "antigravity", "enabled": True}]}),
            encoding="utf-8",
        )
        bin_dir.mkdir()
        runtime.mkdir(mode=0o700)
        upstream = bin_dir / "codexbar"
        upstream.write_text(
            "#!" + sys.executable + "\n" + f"AGY = {self.FAKE_AGY!r}\n" + self.FAKE_UPSTREAM,
            encoding="utf-8",
        )
        upstream.chmod(0o755)
        env = os.environ.copy()
        for key in ("BROWSER", "DISPLAY", "WAYLAND_DISPLAY", "DBUS_SESSION_BUS_ADDRESS"):
            env.pop(key, None)
        # PATH holds only the fake codexbar, so a broken guard fails without any real opener.
        env.update(
            {
                "HOME": str(home),
                "PATH": str(bin_dir),
                "XDG_RUNTIME_DIR": str(runtime),
                "FAKE_AGY_MODE": mode,
                "FAKE_AGY_PID_FILE": str(root / "agy.pid"),
            }
        )
        return env

    def _fake_agy(self, root: Path) -> tuple[int, int]:
        pid, started = (root / "agy.pid").read_text(encoding="utf-8").split()
        return int(pid), int(started)

    def _assert_process_gone(self, pid: int, started: int) -> None:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            stat = quotas._process_stat(pid)
            if stat is None or stat[0] == "Z" or stat[2] != started:
                return
            time.sleep(0.05)
        os.kill(pid, signal.SIGKILL)
        self.fail(f"process {pid} kept running after the read ended")

    def _engine(self, env: dict[str, str], *arguments: str) -> tuple[subprocess.CompletedProcess[str], float]:
        started = time.monotonic()
        result = subprocess.run(
            [sys.executable, str(ENGINE), "usage", *arguments],
            env=env,
            text=True,
            capture_output=True,
            timeout=60,
            check=False,
        )
        return result, time.monotonic() - started

    def test_offline_sign_in_is_blocked_and_reported_as_sign_in(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = self._env(root, "sign-in")
            result, elapsed = self._engine(env, "--format", "json", "--json-only", "--provider", "antigravity")
            self.assertEqual(result.returncode, 0, result.stderr)
            entry = json.loads(result.stdout)[0]
            self.assertEqual(entry["provider"], "antigravity")
            self.assertEqual(entry["error"]["category"], "authentication")
            self.assertIs(entry["error"]["retryable"], False)
            self.assertEqual(entry["error"]["message"], quotas.browser_sign_in_message("antigravity"))
            # The fake agy waits 60 seconds. The read ends right after the grace period.
            self.assertLess(elapsed, quotas.BROWSER_GUARD_GRACE_SECONDS + 7)
            self._assert_process_gone(*self._fake_agy(root))
            self.assertEqual(list((root / "run").glob("kodexbar-browser-guard-*")), [])

    def test_a_read_that_opens_a_page_and_still_succeeds_keeps_its_data(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = self._env(root, "page-then-data")
            result, _elapsed = self._engine(env, "--format", "json", "--json-only", "--provider", "antigravity")
            self.assertEqual(result.returncode, 0, result.stderr)
            entry = json.loads(result.stdout)[0]
            self.assertNotIn("error", entry)
            self.assertEqual(entry["source"], "cli")

    def test_delegated_usage_read_is_guarded_too(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = self._env(root, "sign-in")
            result, elapsed = self._engine(env, "--provider", "antigravity", "--status")
            self.assertEqual(result.returncode, 1)
            self.assertIn(quotas.browser_sign_in_message("antigravity"), result.stderr)
            self.assertLess(elapsed, quotas.BROWSER_GUARD_GRACE_SECONDS + 7)
            self._assert_process_gone(*self._fake_agy(root))
            self.assertEqual(list((root / "run").glob("kodexbar-browser-guard-*")), [])

    def test_timeout_stops_children_in_their_own_process_group(self) -> None:
        script = textwrap.dedent(
            """
            import subprocess, sys, time
            child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
            raw = open(f"/proc/{child.pid}/stat", "rb").read()
            with open(sys.argv[1], "w", encoding="utf-8") as handle:
                handle.write(f"{child.pid} {raw[raw.rfind(b')') + 2:].split()[19].decode()}")
            time.sleep(60)
            """
        )
        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ, {"XDG_RUNTIME_DIR": directory}
        ), patch.object(quotas, "PROCESS_TREE_STOP_SECONDS", 0.5):
            pid_file = Path(directory) / "child.pid"
            with self.assertRaises(subprocess.TimeoutExpired):
                quotas.run_background_read([sys.executable, "-c", script, str(pid_file)], timeout=2)
            pid, started = (int(value) for value in pid_file.read_text(encoding="utf-8").split())
            self._assert_process_gone(pid, started)
            self.assertEqual(list(Path(directory).glob("kodexbar-browser-guard-*")), [])

    def test_guard_clears_desktop_hints_and_keeps_the_session_bus(self) -> None:
        base = {
            "PATH": "/usr/bin",
            "DISPLAY": ":0",
            "WAYLAND_DISPLAY": "wayland-0",
            "WAYLAND_SOCKET": "3",
            "XDG_CURRENT_DESKTOP": "KDE",
            "KDE_FULL_SESSION": "true",
            "KDE_SESSION_VERSION": "6",
            "GNOME_DESKTOP_SESSION_ID": "this-is-deprecated",
            "MATE_DESKTOP_SESSION_ID": "this-is-deprecated",
            "DESKTOP_SESSION": "plasma",
            "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus",
        }
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"XDG_RUNTIME_DIR": directory}):
            with quotas.browser_guard(base) as (env, marker):
                for name in quotas.BROWSER_GUARD_CLEARED_VARIABLES:
                    self.assertNotIn(name, env)
                self.assertEqual(env["XDG_CURRENT_DESKTOP"], "X-Generic")
                # agy reads its token through the keyring, which needs the session bus.
                self.assertEqual(env["DBUS_SESSION_BUS_ADDRESS"], base["DBUS_SESSION_BUS_ADDRESS"])
                stubs = Path(env["PATH"].split(os.pathsep)[0])
                self.assertEqual(env["PATH"], f"{stubs}{os.pathsep}/usr/bin")
                self.assertEqual(Path(env["BROWSER"]).parent, stubs)
                self.assertEqual(stubs.parent.stat().st_mode & 0o777, 0o700)
                for name in quotas.BROWSER_OPENER_COMMANDS:
                    self.assertTrue(os.access(stubs / name, os.X_OK), name)
                assert marker is not None
                self.assertFalse(marker.exists())
                opened = subprocess.run(
                    [str(stubs / "xdg-open"), "https://accounts.example.invalid/"],
                    env=env,
                    check=False,
                )
                self.assertEqual(opened.returncode, 0)
                self.assertTrue(marker.exists())
                guard_directory = stubs.parent
            self.assertFalse(guard_directory.exists())
        self.assertEqual(base["DISPLAY"], ":0")

    def test_guard_without_a_safe_directory_still_neutralizes_openers(self) -> None:
        with patch.object(quotas, "_browser_guard_parent", return_value=None):
            with quotas.browser_guard({"PATH": "/usr/bin", "DISPLAY": ":0"}) as (env, marker):
                self.assertIsNone(marker)
                self.assertEqual(env["BROWSER"], "true")
                self.assertEqual(env["PATH"], "/usr/bin")
                self.assertNotIn("DISPLAY", env)
        # xdg-open splits BROWSER on spaces and colons, so such a directory is never used.
        with tempfile.TemporaryDirectory(prefix="kodexbar guard ") as spaced, patch.dict(
            os.environ, {"XDG_RUNTIME_DIR": spaced}
        ):
            self.assertNotEqual(quotas._browser_guard_parent(), spaced)
        # A noexec mount cannot run the stub, so it is skipped too.
        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ, {"XDG_RUNTIME_DIR": directory}
        ), patch.object(quotas.os, "statvfs", return_value=os.statvfs_result((0,) * 8 + (8, 0))), patch.object(
            quotas.os, "ST_NOEXEC", 8, create=True
        ):
            self.assertIsNone(quotas._browser_guard_parent())
        # A guard that cannot be built never fails the read and leaves nothing behind.
        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ, {"XDG_RUNTIME_DIR": directory}
        ), patch.object(quotas.Path, "symlink_to", side_effect=OSError("no symlinks here")):
            with quotas.browser_guard({"PATH": "/usr/bin"}) as (env, marker):
                self.assertIsNone(marker)
                self.assertEqual(env["BROWSER"], "true")
            self.assertEqual(list(Path(directory).glob("kodexbar-browser-guard-*")), [])

    def test_real_xdg_open_reaches_only_the_guard(self) -> None:
        xdg_open = shutil.which("xdg-open")
        if xdg_open is None:
            self.skipTest("xdg-open is not installed")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            tools = root / "tools"
            runtime = root / "run"
            tools.mkdir()
            runtime.mkdir(mode=0o700)
            hits = root / "launcher-hits"
            for name in ("grep", "sed"):
                real = shutil.which(name)
                if real is None:
                    self.skipTest(f"{name} is not installed")
                (tools / name).symlink_to(real)
            # Every launcher xdg-open could prefer over BROWSER only records the call.
            # Nothing on this PATH can start a real browser, even if the guard broke.
            for name in (
                "kde-open", "kde-open5", "kde-open6", "kfmclient", "gio", "gvfs-open",
                "gnome-open", "exo-open", "gtk-launch", "xdg-mime", "mimeopen", "run-mailcap",
                "x-www-browser", "www-browser", "firefox", "chromium", "google-chrome",
            ):
                launcher = tools / name
                launcher.write_text(
                    f"#!/bin/sh\necho {name} >> {shlex.quote(str(hits))}\nexit 1\n",
                    encoding="utf-8",
                )
                launcher.chmod(0o755)
            # The variables of the Plasma session the widget really runs in.
            base = {
                "HOME": str(root / "home"),
                "PATH": str(tools),
                "XDG_DATA_DIRS": str(root / "share"),
                "XDG_DATA_HOME": str(root / "data"),
                "XDG_CONFIG_HOME": str(root / "config"),
                "XDG_CONFIG_DIRS": str(root / "etc"),
                "XDG_RUNTIME_DIR": str(runtime),
                "DISPLAY": ":0",
                "WAYLAND_DISPLAY": "wayland-0",
                "XDG_CURRENT_DESKTOP": "KDE",
                "KDE_FULL_SESSION": "true",
                "KDE_SESSION_VERSION": "6",
                "DESKTOP_SESSION": "plasma",
            }
            with patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(runtime)}):
                with quotas.browser_guard(base) as (env, marker):
                    result = subprocess.run(
                        [xdg_open, "https://accounts.example.invalid/o/oauth2/auth"],
                        env=env,
                        text=True,
                        capture_output=True,
                        timeout=20,
                        check=False,
                    )
                    requested = marker is not None and marker.exists()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(requested)
            self.assertFalse(hits.exists(), hits.read_text(encoding="utf-8") if hits.exists() else "")

    def test_claude_code_refresh_runs_without_any_browser_opener(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            credentials = home / ".claude" / ".credentials.json"
            credentials.parent.mkdir(parents=True)
            credentials.write_text("{}", encoding="utf-8")
            seen: dict[str, object] = {}

            def fake_run(command, **kwargs):
                seen["env"] = dict(kwargs["env"])
                seen["stub"] = Path(kwargs["env"]["BROWSER"]).is_file()
                return subprocess.CompletedProcess(command, 0)

            with patch.dict(
                os.environ,
                {"XDG_RUNTIME_DIR": directory, "DISPLAY": ":0", "ANTHROPIC_API_KEY": "synthetic-key"},
            ), patch.object(quotas, "claude_cli_executable", return_value="/usr/bin/claude"), patch.object(
                quotas.subprocess, "run", side_effect=fake_run
            ):
                self.assertTrue(quotas.claude_cli_refresh(credentials, config_dir=home / ".claude"))
            env = seen["env"]
            assert isinstance(env, dict)
            self.assertIs(seen["stub"], True)
            self.assertNotIn("DISPLAY", env)
            self.assertEqual(env["XDG_CURRENT_DESKTOP"], "X-Generic")
            self.assertNotIn("ANTHROPIC_API_KEY", env)
            self.assertEqual(env["CLAUDE_CONFIG_DIR"], str(home / ".claude"))
            self.assertEqual(list(home.glob("kodexbar-browser-guard-*")), [])

    def test_unknown_provider_gets_a_generic_sign_in_message(self) -> None:
        message = quotas.browser_sign_in_message("opencodego")
        self.assertTrue(message.startswith("Sign in to this provider again to see quotas."))
        self.assertNotIn("run:", message)


class ClaudeCrossedAccountTests(unittest.TestCase):
    """A Claude row signed in to another row's account says so instead of repeating its quota."""

    def setUp(self) -> None:
        cli = patch.object(quotas, "claude_cli_executable", return_value=None)
        cli.start()
        self.addCleanup(cli.stop)
        isolated = tempfile.TemporaryDirectory()
        self.addCleanup(isolated.cleanup)
        self.home = Path(isolated.name)
        home = patch.object(quotas, "home_directory", return_value=self.home)
        home.start()
        self.addCleanup(home.stop)
        read_only = patch.dict(os.environ, {"KODEXBAR_QUOTAS_READ_ONLY": ""})
        read_only.start()
        self.addCleanup(read_only.stop)
        self.second_dir = self.home / ".claude-second"
        self.third_dir = self.home / ".claude-third"
        self.profiles = [
            quotas.ProviderProfile("claude", "default", "C1", quotas.CredentialSource(kind="default"), 0, 0),
            quotas.ProviderProfile(
                "claude", "second", "C2",
                quotas.CredentialSource(kind="claude-config-dir", config_dir=self.second_dir), 0, 1,
            ),
            quotas.ProviderProfile(
                "claude", "third", "C3",
                quotas.CredentialSource(kind="claude-config-dir", config_dir=self.third_dir), 0, 2,
            ),
        ]

    def sign_in(self, folder: Path | None, account: str) -> None:
        path = self.home / ".claude.json" if folder is None else folder / ".claude.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(
                {
                    "numStartups": 3,
                    "oauthAccount": {
                        "accountUuid": f"account-{account}",
                        # Built at runtime so the repository scan for e-mail addresses stays clean.
                        "emailAddress": "@".join((account, "example.com")),
                        "organizationUuid": f"organization-{account}",
                    },
                }
            ),
            encoding="utf-8",
        )

    def sign_in_everyone(self) -> None:
        self.sign_in(None, "first")
        self.sign_in(self.second_dir, "second")
        self.sign_in(self.third_dir, "third")

    def test_row_that_takes_another_rows_account_is_named_and_not_read(self) -> None:
        self.sign_in_everyone()
        self.assertEqual(quotas.check_claude_profile_accounts(self.profiles), {})

        saved = quotas.claude_saved_usage_path()
        saved.parent.mkdir(parents=True, exist_ok=True)
        saved.write_text(json.dumps({"fetchedAtMs": int(time.time() * 1000), "utilization": {}}), encoding="utf-8")
        quotas.note_claude_usage_poll()
        self.sign_in(None, "third")

        crossed = quotas.check_claude_profile_accounts(self.profiles)
        self.assertEqual(list(crossed), [("claude", "default")])
        message = crossed[("claude", "default")]
        self.assertIn("C1 is signed in with C3's Claude account", message)
        self.assertIn("run: claude auth login", message)
        self.assertFalse(saved.exists(), "the quota saved under the previous account must be dropped")
        self.assertFalse(quotas.claude_usage_poll_cooling())

        reads: list[Path | None] = []

        def fake_fetch(home=None, *, config_dir=None):
            reads.append(config_dir)
            return quotas.map_claude_usage({"five_hour": {"utilization": 1}})

        with patch.object(quotas, "fetch_claude", side_effect=fake_fetch):
            entries = quotas.fetch_profiles(self.profiles, None, crossed=crossed)

        self.assertEqual([entry["profileId"] for entry in entries], ["default", "second", "third"])
        self.assertEqual(entries[0]["profileLabel"], "C1")
        self.assertEqual(entries[0]["error"]["category"], "account_mismatch")
        self.assertFalse(entries[0]["error"]["retryable"])
        self.assertEqual(entries[0]["error"]["message"], message)
        self.assertNotIn("usage", entries[0])
        self.assertIn("usage", entries[2])
        self.assertNotIn(None, reads, "the crossed row must not spend another account's quota check")
        self.assertEqual(len(reads), 2)

        self.sign_in(None, "first")
        self.assertEqual(quotas.check_claude_profile_accounts(self.profiles), {})

    def test_owner_row_keeps_its_quota_and_names_survive_a_config_dir_row(self) -> None:
        self.sign_in_everyone()
        quotas.check_claude_profile_accounts(self.profiles)
        self.sign_in(self.third_dir, "first")

        crossed = quotas.check_claude_profile_accounts(self.profiles)

        self.assertEqual(list(crossed), [("claude", "third")])
        message = crossed[("claude", "third")]
        self.assertIn("C3 is signed in with C1's Claude account", message)
        self.assertIn(f"CLAUDE_CONFIG_DIR={self.third_dir} claude auth login", message)

    def test_rows_sharing_an_account_without_history_are_all_told(self) -> None:
        self.sign_in(None, "first")
        self.sign_in(self.second_dir, "first")
        self.sign_in(self.third_dir, "third")

        crossed = quotas.check_claude_profile_accounts(self.profiles)

        self.assertEqual(sorted(crossed), [("claude", "default"), ("claude", "second")])
        self.assertIn("C1 and C2 are signed in with the same Claude account", crossed[("claude", "default")])
        self.assertIn("C2 and C1 are signed in with the same Claude account", crossed[("claude", "second")])

    def test_rows_moving_to_a_third_account_blame_no_owner(self) -> None:
        self.sign_in_everyone()
        quotas.check_claude_profile_accounts(self.profiles)
        self.sign_in(None, "elsewhere")
        self.sign_in(self.second_dir, "elsewhere")

        crossed = quotas.check_claude_profile_accounts(self.profiles)

        self.assertEqual(sorted(crossed), [("claude", "default"), ("claude", "second")])
        for message in crossed.values():
            self.assertIn("are signed in with the same Claude account", message)
            self.assertNotIn("'s Claude account", message)

    def test_deliberate_switch_to_an_unused_account_is_accepted(self) -> None:
        self.sign_in_everyone()
        quotas.check_claude_profile_accounts(self.profiles)
        self.sign_in(None, "brand-new")

        self.assertEqual(quotas.check_claude_profile_accounts(self.profiles), {})
        self.sign_in(self.third_dir, "brand-new")
        crossed = quotas.check_claude_profile_accounts(self.profiles)
        self.assertEqual(list(crossed), [("claude", "third")])
        self.assertIn("C3 is signed in with C1's Claude account", crossed[("claude", "third")])

    def test_rows_without_a_signed_in_folder_are_left_alone(self) -> None:
        self.sign_in(None, "first")
        self.assertEqual(quotas.check_claude_profile_accounts(self.profiles), {})
        self.assertEqual(quotas.check_claude_profile_accounts([]), {})
        codex = quotas.ProviderProfile("codex", "default", None, quotas.CredentialSource(kind="default"), 0, 0)
        self.assertEqual(quotas.check_claude_profile_accounts([codex]), {})

    def test_state_keeps_no_email_or_account_id(self) -> None:
        self.sign_in_everyone()
        quotas.check_claude_profile_accounts(self.profiles)
        stored = quotas.claude_account_state_path().read_text(encoding="utf-8")
        self.assertNotIn("@", stored)
        self.assertNotIn("account-", stored)
        self.assertNotIn("organization-", stored)
        self.assertEqual(json.loads(stored)["version"], quotas.CLAUDE_ACCOUNT_STATE_VERSION)

    def test_read_only_runs_report_without_writing(self) -> None:
        self.sign_in(None, "first")
        self.sign_in(self.second_dir, "first")
        with patch.dict(os.environ, {"KODEXBAR_QUOTAS_READ_ONLY": "1"}):
            crossed = quotas.check_claude_profile_accounts(self.profiles)
        self.assertEqual(len(crossed), 2)
        self.assertFalse(quotas.claude_account_state_path().exists())

    def test_unreadable_state_is_treated_as_no_history(self) -> None:
        self.sign_in(None, "first")
        self.sign_in(self.second_dir, "first")
        state = quotas.claude_account_state_path()
        state.parent.mkdir(parents=True, exist_ok=True)
        state.write_text("{not json", encoding="utf-8")
        crossed = quotas.check_claude_profile_accounts(self.profiles)
        self.assertEqual(len(crossed), 2)
        self.assertEqual(json.loads(state.read_text(encoding="utf-8"))["version"], 1)

    def test_login_hint_quotes_folders_with_spaces(self) -> None:
        profile = quotas.ProviderProfile(
            "claude", "spaced", "Work",
            quotas.CredentialSource(kind="claude-config-dir", config_dir=Path("/tmp/my claude")), 0, 0,
        )
        with patch.object(quotas, "IS_WINDOWS", False):
            self.assertEqual(
                quotas.claude_profile_login_hint(profile),
                "CLAUDE_CONFIG_DIR='/tmp/my claude' claude auth login",
            )
        with patch.object(quotas, "IS_WINDOWS", True):
            self.assertIn('$env:CLAUDE_CONFIG_DIR="', quotas.claude_profile_login_hint(profile))

    def test_usage_command_reports_the_crossed_row(self) -> None:
        self.sign_in_everyone()
        config = self.home / ".config" / "kodexbar-suite" / "profiles.json"
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text(
            json.dumps(
                {
                    "version": 1,
                    "providers": {
                        "claude": {
                            "profiles": [
                                {"id": "default", "label": "C1", "credentialSource": {"kind": "default"}},
                                {
                                    "id": "third",
                                    "label": "C3",
                                    "credentialSource": {"kind": "claude-config-dir", "configDir": str(self.third_dir)},
                                },
                            ]
                        }
                    },
                }
            ),
            encoding="utf-8",
        )

        def run_usage() -> list[dict]:
            output = io.StringIO()
            with patch.object(quotas, "ensure_auto_config"), patch.object(
                quotas, "fetch_claude", return_value=quotas.map_claude_usage({"five_hour": {"utilization": 1}})
            ), contextlib.redirect_stdout(output):
                self.assertEqual(quotas.main(["usage", "--provider", "claude", "--json"]), 0)
            return json.loads(output.getvalue())

        self.assertTrue(all("usage" in entry for entry in run_usage()))
        self.sign_in(None, "third")
        entries = run_usage()
        self.assertEqual(entries[0]["profileId"], "default")
        self.assertEqual(entries[0]["error"]["category"], "account_mismatch")
        self.assertIn("C1 is signed in with C3's Claude account", entries[0]["error"]["message"])
        self.assertIn("usage", entries[1])


if __name__ == "__main__":
    unittest.main()
