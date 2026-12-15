#!/usr/bin/env python3
"""25년 미청구 대상 8,994 -> 아미맵 데이터셋 (PM 발주 2026-09-18)

발주서: research/발주_미청구_리스트업_20260918.md

산출
  data/michunggu-data.json     주소 보유 7,366 — 지도용(좌표 있음)
  data/michunggu-pending.json  주소 결손 1,628 — 주 과장 회신 오면 승격

값 출처 = research/미청구_보강_보정_20260918.json (계기키 오염 무효화한 보정판)
  ★awms 회수분(917건)은 **쓰지 않는다** — 발주서가 보정판을 출처로 못박았고
    주소 보유 7,366 / 결손 1,628 도 awms 를 뺀 기준선 수치다.
    awms 를 얹으면 7,366 -> 8,283 이 되므로, 쓸지 말지는 PM 판단이다.

★변대주 필드는 **의미로** 매핑한다 [[bdju_field_meaning_flipped]] —
  아미맵의 `변대주` 는 **전주 이름**('서강간 5')이고 `DCUID` 가 ID 다.
  보정판의 `변대주명` -> `변대주`, `DCU_ID` -> `DCUID`.
  `변대주번호`(8자 코드)는 아미맵에 대응 칸이 없지만 **버리지 않고** 별도 칸으로 남긴다.
★계기번호는 원문 보존 [[meter_no_prefix_preserve]].
★좌표가 실패해도 레코드를 버리지 않는다 — 동 중심(approximate)으로 넣는다.
"""
import importlib.util
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
import exclusions as EX   # 제외 이력 자동 누적(영준님 2026-09-20)

BOOST = ROOT / 'research/미청구_보강_보정_20260918.json'
# ★9/20 갱신: 9/8 이후 이미 시공된 475계기를 뺀 8,519 목록
PM_LIST = Path('/Users/woodelight/Projects/ami-work/research/미청구_최종대상_계기목록_20260920.txt')
OUT_MAP = ROOT / 'data/michunggu-data.json'
OUT_PEND = ROOT / 'data/michunggu-pending.json'
AWMS = ROOT / 'research/미청구_awms주소회수_20260918.json'

_s = importlib.util.spec_from_file_location(
    'bld', str(ROOT / 'scripts/build_michunggu_boost_20260918.py'))
B = importlib.util.module_from_spec(_s)
_s.loader.exec_module(B)
nm = B.norm_meter

# 합동 빌더의 좌표 파이프라인을 그대로 쓴다(같은 캐시를 공유해 재조회를 아낀다)
_h = importlib.util.spec_from_file_location(
    'hap', str(ROOT / 'scripts/build_hapdong_data.py'))
H = importlib.util.module_from_spec(_h)
_h.loader.exec_module(H)

_r2 = importlib.util.spec_from_file_location(
    'rc2', str(ROOT / 'scripts/미청구-필터역산-재현-20260917.py'))
_R2 = importlib.util.module_from_spec(_r2)
_r2.loader.exec_module(_R2)
H_LOAD = _R2.load_sheet


# ─── 주소 정리 ───────────────────────────────────────────────────────────────
# ★원장 주소에는 '우선_0611_' 같은 **작업 태그**가 앞에 붙어 온다. 주소의 일부가 아니다.
#   떼지 않으면 지오코더가 통째로 못 읽어 좌표가 실패한다(실측 9건 중 8건이 이것이었다).
#   뗀 값은 `주소` 에 넣고, 원문은 `주소_원문` 에 남겨 버리지 않는다.
TAG_RE = re.compile(r'^[가-힣]*_?\d{3,}_\s*')


# ─── 계기번호 오타 제외 (PM 2026-09-20) ─────────────────────────────────────
# 형태 법칙 위반 6건을 MAC·고객번호로 역추적한 결과 4건은 **제대로 된 번호가 이미 처리돼
# 있었다.** 오타본을 그대로 두면 없는 계기를 현장에 보내게 된다.
# ★자동 교정은 하지 않는다 — 정답을 확인한 것만 이름으로 빼고 사유를 남긴다.
# ─── 계기번호 오타 교정 (PM 2026-09-20 재판정) ──────────────────────────────
# 아래 2건은 **제외가 아니라 번호만 고쳐 대상에 남긴다.** 근거:
#   ① 25년 원장에서 오타번호가 **미청구** 상태다(시공일 20260604 · 20260420)
#   ② 정답번호는 원장에 없다 = 25년에 청구된 적이 없다
#   ③ modem_work(awms 26년)에 오타·정답 모두 0행 = 26년 자재로 간 적도 없다
#   ④ 보강현황에서 사라진 것은 계기팀이 26년 3~4월에 **계기를 교체해 LP 가 붙은** 탓이지
#      우리 모뎀이 청구됐다는 뜻이 아니다
#   ⑤ 종암동은 같은 MAC 함체 10계기가 전부 미청구라 어차피 통째로 가야 한다
# ★교정 근거는 같은 MAC · 같은 주소 · 연번 · 보강현황 실재다. 출처를 레코드에 남긴다.
#   이 목록에 없는 형태 위반은 **고치지 마라** — 정답을 특정 못 하면 보류가 맞다.
# ─── 미연계 제외 (영준님 확정 2026-09-20) ───────────────────────────────────
# 과장이 `25년미청구분_v2` Sheet1 에서 빼내 `미연계` 시트로 따로 정리한 개소다(126행·계기 124).
# ★**제외한다.** 과장 의견을 일단 따르고, '미연계' 가 무엇을 뜻하는지는 메일로 따로 묻는다.
#   (한전 대장 미등재인지 · DCU 연계 실패인지 · 청구 라인 제외인지 파일에 근거가 없다.
#    LP 는 126건 중 125건이 정상이라 모뎀은 돌고 있고, 전부 '신규' 시공 기록이 있다.)
# ★되살릴 수 있게 제외분 전체를 research/미청구_미연계제외_20260920.json 에 남긴다 —
#   답이 오면 이 플래그를 False 로 되돌리면 그대로 복귀한다.
EXCLUDE_MIYEONGYE = True
MIYEONGYE_TABLE = '미연계'
MIYEONGYE_OUT = ROOT / 'research/미청구_미연계제외_20260920.json'

METER_TYPO_FIX = {
    '4719B160548': ('47198160548', 'MAC E0AEED95323B · 성북구 종암동 125-40'),
    '3919048106A': ('39190481064', 'MAC 847207B592E2 · 성북구 석관동 334-63'),
}

METER_TYPO_EXCLUDE = {
    '0753G186525': '정답 07530186525 — 원장 상태 청구완료',
    '071909442S1': '정답 02190944829 — awms 에 신설 2행·2026-09-08 개통',
    '2450090698': '정답 02450090698 — 원장 상태 청구완료',
    '9419007057': '정답 94199007057 — 같은 주소(중구 신당동 304-488)에 정상 번호가 이미 대상',
}


def clean_addr(a):
    return TAG_RE.sub('', str(a or '')).strip()


GU_RE = re.compile(r'(서울특별시\s*[가-힣]+구)')


def gu_of(a):
    m = GU_RE.search(str(a or ''))
    return m.group(1) if m else ''


# ─── 현장 필드 보강 (PM 발주 2026-09-18) ────────────────────────────────────
# ★매칭키는 **고객번호 · 모뎀MAC** 만 쓴다. 계기번호 단독 교차매칭은 금지다 —
#   계기가 재사용돼 같은 번호가 딴 개소에 살아 있어 오염이 17~51% 다(실측).
# ★원장 필드는 예외다. '그 계기의 미청구 원장 행'에서 가져오므로 **교차매칭이 아니라
#   같은 레코드의 다른 칸**을 읽는 것이다(우리 8,994 가 바로 그 행들에서 나왔다).
# ★modem_work 는 쓰지 않는다 — 26년 시공분이고, 그 계기들은 애초에 대상에서 뺐다.
# ★못 채운 것은 빈칸으로 둔다. 추정으로 메우지 않는다.
LEDGER_EXTRA = {
    'N': '계기번호', 'O': '상태', 'R': 'MAC', 'AS': '고객번호',
    'S': '시설형태', 'T': 'M/S', 'U': '집단', 'V': '485타입', 'W': '케이블',
    'X': '커넥터', 'Y': '신호레벨', 'AF': '시공자', 'AG': '추가계기',
    'AI': '비고1', 'AJ': '비고2', 'AK': '앱변대주', 'D': '시공일',
}
# ★AH(지도구분)은 넣지 않는다 — 원장 287,860행 전체에서 **값이 0건**인 빈 열이다(실측).
#   Y(신호레벨)는 요청 항목이라 칸은 두되, 원장 전체에 6건뿐이고 미청구에는 0건이다.
LEDGER_FIELDS = ['시설형태', 'M/S', '집단', '485타입', '케이블', '커넥터', '신호레벨',
                 '시공자', '추가계기', '비고1', '비고2', '앱변대주']
# boranggi 에서 고객번호(또는 MAC)로 끌어오는 것. 값마다 <필드>출처 를 따로 남긴다.
# ★DCU 필드 정책 (영준님 2026-09-18 최종: "회선여부나 장애 같은 것은 DCU DB 에 반영해라")
#   **DCU 상태값을 리스트마다 복사해 박지 않는다.** dcu_all 이 단일 출처이고,
#   리스트는 `DCUID` 로 조인해서 본다(data/dcu-db.json + js/dcu-db.js).
#   싣는다   — DCUID(조인 키) · dcu_철거예정(+딸린 dcu_잔여호수·dcu_전체호수)
#   안 싣는다 — DCU회선상태 · DCU장애여부 계열. 상태는 조인해서 읽는다.
#              (상태를 복사해 두면 dcu_all 이 갱신돼도 리스트가 옛 값을 들고 있게 된다)
BORANGGI_FIELDS = ['인입주', '공동주택명', '상호', '계약종별', '검침방법']
DCU_FIELDS = []   # 상태값은 싣지 않는다 — DCUID 로 조인한다


def blank(v):
    s = str(v if v is not None else '').strip()
    return '' if s.upper() in ('', '0', 'NAN', 'NONE', '#N/A', 'NAT') else s


def build_ledger_extra():
    """계기 -> 원장 미청구 행에서 뽑은 현장 필드. 최신 시공일 행의 값을 우선한다."""
    L = H_LOAD(str(B.XL), 'xl/worksheets/sheet1.xml', LEDGER_EXTRA, '원장(현장필드)')
    mc = L[L['상태'] == '미청구']
    per = {}
    for r in sorted(mc.to_dict('records'), key=lambda x: str(x.get('시공일') or ''), reverse=True):
        m = nm(r.get('계기번호'))
        if not m:
            continue
        d = per.setdefault(m, {})
        for f in LEDGER_FIELDS:
            if not d.get(f):
                v = blank(r.get(f))
                if v:
                    d[f] = v
    return per


def build_boranggi_index():
    """고객번호 -> boranggi 현장 필드. 신선한 판부터 넣어 먼저 넣은 값이 이긴다.
    MAC 색인도 같이 만든다(고객번호가 없는 건의 보조키)."""
    import sqlite3
    con = sqlite3.connect(ROOT / 'data/ami.db')
    c = con.cursor()
    by_cust, by_mac = {}, {}
    snaps = [r[0] for r in c.execute(
        'SELECT DISTINCT snapshot FROM boranggi ORDER BY snapshot DESC')]
    for sn in snaps:
        for (cust, ipju, apt, sangho, cls, dcufault, chim, chim2, mac, mac2) in c.execute(
                'SELECT 고객번호,인입주,공동주택명,상호명,계약종별,"DCU 장애여부",'
                '검침방법,검침방법_2,"모뎀 MAC","모뎀 MAC_2" FROM boranggi WHERE snapshot=?', (sn,)):
            rec = {'인입주': blank(ipju), '공동주택명': blank(apt), '상호': blank(sangho),
                   '계약종별': blank(cls), 'DCU장애여부': blank(dcufault),
                   '검침방법': blank(chim2) or blank(chim)}
            rec = {k: v for k, v in rec.items() if v}
            if not rec:
                continue
            src = f'boranggi:{sn}'
            cu = B.norm_cust(cust)
            if cu and cu not in by_cust:
                by_cust[cu] = (rec, src)
            for mm in (B.norm_mac(mac2), B.norm_mac(mac)):
                if mm and mm not in by_mac:
                    by_mac[mm] = (rec, src)
    dcu_no, dcu_id = {}, {}
    for did, no, line, fault in c.execute(
            'SELECT "DCU ID",변대주번호,회선상태,장애여부 FROM dcu_all'):
        rec = {'DCU회선상태': blank(line), 'DCU장애여부_대장': blank(fault)}
        n8 = B.norm_bdju_no(no)
        d10 = B.norm_dcuid(did)
        if n8 and n8 not in dcu_no:
            dcu_no[n8] = rec
        if d10 and d10 not in dcu_id:
            dcu_id[d10] = rec
    con.close()
    log(f'boranggi 색인 고객번호 {len(by_cust):,} · MAC {len(by_mac):,}'
        f' · dcu_all 변대주 {len(dcu_no):,}')
    return by_cust, by_mac, dcu_no, dcu_id


# ─── 전수 재보강 (PM 발주 2026-09-18) ────────────────────────────────────────
# 왜: 1차 보강은 boranggi 를 **고객번호가 있는 건에만** 걸었고, 필드도 빈 칸 위주로만 봤다.
#     그래서 원장 주소를 가진 5,899건이 오히려 부실했다(인입주 55% vs 고객번호로 찾아온
#     824건은 93%). **주소가 있다고 다른 리스트를 안 본 것**이 원인이다.
# 규칙(영준님)
#   ① 키는 고객번호 우선 -> 모뎀MAC 보조. **계기번호 단독 금지**(재사용 오염 17~51%)
#   ② 빈 칸만 채운다. 값이 있으면 덮지 않는다(원장 값 우선)
#   ③ 값이 있는데 소스가 **다른 값**을 주면 덮지 말고 <필드>_대안 에 따로 남긴다
#   ④ 보강현황은 판이 여럿이라 최신판부터 훑고 출처에 판 날짜를 남긴다
# ★`DCUID`·`변대주번호` 를 뺐다(영준님 2026-09-20 사고 후).
#   상단 변대주 영역의 원천은 **dcu_master 하나뿐**이다([[bdju_field_purpose_dcu]]).
#   resweep 이 boranggi·한전회신을 **MAC/고객번호 키로** 훑어 DCUID 를 심어 놓으면,
#   그 뒤 fix_bdju 가 그 값을 **조회 키로 써서 남의 변대주를 끌어온다** — 실측 2026-09-20:
#   345건이 'DCUID 앞8 != 변대주번호' 였고 그중 82건은 DCUID 자체가 다른 개소 것이었다
#   (예 갈현간 61R2R1 은 대장 9629S81200 인데 한전회신 MAC 경유로 3800531841 이 박혔다).
#   변대주**명**은 남긴다 — 대장 조회 키로 쓰이고, 못 찾아도 전주 표찰 이름은 현장에서 쓴다.
RESWEEP_FIELDS = ['인입주', '공동주택명', '상호', '계약종별', '변대주',
                  '검침방법', '도로명주소']

# ─── 매칭 축 분리 원칙 (영준님 2026-09-18) ──────────────────────────────────
# "변대주명 매칭 · 전산화번호(변대주번호) 매칭 · DCUID 매칭 — 끼리끼리 해야만 한다."
#   축을 넘나들며 유도하지 마라. 이름으로 찾은 것에 번호를 붙이거나, DCUID 앞 8자리로
#   변대주번호를 만들어 본값에 넣는 식은 금지다.
#   ★축을 넘을 수밖에 없으면 그 값은 **<필드>_유도** 에 넣고 본값에 섞지 않는다.
#   ★검증 불가한 유도값은 값을 빼고 출처만 남긴다 — 빈칸이 틀린 값보다 낫다.
# ※실측 2026-09-18: 대장(dcu_master 19,007) 안에서는 'DCU_ID 앞 8자리 == 변대주번호'가
#   19,007/19,007 로 **예외가 없다.** 그래도 대장에 없는 DCUID 에 그 규칙을 적용한 값은
#   확인할 길이 없으므로 본값에 넣지 않는다.
CROSS_MARK = ('역산', '규칙/', '앞8')


def split_cross_axis(rows):
    """축을 넘어 유도된 값을 본값에서 빼 <필드>_유도 로 옮긴다.

    ★어느 필드를 옮길지 주의. 보정판이 `변대주출처` 한 칸에 **번호의 출처를 먼저** 담는다
      (t['출처']['변대주번호'] or t['출처']['변대주명']). 그래서 거기 붙은 '역산/규칙' 표시는
      사실상 **변대주번호**의 내력이다. 이름(`변대주`)을 지우면 안 된다 —
      처음에 그렇게 짰다가 이름 6,941 -> 5,933 으로 떨어지는 걸 보고 잡았다.
    """
    moved, dropped = Counter(), Counter()
    for x in rows:
        # (본값 필드, 출처가 실린 칸)
        for f, srcfield in (('변대주번호', '변대주출처'), ('DCUID', 'DCUID출처')):
            src = x.get(srcfield) or ''
            if not any(k in src for k in CROSS_MARK):
                continue
            v = x.get(f)
            if not v:
                continue
            if '대장미확인' in src:
                # 대장에 없는 DCUID 로 만든 값 — 확인할 방법이 없다. 값을 버리고 출처만 남긴다
                x[f] = ''
                x[f + '출처'] = src + ' /검증불가라 값 제거'
                dropped[f] += 1
            else:
                x[f + '_유도'] = v
                x[f + '_유도출처'] = src
                x[f] = ''
                x[f + '출처'] = ''
                moved[f] += 1
    return moved, dropped


ROAD_RE = re.compile(r'[가-힣0-9]+(?:로|길)\d*[가-힣]*\s*\d')


def _norm_cmp(v):
    return re.sub(r'\s+', '', str(v or '')).upper()


# ─── 제외축: 고객번호 경유 26년 신설 (영준님 2026-09-20) ─────────────────────
# 우리 계기가 modem_work_all 에 **직접 없어도**, 고객번호로 보강현황을 거쳐 그 개소의
# 다른 계기번호를 찾고 그 계기가 awms 에 있으면 '26년에 시공된 개소' 다.
# 계기가 교체돼 번호가 바뀐 경우가 이렇게 잡힌다(modem_work_all 에 고객번호 열이 없어
# boranggi 를 다리로 쓴다).
#
# ★다리는 boranggi 의 **`계기번호`(철거 쪽) 열만** 쓴다. `계기번호_2` 는 계기팀이 26년에
#   새로 단 계기라 그걸로 이으면 과잉 매칭이 된다 — 실측 2026-09-20: `_2` 를 함께 쓰면
#   57건(신설 33)이 되는데 늘어난 9건이 전부 **방학동 715-7 한 덩어리**였다.
#   철거 열만 쓰면 48건(신설 24 · 기설 24)으로 PM 실측과 정확히 맞는다.
#   [[boranggi_meter_column_pair_removed_new]]
#
# ★**신설만 제외하고 기설은 절대 빼지 않는다**(영준님).
#   신설 = 기존모뎀MAC 이 23/24 에서 바뀌었다 = 26년에 모뎀을 새로 달았다 -> 우리 대상 아님.
#   기설 = MAC 이 23/24 그대로다 = **우리가 갈아야 할 25년 모뎀에 26년에 계기를 추가로 물린 것**.
#          그 모뎀은 여전히 25년 자재라 우리 대상이고, 오히려 계기가 늘어 작업량이 커졌다.
#          (관련 MAC 11개에 우리 계기 30건이 매달려 있고 그중 마스터는 1건뿐이다 —
#           현장에서 모뎀 교체 시 붙은 계기를 전부 재결합해야 한다.)
# ─── 제외축: 계기번호 타입코드 오류 (영준님 2026-09-20 "계기번호 오류면 다 빼") ────
# 계기번호 3~4번째가 **타입코드**다. 대장(boranggi)에 단 한 번도 안 나오는 코드면 오타다.
# ★형태 게이트(^[0-9A-Z]{2}[0-9]{9}$)로는 안 걸리는 종류다 — 자릿수·형태는 멀쩡하다.
# ★코드 집합을 하드코딩하지 않는다. 대장에서 뽑아 쓴다 — 새 타입이 생기면 따라간다.
#   대신 **표본이 적은 코드(5건 미만)는 로그로 찍어** 사람이 보게 한다. 대장에 몇 건 있다고
#   무조건 정상은 아니고, 거기도 오타가 섞여 있을 수 있기 때문이다.
# ★번호를 고치지 않는다 — 빼기만 한다. 추정으로 고치면 없는 계기를 만든다
#   (07510112531 은 고객번호 경유로 07530112533 이 보이지만 그래도 교정하지 않는다).
METER_CODE_RARE_N = 5
METER_CODE_OUT = ROOT / 'research/계기번호오류제외_20260920.json'


def meter_code_index():
    """(대장 실재 타입코드 집합, 표본 적은 코드 dict, 고객번호->대장 계기 dict)"""
    import sqlite3
    from collections import defaultdict
    con = sqlite3.connect(ROOT / 'data/ami.db')
    c = con.cursor()
    seen = Counter()
    by_cust = defaultdict(set)
    for cust, m1, m2 in c.execute('SELECT 고객번호,계기번호,계기번호_2 FROM boranggi'):
        cu = B.norm_cust(cust)
        for m in (m1, m2):
            s = str(m or '').strip()
            if len(s) >= 4 and _re2.fullmatch(r'\d{2}', s[2:4]):
                seen[s[2:4]] += 1
            v = nm(m)
            if cu and v:
                by_cust[cu].add(v)
    con.close()
    rare = {k: v for k, v in sorted(seen.items()) if v < METER_CODE_RARE_N}
    log(f'대장 타입코드 {len(seen)}종 — ' + ' · '.join(f'{k}:{v:,}' for k, v in sorted(seen.items())))
    if rare:
        log(f'  ★표본 {METER_CODE_RARE_N}건 미만이라 사람이 볼 코드: {rare}'
            f'  (대장에 있다고 무조건 정상은 아니다)')
    return set(seen), rare, by_cust


def meter_code_bad(rows, idx=None):
    """타입코드가 대장에 없는 건 + 판정근거. 반환 [(row, 근거dict)]"""
    real, _rare, by_cust = idx or meter_code_index()
    out = []
    for r in rows:
        m = str(r.get('계기번호') or '').strip()
        code = m[2:4]
        if code in real:
            continue
        # 고객번호로 대장을 거치면 정답이 보이는가 — 근거로만 적고 **고치지는 않는다**
        cu = B.norm_cust(r.get('고객번호'))
        cand = sorted(x for x in by_cust.get(cu or '', ()) if x != nm(m))
        out.append((r, {'타입코드': code,
                        '판정근거': ('대장 0건 · 고객번호 경유 정답 후보 있음'
                                     if cand else '대장 0건 · 정답 못 찾음'),
                        '고객번호경유_후보': cand}))
    return out


def meter_code_write(list_name, bad):
    """제외분 기록. 두 빌더가 따로 도니 자기 리스트 몫만 갈아끼운다."""
    prev = []
    if METER_CODE_OUT.exists():
        try:
            prev = [x for x in json.loads(METER_CODE_OUT.read_text())
                    if x.get('리스트') != list_name]
        except Exception:
            prev = []
    rows = [{'리스트': list_name, '계기번호': r.get('계기번호'), '타입코드': ev['타입코드'],
             '계기타입': r.get('계기타입'), '고객번호': r.get('고객번호'),
             '모뎀MAC': r.get('모뎀MAC'), '주소': r.get('주소'), '지사': r.get('지사'),
             '판정근거': ev['판정근거'], '고객번호경유_후보': ev['고객번호경유_후보'],
             # 되살리기용
             '도로명주소': r.get('도로명주소'), '변대주': r.get('변대주'),
             'DCUID': r.get('DCUID'), '최종시공일': r.get('최종시공일'),
             '불가사유': r.get('불가사유'), '불가상세': r.get('불가상세')}
            for r, ev in bad]
    METER_CODE_OUT.write_text(json.dumps(prev + rows, ensure_ascii=False, indent=1))


# ─── 제외축: 고객번호 경유 후속 청구 (영준님 2026-09-21 "계기교체건 청구된거 빼") ──
# 우리 건의 고객번호로 원장·보강현황을 조회해 **같은 고객번호의 다른 계기**를 찾는다.
# 그 계기의 작업일이 **우리 시공일보다 나중**이고 원장 상태가 **'청구'** 면 제외한다.
# 그 개소는 이미 정리돼 우리가 또 갈 일이 없다.
#
# ★상대 계기를 어디서 찾았든 **그 계기번호로 원장을 다시 조회해** 청구 여부를 판정한다.
#   보강현황에서 찾은 상대의 상태를 빈 값으로 두면 **청구 확인 자체를 못 해** 28건이 누락된다
#   (PM 첫 집계 68 vs 재현 96 의 차이가 정확히 이것이었다, 2026-09-21).
#   판정은 **계기 단위** — 그 계기의 어느 행에든 col_15='청구' 면 청구다(고압 판정과 같은 원칙).
# ★'작업만 되고 청구 안 된' 건은 빼지 않는다 — 보강현황엔 올랐는데 청구가 없으면 여지가 남았다.
#
# ★★오타 쌍 게이트 — **번호 차이만으로 판단하지 않는다.**
#   계기번호는 연번이라 옆집 계기와 1~2자리 차이가 흔하다(실측 42쌍 중 19쌍은 상대가 '청구').
#   그래서 번호 차이는 **의심 표식**으로만 쓰고, 실재 여부는 보강현황으로 가린다:
#     · 보강현황에 **계기교체일과 모뎀 MAC 이 둘 다** 있으면 실재하는 계기다 -> 정상 제외 대상
#     · 그 기록이 없으면 **오타 등재 의심** -> 제외하지 않고 목록으로 남긴다
FOLLOWUP_OUT = ROOT / 'research/고객번호경유_후속청구제외_20260921.json'
FOLLOWUP_TYPO_OUT = ROOT / 'research/후속청구_오타의심_20260921.json'
FOLLOWUP_LONG_DAYS = 180        # 이보다 오래 지난 건은 사유에 표식을 남긴다


def _ymd(v):
    s = re.sub(r'\D', '', str(v or ''))
    return s[:8] if len(s) >= 8 else ''


def _daygap(a, b):
    import datetime as _dt
    try:
        return (_dt.date(int(b[:4]), int(b[4:6]), int(b[6:8]))
                - _dt.date(int(a[:4]), int(a[4:6]), int(a[6:8]))).days
    except ValueError:
        return 0


def followup_index():
    """(계기->원장행들, 고객번호->계기집합, 고객번호->{계기:(교체일, MAC유무)})"""
    import sqlite3
    from collections import defaultdict as _dd
    con = sqlite3.connect(ROOT / 'data/ami.db')
    c = con.cursor()
    led, by_cust = _dd(list), _dd(set)
    for cust, m, st, d2 in c.execute(
            f'SELECT 고객번호,계기번호,{LEDGER_STATE_COL},시공일2 FROM "{LEDGER_TABLE}"'):
        k = nm(m)
        if not k:
            continue
        led[k].append((_ymd(d2), str(st or '').strip()))
        cu = B.norm_cust(cust)
        if cu:
            by_cust[cu].add(k)
    bo = _dd(dict)
    for cust, m1, m2, d, mac1, mac2 in c.execute(
            'SELECT 고객번호,계기번호,계기번호_2,"계기교체일(A)","모뎀 MAC","모뎀 MAC_2"'
            ' FROM boranggi'):
        cu = B.norm_cust(cust)
        if not cu:
            continue
        day = _ymd(d)
        has_mac = bool(str(mac1 or '').strip() or str(mac2 or '').strip())
        for m in (m1, m2):
            k = nm(m)
            if k and day and k not in bo[cu]:
                bo[cu][k] = (day, has_mac)
    con.close()
    log(f'후속청구 색인 — 원장 계기 {len(led):,} · 고객번호 {len(by_cust):,}'
        f' · 보강 고객번호 {len(bo):,}')
    return led, by_cust, bo


def followup_billed_bad(rows, idx=None, list_name=''):
    """반환 = ([(row, 근거)], 오타의심목록, 작업만목록)"""
    led, by_cust, bo = idx or followup_index()
    out, typo, worked = [], [], []
    for x in rows:
        me, cu = nm(x.get('계기번호')), B.norm_cust(x.get('고객번호'))
        if not cu:
            continue
        mine = led.get(me) or []
        ours = max((d for d, _ in mine if d), default='') or _ymd(x.get('최종시공일'))
        if not ours:
            continue
        for other in sorted(set(by_cust.get(cu, ())) | set(bo.get(cu, {}))):
            if other == me:
                continue
            bd, has_mac = bo.get(cu, {}).get(other, ('', False))
            # 번호가 1~2자리만 다르면 **의심**. 실재 여부는 보강현황 기록으로 가린다.
            near = (len(other) == len(me)
                    and 1 <= sum(1 for a, b in zip(me, other) if a != b) <= 2)
            if near and not (bd and has_mac):
                typo.append({'리스트': list_name, '계기번호': x.get('계기번호'),
                             '상대계기': other, '고객번호': x.get('고객번호'),
                             '주소': x.get('주소'),
                             '사유': '번호가 1~2자리만 다른데 보강현황에 계기교체일·모뎀MAC'
                                     ' 기록이 없다 = 오타 등재 의심'})
                continue
            orow = led.get(other) or []
            od = max(filter(None, [max((d for d, _ in orow if d), default=''), bd]), default='')
            billed = any(st == '청구' for _, st in orow)
            if not od or od <= ours:
                continue
            gap = _daygap(ours, od)
            if not billed:
                worked.append({'리스트': list_name, '계기번호': x.get('계기번호'),
                               '상대계기': other, '상대작업일': od, '간격일': gap})
                break
            out.append((x, {'우리시공일': ours, '상대계기': other, '상대작업일': od,
                            '간격일': gap, '상대상태': '청구', '번호근접': near}))
            break
    return out, typo, worked


def followup_write(list_name, out, typo):
    """제외분·오타의심 기록. 두 빌더가 따로 도니 자기 리스트 몫만 갈아끼운다."""
    def _merge(path, key, rows):
        prev = []
        if path.exists():
            try:
                prev = [z for z in json.loads(path.read_text()) if z.get('리스트') != key]
            except Exception:
                prev = []
        path.write_text(json.dumps(prev + rows, ensure_ascii=False, indent=1))

    _merge(FOLLOWUP_OUT, list_name, [
        {'리스트': list_name, '계기번호': r.get('계기번호'), '고객번호': r.get('고객번호'),
         '지사': r.get('지사'), '주소': r.get('주소'),
         '우리시공일': ev['우리시공일'], '상대계기': ev['상대계기'],
         '상대작업일': ev['상대작업일'], '간격일': ev['간격일'], '상대상태': ev['상대상태'],
         '번호근접': ev['번호근접'],
         '장기간격': ev['간격일'] > FOLLOWUP_LONG_DAYS,
         '도로명주소': r.get('도로명주소'), '변대주': r.get('변대주'),
         'DCUID': r.get('DCUID'), '계기타입': r.get('계기타입'),
         '불가사유': r.get('불가사유'), '불가상세': r.get('불가상세')}
        for r, ev in out])
    _merge(FOLLOWUP_TYPO_OUT, list_name, typo)


# ─── 주소 정규화 · 같은 지번 좌표 통합 (영준님 2026-09-21) ───────────────────
# 영준님 "연희맛로 20 은 왜 주소가 두 개로 나눠졌니".
# 같은 건물(연희동 188-51 · 계기 7 · 변대주 '연궁간 4')인데 마커가 둘로 갈렸다.
#   '서울 서대문구 연희맛로 20'      3건 -> 37.5668326713136, 126.929984045924
#   '서울특별시 서대문구 연희맛로 20' 4건 -> 37.5668471674677, 126.92996739334
# 원인: 도로명 접두가 '서울'/'서울특별시' 로 섞여 지오코더에 다른 문자열이 들어갔고,
#       미세하게 다른 좌표를 받았다. 지도는 **좌표로 마커를 묶으니** 갈린다
#       [[amimap_marker_coord_merge]]. 작업자가 한 건물을 두 군데로 보게 된다.
SIDO_CANON = {
    '서울': '서울특별시', '부산': '부산광역시', '대구': '대구광역시', '인천': '인천광역시',
    '광주': '광주광역시', '대전': '대전광역시', '울산': '울산광역시', '세종': '세종특별자치시',
    '경기': '경기도', '강원': '강원특별자치도', '충북': '충청북도', '충남': '충청남도',
    '전북': '전라북도', '전남': '전라남도', '경북': '경상북도', '경남': '경상남도',
    '제주': '제주특별자치도',
}
_SIDO_RE = re.compile(r'^(' + '|'.join(SIDO_CANON) + r')(?=\s)')
# ★같은 지번인데 이만큼 떨어져 있으면 **합치지 않는다.** 같은 지번이 아니라 다른 개소일 수
#   있다(큰 지번 하나에 건물이 여럿인 경우 — 실측 대조동 197-5 는 1.5km 떨어져 있다).
COORD_MERGE_MAX_M = 30


def norm_sido(a):
    """'서울 서대문구 …' -> '서울특별시 서대문구 …'. 규칙 밖이면 원문 그대로."""
    s = str(a or '').strip()
    m = _SIDO_RE.match(s)
    return SIDO_CANON[m.group(1)] + s[m.end():] if m else s


def _jibun_key(v):
    return re.sub(r'\s+', '', str(v or ''))


def _meters(a, b):
    import math
    return math.hypot((a[0] - b[0]) * 111000, (a[1] - b[1]) * 88800)


def unify_addr_coords(rows, label=''):
    """도로명 접두 정규화 + 같은 지번 좌표 통합. 반환 = 통계 dict.

    ★**좌표를 다시 따지 않는다.** 이미 있는 좌표 중에서 고른다 —
      새로 조회하면 API 응답이 또 달라져 같은 문제가 재발한다.
    대표 좌표: ①좌표정확도 exact 우선 ②그중 다수인 좌표 ③동률이면 계기번호 오름차순 첫 건.
    """
    from collections import Counter as _C, defaultdict as _dd
    st = {'접두정규화': 0, '통합개소': 0, '좌표변경': 0, '보류개소': 0, '보류계기': 0,
          '규칙': _C(), '보류목록': [], '이동거리': []}
    for x in rows:
        for f in ('도로명주소', '주소', '도로명주소_대안'):
            v = x.get(f)
            if not v:
                continue
            n = norm_sido(v)
            if n != v:
                x[f] = n
                if f == '도로명주소':
                    st['접두정규화'] += 1

    by = _dd(list)
    for x in rows:
        k = _jibun_key(x.get('주소'))
        if k and x.get('lat') is not None and x.get('lng') is not None:
            by[k].append(x)
    for k, grp in by.items():
        # ★**원값**으로 본다. 반올림해서 비교하면 자릿수만 다른 좌표를 '같다'고 보고 넘어간다 —
        #   2026-09-21 에 round(…,9) 로 짰다가 정확히 그 함정에 빠졌다. 값은 같은데
        #   9자리/13자리로 갈린 좌표가 그대로 남아 마커가 계속 둘이었다.
        #   지도 그룹 키가 **좌표 원값 문자열**이라 자릿수가 다르면 다른 마커가 된다(js/map.js).
        pts = {(x['lat'], x['lng']) for x in grp}
        if len(pts) < 2:
            continue
        pl = sorted(pts)
        far = max(_meters(a, b) for i, a in enumerate(pl) for b in pl[i + 1:])
        if far > COORD_MERGE_MAX_M:
            # ★합치지 않는다 — 같은 지번이 아니라 다른 개소일 수 있다
            st['보류개소'] += 1
            st['보류계기'] += len(grp)
            st['보류목록'].append({'지번': grp[0].get('주소'), '계기수': len(grp),
                                  '좌표종류': len(pts), '최대거리m': round(far),
                                  '계기번호': sorted(str(x.get('계기번호')) for x in grp)[:6]})
            continue
        ex = [x for x in grp if str(x.get('좌표정확도') or '') == 'exact']
        pool, rule = (ex, 'exact 우선') if ex else (grp, '전체(exact 없음)')
        cnt = _C((x['lat'], x['lng']) for x in pool)
        top = cnt.most_common()
        if len(top) > 1 and top[0][1] == top[1][1]:
            first = sorted(pool, key=lambda x: str(x.get('계기번호') or ''))[0]
            rep = (first['lat'], first['lng'])
            rule += ' + 동률이라 계기번호 첫 건'
        else:
            rep = top[0][0]
            rule += ' + 다수 좌표'
        st['통합개소'] += 1
        st['규칙'][rule] += 1
        for x in grp:
            cur = (x['lat'], x['lng'])
            if cur != rep:
                st['이동거리'].append(round(_meters(cur, rep), 1))
                # ★대표 좌표를 **그대로 복사**한다. 반올림·재포맷 금지 —
                #   자릿수가 갈리는 순간 지도에서 다른 마커가 된다.
                x['lat'], x['lng'] = rep[0], rep[1]
                x['좌표통합'] = f'같은 지번 대표좌표로 통합 ({rule})'
                st['좌표변경'] += 1
    log(f'주소 정규화{" " + label if label else ""} — 접두 {st["접두정규화"]:,}건 ·'
        f' 좌표 통합 {st["통합개소"]:,}개소({st["좌표변경"]:,}계기)'
        + (f' · ★{COORD_MERGE_MAX_M}m 초과라 보류 {st["보류개소"]}개소'
           f'({st["보류계기"]}계기)' if st['보류개소'] else ''))
    if st['규칙']:
        log('  대표좌표 선택 규칙: ' + ' · '.join(f'{k} {v:,}' for k, v in st['규칙'].most_common()))
    return st


# ─── 제외축: 기설(이미 설치됨) · 계기교체됨 — 영준님 2026-09-21 ──────────────
# 현장이 불가사유·불가상세에 "이미 설치돼 있다" 고 적은 건. 우리가 또 갈 일이 없다.
# ★판정은 (불가사유+불가상세)를 **공백 제거해** 이어붙인 문자열로 한다 —
#   '6차 기설치' · 'LTE 기설치' 처럼 띄어쓰기 변형이 실제로 있다.
# ★**오타 변형까지 잡는다.** 고유문구 346종을 전수로 훑어 찾았다:
#   '기시설' 4건 · 'LTE기서치' 1건. 좁은 정규식이었으면 통째로 놓쳤을 것들이다.
# ★'기타cnu1차' 는 **빼지 않는다** — 씨앤유 계기 건이지 기설이 아니다(실측 18건, 0건 매칭).
GISUL_RE = re.compile(r'기설|기시설|기서치|긷설')
GISUL_EXACT = re.compile(r'^기타6차$')      # '6차기설치' 축약. 영준님 '6차' 지시
# 계기가 이미 교체된 건. ★B6(25년 청구 겹침)와 **축을 가른다** —
#   B6 는 '원장에 청구된 다른 계기가 있다' 는 외부 근거가 붙은 2조건 판정이고,
#   여기는 **현장 문구뿐**이다. 근거 강도가 다르니 나중에 되살릴 때 구분돼야 한다.
SWAPPED_RE = re.compile(r'계기교체|교체계기|>>')


def _flat_reason(x):
    return _re2.sub(r'\s+', '', f"{x.get('불가사유') or ''} {x.get('불가상세') or ''}")


def gisul_bad(rows):
    """[(row, 걸린 문구)] — 기설 계열 + '기타6차'"""
    out = []
    for x in rows:
        s = _flat_reason(x)
        mm = GISUL_RE.search(s) or GISUL_EXACT.match(s)
        if mm:
            out.append((x, mm.group(0)))
    return out


def swapped_bad(rows):
    """[(row, 걸린 문구)] — 계기교체됨"""
    out = []
    for x in rows:
        mm = SWAPPED_RE.search(_flat_reason(x))
        if mm:
            out.append((x, mm.group(0)))
    return out


# ─── 제외축: 25년 청구 겹침 (고객번호 경유) — 영준님 2026-09-21 ────────────
# 같은 고객번호에 25년에 **이미 청구된 다른 계기**가 있고, 현장도 불가상세에
# '교체·기설치' 라고 적은 건. 그 개소는 이미 해결돼 우리가 또 갈 일이 없다.
# ★둘 중 **하나만으로는 빼지 않는다.** 겹침만 있는 21건은 근거가 부족하다
#   (기계식 4 · 문잠김/주차 5 · 계기못찾음 8 · 기타 4) — 다른 계기가 청구됐을 뿐일 수 있다.
# ★가장 강한 증거는 **현장이 적은 번호가 원장 청구 계기와 글자까지 같은** 경우다
#   (37450092655 -> 79450047940 · 02450085783 -> 25450129899).
BILLED_SWAP_RE = re.compile(r'기설치|계기교체|계기변경|교체기설')
LEDGER_TABLE = '20260227다운로드_2025_03_24에서2026_0'
LEDGER_STATE_COL = 'col_15'      # ★엑셀 O열인데 헤더가 비어 이 이름으로 적재됐다


def billed_index():
    """고객번호 -> 상태=청구 인 계기 집합 (원장)"""
    import sqlite3
    con = sqlite3.connect(ROOT / 'data/ami.db')
    out = {}
    for cust, m, st in con.execute(
            f'SELECT 고객번호,계기번호,{LEDGER_STATE_COL} FROM "{LEDGER_TABLE}"'):
        if str(st or '').strip() != '청구':
            continue
        cu = B.norm_cust(cust)
        v = nm(m)
        if cu and v:
            out.setdefault(cu, set()).add(v)
    con.close()
    log(f'원장 청구 색인 — 고객번호 {len(out):,}')
    return out


def billed_overlap_bad(rows, idx=None):
    """반환 [(row, 근거dict)] — 겹침 AND 교체표현 둘 다일 때만."""
    idx = idx if idx is not None else billed_index()
    out = []
    for x in rows:
        cu = B.norm_cust(x.get('고객번호'))
        if not cu:
            continue
        others = sorted(v for v in idx.get(cu, ()) if v and v != nm(x.get('계기번호')))
        if not others:
            continue
        s = _re2.sub(r'\s+', '', f"{x.get('불가사유') or ''} {x.get('불가상세') or ''}")
        mm = BILLED_SWAP_RE.search(s)
        if not mm:
            continue
        out.append((x, {'청구계기': others, '표현': mm.group(0)}))
    return out


# ─── 제외축: S(표준형) 계기 (영준님 2026-09-20 "S타입 표준형이면 다 빼") ──────
# ★판정은 **계기타입 문자열**이다 — 타입코드가 아니다.
#   타입코드로 걸면 틀린다: 실측 37건이 코드 35(32) · 15(3) · 34(1) · 14(1) 로 흩어져 있고,
#   그 코드들은 다른 타입 계기도 함께 쓴다(코드와 타입은 1:1 이 아니다).
# ★표기가 흔들린다 — 우리 원장은 'S', 보강현황은 '표준형' 이다. 둘 다 잡는다.
#   ※'S' 로 **시작**하는 다른 타입이 있는지 전 데이터셋을 확인했다(없다). 그래서 정확 일치로 건다 —
#     부분일치로 걸면 나중에 'SMGW' 같은 값이 들어올 때 조용히 같이 빠진다.
STANDARD_TYPES = {'S', '표준형', 'S타입', '표준형계기'}
STANDARD_OUT = ROOT / 'research/S표준형제외_20260920.json'


def standard_type_bad(rows):
    """계기타입이 S(표준형)인 건. 반환 [(row, 타입원문)]"""
    out = []
    for r in rows:
        v = str(r.get('계기타입') or '').strip()
        if v.upper().replace(' ', '') in {x.upper() for x in STANDARD_TYPES}:
            out.append((r, v))
    return out


def standard_type_write(list_name, bad):
    """제외분 기록. 두 빌더가 따로 도니 자기 리스트 몫만 갈아끼운다."""
    prev = []
    if STANDARD_OUT.exists():
        try:
            prev = [x for x in json.loads(STANDARD_OUT.read_text())
                    if x.get('리스트') != list_name]
        except Exception:
            prev = []
    rows = [{'리스트': list_name, '계기번호': r.get('계기번호'),
             '타입코드': str(r.get('계기번호') or '')[2:4], '계기타입': v,
             '고객번호': r.get('고객번호'), '주소': r.get('주소'), '지사': r.get('지사'),
             # 되살리기용
             '도로명주소': r.get('도로명주소'), '변대주': r.get('변대주'),
             'DCUID': r.get('DCUID'), '최종시공일': r.get('최종시공일'),
             '불가사유': r.get('불가사유'), '불가상세': r.get('불가상세')}
            for r, v in bad]
    STANDARD_OUT.write_text(json.dumps(prev + rows, ensure_ascii=False, indent=1))


# ─── 제외축: 계기번호 오류 계열 (영준님 2026-09-20 "필터해") ─────────────────
# 불가사유·불가상세에 **현장이 '번호가 틀렸다' 고 적어 보낸** 건이다.
# ★판정은 (불가사유 + 불가상세)를 **공백 전부 제거해 이어붙인 문자열**로 한다 —
#   '계기번호 불일치' · '계기번호불일치' 처럼 띄어쓰기가 제각각이라 그대로 두면 절반을 놓친다.
# ★우선순위대로 **첫 매칭에서 멈춘다.** 한 건이 여러 문구를 갖고 있어도 한 유형으로만 센다.
# ★'주소불일치' 는 분류만 하고 **빼지 않는다** — 계기번호 문제가 아니라 주소가 틀린 것이라
#   주소만 맞으면 작업한다.
METER_ERR_RULES = [
    ('오계기',        re.compile(r'오계기')),
    ('계기번호오류',   re.compile(r'계기번호오류|계기번호.{0,4}오류|실계기.{0,6}오류')),
    ('각인번호오류',   re.compile(r'각인번호오류|각인.{0,4}오류')),
    ('계기번호불일치', re.compile(r'계기번호불일치|계기불일치|지도계기번호')),
    # ★오타·다른 표현까지 잡는다(영준님 2026-09-21 "비스무리한것도 다 서치해야해").
    #   첫 판 정규식이 '오계기' 는 잡고 '오게기'·'오계ㅊ' 같은 오타와
    #   '계기번호틀림/오입력/오타' 는 못 잡아 5건을 놓쳤다.
    ('계기번호오타표기', re.compile(r'오게기|오계ㅊ|계기번호틀림|계기번호오입력|계기번호오타')),
    ('주소불일치',     re.compile(r'주소불일치')),
]
METER_ERR_DROP = {'오계기', '계기번호오류', '각인번호오류', '계기번호불일치',
                  '계기번호오타표기'}
METER_ERR_OUT = ROOT / 'research/계기번호오류계열제외_20260920.json'
# 현장이 상세 칸에 적어 놓은 **실제 계기번호**. 11자리만 긁는다.
#   ★리스트를 이 번호로 고치지 않는다 — 담기만 한다(영준님). 추정으로 고치면 없는 계기를 만든다.
_M11 = re.compile(r'(?<![0-9])([0-9]{11})(?![0-9])')


def meter_err_kind(r):
    s = re.sub(r'\s+', '', f"{r.get('불가사유') or ''} {r.get('불가상세') or ''}")
    for name, rx in METER_ERR_RULES:
        if rx.search(s):
            return name
    return ''


_METER_FORM = re.compile(r'^[0-9A-Z]{2}[0-9]{9}$')
_field_hint_codes = None


def field_meter_hint(r, real_codes=None):
    """상세 칸에서 원본과 **다른** 11자리 번호를 뽑아 갈라 담는다.

    반환 = (계기번호 후보 문자열, 모뎀MAC 후보 문자열) — 없으면 ''.

    ★11자리만 긁으면 **모뎀 MAC 이 계기번호 칸에 섞인다**(실측 2026-09-20: 6건).
      현장이 '기설치 01230201260' 처럼 MAC 을 적어 보내기 때문이다. 게이트 둘을 건다:
        ① '012' 로 시작하면 계기번호가 아니라 **MAC** 이다 -> 따로 담는다.
           ★MAC 은 11·12 자리가 섞이니 zfill 금지 [[boranggi_mac_restore_and_amigo_wireless]].
        ② 계기 형태 법칙 통과 + **타입코드가 대장 실재 집합에 있을 때만** 계기번호로 담는다.
           집합은 meter_code_index() 가 대장에서 뽑아 쓰는 그것이다(하드코딩 금지).
      어느 쪽도 아니면 **담지 않는다.** 원문은 불가상세에 그대로 있으니 잃는 것이 없다
      (실측: 타입코드 72 인 84720704975 한 건이 이렇게 걸러진다).
    """
    global _field_hint_codes
    if real_codes is None:
        if _field_hint_codes is None:
            _field_hint_codes = meter_code_index()[0]
        real_codes = _field_hint_codes
    s = f"{r.get('불가사유') or ''} {r.get('불가상세') or ''}"
    me = str(r.get('계기번호') or '').strip()
    meters, macs = [], []
    for x in dict.fromkeys(_M11.findall(s)):
        if x == me:
            continue
        if x.startswith('012'):
            macs.append(x)
        elif _METER_FORM.match(x) and x[2:4] in real_codes:
            meters.append(x)
    return ' / '.join(meters), ' / '.join(macs)


def meter_err_bad(rows):
    """제외 대상 [(row, 유형)]. 주소불일치는 빼지 않으므로 여기 안 들어온다."""
    return [(r, k) for r in rows
            if (k := meter_err_kind(r)) in METER_ERR_DROP]


def meter_err_write(list_name, bad):
    prev = []
    if METER_ERR_OUT.exists():
        try:
            prev = [x for x in json.loads(METER_ERR_OUT.read_text())
                    if x.get('리스트') != list_name]
        except Exception:
            prev = []
    rows = [{'리스트': list_name, '유형': k, '계기번호': r.get('계기번호'),
             '현장계기번호_추정': field_meter_hint(r)[0],
             '현장모뎀MAC_추정': field_meter_hint(r)[1],
             '고객번호': r.get('고객번호'), '주소': r.get('주소'), '지사': r.get('지사'),
             '불가사유': r.get('불가사유'), '불가상세': r.get('불가상세'),
             # 되살리기용
             '도로명주소': r.get('도로명주소'), '변대주': r.get('변대주'),
             'DCUID': r.get('DCUID'), '계기타입': r.get('계기타입')}
            for r, k in bad]
    METER_ERR_OUT.write_text(json.dumps(prev + rows, ensure_ascii=False, indent=1))


# 원장 변대주번호 칸의 **미입력 표기** — 전산화번호가 아니다. 디테일에도 싣지 않는다.
LEDGER_NO_EMPTY = {'LTEDCUSU', 'LTEDCU', 'NONE', 'NULL', '-'}

VIA_CUST_DROP_KINDS = ('신설',)
VIA_CUST_OUT = ROOT / 'research/미청구_고객번호경유_26년신설제외_20260920.json'


def via_cust_write(list_name, drop, keep):
    """제외분 기록. 두 빌더가 따로 도니 **자기 리스트 몫만 갈아끼우고 남은 건 보존**한다."""
    prev = []
    if VIA_CUST_OUT.exists():
        try:
            prev = [x for x in json.loads(VIA_CUST_OUT.read_text())
                    if x.get('리스트') != list_name]
        except Exception:
            prev = []
    def row(r, ev, act):
        return {'리스트': list_name, '처리': act,
                '계기번호': r.get('계기번호'), '고객번호': r.get('고객번호'),
                'awms계기': ev['awms계기'], '작업일': ev['작업일'],
                '작업구분': ev['작업구분'], 'MAC': ev['MAC'],
                '주소': r.get('주소'), '지사': r.get('지사'),
                # 되살리기용 — 원본 레코드의 주요 필드
                '변대주': r.get('변대주'), '변대주번호': r.get('변대주번호'),
                '모뎀MAC': r.get('모뎀MAC'), '최종시공일': r.get('최종시공일')}
    out = prev + [row(r, ev, '제외') for r, ev in drop] \
               + [row(r, ev, '유지(기설 — 25년 모뎀에 계기 추가)') for r, ev in keep]
    VIA_CUST_OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1))
    return len(out)


def via_cust_26_index():
    """(고객번호 -> 철거계기 집합, awms 계기 -> (작업일, 작업구분, MAC, 지사))"""
    import sqlite3
    from collections import defaultdict
    con = sqlite3.connect(ROOT / 'data/ami.db')
    c = con.cursor()
    bridge = defaultdict(set)
    for cust, m in c.execute('SELECT 고객번호,계기번호 FROM boranggi'):
        cu, v = B.norm_cust(cust), nm(m)
        if cu and v:
            bridge[cu].add(v)
    aw = {}
    for m, day, kind, mac, jisa in c.execute(
            'SELECT 계기번호_norm,작업일자,작업구분,기존모뎀MAC,지사 FROM modem_work_all'):
        if m and m not in aw:
            aw[m] = (day, kind, mac, jisa)
    con.close()
    log(f'고객번호경유 색인 — 다리(고객번호) {len(bridge):,} · awms 고유계기 {len(aw):,}')
    return bridge, aw


def via_cust_26_hits(rows, bridge=None, aw=None):
    """rows(레코드 리스트) 중 고객번호 경유로 26년 시공이 확인된 건.

    반환 = (제외 대상 [(row, 근거)], 유지 [(row, 근거)]) — 유지는 기설이라 **빼지 않는다**.
    """
    if bridge is None or aw is None:
        bridge, aw = via_cust_26_index()
    drop, keep = [], []
    for r in rows:
        me, cu = nm(r.get('계기번호')), B.norm_cust(r.get('고객번호'))
        if not cu or me in aw:          # 계기번호로 직접 걸리는 건 다른 축이 잡는다
            continue
        for other in sorted(bridge.get(cu, ())):
            if other == me or other not in aw:
                continue
            day, kind, mac, jisa = aw[other]
            ev = {'awms계기': other, '작업일': day, '작업구분': kind, 'MAC': mac, 'awms지사': jisa}
            (drop if kind in VIA_CUST_DROP_KINDS else keep).append((r, ev))
            break
    return drop, keep


def master_only_index():
    """(계기 -> 마스터로 있는 MAC 집합, 슬레이브가 전부 '청구' 인 MAC, 슬레이브가 있는 MAC)

    ★상태(청구/미청구)는 원장에만 있다 — DB 원장 테이블의 col_15 다(엑셀 O열인데 헤더가 비어
      그 이름으로 적재됐다. LEDGER_STATE_COL 과 같은 열이다).
    ★snapshot 은 미청구2 판으로 고정한다 — 두 판이 한 테이블에 같이 들어 있어(575,720행)
      안 거르면 같은 행을 두 번 센다. 집합 연산이라 결론은 같지만 로그 수치가 두 배로 보인다.
    ★MAC 이 빈 행은 함체를 특정할 수 없으므로 건너뛴다.
    """
    import sqlite3
    from collections import defaultdict
    con = sqlite3.connect(ROOT / 'data/ami.db')
    master_of = defaultdict(set)
    sl_all_billed, sl_any = defaultdict(lambda: True), set()
    for m, mac, ms, st in con.execute(
            f'SELECT 계기번호,mac_norm,"M/S",{LEDGER_STATE_COL} FROM "{LEDGER_TABLE}"'
            " WHERE snapshot='20260917-미청구2'"):
        mk = str(mac or '').strip().upper()
        if not mk or mk in ('NAN', 'NONE'):
            continue
        role, state, v = str(ms or '').strip(), str(st or '').strip(), nm(m)
        if role.startswith('마스터'):
            if v:
                master_of[v].add(mk)
        elif role.startswith('슬레이브'):
            sl_any.add(mk)
            if state != '청구':
                sl_all_billed[mk] = False
    con.close()
    ok = {k for k in sl_any if sl_all_billed[k]}
    log(f'마스터단독 색인 — 마스터 계기 {len(master_of):,} ·'
        f' 슬레이브 있는 함체 {len(sl_any):,} (그중 전건 청구 {len(ok):,})')
    return master_of, ok, sl_any


def master_only_unbilled(rows, idx=None):
    """마스터만 미청구로 남고 같은 함체 슬레이브가 전부 청구인 건 (영준님 2026-09-22).

    반환 [(row, 근거dict)].

    왜 빼나 — **청구는 모뎀(함체) 단위로 움직인다.** 슬레이브가 전부 청구된 함체라면 그
      함체는 이미 청구가 끝난 것이고, 남은 마스터 한 건은 모뎀을 새로 시설해도 청구에
      올라오지 않는다(영준님 2026-09-22 "얘는 청구 못하는 것으로 마무리해야 해").
      실측 표본 01254428954 — 마스터 1건 미청구 · 슬레이브 8건 전부 청구, 9건 모두
      2026-01-13 16:40~16:42 에 연달아 시공된 한 함체였다.
    ★한 계기가 여러 함체에 마스터로 걸릴 수 있다(PLC MAC 으로 시공 -> 신호미약 -> LTE MAC
      으로 재시공하면 원장에 두 MAC 이 다 남는다). 그때는 **모든 함체에서 조건이 맞을 때만**
      뺀다 — 한 함체만 보고 빼면 근거가 갈린 건까지 쓸려 나간다
      (실측 2026-09-22: 엇갈리는 건이 미청구 767 · 불가 1).
    ★슬레이브가 없는 함체(마스터 단독)는 판정에서 뺀다 — 비교할 짝이 없다.
    """
    master_of, ok, sl_any = idx if idx is not None else master_only_index()
    out = []
    for x in rows:
        v = nm(x.get('계기번호'))
        rel = [k for k in master_of.get(v, ()) if k in sl_any]
        if not rel or not all(k in ok for k in rel):
            continue
        out.append((x, {'함체': sorted(rel)}))
    return out


def bulga26_hits(rows):
    """26년 불가(bulga_work_all)에 계기번호가 직접 있는 건 (영준님 2026-09-22).

    26년에 현장이 가서 불가를 친 곳이다 — 25년 리스트로 또 보내면 같은 헛걸음을 반복한다.
    ★계기번호 직접 매칭만 쓴다. 뒤 9자리 매칭은 **쓰지 않는다** — 앞 2자리는 제조·연도
      코드라 뒤 9자리가 우연히 같은 별개 계기가 흔하다(2026-09-22 실측: 266건 중 212건이
      지사까지 달랐다. 그대로 썼으면 212건을 잘못 뺐다).
    """
    import sqlite3
    con = sqlite3.connect(ROOT / 'data/ami.db')
    bw = {}
    for m, s1, s2, d in con.execute(
            'SELECT 계기번호_norm,`불가,철거사유`,`불가,철거상세사유`,작업일자 FROM bulga_work_all'):
        if m:
            bw.setdefault(nm(m), (str(s1 or ''), str(s2 or ''), str(d or '')))
    con.close()
    out = []
    for x in rows:
        got = bw.get(nm(x.get('계기번호')))
        if got:
            out.append((x, {'불가사유': got[0], '불가상세': got[1], '작업일': got[2][:10]}))
    return out


def mac_box_26_hits(rows):
    """모뎀 MAC 이 같은 함체가 26년에 시공된 건 (영준님 2026-09-22 "워크에 있는 것들").

    반환 (제외 [(row, ev)], 유지 [(row, ev)]).

    계기번호가 어긋나 M3(직접 매칭)를 빠져나가는 건을 **함체 단위로** 잡는다. 실측 표본:
      우이동 47-7 MAC 01249849705 — awms 8건 시공(2026-09-08) 중 3건이 앞 2자리가 어긋나
      미청구에 남았고, 우희근 반장이 2026-09-22 에 같은 개소로 다시 가 불가를 쳤다.
    ★같은 지사일 때만 본다 — MAC 은 재사용되므로 지사가 다르면 남의 함체다.
    ★그 MAC 의 26년 모뎀워크 기록이 **전부 '기설'이면 빼지 않는다.**

    ★★2026-09-23 축을 **크게 좁혔다**(영준님). MAC 이 같다는 것만으로는 뺄 수 없다:
      ① 슬레이브는 모뎀을 갈지 않는다. LP 가 붙어 있으면 물리 작업 없이 앱만 쓰는데,
         그때 **마스터를 '기설'로 잡고 슬레이브를 '신설'로 붙인다**(영준님). 그래서 한 함체에
         기설·신설이 같이 찍힌다. 우리 미청구 슬레이브가 그 '신설' 목록에 **없다면 아직
         앱 작성이 안 된 것**이고, 그게 바로 우리가 할 일이다 — 빼면 안 된다.
      ② 실측 2026-09-23: 이 축에 걸린 121건 중 116건이 슬레이브였고, 함체 마스터 41개는
         **전부 기설**(신설 마스터 0개)이었다. 모뎀은 그대로 있다는 뜻이다.
      ③ MAC 은 재사용된다. 주소를 맞춰 보니 17건이 다른 개소였다
         (자양동 841-5 ↔ 뚝섬로28길 27 · 혜화로6길 20-3 ↔ 필운대로10길 18-8).
      그래서 **계기번호 오타가 확정된 건에만** 건다 — 같은 함체의 26년 모뎀워크 계기 중
      **뒤 9자리가 우리 계기와 같은 것**이 있을 때. 앞 2자리만 어긋난 것은 앱 입력 오타다
      (우이동 47-7 우희근 반장 3건 · 신당동 안병삼 1건, 실제로 9/22 헛걸음이 났다).
    """
    import sqlite3
    from collections import defaultdict
    con = sqlite3.connect(ROOT / 'data/ami.db')
    direct, box = set(), defaultdict(list)
    for m, mac, ji, gu, day in con.execute(
            'SELECT 계기번호_norm,mac_norm,지사,작업구분,작업일자 FROM modem_work_all'):
        if m:
            direct.add(nm(m))
        if mac:
            box[str(mac).strip().upper()].append((str(ji or ''), str(gu or ''), str(day or ''), nm(m)))
    con.close()
    drop, keep = [], []
    for x in rows:
        me = nm(x.get('계기번호'))
        if me in direct:            # 계기번호로 직접 걸리는 건 M3 가 이미 가져갔다
            continue
        mac = str(x.get('모뎀MAC') or '').strip().upper().replace('-', '')
        cand = [t for t in box.get(mac, ()) if t[0] == str(x.get('지사') or '')]
        if not cand:
            continue
        # ★뒤 9자리가 같은 모뎀워크 계기가 있을 때만 = 앞 2자리 오타가 확정된 건
        tail = me[-9:] if len(me) >= 9 else ''
        same9 = sorted({t[3] for t in cand if tail and t[3][-9:] == tail and t[3] != me})
        ev = {'MAC': mac, '모뎀워크건수': len(cand),
              '오타대응계기': same9,
              '작업일': min(t[2] for t in cand)[:10],
              '작업구분': sorted({t[1] for t in cand})}
        if same9 and not all(t[1] == '기설' for t in cand):
            drop.append((x, ev))
        else:
            keep.append((x, ev))
    return drop, keep


def swapped_billed_hits(rows):
    """계기가 교체되고 **새 계기가 청구까지 끝난** 건 (영준님 2026-09-22).

    같은 고객번호로 나중에 시공된 다른 계기가 원장에서 '청구' 이고, 원장 비고에
    '계기교체' 표기가 있을 때만 뺀다.

    ★시간 순서만으로는 판정하지 않는다 — 그 축(M6/B9)은 2026-09-21 에 폐기됐다.
      원장 시공일은 **앱 작성 시각**이라 선후를 뜻하지 않기 때문이다. 여기서 쓰는 근거는
      순서가 아니라 원장이 스스로 적은 '계기교체' 라는 **표기**다.
    ★계기↔고객번호 다리는 원장·작업중·boranggi 를 **합쳐서** 만든다. 원장 테이블은
      고객번호가 32% 비어 있어 한쪽만 쓰면 매칭이 절반으로 깎인다
      (2026-09-22 실측: 다리 183,855 -> 396,428, 잡히는 건 52 -> 95).
    """
    import sqlite3
    from collections import defaultdict
    con = sqlite3.connect(ROOT / 'data/ami.db')
    cur, SNAP = con.cursor(), '20260917-미청구2'

    def z10(v):
        s = ''.join(ch for ch in str(v or '') if ch.isdigit())
        return s.zfill(10) if s else ''

    cust = {}
    for q in (f'SELECT 계기번호_norm,고객번호 FROM "{LEDGER_TABLE}" WHERE snapshot=?',
              'SELECT 계기번호_norm,고객번호 FROM "작업중" WHERE snapshot=?'):
        for m, cu in cur.execute(q, (SNAP,)):
            cu = z10(cu)
            if m and cu:
                cust.setdefault(nm(m), cu)
    for m, cu in cur.execute('SELECT 계기번호_norm,고객번호 FROM boranggi'):
        cu = z10(cu)
        if m and cu:
            cust.setdefault(nm(m), cu)

    by = defaultdict(list)
    for m, d, st, b1, b2 in cur.execute(
            f'SELECT 계기번호_norm,시공일,{LEDGER_STATE_COL},비고1,비고2 FROM "{LEDGER_TABLE}"'
            ' WHERE snapshot=?', (SNAP,)):
        v = nm(m)
        cu = cust.get(v)
        if cu:
            by[cu].append((str(d or ''), v, str(st or ''), str(b1 or ''), str(b2 or '')))
    con.close()

    out = []
    for x in rows:
        me = nm(x.get('계기번호'))
        cu = z10(x.get('고객번호')) or cust.get(me, '')
        if not cu:
            continue
        g = by.get(cu, [])
        mine = [t for t in g if t[1] == me]
        if not mine:
            continue
        last = max(t[0] for t in mine)
        others = [t for t in g if t[1] != me and t[2] == '청구' and t[0] > last]
        if not others:
            continue
        memo = [f'{t[3]}/{t[4]}' for t in others + mine if t[3] or t[4]]
        if not any('계기교체' in s.replace(' ', '') for s in memo):
            continue
        out.append((x, {'새계기': sorted({t[1] for t in others})[:3],
                        '새계기시공': min(t[0] for t in others)[:8],
                        '고객번호': cu, '비고': memo[:2]}))
    return out


def fill_cust_by_meter(rows):
    """고객번호가 빈 건을 **계기번호로** 채운다 (영준님 2026-09-23 "채워").

    ★같은 계기의 다른 기록을 읽는 것이다 — MAC 으로 함체의 남의 계기 값을 가져오는 것과
      다르다(그건 2026-09-23 오전에 걷어낸 오염이다). 고객번호는 계약 단위라 함체를
      타고 넘으면 안 되지만, **같은 계기번호의 다른 레코드**는 같은 계약이다.
    ★값이 **하나로 확정될 때만** 채운다. 계기번호가 재사용돼 고객번호가 둘 이상이면
      비워 둔다(실측 2026-09-23: 1,415건 중 충돌 1건 — 79190675146 우이동 123-12).
    ★무효 고객번호(0000000000 처럼 한 글자 반복)는 값으로 치지 않는다.
    출처는 `고객번호출처` 에 남긴다.
    """
    import sqlite3
    from collections import defaultdict
    con = sqlite3.connect(ROOT / 'data/ami.db')
    cur, SNAP = con.cursor(), '20260917-미청구2'

    def z10(v):
        s = ''.join(ch for ch in str(v or '') if ch.isdigit())
        return s.zfill(10) if s else ''

    def ok(cu):
        return bool(cu) and len(set(cu)) > 1

    cand = defaultdict(lambda: defaultdict(set))
    for src, q in (('원장', f'SELECT 계기번호_norm,고객번호 FROM "{LEDGER_TABLE}" WHERE snapshot=?'),
                   ('작업중', 'SELECT 계기번호_norm,고객번호 FROM "작업중" WHERE snapshot=?')):
        for m, cu in cur.execute(q, (SNAP,)):
            cu = z10(cu)
            if m and ok(cu):
                cand[nm(m)][src].add(cu)
    for m, cu in cur.execute('SELECT 계기번호_norm,고객번호 FROM boranggi'):
        cu = z10(cu)
        if m and ok(cu):
            cand[nm(m)]['보강현황'].add(cu)
    con.close()

    filled, conflict, miss = 0, [], 0
    for x in rows:
        if ok(z10(x.get('고객번호'))):
            continue
        d = cand.get(nm(x.get('계기번호')))
        if not d:
            miss += 1
            continue
        vals = set().union(*d.values())
        if len(vals) != 1:
            conflict.append((x.get('계기번호'), {k: sorted(v) for k, v in d.items()}))
            continue
        x['고객번호'] = next(iter(vals))
        x['고객번호출처'] = '계기번호/' + '+'.join(sorted(d))
        filled += 1
    log(f'고객번호 채움 — {filled:,}건 · 충돌(비워 둠) {len(conflict)} · 소스 없음 {miss:,}')
    if conflict:
        (ROOT / 'research/고객번호_충돌_20260923.json').write_text(
            json.dumps([{'계기번호': m, '후보': d} for m, d in conflict], ensure_ascii=False, indent=1))
    return filled


def via_cust_done_hits(rows):
    """고객번호로 같은 계약을 찾아, 그 계약의 **다른 계기**가 이미 끝났으면 뺀다.

    영준님 2026-09-23 "고객번호로 찾으면 되잖아 / 고객번호 > 26 과 청구됨" (OR 조건).
    끝난 근거는 둘 중 하나:
      (A) 그 계기가 26공사 모뎀시공리스트에 있다 (★기설은 제외 — 기존 모뎀에 계기만
          추가한 것이라 우리가 갈아야 할 모뎀이 남는다)
      (B) 그 계기가 원장에서 '청구' 상태다

    왜 고객번호인가 — 계기는 교체되면 번호가 바뀌지만 **고객번호는 계약에 붙어 변하지
    않는다**([[ledger_match_key_rule]]). 계기교체로 번호만 달라진 건을 잡는 유일한 키다.
    실측 표본 02450083809(답십리동 487-18) — 같은 고객번호 0117298307 의 67450087095 가
    2025-11-28 에 청구됐고 MAC 까지 같다. 원장 비고에 '계기교체' 표기가 없어 C7 은 놓쳤다.

    ★시간 순서는 보지 않는다(2026-09-21 에 M6/B9 를 그 이유로 폐기했다). 근거는 순서가
      아니라 '같은 계약에 끝난 계기가 있다' 는 사실이다.
    ★무효 고객번호(0000000000 처럼 한 글자 반복)는 키로 쓰지 않는다 — 그걸로 묶으면
      남의 계약이 통째로 붙는다.
    ★계기↔고객 다리는 원장·작업중·boranggi 를 합쳐 만든다(원장만 쓰면 32% 가 빈다).
    ★2026-09-29 다리를 더 넓혔다(영준님 승인) — `작업중.고객번호_2` 와 **불가 원장**을
      추가했다. 한전 파일에 고객번호 열이 둘 있는 판이 있고(CLAUDE.md coalesce 조항),
      불가 원장은 고객번호 채움률이 99%(10,906/11,015)라 미청구(74%)보다 좋다.
      실측: 이 두 소스를 넣지 않아 미청구에서 9건을 놓치고 있었다.
    """
    import sqlite3
    from collections import defaultdict
    con = sqlite3.connect(ROOT / 'data/ami.db')
    cur, SNAP = con.cursor(), '20260917-미청구2'

    def z10(v):
        s = ''.join(ch for ch in str(v or '') if ch.isdigit())
        return s.zfill(10) if s else ''

    def ok(cu):
        return bool(cu) and len(set(cu)) > 1          # 0000000000 같은 것 배제

    # ★다리는 계기 -> 고객번호 **집합**이다(2026-09-29 수정).
    #   전에는 계기당 하나만(`setdefault`) 담아서, **형제 계기가 다른 고객번호로 등록되면
    #   `fam` 이 갈려 영원히 못 찾았다.** 실측 3건 — 02250023534(고객 0124412787)의 형제
    #   02530077027 은 원장에 0105063868 로 들어가 있어 같은 계약인데 이어지지 않았다.
    #   한 계기에 고객번호가 둘 붙는 것은 계약 변경이거나 판별 표기 차이이고, **어느
    #   쪽이든 같은 개소**다. 형제 판정에는 전부 쓰고, 근거 문구에 이은 고객번호를 남긴다.
    cust = defaultdict(set)
    for q, p in ((f'SELECT 계기번호_norm,고객번호 FROM "{LEDGER_TABLE}" WHERE snapshot=?', (SNAP,)),
                 ('SELECT 계기번호_norm,고객번호 FROM "작업중" WHERE snapshot=?', (SNAP,)),
                 ('SELECT 계기번호_norm,고객번호_2 FROM "작업중" WHERE snapshot=?', (SNAP,)),
                 ('SELECT 계기번호_norm,고객번호 FROM boranggi', ()),
                 ('SELECT 계기번호_norm,고객번호 FROM "25년_보강_불가__sheet1"', ())):
        try:
            for m, cu in cur.execute(q, p):
                cu = z10(cu)
                if m and ok(cu):
                    cust[nm(m)].add(cu)
        except sqlite3.OperationalError as e:
            log(f'  [다리] 건너뜀: {e}')          # 열·테이블이 없는 판이면 조용히 지나간다

    mw = {}
    for m, gu, d in cur.execute('SELECT 계기번호_norm,작업구분,작업일자 FROM modem_work_all'):
        if m:
            mw.setdefault(nm(m), (str(gu or ''), str(d or '')[:10]))
    st = {}
    for m, s in cur.execute(f'SELECT 계기번호_norm,{LEDGER_STATE_COL} FROM "{LEDGER_TABLE}"'
                            ' WHERE snapshot=?', (SNAP,)):
        if m:
            st.setdefault(nm(m), str(s or ''))
    con.close()

    fam = defaultdict(set)
    for m, cus in cust.items():
        for cu in cus:
            fam[cu].add(m)

    out = []
    for x in rows:
        me = nm(x.get('계기번호'))
        # 데이터셋에 실린 고객번호 + 다리가 아는 것 전부를 후보로 쓴다.
        mine = set(cust.get(me, ()))
        own = z10(x.get('고객번호'))
        if ok(own):
            mine.add(own)
        if not mine:
            continue
        others, via = set(), {}
        for cu in mine:
            for o in fam.get(cu, ()):
                if o == me:
                    continue
                others.add(o)
                via.setdefault(o, cu)
        a = [o for o in others if o in mw and mw[o][0] != '기설']
        b = [o for o in others if st.get(o) == '청구']
        if not a and not b:
            continue
        out.append((x, {'고객번호': via.get((sorted(b) or sorted(a))[0], sorted(mine)[0]),
                        '고객번호후보': sorted(mine)[:3],
                        '26공사계기': [f'{o}({mw[o][0]} {mw[o][1]})' for o in sorted(a)[:3]],
                        '청구계기': sorted(b)[:3]}))
    return out


def build_resweep_index():
    """[(출처명, by_cust, by_mac)] — 우선순위 순(먼저 온 것이 이긴다)."""
    import sqlite3
    con = sqlite3.connect(ROOT / 'data/ami.db')
    c = con.cursor()
    out = []

    snaps = [r[0] for r in c.execute(
        'SELECT DISTINCT snapshot FROM boranggi ORDER BY snapshot DESC')]
    for sn in snaps:
        bc, bm = {}, {}
        for (cust, ipju, apt, sangho, cls, fault, chim, chim2,
             did, did2, bdju, road, mac, mac2) in c.execute(
                'SELECT 고객번호,인입주,공동주택명,상호명,계약종별,"DCU 장애여부",'
                '검침방법,검침방법_2,"DCU ID","DCU ID_2",변대주,도로명,'
                '"모뎀 MAC","모뎀 MAC_2" FROM boranggi WHERE snapshot=?', (sn,)):
            d10 = B.norm_dcuid(did2) or B.norm_dcuid(did)
            rec = {'인입주': blank(ipju), '공동주택명': blank(apt), '상호': blank(sangho),
                   '계약종별': blank(cls),
                   '검침방법': blank(chim2) or blank(chim),
                   'DCUID': d10, '변대주': blank(bdju),
                   # ★변대주번호를 DCU ID 앞 8자리로 만들지 않는다(축 넘기 금지).
                   #   boranggi 에는 변대주번호 열이 없으므로 여기서는 채우지 않는다.
                   '도로명주소': blank(road)}
            rec = {k: v for k, v in rec.items() if v}
            if not rec:
                continue
            cu = B.norm_cust(cust)
            if cu:
                bc.setdefault(cu, rec)
            for mm in (B.norm_mac(mac2), B.norm_mac(mac)):
                if mm:
                    bm.setdefault(mm, rec)
        out.append((f'boranggi:{sn}', bc, bm))

    # site-data(실효) — 같은 스키마 계열이라 필드가 그대로 맞는다
    sc, sm = {}, {}
    sd = ROOT / 'data/site-data.json'
    if sd.exists():
        for x in json.loads(sd.read_text()):
            rec = {'인입주': blank(x.get('인입주')), '공동주택명': blank(x.get('공동주택명')),
                   '상호': blank(x.get('상호')), '계약종별': blank(x.get('계약종별')),
                   'DCUID': B.norm_dcuid(x.get('DCUID')), '변대주': blank(x.get('변대주')),
                   '검침방법': blank(x.get('검침방법')),
                   '도로명주소': blank(x.get('도로명주소'))}
            # ★site-data 에도 변대주번호 열이 없다. DCUID 앞 8자리로 만들지 않는다(축 넘기 금지)
            rec = {k: v for k, v in rec.items() if v}
            if not rec:
                continue
            cu = B.norm_cust(x.get('고객번호'))
            if cu:
                sc.setdefault(cu, rec)
            mm = B.norm_mac(x.get('모뎀MAC'))
            if mm:
                sm.setdefault(mm, rec)
        out.append(('site-data', sc, sm))

    # jongno_jungong — 계약번호=고객번호. 주소만 있고 MAC 은 없다
    jc = {}
    for cust, addr in c.execute('SELECT 계약번호,주소 FROM jongno_jungong'):
        cu = B.norm_cust(cust)
        a = blank(addr)
        if cu and a:
            jc.setdefault(cu, {'도로명주소': a} if ROAD_RE.search(a) else {})
    jc = {k: v for k, v in jc.items() if v}
    out.append(('jongno_jungong', jc, {}))

    con.close()
    log('재보강 색인: ' + ' · '.join(
        f'{n}(고객 {len(a):,}/MAC {len(b):,})' for n, a, b in out))
    return out


def build_dcu_index():
    import sqlite3
    con = sqlite3.connect(ROOT / 'data/ami.db')
    by_no, by_id = {}, {}
    for did, no, nmz, line, fault in con.execute(
            'SELECT "DCU ID",변대주번호,변대주명,회선상태,장애여부 FROM dcu_all'):
        d10, n8 = B.norm_dcuid(did), B.norm_bdju_no(no)
        rec = {'DCUID': d10, '변대주번호': n8, '변대주': blank(nmz),
               'DCU회선상태': blank(line)}
        rec = {k: v for k, v in rec.items() if v}
        if n8:
            by_no.setdefault(n8, rec)
        if d10:
            by_id.setdefault(d10, rec)
    con.close()
    return by_no, by_id


def resweep(rows, idx, dcu_no, dcu_id):
    """전수 재보강. 반환 = (채운 건수 Counter, 대안 건수 Counter)"""
    filled, alt = Counter(), Counter()
    for x in rows:
        # ★보강 키는 **고객번호 하나뿐이다**(영준님 2026-09-23 "고객번호로만").
        #   MAC 폴백은 폐지했다 — 한 모뎀(함체)에 여러 계약의 계기가 물리므로 MAC 으로 맞추면
        #   **남의 계약 값을 물려받는다.** 실측 2026-09-23: MAC 01248584738 함체에서
        #   Amigo 계기(45530076578)의 고객번호가 3상 계기(26450248477·74450004520)로 옮겨붙었고,
        #   그 틀린 고객번호를 키로 상호·공동주택명·인입주·검침방법까지 2차 오염됐다.
        #   전체 135개 고객번호 / 374계기가 이렇게 겹쳤다(한 고객번호에 최대 11계기).
        #   고객번호는 계약에 붙는 값이고 상호·공동주택명도 개소 단위다 — 함체를 타고 넘지 않는다.
        cu = B.norm_cust(x.get('고객번호'))
        for src, by_cust, _by_mac_unused in idx:
            rec, how = None, ''
            if cu and cu in by_cust:
                rec, how = by_cust[cu], '고객번호'
            if not rec:
                continue
            for f in RESWEEP_FIELDS:
                v = rec.get(f)
                if not v:
                    continue
                cur = x.get(f) or ''
                if not cur:
                    x[f] = v
                    x[f + '출처'] = f'{src}/{how}'
                    filled[f] += 1
                elif _norm_cmp(cur) != _norm_cmp(v) and not x.get(f + '_대안'):
                    # ★덮지 않는다. 다른 값이 있다는 사실만 남긴다(판정은 나중에)
                    x[f + '_대안'] = v
                    x[f + '_대안출처'] = f'{src}/{how}'
                    alt[f] += 1
        # dcu_all — 변대주번호/DCUID 로 (계기번호 안 쓴다)
        d = dcu_no.get(x.get('변대주번호') or '') or dcu_id.get(x.get('DCUID') or '')
        dsrc = ('dcu_all/변대주번호' if dcu_no.get(x.get('변대주번호') or '')
                else ('dcu_all/DCUID' if dcu_id.get(x.get('DCUID') or '') else ''))
        if d:
            for f in ('DCUID', '변대주번호', '변대주'):
                v = d.get(f)
                if not v:
                    continue
                cur = x.get(f) or ''
                if not cur:
                    x[f] = v
                    x[f + '출처'] = dsrc
                    filled[f] += 1
                elif _norm_cmp(cur) != _norm_cmp(v) and not x.get(f + '_대안'):
                    x[f + '_대안'] = v
                    x[f + '_대안출처'] = dsrc
                    alt[f] += 1
    return filled, alt


def multi_box_stats(map_rows):
    """한 주소 함체 2개 이상 — 무엇으로 갈라지나."""
    import collections as _c
    by = _c.defaultdict(list)
    for x in map_rows:
        by[x['주소']].append(x)
    multi = {a: v for a, v in by.items() if len({y['모뎀MAC'] for y in v if y['모뎀MAC']}) > 1}
    tot = sum(len(v) for v in multi.values())
    per = {}
    for f in ('공동주택명', '상호', '비고1', '비고2', '인입주'):
        per[f] = sum(len(v) for v in multi.values()
                     if len({y.get(f, '') for y in v if y.get(f)}) > 1)
    combo = sum(len(v) for v in multi.values()
                if len({(y.get('공동주택명', ''), y.get('상호', ''), y.get('비고1', ''),
                         y.get('인입주', '')) for y in v}) > 1)
    return len(multi), tot, per, combo


# ─── 변대주 3축 교정 (영준님 2026-09-20) ────────────────────────────────────
# "변대주명 매칭 · 전산화번호 매칭 · DCUID 매칭 — 끼리끼리 해야만 한다."
#   한전 회신을 붙일 때 전산화번호를 **이름 칸에도 복사**해 NG 1,555건이 났다.
#   형태로 판정해 제자리에 넣고, 이름은 dcu_master 에서 **조회해서만** 채운다.
# ★DCUID 앞 8자리 = 전산화번호 는 대장 19,007건 예외 0 인 **계산**이라 유도해도 된다.
#   (조회와 다르다 — 계산은 입력만 맞으면 결과가 결정된다)
#   단 원장 번호와 어긋나면 **원장을 남기고** 파생은 `_대안` 으로만 둔다.
import re as _re2

_NAME_RE = _re2.compile(r'[가-힣]')
_NUM8_RE = _re2.compile(r'^[0-9A-Z]{8}$')
_DCU10_RE = _re2.compile(r'^[0-9A-Z]{10}$')


def _kind(v):
    s = str(v or '').strip().upper()
    if not s:
        return None
    if _NAME_RE.search(s):
        return 'name'
    if _DCU10_RE.match(s):
        return 'dcu'
    if _NUM8_RE.match(s):
        return 'num'
    return 'junk'


def load_dcu_master():
    import sqlite3
    con = sqlite3.connect(ROOT / 'data/ami.db')
    by_id, by_no, by_name = {}, {}, {}
    for did, no, nmz, comm, line, verdict, cha in con.execute(
            'SELECT DCU_ID,변대주번호,변대주명,인입망통신방식,회선상태,철거판정,차수'
            ' FROM dcu_master'):
        rec = {'DCU_ID': (did or '').strip(), '변대주번호': (no or '').strip(),
               '변대주명': (nmz or '').strip(), 'DCU통신방식': (comm or '').strip(),
               '회선상태': (line or '').strip(), '철거판정': (verdict or '').strip(),
               'DCU차수': (cha or '').strip()}
        if rec['DCU_ID']:
            by_id.setdefault(rec['DCU_ID'], rec)
        if rec['변대주번호']:
            by_no.setdefault(rec['변대주번호'], rec)
        if rec['변대주명']:
            # ★이름 비교는 공백만 제거(대장 고유 18,993, 충돌 0). 저장은 원문 그대로.
            by_name.setdefault(_re2.sub(r'\s+', '', rec['변대주명']).upper(), rec)
    con.close()
    log(f'dcu_master 색인 — DCUID {len(by_id):,} · 번호 {len(by_no):,} · 이름 {len(by_name):,}')
    return by_id, by_no, by_name


def fix_bdju(rows, by_id, by_no, by_name):
    """3축 제자리 배치 -> 대장 조회 -> DCUID 앞8 계산으로 번호 보완."""
    st = Counter()
    for x in rows:
        vals = {'name': '', 'num': '', 'dcu': ''}
        srcs = {}
        for f, want in (('변대주', 'name'), ('변대주번호', 'num'), ('DCUID', 'dcu')):
            v = str(x.get(f) or '').strip()
            k = _kind(v)
            if k is None:
                continue
            if k == 'junk':
                st['버림(형태 불명)'] += 1
                continue
            if k != want:
                st[f'자리옮김 {want}칸->{k}'] += 1
            if not vals[k]:
                # ★번호·DCUID 는 코드다 — 대문자로 저장한다(대장도 대문자).
                #   원장에 '0000q000' 처럼 소문자가 섞여 오면 게이트가 형태 불일치로 잡는다.
                #   이름만 원문 그대로 둔다(표기가 곧 정보다).
                vals[k] = v if k == 'name' else v.upper()
                srcs[k] = x.get(f + '출처') or ''
        x['변대주'], x['변대주번호'], x['DCUID'] = vals['name'], vals['num'], vals['dcu']
        for f, k in (('변대주', 'name'), ('변대주번호', 'num'), ('DCUID', 'dcu')):
            x[f + '출처'] = srcs.get(k, '') if vals[k] else ''

        # ── 원장·보강현황에서 온 값은 **조회 키로만** 쓴다 ────────────────────
        #   ★상단 변대주 영역의 원천은 dcu_master 하나뿐이다([[bdju_field_purpose_dcu]]).
        #     원장 값을 상단에 남기면 '하나는 대장 · 하나는 원장' 으로 원천이 섞인다 —
        #     2026-09-20 에 345건이 그렇게 어긋났다(이 함수가 '빈 칸만 채웠던' 탓).
        #   ★조회 축은 **전산화번호 -> 변대주명 -> DCUID** 순이다. DCUID 를 맨 뒤로 내린 이유:
        #     resweep 이 boranggi·한전회신을 MAC/고객번호 키로 훑어 DCUID 를 심어 놓는데,
        #     그걸 먼저 키로 쓰면 **남의 변대주를 끌어온다**(실측 82건. 갈현간 61R2R1 은
        #     대장 9629S81200 인데 한전회신 MAC 경유 3800531841 로 조회돼 딴 개소가 붙었다).
        #     번호·이름은 그 계기의 원장 행에서 온 값이라 훨씬 믿을 만하다.
        ledger_no = x['변대주번호']          # 원장 번호 — 디테일로 내린다(PM 지시 2026-09-20)
        hit, axis = None, ''
        if x['변대주번호']:
            hit, axis = by_no.get(x['변대주번호'].upper()), '전산화번호'
        if not hit and x['변대주']:
            hit, axis = by_name.get(_re2.sub(r'\s+', '', x['변대주']).upper()), '변대주명'
        if not hit and x['DCUID']:
            hit, axis = by_id.get(x['DCUID'].upper()), 'DCUID'
        if hit:
            st['대장 매칭'] += 1
            st[f'  축 {axis}'] += 1
            # ★한 묶음으로 **전부 덮는다.** 하나만 채우고 나머지를 원장 값으로 두는 게 사고였다.
            #   이름·번호·DCU_ID·통신방식·회선상태·철거판정·차수가 전부 같은 대장 행에서 온다.
            if x['변대주'] and _norm_cmp(x['변대주']) != _norm_cmp(hit['변대주명']):
                x['변대주_원장'] = x['변대주']         # 표찰 이름이 다르면 버리지 말고 내린다
                st['이름 원장과 다름(대장 채택·원장은 디테일로)'] += 1
            x['변대주'] = hit['변대주명']
            x['변대주출처'] = f'dcu_master/{axis}'
            x['변대주번호'] = hit['변대주번호']
            x['변대주번호출처'] = f'dcu_master/{axis}'
            x['DCUID'] = hit['DCU_ID']
            x['DCUID출처'] = f'dcu_master/{axis}'
            # ★디테일(원장·현장 기록)과 서로 메우지 않는다(영준님 2026-09-20).
            #   상단 PLC · 디테일 LTE 는 모순이 아니다 — 그 변대주엔 PLC DCU 가 달려 있고
            #   우리 계기는 LTE 로 따로 간 것이다. 둘을 비교해 한쪽을 고치지 마라.
            x['DCU통신방식'] = hit['DCU통신방식']
            x['회선상태'] = hit['회선상태']
            x['철거판정'] = hit['철거판정']
            x['DCU차수'] = hit['DCU차수']
            x['대장출처'] = f'dcu_master/{axis}'
            if ledger_no and ledger_no.upper() != (hit['변대주번호'] or '').upper():
                st['번호 원장과 다름(대장 채택)'] += 1
        else:
            # ★대장에서 못 찾으면 상단은 **판별 결과로 비운다.** 원장 번호·DCUID 로 메우지 마라.
            #   그건 결손이 아니라 'DCU 통신 개소가 아니다' 라는 답이다.
            #   이름만 남긴다 — 전주 표찰이라 현장에서 쓴다.
            if x['변대주번호'] or x['DCUID']:
                st['대장미등재 — 번호·DCUID 비움(원장값은 디테일로)'] += 1
            x['변대주번호'] = x['DCUID'] = ''
            x['변대주번호출처'] = x['DCUID출처'] = ''
            x['DCU통신방식'] = x['회선상태'] = x['철거판정'] = x['DCU차수'] = ''
            x['대장출처'] = '대장미등재'
            st['대장 미등재'] += 1

        # ★원장 변대주번호는 버리지 않고 **계기 디테일 쪽**에 둔다(영준님 2026-09-20).
        #   상단은 대장, 디테일은 원장 — 자리를 갈라 두면 어느 쪽이 무엇인지 헷갈리지 않는다.
        #   ★단 미입력 표기는 싣지 않는다 — '00000000' 58건 · 'LTEDCUSU' 63건은
        #     전산화번호가 아니라 빈 칸 표시다(봉인의 9999999 와 같은 성격).
        if (ledger_no and ledger_no.upper() != (x['변대주번호'] or '').upper()
                and ledger_no.upper() not in LEDGER_NO_EMPTY
                and not _re2.fullmatch(r'0+|9+', ledger_no)):
            x['변대주번호_원장'] = ledger_no
    log('3축 교정: ' + ' · '.join(f'{k} {v:,}' for k, v in st.most_common()))
    return st


def log(m):
    print(m, flush=True)


def main():
    EX.stage_reset(EX.L_MICH)   # 재실행이 멱등이어야 한다
    pm_all = [nm(x) for x in PM_LIST.read_text().split() if nm(x)]
    _ex = {nm(k): v for k, v in METER_TYPO_EXCLUDE.items()}
    pm = [m for m in pm_all if m not in _ex]
    for m in pm_all:
        if m in _ex:
            log(f'계기번호 오타 제외: {m} — {_ex[m]}')
    if len(pm) != len(pm_all):
        log(f'대상 {len(pm_all):,} -> {len(pm):,} (오타 제외 {len(pm_all)-len(pm)})')

    # ── 미연계 제외 ─────────────────────────────────────────────────────────
    import sqlite3 as _sq3
    _mc = _sq3.connect(ROOT / 'data/ami.db').cursor()
    _mi_cols = [r[1] for r in _mc.execute(f'PRAGMA table_info("{MIYEONGYE_TABLE}")')]
    _lpc = [x for x in _mi_cols if x.startswith('LP')]
    # 작성툴 = 고유키(플러스 / 현장관리 / 구시공앱) — 어느 앱으로 쓴 건인지가 되살릴 때 단서다
    _sel = ['계기번호', '주소', '고객번호', '비고1', '비고2', '고유키'] + _lpc
    _mi = {}
    for _r in _mc.execute(f'SELECT {",".join(chr(34)+x+chr(34) for x in _sel)}'
                          f' FROM "{MIYEONGYE_TABLE}"'):
        _d = dict(zip(_sel, _r))
        _k = nm(_d['계기번호'])
        if _k and _k not in _mi:
            _mi[_k] = _d
    before_mi = len(pm)
    _hit = [m for m in pm if m in _mi]
    if EXCLUDE_MIYEONGYE:
        pm = [m for m in pm if m not in _mi]
        log(f'미연계 제외 {len(_hit):,}건 — 대상 {before_mi:,} -> {len(pm):,}')
    else:
        log(f'미연계 ★제외 보류 — 겹침 {len(_hit):,}건을 **대상에 남긴다**'
            f' (과장 확인 대기). 미연계 시트 계기 {len(_mi):,}')
    MIYEONGYE_OUT.write_text(json.dumps({
        '생성': '2026-09-20',
        '출처': 'data/inbox_jdg_20260920/25년미청구분_v2.xlsx · 미연계 시트',
        '상태': '제외됨(2026-09-20). 과장 답이 오면 EXCLUDE_MIYEONGYE=False 로 되살린다',
        '물어볼 것': ("'미연계' 가 무엇을 뜻하는가 — 한전 대장 미등재인지 · DCU 연계 실패인지"
                  " · 청구 라인 제외인지. 파일에 근거가 없다."
                  " LP 는 126건 중 125건이 정상이라 모뎀은 돌고 있고 전부 '신규' 시공 기록이 있다."),
        '제외건수': len(_hit),
        '목록': [{'계기번호': str(_mi[m]['계기번호']).strip(),
                '주소': _mi[m].get('주소') or '',
                '고객번호': _mi[m].get('고객번호') or '',
                'LP': {k: (str(_mi[m][k]).strip() if _mi[m][k] is not None else '')
                       for k in _lpc},
                '비고1': _mi[m].get('비고1') or '', '비고2': _mi[m].get('비고2') or '',
                '작성툴': _mi[m].get('고유키') or ''}
               for m in _hit],
    }, ensure_ascii=False, indent=1))
    log(f'저장 {MIYEONGYE_OUT} {len(_hit):,}건 (되살리기용)')
    boost = {nm(r['계기번호']): r for r in json.loads(BOOST.read_text())}
    log(f'PM 목록 {len(pm):,} · 고유 {len(set(pm)):,}')

    tgt = []
    for m in pm:
        r = boost.get(m)
        if not r:
            log(f'★보정판에 없는 계기 {m} — 중단')
            return 1
        tgt.append(r)

    # ── 한전 회신(주덕기 9/20) 주소·변대주 얹기 ───────────────────────────────
    # ★키는 고객번호 우선 -> MAC 보조. 계기번호 단독 금지(재사용 오염 17~51%).
    #   과장 파일은 고객번호가 10,333행 전건에 있어 키가 충분하다.
    # ★빈 칸만 채운다. 원장 값은 덮지 않는다.
    import sqlite3 as _sq
    _con = _sq.connect(ROOT / 'data/ami.db')
    _cur = _con.cursor()
    kep_c, kep_m = {}, {}
    # ★고객번호가 두 칸으로 나뉘어 온다 — O열 `고객번호` 는 #N/A 가 많고(유효 4,926),
    #   BC열 `고객번호_2` 가 따로 4,612 있다. 둘을 coalesce 해야 키가 9,538행으로 는다.
    #   발주서의 "고객번호 전건 10,333" 은 O열만 보면 성립하지 않는다.
    # ★LP 는 **7열 전부** 원문 그대로 싣는다(영준님 2026-09-20).
    #   1=정상수신 · 0=무수신 · #N/A=조회불가 · 소수=부분수신율.
    #   반올림하거나 정상/실패로 뭉개지 마라 — **추이가 정보다**
    #   (6월 0 인데 9월 1 이면 그사이 해결 · 9월 중 1->0 이면 최근에 끊긴 것).
    #   ★단 LP 는 대상 판정에 쓰지 않는다 — LP 무관 전 개소 방문이 방침이다. 참고 정보다.
    LPC = ['LP 06/10', 'LP 09-05', 'LP 09-06', 'LP 09-07', 'LP 09-08', 'LP 09-09', 'LP 09-13']
    kep_me = {}
    _q = ('SELECT 고객번호,고객번호_2,MAC,주소,기존변대주,변경변대주,"25대상",계기번호,'
          + ','.join(f'"{x}"' for x in LPC) + ' FROM "25년미청구분_v2__sheet1"')
    for _row in _cur.execute(_q):
        _cu, _cu2, _mac, _ad, _b1, _b2, _w, _me = _row[:8]
        _lp = dict(zip(LPC, _row[8:]))
        _rec = {'지번주소': blank(_ad),
                '변대주명': (blank(_b1) or blank(_b2))}
        _rec = {k: v for k, v in _rec.items() if v and v != '0'}
        # W·LP 는 값이 비어도 싣는다(디테일 표시용) — 주소·변대주와 달리 '채우기'가 아니다
        _rec['_W'] = blank(_w)
        _rec['_LP'] = {k: (str(v).strip() if v is not None else '') for k, v in _lp.items()}
        if not any(k for k in _rec if not k.startswith('_')) and not _rec['_W'] \
                and not any(_rec['_LP'].values()):
            continue
        # ★계기번호 색인을 1순위로 둔다(2026-09-23). 회신 10,333행은 **전건 계기번호**가
        #   있는데 고객번호는 4,931행뿐이라, 고객번호로만 맞추면 LP·W 가 1,542건 빠진다
        #   (실측: LP 8,001 -> 6,459). 같은 파일 안의 같은 계기를 찾는 것이라
        #   '계기번호 재사용' 위험이 없다 — 재사용이 문제되는 것은 **다른 자료·다른 시점**과
        #   맞출 때다(그래서 26년 모뎀워크 대조에는 여전히 주의가 필요하다).
        _m2 = nm(_me)
        if _m2 and _m2 not in kep_me:
            kep_me[_m2] = _rec
        _c2 = B.norm_cust(_cu) or B.norm_cust(_cu2)
        if _c2 and _c2 not in kep_c:
            kep_c[_c2] = _rec
        _mm = B.norm_mac(_mac)
        if _mm and _mm not in kep_m:
            kep_m[_mm] = _rec
    _con.close()
    log(f'한전 회신 색인 — 계기번호 {len(kep_me):,} · 고객번호 {len(kep_c):,} · MAC {len(kep_m):,}')

    kep_fill = Counter()
    for r in tgt:
        # ★한전 회신 — **필드마다 허용 키가 다르다**(영준님 2026-09-23
        #   "동호수 고객번호는 계기마다 있는 거잖아").
        #   · 고객번호로 맞으면 전 필드를 쓴다(같은 계약이니 계기 단위 값도 그 계기 것이다)
        #   · MAC 으로만 맞으면 **지번주소·변대주명만** 쓴다. 같은 모뎀이면 물리적으로 같은
        #     자리라 지번·전주는 공유해도 되지만, **W(25대상)·LP 는 계기 단위**다.
        #     LP 는 그 계기의 수신율이라 남의 값을 받으면 판단 근거가 통째로 거짓이 된다.
        #   ★회신 주소에는 동호수가 없다(9,992건 전수 확인 — '정릉3동' 같은 행정동뿐).
        #     호수가 붙는 것은 boranggi 의 공동주택명이고, 그쪽은 고객번호로만 붙인다.
        hit, how = None, ''
        if nm(r['계기번호']) in kep_me:
            hit, how = kep_me[nm(r['계기번호'])], '계기번호'
        elif r['고객번호'] and r['고객번호'] in kep_c:
            hit, how = kep_c[r['고객번호']], '고객번호'
        elif r['MAC'] and r['MAC'] in kep_m:
            hit, how = kep_m[r['MAC']], 'MAC'
        if not hit:
            continue
        # W(25대상)·LP 7열 — 디테일 표시용. ★계기번호·고객번호로 맞았을 때만 얹는다
        #   (MAC 으로만 맞은 건은 같은 함체의 남의 계기일 수 있다 — LP 는 계기별 수신율이다)
        if how in ('계기번호', '고객번호'):
            if hit.get('_W'):
                r['W_25대상'] = hit['_W']
            if hit.get('_LP'):
                r['LP'] = hit['_LP']
        for f in ('지번주소', '변대주명'):
            if not r.get(f) and hit.get(f):
                r[f] = hit[f]
                if f == '지번주소':
                    r['주소출처'] = f'한전회신/주덕기 20260920/{how}'
                    r['신뢰등급'] = dict(r['신뢰등급'])
                    r['신뢰등급']['주소'] = 'A_한전회신'
                else:
                    r['변대주출처'] = f'한전회신/주덕기 20260920/{how}'
                kep_fill[f] += 1
    log(f'한전 회신으로 채움 — {dict(kep_fill)}')

    # ── awms 회수 주소 얹기 (채택 결정 2026-09-20) ────────────────────────────
    # ★한전 회신과 대조해 판정가능 159 중 불일치 1, **정확도 99.4%** 로 근거가 나와 채택했다.
    #   그래도 신뢰등급은 **B 로 유지**한다(영준님) — 한전 원천이 아니라 우리가 조회한 값이다.
    # ★한전 회신이 먼저다. awms 는 회신에도 없는 빈 칸만 메운다.
    aw_fill = 0
    if AWMS.exists():
        _aw = {}
        for x in json.loads(AWMS.read_text())['목록']:
            if x.get('결과') != '적중' or not x.get('awms_주소'):
                continue
            if not str(x.get('신뢰등급', '')).startswith(('A_', 'B_')):
                continue
            _aw[nm(x['계기번호'])] = x
        for r in tgt:
            if r['지번주소'] or r['도로명주소']:
                continue
            a = _aw.get(nm(r['계기번호']))
            if not a:
                continue
            r['지번주소'] = a['awms_주소']
            r['주소출처'] = 'awms/fmpMtr1000'
            g = str(a.get('신뢰등급', ''))
            r['신뢰등급'] = dict(r['신뢰등급'])
            # ★A_awms 로 잡힌 것도 B 로 내린다 — 등급은 출처의 성격이지 매칭 품질이 아니다
            r['신뢰등급']['주소'] = 'B_awms' + (g[g.find('('):] if '(' in g else '')
            aw_fill += 1
    log(f'awms 로 채움 — {aw_fill:,} (한전 회신에도 없던 빈 칸)')

    # 작업 태그를 떼고 원문을 따로 보관한다
    tagged = 0
    for r in tgt:
        for f in ('지번주소', '도로명주소'):
            c = clean_addr(r[f])
            if c != (r[f] or ''):
                r.setdefault('_원문', {})[f] = r[f]
                r[f] = c
                tagged += 1
    log(f'주소 작업태그 제거 {tagged:,}건')

    has = [r for r in tgt if r['지번주소'] or r['도로명주소']]
    pend = [r for r in tgt if not (r['지번주소'] or r['도로명주소'])]
    log(f'주소 보유 {len(has):,} · 결손 {len(pend):,}')

    # ── 현장 필드 보강 ──────────────────────────────────────────────────────
    led_extra = build_ledger_extra()
    bo_cust, bo_mac, dcu_no, dcu_id = build_boranggi_index()
    fill = Counter()

    # ── 좌표 ────────────────────────────────────────────────────────────────
    pairs = sorted({(r['지번주소'], r['도로명주소']) for r in has})
    log(f'좌표 대상 (지번,도로명) 쌍 {len(pairs):,}')
    cache = H.load_geo_cache()
    cache = H.geocode_all(pairs, cache)

    # ── 폴백: 그래도 실패한 주소는 **구 중심**으로 넣는다 ─────────────────────
    #   ★행을 버리지 않는다(발주서). 좌표정확도에 approximate 로 표시해 구분 가능하게 둔다.
    from geocode_cascade import resolve as geo_resolve
    globals()['geo_resolve'] = geo_resolve
    gu_cache = {}
    fixed = 0
    for jib, road in pairs:
        k = f'{jib} {road}'
        v = cache.get(k)
        if v and v[2] and v[3]:
            continue
        gu = gu_of(jib) or gu_of(road)
        if not gu:
            continue
        if gu not in gu_cache:
            gu_cache[gu] = geo_resolve(jibun=gu, road='')
        hit = gu_cache[gu]
        if hit and hit.lat:
            cache[k] = ['approximate', gu, hit.lat, hit.lng, '구중심폴백', '', '']
            fixed += 1
    if fixed:
        log(f'구 중심 폴백 {fixed:,}건 (좌표정확도=approximate)')
    H.GEO_CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding='utf-8')

    def rec(r, with_coord):
        out = {
            '지사': r['지사'],
            # ★'주소' 는 아미맵의 지번 칸이다(site-data 와 같은 계열)
            '주소': r['지번주소'],
            '도로명주소': r['도로명주소'],
            '계기번호': r['계기번호'],          # 원문 보존
            '계기타입': r['계기타입'],
            '고객번호': r['고객번호'],
            '통신방식': r['통신방식'],
            # ★의미로 매핑 — 변대주=전주 '이름', DCUID=ID
            '변대주': r['변대주명'],
            '변대주번호': r['변대주번호'],
            'DCUID': r['DCU_ID'],
            '모뎀MAC': r['MAC'],
            '주소_원문': (r.get('_원문') or {}).get('지번주소', ''),
            '신뢰등급': r['신뢰등급']['주소'],
            '주소출처': r['주소출처'],
            '변대주출처': r['변대주출처'],
            '최종시공일': r['최종시공일'],
            '구분': r['구분'],
            '공종': r['공종'],
            # 디테일 표시용 — 한전 회신에서 얹은 값(대상 판정에는 쓰지 않는다)
            'W_25대상': r.get('W_25대상', ''),
            'LP': r.get('LP') or {},
        }

        # ★오타 교정 — 정답이 확인된 것만. 키 조회는 **원래 번호**로 하고 출력만 바꾼다
        _fix = METER_TYPO_FIX.get(str(r['계기번호']).strip())
        if _fix:
            out['계기번호'] = _fix[0]
            out['계기번호_원문'] = str(r['계기번호']).strip()
            out['계기번호출처'] = f'계기번호 교정/MAC 역추적 ({_fix[1]})'

        m = nm(r['계기번호'])
        # ① 원장 현장 필드 — 그 계기의 미청구 행에서 온다(교차매칭 아님)
        for f, v in (led_extra.get(m) or {}).items():
            out[f] = v
            fill[f] += 1
        for f in LEDGER_FIELDS:
            out.setdefault(f, '')

        # ② boranggi — **고객번호로만** 붙인다(영준님 2026-09-23 "고객번호로만").
        #   ★MAC 폴백을 폐지했다. 상호·공동주택명·인입주·계약종별·검침방법은 전부
        #     **계약/개소 단위**인데 한 모뎀(함체)에는 여러 계약의 계기가 물린다.
        #     MAC 으로 맞추면 남의 상호·남의 주택명을 물려받는다 — 실측 2026-09-23:
        #     MAC 01248584738 함체에서 3상 계기 두 건이 아미고 계기의 값을 받아
        #     공동주택명이 '한양플러스704호' 로 같이 찍혔다(호수까지 남의 것이다).
        #   ★계기번호로도 붙이지 않는다(재사용 오염).
        hit, src = None, ''
        if r['고객번호'] and r['고객번호'] in bo_cust:
            hit, src = bo_cust[r['고객번호']][0], bo_cust[r['고객번호']][1] + '/고객번호'
        for f in BORANGGI_FIELDS:
            v = (hit or {}).get(f, '')
            out[f] = v
            out[f + '출처'] = src if v else ''
            if v:
                fill[f] += 1

        # ③ dcu_all — 변대주번호 우선, 없으면 DCU ID
        dh = dcu_no.get(r['변대주번호']) or dcu_id.get(r['DCU_ID'])
        dsrc = ('dcu_all/변대주번호' if dcu_no.get(r['변대주번호'])
                else ('dcu_all/DCUID' if dcu_id.get(r['DCU_ID']) else ''))
        for f in DCU_FIELDS:
            v = (dh or {}).get(f, '')
            out[f] = v
            out[f + '출처'] = dsrc if v else ''
            if v:
                fill[f] += 1
        if with_coord:
            key = f"{r['지번주소']} {r['도로명주소']}"
            v = cache.get(key)
            if v and v[2] and v[3]:
                out['lat'], out['lng'] = v[2], v[3]
                out['좌표정확도'] = v[0]
                if v[5]:
                    out['도로명주소'] = out['도로명주소'] or v[5]
                if v[6]:
                    out['주소'] = out['주소'] or v[6]
            else:
                # ★행을 버리지 않는다. 좌표만 비우고 표시한다(지도에서 걸러 보게)
                out['lat'] = out['lng'] = None
                out['좌표정확도'] = 'fail'
        return out

    map_rows = [rec(r, True) for r in has]
    pend_rows = [rec(r, False) for r in pend]

    # ── 제외축: 계기번호 타입코드 오류 (영준님 2026-09-20) ───────────────────
    _bad = meter_code_bad(map_rows + pend_rows)
    if _bad:
        _bset = {nm(r['계기번호']) for r, _ in _bad}
        log(f'계기번호 타입코드 오류 {len(_bad)}건 제외:')
        for r, ev in _bad:
            log(f"   {r['계기번호']} 코드={ev['타입코드']} 타입={r.get('계기타입')}"
                f" — {ev['판정근거']}")
        meter_code_write('25미청구', _bad)
        EX.stage(EX.L_MICH, [EX.row(EX.L_MICH, 'C1', r,
            f"계기번호 3~4번째 타입코드가 '{ev['타입코드']}' 인데 대장(boranggi 66만행)에"
            f" 단 1건도 없다 = 계기번호 오타다. {ev['판정근거']}",
            f"타입코드 {ev['타입코드']} · 대장 0건") for r, ev in _bad])
        map_rows = [x for x in map_rows if nm(x['계기번호']) not in _bset]
        pend_rows = [x for x in pend_rows if nm(x['계기번호']) not in _bset]
        pm = [m for m in pm if m not in _bset]          # 게이트 기대치도 같이 줄인다

    # ── 제외축: S(표준형) 계기 (영준님 2026-09-20) ──────────────────────────
    _std = standard_type_bad(map_rows + pend_rows)
    if _std:
        _sset = {nm(r['계기번호']) for r, _ in _std}
        log(f'S(표준형) 계기 {len(_std)}건 제외'
            f' — 타입코드 {dict(Counter(str(r["계기번호"])[2:4] for r, _ in _std).most_common())}')
        standard_type_write('25미청구', _std)
        EX.stage(EX.L_MICH, [EX.row(EX.L_MICH, 'C2', r,
            f"계기타입이 '{v}'(표준형)다. 코드가 무엇이든 표준형이면 제외하라는 지시다"
            f" — 이 리스트에서는 타입코드 35·15·34·14 에 흩어져 있다.",
            f'계기타입={v}') for r, v in _std])
        map_rows = [x for x in map_rows if nm(x['계기번호']) not in _sset]
        pend_rows = [x for x in pend_rows if nm(x['계기번호']) not in _sset]
        pm = [m for m in pm if m not in _sset]
    else:
        log('S(표준형) 계기 0건')

    # ── 제외축: 계기번호 오류 계열 (영준님 2026-09-20) ──────────────────────
    _err = meter_err_bad(map_rows + pend_rows)
    if _err:
        _eset = {nm(r['계기번호']) for r, _ in _err}
        log(f'계기번호 오류 계열 {len(_err)}건 제외'
            f' — {dict(Counter(k for _, k in _err).most_common())}')
        meter_err_write('25미청구', _err)
        EX.stage(EX.L_MICH, [EX.row(EX.L_MICH, 'C3', r,
            f"현장이 불가상세에 번호가 틀렸다고 적었다(유형 {k})."
            f" 원문: \"{r.get('불가사유')} / {r.get('불가상세')}\"",
            f"유형 {k} · 원문 {r.get('불가상세')}") for r, k in _err])
        map_rows = [x for x in map_rows if nm(x['계기번호']) not in _eset]
        pend_rows = [x for x in pend_rows if nm(x['계기번호']) not in _eset]
        pm = [m for m in pm if m not in _eset]
    else:
        log('계기번호 오류 계열 0건')
    # ★현장이 적어 놓은 실제 계기번호는 **남는 건에도** 담아 둔다(교정하지 않는다).
    _hint = 0
    for x in map_rows + pend_rows:
        mv, kv = field_meter_hint(x)
        if mv:
            x['현장계기번호_추정'] = mv
        if kv:
            x['현장모뎀MAC_추정'] = kv
        if mv or kv:
            _hint += 1
    if _hint:
        log(f'  현장계기번호_추정 담은 건 {_hint}(리스트에 남는 건 기준)')

    # ── 제외축 C4(고객번호 경유 26년 신설) — **2026-09-23 C9 로 통합** ──────────
    #   C4 는 다리를 보강현황 한 소스의 '철거 계기번호 열' 로만 잡아 10건밖에 못 잡았다.
    #   C9(via_cust_done_hits)가 같은 일을 더 넓게 한다 — 다리를 원장·작업중·보강현황
    #   합본으로 만들고, 근거도 26공사 시공 **또는** 청구(OR)로 본다.
    #   ★함수 via_cust_26_hits() 는 남겨 두었다(되돌릴 때 이 블록만 복원하면 된다).

    # ── 제외축: 마스터만 미청구 — **2026-09-23 폐기** ─────────────────────────
    #   근거가 추정이었고, 확인해 보니 성립하지 않았다(영준님 "이것들은 그냥 우리가
    #   작업하면 되는 건들 아님?").
    #   ① 마스터와 슬레이브는 **같은 날·같은 시공자·같은 구분**으로 작업됐다
    #      (같은 날 103/106 · 같은 시공자 104/106). 현장에서 갈릴 이유가 없다.
    #   ② 봉인도 차이가 없다 — 함체봉인은 마스터·슬레이브 똑같이 미입력(72/76),
    #      계기봉인은 오히려 마스터가 더 채워져 있다.
    #   ③ 17건은 26년 1~3월에 신호미약으로 PLC/HPGP -> LTE **모뎀을 갈았는데도**
    #      여전히 미청구다. '모뎀 단위로 청구가 끝났다'는 설명이 여기서 깨진다.
    #      그 17건은 새 MAC 으로 LP 를 긁어도 n/a 7 · 0% 3 으로 통신이 안 잡힌다.
    #   ④ LP 로 보면 106건 중 전회차 0% 18 · n/a 53 — 통신이 안 되는 곳이 많다.
    #      25년 모뎀이 그대로 달려 있으니 26년 모뎀으로 갈아야 할 우리 일이다.
    #   -> 123건 전부 되살렸다. 되살림 목록 research/C5_106건_LP별_20260923.json ·
    #      research/C5_모뎀교체이력_20260923.json
    #   ★되살리려면(다시 제외하려면) 이 블록을 복원하면 된다 — master_only_unbilled()
    #      함수는 남겨 두었다.

    # ── 제외축 C6~C8 (영준님 2026-09-22 "나중에 교체된 것·청구된 것 + 26불가나 워크에 있는 것") ──
    #   ★적용 순서가 곧 축의 우선권이다. 한 건이 여러 축에 걸리면 **먼저 도는 축이 가져간다**
    #     (총합은 변하지 않는다). 근거가 강한 순으로 둔다 — 26불가(현장이 직접 불가) ->
    #     계기교체 후속청구(원장 표기) -> MAC 함체(간접).
    def _apply(code, hits, msg, why, ev_txt, outfile=None):
        nonlocal map_rows, pend_rows, pm
        if not hits:
            log(f'{msg} — 0건')
            return
        s = {nm(r['계기번호']) for r, _ in hits}
        log(f'{msg} — {len(hits)}건 **제외**')
        if outfile:
            (ROOT / outfile).write_text(json.dumps(
                [dict({k: r.get(k) for k in ('계기번호', '지사', '주소', '고객번호', '모뎀MAC')},
                      **ev) for r, ev in hits], ensure_ascii=False, indent=1))
        EX.stage(EX.L_MICH, [EX.row(EX.L_MICH, code, r, why(ev), ev_txt(ev)) for r, ev in hits])
        map_rows = [x for x in map_rows if nm(x['계기번호']) not in s]
        pend_rows = [x for x in pend_rows if nm(x['계기번호']) not in s]
        # ★pm 은 **원본 번호**를 들고 있고 산출물은 교정본이다(METER_TYPO_FIX).
        #   교정본으로 제외된 건은 원본으로 비교하면 안 빠져 게이트가 1건 어긋난다
        #   (실측 2026-09-23: 3919048106A -> 39190481064).
        _fx = {nm(k): nm(v[0]) for k, v in METER_TYPO_FIX.items()}
        pm = [m for m in pm if m not in s and _fx.get(m, m) not in s]

    _apply('C6', bulga26_hits(map_rows + pend_rows), '26년 불가 겹침',
           lambda ev: f"26년에 현장이 가서 불가를 쳤다 — {ev['작업일']}"
                      f" 사유 '{ev['불가사유']}"
                      + (f" / {ev['불가상세']}'" if ev['불가상세'] else "'")
                      + ". 25년 리스트로 또 보내면 같은 헛걸음을 반복한다.",
           lambda ev: f"26불가 {ev['작업일']} · {ev['불가사유']}",
           'research/미청구_26불가겹침_20260922.json')

    # ★고객번호를 먼저 채운다 — C9 가 고객번호로 판정하므로 순서가 중요하다.
    fill_cust_by_meter(map_rows + pend_rows)

    # ★C9 — 고객번호로 같은 계약을 찾아 그 계약의 다른 계기가 끝났으면 뺀다.
    #   C7(계기교체 표기 필요)보다 넓다. 표기가 없어도 잡는다 — 실측 54건이 MAC 까지 같은데
    #   비고에 '계기교체' 가 없어 C7 을 빠져나갔다. C7 보다 **먼저** 걸어 C7 은 잔여만 가져간다.
    _apply('C9', via_cust_done_hits(map_rows + pend_rows), '고객번호 경유 완료(26공사/청구)',
           lambda ev: (f"고객번호 {ev['고객번호']} 로 같은 계약의 다른 계기를 찾았고, 그 계기가 "
                       + (f"26공사에 시공됐다({' · '.join(ev['26공사계기'])}). " if ev['26공사계기'] else '')
                       + (f"원장에서 청구 상태다({' · '.join(ev['청구계기'])}). " if ev['청구계기'] else '')
                       + '계기가 교체돼 번호만 바뀐 개소다 — 계약 단위로는 끝났다.'),
           lambda ev: (('26공사 ' + ' · '.join(ev['26공사계기'])) if ev['26공사계기'] else '')
                      + (' / ' if ev['26공사계기'] and ev['청구계기'] else '')
                      + (('청구 ' + ' · '.join(ev['청구계기'])) if ev['청구계기'] else ''),
           'research/미청구_고객경유완료_20260923.json')

    _apply('C7', swapped_billed_hits(map_rows + pend_rows), '계기교체 후속청구',
           lambda ev: f"같은 고객번호({ev['고객번호']})로 계기 {' · '.join(ev['새계기'])} 가"
                      f" {ev['새계기시공']} 에 시공돼 **청구까지 끝났다**. 원장 비고에"
                      f" 계기교체 표기가 있다({' / '.join(ev['비고'])}). 옛 번호만 남은 유령이다.",
           lambda ev: f"새계기 {' · '.join(ev['새계기'])} · {ev['새계기시공']} · 청구",
           'research/미청구_계기교체후속청구_20260922.json')

    # ── 제외축 C8(MAC 동일함체) — **2026-09-23 폐기** ──────────────────────────
    #   영준님: "우희근 반장이 헛걸음한 게 아니야. 우희근 반장의 실수니까 당연히 가야 하는 것이야."
    #   26년 앱 작성 때 계기번호를 잘못 넣으면 **그 계기는 청구가 안 된다.** 시공은 됐어도
    #   장부상 우리 몫이 비어 있으니 가서 제대로 처리해야 할 일이 남는다.
    #   (우이동 47-7 3건 · 신당동 1건 — 26년 앱 계기번호 오입력분)
    #   -> 4건 되살림. 정정 요청 목록은 research/awms계기번호오입력_정정요청_20260923.json
    #   ★함수 mac_box_26_hits() 는 남겨 두었다(되돌릴 때 이 블록만 복원하면 된다).

    acc = Counter(x['좌표정확도'] for x in map_rows)
    log(f'좌표: {dict(acc)}')

    allrows = map_rows + pend_rows
    n_all = len(allrows)

    # ── 전수 재보강 ─────────────────────────────────────────────────────────
    MEASURE = LEDGER_FIELDS + BORANGGI_FIELDS + ['DCUID', '변대주', '변대주번호', '도로명주소']
    before = {f: sum(1 for x in allrows if x.get(f)) for f in MEASURE}
    b_multi, b_tot, b_per, b_combo = multi_box_stats(map_rows)

    idx = build_resweep_index()
    dcu_no, dcu_id = build_dcu_index()
    filled, alt = resweep(allrows, idx, dcu_no, dcu_id)
    after = {f: sum(1 for x in allrows if x.get(f)) for f in MEASURE}
    a_multi, a_tot, a_per, a_combo = multi_box_stats(map_rows)

    log(f'\n=== 필드 채움률 before/after (전체 {n_all:,}) ===')
    log(f'{"필드":14s} {"before":>8s} {"after":>8s} {"증가":>7s}   after%   대안')
    for f in MEASURE:
        d = after[f] - before[f]
        log(f'{f:14s} {before[f]:8,} {after[f]:8,} {d:+7,}   {after[f]/n_all*100:5.1f}%'
            f'   {alt.get(f, 0):,}')
    log(f'\n재보강으로 채운 값 {sum(filled.values()):,}개 · '
        f'원장과 다른 값 발견 {sum(alt.values()):,}개(덮지 않고 <필드>_대안 에 남겼다)')

    log(f'\n=== 한 주소 함체 2개 이상 — 주소 {a_multi:,} · 계기 {a_tot:,} ===')
    log(f'{"필드":12s} {"before":>8s} {"after":>8s}')
    for f in b_per:
        log(f'{f:12s} {b_per[f]:8,} {a_per[f]:8,}')
    log(f'{"네 필드 조합":12s} {b_combo:8,} {a_combo:8,}')
    log(f'★못 가르는 계기 {b_tot - b_combo:,} -> {a_tot - a_combo:,}'
        f' ({(b_tot-b_combo)-(a_tot-a_combo):+,})')

    # ── 재보강 뒤 주소가 생긴 대기 건을 지도로 올린다 ────────────────────────
    # ★분할(ready/await)은 주소 유무로 가르는데, 재보강이 그 **뒤에** 돌아 도로명주소를
    #   채운다. 그대로 두면 '대기인데 주소가 있는' 행이 남아 두 파일의 뜻이 어긋난다.
    #   좌표까지 붙여 지도로 옮긴다 — 주소가 있으면 지도에 있어야 한다.
    promoted = [x for x in pend_rows if x.get('주소') or x.get('도로명주소')]
    if promoted:
        newpairs = sorted({(x.get('주소', ''), x.get('도로명주소', '')) for x in promoted})
        cache = H.geocode_all(newpairs, cache)
        for jib, road in newpairs:
            k = f'{jib} {road}'
            v = cache.get(k)
            if v and v[2] and v[3]:
                continue
            gu = gu_of(jib) or gu_of(road)
            if gu:
                hit = geo_resolve(jibun=gu, road='')
                if hit and hit.lat:
                    cache[k] = ['approximate', gu, hit.lat, hit.lng, '구중심폴백', '', '']
        H.GEO_CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding='utf-8')
        for x in promoted:
            v = cache.get(f"{x.get('주소','')} {x.get('도로명주소','')}")
            if v and v[2] and v[3]:
                x['lat'], x['lng'], x['좌표정확도'] = v[2], v[3], v[0]
            else:
                x['lat'] = x['lng'] = None
                x['좌표정확도'] = 'fail'
        keep_pend = [x for x in pend_rows if not (x.get('주소') or x.get('도로명주소'))]
        ok_prom = [x for x in promoted if x['lat'] is not None]
        keep_pend += [x for x in promoted if x['lat'] is None]
        map_rows += ok_prom
        pend_rows[:] = keep_pend
        log(f'\n재보강으로 주소가 생긴 대기 {len(promoted):,}건 -> 지도로 이동 {len(ok_prom):,}'
            f' (좌표 실패로 대기 유지 {len(promoted)-len(ok_prom):,})')

    # ── 변대주 3축 교정 + 대장 조회 ─────────────────────────────────────────
    by_id, by_no, by_name = load_dcu_master()
    fix_bdju(map_rows + pend_rows, by_id, by_no, by_name)

    # ── DCU 철거예정 태그 ───────────────────────────────────────────────────
    # ★1차 리스트업 때는 apply_dcu_status.py 를 손으로 한 번 돌렸는데, 그 뒤 빌더를 다시
    #   돌릴 때마다 파일을 새로 써서 태그가 통째로 날아갔다(실측: 7,366건 전부 빈값).
    #   그래서 **빌더 안으로 들여왔다** — 재생성해도 항상 붙는다.
    # ★매칭키는 변대주명 + 지사다 [[dcu_removal_tag_rule]]. 우리 `변대주` 가 이름이라 그대로 맞는다.
    #   그래서 **변대주가 빈 건은 판정 자체가 불가능하다** — 건수를 따로 찍는다.
    # ★정본 파일명은 data/reference/간선망_해지_정지대상.xlsx 다.
    #   메모의 'DCU_철거_예정_개소_목록.xlsx' 와 이름이 다르다 — 스크립트가 읽는 실물이 이것이다.
    _d = importlib.util.spec_from_file_location(
        'dcu', str(ROOT / 'scripts/apply_dcu_status.py'))
    D = importlib.util.module_from_spec(_d)
    _d.loader.exec_module(D)
    removal, comm = D.load_reference()
    log(f'\nDCU 철거예정 자료 {D.XLSX.name} — 철거예정 {len(removal[0]):,}개 변대주')
    for rows_, label in ((map_rows, '지도'), (pend_rows, '대기')):
        D.apply_to(rows_, removal, comm)
        tag = Counter(x.get('dcu_철거예정') or '(없음)' for x in rows_)
        nobd = sum(1 for x in rows_ if not str(x.get('변대주') or '').strip())
        log(f'  [{label} {len(rows_):,}] ' + ' · '.join(
            f'{k} {v:,}' for k, v in tag.most_common())
            + f'  | 변대주 없어 판정불가 {nobd:,}')

    # ★저장 전에 뺄 것만 턴다 — dcu_철거예정 계열은 남긴다
    # ★빼는 것은 **장애여부 계열뿐**이다(영준님 2026-09-18 재정정).
    # ★장애여부는 상단에 안 그린다(영준님 2026-09-20 정정) — 대장 묶음은 다섯이다.
    DROP = ('DCU장애여부', 'DCU장애여부출처', 'DCU장애여부_대안', 'DCU장애여부_대안출처',
            'DCU장애여부_대장', 'DCU장애여부_대장출처',
            'DCU회선상태', 'DCU회선상태출처', 'DCU회선상태_대안', 'DCU회선상태_대안출처')
    for x in map_rows + pend_rows:
        for k in DROP:
            x.pop(k, None)
    log('제거한 DCU 필드: ' + ', '.join(DROP))

    # ★옛 split_cross_axis 는 fix_bdju 로 대체됐다 — 더 부르지 않는다.
    #   그쪽은 '축을 넘은 값은 전부 _유도로 빼라'였는데, 지금 규칙은 다르다:
    #   형태로 제자리에 놓고, 이름은 대장 조회로만 채우고,
    #   DCUID 앞 8자리 = 전산화번호는 **계산**이라 본값에 넣어도 된다(대장 예외 0).
    #   둘을 같이 돌리면 방금 제자리에 놓은 번호를 다시 _유도로 빼 간다(실측 975건).

    # ── 제외축 M6/B9(고객번호 경유 후속 청구) — **폐기했다** (영준님 2026-09-21) ──
    #   시간 순서를 판정축으로 삼았으나 근거가 무너졌다:
    #     (1) 원장 시공일은 **앱 작성 시각**이지 실제 시공 시각이 아니다
    #         (불가 22,030건도 시공일 보유 100% — 시공을 못 했는데 날짜가 있다)
    #     (2) 계기가 **먼저** 교체되어 우리가 옛 번호를 못 찾는 구조가 있다
    #         -> '상대가 먼저' 가 오히려 우리 건이 유령이 된 원인이라 선후로는 판정할 수 없다
    #     (3) 뽑힌 98건 중 93건이 '미청구 + MAC 보유' 였다.
    #         ★미청구는 **시공했는데 청구가 안 된 것**이다(영준님) — 26년 자재로 갈아야 청구된다.
    #         즉 빼면 안 되는 것을 뺐다.
    #   ★같은 축을 다시 만들지 마라. 판정은 시간이 아니라 **실재 여부**로 한다.
    #     규명 문서: research/날짜축_정의_20260921.md §5
    # ── 주소 접두 정규화 + 같은 지번 좌표 통합 (영준님 2026-09-21) ──────────
    #   ★저장 직전에 한다. 좌표 파이프라인이 끝난 뒤라야 '이미 있는 좌표 중에서' 고를 수 있다.
    # ★주소 체계 정규화 (영준님 2026-10-27) — 한전 원문 형식('옥인6가길 46(누상동  166-19,…)',
    #   시·구 없음)을 다른 행과 같은 '서울특별시 <구> <동> <지번>' 으로. 좌표 통합보다 **먼저** 해야
    #   같은 지번 행끼리 좌표가 맞춰진다(안 그러면 같은 주소에 좌표가 둘이라 상태키가 갈린다).
    #   ★다시 만들면 원문 형식으로 되돌아가던 것을 막는 장치다. 보류 계기는 모듈의 HOLD_METERS.
    import importlib.util as _iu
    _sp = _iu.spec_from_file_location('mich_addr_norm', str(ROOT / 'scripts/michunggu_addr_norm.py'))
    _AN = _iu.module_from_spec(_sp)
    _sp.loader.exec_module(_AN)
    _an = _AN.normalize_rows(map_rows + pend_rows)
    log(f"주소 체계 정규화 {_an['정규화']} · 빈 주소에 도로명 {_an['빈주소_도로명']} · 보류 {_an['보류']}"
        f" · 실패 {len(_an['실패'])}")
    _ust = unify_addr_coords(map_rows + pend_rows, '25미청구')
    if _ust['보류목록']:
        (ROOT / 'research/좌표통합_보류_20260921.json').write_text(json.dumps(
            {'25미청구': _ust['보류목록']}, ensure_ascii=False, indent=1))

    # ── 제외축 M7: 계기불량 대장 (2026-11-13, 영준님 "리스트에서 제외할 자료") ──
    #   목록·매칭 = scripts/bad_ledger.py(미조치와 공용) — 계기번호 정확 일치만. 게이트 기대치(pm)도 같이 줄인다.
    #   재생성 없이 이 축만 적용 = python3 scripts/bad_ledger.py --apply-michunggu
    import bad_ledger as _BL
    _bh = _BL.hits(map_rows + pend_rows)
    if _bh:
        _bs = {nm(r['계기번호']) for r, _, _ in _bh}
        EX.stage(EX.L_MICH, [EX.row(EX.L_MICH, 'M7', r, _BL.reason(v, f), f"대장 장소 {v.get('장소', '')}")
                             for r, v, f in _bh])
        map_rows = [x for x in map_rows if nm(x['계기번호']) not in _bs]
        pend_rows = [x for x in pend_rows if nm(x['계기번호']) not in _bs]
        _fx7 = {nm(k): nm(v[0]) for k, v in METER_TYPO_FIX.items()}
        pm = [m for m in pm if _fx7.get(m, m) not in _bs]
    log(f'계기불량 대장 제외(M7) {len(_bh)}건')

    # ── 미보강으로 옮긴 계기 (2026-12-15, 영준님 — 미보강 리스트 신설, 영구 축) ──
    #   목록 data/reference/mibogang_moved_20261215.json · 매칭 scripts/mibogang_moved.py(계기번호 정확 일치).
    #   재생성 없이 이 축만 적용 = python3 scripts/mibogang_moved.py --apply-25. 게이트 기대치(pm)도 같이 줄인다.
    import mibogang_moved as _MB
    _mb = _MB.moved_of('미청구')
    _mbn = sum(1 for x in map_rows + pend_rows if nm(x['계기번호']) in _mb)
    map_rows = [x for x in map_rows if nm(x['계기번호']) not in _mb]
    pend_rows = [x for x in pend_rows if nm(x['계기번호']) not in _mb]
    _fxb = {nm(k): nm(v[0]) for k, v in METER_TYPO_FIX.items()}
    pm = [m for m in pm if _fxb.get(m, m) not in _mb]
    log(f'미보강으로 옮긴 계기 제외 {_mbn}건 (목록 {len(_mb)})')

    # ── 완료·불가 아카이브 (2026-11-07) — 끝나서 옮긴 계기를 지도에 되살리지 않는다 ──
    #   scripts/archive_done_sites.py 가 data/michunggu-completed-archive-*.json 으로 옮긴 계기는
    #   다시 빌드해도 빠진 채로 둔다. 게이트 기대치(pm)도 같이 줄인다.
    from datasets import archived_meters
    _arch = archived_meters('m', nm)
    if _arch:
        _na = len(map_rows) + len(pend_rows)
        map_rows = [x for x in map_rows if nm(x['계기번호']) not in _arch]
        pend_rows = [x for x in pend_rows if nm(x['계기번호']) not in _arch]
        _fx = {nm(k): nm(v[0]) for k, v in METER_TYPO_FIX.items()}
        pm = [m for m in pm if _fx.get(m, m) not in _arch]
        log(f'완료·불가 아카이브 {len(_arch):,}계기 — 산출에서 {_na - len(map_rows) - len(pend_rows):,}건 뺌')

    OUT_MAP.write_text(json.dumps(map_rows, ensure_ascii=False, indent=1))
    OUT_PEND.write_text(json.dumps(pend_rows, ensure_ascii=False, indent=1))
    log(f'저장 {OUT_MAP}  {len(map_rows):,}건')
    log(f'저장 {OUT_PEND}  {len(pend_rows):,}건')

    # ── 검증 게이트 ─────────────────────────────────────────────────────────
    log('\n=== 검증 게이트 ===')
    _fixmap = {nm(k): nm(v[0]) for k, v in METER_TYPO_FIX.items()}
    src = {_fixmap.get(m, m) for m in pm}
    got = {nm(x['계기번호']) for x in map_rows} | {nm(x['계기번호']) for x in pend_rows}
    alpha_src = sum(1 for x in src if re.search(r'[A-Za-z]', x))
    alpha_out = sum(1 for x in map_rows + pend_rows
                    if re.search(r'[A-Za-z]', str(x['계기번호'])))
    dup = len(map_rows) + len(pend_rows) - len(got)
    nullc = sum(1 for x in map_rows if x['lat'] is None or x['lng'] is None)
    checks = [
        (f'지도 {len(map_rows):,} + 대기 {len(pend_rows):,} = {len(map_rows)+len(pend_rows):,}'
         f' (기대 {len(pm):,})', len(map_rows) + len(pend_rows) == len(pm)),
        (f'계기 차집합 — 목록에만 {len(src-got)} · 산출에만 {len(got-src)}'
         + (f'  {sorted(src-got)[:5]}' if src-got else '')
         + (f'  {sorted(got-src)[:5]}' if got-src else ''), src == got),
        (f'영문자 접두 목록 {alpha_src} · 산출 {alpha_out}', alpha_src == alpha_out),
        (f'lat/lng null {nullc}건', nullc == 0),
        (f'중복 계기번호 {dup}건', dup == 0),
    ]
    ok = True
    for msg, good in checks:
        log(f'  [{"OK" if good else "실패"}] {msg}')
        ok &= good
    # ★변대주 3축 게이트 — 실패하면 산출물을 내지 않는다(영준님 2026-09-20)
    import importlib.util as _iu
    _vs = _iu.spec_from_file_location('vb', str(ROOT / 'scripts/validate_bdju.py'))
    VB = _iu.module_from_spec(_vs)
    _vs.loader.exec_module(VB)
    bd_err = 0
    for rows_, lab in ((map_rows, 'michunggu-data'), (pend_rows, 'michunggu-pending')):
        n_, msgs = VB.check_records(rows_, lab)
        bd_err += n_
        for m_ in msgs:
            log('  ' + m_)
    log(f'  [{"OK" if bd_err == 0 else "실패"}] 변대주 3축 게이트 — 어긋난 값 {bd_err:,}')
    ok = ok and bd_err == 0

    log('  판정: ' + ('OK' if ok else '★게이트 불통과'))
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
