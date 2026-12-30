"""Receiver test for helper [자료 보내기] (cst-input/backend/helper_records.py).
Runs the router in a throwaway app (app.py is not imported - it has start-up side effects) with the
Google account check replaced by a table. Run with the backend venv:
    research/ocr_poc/venv_parseq/bin/python scripts/test_helper_records_backend.py
"""
import json, os, stat, sys, tempfile
from pathlib import Path

tmp = Path(tempfile.mkdtemp(prefix="hrtest_"))
os.environ["HELPER_RECORDS_ROOT"] = str(tmp)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "cst-input" / "backend"))
import helper_records as hr  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import base64, time  # noqa: E402
_pl = base64.urlsafe_b64encode(json.dumps({"exp": time.time() + 3600}).encode()).decode().rstrip("=")
TOK = {u: (u[0] * 120 + "." + _pl + ".sig") for u in ("1", "2", "3", "4")}   # token-shaped, never a real one
EMAIL = {TOK["1"]: "111111@ami-work.local", TOK["2"]: "222222@ami-work.local", TOK["3"]: "admin@ami-work.local"}
calls = []
def fake(tok):
    calls.append(1)
    return EMAIL.get(tok)
hr._google_lookup = fake
(tmp / "targets").mkdir()
(tmp / "targets" / "111111.json").write_text(json.dumps([{"meter": "25190327351", "mac": "012345678901"}, {"meter": "A0530206380", "mac": ""}]))

app = FastAPI(); app.include_router(hr.router); app.add_middleware(hr.HrCors)
c = TestClient(app)
n = fail = 0
def eq(name, got, want):
    global n, fail
    n += 1
    if got != want:
        fail += 1; print("FAIL", name, "got", got, "want", want)
H = lambda k: {"Authorization": "Bearer " + TOK[k]}
JPG = b"\xff\xd8\xff\xe0" + b"x" * 500

eq("no token", c.get("/hr/targets?uid=111111").status_code, 401)
eq("unknown token", c.get("/hr/targets?uid=111111", headers=H("4")).status_code, 401)
eq("other user's token", c.get("/hr/targets?uid=111111", headers=H("2")).status_code, 403)
eq("admin token for a worker uid", c.get("/hr/targets?uid=111111", headers=H("3")).status_code, 403)
eq("right user, no target file", c.get("/hr/targets?uid=222222", headers=H("2")).status_code, 403)
(tmp / "targets" / "273584.json").write_text(json.dumps([{"meter": "25190327351", "mac": ""}]))
eq("owner: admin login sends as 273584", c.get("/hr/targets?uid=273584", headers=H("3")).status_code, 200)
eq("worker token cannot send as 273584", c.get("/hr/targets?uid=273584", headers=H("1")).status_code, 403)
eq("bad uid", c.get("/hr/targets?uid=../x", headers=H("1")).status_code, 400)
r = c.get("/hr/targets?uid=111111", headers=H("1"))
eq("targets ok", (r.status_code, len(r.json()["targets"]), r.json()["have"]), (200, 2, []))
k = len(calls); c.get("/hr/targets?uid=111111", headers=H("1"))
eq("checked token cached", len(calls), k)

eq("rows wrong user", c.post("/hr/rows?uid=111111", headers=H("2"), json=[{"a": 1}]).status_code, 403)
eq("rows ok", c.post("/hr/rows?uid=111111", headers=H("1"), json=[{"INSTR_NUM": "25190327351"}]).json(), {"ok": True, "n": 1})
eq("rows not a list", c.post("/hr/rows?uid=111111", headers=H("1"), json={"a": 1}).status_code, 400)
eq("detail ok", c.post("/hr/detail?uid=111111&meter=25190327351&mac=012345678901", headers=H("1"), json={"DCU_ID": "x"}).status_code, 200)
eq("detail non-target meter", c.post("/hr/detail?uid=111111&meter=99999999999&mac=", headers=H("1"), json={}).status_code, 403)
P = "/hr/photo?uid=111111&meter=25190327351&mac=012345678901&slot=%s&fid=%s"
eq("photo ok", c.post(P % (3, "F1010000001"), headers=H("1"), content=JPG).status_code, 200)
eq("photo wrong user", c.post(P % (3, "F1010000002"), headers=H("2"), content=JPG).status_code, 403)
eq("photo no token", c.post(P % (3, "F1010000002"), content=JPG).status_code, 401)
eq("photo bad slot", c.post(P % (7, "F1010000002"), headers=H("1"), content=JPG).status_code, 400)
eq("photo bad fid (path)", c.post(P % (3, "..%2F..%2Fx"), headers=H("1"), content=JPG).status_code, 400)
eq("photo not jpeg", c.post(P % (4, "F1010000003"), headers=H("1"), content=b"GIF89a" + b"x" * 50).status_code, 400)
eq("photo too large", c.post(P % (4, "F1010000003"), headers=H("1"), content=JPG + b"x" * hr.MAX_PHOTO_BYTES).status_code, 413)
eq("photo non-target meter", c.post("/hr/photo?uid=111111&meter=99999999999&mac=&slot=5&fid=F9", headers=H("1"), content=JPG).status_code, 403)
eq("resume: have lists what arrived", c.get("/hr/targets?uid=111111", headers=H("1")).json()["have"], ["F1010000001"])
hr.MAX_PHOTOS_DAY = 1
eq("photo count limit", c.post(P % (5, "F1010000009"), headers=H("1"), content=JPG).status_code, 429)
eq("resend of a stored photo still ok", c.post(P % (3, "F1010000001"), headers=H("1"), content=JPG).status_code, 200)

day = tmp / "111111" / hr._today()
eq("files", sorted(str(p.relative_to(day)) for p in day.rglob("*") if p.is_file()),
   ["details/25190327351_012345678901.json", "photos.jsonl", "photos/p3_F1010000001.jpg", "rows.json"])
eq("dir mode 700", {stat.S_IMODE(p.stat().st_mode) for p in [tmp / "111111", day, day / "photos", day / "details"]}, {0o700})
eq("file mode 600", {stat.S_IMODE(p.stat().st_mode) for p in day.rglob("*") if p.is_file()}, {0o600})
eq("nothing outside the user dir", sorted(p.name for p in tmp.iterdir()), ["111111", "targets"])

O = {"Origin": "https://awms.kdn.com"}
r = c.options("/hr/photo", headers=dict(O, **{"Access-Control-Request-Method": "POST"}))
eq("preflight awms", (r.status_code, r.headers.get("access-control-allow-origin")), (204, "https://awms.kdn.com"))
r = c.options("/hr/photo", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"})
eq("preflight other origin", (r.status_code, r.headers.get("access-control-allow-origin")), (403, None))
eq("cors header on answers (401 too)", c.get("/hr/targets?uid=111111", headers=O).headers.get("access-control-allow-origin"), "https://awms.kdn.com")
eq("no cors header for other origin", c.get("/hr/targets?uid=111111", headers=dict(H("1"), Origin="https://evil.example")).headers.get("access-control-allow-origin"), None)
print(("FAIL %d / %d" % (fail, n)) if fail else "OK test_helper_records_backend (%d checks)" % n)
sys.exit(1 if fail else 0)
