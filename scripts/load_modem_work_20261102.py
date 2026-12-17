#!/usr/bin/env python3
"""Load 모뎀작업리스트_20261102누적.xlsx into data/ami.db as table modem_work_20261102 (2026-12-16).

xlsx_to_db.py cannot take this file as is: the meter number is split into '계기번호1'(first 2) + '계기번호2'(9 digits)
and the MAC into '모뎀MAC1' + '모뎀MAC2'; row 2 is a sub-header (위험개소 하위 칸), not data.
Here: header = row 1 (empty / duplicate names get the sub-header text or col_N), data from row 3.
  계기번호_norm = 계기번호1 (left-pad 2 with 0 if it is a single digit) + 계기번호2 (left-pad 9) — letters kept, upper-cased.
  mac_norm      = 모뎀MAC1 + 모뎀MAC2, upper-cased, no padding (MAC has 11 or 12 characters — never zfill).
Idempotent: drops and recreates the table. snapshot = the date, src_file = the file name.

    python3 scripts/load_modem_work_20261102.py [--db data/ami.db]
    python3 scripts/load_modem_work_20261102.py --src <모뎀작업리스트_YYYYMMDD.xlsx> --date YYYYMMDD [--db data/ami.db]

★Next edition (영준님 2026-12-17 "최신 거 더 오면 그것으로 다시 할 거야"): the 미보강(완료) list = meters in the LATEST
  모뎀작업리스트 (+ the 9/18 cumulative modem_work_all). When a new file arrives (e.g. 모뎀작업리스트_20261215.xlsx):
    1. keep the original in data/inbox_jdg_<received>/
    2. python3 scripts/load_modem_work_20261102.py --src <that xlsx> --date 20261215 --db <main data/ami.db>
       -> table modem_work_20261215 (the date is in the name; the builder picks the largest modem_work_YYYYMMDD)
    3. python3 scripts/build_mibogang_data.py   (no code change) -> gates · enc · main sync as usual
"""
import re
import sqlite3
import sys
from pathlib import Path

import openpyxl

ROOT = Path(__file__).resolve().parent.parent
SRC = Path('/Users/woodelight/Projects/ami-work/data/inbox_jdg_20261105/모뎀작업리스트_20261102누적.xlsx')
DATE = '20261102'
if '--src' in sys.argv:
    SRC = Path(sys.argv[sys.argv.index('--src') + 1])
if '--date' in sys.argv:
    DATE = sys.argv[sys.argv.index('--date') + 1]
    assert re.fullmatch(r'\d{8}', DATE), '--date YYYYMMDD'
TABLE = f'modem_work_{DATE}'


def txt(v):
    if v is None:
        return ''
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def main():
    db = Path(sys.argv[sys.argv.index('--db') + 1]) if '--db' in sys.argv else ROOT / 'data/ami.db'
    wb = openpyxl.load_workbook(SRC, read_only=True, data_only=True)
    ws = wb['모뎀작업리스트']
    rows = list(ws.iter_rows(values_only=True))
    head, sub = rows[0], rows[1]
    cols, seen = [], set()
    for i, h in enumerate(head):
        name = txt(h) or txt(sub[i] if i < len(sub) else '') or f'col_{i + 1}'
        while name in seen:
            name += '_'
        seen.add(name)
        cols.append(name)
    i1, i2 = cols.index('계기번호1'), cols.index('계기번호2')
    m1, m2 = cols.index('모뎀MAC1'), cols.index('모뎀MAC2')
    con = sqlite3.connect(db)
    con.execute(f'DROP TABLE IF EXISTS "{TABLE}"')
    allc = cols + ['계기번호_norm', 'mac_norm', 'snapshot', 'src_file']
    con.execute(f'CREATE TABLE "{TABLE}" (' + ', '.join(f'"{c}" TEXT' for c in allc) + ')')
    n = bad = 0
    for r in rows[2:]:
        vals = [txt(r[i]) if i < len(r) else '' for i in range(len(cols))]
        if not any(vals):
            continue
        a, b = vals[i1].upper(), vals[i2].upper()
        if a.isdigit() and len(a) < 2:
            a = a.zfill(2)
        if b.isdigit() and len(b) < 9:
            b = b.zfill(9)
        meter = re.sub(r'[\s-]', '', a + b)
        if not re.match(r'^[0-9A-Z]{2}[0-9]{9}$', meter):
            bad += 1
        mac = re.sub(r'[^0-9A-Za-z]', '', vals[m1] + vals[m2]).upper()
        con.execute(f'INSERT INTO "{TABLE}" VALUES (' + ','.join('?' * len(allc)) + ')',
                    vals + [meter, mac, DATE, SRC.name])
        n += 1
    con.execute(f'CREATE INDEX IF NOT EXISTS "ix_{TABLE}_meter" ON "{TABLE}"("계기번호_norm")')
    con.execute(f'CREATE INDEX IF NOT EXISTS "ix_{TABLE}_mac" ON "{TABLE}"("mac_norm")')
    con.commit()
    print(f'{TABLE}: {n:,} rows · meter numbers off the law (kept as is) {bad} · db {db}')


if __name__ == '__main__':
    main()
