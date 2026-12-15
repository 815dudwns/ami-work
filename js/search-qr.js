// search-qr.js — 검색 창 QR 스캔(아미고 계기 QR, 2026-12-15 영준님 "검색에 QR 코드 아미고 스캔하게끔").
//   새로 짜지 않는다: 카메라 = js/qr-scanner.js(QrScanner.show, 계기 추가와 같은 것), 해석 = js/awms-parseValue.js(parseValue,
//   아미고 'PID:… YYMM:… MID:…' 한 줄·여러 줄·구형 포함). 검색 = 평소 검색 그대로(js/map.js runSearch — 모든 리스트 + 완료 아카이브).
//   ★계기번호 법칙 ^[0-9A-Z]{2}[0-9]{9}$ (아미큐 normMeter 와 같은 정규화: 공백·하이픈 빼고 대문자, 순수 숫자만 앞 0 채움,
//     영문 접두 A0·LA 보존). 자동 교정 금지 — 위반이면 검색하지 않고 원문과 안내만.

const QR_METER_RE = /^[0-9A-Z]{2}[0-9]{9}$/;

/** 스캔 원문 -> { ok, meter, raw, value } . 지도·DOM 과 무관한 순수 함수(단위시험: scripts/test_search_qr.js). */
function qrMeterOf(text) {
    const raw = String(text == null ? '' : text);
    let v = '';
    try {
        const p = (typeof parseValue === 'function') ? parseValue(raw.replace(/\*/g, '')) : null;
        v = p && p.value ? String(p.value) : '';
    } catch (e) { v = ''; }
    if (!v) {
        const m = raw.match(/MID\s*[:：]?\s*([A-Za-z0-9]+)/i);
        v = m ? m[1] : raw;
    }
    let s = v.replace(/[\s-]/g, '').toUpperCase();
    if (/^[0-9]+$/.test(s) && s.length < 11) s = s.padStart(11, '0');
    return { ok: QR_METER_RE.test(s), meter: s, raw, value: v };
}

/** 검색 창 [QR] — 스캔 -> 법칙 통과면 검색칸에 넣고 검색, 하나면 바로 그 개소로(결과 누른 것과 같은 동작). */
function openSearchQr() {
    const hint = document.getElementById('search-hint');
    if (typeof QrScanner === 'undefined') { if (hint) hint.textContent = 'QR 스캐너를 불러오지 못했습니다'; return; }
    QrScanner.show(async (text) => {
        const r = qrMeterOf(text);
        const input = document.getElementById('search-input');
        if (!r.ok) {
            if (input) input.value = '';
            const res = document.getElementById('search-results');
            if (res) res.innerHTML = '';
            if (hint) hint.textContent = `계기번호 법칙 위반: ${r.raw.replace(/\s+/g, ' ').slice(0, 80)} (G·S·B·O 오독 확인)`;
            return;
        }
        if (input) input.value = r.meter;
        await runSearch();
        const rows = document.querySelectorAll('#search-results .search-result-row');
        if (rows.length === 1) rows[0].click();
        else if (!rows.length && hint) hint.textContent = `${r.meter} — 지도·아카이브에 없는 계기`;
    });
}

if (typeof module !== 'undefined' && module.exports) module.exports = { qrMeterOf, QR_METER_RE };
