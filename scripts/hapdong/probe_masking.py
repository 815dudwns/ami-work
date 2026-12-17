#!/usr/bin/env python3
"""awms 계기관리(WEB) 마스킹 패치 확인 — 패치 전 표본과 지금 응답을 칸별로 비교해 한 장으로 찍는다(2026-12-17).

KDN 공지: 12/17 18:30~21:30 계기관리(WEB)-목록 계기번호·고객번호·주소(3번째 마디 이후) 마스킹, 선택 시 해제, 엑셀도 마스킹.
  = 합동 원천 fmpMtr1000/selectList.

    python3 scripts/hapdong/probe_masking.py [표본.json]     # 기본 data/inbox_hapdong/prepatch_sample_20261217.json

하는 일(읽기만 — awms 쓰기 0):
  * 표본 행의 WORK_DATE 날짜 · OFFICE_CD 지사로 selectList 를 한 번 부른다(fetch_awms.py 와 같은 세션·같은 조회 조건).
  * 칸 목록 비교: 늘어난 칸 · 없어진 칸.
  * 같은 CONS_TGT_SEQNO 행끼리 칸마다: 같음 / 다름(마스킹 '*' 포함) / 다름(그 밖).
  * 응답 전체에서 칸마다 '*' 든 행 수(주소는 끝 '***' 만 셈 — masking.py 와 같은 규칙).
  ★값은 찍지 않는다(고객 정보) — 칸 이름·건수·꼴(숫자는 9, 글자는 X 로 바꾼 모양)만.
"""
import json
import re
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from fetch_awms import load_session, query, OUT_DIR  # noqa: E402
from masking import MASK_FIELDS, KEY, is_masked  # noqa: E402


def shape(v):
    """값 대신 꼴만 — 숫자 9 · 한글/영문 X · '*' 그대로 · 길이 40 까지."""
    s = str(v if v is not None else '')
    s = re.sub(r'[0-9]', '9', s)
    s = re.sub(r'[A-Za-z가-힣]', 'X', s)
    return s[:40]


def main():
    sample_p = Path(sys.argv[1]) if len(sys.argv) > 1 else OUT_DIR / 'prepatch_sample_20261217.json'
    sample = json.loads(sample_p.read_text(encoding='utf-8'))
    if isinstance(sample, dict):
        sample = sample.get('rows') or []
    if not sample:
        sys.exit(f'표본이 비었다: {sample_p}')
    s0 = sample[0]
    day = re.sub(r'\D', '', str(s0.get('WORK_DATE') or ''))[:8]
    dept = str(s0.get('OFFICE_CD') or '')
    if len(day) != 8 or not dept:
        sys.exit(f'표본에서 날짜·지사를 못 읽음: WORK_DATE={s0.get("WORK_DATE")!r} OFFICE_CD={dept!r}')

    sid = load_session()
    params = {
        "dept1": str(s0.get('HDQR_CD') or '3970'), "dept2": dept, "wrkCl": "", "lvHvCl": "",
        "wrkYn": "", "wrkStep": "", "loginBupeId": "",
        "workStrDate": day + "0000", "workEndDate": day + "2359",
        "searchVal": "", "pPageNo": "1", "pRowCount": "5000",
        "sortKey": "", "matchYn": "N",
    }
    got = query(sid, params)
    if not isinstance(got, list):
        sys.exit(f'목록이 아닌 응답: {str(got)[:300]}')

    print(f'# 마스킹 확인 — {day} 지사 {dept} · 표본 {len(sample)}행({sample_p.name}) · 지금 응답 {len(got)}행')
    ks, kg = set(s0), set().union(*[set(r) for r in got]) if got else set()
    print(f'칸: 표본 {len(ks)} · 지금 {len(kg)} · 늘어남 {sorted(kg - ks)} · 없어짐 {sorted(ks - kg)}')

    by = {r.get(KEY): r for r in got}
    print('\n## 같은 행(CONS_TGT_SEQNO) 칸별 비교')
    cmp_ = Counter()
    for s in sample:
        g = by.get(s.get(KEY))
        if g is None:
            cmp_[('(행 없음)', '')] += 1
            continue
        for f in sorted(ks | set(g)):
            a, b = s.get(f), g.get(f)
            if a == b:
                continue
            kind = '다름 — 마스킹' if is_masked(b, f) else '다름 — 그 밖'
            cmp_[(f, kind)] += 1
            if f in MASK_FIELDS or kind.endswith('그 밖'):
                print(f'  {s.get(KEY)} {f:<18} {kind:<12} 전 {shape(a)!r} -> 지금 {shape(b)!r}')
    if not cmp_:
        print('  표본 행이 전부 그대로 — 아직 패치 전이거나 이 조회는 마스킹하지 않음')
    else:
        print('  요약', dict(cmp_))

    print('\n## 지금 응답 전체 — 칸마다 마스킹 든 행 수')
    for f in MASK_FIELDS:
        n = sum(1 for r in got if is_masked(r.get(f), f))
        ex = next((shape(r.get(f)) for r in got if is_masked(r.get(f), f)), '')
        print(f'  {f:<18} {n:>4} / {len(got)}  예 꼴 {ex!r}')
    other = Counter(f for r in got for f, v in r.items() if f not in MASK_FIELDS and '*' in str(v))
    if other:
        print(f'  그 밖 칸에 * : {dict(other)}')


if __name__ == '__main__':
    main()
