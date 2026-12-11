import json
import sys
from pathlib import Path

import pytest

PROJECT_DIR = Path(__file__).resolve().parent.parent
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

import autovid_license


@pytest.fixture(autouse=True)
def isolated_license_state(tmp_path, monkeypatch):
    monkeypatch.setattr(autovid_license, "RUNTIME_DIR", str(tmp_path))
    monkeypatch.setattr(autovid_license, "STATE_PATH", str(tmp_path / "license.json"))
    monkeypatch.delenv("AUTOVID_LICENSE_SERVER", raising=False)
    yield


def test_every_request_sends_product_id_autovid(monkeypatch):
    captured = []

    class FakeResp:
        status = 200

        def __init__(self, body):
            self._body = body

        def read(self):
            return json.dumps(self._body).encode("utf-8")

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(req, timeout=12):
        payload = json.loads(req.data.decode("utf-8"))
        captured.append(payload)
        return FakeResp({"ok": True, "free_used": 0, "free_limit": 5, "credits": 0, "unlimited_active": False})

    monkeypatch.setattr(autovid_license.urllib.request, "urlopen", fake_urlopen)
    autovid_license.claim_trial()
    autovid_license.get_status(prefer_remote=True)
    autovid_license.request_verification_code("user@example.com")

    assert len(captured) >= 3
    for body in captured:
        assert body["product_id"] == "autovid"
        assert body["machine_id"]


def test_reserve_commit_and_release_flow(monkeypatch):
    state = {"free_used": 0, "free_limit": 5, "credits": 2, "reservations": {}}

    def fake_request(action, payload=None):
        payload = payload or {}
        if action == "claim_trial":
            return {"ok": True, "free_used": state["free_used"], "free_limit": 5, "credits": state["credits"], "unlimited_active": False}
        if action == "reserve":
            res_id = f"res_{len(state['reservations']) + 1}"
            state["reservations"][res_id] = "reserved"
            return {
                "ok": True,
                "reservation_id": res_id,
                "entitlement": "trial",
                "free_used": state["free_used"] + 1,
                "free_limit": 5,
                "credits": state["credits"],
                "unlimited_active": False,
            }
        if action == "release":
            res_id = payload["reservation_id"]
            state["reservations"][res_id] = "released"
            return {
                "ok": True,
                "free_used": state["free_used"],
                "free_limit": 5,
                "credits": state["credits"],
                "unlimited_active": False,
            }
        if action == "commit":
            res_id = payload["reservation_id"]
            state["reservations"][res_id] = "committed"
            state["free_used"] += 1
            return {
                "ok": True,
                "entitlement": "trial",
                "free_used": state["free_used"],
                "free_limit": 5,
                "credits": state["credits"],
                "unlimited_active": False,
            }
        return {"ok": False, "error": "unexpected"}

    monkeypatch.setattr(autovid_license, "_request", fake_request)

    # Failed compile: reserve then release -> free_used stays 0!
    ok, st, res_id, msg = autovid_license.reserve_compile({"clip_count": 2})
    assert ok and res_id == "res_1"
    ok_rel, st_rel, _ = autovid_license.release_compile(res_id)
    assert ok_rel is True
    assert st_rel["free_used"] == 0

    # Successful compile: reserve then commit -> free_used increments to 1!
    ok2, st2, res_id2, _ = autovid_license.reserve_compile({"clip_count": 2})
    assert ok2 and res_id2 == "res_2"
    ok_com, st_com, _ = autovid_license.commit_compile(res_id2)
    assert ok_com is True
    assert st_com["free_used"] == 1


def test_revocation_clears_local_unlimited_and_credits():
    # Seed local state with active subscription and 12 paid credits
    autovid_license._merge_remote_status(
        {
            "ok": True,
            "free_used": 5,
            "free_limit": 5,
            "credits": 12,
            "unlimited_active": True,
            "subscription_status": "active",
            "subscription_current_period_end": 9999999999,
            "monthly_used": 10,
            "monthly_cap": 60,
        }
    )
    loaded = autovid_license._load_state()
    assert loaded["unlimited_active"] is True
    assert loaded["credits"] == 12

    # Server revokes subscription and refunds credits to 0
    revoked = autovid_license._merge_remote_status(
        {
            "ok": True,
            "free_used": 5,
            "free_limit": 5,
            "credits": 0,
            "unlimited_active": False,
            "subscription_status": "canceled",
            "subscription_current_period_end": 0,
        }
    )
    assert revoked["unlimited_active"] is False
    assert revoked["credits"] == 0
    reloaded = autovid_license._load_state()
    assert reloaded["unlimited_active"] is False
    assert reloaded["credits"] == 0


def test_otp_and_portal_helpers_persist_session_token(monkeypatch):
    calls = []

    def fake_request(action, payload=None):
        calls.append((action, payload or {}))
        if action == "request_code":
            return {"ok": True, "email_sent": True, "expires_in_seconds": 600}
        if action == "verify_code":
            return {
                "ok": True,
                "token": "kla_test_token_123",
                "email": "tester@example.com",
                "credits": 5,
                "unlimited_active": False,
                "free_used": 2,
                "free_limit": 5,
            }
        if action == "restore":
            return {"ok": True, "email": "tester@example.com", "credits": 5, "unlimited_active": False}
        if action == "portal":
            return {"ok": True, "url": "https://billing.stripe.com/session/mock"}
        return {"ok": False}

    monkeypatch.setattr(autovid_license, "_request", fake_request)

    r1 = autovid_license.request_verification_code("tester@example.com")
    assert r1["ok"] is True

    r2 = autovid_license.verify_code("tester@example.com", "123456")
    assert r2["ok"] is True
    saved = autovid_license._load_state()
    assert saved["session_token"] == "kla_test_token_123"
    assert saved["email"] == "tester@example.com"
    assert saved["credits"] == 5

    r3 = autovid_license.restore_account("tester@example.com", token="kla_test_token_123")
    assert r3["ok"] is True

    r4 = autovid_license.create_portal_session()
    assert r4["ok"] is True and r4["url"].startswith("https://")
    assert calls[-1][0] == "portal"
    assert calls[-1][1]["token"] == "kla_test_token_123"


def test_offline_new_install_returns_clear_error_and_status_line_shows_cap(monkeypatch):
    monkeypatch.setattr(
        autovid_license,
        "_request",
        lambda action, payload=None: {"ok": False, "network_error": True, "error": "Connection refused"},
    )
    ok, st, msg = autovid_license.can_compile_use()
    assert ok is False
    assert "5 free compiles" in msg

    line = autovid_license.status_line(
        {"free_used": 5, "free_limit": 5, "credits": 0, "unlimited_active": True, "monthly_used": 14, "monthly_cap": 60, "source": "server"}
    )
    assert "14/60 compiles/mo" in line
