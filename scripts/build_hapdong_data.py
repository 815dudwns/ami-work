#!/usr/bin/env python3
"""합동시공 데이터셋 빌더 — awms 원본(inbox_hapdong/hapdong_raw_YYYYMMDD.json) -> data/hapdong-data.json

배경(영준님 2026-08-19)
  awms FMPMTR(계기관리 WEB) > 계기현황 > 연간대상 실효계기 목록에서 **다른 지역 계기팀의
  계기교체 완료건**을 뽑아 온다. 합동시공(계기+통신 동시)을 하지 않는 조의 지역은 계기만
  갈리고 모뎀이 안 붙으므로, 그 개소를 우리 통신팀이 다음날 따로 가야 한다.
  그날치를 매일 이 파일에 **덧붙여** 지도에 올린다.

★유니크 키 = CONS_TGT_SEQNO (awms 시공대상 순번)
  '계기번호+작업일'은 못 쓴다 — 실측 2026-08-19분 232건 중 부설계기(WHM_NO10)가 빈 행이
  2건, WORK_DATE 가 빈 행이 1건이라 키가 231개로 뭉개진다. CONS_TGT_SEQNO 는 232/232 고유.

★없는 값은 채우지 않는다
  변대주·DCUID·통신방식·dcu_철거예정은 원본에 아예 없다. 이름 유사매칭 같은 유추로 채우면
  안 된다(2026-08-12 DCUID 유사매칭으로 864건 오염 전례). apply_dcu_status.py 도 돌리지 않는다.

사용:
    python3 scripts/build_hapdong_data.py                 # inbox 의 raw 전부 병합
    python3 scripts/build_hapdong_data.py data/inbox_hapdong/hapdong_raw_20260819.json
    python3 scripts/build_hapdong_data.py <raw> --no-archive   # (쌓기 모드에서는 효과 없음 — 아래)

★2026-11-17 보존 폐지 — 쌓기 모드(STACK_MODE)가 기본이다(영준님 "이제부터 합동은 날마다 넣고
  빼는게 아닌 스택처럼 쌓을것임 ... 3일이 지나도 내리지 않을거임. 이번년도 거의 끝물이라").
  새 수집분은 지도 파일에 계속 쌓이고, 이미 백업에 간 것(11/11 이전)은 돌아오지 않는다.
  아래 --no-archive 설명은 STACK_MODE=False 로 되돌렸을 때만 의미가 있다.

★--no-archive 는 **부분 반영**용이다(2026-09-17 신설).
  하루치를 한 지사만 먼저 올릴 때처럼, 새 작업일의 물량이 아직 적은 채로 보존 경계가 밀리면
  멀쩡한 앞 날짜가 통째로 백업으로 빠져 지도가 빈다(실측: 서은 15건만 올리는데 9/14 304건이 빠질 뻔).
  이 옵션은 **경계를 지금 상태 그대로 묶어 둔다** — 기존 지도의 최소 작업일을 cutoff 로 쓴다.
  ★경계를 아예 없애면 안 된다. 빌더는 아카이브와 지도를 함께 읽어 cutoff 로 다시 가르므로,
    cutoff 를 비우면 **백업에 있던 것이 전부 지도로 돌아온다**(실측 4,731건이 되살아났다).
  ★기본값은 종전대로 보존을 적용한다. 전 지사를 반영하는 정규 수집에서는 쓰지 마라.
  ★지사 필터 같은 것은 **여기에 넣지 않는다.** 전지사·무필터가 원칙이고, 일회성 선별은
    원본을 따로 만들어 인자로 넘긴다(2026-09-02 공사번호 필터로 67건이 잘린 전례).
"""

import collections
import json
import os
import re
import sys
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from geocode_cascade import resolve as geo_resolve, _dong_token_index

ROOT = Path(__file__).resolve().parent.parent
INBOX = ROOT / 'data' / 'inbox_hapdong'

sys.path.insert(0, str(Path(__file__).resolve().parent / 'hapdong'))
from masking import held_index, unmask_rows  # noqa: E402  awms 마스킹 패치 방어(2026-12-17)
MASKED_DROPPED = []
_MASK_IDX = None


def _mask_idx():
    global _MASK_IDX
    if _MASK_IDX is None:
        _MASK_IDX = held_index(INBOX)
    return _MASK_IDX

OUT = ROOT / 'data' / 'hapdong-data.json'
ARCHIVE = ROOT / 'data' / 'hapdong-data-archive.json'
# 완료 아카이브(2026-11-22, scripts/archive_done_sites.py --only h) — 지도에서 완료 개소를 옮긴 파일들.
#   ★여기 든 키(_rec_key = CONS_TGT_SEQNO)는 지도에도 3일 백업에도 다시 넣지 않는다. 원본 raw 가 inbox 에
#     남아 있어 매번 다시 읽히므로, 이 축이 없으면 쌓기 모드가 옮긴 행을 '새 건'으로 되살린다.
#   ★읽기만 한다(아카이브 파일은 archive_done_sites.py 만 쓴다).
DONE_ARCHIVE_GLOB = 'data/hapdong-completed-archive-*.json'
GEO_CACHE = INBOX / 'geocode-cache.json'
WORKERS = 8

# ─── 보존 기간 ─────────────────────────────────────────────────────────────
# 지도에 남기는 기간(일). 이보다 오래된 작업일은 지도 데이터에서 빼고 백업으로 옮긴다.
#   영준님 지시 2026-08-24 "3일 지난 것은 백업하고 지도에서 안 보이게".
#   ★상수 한 줄만 고치면 기간이 바뀐다.
#   ★자동으로 돌지 않는다(영준님 정정 2026-08-24 "내가 업데이트 할 때 같이 해라. 빼는 것도").
#     스케줄러·자동 트리거 없이 **빌더를 돌릴 때만** 함께 처리된다. 그리고 기준일은 오늘이
#     아니라 **데이터의 최신 작업일**이다 — 새 수집분이 들어와야 경계가 움직인다.
#     오늘 날짜를 기준으로 삼으면 수집을 안 한 날에도 시간만 지나면 지도에서 사라진다.
#   ★workStatus(완료 기록)는 건드리지 않는다 — 데이터만 빼고 Firebase 상태는 그대로 둔다.
#     지우면 작업 이력이 사라지고, 같은 주소가 다시 들어올 때 빈 상태로 시작한다.
#   ★뺀 것은 버리지 않는다. 통계는 누적 실적이라 백업분까지 분모에 넣는다
#     (scripts/gen_stats_index.py 가 이 백업 파일도 읽는다).
#   ★2026-09-09 개정: 달력 3일이 아니라 **영업일 3일**이다(영준님 지시).
#     달력으로 세면 주말 낀 월요일마다 목·금 물량이 손도 못 대고 사라진다.
#     예) 최신 작업일이 화요일이면 보존은 화·월·직전 금요일이다.
RETAIN_BUSINESS_DAYS = 3

# ─── 쌓기 모드 (2026-11-17 영준님 지시 — 보존 경계 폐지) ─────────────────────
#   "이제부터 합동은 날마다 넣고 빼는게 아닌 스택처럼 쌓을것임. 합동 날짜 리스트는 없애고
#    합동리스트만 남길것임. 매일 업로드는 동일하지만 3일이 지나도 내리지 않을거임. 이번년도 거의 끝물이라."
#   ★True 면 RETAIN_BUSINESS_DAYS 로 백업에 빼지 않는다. 지도 = 백업에 없는 것 전부.
#   ★백업으로 되돌아가는 길을 막는 축은 둘이다(둘 다 지킨다):
#     1) 백업 파일에 이미 있는 키(CONS_TGT_SEQNO)는 백업에 남는다 — 지도로 안 돌아온다.
#     2) 작업일이 STACK_FROM 보다 앞선 건은 백업에 없더라도 지도에 올리지 않는다.
#        inbox 에는 8/19 부터 raw 가 다 남아 있어, 백업에서 손으로 지운 건이나 백업에 없는 옛 건이
#        키만 보면 '새 건'으로 되살아난다. 그런 건은 종전처럼 백업으로 보낸다(건수를 찍는다).
#     cutoff 를 그냥 비우면 백업 전체가 지도로 돌아온다(--no-archive 설명의 실측 4,731건) — 그래서 고정 경계다.
#   ★STACK_FROM = 쌓기로 바꾼 시점 지도 파일의 최소 작업일(11/16 수집판: 11/12·11/13·11/16).
#   ★백업 파일은 새 키가 생길 때만 다시 쓴다 — 아니면 손대지 않는다(통계 분모가 읽는다).
#   되돌리려면 STACK_MODE = False (종전 3영업일 보존).
STACK_MODE = True
STACK_FROM = '20261112'

# ─── 영업일 판정 ────────────────────────────────────────────────────────────
# 토·일 + 공휴일은 영업일이 아니다. 보존 기간을 세는 데도, 주말 등재분을 직전 영업일로
#   귀속하는 데도 이 표를 쓴다.
# ★출처: 관공서의 공휴일에 관한 규정(대통령령) 기준 2026년 공휴일.
#   음력 명절(설·추석)과 부처님오신날은 해마다 양력 날짜가 바뀌고, 주말과 겹치면
#   대체공휴일이 붙는다(설·추석·어린이날·3.1절·광복절·개천절·한글날이 대상. 현충일은 제외).
#   ※해가 바뀌면 이 표를 **관보로 대조해 갱신**해야 한다. 틀리면 그날 물량이 하루 일찍 빠진다.
#   ※의심되면 보수적으로 두어라 — 공휴일을 빠뜨리면 보존이 짧아지고, 더 넣으면 길어진다.
HOLIDAYS = {
    '20260101',                          # 신정
    '20260216', '20260217', '20260218',  # 설 연휴(설날 2/17)
    '20260301', '20260302',              # 삼일절(일) + 대체공휴일
    '20260505',                          # 어린이날
    '20260524', '20260525',              # 부처님오신날(일) + 대체공휴일
    '20260603',                          # 제9회 전국동시지방선거
    '20260606',                          # 현충일(토, 대체공휴일 없음)
    '20260815', '20260817',              # 광복절(토) + 대체공휴일
    '20260924', '20260925', '20260926',  # 추석 연휴(추석 9/25)
    # ★2026-09-28(월)은 공휴일이 **아니다** — 표에 '추석 대체공휴일'로 잘못 들어 있던 것을
    #   2026-09-28 에 지웠다. 규정 제3조는 설·추석 연휴가 **일요일이나 다른 공휴일**과 겹칠
    #   때만 대체공휴일을 주고, **토요일 겹침은 설·추석의 사유가 아니다**(토요일 대체는
    #   어린이날·3.1절·광복절·개천절·한글날·부처님오신날 한정). 2026 추석 연휴는
    #   9/24(목)·9/25(금)·9/26(토)로 일요일·타 공휴일과 겹치지 않아 대체공휴일이 없다.
    #   실측이 뒷받침한다 — 9/28 에 6개 지사 187건이 업무시간(11~15시)에 등재됐다.
    #   틀린 채로 두면 그 187건이 직전 영업일 9/23 으로 귀속돼 날짜 트리에서 사라지고,
    #   최신작업일이 안 움직여 보존 경계도 멈춘다.
    '20261003', '20261005',              # 개천절(토) + 대체공휴일
    '20261009',                          # 한글날
    '20261225',                          # 성탄절
}


def _is_business_day(d):
    """d(date) 가 영업일인가 — 토·일·공휴일 제외."""
    return d.weekday() < 5 and d.strftime('%Y%m%d') not in HOLIDAYS


def prev_business_day(yyyymmdd):
    """그날이 영업일이 아니면 직전 영업일로 되돌린다(영업일이면 그대로)."""
    from datetime import datetime as _dt, timedelta as _td
    try:
        d = _dt.strptime(str(yyyymmdd), '%Y%m%d').date()
    except ValueError:
        return yyyymmdd
    for _ in range(30):          # 연휴가 아무리 길어도 30일이면 닿는다
        if _is_business_day(d):
            return d.strftime('%Y%m%d')
        d -= _td(days=1)
    return yyyymmdd


def business_days_back(yyyymmdd, n):
    """yyyymmdd(포함)에서 영업일 n개를 거꾸로 세어 n번째 영업일을 돌려준다.

    n=3, 화요일이면 -> 화·월·금 의 '금'. 이 값이 보존 하한(cutoff)이다.
    """
    from datetime import datetime as _dt, timedelta as _td
    d = _dt.strptime(str(yyyymmdd), '%Y%m%d').date()
    while not _is_business_day(d):        # 기준일 자체가 휴일이면 직전 영업일부터 센다
        d -= _td(days=1)
    for _ in range(n - 1):
        d -= _td(days=1)
        while not _is_business_day(d):
            d -= _td(days=1)
    return d.strftime('%Y%m%d')

# ─── 고압 제외 ──────────────────────────────────────────────────────────────
# 계약종별(CI007) 중 이름에 '고압' 이 붙는 코드. 고압은 우리 합동시공 대상이 아니다
#   (영준님 2026-09-01 "고압제외" · 이전엔 매 빌드마다 수동으로 지웠다).
#
# ★2026-09-10: 손으로 적은 목록을 **코드표에서 읽도록** 바꿨다(영준님 지시).
#   DIST_LV_HV_CLCD 가 전 건 '1'(저압)로 와서 못 쓰므로 이 목록이 고압을 거르는 유일한
#   방어선인데, 한전이 고압 종별을 새로 만들면 빌더가 모르고 통과시킨다. 알아채는 방법이
#   현장에서 고압을 보고 불가를 찍는 것뿐이었다.
# ★아래 18개는 이제 **폴백**이다. 지우지 마라 — data/ami.db 는 gitignore 라 다른 워크트리엔
#   없다. 표를 못 읽었을 때 필터가 비면 고압이 **전부 통과**한다. 빈 필터로는 진행하지 않는다.
#   (2026-09-09 대조에서 코드표와 이 18개가 정확히 일치했다 — 누락 0·초과 0)
HV_KEYWORD = '고압'
HV_CNTR_CLAS_FALLBACK = frozenset({
    '222', '223', '226', '228', '231', '232', '233', '236', '238',
    '322', '332', '431', '432', '526', '536', '726', '736', '746',
})
_HV_CODES = None          # 확정된 고압 코드 집합. None = 아직 안 정함


def hv_codes():
    """고압 계약종별 코드 집합. 코드표가 원천, 못 읽으면 폴백. **절대 비지 않는다.**"""
    global _HV_CODES
    if _HV_CODES is not None:
        return _HV_CODES

    names = cntr_clas_names()                       # {코드: 명칭}
    from_table = {c for c, nm in names.items() if HV_KEYWORD in nm}

    if not from_table:
        # 표가 없거나(다른 워크트리) 표에 '고압' 이 하나도 없다 — 둘 다 필터를 비울 수 없는 상황이다.
        print(f'  ★[고압] 코드표에서 고압 종별을 못 찾았다 — 폴백 {len(HV_CNTR_CLAS_FALLBACK)}개로 거른다. '
              '표가 필요하면 python3 scripts/fetch_awms_codes.py (DB 는 main 워크트리에 있다)', flush=True)
        _HV_CODES = set(HV_CNTR_CLAS_FALLBACK)
        return _HV_CODES

    added   = sorted(from_table - HV_CNTR_CLAS_FALLBACK)
    removed = sorted(HV_CNTR_CLAS_FALLBACK - from_table)
    if added or removed:
        # 멈추지 않는다 — 코드표가 정답이니 그걸 쓰고 알리기만 한다(영준님 지시).
        print(f'  ★[고압] 코드표가 폴백과 다르다 — 코드표 {len(from_table)}개를 쓴다.', flush=True)
        if added:
            print(f'     늘어남(폴백에 없던 고압): '
                  + ', '.join(f'{c} {names.get(c, "")}' for c in added), flush=True)
            print('     ※새 고압 종별이 생겼다는 뜻이다. 폴백 목록도 갱신해 두는 것이 좋다.', flush=True)
        if removed:
            print(f'     줄어듦(폴백에만 있던 코드): ' + ', '.join(removed), flush=True)
            print('     ※표에서 사라졌거나 명칭에서 \'고압\' 이 빠진 것이다. 사라진 코드가 원본에 '
                  '남아 있으면 이제 통과하니 확인하라.', flush=True)
    else:
        print(f'[고압] 코드표 {len(from_table)}개 = 폴백과 일치', flush=True)

    _HV_CODES = from_table
    return _HV_CODES


# ─── 계약종별 명칭 ──────────────────────────────────────────────────────────
# awms 는 계약종별을 코드로만 준다('610'). 지도 데이터에는 **'610 가로등(을)'** 처럼
#   코드+명칭을 함께 싣는다(영준님 지시 2026-09-09). 종로 원장(jongno-site-data.json)이
#   이미 그 형식이라 두 데이터를 나중에 합쳐 볼 수 있다.
# ★명칭 원천 = data/ami.db 의 awms_code(p_code='CI007'). **여기에 손으로 적지 마라** —
#   손으로 적으면 코드가 늘 때마다 또 추정하게 된다. 표는 scripts/fetch_awms_codes.py 로 받는다.
# ★DB 가 없거나 표가 비어도 빌드를 세우지 않는다 — DB 는 gitignore 라 다른 머신엔 없다.
#   그때는 코드만 싣고 경고만 남긴다.
CODE_DB = ROOT / 'data' / 'ami.db'
_CNTR_CLAS_NM = None          # 코드 -> 명칭. None = 아직 안 읽음
_UNKNOWN_CNTR = set()         # 표에 없던 코드 — 빌드 끝에 한 번 보고한다


def cntr_clas_names():
    """계약종별 코드표(CI007). 못 읽으면 빈 dict 를 돌려주고 경고한다."""
    global _CNTR_CLAS_NM
    if _CNTR_CLAS_NM is not None:
        return _CNTR_CLAS_NM
    _CNTR_CLAS_NM = {}
    if not CODE_DB.exists():
        print(f'[계약종별] {CODE_DB.name} 없음 — 코드만 싣는다. '
              '명칭이 필요하면 python3 scripts/fetch_awms_codes.py', flush=True)
        return _CNTR_CLAS_NM
    try:
        import sqlite3
        con = sqlite3.connect(f'file:{CODE_DB}?mode=ro', uri=True)
        rows = con.execute("SELECT c_code, c_code_nm FROM awms_code "
                           "WHERE p_code='CI007' AND c_code IS NOT NULL").fetchall()
        con.close()
        _CNTR_CLAS_NM = {str(c).strip(): str(n).strip() for c, n in rows if str(n or '').strip()}
        print(f'[계약종별] 코드표 {len(_CNTR_CLAS_NM)}종 로드 (awms_code CI007)', flush=True)
    except Exception as e:
        print(f'[계약종별] 코드표를 못 읽었다 — 코드만 싣는다: {e}', flush=True)
    if not _CNTR_CLAS_NM:
        print('[계약종별] 표가 비었다 — python3 scripts/fetch_awms_codes.py 로 받아라', flush=True)
    return _CNTR_CLAS_NM


def cntr_clas_label(code):
    """'610' -> '610 가로등(을)'. 표에 없으면 코드 그대로 두고 기억해 뒀다 보고한다."""
    c = str(code or '').strip()
    if not c:
        return ''
    nm = cntr_clas_names().get(c)
    if not nm:
        _UNKNOWN_CNTR.add(c)
        return c
    return f'{c} {nm}'


def cntr_clas_code(v):
    """'610 가로등(을)' -> '610'. 옛 형식(코드만)도 그대로 통과한다.

    ★고압 제외가 이 값으로 판정하므로 형식이 바뀌어도 코드를 뽑아낼 수 있어야 한다.
      안 그러면 명칭을 붙인 순간 고압이 걸러지지 않는다.
    """
    return str(v or '').strip().split(' ', 1)[0]


# ─── 조회 조건 감시 ─────────────────────────────────────────────────────────
# 우리가 뽑는 대상이 무엇인지 **정의하는** 값들이다(2026-09-09 응답 전수조사).
#   LAY_STS_CD=30(부설상태 교체) · LAY_METR_CL_CD=10(부설계기구분 실효계기).
#   지금은 전건 단일값이라 데이터에 싣지 않는다 — 다른 값이 섞이면 조회 조건이 바뀐 것이라
#   그때는 우리가 엉뚱한 목록을 받고 있는 것이다. 그래서 **싣지 말고 감시만** 한다.
#   GAETONG_YN 은 지금 전건 빈값인데 채워지기 시작하면 개통 정보가 붙는 신호다.
_QUERY_SHAPE = {'LAY_STS_CD': '30', 'LAY_METR_CL_CD': '10'}
_shape_warned = set()


def _watch_query_shape(fname, rows):
    for f, expected in _QUERY_SHAPE.items():
        vals = {str(r.get(f) or '').strip() for r in rows}
        odd = vals - {expected, ''}
        if odd and f not in _shape_warned:
            _shape_warned.add(f)
            print(f'  ★[조회조건] {fname}: {f} 에 {expected} 아닌 값 {sorted(odd)[:5]} — '
                  '뽑는 대상이 바뀌었는지 확인하라', flush=True)
    if 'GAETONG_YN' not in _shape_warned:
        g = {str(r.get('GAETONG_YN') or '').strip() for r in rows} - {''}
        if g:
            _shape_warned.add('GAETONG_YN')
            print(f'  ★[조회조건] {fname}: GAETONG_YN 이 채워지기 시작했다 {sorted(g)[:5]} — '
                  '개통 정보를 실을지 판단하라', flush=True)

# ─── 폐기: 미착수 보존 예외 ────────────────────────────────────────────────
# 예전엔 보존 기간이 지나도 아직 손대지 않은 개소는 지도에 남겼고(workStatus 를 읽어 판정),
#   그게 8월 초까지 되살아나는 것을 막으려고 마지노선 작업일(CARRY_MIN_DAY)을 두어
#   영준님이 물량을 접을 때마다 손으로 올렸다.
#   ★2026-09-07 폐기: "3일차 남기고 다 백업하고 없애는 거 알지?" — 착수 여부와 무관하게
#     보존기간을 넘긴 작업일은 예외 없이 백업으로 간다. 경계는 RETAIN_BUSINESS_DAYS 하나뿐이다.
#     손으로 올리는 마지노선도 없앴다(빠뜨리면 지도가 계속 불어난다).
#   ※빠진 것은 여전히 백업 파일에 남고 통계 분모에도 들어간다. workStatus 는 손대지 않는다.
#   ★2026-11-17 부터는 쌓기 모드(STACK_MODE)라 보존기간으로 빼지 않는다 — 위 STACK_MODE 주석.

# 종로 보강 원천 — 종로맵 대장. awms FMPMTR 응답에는 변대주·DCU 정보가 없지만
#   종로는 우리 데이터가 따로 있다(영준님 지시 2026-08-19).
JONGNO_SRC = ROOT / 'jongno-combined' / 'data' / 'jongno-site-data.json'

# 계기번호 3~4자리(0-base [2:4]) -> 계기타입. CLAUDE.md 데이터규칙.
#   ★엑셀/원본 값 믿지 말고 계기번호로 직접 파싱한다.
#   매핑에 없는 코드는 빈값(영준님 지시) — 아는 척하지 않는다.
METER_TYPE_MAP = {
    '17': 'E',
    '19': 'AE타입',
    '25': 'G타입', '26': 'G타입', '27': 'G타입',
    '45': 'G타입', '46': 'G타입', '47': 'G타입',
    '53': '보안계기', '55': '보안계기',
}

LV_HV = {'1': '저압', '2': '고압'}


# ─── 정규화 ────────────────────────────────────────────────────────────────

def norm_meter(v):
    """계기번호: 공백 제거 + 숫자면 zfill(11). 하이픈 금지."""
    s = str(v if v is not None else '').strip().replace('-', '')
    if not s:
        return ''
    return s.zfill(11) if s.isdigit() else s


def parse_meter_type(meter_no):
    if len(meter_no) < 4:
        return ''
    return METER_TYPE_MAP.get(meter_no[2:4], '')


def clean_addr(raw):
    """끝의 \\r\\n 과 중복 공백 정리."""
    a = str(raw if raw is not None else '').replace('\r', ' ').replace('\n', ' ')
    return re.sub(r'\s+', ' ', a).strip()


# 법정동 토큰. '창동'·'장위동'·'명륜3가'·'보문동6가'·'동소문동4가' 를 다 잡아야 한다.
#   ★geocode_cascade._dong_token_index 는 못 쓴다 — '동/읍/면' 을 요구해서 awms 표기인
#     '명륜3가'(=명륜동3가)를 놓치고 주소 전체를 검색어로 만든다(실측 종로 다수).
DONG_RE = re.compile(r'^[가-힣][가-힣0-9]*(?:동|가|읍|면)\d*$')
# 번지 토큰: '676-32' / '178번지' / '산2-13'
#   ★산번지의 '산' 은 **번지에 포함해서** 잡는다(2026-08-21 실측). 빼고 조회하면 '명륜3가 2-13'
#     이라는 **다른 필지**를 묻게 된다. 붙여 쓴 '산2-13' 을 번지로 못 읽으면 질의가 동까지만
#     내려가고, 카카오가 동 중심 좌표를 exact 로 돌려줘 마커가 엉뚱한 곳에 박힌다(3건 실증).
#     '방학동 산 69-31' 처럼 띄어 쓴 형태는 예전에도 통과했지만 그건 '산' 을 건너뛴 것이라
#     운이 좋았던 경우다 — 여기서 같이 정식으로 잡는다.
BEONJI_RE = re.compile(r'^((?:산\s*)?\d+(?:-\d+)?)(?:번지)?$')
# 도로명 토큰: '도봉로110바길' / '노해로62길' / '삼양로'
ROADNAME_RE = re.compile(r'(로|길)$')


def is_road_address(a):
    """'서울 성북구 장위로17길 16-7' 처럼 '로/길 + 번호' 가 든 값만 도로명으로 인정."""
    tp = str(a or '').split()
    return any(ROADNAME_RE.search(p) and i + 1 < len(tp) and BEONJI_RE.match(tp[i + 1])
               for i, p in enumerate(tp))


def _split_tokens(addr):
    """주소를 토큰으로 쪼갠다. **괄호 밖 콤마는 공백처럼 끊는다.**

    ★한전 원본에 공백 없이 콤마로 붙인 표기가 섞여 온다(실측 2026-09-07):
        '서울특별시 서대문구 냉천동 75,냉천길 1'
      그러면 '75,냉천길' 이 한 토큰이 돼 번지 75 를 못 읽고, 뒤의 '1'(도로명 번호)을
      번지로 잡는다. 실제로 냉천동 75 대신 **냉천동 1** 로 조회해 220m 떨어진 좌표가 박혔다.
    ★괄호 안 콤마는 건드리지 않는다 — '도로명(지번,동호수)' 의 구분자라 끊으면 그 형식이 깨진다.
    """
    a = str(addr or '')
    out = []
    depth = 0
    for ch in a:
        if ch == '(':
            depth += 1
        elif ch == ')':
            depth = max(0, depth - 1)
        out.append(' ' if (ch == ',' and depth == 0) else ch)
    return ''.join(out).split()


def _dong_beonji(tokens):
    """토큰열에서 (동, 번지)를 뽑는다. 못 찾으면 (동, None) 또는 (None, None).

    ★'산' 을 띄어 쓴 표기('방학동 산 69-31')도 번지에 붙여 읽는다 — _jibun_tail 과 **같은 규칙**
      이어야 한다. 한쪽만 고치면 질의는 '방학동 69-31'(산 빠짐)로 나가고 대조는 '산69-31' 로
      해서, 맞는 지번인데도 어긋난 것으로 판정해 비워 버린다(2026-08-21 실측 1건 회귀).
    """
    for i, p in enumerate(tokens):
        if ROADNAME_RE.search(p) or not DONG_RE.match(p):
            continue
        rest = tokens[i + 1:]
        for j, q in enumerate(rest):
            if q == '산' and j + 1 < len(rest):
                mm = BEONJI_RE.match(rest[j + 1])
                if mm:
                    return p, '산 ' + mm.group(1).replace(' ', '')
            mm = BEONJI_RE.match(q)
            if mm:
                return p, mm.group(1)
        return p, None
    return None, None


def _jibun_tail(addr):
    """지번 비교용 (법정동, 번지). 번지는 부번까지 그대로 — '109' 와 '109-3' 을 구별해야 한다.

    ★geocode_cascade._jibun_key 는 못 쓴다. 그쪽은 본번만 봐서 109 와 109-3 을 같다고 본다
      (좌표 판정에는 그게 맞지만, 지번주소 칸에 넣을 값의 검증에는 못 쓴다).
    """
    tokens = _split_tokens(addr)
    for i, p in enumerate(tokens):
        if ROADNAME_RE.search(p) or not DONG_RE.match(p):
            continue
        rest = tokens[i + 1:]
        for j, q in enumerate(rest):
            # ★'산' 을 띄어 쓴 표기를 붙여 읽는다. awms 는 '산2-13', 카카오는 '산 2-13' 으로
            #   같은 필지를 다르게 쓴다(2026-08-21 실측). 표기 차이로 대조가 어긋나면
            #   맞는 지번인데도 비워 버린다.
            if q == '산' and j + 1 < len(rest):
                m = BEONJI_RE.match(rest[j + 1])
                if m:
                    return (p, '산' + m.group(1).replace(' ', ''))
            m = BEONJI_RE.match(q)
            if m:
                return (p, m.group(1).replace(' ', ''))
        return (p, None)
    return (None, None)


def _looks_like_jibun(text):
    """'창동 676-32' 처럼 법정동 + 번지 꼴인가. 괄호 안이 지번인지 판별하는 데 쓴다."""
    dong, beonji = _dong_beonji(_split_tokens(text))
    return bool(dong and beonji)


def _tail_after_beonji(head):
    """괄호 앞 본문에서 '지번(또는 도로명 번호)' 뒤에 남는 문자열.

    '...보문동1가 274번지 202호' -> '202호'   (번지 뒤 잔여)
    '...창동 676-54 2층'         -> '2층'
    '...도봉로110바길 4'          -> ''       (도로명 번호가 끝)
    '...보문동1가 178번지'        -> ''       ('번지'는 번지 토큰에 붙어 있다)
    """
    tokens = str(head or '').split()
    anchor = -1
    for i, p in enumerate(tokens):
        # 도로명 + 번호
        if ROADNAME_RE.search(p) and i + 1 < len(tokens) and BEONJI_RE.match(tokens[i + 1]):
            anchor = max(anchor, i + 1)
        # 법정동 + 번지
        elif DONG_RE.match(p):
            for j in range(i + 1, len(tokens)):
                if BEONJI_RE.match(tokens[j]):
                    anchor = max(anchor, j)
                    break
    if anchor < 0:
        return ''
    return ' '.join(tokens[anchor + 1:]).strip()


def split_detail(addr):
    """주소 원문 -> 동호수. **지번·도로명은 여기서 만들지 않는다**(카카오 응답에서 받는다).

    괄호 안이 항상 지번이 아니다 — '(좌)' '(수석)' 처럼 지번이 아닌 메모가 섞여 있어서,
    규칙으로 쪼개 지번 칸에 넣으면 그대로 오염된다(영준님 지시 2026-08-19). 그래서 원문에서는
    카카오가 알 수 없는 **동호수만** 떼어 낸다.

    규칙 (원본 4형태를 모두 통과한다)
      괄호+콤마 있음  '...4(창동 676-32,1층좌)'          -> 첫 콤마 뒤 전부      '1층좌'
                      '...35-3(창동 657-117,1층1호 ,좌측대문)' -> '1층1호 ,좌측대문'
      괄호+콤마 없음  '...45(창동 657-55)'                -> 괄호 안이 지번이면 없음
                      '...119번지 (수석)'                 -> 지번이 아니면 그 내용  '수석'
      괄호 없음       '...창동 676-54 2층'                -> 번지 뒤 잔여          '2층'
                      '...보문동1가 178번지'              -> 없음
    괄호 앞 본문에 남는 것(예 '274번지 202호' 의 '202호')도 함께 붙인다.
    """
    a = str(addr or '')
    if not a.strip():
        return ''

    head = a.split('(')[0]
    m = re.search(r'\(([^)]*)\)?', a)
    inner = m.group(1) if m else ''

    if ',' in inner:
        paren_detail = inner.split(',', 1)[1].strip()
    elif inner.strip() and not _looks_like_jibun(inner):
        paren_detail = inner.strip()
    else:
        paren_detail = ''

    parts = [p for p in (_tail_after_beonji(head), paren_detail) if p]
    return ' '.join(parts).strip()


def split_addr(addr):
    """주소 원문 -> (도로명, 지번) **지오코딩 질의용** 쌍. 저장값이 아니다.

    ★2026-08-19: 저장되는 도로명주소·지번주소는 카카오 응답에서 받는다(영준님 지시).
      이 함수의 결과는 카카오에 무엇을 물어볼지 정하는 데만 쓴다.

    awms 주소는 두 형태로 온다.
      A) '서울특별시 도봉구 도봉로110바길 4(창동 676-32,1층좌)'
         괄호 앞 = 도로명, 괄호 안 첫 칸(쉼표 전) = 지번
      B) '서울특별시 성북구 장위동 230-135 3층'
         도로명 없음. 법정동 + 번지까지가 지번, 뒤는 층/호 상세

    ★괄호가 있다고 A형이 아니다 — '보문동6가 67번지 1층1호(방두개)' 처럼 괄호가 단순 메모인
      행이 있다. 괄호 안이 '동 번지' 꼴일 때만 지번으로 인정하고, 아니면 B형으로 되돌린다.
    """
    if not addr:
        return '', ''

    parts = addr.split()
    # 시도 + 시/군/구 접두 (전 행이 '서울특별시 OO구' 로 시작한다). 지번 질의에 붙여
    #   '창동 676-32' 가 전국구 검색이 되는 것을 막는다.
    pre_end = 0
    for i, p in enumerate(parts[:3]):
        if i > 0 and p.endswith(('시', '군', '구')):
            pre_end = i
    pre = ' '.join(parts[:pre_end + 1]) if pre_end else ''

    head = addr.split('(')[0].strip()

    # 도로명 — '...로/길' 다음이 숫자인 지점까지
    road = ''
    hp = _split_tokens(head)
    for i, p in enumerate(hp):
        if ROADNAME_RE.search(p) and i + 1 < len(hp) and BEONJI_RE.match(hp[i + 1]):
            # ★도로명 앞에 지번이 먼저 오는 표기가 있다(실측 '냉천동 75,냉천길 1').
            #   그때 앞부터 통째로 이으면 '…냉천동 75 냉천길 1' 이라는 없는 주소로 질의하게 된다.
            #   앞쪽에 '동 + 번지' 가 이미 나왔으면 **도로명 토큰부터** 잡고 시도·구 접두만 붙인다.
            head_dong, head_beonji = _dong_beonji(hp[:i])
            if head_dong and head_beonji:
                road = ' '.join(([pre] if pre else []) + hp[i:i + 2])
            else:
                road = ' '.join(hp[:i + 2])
            break

    # 지번 — 괄호 안(있으면) 우선, 그다음 괄호 앞 본문
    cands = []
    m = re.search(r'\(([^)]*)\)?$', addr) or re.search(r'\(([^)]*)\)', addr)
    if m:
        cands.append(m.group(1).split(',')[0].strip())
    cands.append(head)

    for c in cands:
        if not c:
            continue
        dong, beonji = _dong_beonji(_split_tokens(c))
        if not dong:
            continue
        if beonji is None:
            # 번지를 못 찾으면 동까지 (동 중심 폴백). 괄호 안이면 다음 후보를 먼저 본다.
            if c is cands[-1]:
                return road, f'{pre} {dong}'.strip()
            continue
        return road, f'{pre} {dong} {beonji}'.strip()

    return road, (head if not road else '')


# ─── 지오코딩 ──────────────────────────────────────────────────────────────

def load_geo_cache():
    if GEO_CACHE.exists():
        try:
            return json.loads(GEO_CACHE.read_text(encoding='utf-8'))
        except Exception:
            pass
    return {}


# 캐시 한 칸의 길이. [accuracy, address, lat, lng, method, road, jibun]
#   ★2026-08-19 에 road·jibun 두 칸이 늘었다(도로명/지번을 갈라 저장). 짧은 옛 항목은
#     버리지 않고 **재조회해서 덮어쓴다** — 지우면 그 주소를 다시 못 찾을 때 손실이 된다.
CACHE_LEN = 7


def geocode_all(pairs, cache):
    """[(jibun, road)] -> {키: [accuracy, address, lat, lng, method, road, jibun]}. 캐시 재사용."""
    def stale(k):
        v = cache.get(k)
        return not isinstance(v, list) or len(v) < CACHE_LEN

    todo = [p for p in pairs if stale(f'{p[0]} {p[1]}')]
    if not todo:
        return cache
    old = sum(1 for p in pairs if f'{p[0]} {p[1]}' in cache and stale(f'{p[0]} {p[1]}'))
    print(f'지오코딩 대상 {len(todo):,}건 '
          f'(캐시 재사용 {len(pairs) - len(todo):,}건 / 옛 스키마 재조회 {old:,}건)', flush=True)

    counter = {'done': 0, 'exact': 0, 'approx': 0, 'fail': 0}
    lock = threading.Lock()

    def work(p):
        hit = geo_resolve(jibun=p[0], road=p[1])
        return p, hit

    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        futures = [ex.submit(work, p) for p in todo]
        for fut in as_completed(futures):
            p, hit = fut.result()
            cache[f'{p[0]} {p[1]}'] = [hit.accuracy, hit.address, hit.lat, hit.lng,
                                       hit.method, hit.road, hit.jibun]
            with lock:
                counter['done'] += 1
                counter['exact' if hit.accuracy == 'exact'
                        else 'approx' if hit.accuracy == 'approximate' else 'fail'] += 1
                if counter['done'] % 25 == 0 or counter['done'] == len(todo):
                    print(f"  [{counter['done']}/{len(todo)}] exact={counter['exact']} "
                          f"approx={counter['approx']} fail={counter['fail']}", flush=True)
    return cache


# ─── 작업일 보정 ───────────────────────────────────────────────────────────
# awms WORK_DATE 는 **앱 작성 시각**이지 현장 시각이 아니다. 조들이 밤에 몰아 쓰면
#   다음날로 찍힌다(2026-08-21 종로 53건이 전부 22:16~22:43 이었다).
#   실제 작업일이 다른 것이 **확인된 배치만** 여기에 명시한다.
#   ★규칙이 아니라 목록이다. '밤 시간이면 전날'로 일반화하면 확인되지 않은 건까지 끌어다 옮긴다.
#   ※'작업일시' 원본은 손대지 않는다 — 왜 날짜가 다른지 나중에 추적할 수 있어야 한다.
WORK_DAY_OVERRIDES = [
    # 2026-08-21 수집분 서울본부직할(공사번호 끝 383 = 종로) 53건 -> 실제 작업일 8/20
    #   (영준님 확인). 같은 배치의 다른 지사 120건은 8/21 그대로다.
    {'batch': '20260821', '지사': '서울본부직할', '공사번호끝': '383', '작업일': '20260820'},
    # 광진성동 소급분 — 지난주에 한 작업인데 3일 규칙으로 지도에서 빠져 있던 것을 되살린다.
    #   영준님 지시 2026-08-26 "저번주꺼 25일로 반영. 작업날짜 디테일에 쓰고".
    #   ★지도용 '작업일' 만 반영일로 모으고 **실제 작업일시는 원본 그대로 둔다**.
    #     상세모달이 '작업일시' 를 먼저 그리므로(js/detail.js) 현장에서는 실제 날짜가 보인다.
    #     날짜 트리는 지도를 읽는 단위라 하루로 묶어야 갈래가 안 늘어난다.
    #   같은 배치의 정규 수집분 광진성동은 공사번호 끝이 달라 여기 안 걸린다.
    {'batch': '20260825', '지사': '광진성동지사', '공사번호끝': '016', '작업일': '20260825'},
    # 주말 등재분 -> 직전 금요일. 영준님 지시 2026-09-06 "주말에 올라온 건들을 저번주 금요일 일수로".
    #   9/5(토) 서울본부직할 3건(공사번호 끝 181, 중구 회현동1가·예장동)이 실제로는 금요일 작업분이다.
    #   9/6(일) 은 유령 건 하나뿐이라 옮길 것이 없다(좌표·주소가 통째로 빈 CONS_TGT_SEQNO 2494072).
    #   ★날짜 트리를 하루로 모으는 것이고 '작업일시' 원본은 그대로 둔다 — 상세모달에는 실제 날짜가 보인다.
    {'batch': '20260905', '지사': '서울본부직할', '공사번호끝': '181', '작업일': '20260904'},
    # 11/10 아침 07:33 등재 서울본부직할 중구 남산동2가 1건 -> 11/09 작업분(영준님 2026-11-10
    #   "어제 날짜로 업데이트해"). ★그 한 건만 — SEQNO 로 못 박는다. 11/10 저녁 정규 수집에 같은 공사번호
    #     직할 60여 건이 더 들어와 공사번호로 걸면 오늘 작업분이 통째로 11/09 로 끌려갔다(2026-11-10 저녁).
    {'batch': '20261110', '지사': '서울본부직할', '공사번호끝': '397820263200', 'seqno': '10153293', '작업일': '20261109'},
]


def override_work_day(batch_day, jisa, cons_no, work_day, seqno=None):
    """명시 목록에 걸리면 그 날짜로. 반환 (작업일, 목록에걸렸나).
    항목에 'seqno' 가 있으면 그 CONS_TGT_SEQNO 한 건만 건다."""
    for o in WORK_DAY_OVERRIDES:
        if (str(batch_day) == o['batch'] and jisa == o['지사']
                and str(cons_no or '').endswith(o['공사번호끝'])
                and ('seqno' not in o or str(seqno or '') == o['seqno'])):
            return o['작업일'], True
    return work_day, False


def resolve_work_day(batch_day, jisa, cons_no, work_day, seqno=None):
    """지도용 작업일 확정 — 명시 목록이 먼저, 없으면 주말·공휴일 귀속 규칙.

    ★주말·공휴일 등재분은 직전 영업일로 귀속한다(영준님 지시 2026-09-09).
      일요일 저녁 8시대에 현장작업 16건이 있을 수 없다 — 몰아 쓴 것이다.
      종전엔 확인된 배치만 WORK_DAY_OVERRIDES 에 하나씩 적었는데, 주말마다 손으로
      추가해야 해서 빠뜨리면 그 물량이 날짜 트리에 따로 떨어졌다. 일반 규칙으로 바꾼다.
    ★기존 명시 목록은 그대로 두고 **우선 적용**한다 — 평일끼리 옮기는 건(8/21 종로 -> 8/20,
      광진성동 소급분)은 이 일반 규칙으로 대체되지 않는다.
    ※'작업일시' 원본은 손대지 않는다 — 상세모달에는 실제 등재 시각이 그대로 보인다.
    """
    day, matched = override_work_day(batch_day, jisa, cons_no, work_day, seqno)
    if matched:
        return day
    return prev_business_day(day)


# ─── 변환 ──────────────────────────────────────────────────────────────────

def to_record(r, batch_day):
    """awms 원본 행 -> 아미맵 레코드. 좌표는 뒤에서 채운다."""
    dept = (r.get('__deptNm') or '').strip()
    # 서울본부직할은 그 자체가 정식 명칭이라 '지사'를 붙이지 않는다(js/map.js JISA_TO_GU).
    jisa = dept if (not dept or dept.endswith('직할') or dept.endswith('지사')) else dept + '지사'

    addr = clean_addr(r.get('WRK_PLCE_ADDR_CTT'))

    meter = norm_meter(r.get('WHM_NO10'))        # 부설계기 = 교체 후 현재 계기
    meter_prev = norm_meter(r.get('WHM_NO'))     # 철거계기

    wd = (r.get('WORK_DATE') or '').strip()
    # WORK_DATE 가 빈 행이 있다(2026-08-19분 1건). 날짜 트리에 빈 노드가 생기지 않게
    #   배치 일자로 떨어뜨린다. 원본 문자열(작업일시)은 빈 채로 남겨 구분 가능하게 둔다.
    work_day = wd[:10].replace('-', '') if len(wd) >= 10 else str(batch_day)
    # 명시 목록 우선 -> 없으면 주말·공휴일은 직전 영업일로 귀속. 작업일시는 원본 그대로 둔다.
    work_day = resolve_work_day(batch_day, jisa, r.get('CONS_NO'), work_day, r.get('CONS_TGT_SEQNO'))

    pwr = r.get('CNTR_PWR')
    return {
        '지사': jisa,
        # ★'주소' 는 awms 원문 그대로 보존한다. 파싱을 나중에 고치려면 원문이 있어야 한다.
        '주소': addr,
        # 도로명주소·지번주소는 뒤에서 **카카오 응답**으로 채운다(원문 파싱 금지).
        '도로명주소': '',
        '지번주소': '',
        # 동호수만 원문에서 뗀다 — 카카오는 층·호를 모른다.
        '동호수': split_detail(addr),
        '계기번호': meter,
        '계기타입': parse_meter_type(meter),
        '계기번호_전': meter_prev,
        '고객번호': str(r.get('CNTR_NO') or '').strip(),
        # ─ 원본에 없는 값. 유추 금지(2026-08-12 DCUID 유사매칭 864건 오염 전례) ─
        '통신방식': '',
        '공동주택명': '',
        '상호': '',
        '검기만료년월': '',
        '계기타입_전': '',
        '인입주': '',
        '변대주': '',
        'DCUID': '',
        # 전산화번호 — 종로분만 enrich_jongno 가 채운다(표시엔 안 쓰이고 대조·복구용).
        '변대주전산화': '',
        '인입주전산화': '',
        '모뎀MAC': '',
        'dcu_철거예정': '',
        'DCU장애여부': '',
        # ─ 좌표(뒤에서 채움) ─
        'lat': None,
        'lng': None,
        '좌표정확도': '',
        # ─ 합동시공 전용 ─
        '교체사유': '합동시공',
        '작업일': work_day,
        '작업일시': wd,
        '업체': (r.get('BUPE_NM') or '').strip(),
        '공사번호': str(r.get('CONS_NO') or '').strip(),
        '저압고압': LV_HV.get(str(r.get('DIST_LV_HV_CLCD') or '').strip(), ''),
        '계약종별': cntr_clas_label(r.get('CNTR_CLAS_CD')),   # '610 가로등(을)' 형식
        '계약전력': '' if pwr in (None, '') else str(pwr),
        '작업자': (r.get('USER_NM') or '').strip(),
        'CONS_TGT_SEQNO': r.get('CONS_TGT_SEQNO'),
    }


# ─── 종로 보강 ─────────────────────────────────────────────────────────────

# 좌표를 종로맵 값으로 바꿀 때, 이 거리 이상 벌어지면 **바꾸지 않고 보고한다**.
#   둘 다 exact 인데 수백 m 떨어져 있으면 어느 쪽이 맞는지 자동으로는 알 수 없다.
#   그때는 손대지 않는 쪽이 안전하다 — 틀린 좌표로 덮으면 작업자가 엉뚱한 데로 간다.
#   ※실측 2026-08-24: 종로 131건 중 128건이 10m 이내였고, 벌어진 3건은 전부
#     '명륜3가 산2-13' 이었다. 종로맵 쪽 주소에 '산' 이 빠져('2-13') 다른 필지로 잡힌 것이라
#     우리 좌표가 맞았다(역지오코딩 대조: 우리 좌표 -> '명륜3가 산 2-13', 종로맵 좌표 -> '명륜3가 2-13').
COORD_SWAP_MAX_M = 50

# 기준 거리를 넘어도 종로맵 좌표로 바꾸는 행 — **사람이 보고 정한 것만** 여기 적는다(키 = CONS_TGT_SEQNO).
#   자동으로는 어느 쪽이 맞는지 못 가르니 기준은 그대로 두고, 확인이 끝난 행만 한 줄씩 넣는다.
#   여기 있으면 빌드마다 종로맵 좌표로 들어간다(다음 빌드에도 유지). 주소·상태키는 안 바뀐다.
COORD_SWAP_FORCE = {
    # 2026-12-22 영준님 승인 — awms 원본 주소가 '종로3가 번지 2층' 으로 번지가 비어 와 우리 좌표는 동 대표점이었다.
    #   종로맵 대장은 같은 고객번호 + 철거계기 한 행으로 건물 좌표를 갖고 있다.
    '10700721': '2026-12-22 원본 주소에 번지 없음 — 종로맵 대장 좌표로',
}


def _dist_m(lat1, lng1, lat2, lng2):
    """두 좌표 사이 거리(m). 하버사인."""
    import math
    R = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))


def norm_id(v):
    """고객번호·계기번호 대조용 정규화 — 앞의 0 만 떼고 그대로 비교한다.
    합동(awms)은 10자리 zero-pad '0116163882', 종로맵은 9자리 '141611851' 로 온다."""
    return str(v if v is not None else '').strip().lstrip('0')


def _load_jongno_index():
    """종로맵 대장 -> {(고객번호, 계기번호): [행, ...]}. 키는 정규화된 값."""
    if not JONGNO_SRC.exists():
        print(f'경고: 종로 원천 없음 — {JONGNO_SRC} (보강 건너뜀)', file=sys.stderr)
        return {}
    rows = json.loads(JONGNO_SRC.read_text(encoding='utf-8'))
    idx = {}
    for r in rows:
        idx.setdefault((norm_id(r.get('고객번호')), norm_id(r.get('계기번호'))), []).append(r)
    return idx


def enrich_jongno(recs):
    """종로(서울본부직할 + 공사번호 끝 383)분에 변대주·인입주·DCUID·통신방식을 채운다.

    ★두 키(고객번호 + 철거계기번호)가 **모두** 같은 한 행에 맞을 때만 채운다.
      한쪽만 맞으면 채우지 않는다. 실측 2026-08-19분 78건은 전부 두 키가 맞아 손실이 없고,
      앞으로 누적될 때의 오매칭을 막는 방어선이다.
    ★정확일치만. 유사매칭·이름매칭 금지 — 2026-08-12 에 변대주 한글명 유사매칭으로 864건을
      오염시킨 전례가 있다(창신지 26 에 창신지 27 의 DCUID). 전주명은 연번이어도
      전산화번호는 연번이 아니다.
    ★매칭 실패하거나 원천에도 값이 없으면 **빈값을 유지한다**. 틀린 값보다 빈칸이 낫다.
    ★종로 외 지사(노원도봉·강북성북·광진성동)는 원본에 이 정보가 아예 없다. 손대지 않는다.

    ※필드 의미 주의 (2026-08-19 실측) — 두 데이터셋의 '변대주' 는 담는 값이 서로 다르다.
        아미맵(site-data): 변대주='연촌간 39L5'(전주명) · DCUID='9726G1525M'(전산화번호+2)
                           인입주='금문간 22L1L1'(전주명)
        종로맵          : 변대주='9926G874'(전산화번호) · 변대주라벨='안국로 R7-1'(전주명)
                           인입주전산화='9926G881'(전산화번호) · 인입주번호='안국로 R7-1'(전주명)
      그래서 이름이 같은 칸끼리 옮기면 전주명 자리에 전산화번호가 들어가 화면이 깨진다
      (js/detail.js 는 변대주를 전주명으로, DCUID 를 전산화번호로 그린다).
      **의미 기준으로 옮긴다** — 변대주<-변대주라벨, 인입주<-인입주번호.
      전산화번호도 버리지 않고 변대주전산화·인입주전산화 로 함께 싣는다(표시엔 안 쓰인다).
    """
    idx = _load_jongno_index()
    if not idx:
        return {'대상': 0, '채움': 0}

    stat = {'대상': 0, '채움': 0, '원천빈값': 0, '미매칭': 0, '규칙위반': 0, '모호': 0,
            '좌표교체': 0, '좌표보류': 0, '좌표없음': 0, '좌표지정': 0}
    problems = []

    for e in recs:
        # ★대상 = 서울본부직할 + 대장 두 키 정확일치. 공사번호 383 조건은 2026-10-29 PM 승인으로 뺐다 —
        #   다른 공사번호(397820263577) 조가 종로구 창신동을 해 대장과 두 키가 다 맞는데도 빈칸으로 남았다.
        #   383 행은 예전처럼 매칭 실패를 '미매칭' 으로 세고, 그 밖의 행은 맞을 때만 대상으로 센다(중구 등은 대장에 없다).
        if e.get('지사') != '서울본부직할':
            continue
        is383 = str(e.get('공사번호') or '').endswith('383')
        hit = idx.get((norm_id(e.get('고객번호')), norm_id(e.get('계기번호_전'))))
        if not hit and not is383:
            continue
        stat['대상'] += 1
        if not is383:
            stat['대상_383외'] = stat.get('대상_383외', 0) + 1
        if not hit:
            stat['미매칭'] += 1
            continue

        # 같은 키에 원천 행이 여럿이고 값이 갈리면 무엇이 맞는지 알 수 없다 — 채우지 않는다.
        if len(hit) > 1:
            vals = {(str(x.get('변대주라벨') or ''), str(x.get('DCUID') or ''),
                     str(x.get('통신방식') or ''), str(x.get('인입주번호') or '')) for x in hit}
            if len(vals) > 1:
                stat['모호'] += 1
                problems.append(f"모호(원천 {len(hit)}행, 값 불일치): 고객 {e.get('고객번호')}")
                continue
        src = hit[0]

        # ★DCUID = 변대주 전산화번호 + 뒤 2자리. 어긋나면 둘 중 하나가 틀린 것이라 채우지 않는다.
        dcuid = str(src.get('DCUID') or '').strip()
        pole_no = str(src.get('변대주') or '').strip()
        if dcuid and pole_no and not (dcuid.startswith(pole_no) and len(dcuid) == len(pole_no) + 2):
            stat['규칙위반'] += 1
            problems.append(f"DCUID 규칙 위반: 고객 {e.get('고객번호')} 변대주 {pole_no} / DCUID {dcuid}")
            continue

        # ─ 좌표를 종로맵 값으로 교체 (영준님 지시 2026-08-24) ─
        #   종로 개소는 종로맵에 이미 좌표가 있다. 우리가 주소 문자열로 다시 뽑으면 파싱·응답
        #   편차가 생기니(산번지 건이 그 예다) 매칭된 값을 그대로 쓴다.
        #   ★매칭 실패하거나 원천에 좌표가 없으면 기존 좌표를 **유지**한다. 비우지 않는다.
        #   ★멀리 떨어진 건은 바꾸지 않고 보고한다 — 어느 쪽이 맞는지 자동으로는 못 가른다.
        slat, slng = src.get('lat'), src.get('lng')
        if slat is not None and slng is not None:
            if e.get('lat') is None or e.get('lng') is None:
                e['lat'], e['lng'] = slat, slng
                e['좌표정확도'] = src.get('좌표정확도') or e.get('좌표정확도') or ''
                stat['좌표교체'] += 1
            else:
                d = _dist_m(e['lat'], e['lng'], slat, slng)
                forced = str(e.get('CONS_TGT_SEQNO') or '') in COORD_SWAP_FORCE
                if d <= COORD_SWAP_MAX_M or forced:
                    if d > COORD_SWAP_MAX_M:
                        stat['좌표지정'] += 1
                        print(f"  [좌표 지정] CONS_TGT_SEQNO {e.get('CONS_TGT_SEQNO')} — {d:.0f}m 떨어졌지만 "
                              f"종로맵 좌표로 ({COORD_SWAP_FORCE[str(e.get('CONS_TGT_SEQNO'))]})", flush=True)
                    e['lat'], e['lng'] = slat, slng
                    e['좌표정확도'] = src.get('좌표정확도') or e.get('좌표정확도') or ''
                    stat['좌표교체'] += 1
                else:
                    stat['좌표보류'] += 1
                    problems.append(
                        f"좌표 {d:.0f}m 차이라 교체 보류(기존 유지): {e.get('주소')} "
                        f"| 우리 {e['lat']:.6f},{e['lng']:.6f} <-> 종로맵 {slat:.6f},{slng:.6f}")
        else:
            stat['좌표없음'] += 1

        # 원천에 있는 값만 덮어쓴다. 빈값으로 기존 값을 지우지 않는다.
        moved = {
            '변대주': src.get('변대주라벨'),
            '인입주': src.get('인입주번호'),
            'DCUID': dcuid,
            '통신방식': src.get('통신방식'),
            '변대주전산화': pole_no,
            '인입주전산화': src.get('인입주전산화'),
        }
        got = False
        for k, v in moved.items():
            v = str(v if v is not None else '').strip()
            if v:
                e[k] = v
                got = True
        if got:
            stat['채움'] += 1
        else:
            stat['원천빈값'] += 1

    if problems:
        print('  ★보강 보류 건:', flush=True)
        for p in problems[:20]:
            print('   -', p, flush=True)
    return stat


# ─── 빈 주소 보충 ──────────────────────────────────────────────────────────
# awms 가 주소를 비워 올리는 건(노원도봉 반복, 2026-10-19 엔 4개 지사 주소 일괄 삭제)은 지도에 마커가 안 뜬다.
#   같은 건을 awms 계기팀 고객조회(mobMtr5000/selectCustomerInfo, 철거계기로 조회)로 받은 주소가
#   addr_fill_custinfo.json 에 있다 — 키 CONS_TGT_SEQNO, custMatch=true(고객번호 일치)인 것만 쓴다.
#   ★원본 raw 는 건드리지 않는다. 채우는 건 빌드 단계뿐이고, 채운 행엔 '주소출처' 를 남긴다(상세모달엔 안 띄운다).
#   ★원본 raw 가 inbox 에 없는 옛 건(백업에만 있는 것)도 여기서 꺼내 같이 채운다 — 그래야 좌표가 다시 잡힌다.
ADDR_FILL = INBOX / 'addr_fill_custinfo.json'
ADDR_FILL_SOURCE = '한전 고객조회'


def load_addr_fill():
    if not ADDR_FILL.exists():
        return {}
    out = {}
    for k, v in json.loads(ADDR_FILL.read_text(encoding='utf-8')).items():
        a = clean_addr((v or {}).get('addr'))
        if a and (v or {}).get('custMatch') is True:
            out[str(k)] = a
    return out


def fill_empty_addresses(recs):
    fill = load_addr_fill()
    if not fill:
        return
    seen = {str(e.get('CONS_TGT_SEQNO')) for e in recs}
    # 원본 raw 가 없어 recs 에 안 들어온 옛 건 — 기존 산출물에서 꺼내 recs 뒤에 붙인다(병합 때 recs 가 이긴다)
    for src in (ARCHIVE, OUT):
        if not src.exists():
            continue
        for e in json.loads(src.read_text(encoding='utf-8')):
            k = str(e.get('CONS_TGT_SEQNO'))
            if k in fill and k not in seen and not str(e.get('주소') or '').strip():
                recs.append(dict(e))
                seen.add(k)
    n = 0
    for e in recs:
        k = str(e.get('CONS_TGT_SEQNO'))
        if k in fill and not str(e.get('주소') or '').strip():
            e['주소'] = fill[k]
            e['동호수'] = split_detail(fill[k])
            e['주소출처'] = ADDR_FILL_SOURCE
            n += 1
    print(f'[주소보충] 원본 빈 주소 {n}건을 {ADDR_FILL_SOURCE} 주소로 채움 (보충 파일 {len(fill)}건)', flush=True)


def _rec_key(e):
    """병합·백업 판정 공용 키 — CONS_TGT_SEQNO, 없으면 계기번호|작업일."""
    k = e.get('CONS_TGT_SEQNO')
    return str(k) if k is not None else f"{e.get('계기번호')}|{e.get('작업일')}"


def main():
    args = sys.argv[1:]
    no_archive = '--no-archive' in args
    args = [a for a in args if not a.startswith('--')]
    if args:
        raws = [Path(a) for a in args]
    else:
        raws = sorted(INBOX.glob('hapdong_raw_*.json'))
    if not raws:
        print('원본 없음 — data/inbox_hapdong/hapdong_raw_*.json', file=sys.stderr)
        sys.exit(1)

    # 1) 원본 -> 레코드
    recs = []
    for p in raws:
        blob = json.loads(p.read_text(encoding='utf-8'))
        day = blob.get('day') or re.search(r'(\d{8})', p.name).group(1)
        rows = blob.get('rows') or []
        print(f'{p.name}: {len(rows)}건 (day={day})', flush=True)
        # ★고압 제외 — 우리 합동시공 대상이 아니다(영준님 2026-09-01).
        #   전엔 빌드할 때마다 되살아나 수동으로 지웠다.
        _HV = hv_codes()
        _hv = [r for r in rows if str(r.get('CNTR_CLAS_CD') or '').strip() in _HV]
        if _hv:
            print(f'  {p.name}: 고압 {len(_hv)}건 제외')
        rows = [r for r in rows if str(r.get('CNTR_CLAS_CD') or '').strip() not in _HV]
        # ★마스킹 방어(2026-12-17 awms 패치) — '*' 칸은 다른 날 원본(같은 CONS_TGT_SEQNO)으로 메우고, 못 메우면 올리지 않고 센다.
        rows, _mk, _mf = unmask_rows(rows, _mask_idx())
        if _mf or _mk:
            print(f'  ★[마스킹] {p.name}: 메운 칸 {_mf} · 못 메워 안 올림 {len(_mk)}건 {[r.get("CONS_TGT_SEQNO") for r in _mk][:10]}')
            MASKED_DROPPED.extend(_mk)
        _watch_query_shape(p.name, rows)
        recs += [to_record(r, day) for r in rows]

    # 1-b) 빈 주소 보충 — awms 원본 WRK_PLCE_ADDR_CTT 가 빈 건을 한전 고객조회 주소로 채운다(2026-10-19).
    fill_empty_addresses(recs)

    # 2) 지오코딩 — 같은 (지번, 도로명) 은 한 번만
    cache = load_geo_cache()
    pairs = set()
    for e in recs:
        road, jibun = split_addr(e['주소'])
        if road or jibun:
            pairs.add((jibun, road))
    cache = geocode_all(sorted(pairs), cache)
    GEO_CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding='utf-8')

    stat = {'exact': 0, 'approximate': 0, 'fail': 0, 'no_addr': 0, '지번불일치': 0}
    for e in recs:
        road, jibun = split_addr(e['주소'])
        if not (road or jibun):
            e['좌표정확도'] = 'fail'
            stat['no_addr'] += 1
            continue
        acc, got_addr, lat, lng, _method, got_road, got_jibun = cache[f'{jibun} {road}']
        e['lat'] = lat
        e['lng'] = lng
        e['좌표정확도'] = acc if acc else 'fail'
        # ★도로명주소·지번주소는 카카오가 준 값 그대로 넣는다(영준님 지시 2026-08-19).
        #   원문 파싱으로 만들지 않는다 — 괄호 안이 지번이 아닌 행('(좌)' '(수석)')이 있어
        #   규칙으로 쪼개면 그 메모가 지번 칸에 들어간다.
        #   ★exact 일 때만 채운다. approximate 는 이웃 지번이나 동 중심이라 **그 주소가 아니다**.
        #     틀린 주소를 보여주느니 빈칸이 낫다(원문은 '주소' 에 그대로 남아 있다).
        #   ★도로명이 없는 옛 지번은 got_road 가 빈값으로 온다 — 그대로 빈값이 정상이다.
        #   ★응답 지번이 **물어본 지번과 같을 때만** 넣는다. 좌표 판정(exact)은 본번만 맞으면
        #     통과라, '보문동1가 109번지' 를 물었는데 109-3 이 돌아와도 exact 다(실측 1건).
        #     좌표로는 충분해도 지번주소 칸에 넣으면 남의 지번을 보여주게 된다.
        if acc == 'exact':
            if got_road and is_road_address(got_road):
                e['도로명주소'] = got_road
            #   ★번지 없이 동까지만 온 응답은 넣지 않는다. 그건 지번이 아니라 동 중심
            #     폴백이다(질의가 동까지만 내려간 경우 카카오가 그대로 exact 로 돌려준다).
            got_tail = _jibun_tail(got_jibun)
            if got_jibun and got_tail[1] and got_tail == _jibun_tail(jibun):
                e['지번주소'] = got_jibun
            elif got_jibun:
                stat['지번불일치'] += 1
        stat[acc if acc in stat else 'fail'] += 1

    # 2-b) 같은 지번은 좌표를 하나로 모은다 (영준님 2026-09-04 "합쳐")
    #   한전이 같은 건물을 두 양식으로 올린다. 먼저 올린 묶음은 도로명 형식,
    #   뒤늦게 추가한 묶음은 지번+건물명 형식이다(순번대도 갈린다).
    #     신촌로9길 57(창천동 70-36,101호)   <- 도로명 형식
    #     창천동 70-36 필하우스403호          <- 지번 형식
    #   두 양식은 카카오에 다른 문자열로 나가 좌표가 소수점 6자리에서 미세하게 갈리고,
    #   지도(카테고리+좌표로 마커 병합)에서 **0.7m 떨어진 마커 두 개**로 뜬다. 같은 건물인데
    #   핀이 포개져 보인다(실측 2026-09-04: 창천동 70-36 · 창천동 68-15 LP타운).
    #   ★주소 문자열은 건드리지 않는다 — workStatus 키가 주소라서 바꾸면 완료 기록이 끊긴다.
    #     좌표만 대표값으로 통일한다. 마커는 합쳐지고 상태 기록은 그대로 남는다.
    #   ★exact 끼리만 모은다. approximate 는 이웃 지번이나 동 중심이라 같은 건물이라는 근거가 없다.
    #   ★대표값은 그 지번에서 가장 많이 나온 좌표(동률이면 사전순 첫 값) — 무엇이 뽑히든
    #     재실행에서 같은 값이 나와야 한다(빌드마다 좌표가 흔들리면 안 된다).
    _by_jibun = {}
    for e in recs:
        if e.get('좌표정확도') != 'exact' or e.get('lat') is None:
            continue
        dong, beonji = _jibun_tail(e.get('지번주소') or e.get('주소'))
        if not (dong and beonji):
            continue
        _by_jibun.setdefault((e.get('지사', ''), dong, beonji), []).append(e)
    _merged_markers = 0
    for key, group in _by_jibun.items():
        pts = {}
        for e in group:
            pts[(round(e['lat'], 6), round(e['lng'], 6))] = \
                pts.get((round(e['lat'], 6), round(e['lng'], 6)), 0) + 1
        if len(pts) < 2:
            continue
        _mx = max(pts.values())
        top = sorted([p for p in pts if pts[p] == _mx])[0]   # 최다 → 동률이면 사전순(재현성)
        for e in group:
            e['lat'], e['lng'] = top
        _merged_markers += 1
        print(f'  [좌표통일] {key[1]} {key[2]} — 마커 {len(pts)}개 -> 1개 ({len(group)}행) {top}')
    if _merged_markers:
        print(f'[좌표통일] 같은 지번인데 좌표가 갈린 곳 {_merged_markers}곳 병합')

    # 3) 기존 파일과 병합 — 유니크 키 = CONS_TGT_SEQNO
    #    ★백업본도 함께 읽는다. 지도에서 뺀 건이라도 원본 raw 가 없어지면 되살릴 길이 없다.
    #      여기서 같이 들고 있어야 보존 기간을 늘렸을 때 그대로 돌아온다.
    existing = []
    _live_before = json.loads(OUT.read_text(encoding='utf-8')) if OUT.exists() else []
    _archive_before = json.loads(ARCHIVE.read_text(encoding='utf-8')) if ARCHIVE.exists() else []
    _archive_keys = {_rec_key(e) for e in _archive_before}
    for _src in (ARCHIVE, OUT):
        if _src.exists():
            existing += json.loads(_src.read_text(encoding='utf-8'))
    _done_keys = set()
    for _f in sorted(ROOT.glob(DONE_ARCHIVE_GLOB)):
        _done_keys |= {_rec_key(e) for e in json.loads(_f.read_text(encoding='utf-8'))}
    _done_hit = collections.Counter()
    by_key = {}
    order = []
    for e in existing + recs:
        if _rec_key(e) in _done_keys:          # 완료 아카이브에 간 것 — 지도·백업 어디에도 다시 안 올림
            _done_hit[_rec_key(e)] += 1
            continue
        k = _rec_key(e)
        if k not in by_key:
            order.append(k)
        else:
            # ★WORK_DATE 가 빈 행은 작업일을 배치 일자로 떨어뜨린다(to_record). 그런 건이
            #   다음 날 목록에 또 잡히면 날짜가 매일 그날로 끌려다닌다(실측: CONS_TGT_SEQNO
            #   2494072 가 8/19 -> 8/20 으로 이동). 원본에 작업일시가 없으면 **처음 본 날짜를
            #   유지한다** — 배치 일자는 추정이고, 먼저 본 쪽이 실제에 가깝다.
            prev_day = by_key[k].get('작업일')
            if prev_day and not str(e.get('작업일시') or '').strip():
                e['작업일'] = prev_day
        by_key[k] = e
    merged = [by_key[k] for k in order]
    print(f'[완료 아카이브] 키 {len(_done_keys):,}개 · 원본/기존에서 다시 만나 건너뛴 키 {len(_done_hit):,}개'
          ' (지도·백업에 안 올림)')
    # 작업일 내림차순(최신 먼저) + 지사/주소로 안정 정렬
    merged.sort(key=lambda e: (e.get('작업일') or '', ), reverse=True)

    # 4) 종로 보강 — ★병합 뒤 전체에 적용한다. 그날치에만 걸면 다음 실행에서 옛 건이
    #    다시 빈값이 되고, 원천이 갱신돼도 반영되지 않는다.
    print()
    ez = enrich_jongno(merged)
    print(f"종로 보강: 대상 {ez['대상']} / 채움 {ez['채움']} / 원천빈값 {ez.get('원천빈값', 0)}"
          f" / 미매칭 {ez.get('미매칭', 0)} / 규칙위반 {ez.get('규칙위반', 0)} / 모호 {ez.get('모호', 0)}"
          f" (공사번호 383 외 대장일치 {ez.get('대상_383외', 0)})")
    print(f"종로 좌표: 종로맵 값으로 교체 {ez.get('좌표교체', 0)}"
          f" / 멀어서 기존 유지 {ez.get('좌표보류', 0)} (기준 {COORD_SWAP_MAX_M}m)"
          f" / 지정 목록으로 교체 {ez.get('좌표지정', 0)} (목록 {len(COORD_SWAP_FORCE)}행)"
          f" / 원천에 좌표 없음 {ez.get('좌표없음', 0)}")

    # 5) 보존 기간 — 오래된 작업일은 지도 데이터에서 빼고 백업으로 옮긴다.
    #    기준일 = **데이터의 최신 작업일**. 오늘 날짜가 아니다 — 수집을 안 한 날에도
    #    시간만 지나면 지도에서 사라지는 것을 막는다(영준님 정정 2026-08-24).
    days = sorted({str(e.get('작업일') or '') for e in merged if str(e.get('작업일') or '').isdigit()})
    cutoff = ''
    if STACK_MODE:
        cutoff = STACK_FROM
        print(f'★쌓기 모드 — 지도에서 빼지 않는다. 백업에 있는 것·작업일 {STACK_FROM} 이전은 지도에 안 올린다.')
    elif no_archive:
        # 지금 지도에 있는 것의 최소 작업일을 그대로 경계로 쓴다 — 아무것도 새로 빠지지 않고,
        #   이미 백업에 있던 것도 돌아오지 않는다.
        _cur = [str(e.get('작업일') or '') for e in _live_before if str(e.get('작업일') or '').isdigit()]
        cutoff = min(_cur) if _cur else ''
        print(f'★--no-archive — 보존 경계를 지금 상태로 묶는다(cutoff {cutoff or "(없음)"}). '
              '새로 백업으로 빠지는 것도, 백업에서 돌아오는 것도 없다.')
    elif days:
        # 영업일로 센다 — 달력 3일이면 주말 낀 월요일에 목·금 물량이 통째로 빠진다.
        cutoff = business_days_back(days[-1], RETAIN_BUSINESS_DAYS)
    # 고압은 merged 전체에서 뺀다 — raw 만 걸러도 아카이브에 남아 있던 것이 되살아난다.
    _HV = hv_codes()
    _hv_merged = [e for e in merged if cntr_clas_code(e.get('계약종별')) in _HV]
    if _hv_merged:
        print(f'[고압] merged 에서 {len(_hv_merged)}건 제외')
    merged = [e for e in merged if cntr_clas_code(e.get('계약종별')) not in _HV]

    # 경계는 보존기간 하나뿐이다 — 착수 여부를 보지 않는다(영준님 2026-09-07).
    def _keep(e):
        if STACK_MODE and _rec_key(e) in _archive_keys:
            return False                         # 이미 백업에 간 것은 돌아오지 않는다
        return not cutoff or str(e.get('작업일') or '') >= cutoff
    live = [e for e in merged if _keep(e)]
    archived = [e for e in merged if not _keep(e)]
    _archive_new = [e for e in archived if _rec_key(e) not in _archive_keys]
    _archive_write = True
    if STACK_MODE:
        _back = [e for e in live if _rec_key(e) in _archive_keys]   # 0 이어야 한다(구조상)
        print(f'[쌓기] 백업에서 지도로 돌아온 것 {len(_back)}건 · 백업에 새로 들어갈 것 {len(_archive_new)}건'
              + (f' (작업일 {STACK_FROM} 이전인데 백업에 없던 것: '
                 f'{dict(collections.Counter(e.get("작업일") for e in _archive_new))})' if _archive_new else ''))
        if _back:
            print('  ★백업 키가 지도에 섞였다 — 저장하지 않는다', file=sys.stderr)
            sys.exit(2)
        # 새 키가 없으면 백업 파일은 손대지 않는다(바이트 그대로).
        _archive_write = bool(_archive_new)
        if not _archive_write:
            archived = _archive_before

    # ── 주소 접두 정규화 + 같은 지번 좌표 통합 (영준님 2026-09-21) ──────────
    #   미청구·불가 빌더와 **같은 함수**를 쓴다. 지금 합동은 분열이 0 이지만
    #   접두가 '서울'/'서울특별시' 로 섞여 있어(938/1) 새 판이 오면 또 갈린다.
    try:
        import importlib.util as _iu
        _sp = _iu.spec_from_file_location(
            'mich', str(ROOT / 'scripts/build_michunggu_dataset_20260918.py'))
        _M = _iu.module_from_spec(_sp)
        _sp.loader.exec_module(_M)
        _M.unify_addr_coords(live + archived, '합동')
    except Exception as e:                      # 공용 함수가 없어도 합동 빌드는 계속된다
        print(f'  (주소 정규화 건너뜀: {e})')

    OUT.write_text(json.dumps(live, ensure_ascii=False, indent=1), encoding='utf-8')
    if _archive_write and (archived or ARCHIVE.exists()):
        ARCHIVE.write_text(json.dumps(archived, ensure_ascii=False, indent=1), encoding='utf-8')

    print()
    if STACK_MODE:
        print(f'쌓기 모드 — 지도 하한 {STACK_FROM}, 빼지 않음 · 백업 파일 '
              + ('다시 씀' if _archive_write else '손대지 않음'))
    else:
        print(f'보존 영업일 {RETAIN_BUSINESS_DAYS}일 — 지도에 남길 최소 작업일 {cutoff or "(전체)"}')
    print(f'  지도 {len(live):,}건 / 백업 {len(archived):,}건 -> {ARCHIVE.name}')
    if archived and not STACK_MODE:
        print('  백업으로 뺀 작업일:', dict(collections.Counter(e['작업일'] for e in archived)))
    print(f'저장: {OUT} — 지도 {len(live):,}건 (병합 총 {len(merged):,} · 신규/갱신 {len(recs):,})')
    if MASKED_DROPPED:
        (INBOX / 'masked_dropped.json').write_text(json.dumps(MASKED_DROPPED, ensure_ascii=False, indent=1), encoding='utf-8')
        print(f'★[마스킹] 계기번호·고객번호·주소가 마스킹돼 못 메운 {len(MASKED_DROPPED)}건은 지도에 안 올림 -> data/inbox_hapdong/masked_dropped.json')
    print(f"좌표: exact={stat['exact']} approximate={stat['approximate']} "
          f"fail={stat['fail']} 주소없음={stat['no_addr']} "
          f"· 응답지번이 물어본 지번과 달라 지번주소 비움={stat['지번불일치']}")
    # 주소 3분할 점검 — ★지번 칸에 '좌' '수석' 같은 비지번이 들어가는 것이 이 작업의 핵심 실패모드다.
    n_road = sum(1 for e in merged if str(e.get('도로명주소') or '').strip())
    n_jibun = sum(1 for e in merged if str(e.get('지번주소') or '').strip())
    n_detail = sum(1 for e in merged if str(e.get('동호수') or '').strip())
    bad = [e for e in merged if str(e.get('지번주소') or '').strip()
           and not _looks_like_jibun(e['지번주소'])]
    print(f'주소 3분할(백업 포함 전체): 도로명 {n_road} / 지번 {n_jibun} / 동호수 {n_detail} '
          f'(총 {len(merged)}) · 지번 칸 비지번 오염 {len(bad)}건')
    for e in bad[:10]:
        print(f"   ★비지번: {e.get('지번주소')!r} <- {e.get('주소')!r}")
    print('지도 지사별:', dict(collections.Counter(e['지사'] for e in live)))
    print('지도 작업일별:', dict(collections.Counter(e['작업일'] for e in live)))
    print('지도 계기타입별:', dict(collections.Counter(e['계기타입'] or '(빈값)' for e in live)))
    print('지도 계약종별:', dict(sorted(collections.Counter(
        e.get('계약종별') or '(빈값)' for e in live).items())))
    if _UNKNOWN_CNTR:
        # 추측해 이름 붙이지 않았다는 뜻이다 — 코드표를 다시 받아야 한다.
        print(f'  ★[계약종별] 코드표에 없는 코드 {sorted(_UNKNOWN_CNTR)} — 코드만 실었다. '
              'python3 scripts/fetch_awms_codes.py 로 표를 갱신하라')


if __name__ == '__main__':
    main()
