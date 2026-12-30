"""WAY4P mini-app backend (Flask).

Bridges the Pickle mini-app page (which can only reach its own backend) to the
WAY4P relay server. Each Pickle user's own link record (server URL + personal
API key issued by /api/v1/link/exchange) is kept server-side in SQLite under
DATA_DIR, scoped by the X-User header the app adds. The API key is never sent
back to the page.
"""
import os
import re
import json
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone
from urllib.parse import urlparse, quote

import requests
from flask import Flask, jsonify, request

app = Flask(__name__)

DEFAULT_SERVER_URL = os.environ.get(
    "RDP4P_DEFAULT_SERVER_URL", "https://way4p.duckdns.org"
).strip().rstrip("/")
PROBE_TIMEOUT = 2.5
UPSTREAM_TIMEOUT = 4.0
PRICE_PER_DEVICE_DEFAULT = 3300

FRIENDLY = {
    "unreachable": (
        "WAY4P 서버에 연결할 수 없어요. 인터넷 연결과 서버 상태를 확인한 뒤 "
        "잠시 후 다시 시도해 주세요."
    ),
    "timeout": (
        "WAY4P 서버에 응답이 없어요(시간 초과). 잠시 후 다시 시도해 주세요."
    ),
    "unauthorized": (
        "연결된 API 키가 더 이상 유효하지 않아요. 연결 탭에서 연결을 해제한 뒤, "
        "웹 대시보드에서 새 연결 코드를 받아 다시 연결해 주세요."
    ),
    "invalid_code": (
        "연결 코드가 올바르지 않거나 만료됐어요. 웹 대시보드에서 새 코드를 받아 주세요. "
        "(코드는 10분간 1회만 쓸 수 있어요)"
    ),
    "too_many_attempts": "잘못된 코드 시도가 너무 많아요. 잠시 후 다시 시도해 주세요.",
    "session_required": (
        "새 API 키 발급은 웹 대시보드(로그인)에서만 할 수 있어요. 대시보드에서 새 "
        "‘피클 미니앱 연결 코드’를 발급받아 다시 연결하면 기존 키가 폐기돼요."
    ),
    "bad_request": "입력한 내용을 다시 확인해 주세요.",
    "not_connected": "아직 연결된 계정이 없어요. 먼저 계정을 연결해 주세요.",
    "desktop_only": (
        "기기 추가·제거는 웹 대시보드에서만 할 수 있어요. "
        "피클 미니앱에서는 기기를 추가하거나 제거할 수 없어요."
    ),
    "upstream_error": "WAY4P 서버가 요청을 처리하지 못했어요. 잠시 후 다시 시도해 주세요.",
}


class Upstream(Exception):
    def __init__(self, kind, detail=""):
        super().__init__(kind)
        self.kind = kind
        self.detail = detail


# --------------------------------------------------------------------------
# storage (server-side, per Pickle user)
# --------------------------------------------------------------------------

def _db_path():
    # DATA_DIR is set by the mini-app runtime. Without it (plain `python app.py`),
    # keep the SQLite file in a data/ folder beside this file, created on first use.
    d = os.environ.get("DATA_DIR") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        d = "."
    return os.path.join(d, "rdp4p.sqlite3")


def db():
    conn = sqlite3.connect(_db_path(), timeout=5)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        """CREATE TABLE IF NOT EXISTS links (
            user_key TEXT PRIMARY KEY,
            server_url TEXT NOT NULL,
            api_key TEXT NOT NULL,
            key_id TEXT,
            key_prefix TEXT,
            email TEXT,
            user_id TEXT,
            connected_at TEXT,
            devices_json TEXT,
            audit_json TEXT,
            plan_json TEXT,
            me_json TEXT,
            synced_at TEXT
        )"""
    )
    conn.commit()
    return conn


def _user_key():
    return (request.headers.get("X-User") or "owner").strip()[:120] or "owner"


def _get_link(user_key):
    with closing(db()) as conn:
        row = conn.execute(
            "SELECT * FROM links WHERE user_key = ?", (user_key,)
        ).fetchone()
    return dict(row) if row else None


def _save_link(user_key, rec):
    with closing(db()) as conn:
        conn.execute(
            """INSERT INTO links (user_key, server_url, api_key, key_id, key_prefix,
                                  email, user_id, connected_at, devices_json, audit_json,
                                  plan_json, me_json, synced_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(user_key) DO UPDATE SET
                 server_url=excluded.server_url, api_key=excluded.api_key,
                 key_id=excluded.key_id, key_prefix=excluded.key_prefix,
                 email=excluded.email, user_id=excluded.user_id,
                 connected_at=excluded.connected_at, devices_json=excluded.devices_json,
                 audit_json=excluded.audit_json, plan_json=excluded.plan_json,
                 me_json=excluded.me_json, synced_at=excluded.synced_at""",
            (
                user_key,
                rec.get("server_url"),
                rec.get("api_key"),
                rec.get("key_id"),
                rec.get("key_prefix"),
                rec.get("email"),
                rec.get("user_id"),
                rec.get("connected_at"),
                rec.get("devices_json"),
                rec.get("audit_json"),
                rec.get("plan_json"),
                rec.get("me_json"),
                rec.get("synced_at"),
            ),
        )
        conn.commit()


def _update_link(user_key, **fields):
    if not fields:
        return
    cols = ", ".join("%s = ?" % k for k in fields)
    vals = list(fields.values()) + [user_key]
    with closing(db()) as conn:
        conn.execute("UPDATE links SET %s WHERE user_key = ?" % cols, vals)
        conn.commit()


def _drop_link(user_key):
    with closing(db()) as conn:
        conn.execute("DELETE FROM links WHERE user_key = ?", (user_key,))
        conn.commit()


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def _now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace(
        "+00:00", "Z"
    )


def norm_base(url):
    url = "" if url is None else str(url).strip()
    if not url:
        url = DEFAULT_SERVER_URL
    if len(url) > 300:
        raise ValueError("too long")
    if "://" in url:
        if not re.match(r"^https?://", url, re.I):
            raise ValueError("unsupported scheme")
    else:
        url = "https://" + url
    url = url.rstrip("/")
    p = urlparse(url)
    if p.scheme.lower() not in ("http", "https") or not p.hostname:
        raise ValueError("invalid url")
    if p.username or p.password:
        raise ValueError("credentials in url")
    # keep an optional path prefix, drop query/fragment
    path = p.path.rstrip("/")
    return "%s://%s%s" % (p.scheme.lower(), p.netloc, path)


def norm_time(v):
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        sec = v / 1000.0 if v > 1e12 else float(v)
        try:
            return (
                datetime.fromtimestamp(sec, timezone.utc)
                .replace(microsecond=0)
                .isoformat()
                .replace("+00:00", "Z")
            )
        except (ValueError, OSError):
            return None
    s = str(v).strip()
    if not s:
        return None
    try:
        iso = s.replace("Z", "+00:00")
        d = datetime.fromisoformat(iso)
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace(
            "+00:00", "Z"
        )
    except ValueError:
        return s


def upstream(method, base, path, api_key=None, body=None, timeout=UPSTREAM_TIMEOUT):
    """Call the WAY4P server. Returns (status, json_or_None, raw_text)."""
    url = base + path
    headers = {"Accept": "application/json"}
    if api_key:
        # send both common styles; extra headers are harmless
        headers["Authorization"] = "Bearer " + api_key
        headers["X-API-Key"] = api_key
    try:
        r = requests.request(
            method, url, json=body, headers=headers, timeout=timeout,
            allow_redirects=False,
        )
    except requests.exceptions.Timeout:
        raise Upstream("timeout", "요청 시간 초과")
    except requests.exceptions.SSLError as e:
        raise Upstream("unreachable", "TLS 오류: %s" % type(e).__name__)
    except requests.exceptions.ConnectionError as e:
        raise Upstream("unreachable", "연결 실패(호스트 도달 불가/연결 거부): %s" % type(e).__name__)
    except requests.exceptions.RequestException as e:
        raise Upstream("unreachable", type(e).__name__)
    data = None
    if r.content:
        try:
            data = r.json()
        except ValueError:
            data = None
    return r.status_code, data, (r.text or "")[:400]


def _layers(data):
    out = []
    if isinstance(data, dict):
        out.append(data)
        for k in ("data", "result"):
            d = data.get(k)
            if isinstance(d, dict):
                out.append(d)
    return out


def _pick(data, *names, default=None):
    for layer in _layers(data):
        for n in names:
            if n in layer and layer[n] is not None:
                return layer[n]
    return default


def _err_msg(data, raw):
    if isinstance(data, dict):
        for layer in _layers(data):
            msg = None
            err = layer.get("error")
            if isinstance(err, dict):
                msg = err.get("message") or err.get("detail")
                err = err.get("code")
            if not msg:
                for k in ("message", "msg", "detail"):
                    if isinstance(layer.get(k), str) and layer[k].strip():
                        msg = layer[k].strip()
                        break
            if msg:
                msg = msg[:240]
                if isinstance(err, str) and err.strip() and err.strip() != msg:
                    return "%s (%s)" % (msg, err.strip())
                return msg
            if isinstance(err, str) and err.strip():
                return err.strip()[:240]
    if raw:
        return re.sub(r"\s+", " ", raw).strip()[:240]
    return ""


def _err(code, http_status, message=None, detail=None):
    body = {"ok": False, "code": code, "message": message or FRIENDLY.get(code, FRIENDLY["upstream_error"])}
    if detail:
        body["detail"] = str(detail)[:300]
    return jsonify(body), http_status


def _friendly_code(kind):
    return "timeout" if kind == "timeout" else "unreachable"


def norm_me(data):
    email = None
    uid = None
    for layer in _layers(data):
        u = layer.get("user")
        if isinstance(u, dict):
            if isinstance(u.get("email"), str) and u["email"].strip():
                email = u["email"].strip()
            if u.get("id") is not None:
                uid = u.get("id")
        if email is None and isinstance(layer.get("email"), str) and layer["email"].strip():
            email = layer["email"].strip()
        if uid is None and layer.get("user_id") is not None:
            uid = layer.get("user_id")
    return {"email": email, "userId": str(uid) if uid is not None else None}


def _norm_trial(v):
    if not isinstance(v, dict):
        return None

    def _int(key, default=None):
        x = v.get(key)
        if isinstance(x, bool):
            return int(x)
        if isinstance(x, (int, float)):
            return int(x)
        return default

    total = _int("total_seconds", 1800)
    remaining = _int("remaining_seconds")
    if remaining is None:
        mins0 = _int("remaining_minutes")
        remaining = (mins0 * 60) if mins0 is not None else 0
    remaining = max(0, remaining)
    remaining_minutes = _int("remaining_minutes")
    if remaining_minutes is None:
        remaining_minutes = (remaining + 59) // 60 if remaining > 0 else 0
    effective = _int("effective_slots")
    if effective is None:
        effective = 0
    mode = v.get("mode") if isinstance(v.get("mode"), str) and v.get("mode") else "daily"
    reset_date = v.get("resetDate") if isinstance(v.get("resetDate"), str) else v.get("reset_date")
    reset_at = v.get("resetAt") if isinstance(v.get("resetAt"), str) else v.get("reset_at")
    return {
        "enabled": bool(v.get("enabled", True)),
        "mode": mode,
        "isTrial": bool(v.get("is_trial")),
        "expired": bool(v.get("expired")),
        "totalSeconds": max(0, total),
        "remainingSeconds": remaining,
        "remainingMinutes": max(0, remaining_minutes),
        "effectiveSlots": max(0, effective),
        "resetDate": reset_date if isinstance(reset_date, str) and reset_date else None,
        "resetAt": reset_at if isinstance(reset_at, str) and reset_at else None,
    }


def norm_plan(data):
    layers = []
    for layer in _layers(data):
        # Prefer the live top-level fields (e.g. /billing/plan price_per_device)
        # over a nested legacy subscription row value.
        layers.append(layer)
        p = layer.get("plan") or layer.get("subscription")
        if isinstance(p, dict):
            layers.append(p)
    slots = None
    price = None
    total = None
    sub_status = None
    trial_raw = None
    for L in layers:
        if not isinstance(L, dict):
            continue
        if trial_raw is None and isinstance(L.get("trial"), dict):
            trial_raw = L["trial"]
        if slots is None:
            for k in ("device_slots", "slots", "plan_slots", "max_devices"):
                v = L.get(k)
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    slots = int(v)
                    break
        if price is None:
            for k in ("price_per_device", "price_per_slot", "unit_price", "monthly_price_per_device"):
                v = L.get(k)
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    price = int(v)
                    break
        if total is None:
            for k in ("monthly_total_krw", "monthly_total"):
                v = L.get(k)
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    total = int(v)
                    break
        if sub_status is None and isinstance(L.get("status"), str):
            # only trust subscription-ish status
            if L.get("status") in ("active", "mock_active", "trial", "past_due", "canceled", "cancelled", "inactive"):
                sub_status = L["status"]
    if price is None:
        price = PRICE_PER_DEVICE_DEFAULT
    if total is None and slots is not None:
        total = int(slots) * int(price)
    return {
        "slots": slots,
        "pricePerDevice": price,
        "monthlyTotal": total,
        "status": sub_status,
        "trial": _norm_trial(trial_raw),
    }


def norm_devices(data):
    raw = None
    if isinstance(data, list):
        raw = data
    else:
        for layer in _layers(data):
            for k in ("devices", "items"):
                if isinstance(layer.get(k), list):
                    raw = layer[k]
                    break
            if raw is not None:
                break
    if not isinstance(raw, list):
        raw = []
    out = []
    for d in raw:
        if not isinstance(d, dict):
            continue
        status = d.get("status")
        online = d.get("online")
        if isinstance(online, bool):
            pass
        elif isinstance(status, str) and status.lower() in ("online", "connected", "active"):
            online = True
        else:
            online = False
        # 3-step connection state + agent GUI session report
        gui_raw = d.get("gui_ready")
        gui_ready = None
        if isinstance(gui_raw, bool):
            gui_ready = gui_raw
        elif isinstance(gui_raw, int) and not isinstance(gui_raw, bool) and gui_raw in (0, 1):
            gui_ready = bool(gui_raw)
        elif isinstance(gui_raw, str) and gui_raw.strip().lower() in ("true", "false", "1", "0"):
            gui_ready = gui_raw.strip().lower() in ("true", "1")
        session_raw = d.get("session_state") or d.get("sessionState")
        session_state = session_raw if session_raw in ("desktop_ready", "login_required", "unknown") else "unknown"
        conn_raw = d.get("connection_state") or d.get("connectionState")
        if conn_raw in ("ready", "login_required", "offline"):
            connection_state = conn_raw
        elif not online:
            connection_state = "offline"
        elif gui_ready is False or session_state == "login_required":
            connection_state = "login_required"
        else:
            connection_state = "ready"
        out.append(
            {
                "id": str(d.get("id") or d.get("device_id") or ""),
                "label": str(d.get("label") or d.get("name") or "내 PC"),
                "os": (d.get("os_info") or d.get("os") or None),
                "online": bool(online),
                "status": status,
                "revoked": bool(d.get("revoked_at")) or str(status or "").lower() == "revoked",
                "lastSeen": norm_time(d.get("last_seen") or d.get("lastSeen") or d.get("last_seen_at")),
                "createdAt": norm_time(d.get("created_at") or d.get("createdAt")),
                "connectionState": connection_state,
                "sessionState": session_state,
                "guiReady": gui_ready,
            }
        )
    return out


def _detail_text(detail):
    """Turn an audit detail (dict JSON from the server) into short Korean text."""
    if detail is None:
        return ""
    if isinstance(detail, str):
        s = detail.strip()
        if not s:
            return ""
        if s[0] in "{[":
            try:
                detail = json.loads(s)
            except ValueError:
                return s[:200]
        else:
            return s[:200]
    if isinstance(detail, dict):
        parts = []
        if detail.get("label") or detail.get("device_label"):
            parts.append("기기: %s" % (detail.get("label") or detail.get("device_label")))
        if detail.get("type"):
            parts.append("입력: %s" % detail.get("type"))
        if isinstance(detail.get("amount_krw"), (int, float)):
            parts.append("금액: %d원" % int(detail["amount_krw"]))
        if detail.get("slots") is not None:
            parts.append("+%s슬롯" % detail.get("slots"))
        if detail.get("name"):
            parts.append("이름: %s" % detail.get("name"))
        if detail.get("key_prefix"):
            parts.append("키 %s…" % detail.get("key_prefix"))
        if detail.get("email"):
            parts.append(str(detail.get("email")))
        if detail.get("os_info"):
            parts.append(str(detail.get("os_info")))
        if not parts:
            try:
                parts.append(json.dumps(detail, ensure_ascii=False)[:180])
            except Exception:
                parts.append(str(detail)[:180])
        return " · ".join(parts)[:220]
    return str(detail)[:200]


def norm_audit(data):
    raw = None
    if isinstance(data, list):
        raw = data
    else:
        for layer in _layers(data):
            for k in ("audit", "audit_logs", "logs", "items", "entries"):
                if isinstance(layer.get(k), list):
                    raw = layer[k]
                    break
            if raw is not None:
                break
    if not isinstance(raw, list):
        raw = []
    out = []
    for a in raw[:80]:
        if not isinstance(a, dict):
            continue
        detail = _detail_text(a.get("detail"))
        state = a.get("state") or a.get("result_status") or a.get("status")
        out.append(
            {
                "id": str(a.get("id") or ""),
                "at": norm_time(a.get("created_at") or a.get("at") or a.get("timestamp") or a.get("time")),
                "deviceId": a.get("device_id") or a.get("deviceId"),
                "deviceLabel": a.get("device_label") or a.get("device") or a.get("label"),
                "actor": a.get("actor"),
                "action": str(a.get("action") or ""),
                "detail": detail,
                "state": str(state) if state is not None else None,
            }
        )
    return out


def _load_json(s, default):
    if not s:
        return default
    try:
        v = json.loads(s)
        return v if v is not None else default
    except (ValueError, TypeError):
        return default


def _public_state(row, live):
    """Shape the record for the page (never includes api_key)."""
    if live.get("ok"):
        return {
            "connected": True,
            "reachable": True,
            "authError": False,
            "serverUrl": row["server_url"],
            "email": live.get("email") or row.get("email"),
            "connectedAt": row.get("connected_at"),
            "plan": live.get("plan"),
            "devices": live.get("devices", []),
            "audit": live.get("audit", []),
            "syncedAt": live.get("syncedAt"),
            "stale": False,
        }
    return {
        "connected": True,
        "reachable": bool(live.get("reachable")),
        "authError": bool(live.get("authError")),
        "error": live.get("error"),
        "serverUrl": row["server_url"],
        "email": row.get("email"),
        "connectedAt": row.get("connected_at"),
        "plan": _load_json(row.get("plan_json"), None),
        "devices": _load_json(row.get("devices_json"), []),
        "audit": _load_json(row.get("audit_json"), []),
        "syncedAt": row.get("synced_at"),
        "stale": True,
    }


def _sync(row):
    """Fetch fresh data from the WAY4P server for a stored link.

    Updates the cached snapshot on success. Never raises for upstream
    connectivity problems; reports them in the returned dict.
    """
    base = row["server_url"]
    key = row["api_key"]

    def fail(kind, code, detail="", reachable=False, auth_error=False):
        return {
            "ok": False,
            "reachable": reachable,
            "authError": auth_error,
            "error": {"code": code, "message": FRIENDLY.get(code, FRIENDLY["upstream_error"]), "detail": detail},
        }

    # 1) quick health probe so a dead host fails fast (well inside the 10s request budget)
    try:
        hstatus, _, hraw = upstream("GET", base, "/health", timeout=PROBE_TIMEOUT)
        if hstatus >= 500:
            return fail("upstream_error", "upstream_error", "health HTTP %s" % hstatus)
    except Upstream as e:
        code = _friendly_code(e.kind)
        return fail(e.kind, code, e.detail)

    # 2) pull account data, keeping inside the mini-app's 10s request budget
    deadline = time.time() + 8.0

    def get_json(path, timeout=None):
        left = max(0.8, min(UPSTREAM_TIMEOUT, deadline - time.time()))
        return upstream("GET", base, path, api_key=key, timeout=(timeout or left))

    unauthorized = False
    upstream_problem = None

    me = {}
    plan = None
    devices_all = []
    devices = []
    audit = []

    try:
        st, data, raw = get_json("/api/v1/auth/me")
        if st == 401:
            unauthorized = True
        elif st < 400:
            me = norm_me(data)
            if plan is None and isinstance(data, dict) and isinstance(data.get("plan"), dict):
                plan = norm_plan({"plan": data["plan"]})
        else:
            upstream_problem = "auth/me HTTP %s %s" % (st, _err_msg(data, raw))
    except Upstream as e:
        code = _friendly_code(e.kind)
        return fail(e.kind, code, e.detail)

    if unauthorized:
        return fail("unauthorized", "unauthorized", "", reachable=True, auth_error=True)

    if time.time() < deadline:
        try:
            st, data, raw = get_json("/api/v1/billing/plan")
            if st == 401:
                return fail("unauthorized", "unauthorized", "", reachable=True, auth_error=True)
            if st < 400:
                plan = norm_plan(data)
        except Upstream:
            pass  # billing info missing should not hide devices

    if time.time() < deadline:
        try:
            st, data, raw = get_json("/api/v1/devices")
            if st == 401:
                return fail("unauthorized", "unauthorized", "", reachable=True, auth_error=True)
            if st < 400:
                devices_all = norm_devices(data)
                if plan is None and isinstance(data, dict) and isinstance(data.get("plan"), dict):
                    plan = norm_plan({"plan": data["plan"]})
            else:
                upstream_problem = "/devices HTTP %s %s" % (st, _err_msg(data, raw))
        except Upstream as e:
            code = _friendly_code(e.kind)
            return fail(e.kind, code, e.detail)

    if time.time() < deadline:
        try:
            st, data, raw = get_json("/api/v1/audit")
            if st < 400:
                audit = norm_audit(data)
        except Upstream:
            pass

    # fill device labels in audit from device list (include revoked devices)
    labels = {d["id"]: d["label"] for d in devices_all if d.get("id")}
    for a in audit:
        if not a.get("deviceLabel") and a.get("deviceId") in labels:
            a["deviceLabel"] = labels[a["deviceId"]]
        if not a.get("deviceLabel") and a.get("detail", "").startswith("기기: "):
            a["deviceLabel"] = a["detail"][4:].split(" · ")[0]

    # the device tab shows active (non-revoked) devices only
    devices = [dict(d) for d in devices_all if not d.get("revoked")]
    for d in devices:
        d.pop("revoked", None)

    now = _now_iso()
    email = me.get("email") or row.get("email")
    uid = me.get("userId") or row.get("user_id")
    try:
        _update_link(
            row["user_key"],
            devices_json=json.dumps(devices, ensure_ascii=False),
            audit_json=json.dumps(audit, ensure_ascii=False),
            plan_json=json.dumps(plan, ensure_ascii=False) if plan else row.get("plan_json"),
            me_json=json.dumps(me, ensure_ascii=False),
            synced_at=now,
            email=email,
            user_id=uid,
        )
    except Exception:
        pass

    return {
        "ok": True,
        "reachable": True,
        "authError": False,
        "email": email,
        "plan": plan or _load_json(row.get("plan_json"), None),
        "devices": devices,
        "audit": audit,
        "syncedAt": now,
        "warning": upstream_problem,
    }


# --------------------------------------------------------------------------
# routes
# --------------------------------------------------------------------------

@app.after_request
def _no_store(resp):
    if request.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/api/load")
def api_load():
    # Public to anyone who opens the page (incl. view-only link): no user data.
    return jsonify(
        ok=True,
        service="WAY4P",
        defaultServerUrl=DEFAULT_SERVER_URL,
        version=1,
    )


@app.get("/api/state")
def api_state():
    try:
        user_key = _user_key()
        row = _get_link(user_key)
        if not row:
            return jsonify(ok=True, connected=False, defaultServerUrl=DEFAULT_SERVER_URL)
        live = _sync(row)
        row = _get_link(user_key) or row
        state = _public_state(row, live)
        state["ok"] = True
        return jsonify(state)
    except Exception as e:  # never fail silently
        return _err("upstream_error", 500, FRIENDLY["upstream_error"], type(e).__name__)


@app.post("/api/link")
def api_link():
    try:
        body = request.get_json(silent=True) or {}
        code = str(body.get("code") or "").strip()
        try:
            base = norm_base(body.get("serverUrl") or body.get("server_url"))
        except ValueError:
            return _err(
                "bad_request",
                400,
                "서버 주소 형식이 올바르지 않아요. 예: https://way4p.duckdns.org",
            )
        if not code:
            return _err("bad_request", 400, "연결 코드를 입력해 주세요.")
        if len(code) > 64:
            return _err("invalid_code", 422)

        try:
            status, data, raw = upstream(
                "POST", base, "/api/v1/link/exchange", body={"code": code},
                timeout=UPSTREAM_TIMEOUT,
            )
        except Upstream as e:
            return _err(_friendly_code(e.kind), 502 if e.kind != "timeout" else 504,
                        FRIENDLY[_friendly_code(e.kind)], e.detail)

        if status in (400, 401, 404, 409, 410, 422):
            return _err("invalid_code", 422, detail="HTTP %s %s" % (status, _err_msg(data, raw)))
        if status == 429:
            return _err("too_many_attempts", 429, detail=_err_msg(data, raw))
        if status >= 500:
            return _err("upstream_error", 502, detail="HTTP %s %s" % (status, _err_msg(data, raw)))
        if status not in (200, 201):
            return _err("upstream_error", 502, detail="HTTP %s" % status)

        api_key = _pick(data, "api_key", "apiKey", "key")
        if not isinstance(api_key, str) or not api_key.strip():
            return _err("upstream_error", 502, "서버 응답에서 API 키를 찾지 못했어요.")
        api_key = api_key.strip()
        key_id = _pick(data, "key_id", "keyId", "api_key_id")
        me = norm_me(data)
        email = me.get("email") or _pick(data, "email")
        user_id = me.get("userId")

        user_key = _user_key()
        existing = _get_link(user_key)
        rec = {
            "server_url": base,
            "api_key": api_key,
            "key_id": str(key_id) if key_id is not None else None,
            "key_prefix": api_key[:8],
            "email": email,
            "user_id": user_id,
            "connected_at": _now_iso(),
            "devices_json": None,
            "audit_json": None,
            "plan_json": None,
            "me_json": None,
            "synced_at": None,
        }
        _save_link(user_key, rec)

        # replacing an older connection for this Pickle user: revoke the old key (best effort)
        if existing and existing.get("api_key") != api_key and existing.get("key_id"):
            try:
                upstream(
                    "DELETE", existing["server_url"],
                    "/api/v1/keys/" + quote(str(existing["key_id"]), safe=""),
                    api_key=api_key, timeout=UPSTREAM_TIMEOUT,
                )
            except Upstream:
                pass

        row = _get_link(user_key)
        live = _sync(row)
        row = _get_link(user_key) or row
        state = _public_state(row, live)
        state["ok"] = True
        return jsonify(state)
    except Exception as e:
        return _err("upstream_error", 500, FRIENDLY["upstream_error"], type(e).__name__)


@app.post("/api/disconnect")
def api_disconnect():
    try:
        user_key = _user_key()
        row = _get_link(user_key)
        key_revoked = None
        note = ""
        if row and row.get("key_id"):
            # revoke this mini-app's own API key on the server (best effort)
            try:
                st, data, raw = upstream(
                    "DELETE", row["server_url"],
                    "/api/v1/keys/" + quote(str(row["key_id"]), safe=""),
                    api_key=row["api_key"], timeout=UPSTREAM_TIMEOUT,
                )
                key_revoked = st in (200, 202, 204, 404)
                if not key_revoked:
                    note = "키 폐기 HTTP %s %s" % (st, _err_msg(data, raw))
            except Upstream as e:
                key_revoked = False
                note = "키 폐기 실패: %s" % e.detail
        _drop_link(user_key)
        body = {"ok": True, "connected": False}
        if key_revoked is not None:
            body["keyRevoked"] = key_revoked
        if note:
            body["note"] = note
        return jsonify(body)
    except Exception as e:
        return _err("upstream_error", 500, FRIENDLY["upstream_error"], type(e).__name__)


@app.post("/api/device/disconnect")
def api_device_disconnect():
    # Device add/remove is desktop-only. The mini-app never adds or removes
    # devices: this endpoint is disabled and never calls the WAY4P server.
    return _err("desktop_only", 403)


def _extract_keys(data):
    raw = None
    if isinstance(data, list):
        raw = data
    else:
        for layer in _layers(data):
            for k in ("keys", "api_keys", "items"):
                if isinstance(layer.get(k), list):
                    raw = layer[k]
                    break
            if raw is not None:
                break
    return raw if isinstance(raw, list) else []


@app.post("/api/token/rotate")
def api_token_rotate():
    try:
        user_key = _user_key()
        row = _get_link(user_key)
        if not row:
            return _err("not_connected", 409)
        base = row["server_url"]
        old_key = row["api_key"]
        old_id = row.get("key_id")
        old_prefix = row.get("key_prefix") or old_key[:8]

        new_name = "pickle-miniapp-" + time.strftime("%Y%m%d-%H%M", time.gmtime())
        try:
            status, data, raw = upstream(
                "POST", base, "/api/v1/keys", api_key=old_key,
                body={"name": new_name}, timeout=UPSTREAM_TIMEOUT,
            )
        except Upstream as e:
            return _err(_friendly_code(e.kind), 502 if e.kind != "timeout" else 504,
                        FRIENDLY[_friendly_code(e.kind)], e.detail)
        if status == 401:
            return _err("unauthorized", 401)
        if status == 403:
            return _err("session_required", 403, detail=_err_msg(data, raw))
        if status not in (200, 201):
            return _err("upstream_error", 502, detail="키 발급 HTTP %s %s" % (status, _err_msg(data, raw)))

        new_key = _pick(data, "api_key", "apiKey", "key")
        if not isinstance(new_key, str) or not new_key.strip():
            return _err("upstream_error", 502, "새 키 응답에서 API 키를 찾지 못했어요.")
        new_key = new_key.strip()
        new_id = _pick(data, "id", "key_id", "keyId", "api_key_id")

        # find the old key's id if we did not store it at link time
        if not old_id:
            try:
                st, kdata, _ = upstream(
                    "GET", base, "/api/v1/keys", api_key=old_key, timeout=UPSTREAM_TIMEOUT
                )
                if st < 400:
                    for k in _extract_keys(kdata):
                        if not isinstance(k, dict):
                            continue
                        kp = str(k.get("key_prefix") or k.get("prefix") or "")
                        if kp and (old_prefix.startswith(kp.rstrip("*")) or kp.startswith(old_prefix[: len(kp.rstrip("*"))])):
                            old_id = k.get("id")
                            break
            except Upstream:
                pass

        old_revoked = False
        revoke_note = ""
        if old_id is not None and str(old_id) != (str(new_id) if new_id is not None else ""):
            try:
                st, rdata, rraw = upstream(
                    "DELETE", base, "/api/v1/keys/" + quote(str(old_id), safe=""),
                    api_key=new_key, timeout=UPSTREAM_TIMEOUT,
                )
                if st in (200, 202, 204, 404):
                    old_revoked = True
                else:
                    revoke_note = "기존 키 폐기 HTTP %s %s" % (st, _err_msg(rdata, rraw))
            except Upstream as e:
                revoke_note = "기존 키 폐기 실패: %s" % e.detail
        elif old_id is None:
            revoke_note = "기존 키 ID를 찾지 못해 자동 폐기는 건너뜀 (웹 대시보드에서 정리해 주세요)"

        _update_link(
            user_key,
            api_key=new_key,
            key_id=str(new_id) if new_id is not None else None,
            key_prefix=new_key[:8],
        )

        live = _sync(_get_link(user_key))
        row = _get_link(user_key)
        state = _public_state(row, live)
        state["ok"] = True
        state["rotated"] = True
        state["oldKeyRevoked"] = old_revoked
        if revoke_note:
            state["note"] = revoke_note
        return jsonify(state)
    except Exception as e:
        return _err("upstream_error", 500, FRIENDLY["upstream_error"], type(e).__name__)


@app.get("/api/ping")
def api_ping():
    return jsonify(ok=True, service="WAY4P", time=_now_iso())


if __name__ == "__main__":
    # Local run only (the Pickle mini-app runtime imports `app` itself).
    app.run(host="localhost", port=int(os.environ.get("PORT", "8080")), debug=False)
