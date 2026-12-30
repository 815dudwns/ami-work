// 헬퍼 inject [자료 보내기] 시험. inject 원문에서 함수를 그대로 꺼내 돌린다(사본 없음).
//   node scripts/test_helper_send_records.js
const fs = require('fs'), path = require('path');
const src = fs.readFileSync(path.join(__dirname, '..', 'awms-bridge-inject.js'), 'utf8');
function fn(name) {
  const i = src.indexOf('  function ' + name + '(');
  if (i < 0) throw new Error('함수 없음: ' + name);
  const one = src.slice(i, src.indexOf('\n', i));
  if (/\}\s*$/.test(one.replace(/\s\/\/.*$/, ''))) return one;
  return src.slice(i, src.indexOf('\n  }\n', i) + 5);
}
function v(name) { const i = src.indexOf('  var ' + name + ' = '); return src.slice(i, src.indexOf(';\n', i) + 1); }
let fail = 0, n = 0;
function eq(name, got, want) {
  n++;
  if (JSON.stringify(got) !== JSON.stringify(want)) { fail++; console.log('FAIL', name, 'got', JSON.stringify(got), 'want', JSON.stringify(want)); }
}
const names = ['srGate', 'srMeter', 'srMac', 'srRowSlim', 'srDetSlim', 'srKey', 'srPlan', 'srHomeButton'];
function load(env) {
  return new Function('stockMe', 'localStorage', 'document', 'alert', 'srOpen',
    v('SR_IDS') + '\n' + src.slice(src.indexOf('  var SR_YEAR'), src.indexOf('\n', src.indexOf('  var SR_YEAR'))) + '\n' +
    src.slice(src.indexOf('  var SR_ROW_F'), src.indexOf('];', src.indexOf('  var SR_ROW_F')) + 2) + '\n' +
    names.map(fn).join('\n') + '\nreturn {' + names.join(',') + ', SR_IDS: SR_IDS};')(env.me, env.ls, env.doc, env.alert, env.open);
}
function env(me, seen) {
  const store = {}; if (seen) store.helperSrUid = seen;
  const e = { msgs: [], opened: 0, store };
  e.me = () => me;
  e.ls = { getItem: k => (k in store ? store[k] : null), setItem: (k, x) => { store[k] = String(x); }, removeItem: k => { delete store[k]; } };
  e.doc = { createElement: () => ({ style: {}, remove() { this.removed = true; } }) };
  e.alert = m => e.msgs.push(m);
  e.open = () => { e.opened++; };
  return e;
}
const L = load(env('273584'));
// ── 게이트: 지정 아이디만 ──
eq('지정 목록', L.SR_IDS, ['273584', '723685']);
for (const id of ['729201', '231918', '876359', '529199', '', null, undefined, '2735840', '27358']) eq('gate off ' + id, L.srGate(id), false);
eq('gate on', L.srGate('273584'), true);
// 홈 버튼: 다른 작업자·로그인 전(이 폰에서 지정 아이디를 본 적 없음)은 버튼 없음
for (const id of ['729201', '529199']) { const e = env(id); eq('버튼 없음 ' + id, load(e).srHomeButton(), null); }
{ const e = env(''); eq('로그인 전·기억 없음 -> 버튼 없음', load(e).srHomeButton(), null); }
{ const e = env('729201', '273584'); eq('다른 사람이 로그인 -> 버튼 없음', load(e).srHomeButton(), null); eq('기억 지움', e.store.helperSrUid, undefined); }
{ const e = env('273584'); const b = load(e).srHomeButton(); eq('버튼 글자', b && b.textContent, '자료 보내기'); b.onclick(); eq('누르면 엶', e.opened, 1); eq('기억', e.store.helperSrUid, '273584'); }
{ const e = env('', '273584'); const b = load(e).srHomeButton(); eq('로그인 전·기억 있음 -> 버튼', !!b, true); b.onclick(); eq('안내만', [e.msgs, e.opened], [['awms 로그인 후 눌러 주세요'], 0]); }
// ── 보낼 것 계산 ──
const T = [{ meter: '25190327351' }, { meter: '02530238892' }, { meter: '47190000001' }, { meter: 'A0530206380' }];
const row = (m, mac, div, busi) => ({ INSTR_NUM: m, MAC_MODEM: mac, MODEM_DIV: div, BUSI_NUM: busi || 'B1', WORK_STEP: '29' });
const rows = [
  row('02530238892', '012345678901', '20'),          // 슬레이브가 먼저 와도
  row('25190327351', '012345678901', '10'),          // 마스터
  row('47190000001', '012345678901', '20'),          // 슬레이브 — 3 번 ID 가 다름
  row('A0530206380', '0123456789AB', '10'),          // 다른 모뎀
  row('99990000000', '0123456789AB', '20'),          // 대상 아님
];
const det = {};
const D = (r, a) => { det[L.srKey(r)] = a; };
D(rows[0], { ATCH_FILE_ID_3: 'F3A', ATCH_FILE_ID_4: 'F4A', ATCH_FILE_ID_5: 'F5S1', ATCH_FILE_ID_6: 'F6A' });
D(rows[1], { ATCH_FILE_ID_3: 'F3A', ATCH_FILE_ID_4: 'F4A', ATCH_FILE_ID_5: 'F5M', ATCH_FILE_ID_6: 'F6A' });
D(rows[2], { ATCH_FILE_ID_3: 'F3X', ATCH_FILE_ID_4: 'F4A', ATCH_FILE_ID_5: 'F5S2', ATCH_FILE_ID_6: '' });
D(rows[3], { ATCH_FILE_ID_3: 'F3B', ATCH_FILE_ID_4: 'F4B', ATCH_FILE_ID_5: 'F5B', ATCH_FILE_ID_6: 'bad id!' });
D(rows[4], { ATCH_FILE_ID_3: 'F3B', ATCH_FILE_ID_5: 'F5Z' });
let p = L.srPlan(rows, T, det, []);
eq('대상 행만', p.rows.map(r => r.INSTR_NUM), ['25190327351', 'A0530206380', '02530238892', '47190000001']);
const ids = p.photos.map(x => x.fid);
eq('3·4·6 모뎀당 한 번 + 5 계기마다', ids.slice().sort(), ['F3A', 'F3B', 'F3X', 'F4A', 'F4B', 'F5B', 'F5M', 'F5S1', 'F5S2', 'F6A']);
eq('같은 ID 두 번 없음', new Set(ids).size, ids.length);
eq('3·4·6 은 마스터 계기로', p.photos.filter(x => x.fid === 'F3A')[0].meter, '25190327351');
eq('ID 다른 슬레이브 3 번 = 견줘 보고', p.photos.filter(x => x.cmp).map(x => x.fid), ['F3X']);
eq('대상 아닌 계기 사진 없음', ids.includes('F5Z'), false);
eq('이상한 ID 뺌', ids.some(x => /[^A-Za-z0-9_-]/.test(x)), false);
// 이어 보내기: 맥이 가진 것은 건너뜀
p = L.srPlan(rows, T, det, ['F3A', 'F4A', 'F5M', 'F6A', 'F5S1']);
eq('이어 보내기 남은 것', p.photos.map(x => x.fid).sort(), ['F3B', 'F3X', 'F4B', 'F5B', 'F5S2']);
eq('건너뜀 수', p.skipped, 5);
eq('마스터 3 번을 이미 가졌어도 다른 ID 는 견줌', p.photos.filter(x => x.fid === 'F3X')[0].cmp, true);
p = L.srPlan(rows, T, det, ids);
eq('다 가졌으면 0장', [p.photos.length, p.skipped], [0, 10]);
// 상세 실패는 세고 넘어감
const det2 = Object.assign({}, det); det2[L.srKey(rows[3])] = { _err: 'HTTP 500' }; delete det2[L.srKey(rows[2])];
p = L.srPlan(rows, T, det2, []);
eq('상세 없음 수', p.noDetail, 2);
eq('상세 없는 계기 사진 없음', p.photos.some(x => x.meter === 'A0530206380' || x.meter === '47190000001'), false);
// 같은 계기 두 번 등록(정정) — 행마다
const rows2 = [row('25190327351', '012345678901', '10', 'B1'), row('25190327351', '0123456789AB', '10', 'B2')];
const det3 = {}; det3[L.srKey(rows2[0])] = { ATCH_FILE_ID_5: 'P1' }; det3[L.srKey(rows2[1])] = { ATCH_FILE_ID_5: 'P2' };
eq('정정 행 둘 다', L.srPlan(rows2, T, det3, []).photos.map(x => x.fid), ['P1', 'P2']);
eq('빈 입력', L.srPlan([], [], {}, []), { rows: [], photos: [], skipped: 0, noDetail: 0 });
// 글자 칸
eq('행 칸 고르기', L.srRowSlim({ INSTR_NUM: '1', MAC_MODEM: 'M', CUST_NM: '홍길동', ADDR: '서울', WORK_STEP: '29', DEPT2: '' }), { INSTR_NUM: '1', MAC_MODEM: 'M', WORK_STEP: '29' });
eq('상세는 글자·숫자만', L.srDetSlim({ A: 'x', B: 3, C: null, D: '', E: { x: 1 }, F: [1], G: 'y'.repeat(501), H: false }), { A: 'x', B: 3, H: false });
// ── 원문 검사: 이 기능은 awms 에 GET 만 ──
const blk = src.slice(src.indexOf('자료 보내기 BEGIN'), src.indexOf('자료 보내기 END'));
eq('블록 있음', blk.length > 1000, true);
eq('awms 저장·수정·삭제 호출 이름 없음', /saveAct|saveRow|deleteRow|updateRow|sendAct|\/save|\/delete|\/update/i.test(blk.replace(/\/\/.*$/gm, '')), false);
const posts = blk.match(/srCall\('[^']+'[^;]{0,300}?method: 'POST'/g) || [];   // 사진 호출은 두 줄
eq('POST 는 받는 곳 /hr/ 만', [posts.length, posts.every(x => /srCall\('\/hr\//.test(x)), (blk.match(/method: 'POST'/g) || []).length], [3, true, 3]);
eq('awms 직접 호출은 사진 GET 하나', (blk.match(/fetch\('\//g) || []).length, 1);
eq('비밀 값 없음', /X-Amiq-Token|api_token|password\s*[:=]\s*'/.test(blk), false);
eq('받는 곳 주소 꼴 검사', /trycloudflare\\\.com\$/.test(blk), true);
console.log(fail ? `FAIL ${fail} / ${n}` : `OK test_helper_send_records (${n} checks)`);
process.exit(fail ? 1 : 0);
