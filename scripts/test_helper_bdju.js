// 헬퍼 inject 변대주 자동 입력 시험. inject 원문에서 함수를 그대로 꺼내 돌린다(사본 없음).
//   node scripts/test_helper_bdju.js                         조건 표만
//   node scripts/test_helper_bdju.js <index.json> <answers.json>   + 모든 계기: 헬퍼 조회 == 백엔드 _bdju_ilban 답
//   (두 파일 = scripts/gen_meter_bdju_index.py --go --dump-answers)
const fs = require('fs'), path = require('path');
const src = fs.readFileSync(path.join(__dirname, '..', 'awms-bridge-inject.js'), 'utf8');
function fn(name) {
  const i = src.indexOf('  function ' + name + '(');
  if (i < 0) throw new Error('함수 없음: ' + name);
  const one = src.slice(i, src.indexOf('\n', i));
  if (/\}\s*$/.test(one.replace(/\s\/\/.*$/, ''))) return one;   // 한 줄 함수(뒤 주석은 떼고 봄)
  return src.slice(i, src.indexOf('\n  }\n', i) + 5);
}
function v(name) { const i = src.indexOf('  var ' + name + ' = '); return src.slice(i, src.indexOf('\n', i)); }
const names = ['bdjuNorm', 'bdjuGate', 'bdjuWanted', 'bdjuIndexMap', 'bdjuLookup', 'bdjuPlan', 'bdjuDcuOk'];
const L = new Function(v('BDJU_DCU_CODE') + '\n' + names.map(fn).join('\n') + '\nreturn {' + names.join(',') + '};')();
let fail = 0, n = 0;
function eq(name, got, want) {
  n++;
  if (JSON.stringify(got) !== JSON.stringify(want)) { fail++; console.log('FAIL', name, 'got', JSON.stringify(got), 'want', JSON.stringify(want)); }
}
// ── 조건 표: 작업구분 x 통신 suffix x 칸 상태 ──
const map = L.bdjuIndexMap({ b: { '9628E291': '25190327351 02530238892', '0126Z702': 'A0530206380' } });
const M = '25190327351', S = '02530238892', NONE = '47190000001';
for (const wd of ['M1010', 'M1020', 'M1030', '']) {
  for (const suf of ['10', '20', '90', '70', '92', '40', '80', '85', '']) {
    const want = (wd === 'M1010' || wd === 'M1020') && ['10', '20', '90'].includes(suf);
    eq(`wanted ${wd}/${suf}`, L.bdjuWanted(wd, suf), want);
    eq(`empty ${wd}/${suf}`, L.bdjuPlan({ workDiv: wd, suffix: suf, dataNum: '', meters: [M], map }),
      want ? { act: 'set', val: '9628E291', why: 'list' } : { act: 'skip', val: '', why: 'cond' });
    eq(`typed ${wd}/${suf}`, L.bdjuPlan({ workDiv: wd, suffix: suf, dataNum: '1234A567', meters: [M], map }).act, 'skip');
  }
}
const base = { workDiv: 'M1010', suffix: '10', dataNum: '', map };
eq('손입력 유지', L.bdjuPlan({ ...base, dataNum: 'ABCD1234', meters: [M] }), { act: 'skip', val: '', why: 'filled' });
eq('지운 칸 다시 안 넣음', L.bdjuPlan({ ...base, meters: [M], cleared: true }), { act: 'skip', val: '', why: 'cleared' });
eq('마스터 먼저', L.bdjuPlan({ ...base, meters: ['A0530206380', M] }).val, '0126Z702');
eq('마스터 없음 -> 슬레이브', L.bdjuPlan({ ...base, meters: [NONE, S] }), { act: 'set', val: '9628E291', why: 'list' });
eq('마스터 칸 빔(슬레이브 먼저 입력)', L.bdjuPlan({ ...base, meters: ['', S] }), { act: 'set', val: '9628E291', why: 'list' });
eq('둘 다 없음', L.bdjuPlan({ ...base, meters: [NONE, '47190000002'] }), { act: 'none', val: '', why: 'notfound' });
eq('묶음 값 먼저(마스터 손입력)', L.bdjuPlan({ ...base, meters: [NONE, S], groupVal: '1111A222' }), { act: 'set', val: '1111A222', why: 'group' });
eq('표 아직 없음', L.bdjuPlan({ ...base, map: null, meters: [M] }), { act: 'skip', val: '', why: 'noindex' });
eq('10자 미만 건너뜀', L.bdjuPlan({ ...base, meters: ['251903273', S] }).val, '9628E291');
eq('앞 0 빠진 숫자', L.bdjuPlan({ ...base, meters: ['2530238892'] }).val, '9628E291');
eq('하이픈·소문자', L.bdjuPlan({ ...base, meters: ['a0-5302-06380'] }).val, '0126Z702');
eq('gate 10자 DCUID', L.bdjuGate('9628E2916S'), '9628E291');
eq('gate 숫자 10', L.bdjuGate('1234567890'), '');
eq('gate 한글', L.bdjuGate('갈현간 48R2R3'), '');
eq('dcu ks-plc', L.bdjuDcuOk('9628E29164', '9628E291', '10'), true);
eq('dcu ks-plc 차수 3', L.bdjuDcuOk('9628E29134', '9628E291', '10'), true);
eq('dcu k-dcu', L.bdjuDcuOk('9628E2916', '9628E291', '90'), true);
eq('dcu 빈값', L.bdjuDcuOk('', '9628E291', '10'), false);
eq('dcu 다른 변대주', L.bdjuDcuOk('0126Z70264', '9628E291', '10'), false);
// ── 모든 계기: 헬퍼 조회(인덱스) == 백엔드 답 ──
if (process.argv[2] && process.argv[3]) {
  const idx = L.bdjuIndexMap(JSON.parse(fs.readFileSync(process.argv[2], 'utf8')));
  const ans = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
  let bad = 0, hit = 0, all = 0;
  for (const k in ans) {
    all++;
    const got = L.bdjuLookup(idx, [k]);
    if (got) hit++;
    if (got !== ans[k] || L.bdjuGate(got) !== got) { if (bad++ < 10) console.log('MISMATCH', k, JSON.stringify(got), JSON.stringify(ans[k])); }
  }
  const extra = Object.keys(idx).filter(k => !(k in ans)).length;
  console.log(`index vs rule: meters ${all} · with value ${hit} · mismatches ${bad} · index-only meters ${extra}`);
  if (bad || extra) fail++;
}
console.log(fail ? 'FAILED ' + fail : `OK test_helper_bdju (${n} checks)`);
process.exit(fail ? 1 : 0);
