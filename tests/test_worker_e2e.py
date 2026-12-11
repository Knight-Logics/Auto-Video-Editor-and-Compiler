import json
import os
import sys
import urllib.request
from pathlib import Path

import pytest

PROJECT_DIR = Path(__file__).resolve().parent.parent
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

import autovid_license


def _detect_mock_worker_base():
    env_url = os.environ.get("AUTOVID_E2E_URL", "").strip()
    candidates = [env_url] if env_url else ["http://127.0.0.1:8788", "http://127.0.0.1:8787"]
    for base in candidates:
        base = base.rstrip("/")
        health = base if base.endswith("/health") else f"{base}/health"
        try:
            with urllib.request.urlopen(health, timeout=2) as resp:
                if getattr(resp, "status", 0) != 200:
                    continue
                data = json.loads(resp.read().decode("utf-8") or "{}")
                if isinstance(data, dict) and data.get("ok") is True and data.get("service") == "knight-account-worker":
                    return base.replace("/health", "")
        except Exception:
            continue
    return ""


@pytest.mark.e2e
def test_live_local_knight_account_worker_e2e(tmp_path, monkeypatch):
    base = _detect_mock_worker_base()
    if not base:
        pytest.skip("Local Knight Account dev:mock server is not running on http://127.0.0.1:8788")

    monkeypatch.setattr(autovid_license, "RUNTIME_DIR", str(tmp_path))
    monkeypatch.setattr(autovid_license, "STATE_PATH", str(tmp_path / "license.json"))
    monkeypatch.setenv("AUTOVID_LICENSE_SERVER", f"{base}/api/knight-account")

    # 1. Claim 5 free trial compiles
    claim = autovid_license.claim_trial()
    assert claim.get("ok") is True, claim

    status = autovid_license.get_status(prefer_remote=True)
    assert status["source"] == "server"
    assert status["free_limit"] == 5
    assert status["free_used"] == 0

    # 2. Reserve + Release -> must NOT burn a trial use
    ok_res, st_res, res_id, err = autovid_license.reserve_compile({"test": "release"})
    assert ok_res is True and res_id, err
    ok_rel, st_rel, err_rel = autovid_license.release_compile(res_id)
    assert ok_rel is True, err_rel
    status_after_release = autovid_license.get_status(prefer_remote=True)
    assert status_after_release["free_used"] == 0

    # 3. Reserve + Commit -> burns exactly 1 trial use
    ok_res2, _, res_id2, err2 = autovid_license.reserve_compile({"test": "commit"})
    assert ok_res2 is True and res_id2, err2
    ok_com, st_com, err_com = autovid_license.commit_compile(res_id2)
    assert ok_com is True, err_com
    status_after_commit = autovid_license.get_status(prefer_remote=True)
    assert status_after_commit["free_used"] == 1

    # 4. Checkout + Confirm adds 5 paid credits
    checkout = autovid_license.create_checkout_session(email="e2e-autovid@example.com", plan_id="credits_5")
    assert checkout.get("ok") is True and checkout.get("session_id"), checkout
    confirmed = autovid_license.confirm_session(checkout["session_id"])
    assert confirmed.get("ok") is True, confirmed
    status_after_buy = autovid_license.get_status(prefer_remote=True)
    assert status_after_buy["credits"] >= 5

    # 5. Request OTP code succeeds (never leaks code)
    otp_req = autovid_license.request_verification_code("e2e-autovid@example.com")
    assert otp_req.get("ok") is True, otp_req
    assert "code" not in otp_req

    # 6. Bare email restore MUST be rejected with 401 auth_required
    monkeypatch.setattr(autovid_license, "STATE_PATH", str(tmp_path / "fresh_license.json"))
    bare_restore = autovid_license.restore_account("e2e-autovid@example.com")
    assert bare_restore.get("ok") is False
    assert bare_restore.get("http_status") == 401 or bare_restore.get("auth_required") is True
