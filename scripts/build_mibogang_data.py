#!/usr/bin/env python3
"""미보강 list (2026-12-15) + the admin tables for the rest of the same Excel.

Source: 주덕기 과장 12/15 '수량확인' mail — `1130_통합통계 미보강수량 리스트.xlsx` (15,078 meters, KDN
integrated stats as of 11/30: meters not yet reinforced). The PM classified every meter:
  data/inbox_mibogang_20261215/classified.json  (copy of /tmp/relay/mibogang_20261215/)
  row = 계기번호 · 계기번호_전 (old meter, Excel '구') · 주소_원문 · LP칸 · 묶음 · 지도리스트[{리스트, 상태키, 상태}]
        · 원본출처 · awms등록
  묶음 '1' we finished but LP 0 / none · '2' 25·26 불가 record · '3' on one of our lists, not worked
       '3+25불가편입' 25불가 not worked · '4' never given to us (sales replacements, half are 한산 2553 bad meters)

What this builds
  1. data/mibogang/<지사 slug>.json — the new public list '미보강' (registry code 'b', key '주소|미보강').
     Target = 묶음 3 · 3+25불가편입 · 4, minus meters that are on 합동 / 한산교체 now (public work lists — they stay there).
     * Meters that came from another list inherit that row's columns in full (first by SRC_ORDER, then the
       other lists fill the columns the first one lacks). Their old status keys go in '이전상태키' — the detail
       shows those records read-only (js/detail.js). Old workStatus is never touched; the new key starts empty.
     * Meters on no list are built from the Excel: 주소 by geocode_cascade (road address first; the answer must be
       in the same 구, else 구 center approximate — never dropped), 계기타입 from number digits 3-4.
     * Rows with no address, or outside our 7 지사 → admin table 'noaddr' (cannot be placed on a map).
     * One coordinate per 주소 inside this list (exact first) so a site is one marker.
  2. data/reference/mibogang_moved_20261215.json — (계기번호, 리스트, 상태키) of every meter moved off
     미조치 · 미조치(lte) · 25미청구 · 25년불가. scripts/mibogang_moved.py removes them there (permanent axis).
  3. Admin-only map lists (2026-12-15 영준님 "1, 2번은 관리자 리스트를 올리라고" — replaces the admin page):
       data/mibogang-done.json  '미보강(완료)' code d = 묶음 1 (we finished, LP 0 / none) + 완료일·완료근거·11/30 이전 완료
       data/mibogang-bulga.json '미보강(불가)' code f = 묶음 2 (25·26 불가 record)
     Same inheritance (also from 합동·한산교체 rows) and same geocoding; NOT removed from their source lists.
  4. data/inbox_mibogang_20261215/noaddr.json — no address / outside our 7 지사 (cannot be placed), file only.

The inherited rows are frozen on the first run (data/inbox_mibogang_20261215/inherited_rows.json) — after the
move they are gone from the source lists, so a rerun must not read those lists again.

    python3 scripts/build_mibogang_data.py              # build + gates (offline)
    python3 scripts/build_mibogang_data.py --fetch-ws   # first read the 묶음 1 status keys (READ-ONLY workStatus GET) for 완료일

★미보강(완료) 근거(2026-12-17): 최신 모뎀작업리스트(+9/18 누적판, MW_WITH_ALL) ∪ 지도 완료 기록(DONE_MAP_BASIS).
★불가는 미보강(공개)에 없다(2026-12-24, 영구 규칙 — bulga_of · redone_here): 불가 근거가 있으면 불가 친 주소가 지금 주소와
  달라도 미보강(불가). 전체 재빌드 없이 이 규칙만 적용 = python3 scripts/build_mibogang_data.py --bulga-only (아래 bulga_only).
  12월 모뎀작업리스트가 오면 영준님 판단으로 DONE_MAP_BASIS = False(모뎀작업리스트만) — 표 적재는 scripts/load_modem_work_20261102.py 머리 주석.
"""
import json
import re
import subprocess
import sys
from collections import Counter, OrderedDict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
INBOX = ROOT / 'data/inbox_mibogang_20261215'
CLASSIFIED = INBOX / 'classified.json'
INHERIT = INBOX / 'inherited_rows.json'
GEO_CACHE = INBOX / 'geocode-cache.json'
MOVED = ROOT / 'data/reference/mibogang_moved_20261215.json'
OUT_TPL = 'data/mibogang/*.json'
CATEGORY = '미보강'

TARGET_GROUPS = ('3', '3+25불가편입', '4')
KEEP_LISTS = ('합동', '한산교체')                     # public lists — their meters stay there
SRC_ORDER = ['미청구', '미청구불가', '미조치', '미조치lte']   # inheritance priority (richest row first)
LIST_NAME = {'미청구': '25미청구', '미청구불가': '25년불가', '미조치': '미조치', '미조치lte': '미조치(lte)',
             '합동': '합동', '한산교체': '한산교체'}
HANSAN_OLD = ('2553', '2555')
# 분류 '원본출처' -> 화면에 쓰는 짧은 이름(전출처). 없는 것('우리 원본 어디에도 없음')은 칸을 안 둔다.
SOURCE_SHORT = {'25년 미청구 원본': '25년 미청구 원본', '합동(26년 계기교체)': '합동', '보강현황(26년 7월 판)에만': '보강현황 7월 판',
                '미설치 고객 리스트(11/06)': '미설치 리스트', '25년 보강공사 불가 원본': '25년 불가 원본',
                '한산교체(11/18)': '한산교체'}                       # old meter 한산 아미고 → '한산 불량 교체'
TYPE_BY_CODE = {'17': 'E', '19': 'AE', '25': 'G', '26': 'G', '27': 'G', '45': 'G', '46': 'G', '47': 'G',
                '52': '아미고', '53': '아미고', '54': '아미고', '55': '아미고'}
METER_RE = re.compile(r'^[0-9A-Z]{2}[0-9]{9}$')

ws = lambda s: re.sub(r'\s+', ' ', str(s if s is not None else '')).strip()  # noqa: E731


def norm_meter(v):
    s = re.sub(r'[\s-]', '', str(v if v is not None else '')).upper()
    return s.zfill(11) if s.isdigit() else s


def full_seoul(a):
    a = ws(a)
    return re.sub(r'^서울\s', '서울특별시 ', a)


def gu_of(a):
    m = re.search(r'(\S+구)(\s|$)', ws(a))
    return m.group(1) if m else None


def lp_text(v):
    """Excel last column → what the detail shows. 0 = LP value 0 · #N/A = no LP record · text = 불가 reason."""
    s = ws(v)
    if s in ('0', '0.0'):
        return 'LP 0'
    if s in ('#N/A', ''):
        return 'LP 기록 없음'
    return s


def dump(rows):
    return '[\n' + ',\n'.join(json.dumps(r, ensure_ascii=False, separators=(',', ':')) for r in rows) + '\n]'


def load_classified():
    rows = json.loads(CLASSIFIED.read_text(encoding='utf-8'))
    seen, out, dup = set(), [], 0
    for x in rows:          # the Excel repeats a few lines exactly — keep one
        k = (x['계기번호'], x['계기번호_전'], ws(x['주소_원문']), x['묶음'])
        if k in seen:
            dup += 1
            continue
        seen.add(k)
        out.append(x)
    return out, dup


def list_rows_now():
    """(리스트, 계기번호) -> rows in the current map files of the four source lists."""
    import datasets as D
    by = {}
    for cat in SRC_ORDER:
        d = next(x for x in D.DATASETS if x.get('category') == cat)
        for f in D.dataset_files(d):
            p = ROOT / f
            if not p.exists():
                continue
            for r in json.loads(p.read_text(encoding='utf-8')):
                by.setdefault((cat, r.get('계기번호')), []).append(r)
    return by


def inherited(targets):
    """Frozen '리스트|계기번호|상태키' -> source row. Built from the lists on the first run only."""
    if INHERIT.exists():
        snap = json.loads(INHERIT.read_text(encoding='utf-8'))
    else:
        snap = {}
    need = [(l['리스트'], x['계기번호'], l['상태키']) for x in targets for l in x['지도리스트']]
    missing = [n for n in need if '|'.join(n) not in snap]
    if missing:
        now = list_rows_now()
        bad = []
        for cat, m, key in missing:
            addr = key.split('|')[0]
            c = [r for r in now.get((cat, m), []) if r.get('주소') == addr]
            if len(c) != 1:
                bad.append((cat, m, key, len(c)))
                continue
            snap['|'.join((cat, m, key))] = c[0]
        if bad:
            sys.exit(f'★source row not found (or not unique) for {len(bad)} meters {bad[:5]}')
        INHERIT.write_text(json.dumps(snap, ensure_ascii=False, indent=0) + '\n', encoding='utf-8')
        print(f'inherited rows frozen: +{len(missing)} -> {INHERIT.relative_to(ROOT)} ({len(snap):,})')
    return snap


def geocode(addrs):
    """Excel address -> {acc, lat, lng, road, jibun, method}. Cache first. Road-name lookup, same-구 check."""
    from geocode_cascade import resolve
    cache = json.loads(GEO_CACHE.read_text(encoding='utf-8')) if GEO_CACHE.exists() else {}
    todo = [a for a in addrs if a not in cache]
    print(f'geocode: {len(addrs):,} addresses · cached {len(addrs) - len(todo):,} · to ask {len(todo):,}')
    for i, a in enumerate(todo, 1):
        is_road = bool(re.search(r'(로|길)\s*\d', a))
        h = resolve(jibun='' if is_road else a, road=a if is_road else '')
        rec = {'acc': h.accuracy, 'lat': h.lat, 'lng': h.lng, 'method': h.method,
               'road': full_seoul(h.road), 'jibun': full_seoul(h.jibun)}
        got_gu = gu_of(rec['jibun'] or rec['road'] or full_seoul(h.address))
        if h.lat is None or (gu_of(a) and got_gu != gu_of(a)):
            # wrong 구 or nothing → 구 center of the source address, approximate (row is kept)
            g = resolve(jibun=f'서울특별시 {gu_of(a)}', road='') if gu_of(a) else None
            rec = {'acc': 'approximate', 'lat': g.lat if g else None, 'lng': g.lng if g else None,
                   'method': 'gu_center' + ('' if h.lat is None else f'(answered {got_gu})'), 'road': '', 'jibun': ''}
        cache[a] = rec
        if i % 200 == 0:
            GEO_CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=0), encoding='utf-8')
            print(f'  {i}/{len(todo)}')
    GEO_CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=0), encoding='utf-8')
    return cache


STATE_KO = {'complete': '완료', 'fail': '불가', 'hold': '보류'}
WS_G1 = INBOX / 'ws_g1.json'          # 묶음 1 지도 상태키의 workStatus(state·updatedAt·updatedByName 만) — --fetch-ws
WS_URL = 'https://ami-work-1c49a-default-rtdb.asia-southeast1.firebasedatabase.app/workStatus/charger4eleccar'


def fetch_ws(rows):
    """READ-ONLY GET of the 묶음 1 status keys (one request per key). Keeps 3 fields only. Never writes Firebase."""
    import urllib.parse
    import urllib.request
    from concurrent.futures import ThreadPoolExecutor
    from fb_rest import authed
    from status_key import encode_key
    keys = sorted({l['상태키'] for x in rows if x['묶음'] == '1' for l in x['지도리스트']})

    def get(k):
        u = f'{WS_URL}/{urllib.parse.quote(encode_key(k), safe="")}.json'
        v = json.load(urllib.request.urlopen(authed(u), timeout=60))
        return k, ({f: v.get(f) for f in ('state', 'updatedAt', 'updatedByName')} if isinstance(v, dict) else None)
    with ThreadPoolExecutor(6) as ex:
        got = dict(ex.map(get, keys))
    WS_G1.write_text(json.dumps(got, ensure_ascii=False, indent=0), encoding='utf-8')
    print(f'workStatus read-only: {len(keys)} keys · records {sum(1 for v in got.values() if v)} -> {WS_G1.relative_to(ROOT)}')


def kst_day(v):
    """updatedAt (ISO or unix ms) -> 'YYYYMMDD' KST."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    if v in (None, ''):
        return ''
    try:
        if isinstance(v, (int, float)) or str(v).isdigit():
            d = datetime.fromtimestamp(int(v) / 1000, tz=ZoneInfo('Asia/Seoul'))
        else:
            d = datetime.fromisoformat(str(v).replace('Z', '+00:00')).astimezone(ZoneInfo('Asia/Seoul'))
        return d.strftime('%Y%m%d')
    except (ValueError, OSError):
        return ''


def done_dates(g1):
    """계기번호 -> (완료일 YYYYMMDD, 근거). 지도 완료 기록 > 보강현황 현장앱 > 합동 작업일 > 25미청구 최종시공일."""
    import glob
    import sqlite3
    ws = json.loads(WS_G1.read_text(encoding='utf-8')) if WS_G1.exists() else {}
    out = {}
    for x in g1:
        for l in x['지도리스트']:
            v = ws.get(l['상태키'])
            if v and v.get('state') == 'complete' and kst_day(v.get('updatedAt')):
                d = kst_day(v['updatedAt'])
                if x['계기번호'] not in out or d < out[x['계기번호']][0]:
                    out[x['계기번호']] = (d, f"지도 {LIST_NAME.get(l['리스트'], l['리스트'])} 완료")
    need = {x['계기번호'] for x in g1} - set(out)
    con = sqlite3.connect(ROOT / 'data/ami.db')
    for m in sorted(need):
        r = con.execute('SELECT "현장앱","26년시공앱" FROM boranggi WHERE 계기번호_norm=? OR 계기번호_2=? '
                        'ORDER BY snapshot DESC', (m, m)).fetchall()
        for a, b in r:
            d = next((re.sub(r'\D', '', str(v))[:8] for v in (a, b) if re.match(r'^\d{4}-\d{2}-\d{2}', str(v or ''))), '')
            if d:
                out[m] = (d, '보강현황 현장앱')
                break
    con.close()
    need -= set(out)
    for pat, field, why in (('data/hapdong-data.json', '작업일', '합동 작업일'),
                            ('data/hapdong-data-archive.json', '작업일', '합동 작업일'),
                            ('data/hapdong-completed-archive-*.json', '작업일', '합동 작업일'),
                            ('data/michunggu-data.json', '최종시공일', '25미청구 최종시공일'),
                            ('data/michunggu-completed-archive-*.json', '최종시공일', '25미청구 최종시공일')):
        for f in sorted(glob.glob(str(ROOT / pat))):
            for r in json.loads(Path(f).read_text(encoding='utf-8')):
                m = norm_meter(r.get('계기번호'))
                d = re.sub(r'\D', '', str(r.get(field) or ''))[:8]
                if m in need and len(d) == 8:
                    out[m] = (d, why)
                    need.discard(m)
    return out


# 묶음 1·2 = 관리자 전용 지도 리스트 두 개(2026-12-15 영준님 "1, 2번은 관리자 리스트를 올리라고") — 관리자 페이지 대신.
#   원래 리스트에서 떼지 않는다(관리자에게 겹쳐 보여 주는 리스트). 합동·한산교체 행도 물려받는다(우리가 끝낸 곳이 거기다).
ADMIN_LISTS = {
    'd': {'groups': ('1',), 'category': '미보강완료', 'out': 'data/mibogang-done.json'},
    'f': {'groups': ('2',), 'category': '미보강불가', 'out': 'data/mibogang-bulga.json'},
}
ADMIN_SRC_ORDER = ['합동', '한산교체', '미청구', '미청구불가', '미조치', '미조치lte']
NOADDR_OUT = INBOX / 'noaddr.json'      # 주소 없음·관할 밖 — 지도에 못 올린 계기(파일로만, 보고에 수)


def list_rows_any(cats):
    import datasets as D
    by = {}
    for cat in cats:
        d = next(x for x in D.DATASETS if x.get('category') == cat)
        # 지도 파일 먼저, 그다음 완료 아카이브(2026-12-16 — 합동 완료 개소를 아카이브로 옮긴 뒤에도 같은 원래 행을 찾게)
        for p in [ROOT / f for f in D.dataset_files(d)] + [Path(x) for x in D.archive_paths(d['code'])]:
            if not p.exists():
                continue
            for r in json.loads(p.read_text(encoding='utf-8')):
                by.setdefault((cat, norm_meter(r.get('계기번호'))), []).append(r)
    return by


def inherited_admin(rows):
    """묶음 1·2 의 원래 행(지금 지도 리스트). 못 찾거나 여럿이면 None — 엑셀로 만든다(누락 금지).
    떼지 않는 리스트라 매번 지금 파일에서 읽는다(원래 리스트가 바뀌면 따라간다)."""
    now = list_rows_any(ADMIN_SRC_ORDER)
    got, miss = {}, Counter()
    for x in rows:
        for l in x['지도리스트']:
            addr = l['상태키'].split('|')[0]
            c = [r for r in now.get((l['리스트'], norm_meter(x['계기번호'])), [])
                 if addr in (r.get('주소'), r.get('지번주소'), r.get('도로명주소'))]
            if len(c) >= 1:
                got['|'.join((l['리스트'], x['계기번호'], l['상태키']))] = c[0]
            else:
                miss[l['리스트']] += 1
    return got, miss


def archive_keys(meters):
    """계기번호 -> [그 계기가 든 모든 리스트 파일·완료 아카이브 행의 기본 상태키] (2026-12-16 영준님 — 완료 친 사람을 찾으려면
    지도에서 내린 완료 아카이브까지 봐야 한다). 기본형만 만든다: 네임스페이스 리스트 '주소|리스트', plainKey(실효·옛 완료 아카이브) '주소'.
    갈린 키('주소|도로명|리스트…')는 지도(js/detail.js)가 _searchRoKeys 규칙으로 같은 주소의 그 리스트 키를 찾는다."""
    import glob
    import datasets as D
    want = set(meters)
    out = {}
    for d in D.DATASETS:
        if not d.get('category') or d.get('code') in ('b', 'd', 'f') or d.get('source') == 'workStatus':
            continue
        files = [ROOT / f for f in D.dataset_files(d)] + list(D.archive_paths(d['code']))
        for p in files:
            if not Path(p).exists():
                continue
            try:
                rows = json.loads(Path(p).read_text(encoding='utf-8'))
            except Exception:
                continue
            if isinstance(rows, dict):
                rows = [v for v in rows.values() if isinstance(v, dict)]
            for r in rows:
                if not isinstance(r, dict):
                    continue
                m = norm_meter(r.get('계기번호'))
                a = ws(r.get('주소'))
                if m in want and a:
                    k = a if d.get('plainKey') else f"{a}|{d['category']}"
                    out.setdefault(m, [])
                    if k not in out[m]:
                        out[m].append(k)
    return out


def add_archive_keys(rows_out):
    """이전상태키가 없는 행(엑셀로 만든 행)에 아카이브·리스트 키를 넣는다. 이미 있는 행은 뒤에 덧붙인다(중복 없이)."""
    ak = archive_keys({r['계기번호'] for r in rows_out})
    n = 0
    for r in rows_out:
        ks = ak.get(r['계기번호'], [])
        if not ks:
            continue
        cur = list(r.get('이전상태키') or [])
        new = cur + [k for k in ks if k not in cur]
        if new != cur:
            r['이전상태키'] = new
            n += 1
    return n


# ── 빈 상세 채우기 (2026-12-16 영준님 "인입주·변대주·DCU ID·동호수 같은 것은 가져와야 해") ──────────────────────
#   새 계기번호, 없으면 철거 계기번호(계기번호_전)로 찾아 아래 칸만. 이미 값이 있으면 덮지 않는다. 다른 칸은 안 가져온다.
#   우선순위: 우리 행(리스트·완료 아카이브 — 합동·한산교체·25 먼저) > boranggi(최신 snapshot, 계기번호_2=신설·계기번호=철거)
#            > 모뎀작업리스트 11/02(modem_work_20261102) > modem_work_all(9/18).
#   ★변대주 3축은 형태로 칸 판정(이름=한글, 번호=8자리, DCUID=10자리), DCUID 앞 8 = 번호는 계산으로 유도. 어긋나면 새로 채운 쪽을 비운다.
#   ★대장출처 칸이 있는 행(미조치·25 출신 — 변대주 영역이 DCU 대장 판정 결과)은 변대주·번호·DCUID 를 건드리지 않는다
#     ('대장미등재' = DCU 없음이 판정이다). 인입주·동호수·상호만 채운다.
FILL_FIELDS = ('인입주', '변대주', '변대주번호', 'DCUID', '동호수', '상호')
_RE_NAME = re.compile(r'[가-힣]')
_RE_NUM8 = re.compile(r'^[0-9A-Z]{8}$')
_RE_DCU10 = re.compile(r'^[0-9A-Z]{10}$')
_FILL_ORDER = ['합동', '한산교체', '미청구', '미청구불가']


def _clean(v):
    s_ = ws(v)
    return '' if s_ in ('', '0', '-', '#N/A', 'nan', 'None', 'NaN') else s_


def _ok(field, v):
    if not v:
        return False
    if field == '변대주':
        return bool(_RE_NAME.search(v))
    if field == '변대주번호':
        return bool(_RE_NUM8.match(v.upper()))
    if field == 'DCUID':     # 2026-12-16: DCU 후보는 대장(dcu_master)에 있는 값만 — KDN 'DCU ID' 칸의 LTE 번호를 막는다
        return bool(_RE_DCU10.match(v.upper())) and v.upper() in _dcu_master_ids()
    return True


_DM_IDS = None
_RE_LTE_IN_DCU = re.compile(r'^([0-9]{10}|(4764|47S3|G1S3)[0-9]{7})$')   # = scripts/validate_bdju.py LTE_IN_DCU


def _dcu_master_ids():
    global _DM_IDS
    if _DM_IDS is None:
        import sqlite3
        con = sqlite3.connect(ROOT / 'data/ami.db')
        _DM_IDS = {str(d).strip().upper() for (d,) in con.execute('SELECT DCU_ID FROM dcu_master') if d}
        con.close()
    return _DM_IDS


def add_dcu_comm(rows_out):
    """DCUID 가 대장에 있는데 DCU통신방식이 빈 행에 대장 인입망통신방식을 싣는다(2026-12-16 상세 띠 LTE/IoT/PLC/HPGP 판정 1순위).
    대장출처 행(대장 묶음을 통째로 가진 행)은 건드리지 않는다."""
    import sqlite3
    con = sqlite3.connect(ROOT / 'data/ami.db')
    comm = {str(d).strip().upper(): ws(c) for d, c in con.execute('SELECT DCU_ID, 인입망통신방식 FROM dcu_master') if d}
    con.close()
    st = Counter()
    for r in rows_out:
        d = _clean(r.get('DCUID')).upper()
        if d and not r.get('대장출처') and not _clean(r.get('DCU통신방식')) and comm.get(d):
            r['DCU통신방식'] = comm[d]
            st[f'DCU통신방식 {comm[d]}'] += 1
    return st


BULGA_TABLE = '모뎀설치불가개소'      # awms 모뎀설치불가개소 엑셀(KDN) — 최신 snapshot 만 본다


def latest_bulga():
    """계기번호 -> (사유, 상세, 작업일자) — 모뎀설치불가개소 최신 snapshot. (snapshot, dict)"""
    import sqlite3
    con = sqlite3.connect(ROOT / 'data/ami.db')
    snap = con.execute(f'SELECT MAX(snapshot) FROM "{BULGA_TABLE}"').fetchone()[0]
    got = {}
    for m, a, b, d in con.execute(f'SELECT 계기번호_norm, "불가,철거사유", "불가,철거상세사유", 작업일자 FROM "{BULGA_TABLE}" '
                                  'WHERE snapshot=? ORDER BY 작업일자 DESC', (snap,)):
        m = norm_meter(m)
        if m and m not in got:
            got[m] = (ws(a), ws(b), ws(d))
    con.close()
    return snap, got


WS_BULGA = INBOX / 'ws_bulga.json'    # 설치불가 계기의 이전상태키 workStatus(state·updatedAt·updatedByName 만, 읽기 전용 GET 캐시)


def ws_states(keys):
    """상태키 -> {state, updatedAt, updatedByName} | None. 캐시에 없는 키만 읽기 전용 GET(쓰기 0) 하고 캐시에 더한다."""
    import urllib.parse
    import urllib.request
    from concurrent.futures import ThreadPoolExecutor
    cache = json.loads(WS_BULGA.read_text(encoding='utf-8')) if WS_BULGA.exists() else {}
    need = sorted(set(keys) - set(cache))
    if need:
        from fb_rest import authed
        from status_key import encode_key

        def get(k):
            import time
            u = f'{WS_URL}/{urllib.parse.quote(encode_key(k), safe="")}.json'
            for i in range(4):          # 읽기 전용 GET — 끊기면(SSL EOF 등) 잠깐 쉬고 다시
                try:
                    v = json.load(urllib.request.urlopen(authed(u), timeout=60))
                    break
                except OSError:
                    if i == 3:
                        raise
                    time.sleep(2 * (i + 1))
            return k, ({f: v.get(f) for f in ('state', 'updatedAt', 'updatedByName')} if isinstance(v, dict) else None)
        with ThreadPoolExecutor(4) as ex:
            cache.update(dict(ex.map(get, need)))
        WS_BULGA.write_text(json.dumps(cache, ensure_ascii=False, indent=0), encoding='utf-8')
    return cache


def addr_forms(a):
    """주소 한 줄 -> 비교용 꼴들(공백 제거). '서울특별시 마포구 월드컵로17길 25-10(망원동 57-80)' 이면
    통째·괄호 앞(도로명)·'시 구 + 괄호 안'(지번) 셋 — 같은 곳을 도로명·지번 어느 쪽으로 적어도 같다고 본다."""
    a = ws(a)
    out = {re.sub(r'\s+', '', a)}
    m = re.match(r'^(.*?)\s*\(([^()]+)\)\s*$', a)
    parts = [a]
    if m:
        out.add(re.sub(r'\s+', '', m.group(1)))
        parts.append(m.group(1))
        head = re.match(r'^((?:서울특별시|서울)\s+\S+구)\s', a)
        if head:
            out.add(re.sub(r'\s+', '', head.group(1) + ' ' + m.group(2)))
            parts.append(head.group(1) + ' ' + m.group(2))
    # 핵심 꼴(2026-12-17) — 지번 '구 동 [산]본번-부번' · 도로명 '구 길 번호' 까지만(뒤 층·건물명·호 무시, 부번 0 은 없는 것과 같게).
    for x in parts:
        x = re.sub(r'^(서울특별시|서울)\s+', '', x)
        k = re.match(r'^(\S+구)\s+(\S+(?:동|가))\s+(산)?\s*(\d+)(?:-(\d+))?(?!\d)', x)
        if k and not re.search(r'(로|길)$', k.group(2)):
            sub = k.group(5) if k.group(5) and k.group(5) != '0' else ''
            out.add(f'#J{k.group(1)}{k.group(2)}{k.group(4)}{"-" + sub if sub else ""}')   # '산' 표기 차이는 같은 곳으로(지오코더마다 다름)
        k = re.match(r'^(\S+구)\s+(\S+(?:로|길))\s*(\d+)(?:-(\d+))?(?!\d)', x)
        if k:
            sub = k.group(4) if k.group(4) and k.group(4) != '0' else ''
            out.add(f'#R{k.group(1)}{k.group(2)}{k.group(3)}{"-" + sub if sub else ""}')
    return out


def _yymmdd(d):
    d = re.sub(r'\D', '', str(d or ''))[:8]
    return f'{d[2:4]}/{d[4:6]}/{d[6:8]}' if len(d) == 8 else ''


def done_evidence(rows):
    """계기번호 -> [(YYYYMMDD, 누가, 근거, 주소꼴 set, 주소 원문)] — 완료 근거마다 장소(2026-12-17 옮겨 달린 계기 판정).
    지도 완료(이전상태키 workStatus complete) · 보강현황 현장앱/26년시공앱 · 합동 작업일 · 25미청구 최종시공일."""
    import glob
    import sqlite3
    meters = {norm_meter(r.get('계기번호')) for r in rows}
    out = {m: [] for m in meters}
    wsd = ws_states([k for r in rows for k in (r.get('이전상태키') or [])])
    for r in rows:
        m = norm_meter(r.get('계기번호'))
        for k in (r.get('이전상태키') or []):
            v = wsd.get(k) or {}
            if v.get('state') == 'complete':
                a = k.split('|')[0]
                out[m].append((kst_day(v.get('updatedAt')), ws(v.get('updatedByName')), '지도 완료', addr_forms(a), a))
    con = sqlite3.connect(ROOT / 'data/ami.db')
    for n1, n2, ji, do, a1, a2 in con.execute('SELECT 계기번호_norm, 계기번호_2, 지번, 도로명, "현장앱", "26년시공앱" FROM boranggi'):
        for m in {norm_meter(n1), norm_meter(n2)} & meters:
            d = next((re.sub(r'\D', '', str(x))[:8] for x in (a1, a2) if re.match(r'^\d{4}-\d{2}-\d{2}', str(x or ''))), '')
            if d and (ji or do):
                fs = set().union(*[addr_forms(x) for x in (ji, do) if x])
                out[m].append((d, '', '보강현황', fs, ws(ji or do)))
    con.close()
    for pat, field, who, why in (('data/hapdong-data.json', '작업일', '작업자', '합동'),
                                 ('data/hapdong-completed-archive-*.json', '작업일', '작업자', '합동'),
                                 ('data/michunggu-data.json', '최종시공일', '시공자', '25미청구'),
                                 ('data/michunggu-completed-archive-*.json', '최종시공일', '시공자', '25미청구')):
        for f in sorted(glob.glob(str(ROOT / pat))):
            for x in json.loads(Path(f).read_text(encoding='utf-8')):
                m = norm_meter(x.get('계기번호'))
                d = re.sub(r'\D', '', str(x.get(field) or ''))[:8]
                if m in meters and len(d) == 8:
                    fs = set().union(*[addr_forms(x.get(k)) for k in ('주소', '도로명주소', '지번주소') if x.get(k)])
                    out[m].append((d, ws(x.get(who)), why, fs, ws(x.get('주소'))))
    return out


def place_cmp(a_forms, b_forms):
    """'same' · 'diff' · 'unknown'(지번끼리·도로명끼리 견줄 꼴이 없음 — 도로명만 있는 행 vs 지번 기록 같은 것)."""
    if a_forms & b_forms:
        return 'same'
    ka = {f[:2] for f in a_forms if f.startswith('#')}
    kb = {f[:2] for f in b_forms if f.startswith('#')}
    return 'diff' if ka & kb else 'unknown'


def latest_modem_table(con):
    """가장 최신 모뎀작업리스트 표 — 이름 modem_work_YYYYMMDD 중 날짜가 가장 큰 것, 없으면 modem_work_all.
    ★새 판이 오면(예 모뎀작업리스트_20261215.xlsx): scripts/load_modem_work_20261102.py 를 그 파일·표 이름 날짜로 바꿔 적재하고
      이 빌더만 다시 돌린다(python3 scripts/build_mibogang_data.py) — 표 고르기는 여기서 저절로."""
    names = [n for (n,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'modem_work_%'")]
    dated = sorted(n for n in names if re.fullmatch(r'modem_work_\d{8}', n))
    return dated[-1] if dated else 'modem_work_all'


MW_STATUS = ('조치완료', '확정')
# ★최신 판에 9/18 누적판(modem_work_all)도 더한다 — 11/02 판은 누적이 아니다(5,741행·계기 5,548, 9/18 판 66,679행과 겹치는 계기 2,860).
#   최신 판만 보면 9/18 판에만 있는 26년 등록 계기 274 가 완료에서 빠진다(2026-12-17 실측). 최신 판만 쓰려면 False.
MW_WITH_ALL = True
MW_KINDS = ('신설', '기설', '교체')


def modem_work_evidence(meters):
    """(표 이름, 계기번호(현) -> [(YYYYMMDD, 작업자, 지사(‘지사’ 뗌), 작업구분)]) — 최신 모뎀작업리스트 한 판만
    (2026-12-17 영준님 "근거는 모뎀작업리스트로만 하자. 그게 26공사 분량이야. 최신 거 더 오면 그것으로 다시 할 거야").
    진행 상태 조치완료·확정, 작업구분 신설·기설·교체. 그 판에 작업자 칸이 없으면(11/02 판) modem_work_all 의 같은 계기·같은 날 작업자1 로 이름만 채움."""
    import sqlite3
    con = sqlite3.connect(ROOT / 'data/ami.db')
    t = latest_modem_table(con)
    out = {}
    for tt in ([t, 'modem_work_all'] if MW_WITH_ALL and t != 'modem_work_all' else [t]):
        cols = {c for (c,) in con.execute(f"SELECT name FROM pragma_table_info('{tt}')")}
        who = '"작업자1"' if '작업자1' in cols else "''"
        q = (f'SELECT 계기번호_norm, 작업일자, {who}, 지사, 작업구분 FROM "{tt}" WHERE "진행 상태" IN (?,?) AND 작업구분 IN (?,?,?)')
        for m, d, w, j, k in con.execute(q, MW_STATUS + MW_KINDS):
            m = norm_meter(m)
            if m in meters:
                e = [re.sub(r'\D', '', str(d or ''))[:8], ws(w), re.sub(r'지사$', '', ws(j)), ws(k)]
                if e not in out.setdefault(m, []):
                    out[m].append(e)
    if MW_WITH_ALL and t != 'modem_work_all':
        t = f'{t}+modem_work_all'
    if any(not e[1] for es in out.values() for e in es):
        names = {}
        for m, d, w in con.execute('SELECT 계기번호_norm, 작업일자, 작업자1 FROM modem_work_all'):
            names[(norm_meter(m), re.sub(r'\D', '', str(d or ''))[:8])] = ws(w)
        for m, es in out.items():
            for e in es:
                e[1] = e[1] or names.get((m, e[0]), '')
    con.close()
    return t, {m: [tuple(e) for e in es] for m, es in out.items()}


# ★2026-12-17 13시 영준님 "26 모뎀보강리스트 12월 판 없는데, 지도 기준으로 다시 돌려" — 12월 모뎀작업리스트가 올 때까지
#   완료 근거 = 모뎀작업리스트 ∪ 지도 완료 기록(상태키 state complete · 그 계기 체크). 12월 판이 들어오면 영준님 판단으로 False.
DONE_MAP_BASIS = True
MB_NS = ('미보강', '미보강완료', '미보강불가')


def pull_ws_all():
    """workStatus 통째 읽기 전용 GET 한 번(archive_done_sites.py --pull 과 같은 길). 쓰기 0."""
    import time
    import urllib.request
    from fb_rest import authed
    cache = INBOX / 'ws_all.json'       # 같은 빌드를 거듭 돌릴 때 30분 안이면 다시 안 받음(data/ 는 git 밖)
    if cache.exists() and time.time() - cache.stat().st_mtime < 1800:
        ws_ = json.loads(cache.read_text(encoding='utf-8'))
        print(f'workStatus 캐시 {len(ws_):,} 키 ({int((time.time() - cache.stat().st_mtime) // 60)}분 전)')
        return ws_
    for i in range(4):
        try:
            body = urllib.request.urlopen(authed(WS_URL + '.json'), timeout=300).read()
            ws_ = json.loads(body)
            if isinstance(ws_, dict) and ws_:
                break
            raise ValueError('빈 응답')
        except (OSError, ValueError) as e:
            if i == 3:
                raise
            print(f'  workStatus 읽기 재시도 {i + 1}: {e}')
            time.sleep(5 * (i + 1))
    cache.write_text(json.dumps(ws_, ensure_ascii=False), encoding='utf-8')
    print(f'workStatus 읽기 전용 {len(ws_):,} 키')
    return ws_


def map_done_evidence(rows, ws_all):
    """계기번호 -> [(YYYYMMDD, 누가, '지도 완료'|'지도 체크')] — 그 계기의 상태키(이전상태키 + 미보강 세 리스트 자기 키)에서
    state complete 이거나 그 계기 체크. 키 주소가 지금 주소와 다른 곳이면 근거 아님(옮겨 달린 계기 규칙, 표기 차이는 같은 곳)."""
    from status_key import encode_key
    out = {}
    for r in rows:
        m = norm_meter(r['계기번호'])
        here = here_forms(r)
        keys = list(r.get('이전상태키') or []) + [f"{r['주소']}|{ns}" for ns in MB_NS]
        for k in dict.fromkeys(keys):
            v = ws_all.get(encode_key(k))
            if not isinstance(v, dict):
                continue
            if place_cmp(addr_forms(k.split('|')[0]), here) == 'diff':
                continue
            if v.get('state') == 'complete':
                out.setdefault(m, []).append((kst_day(v.get('updatedAt')), ws(v.get('updatedByName')), '지도 완료'))
            mc = (v.get('meterChecks') or {})
            c = mc.get(encode_key(m)) or mc.get(m)
            if isinstance(c, dict) and c.get('checked'):
                out.setdefault(m, []).append((kst_day(c.get('ts')) if c.get('ts') else '', ws(c.get('by') or c.get('byName')), '지도 체크'))
            elif not c and m in (v.get('checkedMeters') or []):
                out.setdefault(m, []).append(('', '', '지도 체크'))
    return out


def here_forms(r):
    return set().union(*[addr_forms(r.get(f)) for f in ('주소', '지번주소', '도로명주소') if r.get(f)])


# ★영구 규칙(2026-12-24 영준님 "리스트에서 불가 다 빼라고 했잖아" · 옮겨 단 계기도 "불가한 거잖아") — 불가 근거가 있는 계기는
#   불가를 친 주소가 지금 주소와 달라도 미보강(공개)에 두지 않고 미보강(불가)로. 12/16·12/17 의 '다른 주소 불가는 공개' 예외는 없앴다.
#   전 주소는 정보로만 남긴다(불가전주소). 불가보다 나중에 지금 주소에서 완료한 계기만 불가로 안 옮긴다(redone_here).
def bulga_of(r, b_got, ws_all):
    """불가 근거 -> {'목록': (사유, 상세, 작업일자)|None, '지도': [(상태키, 기록)], '날짜': 'YYYYMMDD'(가장 늦은 불가)} · 없으면 None.
    근거 = 최신 설치불가 목록(b_got) 또는 이전상태키 중 state fail. 지금 리스트의 자기 키('주소|미보강')는 근거가 아니다."""
    from status_key import encode_key
    lst = b_got.get(norm_meter(r['계기번호']))
    fails = [(k, ws_all[encode_key(k)]) for k in (r.get('이전상태키') or [])
             if isinstance(ws_all.get(encode_key(k)), dict) and ws_all[encode_key(k)].get('state') == 'fail']
    if not lst and not fails:
        return None
    days = [kst_day(v.get('updatedAt')) or '' for _, v in fails]
    if lst:
        days.append(re.sub(r'\D', '', lst[2])[:8])
    return {'목록': lst, '지도': fails, '날짜': max(days)}


def redone_here(r, day, mw, mapev, ws_all):
    """불가 날짜(day)보다 나중에 지금 주소에서 완료한 기록 (YYYYMMDD, 누가, 근거) 중 가장 늦은 것 · 없으면 None.
    mw = modem_work_evidence, mapev = map_done_evidence(다른 주소의 완료는 거기서 이미 빠짐). 자기 키에서 그 계기만 개별불가면 완료 아님."""
    from status_key import encode_key
    m = norm_meter(r['계기번호'])
    for ns in MB_NS:
        v = ws_all.get(encode_key(f"{r['주소']}|{ns}"))
        if isinstance(v, dict) and m in (v.get('failedMeters') or {}):
            return None
    jisa = re.sub(r'지사$', '', ws(r.get('지사')))
    # 체크만 있고 완료를 안 친 것('지도 체크')은 완료로 안 본다
    es = [(e[0], e[1], e[2]) for e in mapev.get(m) or [] if e[2] == '지도 완료'] + [(e[0], e[1], '모뎀작업리스트') for e in mw.get(m) or [] if e[2] == jisa]
    es = [e for e in es if e[0] and e[0] > day]
    return max(es) if es else None


def mark_bulga(r, ev, tag):
    """미보강(불가)로 가는 행에 불가 칸 — 목록 근거면 사유·상세·설치불가일·출처, 전 주소에서 친 불가면 불가전주소(정보)."""
    if ev['목록']:
        a_, b_, d_ = ev['목록']
        r['불가사유'], r['불가상세'], r['설치불가일'] = a_, b_, d_[:10]
        r['미보강출처'] = tag
    away = [k for k, _ in ev['지도'] if place_cmp(addr_forms(k.split('|')[0]), here_forms(r)) == 'diff']
    if away and len(away) == len(ev['지도']) and not r.get('불가전주소'):
        r['불가전주소'] = short_addr(away[0].split('|')[0])
    for k in ('완료일', '완료근거', '11/30 이전 완료', 'awms작업표시'):
        r.pop(k, None)


def bulga_tag(snap):
    return f'26년 설치불가({snap[4:6]}/{snap[6:8]})'


def short_addr(a):
    """'서울특별시 마포구 상암동 34-0' -> '상암동 34-0'"""
    return re.sub(r'^(서울특별시|서울)\s+\S+구\s+', '', ws(a))


def strip_lte_dcu(rows_out):
    """DCUID 칸의 LTE 모뎀 번호(LTE_IV 숫자 10 · LTE 11)를 비운다 — 영준님 12/16 "그것은 위에 변대주 필드에서 빼기로 했어".
    값은 추적용 칸 LTE장치(화면 안 씀)에 둔다. 그 값 앞 8 로 계산된 변대주번호도 비운다. 이름·인입주는 그대로."""
    st = Counter()
    for r in rows_out:
        d = _clean(r.get('DCUID')).upper()
        if d and _RE_LTE_IN_DCU.match(d):
            r['LTE장치'] = d
            r['DCUID'] = ''
            st['DCUID LTE 번호 비움'] += 1
            if _clean(r.get('변대주번호')).upper() == d[:8]:
                r['변대주번호'] = ''
                st['같이 비운 변대주번호'] += 1
    return st


_our_idx = None


def _our_rows():
    """계기번호(새) -> [행], 계기번호_전(철거) -> [행] — 리스트 파일·완료 아카이브 전부(미보강 셋 빼고). 우선순위 순."""
    global _our_idx
    if _our_idx is not None:
        return _our_idx
    import datasets as D
    ds = [d for d in D.DATASETS if d.get('category') and d.get('code') not in ('b', 'd', 'f') and d.get('source') != 'workStatus']
    ds.sort(key=lambda d: _FILL_ORDER.index(d['category']) if d['category'] in _FILL_ORDER else 99)
    new, old = {}, {}
    for d in ds:
        for p in [ROOT / f for f in D.dataset_files(d)] + list(D.archive_paths(d['code'])):
            if not Path(p).exists():
                continue
            try:
                rows = json.loads(Path(p).read_text(encoding='utf-8'))
            except Exception:
                continue
            if isinstance(rows, dict):
                rows = [v for v in rows.values() if isinstance(v, dict)]
            for r in rows:
                if not isinstance(r, dict):
                    continue
                m = norm_meter(r.get('계기번호'))
                if m:
                    new.setdefault(m, []).append(r)
                mo = norm_meter(r.get('계기번호_전'))
                if mo:
                    old.setdefault(mo, []).append(r)
    _our_idx = (new, old)
    return _our_idx


def _vals_ours(r):
    return {'인입주': _clean(r.get('인입주')), '변대주': _clean(r.get('변대주')),
            '변대주번호': _clean(r.get('변대주번호')).upper(), 'DCUID': _clean(r.get('DCUID')).upper(),
            '동호수': _clean(r.get('동호수')), '상호': _clean(r.get('상호')) or _clean(r.get('공동주택명'))}


def fill_detail(rows_out):
    """rows_out 의 빈 칸을 채운다(제자리). -> Counter(칸별·출처별·철거번호로만·못 찾음)."""
    import sqlite3
    new_i, old_i = _our_rows()
    con = sqlite3.connect(ROOT / 'data/ami.db')
    st = Counter()

    # boranggi 는 74만 행이라 계기마다 질의하면 느리다(신설 열 색인 없음) — 최신 snapshot 먼저 한 번 읽어 사전으로.
    bor_new, bor_old = {}, {}
    for row in con.execute('SELECT 계기번호_2, 계기번호_norm, 인입주, 변대주, "DCU ID", 공동주택명, 상호명 FROM boranggi '
                           'ORDER BY snapshot DESC'):
        mn, mo = norm_meter(row[0]), norm_meter(row[1])
        if mn and mn not in bor_new:
            bor_new[mn] = row[2:]
        if mo and mo not in bor_old:
            bor_old[mo] = row[2:]

    def boranggi(m, side):
        q = (bor_new if side == 'new' else bor_old).get(m)
        if not q:
            return None
        d = _clean(q[2]).upper()
        return {'인입주': _clean(q[0]), '변대주': _clean(q[1]), 'DCUID': d,
                '변대주번호': d[:8] if _ok('DCUID', d) else '', '상호': _clean(q[3]) or _clean(q[4])}

    def modem(table, m):
        try:
            q = con.execute(f'SELECT 변대주번호, DCUID FROM "{table}" WHERE 계기번호_norm=? LIMIT 1', (m,)).fetchone()
        except sqlite3.OperationalError:
            return None
        return {'변대주번호': _clean(q[0]).upper(), 'DCUID': _clean(q[1]).upper()} if q else None

    for r in rows_out:
        m_new = norm_meter(r.get('계기번호'))
        m_old = norm_meter(r.get('계기번호_전'))
        cands = []        # (출처 이름, 쪽, 값들)
        for side, m in (('new', m_new), ('old', m_old)):
            if not m:
                continue
            for x in (new_i.get(m, []) if side == 'new' else old_i.get(m, []) + new_i.get(m, [])):
                if x is not r:
                    cands.append(('우리 행', side, _vals_ours(x)))
        for side, m in (('new', m_new), ('old', m_old)):
            if m:
                v = boranggi(m, side)
                if v:
                    cands.append(('boranggi', side, v))
        for t, name in (('modem_work_20261102', '모뎀작업리스트 11/02'), ('modem_work_all', 'modem_work_all 9/18')):
            for side, m in (('new', m_new), ('old', m_old)):
                if m:
                    v = modem(t, m)
                    if v:
                        cands.append((name, side, v))
        if not cands:
            st['못 찾음'] += 1
            continue
        locked = {'변대주', '변대주번호', 'DCUID'} if r.get('대장출처') else set()
        filled, src_used, sides = {}, set(), set()
        for name, side, vals in cands:
            lv = str(vals.get('DCUID') or '').upper()
            if side == 'new' and _RE_LTE_IN_DCU.match(lv) and not r.get('LTE장치') and not _clean(r.get('DCUID')):
                r['LTE장치'] = lv          # 자료의 'DCU ID' 칸에 온 LTE 번호 — DCU 칸엔 안 넣고 추적용으로만(화면 안 씀, 통신방식 LTE 판정)
                st['LTE장치 기록'] += 1
            for f in FILL_FIELDS:
                if f in locked or f in filled or _clean(r.get(f)):
                    continue
                v = vals.get(f, '')
                if _ok(f, v):
                    filled[f] = v.upper() if f in ('변대주번호', 'DCUID') else v
                    src_used.add(name); sides.add(side)
        # 3축 맞추기 — DCUID 앞 8 = 번호(계산). 어긋나면 새로 채운 쪽을 비운다.
        num = filled.get('변대주번호') or _clean(r.get('변대주번호')).upper()
        dcu = filled.get('DCUID') or _clean(r.get('DCUID')).upper()
        if num and dcu and dcu[:8] != num:
            if 'DCUID' in filled:
                filled.pop('DCUID'); st['DCUID 어긋나 비움'] += 1
            elif '변대주번호' in filled:
                filled.pop('변대주번호'); st['번호 어긋나 비움'] += 1
        if dcu and not num and 'DCUID' in filled and '변대주번호' not in locked and not _clean(r.get('변대주번호')):
            filled['변대주번호'] = filled['DCUID'][:8]
        if not filled:
            st['찾았으나 채울 칸 없음'] += 1
            continue
        for f, v in filled.items():
            r[f] = v
            st[f'칸 {f}'] += 1
        st['채운 계기'] += 1
        for n in src_used:
            st[f'출처 {n}'] += 1
        if sides == {'old'}:
            st['철거번호로만'] += 1
    con.close()
    return st


V1_TABLE = '1130_통합통계_미보강수량_v1__sheet1'   # 주덕기 과장 12/16 v1(같은 15,078줄 + CUST_NO·DCU ID·변대주·인입주)
_nows = lambda s_: re.sub(r'\s+', '', s_ or '')   # noqa: E731


def fill_v1(rows_out):
    """v1 엑셀 값으로 빈 칸만 채운다(제자리, fill_detail 다음). 영준님 12/16 "확인해 보고 맞으면 넣어야지".
    변대주·인입주·고객번호 = 빈 칸만 v1 값. DCUID = 빈 칸일 때만 — v1 값이 10자리·대장(dcu_master)에 있고 그 DCU 변대주명 ==
    이 행 변대주(공백 무시)면 v1, 아니면 대장에서 이 행 변대주명으로 찾은 DCU(하나일 때만), 없으면 비움. 번호 비면 DCUID 앞 8.
    대장출처 행은 변대주 칸 셋을 안 건드린다(fill_detail 과 같음). v1 DCU ID 는 PM 실측상 부정확(11자리 1,702 는 대장에 없는 번호)."""
    import sqlite3
    con = sqlite3.connect(ROOT / 'data/ami.db')
    by_pair, by_new = {}, {}
    for cust, old, new, dcu, bd, ip in con.execute(f'SELECT CUST_NO, 구, 현, "DCU ID", 변대주, 인입주 FROM "{V1_TABLE}"'):
        n = norm_meter(str(new or '').replace('@', ''))
        o = norm_meter(str(old or '').split('*')[-1])
        v = {'고객번호': _clean(cust), 'DCUID': _clean(dcu).upper(), '변대주': _clean(bd), '인입주': _clean(ip)}
        by_pair.setdefault((n, o), v)
        by_new.setdefault(n, []).append(v)
    dm_id, dm_name = {}, {}
    for did, name in con.execute('SELECT DCU_ID, 변대주명 FROM dcu_master'):
        did = _clean(did).upper()
        if did:
            dm_id[did] = _nows(name)
            dm_name.setdefault(_nows(name), set()).add(did)
    awms_mac = {}
    for t in ('modem_work_20261102', 'modem_work_all'):
        for m, mac in con.execute(f'SELECT 계기번호_norm, mac_norm FROM "{t}" WHERE mac_norm != \'\''):
            awms_mac.setdefault(norm_meter(m), set()).add(str(mac).upper())
    con.close()
    st = Counter()
    for r in rows_out:
        v = by_pair.get((norm_meter(r.get('계기번호')), norm_meter(r.get('계기번호_전'))))
        if v is None:
            c = by_new.get(norm_meter(r.get('계기번호')), [])
            v = c[0] if len(c) == 1 else None
        if v is None:
            st['v1 줄 못 찾음'] += 1
            continue
        # ★2026-12-17 영준님 "어제 주과장이 준 걸로 줘야지" — 변대주·인입주·고객번호는 v1 이 이긴다(덮기, v1 이 빈칸이면 그대로).
        #   변대주 이름이 바뀐 행은 옛 DCU·번호·대장 묶음을 남기지 않고 v1 이름으로 대장(dcu_master)에서 다시 맞춘다.
        got = False
        renamed = False
        cat = r.get('category') or ''
        for f in ('변대주', '인입주'):
            nv = v[f] if _ok(f, v[f]) else ''
            old = _clean(r.get(f))
            if nv and _nows(nv) != _nows(old):
                r[f] = nv
                st[f'{"덮음" if old else "채움"} {f}'] += 1
                got = True
                if old:
                    V1_OVERRIDE.append({'계기번호': r.get('계기번호'), '칸': f, '이전': old, 'v1': nv})
                if f == '변대주':
                    renamed = True
        c = v['고객번호']
        if c.isdigit() and len(c) < 10:
            c = c.zfill(10)
        old = _clean(r.get('고객번호'))
        if re.fullmatch(r'\d{10}', c) and c != old:
            r['고객번호'] = c
            st[f'{"덮음" if old else "채움"} 고객번호'] += 1
            got = True
            if old:
                V1_OVERRIDE.append({'계기번호': r.get('계기번호'), '칸': '고객번호', '이전': old, 'v1': c})
        if renamed:
            for k in ('DCUID', '변대주번호', '변대주전산화'):
                if _clean(r.get(k)):
                    st[f'이름 바뀌어 비움 {k}'] += 1
                if k == '변대주전산화':
                    r.pop(k, None)
                else:
                    r[k] = ''
            if r.get('대장출처'):
                for k in ('대장출처', 'DCU차수', 'DCU통신방식', '회선상태', '철거판정'):
                    r.pop(k, None)
                st['이름 바뀌어 대장 묶음 뺌'] += 1
        if (renamed or not r.get('대장출처')) and not _clean(r.get('DCUID')):
            name = _nows(_clean(r.get('변대주')))
            d, how = '', ''
            v10 = v['DCUID'] if len(v['DCUID']) == 10 else ''      # 11자리는 DCU 가 아니라 LTE 모뎀(아래)
            if v10 and _ok('DCUID', v10) and name and dm_id.get(v['DCUID']) == name:
                d, how = v10, 'DCU v1 값'
            elif name and len(dm_name.get(name, ())) == 1:
                d, how = next(iter(dm_name[name])), 'DCU 대장 변대주명'
            elif v10:
                how = 'DCU v1 값 버림·대장 못 찾음' if not dm_name.get(name) else 'DCU v1 값 버림·대장 여럿'
            num = _clean(r.get('변대주번호')).upper()
            if d and num and d[:8] != num:
                st['DCU 번호와 어긋나 비움'] += 1
                d = ''
            if d:
                r['DCUID'] = d; st[f'칸 DCUID ({how})'] += 1; got = True
                if not num:
                    r['변대주번호'] = d[:8]; st['칸 변대주번호(DCUID 앞 8)'] += 1
            elif how:
                st[how] += 1
        # v1 'DCU ID' 11자리 = LTE 모뎀 번호의 다른 표기(영준님 12/16 "47S30000372 -> 01230000372") — 4764·47S3·G1S3 + 숫자 8
        #   -> '012' + 뒤 8. DCUID 칸 아님. 모뎀MAC 칸이 있으면 그 칸(빈 때만), 칸이 없는 리스트(불가 계열)는 새 칸 LTE모뎀.
        raw = v['DCUID']
        if len(raw) == 11:
            mac = '012' + raw[3:] if raw[:4] in ('4764', '47S3', 'G1S3') and raw[3:].isdigit() else ''   # 뒤 8 = 4번째부터
            if not re.fullmatch(r'012\d{8}', mac):
                st['LTE 모뎀 꼴 아님·버림'] += 1
            else:
                ours = re.sub(r'[^0-9A-Za-z]', '', str(r.get('모뎀MAC') or r.get('LTE모뎀') or '')).upper()
                if not ours:        # 행에 없으면 awms 모뎀작업리스트(11/02·누적) 기록 — 다르면 우리 기록을 믿는다
                    aw = sorted(awms_mac.get(norm_meter(r.get('계기번호')), ()))
                    ours = '' if not aw or mac in aw else '/'.join(aw)
                if ours and ours != mac:
                    st['LTE 모뎀 우리 값과 다름·유지'] += 1
                    LTE_DIFF.append({'계기번호': r.get('계기번호'), '우리': ours, 'v1': raw, 'v1변환': mac})
                elif ours:
                    st['LTE 모뎀 이미 같음'] += 1
                else:
                    r['모뎀MAC' if '모뎀MAC' in r else 'LTE모뎀'] = mac
                    st['칸 모뎀MAC(LTE)' if '모뎀MAC' in r and r['모뎀MAC'] == mac else '칸 LTE모뎀'] += 1
                    got = True
        st['채운 계기' if got else '채울 칸 없음'] += 1
    return st


V1_OVERRIDE = []  # v1 이 덮은 칸(이전 값 있던 것만) — 보고용 /tmp/relay/v1_override_*.json
LTE_DIFF = []     # v1 LTE 모뎀 번호가 우리 모뎀 기록과 다른 계기(우리 값 유지) — 보고용


def noaddr_row(x):
    a = full_seoul(x['주소_원문'])
    return {'계기번호': x['계기번호'], '계기번호_전': x['계기번호_전'], '주소': a, '묶음': x['묶음'], 'LP칸': lp_text(x['LP칸']),
            '출처': x['원본출처'], '사유': ('현 계기 해지 · 주소 없음' if x['계기번호'] == '해지'
                                       else '주소 없음' if not a else '관할 밖')}


def build(sel, snap, order, cache, JS):
    """sel = classified rows -> (output rows, [(x, row)], moved, noaddr). Inherit if a source row is in snap."""
    out, moved, noaddr = [], [], []
    for x in sel:
        ls = sorted([l for l in x['지도리스트'] if '|'.join((l['리스트'], x['계기번호'], l['상태키'])) in snap],
                    key=lambda l: order.index(l['리스트']) if l['리스트'] in order else 99)
        if ls:
            base = {}
            for l in ls:
                src = snap['|'.join((l['리스트'], x['계기번호'], l['상태키']))]
                for k, v in src.items():
                    if k not in base or base[k] in ('', None):
                        base[k] = v
                moved.append({'계기번호': x['계기번호'], '리스트': l['리스트'], '상태키': l['상태키']})
            src0 = snap['|'.join((ls[0]['리스트'], x['계기번호'], ls[0]['상태키']))]
            for k in ('주소', '도로명주소', 'lat', 'lng', '좌표정확도', '지사'):   # site identity = first list's row
                if k in src0:
                    base[k] = src0[k]
                elif k == '좌표정확도':
                    base.pop(k, None)
            for k in ('category', '작업일자표시'):
                base.pop(k, None)
            if norm_meter(base.get('계기번호')) != norm_meter(x['계기번호']):
                base['계기번호'] = norm_meter(x['계기번호'])
            base['원래리스트'] = ' · '.join(dict.fromkeys(LIST_NAME.get(l['리스트'], l['리스트']) for l in ls))
            base['이전상태키'] = [l['상태키'] for l in ls]
            out.append((x, base))
            continue
        a = full_seoul(x['주소_원문'])
        if not a or a == '해지' or gu_of(a) not in JS.GU_TO_JISA:
            noaddr.append(noaddr_row(x))
            continue
        g = cache[a]
        m = norm_meter(x['계기번호'])
        r = {'지사': JS.GU_TO_JISA[gu_of(a)],
             '주소': g['jibun'] if g['acc'] == 'exact' and g['jibun'] else a,
             '계기번호': m, '계기타입': TYPE_BY_CODE.get(m[2:4], '')}
        if g['road'] and gu_of(g['road']) == gu_of(a):
            r['도로명주소'] = g['road']
        elif r['주소'] != a:
            r['도로명주소'] = a
        r['lat'], r['lng'] = (round(g['lat'], 6), round(g['lng'], 6)) if g['lat'] is not None else (None, None)
        if g['acc'] != 'exact':
            r['좌표정확도'] = 'approximate'
        # ★엑셀로만 만든 행은 전 리스트가 없다(영준님 2026-12-15 "미보강 신규는 안 쓴다") — 원래리스트 칸을 두지 않는다.
        #   우리 원본 어딘가에 있던 것만 '전출처'(짧은 출처 이름, 화면 회색 칩). 묶음 4·'우리 원본 어디에도 없음'은 칸 없음.
        src = SOURCE_SHORT.get(x['원본출처'])
        if src and x['묶음'] != '4':
            r['전출처'] = src
        out.append((x, r))

    rows_out = []
    for x, r in out:
        r['미보강묶음'] = x['묶음']
        r['LP칸'] = lp_text(x['LP칸'])
        old = norm_meter(x['계기번호_전'])
        if not r.get('계기번호_전'):
            r['계기번호_전'] = old
        elif norm_meter(r['계기번호_전']) != old:
            r['계기번호_전_엑셀'] = old
        if old[:4] in HANSAN_OLD:
            r['미보강표시'] = '한산 불량 교체'
        ea = full_seoul(x['주소_원문'])
        if ea and ea not in (r.get('주소'), r.get('도로명주소')):
            r['주소_엑셀'] = ea
        r['미보강출처'] = x['원본출처']
        rows_out.append(r)

    return (rows_out, out, moved, noaddr, unify_coords(rows_out))


def unify_coords(rows_out):
    """one coordinate per 주소 inside this list (exact first, then list order) — a site is one marker"""
    best = {}
    for r in rows_out:
        if r.get('lat') is None:
            continue
        ex = r.get('좌표정확도', 'exact') == 'exact'
        if r['주소'] not in best or (ex and not best[r['주소']][2]):
            best[r['주소']] = (r['lat'], r['lng'], ex, r.get('좌표정확도'))
    moved_c = 0
    for r in rows_out:
        b = best.get(r['주소'])
        if not b:
            continue
        moved_c += (r.get('lat'), r.get('lng')) != (b[0], b[1])
        r['lat'], r['lng'] = b[0], b[1]
        if b[3]:
            r['좌표정확도'] = b[3]
        else:
            r.pop('좌표정확도', None)
    return moved_c


def gate_and_write(rows_out, out, category, tpl, JS):
    ids = [r['계기번호'] for r in rows_out]
    nulls = [r['계기번호'] for r in rows_out if r.get('lat') is None]
    src_ids = {norm_meter(x['계기번호']) for x, _ in out}
    dupm = [m for m, c in Counter(ids).items() if c > 1]
    print(f'[{category}] rows {len(rows_out):,} · sites {len({r["주소"] for r in rows_out}):,} · null coords {len(nulls)} · '
          f'duplicate meter numbers {len(dupm)} {dupm[:5]} · source-vs-output diff {len(src_ids ^ set(ids))} · '
          f'format violations {sum(1 for m in ids if not METER_RE.match(m))}')
    if nulls or (src_ids ^ set(ids)):
        sys.exit(f'★[{category}] gate failed — nothing written')
    if '*' in tpl:
        parts, cross = JS.split_rows(rows_out)
    else:
        parts, cross = {'all': rows_out}, []
    bad = JS.key_diff(rows_out, parts, category)
    if bad:
        sys.exit(f'★[{category}] status key gate failed {bad[:5]}')
    files = []
    if '*' in tpl:
        (ROOT / Path(tpl).parent).mkdir(parents=True, exist_ok=True)
        for j, slug in JS.JISA_SLUG.items():
            f = ROOT / tpl.replace('*', slug)
            if parts.get(j):
                f.write_text(dump(parts[j]), encoding='utf-8')
                files.append(f)
            elif f.exists():
                f.unlink()
        print(f'[{category}] 지사 files {dict((j, len(v)) for j, v in parts.items())} · cross-지사 addresses {cross}')
    else:
        f = ROOT / tpl
        f.write_text(dump(rows_out), encoding='utf-8')
        files.append(f)
    for gate in (['scripts/validate_bdju.py'], ['scripts/check_geo_gu.py', '--reverse']):
        rc = subprocess.run([sys.executable, str(ROOT / gate[0])] + gate[1:] + [str(f) for f in files],
                            stdout=subprocess.DEVNULL).returncode
        if rc:
            for f in files:
                f.unlink()
            sys.exit(f'★[{category}] {gate[0]} failed — output removed')
    print(f'[{category}] gates pass (validate_bdju · check_geo_gu --reverse) -> {[str(f.relative_to(ROOT)) for f in files]}')


def report(category, rows_out, out, cache):
    print(f'[{category}] by 묶음 {dict(Counter(r["미보강묶음"] for r in rows_out))}')
    o = lambda r: r.get('원래리스트') or ('(전출처) ' + r['전출처'] if r.get('전출처') else '(엑셀만)')  # noqa: E731
    print(f'[{category}] by 전 리스트 {dict(Counter(o(r) for r in rows_out).most_common())}')
    sites = {}
    for r in rows_out:
        sites.setdefault(o(r), set()).add(r['주소'])
    print(f'[{category}] sites by 전 리스트 {dict((k, len(v)) for k, v in sites.items())}')
    ge = Counter(cache[full_seoul(x['주소_원문'])]['method'].split('(')[0] + '·' + cache[full_seoul(x['주소_원문'])]['acc']
                 for x, r in out if '이전상태키' not in r)
    print(f'[{category}] geocode (Excel-built meters) {dict(ge.most_common())} · 한산 불량 교체 '
          f'{sum(1 for r in rows_out if r.get("미보강표시"))}')


def main():
    import jisa_split as JS
    rows, dup = load_classified()
    print(f'classified {len(rows) + dup:,} · exact duplicate lines dropped {dup} · kept {len(rows):,}')
    print(f'묶음 {dict(Counter(x["묶음"] for x in rows))}')
    tg = [x for x in rows if x['묶음'] in TARGET_GROUPS]
    kept_public = [x for x in tg if any(l['리스트'] in KEEP_LISTS for l in x['지도리스트'])]
    tg = [x for x in tg if x not in kept_public]
    print(f'target {len(tg) + len(kept_public):,} · left on 합동/한산교체 '
          f'{dict(Counter(l["리스트"] for x in kept_public for l in x["지도리스트"]))} · new list candidates {len(tg):,}')
    snap = inherited([x for x in tg if x['지도리스트']])
    adm_sel = {code: [x for x in rows if x['묶음'] in a['groups']] for code, a in ADMIN_LISTS.items()}
    adm_snap, adm_miss = inherited_admin([x for v in adm_sel.values() for x in v])
    print(f'admin lists: source rows found {len(adm_snap):,} · not found (built from Excel) {dict(adm_miss)}')

    # geocode every Excel-built row of the three lists in one pass
    def excel_addr(x, sn):
        if any('|'.join((l['리스트'], x['계기번호'], l['상태키'])) in sn for l in x['지도리스트']):
            return None
        a = full_seoul(x['주소_원문'])
        return a if a and a != '해지' and gu_of(a) in JS.GU_TO_JISA else None
    addrs = {excel_addr(x, snap) for x in tg} | {excel_addr(x, adm_snap) for v in adm_sel.values() for x in v}
    cache = geocode(sorted(a for a in addrs if a))

    rows_out, out, moved, noaddr, mc = build(tg, snap, SRC_ORDER, cache, JS)
    print(f'[미보강] coordinates unified per 주소: {mc} · 아카이브·리스트 키 더한 행 {add_archive_keys(rows_out)}')
    print(f'[미보강] DCU 칸 LTE 번호 {dict(strip_lte_dcu(rows_out))}')
    print(f'[미보강] 빈 상세 채우기 {dict(sorted(fill_detail(rows_out).items()))}')
    n0 = len(V1_OVERRIDE)
    print(f'[미보강] v1 덮기·채우기 {dict(sorted(fill_v1(rows_out).items()))}')
    for x in V1_OVERRIDE[n0:]:
        x['리스트'] = CATEGORY
    print(f'[미보강] DCU 통신방식 싣기 {dict(add_dcu_comm(rows_out))}')
    # 영구 축(2026-12-16 영준님 "불가 내역 리스트를 받았잖아, 그러면 제외해야지") — 최신 설치불가 스냅숏 계기는 미보강(공개)에서
    #   빼서 미보강(불가)로. 행 정보·전 리스트·이전상태키 그대로, 불가 사유 = 설치불가 사유 / 상세, 출처 = '26년 설치불가(MM/DD)'.
    b_snap, b_got = latest_bulga()
    b_tag = bulga_tag(b_snap)
    cand = [r for r in rows_out if norm_meter(r.get('계기번호')) in b_got]
    # 지도에서 불가를 친 곳이 지금 주소와 다르면 전 주소(불가전주소)를 정보로 단다.
    #   ★12/16 엔 이런 계기를 공개에 남겼다 — 2026-12-24 영준님 지시로 예외 없앰(bulga_of 위 주석). 전부 불가로.
    wsd = ws_states([k for r in cand for k in (r.get('이전상태키') or [])])
    to_f, away = [], []
    for r in cand:
        fails = [k for k in (r.get('이전상태키') or []) if (wsd.get(k) or {}).get('state') == 'fail']
        here = set().union(*[addr_forms(r.get(f)) for f in ('주소', '지번주소', '도로명주소') if r.get(f)])
        if fails and not any(place_cmp(addr_forms(k.split('|')[0]), here) != 'diff' for k in fails):
            r['불가전주소'] = short_addr(fails[0].split('|')[0])
            away.append(r)
        to_f.append(r)
    to_f_ids = {id(r) for r in to_f}
    rows_out = [r for r in rows_out if id(r) not in to_f_ids]
    out_f = [(x, r) for x, r in out if id(r) in to_f_ids]
    out = [(x, r) for x, r in out if id(r) not in to_f_ids]
    for r in to_f:
        a_, b_, d_ = b_got[norm_meter(r['계기번호'])]
        r['불가사유'], r['불가상세'] = a_, b_
        r['미보강출처'] = b_tag
        r['설치불가일'] = d_[:10]
    print(f'[미보강] 설치불가 {b_snap} 에 있는 계기 {len(cand)} — 미보강(불가)로 옮김 {len(to_f)} 계기 · '
          f'{len({r["주소"] for r in to_f})} 주소 · 그중 전 주소에서 불가 {len(away)} · 남은 미보강 {len(rows_out):,}')
    (INBOX / 'bulga_move_20261216.json').write_text(json.dumps(
        {'옮김': [{'계기번호': r['계기번호'], '주소': r['주소'], '설치불가': ' / '.join(x for x in (r['불가사유'], r['불가상세']) if x),
                   '설치불가일': r['설치불가일'], **({'불가전주소': r['불가전주소']} if r.get('불가전주소') else {})} for r in to_f]},
        ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    # 미보강 공개 쓰기는 아래(완료·불가에서 옮겨 오는 행을 더한 뒤)
    MOVED.write_text(json.dumps(moved, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    print(f'moved off source lists: {dict(Counter(LIST_NAME[m["리스트"]] for m in moved))} '
          f'({len({m["계기번호"] for m in moved}):,} meters)')

    all_noaddr = list(noaddr)
    adm_built = {}
    dd = done_dates(adm_sel['d'])
    for code, a in ADMIN_LISTS.items():
        r_out, o, _mv, na, mc = build(adm_sel[code], adm_snap, ADMIN_SRC_ORDER, cache, JS)
        print(f'[{a["category"]}] 아카이브·리스트 키 더한 행 {add_archive_keys(r_out)}')
        print(f'[{a["category"]}] DCU 칸 LTE 번호 {dict(strip_lte_dcu(r_out))}')
        print(f'[{a["category"]}] 빈 상세 채우기 {dict(sorted(fill_detail(r_out).items()))}')
        n0 = len(V1_OVERRIDE)
        print(f'[{a["category"]}] v1 덮기·채우기 {dict(sorted(fill_v1(r_out).items()))}')
        for x in V1_OVERRIDE[n0:]:
            x['리스트'] = a['category']
        print(f'[{a["category"]}] DCU 통신방식 싣기 {dict(add_dcu_comm(r_out))}')
        all_noaddr += na
        lists_txt = {x['계기번호']: ' · '.join(f"{LIST_NAME.get(l['리스트'], l['리스트'])}"
                                              f"{' ' + STATE_KO[l['상태']] if l.get('상태') in STATE_KO else ''}"
                                              for l in x['지도리스트']) for x in adm_sel[code]}
        aw = {x['계기번호']: x.get('awms등록') for x in adm_sel[code]}
        for r in r_out:
            t = lists_txt.get(r['계기번호'])
            if t:
                r['지도리스트'] = t
            if code == 'd':
                d, why = dd.get(r['계기번호'], ('', ''))
                if d:
                    r['완료일'], r['완료근거'] = d, why
                    if d <= '20261130':
                        r['11/30 이전 완료'] = True
                if aw.get(r['계기번호']):
                    r['awms등록'] = True
        if code == 'f' and to_f:
            r_out += to_f
            o += out_f
            mc += unify_coords(r_out)
        if code == 'd':
            both = sorted({r['계기번호'] for r in r_out if norm_meter(r['계기번호']) in b_got})
            (INBOX / 'done_and_bulga.json').write_text(json.dumps(
                [{'계기번호': m, '설치불가': ' / '.join(x for x in b_got[norm_meter(m)][:2] if x),
                  '설치불가일': b_got[norm_meter(m)][2][:10]} for m in both], ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
            print(f'[{a["category"]}] 설치불가 {b_snap} 에도 있는 계기(옮기지 않음, 목록만) {len(both)} -> '
                  f'{INBOX.relative_to(ROOT)}/done_and_bulga.json')
        adm_built[code] = (r_out, o, mc)

    # ★2026-12-17 영준님 "이런 거 어제 정리했잖아" — 다른 주소에서 친 '완료' 는 지금 주소 기준으로 일이 남은 것:
    #   미보강(완료) 에서 미보강(공개)로 옮기고 상세 작업자 줄에 전 주소. 지금 주소에도 근거가 있으면 그대로(진짜 완료).
    #   '불가' 는 2026-12-24 부터 안 옮긴다(영준님 "불가한 거잖아") — 전 주소만 불가전주소에 적고 미보강(불가)에 둔다.
    #   합동·한산교체 지도에 있는 계기는 공개 리스트에 겹쳐 올리지 않는다(미보강 공개 규칙과 같음).
    keep_pub = {x['계기번호'] for x in rows if any(l['리스트'] in KEEP_LISTS for l in x['지도리스트'])}
    move_log = {'완료→공개': [], '불가(전 주소)': []}
    why_stay = {'d': Counter(), 'f': Counter()}
    r_d, o_d, mc_d = adm_built['d']
    ev = done_evidence(r_d)
    mv = []
    for r in r_d:
        es = ev.get(norm_meter(r['계기번호'])) or []
        here = here_forms(r)
        if not es:
            why_stay['d']['완료 근거 장소 모름(awms 등록만·근거 없음)'] += 1; continue
        cmp_ = [place_cmp(e[3], here) for e in es]
        if 'same' in cmp_:
            why_stay['d']['지금 주소에 근거 있음'] += 1; continue
        if 'diff' not in cmp_:
            why_stay['d']['지번·도로명 대조 불가'] += 1; continue
        es = [e for e, c in zip(es, cmp_) if c == 'diff']
        if r['계기번호'] in keep_pub:
            why_stay['d']['합동·한산교체 지도에 있음'] += 1; continue
        e = sorted(es)[0]
        r['전작업표시'] = ' '.join(x for x in ('작업자', e[1], _yymmdd(e[0]), f'완료({short_addr(e[4])})') if x)
        mv.append(r)
        move_log['완료→공개'].append({'계기번호': r['계기번호'], '주소': r['주소'], '구': gu_of(r['주소']), '근거': e[2],
                                   '전주소': e[4], '누가': e[1], '날짜': e[0]})
    ids = {id(r) for r in mv}
    rows_out += mv
    out += [(x, r) for x, r in o_d if id(r) in ids]
    adm_built['d'] = ([r for r in r_d if id(r) not in ids], [(x, r) for x, r in o_d if id(r) not in ids], mc_d)

    r_f, o_f, mc_f = adm_built['f']
    wsf = ws_states([k for r in r_f for k in (r.get('이전상태키') or [])])
    for r in r_f:
        fails = [k for k in (r.get('이전상태키') or []) if (wsf.get(k) or {}).get('state') == 'fail']
        if not fails:
            why_stay['f']['지도 불가 기록 없음(엑셀·awms 불가)'] += 1; continue
        here = here_forms(r)
        cmp_ = [place_cmp(addr_forms(k.split('|')[0]), here) for k in fails]
        if 'same' in cmp_:
            why_stay['f']['지금 주소에서 불가'] += 1; continue
        if 'diff' not in cmp_:
            why_stay['f']['지번·도로명 대조 불가'] += 1; continue
        fails = [k for k, c in zip(fails, cmp_) if c == 'diff']
        r['불가전주소'] = short_addr(fails[0].split('|')[0])
        v = wsf.get(fails[0]) or {}
        move_log['불가(전 주소)'].append({'계기번호': r['계기번호'], '주소': r['주소'], '구': gu_of(r['주소']), '전주소': fails[0].split('|')[0],
                                   '누가': ws(v.get('updatedByName')), '날짜': kst_day(v.get('updatedAt'))})
    for k, v in move_log.items():
        print(f'[옮겨 달린 계기] {k} {len(v)} · 구 {dict(Counter(x["구"] for x in v).most_common())}')
    print(f'[옮겨 달린 계기] 남김 이유 완료 {dict(why_stay["d"])} · 불가 {dict(why_stay["f"])}')
    (INBOX / 'moved_meters_20261217.json').write_text(json.dumps(
        {**move_log, '남김이유': {k: dict(v) for k, v in why_stay.items()}}, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')

    # ★2026-12-17 영준님 "근거는 모뎀작업리스트로만 하자" — 1번(미보강(완료)) = 최신 모뎀작업리스트에 있는 계기만. 세 리스트를 다시 나눈다.
    #   있음 + 지사 같음 → 완료 · 있음 + 지사 다름(옮겨 달린 계기 의심) → 공개 + 목록 · 아침 '옮겨 달린 계기'(전작업표시)는 공개 그대로
    #   없음 → 불가 근거(기존 규칙: 엑셀 불가 묶음 2 · 최신 설치불가 · 지도 불가)면 불가, 아니면 공개.
    #   마지막에 공개로 가는 행을 한 번 더 본다 — 불가 근거가 있으면 주소와 상관없이 불가(2026-12-24, bulga_of).
    x_of = {id(r): x for x, r in out}
    for code in ('d', 'f'):
        x_of.update({id(r): x for x, r in adm_built[code][1]})
    cur = [('b', r) for r in rows_out] + [('d', r) for r in adm_built['d'][0]] + [('f', r) for r in adm_built['f'][0]]
    mw_t, mw = modem_work_evidence({norm_meter(r['계기번호']) for _, r in cur})
    ws_all = pull_ws_all()
    mapev_all = map_done_evidence([r for _, r in cur], ws_all)     # 불가보다 나중 완료 판정에는 늘 쓴다
    mapev = mapev_all if DONE_MAP_BASIS else {}
    n_map_only = Counter()
    d_keys = [k for c, r in cur if c == 'd' for k in (r.get('이전상태키') or [])]
    wsd2 = ws_states(d_keys)
    dest, log = {}, {'완료→공개': [], '완료→불가': [], '공개→완료': [], '불가→완료': [], '지사 다름(공개, 목록)': [],
                     '옮겨 달린 계기라 공개 그대로': [],
                     '공개→불가(불가 근거)': [], '불가 뒤에 지금 주소 완료(공개 그대로)': []}
    who_top = Counter()

    def _d_bulga(r, m):
        fails = [k for k in (r.get('이전상태키') or []) if (wsd2.get(k) or {}).get('state') == 'fail']
        cmp_ = [place_cmp(addr_forms(k.split('|')[0]), here_forms(r)) for k in fails]
        return 'same' in cmp_ or (m in b_got and 'diff' not in cmp_)

    for c, r in cur:
        m = norm_meter(r['계기번호'])
        es = sorted(mw.get(m) or [])
        jisa = re.sub(r'지사$', '', ws(r.get('지사')))
        item = {'계기번호': r['계기번호'], '주소': r['주소'], '구': gu_of(r['주소']), '지사': r.get('지사'),
                'awms': [{'날짜': e[0], '작업자': e[1], '지사': e[2], '작업구분': e[3]} for e in es]}
        if es:
            # 같은 지사 중 가장 늦은 작업 — 모뎀작업리스트 지사가 일곱 지사가 아니면('서울본부'·'서울고객센터'·'기타2') 지사 모름 = 같은 것으로
            seven = {re.sub(r'지사$', '', j) for j in JS.JISA_TO_GU}
            e = next((x for x in reversed(es) if x[2] == jisa or x[2] not in seven), None)
            if r.get('전작업표시'):
                to = c if c != 'd' else 'b'
                log['옮겨 달린 계기라 공개 그대로'].append(item)
            elif e is None:
                to = 'b'
                log['지사 다름(공개, 목록)'].append(item)
            else:
                to = 'd'
                r['awms작업표시'] = ' '.join(x for x in ('작업자', e[1], f'{e[0][4:6]}/{e[0][6:8]}' if len(e[0]) == 8 else '') if x)
                r['완료일'], r['완료근거'] = (e[0], f'모뎀작업리스트 {e[3]}') if len(e[0]) == 8 else ('', '')
                r.pop('11/30 이전 완료', None)
                if r['완료일'] and r['완료일'] <= '20261130':
                    r['11/30 이전 완료'] = True
                who_top[e[1] or '(이름 없음)'] += 1
        elif c == 'd' and _d_bulga(r, m):
            # v.3 그대로 — 완료 리스트 행에 불가 근거(최신 설치불가 · 같은 주소 지도 불가)가 있으면 지도 완료 기록보다 먼저 불가로
            to = 'f'
            if m in b_got and not r.get('불가사유'):
                a_, b_, d_ = b_got[m]
                r['불가사유'], r['불가상세'], r['설치불가일'] = a_, b_, d_[:10]
        elif mapev.get(m) and not r.get('전작업표시'):
            to = 'd'
            e = sorted(mapev[m], key=lambda x: (x[2] != '지도 완료', x[0] or '99999999'))[0]   # 완료 먼저, 이른 날
            d8 = e[0]
            head = '작업자' if e[2] == '지도 완료' else '체크'
            r['awms작업표시'] = ' '.join(x for x in (head, e[1], f'{d8[4:6]}/{d8[6:8]}' if len(d8) == 8 else '') if x)
            r['완료일'], r['완료근거'] = d8, e[2]
            r.pop('11/30 이전 완료', None)
            if d8 and d8 <= '20261130':
                r['11/30 이전 완료'] = True
            who_top[e[1] or '(이름 없음)'] += 1
            n_map_only[(c, e[2])] += 1
        elif c == 'd':
            to = 'b'          # 불가 근거가 있으면 바로 아래에서 불가로
        else:
            to = c
        if to == 'b':
            bev = bulga_of(r, b_got, ws_all)
            if bev and redone_here(r, bev['날짜'], mw, mapev_all, ws_all):
                log['불가 뒤에 지금 주소 완료(공개 그대로)'].append(item)
            elif bev:
                to = 'f'
                mark_bulga(r, bev, b_tag)
                log['공개→불가(불가 근거)'].append(item)
        if to != 'd':          # 완료 칸은 미보강(완료)에만 — 아침에 완료에서 공개로 온 행의 옛 근거도 지움
            for k in ('완료일', '완료근거', '11/30 이전 완료', 'awms작업표시'):
                r.pop(k, None)
        dest[id(r)] = to
        key = {('d', 'b'): '완료→공개', ('d', 'f'): '완료→불가', ('b', 'd'): '공개→완료', ('f', 'd'): '불가→완료'}.get((c, to))
        if key:
            log[key].append(item)
    allr = [r for _, r in cur]
    rows_out = [r for r in allr if dest[id(r)] == 'b']
    out = [(x_of[id(r)], r) for r in rows_out]
    for code in ('d', 'f'):
        rr = [r for r in allr if dest[id(r)] == code]
        adm_built[code] = (rr, [(x_of[id(r)], r) for r in rr], unify_coords(rr))
    print(f'[1번 = 모뎀작업리스트 {mw_t}] ' + ' · '.join(f'{k} {len(v)}' for k, v in log.items())
          + f' · 결과 미보강 {len(rows_out):,} · 완료 {len(adm_built["d"][0]):,} · 불가 {len(adm_built["f"][0]):,}')
    print(f'[1번] 지도 기록만으로 완료 {sum(n_map_only.values())} {dict(n_map_only)}')
    print(f'[1번] 완료 구별 {dict(Counter(gu_of(r["주소"]) for r in adm_built["d"][0]).most_common())} · 작업자 상위 {who_top.most_common(8)}')
    (INBOX / 'reclass_modemwork_20261217.json').write_text(json.dumps(
        {'표': mw_t, **log, '작업자': dict(who_top.most_common())}, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')

    mc_b = unify_coords(rows_out)
    print(f'[미보강] 옮겨 온 행 더한 뒤 rows {len(rows_out):,} · coordinates unified {mc_b}')
    gate_and_write(rows_out, out, CATEGORY, OUT_TPL, JS)
    report(CATEGORY, rows_out, out, cache)
    for code, a in ADMIN_LISTS.items():
        r_out, o, mc = adm_built[code]
        print(f'[{a["category"]}] coordinates unified per 주소: {mc}')
        gate_and_write(r_out, o, a['category'], a['out'], JS)
        report(a['category'], r_out, o, cache)
        if code == 'd':
            print(f'[{a["category"]}] 완료일 {dict(Counter(r.get("완료근거") or "(모름)" for r in r_out))} · 11/30 이전 '
                  f'{sum(1 for r in r_out if r.get("11/30 이전 완료"))}')
    (INBOX / 'v1_override.json').write_text(json.dumps(V1_OVERRIDE, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    print(f'v1 이 덮은 칸 {dict(Counter(x["칸"] for x in V1_OVERRIDE))} -> {INBOX.relative_to(ROOT)}/v1_override.json')
    (INBOX / 'v1_lte_diff.json').write_text(json.dumps(LTE_DIFF, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    print(f'v1 LTE 모뎀이 우리 모뎀 기록과 다름(우리 값 유지) {len(LTE_DIFF)} -> {INBOX.relative_to(ROOT)}/v1_lte_diff.json')
    NOADDR_OUT.write_text(json.dumps(all_noaddr, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    print(f'not on any map (no address / outside our 7 지사) {len(all_noaddr)} by 묶음 '
          f'{dict(Counter(r["묶음"] for r in all_noaddr))} · {dict(Counter(r["사유"] for r in all_noaddr))} -> '
          f'{NOADDR_OUT.relative_to(ROOT)}')


def bulga_only(go, only=None):
    """전체 재빌드 없이 '불가는 공개에 없다' 규칙만 지금 파일에 적용(2026-12-24). 다른 행·칸은 한 글자도 안 바꾼다.
    only = 계기번호 집합이면 그 계기만 옮기고, 규칙에 걸리지만 목록 밖인 계기는 알리기만 한다. 기본은 드라이런, go 면 씀."""
    import jisa_split as JS
    files = {f: json.loads(f.read_text(encoding='utf-8')) for f in sorted((ROOT / 'data/mibogang').glob('*.json'))}
    f_path = ROOT / ADMIN_LISTS['f']['out']
    r_f = json.loads(f_path.read_text(encoding='utf-8'))
    f_ids = {norm_meter(r['계기번호']) for r in r_f}
    site = {r['주소']: (r['lat'], r['lng']) for r in r_f}
    snap, b_got = latest_bulga()
    ws_all = pull_ws_all()
    pub = [r for rows in files.values() for r in rows]
    _, mw = modem_work_evidence({norm_meter(r['계기번호']) for r in pub})
    mapev = map_done_evidence(pub, ws_all)
    log = {'옮김': [], '불가 뒤에 지금 주소 완료(그대로)': [], '규칙에 걸리지만 지정 목록 밖(그대로)': []}
    moved = []
    for f, rows in files.items():
        keep = []
        for r in rows:
            ev = bulga_of(r, b_got, ws_all)
            if not ev:
                keep.append(r); continue
            m = norm_meter(r['계기번호'])
            redo = redone_here(r, ev['날짜'], mw, mapev, ws_all)
            item = {'계기번호': r['계기번호'], '주소': r['주소'], '지사': r['지사'], '설치불가 목록': bool(ev['목록']),
                    '사유': ' / '.join(x for x in (ev['목록'] or ('', ''))[:2] if x),
                    '지도 불가': [[k, kst_day(v.get('updatedAt')), ws(v.get('updatedByName')), ws(v.get('reason'))] for k, v in ev['지도']],
                    '전 주소만': bool(ev['지도']) and all(place_cmp(addr_forms(k.split('|')[0]), here_forms(r)) == 'diff' for k, _ in ev['지도']),
                    '불가 날짜': ev['날짜'], '나중 완료': redo}
            if only is not None and m not in only:
                log['규칙에 걸리지만 지정 목록 밖(그대로)'].append(item); keep.append(r); continue
            if redo:
                log['불가 뒤에 지금 주소 완료(그대로)'].append(item); keep.append(r); continue
            if m in f_ids:
                sys.exit(f'★{m} 이미 미보강(불가)에 있음 — 멈춤')
            mark_bulga(r, ev, bulga_tag(snap))
            if r['주소'] in site:                       # 불가 쪽에 같은 주소가 있으면 그 좌표로(한 주소 한 마커)
                r['lat'], r['lng'] = site[r['주소']]
            moved.append(r); log['옮김'].append(item)
        files[f] = keep
    r_f += moved
    print(f'[불가만 적용] 설치불가 {snap} · ' + ' · '.join(f'{k} {len(v)}' for k, v in log.items())
          + f' · 미보강 {len(pub):,} -> {len(pub) - len(moved):,} · 미보강(불가) {len(r_f):,}')
    bad = JS.key_diff(r_f, {'all': r_f}, ADMIN_LISTS['f']['category'])
    if bad:
        sys.exit(f'★status key gate failed {bad[:5]}')
    if go:
        for f, rows in files.items():
            f.write_text(dump(rows), encoding='utf-8')
        f_path.write_text(dump(r_f), encoding='utf-8')
        (INBOX / 'bulga_only.json').write_text(json.dumps(log, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
        print('written -> data/mibogang/*.json · data/mibogang-bulga.json · bulga_only.json')
    return log


if __name__ == '__main__':
    if '--bulga-only' in sys.argv:      # [--only <계기번호 줄 파일>] [--go]
        o_ = None
        if '--only' in sys.argv:
            o_ = {norm_meter(x) for x in Path(sys.argv[sys.argv.index('--only') + 1]).read_text(encoding='utf-8').split()}
        lg = bulga_only('--go' in sys.argv, o_)
        sys.exit(0)
    if '--fetch-ws' in sys.argv:
        fetch_ws(load_classified()[0])
    main()
