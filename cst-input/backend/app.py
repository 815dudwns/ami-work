#!/usr/bin/env python3
"""통신팀 awms 맥 입력장치 — 백엔드 (FastAPI).

설계: research/awms-poc/통신팀_맥입력장치_설계.md
정본 페이로드: research/awms-poc/통신팀_saveact_정본.json (PoC 검증)

흐름: 로그인(세션 핸드오프) → 사진수집 → OCR(계기번호) → 맥수집(QR/바코드)
      → 계기번호 확인 → saveAct(마스터+슬레이브 결합) 전송.
PoC 검증 완료(2026-07-01): 맥 직접 saveAct result:1, 마스터+슬레이브 MB_REG_CNT=2.
"""
import json, subprocess, urllib.request, time, os, re, base64, tempfile, shutil, glob
import hashlib, io, uuid, threading
from datetime import datetime, timezone, timedelta
from pathlib import Path


def _cleanup_old_temp(max_age_sec=3600):
    """오래된 OCR/전송 임시 사진폴더 청소(맥 누적 방지). 기동 시 + 주기적 안전망."""
    base = tempfile.gettempdir()
    now = time.time()
    for pat in ("cstocr_*", "cstsave_*"):
        for d in glob.glob(os.path.join(base, pat)):
            try:
                if now - os.path.getmtime(d) > max_age_sec:
                    shutil.rmtree(d, ignore_errors=True)
            except Exception:
                pass
import requests
from PIL import Image
from fastapi import FastAPI, Body, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parents[2]          # ami-work/
WWW = Path(__file__).resolve().parents[1] / "www"   # cst-input/www
CDP_DIR = ROOT / "research" / "awms-poc"             # cdp_cookies.py 등

AWMS = "https://awms.kdn.com/ami/mob/cst/mobCst1000"
CDP_PORT = 9222
KST = timezone(timedelta(hours=9))

# ── 코드 신선도(stale) 감시 ──────────────────────────────
# 사고 2026-08-11: app.py를 고치고 커밋까지 했는데 백엔드를 재구동하지 않아 **12일 된 코드가 계속 돌았다**.
#   그 프로세스엔 addl/EXT_CONN_DEV 산출이 아예 없어서 폰을 두 번 고쳐도(2.2.8/2.2.9) 아무 변화가 없었고,
#   원인을 찾는 데 반나절이 갔다. uvicorn --reload 는 감시범위(ami-work 전체 .py 465개)와
#   전송 중 재시작 유실 때문에 쓰지 않는다 — 대신 "안 했으면 즉시 들키게" 만든다.
# 판정: 디스크의 app.py mtime > 프로세스 기동시각  ->  stale.
BOOT_TS = datetime.now(KST)                      # 모듈 로드 = 프로세스 기동
_SRC = Path(__file__).resolve()


def _src_info():
    """(mtime(KST), sha256 앞12) — 읽기 전용. 실패해도 예외를 밖으로 내지 않는다."""
    try:
        st = _SRC.stat()
        return (datetime.fromtimestamp(st.st_mtime, KST),
                hashlib.sha256(_SRC.read_bytes()).hexdigest()[:12])
    except Exception:
        return (None, "")


def _git_head():
    """돌고 있는 코드가 어느 커밋인지 대조용. 읽기 전용, 실패 시 빈 문자열."""
    try:
        return subprocess.run(["git", "-C", str(_SRC.parent), "rev-parse", "--short", "HEAD"],
                              capture_output=True, text=True, timeout=2).stdout.strip()
    except Exception:
        return ""


def _is_stale():
    mt, _ = _src_info()
    return bool(mt and mt > BOOT_TS)


def _stale_note():
    """stale일 때만 로그에 붙일 한 줄. 아니면 빈 문자열."""
    if not _is_stale():
        return ""
    mt, sha = _src_info()
    return (f"\n!! 백엔드 코드가 디스크보다 오래됐다 — 기동 {BOOT_TS:%Y-%m-%d %H:%M:%S} < "
            f"app.py {mt:%Y-%m-%d %H:%M:%S} (sha {sha}). `cst-input/restart.sh` 로 재구동해야 반영된다.")

# ── OCR 실패 표본 수집 (계약: docs/data-contract.md §스키마소유자ocr-meter/쓰기통신팀, 2026-07-27) ──
# 스키마 정본=ocr-meter, 쓰기=통신팀. 임의 필드변경 금지 — 바꿀 땐 ocr-meter 합의 후 append-only.
# worktree-상대참조 금지(data-contract 원칙) — SHARED_OCR_POC 절대경로 상수로만 참조.
SHARED_OCR_POC = Path("/Users/woodelight/Projects/ami-work/research/ocr_poc")
AMIQ_OCR_FAIL_DIR = SHARED_OCR_POC / "계기번호_아미큐_실패건"
AMIQ_OCR_PENDING = AMIQ_OCR_FAIL_DIR / "pending"
AMIQ_OCR_LABELED = AMIQ_OCR_FAIL_DIR / "labeled"
AMIQ_OCR_PENDING_TTL_SEC = 14 * 24 * 3600   # ocr-meter 정책: pending 14일 미매칭 시 자동삭제
# _extract_meter_no 추출로직 버전(로직 바뀔 때마다 갱신 — app_version 대신 PM 지시 2026-07-27).
_OCR_LOGIC_VER = "e5-2026-07-14"

# ── 세션 보관 (메모리 + 디스크 persist) ─────────────────
# 폰 헬퍼 awms 세션(JSESSIONID httpOnly + XSRF) + UA를 넘겨받아 보관.
# 디스크 persist → 백엔드 재기동해도 세션 생존(무USB 자립: 폰 재전송 없이도 4시간 내 유지).
SESSION = {"jsessionid": None, "rememberedId": None, "xsrf": None, "ua": None, "ts": 0}
SESSION_FILE = Path(__file__).resolve().parent / "session.json"   # *.py·session.json은 .gitignore
# ── 호출자 인증 토큰 (2026-10-19 감사) ─────────────────────────────────────
# 백엔드는 공개 터널로 열려 있고 터널 주소는 Firebase 에서 누구나 읽는다. 그래서 모든 /api/* (health 제외)에
# 공유 토큰 헤더 X-Amiq-Token 을 요구한다. 토큰은 **레포 밖이 아니라 gitignore 된 파일**에 둔다:
#   cst-input/backend/api_token.txt  (없으면 기동 때 한 번 만든다 · 권한 600 · 절대 커밋 금지)
# 세션 push 의 시크릿도 같은 값을 쓴다(소스에 박힌 옛 문자열은 폐기).
# ★비상 해제: cst-input/backend/auth_off 파일을 만들거나(재기동 불필요) 환경변수 AMIQ_AUTH_OFF=1 로 기동.
#   해제하면 토큰 없이도 통과한다(로그에 표시). 해제 파일을 지우면 즉시 다시 강제된다.
API_TOKEN_FILE = Path(__file__).resolve().parent / "api_token.txt"
AUTH_OFF_FILE = Path(__file__).resolve().parent / "auth_off"


def _load_api_token() -> str:
    import secrets
    try:
        t = API_TOKEN_FILE.read_text(encoding="utf-8").strip()
        if len(t) >= 16:
            return t
    except Exception:
        pass
    t = secrets.token_urlsafe(24)
    API_TOKEN_FILE.write_text(t + "\n", encoding="utf-8")
    try:
        os.chmod(API_TOKEN_FILE, 0o600)
    except Exception:
        pass
    print(f"[auth] 토큰 파일 새로 만듦: {API_TOKEN_FILE.name}", flush=True)
    return t


API_TOKEN = _load_api_token()
# 무USB 원격 세션 전송 보호용 공유 시크릿 — 이제 API 토큰과 같은 값(폰이 secret 으로 토큰을 보낸다).
PUSH_SECRET = API_TOKEN


def _save_session():
    try:
        SESSION_FILE.write_text(json.dumps(SESSION), encoding="utf-8")
    except Exception:
        pass


def _load_session():
    try:
        SESSION.update(json.loads(SESSION_FILE.read_text(encoding="utf-8")))
    except Exception:
        pass


def _parse_cookie_header(cookie_str: str) -> dict:
    """'JSESSIONID=x; rememberedId=273584; XSRF-TOKEN=y' → dict."""
    out = {}
    for part in str(cookie_str or "").split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip()] = v.strip()
    return out

# 설정값 — /api/config로 갱신 (헬퍼 설정페이지: 지사/동행/계정 + awms 공사설정)
CONFIG = {"BUSI_NUM": "202651005002", "WORKER1_SEQ": "273584", "WORKER2_SEQ": "20118",
          "DEPT1": "3970", "DEPT2": "7793",
          "WITH_YN": "", "CRED_ID": "", "CRED_PW": ""}   # WITH_YN=동행시공, CRED=awms계정(자동입력용)
# WORKER1_SEQ=정본 기본값(=로그인 rememberedId, pull시 자동덮어씀).
# WORKER2_SEQ=awms 저장 작업조2 — pull_workgroup(getUserWorkGroup)이 세션 pull/push 때 awms 저장값으로 갱신(하드코딩 20118은 폴백). 폰은 WORKER2 안 push(설정 read-only).
# 631 NOT NULL 재발 방지: 빈값이면 saveAct가 거부(_assert_config). (awms 공사설정 조회 반영 2026-07-22 구현완료)
# CONFIG persist — 폰이 지정한 설정값(지사/동행/계정)이 재기동 기본값 리셋으로 날아가던 문제 해결(2026-07-22).
#   폰은 지사를 재선택할 때만 pushConfig → 저장 안 하면 재시작 후 기본값(7793)으로 등록됨. session.json처럼 config.json에 persist.
CONFIG_FILE = Path(__file__).resolve().parent / "config.json"


def _save_config():
    try:
        CONFIG_FILE.write_text(json.dumps(CONFIG), encoding="utf-8")
    except Exception:
        pass


def _load_config():
    """폰이 지정한 설정값(DEPT2/WITH_YN/CRED)을 디스크에서 복원 — 재기동해도 설정 유지."""
    try:
        saved = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        CONFIG.update({k: v for k, v in saved.items() if k in CONFIG})
    except Exception:
        pass


def _adb_forward_helper():
    """헬퍼 webview 소켓을 찾아 adb forward 갱신."""
    ps = subprocess.run(["adb", "shell", "ps", "-A"], capture_output=True, text=True, timeout=10).stdout
    pid = next((ln.split()[1] for ln in ps.splitlines() if "awmshelper" in ln), None)
    if not pid:
        raise RuntimeError("헬퍼(awmshelper) 프로세스 없음 — 폰 연결/앱 확인")
    subprocess.run(["adb", "forward", "--remove-all"], capture_output=True, timeout=10)
    subprocess.run(["adb", "forward", f"tcp:{CDP_PORT}", f"localabstract:webview_devtools_remote_{pid}"],
                   capture_output=True, timeout=10)


def _cdp_eval(expr: str):
    """헬퍼 webview에서 JS 평가 (cdp_eval.py 재사용)."""
    out = subprocess.run(["python3", str(CDP_DIR / "cdp_eval.py"), expr],
                         capture_output=True, text=True, timeout=40)
    return out.stdout.strip()


def pull_session():
    """폰 헬퍼에서 awms 세션(JSESSIONID/XSRF) + UA 추출 → SESSION 보관.
    httpOnly라 cdp_cookies.py(Network.getAllCookies) 사용.
    """
    _adb_forward_helper()
    # 쿠키 추출
    raw = subprocess.run(["python3", str(CDP_DIR / "cdp_cookies.py")],
                         capture_output=True, text=True, timeout=20).stdout
    cookies = json.loads(raw[:raw.index("\nCOOKIE_HEADER")]) if "COOKIE_HEADER" in raw else json.loads(raw)
    js = next((c["value"] for c in cookies if c["name"] == "JSESSIONID"), None)
    rid = next((c["value"] for c in cookies if c["name"] == "rememberedId"), None)
    xsrf = next((c["value"] for c in cookies if c["name"] in ("XSRF-TOKEN",)), None)
    ua = _cdp_eval("navigator.userAgent")
    if not js:
        raise RuntimeError("JSESSIONID 없음 — 폰 awms 로그인 필요")
    SESSION.update(jsessionid=js, rememberedId=rid, xsrf=xsrf, ua=ua, ts=int(time.time()))
    # WORKER1_SEQ 자동 배선: 정본에선 WORKER1==로그인계정(273584)이라 일치하나 개념상 다를 수 있음
    # (rememberedId=로그인아이디 / WORKER1_SEQ=작업자일련번호). 숫자열(작업자SEQ 형태)일 때만 덮어쓰고,
    # 아니면 검증된 기본값(273584) 유지. 라이브 전 /api/session/pull 응답의 worker1로 273584인지 눈으로 확인할 것.
    if rid and str(rid).isdigit():
        CONFIG["WORKER1_SEQ"] = rid
    _save_session()
    pull_workgroup()   # awms 저장 작업조(WORKER2_SEQ 등) 반영
    shipped_refresh_bg(True, "세션 pull")   # 내 출고 모뎀 목록
    return SESSION


def _cookie_header():
    parts = []
    if SESSION["rememberedId"]:
        parts.append(f"rememberedId={SESSION['rememberedId']}")
    if SESSION["jsessionid"]:
        parts.append(f"JSESSIONID={SESSION['jsessionid']}")
    if SESSION["xsrf"]:
        parts.append(f"XSRF-TOKEN={SESSION['xsrf']}")
    return "; ".join(parts)


def _headers(json_post=False):
    h = {"Cookie": _cookie_header(), "User-Agent": SESSION["ua"] or "",
         "Accept": "application/json, text/plain, */*",
         "Referer": "https://awms.kdn.com/html/main/index.html?app=MOBCST&menu=01010000"}
    if json_post and SESSION["xsrf"]:
        h["X-XSRF-TOKEN"] = SESSION["xsrf"]   # deleteRows 등 JSON POST에 필요
    return h


def session_alive():
    """getBusiList로 세션 생존 확인. HTML(login) 오면 만료."""
    try:
        r = requests.get(f"{AWMS}/getBusiList?DEPT1={CONFIG['DEPT1']}", headers=_headers(), timeout=15)
        return r.status_code == 200 and "json" in r.headers.get("content-type", "")
    except Exception:
        return False


def pull_workgroup():
    """awms getUserWorkGroup으로 저장된 작업조(WORKER2_SEQ 등)를 받아와 CONFIG에 반영.
    awms 공사설정이 정본 — 하드코딩/폰 대신 이 저장값을 사용(2026-07-22 본구현, 75줄 TODO 해결).
    응답 예: [{"WORKER1_SEQ":"273584","WORKER2_SEQ":"7290005","WORKER3_SEQ":"",...}].
    실패가 조용히 묻히던 문제(PM 지시 2026-07-27) — 실패/비정상 응답 전부 로그로 남긴다."""
    try:
        r = requests.get(f"{AWMS}/getUserWorkGroup", headers=_headers(), timeout=15)
        if r.status_code == 200 and "json" in r.headers.get("content-type", ""):
            arr = r.json()
            if arr and isinstance(arr, list):
                wg = arr[0]
                before = {k: CONFIG.get(k) for k in ("WORKER1_SEQ", "WORKER2_SEQ", "WORKER3_SEQ")}
                for k in ("WORKER1_SEQ", "WORKER2_SEQ", "WORKER3_SEQ"):
                    v = str(wg.get(k, "") or "").strip()
                    if v:   # awms 저장값 있을 때만 갱신(빈값이면 기존/폴백 유지)
                        CONFIG[k] = v
                after = {k: CONFIG.get(k) for k in ("WORKER1_SEQ", "WORKER2_SEQ", "WORKER3_SEQ")}
                print(f"[pull_workgroup] awms 응답={wg} 반영전={before} 반영후={after}", flush=True)
            else:
                print(f"[pull_workgroup] 빈/비배열 응답 — 반영 안 함: {arr!r}", flush=True)
        else:
            print(f"[pull_workgroup] 실패 응답 status={r.status_code} content-type="
                  f"{r.headers.get('content-type','')} body={r.text[:200]!r}", flush=True)
    except Exception as e:
        print(f"[pull_workgroup] 예외로 실패(조용히 묻히던 부분) — {type(e).__name__}: {e}", flush=True)


# ── 모뎀맥 형식 법칙 · 통신방식 · 계기유형 · 슬레이브 분기 = cst_rules.py (2026-11-14 공용화) ──
#   작업검사(scripts/cst_daily_check.py)가 같은 함수로 awms 등록값을 대조한다 — 사본을 두지 마라.
#   새 모뎀 앞자리·타입코드·분기 법칙은 cst_rules.py 한 곳만 고친다.
import sys as _sys  # noqa: E402
if str(Path(__file__).resolve().parent) not in _sys.path:   # uvicorn --app-dir 가 이미 넣지만 직접 실행 대비
    _sys.path.insert(0, str(Path(__file__).resolve().parent))
from cst_rules import (MAC_OUI, MAC_847207_C7, _MAC_HEX, mac_format_error,  # noqa: E402,F401
                       _mac_raw_suffix, infer_inst_s, _TYPE_MAP, _TYPE_TO_INSTM,
                       COMM_SUFFIX_LABELS, _COMM_LABEL, BUNGI_CHOICES, infer_inst_m, slave_bungi)


# 통신방식 suffix 코드표(COMM_SUFFIX_LABELS·_COMM_LABEL)도 cst_rules.py 에 있다(위 import).

# DCU_ID 접미의 통신방식 코드 — awms MOBCST1000 화면 watch 핸들러 switch 문 그대로 옮긴 것.
# 화면은 INST_S.slice(6,8)(=통신방식 suffix)로 분기한다. 여기 없는 코드면 화면은 DCU_ID를 비운다.
_DCU_COMM_CODE = {"10": "4", "20": "", "30": "5", "40": "6", "50": "7",
                  "60": "", "70": "", "80": "", "85": "", "90": "", "91": "", "92": ""}


def commtype_for(mac: str, meter_no: str = ""):
    """모뎀맥 → 통신방식 자동판별 결과 (프론트 표시/직접선택 판단용).
    return {suffix, label, auto, reason, bad, badReason, suggest}.
    auto=False면 프론트 직접선택 필요(미상/혼재).
    ★bad=True면 맥 자체가 틀린 것이다 — '직접 선택'으로 넘기면 안 된다.
      예전엔 947207… 같은 오독을 '미판별 — 직접 선택'으로 안내해서 그대로 등록됐다(실측 51건)."""
    err = mac_format_error(mac)
    if err:
        return {"suffix": "", "label": "", "auto": False,
                "reason": "맥 오류 — " + err["reason"],
                "bad": True, "badReason": err["reason"], "suggest": err.get("suggest", "")}
    raw = _mac_raw_suffix(mac)
    if raw == "SKIP":
        return {"suffix": "", "label": "", "auto": False, "reason": "혼재(AC5E8C) — 직접 선택"}
    if raw == "LTE":
        # 최종 suffix는 계기유형(아미고=92/그외=70)에 따라 saveAct에서 확정. 표시만 LTE 계열.
        return {"suffix": "LTE", "label": "LTE 계열(계기유형으로 확정)", "auto": True, "reason": ""}
    if raw in _COMM_LABEL:
        return {"suffix": raw, "label": _COMM_LABEL[raw], "auto": True, "reason": ""}
    return {"suffix": "", "label": "", "auto": False, "reason": "미판별 — 직접 선택"}


def mac_to_suffix(mac: str) -> str:
    """하위호환 래퍼."""
    s = _mac_raw_suffix(mac)
    return '70' if s == 'LTE' else ('' if s == 'SKIP' else s)


# 계기유형(INST_M) 타입코드표(_TYPE_MAP)·_TYPE_TO_INSTM 은 cst_rules.py 에 있다(위 import).


# ── 25년 미청구 리스트 (비고 '25') ────────────────────────────────────────────
# 영준님 지시 2026-09-29: "25리스트에서 같은번호 계기가 있을경우 비고란에 25를 적는다.
#   ★같은 맥이라도 지도에 25리스트에 업된것만 비고란에 25를 적는다"
#
# ★계기 단위다. 함체(MAC)로 퍼뜨리지 마라 — 한 함체에 리스트 안/밖 계기가 섞여 있으면
#   리스트에 있는 계기에만 붙고 나머지는 빈칸이다. 2026-09-23 에 계기 단위 값이 MAC 으로
#   퍼지던 오염을 걷어낸 전례가 있다(커밋 5ad83fa).
# ★정본은 지도에 올라간 것만 — `data/michunggu-data.json`.
#   주소대기분 `michunggu-pending.json` 은 넣지 않는다(지도에 안 올라갔다).
MICHUNGGU_FILE = ROOT / "data" / "michunggu-data.json"
MICHUNGGU_MEMO = "25"
# ★비고란의 실제 필드 = `ETC1` (2026-09-29 규명). awms 화면 MOBCST1000 의
#   <label>비고</label> -> v-model="mainList.currentRow.ETC1" (maxlength 100).
#   ★`REMV_MEMO` 는 **구분상세**다(교체 M1020 의 M102010 등). 화면 비고란이 아니다 —
#     처음에 그쪽에 넣었더니 영준님 화면에 안 보였다(실측: 전송은 result:1 로 통과하는데 화면은 빈칸).
#   같은 표의 다른 칸: `ETC`=비고(33자, 다른 구역) · `ETC2`=신호측정 · `ETC3`=비고2.
#   ★되읽어 확인하는 법 — getDetail 이 ETC1 을 준다(getMainList 에는 이 필드가 없다):
#     GET /ami/mob/cst/mobCst1000/getDetail
#         ?FLAG=M10&DEPT1=..&BUSI_NUM=..&DATA_NUM=..&EXT_DCU_ID=&INSTR_NUM=..&MAC_MODEM=..&EXT_FCTY_ID=..
#     ★`EXT_FCTY_ID` 는 getMainList 가 준 값을 **그대로**(신설이면 문자 '-') 넘겨야 한다.
#       빈 문자열로 넘기면 본문 0바이트가 돌아온다 — 이것 때문에 "getDetail 은 빈 응답"으로 오래 오해했다.
MICHUNGGU_FIELD = "ETC1"
# ★25년 **불가** 리스트는 따로다 — 화면에만 보여주고 awms 비고에는 **넣지 않는다**(영준님 결정 대기).
#   두 리스트는 성격이 다르다: 미청구=시공했는데 청구만 안 된 것 / 불가=25년에 불가 처리된 것 중
#   가서 다시 해볼 수 있는 사유만 추린 것. 실측 교집합 0건이라 한 계기가 둘에 동시에 들지 않는다.
#   ★왜 화면에 보여야 하나(영준님 2026-09-29 "업로드 전 확인시에 25리스트인지 확인시켜줘"):
#     9/29 작업분 07530158604·07530158064·02250033415·07530158657 가 전부 불가였고 미청구는 0건이라
#     비고에 25 가 안 붙었는데, 작업자는 그것을 고장으로 오해했다. 배지가 그 오해를 막는 장치다.
MICHUNGGU_BULGA_FILE = ROOT / "data" / "michunggu-bulga-data.json"

# ★완료·불가 개소 아카이브 (2026-11-07, 영준님 "완료 및 불가건 백업해서 완료아카이브에 넣어").
#   지도 파일에서 끝난 개소를 리스트별 아카이브 파일로 옮겼다(js/datasets.js archivesGlob).
#   그 계기도 리스트 소속은 그대로다 — 불가 계기를 나중에 다시 작업하면 비고 25·배지·변대주가
#   붙어야 한다. 그래서 지도 파일 + 같은 리스트의 아카이브를 **합쳐** 읽는다.
LIST_ARCHIVE_GLOB = {
    "site-data.json": "silhyo-completed-archive-*.json",
    "michunggu-data.json": "michunggu-completed-archive-*.json",
    "michunggu-bulga-data.json": "michunggu-bulga-completed-archive-*.json",
}


def list_files(path: Path) -> list:
    """지도 파일 + 같은 리스트의 아카이브 파일들(있는 것만). 지도 파일이 먼저다."""
    out = [path] if path.exists() else []
    g = LIST_ARCHIVE_GLOB.get(path.name)
    if g:
        out += [Path(x) for x in sorted(glob.glob(str(path.parent / g)))]
    return out
_mich = {"mtime": None, "set": set()}
_bulga = {"mtime": None, "set": set()}


def norm_meter(v) -> str:
    """계기번호 정규화 — 공백·하이픈 제거 + 대문자. 순수 숫자일 때만 zfill(11).

    ★영문 접두를 지우지 마라(`A0530188699`·`LA530151258`). 숫자만 남기면 신설계기가
      전부 어긋난다(2026-09-10 에 그렇게 167건을 뭉갠 전례). 아미큐 네이티브 normMeter·
      통신팀 합동 빌더(scripts/build_hapdong_data.py)와 같은 규칙이다.
    """
    t = str(v if v is not None else "").strip().replace(" ", "").replace("-", "").upper()
    if not t:
        return ""
    return t.zfill(11) if t.isdigit() else t


def michunggu_set() -> set:
    """25 미청구 계기번호 집합 (비고 ETC1 에 나가는 쪽).
    ★2026-12-15 미보강 리스트로 옮긴 25미청구 계기도 그대로 25다 — 원래리스트 칸으로 더한다(_mibogang_origin_set)."""
    return _load_meter_set(_mich, MICHUNGGU_FILE, "25리스트") | _mibogang_origin_set("25미청구")


# ── 미보강 리스트로 옮긴 계기 (2026-12-15) ──────────────────────────────────────
#   25미청구·25년불가·미조치에서 공개 리스트 '미보강'(data/mibogang/*.json, 지사별)으로 옮긴 계기는 원래 리스트 파일에서
#   빠졌다. 그 계기의 리스트 소속(비고 25 · 25불가 배지)은 그대로여야 하므로 미보강 행의 '원래리스트' 칸으로 다시 찾는다.
#   ('25미청구 · 미조치' 처럼 ' · ' 로 이어져 있다 — scripts/build_mibogang_data.py LIST_NAME.) mtime 이 바뀌면 다시 읽는다.
MIBOGANG_GLOB = "mibogang/*.json"
# ★2026-12-18 관리자 리스트 미보강(완료)·미보강(불가)도 — 옮긴 계기가 거기로 가도 '비고 25'·25불가 배지 그대로(PM 발주).
#   판정은 '원래리스트' 칸만. '전출처'('25년 미청구 원본' 등)는 넣지 않는다 — 25 빌더가 일부러 뺀 계기
#   (청구완료·계기불량 대장·LP 성공 등)까지 되살려 awms 비고에 '25' 가 잘못 나간다(실측 12/18: 전출처만인 계기 미청구 97 · 불가 2,169 가 지금 25 집합 밖).
MIBOGANG_ADMIN_FILES = ("mibogang-done.json", "mibogang-bulga.json")
_mbg = {"mtime": None, "by": {}}


def _mibogang_files() -> list:
    return sorted(glob.glob(str(ROOT / "data" / MIBOGANG_GLOB))) + \
        [str(ROOT / "data" / f) for f in MIBOGANG_ADMIN_FILES if (ROOT / "data" / f).exists()]


def _mibogang_origin_set(origin: str) -> set:
    files = _mibogang_files()
    try:
        mt = tuple((f, os.path.getmtime(f)) for f in files)
    except OSError:
        return _mbg["by"].get(origin, set())
    if _mbg["mtime"] != mt:
        by = {}
        try:
            for f in files:
                for x in json.loads(Path(f).read_text(encoding="utf-8")):
                    n = norm_meter(x.get("계기번호"))
                    for o in str(x.get("원래리스트") or "").split(" · "):
                        if n and o.strip():
                            by.setdefault(o.strip(), set()).add(n)
            _mbg["by"], _mbg["mtime"] = by, mt
            print(f"[미보강] 파일 {len(files)}개 · 원래리스트별 계기 {dict((k, len(v)) for k, v in by.items())}", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"[미보강] 읽기 실패(원래리스트 판정 생략): {e}", flush=True)
    return _mbg["by"].get(origin, set())


def _load_meter_set(state: dict, path: Path, tag: str) -> set:
    """계기번호 집합을 파일에서 읽는다(지도 파일 + 아카이브). mtime 이 바뀌면 다시 읽는다(재기동 없이 반영)."""
    try:
        files = list_files(path)
        mt = tuple((str(f), f.stat().st_mtime) for f in files)
    except OSError:
        return state["set"]
    if not files:
        return state["set"]
    if state["mtime"] != mt:
        try:
            rows = []
            for f in files:
                rows += json.loads(f.read_text(encoding="utf-8"))
            state["set"] = {n for n in (norm_meter(x.get("계기번호")) for x in rows) if n}
            state["mtime"] = mt
            print(f"[{tag}] {path.name}+아카이브 {len(files) - 1} {len(rows):,}행 -> 계기 {len(state['set']):,}개",
                  flush=True)
        except Exception as e:
            print(f"[{tag}] 읽기 실패(판정 생략): {e}", flush=True)
    return state["set"]


def michunggu_bulga_set() -> set:
    return _load_meter_set(_bulga, MICHUNGGU_BULGA_FILE, "25불가리스트") | _mibogang_origin_set("25년불가")


# ── 합동 리스트 표시 (영준님 2026-10-26 "아미큐는 합동리스트 표시가 안되네, 25미청구처럼") ──
#   ★화면 표시 전용이다. awms 비고(ETC1)·저장·전송에는 아무것도 붙이지 않는다.
#   원천 = 지도 최근분 `hapdong-data.json` + 백업분 `hapdong-data-archive.json`.
#   키 = 신설 `계기번호` + 철거 `계기번호_전` 둘 다(현장에서 옛 명판을 찍을 수도 있다).
#   같은 계기가 여럿이면 지도분 > 백업분, 그다음 작업일 최신을 쓴다.
HAPDONG_FILES_FIXED = ((ROOT / "data" / "hapdong-data.json", False),
                       (ROOT / "data" / "hapdong-data-archive.json", True))
#   2026-11-22 완료 개소 아카이브(hapdong-completed-archive-*.json)도 백업분으로 읽는다 — 지도에서 옮겨도 배지 그대로.
HAPDONG_DONE_GLOB = "hapdong-completed-archive-*.json"
_hapdong = {"mtime": None, "map": {}}


def _hapdong_files():
    return HAPDONG_FILES_FIXED + tuple((f, True) for f in sorted((ROOT / "data").glob(HAPDONG_DONE_GLOB)))


def hapdong_map() -> dict:
    """계기번호(norm) -> {"day","dept","archived"}. 두 파일 mtime 이 바뀔 때만 다시 읽는다."""
    try:
        files = _hapdong_files()
        mt = tuple((str(f), f.stat().st_mtime if f.exists() else 0) for f, _ in files)
    except OSError:
        return _hapdong["map"]
    if _hapdong["mtime"] != mt:
        mp, n = {}, 0
        try:
            for f, archived in files:
                if not f.exists():
                    continue
                rows = json.loads(f.read_text(encoding="utf-8"))
                n += len(rows)
                for r in rows:
                    info = {"day": str(r.get("작업일") or ""),
                            "dept": str(r.get("지사") or "").replace("지사", "").strip(),
                            "archived": archived}
                    for k in (r.get("계기번호"), r.get("계기번호_전")):
                        nk = norm_meter(k)
                        if not nk:
                            continue
                        cur = mp.get(nk)
                        if (cur is None or (cur["archived"], ) > (archived, )
                                or (cur["archived"] == archived and info["day"] > cur["day"])):
                            mp[nk] = info
            _hapdong.update(mtime=mt, map=mp)
            print(f"[합동리스트] {n:,}행 -> 계기 {len(mp):,}개", flush=True)
        except Exception as e:
            print(f"[합동리스트] 읽기 실패(표시 생략): {e}", flush=True)
    return _hapdong["map"]


def hapdong_info(meter_no):
    n = norm_meter(meter_no)
    return hapdong_map().get(n) if n else None


# ── 지도 리스트 소속 배지 (영준님 2026-11-02 "리스트 올릴 때마다 … 아미큐 헬퍼에 리스트 띄우는 것은 안 하니?") ──
#   ★화면 표시 전용이다. awms 비고·저장·전송에는 아무것도 붙이지 않는다.
#   원천 = 헬퍼와 같은 `data/meter-list-index.json`(scripts/gen_meter_list_index.py, 레지스트리에서 만든다).
#   그래서 새 리스트를 올리고 인덱스를 다시 만들면 백엔드·앱을 안 고쳐도 배지가 따라온다.
#   이름표는 인덱스의 `__names`. 배지에서 빼는 것:
#     실효(s) = 본 리스트라 거의 모든 계기에 붙어 소음 · 합동(h)·25미청구(m)·25불가(u) = 이미 자기 배지가 있다.
METER_LIST_INDEX = ROOT / "data" / "meter-list-index.json"
LIST_BADGE_SKIP = set("shmu")
# 이름표가 없는 옛 인덱스용 기본값(인덱스 __names 가 있으면 그쪽이 우선)
LIST_NAMES_DEFAULT = {"s": "실효", "h": "합동", "m": "25미청구", "u": "25불가", "j": "장애",
                      "g": "고압", "k": "SKT", "p": "선조치"}
_mli = {"mtime": None, "idx": {}, "names": {}}


def meter_list_index():
    try:
        mt = METER_LIST_INDEX.stat().st_mtime
    except OSError:
        return _mli
    if _mli["mtime"] != mt:
        try:
            j = json.loads(METER_LIST_INDEX.read_text(encoding="utf-8"))
            names = j.pop("__names", None) or {}
            _mli.update(mtime=mt, idx=j, names=names)
            print(f"[리스트배지] 계기 {len(j):,}개 · 리스트 {''.join(names) or '(이름표 없음)'}", flush=True)
        except Exception as e:
            print(f"[리스트배지] 읽기 실패(표시 생략): {e}", flush=True)
    return _mli


# ★2026-12-18 관리자 전용 리스트 배지 — 미보강(완료)·미보강(불가)는 레지스트리 noLabel 이라 공용 인덱스(헬퍼도 읽음)에 없다.
#   아미큐는 영준님 전용이라 백엔드가 그 두 파일을 직접 읽어 배지를 더한다(공용 인덱스는 그대로). mtime 이 바뀌면 다시 읽는다.
ADMIN_LIST_BADGES = (("mibogang-done.json", "미보강완료"), ("mibogang-bulga.json", "미보강불가"))
_alb = {"mtime": None, "by": {}}


def admin_list_badges(n: str) -> list:
    files = [(ROOT / "data" / f, name) for f, name in ADMIN_LIST_BADGES]
    try:
        mt = tuple((str(p), p.stat().st_mtime) for p, _ in files if p.exists())
    except OSError:
        mt = None
    if mt is not None and _alb["mtime"] != mt:
        by = {}
        try:
            for p, name in files:
                if not p.exists():
                    continue
                for x in json.loads(p.read_text(encoding="utf-8")):
                    k = norm_meter(x.get("계기번호"))
                    if k and name not in by.setdefault(k, []):
                        by[k].append(name)
            _alb["by"], _alb["mtime"] = by, mt
            print(f"[리스트배지] 관리자 리스트 계기 {len(by):,}개", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"[리스트배지] 관리자 리스트 읽기 실패(표시 생략): {e}", flush=True)
    return list(_alb["by"].get(n, [])) if n else []


def meter_lists(meter_no) -> dict:
    """{"lists": [모든 리스트 이름], "badges": [배지로 보일 이름]}. 인덱스에 없으면 둘 다 빈 목록."""
    n = norm_meter(meter_no)
    m = meter_list_index()
    codes = m["idx"].get(n, "") if n else ""
    nm = lambda c: m["names"].get(c) or LIST_NAMES_DEFAULT.get(c) or c
    extra = admin_list_badges(n)
    return {"lists": [nm(c) for c in codes] + extra,
            "badges": [nm(c) for c in codes if c not in LIST_BADGE_SKIP] + extra}


def is_michunggu(meter_no) -> bool:
    n = norm_meter(meter_no)
    return bool(n) and n in michunggu_set()


def is_michunggu_bulga(meter_no) -> bool:
    n = norm_meter(meter_no)
    return bool(n) and n in michunggu_bulga_set()


def apply_michunggu_memo(fields: dict, meter_no, role: str) -> str:
    """25리스트 계기면 비고(`ETC1`)에 '25'. 이미 값이 있으면 덮지 않는다.

    ★`REMV_MEMO`(구분상세)에는 **넣지 않는다.** 화면 비고란이 아니다(§MICHUNGGU_FIELD).
      교체(M1020)의 구분상세와 칸이 갈리므로 이제 둘이 부딪히지 않는다.
    ★사람이 손으로 적어 둔 비고가 있으면 덮지 않는다 — 현장 메모를 지우면 안 된다.
    반환: 'set'(넣었다) / 'skip-occupied'(이미 값이 있어 건너뜀) / ''(리스트 밖)
    """
    if not is_michunggu(meter_no):
        return ""
    cur = str(fields.get(MICHUNGGU_FIELD) or "").strip()
    if cur:
        print(f"[25리스트] {role} {meter_no} 는 25리스트지만 {MICHUNGGU_FIELD} 에 이미 "
              f"{cur!r} 가 있어 비고를 넣지 않았다", flush=True)
        return "skip-occupied"
    fields[MICHUNGGU_FIELD] = MICHUNGGU_MEMO
    return "set"


# 슬레이브 분기 허용값(BUNGI_CHOICES)·infer_inst_m 은 cst_rules.py 에 있다(위 import).


# ── saveAct 빌더 (정본 통신팀_saveact_정본.json 기반) ──
# 정본 마스터 80필드 / 슬레이브 52필드. 봉인 빈값은 그대로(정본도 빈문자열 전송, FormData).
_MASTER_BASE = {
    "ROW_TYPE": "2", "FILTER_ROW": "N", "WORK_DIV": "M1010", "FLAG": "M10",
    "WORK_STEP": "28", "MTR_WITH_YN": "Y", "FCLTY_DIV": "20",
    "GUBUN": "01", "DCU_SIGONG_CD": "N", "TDU_USE_YN": "N", "mbInsertCnt": "0",
    "ERR_LIST": "[]", "SEAL_UPD": "N", "DANGER_INFO_FLAG": "2",
    # BUILTIN_YN = 사전체결여부(awms 2026-07-27 신규필드, 영준님 확정 2026-07-27). 항상 N.
    # 빈문자열 금지 — 봉인 필드처럼 빈값이면 awms Java parseInt가 500 낼 전례([[awms_saveact_500_fix]]).
    "BUILTIN_YN": "N",
    # 봉인/기타 빈필드는 _empty_fields()로 채움
}
_EMPTY_FIELDS = ["REMV_MEMO", "IND_CBD_DIV_CD", "FAC1", "LINE_FAIR", "USE_CT", "USE_POWER",
    "AM_BAND", "FILM_BAND", "GRADEL", "G_WIRE", "DATA_NUM", "GN_NAME", "BUNGI",
    "LINE_TYPE", "VISIT_DIV", "WORKER3_SEQ", "EXT_FCTY_ID", "EXT_DCU_ID", "NEW_DCU_MAC",
    "EXT_DCU_MAC", "TGT_DIV_CD", "BONBU_CD", "CUST_NO", "METER_ID",
    "SEAL_BOX1", "SEAL_BOX2", "SEAL_METER1", "SEAL_METER2", "SEAL_OUTER1", "SEAL_OUTER2",
    "BIZ_DGR", "EXT_MLN_MAC_MODEM", "CUR_MLN_MAC_MODEM", "EXT_MAC_MODEM", "CUR_MAC_MODEM",
    "EXT_INSTR_NUM", "EXT_MTRL_NO", "EXT_MANU_CD", "EXT_MNFCT_YM", "CUR_INSTR_NUM",
    "CUR_MTRL_NO", "CUR_MANU_CD", "CUR_MNFCT_YM", "MB_REG_CNT", "DCU_ID",
    "SEAL_BOX", "SEAL_METER", "SEAL_OUTER",
    # ★비고(ETC1) — awms 화면이 currentRow 전체를 FormData 로 보내므로 saveAct 가 받는 칸이다.
    #   캡처한 정본에는 비어 있어서 목록에 없었다. 기본은 빈값이고 25리스트일 때만 채운다.
    "ETC1"]


def _common(meter_no, mac, inst_m, mb_meter_id, mb_cnt, inst_s, bungi=""):
    # INST_S/BUNGI는 호출자가 결정(헬퍼 조건): 마스터=자동/직접선택, 슬레이브=마스터 suffix 상속.
    d = dict(_MASTER_BASE)
    for k in _EMPTY_FIELDS:
        d.setdefault(k, "")
    d["BUNGI"] = bungi
    d.update({
        "DEPT1": CONFIG["DEPT1"], "DEPT2": CONFIG["DEPT2"], "BUSI_NUM": CONFIG["BUSI_NUM"],
        "WORKER1_SEQ": CONFIG["WORKER1_SEQ"], "WORKER2_SEQ": CONFIG["WORKER2_SEQ"],
        "WORKER3_SEQ": str(CONFIG.get("WORKER3_SEQ", "") or ""),   # awms 작업조3(3인 작업). 빈값이면 빈값(종전 동일)
        "INSTR_NUM": meter_no, "INST_M": inst_m, "INST_S": inst_s,
        "MAC_MODEM": mac, "MODEM_MAC": mac, "MB_METER_ID": mb_meter_id, "MB_CNT": str(mb_cnt),
    })
    # 동행시공여부: 아미큐 설정(WITH_YN) 반영 — 동행 Y / 일반(혼자) N.
    #   _MASTER_BASE의 "Y" 하드코딩을 설정값으로 덮어씀(N 선택이 awms에 안 먹던 버그 수정).
    d["MTR_WITH_YN"] = "Y" if str(CONFIG.get("WITH_YN", "")).strip() == "Y" else "N"
    return d


def _with_yn_of(body) -> str:
    """동행시공여부 — 전송 건(body)의 withYn 이 있으면 그 값, 없으면 CONFIG(종전).
    아미큐 2.2.27부터 동행은 맥 화면에서 고르고 큐 항목마다 담긴다(영준님 2026-11-02). 담아 둔 뒤
    다른 값으로 바꾸고 나중에 올려도 그 건은 담을 때 고른 값으로 나가야 해서 건별 값이 우선이다.
    옛 앱(2.2.26 이하)은 withYn 을 안 보내므로 CONFIG 로 떨어진다(동작 동일)."""
    w = str((body or {}).get("withYn", "")).strip().upper()
    if w in ("Y", "N"):
        return w
    return "Y" if str(CONFIG.get("WITH_YN", "")).strip() == "Y" else "N"


def saveact_post(fields: dict, photos: dict):
    """awms saveAct FormData 전송. photos = {'ATCH_FILE_ID_3_SRC': filepath, ...} 또는
    {'ATCH_FILE_ID_3': fileId(공유)}. 사진 바이너리는 (path) → open.
    """
    data = {k: v for k, v in fields.items()}
    files = []
    try:
        for k, v in photos.items():
            if k.endswith("_SRC"):     # 바이너리 슬롯
                files.append((k, (os.path.basename(v), open(v, "rb"), "image/jpeg")))
            else:                       # 공유 파일ID (문자열)
                data[k] = v
        r = requests.post(f"{AWMS}/saveAct", headers=_headers(), data=data, files=files, timeout=60)
        try:
            return r.json()
        except Exception:
            return {"_status": r.status_code, "_text": r.text[:300]}
    except Exception as e:
        # ★예외를 500 으로 흘리지 않는다 — job.json 이 sending 으로 남고 호출자가 결과를 못 본다(2026-10-19 감사).
        #   타임아웃·연결 끊김은 awms 가 이미 받았을 수 있다(_unknown) — 폰은 verify 로 재확인한다.
        print(f"[saveact_post] 예외 — {type(e).__name__}: {e}", flush=True)
        return {"result": -1, "_status": 0, "_error": f"{type(e).__name__}: {e}"[:200],
                "_unknown": isinstance(e, (requests.Timeout, requests.ConnectionError))}
    finally:
        for _, fv in files:
            try:
                fv[1].close()
            except Exception:
                pass


# ── FastAPI ─────────────────────────────────────────
app = FastAPI(title="통신팀 awms 맥 입력장치")
from fastapi.middleware.cors import CORSMiddleware

_LOCAL_HOSTS = ("127.0.0.1", "localhost", "[::1]")
_PROXY_HEADERS = (b"cf-connecting-ip", b"cf-ray", b"x-forwarded-for", b"x-real-ip", b"forwarded", b"cf-visitor")


def _auth_enforced() -> bool:
    return not (os.environ.get("AMIQ_AUTH_OFF") == "1" or AUTH_OFF_FILE.exists())


class _TokenAuth:
    """순수 ASGI 미들웨어 — 스트리밍(NDJSON)을 버퍼링하지 않는다.
    /api/* 는 X-Amiq-Token 이 맞아야 통과(/api/health 와 CORS preflight 는 예외).
    ★맥 자신의 로컬 호출(스킬·스크립트의 curl 127.0.0.1)은 면제한다: 클라이언트가 루프백이고, Host 가 로컬이며,
      터널이 붙이는 프록시 헤더(cf-*·x-forwarded-for)가 **없을 때만**. 터널로 들어온 요청은 항상 헤더가 붙어 면제되지 않는다."""

    def __init__(self, app_):
        self.app = app_

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope.get("path", "")
        if (not path.startswith("/api/")) or path == "/api/health" or scope.get("method") == "OPTIONS" or not _auth_enforced():
            return await self.app(scope, receive, send)
        hdrs = {k.lower(): v for k, v in scope.get("headers", [])}
        import hmac
        got = hdrs.get(b"x-amiq-token", b"").decode("latin-1")
        if got and hmac.compare_digest(got, API_TOKEN):
            return await self.app(scope, receive, send)
        client = (scope.get("client") or ("", 0))[0]
        host = hdrs.get(b"host", b"").decode("latin-1").lower()
        local_host = any(host == h or host.startswith(h + ":") for h in _LOCAL_HOSTS)
        if client in ("127.0.0.1", "::1") and local_host and not any(h in hdrs for h in _PROXY_HEADERS):
            return await self.app(scope, receive, send)
        print(f"[auth] 401 {scope.get('method')} {path} client={client}", flush=True)
        resp = JSONResponse({"detail": "인증 실패 — 앱 설정의 백엔드 토큰을 확인하라"}, status_code=401)
        return await resp(scope, receive, send)


# ★순서: 인증을 먼저 add 하고 CORS 를 나중에 add — 나중에 add 한 쪽이 바깥이라 401 에도 CORS 헤더가 붙는다.
app.add_middleware(_TokenAuth)
# CORS: 폰 네이티브 앱(OkHttp)은 CORS 를 쓰지 않는다. 브라우저에서 쓰는 곳은 맥 로컬 웹(구 www)뿐이라 로컬 출처만 허용한다.
app.add_middleware(CORSMiddleware,
                   allow_origins=["http://127.0.0.1:8766", "http://localhost:8766"],
                   allow_credentials=False,
                   allow_methods=["GET", "POST", "OPTIONS"],
                   allow_headers=["Content-Type", "X-Amiq-Token", "Accept", "Cache-Control"])
print(f"[auth] 토큰 인증 {'강제' if _auth_enforced() else '해제됨(비상 스위치)'}", flush=True)

# 헬퍼 [자료 보내기] 받는 곳(2026-12-30) — /hr/* 만. 공유 토큰 대신 지도 로그인 ID 토큰으로 본인 확인
#   (helper_records.py 머리말). CORS 는 /hr/* 에만 awms 페이지 출처를 허용하고 /api/* 는 그대로다.
import helper_records as _hr  # noqa: E402
app.include_router(_hr.router)
app.add_middleware(_hr.HrCors)


# ── 헬스체크: 지금 돌고 있는 코드가 디스크와 같은가 (부작용 없는 읽기 전용) ──
# stale=true 면 app.py를 고친 뒤 재구동을 안 한 것이다. `cst-input/restart.sh` 로 재구동해야 반영된다.
@app.get("/api/health")
def api_health():
    mt, sha = _src_info()
    return {
        "ok": True,
        "boot_ts": BOOT_TS.isoformat(),
        "app_py_mtime": mt.isoformat() if mt else "",
        "app_py_sha256_12": sha,
        "git_head": _git_head(),
        "stale": _is_stale(),
        "hint": ("app.py를 고치고 재구동을 안 했다 — cst-input/restart.sh"
                 if _is_stale() else "기동이 소스보다 최신 — 정상"),
    }


# 기동 로그 — 돌고 있는 코드를 한 줄로 못박는다(로그만 봐도 어느 버전인지 안다).
_BOOT_MT, _BOOT_SHA = _src_info()
print(f"[boot] {BOOT_TS:%Y-%m-%d %H:%M:%S} app.py sha={_BOOT_SHA} "
      f"mtime={_BOOT_MT:%Y-%m-%d %H:%M:%S} git={_git_head() or '?'}", flush=True)

_load_session()   # 재기동 시 디스크 세션 복원 (무USB 자립)
_load_config()    # 폰이 지정한 설정값(지사/동행/계정) 복원 — 기본값 리셋 방지(설정값으로 등록)
if SESSION.get("jsessionid"):
    pull_workgroup()   # 재기동 시 세션 있으면 awms 저장 작업조(WORKER2_SEQ) 즉시 반영 — 20118 노출 구간 제거
# 기동 시 정리는 1시간 지난 것만(2026-11-10). 예전엔 0(전부)이었는데, '모듈을 읽는 프로세스 = 유일한 백엔드'가
#   아니었다 — 포트를 이미 쥔 백엔드가 있는데 launchd KeepAlive 사본이 10초마다 떴다 죽으며(bind 실패) 그때마다
#   살아 있는 백엔드의 처리 중 OCR(cstocr_)·전송(cstsave_) 폴더를 지웠다. OCR 배치가 통째로·중간부터 빈 결과,
#   saveAct 사진 FileNotFoundError 의 원인. 처리 중 폴더는 1시간이 안 되므로 나이로 거르면 누가 읽어도 안전하다.
_cleanup_old_temp()
# (전송 아카이브 30일 정리 = _archive_cleanup(), 함수 정의 직후에서 기동 1회 호출)


@app.get("/api/session")
def api_session():
    return {"hasSession": bool(SESSION["jsessionid"]), "alive": session_alive(),
            "account": SESSION["rememberedId"], "ts": SESSION["ts"]}


@app.post("/api/session/pull")
def api_session_pull():
    try:
        pull_session()
        # worker1: 라이브 전 273584 확인용 (rememberedId가 작업자SEQ와 다르면 여기서 드러남)
        return {"ok": True, "alive": session_alive(), "account": SESSION["rememberedId"],
                "worker1": CONFIG["WORKER1_SEQ"], "worker2": CONFIG["WORKER2_SEQ"]}
    except Exception as e:
        raise HTTPException(500, str(e))


@app.post("/api/session/push")
def api_session_push(body: dict = Body(...)):
    """무USB 원격 세션 전송: 폰 헬퍼(SessionBridge)가 CookieManager로 읽은 awms 쿠키를 POST.
    body = {secret, cookie:'JSESSIONID=..; rememberedId=..; XSRF-TOKEN=..', ua}.
    httpOnly JSESSIONID도 네이티브 CookieManager는 읽음 → adb 없이 세션 확보."""
    if body.get("secret") != PUSH_SECRET:
        raise HTTPException(403, "시크릿 불일치")
    c = _parse_cookie_header(body.get("cookie", ""))
    js = c.get("JSESSIONID")
    rid = c.get("rememberedId")
    xsrf = c.get("XSRF-TOKEN")
    if not js:
        raise HTTPException(400, "JSESSIONID 없음 — 폰 awms 로그인 확인")
    SESSION.update(jsessionid=js, rememberedId=rid, xsrf=xsrf,
                   ua=body.get("ua") or SESSION.get("ua") or "", ts=int(time.time()))
    if rid and str(rid).isdigit():
        CONFIG["WORKER1_SEQ"] = rid
    _save_session()
    pull_workgroup()   # 폰이 세션 push할 때마다 awms 저장 작업조(WORKER2_SEQ) 반영
    shipped_refresh_bg(True, "세션 push")   # 내 출고 모뎀 목록 — 백그라운드라 응답을 붙잡지 않는다
    return {"ok": True, "alive": session_alive(), "account": rid,
            "worker1": CONFIG["WORKER1_SEQ"], "worker2": CONFIG["WORKER2_SEQ"]}


def _public_config():
    # Never hand the awms account back out — the backend is reachable through a public tunnel
    # and the tunnel URL is readable from Firebase (2026-10-19 audit: CRED_PW leaked here).
    # The phone only ever writes CRED_*; it does not read them back.
    return {k: v for k, v in CONFIG.items() if not k.startswith("CRED_")}


@app.get("/api/config")
def api_config():
    out = _public_config()
    out["WORKER1_NM"] = _worker_name(CONFIG.get("WORKER1_SEQ", ""))
    out["WORKER2_NM"] = _worker_name(CONFIG.get("WORKER2_SEQ", ""))
    out["WORKER3_NM"] = _worker_name(CONFIG.get("WORKER3_SEQ", ""))
    out["BUSI_NM"] = _busi_name(CONFIG.get("BUSI_NUM", ""))
    return out


# ★지사·동행·공사 덮어쓰기 차단 (2026-10-07 사고 — 26건이 서울본부직할·동행으로 등록, 7/22 24건 재발)
#   원인: 폰 설정화면은 **어느 버튼을 눌러도**(계정 저장 포함) 폰에 저장된 지사·동행을 통째로 다시 보낸다.
#     백엔드만 3600/N 으로 고쳐 두면 폰엔 옛 값(7793/Y)이 남아 있다가 다음 전송 때 되살아났다.
#     옛 웹 설정(cst-input/www/settings.js)도 페이지를 여는 것만으로 기본값을 밀어 넣는다.
#   규칙: 아래 GUARDED 키는 요청이 `_explicit` 목록에 **그 키를 직접 적었을 때만** 바꾼다
#     (= 작업자가 설정화면에서 그 칸을 눌러 바꾼 요청). 계정(CRED_*)은 그대로 받는다.
#     막힌 변경은 무시하고 로그를 남긴다 — 응답의 CONFIG 로 폰이 실제 값을 다시 맞춘다.
#   ★변경·차단은 전부 config_changes.jsonl 에 전/후 값·시각·출처로 남긴다(사고 추적용).
CONFIG_GUARDED = ("DEPT2", "WITH_YN", "WORKER2_SEQ", "BUSI_NUM")
CONFIG_LOG = Path(__file__).resolve().parent / "config_changes.jsonl"


def _config_log(rec: dict):
    rec = {"ts": datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S"), **rec}
    print(f"[config] {json.dumps(rec, ensure_ascii=False)}", flush=True)
    try:
        with open(CONFIG_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


@app.post("/api/config")
def api_config_set(request: Request, body: dict = Body(...)):
    explicit = body.get("_explicit") or []
    if isinstance(explicit, str):
        explicit = [explicit]
    src = request.client.host if request.client else "?"
    changed, blocked = {}, {}
    for k, v in body.items():
        if k not in CONFIG or CONFIG.get(k) == v:
            continue
        if k in CONFIG_GUARDED and k not in explicit:
            blocked[k] = [CONFIG.get(k), v]
            continue
        if k in ("CRED_PW",):
            changed[k] = ["***", "***"]
        else:
            changed[k] = [CONFIG.get(k), v]
        CONFIG[k] = v
    if changed:
        _save_config()   # 폰 설정값(지사 등) persist — 재기동해도 유지
    if changed or blocked:
        _config_log({"src": src, "explicit": explicit, "changed": changed, "blocked": blocked})
    out = _public_config()
    out["_blocked"] = sorted(blocked)
    return out


# ── 이름 해석 (설정탭 표시용, 영준님 지시 2026-07-27) ──
# WORKER*_SEQ/BUSI_NUM은 코드뿐이라 화면엔 이름이 필요. 실측(getUserList DEPT1=3970&FLAG=M10,
# BLON_CL_CD=='20'만 KDN 실직원, 나머지는 mdp계정/외주코드)으로 확인된 매핑 — 하드코딩 아님, 매 조회 API 실호출.
# getUserList가 13000+건이라 무겁다 → 캐시(1시간). awms 세션 없으면 조용히 빈 매핑(코드만 표시로 폴백).
_dir_cache = {"map": {}, "ts": 0.0}
_busi_cache = {"map": {}, "ts": 0.0}


def _worker_directory() -> dict:
    now = time.time()
    if _dir_cache["map"] and now - _dir_cache["ts"] < 3600:
        return _dir_cache["map"]
    try:
        r = requests.get(f"{AWMS}/getUserList?DEPT1=3970&FLAG=M10", headers=_headers(), timeout=20)
        body = r.json() if "json" in r.headers.get("content-type", "") else None
        arr = body if isinstance(body, list) else ((body or {}).get("data") or (body or {}).get("list") or [])
        m = {}
        for o in arr:
            if o.get("DEPT1") == "3970" and o.get("BLON_CL_CD") == "20":
                seq = str(o.get("USER_ID", "")).strip()
                nm = str(o.get("USER_NM", "")).strip()
                if seq and nm and seq not in m:
                    m[seq] = nm
        if m:
            _dir_cache["map"] = m
            _dir_cache["ts"] = now
    except Exception:
        pass
    return _dir_cache["map"]


def _worker_name(seq) -> str:
    return _worker_directory().get(str(seq or "").strip(), "")


def _busi_directory() -> dict:
    now = time.time()
    if _busi_cache["map"] and now - _busi_cache["ts"] < 3600:
        return _busi_cache["map"]
    try:
        r = requests.get(f"{AWMS}/getBusiList?DEPT1={CONFIG['DEPT1']}", headers=_headers(), timeout=15)
        body = r.json() if "json" in r.headers.get("content-type", "") else None
        arr = body if isinstance(body, list) else ((body or {}).get("data") or (body or {}).get("list") or [])
        m = {str(o.get("CONS_NO", "")).strip(): str(o.get("CONS_NM", "")).strip() for o in arr if o.get("CONS_NO")}
        if m:
            _busi_cache["map"] = m
            _busi_cache["ts"] = now
    except Exception:
        pass
    return _busi_cache["map"]


def _busi_name(busi_num) -> str:
    return _busi_directory().get(str(busi_num or "").strip(), "")


# ── 진단: getUserWorkGroup/getBusiList 원시응답 그대로 (공사명 필드 실측용, 영준님 지시 2026-07-27) ──
# 폰 없이 맥 세션(pull/push)만으로 확정 가능. 자동매핑 없음 — 필드 확정 전 추측 금지.
@app.get("/api/diag/workgroup")
def api_diag_workgroup():
    out = {}
    try:
        r = requests.get(f"{AWMS}/getUserWorkGroup?DEPT1={CONFIG['DEPT1']}", headers=_headers(), timeout=15)
        out["getUserWorkGroup_status"] = r.status_code
        out["getUserWorkGroup_raw"] = r.json() if "json" in r.headers.get("content-type", "") else r.text[:1000]
    except Exception as e:
        out["getUserWorkGroup_error"] = str(e)
    try:
        r = requests.get(f"{AWMS}/getBusiList?DEPT1={CONFIG['DEPT1']}", headers=_headers(), timeout=15)
        out["getBusiList_status"] = r.status_code
        out["getBusiList_raw"] = r.json() if "json" in r.headers.get("content-type", "") else r.text[:1000]
    except Exception as e:
        out["getBusiList_error"] = str(e)
    return out


# ── 변대주번호 자동조회 (아미큐 자동채움, 영준님 2026-07-02) ──────────
# 계기번호==ami-work 지도 데이터(실효·25 미청구·25 불가·미조치) 계기번호 -> 변대주(0000A000).
# ★동행 모드의 종로 workStatus·종로 site-data 조회는 폐지했다(2026-10-19, 종로맵 은퇴).
#   예전 경로(ROOT.parent/jongno-combined)는 존재하지 않아 늘 빈값이었고, 3분마다 종로 workStatus
#   를 내려받기만 했다. 동행(WITH_YN=Y) 여부는 saveAct 의 MTR_WITH_YN 에만 쓰이고 변대주 조회와 무관하다.
_AMIWORK_SD = ROOT / "data" / "site-data.json"
_bdju_cache = {"asd": None, "asd_mtime": None,
               "m25": None, "m25_mtime": None, "b25": None, "b25_mtime": None}


def _load_sd(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []


def _sd_cached(key: str, path):
    """site-data 캐시 — 파일이 바뀌면 다시 읽는다(mtime 비교).

    ★2026-08-19 사고: 예전엔 최초 1회만 읽고 영구 보관했다. 8/11 기동 이후 site-data 를
      고쳐도 백엔드는 옛 내용을 계속 들고 있었고, 계기 08550162098 의 변대주가 옛 값
      38554464(LTE 회선번호)로 나갔다(맞는 값은 9625E421, 전산화번호·K-DCU 개소).
      재구동 전에는 스스로 회복할 방법이 없었다.

    ★TTL 이 아니라 mtime 을 쓰는 이유: site-data 는 8MB 다. 시간이 지났다고 다시 파싱하면
      바뀐 게 없어도 매번 비용을 낸다. mtime 은 stat 한 번(마이크로초)이고, 파일이 바뀔
      때만 재파싱한다. 종로 workStatus 는 원격 URL 이라 mtime 이 없어 기존 3분 TTL 유지.
    """
    # 지도 파일 + 같은 리스트 아카이브(2026-11-07). 지도 파일 행이 앞이라 첫 매칭은 지도분이 이긴다.
    files = list_files(Path(path))
    try:
        mtime = tuple((str(f), os.path.getmtime(f)) for f in files)
    except OSError:
        mtime = None
    if _bdju_cache[key] is None or _bdju_cache[key + "_mtime"] != mtime:
        _rows = []
        for f in files:
            _rows += _load_sd(f)
        _bdju_cache[key] = _rows
        _bdju_cache[key + "_mtime"] = mtime
        print(f"[bdju] {key} 재적재: {len(_bdju_cache[key])}건 (파일 {len(files)}개)", flush=True)
    return _bdju_cache[key]


# ★일반 소스 순서 = [미보강 세 리스트, 2026-12-18 맨 앞] -> 실효(site-data) -> 25 미청구 -> 25 불가 -> 미조치(아래 _michochi_bdju_map). 첫 매칭(값이 나온 행)을 쓴다.
#   영준님 2026-10-13: "25 미청구나 25불가, 지도에 있는 것들의 변대주를 아미큐에서 받아오기로 했는데
#   그게 안 되고 있어" — 예전엔 실효만 봐서 미청구·불가 계기는 늘 빈값이었다.
#   ★값 = 아미맵 상세 상단 변대주 줄의 [복사] 버튼 값과 **똑같이**(영준님 정정 2026-10-13).
#     js/detail.js poleMeterForDisplay -> poleDisplay(copyVal) 를 그대로 옮긴 것이다.
#     'DCUID 앞 8자리' 로 줄이지 마라 — 대장 미매칭이면 DCUID 를 버리고, 전산화번호가 있으면 그것을 쓴다.
#     JS 를 고치면 여기도 같이 고친다(대조: node 로 detail.js 함수를 돌려 전 건 비교, 2026-10-13 불일치 0).
#   ★실효에 있으면 실효가 이긴다. 실효·미청구 공통 45 중 4건이 값이 다르다(05195610788·05195612651·
#     92190336615·94199082140) — 순서는 PM 지시대로 실효 우선.
#   ★합동(hapdong-data.json)은 넣지 않는다 — 지도분 875 전부 DCUID 빈값(원본에 변대주가 없다).
#   ★한 소스에서 계기는 찾았는데 값이 비었으면 다음 소스로 넘어간다(빈값으로 끝내지 않는다).
_BDJU_ILBAN_SOURCES = (("asd", _AMIWORK_SD), ("m25", MICHUNGGU_FILE), ("b25", MICHUNGGU_BULGA_FILE))
_LEDGER_KEYS = ("DCU차수", "DCU통신방식", "회선상태", "철거판정")


def _js_truthy(v) -> bool:
    """JS 의 참거짓 — '' · 0 · None · False 는 거짓."""
    return v not in (None, "", 0, False)


def _js_str(v) -> str:
    return "" if v is None else (str(v).lower() if isinstance(v, bool) else str(v))


def _pole_no_of(m: dict) -> str:
    """detail.js poleNoOf — (변대주전산화 || 변대주번호) || ''"""
    for k in ("변대주전산화", "변대주번호"):
        if _js_truthy(m.get(k)):
            return _js_str(m.get(k))
    return ""


def _pole_meter_for_display(m: dict) -> dict:
    """detail.js poleMeterForDisplay — 대장출처 리스트는 대장 미매칭이면 DCUID 를 비운다."""
    if not _js_truthy(m.get("대장출처")):
        return m
    if not any(_js_truthy(m.get(k)) for k in _LEDGER_KEYS):
        return {**m, "DCUID": ""}
    i = _js_str(m.get("DCUID") or "").strip()
    pn = _pole_no_of(m)
    if len(i) == 10 and pn and pn.upper() != i[:8]:
        return {**m, "변대주전산화": i[:8], "변대주번호": i[:8]}
    return m


def _pole_copy_val(m: dict) -> str:
    """detail.js poleDisplay 의 copyVal — 전산화번호 / (영문 섞인 DCUID) 끝 2 제외 / (숫자만) 전체."""
    pn = _pole_no_of(m)
    dcu = _js_str(m.get("DCUID")) if _js_truthy(m.get("DCUID")) else ""
    if pn:
        return pn
    if re.search(r"[A-Za-z]", dcu):
        return dcu[:-2]
    return dcu


def bdju_copy_val(m: dict) -> str:
    """아미맵 상단 변대주 줄 [복사] 값 = poleDisplay(poleMeterForDisplay(m)).copyVal"""
    return _pole_copy_val(_pole_meter_for_display(m))


# ★미조치(2026-11-09, 영준님 "아미큐 변대주 따라오는 것도 반영돼? 미조치") = 일반 소스 맨 뒤.
#   지사별 파일(data/michochi/*.json · data/michochi-lte/*.json, 지도 레지스트리 fileByJisa) + 두 리스트 완료 아카이브.
#   ★14만 행 · 70MB 라 행을 들고 있지 않는다 — 파일이 바뀌면 계기 -> 복사값 dict 만 만들어 둔다(빈값은 안 넣음).
#     값 규칙은 위 bdju_copy_val 그대로(변대주 영역 = dcu_master 묶음, 대장미등재면 빈값).
#   ★2026-11-10 미조치를 미조치 / 미조치(lte) 로 나눴다 — DCU 통신방식 HPGP 계기도 lte 쪽이라 변대주 값이 있다.
#     읽을 파일은 레지스트리(scripts/datasets.py)에서 — 미조치·미조치(lte) 두 리스트의 fileByJisa + archivesGlob.
#     ★2026-11-12 상태키를 나눠(미조치lte) 상태키 카테고리로 고르면 lte 가 빠진다 — 리스트 이름으로 고른다.
#     레지스트리를 못 읽으면 아래 고정 목록(나눈 뒤 두 리스트)으로.
_MICHOCHI_GLOBS_FALLBACK = ("mibogang/*.json", "mibogang-done.json", "mibogang-bulga.json",
                            "michochi/*.json", "michochi-completed-archive-*.json",
                            "michochi-lte/*.json", "michochi-lte-completed-archive-*.json")


# ★2026-12-15 미보강 — 미조치·25리스트에서 옮긴 계기의 행(변대주 칸 그대로 물려받음)도 읽는다(옮겨도 자동조회 그대로).
# ★2026-12-18 미보강(완료)·미보강(불가)도(PM 발주). 미보강 세 리스트는 변대주·변대주번호·DCUID 가 주과장 v1 기준이라
#   미조치 원장보다 최신 — 이 튜플 순서대로 파일을 읽고 첫 값이 이기므로 미보강 셋을 앞에 둔다.
#   일반 소스(실효 -> 25미청구 -> 25불가)가 그 앞인 것은 그대로다.
_MICHOCHI_CATEGORIES = ("미보강", "미보강완료", "미보강불가", "미조치", "미조치lte")
# DCU 칸에 들어온 LTE 모뎀 번호(숫자 10 · 4764/47S3/G1S3 + 7)는 DCU 가 아니다 — scripts/validate_bdju.py LTE_IN_DCU 와 같은 꼴.
#   빌더(strip_lte_dcu)가 이미 빼지만 옛 판·다른 리스트 행이 섞여도 변대주로 내보내지 않게 여기서도 막는다.
_LTE_IN_DCU = re.compile(r"^([0-9]{10}|(4764|47S3|G1S3)[0-9]{7})$")


def _strip_lte_dcu(m: dict) -> dict:
    if _LTE_IN_DCU.match(str(m.get("DCUID") or "").strip().upper()):
        return {**m, "DCUID": ""}
    return m


def _michochi_globs():
    try:
        import importlib.util as _iu
        import sys as _sys
        _sd = str(ROOT / "scripts")
        if _sd not in _sys.path:
            _sys.path.append(_sd)
        _spec = _iu.spec_from_file_location("ami_registry", str(ROOT / "scripts" / "datasets.py"))
        _m = _iu.module_from_spec(_spec)
        _spec.loader.exec_module(_m)
        out = []
        for cat in _MICHOCHI_CATEGORIES:                  # 우선순위 = _MICHOCHI_CATEGORIES 순서(레지스트리 순서 아님)
            for d in _m.DATASETS:
                if d.get("category") != cat:
                    continue
                for k in ("fileByJisa", "file", "archivesGlob"):
                    if d.get(k):
                        out.append(d[k][len("data/"):] if d[k].startswith("data/") else d[k])
        return tuple(out) or _MICHOCHI_GLOBS_FALLBACK
    except Exception as e:  # noqa: BLE001
        print(f"[bdju] 레지스트리 못 읽음 — 고정 목록 사용: {e}", flush=True)
        return _MICHOCHI_GLOBS_FALLBACK


_MICHOCHI_GLOBS = _michochi_globs()
_bdju_mc = {"mtime": None, "map": {}, "mbg": {}}


def _is_mibogang_file(f: Path) -> bool:
    return f.name.startswith("mibogang") or f.parent.name == "mibogang"


def _michochi_bdju_map() -> dict:
    files = [Path(x) for g in _MICHOCHI_GLOBS for x in sorted(glob.glob(str(ROOT / "data" / g)))]
    try:
        mtime = tuple((str(f), os.path.getmtime(f)) for f in files)
    except OSError:
        mtime = None
    if _bdju_mc["mtime"] != mtime or (mtime is None and not _bdju_mc["map"]):
        d, mbg = {}, {}
        n = 0
        for f in files:
            is_mbg = _is_mibogang_file(f)
            for m in _load_sd(f):
                n += 1
                k = norm_meter(m.get("계기번호"))
                if not k:
                    continue
                v = bdju_copy_val(_strip_lte_dcu(m))
                if is_mbg and k not in mbg:
                    # 미보강 세 리스트 = 주과장 v1 기준(최신). 값이 있으면 그 값, 값이 없고 LTE 흔적(LTE장치·LTE모뎀)만 있으면
                    #   DCU 없는 LTE 개소라 빈값으로 끝낸다(옛 리스트·아카이브의 옛 주소 변대주로 넘어가지 않게).
                    if v:
                        mbg[k] = v
                    elif _js_truthy(m.get("LTE장치")) or _js_truthy(m.get("LTE모뎀")):
                        mbg[k] = ""
                if k not in d and v:          # 지도 파일이 먼저 — 첫 행이 이긴다
                    d[k] = v
        _bdju_mc["map"] = d
        _bdju_mc["mbg"] = mbg
        _bdju_mc["mtime"] = mtime
        print(f"[bdju] michochi·미보강 재적재: {n}건 중 값 있는 계기 {len(d)} · 미보강 판정 {len(mbg)} "
              f"(그중 LTE 빈값 {sum(1 for v in mbg.values() if not v)}) (파일 {len(files)}개)", flush=True)
    return _bdju_mc["map"]


def _mibogang_bdju(want: str):
    """미보강 세 리스트의 판정 — 없으면 None, 있으면 값(LTE 개소면 '')."""
    _michochi_bdju_map()
    return _bdju_mc.get("mbg", {}).get(want)


def _bdju_ilban(mid: str) -> str:
    want = norm_meter(mid)
    # ★2026-12-18 미보강 세 리스트에 든 계기는 미보강 값이 먼저다(PM 발주 — 미보강이 최신이면 미보강).
    #   옮겨 달린 계기는 25미청구 완료 아카이브 등에 옛 주소 행(옛 변대주)이 남아 있다(실측 A0550032195: 아카이브 '영동간 35L4'
    #   ↔ v1 '홍익지 59R1' LTE). 미보강 판정이 없을 때만 아래 원래 순서(실효 -> 25미청구 -> 25불가 -> 미조치).
    mb = _mibogang_bdju(want)
    if mb is not None:
        return mb
    for key, path in _BDJU_ILBAN_SOURCES:
        for m in _sd_cached(key, path):
            if str(m.get("계기번호")) == mid or norm_meter(m.get("계기번호")) == want:
                v = bdju_copy_val(m)
                if v:
                    return v
    return _michochi_bdju_map().get(want, "")


@app.get("/api/bdju")
def api_bdju(meters: str = ""):
    """변대주번호(0000A000) 자동조회. meters=쉼표구분(마스터,슬레이브…), 마스터 우선 첫 매칭 반환."""
    mids = [x.strip() for x in meters.split(",") if x.strip()]
    donghang = str(CONFIG.get("WITH_YN", "")).strip() == "Y"
    for mid in mids:
        if len(mid) < 10:
            continue
        b = _bdju_ilban(mid)
        if b:
            return {"bdju": b, "meter": mid, "donghang": donghang}
    return {"bdju": "", "donghang": donghang}


OCR_SWIFT = ROOT / "research" / "ocr_poc" / "visionocr_batch.swift"


# ── 계기번호 추출 = E5 처방 적용 (ocr-meter 실측 2026-07-14) ──
# 상단18%(LCD·MAC) 제외 + Amigo/하이픈/11자리 후보 + over-read 폴백(타입코드 유효 11자 윈도우)
# + 선택: Amigo 우선 → 하이픈 후보 우선 → 라인내 11자리, max(conf, y중앙근접).
# E5 변경 4가지:
#   1. 타입코드 필터 강제: 모든 11자리 후보에 digits[2:4] in _METER_TYPE_CODES 검증
#   2. 공백·하이픈 낀 11자리 정규화: 라인 digits가 정확히 11자리+타입유효면 채택
#   3. 하이픈 끝 4자리 요구 완화: -(\d{4}) 제거 → (\d{6,7}) 로 (부가번호 잘려도 통과)
#   4. 인접 1줄 결합 하이픈 앵커: y차≤0.05인 바로 아랫줄과 결합해서도 하이픈 탐색
# 유지: 상단18%컷·Amigo 패턴 A\d{10}·over-read 폴백. E6(2줄+ digits 윈도우) 금지.
_METER_11 = re.compile(r'\b(\d{11})\b')
# ★접두 문자를 특정하지 않는다 (2026-08-26, 영준님 지적 "LA 접두를 못 읽는다").
#   예전엔 'A + 숫자 10자리'(_AMIGO_PAT) 만 따로 잡아서, 'LA530122916' 처럼 접두가 두 글자면
#   Amigo 경로에서 빠지고 숫자 11자리 경로에서도 자릿수가 모자라 통째로 못 읽었다.
#   계기타입은 **3~4번째 자리**로 판정하므로 앞에 무엇이 붙든 상관없다. 그래서 접두 목록을
#   늘리는 대신 '영숫자 11자리' 를 후보로 잡고, 아래 타입코드 필터로 걸러 낸다.
#   ★넓혀도 오검출이 늘지 않는 이유 = 모든 후보에 digits[2:4] in _METER_TYPE_CODES 를
#     강제하기 때문이다(E5 처방 1). 'REPLACEMENT' 같은 영문 11자는 [2:4]='PL' 이라 걸러진다.
_ALNUM_11 = re.compile(r'\b([0-9A-Z]{11})\b', re.IGNORECASE)
# E5 처방 3: 끝 4자리(-\d{4}) 삭제 → (\d{6,7}) 로 완화. 부가번호(-1607 등) 없어도 통과.
_METER_HYPHEN = re.compile(r'(\d{2})\s*[-]\s*(\d{2})\s*[-]\s*(\d{6,7})')
_AMIGO_HYPHEN = re.compile(r'A0\s*[-]\s*55\s*[-]\s*(\d{7,8})', re.IGNORECASE)
_METER_TYPE_CODES = set(_TYPE_MAP)   # = cst_rules 타입코드표(17·19·25·26·27·45·46·47·52·53·54·55)


def _hyphen_search(text: str):
    """하이픈 패턴 탐색 → 11자리 계기번호 목록 반환. 없으면 []."""
    results = []
    for m in _METER_HYPHEN.finditer(text):
        merged = m.group(1) + m.group(2) + m.group(3)
        mid = merged[:11]
        if len(mid) == 11 and mid[2:4] in _METER_TYPE_CODES:
            results.append(mid)
    return results


def _extract_meter_no(lines):
    """[(y,conf,text)] → 계기번호. E5 처방 적용(ocr-meter 실측 2026-07-14).

    채택 우선순위: Amigo → 하이픈 후보 → 라인내 11자리(타입코드 유효), max(conf, y중앙근접).
    """
    lines = [(y, c, t) for y, c, t in lines if y > 0.18]   # 상단 18%(LCD표시·MAC) 제외
    cand_hyphen, cand11, candA = [], [], []

    for idx, (y, conf, text) in enumerate(lines):
        # 문자 접두 계기 (A0530163039 · LA530122916 …) — 접두 종류를 세지 않는다.
        #   영숫자 11자리 중 **문자가 섞인 것**을 여기로 보낸다(순수 숫자는 아래 cand11).
        #   타입코드 필터를 통과한 것만 담으므로 잡문자열은 걸러진다.
        for m in _ALNUM_11.finditer(text):
            w = m.group(1).upper()
            if not w.isdigit() and w[2:4] in _METER_TYPE_CODES and _METER_LAW_RE.match(w):   # 법칙: 3번째 이후 영문은 오독
                candA.append((y, conf, w))
        for m in _AMIGO_HYPHEN.finditer(text):
            amigo = 'A055' + re.sub(r'[^0-9]', '', m.group(1))
            if len(amigo) == 11:
                candA.append((y, conf, amigo.upper()))

        # E5 처방 4: 인접 1줄(y차≤0.05) 결합 하이픈 탐색
        # 현재 라인 단독 + 현재+다음줄 결합 둘 다 탐색
        texts_to_search = [text]
        if idx + 1 < len(lines):
            ny, nc, nt = lines[idx + 1]
            if abs(ny - y) <= 0.05:
                texts_to_search.append(text + " " + nt)
        for t2 in texts_to_search:
            for mid in _hyphen_search(t2):
                cand_hyphen.append((y, conf, mid))

        # E5 처방 1+2: 라인내 11자리 — 타입코드 필터 강제
        # 처방 2: 공백·하이픈 제거 후 정확히 11자리이면 채택
        digits_only = re.sub(r'[\s\-]', '', text).upper()
        if re.match(r'^[0-9A-Z]{11}$', digits_only) and digits_only[2:4] in _METER_TYPE_CODES:
            # 문자가 섞였으면 위와 같은 이유로 문자접두 후보 쪽에 넣는다(우선순위 유지).
            if digits_only.isdigit():
                cand11.append((y, conf, digits_only))
            elif _METER_LAW_RE.match(digits_only):
                candA.append((y, conf, digits_only))
        else:
            # 처방 1: \b\d{11}\b 매치 후 타입코드 유효한 것만
            for m in _METER_11.finditer(text):
                w = m.group(1)
                if w[2:4] in _METER_TYPE_CODES:
                    cand11.append((y, conf, w))

    # 하이픈 후보가 이미 있으면 라인내 11자리와 분리해 우선 처리
    # (처방: 하이픈 후보 우선 → 없으면 라인내 11자리)
    effective11 = cand_hyphen if cand_hyphen else cand11

    # over-read 폴백: 깨끗한 11자 후보 없으면 긴 숫자열(12+)에서 타입코드 유효 11자 윈도우 수집
    if not effective11 and not candA:
        for y, conf, text in lines:
            for run in re.findall(r'\d{12,}', re.sub(r'[^0-9]', '', text)):
                for i in range(len(run) - 10):
                    w = run[i:i + 11]
                    if w[2:4] in _METER_TYPE_CODES:
                        effective11.append((y, conf, w))

    if candA:
        return max(candA, key=lambda x: x[1])[2]
    if effective11:
        # 신뢰도 우선, 동점이면 y중앙 근접 (명판=중앙, 스펙문구보다 우선)
        return max(effective11, key=lambda x: (x[1], -abs(x[0] - 0.5)))[2]
    return ''


# ── OCR 실패 표본 수집 헬퍼 (계약 스키마=ocr-meter 정본, 여기는 쓰기 구현만) ──
def _pixel_sha256(img_bytes: bytes) -> str:
    """JPEG 디코드 픽셀의 sha256 — EXIF 등 메타데이터 차이에 무관(실측 확인: stampExifTime은
    APP1 세그먼트만 덮어쓰고 픽셀은 불변). saveAct 시점 매칭 키로 그대로 재사용 가능."""
    try:
        with Image.open(io.BytesIO(img_bytes)) as im:
            im = im.convert("RGB")
            return hashlib.sha256(im.tobytes()).hexdigest(), im.size
    except Exception:
        return "", None


def _ocr_near_miss(lines):
    """표본메타 ocr_extracted 전용 — 타입코드 불일치 등으로 _extract_meter_no가 기각했을 11자리
    후보(타입코드 무관, 최고 신뢰도 1개). _extract_meter_no의 실제 판정에는 전혀 관여하지 않는
    진단용 부가정보일 뿐 — "완전실패"와 "후보는 있었지만 기각"을 표본에서 구분하기 위함."""
    best = None
    for y, conf, text in lines:
        digits_only = re.sub(r'[\s\-]', '', text)
        for m in re.finditer(r'\d{11}', digits_only):
            if best is None or conf > best[0]:
                best = (conf, m.group(0))
    return best[1] if best else ""


def _ocr_sample_save_pending(photo_bytes: bytes, lines, photo_slot: str):
    """OCR 실패(계기번호 미추출) 표본을 pending/에 저장. 전부 예외격리 — 실패해도 /api/ocr
    응답에 영향 0. 내부 해시색인(.hash_index.json)은 ocr-meter 스키마 밖(우리 쪽 매칭 최적화용)."""
    try:
        h, size = _pixel_sha256(photo_bytes)
        if not h:
            return
        AMIQ_OCR_PENDING.mkdir(parents=True, exist_ok=True)
        now = datetime.now(KST)
        base = f"{now.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        (AMIQ_OCR_PENDING / f"{base}.jpg").write_bytes(photo_bytes)
        meta = {
            "schema_version": 1,
            "source": "amiqueue",
            "sample_id": base,
            "captured_at_kst": now.isoformat(),
            "ocr_logic_version": _OCR_LOGIC_VER,
            "photo_slot": photo_slot,
            "worker_id": None,
            "ocr_engine": "apple_vision",
            "ocr_raw_lines": [[y, c, t] for y, c, t in lines],
            "ocr_extracted": _ocr_near_miss(lines),
            "resolution": list(size) if size else None,
            "crop_state": "raw",
            "label": {
                "status": "pending", "meter_no": None, "match_method": None,
                "match_confidence": None, "matched_at_kst": None, "matched_from": None,
            },
        }
        (AMIQ_OCR_PENDING / f"{base}.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        idx_path = AMIQ_OCR_PENDING / ".hash_index.json"
        idx = {}
        try: idx = json.loads(idx_path.read_text(encoding="utf-8"))
        except Exception: pass
        idx.setdefault(h, []).append(base)
        idx_path.write_text(json.dumps(idx), encoding="utf-8")
    except Exception:
        pass


def _ocr_sample_try_match(photo_bytes: bytes, meter_no: str):
    """saveAct 제출 시점 — 같은 사진(픽셀해시)이 pending에 있으면 작업자 확정값을 정답으로
    붙여 labeled/로 이동. 매칭 실패/충돌/타입코드 불통과는 대기풀에서 정리(학습승격 안 함).
    전부 예외격리 — 실패해도 saveAct 등록에 영향 0."""
    try:
        if not meter_no:
            return
        h, _ = _pixel_sha256(photo_bytes)
        if not h:
            return
        idx_path = AMIQ_OCR_PENDING / ".hash_index.json"
        if not idx_path.exists():
            return
        idx = json.loads(idx_path.read_text(encoding="utf-8"))
        sample_ids = idx.get(h, [])
        if not sample_ids:
            return

        def _discard(sid):
            for ext in (".json", ".jpg"):
                try: (AMIQ_OCR_PENDING / f"{sid}{ext}").unlink()
                except Exception: pass

        del idx[h]
        idx_path.write_text(json.dumps(idx), encoding="utf-8")

        if len(sample_ids) > 1:   # 픽셀해시 동일 표본 2건 이상 — conflict, 학습 제외
            for sid in sample_ids: _discard(sid)
            return
        sid = sample_ids[0]
        jf = AMIQ_OCR_PENDING / f"{sid}.json"
        img_p = AMIQ_OCR_PENDING / f"{sid}.jpg"
        if not jf.exists() or not img_p.exists():
            return
        type_code = meter_no[2:4] if len(meter_no) >= 4 else ""
        if type_code not in _METER_TYPE_CODES:   # 타입코드 검증 게이트 — 실질 방어선(작업자 오입력 필터)
            _discard(sid)
            return
        meta = json.loads(jf.read_text(encoding="utf-8"))
        meta["label"] = {
            "status": "matched", "meter_no": meter_no,
            "match_method": "pixel_sha256", "match_confidence": 1.0,
            "matched_at_kst": datetime.now(KST).isoformat(),
            "matched_from": f"saveAct:{meter_no}",
        }
        AMIQ_OCR_LABELED.mkdir(parents=True, exist_ok=True)
        (AMIQ_OCR_LABELED / f"{sid}.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        img_p.rename(AMIQ_OCR_LABELED / f"{sid}.jpg")
        jf.unlink()
    except Exception:
        pass


def _ocr_sample_cleanup_pending():
    """pending 14일 미매칭 자동삭제(ocr-meter 정책). 기동 시 안전망 — _cleanup_old_temp와 동일 패턴."""
    try:
        if not AMIQ_OCR_PENDING.exists():
            return
        now = time.time()
        stale = set()
        for jf in AMIQ_OCR_PENDING.glob("*.json"):
            if jf.name == ".hash_index.json":
                continue
            try:
                if now - jf.stat().st_mtime > AMIQ_OCR_PENDING_TTL_SEC:
                    stale.add(jf.stem)
                    jf.unlink()
                    (AMIQ_OCR_PENDING / f"{jf.stem}.jpg").unlink(missing_ok=True)
            except Exception:
                pass
        if stale:
            idx_path = AMIQ_OCR_PENDING / ".hash_index.json"
            try:
                idx = json.loads(idx_path.read_text(encoding="utf-8"))
                idx = {h: [s for s in sids if s not in stale] for h, sids in idx.items()}
                idx = {h: sids for h, sids in idx.items() if sids}
                idx_path.write_text(json.dumps(idx), encoding="utf-8")
            except Exception:
                pass
    except Exception:
        pass


_ocr_sample_cleanup_pending()   # 기동 시 pending 14일 만료분 정리(무한적재 방지 안전망)


_OCR_SWIFT_NOISE = re.compile(r"^(총 \d+장 처리 시작|\[\d+/\d+\] |완료$)")


def _ocr_swift_run(path_list, tmpd, tag):
    """visionocr_batch.swift 한 번 → (blocks, errs, returncode, stderr 첫 줄).
    blocks = {경로: [(y, conf, text)]} — 블록 헤더를 찍은 사진만 키가 있다(중간에 죽으면 뒤는 없음).
    errs   = {경로: 'ERR_...' 줄} — swift 가 그 사진에 ERR_LOAD/ERR_CGIMAGE/ERR_VISION/ERR_PERFORM 을 찍은 것.
    시간 초과는 예외 대신 rc='timeout' 으로 돌려 받은 데까지 쓴다. swift 실행 자체가 안 되면 예외."""
    tmpd.mkdir(parents=True, exist_ok=True)   # 다른 프로세스가 폴더를 지웠어도 목록 파일은 쓴다(사진은 재시도가 다시 씀)
    listfile = tmpd / f"list{tag}.txt"
    listfile.write_text("\n".join(path_list))
    try:
        r = subprocess.run(["swift", str(OCR_SWIFT), str(listfile)],
                           capture_output=True, text=True, timeout=180)
        out, rc, err = r.stdout or "", r.returncode, r.stderr or ""
    except subprocess.TimeoutExpired as e:
        dec = lambda v: v.decode("utf-8", "replace") if isinstance(v, bytes) else (v or "")
        out, rc, err = dec(e.stdout), "timeout", dec(e.stderr)
    blocks, errs, cur = {}, {}, None
    for ln in out.splitlines():
        if ln.startswith("===FILE:"):
            cur = ln[len("===FILE:"):].rstrip("="); blocks[cur] = []
        elif cur and ln.startswith("ERR"):
            errs.setdefault(cur, ln.strip())
        elif cur and "\t" in ln:
            parts = ln.split("\t")
            if len(parts) >= 3:
                try: blocks[cur].append((float(parts[0]), float(parts[1]), parts[2]))
                except Exception: pass
    err1 = next((l.strip() for l in err.splitlines() if l.strip() and not _OCR_SWIFT_NOISE.match(l.strip())), "")
    return blocks, errs, rc, err1


@app.post("/api/ocr")
def api_ocr(body: dict = Body(...)):
    """사진(base64) 리스트 → AppleVision 계기번호 추출.
    body = {"images":[{"id":..,"b64":"data:image/jpeg;base64,.."}]}
    return {"results":[{"id","meterNo","raw"}]}
    """
    images = body.get("images", [])
    if not images:
        return {"results": []}
    tmpd = Path(tempfile.mkdtemp(prefix="cstocr_"))
    paths = []
    raw = {}   # 경로 -> 사진 바이트. 재시도 때 임시 파일이 사라졌으면 다시 쓰고, 실패 표본도 이걸로 저장
    for i, im in enumerate(images):
        b64 = (im.get("b64") or "").split(",")[-1]
        if not b64:
            continue
        p = tmpd / f"{i}.jpg"
        try:
            data = base64.b64decode(b64)
            p.write_bytes(data)
            paths.append((im.get("id", str(i)), p))
            raw[str(p)] = data
        except Exception:
            pass
    try:
        try:
            blocks, errs, rc, err1 = _ocr_swift_run([str(p) for _, p in paths], tmpd, 0)
        except Exception as e:
            raise HTTPException(500, f"OCR 실패: {e}")
        # 빈 결과 재시도(2026-11-10) — swift 가 블록을 못 찍었거나(중간에 죽음), 0줄이거나, ERR_* 를 찍은
        #   사진만 다시 돌린다. 같은 사진을 몇 분 뒤 다시 보내면 다 읽혀 간헐 실패로 봤다. 최대 2번.
        def _failed():
            return [str(p) for _, p in paths if not blocks.get(str(p)) or str(p) in errs]
        empty0 = _failed()
        rcs = [rc]
        for attempt in (1, 2):
            todo = _failed()
            if not todo:
                break
            time.sleep(0.5 * attempt)
            try:
                tmpd.mkdir(parents=True, exist_ok=True)
                for k in todo:
                    if not Path(k).exists():
                        Path(k).write_bytes(raw[k])
            except Exception:
                pass
            try:
                b2, e2, rc2, err2 = _ocr_swift_run(todo, tmpd, attempt)
            except Exception as e:
                b2, e2, rc2, err2 = {}, {}, f"exc:{type(e).__name__}", str(e)[:160]
            rcs.append(rc2)
            err1 = err1 or err2
            for k in todo:
                if b2.get(k) and k not in e2:
                    blocks[k] = b2[k]
                    errs.pop(k, None)
                elif k in e2:
                    errs[k] = e2[k]
        still = _failed()
        first_err = next(iter(errs.values()), "") or err1
        print(f"[ocr] 사진 {len(paths)} · 빈 결과 {len(empty0)} · 재시도로 살림 {len(empty0) - len(still)}"
              f" · 끝내 빈 것 {len(still)} · rc {'/'.join(str(x) for x in rcs)}"
              + (f" · err {first_err[:160]!r}" if first_err else ""), flush=True)
        results = []
        for iid, p in paths:
            lines = blocks.get(str(p), [])
            meter_no = _extract_meter_no(lines)
            results.append({"id": iid, "meterNo": meter_no,
                            "raw": " | ".join(t for _, _, t in lines)[:240]})
            if not meter_no:   # 실패 표본 수집 — 응답 조립과 완전 분리, 실패해도 위 결과엔 영향 0
                try:
                    _ocr_sample_save_pending(raw[str(p)], lines, str(iid))
                except Exception:
                    pass
        return {"results": results}
    finally:
        shutil.rmtree(tmpd, ignore_errors=True)   # 받은 사진 즉시 정리(맥 누적 방지)


def _photos_to_files(photos, tmpd):
    """{슬롯키: base64 dataURL} → {ATCH_FILE_ID_<k>_SRC: 임시파일경로}."""
    out = {}
    for k, v in (photos or {}).items():
        if not v:
            continue
        b64 = str(v).split(",")[-1]
        p = tmpd / f"a{k}.jpg"
        try:
            p.write_bytes(base64.b64decode(b64)); out[f"ATCH_FILE_ID_{k}_SRC"] = str(p)
        except Exception:
            pass
    return out


# ── 큐/전송 아카이브 (영준님 2026-07-29: "올리더라도 지우지 말고 1달 보관") ──────────
# 배경: saveAct 후 tmpd를 즉시 rmtree 해서, 큐에서 지운 건의 계기·모뎀맥·사진을 복원할 길이
#       전혀 없었다(2026-07-29 삭제큐 2건 복원 실패 사고). 전송 성공해도 30일간 남긴다.
# 위치는 레포 밖 홈 하위 — 사진이 쌓이므로 git에 절대 들어가면 안 됨.
ARCHIVE_DIR = Path.home() / ".ami-cst-archive"
ARCHIVE_KEEP_DAYS = 30


def _archive_cleanup(keep_days=ARCHIVE_KEEP_DAYS):
    """보관기간(기본 30일) 지난 일자폴더 삭제. 폴더명(YYYYMMDD) 기준, 파싱 실패 시 mtime.
    ★기동 시에도 호출되므로 무슨 일이 있어도 예외를 밖으로 던지지 않는다(백엔드 기동 실패 방지)."""
    try:
        if not ARCHIVE_DIR.exists():
            return
        limit = datetime.now(KST).date() - timedelta(days=keep_days)
        for d in ARCHIVE_DIR.iterdir():
            try:
                if not d.is_dir():
                    continue
                try:
                    day = datetime.strptime(d.name, "%Y%m%d").date()
                except ValueError:
                    day = datetime.fromtimestamp(d.stat().st_mtime, KST).date()
                if day < limit:
                    shutil.rmtree(d, ignore_errors=True)
            except Exception:
                pass
    except Exception:
        pass


def _archive_begin(body):
    """전송 시작 시 잡 폴더 생성 + 요청 스냅샷 기록. 실패해도 None 반환(전송엔 영향 0)."""
    try:
        _archive_cleanup()
        now = datetime.now(KST)
        m = body.get("master") or {}
        mb = re.sub(r"[^0-9A-Za-z]", "", str(m.get("meterNo", ""))) or "unknown"   # 경로 탈출 방지
        jd = ARCHIVE_DIR / now.strftime("%Y%m%d") / f"{now.strftime('%H%M%S')}_{mb}"
        jd.mkdir(parents=True, exist_ok=True)
        _archive_write(jd, patch={
            "ts": now.isoformat(),
            "mode": body.get("mode", ""), "ham": body.get("ham", ""), "withYn": body.get("withYn", ""),
            "extMac": body.get("extMac", ""), "replaceReason": body.get("replaceReason", ""),
            "bdju": body.get("bdju", ""), "commSuffix": body.get("commSuffix", ""),
            "config": {k: CONFIG.get(k, "") for k in
                       ("DEPT1", "DEPT2", "BUSI_NUM", "WORKER1_SEQ", "WORKER2_SEQ", "WITH_YN")},
            "master": {"meterNo": m.get("meterNo", ""), "mac": m.get("mac", ""),
                       "photoSlots": sorted((m.get("photos") or {}).keys())},
            "slaves": [{"meterNo": s.get("meterNo", ""),
                        "bungi": s.get("bungi", ""),        # 폰에서 강제 선택한 분기(빈값=자동)
                        "photoSlots": sorted((s.get("photos") or {}).keys())}
                       for s in body.get("slaves", [])],
            "sent": [], "status": "sending",
        })
        return jd
    except Exception:
        return None


def _archive_write(jd, patch=None, sent=None, status=None):
    """job.json 갱신(읽기-병합-쓰기). 아카이브 실패는 전송을 막지 않는다(전부 삼킴)."""
    if not jd:
        return
    try:
        f = jd / "job.json"
        job = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
        if patch:
            job.update(patch)
        if sent:
            job.setdefault("sent", []).append(sent)
        if status:
            job["status"] = status
            job["finishedAt"] = datetime.now(KST).isoformat()
        f.write_text(json.dumps(job, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:
        pass


def _archive_photos(jd, role, files: dict):
    """전송에 쓴 사진을 잡 폴더로 복사. base64 재적재 없이 copy2 (큐 OOM 전례 회피).
    files = {'ATCH_FILE_ID_5_SRC': 임시경로, ...} → 반환 {슬롯: 저장파일명}.
    ★전송(post) 전에 호출한다 — 전송이 터져도 사진은 남게."""
    saved = {}
    if not jd:
        return saved
    for k, v in (files or {}).items():
        if not k.endswith("_SRC"):
            continue
        slot = k[len("ATCH_FILE_ID_"):-len("_SRC")]
        name = f"{role}_{slot}.jpg"
        try:
            shutil.copy2(v, jd / name)
            saved[slot] = name
        except Exception:
            pass
    return saved


def _archive_evidence(jd, ev):
    """아미큐 2.2.29 스캔 증거 사진(body.scanEvidence = {"mac"|"extMac"|"meter_<번호>": 흑백 JPEG b64})을 job 폴더에 파일로.
    ★보관만 한다 — awms 로 가는 사진은 master/slaves 의 photos 뿐이고 이 값은 어디에도 싣지 않는다.
    키는 영숫자·밑줄만 남겨 파일 이름으로 쓴다(경로 탈출 방지). 실패해도 전송엔 영향 0."""
    if not jd or not isinstance(ev, dict) or not ev:
        return
    names = {}
    for k, v in ev.items():
        try:
            key = re.sub(r"[^0-9A-Za-z_]", "", str(k))[:40] or "scan"
            raw = base64.b64decode(str(v).split(",")[-1])
            if len(raw) > 2_000_000:
                continue
            name = f"scan_{key}.jpg"
            (jd / name).write_bytes(raw)
            names[key] = name
        except Exception:
            pass
    _archive_write(jd, patch={"scanEvidence": names})


_archive_cleanup()   # 기동 시 보관기간(30일) 지난 전송 아카이브 정리


# ── 지사 = 리스트 지사 (영준님 2026-10-20) ─────────────────────────────────────
#   "리스트가 마지막에 마용이면 마용으로 저장해놓고 직할이면 직할로 저장해놔. 마지막값으로 항상.
#    동행은 내가 건들기전엔 x"
#   사고: 10/20 직할 작업 22건이 설정에 남아 있던 마포용산(3600)으로 올라갔다(리스트는 전부 서울본부직할).
#   규칙: 전송할 계기(마스터 -> 슬레이브 순)가 지도 리스트에 있으면 그 지사로 올리고, 그 값을 CONFIG 에
#     저장해 다음 전송의 기본값으로 둔다. 리스트에 없으면 마지막 값을 그대로 쓴다.
#   ★동행(WITH_YN)은 건드리지 않는다 — 설정화면에서 작업자가 직접 바꿀 때만 바뀐다.
#   출처 = data/stats-site-index.json(실효 s·미청구 m·불가 u·합동 h·장애 j). 옛 완료 아카이브 'a' 는 뺀다.
_LIST_INDEX = ROOT / "data" / "stats-site-index.json"
_LIST_PRIO = ("s", "m", "u", "h", "j")
DEPT_CODE_BY_NAME = {"마포용산": "3600", "서대문은평": "3500", "서울본부직할": "7793", "광진성동": "3100",
                     "노원도봉": "3400", "강북성북": "4080", "동대문중랑": "3000"}
_list_dept_cache = {"mtime": None, "map": {}}


def _list_dept_map() -> dict:
    """계기번호(norm) -> {리스트코드: 지사코드}. 파일이 바뀔 때만 다시 만든다(mtime)."""
    try:
        mtime = os.path.getmtime(_LIST_INDEX)
    except OSError:
        return {}
    if _list_dept_cache["mtime"] != mtime:
        mp = {}
        for r in _load_sd(_LIST_INDEX):
            lc = r.get("l")
            if lc not in _LIST_PRIO:
                continue
            code = DEPT_CODE_BY_NAME.get(str(r.get("지사") or "").replace("지사", "").strip())
            if code:
                mp.setdefault(norm_meter(r.get("계기번호")), {}).setdefault(lc, code)
        _list_dept_cache.update(mtime=mtime, map=mp)
        print(f"[dept] 리스트 지사 색인 {len(mp)}계기 mtime={mtime}", flush=True)
    return _list_dept_cache["map"]


def _apply_list_dept(body: dict, plan: dict):
    """마스터부터 리스트에 있는 첫 계기의 지사로 CONFIG.DEPT2 를 맞추고 저장한다."""
    try:
        mp = _list_dept_map()
        meters = [(body.get("master") or {}).get("meterNo", "")] + \
                 [s.get("meterNo", "") for s in body.get("slaves", [])]
        for mid in meters:
            hit = mp.get(norm_meter(mid))
            if not hit:
                continue
            code = next(hit[lc] for lc in _LIST_PRIO if lc in hit)
            if CONFIG.get("DEPT2") != code:
                old = CONFIG.get("DEPT2")
                CONFIG["DEPT2"] = code
                _save_config()
                _config_log({"src": "list", "meter": mid, "changed": {"DEPT2": [old, code]}})
                nm = {v: k for k, v in DEPT_CODE_BY_NAME.items()}
                plan["warnings"].append(f"지사를 리스트 따라 {nm.get(code, code)}로 올린다(설정도 바꿈, 계기 {mid})")
            return
    except Exception as e:   # 색인 문제로 전송을 막지 않는다 — 마지막 설정값으로 간다
        print(f"[dept] 리스트 지사 조회 실패 — 설정값 유지: {type(e).__name__}: {e}", flush=True)


def _saveact_precheck():
    """전송 전 게이트(세션·공사설정). 두 엔드포인트(classic/stream) 공용. 실패 시 HTTPException."""
    if not session_alive():
        raise HTTPException(401, "awms 세션 만료 — 폰 재로그인 후 세션 다시 가져오기")
    # 631 NOT NULL 프리플라이트: 필수 식별필드 빈값이면 거부 (라이브 631 디버깅 비용 회피).
    miss = [k for k in ("WORKER1_SEQ", "WORKER2_SEQ", "BUSI_NUM", "DEPT1", "DEPT2") if not str(CONFIG.get(k, "")).strip()]
    if miss:
        raise HTTPException(400, f"공사설정 누락: {', '.join(miss)} — 설정페이지/세션 가져오기로 채우세요")


# ── 입력 게이트 (2026-10-19 감사) ─────────────────────────────────────────────
# 수집 화면에서만 검사하던 것을 백엔드 진입부 한 곳으로 모은다. 큐 [수정]·손입력·OCR 오독이 그대로 awms 로
# 나가던 길을 막는다. 두 saveAct 엔드포인트(classic/stream)가 전송 시작 전에 부른다 — 실패는 정상 HTTP 400.
#   계기번호: 공백·하이픈 제거 + 대문자, 순수 숫자면 zfill(11), 영문 접두(A0·LA)는 그대로.
#             법칙 ^[0-9A-Z]{2}[0-9]{9}$ (11자리 · 1~2번째만 영문 가능 · 5~11번째 숫자). 자동 교정은 하지 않는다.
#   모뎀맥:   구분자(공백·:·-·*) 제거 + 대문자 + mac_format_error. 자릿수는 건드리지 않는다(11·12 섞임, zfill 금지).
#   변대주:   영문이 섞인 10자리(DCUID)면 앞 8자리 — 끝 2자리는 접미라 DCU_ID 에 직접 넣으면 11자리로 나간다.
#             쓰이는 경우(PLC 신설·교체)에는 ^[0-9A-Z]{8}$ 필수.
_METER_LAW_RE = re.compile(r"^[0-9A-Z]{2}[0-9]{9}$")
_BDJU_RE = re.compile(r"^[0-9A-Z]{8}$")


def gate_meter(v, label: str) -> str:
    n = norm_meter(v)
    if not n:
        raise ValueError(f"{label} 계기번호가 비어 있다")
    if not _METER_LAW_RE.match(n):
        raise ValueError(f"{label} 계기번호 {n} 형식 오류 — 11자리, 앞 2자리만 영문 가능, 나머지 9자리는 숫자")
    return n


def gate_mac(v) -> str:
    s = re.sub(r"[\s:\-*]", "", str(v or "")).upper()
    err = mac_format_error(s)
    if err:
        raise ValueError(f"모뎀맥 {s or '(빈값)'} 오류 — {err['reason']}" + (f" (후보 {err['suggest']})" if err.get("suggest") else ""))
    return s


def gate_bdju(v) -> str:
    t = re.sub(r"\s+", "", str(v or "")).upper()
    if len(t) == 10 and re.search(r"[A-Z]", t):
        t = t[:8]      # DCUID(전산화번호 8자리 + 접미 2자리) -> 전산화번호
    return t


# 계기유형(INST_M) 타입코드 -> 슬레이브 분기 자동값 등은 core 에 있다. 여기는 입력 검사만.
def _saveact_plan(body: dict) -> dict:
    """요청 본문에서 전송 계획(통신방식·작업구분·교체필드·변대주)을 확정한다. 틀리면 HTTPException(400).
    core 가 같은 값을 쓰도록 한 곳에 둔다 — 검사와 전송이 갈리지 않게."""
    m = body["master"]
    mb = m["meterNo"]
    mac = m["mac"]
    m_instM = infer_inst_m(mb)
    override = str(body.get("commSuffix", "")).strip()   # 프론트 직접선택 '10'/'20'/'40'/'70'/'80'/'90'/'92'
    if override:
        if override not in _COMM_LABEL:
            raise HTTPException(400, f"통신방식 코드 오류: {override}")
        master_suffix = override
        m_inst_s = m_instM + override
    else:
        auto = infer_inst_s(m_instM, mac)               # 자동(맥/계기유형). 미상이면 ''
        if not auto:
            raise HTTPException(400, "통신방식 미상(혼재/미판별) — 직접 선택 필요(commSuffix)")
        m_inst_s = auto
        master_suffix = auto[-2:]                        # 슬레이브 상속용 (LTE도 70/92로 확정된 끝2자리)
    # 작업구분(awms getCommonCode P_CODE=M10): 신설 M1010(기본) / 기설 M1030 / 교체 M1020.
    #   기설 = 리스트밖 계기를 마스터로 쓰는 경우(ami-queue-design.md).
    #   교체 = 기존 모뎀을 떼고 새 모뎀을 다는 경우. 장애(LP 미수신) 리스트가 이 유형이다(영준님 2026-09-02).
    _MODE_WORK_DIV = {"existing": "M1030", "replace": "M1020"}
    mode = str(body.get("mode", "")).strip()
    work_div = _MODE_WORK_DIV.get(mode, "M1010")
    is_replace = work_div == "M1020"
    # ── 교체(M1020) 전용 필드 (awms MOBCST1000 화면 실측 2026-09-02) ──
    #   기존 모뎀맥 = EXT_FCTY_ID. ★EXT_MAC_MODEM 이 아니다 — 그건 '기존 인입망 모뎀' 칸이다.
    #     화면은 M1020 일 때만 활성/필수. 마스터·슬레이브가 같은 값을 싣는다(실측: 7793 20260722 맥
    #     E0AEED916F68 그룹 마스터1+슬레이브3 전건 M1020 + 동일 EXT_FCTY_ID).
    #   구분상세 = REMV_MEMO (M1020 일 때만 활성/필수). M102010 신호미약 / M102020 모뎀불량 / M102030 마스터 변경.
    #     실측상 마스터에만 들어가고 슬레이브는 빈값이다.
    ext_mac = str(body.get("extMac", "")).strip().upper().replace("-", "").replace(":", "")
    replace_reason = str(body.get("replaceReason", "")).strip()
    if is_replace:
        if not ext_mac:
            raise HTTPException(400, "교체(M1020)는 기존 모뎀맥이 필수다")
        if replace_reason and replace_reason not in ("M102010", "M102020", "M102030"):
            raise HTTPException(400, f"교체 구분상세 코드 오류: {replace_reason}")
    # 변대주 → DCU_ID: [신설(M1010)] + [PLC계열: 10 ks-plc/20 hpgp/90 k-dcu] + [변대주있음] 에서만 (영준님 2026-07-15).
    #   DCU_ID = 변대주 전산화번호(DCUID 앞8자, 끝2 제외) 그대로. +00 아님. 기설(M1030)은 미입력. iot-plc(80)·IP-HPGP(85) 미사용. 마스터·슬레이브 동일.
    #   교체(M1020)도 채운다 — awms 화면의 DATA_NUM watch 는 작업구분을 보지 않고 변대주만 있으면 DCU_ID 를
    #   계산한다(MOBCST1000.html 'mainList.currentRow.DATA_NUM' 핸들러, 2026-09-02 실측). 교체는 기존 PLC
    #   선에 그대로 물리는 작업이라 변대주가 있다. 기설(M1030)은 종전대로 미입력.
    bdju = gate_bdju(body.get("bdju", ""))
    bdju_used = work_div in ("M1010", "M1020") and master_suffix in ("10", "20", "90")
    warnings = []
    if bdju_used:
        if bdju and not _BDJU_RE.match(bdju):
            raise HTTPException(400, f"변대주 {bdju} 형식 오류 — 영문·숫자 8자리(전산화번호)여야 한다. "
                                     "DCUID(10자리)면 앞 8자리만 쓴다")
        if not bdju and work_div == "M1010":
            warnings.append("PLC 신설인데 변대주가 비어 있다 — DATA_NUM/DCU_ID 없이 등록된다(LP 미수신 위험). 변대주를 확인하라")
    dcu_id = bdju if (bdju_used and bdju) else ""
    # 재전송 멱등: 마스터를 건너뛰는데 보낼 슬레이브가 남았으면 마스터 사진 파일ID(3·4)가 있어야 한다.
    m_skip = bool(m.get("skip"))
    fid3 = str(m.get("fid3") or ""); fid4 = str(m.get("fid4") or "")
    if m_skip and any(not s.get("skip") for s in body.get("slaves", [])) and not (fid3 and fid4):
        raise HTTPException(400, "마스터는 이미 등록됐지만 사진 파일ID 기록이 없어 슬레이브를 자동 재전송할 수 없다 — awms 에서 확인하라")
    return {"m_skip": m_skip, "fid3": fid3, "fid4": fid4, "mb": mb, "mac": mac, "m_instM": m_instM, "m_inst_s": m_inst_s, "master_suffix": master_suffix,
            "work_div": work_div, "is_replace": is_replace, "ext_mac": ext_mac,
            "replace_reason": replace_reason, "bdju": bdju, "dcu_id": dcu_id, "warnings": warnings}


def _saveact_prepare(body: dict) -> dict:
    """★입력 단일 게이트. body 를 제자리에서 정규화하고(계기번호·맥·변대주) 전송 계획을 돌려준다.
    틀린 입력은 전부 한꺼번에 모아 HTTPException(400, 한국어 사유)."""
    m = body.get("master")
    if not isinstance(m, dict):
        raise HTTPException(400, "마스터 정보가 없다")
    errs = []
    try:
        m["meterNo"] = gate_meter(m.get("meterNo"), "대표(마스터)")
    except ValueError as e:
        errs.append(str(e))
    try:
        m["mac"] = gate_mac(m.get("mac"))
    except ValueError as e:
        errs.append(str(e))
    slaves = body.get("slaves") or []
    if not isinstance(slaves, list):
        raise HTTPException(400, "슬레이브 목록 형식 오류")
    for i, s in enumerate(slaves):
        if not isinstance(s, dict):
            errs.append(f"슬레이브{i + 1} 형식 오류")
            continue
        try:
            s["meterNo"] = gate_meter(s.get("meterNo"), f"슬레이브{i + 1}")
        except ValueError as e:
            errs.append(str(e))
    body["slaves"] = slaves
    if errs:
        raise HTTPException(400, " / ".join(errs))
    return _saveact_plan(body)


def _saveact_core(body, plan=None):
    """마스터 1 + 슬레이브 N 결합 등록의 실제 로직. 진행 이벤트를 yield하는 제너레이터.
    yield: {"type":"start","total":n}
         / {"type":"item","role","meterNo","idx","total","ok"}  (건별 등록 직후)
         / {"type":"done","results":[...]}                       (마지막, 전체 결과)
    classic 엔드포인트는 이 제너레이터를 소비해 done의 results만 반환(출력 바이트 동일 유지).
    stream 엔드포인트는 각 이벤트를 NDJSON 한 줄로 흘려보냄.
    ★ fid3/fid4 마스터→슬레이브 공유·순차 로직은 종전과 동일 — 감싸기만.
    plan = _saveact_prepare(body) 결과(입력 게이트 통과·정규화 완료). 없으면 여기서 만든다."""
    if plan is None:
        plan = _saveact_prepare(body)
    # ★폰이 실제로 보낸 원본 키 — 2026-08-11 진단(체크박스가 반영 안 된다는 보고).
    #   "폰이 안 보냄"과 "백엔드가 무시함"을 가르는 유일한 증거. 사진 base64는 찍지 않는다.
    print(f"[saveact:raw] keys={sorted(body.keys())} "
          f"extConn={body.get('extConn')!r} addl={body.get('addl')!r} "
          f"ham={body.get('ham')!r} mode={body.get('mode')!r} withYn={body.get('withYn')!r} "
          f"extMac={body.get('extMac')!r} replaceReason={body.get('replaceReason')!r} "
          f"master.meterNo={(body.get('master') or {}).get('meterNo')!r}", flush=True)
    tmpd = Path(tempfile.mkdtemp(prefix="cstsave_"))
    arch = None
    try:
        arch = _archive_begin(body)   # ★큐/사진 30일 보관 — 전송 성공해도 지우지 않음
        _archive_evidence(arch, body.get("scanEvidence"))   # 2.2.29 스캔 증거 사진 — 보관만(awms 전송 없음)
        # ★슬레이브 사진도 전송 전에 먼저 보관한다(영준님 2026-10-20). 마스터가 실패하면 슬레이브는
        #   건너뛰어 사진이 폰 큐에만 남았다 — 대표계기로 따로 올리려 해도 맥에서 꺼낼 수 없었다.
        for i, s in enumerate(body.get("slaves", [])):
            (tmpd / f"in{i + 1}").mkdir(exist_ok=True)
            _archive_photos(arch, f"slave{i + 1}_in", _photos_to_files(s.get("photos", {}), tmpd / f"in{i + 1}"))
        yield from _saveact_run(body, plan, tmpd, arch)
    except GeneratorExit:
        _archive_write(arch, patch={"error": "클라이언트 연결 끊김 — 중단"}, status="aborted")
        raise
    except BaseException as e:
        _archive_write(arch, patch={"error": f"{type(e).__name__}: {e}"[:300]}, status="error")
        raise
    finally:
        shutil.rmtree(tmpd, ignore_errors=True)   # 임시폴더만 정리(원본은 ARCHIVE_DIR에 30일 보관)


def _saveact_run(body, plan, tmpd, arch):
    m = body["master"]; mb = plan["mb"]; mac = plan["mac"]
    slaves = body.get("slaves", [])
    n = 1 + len(slaves)
    m_instM = plan["m_instM"]; m_inst_s = plan["m_inst_s"]; master_suffix = plan["master_suffix"]
    work_div = plan["work_div"]; is_replace = plan["is_replace"]
    ext_mac = plan["ext_mac"]; replace_reason = plan["replace_reason"]
    bdju = plan["bdju"]; dcu_id = plan["dcu_id"]
    for w in plan["warnings"]:
        print(f"[saveact] 경고 {mb}: {w}", flush=True)
    yield {"type": "start", "total": n, "warnings": plan["warnings"]}
    # ★DCU_ID 는 우리가 직접 채운다 (2026-08-29). 2026-07-15 실측 당시엔 DATA_NUM만 보내면 awms가
    #   DCU_ID를 자동생성했으나, awms가 2026-07-27 개편(BUILTIN_YN 신규필드와 같은 시점)된 뒤로
    #   자동생성이 사라져 saveAct 직접호출 건만 DCU_ID가 빈 채 저장됐다 → LP 미수신·미개통 누적.
    # ★조회 API 가 아니라 awms '화면이 계산해서' 넣는 값이다. 아래는 그 계산식을 그대로 옮긴 것.
    #   원본 = MOBCST1000 화면 watch 핸들러 'mainList.currentRow.DATA_NUM'
    #   경로 https://awms.kdn.com/service/ami/html/sub/mob/cst/MOBCST1000.html?app=MOBCST
    #     dcu_id = DATA_NUM + (BIZ_DGR 없으면 '6' 아니면 BIZ_DGR) + 통신방식코드(_DCU_COMM_CODE)
    #   통신방식코드에 없는 코드면 화면은 DCU_ID 를 빈값으로 만든다(default: dcu_id = "").
    #   ★접미를 '64'/'6' 리터럴로 굳히지 마라 — 그건 BIZ_DGR 가 빈값(=6)일 때만 맞는 결과다.
    # ★한전 DCU 대장(간선망_해지_정지대상.xlsx)의 DCU ID를 넣지 마라 — awms 표기와 일치율 0이다.
    biz_dgr = str(CONFIG.get("BIZ_DGR", "") or "").strip()   # awms 작업조 설정값. 현재는 빈값 → '6'
    dcu_full = ""
    if dcu_id and master_suffix in _DCU_COMM_CODE:
        dcu_full = dcu_id + (biz_dgr or "6") + _DCU_COMM_CODE[master_suffix]
    # 함체유형(영준님 2026-07-02): 단독+슬0→단독형(10, 대표계기·함내수 빈칸) / 단독+슬有→집합형단독(40) / 집합→그대로(20)
    # 집합형(추가)(영준님 2026-08-11): 같은 함체에 이미 다른 마스터가 등록돼 있으면 폰에서 addl 체크 → 20 대신 30.
    #   아미큐는 마스터를 한 건씩 담아 awms의 order(몇 번째 마스터인지)를 모르므로 작업자가 직접 표시한다.
    #   단독형(10)·집합형단독(40) 경로는 건드리지 않는다 — 집합일 때만 의미가 있다.
    ham = str(body.get("ham", "")).strip()
    addl = str(body.get("addl", "")).strip().lower() in ("1", "true", "y", "yes")
    solo_blank = (ham == "단독" and len(slaves) == 0)   # 단독형: 대표계기·함내수 빈칸
    fclty = "10" if solo_blank else ("40" if ham == "단독" else ("30" if addl else "20"))
    # 외장형 연결장치(EXT_CONN_DEV) — 값은 'Y'/'N'.
    #   ★체크 안 하면 'N' 고정이다(영준님 2026-08-31). 키를 빼는 게 아니라 N 을 넣는다.
    #   awms 화면(MOBCST1000)도 같다: INST_M watch 가 매번 'N' 으로 리셋하고, select 는
    #   INST_M != 'HW4040' 이면 disabled 라 AE 가 아니면 N 에서 못 벗어난다. 실측도 헬퍼 등록건 100% 채움.
    #   따라서 AE(HW4040) + 작업자 체크 일 때만 'Y', 그 외는 전부 'N'.
    ext_conn = "Y" if (m_instM == "HW4040" and str(body.get("extConn", "")).strip().upper() == "Y") else "N"
    # 마스터
    mf = _common(mb, mac, m_instM, mb, n, m_inst_s, bungi="")
    with_yn = _with_yn_of(body); mf["MTR_WITH_YN"] = with_yn   # 건별 동행(없으면 CONFIG)
    mf["MODEM_DIV"] = "10"; mf["WORK_DIV"] = work_div; mf["FCLTY_DIV"] = fclty
    mf["EXT_CONN_DEV"] = ext_conn   # 항상 싣는다(미체크=N). 화면 기본값과 동일
    if is_replace:
        mf["EXT_FCTY_ID"] = ext_mac          # 기존 모뎀맥
        if replace_reason:
            mf["REMV_MEMO"] = replace_reason  # 구분상세 — 마스터만
    if solo_blank:
        # 빈값 ""은 awms Java parseInt 폭발(→500/실패). 빈칸=키 자체를 omit ([[awms_saveact_500_fix]] 패턴)
        mf.pop("MB_METER_ID", None); mf.pop("MB_CNT", None)
    if dcu_id:
        mf["DATA_NUM"] = dcu_id     # ★변대주 전산화번호 = awms 화면 '변대주' 칸(필드명 DATA_NUM)
        mf["DCU_ID"] = dcu_full     # 변대주+접미. awms 자동생성이 2026-07-27 개편으로 사라져 직접 채운다
    if plan["m_skip"]:
        # ★재전송 멱등: 폰이 '이미 등록됨'으로 기록한 마스터는 다시 보내지 않는다(2026-10-19 감사 — 같은 MAC 재등록은
        #   670 거부·사진 3·4 누락을 부른다). 슬레이브가 공유할 사진 파일ID 는 폰이 이전 응답에서 보관한 값을 쓴다.
        res_m = {"result": 1, "atchFileId3": plan["fid3"], "atchFileId4": plan["fid4"],
                 "_skipped": "이미 등록됨 — 재전송 건너뜀"}
        print(f"[saveact] master {mb} 건너뜀(이미 등록됨, 재전송)", flush=True)
    else:
        # 25리스트 계기면 비고 '25' (계기 단위 — 같은 함체라도 리스트 밖은 안 붙인다)
        m_25 = apply_michunggu_memo(mf, mb, "master")
        mp = _photos_to_files(m.get("photos", {}), tmpd)
        m_saved = _archive_photos(arch, "master", mp)   # 전송 전 보관(전송 실패해도 사진 남김)
        res_m = saveact_post(mf, mp)
        # 진단 로그. stale이면 경고를 같이 붙인다 — 전송 1건 만에 "옛 코드로 돌고 있다"가 드러난다.
        print(f"[saveact] master {mb} workDiv={work_div} ham={ham or '집합'} addl={addl} fclty={fclty} "
              f"instM={m_instM} extConn={ext_conn}"
              f"{f' extMac={ext_mac} reason={replace_reason or None}' if is_replace else ''}"
              f"{f' 비고25={m_25}' if m_25 else ''}"
              f" → {res_m}{_stale_note()}", flush=True)
        _archive_write(arch, sent={"role": "master", "meterNo": mb, "fields": mf,
                                   "photos": m_saved, "resp": res_m,
                                   "ok": bool(res_m.get("result") == 1)})
        try:   # OCR 실패표본 매칭(슬롯5=계기판 사진) — saveAct 흐름과 완전분리
            p5 = m.get("photos", {}).get("5")
            if p5:
                _ocr_sample_try_match(base64.b64decode(str(p5).split(",")[-1]), mb)
        except Exception:
            pass
    fid3 = res_m.get("atchFileId3", ""); fid4 = res_m.get("atchFileId4", "")
    results = [{"role": "master", "meterNo": mb, "resp": res_m}]
    yield {"type": "item", "role": "master", "meterNo": mb, "idx": 1, "total": n,
           "ok": bool(res_m.get("result") == 1), "fid3": fid3, "fid4": fid4,
           "skipped": bool(plan["m_skip"])}   # 폰이 fid3/4 를 보관했다가 재전송 때 돌려준다
    if res_m.get("result") != 1:
        # ★마스터가 실패하면 슬레이브를 보내지 않는다(2026-10-19 감사). 마스터 없는 고아 슬레이브 행이 생기고
        #   (사진 3·4 빈값, MB_METER_ID 는 등록 안 된 마스터를 가리킨다) 재전송 때 중복이 된다.
        #   슬레이브는 결과에 '미전송'으로 남겨 폰이 실패로 읽게 한다(result != 1).
        print(f"[saveact] 마스터 {mb} 실패 — 슬레이브 {len(slaves)}건 전송 중단", flush=True)
        for s_ in slaves:
            results.append({"role": "slave", "meterNo": s_["meterNo"],
                            "resp": {"result": -1, "_skipped": "마스터 등록 실패로 전송하지 않음"}})
        _archive_write(arch, patch={"skippedSlaves": [s_["meterNo"] for s_ in slaves]}, status="failed")
        yield {"type": "done", "results": results, "warnings": plan["warnings"]}
        return
    # 슬레이브 (INST_S=슬레이브계기타입+마스터suffix 상속, BUNGI=아미고?무선:0.5 — 아래 주석 참조)
    for i, s in enumerate(slaves):
        if s.get("skip"):   # 이미 등록된 슬레이브 — 재전송에서 건너뛴다(폰 기록 기준)
            print(f"[saveact] slave {s['meterNo']} 건너뜀(이미 등록됨, 재전송)", flush=True)
            results.append({"role": "slave", "meterNo": s["meterNo"],
                            "resp": {"result": 1, "_skipped": "이미 등록됨 — 재전송 건너뜀"}})
            yield {"type": "item", "role": "slave", "meterNo": s["meterNo"], "idx": i + 2, "total": n,
                   "ok": True, "skipped": True}
            continue
        s_instM = infer_inst_m(s["meterNo"])
        s_inst_s = s_instM + master_suffix
        # 분기(BUNGI) — 자동판정이 기본이고, **아미고 모뎀 함체의 아미고 슬레이브만** 고쳐 쓸 수 있다.
        #
        # ★자동 = 마스터 suffix **92(아미고 모뎀 = SMGW-C)** & 슬레이브 아미고(HW4050) → 무선,
        #   그 외 → **0.5 강제**.
        #
        # ★이 `master_suffix == "92"` 조건이 곧 '강제 0.5' 법칙이다 — 빼면 법칙이 깨진다.
        #   영준님 2026-09-29: "아미고 모뎀일때만 선택하게 하려고. lte류 모뎀에서 ae나 g 마스터
        #   번호 입력하면은 강제로 0.5로 바뀌어야지 법칙 까먹었냐"
        #   LTE 모뎀을 스캔하면 마스터 계기유형이 suffix 를 갈라놓는다(infer_inst_s):
        #     마스터 아미고 → 92 (SMGW-C, 무선 계열)  /  마스터 AE·G → 70 (LTE_IV, 유선)
        #   그래서 "마스터가 92 냐" = "아미고 모뎀이냐" 이고, 아니면 무선을 줄 수 없다.
        #   ★2026-09-29 에 이 조건을 뺐다가(2.2.20) AE·G 마스터 함체까지 무선으로 나갔다 → 되돌렸다.
        #
        # ★영준님 SMGW 설명의 위치 — 맥 수집 단계에서는 어떤 모뎀인지 몰라 SMGW-C 인지 알 수 없지만
        #   마스터·슬레이브까지 받으면 드러난다. saveAct 를 조립하는 여기가 그 시점이라 자동판단이 된다.
        #
        # ★선택값은 **칩이 뜰 조건과 같은 조건에서만** 받는다(마스터 92 + 슬레이브 아미고).
        #   화면에 칩이 안 떠야 정상이지만 서버에서 한 번 더 막는다 — 옛 버전 폰이나 잘못된
        #   요청이 강제 0.5 를 흔들면 안 된다.
        #
        # ★화면(cst-app `autoBungi`·칩 조건)·여기·아래 검증 **세 곳이 같은 식이어야 한다.**
        #   한 곳만 고치면 화면에 보이는 값과 전송값이 갈린다.
        #   ★자동값·고를 수 있음 = cst_rules.slave_bungi (작업검사가 awms 값과 대조할 때도 같은 함수).
        s_amigo_modem = (master_suffix == "92")
        s_bungi, s_can_pick = slave_bungi(master_suffix, s_instM)
        s_bungi_auto = s_bungi
        s_bungi_pick = str(s.get("bungi") or "").strip()
        if s_bungi_pick and s_can_pick and s_bungi_pick in BUNGI_CHOICES:
            s_bungi = s_bungi_pick
        elif s_bungi_pick and s_bungi_pick != s_bungi_auto:
            why = ("아미고 모뎀 아님(마스터 suffix %s)" % (master_suffix or "미확정")) if not s_amigo_modem \
                else ("슬레이브가 아미고 아님" if s_instM != "HW4050" else "허용값 아님")
            print(f"[saveact] slave {s['meterNo']} 분기 직접선택 {s_bungi_pick!r} 무시 "
                  f"({why}) → 강제 {s_bungi_auto}", flush=True)
        sf = _common(s["meterNo"], mac, s_instM, mb, n, s_inst_s, bungi=s_bungi)
        sf["MTR_WITH_YN"] = with_yn   # 슬레이브도 마스터와 같은 동행값
        # 슬레이브 작업구분: 기설(M1030)은 마스터만 — 슬레이브는 신설로 둔다(종전 동작 유지).
        #   교체(M1020)는 다르다. 모뎀을 갈면 그 함체 계기가 통째로 새 모뎀에 붙으므로 슬레이브도 교체다
        #   (awms 실측: 7793 20260722 그룹 마스터1+슬레이브3 전건 M1020 + 동일 EXT_FCTY_ID).
        sf["MODEM_DIV"] = "20"; sf["WORK_DIV"] = "M1020" if is_replace else "M1010"
        sf["EXT_CONN_DEV"] = "N"                           # 슬레이브 체크는 안 받는다 → 미체크=N (헬퍼 실측도 전건 N)
        if is_replace:
            # 기존맥·새맥·구분상세 전부 마스터와 같은 값이 슬레이브에도 들어간다(영준님 2026-09-02).
            #   새맥(MAC_MODEM)은 _common() 이 이미 마스터와 같은 mac 으로 채운다.
            #   ★awms 실측 표본(7793 20260722)은 슬레이브 REMV_MEMO 가 빈값이었는데, 그 건은 마스터도
            #     빈값이라 '슬레이브는 안 넣는다'의 근거가 못 된다. 현장 기준을 따른다.
            sf["EXT_FCTY_ID"] = ext_mac
            if replace_reason:
                sf["REMV_MEMO"] = replace_reason
        sf["FCLTY_DIV"] = fclty                            # 슬레이브도 함체유형 동일(단독+슬有=40 / 집합=20)
        if dcu_id:
            sf["DATA_NUM"] = dcu_id                         # 변대주 = 마스터와 동일(그룹 공유)
            sf["DCU_ID"] = dcu_full                         # 접미도 마스터 통신방식으로 확정(같은 PLC선)
        # 25리스트 계기면 비고 '25'. ★마스터가 25여도 슬레이브에 퍼뜨리지 않는다 — 계기 단위다
        s_25 = apply_michunggu_memo(sf, s["meterNo"], f"slave{i + 1}")
        photos = {"ATCH_FILE_ID_3": fid3, "ATCH_FILE_ID_4": fid4}
        sp = _photos_to_files(s.get("photos", {}), tmpd)
        s_saved = _archive_photos(arch, f"slave{i + 1}", sp)   # 전송 전 보관
        if sp.get("ATCH_FILE_ID_5_SRC"):
            photos["ATCH_FILE_ID_5_SRC"] = sp["ATCH_FILE_ID_5_SRC"]
        res_s = saveact_post(sf, photos)
        print(f"[saveact] slave {s['meterNo']} workDiv={sf['WORK_DIV']} fclty={fclty}"
              f" bungi={s_bungi}{'(직접)' if s_bungi != s_bungi_auto else ''}"
              f"{f' extMac={ext_mac}' if is_replace else ''}"
              f"{f' 비고25={s_25}' if s_25 else ''} → {res_s}", flush=True)  # 진단 로그
        _archive_write(arch, sent={"role": "slave", "meterNo": s["meterNo"], "fields": sf,
                                   "photos": s_saved, "resp": res_s,
                                   "sharedFileIds": {"ATCH_FILE_ID_3": fid3, "ATCH_FILE_ID_4": fid4},
                                   "ok": bool(res_s.get("result") == 1)})
        try:   # OCR 실패표본 매칭(슬롯5=계기판 사진) — saveAct 흐름과 완전분리
            sp5 = s.get("photos", {}).get("5")
            if sp5:
                _ocr_sample_try_match(base64.b64decode(str(sp5).split(",")[-1]), s["meterNo"])
        except Exception:
            pass
        results.append({"role": "slave", "meterNo": s["meterNo"], "resp": res_s})
        yield {"type": "item", "role": "slave", "meterNo": s["meterNo"], "idx": i + 2, "total": n,
               "ok": bool(res_s.get("result") == 1)}
    _archive_write(arch, status="done")
    yield {"type": "done", "results": results, "warnings": plan["warnings"]}


@app.post("/api/saveact")
def api_saveact(body: dict = Body(...)):
    """마스터 1 + 슬레이브 N 결합 등록 (classic). 출력 = {"results":[...]} — 종전과 바이트 동일.
    ★진행표시가 필요한 프론트는 /api/saveact/stream을 먼저 시도하고, 실패 시 이 경로로 폴백."""
    _saveact_precheck()
    plan = _saveact_prepare(body)   # 입력 단일 게이트 — 틀리면 전송 전에 400
    _apply_list_dept(body, plan)    # 지사 = 리스트 지사(마지막 값 저장). 동행은 안 건드린다
    results = []
    for ev in _saveact_core(body, plan):
        if ev.get("type") == "done":
            results = ev["results"]
    out = {"results": results}
    if plan["warnings"]:
        out["warnings"] = plan["warnings"]
    return out


@app.post("/api/saveact/stream")
def api_saveact_stream(body: dict = Body(...)):
    """/api/saveact 진행표시판 — NDJSON 스트림. 건별 등록 직후 item 이벤트, 마지막에 done(전체 결과).
    프리체크(세션/설정)는 스트림 시작 전 정상 HTTPException(401/400)으로 반환. 스트림 시작 후엔
    상태코드 못 바꾸므로 done의 각 resp.result로 성공/실패 판정.
    ★터널(cloudflare) 버퍼링 대비: X-Accel-Buffering:no + content-length 없이 chunked."""
    _saveact_precheck()
    plan = _saveact_prepare(body)   # 입력 단일 게이트 — 스트림 시작 전이라 정상 400 으로 나간다
    _apply_list_dept(body, plan)    # 지사 = 리스트 지사(마지막 값 저장). 동행은 안 건드린다

    def _gen():
        try:
            for ev in _saveact_core(body, plan):
                yield json.dumps(ev, ensure_ascii=False) + "\n"
        except HTTPException as he:
            yield json.dumps({"type": "error", "detail": he.detail}, ensure_ascii=False) + "\n"
        except Exception as e:
            yield json.dumps({"type": "error", "detail": str(e)}, ensure_ascii=False) + "\n"

    from fastapi.responses import StreamingResponse
    return StreamingResponse(_gen(), media_type="application/x-ndjson",
                             headers={"X-Accel-Buffering": "no", "Cache-Control": "no-cache"})


# ── 25년 미청구 리스트 조회 (폰이 비고 '25' 를 미리 보여주기 위해) ──
#   ★판정 정본은 saveAct 쪽(apply_michunggu_memo)이다. 이건 화면 표시용이고, 폰이 옛 버전이라
#     이 조회를 안 해도 전송 때 서버가 알아서 붙인다.
@app.get("/api/michunggu")
def api_michunggu(meterNo: str = ""):
    """계기 하나가 25 미청구/불가 리스트에 있나 — **한 번에 둘 다** 돌려준다(폰이 두 번 부르지 않게).

    ★`in25` 만 awms 비고(ETC1)로 나간다. `in25bulga` 는 **화면 표시용**이다(영준님 결정 대기).
    """
    return {"meterNo": meterNo, "norm": norm_meter(meterNo),
            "in25": is_michunggu(meterNo), "in25bulga": is_michunggu_bulga(meterNo),
            "total": len(michunggu_set()), "totalBulga": len(michunggu_bulga_set()),
            "memoField": MICHUNGGU_FIELD, "memoOnlyFor": "in25",
            # 합동 리스트 — 화면 표시 전용(비고 안 나감). 옛 폰은 이 두 필드를 무시한다.
            "inHapdong": hapdong_info(meterNo) is not None, "hapdong": hapdong_info(meterNo),
            # 지도 리스트 소속(화면 전용) — 옛 폰은 무시한다
            **meter_lists(meterNo)}


@app.post("/api/michunggu/check")
def api_michunggu_check(body: dict = Body(...)):
    """여러 계기를 한 번에. body {"meters":[...]}

    → {"in25":{계기:bool}, "in25bulga":{계기:bool}, "hits":[...], "hitsBulga":[...], ...}
    ★전송 직전 확인화면이 마스터+슬레이브를 한 번에 묻는 경로다.
    """
    meters = [str(x or "").strip() for x in (body.get("meters") or [])]
    res = {m: is_michunggu(m) for m in meters if m}
    resb = {m: is_michunggu_bulga(m) for m in meters if m}
    resh = {m: hapdong_info(m) for m in meters if m}
    resl = {m: meter_lists(m) for m in meters if m}
    return {"in25": res, "in25bulga": resb,
            "lists": {m: v["lists"] for m, v in resl.items()},
            "badges": {m: v["badges"] for m, v in resl.items()},
            "inHapdong": {m: v is not None for m, v in resh.items()},
            "hapdong": {m: v for m, v in resh.items() if v},
            "hitsHapdong": sorted(k for k, v in resh.items() if v),
            "hits": sorted(k for k, v in res.items() if v),
            "hitsBulga": sorted(k for k, v in resb.items() if v),
            "total": len(michunggu_set()), "totalBulga": len(michunggu_bulga_set()),
            "memoField": MICHUNGGU_FIELD, "memoOnlyFor": "in25"}


@app.get("/api/commtype")
def api_commtype(mac: str = "", meterNo: str = ""):
    """모뎀맥 통신방식 자동판별 + 직접선택 옵션 목록. 프론트 step-mac에서 호출."""
    r = commtype_for(mac, meterNo)
    r["options"] = [{"v": v, "t": t} for v, t in COMM_SUFFIX_LABELS]
    return r


# ── 내 출고 모뎀 (자재관리 > 자재이력조회 > 출고, MOBMTL6000) ─────────────────
# 영준님 지시 2026-10-13: "맥 스캔할 때 이게 등록모뎀(내가 출고받은 모뎀)인지 아닌지 표시".
#   ★표시만 한다 — 저장·전송을 막지 않는다. 캐시가 없거나 조회가 실패하면 폰은 배지를 안 그린다.
#
# 원천: GET /ami/mob/mtl/mobMtl6000/selectList  radioVal=20(출고) … myMtrlYn=
#   행 FCTY_ID = 모뎀 MAC(11자리 012… / 12자리 hex), WRHSG_SHP_YMD = 출고일, MTRL_STS_CD = N1 신품·N2 재사용.
#   ★myMtrlYn(화면 라벨 '자재소유 여부')은 **빈값(전체)으로 받는다.** 실측 2026-10-13: 전체 1,046 =
#     Y 975 + N 71 로 정확히 갈린다. N 71건도 인수자(TKOVR_USER_ID)는 우리(273584)다 — 출고는 받았는데
#     지금 '소유'가 아닌 것(반납·이관 추정, 15건은 우리가 이미 시공등록). 그래서 출고 여부는 전체로 보고,
#     소유 여부는 `owned` 로 따로 실어 보낸다.
#   ★mob/mtl 은 mob/cst 와 다른 경로지만 같은 세션(JSESSIONID)으로 열린다(PM 실측).
#
# 이미 시공: 시공등록 목록(getMainList, workStep 25·28·29, 전 지사)의 MAC_MODEM 에 있으면 used=true.
#   ★기설(M1030)은 남의(기존) 모뎀에 합류한 것이라 거의 출고목록 밖이다(실측 285 중 1).
#   ★슬레이브는 awms 에 무조건 신설(M1010)로 나가지만 **마스터가 기설이면 그 MAC 은 남의 모뎀**이다.
#     통계·경고는 행 구분이 아니라 **그룹(같은 MAC)의 마스터 구분**으로 가른다(getMainList MODEM_DIV 10=마스터·20=슬레이브).
#     실측 2026-10-13: 마스터 신설 MAC 993 중 출고 804(81.0%, 6월 이후 87.1%) · 마스터 기설 278 중 1.
#
# MAC 비교 규칙: 구분자(공백·:·-·*)만 지우고 대문자 — **자릿수는 건드리지 않는다**(11·12 섞임, zfill 금지).
#   앱(normMac)이 저장하는 형태와 FCTY_ID 가 이미 같은 모양이라 그대로 맞는다.
#
# 갱신: 세션 pull/push 때 + 하루 1회(조회 때 24시간 지났으면) + POST /api/shipped/refresh.
#   '이미 시공' 목록은 30분 지나면 조회 때 다시 받는다(그날 등록분 반영). 둘 다 백그라운드라 조회를 안 붙잡는다.
SHIPPED_FILE = Path(__file__).resolve().parent / "shipped_cache.json"   # .gitignore (우리 자재 MAC 목록)
SHIPPED_URL = "https://awms.kdn.com/ami/mob/mtl/mobMtl6000/selectList"
SHIPPED_MAX_AGE = 24 * 3600
SHIPPED_USED_MAX_AGE = 30 * 60
SHIPPED_STS_NM = {"N1": "신품", "N2": "재사용", "S1": "수리", "S2": "불용"}
SHIPPED = {"ts": 0, "usedTs": 0, "rows": {}, "used": [], "recv": [], "ledger": [], "err": ""}
# rows   = '내 모뎀' 판정용 — 출고(20)+인계(40) 중 본인인계(장애 교체) 행·stock_exclude 를 뺀 것
# recv   = 재고 계산용 수령 행 전부 [{mac, regTs(ms), src 20|40, self}] — 기준점 이후 수령을 여기서 센다
# ledger = 장부에 한 번이라도 나온 MAC 전부(본인인계·제외 포함) — 오독 의심(장부에 없는 MAC 시공) 판정용
SHIPPED_ME = "273584"   # 본인 — 출고 인계자(HNDOVR_USER_ID)가 본인이면 장애 교체로 잡힌 행(실물 아님)
_SHIPPED_LOCK = threading.Lock()
_SHIPPED_BUSY = threading.Event()


# 따로 장부 — awms 자재에 없어 출고목록에 안 잡히는 내 실물 모뎀(IoT PLC 등, 영준님 2026-10-21).
# {batches:[{label, date YYYY-MM-DD, macs[], inBaseline}]}. inBaseline=true 는 10/16 실물 카운트에 이미 든 것.
OFFBOOK_FILE = Path(__file__).resolve().parent / "offbook_stock.json"   # .gitignore


def offbook_macs() -> dict:
    """MAC → {label, date, inBaseline}. 파일이 없거나 깨지면 빈 dict."""
    out = {}
    try:
        for bt in json.loads(OFFBOOK_FILE.read_text(encoding="utf-8")).get("batches", []):
            for m in bt.get("macs", []):
                out[shipped_norm(m)] = {"label": bt.get("label", ""), "date": bt.get("date", ""),
                                        "inBaseline": bool(bt.get("inBaseline"))}
    except Exception:
        pass
    return out


def shipped_norm(mac) -> str:
    """출고목록·시공목록·폰 입력 MAC 을 같은 모양으로. 구분자 제거 + 대문자, 자릿수 그대로."""
    return re.sub(r"[\s:\-*]", "", str(mac or "")).upper()


def _shipped_save():
    try:
        SHIPPED_FILE.write_text(json.dumps(SHIPPED, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def _shipped_load():
    try:
        SHIPPED.update(json.loads(SHIPPED_FILE.read_text(encoding="utf-8")))
    except Exception:
        pass


def _shipped_get_list(my_yn: str, radio: str = "20"):
    """자재이력조회(MOBMTL6000). radio 20=출고 탭 · 40=인계 탭(다른 작업자가 넘겨준 것)."""
    p = {"radioVal": radio, "vFclClCode": "", "vMtlCode": "", "vShpPurpCtt": "",
         "sortCd": "1", "searchVal": "", "myMtrlYn": my_yn}
    h = _headers()
    h["Referer"] = "https://awms.kdn.com/html/main/index.html?app=MOBMTL&menu=MOBMTL6000"
    r = requests.get(SHIPPED_URL, params=p, headers=h, timeout=30)
    if r.status_code != 200 or "json" not in r.headers.get("content-type", ""):
        raise RuntimeError(f"출고목록 HTTP {r.status_code} — 세션 만료 또는 서버 오류")
    arr = r.json()
    if not isinstance(arr, list):
        raise RuntimeError(f"출고목록 응답이 배열이 아님: {type(arr).__name__}")
    return arr


def _shipped_get_used(since: str):
    today = datetime.now(KST).strftime("%Y%m%d")
    p = {"FLAG": "M10", "DEPT1": CONFIG["DEPT1"], "DEPT2": "", "workStep": "25,28,29",
         "pPageNo": "1", "pRowCount": "20000", "strDate": since or "20260301", "endDate": today}
    r = requests.get(f"{AWMS}/getMainList", params=p, headers=_headers(), timeout=60)
    if r.status_code != 200 or "json" not in r.headers.get("content-type", ""):
        raise RuntimeError(f"getMainList HTTP {r.status_code}")
    d = r.json()
    rows = d if isinstance(d, list) else d.get("rows", d.get("list", []))
    return sorted({shipped_norm(x.get("MAC_MODEM")) for x in rows
                   if isinstance(x, dict) and shipped_norm(x.get("MAC_MODEM")) not in ("", "-")})


def shipped_refresh(full: bool = True, why: str = ""):
    """출고목록(full=True 일 때) + 이미 시공 목록을 다시 받는다. 실패하면 옛 캐시를 그대로 둔다."""
    if not SESSION.get("jsessionid"):
        return {"ok": False, "error": "세션 없음"}
    with _SHIPPED_LOCK:
        try:
            if full or not SHIPPED["rows"]:
                excl = stock_exclude()
                rows, recv, ledger = {}, [], set()
                for radio in ("20", "40"):
                    allr = _shipped_get_list("", radio)
                    not_owned = {shipped_norm(x.get("FCTY_ID")) for x in _shipped_get_list("N", radio)}
                    for x in allr:
                        k = shipped_norm(x.get("FCTY_ID"))
                        if not k:
                            continue
                        ledger.add(k)
                        # 출고 탭의 인계자가 본인 = 장애 교체 작업에 쓴 MAC 을 awms 가 1개 출고로 잡은 것(영준님 2026-10-16)
                        selfh = radio == "20" and str(x.get("HNDOVR_USER_ID") or "") == SHIPPED_ME
                        recv.append({"mac": k, "regTs": int(x.get("REG_DATE") or 0), "src": radio, "self": selfh})
                        if selfh or k in excl:
                            continue
                        if k in rows and rows[k]["owned"]:
                            continue   # 출고·인계 양쪽에 있으면 소유 행을 남긴다
                        rows[k] = {"ymd": str(x.get("WRHSG_SHP_YMD") or ""), "sts": str(x.get("MTRL_STS_CD") or ""),
                                   "owned": k not in not_owned, "src": radio}
                SHIPPED["recv"] = recv
                SHIPPED["ledger"] = sorted(ledger)
                SHIPPED["rows"] = rows
                SHIPPED["ts"] = int(time.time())
            since = min((v["ymd"] for v in SHIPPED["rows"].values() if v.get("ymd")), default="20260301")
            SHIPPED["used"] = _shipped_get_used(since)
            SHIPPED["usedTs"] = int(time.time())
            SHIPPED["err"] = ""
            _shipped_save()
            stock_compute(why)   # 재고는 같은 갱신에 얹는다(실패해도 출고목록 갱신은 살린다)
            n_used = len(set(SHIPPED["used"]) & set(SHIPPED["rows"]))
            print(f"[shipped] 갱신({why or '-'}) 출고 {len(SHIPPED['rows'])} · 시공등록 MAC {len(SHIPPED['used'])}"
                  f" · 출고 중 시공 {n_used}", flush=True)
            return {"ok": True, "total": len(SHIPPED["rows"]), "used": len(SHIPPED["used"]),
                    "shippedUsed": n_used, "ts": SHIPPED["ts"], "usedTs": SHIPPED["usedTs"]}
        except Exception as e:
            SHIPPED["err"] = f"{type(e).__name__}: {e}"
            print(f"[shipped] 갱신 실패({why or '-'}) — {SHIPPED['err']} (옛 캐시 유지)", flush=True)
            return {"ok": False, "error": SHIPPED["err"]}


def shipped_refresh_bg(full: bool = True, why: str = ""):
    """백그라운드 갱신 — 이미 돌고 있으면 건너뛴다(조회·세션 push 를 붙잡지 않는다)."""
    if _SHIPPED_BUSY.is_set():
        return
    _SHIPPED_BUSY.set()

    def _run():
        try:
            shipped_refresh(full, why)
        finally:
            _SHIPPED_BUSY.clear()
    threading.Thread(target=_run, daemon=True).start()


@app.get("/api/shipped/check")
def api_shipped_check(mac: str = ""):
    """MAC 하나가 내 출고 모뎀인가 · 이미 시공등록됐나.

    → {available, mac, norm, shipped, ymd, sts, stsNm, owned, used, total, ts, usedTs}
    ★available=false 면 폰은 배지를 그리지 않는다(캐시 없음 = 모름, '미출고' 아님).
    """
    now = time.time()
    if now - SHIPPED.get("ts", 0) > SHIPPED_MAX_AGE:
        shipped_refresh_bg(True, "하루 경과")
    elif now - SHIPPED.get("usedTs", 0) > SHIPPED_USED_MAX_AGE:
        shipped_refresh_bg(False, "시공목록 30분 경과")
    k = shipped_norm(mac)
    if not SHIPPED.get("rows"):
        return {"available": False, "mac": mac, "norm": k, "error": SHIPPED.get("err", "")}
    row = SHIPPED["rows"].get(k)
    if not row:
        ob = offbook_macs().get(k)
        if ob:   # awms 에 없지만 내 실물 — [출고] 로 그리고 '따로 장부' 라고 적는다(신설 경고 안 뜸)
            row = {"ymd": ob["date"].replace("-", ""), "sts": "OFFBOOK", "owned": True}
    return {"available": True, "mac": mac, "norm": k, "shipped": bool(row),
            "ymd": (row or {}).get("ymd", ""), "sts": (row or {}).get("sts", ""),
            "stsNm": "awms 미등록 · 따로 장부" if (row or {}).get("sts") == "OFFBOOK"
                     else SHIPPED_STS_NM.get((row or {}).get("sts", ""), ""),
            "owned": bool(row and row.get("owned")),
            "used": k in set(SHIPPED.get("used") or []),
            "total": len(SHIPPED["rows"]), "ts": SHIPPED.get("ts", 0), "usedTs": SHIPPED.get("usedTs", 0)}


@app.post("/api/shipped/refresh")
def api_shipped_refresh():
    """수동 갱신 — 기다렸다가 결과를 돌려준다."""
    return shipped_refresh(True, "수동")


# ── 내 모뎀 재고 (실물 기준점 + 이후 수령 − 이후 시공) ─────────────────────
# 정본 로직 = scripts/my_stock.py from_baseline() 을 그대로 옮긴 것. 원리 research/material_stock_mechanism_20261015.md
# 장부(출고목록)는 실물과 맞출 수 없다(박스 오등록·등록 때 MAC 오독·장부 밖 IoT-PLC AE) → 영준님이 한 번 실물을 세고
# (stock_baseline.json) 그 뒤로는 차이만 계산한다:
#   + 기준 이후 수령 = 출고(20)·인계(40) 의 REG_DATE > 기준 ts. 출고 중 인계자=본인 행(장애 교체분)은 뺀다
#   − 기준 이후 시공 = getMainList 마스터(MODEM_DIV 10) 중 신설·교체(M1010/M1020), **계기당 1회**
#     (MAC 정정 재전송 시 옛 행이 KDN 삭제 전까지 남아 이중 차감되는 것을 막는다)
#   ★DEPT2='' 로 전 지사 + 기타·기타2(9999)·구좌 까지 한 번에 온다(실측 2026-10-16: 6월분 1,008 = 지사별 13개 합 1,008).
#     7개 지사만 보면 9999 기타2 등록분이 빠진다.
# 갱신 = 출고목록 갱신(shipped_refresh)에 얹혀 돈다 → 세션 pull/push(로그인) 때마다 + 조회 때 30분 경과 시.
STOCK_BASELINE_FILE = Path(__file__).resolve().parent / "stock_baseline.json"   # .gitignore — 영준님 실물 카운트
STOCK_EXCLUDE_FILE = Path(__file__).resolve().parent / "stock_exclude.json"     # .gitignore — 장부엔 내 것, 실물 없음
STOCK_FILE = Path(__file__).resolve().parent / "stock_cache.json"               # .gitignore
STOCK_TYPE_FILE = Path(__file__).resolve().parent / "stock_type_override.json"  # .gitignore — 실물 라벨로 확정한 AE/E
STOCK_MAX_AGE = 30 * 60
STOCK = {"ts": 0, "err": ""}
_STOCK_DB = Path(__file__).resolve().parents[2] / "data" / "ami.db"   # 전 작업자 시공 이력(modem_work_all) — AE/E 판정용
_STOCK_KIND_CACHE = {}

STOCK_AMIGO = ("012497", "012498", "012536", "012642")
STOCK_GTYPE = ("012540", "012545", "012556")
# 영준님 자재수령 양식 순서(2026-10-15). 실물은 LTE AE·E 를 한 줄로 센다(MAC 으로 못 가른다).
STOCK_FORMAT = ["LTE 모뎀(AMIGO)", "LTE 모뎀(AE·E타입)", "LTE 모뎀(G타입)", "PLC모뎀(AE타입)", "PLC모뎀(E 타입)",
                "PLC모뎀(AMIGO)", "IotPLC모뎀(AE타입)", "IotPLC모뎀(E 타입)", "IotPLC모뎀(AMIGO)",
                "HPGP모뎀(AE타입)", "HPGP모뎀(G타입)"]


def stock_exclude() -> dict:
    try:
        return {shipped_norm(k): v for k, v in
                json.loads(STOCK_EXCLUDE_FILE.read_text(encoding="utf-8")).get("macs", {}).items()}
    except Exception:
        return {}


def _stock_type_override() -> dict:
    try:
        return {shipped_norm(k): v.get("type") for k, v in
                json.loads(STOCK_TYPE_FILE.read_text(encoding="utf-8")).get("macs", {}).items()}
    except Exception:
        return {}


def _stock_history_type(m: str):
    """같은 7자리 접두의 전 작업자 마스터 시공 다수결로 AE/E. 외장형연결장치=Y 인 Adv-E 는 E(어댑터).
    실물 라벨로 확정한 MAC(stock_type_override.json)이 있으면 그게 이긴다 — 재사용 LTE 는 접두가 섞인다."""
    t = _stock_type_override().get(m)
    if t:
        return t
    if m[:7] in _STOCK_KIND_CACHE:
        return _STOCK_KIND_CACHE[m[:7]]
    t = None
    try:
        import sqlite3
        c = sqlite3.connect(f"file:{_STOCK_DB}?mode=ro", uri=True)
        e = ae = 0
        for mt, conn, n in c.execute(
                "SELECT 계기유형, 외장형연결장치, count(*) FROM modem_work_all WHERE mac_norm LIKE ? "
                "AND 모뎀유형='마스터' GROUP BY 1, 2", (m[:7] + "%",)):
            if mt == "E-type" or (mt == "Adv-E" and conn == "Y"):
                e += n
            elif mt == "Adv-E":
                ae += n
        c.close()
        if e + ae >= 5:
            t = "E" if e / (e + ae) >= 0.6 else ("AE" if ae / (e + ae) >= 0.6 else None)
    except Exception:
        t = None
    _STOCK_KIND_CACHE[m[:7]] = t
    return t


def stock_kind(m: str) -> str:
    """MAC → 모뎀 종류(my_stock.py kind() 그대로). PLC 세대는 DCU 차수: E0AEED·847207B/C/D = KS-PLC(1~4차),
    8472070·847207E·AC5E8C = IoT-PLC(5~6차). 44B433·0014B0 = HPGP."""
    if m.startswith("012"):
        if m[:6] in STOCK_AMIGO:
            return "LTE 모뎀(AMIGO)"
        if m[:6] in STOCK_GTYPE:
            return "LTE 모뎀(G타입)"
        t = _stock_history_type(m)
        return f"LTE 모뎀({t}타입)" if t else "LTE 모뎀(AE·E 확인)"
    if m.startswith("AC5E8C"):
        return "IotPLC모뎀(AMIGO)" if m[6:8] == "B0" else "IotPLC모뎀(AE타입)"
    if m.startswith("8472070"):
        return "IotPLC모뎀(E 타입)"
    if m.startswith("847207E"):
        return f"IotPLC모뎀({_stock_history_type(m) or 'AE·E 확인'} 타입)"
    if m.startswith("E0AEED"):
        return "PLC모뎀(AE타입)"
    if m.startswith(("847207B", "847207C", "847207D")):
        return f"PLC모뎀({_stock_history_type(m) or 'AE·E 확인'} 타입)".replace("(AE 타입)", "(AE타입)")
    if m.startswith(("44B433", "0014B0")):
        return "HPGP모뎀(AE타입)"
    return "미분류 " + m[:7]


def stock_bucket(k: str) -> str:
    return "LTE 모뎀(AE·E타입)" if k.startswith("LTE 모뎀(AE") or k == "LTE 모뎀(E타입)" else k


def _stock_save():
    try:
        STOCK_FILE.write_text(json.dumps(STOCK, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def _stock_meter_had_master_before(meter: str, ts_ms: int) -> bool:
    """이 계기에 기준점 이전에 등록된 마스터 행이 있으면 True(= 정정 재저장). 계기번호 검색, 올해 전체."""
    if not meter:
        return False
    cache = _STOCK_PRIOR.get(meter)
    if cache is not None:
        return cache
    p = {"FLAG": "M10", "DEPT1": CONFIG["DEPT1"], "DEPT2": "", "searchKeyword": meter, "sortKey": "0",
         "workStep": "25,28,29", "pPageNo": "1", "pRowCount": "50", "strDate": "20260101",
         "endDate": datetime.now(KST).strftime("%Y%m%d")}
    try:
        r = requests.get(f"{AWMS}/getMainList", params=p, headers=_headers(), timeout=30)
        if r.status_code != 200 or "json" not in r.headers.get("content-type", ""):
            return False   # ★실패 응답은 캐시하지 않는다 — 다음 계산 때 다시 묻는다(2026-10-19 감사)
        d = r.json()
        rows = d if isinstance(d, list) else d.get("rows", d.get("list", []))
        # 정정 재저장 = 기준점 이전에 같은 계기의 신설(M1010) 마스터 행이 있다. 기설·교체 행은 해당 없음.
        hit = any(isinstance(x, dict) and x.get("INSTR_NUM") == meter and x.get("MODEM_DIV") == "10"
                  and x.get("WORK_DIV") == "M1010" and (x.get("REG_DATE") or 0) <= ts_ms for x in rows)
    except Exception:
        return False
    _STOCK_PRIOR[meter] = hit
    return hit


_STOCK_PRIOR: dict = {}



def stock_compute(why: str = ""):
    """SHIPPED(recv·ledger) + 기준점 이후 getMainList 로 재고를 다시 센다. 실패하면 옛 결과 유지."""
    from collections import defaultdict
    try:
        b = json.loads(STOCK_BASELINE_FILE.read_text(encoding="utf-8"))
    except Exception as e:
        STOCK.update(err=f"기준점 파일 없음/깨짐: {e}")
        return
    try:
        ts = int(b["ts"]) * 1000
        excl = stock_exclude()
        stock = defaultdict(int, b["counts"])
        got = []
        for r in SHIPPED.get("recv") or []:
            if r["regTs"] > ts and not r["self"] and r["mac"] not in excl:
                k = stock_kind(r["mac"])
                stock[stock_bucket(k)] += 1
                got.append({"mac": r["mac"], "kind": k, "regTs": r["regTs"], "src": "출고" if r["src"] == "20" else "인계"})
        # 따로 장부(awms 미등록 실물) — 출고목록에 영영 안 나오므로 여기서 더한다. 기준점에 든 묶음은 빼고.
        gotm = {g["mac"] for g in got}
        for m, ob in offbook_macs().items():
            if ob["inBaseline"] or m in gotm or m in excl:
                continue
            k = stock_kind(m)
            stock[stock_bucket(k)] += 1
            got.append({"mac": m, "kind": k, "regTs": 0, "src": "따로 장부"})
        d0 = datetime.fromtimestamp(int(b["ts"]), KST).strftime("%Y%m%d")
        today = datetime.now(KST).strftime("%Y%m%d")
        p = {"FLAG": "M10", "DEPT1": CONFIG["DEPT1"], "DEPT2": "", "searchKeyword": "", "sortKey": "0",
             "workStep": "25,28,29", "pPageNo": "1", "pRowCount": "5000", "strDate": d0, "endDate": today}
        resp = requests.get(f"{AWMS}/getMainList", params=p, headers=_headers(), timeout=60)
        if resp.status_code != 200 or "json" not in resp.headers.get("content-type", ""):
            raise RuntimeError(f"getMainList HTTP {resp.status_code}")
        d = resp.json()
        rows = d if isinstance(d, list) else d.get("rows", d.get("list", []))
        seen, used, dup = set(), [], []
        for r in sorted((x for x in rows if isinstance(x, dict)), key=lambda x: x.get("REG_DATE") or 0):
            m = shipped_norm(r.get("MAC_MODEM"))
            if (r.get("REG_DATE") or 0) <= ts or r.get("MODEM_DIV") != "10" or r.get("WORK_DIV") not in ("M1010", "M1020"):
                continue
            key = r.get("INSTR_NUM")
            if key in seen:
                dup.append({"mac": m, "meter": key, "workDate": r.get("WORK_DATE") or ""})
                continue
            seen.add(key)
            # 교체(M1020)는 새 모뎀을 쓰므로 항상 차감한다 — 예전에 우리가 시공한 계기를 장애 리스트에서 교체해도 빠져야 한다.
            if r.get("WORK_DIV") != "M1020" and _stock_meter_had_master_before(key, ts):
                # MAC 정정 재저장(옛 오기 행이 기준점 전에 있음) — 새로 쓴 모뎀이 아니다. 실측 2026-10-16:
                # 4그룹 재저장 마스터 4개가 시공으로 빠져 143 → 139 가 됐다.
                dup.append({"mac": m, "meter": key, "workDate": r.get("WORK_DATE") or "", "why": "정정 재저장"})
                continue
            k = stock_kind(m)
            stock[stock_bucket(k)] -= 1
            used.append({"mac": m, "kind": k, "meter": key, "workDate": r.get("WORK_DATE") or "",
                         "workDiv": r.get("WORK_DIV")})
        ledger = set(SHIPPED.get("ledger") or [])
        odd = [u for u in used if u["mac"] not in ledger and not u["mac"].startswith("AC5E8CA")]
        order = STOCK_FORMAT + sorted(set(stock) - set(STOCK_FORMAT))
        STOCK.clear()
        STOCK.update({
            "ts": int(time.time()), "err": "",
            "counts": [{"name": k, "n": stock[k]} for k in order if stock.get(k)],
            "total": sum(stock.values()),
            "baselineTs": int(b["ts"]), "baselineTotal": sum(b["counts"].values()),
            "receivedSince": got, "usedSince": used, "dupSkipped": dup, "misreadSuspects": odd,
        })
        _stock_save()
        print(f"[stock] 재고({why or '-'}) {STOCK['total']}개 = 기준 {STOCK['baselineTotal']} + 수령 {len(got)}"
              f" − 시공 {len(used)}" + (f" · ★오독의심 {len(odd)}" if odd else "")
              + (f" · 재등록 {len(dup)}" if dup else ""), flush=True)
    except Exception as e:
        STOCK["err"] = f"{type(e).__name__}: {e}"
        print(f"[stock] 계산 실패({why or '-'}) — {STOCK['err']} (옛 결과 유지)", flush=True)


@app.get("/api/stock")
def api_stock():
    """내 모뎀 재고 → {counts:[{name,n}](자재수령 양식 순서), total, baselineTs, baselineTotal, ts,
    receivedSince[], usedSince[], dupSkipped[], misreadSuspects[], err}. 30분 지났으면 백그라운드로 다시 받는다."""
    if time.time() - max(STOCK.get("ts", 0), 0) > STOCK_MAX_AGE:
        shipped_refresh_bg(True, "재고 30분 경과")
    return {"available": bool(STOCK.get("counts")), **STOCK}


def _stock_load():
    try:
        STOCK.update(json.loads(STOCK_FILE.read_text(encoding="utf-8")))
    except Exception:
        pass


_stock_load()
_shipped_load()   # 재기동 시 디스크 캐시 복원 — 세션이 없어도 마지막 목록으로 배지를 그린다


# ── awms 등록 확인 (saveAct 직후 검증) ──────────────────────────────────
@app.post("/api/verify")
def api_verify(body: dict = Body(...)):
    """saveAct result:1 직후 awms getMainList 재조회로 실제 등록 여부 확인.
    body = {"meterNos": ["11자리",...], "mac": "...", "date": "YYYYMMDD"(옵션, 없으면 오늘 KST)}
    return {"verified": bool, "found": [...], "missing": [...], "rows_checked": N}
           또는 {"verified": false, "error": "..."}
    """
    import datetime
    from zoneinfo import ZoneInfo

    meter_nos = body.get("meterNos", [])
    if not meter_nos:
        raise HTTPException(400, "meterNos 필수")

    # 날짜 결정: 파라미터 없으면 KST 오늘
    date_str = str(body.get("date", "") or "").strip()
    if date_str:
        # 입력값 유효성 간단 검사
        if not re.match(r'^\d{8}$', date_str):
            raise HTTPException(400, "date 형식 오류 — YYYYMMDD(8자리)")
    else:
        date_str = datetime.datetime.now(ZoneInfo("Asia/Seoul")).strftime("%Y%m%d")

    # 계기번호 정규화: zfill(11) + strip
    def _norm(mid: str) -> str:
        return str(mid or "").strip().zfill(11)

    want_mac = shipped_norm(body.get("mac", ""))
    req_norms = [_norm(m) for m in meter_nos if str(m or "").strip()]
    if not req_norms:
        raise HTTPException(400, "유효한 계기번호 없음")

    # 조회 날짜창: date 명시 시 단일일 / 미지정(일상 큐올림) 시 최근 3일.
    #   getMainList strDate~endDate는 WORK_DATE(작업일) 기준인데 awms 서버 배정일이 등록일과
    #   다를 수 있어(날짜경계·예약), 오늘 하루만 보면 등록됐는데 누락되던 오판 방지.
    explicit_date = bool(str(body.get("date", "") or "").strip())
    if explicit_date:
        start_str = end_str = date_str
    else:
        _today = datetime.datetime.now(ZoneInfo("Asia/Seoul"))
        start_str = (_today - datetime.timedelta(days=2)).strftime("%Y%m%d")
        end_str = _today.strftime("%Y%m%d")

    # getMainList 조회 (기존 _headers() 세션 재사용)
    params = {
        "FLAG": "M10",
        "DEPT1": CONFIG["DEPT1"],
        "DEPT2": CONFIG["DEPT2"],
        "workStep": "25,28,29",
        "pPageNo": "1",
        "pRowCount": "5000",
        "strDate": start_str,
        "endDate": end_str,
    }

    # awms 반영지연(saveAct result:1 직후 DB 미반영) 대비 — 2초 간격 최대 3회 재조회,
    #   요청 계기가 전부 확인되면 조기 종료([[awms_queue_getdetail_cha_bug]] 대기+재시도 패턴).
    registered = set()
    rows_checked = 0
    for attempt in range(3):
        try:
            r = requests.get(f"{AWMS}/getMainList", params=params, headers=_headers(), timeout=30)
        except Exception as e:
            if attempt < 2:
                time.sleep(2); continue
            return JSONResponse({"verified": False, "error": f"getMainList 요청 실패: {e}"})
        if r.status_code != 200 or "json" not in r.headers.get("content-type", ""):
            if attempt < 2:
                time.sleep(2); continue
            return JSONResponse({"verified": False, "error": f"getMainList HTTP {r.status_code} — 세션 만료 또는 서버 오류"})
        try:
            data = r.json()
        except Exception as e:
            if attempt < 2:
                time.sleep(2); continue
            return JSONResponse({"verified": False, "error": f"응답 JSON 파싱 실패: {e}"})
        rows = data if isinstance(data, list) else data.get("rows", data.get("list", []))
        if not isinstance(rows, list):
            if attempt < 2:
                time.sleep(2); continue
            return JSONResponse({"verified": False, "error": f"getMainList 응답 구조 미상: {list(data.keys()) if isinstance(data, dict) else type(data).__name__}"})
        rows_checked = len(rows)
        # ★mac 이 오면 계기번호+모뎀맥이 둘 다 맞는 행만 센다 — MAC 정정 재전송이 반영 안 됐는데 옛 행 때문에
        #   "등록 확인"이 되던 오판 방지(2026-10-19 감사). mac 없으면 종전처럼 계기번호만.
        registered |= {_norm(row.get("INSTR_NUM", "")) for row in rows if isinstance(row, dict)
                       and (not want_mac or shipped_norm(row.get("MAC_MODEM")) == want_mac)}
        if all(m in registered for m in req_norms):
            break
        if attempt < 2:
            time.sleep(2)

    found = [m for m in req_norms if m in registered]
    missing = [m for m in req_norms if m not in registered]

    return {
        "verified": len(missing) == 0,
        "found": found,
        "missing": missing,
        "rows_checked": rows_checked,
    }


# 정적 UI (마지막에 마운트)
app.mount("/", StaticFiles(directory=str(WWW), html=True), name="www")
