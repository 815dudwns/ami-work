"""Helper "자료 보내기" receiver (2026-12-30, trial).

A worker's helper reads that worker's own awms records and sends them here. Stored on this Mac only:
    ~/ami-private/helper_records/<USER_ID>/<YYYYMMDD>/   (dirs 700, files 600 - not in git, not in Firebase)
        rows.json                    all own rows of the year (text)
        details/<meter>_<mac>.json   getDetail of target meters
        photos/p<slot>_<fileId>.jpg  photos 3..6 of target meters (one file per awms file ID)
        photos.jsonl                 which meter/modem each photo was sent for

Who may send:
  - Authorization: Bearer <Firebase ID token of the map login>. The token is checked with Google
    (accounts:lookup). The account email must be exactly <USER_ID>@ami-work.local (LOGIN_OF for the owner,
    whose map login is "admin"), verified, not disabled.
  - A target file targets/<USER_ID>.json must exist (PM puts it there) - that is the allowlist.
  - The shared X-Amiq-Token is NOT used here: the helper inject file is public and cannot hold a secret.
Tokens are never logged or stored (only a SHA-256 of a checked token is kept in memory until it expires).

CORS: these routes are called from the awms page (helper WebView), so only /hr/* answers
Origin https://awms.kdn.com. /api/* is unchanged.
"""
import base64
import hashlib
import json
import os
import re
import threading
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path

import requests
from fastapi import APIRouter, HTTPException, Request
from starlette.concurrency import run_in_threadpool

KST = timezone(timedelta(hours=9))
ROOT = Path(os.environ.get("HELPER_RECORDS_ROOT") or (Path.home() / "ami-private" / "helper_records"))
FB_WEB_KEY = "AIzaSyAqVaYGYLjT4qa8nQToYlSqnqtlgoFauWU"   # public web key (js/fb-config.js)
MAP_DOMAIN = "@ami-work.local"
# map login of a USER_ID when it is not the awms id itself (the owner signs in to the map as "admin")
LOGIN_OF = {"273584": "admin"}
ALLOW_ORIGIN = "https://awms.kdn.com"
PREFIX = "/hr/"

MAX_ROWS_BYTES = 12 * 1024 * 1024
MAX_ROWS = 30000
MAX_DETAIL_BYTES = 200 * 1024
MAX_DETAILS_DAY = 3000
MAX_PHOTO_BYTES = 1536 * 1024
MAX_PHOTOS_DAY = 1500
MAX_LOOKUPS_MIN = 60

_UID_RE = re.compile(r"^[0-9]{4,10}$")
_METER_RE = re.compile(r"^[0-9A-Z]{11}$")
_MAC_RE = re.compile(r"^[0-9A-Z]{0,16}$")
_FID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

_lock = threading.Lock()
_tok_cache = {}      # sha256(token) -> (email, exp_epoch)
_lookups = []        # epoch seconds of recent Google lookups


def _today():
    return datetime.now(KST).strftime("%Y%m%d")


def _mkdir(p: Path):
    p.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(p, 0o700)
    except Exception:
        pass
    return p


def _write(p: Path, data: bytes):
    tmp = p.with_name(p.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.replace(tmp, p)


def _jwt_exp(tok: str) -> float:
    """exp of a token Google has already accepted (payload read only to size the cache)."""
    try:
        p = tok.split(".")[1]
        p += "=" * (-len(p) % 4)
        return float(json.loads(base64.urlsafe_b64decode(p)).get("exp") or 0)
    except Exception:
        return 0.0


def _google_lookup(tok: str):
    """-> email of a live, verified account, or None. Raises on network trouble."""
    r = requests.post("https://identitytoolkit.googleapis.com/v1/accounts:lookup?key=" + FB_WEB_KEY,
                      json={"idToken": tok}, timeout=10)
    if r.status_code != 200:
        return None
    us = (r.json() or {}).get("users") or []
    if len(us) != 1:
        return None
    u = us[0]
    if u.get("disabled") or not u.get("emailVerified"):
        return None
    return str(u.get("email") or "").lower() or None


def _email_of(tok: str):
    h = hashlib.sha256(tok.encode("utf-8", "ignore")).hexdigest()
    now = time.time()
    with _lock:
        c = _tok_cache.get(h)
        if c and c[1] > now:
            return c[0]
        _lookups[:] = [t for t in _lookups if t > now - 60]
        if len(_lookups) >= MAX_LOOKUPS_MIN:
            raise HTTPException(429, "잠시 뒤 다시")
        _lookups.append(now)
    try:
        email = _google_lookup(tok)
    except Exception as e:
        print(f"[hr] 계정 확인 실패(통신) {type(e).__name__}", flush=True)
        raise HTTPException(503, "계정 확인 실패")
    if not email:
        return None
    exp = min(_jwt_exp(tok) or 0, now + 600)
    with _lock:
        for k in [k for k, v in _tok_cache.items() if v[1] <= now]:
            _tok_cache.pop(k, None)
        if exp > now:
            _tok_cache[h] = (email, exp)
    return email


def _targets(uid: str):
    p = ROOT / "targets" / f"{uid}.json"
    try:
        j = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None
    out = []
    for x in j if isinstance(j, list) else []:
        m = str((x or {}).get("meter") or "").strip().upper()
        if _METER_RE.match(m):
            out.append({"meter": m, "mac": str((x or {}).get("mac") or "").strip().upper()})
    return out


def _auth_sync(auth_header: str, uid: str):
    if not _UID_RE.match(uid or ""):
        raise HTTPException(400, "uid")
    m = re.match(r"^Bearer ([A-Za-z0-9_\-\.]{100,4096})$", auth_header or "")
    if not m:
        raise HTTPException(401, "지도 로그인 필요")
    email = _email_of(m.group(1))
    if not email:
        raise HTTPException(401, "지도 로그인 필요")
    if email != LOGIN_OF.get(uid, uid) + MAP_DOMAIN:
        print(f"[hr] 403 계정 불일치 uid={uid}", flush=True)
        raise HTTPException(403, "지도 계정이 이 awms 아이디의 것이 아닙니다")
    t = _targets(uid)
    if t is None:
        print(f"[hr] 403 대상 아님 uid={uid}", flush=True)
        raise HTTPException(403, "대상 아님")
    return t


async def _auth(request: Request, uid: str):
    return await run_in_threadpool(_auth_sync, request.headers.get("authorization", ""), uid)


async def _body(request: Request, limit: int) -> bytes:
    cl = request.headers.get("content-length", "")   # a proxy may drop it - then only the running cap applies
    if cl.isdigit() and int(cl) > limit:
        raise HTTPException(413, "too large")
    buf = bytearray()
    async for chunk in request.stream():
        buf += chunk
        if len(buf) > limit:
            raise HTTPException(413, "too large")
    if not buf:
        raise HTTPException(400, "empty")
    return bytes(buf)


def _have(uid: str):
    """file IDs this Mac already holds for the user (any day) - the helper skips them."""
    out = set()
    base = ROOT / uid
    if base.is_dir():
        for p in base.glob("*/photos/p[3-6]_*.jpg"):
            out.add(p.stem[3:])
    return sorted(out)


def _count(d: Path, pat: str) -> int:
    return sum(1 for _ in d.glob(pat)) if d.is_dir() else 0


router = APIRouter()


@router.get("/hr/targets")
async def hr_targets(request: Request, uid: str = ""):
    t = await _auth(request, uid)
    return {"ok": True, "day": _today(), "targets": t, "have": _have(uid)}


@router.post("/hr/rows")
async def hr_rows(request: Request, uid: str = ""):
    await _auth(request, uid)
    raw = await _body(request, MAX_ROWS_BYTES)
    try:
        rows = json.loads(raw)
    except Exception:
        raise HTTPException(400, "json")
    if not isinstance(rows, list) or len(rows) > MAX_ROWS or not all(isinstance(r, dict) for r in rows):
        raise HTTPException(400, "rows")
    d = _mkdir(_mkdir(_mkdir(ROOT) / uid) / _today())
    _write(d / "rows.json", json.dumps({"uid": uid, "at": datetime.now(KST).isoformat(timespec="seconds"),
                                        "n": len(rows), "rows": rows}, ensure_ascii=False).encode("utf-8"))
    print(f"[hr] rows uid={uid} n={len(rows)}", flush=True)
    return {"ok": True, "n": len(rows)}


@router.post("/hr/detail")
async def hr_detail(request: Request, uid: str = "", meter: str = "", mac: str = ""):
    t = await _auth(request, uid)
    meter, mac = meter.upper(), mac.upper()
    if not _METER_RE.match(meter) or not _MAC_RE.match(mac):
        raise HTTPException(400, "meter")
    if meter not in {x["meter"] for x in t}:
        raise HTTPException(403, "대상 계기 아님")
    raw = await _body(request, MAX_DETAIL_BYTES)
    try:
        det = json.loads(raw)
    except Exception:
        raise HTTPException(400, "json")
    if not isinstance(det, dict):
        raise HTTPException(400, "detail")
    d = _mkdir(_mkdir(_mkdir(_mkdir(ROOT) / uid) / _today()) / "details")
    p = d / f"{meter}_{mac}.json"
    if not p.exists() and _count(d, "*.json") >= MAX_DETAILS_DAY:
        raise HTTPException(429, "limit")
    _write(p, json.dumps(det, ensure_ascii=False).encode("utf-8"))
    return {"ok": True}


@router.post("/hr/photo")
async def hr_photo(request: Request, uid: str = "", meter: str = "", mac: str = "", slot: int = 0, fid: str = ""):
    t = await _auth(request, uid)
    meter, mac = meter.upper(), mac.upper()
    if not _METER_RE.match(meter) or not _MAC_RE.match(mac) or slot not in (3, 4, 5, 6) or not _FID_RE.match(fid):
        raise HTTPException(400, "photo")
    if meter not in {x["meter"] for x in t}:
        raise HTTPException(403, "대상 계기 아님")
    raw = await _body(request, MAX_PHOTO_BYTES)
    if raw[:3] != b"\xff\xd8\xff":
        raise HTTPException(400, "jpeg")
    d = _mkdir(_mkdir(_mkdir(_mkdir(ROOT) / uid) / _today()) / "photos")
    p = d / f"p{slot}_{fid}.jpg"
    if not p.exists() and _count(d, "p*.jpg") >= MAX_PHOTOS_DAY:
        raise HTTPException(429, "limit")
    _write(p, raw)
    line = json.dumps({"fid": fid, "slot": slot, "meter": meter, "mac": mac, "bytes": len(raw),
                       "at": datetime.now(KST).isoformat(timespec="seconds")}, ensure_ascii=False) + "\n"
    with _lock:
        fd = os.open(d.parent / "photos.jsonl", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            f.write(line)
    return {"ok": True}


class HrCors:
    """CORS for /hr/* only: the awms page origin, nothing else. Everything else passes through untouched."""

    def __init__(self, app_):
        self.app = app_

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope.get("path", "").startswith(PREFIX):
            return await self.app(scope, receive, send)
        hdrs = {k.lower(): v for k, v in scope.get("headers", [])}
        ok = hdrs.get(b"origin", b"").decode("latin-1") == ALLOW_ORIGIN
        cors = [(b"access-control-allow-origin", ALLOW_ORIGIN.encode()), (b"vary", b"Origin")] if ok else []
        if scope.get("method") == "OPTIONS":
            extra = [(b"access-control-allow-methods", b"GET, POST"),
                     (b"access-control-allow-headers", b"Authorization, Content-Type"),
                     (b"access-control-max-age", b"600")] if ok else []
            await send({"type": "http.response.start", "status": 204 if ok else 403,
                        "headers": cors + extra + [(b"content-length", b"0")]})
            return await send({"type": "http.response.body", "body": b""})

        async def send2(msg):
            if msg["type"] == "http.response.start" and cors:
                msg = dict(msg, headers=list(msg.get("headers", [])) + cors)
            await send(msg)

        return await self.app(scope, receive, send2)
