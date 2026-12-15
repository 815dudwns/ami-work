#!/usr/bin/env node
/* test_search_qr.js — 검색 창 QR(js/search-qr.js qrMeterOf) 해석 단위시험 (2026-12-15)
 * 실제 parseValue(js/awms-parseValue.js) 를 같이 싣는다. 카메라는 폰에서 확인.
 * 실행: node scripts/test_search_qr.js
 */
const fs = require('fs'), vm = require('vm'), path = require('path');
const J = f => fs.readFileSync(path.join(__dirname, '..', 'js', f), 'utf8');
const ctx = { window: {}, console };
vm.createContext(ctx);
vm.runInContext(J('awms-parseValue.js') + '\n;' + J('search-qr.js'), ctx);
let bad = 0;
const T = (name, text, ok, meter) => {
    const r = vm.runInContext(`qrMeterOf(${JSON.stringify(text)})`, ctx);
    const pass = r.ok === ok && (meter === undefined || r.meter === meter);
    if (!pass) bad++;
    console.log(`${pass ? 'PASS' : 'FAIL'} — ${name} -> ${JSON.stringify({ ok: r.ok, meter: r.meter })}`);
};
T('아미고 한 줄', 'PID:127825 YYMM:24.11 MID:07530057365', true, '07530057365');
T('아미고 여러 줄', 'PID:127825\nYYMM:24.11\nMID:07530057365', true, '07530057365');
T('아미고 여러 줄 CRLF', 'PID:127825\r\nYYMM:24.11\r\nMID:02530431548', true, '02530431548');
T('구형(MID 만)', 'PID:127825 MID:05530323637', true, '05530323637');
T('바코드 *11자리*', '*02190078484*', true, '02190078484');
T('숫자 11자리', '02190078484', true, '02190078484');
T('접두 A0 보존', 'PID:1 YYMM:25.01 MID:A0530188699', true, 'A0530188699');
T('접두 LA 보존', 'LA530151258', true, 'LA530151258');
T('위반 — 3번째 이후 영문(S 오독)', '071909442S1', false);
T('위반 — 아무 글자', 'hello world', false);
console.log(bad ? `FAIL ${bad}` : 'ALL PASS');
process.exit(bad ? 1 : 0);
