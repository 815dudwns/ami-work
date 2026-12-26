#!/usr/bin/env python3
"""Meter number -> 변대주 index for the helper (tester only, 2026-12-26 PM dispatch).

The helper on a worker's phone cannot reach the Mac backend, so it needs the same answer
`/api/bdju` gives (아미큐 변대주 자동조회) as a file: data/meter-bdju-index.json.

★The rule is NOT rewritten here. This script takes the rule's own source out of
  cst-input/backend/app.py (the functions and tables listed in WANT, by AST) and runs it.
  app.py itself is not imported: importing it restores the awms session, cleans archives and
  mounts the app — none of that belongs in a data build.
  The only thing replaced is `_sd_cached` (speed): the backend scans three lists for every
  call, which is fine for one meter and too slow for all of them. The replacement hands the
  real `_bdju_ilban` the rows of the same list whose meter number matches, in file order, so
  the loop inside `_bdju_ilban` sees the same candidates in the same order. `--verify N`
  checks that against the untouched code path.

Output (plain, data/ is git-ignored): {"__v":1,"__n":<meters>,"b":{"<변대주>":"<meter> <meter> ..."}}
  Only meters with a non-empty answer are in it; a meter that is absent means "leave empty".
  Publish only as enc/ ciphertext (scripts/publish_enc_data.py EXTRA) — never as a plain file.

    python3 scripts/gen_meter_bdju_index.py --data-root /Users/.../ami-work            # dry run, prints counts
    python3 scripts/gen_meter_bdju_index.py --data-root <main> --out-dir <dir> --go    # write <dir>/meter-bdju-index.json
    python3 scripts/gen_meter_bdju_index.py --data-root <main> --verify 400             # fast path vs untouched path
    python3 scripts/gen_meter_bdju_index.py --data-root <main> --out-dir <dir> --go --dump-answers <dir>/answers.json
    node scripts/test_helper_bdju.js <dir>/meter-bdju-index.json <dir>/answers.json     # helper lookup vs the rule, every meter

Run where the plain data is (main checkout). Default --data-root = this repo.
"""
import argparse
import ast
import glob
import json
import os
import random
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
APP = HERE / 'cst-input' / 'backend' / 'app.py'

# Everything `_bdju_ilban` needs, by name. If app.py renames one, the build stops (see load_rule).
WANT = [
    'MICHUNGGU_FILE', 'MICHUNGGU_BULGA_FILE', 'LIST_ARCHIVE_GLOB', 'list_files', 'norm_meter',
    '_AMIWORK_SD', '_bdju_cache', '_load_sd', '_sd_cached',
    '_BDJU_ILBAN_SOURCES', '_LEDGER_KEYS', '_js_truthy', '_js_str', '_pole_no_of',
    '_pole_meter_for_display', '_pole_copy_val', 'bdju_copy_val',
    '_MICHOCHI_GLOBS_FALLBACK', '_MICHOCHI_CATEGORIES', '_LTE_IN_DCU', '_strip_lte_dcu',
    '_michochi_globs', '_MICHOCHI_GLOBS', '_bdju_mc', '_is_mibogang_file', '_michochi_bdju_map',
    '_mibogang_bdju', '_bdju_ilban',
]


def load_rule(data_root: Path) -> dict:
    """Run the wanted top-level definitions of app.py in a clean namespace. ROOT = data_root."""
    tree = ast.parse(APP.read_text(encoding='utf-8'))
    ns = {'ROOT': data_root, 'Path': Path, 're': re, 'os': os, 'glob': glob, 'json': json,
          '__builtins__': __builtins__}
    found = set()
    for node in tree.body:
        names = []
        if isinstance(node, ast.FunctionDef):
            names = [node.name]
        elif isinstance(node, ast.Assign):
            names = [t.id for t in node.targets if isinstance(t, ast.Name)]
        if not names or not all(n in WANT for n in names):
            continue
        mod = ast.Module(body=[node], type_ignores=[])
        exec(compile(mod, str(APP), 'exec'), ns)  # noqa: S102 — our own source file
        found.update(names)
    missing = [n for n in WANT if n not in found]
    if missing:
        sys.exit(f'★app.py no longer defines {missing} — update WANT in {Path(__file__).name}')
    return ns


def universe(ns: dict):
    """Every normalised meter number in the lists the rule reads, and the rows of the three
    linear lists grouped by meter (file order kept)."""
    norm = ns['norm_meter']
    by_src = {}
    meters = set()
    for key, path in ns['_BDJU_ILBAN_SOURCES']:
        rows = ns['_sd_cached'](key, path)          # the real loader (map file first, then archives)
        idx = {}
        for m in rows:
            k = norm(m.get('계기번호'))
            if k:
                idx.setdefault(k, []).append(m)
                meters.add(k)
        by_src[key] = idx
    ns['_michochi_bdju_map']()                      # fills _bdju_mc map + mbg
    meters.update(ns['_bdju_mc']['map'])
    meters.update(ns['_bdju_mc']['mbg'])
    return meters, by_src


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--data-root', default=str(HERE))
    ap.add_argument('--out-dir', default=None)
    ap.add_argument('--go', action='store_true')
    ap.add_argument('--verify', type=int, default=0, metavar='N')
    ap.add_argument('--dump-answers', default=None, metavar='FILE',
                    help='write {meter: answer} for every meter seen, empty answers too (for scripts/test_helper_bdju.js)')
    a = ap.parse_args()
    data_root = Path(a.data_root).resolve()
    if not (data_root / 'data' / 'site-data.json').exists():
        sys.exit(f'★no plain data under {data_root}/data — run with --data-root <main checkout>')

    ns = load_rule(data_root)
    slow_sd = ns['_sd_cached']
    meters, by_src = universe(ns)
    cur = {'want': ''}

    def fast_sd(key, path):                         # same rows `_bdju_ilban` would match, same order
        return by_src[key].get(cur['want'], [])

    def ask(mid, fast=True):
        cur['want'] = ns['norm_meter'](mid)
        ns['_sd_cached'] = fast_sd if fast else slow_sd
        try:
            return ns['_bdju_ilban'](mid)
        finally:
            ns['_sd_cached'] = slow_sd

    ans = {}
    for k in sorted(meters):
        v = ask(k)
        if v:
            ans[k] = v
    groups = {}
    for k, v in ans.items():
        groups.setdefault(v, []).append(k)
    out = {'__v': 1, '__n': len(ans), 'b': {v: ' '.join(ks) for v, ks in sorted(groups.items())}}
    text = json.dumps(out, ensure_ascii=False, separators=(',', ':'))
    ok8 = sum(1 for v in ans.values() if re.match(r'^[0-9A-Z]{8}$', re.sub(r'\s+', '', v).upper()))
    print(f'meters seen {len(meters)} · with 변대주 {len(ans)} · distinct 변대주 {len(groups)} · '
          f'8-char values {ok8} · other shapes {len(ans) - ok8} · plain {len(text.encode("utf-8"))} bytes')

    if a.verify:
        rnd = random.Random(20261226)
        pool = sorted(meters)
        linear = sorted({k for idx in by_src.values() for k in idx})
        sample = rnd.sample(pool, min(a.verify, len(pool))) + rnd.sample(linear, min(a.verify, len(linear)))
        bad = [(k, ask(k), ask(k, fast=False)) for k in sample]
        bad = [b for b in bad if b[1] != b[2]]
        print(f'verify: {len(sample)} meters, fast path vs untouched path mismatches {len(bad)}')
        for b in bad[:10]:
            print('  ', b)
        if bad:
            sys.exit(1)

    if a.dump_answers:
        Path(a.dump_answers).write_text(json.dumps({k: ans.get(k, '') for k in sorted(meters)}, ensure_ascii=False),
                                        encoding='utf-8')
        print(f'answers -> {a.dump_answers}')

    if a.go:
        out_dir = Path(a.out_dir) if a.out_dir else data_root / 'data'
        out_dir.mkdir(parents=True, exist_ok=True)
        p = out_dir / 'meter-bdju-index.json'
        p.write_text(text, encoding='utf-8')
        print(f'wrote {p}')
    else:
        print('dry run — add --go to write')


if __name__ == '__main__':
    main()
