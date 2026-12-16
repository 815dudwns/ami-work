// test_comm_kind.js — 상세 띠 통신방식 네 이름(LTE / IoT / PLC / HPGP) 판정 시험(2026-12-16, js/detail.js commKindOf).
//   node scripts/test_comm_kind.js
//   MAC 규칙은 아미큐 백엔드 cst-input/backend/cst_rules.py _mac_raw_suffix 와 같아야 한다(E0AEED = PLC, AC5E8C = IoT).
const fs = require('fs');
const path = require('path');
const s = fs.readFileSync(path.join(__dirname, '..', 'js', 'detail.js'), 'utf8');
const a = s.indexOf('const _COMM4');
const b = s.indexOf('// 변대주 한 줄의 HTML');
if (a < 0 || b < a) { console.error('FAIL — detail.js 에서 판정 함수 구간을 못 찾음'); process.exit(1); }
const ctx = {};
new Function('ctx', s.slice(a, b) + '\nctx.commKindOf = commKindOf; ctx.commKindsOf = commKindsOf;')(ctx);
const { commKindOf, commKindsOf } = ctx;

const T = [
    [{ DCU통신방식: 'K-DCU', 모뎀MAC: '01230000372' }, 'IoT'],   // DCU 가 먼저
    [{ DCU통신방식: 'PLC' }, 'PLC'],
    [{ DCU통신방식: 'HPGP' }, 'HPGP'],
    [{ DCU통신방식: 'PLC(LwM2M)' }, 'PLC'],
    [{ LTE장치: '3836402151' }, 'LTE'],
    [{ LTE모뎀: '01230000372' }, 'LTE'],
    [{ 통신방식: 'SMGW-C' }, 'LTE'],
    [{ 통신방식: 'LTE_IV', 모뎀MAC: '847207E12345' }, 'LTE'],      // LTE 흔적이 MAC 앞 6 보다 먼저
    [{ 모뎀MAC: 'E0:AE:ED:11:22:33' }, 'PLC'],
    [{ 모뎀MAC: '847207E12345' }, 'IoT'],
    [{ 모뎀MAC: '847207012345' }, 'IoT'],
    [{ 모뎀MAC: '8472070E3123' }, 'PLC'],
    [{ 모뎀MAC: '847207B12345' }, 'PLC'],
    [{ 모뎀MAC: '44B433112233' }, 'HPGP'],
    [{ 모뎀MAC: '0014B0112233' }, 'HPGP'],
    [{ 모뎀MAC: 'AC5E8CA8FDF2' }, 'IoT'],
    [{ 모뎀MAC: '409080409050509' }, 'LTE'],
    [{ 통신방식: 'KS-PLC' }, 'PLC'],
    [{ 통신방식: 'IoT-PLC' }, 'IoT'],
    [{ 통신방식: 'Zigbee' }, ''],
    [{}, ''],
];
let bad = 0;
for (const [m, want] of T) {
    const got = commKindOf(m);
    if (got !== want) { bad++; console.log('NG', JSON.stringify(m), 'got', got, 'want', want); }
}
const mixed = commKindsOf([{ DCU통신방식: 'PLC' }, { LTE장치: '1' }, { DCU통신방식: 'PLC' }, { _addedSite: true, LTE장치: '1' }]);
if (mixed.join('|') !== 'PLC|LTE') { bad++; console.log('NG mixed', mixed); }
console.log(bad ? `FAIL ${bad}` : `PASS — ${T.length + 1} cases`);
process.exit(bad ? 1 : 0);
