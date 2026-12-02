#!/usr/bin/env python3
"""Copy status records of HPGP meters moved from 미조치(lte) to 미조치 — '주소|미조치lte' -> '주소|미조치' (2026-12-02).

영준님 2026-12-02 "지도 hpgp를 미조치리스트로 옮기고 Lte만 남기는". The builder (scripts/build_michochi_data.py)
now puts DCU 통신방식 HPGP meters in 미조치. Their old records sit on the lte key; this copies them to the 미조치 key.

Keys are computed, not assumed: old key = status key of the meter in the lte files BEFORE the move (--before-dir,
a copy of data/michochi-lte/), new key = status key of the same meter in data/michochi/ AFTER the move.
Both use scripts/status_key.py (namespaced categories are keyed per list, so only that list's rows matter).

Rules (PM order 2026-12-02, same as migrate_michochi_lte_keys.py):
  - Site fields (state, reason, rework, updatedAt, updatedBy, updatedByName) copied as they are.
    meterChecks / failedMeters: only the moved (HPGP) meters of that key. Nothing left -> not written.
  - syncAt = server time ({".sv": "timestamp"}), otherwise phones never get it (delta range).
  - migratedFrom = old key.
  - The old lte key is never deleted (LTE meters at the same address still use it; it is also the rollback basis).
  - A new key that already has a record is not touched; it is reported (conflict).
  - Reported separately:
      merged   = the new 미조치 key also holds meters that were already in 미조치 (PLC/K-DCU) — a copied state
                 would show on those meters too. --skip-merged copies only meterChecks/failedMeters there
                 (no site state).
      lteStays = the old lte key keeps LTE meters after the move — the lte marker keeps its state, the HPGP
                 meters get a copy.

  python3 scripts/migrate_michochi_hpgp_keys.py --before-dir <dir>                # dry run (default): live GET only
  python3 scripts/migrate_michochi_hpgp_keys.py --before-dir <dir> --ws-file ws.json
  python3 scripts/migrate_michochi_hpgp_keys.py --before-dir <dir> --out plan.json
  python3 scripts/migrate_michochi_hpgp_keys.py --before-dir <dir> --go           # live write — PM only, after approval
"""
import argparse
import copy
import glob
import json
import sys
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import status_key as S  # noqa: E402
from fb_rest import authed  # noqa: E402

DB_URL = "https://ami-work-1c49a-default-rtdb.asia-southeast1.firebasedatabase.app"
WS_PATH = "workStatus/charger4eleccar"
C_CAT, L_CAT = "미조치", "미조치lte"
SITE_FIELDS = ("state", "reason", "rework", "updatedAt", "updatedBy", "updatedByName")


def _req(method, path, body=None, query=""):
    url = f"{DB_URL}/{urllib.parse.quote(path)}.json" + (f"?{query}" if query else "")
    headers = {}
    data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
    if data is not None:
        headers["Content-Type"] = "application/json"
    r = urllib.request.Request(authed(url), data=data, method=method, headers=headers)
    with urllib.request.urlopen(r, timeout=180) as resp:
        return json.loads(resp.read().decode() or "null")


def rows_of(folder, cat):
    out = []
    for f in sorted(glob.glob(str(Path(folder) / "*.json"))):
        for r in json.loads(Path(f).read_text(encoding="utf-8")):
            r = dict(r)
            r["category"] = cat
            out.append(r)
    if not out:
        sys.exit(f"no rows in {folder}")
    return out


def keys_by_meter(rows):
    bm, _ = S.build_status_key_index(rows)
    return {str(r["계기번호"]): S.status_key_of(r, bm) for r in rows}


def filtered(rec, meters, with_site=True):
    out = {f: copy.deepcopy(rec[f]) for f in SITE_FIELDS if f in rec} if with_site else {}
    for f in ("meterChecks", "failedMeters"):
        sub = rec.get(f)
        if isinstance(sub, dict):
            keep = {mk: copy.deepcopy(v) for mk, v in sub.items() if S.decode_key(mk) in meters}
            if keep:
                out[f] = keep
    if "state" not in out and not out.get("meterChecks") and not out.get("failedMeters"):
        return None
    return out


def summary(rec, meters):
    mc = rec.get("meterChecks") or {}
    fm = rec.get("failedMeters") or {}
    return {
        "state": rec.get("state"), "updatedAt": rec.get("updatedAt"), "updatedByName": rec.get("updatedByName"),
        "checked": sorted(S.decode_key(k) for k, v in mc.items() if isinstance(v, dict) and v.get("checked")
                          and S.decode_key(k) in meters),
        "failed": sorted(S.decode_key(k) for k in fm if S.decode_key(k) in meters),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--before-dir", required=True, help="copy of data/michochi-lte/ taken before the move")
    ap.add_argument("--go", action="store_true", help="write to the live DB (PM only)")
    ap.add_argument("--ws-file", default="", help="saved workStatus JSON (dry run only)")
    ap.add_argument("--skip-merged", action="store_true", help="merged keys: copy meter checks/failed only, no site state")
    ap.add_argument("--out", default="", help="save the plan as JSON")
    a = ap.parse_args()
    if a.go and a.ws_file:
        sys.exit("--go must re-read the live DB — cannot be combined with --ws-file")

    before_l = rows_of(a.before_dir, L_CAT)
    after_c = rows_of(ROOT / "data/michochi", C_CAT)
    after_l = rows_of(ROOT / "data/michochi-lte", L_CAT)
    old_key = keys_by_meter(before_l)
    new_key_c = keys_by_meter(after_c)
    new_key_l = keys_by_meter(after_l)
    moved = sorted(m for m in old_key if m in new_key_c)
    moved_set = set(moved)
    if moved_set & set(new_key_l):
        sys.exit("a meter is in both 미조치 and lte after the move — wrong --before-dir?")
    # Meters dropped by another axis after the move (e.g. 합동 철거 axis on a later build) are neither in 미조치
    # nor in lte now. Their records stay where they are — reported, not copied.
    dropped = sorted(set(old_key) - moved_set - set(new_key_l))
    if len(dropped) > 50:
        sys.exit(f"{len(dropped)} before-lte meters are in neither list now — wrong --before-dir?")
    if dropped:
        print(f"dropped from both lists since the move (other exclusion axes, not copied) {len(dropped)}: "
              + ", ".join(f"{m} {old_key[m]}" for m in dropped))
    hp = Counter(str(r.get("DCU통신방식") or "") for r in before_l if str(r["계기번호"]) in moved_set)
    print(f"moved meters {len(moved):,} (DCU통신방식 {dict(hp)}) · after: 미조치 {len(after_c):,} · lte {len(after_l):,}")

    pairs = {}                                   # old lte key -> {new key -> set(meters)}
    for m in moved:
        pairs.setdefault(old_key[m], {}).setdefault(new_key_c[m], set()).add(m)
    split = {o: n for o, n in pairs.items() if len(n) > 1}
    if split:
        print(f"note: {len(split)} old keys map to more than one new key: {list(split)[:3]}")
    c_members = {}                               # new 미조치 key -> meters NOT moved (already in 미조치)
    for m, k in new_key_c.items():
        if m not in moved_set:
            c_members.setdefault(k, set()).add(m)
    l_left = {}
    for m, k in new_key_l.items():
        l_left.setdefault(k, set()).add(m)
    swap_ok = sum(1 for o, ns in pairs.items() for n in ns if o[: -len(L_CAT)] + C_CAT == n)
    print(f"old keys {len(pairs):,} · new keys {sum(len(v) for v in pairs.values()):,} · "
          f"new = old with suffix swapped {swap_ok:,}")

    ws = json.loads(Path(a.ws_file).read_text(encoding="utf-8")) if a.ws_file else (_req("GET", WS_PATH) or {})
    print(f"workStatus {len(ws):,} keys")

    plan, conflicts, merged, lte_stays, empty = {}, [], [], [], []
    for old, news in sorted(pairs.items()):
        rec = ws.get(S.encode_key(old))
        if not isinstance(rec, dict):
            continue
        for new, ms in sorted(news.items()):
            others = c_members.get(new, set())
            stays = l_left.get(old, set())
            info = {"old": old, "new": new, "moved": sorted(ms), "movedRec": summary(rec, ms)}
            if stays:
                lte_stays.append({**info, "lteMeters": sorted(stays), "lteRec": summary(rec, stays)})
            if others:
                merged.append({**info, "michochiMeters": sorted(others),
                               "michochiRec": summary(ws.get(S.encode_key(new)) or {}, others)})
            if S.encode_key(new) in ws:
                conflicts.append({**info, "existing": ws[S.encode_key(new)]})
                continue
            out = filtered(rec, ms, with_site=not (others and a.skip_merged))
            if out is None:
                empty.append(old)
                continue
            out["syncAt"] = {".sv": "timestamp"}
            out["migratedFrom"] = old
            plan[new] = out

    st = Counter(v.get("state") for v in plan.values())
    n_chk = sum(1 for v in plan.values() for x in (v.get("meterChecks") or {}).values()
                if isinstance(x, dict) and x.get("checked"))
    n_fail = sum(len(v.get("failedMeters") or {}) for v in plan.values())
    print(f"keys to write {len(plan):,} (state {dict(st)}) · meter checks {n_chk:,} · failed meters {n_fail:,}")
    print(f"conflicts (new key already has a record, not touched) {len(conflicts):,} · "
          f"nothing for moved meters {len(empty):,}")
    print(f"merged with existing 미조치 meters (record present) {len(merged):,}"
          + (" — --skip-merged: no site state copied there" if a.skip_merged else ""))
    for x in merged:
        print(f"   {x['new']} · moved {len(x['moved'])} state {x['movedRec']['state']} {x['movedRec']['updatedByName']}"
              f" · 미조치 already {len(x['michochiMeters'])} state {x['michochiRec']['state']}")
    print(f"old lte key keeps LTE meters (record present) {len(lte_stays):,}")
    for c in conflicts:
        print(f"   conflict {c['new']} (old {c['old']}) existing state {c['existing'].get('state')}"
              f" · moved checks {len(c['movedRec']['checked'])} failed {len(c['movedRec']['failed'])} not copied")
    if a.out:
        Path(a.out).write_text(json.dumps({"plan": plan, "merged": merged, "lteStays": lte_stays,
                                           "conflicts": conflicts, "empty": empty},
                                          ensure_ascii=False, indent=1), encoding="utf-8")
        print("plan saved:", a.out)

    if not a.go:
        print("[dry run] no writes — --go is the PM's, after approval")
        return
    fresh = _req("GET", WS_PATH, query="shallow=true") or {}
    late = [k for k in plan if S.encode_key(k) in fresh]
    for k in late:
        plan.pop(k)
    if late:
        print(f"new keys got a record after the dry run — skipped {len(late)}: {late[:5]}")
    if not plan:
        print("nothing to write")
        return
    body = {S.encode_key(k): v for k, v in plan.items()}
    _req("PATCH", WS_PATH, body)
    print(f"[go] wrote {len(body):,} keys to {WS_PATH} (old keys untouched)")


if __name__ == "__main__":
    main()
