import hashlib
import hmac
import json
import os
import platform
import time
import urllib.error
import urllib.request
import uuid
import webbrowser


PRODUCT_ID = "autovid"
FREE_TRIAL_USES = 5
MONTHLY_COMPILE_CAP = 60
LICENSE_PLANS = {
    "credits_5": {
        "label": "$5 - 5 compile credits",
        "credits": 5,
        "amount_cents": 500,
        "mode": "payment",
        "plan_id": "av_credits_5",
    },
    "credits_12": {
        "label": "$10 - 12 compile credits",
        "credits": 12,
        "amount_cents": 1000,
        "mode": "payment",
        "plan_id": "av_credits_12",
    },
    "monthly_unlimited": {
        "label": "$10/mo - up to 60 compiles/mo",
        "credits": None,
        "amount_cents": 1000,
        "mode": "subscription",
        "plan_id": "av_monthly",
        "monthly_cap": MONTHLY_COMPILE_CAP,
    },
}
DEFAULT_LICENSE_SERVER = "https://knightlogics.com/api/knight-account"
LICENSE_SERVER_URL = os.environ.get("AUTOVID_LICENSE_SERVER", DEFAULT_LICENSE_SERVER).strip()
APPDATA_ROOT = os.environ.get("PROGRAMDATA") or os.environ.get("APPDATA") or os.path.expanduser("~")
RUNTIME_DIR = os.path.join(APPDATA_ROOT, "KnightLogics", "AutoVidCompiler")
STATE_PATH = os.path.join(RUNTIME_DIR, "license.json")
REQUEST_TIMEOUT_SEC = 12
OFFLINE_SUBSCRIPTION_GRACE_SECONDS = 7 * 24 * 60 * 60


def _resolve_server_url():
    env_url = os.environ.get("AUTOVID_LICENSE_SERVER", "").strip()
    if env_url:
        return env_url
    return str(LICENSE_SERVER_URL or DEFAULT_LICENSE_SERVER).strip()


def _windows_machine_guid():
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography") as key:
            value, _ = winreg.QueryValueEx(key, "MachineGuid")
            return str(value or "")
    except Exception:
        return ""


def machine_id():
    windows_guid = _windows_machine_guid()
    if windows_guid:
        raw_parts = [
            "windows",
            windows_guid,
            str(uuid.getnode()),
            os.environ.get("PROCESSOR_IDENTIFIER", ""),
        ]
    else:
        raw_parts = [
            platform.node(),
            platform.system(),
            platform.machine(),
            os.environ.get("COMPUTERNAME", ""),
            os.environ.get("PROCESSOR_IDENTIFIER", ""),
            str(uuid.getnode()),
        ]
    raw = "|".join(part for part in raw_parts if part)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _sign_payload(payload):
    key = hashlib.sha256(("KnightLogics.AutoVidCompiler.v1|" + machine_id()).encode("utf-8")).digest()
    normalized = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hmac.new(key, normalized, hashlib.sha256).hexdigest()


def _write_state(state):
    os.makedirs(os.path.dirname(os.path.abspath(STATE_PATH)), exist_ok=True)
    state = dict(state)
    state.setdefault("version", 2)
    state.setdefault("machine_id", machine_id())
    state.setdefault("free_used", 0)
    state.setdefault("free_limit", FREE_TRIAL_USES)
    state.setdefault("credits", 0)
    state.setdefault("email", "")
    state.setdefault("license_key", "")
    state.setdefault("session_token", "")
    state.setdefault("unlimited_active", False)
    state.setdefault("subscription_status", "")
    state.setdefault("subscription_current_period_end", 0)
    state.setdefault("monthly_used", 0)
    state.setdefault("monthly_cap", MONTHLY_COMPILE_CAP)
    state.setdefault("updated_at", int(time.time()))
    state["updated_at"] = int(time.time())
    payload = {k: v for k, v in state.items() if k != "signature"}
    state["signature"] = _sign_payload(payload)
    tmp_path = STATE_PATH + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)
    os.replace(tmp_path, STATE_PATH)
    return state


def _new_state():
    return _write_state(
        {
            "version": 2,
            "machine_id": machine_id(),
            "free_used": 0,
            "free_limit": FREE_TRIAL_USES,
            "credits": 0,
            "email": "",
            "license_key": "",
            "session_token": "",
            "unlimited_active": False,
            "subscription_status": "",
            "subscription_current_period_end": 0,
            "monthly_used": 0,
            "monthly_cap": MONTHLY_COMPILE_CAP,
            "created_at": int(time.time()),
        }
    )


def _load_state():
    if not os.path.exists(STATE_PATH):
        return _new_state()
    try:
        with open(STATE_PATH, "r", encoding="utf-8") as f:
            state = json.load(f)
    except Exception:
        return _new_state()
    if not isinstance(state, dict):
        return _new_state()
    signature = str(state.get("signature", ""))
    payload = {k: v for k, v in state.items() if k != "signature"}
    if not hmac.compare_digest(signature, _sign_payload(payload)):
        tampered_path = STATE_PATH + ".tampered"
        try:
            if os.path.exists(tampered_path):
                os.remove(tampered_path)
            os.replace(STATE_PATH, tampered_path)
        except Exception:
            pass
        state = _new_state()
        state["free_used"] = FREE_TRIAL_USES
        return _write_state(state)
    state.setdefault("free_used", 0)
    state.setdefault("free_limit", FREE_TRIAL_USES)
    state.setdefault("credits", 0)
    state.setdefault("email", "")
    state.setdefault("license_key", "")
    state.setdefault("session_token", "")
    state.setdefault("unlimited_active", False)
    state.setdefault("subscription_status", "")
    state.setdefault("subscription_current_period_end", 0)
    state.setdefault("monthly_used", 0)
    state.setdefault("monthly_cap", MONTHLY_COMPILE_CAP)
    state.setdefault("machine_id", machine_id())
    return state


def _request(action, payload=None):
    url = _resolve_server_url()
    if not url:
        return {"ok": False, "error": "License server is not configured."}
    body = {
        "action": action,
        "product_id": PRODUCT_ID,
        "machine_id": machine_id(),
    }
    state = _load_state()
    if state.get("license_key"):
        body["license_key"] = str(state.get("license_key") or "")
    if state.get("email"):
        body["email"] = str(state.get("email") or "")
    if state.get("session_token"):
        body["token"] = str(state.get("session_token") or "")
    if payload:
        body.update(payload)
    body["product_id"] = PRODUCT_ID

    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT_SEC) as response:
            raw = response.read().decode("utf-8")
            data = json.loads(raw) if raw else {"ok": True}
            if isinstance(data, dict):
                data.setdefault("http_status", int(getattr(response, "status", 200)))
            return data
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read().decode("utf-8")
            data = json.loads(raw) if raw else {}
        except Exception:
            data = {}
        if not isinstance(data, dict):
            data = {}
        data.setdefault("ok", False)
        data["http_status"] = int(exc.code)
        data.setdefault("error", f"License server HTTP {exc.code}.")
        if exc.code == 402:
            data.setdefault("payment_required", True)
        return data
    except Exception as exc:
        return {
            "ok": False,
            "network_error": True,
            "error": f"Could not reach Knight Account server ({exc}). Check your internet connection and try again.",
        }


def _merge_remote_status(remote):
    """Merge server-authoritative fields into local signed state, honoring revocations and lower balances."""
    state = _load_state()
    if not isinstance(remote, dict):
        return state

    account = remote.get("account") if isinstance(remote.get("account"), dict) else {}
    status_keys = (
        "free_used",
        "free_limit",
        "free_trial_remaining",
        "credits",
        "paid_credits",
        "unlimited_active",
        "subscription_active",
        "monthly_used",
        "monthly_cap",
    )
    has_status_payload = bool(remote.get("ok")) or any(k in remote for k in status_keys) or bool(account)
    if not has_status_payload:
        return state

    # Trial accounting
    if "free_limit" in remote:
        state["free_limit"] = int(remote.get("free_limit") or FREE_TRIAL_USES)
    else:
        state.setdefault("free_limit", FREE_TRIAL_USES)

    if "free_used" in remote:
        state["free_used"] = max(0, int(remote.get("free_used") or 0))
    elif "free_trial_remaining" in remote:
        rem = max(0, int(remote.get("free_trial_remaining") or 0))
        state["free_used"] = max(0, int(state["free_limit"]) - rem)

    # Paid credits (always overwrite when present so refunds/spends reduce local balance cleanly)
    if "paid_credits" in remote:
        state["credits"] = max(0, int(remote.get("paid_credits") or 0))
    elif "credits" in remote:
        state["credits"] = max(0, int(remote.get("credits") or 0))
    elif "paid_credits" in account:
        state["credits"] = max(0, int(account.get("paid_credits") or 0))
    elif "credits" in account:
        state["credits"] = max(0, int(account.get("credits") or 0))

    # Subscription / revocation clearing: NEVER stay stuck True when server returns False
    if "unlimited_active" in remote:
        state["unlimited_active"] = bool(remote.get("unlimited_active"))
    elif "subscription_active" in remote:
        state["unlimited_active"] = bool(remote.get("subscription_active"))
    elif "subscription_active" in account:
        state["unlimited_active"] = bool(account.get("subscription_active"))

    if "subscription_status" in remote:
        state["subscription_status"] = str(remote.get("subscription_status") or "")
    elif "subscription_status" in account:
        state["subscription_status"] = str(account.get("subscription_status") or "")

    if "subscription_current_period_end" in remote:
        raw_end = remote.get("subscription_current_period_end")
        if isinstance(raw_end, (int, float)):
            state["subscription_current_period_end"] = int(raw_end)
        elif raw_end in (None, ""):
            state["subscription_current_period_end"] = 0

    if "monthly_used" in remote:
        state["monthly_used"] = max(0, int(remote.get("monthly_used") or 0))
    if "monthly_cap" in remote:
        state["monthly_cap"] = max(1, int(remote.get("monthly_cap") or MONTHLY_COMPILE_CAP))

    # Identity & session token
    remote_email = remote.get("email") or account.get("email")
    if remote_email:
        state["email"] = str(remote_email).strip()

    remote_key = remote.get("license_key") or remote.get("recovery_code") or account.get("recovery_code")
    if remote_key:
        state["license_key"] = str(remote_key).strip()

    remote_token = remote.get("token")
    if remote_token:
        state["session_token"] = str(remote_token).strip()

    state["last_remote_sync"] = int(time.time())
    _write_state(state)
    return state


def claim_trial():
    """Claim the 5 free trial compiles for this device from the Knight Account Worker."""
    result = _request("claim_trial")
    if result.get("ok"):
        state = _merge_remote_status(result)
        result["state"] = state
    return result


def get_status(prefer_remote=True):
    if prefer_remote:
        local_before = _load_state()
        remote = _request("status")
        if remote.get("ok"):
            # Auto-claim 5 free compiles on brand-new device if trial hasn't been initialized yet
            if (
                not local_before.get("last_remote_sync")
                and int(remote.get("free_trial_remaining", 0) or 0) == 0
                and int(remote.get("free_used", 0) or 0) == 0
                and int(remote.get("credits", 0) or 0) == 0
                and not bool(remote.get("unlimited_active", False))
            ):
                claimed = _request("claim_trial")
                if claimed.get("ok"):
                    remote = claimed
            state = _merge_remote_status(remote)
            state["source"] = "server"
            return state
    state = _load_state()
    state["source"] = "local"
    return state


def _has_compile_entitlement(state):
    """True when the account may start a compile (does not consume a use)."""
    now = int(time.time())
    if bool(state.get("unlimited_active", False)):
        period_end = int(state.get("subscription_current_period_end", 0) or 0)
        monthly_used = int(state.get("monthly_used", 0) or 0)
        monthly_cap = int(state.get("monthly_cap", MONTHLY_COMPILE_CAP) or MONTHLY_COMPILE_CAP)
        if (period_end <= 0 or period_end > now) and monthly_used < monthly_cap:
            return True
    if int(state.get("credits", 0) or 0) > 0:
        return True
    free_used = int(state.get("free_used", 0) or 0)
    free_limit = int(state.get("free_limit", FREE_TRIAL_USES) or FREE_TRIAL_USES)
    return free_used < free_limit


def can_compile_use():
    """Check entitlement without consuming. Credits are charged only after success."""
    local_before = _load_state()
    remote = _request("status")
    if remote.get("ok"):
        if (
            not local_before.get("last_remote_sync")
            and int(remote.get("free_trial_remaining", 0) or 0) == 0
            and int(remote.get("free_used", 0) or 0) == 0
            and int(remote.get("credits", 0) or 0) == 0
            and not bool(remote.get("unlimited_active", False))
        ):
            claimed = _request("claim_trial")
            if claimed.get("ok"):
                remote = claimed
        state = _merge_remote_status(remote)
        state["source"] = "server"
        if _has_compile_entitlement(state):
            return True, state, ""
        if bool(state.get("unlimited_active", False)):
            cap = int(state.get("monthly_cap", MONTHLY_COMPILE_CAP) or MONTHLY_COMPILE_CAP)
            return False, state, f"Monthly soft cap reached ({cap} compiles/mo). Buy a credit pack or wait for next billing cycle."
        return False, state, "No free compiles or paid credits are available. Choose a credit pack or $10/mo (60 compiles/mo) plan."

    state = _load_state()
    now = int(time.time())
    if not state.get("last_remote_sync"):
        state["source"] = "local"
        return (
            False,
            state,
            "Could not reach the Knight Account server to activate your 5 free compiles. "
            "Check your internet connection and click Refresh License.",
        )

    if not _has_compile_entitlement(state):
        state["source"] = "local"
        return False, state, "No free compiles or paid credits are available."

    unlimited_active = bool(state.get("unlimited_active", False))
    last_sync = int(state.get("last_remote_sync", 0) or 0)
    period_end = int(state.get("subscription_current_period_end", 0) or 0)
    subscription_not_expired = period_end <= 0 or period_end > now
    sync_is_recent = now - last_sync <= OFFLINE_SUBSCRIPTION_GRACE_SECONDS
    if unlimited_active and subscription_not_expired and sync_is_recent:
        state["source"] = "local"
        return True, state, "License server unreachable; using cached monthly entitlement (60 compiles/mo cap)."

    state["source"] = "local"
    return True, state, "License server unreachable; using cached license balance."


def reserve_compile(metadata=None):
    """
    Transactional pre-compile reservation.
    Returns (ok, state, reservation_id, message).
    Failed or cancelled compiles MUST call release_compile(reservation_id) so no credit is burned.
    """
    local_before = _load_state()
    if not local_before.get("last_remote_sync"):
        claim_trial()

    remote = _request("reserve", {"credits": 1, "metadata": metadata or {}})
    if remote.get("ok"):
        state = _merge_remote_status(remote)
        state["source"] = "server"
        state["entitlement"] = str(remote.get("entitlement") or "")
        reservation_id = str(remote.get("reservation_id") or "")
        return True, state, reservation_id, ""

    if remote.get("payment_required") or remote.get("http_status") == 402:
        state = _merge_remote_status(remote)
        state["source"] = "server"
        return (
            False,
            state,
            "",
            str(remote.get("error") or "No free compiles or paid credits are available."),
        )

    # Server unreachable / offline grace fallback
    state = _load_state()
    now = int(time.time())
    if not state.get("last_remote_sync"):
        state["source"] = "local"
        return (
            False,
            state,
            "",
            str(
                remote.get("error")
                or "Could not reach the Knight Account server to activate your 5 free compiles. Check your internet connection."
            ),
        )

    unlimited_active = bool(state.get("unlimited_active", False))
    last_sync = int(state.get("last_remote_sync", 0) or 0)
    period_end = int(state.get("subscription_current_period_end", 0) or 0)
    monthly_used = int(state.get("monthly_used", 0) or 0)
    monthly_cap = int(state.get("monthly_cap", MONTHLY_COMPILE_CAP) or MONTHLY_COMPILE_CAP)
    if (
        unlimited_active
        and (period_end <= 0 or period_end > now)
        and (now - last_sync <= OFFLINE_SUBSCRIPTION_GRACE_SECONDS)
        and monthly_used < monthly_cap
    ):
        state["source"] = "local"
        state["entitlement"] = "monthly_unlimited"
        return True, state, "", "License server unreachable; using cached monthly entitlement (60 compiles/mo cap)."

    state["source"] = "local"
    return (
        False,
        state,
        "",
        "License server is currently unavailable. Connect to the internet and refresh your license before compiling.",
    )


def commit_compile(reservation_id):
    """Commit a reserved compile use after output MP4 is verified on disk."""
    res_id = str(reservation_id or "").strip()
    if not res_id:
        return True, _load_state(), ""
    remote = _request("commit", {"reservation_id": res_id})
    if remote.get("ok"):
        state = _merge_remote_status(remote)
        state["source"] = "server"
        state["entitlement"] = str(remote.get("entitlement") or state.get("entitlement") or "")
        return True, state, ""
    state = _load_state()
    state["source"] = "local"
    return False, state, str(remote.get("error") or "Could not commit compile reservation.")


def release_compile(reservation_id):
    """Release a reserved compile use on failure or cancellation so no credit/trial is burned."""
    res_id = str(reservation_id or "").strip()
    if not res_id:
        return True, _load_state(), ""
    remote = _request("release", {"reservation_id": res_id})
    if remote.get("ok"):
        state = _merge_remote_status(remote)
        state["source"] = "server"
        return True, state, ""
    state = _load_state()
    state["source"] = "local"
    return False, state, str(remote.get("error") or "Could not release compile reservation.")


def consume_use():
    """Single-step atomic consume (legacy-compatible wrapper)."""
    remote = _request("consume")
    if remote.get("ok"):
        state = _merge_remote_status(remote)
        state["source"] = "server"
        state["entitlement"] = remote.get("entitlement", "")
        return True, state, ""
    if remote.get("payment_required") or remote.get("http_status") == 402:
        state = _merge_remote_status(remote)
        state["source"] = "server"
        return False, state, remote.get("error", "No free compiles or paid credits are available.")

    state = _load_state()
    now = int(time.time())
    if not state.get("last_remote_sync"):
        state["source"] = "local"
        return False, state, "License server is required before the first compile use can be granted."

    unlimited_active = bool(state.get("unlimited_active", False))
    last_sync = int(state.get("last_remote_sync", 0) or 0)
    period_end = int(state.get("subscription_current_period_end", 0) or 0)
    subscription_not_expired = period_end <= 0 or period_end > now
    sync_is_recent = now - last_sync <= OFFLINE_SUBSCRIPTION_GRACE_SECONDS
    if unlimited_active and subscription_not_expired and sync_is_recent:
        state["source"] = "local"
        state["entitlement"] = "monthly_unlimited"
        return True, state, "License server unreachable; using cached monthly entitlement (60 compiles/mo cap)."

    state["source"] = "local"
    return False, state, "License server is currently unavailable. Connect to the internet and refresh your license before compiling."


def create_checkout_session(email="", plan_id="credits_5", success_url="", cancel_url=""):
    if plan_id not in LICENSE_PLANS:
        plan_id = "credits_5"
    worker_plan_id = LICENSE_PLANS[plan_id].get("plan_id", plan_id)
    payload = {
        "email": str(email or "").strip(),
        "plan_id": worker_plan_id,
    }
    if success_url:
        payload["success_url"] = str(success_url).strip()
    if cancel_url:
        payload["cancel_url"] = str(cancel_url).strip()
    return _request("create_checkout", payload)


def confirm_session(session_id):
    result = _request("confirm_session", {"session_id": str(session_id or "").strip()})
    if result.get("ok"):
        _merge_remote_status(result)
    return result


def request_verification_code(email):
    """Send a 6-digit email OTP verification code via the Knight Account Worker."""
    return _request("request_code", {"email": str(email or "").strip()})


def verify_code(email, code):
    """Verify a 6-digit email OTP code, link this device, and persist signed session_token."""
    result = _request(
        "verify_code",
        {
            "email": str(email or "").strip(),
            "code": str(code or "").strip(),
        },
    )
    if result.get("ok"):
        _merge_remote_status(result)
    return result


def restore_account(email, recovery_code="", token=""):
    """Restore a paid account onto this device using email + recovery_code OR verified session token."""
    payload = {"email": str(email or "").strip()}
    if recovery_code:
        payload["recovery_code"] = str(recovery_code).strip()
    if token:
        payload["token"] = str(token).strip()
    result = _request("restore", payload)
    if result.get("ok"):
        _merge_remote_status(result)
    return result


def create_portal_session(email="", recovery_code="", token="", return_url=""):
    """Create a Stripe Billing Portal session URL (requires recovery_code or verified session token)."""
    state = _load_state()
    payload = {"email": str(email or state.get("email") or "").strip()}
    if recovery_code:
        payload["recovery_code"] = str(recovery_code).strip()
    elif state.get("license_key"):
        payload["recovery_code"] = str(state.get("license_key") or "").strip()
    if token:
        payload["token"] = str(token).strip()
    elif state.get("session_token"):
        payload["token"] = str(state.get("session_token") or "").strip()
    if return_url:
        payload["return_url"] = str(return_url).strip()
    return _request("portal", payload)


def activate_license(email="", license_key=""):
    """Activate/restore a paid license onto this device via email + recovery/license key."""
    key = str(license_key or "").strip()
    result = _request(
        "activate_license",
        {
            "email": str(email or "").strip(),
            "license_key": key,
            "recovery_code": key,
        },
    )
    if result.get("ok"):
        _merge_remote_status(result)
    return result


def recovery_summary(status=None):
    status = status or get_status(prefer_remote=False)
    email = str(status.get("email", "") or "").strip()
    license_key = str(status.get("license_key", "") or "").strip()
    if email and license_key:
        return f"Recovery email: {email} | Key: {license_key}"
    if email and status.get("session_token"):
        return f"Signed in as: {email} (Email OTP verified)"
    if license_key:
        return f"Recovery key: {license_key}"
    return "No recovery key saved yet. Paid plans create one after checkout confirmation, or restore via Email OTP."


def open_checkout_url(url):
    if not url:
        return False
    try:
        webbrowser.open(url)
        return True
    except Exception:
        return False


def status_line(status=None):
    status = status or get_status(prefer_remote=False)
    free_used = int(status.get("free_used", 0) or 0)
    free_limit = int(status.get("free_limit", FREE_TRIAL_USES) or FREE_TRIAL_USES)
    credits = int(status.get("credits", 0) or 0)
    remaining_free = max(0, free_limit - free_used)
    source = status.get("source", "local")
    if bool(status.get("unlimited_active", False)):
        monthly_used = int(status.get("monthly_used", 0) or 0)
        monthly_cap = int(status.get("monthly_cap", MONTHLY_COMPILE_CAP) or MONTHLY_COMPILE_CAP)
        return (
            f"Free compiles left: {remaining_free}/{free_limit} | "
            f"Monthly plan active ({monthly_used}/{monthly_cap} compiles/mo) | Source: {source}"
        )
    return f"Free compiles left: {remaining_free}/{free_limit} | Paid credits: {credits} | Source: {source}"
