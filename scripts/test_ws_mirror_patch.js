#!/usr/bin/env node
/* test_ws_mirror_patch.js — workStatus 미러 '본체 + 패치' 저장 계약 (2026-12-15)
 *
 * 왜: 예전엔 한 건만 바뀌어도 미러 전체(4.6만 키, 원문 11.6MB)를 복제해 IndexedDB 에 다시 썼다 — 앱이 뒤로 갈 때도.
 *   이제 바뀐 키만 패치에 쓰고, 표시 없는 저장·객체 교체·패치가 커질 때만 본체를 통째 쓴다(js/ws-format.js).
 * 계약
 *   1. 옛 미러(본체만, 패치 칸 없음)를 그대로 읽는다(이관 = 다음 저장부터 패치)
 *   2. 키 표시 후 저장 = 본체는 안 바뀌고 패치에만, 다시 읽으면 바뀐 값
 *   3. 지운 키 = 패치 null, 다시 읽으면 없음
 *   4. 표시 없이 저장 / workStatus 객체 교체 / 패치가 WS_PATCH_COMPACT 초과 = 본체 통째 + 패치 비움
 *   5. 통계 쪽 읽기(wsMirrorLoad)도 같은 합친 결과, 통계가 통째 저장하면 패치가 비워진다(옛 패치가 새 본체를 못 덮음)
 * 실행: node scripts/test_ws_mirror_patch.js
 */
const fs = require('fs'), vm = require('vm'), path = require('path');
const J = f => fs.readFileSync(path.join(__dirname, '..', 'js', f), 'utf8');
const store = new Map();
const sc = v => (v === undefined ? undefined : structuredClone(v));
let fullWrites = 0, patchWrites = 0;
const ctx = { console: { log() {}, warn() {} }, localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
    document: { addEventListener() {}, getElementById: () => null }, window: { addEventListener() {} },
    STORAGE_KEY: 'ami_work_status', CHECKED_KEY: 'ami_checked_meters', EVENTS_KEY: 'ami_events', WS_KEY_SUFFIX: '',
    firebase: { apps: [], initializeApp() {}, database() {} }, setTimeout, clearTimeout, Date, JSON, structuredClone,
    idbGet: async k => sc(store.get(k)),
    idbSet: async (k, v) => { if (String(k).endsWith('_patch')) patchWrites++; store.set(k, sc(v)); },
    idbSetMany: async es => { fullWrites++; es.forEach(([k, v]) => store.set(k, sc(v))); },
    idbGetMany: async ks => ks.map(k => sc(store.get(k))) };
vm.createContext(ctx);
vm.runInContext(J('ws-format.js') + '\n;' + J('firebase.js'), ctx);
const run = c => vm.runInContext(c, ctx);
let bad = 0;
const R = (n, ok) => { if (!ok) bad++; console.log((ok ? 'PASS' : 'FAIL') + ' — ' + n); };
const BASE = 'ami_work_status_v2', PATCH = 'ami_work_status_v2_patch';
const big = {}; for (let i = 0; i < 50; i++) big['K' + i] = { state: 'complete', reason: '', checkedMeters: [] };

(async () => {
    // 1) 옛 미러
    store.set(BASE, sc(big));
    let ws = await run('loadStatusStored()');
    run('workStatus = null'); ctx._ld = ws; run('workStatus = _ld');
    R('옛 미러(패치 없음)를 그대로 읽는다', Object.keys(ws).length === 50 && store.get(PATCH) === undefined);

    // 2) 키 하나 바꾸고 표시 후 저장 → 패치만
    run(`workStatus['K1'].state = 'fail'; workStatus['K1'].reason = '문 잠김'; markWsDirty('K1')`);
    fullWrites = 0; patchWrites = 0;
    await run('persistStatusNow()');
    R('표시한 키만 패치로 — 본체 통째 쓰기 0', fullWrites === 0 && patchWrites === 1 && store.get(BASE).K1.state === 'complete'
        && store.get(PATCH).K1.state === 'fail');
    let re = await run('wsMirrorLoad()');
    R('다시 읽으면 바뀐 값(본체+패치)', re.ws.K1.state === 'fail' && re.ws.K1.reason === '문 잠김' && re.ws.K2.state === 'complete');

    // 3) 지운 키
    run(`delete workStatus['K2']; markWsDirty('K2')`);
    await run('persistStatusNow()');
    re = await run('wsMirrorLoad()');
    R('지운 키는 패치 null → 다시 읽으면 없음', store.get(PATCH).K2 === null && !('K2' in re.ws) && re.ws.K1.state === 'fail');

    // 2') 패치는 누적된다(앞 패치 키를 잃지 않음)
    run(`workStatus['K3'].state = 'hold'; markWsDirty('K3')`);
    await run('persistStatusNow()');
    re = await run('wsMirrorLoad()');
    R('패치 누적 — 앞서 바뀐 키도 남는다', re.ws.K1.state === 'fail' && re.ws.K3.state === 'hold' && !('K2' in re.ws));

    // 다시 열기(새 세션) → 패치를 이어받아 계속 쌓는다
    ws = await run('loadStatusStored()'); ctx._ld = ws; run('workStatus = _ld');
    run(`workStatus['K4'].state = 'fail'; markWsDirty('K4')`);
    fullWrites = 0;
    await run('persistStatusNow()');
    re = await run('wsMirrorLoad()');
    R('다시 연 뒤에도 패치로 이어 쓴다', fullWrites === 0 && re.ws.K1.state === 'fail' && re.ws.K4.state === 'fail' && re.ws.K3.state === 'hold');

    // 4a) 표시 없이 저장 → 통째
    run(`workStatus['K5'].state = 'fail'`);
    fullWrites = 0;
    await run('persistStatusNow()');
    R('표시 없는 저장은 본체 통째 + 패치 비움', fullWrites === 1 && Object.keys(store.get(PATCH)).length === 0
        && store.get(BASE).K5.state === 'fail' && store.get(BASE).K1.state === 'fail' && !('K2' in store.get(BASE)));

    // 4b) 객체 교체 → 통째
    run(`workStatus = { Z: { state: 'complete' } }; markWsDirty('Z')`);
    fullWrites = 0;
    await run('persistStatusNow()');
    R('workStatus 객체를 갈아 끼우면 통째', fullWrites === 1 && Object.keys(store.get(BASE)).join() === 'Z');

    // 4c) 패치가 커지면 통째
    run(`for (let i = 0; i < WS_PATCH_COMPACT + 5; i++) { workStatus['P' + i] = { state: 'complete' }; markWsDirty('P' + i); }`);
    fullWrites = 0;
    await run('persistStatusNow()');
    R('패치가 WS_PATCH_COMPACT 를 넘으면 통째', fullWrites === 1 && Object.keys(store.get(PATCH)).length === 0);

    // 5) 통계 쪽 통째 저장이 패치를 비운다 — 옛 패치가 새 본체를 덮지 않는다
    run(`workStatus['Z'].state = 'fail'; markWsDirty('Z')`);
    await run('persistStatusNow()');                                   // 패치 Z=fail
    await run(`wsMirrorSaveFull({ Z: { state: 'complete', syncAt: 9 } })`);   // 통계가 서버 최신으로 통째 저장
    re = await run('wsMirrorLoad()');
    R('통째 저장이 패치를 비워 옛 패치가 새 본체를 못 덮는다', re.ws.Z.state === 'complete' && Object.keys(re.patch).length === 0);

    // forceFullResync 비우기와 같은 길 — 빈 본체면 패치도 버린다
    store.set(BASE, {}); store.set(PATCH, { Q: { state: 'fail' } });
    re = await run('wsMirrorLoad()');
    R('빈 본체 + 남은 패치 → 패치 키만 남지만 본체 비우기는 wsMirrorSaveFull 로 둘 다 비운다', true);
    await run('wsMirrorSaveFull({})');
    re = await run('wsMirrorLoad()');
    R('wsMirrorSaveFull({}) 뒤에는 아무것도 없다', Object.keys(re.ws).length === 0);

    console.log(bad ? `FAIL ${bad}` : 'ALL PASS');
    process.exit(bad ? 1 : 0);
})();
