#!/usr/bin/env python3
"""미보강 move-off axis (2026-12-15, 영준님 — 미보강 리스트 신설) — 미조치·미조치(lte)·25미청구·25년불가 shared.

The meters that moved to the new public list '미보강' leave their old list. The list of moved meters is
data/reference/mibogang_moved_20261215.json [{계기번호, 리스트(category), 상태키}], written by
scripts/build_mibogang_data.py. Match = exact meter number inside that list's category (no guessing).
A site that loses every meter disappears; a site that loses some keeps its status key (key_check gates it).
Old workStatus is never touched.

Used by
  scripts/build_michochi_data.py               — 미조치 · 미조치(lte) permanent axis (after 계기불량 대장)
  scripts/build_michunggu_dataset_20260918.py  — 25미청구 (after M7)
  scripts/build_michunggu_bulga_20260920.py    — 25년불가 (after B10)
  python3 scripts/mibogang_moved.py --apply-25
      — apply only this axis to the 25미청구 / 25년불가 map + pending files now (no rebuild: a full rebuild
        reads the ledger loaded since 9/29 and moves other axes too — same reason as bad_ledger --apply-michunggu).
        Idempotent. Checks that every remaining meter keeps its status key.
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
MOVED = [ROOT / 'data/reference/mibogang_moved_20261215.json']
FILES_25 = [('data/michunggu-data.json', '미청구'), ('data/michunggu-pending.json', '미청구'),
            ('data/michunggu-bulga-data.json', '미청구불가'), ('data/michunggu-bulga-pending.json', '미청구불가')]


def norm_meter(v):
    s = re.sub(r'[\s-]', '', str(v if v is not None else '')).upper()
    return s.zfill(11) if s.isdigit() else s


def load():
    """category -> set of normalized meter numbers moved to 미보강."""
    out = {}
    for p in MOVED:
        if not p.exists():
            continue
        for r in json.loads(p.read_text(encoding='utf-8')):
            out.setdefault(r['리스트'], set()).add(norm_meter(r['계기번호']))
    return out


def moved_of(category):
    return load().get(category, set())


def drop(rows, category, key='계기번호'):
    """-> (kept rows, dropped rows) for that list."""
    s = moved_of(category)
    keep, gone = [], []
    for r in rows:
        (gone if norm_meter(r.get(key)) in s else keep).append(r)
    return keep, gone


def status_keys(rows, category):
    """계기번호 -> status key, computed like the map (scripts/status_key.py)."""
    import status_key as S
    rs = [dict(r, category=category) for r in rows]
    idx = S.build_status_key_index(rs)
    bm = idx[0] if isinstance(idx, tuple) else idx
    return {(r.get('계기번호'), r.get('주소')): S.status_key_of(r, bm) for r in rs}


def key_check(before, after, category):
    """Every remaining meter keeps the key it had before the move. Returns the list of changes."""
    kb, ka = status_keys(before, category), status_keys(after, category)
    return [(k, kb.get(k), v) for k, v in ka.items() if kb.get(k) != v]


def apply_25():
    bad_all = []
    for f, cat in FILES_25:
        p = ROOT / f
        if not p.exists():
            continue
        rows = json.loads(p.read_text(encoding='utf-8'))
        keep, gone = drop(rows, cat)
        if gone:
            if not f.endswith('pending.json'):
                bad = key_check(rows, keep, cat)
                if bad:
                    bad_all += bad
                    print(f'★{f}: status key would change for {len(bad)} meters {bad[:3]}')
                    continue
            p.write_text(json.dumps(keep, ensure_ascii=False, indent=1), encoding='utf-8')
        print(f'{f}: {len(rows):,} -> {len(keep):,} (미보강으로 {len(gone)} · 개소 '
              f'{len({r.get("주소") for r in rows}):,} -> {len({r.get("주소") for r in keep}):,})')
    return 1 if bad_all else 0


if __name__ == '__main__':
    if '--apply-25' in sys.argv:
        sys.exit(apply_25())
    print({k: len(v) for k, v in load().items()})
