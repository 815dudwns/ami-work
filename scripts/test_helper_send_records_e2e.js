// 헬퍼 [자료 보내기] 끝에서 끝까지: inject 의 그 블록 원문을 그대로, 받는 곳(cst-input/backend/helper_records.py)에 HTTP 로.
//   awms·화면·지도 로그인만 가짜. 받는 곳은 임시 폴더에 쓰고 구글 계정 확인만 표로 바꾼다.
//   node scripts/test_helper_send_records_e2e.js   (백엔드 venv 필요: research/ocr_poc/venv_parseq — 메인 체크아웃)
const fs = require('fs'), path = require('path'), os = require('os'), cp = require('child_process');
const REPO = path.join(__dirname, '..');
const PY = process.env.HR_PY || '/Users/woodelight/Projects/ami-work/research/ocr_poc/venv_parseq/bin/python';
const ROOT = fs.mkdtempSync(path.join(os.tmpdir(), 'hre2e_'));
fs.mkdirSync(path.join(ROOT, 'targets'));
fs.writeFileSync(path.join(ROOT, 'targets', '273584.json'), JSON.stringify(['25190327351', '02530238892', '47190000001', 'A0530206380'].map(m => ({ meter: m, mac: '' }))));
const srv = cp.spawn(PY, ['-c', `
import sys
sys.path.insert(0, sys.argv[1])
import helper_records as hr
from fastapi import FastAPI
import uvicorn
hr._google_lookup = lambda tok: "admin@ami-work.local" if tok.startswith("good") else None
app = FastAPI(); app.include_router(hr.router); app.add_middleware(hr.HrCors)
uvicorn.run(app, host="127.0.0.1", port=8791, log_level="warning")
`, path.join(REPO, 'cst-input', 'backend')], { env: Object.assign({}, process.env, { HELPER_RECORDS_ROOT: ROOT }), stdio: 'ignore' });
const done = code => { srv.kill(); process.exit(code); };
const src = fs.readFileSync(path.join(REPO, 'awms-bridge-inject.js'), 'utf8');
const blk = src.slice(src.indexOf('  var SR_IDS'), src.indexOf('  // ===== [v129] 자료 보내기 END'));
const TOKEN = 'good' + 'a'.repeat(150) + '.' + Buffer.from(JSON.stringify({ exp: Date.now() / 1000 + 3600 })).toString('base64url') + '.s';
const log = { awms: [], out: [] };
const ui = { title: '', sub: '', btns: [] };
const box = { set innerHTML(h) { ui.title = (h.match(/font-weight:800;margin-bottom:6px">([^<]*)/) || [])[1]; ui.sub = (h.match(/id="__sr_sub"[^>]*>([^<]*)/) || [])[1]; ui.btns = []; },
  querySelector: () => ({ appendChild: b => ui.btns.push(b) }) };
const document = { getElementById: id => id === '__sr_body' ? box : id === '__sr_sub' ? { set textContent(t) { ui.sub = t; } } : null,
  createElement: () => ({ style: {} }), body: { appendChild() {} } };
const jpg = n => { const u = new Uint8Array(300 + n); u.set([0xFF, 0xD8, 0xFF, 0xE0]); u[10] = n; return u; };
const PIC = { F3A: 1, F4A: 2, F6A: 3, F5M: 4, F5S1: 5, F5S2: 6, F3X: 1 /* same picture as F3A, other id */, F3B: 7, F5B: 8 };
let failPhoto = '';
const fetchStub = async (url, opt) => {
  url = String(url);
  if (url.includes('/cstBackend/url.json')) return new Response(JSON.stringify('https://test-abc.trycloudflare.com'));
  if (url.startsWith('/singleFile.innorix')) {
    const id = decodeURIComponent(url.split('atchFileId=')[1]); log.awms.push('GET photo ' + id);
    if (id === failPhoto) return new Response('x', { status: 500 });
    return new Response(new Blob([jpg(PIC[id])], { type: 'image/jpeg' }));
  }
  if (url.startsWith('https://test-abc.trycloudflare.com')) {
    log.out.push((opt.method || 'GET') + ' ' + url.replace(/^https:\/\/[^/]+/, '').split('&fid=')[0].replace(/\?uid=\d+/, ''));
    return fetch(url.replace('https://test-abc.trycloudflare.com', 'http://127.0.0.1:8791'), Object.assign({}, opt, { headers: Object.assign({ Origin: 'https://awms.kdn.com' }, opt.headers) }));
  }
  throw new Error('unexpected fetch ' + url);
};
const row = (m, mac, div) => ({ INSTR_NUM: m, MAC_MODEM: mac, MODEM_DIV: div, BUSI_NUM: 'B1', WORK_STEP: '29', DEPT1: '3970' });
const ROWS = [row('02530238892', '012345678901', '20'), row('25190327351', '012345678901', '10'), row('47190000001', '012345678901', '20'),
  row('A0530206380', '0123456789AB', '10'), row('99990000000', '0123456789AB', '20')];
const DET = { '02530238892': { ATCH_FILE_ID_3: 'F3A', ATCH_FILE_ID_4: 'F4A', ATCH_FILE_ID_5: 'F5S1', ATCH_FILE_ID_6: 'F6A', DCU_ID: '9628E2916S' },
  '25190327351': { ATCH_FILE_ID_3: 'F3A', ATCH_FILE_ID_4: 'F4A', ATCH_FILE_ID_5: 'F5M', ATCH_FILE_ID_6: 'F6A' },
  '47190000001': { ATCH_FILE_ID_3: 'F3X', ATCH_FILE_ID_4: 'F4A', ATCH_FILE_ID_5: 'F5S2' },
  'A0530206380': { ATCH_FILE_ID_3: 'F3B', ATCH_FILE_ID_5: 'F5B' } };
let me = '273584';
const env = {
  WC_RTDB: 'https://rtdb.example', wcIdToken: async () => TOKEN, wcNeedLogin: m => Object.assign(new Error(m), { needLogin: true }), __wcTok: {},
  stockMe: () => me, stockYmd: () => '20261230', stockEsc: s => String(s), rec: () => {}, VER: 'test', wcSignIn: async () => true, wcAuthSaved: () => null,
  stockMain: async (a, b) => { log.awms.push('GET getMainList ' + a + '-' + b); return ROWS; },
  wcDetail: async r => { log.awms.push('GET getDetail ' + r.INSTR_NUM); return DET[r.INSTR_NUM] || {}; },
  document, fetch: fetchStub, createImageBitmap: async () => ({ width: 800, height: 800 }), alert: () => {}, window: {}, localStorage: (st => ({ getItem: k => (k in st ? st[k] : null), setItem: (k, x) => { st[k] = String(x); }, removeItem: k => { delete st[k]; } }))({}),
  setTimeout: (f, ms) => setTimeout(f, Math.min(ms, 5)),
};
const L = new Function(...Object.keys(env), blk + '\nreturn { srPrepare, srSend, srClose, __sr };')(...Object.values(env));
let n = 0, bad = 0;
const eq = (name, got, want) => { n++; if (JSON.stringify(got) !== JSON.stringify(want)) { bad++; console.log('FAIL', name, '\n  got ', JSON.stringify(got), '\n  want', JSON.stringify(want)); } };
const until = async f => { for (let i = 0; i < 2000 && !f(); i++) await new Promise(r => setTimeout(r, 5)); };
const click = t => ui.btns.find(b => b.textContent === t).onclick();
(async () => {
  for (let i = 0; i < 100; i++) { try { await fetch('http://127.0.0.1:8791/hr/targets'); break; } catch (e) { await new Promise(r => setTimeout(r, 100)); } }
  // 1) prepare: nothing leaves except the target request
  L.srPrepare(); await until(() => ui.title === '자료 보내기');
  eq('confirm text', ui.sub.split('\n')[0], '등록 내용 5건, 사진 9장을 보냅니다');
  eq('before [보내기]: only the target list was asked', log.out, ['GET /hr/targets']);
  eq('buttons', ui.btns.map(b => b.textContent), ['취소', '보내기']);
  // 2) send, with one photo failing at awms
  failPhoto = 'F5B';
  click('보내기'); await until(() => /보냈습니다|일부 실패/.test(ui.title));
  eq('result title', ui.title, '일부 실패');
  eq('result text', ui.sub.split('\n').slice(0, 2), ['등록 내용 5건 · 사진 7장 보냄 · 같은 사진 1장 생략', '실패 1장']);
  eq('posts', [log.out.filter(x => x.startsWith('POST /hr/rows')).length, log.out.filter(x => x.startsWith('POST /hr/detail')).length, log.out.filter(x => x.startsWith('POST /hr/photo')).length], [1, 4, 7]);
  eq('awms calls are GET only', log.awms.every(x => x.startsWith('GET ')), true);
  eq('getDetail only for target meters', log.awms.filter(x => x.startsWith('GET getDetail')).map(x => x.slice(14)).sort(), ['02530238892', '25190327351', '47190000001', 'A0530206380']);
  eq('year range', log.awms[0], 'GET getMainList 20260101-20261230');
  // 3) resume: only what is missing goes again
  failPhoto = ''; log.out.length = 0; log.awms.length = 0;
  click('이어 보내기'); await until(() => ui.title === '자료 보내기');
  eq('resume confirm', ui.sub.split('\n'), ['등록 내용 5건, 사진 1장을 보냅니다', '대상 계기 기록 4건(상세 포함)', '이미 받은 사진 8장은 건너뜁니다']);
  click('보내기'); await until(() => /보냈습니다|일부 실패/.test(ui.title));
  eq('resume result', [ui.title, ui.sub.split('\n')[0]], ['보냈습니다', '등록 내용 5건 · 사진 1장 보냄']);
  eq('resume photos fetched from awms', log.awms.filter(x => x.startsWith('GET photo')).map(x => x.slice(10)).sort(), ['F5B']);
  eq('receiver holds one file per picture', fs.readdirSync(path.join(ROOT, '273584', fs.readdirSync(path.join(ROOT, '273584'))[0], 'photos')).sort(),
    ['p3_F3A.jpg', 'p3_F3B.jpg', 'p4_F4A.jpg', 'p5_F5B.jpg', 'p5_F5M.jpg', 'p5_F5S1.jpg', 'p5_F5S2.jpg', 'p6_F6A.jpg']);
  // 4) cancel before sending: nothing goes out
  log.out.length = 0;
  L.srPrepare(); await until(() => ui.title === '자료 보내기'); click('취소');
  await new Promise(r => setTimeout(r, 100));
  eq('cancel: no POST', log.out.filter(x => x.startsWith('POST')), []);
  // 5) another worker: the function does nothing at all
  me = '729201'; log.out.length = 0; log.awms.length = 0; L.srPrepare(); await new Promise(r => setTimeout(r, 100));
  eq('other worker: no call', [log.out, log.awms], [[], []]);
  console.log(bad ? `FAIL ${bad} / ${n}` : `OK test_helper_send_records_e2e (${n} checks)`);
  done(bad ? 1 : 0);
})().catch(e => { console.log('FAIL', e); done(1); });
