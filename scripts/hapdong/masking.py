"""awms 계기관리(WEB) 마스킹 방어 — 합동 원천 fmpMtr1000/selectList (KDN 공지 2026-12-17 18:30~21:30 패치).

공지: 목록에서 계기번호·고객번호·주소(3번째 마디 이후)를 마스킹, 선택 시 해제, 엑셀도 마스킹.
  마스킹 대상 칸 = WHM_NO(철거계기) · WHM_NO10(부설계기) · CNTR_NO(고객번호) · WRK_PLCE_ADDR_CTT(주소). 행 고유키 = CONS_TGT_SEQNO.

규칙(조용히 깨진 값 올리기 금지):
  * 받은 행의 위 칸에 '*' 가 있으면, 이미 받아 둔 원본(같은 CONS_TGT_SEQNO, 마스킹 안 된 값)으로 메운다.
  * 하나라도 못 메우면 그 행은 '마스킹됨' — 지도·원본 rows 에 넣지 않고 따로 모아 보고한다.
  * 계기번호 법칙 ^[0-9A-Z]{2}[0-9]{9}$ 은 '*' 를 이미 거른다(빌더·validate_bdju).
"""
import json
import re
from pathlib import Path

MASK_FIELDS = ('WHM_NO', 'WHM_NO10', 'CNTR_NO', 'WRK_PLCE_ADDR_CTT')
KEY = 'CONS_TGT_SEQNO'


ADDR_FIELD = 'WRK_PLCE_ADDR_CTT'
_ADDR_MASK = re.compile(r'\*{3,}\s*$')    # 주소는 끝이 '***' 일 때만 — 원래 주소 상세에 '*9층'·'(**)' 같은 글자가 있다(패치 전 원천 12건)
_DONG_NUM = re.compile(r'(?<=[가-힣])\d+(?=가(?:\s|$))')   # 동 이름 안의 숫자(종로3가·을지로2가·장충동2가) — 지번이 아니다
_ROAD_NUM = re.compile(r'[가-힣]\S*(?:로|길)\s*$')   # 도로명 이름 안의 숫자(동일로192길·상계로10길) — 건물번호가 아니다. 끝 마디가 도로명일 때만


def is_masked(v, field=''):
    s = str(v if v is not None else '')
    if field == ADDR_FIELD:
        # 패치 실측(2026-12-18 PM): 주소는 '***' 가 아니라 '서울특별시 구 동' 까지만 오고 지번 이후가 잘린다.
        #   → 끝 '***' 이거나, 비어 있지 않은데 숫자(지번·번지)가 하나도 없고 3마디 이하면 마스킹으로 본다.
        t = s.strip()
        if not t:
            return False
        #   ★2026-12-21: '서울특별시 종로구 종로3가' 처럼 동 이름에 숫자가 든 곳은 그 숫자 때문에 위 판정을 빠져나가
        #     지번 없는 주소 그대로 지도에 올라갈 뻔했다(직할 58행 — 한 상태키에 29계기). 동 이름 숫자는 빼고 본다.
        if _ADDR_MASK.search(t):
            return True
        #   ★2026-12-24: 도로명 주소도 같은 구멍 — '서울특별시 노원구 동일로192길' 은 길 이름 숫자 때문에 빠져나갔다(건물번호 없음).
        return not re.search(r'[0-9]', _ROAD_NUM.sub('', _DONG_NUM.sub('', t))) and len(t.split()) <= 3
    return '*' in s


def masked_fields(row):
    return [f for f in MASK_FIELDS if is_masked(row.get(f), f)]


def held_index(inbox, skip=()):
    """CONS_TGT_SEQNO -> {칸: 마스킹 안 된 값} — inbox 의 hapdong_raw_*.json 전부(skip 파일 이름은 뺌). 뒤 파일이 이긴다."""
    idx = {}
    for p in sorted(Path(inbox).glob('hapdong_raw_*.json')):
        if p.name in skip:
            continue
        try:
            rows = json.loads(p.read_text(encoding='utf-8')).get('rows') or []
        except Exception:
            continue
        for r in rows:
            k = r.get(KEY)
            if k is None:
                continue
            d = idx.setdefault(k, {})
            for f in MASK_FIELDS:
                v = r.get(f)
                if v not in (None, '') and not is_masked(v, f):
                    d[f] = v
    return idx


def unmask_rows(rows, idx):
    """-> (쓸 행, 마스킹됨 행, 메운 칸 수). 쓸 행은 메운 칸을 __unmasked 에 적는다(원 마스킹 값은 __masked 에)."""
    ok, bad, filled = [], [], 0
    for r in rows:
        mf = masked_fields(r)
        if not mf:
            ok.append(r)
            continue
        held = idx.get(r.get(KEY)) or {}
        if all(f in held for f in mf):
            r['__masked'] = {f: r[f] for f in mf}
            for f in mf:
                r[f] = held[f]
            r['__unmasked'] = mf
            filled += len(mf)
            ok.append(r)
        else:
            # 받아 둔 칸은 먼저 메운다 — 해제 요청은 남은 칸만 부르게(열람 최소화). 행은 그대로 '마스킹됨'.
            got = [f for f in mf if f in held]
            if got:
                m = r.get('__masked') or {}
                m.update({f: r[f] for f in got})
                r['__masked'] = m
                for f in got:
                    r[f] = held[f]
                r['__unmasked'] = got
                filled += len(got)
            r['__maskedFields'] = [f for f in mf if f not in held]
            bad.append(r)
    return ok, bad, filled
