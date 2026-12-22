#!/usr/bin/env python3
"""End-of-day check of my awms registrations — rule verdicts, no LLM (영준님 2026-10-16, rules 2026-11-14).

    python3 scripts/cst_daily_check.py             # today (KST)
    python3 scripts/cst_daily_check.py 20261113    # a given day
    python3 scripts/cst_daily_check.py --no-ocr    # skip photo OCR (meter slot 5 / MAC slot 4)
    python3 scripts/cst_daily_check.py --json-out /tmp/relay/cst_check/x.json
    (tests: --rows-file / --detail-file / --ws-file / --unable-file — offline inputs)

Needs a live awms session (아미큐 맥세션) unless the offline inputs are given (--rows-file,
--detail-file, --ws-file — tests only). Everything is fetched fresh on every run, except getDetail of
sent rows (WORK_STEP 29 — awms does not let them change): those are kept in a permanent per-account cache
~/.ami-cst-archive/detail_cache/<USER_ID>.json (outside the repo, small fields only). 25/28 rows are always
fetched again. getDetail is asked only where it is needed — slaves (분기) and the suspicious items whose
photo is read (영준님 2026-11-16, 67s -> see the speed order).

Result = traffic light. 초록 = numbers only, nothing to do. 노랑 = a person looks (photo attached).
빨강 = fix it (a 'todo' sentence). Console + JSON (default /tmp/relay/cst_check/<day>.json, outside
data/ — the next step shows it on the 아미큐 screen).

★Rules are single-source: MAC format / 통신방식 suffix / 계기유형 / slave BUNGI come from
  cst-input/backend/cst_rules.py (the same functions the backend uses to build saveAct). Material
  type comes from scripts/my_stock.py kind(). Do not copy either here.

Checks (영준님 checklist 2026-11-14)
 1. awms rows of the day, grouped by modem MAC. The base is awms (영준님 2026-10-21); the 아미큐
    archive only tags the source and supplies photos.
    - 신설 M1010: MAC in my 출고 ledger / off-book ledger and owned; master MB_REG_CNT = meters bound
      to it (all dates); every slave WORK_DIV M1010; slave MAC = its master's MAC; PLC/K-DCU DCU_ID.
      Not red: slaves added on another day to an existing master (sometimes the 대표계기 itself is
      entered as a slave so the master is not re-registered). Same MAC on two masters = 노랑.
    - 기설 M1030: MAC format (cst_rules.mac_format_error) and kind() known; a MAC still unused in my
      own stock = '신설인데 기설로' 빨강; MAC photo OCR only for a suspicious 기설 MAC (below).
    - 교체 M1020: registered by 영준님 by hand — out of the new-install rules, counted only.
    - meter number: law ^[0-9A-Z]{2}[0-9]{9}$, type code (3-4th digits) in the cst_rules table,
      in a map list, 지사 = list 지사. An out-of-list meter = 노랑 '지도 없음', display only (영준님
      2026-11-16 "추가계기들(지도에 없는)은 표시만" — supersedes the 2026-11-14 "지도 없음 -> 5번 OCR").
    - 계기유형 INST_M / 통신방식 INST_S / slave BUNGI vs what the backend would have sent = 빨강.
 2. Map: places I marked complete that day vs awms, same list only. 개별불가 memo number found in
    awms = resolved; memo one digit off an awms number = 노랑 '메모 오타 의심'.
    영준님 3 rules (2026-11-14): list meter in awms = pass (no photo read) / out-of-list meter in awms =
    노랑 '지도 없음' (display only) / list place complete but a list meter not in awms = 빨강 '누락' (even
    when out-of-list meters were registered there — 신수동 275-1).
 2c. Map 불가 ↔ awms 설치불가 (영준님 2026-11-24): every map 완료·불가 must be in awms — 완료 = 설치 등록 (2),
    불가 = 설치불가 등록 (MOBCST2000 selectList, this year, mine). My places marked 불가 that day (place fail ->
    every list meter there / 개별불가 failedMeters -> that meter) not in awms 설치불가 = 빨강 '설치불가 등록 누락';
    map 불가 but in awms 설치 (getMainList) = 빨강 (2b, was 노랑); in awms 설치불가 that day but not 불가 on the map
    (anyone's state, archive lists included — the index carries them) = 노랑. awms-only 설치 = 추가계기, as before.
 3. Photo OCR with our engine (Apple Vision; Google Vision is not used) — suspicious items only, nothing is
    downloaded pre-emptively (영준님 2026-11-16): meter number on slot 5 for a typo candidate (an
    out-of-list meter one character off a list meter that awms does not have) and for a meter number
    whose format or type code is wrong; MAC on slot 4 for a 기설 MAC with a format error or found in
    neither my 출고 ledger nor an earlier awms row, and for a 신설 MAC outside both ledgers. Confusable
    letters are folded (B=8 O=0 S=5 D=0 I=1) and a miss is read again at 2x, then the barcode on the
    photo (zbarimg) — 노랑 only when the original read, the 2x read and the barcode all disagree.
 4. Material (today only): today's use by type (신설 masters, kind()) + stock, and
    previous check stock - used + received = now per type.
"""
import argparse
import base64
import datetime
import glob
import json
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
MAIN = Path("/Users/woodelight/Projects/ami-work")
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "cst-input/backend"))
import awms_cst_detail as A  # noqa: E402
import cst_rules as R  # noqa: E402
import my_stock as MS  # noqa: E402
from my_stock import kind  # noqa: E402

KST = ZoneInfo("Asia/Seoul")
ARCHIVE = Path.home() / ".ami-cst-archive"
BACKEND = "http://127.0.0.1:8766"
WS_URL = ("https://ami-work-1c49a-default-rtdb.asia-southeast1.firebasedatabase.app"
          "/workStatus/charger4eleccar.json")
ME = "우영준"


def _ws_authed(url):
    """workStatus needs auth once the 2026-11-20 rules are live (scripts/fb_rest.py)."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from fb_rest import authed
    return authed(url)
DEPT_NM = {"3600": "마포용산", "3500": "서대문은평", "7793": "서울본부직할", "3100": "광진성동",
           "3400": "노원도봉", "4080": "강북성북", "3000": "동대문중랑"}
DIV_NM = {"M1010": "신설", "M1020": "교체", "M1030": "기설"}
METER_LAW = re.compile(r"^[0-9A-Z]{2}[0-9]{9}$")
FOLD = str.maketrans({"B": "8", "O": "0", "S": "5", "D": "0", "I": "1"})
# workStatus key namespace -> stats-site-index list code ('' = 실효; old completions are 'a')
#   ★레지스트리에서 만든다(2026-11-10). 2026-11-12 부터 리스트마다 자기 키('미조치' -> c, '미조치lte' -> l).
#     plainKey(실효·완료아카이브)는 ''.
#   ★11/10~11/12 엔 미조치(lte) 도 '주소|미조치' 를 썼다 — 그 사이 날짜를 다시 검사하면 옛 키가 lte 개소일 수 있어
#     미조치에서 못 찾으면 lte 를 본다(PRE_SPLIT_FALLBACK).
from datasets import DATASETS as _REG, status_category as _scat  # noqa: E402
NS_LIST = {}
for _d in _REG:
    if _d.get("category") and _d.get("source") != "workStatus":
        NS_LIST.setdefault("" if _d.get("plainKey") else _scat(_d), []).append(_d["code"])
NS_LIST = {k: tuple(v) for k, v in NS_LIST.items()}
PRE_SPLIT_FALLBACK = {"미조치": ("l",)}


def local(rel):
    """gitignored local files live only in the main checkout — read them from there in a worktree."""
    p = ROOT / rel
    return p if p.exists() else MAIN / rel


def fold(s):
    return re.sub(r"[^0-9A-Z]", "", str(s or "").upper()).translate(FOLD)


def one_off(a, b):
    return len(a) == len(b) and sum(x != y for x, y in zip(a, b)) == 1


def comm_name(inst_s):
    return R._COMM_LABEL.get(str(inst_s or "")[-2:], str(inst_s or "")[-2:] or "없음")


# ── result ────────────────────────────────────────────────────────────────────
class Report:
    def __init__(self):
        self.items = []

    def add(self, level, sec, msg, todo="", photos=(), **ctx):
        self.items.append({"level": level, "sec": sec, "msg": msg, "todo": todo,
                           "photos": [str(p) for p in photos if p], **ctx})

    def of(self, level):
        return [x for x in self.items if x["level"] == level]


# ── inputs ────────────────────────────────────────────────────────────────────
def fetch_rows(day):
    h = A.headers()
    return A.get(f"getMainList?FLAG=M10&DEPT1=3970&DEPT2=&searchKeyword=&sortKey=0&workStep=25,28,29"
                 f"&pPageNo=1&pRowCount=20000&strDate={day[:4]}0101&endDate={day}", h) or []


def fetch_unable(day):
    """awms 설치불가 (MOBCST2000) this year up to the day — mine only (radioVal=M). vStepArr is required (0 rows without).
    WORK_DATE = unix ms, meter = INSTR_NUM, reason = UNABLE_DETAIL code."""
    h = dict(A.headers(), Referer="https://awms.kdn.com/service/ami/html/index.html?app=MOBCST&menu=MOBCST2000")
    url = (f"https://awms.kdn.com/ami/mob/cst/mobCst2000/selectList?radioVal=M&dept=&sortCd=0&strDate={day[:4]}0101"
           f"&endDate={day}&vStepArr=25,28,29&searchVal=&pPageNo=1&pRowCount=20000&DEPT1=3970")
    with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=120) as r:
        ctype, body = r.headers.get("content-type", ""), r.read()
    if "json" not in ctype:
        sys.exit(f"★awms 설치불가 조회 실패 — 세션 만료로 보인다(content-type={ctype})")
    return json.loads(body) if body else []


def unable_day(r):
    v = r.get("WORK_DATE")
    if isinstance(v, (int, float)) or str(v).isdigit():
        return datetime.datetime.fromtimestamp(int(v) / 1000, KST).strftime("%Y%m%d")
    return re.sub(r"[^0-9]", "", str(v or ""))[:8]


def fetch_ship(refresh):
    if refresh:
        try:  # refresh the 출고 ledger cache the badge uses
            urllib.request.urlopen(urllib.request.Request(f"{BACKEND}/api/shipped/refresh", method="POST"),
                                   timeout=120).read()
        except Exception as e:
            print(f"[주의] 출고목록 갱신 실패 — 옛 캐시로 본다: {e}")
    return json.loads(local("cst-input/backend/shipped_cache.json").read_text())


def offbook():
    """MAC -> batch label, from the off-book ledger (awms-unregistered stock, gitignored)."""
    try:
        out = {}
        for bt in json.loads(local("cst-input/backend/offbook_stock.json").read_text()).get("batches", []):
            for m in bt.get("macs", []):
                out[re.sub(r"[\s:\-*]", "", m).upper()] = bt.get("label", "")
        return out
    except Exception:
        return {}


def list_index():
    idx = defaultdict(list)
    for r in json.loads((ROOT / "data/stats-site-index.json").read_text()):
        idx[r["계기번호"]].append(r)
    return idx


# ── getDetail cache ───────────────────────────────────────────────────────────
#   ★보낸 행(WORK_STEP 29)은 awms 가 수정을 막으므로 한 번 받으면 끝(영준님 2026-11-16 승인). 25/28 은 바뀔 수 있어 매번 받는다.
#   KDN 이 지운 행은 getMainList 에 안 나올 뿐이라 정리하지 않는다. 고객 자료라 레포 밖에 둔다.
#   ★폰 헬퍼 작업 검사(awms-bridge-inject.js wcDetails)도 같은 규칙 — IndexedDB, 계정마다 따로.
CACHE_DIR = ARCHIVE / "detail_cache"
CACHE_FIELDS = ("BUNGI", "ATCH_FILE_ID_3", "ATCH_FILE_ID_4", "ATCH_FILE_ID_5", "ATCH_FILE_ID_6", "WORK_STEP")


def cache_key(r):
    return f"{r.get('BUSI_NUM') or ''}|{r.get('INSTR_NUM') or ''}|{(r.get('MAC_MODEM') or '').upper()}"


def slim(d):
    return {f: d[f] for f in CACHE_FIELDS if f in d}


def user_id(rows):
    """The session account = the worker on my own rows (getMainList returns only mine)."""
    c = Counter(str(r.get("WORKER1_SEQ") or "") for r in rows if r.get("WORKER1_SEQ"))
    return c.most_common(1)[0][0] if c else ""


class DetailCache:
    def __init__(self, uid, root=None):
        self.path = (root or CACHE_DIR) / f"{uid or 'unknown'}.json"
        self.dirty = False
        self.hits = self.fetched = 0
        try:
            self.data = json.loads(self.path.read_text())
        except Exception:
            self.data = {}

    def get(self, r):
        if str(r.get("WORK_STEP") or "") != "29":
            return None
        return self.data.get(cache_key(r))

    def put(self, r, d):
        if (str(r.get("WORK_STEP") or "") == "29" and str(d.get("WORK_STEP") or "29") == "29"
                and "_err" not in d and d):
            self.data[cache_key(r)] = slim(d)
            self.dirty = True

    def save(self):
        if not self.dirty:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, ensure_ascii=False))
            tmp.replace(self.path)
            self.dirty = False
        except Exception as e:
            print(f"[주의] 상세 캐시 저장 실패: {e}")


def fetch_details(rows, cache=None):
    """INSTR_NUM -> getDetail row (BUNGI, ATCH_FILE_ID_3..6). Read-only GET; sent rows come from the cache."""
    out, todo, seen = {}, [], set()
    for r in rows:
        k = cache_key(r)
        if k in seen:
            continue
        seen.add(k)
        c = cache.get(r) if cache else None
        if c is not None:
            out[r["INSTR_NUM"]] = dict(c)
            cache.hits += 1
        else:
            todo.append(r)
    if not todo:
        return out
    h = A.headers()

    def one(r):
        try:
            d = A.detail(r, h)
            return r, (d[0] if isinstance(d, list) and d else (d or {}))
        except Exception as e:
            return r, {"_err": str(e)[:120]}
    with ThreadPoolExecutor(6) as ex:
        for r, d in ex.map(one, todo):
            out[r["INSTR_NUM"]] = d
            if cache:
                cache.fetched += 1
                cache.put(r, d)
    if cache:
        cache.save()
    return out


def archive_jobs(day):
    return [(Path(f).parent, json.load(open(f))) for f in sorted(glob.glob(str(ARCHIVE / day / "*/job.json")))]


def archive_photo_map(jobs):
    """(meter, slot) -> archive photo path, from the latest successful send."""
    out = {}
    for f, j in jobs:
        for s in j.get("sent", []):
            if not s.get("ok"):
                continue
            for slot, name in (s.get("photos") or {}).items():
                if (f / name).exists():
                    out[(s.get("meterNo"), str(slot))] = f / name
    return out


# ── 뒷자리 2자리 중복 ─────────────────────────────────────────────────────────
#   ★폰 헬퍼 작업 검사(awms-bridge-inject.js wcSuffixDups)와 같은 규칙 — 고치면 둘 다, scripts/test_helper_workcheck.py 가 대조.
#   한 모뎀 = 마스터 + 그 마스터에 묶인 행(모든 날짜, MB_METER_ID) + 오늘 행.
#   비교 대상 = getDetail 실제 분기가 0.5(485선 연결)인 슬레이브끼리만 — 아미고 포함, 무선·못 읽은 것은 뺀다.
#   마스터는 그 계기에 모뎀을 직접 꽂은 것이라 분기가 없어 비교에서 뺀다(영준님 2026-11-16). 맵 상세의 끝 2자리 중복 표시(js/detail.js)와 같은 끝 2자리.
#   오늘 행이 하나라도 낀 중복만 낸다.
def group_members(master, rs, rows, mac):
    out = {}
    if master:
        out[master["INSTR_NUM"]] = master
        for r in rows:
            if (r.get("MAC_MODEM") or "").upper() == mac and r.get("MB_METER_ID") == master["INSTR_NUM"]:
                out.setdefault(r["INSTR_NUM"], r)
    for r in rs:
        out.setdefault(r["INSTR_NUM"], r)
    return list(out.values())


def wired(r, master, exp_suffix, details):
    """True = 비교 대상(분기 0.5 슬레이브), False = 아님(마스터·무선 등), None = 분기를 못 읽음.
    ★슬레이브는 awms 에 실제 들어간 분기(getDetail BUNGI)로만 본다 — 규칙상 값(0.5 강제·아미고 무선)으로 추정하지 않는다.
      아미큐는 아미고 모뎀의 아미고 슬레이브도 0.5 로 강제해 넣는 경우가 있다(영준님 2026-11-16)."""
    if master and r["INSTR_NUM"] == master["INSTR_NUM"]:
        return False    # 마스터 = 그 계기에 모뎀을 직접 꽂은 것, 분기가 없다(영준님 2026-11-16) — 비교에서 뺀다
    d = details.get(r["INSTR_NUM"]) or {}
    if "BUNGI" not in d:
        return None
    return str(d.get("BUNGI") or "") == "0.5"


def suffix_dups(master, rs, rows, mac, exp_suffix, details):
    today = {r["INSTR_NUM"] for r in rs}
    by = defaultdict(list)
    for r in group_members(master, rs, rows, mac):
        if wired(r, master, exp_suffix, details) and len(r["INSTR_NUM"]) >= 2:
            by[r["INSTR_NUM"][-2:]].append(r["INSTR_NUM"])
    return [(s, sorted(ms)) for s, ms in sorted(by.items()) if len(ms) > 1 and today & set(ms)]


def dup_detail_rows(day, rows):
    """Older rows on today's modems whose last 2 digits collide with another row of the same modem — their
    분기 is needed for suffix_dups (today's rows are fetched anyway)."""
    macs = {(r.get("MAC_MODEM") or "").upper() for r in rows if r.get("WORK_DATE") == day}
    by = defaultdict(list)
    for r in rows:
        m = (r.get("MAC_MODEM") or "").upper()
        if m in macs:
            by[(m, r["INSTR_NUM"][-2:])].append(r)
    return [r for rs in by.values() if len({x["INSTR_NUM"] for x in rs}) > 1 for r in rs
            if r.get("WORK_DATE") != day and r.get("MODEM_DIV") != "10"]


# ── 1. awms rows ──────────────────────────────────────────────────────────────
def app_check(day, rows, ship, idx, details, jobs, rep, done_site_meters):
    today = [r for r in rows if r.get("WORK_DATE") == day]
    ob = offbook()
    own_rows = ship.get("rows") or {}
    masters_by_mac = defaultdict(list)        # year masters (MODEM_DIV 10)
    by_meter_master = {}
    for r in rows:
        if r.get("MODEM_DIV") == "10" and r.get("MAC_MODEM"):
            masters_by_mac[r["MAC_MODEM"].upper()].append(r)
            by_meter_master.setdefault(r["INSTR_NUM"], r)
    bound = defaultdict(set)                  # master meter -> meters bound to it (all dates)
    for r in rows:
        mb = r.get("MB_METER_ID") or (r["INSTR_NUM"] if r.get("MODEM_DIV") == "10" else "")
        if mb:
            bound[(mb, (r.get("MAC_MODEM") or "").upper())].add(r["INSTR_NUM"])
    via = {}                                  # meter -> archive job dir (sent ok)
    for f, j in jobs:
        for s in j.get("sent", []):
            if s.get("ok"):
                via[s.get("meterNo")] = (f, s)
    groups = defaultdict(list)
    for r in sorted(today, key=lambda r: r.get("REG_DATE") or 0):
        groups[(r.get("MAC_MODEM") or "").upper()].append(r)
    cnt = Counter(r["INSTR_NUM"] for r in today)
    n_m = n_s = 0
    div_n = Counter()
    modems = []
    print(f"== 1. awms 등록 (오늘 awms {len(today)}행 · 모뎀 {len(groups)}개)")
    for mac, rs in sorted(groups.items(), key=lambda x: min(r.get("REG_DATE") or 0 for r in x[1])):
        ms = [r for r in rs if r.get("MODEM_DIV") == "10"]
        ss = [r for r in rs if r.get("MODEM_DIV") != "10"]
        n_m += len(ms)
        n_s += len(ss)
        head = ms[0] if ms else rs[0]
        div = head.get("WORK_DIV", "")
        if ms:
            div_n[div] += 1
        before = len(rep.items)
        notes = []
        ctx = {"mac": mac, "meter": head["INSTR_NUM"]}
        tm = datetime.datetime.fromtimestamp((head.get("REG_DATE") or 0) / 1000, KST)
        role = "마스터" if ms else "슬레이브"
        modems.append({"mac": mac, "master": head["INSTR_NUM"] if ms else "", "div": div,
                       "meters": [r["INSTR_NUM"] for r in rs], "time": f"{tm:%H:%M}"})
        if ms and div == "M1020":
            print(f"{tm:%H:%M} {head['INSTR_NUM']} 교체 {role} 슬{len(ss)} {mac} — 교체는 직접 등록, 숫자만 셈")
            continue

        # master of a slave-only group: an older master (another day) of the same modem
        master = head if ms else None
        if not ms:
            mbid = next((r.get("MB_METER_ID") for r in rs if r.get("MB_METER_ID")), "")
            cand = [m for m in masters_by_mac.get(mac, []) if m.get("WORK_DATE") != day]
            master = by_meter_master.get(mbid) or (cand[0] if cand else None)
            if master:
                notes.append(f"기존 모뎀 합류 — 마스터 {master['INSTR_NUM']} ({master.get('WORK_DATE')}) · 마스터 재등록 안 함, 정상")
                if any(r["INSTR_NUM"] == master["INSTR_NUM"] for r in rs):
                    notes.append("대표계기를 슬레이브로 넣음 — 마스터 재등록이 꼬여서 쓰는 방법, 정상")
            else:
                notes.append("기존 모뎀 합류 — 마스터가 올해 내 기록 밖(작년·남의 것)")
        mdiv = (master or {}).get("WORK_DIV", div)

        # meter numbers
        for r in rs:
            no = r["INSTR_NUM"]
            if not METER_LAW.fullmatch(no):
                rep.add("red", "awms", f"계기번호 형식 위반 {no}", "바른 계기번호로 새 행 등록(/awms-mac-fix)", kind="번호 형식", **dict(ctx, meter=no))
            elif no[2:4] not in R._TYPE_MAP:
                rep.add("red", "awms", f"계기번호 {no} 타입코드 {no[2:4]} 는 awms 계기유형 표에 없다",
                        "사진으로 계기번호 확인 후 바른 번호로 새 행 등록", kind="타입코드", **dict(ctx, meter=no))
            if cnt[no] > 1:
                rep.add("red", "awms", f"오늘 같은 계기 {no} 가 {cnt[no]}행", "중복 행 정리(KDN 삭제 요청)", kind="중복 등록", **dict(ctx, meter=no))

        if len(ms) > 1:
            rep.add("yellow", "awms", f"같은 맥 마스터 {len(ms)}개 {[r['INSTR_NUM'] for r in ms]}",
                    "같은 함체가 맞는지 사진 확인", kind="마스터 2개", **ctx)
        if ms:
            others = sorted({m["INSTR_NUM"] for m in masters_by_mac.get(mac, [])} - {r["INSTR_NUM"] for r in ms})
            if others:
                rep.add("yellow", "awms", f"같은 맥이 올해 다른 마스터에도 있다 {others}",
                        "맥 오독·재사용인지 사진 확인", kind="맥 재사용", **ctx)

        # MAC / material
        if ms and div == "M1010":
            sr = own_rows.get(mac)
            if not sr and mac not in ob:
                rep.add("red", "awms", f"신설 맥 {mac} 이 출고장부·따로장부 둘 다 없다 — 맥 오독 의심",
                        "모뎀맥 사진으로 맥 확인, 틀렸으면 바른 맥으로 새 행 등록", kind="장부 밖 맥", **ctx)
            elif sr and not sr.get("owned"):
                rep.add("red", "awms", f"신설 맥 {mac} 이 내 소유가 아니다", "자재 인계 확인", kind="남의 자재", **ctx)
        if ms and div == "M1030":
            err = R.mac_format_error(mac)
            if err:
                rep.add("red", "awms", f"기설 맥 {mac} 형식 오류 — {err['reason']}"
                        + (f" (후보 {err['suggest']})" if err.get("suggest") else ""),
                        "모뎀맥 사진으로 맥 확인 후 바른 맥으로 새 행 등록", kind="기설 맥 오류", **ctx)
            elif kind(mac).startswith("미분류"):
                rep.add("red", "awms", f"기설 맥 {mac} 이 어떤 모뎀인지 모른다({kind(mac)})",
                        "모뎀맥 사진으로 맥 확인", kind="기설 맥 미상", **ctx)
            sr = own_rows.get(mac)
            mine_before = [m for m in masters_by_mac.get(mac, [])
                           if m.get("WORK_DIV") in ("M1010", "M1020") and m["INSTR_NUM"] != head["INSTR_NUM"]]
            if sr and sr.get("owned") and not mine_before:
                rep.add("red", "awms", f"기설 맥 {mac} 이 내 미사용 재고 모뎀이다 — 신설인데 기설로 넣은 것 같다",
                        "신설(M1010)로 다시 등록할지 확인", kind="기설 의심", **ctx)

        # master: MB_REG_CNT, DCU_ID, 계기유형·통신방식
        exp_suffix = ""
        if master:
            m_no = master["INSTR_NUM"]
            if ms:
                n_bound = len(bound.get((m_no, mac), {m_no}) | {m_no})
                try:
                    reg = int(float(master.get("MB_REG_CNT") or 0))
                except ValueError:
                    reg = -1
                if reg != n_bound:
                    rep.add("red", "awms", f"마스터 {m_no} 등록수(MB_REG_CNT) {reg} 인데 묶인 계기 {n_bound}대",
                            "빠진 슬레이브 추가 또는 남는 행 정리", kind="등록수 다름", **ctx)
                if div == "M1010" and not mac.startswith("012") and not master.get("DCU_ID"):
                    rep.add("red", "awms", f"PLC 계열 신설 {m_no} DCU_ID 빈값", "변대주(DCU ID) 넣어 다시 저장", kind="DCU 없음", **ctx)
            exp_m = R.infer_inst_m(m_no)
            exp_s = R.infer_inst_s(exp_m, mac)
            exp_suffix = exp_s[-2:] if exp_s else str(master.get("INST_S") or "")[-2:]
            if ms:
                if (master.get("INST_M") or "") != exp_m:
                    rep.add("red", "awms", f"마스터 {m_no} 계기유형 awms {master.get('INST_M')} — 계기번호로는 {exp_m}",
                            "계기유형 고쳐 다시 저장", kind="계기유형 오류", **ctx)
                if not exp_s:
                    rep.add("yellow", "awms", f"마스터 {m_no} 맥 {mac} 통신방식을 맥으로 못 정함 — awms {comm_name(master.get('INST_S'))}",
                            "모뎀 종류 확인", kind="통신방식 미상", **ctx)
                elif (master.get("INST_S") or "") != exp_s:
                    rep.add("red", "awms", f"마스터 {m_no} 통신방식 awms {master.get('INST_S')}({comm_name(master.get('INST_S'))})"
                            f" — 맥·계기로는 {exp_s}({comm_name(exp_s)})", "통신방식 고쳐 다시 저장", kind="통신방식 오류", **ctx)
                if mac.startswith("012"):
                    k, amigo_meter = kind(mac), exp_m == "HW4050"
                    if amigo_meter != ("AMIGO" in k):
                        rep.add("red", "awms", f"{'아미고' if amigo_meter else '아미고 아닌'} 계기 {m_no} 인데 모뎀은 {k}",
                                "모뎀·계기 짝 확인", kind="아미고 짝", **ctx)

        # slaves
        for r in ss:
            no = r["INSTR_NUM"]
            sctx = {"mac": mac, "meter": no}
            if mdiv in ("M1010", "M1030") and r.get("WORK_DIV") != "M1010":
                rep.add("red", "awms", f"슬레이브 {no} 작업구분 {DIV_NM.get(r.get('WORK_DIV'), r.get('WORK_DIV'))} — 신설(M1010)이어야 한다",
                        "작업구분 신설로 고쳐 다시 저장", kind="슬레이브 구분", **sctx)
            mb = r.get("MB_METER_ID") or ""
            mrow = by_meter_master.get(mb)
            if mb and mrow and (mrow.get("MAC_MODEM") or "").upper() != mac:
                rep.add("red", "awms", f"슬레이브 {no} 맥 {mac} 이 마스터 {mb} 맥 {mrow.get('MAC_MODEM')} 과 다르다",
                        "슬레이브 맥을 마스터 맥으로 고쳐 다시 저장", kind="슬레이브 맥 다름", **sctx)
            if master and mb and mb != master["INSTR_NUM"] and not mrow:
                if mb == no and master.get("WORK_DATE") != day:
                    # ★영준님이 일부러 쓰는 방법(2026-11-16): 다른 날 마스터에 슬레이브를 더할 때 대표계기 칸에 자기 번호를
                    #   넣는다(마스터 재등록이 꼬이지 않게). 같은 맥의 앞선 마스터가 있으면 정상 — 초록 메모
                    rep.add("green", "awms", f"슬레이브 {no} 대표계기 = 자기 번호 — 마스터 {master['INSTR_NUM']} "
                            f"({master.get('WORK_DATE')}) 모뎀에 추가, 정상", kind="대표계기 자기 번호", **sctx)
                else:
                    rep.add("red", "awms", f"슬레이브 {no} 대표계기 {mb} 가 이 모뎀 마스터 {master['INSTR_NUM']} 와 다르다",
                            "대표계기 확인", kind="대표계기 다름", **sctx)
            exp_m = R.infer_inst_m(no)
            if (r.get("INST_M") or "") != exp_m:
                rep.add("red", "awms", f"슬레이브 {no} 계기유형 awms {r.get('INST_M')} — 계기번호로는 {exp_m}",
                        "계기유형 고쳐 다시 저장", kind="계기유형 오류", **sctx)
            if exp_suffix and (r.get("INST_S") or "") != exp_m + exp_suffix:
                rep.add("red", "awms", f"슬레이브 {no} 통신방식 awms {r.get('INST_S')} — 마스터 따라 {exp_m + exp_suffix}",
                        "통신방식 고쳐 다시 저장", kind="통신방식 오류", **sctx)
            d = details.get(no)
            if d is None or "_err" in (d or {}) or "BUNGI" not in (d or {}):
                notes.append(f"슬레이브 {no} 분기 확인 못함(상세 없음)")
            else:
                auto, can_pick = R.slave_bungi(exp_suffix, exp_m)
                b = str(d.get("BUNGI") or "")
                if (can_pick and b not in R.BUNGI_CHOICES) or (not can_pick and b != auto):
                    rep.add("red", "awms", f"슬레이브 {no} 분기 awms '{b}' — "
                            + ("아미고 모뎀 아미고 슬레이브라 무선 또는 0.5" if can_pick else "0.5 강제"),
                            "분기 고쳐 다시 저장", kind="분기 오류", **sctx)

        # 뒷자리 2자리 중복 (영준님 2026-11-16) — 같은 모뎀의 분기 0.5 슬레이브끼리 끝 2자리가 같으면 통신이 안 된다
        for suf, dms in suffix_dups(master, rs, rows, mac, exp_suffix, details):
            rep.add("red", "awms", f"뒷자리 {suf} 중복 {dms} — 분기 0.5 슬레이브끼리 끝 2자리가 같다, 통신 안 됨",
                    "통신 안 됨 — 현장 확인", kind="뒷자리 중복", mac=mac, meter=dms[0], meters=dms)

        # 지사 / list membership
        dept = head.get("DEPT2", "")
        lists, out_list, in_list = [], [], []
        for r in rs:
            xs = [x for x in idx.get(r["INSTR_NUM"], []) if x["l"] != "a"]
            if not xs and r.get("MODEM_DIV") == "10" and r.get("WORK_DIV") == "M1030":
                continue    # 기설 master = the existing modem's 대표계기, outside the list by nature
            (in_list if xs else out_list).append(r["INSTR_NUM"])
            for x in xs:
                lists.append(x["l"])
                if dept in DEPT_NM and not x["지사"].startswith(DEPT_NM[dept]):
                    rep.add("red", "awms", f"지사 불일치 {r['INSTR_NUM']}: awms {DEPT_NM[dept]} / 리스트 {x['지사']}",
                            "지사 고쳐 다시 저장", kind="지사 다름", mac=mac, meter=r["INSTR_NUM"])
        handled = any(m in done_site_meters for m in in_list)
        if out_list and not handled:
            if in_list:
                msg = f"지도 없음 계기 {len(out_list)}대 {out_list} (같은 모뎀 리스트 계기 {len(in_list)}대)"
            else:
                msg = f"리스트에 없는 계기 {out_list} — 계기교체로 새 번호일 수 있다"
            # level 'outlist' until resolve_outlist() — it becomes 노랑 display only; a typo candidate is photo-read first
            rep.add("outlist", "awms", msg, "", kind="지도 없음", meters=out_list, mac=mac, meter=out_list[0])

        # photos (아미큐 rows)
        src = sorted({"아미큐" if r["INSTR_NUM"] in via else "아미큐 외(헬퍼·화면)" for r in rs})
        if ms and head["INSTR_NUM"] in via and len(via[head["INSTR_NUM"]][1].get("photos") or {}) < 4:
            rep.add("red", "awms", f"마스터 {head['INSTR_NUM']} 사진 4장 미만", "사진 채워 다시 저장", kind="사진 부족", **ctx)

        flag = len(rep.items) > before
        print(f"{tm:%H:%M} {head['INSTR_NUM']} {DIV_NM.get(div, div)} {role} 슬{len(ss) if ms else len(ss) - 1} "
              f"{mac} {DEPT_NM.get(dept, dept)} 리스트[{','.join(sorted(set(lists))) or '없음'}] "
              f"[{'/'.join(src)}]{'  *' if flag else ''}")
        for nt in notes:
            print(f"        ({nt})")
        for r in (ss if ms else ss[1:]):
            print(f"        └ 슬레이브 {r['INSTR_NUM']}")
    lost = []                      # in the 아미큐 archive but never reached awms
    aw = {r["INSTR_NUM"] for r in today}
    for f, j in jobs:
        for s in j.get("sent", []):
            if s.get("meterNo") not in aw:
                lost.append((f.name, s.get("meterNo"), "ok" if s.get("ok") else str(s.get("resp"))[:90]))
        for no in j.get("skippedSlaves") or []:
            if no not in aw:
                lost.append((f.name, no, "슬레이브 건너뜀"))
    for name, no, why in lost:
        rep.add("yellow", "awms", f"아미큐 전송 기록 {name[:2]}:{name[2:4]} {no} ({why}) 이 오늘 awms 에 없다",
                "이미 있던 건이거나 지운 건이면 정상 — 아니면 다시 전송", meter=no)
    summary = {"meters": len(today), "masters": n_m, "slaves": n_s,
               "div": {DIV_NM.get(k, k): v for k, v in sorted(div_n.items())}, "sends": len(jobs),
               "replace": div_n.get("M1020", 0)}
    dv = " · ".join(f"{k} {v}" for k, v in summary["div"].items())
    print(f"   awms 오늘 계기 {len(today)} = 마스터 {n_m} ({dv}) + 슬레이브 {n_s} · 아미큐 전송 {len(jobs)}회"
          + (f" · 교체 {summary['replace']}건(규칙 제외)" if summary["replace"] else "") + "\n")
    return summary, modems


# ── 2. map ↔ awms ─────────────────────────────────────────────────────────────
def map_sites(day, ws, idx):
    """My places marked on the map that day -> [(key, record, list meters)]."""
    by_addr = defaultdict(list)
    for no, xs in idx.items():
        for x in xs:
            by_addr[(x["주소"], x["l"])].append(no)
    iso = f"{day[:4]}-{day[4:6]}-{day[6:]}"
    out = []
    for k, v in sorted(ws.items(), key=lambda x: x[1].get("updatedAt", "")):
        if not v.get("updatedAt", "").startswith(iso) or v.get("updatedByName") != ME:
            continue
        addr, _, ns = k.partition("|")
        ms = []
        if isinstance(v.get("site"), dict):
            # site added from the map (js/add-site.js): its meters live only in added_meters, not in the index
            ms = sorted((v.get("added_meters") or {}).keys())
        codes = () if ms else NS_LIST.get(ns, ("s",)) + PRE_SPLIT_FALLBACK.get(ns, ())
        for code in codes:      # 실효 -> 옛 완료 아카이브 순으로 먼저 찾은 쪽(미조치 -> 옛 공유 키면 lte)
            ms = by_addr.get((addr, code), [])
            if ms:
                break
        out.append((k, v, ms))
    return out


def map_check(sites, rows, idx, rep):
    aw = {r["INSTR_NUM"] for r in rows}

    def in_lists(n):
        return any(x["l"] != "a" for x in idx.get(n, []))
    mac_of = defaultdict(set)
    by_mac = defaultdict(set)
    for r in rows:
        m = (r.get("MAC_MODEM") or "").upper()
        mac_of[r["INSTR_NUM"]].add(m)
        by_mac[m].add(r["INSTR_NUM"])
    # 기설(M1030) master = the existing modem's 대표계기 — outside the list by nature, not counted
    giseol = {r["INSTR_NUM"] for r in rows if r.get("MODEM_DIV") == "10" and r.get("WORK_DIV") == "M1030"}
    states = Counter(v.get("state") or "없음" for _, v, _ in sites)
    print("== 2. 지도 완료 ↔ awms (같은 리스트 계기만)")
    for k, v, ms in sites:
        if v.get("state") != "complete":
            continue
        t = v.get("updatedAt", "")[11:16]
        if not ms:
            rep.add("red", "map", f"{t} {k} 완료인데 지도 계기를 못 찾았다", "주소·지도 확인", kind="지도 계기 없음", key=k)
            continue
        failed = v.get("failedMeters") or {}
        macs = set().union(*[mac_of[m] for m in ms if m in aw])
        reg = set().union(*[by_mac[m] for m in macs]) - (giseol - set(ms))
        # a modem can span two list places (신수동 281 / 281-0) — the other place's list meters are not
        # 'outside the list' and are not this place's count
        reg = {n for n in reg if n in ms or not in_lists(n)}
        missing = []        # list meter, no awms row, no 개별불가
        stands_in = set()   # awms numbers that stand in for a list meter (memo number / memo typo)
        for m in [m for m in ms if m not in aw]:
            if m not in failed:
                missing.append(m)
                continue
            nums = set(re.findall(r"[0-9A-Z]{11}", str(failed.get(m) or "").upper()))
            hit = sorted(nums & aw)
            near = sorted({(n, x) for n in nums - aw for x in (reg or aw) if one_off(n, x)})
            if hit:
                stands_in.add(hit[0])
                rep.add("green", "map", f"{k} 개별불가 {m} — 메모의 바른 번호 {hit[0]} 가 awms 에 있다(해결)", key=k)
            elif near:
                n, x = near[0]
                stands_in.add(x)
                rep.add("yellow", "map", f"{t} {k} 개별불가 {m} 메모 번호 {n} 와 awms {x} 가 한 자리 다르다 — 메모 오타 의심",
                        "계기 사진으로 어느 쪽이 맞는지 보고 메모(또는 awms)를 고친다", kind="메모 1자리 차이", key=k, meter=x)
            elif nums:
                rep.add("yellow", "map", f"{t} {k} 개별불가 {m} 메모 번호 {sorted(nums)} 가 awms 에 없다",
                        "메모 번호 확인", kind="메모 번호 없음", key=k, meter=m)
        out_list = sorted(reg - set(ms) - stands_in)
        # 영준님 3규칙(2026-11-14, 2026-11-16 개정): 리스트 = awms 면 통과 / 지도 없음 awms 는 노랑 표시만 /
        #   리스트 완료인데 awms 없음 = 누락(빨강) — 지도 없음 계기가 같이 있어도 누락은 누락(275-1)
        if missing:
            rep.add("red", "map", f"{t} {k} 누락 — 리스트 {len(ms)}대 중 {len(missing)}대 awms 없음 {missing}"
                    + (f" (지도 없음 {len(out_list)}대 등록 {out_list})" if out_list else ""),
                    f"{', '.join(missing)} 추가 등록, 현장에 없으면 개별불가", kind="누락", key=k, meters=missing)
        if out_list:
            rep.add("outlist", "map", f"{t} {k} 리스트 {len(ms)}대 / 등록 {len(reg)}대 — 지도 없음 {len(out_list)}대 {out_list}",
                    "", kind="지도 없음", key=k, meters=out_list)
    done = states.get("complete", 0)
    print(f"   완료 {done}곳 · 불가 {states.get('fail', 0)}곳"
          + "".join(f" · {s} {n}곳" for s, n in states.items() if s not in ("complete", "fail")) + "\n")
    return {"complete": done, "fail": states.get("fail", 0), "other": {s: n for s, n in states.items()
                                                                      if s not in ("complete", "fail")}}


# ── 2b. 지도 상태 ↔ 그날 awms 등록 ────────────────────────────────────────────
#   영준님 2026-11-16 "리스트 = 지도", "완료인지 불가인지가 중요". 그날 awms 에 등록한 지도 계기마다 그 주소의 지도 상태
#   (누가 쳤든) — 완료도 불가도 아님 = 노랑 '지도 완료 안 함' / 개소 불가 또는 그 계기 개별불가 = 노랑 '지도 불가'.
#   상태키 = 주소 + '|' + 리스트 이름(레지스트리 status category, 실효·옛 완료는 맨 주소). 옛 공유 키(미조치)도 본다.
#   ★헬퍼 작업 검사(awms-bridge-inject.js wcMapState)와 같은 규칙 — scripts/test_helper_workcheck.py 가 대조.
CODE_NS = {}
for _ns, _codes in NS_LIST.items():
    for _c in _codes:
        CODE_NS.setdefault(_c, _ns)


def state_keys(addr, code):
    ns = CODE_NS.get(code)
    if ns is None:
        return []
    ks = [addr if ns == "" else f"{addr}|{ns}"]
    for old, codes in PRE_SPLIT_FALLBACK.items():
        if code in codes:
            ks.append(f"{addr}|{old}")
    return ks


# 운영기설치 (영준님 2026-12-21 "신수동은 운영기설치라 우리가 기설로 체크한거자나"):
#   운영(유지보수) 작업자가 이미 모뎀을 달아 둔 개소 — 지도엔 그 계기를 개별불가 '운영기설치' 로 두고,
#   awms 엔 그 모뎀에 기설(M1030)로 붙여 등록한다. 둘이 같이 있으면 정상(빨강 아님).
GISUL_MEMO = re.compile(r"운영\s*기\s*설치|운영기설|기설치")


def gisul_ok(memo, meter, rows):
    """지도 개별불가 사유가 운영기설치이고 그 계기가 awms 에 기설(M1030)로 등록돼 있으면 True."""
    if not GISUL_MEMO.search(str(memo or "")):
        return False
    return any(r["INSTR_NUM"] == meter and r.get("WORK_DIV") == "M1030" for r in rows)


def map_state_check(day, rows, idx, ws, rep):
    from status_key import encode_key
    todo, bad = defaultdict(list), defaultdict(list)
    gisul = defaultdict(list)
    for r in [r for r in rows if r.get("WORK_DATE") == day]:
        no = r["INSTR_NUM"]
        xs = [x for x in idx.get(no, []) if x["l"] != "a"]
        if not xs:
            continue
        found, first = [], None
        for x in xs:
            for k in state_keys(x["주소"], x["l"]):
                first = first or k
                v = ws.get(encode_key(k))
                if v:
                    found.append((k, v))
                    break
        fail = [k for k, v in found if v.get("state") == "fail" or no in (v.get("failedMeters") or {})]
        g = [k for k, v in found if gisul_ok((v.get("failedMeters") or {}).get(no), no, rows)]
        if g:
            gisul[g[0]].append(no)
        elif fail:
            bad[fail[0]].append(no)
        elif not any(v.get("state") == "complete" for _, v in found):
            todo[first].append(no)
    if gisul:
        rep.add("green", "map", f"운영기설치 {len(gisul)}곳 — 지도 개별불가 '운영기설치' + awms 기설 "
                + ", ".join(f"{k.split('|')[0].replace('서울특별시 ', '')} {sorted(set(ms))}" for k, ms in sorted(gisul.items())), "")
    for k, ms in sorted(todo.items()):
        rep.add("yellow", "map", f"{k} 지도 완료 안 함 — 오늘 awms 등록 {sorted(set(ms))}",
                "지도에 완료(또는 불가) 표시", kind="지도 완료 안 함", key=k, meters=sorted(set(ms)))
    for k, ms in sorted(bad.items()):
        # 2026-11-24 영준님: 지도 불가 = awms 설치불가 여야 한다 — 설치로 들어가 있으면 빨강(전엔 노랑)
        rep.add("red", "map", f"{k} 지도 불가인데 awms 설치 — 오늘 등록 {sorted(set(ms))}",
                "지도를 완료로 고치거나(설치가 맞으면) awms 설치를 지우고 설치불가로 등록", kind="지도 불가", key=k,
                meters=sorted(set(ms)))


# ── 2c. 지도 불가 ↔ awms 설치불가 ─────────────────────────────────────────────
#   영준님 2026-11-24: 지도 완료·불가는 모두 awms 에 있어야 한다. 완료 = 설치 등록(2), 불가 = 설치불가 등록(여기).
#   지도 쪽 = 그날 내가 친 개소(map_sites) — 개소 불가면 그 리스트 계기 전부, 개별불가(failedMeters)면 그 계기.
#   awms 쪽 = 올해 내 설치불가 전부(다른 날 등록한 것도 '있음'), 노랑 대조만 그날 등록분.
#   ★아카이브된 리스트(완료·불가 아카이브)도 통계 인덱스에 그 리스트 코드로 들어 있어 상태키를 그대로 읽는다.
def unable_check(day, sites, rows, unable, idx, ws, rep):
    from status_key import encode_key
    aw = {r["INSTR_NUM"] for r in rows}
    un_all = {r["INSTR_NUM"] for r in unable}
    un_today = sorted({r["INSTR_NUM"] for r in unable if unable_day(r) == day})
    map_fail = {}                      # meter -> (key, memo)
    for k, v, ms in sites:
        failed = v.get("failedMeters") or {}
        if v.get("state") == "fail":
            for m in ms:
                map_fail.setdefault(m, (k, str(v.get("reason") or v.get("memo") or "")))
        for m, memo in failed.items():
            map_fail.setdefault(m, (k, str(memo or "")))
    ok = sorted(m for m in map_fail if m in un_all and m not in aw)
    miss, inst, ops = defaultdict(list), defaultdict(list), []
    for m, (k, memo) in sorted(map_fail.items()):
        if gisul_ok(memo, m, rows):
            continue                   # 운영기설치 = awms 기설이 맞는 짝(map_state_check 가 초록으로 센다)
        if m in aw:
            # 오늘 설치 등록분은 2b(map_state_check)가 같은 빨강을 낸다 — 다른 날 설치된 것만 여기서
            if not any(r["INSTR_NUM"] == m and r.get("WORK_DATE") == day for r in rows):
                inst[k].append(m)
        elif m not in un_all:
            if GISUL_MEMO.search(memo):
                ops.append(m)          # 운영기설치는 awms 설치불가를 안 쓴다(영준님 2026-12-22 "운영기설치는 불가앱작성안함")
                continue
            miss[k].append((m, memo))
    if ops:
        rep.add("green", "unable", f"운영기설치 {len(ops)}계기 — awms 불가 작성 안 함(정상) {ops}", "")
    for k, xs in sorted(miss.items()):
        ms = [m for m, _ in xs]
        memo = next((mm for _, mm in xs if mm), "")
        rep.add("red", "unable", f"{k} awms 설치불가 등록 누락 — 지도 불가 {ms}" + (f" (사유 '{memo}')" if memo else ""),
                f"awms 설치불가에 {', '.join(ms)} 등록", kind="설치불가 등록 누락", key=k, meters=ms)
    for k, ms in sorted(inst.items()):
        rep.add("red", "unable", f"{k} 지도 불가인데 awms 설치 — 다른 날 등록 {ms}",
                "지도를 완료로 고치거나(설치가 맞으면) awms 설치를 지우고 설치불가로 등록", kind="지도 불가 설치", key=k,
                meters=ms)
    # awms 설치불가(그날)인데 지도는 불가가 아님 — 누가 쳤든, 아카이브 리스트 포함
    not_fail = defaultdict(list)
    for m in un_today:
        if m in map_fail:
            continue
        xs = idx.get(m, [])
        found, first = [], None
        for x in xs:
            for kk in state_keys(x["주소"], x["l"]):
                first = first or kk
                v = ws.get(encode_key(kk))
                if v:
                    found.append(v)
                    break
        if any(v.get("state") == "fail" or m in (v.get("failedMeters") or {}) for v in found):
            ok.append(m)
            continue
        st = "지도 없음" if not xs else ("완료" if any(v.get("state") == "complete" for v in found) else "표시 없음")
        not_fail[(first or "(지도 없음)", st)].append(m)
    for (k, st), ms in sorted(not_fail.items()):
        rep.add("yellow", "unable", f"{k} awms 설치불가인데 지도 불가 아님({st}) {ms}",
                "지도 상태 확인 — 불가가 맞으면 지도에 불가(개별불가) 표시", kind="지도 불가 아님", key=k, meters=ms)
    n_miss = sum(len(x) for x in miss.values())
    rep.add("green", "unable", f"지도 불가 ↔ awms 설치불가 맞음 {len(set(ok))}계기 · 누락 {n_miss} · 오늘 awms 설치불가 {len(un_today)}")
    print(f"== 2c. 지도 불가 ↔ awms 설치불가 — 맞음 {len(set(ok))} · 누락 {n_miss} · 오늘 awms 설치불가 {len(un_today)}\n")
    return {"ok": len(set(ok)), "missing": n_miss, "awms_today": len(un_today)}


# ── 3. photo OCR (our engine) ─────────────────────────────────────────────────
def upscale(src, dst):
    from PIL import Image
    im = Image.open(src)
    im = im.convert("RGB").resize((im.width * 2, im.height * 2), Image.LANCZOS)
    im.save(dst, "JPEG", quality=92)
    return dst


def ocr_meters(paths):
    """[path] -> [meterNo] via the 아미큐 backend /api/ocr (Apple Vision — same path as
    complete_mine.ocr_meter). Batched; never prints the token."""
    tok = local("cst-input/backend/api_token.txt").read_text().strip()
    out = []
    for i in range(0, len(paths), 12):
        chunk = paths[i:i + 12]
        body = json.dumps({"images": [{"id": str(n), "b64": "data:image/jpeg;base64,"
                                       + base64.b64encode(Path(p).read_bytes()).decode()}
                                      for n, p in enumerate(chunk)]}).encode()
        req = urllib.request.Request(f"{BACKEND}/api/ocr", data=body,
                                     headers={"Content-Type": "application/json", "X-Amiq-Token": tok})
        try:
            with urllib.request.urlopen(req, timeout=400) as r:
                res = {x["id"]: x.get("meterNo") or "" for x in json.loads(r.read()).get("results") or []}
        except Exception:
            res = {}
        out += [res.get(str(n), "") for n in range(len(chunk))]
    return out


def ocr_lines(paths):
    """[path] -> [full text] via visionocr_batch.swift (the engine behind /api/ocr) — the MAC needs
    every line, /api/ocr only returns the meter number."""
    swift = local("research/ocr_poc/visionocr_batch.swift")
    if not paths:
        return []
    with tempfile.TemporaryDirectory() as td:
        lf = Path(td) / "list.txt"
        lf.write_text("\n".join(str(p) for p in paths))
        try:
            out = subprocess.run(["swift", str(swift), str(lf)], capture_output=True, text=True, timeout=600).stdout
        except Exception:
            out = ""
    blocks, cur = defaultdict(list), None
    for ln in out.splitlines():
        if ln.startswith("===FILE:"):
            cur = ln[len("===FILE:"):].rstrip("=")
        elif cur and "\t" in ln:
            parts = ln.split("\t")
            if len(parts) >= 3:
                blocks[cur].append(parts[2])
    return [" ".join(blocks.get(str(p), [])) for p in paths]


def barcodes(path):
    """Every barcode/QR printed on the photo (zbarimg, local). The modem label carries the MAC as a
    barcode — bold label fonts make OCR read 5 as 6 (11/12 012-5435-3616), a barcode cannot."""
    exe = shutil.which("zbarimg") or "/opt/homebrew/bin/zbarimg"
    try:
        out = subprocess.run([exe, "-q", "--raw", str(path)], capture_output=True, text=True, timeout=60).stdout
    except Exception:
        return ""
    return " ".join(out.split())


def get_photo(meter, slot, photo_map, details, outdir, fetch=True):
    """fetch=False = only what is already here (아미큐 archive, a photo downloaded earlier this run)."""
    p = photo_map.get((meter, slot))
    if p:
        return p
    dst = outdir / f"{meter}_{slot}.jpg"
    if dst.exists():
        return dst
    fid = (details.get(meter) or {}).get(f"ATCH_FILE_ID_{slot}") or ""
    if not fid or not fetch:
        return None
    try:
        h = A.headers()
        with urllib.request.urlopen(urllib.request.Request(
                f"https://awms.kdn.com/singleFile.innorix?atchFileId={fid}", headers=h), timeout=60) as r:
            b = r.read()
        if b[:2] == b"\xff\xd8":
            dst.write_bytes(b)
            return dst
    except Exception:
        pass
    return None


def two_pass(targets, read, match, outdir):
    """targets [(key, want, path)] -> {key: (verdict, read1, read2)}. verdict ok / bad / none."""
    res = {}
    first = read([p for _, _, p in targets])
    retry = []
    for (k, want, p), got in zip(targets, first):
        if match(want, got):
            res[k] = ("ok", got, "")
        else:
            retry.append((k, want, p, got))
    if retry:
        big = [upscale(p, outdir / f"x2_{Path(p).parent.name}_{Path(p).name}") for _, _, p, _ in retry]
        second = read(big)
        for (k, want, p, g1), g2 in zip(retry, second):
            if match(want, g2):
                res[k] = ("ok", g1, g2)
            elif fold(want) in fold(barcodes(p)):
                res[k] = ("ok", g1, g2 + " (바코드 일치)")
            else:
                res[k] = ("none" if not fold(g1) and not fold(g2) else "bad", g1, g2)
    return res


def near_site(no, cands, aw):
    """Same-address list meters one character off `no` (confusable letters folded) that awms does not have —
    the only out-of-list meters whose photo is worth reading. ★같은 주소만: 리스트 전체에서 찾으면 연번이 촘촘해
    거의 다 걸린다(2026-11-16 실측 13대 중 11대). 폰 '번호 1자리 차이'(wcCheck)와 같은 주소 범위."""
    f = fold(no)
    return sorted({x for x in cands if x != no and x not in aw and one_off(f, fold(x))})


def ocr_targets(day, rows, ship, idx, rep, groups_div):
    """Suspicious items only (영준님 2026-11-16) -> (meter rows for slot 5, master rows for slot 4).
    slot 5: typo candidate = an out-of-list meter of a 지도 없음 item with a near same-address list meter (near_site), or a
            meter number against the law / with an unknown type code.
    slot 4: 기설 MAC with a format error or in neither my 출고 ledger nor an earlier awms row;
            신설 MAC in neither my 출고 ledger nor the off-book ledger."""
    aw = {r["INSTR_NUM"] for r in rows}
    by_no = {}
    for r in rows:
        if r.get("WORK_DATE") == day or r["INSTR_NUM"] not in by_no:
            by_no[r["INSTR_NUM"]] = r
    today = [r for r in rows if r.get("WORK_DATE") == day and groups_div.get((r.get("MAC_MODEM") or "").upper()) != "M1020"]
    by_addr = defaultdict(set)
    for n, xs in idx.items():
        for x in xs:
            if x["l"] != "a":
                by_addr[(x["주소"], x["l"])].add(n)
    rows_by_mac = defaultdict(list)
    for r in rows:
        rows_by_mac[(r.get("MAC_MODEM") or "").upper()].append(r)
    want = {}
    for x in rep.items:
        if x["level"] != "outlist":
            continue
        # 같은 주소 = 이 항목 모뎀에 묶인 지도 계기 주소(모든 날짜) + 지도 완료 개소 주소
        macs = {x.get("mac") or ""} | {(by_no[m].get("MAC_MODEM") or "").upper() for m in x.get("meters") or [] if m in by_no}
        places = {(y["주소"], y["l"]) for mac in macs - {""} for r in rows_by_mac[mac]
                  for y in idx.get(r["INSTR_NUM"], []) if y["l"] != "a"}
        if x.get("key"):
            addr, _, ns = x["key"].partition("|")
            places |= {(addr, c) for c in NS_LIST.get(ns, ()) + PRE_SPLIT_FALLBACK.get(ns, ())}
        cands = set().union(*[by_addr.get(pl, set()) for pl in places]) if places else set()
        for m in x.get("meters") or []:
            if m in by_no and near_site(m, cands, aw):
                want.setdefault(m, by_no[m])
    for r in today:
        no = r["INSTR_NUM"]
        if not METER_LAW.fullmatch(no) or no[2:4] not in R._TYPE_MAP:
            want.setdefault(no, r)
    own, ob = ship.get("rows") or {}, offbook()
    earlier = {(r.get("MAC_MODEM") or "").upper() for r in rows if (r.get("WORK_DATE") or "") < day}
    macs, seen = [], set()
    for r in today:
        mac = (r.get("MAC_MODEM") or "").upper()
        if r.get("MODEM_DIV") != "10" or mac in seen:
            continue
        div = r.get("WORK_DIV")
        if div == "M1030":
            sus = bool(R.mac_format_error(mac)) or (mac not in own and mac not in earlier)
        elif div == "M1010":
            sus = mac not in own and mac not in ob
        else:
            sus = False
        if sus:
            seen.add(mac)
            macs.append(r)
    return list(want.values()), macs


def ocr_check(rows, idx, details, photo_map, rep, outdir, meter_rows, mac_rows):
    """Returns {meter: ok/bad/none/nophoto} for the slot-5 read of `meter_rows` (ocr_targets)."""
    print(f"== 3. 사진 판독 (의심 항목만 — 계기 {len(meter_rows)} · 모뎀맥 {len(mac_rows)} · 우리 엔진 원본 + 2배 확대)")

    def listed(n):
        return [x for x in idx.get(n, []) if x["l"] != "a"]
    tg, nophoto = [], []
    for r in meter_rows:
        p = get_photo(r["INSTR_NUM"], "5", photo_map, details, outdir)
        (tg.append((r["INSTR_NUM"], r["INSTR_NUM"], p)) if p else nophoto.append(r["INSTR_NUM"]))
    res = two_pass(tg, ocr_meters, lambda w, g: bool(g) and fold(w) == fold(g), outdir) if tg else {}
    bad = {k: v for k, v in res.items() if v[0] == "bad"}
    none = sorted(k for k, v in res.items() if v[0] == "none")
    path_of = {k: p for k, _, p in tg}
    typo = {}
    aw = {r["INSTR_NUM"] for r in rows}
    for no, (_, g1, g2) in bad.items():
        g = next((x for x in (g2, g1) if x and listed(x) and x not in aw), "")
        if g:
            # the photo reads a list meter that awms does not have = typo on registration (11/12 구수동 63:
            # awms 48190186029, photo and list 48190186039 — the typo itself happened to be another place's list meter)
            typo[g] = no
            rep.add("red", "ocr", f"awms 계기번호 {no} 오타 — 사진은 {g}, 리스트({listed(g)[0]['주소']})도 {g}",
                    f"바른 번호 {g} 로 새 행 등록(/awms-mac-fix)", photos=[path_of[no]], kind="계기번호 오타",
                    meter=no, meters=[no, g])
        else:
            rep.add("yellow", "ocr", f"계기 사진 판독 {g1 or '-'} / 확대 {g2 or '-'} — awms {no}",
                    "사진 보고 계기번호 확인", photos=[path_of[no]], kind="사진 번호 다름", meter=no)
    # the map side reported the list meter as 'not in awms' — it is the same meter, keep one item
    for x in list(rep.items):
        if x["sec"] == "map" and x["level"] != "green" and x.get("meters") and set(x["meters"]) <= set(typo):
            rep.items.remove(x)
    verdict = {k: v[0] for k, v in res.items()}
    verdict.update({n: "nophoto" for n in nophoto})
    print(f"   계기 사진 {len(tg)}장: 일치 {sum(v[0] == 'ok' for v in res.values())} · 다름 {len(bad)} · 판독 못함 {len(none)}"
          + (f" {none}" if none else "") + (f" · 사진 없음 {len(nophoto)} {nophoto}" if nophoto else ""))
    tg = []
    for r in mac_rows:
        mac = (r.get("MAC_MODEM") or "").upper()
        p = get_photo(r["INSTR_NUM"], "4", photo_map, details, outdir)
        if p:
            tg.append((r["INSTR_NUM"], mac, p))
        else:
            rep.add("yellow", "ocr", f"{DIV_NM.get(r.get('WORK_DIV'), '')} {r['INSTR_NUM']} 맥 {mac} 모뎀맥 사진 없음",
                    "사진 확인", kind="맥 사진 없음", mac=mac, meter=r["INSTR_NUM"])
    res = two_pass(tg, ocr_lines, lambda w, g: fold(w) in fold(g), outdir) if tg else {}
    for (no, mac, p) in tg:
        if res[no][0] != "ok":
            rep.add("yellow", "ocr", f"모뎀맥 사진에서 {mac} 를 못 찾음(원본·확대 둘 다) — 계기 {no}",
                    "사진 보고 맥 확인", photos=[p], kind="맥 사진 다름", mac=mac, meter=no)
    print(f"   모뎀맥 사진 {len(tg)}장: 일치 {sum(res[n][0] == 'ok' for n, _, _ in tg)}"
          f" · 못 찾음 {sum(res[n][0] != 'ok' for n, _, _ in tg)}\n")
    return verdict


def resolve_outlist(rep, verdict):
    """Out-of-list meters = 노랑 '지도 없음', display only (영준님 2026-11-16 "추가계기들(지도에 없는)은 표시만").
    Only typo candidates were read (ocr_targets): a meter whose photo reads another number leaves this item (the
    read made its own item — 오타 빨강 or 노랑 + 사진); a candidate whose photo could not be read is named.
    verdict None = OCR was not run (--no-ocr) — same display."""
    verdict = verdict or {}
    for x in list(rep.items):
        if x["level"] != "outlist":
            continue
        ms = [m for m in x.get("meters") or [] if verdict.get(m) != "bad"]
        if not ms:
            rep.items.remove(x)
            continue
        unread = [m for m in ms if verdict.get(m) in ("none", "nophoto")]
        x["level"] = "yellow"
        if ms != (x.get("meters") or []):
            x["meters"] = ms
        if unread:
            x["msg"] += f" — 번호 1자리 차이 리스트 계기 있음, 사진 판독 못 함 {unread}"


# ── 4. material ───────────────────────────────────────────────────────────────
def stock_check(day, rows, rep, save):
    today_new = [r for r in rows if r.get("WORK_DATE") == day and r.get("MODEM_DIV") == "10"
                 and r.get("WORK_DIV") == "M1010"]
    use = Counter(MS.bucket(kind((r.get("MAC_MODEM") or "").upper())) for r in today_new)
    print("== 4. 자재 (오늘 사용 = 신설 마스터 · 재고는 오늘치 반영)")
    res = MS.from_baseline(argparse.Namespace(save=save))
    stock = res["stock"]
    types = [t for t in MS.FORMAT_B if t != "LTE 모뎀(E타입)"]
    types += sorted((set(stock) | set(use)) - set(types))
    table = [{"type": t, "used": use.get(t, 0), "stock": stock.get(t, 0)} for t in types]
    print(f"   {'타입':18} 오늘사용 보유")
    for x in table:
        print(f"   {x['type']:18} {x['used']:6} {x['stock']:4}")
    print(f"   {'합계':18} {sum(use.values()):6} {sum(stock.values()):4}")
    # reconcile: previous check stock - used since then + received since then = now, per type
    ts = res["start_ts"] * 1000
    used_since = Counter(MS.bucket(kind(m)) for m, _, _ in res["used"])
    mine_since = Counter(MS.bucket(kind((r.get("MAC_MODEM") or "").upper())) for r in rows
                         if r.get("MODEM_DIV") == "10" and r.get("WORK_DIV") in ("M1010", "M1020")
                         and (r.get("REG_DATE") or 0) > ts)
    diff = []
    for t in sorted(set(res["start"]) | set(stock) | set(used_since) | set(res["recv"]) | set(mine_since)):
        calc = res["start"].get(t, 0) - mine_since.get(t, 0) + res["recv"].get(t, 0)
        if calc != stock.get(t, 0):
            diff.append(f"{t} 지난 {res['start'].get(t, 0)} - 사용 {mine_since.get(t, 0)} + 수령 {res['recv'].get(t, 0)}"
                        f" = {calc} 인데 지금 {stock.get(t, 0)}")
    if diff:
        rep.add("red", "stock", "자재 대조 안 맞음 — " + " / ".join(diff), "재등록·정정 저장·장부 밖 시공 확인")
    else:
        rep.add("green", "stock", f"자재 대조 맞음 — 지난 검사 {sum(res['start'].values())} - 사용 {sum(mine_since.values())}"
                f" + 수령 {sum(res['recv'].values())} = {sum(stock.values())}")
    other = Counter(r.get("WORK_DIV") for r in rows if r.get("WORK_DATE") == day and r.get("MODEM_DIV") == "10"
                    and r.get("WORK_DIV") != "M1010")
    n_sl = sum(1 for r in rows if r.get("WORK_DATE") == day and r.get("MODEM_DIV") != "10")
    print(f"   기설 {other.get('M1030', 0)}곳 · 교체 {other.get('M1020', 0)}곳 · 슬레이브 {n_sl}대는 사용에서 뺌\n")
    return {"table": table, "start_src": res["start_src"], "start": res["start"], "recv": res["recv"],
            "used_since": dict(mine_since), "stock": stock, "reconcile": diff}


# ── output ────────────────────────────────────────────────────────────────────
def print_report(day, rep, summary, mp):
    red, yel = rep.of("red"), rep.of("yellow")
    print(f"==== [{day}] 작업검사 신호등 — 빨강 {len(red)} · 노랑 {len(yel)}"
          + (" · 문제 없음" if not red and not yel else ""))
    dv = " · ".join(f"{k} {v}" for k, v in summary["div"].items())
    print(f"초록  awms 계기 {summary['meters']} = 마스터 {summary['masters']} ({dv}) + 슬레이브 {summary['slaves']}"
          f" · 지도 완료 {mp['complete']}곳 · 불가 {mp['fail']}곳")
    for x in rep.of("green"):
        print(f"      {x['msg']}")
    if red:
        print("빨강 — 고칠 것")
        for i, x in enumerate(red, 1):
            print(f"  {i}. {x['msg']}\n     할 일: {x['todo']}")
    if yel:
        print("노랑 — 사람이 볼 것")
        for i, x in enumerate(yel, 1):
            print(f"  {i}. {x['msg']}" + (f"\n     볼 것: {x['todo']}" if x["todo"] else "")
                  + "".join(f"\n     사진: {p}" for p in x["photos"]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("day", nargs="?", default=datetime.datetime.now(KST).strftime("%Y%m%d"))
    ap.add_argument("--no-ocr", action="store_true")
    ap.add_argument("--json-out", help="default /tmp/relay/cst_check/<day>.json")
    ap.add_argument("--rows-file", help="(test) awms getMainList rows json instead of fetching")
    ap.add_argument("--detail-file", help="(test) {meter: getDetail row} json instead of fetching")
    ap.add_argument("--ws-file", help="(test) workStatus json instead of fetching")
    ap.add_argument("--unable-file", help="(test) awms 설치불가 selectList rows json instead of fetching")
    ap.add_argument("--no-stock", action="store_true")
    a = ap.parse_args()
    today = datetime.datetime.now(KST).strftime("%Y%m%d")
    outdir = Path(a.json_out).parent if a.json_out else Path("/tmp/relay/cst_check")
    photodir = outdir / f"{a.day}_photos"
    photodir.mkdir(parents=True, exist_ok=True)
    offline = bool(a.rows_file)
    jobs = archive_jobs(a.day)
    rows = json.loads(Path(a.rows_file).read_text()) if a.rows_file else fetch_rows(a.day)
    ship = fetch_ship(refresh=not offline)
    ws = json.loads(Path(a.ws_file).read_text()) if a.ws_file else json.loads(
        urllib.request.urlopen(_ws_authed(WS_URL), timeout=120).read())
    idx = list_index()
    day_rows = [r for r in rows if r.get("WORK_DATE") == a.day]
    t0 = datetime.datetime.now().timestamp()
    cache = None
    if a.detail_file:
        details = json.loads(Path(a.detail_file).read_text())
    elif offline:
        details = {}
    else:
        # 분기가 필요한 행만 — 그날 슬레이브 + 뒷자리 겹치는 앞선 슬레이브. 마스터는 분기가 없다.
        cache = DetailCache(user_id(rows))
        details = fetch_details([r for r in day_rows if r.get("MODEM_DIV") != "10"] + dup_detail_rows(a.day, rows), cache)
    t_det = datetime.datetime.now().timestamp() - t0
    print(f"[{a.day}] awms 올해 {len(rows)}행 · 출고장부 {len(ship.get('rows') or {})} · 지도 {len(ws)}키"
          + (" — 시험 입력" if offline else " — 방금 받음")
          + (f" · 상세 캐시 {cache.hits} / 새로 받음 {cache.fetched}" if cache else "") + "\n")
    rep = Report()
    sites = map_sites(a.day, ws, idx)
    done_site_meters = {m for _, v, ms in sites if v.get("state") == "complete" for m in ms}
    summary, modems = app_check(a.day, rows, ship, idx, details, jobs, rep, done_site_meters)
    mp = map_check(sites, rows, idx, rep)
    map_state_check(a.day, rows, idx, ws, rep)
    # 시험 입력(--rows-file)인데 설치불가 파일이 없으면 이 대조는 건너뛴다(지도 불가가 전부 누락으로 보이지 않게)
    un = None
    if a.unable_file or not offline:
        unable = json.loads(Path(a.unable_file).read_text()) if a.unable_file else fetch_unable(a.day)
        un = unable_check(a.day, sites, rows, unable, idx, ws, rep)
    groups_div = {}
    for r in day_rows:
        if r.get("MODEM_DIV") == "10":
            groups_div[(r.get("MAC_MODEM") or "").upper()] = r.get("WORK_DIV")
    photo_map = archive_photo_map(jobs)
    verdict = None
    t1 = datetime.datetime.now().timestamp()
    if not a.no_ocr:
        meter_rows, mac_rows = ocr_targets(a.day, rows, ship, idx, rep, groups_div)
        need = [r for r, slot in [(r, "5") for r in meter_rows] + [(r, "4") for r in mac_rows]
                if (r["INSTR_NUM"], slot) not in photo_map and r["INSTR_NUM"] not in details]
        if need and not offline and not a.detail_file:
            details.update(fetch_details(need, cache))
        verdict = ocr_check(rows, idx, details, photo_map, rep, photodir, meter_rows, mac_rows)
    t_ocr = datetime.datetime.now().timestamp() - t1
    resolve_outlist(rep, verdict)
    # a 노랑/빨강 about a meter carries its nameplate photo (slot 5) when one is already here — no new download
    for x in rep.items:
        if x["level"] != "green" and not x["photos"]:
            for no in (x.get("meters") or [x.get("meter")])[:6]:
                ph = get_photo(no, "5", photo_map, details, photodir, fetch=False) if no else None
                if ph:
                    x["photos"].append(str(ph))
    if cache:
        print(f"[시간] 상세 {t_det:.1f}초 · 사진 판독 {t_ocr:.1f}초 · 상세 캐시 {cache.hits} / 새로 받음 {cache.fetched}")
    stock = None
    if a.day == today and not a.no_stock and not offline:
        # roll the modem stock forward with today's receipts/installs (영준님 2026-11-10)
        stock = stock_check(a.day, rows, rep, save=True)
    print_report(a.day, rep, summary, mp)
    if stock:
        print("\n타입 | 오늘 사용 | 보유")
        for x in stock["table"]:
            print(f"{x['type']} | {x['used']} | {x['stock']}")
        # awms still books these to me but there is no physical unit (영준님 2026-12-02 "자재보고 때 표시")
        try:
            ex = json.loads((ROOT / "cst-input/backend/stock_exclude.json").read_text())["macs"]
            ghost = sorted(m for m, why in ex.items() if "장부 잔여" in why)
            if ghost:
                print(f"장부엔 있고 실자재 없음 {len(ghost)}개 (재고에서 뺌): {' '.join(ghost)}")
        except Exception:
            pass
    jp = Path(a.json_out) if a.json_out else outdir / f"{a.day}.json"
    jp.write_text(json.dumps({
        "day": a.day, "generatedAt": datetime.datetime.now(KST).isoformat(timespec="seconds"),
        "offline": offline, "summary": summary, "map": mp, "unable": un,
        "level": "red" if rep.of("red") else ("yellow" if rep.of("yellow") else "green"),
        "red": rep.of("red"), "yellow": rep.of("yellow"), "green": rep.of("green"),
        "stock": stock, "modems": modems}, ensure_ascii=False, indent=1))
    print(f"\nJSON {jp}")


if __name__ == "__main__":
    main()
