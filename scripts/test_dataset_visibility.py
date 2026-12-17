#!/usr/bin/env python3
"""Which lists each account sees on the map — menu/markers (DATASETS) and search (datasetVisibleToUser).

Runs the real js/auth.js + js/config.js + js/datasets.js in node with a stubbed localStorage session, the same
load order as map.html. Search hides a whole slot (map file AND its completed archives) when
datasetVisibleToUser(reg) is false (js/map.js loadSearchIndex `visible`, runSearch `if (!sl.visible) continue`),
so the check per registry entry covers search too.

2026-12-08 (영준님 "합동시공 / 한산교체를 제외한 리스트를 당분간 비공개로 돌릴거야 당연히 나빼고"):
  admin (owner)  -> every map list except 광명(kmtest)
  user09 (staff) -> 합동 · 한산교체 · 미보강 only
  user01 (plain) -> 합동 · 한산교체 · 미보강 only
  kmtest         -> 광명 · 추가 (unchanged)
2026-12-15: new public list 미보강 (meters moved off 미조치·미조치(lte)·25미청구·25년불가, which stay admin-only).
Also: the stats index / helper labels must keep the hidden lists (statsEvenIfGroup) — checked on scripts/datasets.py.

  python3 scripts/test_dataset_visibility.py
"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

HIDDEN = {"미청구", "미청구불가", "미조치", "미조치lte", "미보강완료", "미보강불가", "장애"}   # 2026-12-08 owner-only lists (+12-15 미보강(완료)·(불가), +12-17 장애)
PUBLIC_MAP = {"합동", "한산교체", "미보강"}   # 2026-12-15 미보강 added (public)

NODE = r"""
const fs = require('fs'), vm = require('vm');
const [root, sessJson] = process.argv.slice(1);
const store = {};
if (sessJson !== 'null') store['ami_auth'] = sessJson;
const ctx = { console, localStorage: { getItem: k => (k in store ? store[k] : null), setItem() {}, removeItem() {} } };
vm.createContext(ctx);
let src = '';
for (const f of ['js/fb-config.js', 'js/auth.js', 'js/config.js', 'js/datasets.js']) {
    const p = root + '/' + f;
    if (fs.existsSync(p)) src += fs.readFileSync(p, 'utf8') + '\n;\n';
}
src += `({ map: DATASETS.map(d => d.category),
          search: DATASET_REGISTRY.filter(d => d.category && datasetVisibleToUser(d)).map(d => d.category),
          stats: DATASET_STATS_OPTS.map(o => o.key) })`;
process.stdout.write(JSON.stringify(vm.runInContext(src, ctx)));
"""

ACCOUNTS = {
    "admin": {"id": "admin", "name": "관리자", "role": "admin"},
    "user09": {"id": "user09", "name": "윤용운", "role": "worker"},
    "user01": {"id": "user01", "name": "작업자", "role": "worker"},
    "kmtest": {"id": "kmtest", "name": "광명", "role": "worker"},
}


def run(sess):
    out = subprocess.run(["node", "-e", NODE, str(ROOT), json.dumps(sess, ensure_ascii=False)],
                         capture_output=True, text=True)
    if out.returncode:
        sys.exit("node failed: " + out.stderr[-800:])
    return json.loads(out.stdout)


def main():
    fails = []
    res = {k: run(v) for k, v in ACCOUNTS.items()}
    for k, r in res.items():
        print(f"{k:7s} map {r['map']}\n        search {r['search']}\n        stats {r['stats']}")
    a, s9, s1, km = (set(res[k]["map"]) for k in ("admin", "user09", "user01", "kmtest"))
    if not HIDDEN <= a:
        fails.append(f"admin is missing {HIDDEN - a}")
    for name, m in (("user09", s9), ("user01", s1)):
        if m != PUBLIC_MAP:
            fails.append(f"{name} map lists {sorted(m)} != {sorted(PUBLIC_MAP)}")
        sr = set(res[name]["search"])
        if sr & HIDDEN:
            fails.append(f"{name} search still shows {sorted(sr & HIDDEN)}")
    if km != {"광명", "추가"}:
        fails.append(f"kmtest map lists changed: {sorted(km)}")
    if "광명" in a:
        fails.append("admin sees 광명")

    import datasets as D
    src_codes = {c for c, _p, _m in D.stats_sources()}
    for code in ("m", "u", "c", "l", "b", "d", "f"):
        if code not in src_codes:
            fails.append(f"stats_sources() lost '{code}' — statsEvenIfGroup missing?")
    print("stats_sources codes", sorted(src_codes))

    if fails:
        print("FAIL\n  " + "\n  ".join(fails))
        sys.exit(1)
    print("PASS — 관리자 전부 · 다른 계정 지도·검색은 합동·한산교체·미보강만 · 광명 그대로 · 통계 원천에 네 리스트+미보강")


if __name__ == "__main__":
    main()
