// map.js — 지도 및 마커 로직

let map;
let markers = [];
let sampleData = [];
// 마커키 -> workStatus 키 인덱스 (js/status-key.js). 데이터 로드 직후 1회 생성.
let statusKeyIndex = null;
let _fitOnFirstMarkers = false;   // 새 로그인 직후·저장 위치 없음 — initMap 이 켜고 loadMarkers 가 한 번 쓰고 끈다

// 지사 -> 구 매핑 (단일 소스 오브 트루스, 하드코딩 — 데이터의 지사필드는 '기타' 오염으로 신뢰 불가)
const JISA_TO_GU = {
    '강북성북지사': ['강북구', '성북구'],
    '광진성동지사': ['광진구', '성동구'],
    '노원도봉지사': ['노원구', '도봉구'],
    '동대문중랑지사': ['동대문구', '중랑구'],
    '마포용산지사': ['마포구', '용산구'],
    '서대문은평지사': ['서대문구', '은평구'],
    '서울본부직할': ['종로구', '중구'],
};
const GU_TO_JISA = {};
Object.entries(JISA_TO_GU).forEach(([j, gus]) => gus.forEach(g => { GU_TO_JISA[g] = j; }));

// 주소에서 구 추출 (scripts/stat_by_gu.py:gu_of()와 동일 패턴)
// 구 미표기 주소용 동->구 보정 (예외 케이스만, 전체 행정동 테이블 아님)
const DONG_TO_GU = { '면목동': '중랑구' };
function guOf(addr) {
    const a = addr || '';
    const m = a.match(/(\S+구)(\s|$)/);
    if (m) return m[1];
    // 구가 안 적힌 주소: 동명으로 보정
    const dm = a.match(/([가-힣]+[동읍면])/);
    if (dm && DONG_TO_GU[dm[1]]) return DONG_TO_GU[dm[1]];
    return null;
}
// 항목의 구 — '주소' 에 구가 없으면 도로명주소 -> 지번주소 순으로 본다(영준님 2026-10-27).
//   25미청구 72건이 '옥인6가길 46(누상동 166-19,...)' 처럼 구 없이 와서 '미분류' 로 떨어졌고,
//   구 필터를 켜면 사라졌다가 풀면 보였다. 도로명주소에는 '서울특별시 종로구 ...' 로 구가 있다.
//   ★'주소' 자체는 고치지 않는다 — workStatus 키다(바꾸면 기록이 고아가 된다).
function itemGuOf(item) {
    if (!item) return null;
    return guOf(item.주소) || guOf(item.도로명주소) || guOf(item.지번주소);
}
// 선택값 저장 키 — 전용 그룹 계정(kmtest)은 키를 따로 쓴다.
//   한 폰에서 관리자와 kmtest 를 번갈아 로그인해도 서로의 지사·구·리스트 선택을 덮지 않게.
//   일반 계정은 키가 그대로라 기존 저장값이 유지된다.
const _LS_NS = (typeof authExclusiveGroup === 'function' && authExclusiveGroup()) || '';
function lsKey(k) { return _LS_NS ? `${k}__${_LS_NS}` : k; }

// 항목의 보정된 지사 (item.지사 대신 이걸로 분류 — 기타 흡수)
function jisaOf(item) {
    const j = GU_TO_JISA[itemGuOf(item)];
    if (j) return j;
    // 주소의 구로 못 잡으면 데이터의 지사 필드로 편입 (영준님 2026-08-10).
    //   지하철 고압처럼 소재지 구와 관리 지사가 다른 건이 있다 — 회사 소속 지사가 관리해서다.
    //   구 표기가 없는 주소도 여기로 흡수된다. 값이 JISA_TO_GU에 있는 정식 지사명일 때만 신뢰.
    const raw = (item.지사 || '').trim();
    if (raw && JISA_TO_GU[raw]) return raw;
    return '미분류';
}

// 데이터셋 정의는 js/datasets.js 로 옮겼다 — 지도·통계·인덱스 생성기가 같은 목록을 읽는다.
//   새 리스트는 그 파일에만 한 줄 추가하면 된다(영준님 2026-09-03).
//   `DATASETS` 는 그 파일이 선언한다(지도에 올릴 것만 담긴 목록).
//   ★여기서 다시 선언하지 마라 — const 중복선언이면 map.js 가 통째로 안 돈다.

// 위치 추적 관련 상태
let locationOverlay = null;
let locationWatchId = null;
let locationActive = false;

// 받은 파일 — 같은 파일을 두 번 sampleData 에 넣지 않게(지사별 리스트는 지사를 바꿀 때마다 그 파일만 더 받는다)
const _loadedFiles = new Set();

// 지금 화면의 지사 — 지사별 파일 리스트(미조치)는 이 지사 파일만 받는다. '' = 전부(지사 필터 없는 전용 계정).
function currentJisaForLoad() {
    if (_LS_NS) return '';
    const s = document.getElementById('jisa-select');
    return (s && s.value) || localStorage.getItem(lsKey('ami_selected_jisa')) || '';
}

// 데이터셋 1개 로드 — 실효(16MB)는 캐시-우선(IndexedDB), 나머지는 ETag 캐시(loadListCached).
//   ★지사별 파일(fileByJisa, 미조치 2026-11-08)은 jisa 의 파일만 받는다. 파일마다 캐시 키가 따로라
//     지사를 바꾸면 그 지사 파일만 새로 받는다(이미 받은 지사는 다시 해석하지 않는다).
async function loadDataset(d, jisa) {
    // 파일 없는 리스트(추가 — workStatus 에서 만든다, js/add-site.js)는 받을 것이 없다
    const files = datasetFiles(d, jisa).filter(f => !_loadedFiles.has(f));
    if (!files.length) return [];
    files.forEach(f => _loadedFiles.add(f));
    const parts = await Promise.all(files.map(async f => {
        try {
            const rows = d.category === '실효' ? await loadSiteDataCached(f) : await loadListCached(f);
            return rows.map(r => ({ ...r, category: d.category }));
        } catch (e) {
            console.warn(`[load ${d.category}] 실패:`, f, e);
            _loadedFiles.delete(f);   // 다음에 다시 시도
            return [];
        }
    }));
    return parts.flat();
}

// 실효 site-data 캐시-우선(stale-while-revalidate 단순화):
//   버전 fetch(작음) → IDB 캐시와 비교 → 같으면 IDB raw 재사용(16MB 재다운로드 0),
//   다르면(또는 캐시 없음/IDB 불가) 풀 fetch + IDB 갱신. 어떤 실패도 풀 fetch로 폴백(누락 금지).
//   ★버전은 IDB 안에 데이터와 함께 저장 — localStorage에 두면 휘발 시 desync.
async function loadSiteDataCached(file) {
    let ver = null;
    try {
        const vr = await fetch('./data/site-data.version.json', { cache: 'no-cache' });
        if (vr.ok) ver = (await vr.json()).version;
    } catch (e) { /* 버전 못 받으면 캐시 못 쓰고 풀 fetch */ }

    if (ver) {
        try {
            const cached = await idbGet('site-data');
            if (cached && cached.version === ver && typeof cached.text === 'string') {
                console.log('[siteData] 캐시 히트(IDB) — 재다운로드 0, ver', ver);
                return JSON.parse(cached.text);
            }
        } catch (e) { /* IDB 실패 → 풀 fetch */ }
    }

    const r = await fetch(amiDataUrl(file), { cache: 'no-cache' });
    const text = r.ok ? await amiResponseText(r) : '[]';
    // ★정상 응답이고 해석에 성공한 **배열**일 때만 캐시한다. 실패 응답의 '[]' 를 캐시하면
    //   다음 데이터 배포 전까지 그 폰에서 실효 리스트가 통째로 사라졌다(2026-10-19 감사).
    let parsed;
    try { parsed = JSON.parse(text); } catch (e) { parsed = null; }
    if (!r.ok || !Array.isArray(parsed) || !parsed.length) {
        console.warn('[siteData] 비정상 응답 — 캐시 안 함', r.status, file);
        return Array.isArray(parsed) ? parsed : [];
    }
    if (ver) {
        try {
            await idbSet('site-data', { version: ver, text });
            console.log('[siteData] 풀 fetch + IDB 캐시 갱신, ver', ver);
        } catch (e) { console.warn('[siteData] IDB 저장 실패(무시, 동작엔 영향 없음):', e); }
    }
    return parsed;
}

// 실효 외 리스트도 IndexedDB 캐시 (2026-10-20, 영준님 '속도가 왜 이리 느려졌냐').
//   ★버전 판정은 서버 ETag(없으면 Last-Modified)로 한다 — HEAD 한 번(수백 바이트)으로 내용이 바뀌었는지 안다.
//     별도 버전 파일을 두면 데이터 배포 때 갱신을 잊는 순간 폰이 옛 데이터를 계속 쓴다(합동은 매일 바뀐다).
//   ★정상 응답이고 배열일 때만 캐시한다(실패 응답 캐시 금지 — loadSiteDataCached 와 같은 규칙).
//   어떤 실패든 그냥 받아 온다(누락 금지).
async function loadListCached(file) {
    const key = 'list:' + file;
    let tag = null;
    try {
        const h = await fetch(amiDataUrl(file), { method: 'HEAD', cache: 'no-store' });
        if (h.ok) tag = h.headers.get('etag') || h.headers.get('last-modified');
    } catch (e) { /* 못 받으면 캐시 판정 없이 받아 온다 */ }
    if (tag && typeof idbGet === 'function') {
        try {
            const c = await idbGet(key);
            if (c && c.tag === tag && typeof c.text === 'string') {
                console.log('[list] 캐시 히트(IDB)', file);
                return JSON.parse(c.text);
            }
        } catch (e) { /* IDB 실패 → 받아 온다 */ }
    }
    const r = await fetch(amiDataUrl(file), { cache: 'no-cache' });
    const text = r.ok ? await amiResponseText(r) : '[]';
    let parsed;
    try { parsed = JSON.parse(text); } catch (e) { parsed = null; }
    if (!r.ok || !Array.isArray(parsed)) {
        console.warn('[list] 비정상 응답 — 캐시 안 함', r.status, file);
        return Array.isArray(parsed) ? parsed : [];
    }
    const tag2 = r.headers.get('etag') || r.headers.get('last-modified') || tag;
    if (tag2 && typeof idbSet === 'function') {
        try { await idbSet(key, { tag: tag2, text }); } catch (e) { console.warn('[list] IDB 저장 실패(무시):', e); }
    }
    return parsed;
}

// 큰 리스트 — 첫 화면을 먼저 그린 뒤 뒤에서 불러온다(25미청구 14.5MB · 불가 6.7MB).
//   ★상태키가 안 흔들린다: 이 둘은 네임스페이스 카테고리라 실효·합동의 갈림 판정에 끼지 않는다(js/status-key.js).
//   ★미조치(2026-11-07, 14만 계기)도 여기 — 기본 꺼짐이고, 켤 때만 받는다.
//   ★2026-11-10 레지스트리 deferred 에서 만든다 — 새 큰 리스트(미조치(lte) 등)는 레지스트리 한 줄로 따라온다.
const DEFERRED_CATEGORIES = DATASETS.filter(d => d.deferred).map(d => d.category);

// 지도 초기화 (카카오맵 생성 + 마커 로드)
async function initMap() {
    // 보관소는 IndexedDB(비동기)로 옮겼다 — 첫 화면을 옛 상태로라도 즉시 그리기 위해
    //   여기서 먼저 읽는다. initFirebase 도 같은 함수를 쓰며, 두 번 읽어도 싸다.
    workStatus = await loadStatusStored();
    const container = document.getElementById('map');

    // 마지막 지도 위치/줌 레벨 복원
    const saved = (() => { try { return JSON.parse(localStorage.getItem('ami_map_view')); } catch { return null; } })();
    // 저장된 위치가 없으면(첫 실행) 첫 마커가 생길 때 고른 지사로 한 번 맞춘다(loadMarkers 끝).
    //   안 하면 기본 위치(용산)에 머물러 고른 지사 마커가 전부 화면 밖이라 '리스트가 안 나온다'(2026-11-08).
    // 2026-11-24 영준님('2, 첫 로그인 때만 3'): 평소 열 때 = 마지막 위치·줌 그대로.
    //   새로 로그인한 직후(login.html 이 남긴 표시) 또는 저장 위치가 없을 때만 = 고른 구 중심 · 레벨 6.
    //   표시는 여기서 한 번 읽고 바로 지운다 — 새로고침·다시 열기는 평소 열기다.
    const _freshLogin = sessionStorage.getItem('ami_fresh_login') === '1';
    sessionStorage.removeItem('ami_fresh_login');
    const _fitFirst = _freshLogin || !saved;
    _fitOnFirstMarkers = _fitFirst;
    const options = {
        center: new kakao.maps.LatLng(saved ? saved.lat : 37.525, saved ? saved.lng : 126.960),
        level: saved ? saved.level : 4
    };
    map = new kakao.maps.Map(container, options);

    // 행정동 경계(60KB gzip)는 리스트 파일과 나란히 지금 받기 시작한다 — 첫 원이 격자로 한 번 그려졌다 바뀌는 깜빡임을 없앤다
    hdEnsure(() => { _cellCache.cells = null; if (map && markerPolicyForLevel(map.getLevel()) === 'hide') renderClusterBubbles(); });

    // 지도에서 주소 추가(js/add-site.js) — + 버튼·지도 누르기
    if (typeof initAddSite === 'function') initAddSite();

    // 근접 마커 분산은 픽셀 간격이라 줌마다 위치를 다시 잡는다(spreadOverlappingMarkers)
    kakao.maps.event.addListener(map, 'zoom_changed', relayoutSpreadMarkers);
    // 숨김 구간 바로 앞 레벨(미조치 켜짐, 레벨 5)에서 줌이 시작되면 **미리 다 뗀다**. 카카오 setLevel 은
    //   zoom_changed 를 내기 전에 붙어 있는 오버레이를 새 레벨로 전부 다시 배치한다 — 레벨 5 에 7천 개가
    //   붙은 채 6 으로 가면 그 한 번에 12초 멈췄다(실측: 미리 떼면 6ms). 줌을 시작할 때는 방향을 모르니
    //   들어갈 때도 떼고, idle 의 cullMarkers 가 새 레벨에 맞게 다시 붙인다(떼기 7천 개 0.1초).
    kakao.maps.event.addListener(map, 'zoom_start', () => {
        if (map.getLevel() >= HIDE_LEVEL_WITH_MICHOCHI - 1) detachAllMarkers();   // 리스트 무관(2026-11-08 동그라미)
        clearClusterBubbles();
        hdInfoHide();
    });
    // 사용자가 지도를 끌면 늦게 온 파일 뒤 맞춤(_fitAfterLoad)은 하지 않는다 — 보던 자리를 뺏지 않게
    kakao.maps.event.addListener(map, 'dragstart', () => { _fitAfterLoad = false; });

    // 지도 이동/줌 변경 시 현재 뷰 저장 + 화면 안 마커만 붙이기(cullMarkers)
    kakao.maps.event.addListener(map, 'idle', () => {
        const c = map.getCenter();
        localStorage.setItem('ami_map_view', JSON.stringify({ lat: c.getLat(), lng: c.getLng(), level: map.getLevel() }));
        cullMarkers();
    });

    const _first = DATASETS.filter(d => !DEFERRED_CATEGORIES.includes(d.category));
    // 큰 리스트는 **켜져 있을 때만** 받는다 — 꺼진 리스트의 14MB 파싱이 버벅임의 원인이었다(2026-10-20)
    const _selNow = getSelectedCategories();
    const _later = DATASETS.filter(d => DEFERRED_CATEGORIES.includes(d.category) && _selNow.has(d.category));
    try {
        const loaded = await Promise.all(_first.map(d => loadDataset(d, currentJisaForLoad())));
        sampleData = loaded.flat();
    } catch (e) {
        console.error('[siteData] 로드 실패:', e);
        sampleData = [];
    }
    console.log('[siteData] 로드 완료:', sampleData.length, '개',
        DATASETS.map(d => `${d.category}=${sampleData.filter(r => r.category===d.category).length}`).join(', '));

    // ★반드시 sampleData 전체로 만든다. 지사·구·카테고리로 거른 부분집합을 쓰면
    //   화면 필터에 따라 키가 달라져 같은 마커가 다른 기록을 읽는다.
    statusKeyIndex = buildStatusKeyIndex(sampleData);
    console.log('[statusKey] 마커 여러 개로 갈린 주소:', statusKeyIndex.splitAddresses.length, '건');
    // 지도에서 직접 추가한 개소 — 보관된 workStatus 에서 행을 만든다(js/add-site.js). 키 인덱스와 무관하다.
    if (typeof addedSiteRowsFromStatus === 'function') {
        sampleData = sampleData.concat(addedSiteRowsFromStatus());
    }

    collectDatasetDates();   // 날짜 트리 목록 — populateCategoryFilter/loadMarkers 보다 먼저
    populateJisaOptions();
    populateCategoryFilter();
    loadMarkers();
    // 큰 리스트는 뒤에서 — 첫 화면(실효·합동 등)을 붙잡지 않는다
    // 첫 진입 맞춤(새 로그인·저장 위치 없음)일 때만 미조치 지사 파일이 늦게 와도 한 번 더 — 그사이 지도를 끌면 안 한다(dragstart)
    _fitAfterLoad = _fitFirst;
    const _laterDone = loadDeferredLists(_later);
    await initFirebase();
    markers.forEach(m => repaintMarker(m));
    if (typeof syncAddedSiteRows === 'function') syncAddedSiteRows();
    // 강제 종료 뒤 다시 켜졌으면 30분 안일 때만 열던 상세를 다시 연다(js/detail.js 안전망, 2026-12-15)
    if (typeof tryResumeDetail === 'function') { try { tryResumeDetail(); } catch (e) { console.warn('[resume] 실패(무시):', e); } }
    await _laterDone;
}

// 큰 리스트를 받는 중이면 그 약속 — 주소 추가가 '이미 있는 주소' 판정 전에 기다린다(js/add-site.js)
let _deferredLoading = null;
function loadDeferredLists(list) {
    const p = _loadDeferredLists(list);
    _deferredLoading = p;
    p.finally(() => { if (_deferredLoading === p) _deferredLoading = null; });
    return p;
}
// 지사를 바꾼 뒤 지사별 파일이 늦게 도착하면 그때 지도를 맞춘다(onJisaChange)
let _fitAfterLoad = false;
async function _loadDeferredLists(list) {
    // 받을 파일이 남은 것만 — 이미 받은 파일은 loadDataset 이 건너뛴다(_loadedFiles)
    const jisa = currentJisaForLoad();
    list = (list || []).filter(d => datasetFiles(d, jisa).some(f => !_loadedFiles.has(f)));
    if (!list.length) { _fitAfterLoad = false; return; }
    try {
        const loaded = await Promise.all(list.map(d => loadDataset(d, jisa)));
        const rows = loaded.flat();
        if (!rows.length) return;
        sampleData = sampleData.concat(rows);
        statusKeyIndex = buildStatusKeyIndex(sampleData);
        collectDatasetDates();
        // 선택된 리스트에 들어 있을 때만 다시 그린다(꺼져 있으면 마커가 안 바뀐다)
        const sel = getSelectedCategories();
        if (list.some(d => sel.has(d.category))) {
            rebuildMarkers();
            if (_fitAfterLoad) fitToFilteredMarkers();
        }
        console.log('[siteData] 큰 리스트 뒤늦게 반영:', rows.length, '개');
    } catch (e) {
        console.warn('[siteData] 큰 리스트 로드 실패:', e);
    } finally {
        _fitAfterLoad = false;
    }
}

// 켜진 리스트 중 아직 안 받은 파일이 있으면 받는다 — 꺼져 있던 큰 리스트를 켰을 때 · 지사를 바꿨을 때(지사별 파일).
//   반환: 받기 시작했으면 true.
function ensureDeferredForSelection() {
    const sel = getSelectedCategories();
    const jisa = currentJisaForLoad();
    const need = DATASETS.filter(d => sel.has(d.category)
        && (DEFERRED_CATEGORIES.includes(d.category) || d.fileByJisa)
        && datasetFiles(d, jisa).some(f => !_loadedFiles.has(f)));
    if (need.length) loadDeferredLists(need);
    return need.length > 0;
}

// 지사 드롭다운 옵션 채우기 (JISA_TO_GU 7개 키 기준 + localStorage 복원)
function populateJisaOptions() {
    const select = document.getElementById('jisa-select');
    if (!select) return;

    // 옵션은 JISA_TO_GU 키 7개 (데이터 raw 지사 아님 — 기타 오염 무시)
    // ★전용 그룹 계정(광명 kmtest)은 지사·구 필터를 쓰지 않는다 — 리스트 밑 묶음 체크박스로 고른다
    //   (영준님 2026-10-30 "지사가 아니라 리스트에서 동 묶어야 함"). 화면은 view-only.js 가 숨긴다.
    if (_LS_NS) {
        // 지사 칸·제목·구분선을 숨긴다(예전 view-only.js 가 하던 일 — 2026-10-31 보기 전용을 풀며 여기로)
        const jf = document.querySelector('.jisa-filter');
        if (jf) {
            jf.style.display = 'none';
            const lab = jf.previousElementSibling;
            if (lab && lab.classList.contains('am-section-label')) lab.style.display = 'none';
            const sep = jf.nextElementSibling;
            if (sep && sep.classList.contains('am-sep')) sep.style.display = 'none';
        }
        return;
    }
    const jisaList = Object.keys(JISA_TO_GU);

    // 실제 데이터에 미분류 항목이 있으면 옵션 끝에 추가 + 경고
    const hasMibunryu = sampleData.some(item => jisaOf(item) === '미분류');
    if (hasMibunryu) {
        console.warn('[populateJisaOptions] 미분류 항목 존재 — 주소에서 구 추출 실패 건 있음');
        jisaList.push('미분류');
    }

    jisaList.forEach(j => {
        const opt = document.createElement('option');
        opt.value = j;
        opt.textContent = j;
        select.appendChild(opt);
    });

    const saved = localStorage.getItem(lsKey('ami_selected_jisa')) || '';
    if (saved && jisaList.includes(saved)) {
        // 저장된 지사가 유효한 옵션에 있으면 복원
        select.value = saved;
    } else {
        // 저장값 없거나 지금 옵션에 없음 — 화면만 첫 지사로 임시 선택한다.
        //   ★저장값은 덮어쓰지 않는다(2026-10-20 영준님 '자꾸 강북성북이 나온다'). 덮어쓰면 한 번
        //     옵션에 없던 순간(예: '미분류' 가 이번 데이터에 없음) 저장 지사가 영영 첫 지사로 바뀐다.
        //     작업자가 지사를 직접 고를 때(onJisaChange)만 저장한다. 마커는 화면 선택값을 따른다(loadMarkers).
        select.value = jisaList[0];
    }

    // 구 체크박스 초기 렌더
    renderGuCheckboxes(select.value);
}

// 구 선택 렌더 (지사 변경 시 + 초기 진입 시 호출)
//   ★구는 한 번에 하나만(2026-11-08 영준님 "마포용산이면 체크박스가 아니라 셀렉트 버튼으로. 두 개 다 띄우는 경우가
//     생겨서"). 버튼 하나만 켜지고 '전체'·'전부 끔' 상태는 없다. 저장값 ami_selected_gu 는 배열 그대로지만 항상 1개다.
//   저장값이 없거나·비었거나·여럿이거나·이 지사 구가 아니면 → 이 지사 구 중 저장값에 먼저 나온 것, 없으면 첫 구.
//   (함수 이름은 호출부가 여럿이라 그대로 둔다)
function selectedGuFor(gus) {
    let arr = [];
    try { arr = JSON.parse(localStorage.getItem(lsKey('ami_selected_gu')) || '[]'); } catch { arr = []; }
    if (!Array.isArray(arr)) arr = [];
    return arr.find(g => gus.includes(g)) || gus[0];
}
function renderGuCheckboxes(jisa) {
    const container = document.getElementById('gu-checkboxes');
    if (!container) return;
    container.innerHTML = '';
    container.classList.add('gu-single');

    const gus = JISA_TO_GU[jisa] || (jisa === '미분류' ? ['미분류'] : []);
    if (gus.length === 0) {
        // 구 목록이 없는 지사 — 구로 거르지 않는다(null = 지사 전체)
        localStorage.removeItem(lsKey('ami_selected_gu'));
        return;
    }
    const sel = selectedGuFor(gus);
    localStorage.setItem(lsKey('ami_selected_gu'), JSON.stringify([sel]));   // 항상 1개로 맞춘다(마이그레이션)

    gus.forEach(g => {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'gu-btn' + (g === sel ? ' active' : '');
        btn.dataset.gu = g;
        btn.textContent = g;
        btn.setAttribute('aria-pressed', g === sel ? 'true' : 'false');
        btn.addEventListener('click', () => onGuSelect(g));
        container.appendChild(btn);
    });
}

// 현재 필터(지사/구) 적용된 마커 전체가 보이도록 지도 맞춤.
//   ★사용자가 지사/구를 바꿀 때만 호출 — init/loadMarkers 경로에서 부르면
//   앱 켤 때마다 fit돼서 '마지막 위치 유지'가 깨진다. 지리 필터에만 적용(카테고리 제외).
function fitToFilteredMarkers() {
    if (!markers.length) return;
    const bounds = new kakao.maps.LatLngBounds();
    // 마커는 화면에 들어올 때 만든다(cullMarkers) — 위치는 마커 객체의 좌표로 잡는다
    markers.forEach(m => bounds.extend(new kakao.maps.LatLng(markerLat(m), markerLng(m))));
    if (bounds.isEmpty()) return;
    // 2026-11-22 영준님: 고른 구(구가 없으면 지사) 마커 범위의 중심으로, 레벨은 **6 고정** — 원(행정동)이 바로 보이게.
    //   (예전: 범위 맞춤 + 레벨 5 상한 -> 마커로 떨어져 원이 안 보였다)
    const c = bounds.getSouthWest(), d = bounds.getNorthEast();
    map.setLevel(HIDE_LEVEL_WITH_MICHOCHI);
    map.setCenter(new kakao.maps.LatLng((c.getLat() + d.getLat()) / 2, (c.getLng() + d.getLng()) / 2));
}

// 지사 선택 변경 시 마커 재생성
function onJisaChange() {
    const select = document.getElementById('jisa-select');
    const value = select ? select.value : '';
    localStorage.setItem(lsKey('ami_selected_jisa'), value);
    // 지사 바뀌면 구 선택 초기화 — 새 지사의 첫 구 하나(renderGuCheckboxes 가 저장까지 한다)
    localStorage.removeItem(lsKey('ami_selected_gu'));
    renderGuCheckboxes(value);
    clearMarkers();
    loadMarkers();
    refreshAllMarkers();
    fitToFilteredMarkers();   // 선택 지사 영역으로 지도 이동
    // 지사별 파일 리스트(미조치)는 이 지사 파일을 지금 받는다 — 도착하면 다시 그리고 지도를 한 번 더 맞춘다
    _fitAfterLoad = ensureDeferredForSelection();
}

// 구 버튼 누름 — 그 구 하나만 켠다(이미 켜진 구를 다시 누르면 아무것도 안 바뀐다 — 빈 상태 없음)
function onGuSelect(g) {
    let cur = [];
    try { cur = JSON.parse(localStorage.getItem(lsKey('ami_selected_gu')) || '[]'); } catch { cur = []; }
    if (cur.length === 1 && cur[0] === g) return;
    localStorage.setItem(lsKey('ami_selected_gu'), JSON.stringify([g]));
    document.querySelectorAll('#gu-checkboxes .gu-btn').forEach(b => {
        const on = b.dataset.gu === g;
        b.classList.toggle('active', on);
        b.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
    clearMarkers();
    loadMarkers();
    refreshAllMarkers();
    fitToFilteredMarkers();   // 선택 구 중심 · 레벨 6
}

// 마커 전체 재생성 (필터 변경 공통 처리)
function rebuildMarkers() {
    clearMarkers();
    loadMarkers();
    refreshAllMarkers();
}

// 지도에서 마커를 전부 뗀다(아직 만들지 않은 마커는 뗄 것이 없다)
function clearMarkers() {
    markers.forEach(m => { if (m.overlay) m.overlay.setMap(null); });
    markers = [];
}

// 현재 화면의 카테고리 체크 상태를 저장한다.
//   ★선택자에 input.cat-cb 를 쓴다. 패널 안에 날짜 체크박스(input.date-cb)가 함께 있어
//     예전처럼 input[type=checkbox] 를 통째로 긁으면 날짜가 카테고리로 섞여 들어간다.
//   ★':checked' 를 쓰지 않는다 — 중간표시(indeterminate) 인 체크박스는 checked 가 true 라도
//     ':checked' 에 안 걸린다(크로미움 실측 2026-08-19). 날짜를 일부만 켠 합동시공이 통째로
//     꺼져 보이던 원인. .checked 속성을 직접 읽는다.
function syncSelectedCategories() {
    const set = new Set();
    document.querySelectorAll('.category-filter input.cat-cb').forEach(c => {
        if (c.checked) set.add(c.value);
    });
    setSelectedCategories(set);
}

// 카테고리 체크박스 변경 시 마커 재생성
function onCategoryChange(e) {
    syncSelectedCategories();
    // 부모(카테고리)를 켜고 끄면 자식(날짜) 전체가 따라간다 — 트리 기본 동작.
    const cat = e && e.target && e.target.value;
    if (cat && datasetDates[cat]) {
        const on = e.target.checked;
        const boxes = document.querySelectorAll(`.date-subtree input.date-cb[data-cat="${cat}"]`);
        boxes.forEach(b => { b.checked = on; });
        setSelectedDates(cat, new Set(on ? datasetDates[cat] : []));
        e.target.indeterminate = false;
    }
    rebuildMarkers();
    ensureDeferredForSelection();
}

// 날짜(자식) 체크박스 변경 — 선택 저장 + 부모 상태 동기화
function onDateChange(cat) {
    const boxes = [...document.querySelectorAll(`.date-subtree input.date-cb[data-cat="${cat}"]`)];
    const on = boxes.filter(b => b.checked).map(b => b.value);
    setSelectedDates(cat, new Set(on));
    // 하나라도 켜져 있으면 부모 ON, 전부 꺼지면 부모 OFF (일부만이면 중간 표시)
    const parent = document.getElementById('cat-' + cat);
    if (parent) {
        parent.checked = on.length > 0;
        parent.indeterminate = on.length > 0 && on.length < boxes.length;
        syncSelectedCategories();
    }
    rebuildMarkers();
}

// 카테고리 체크박스 초기 복원 (저장된 상태 → UI 반영)
function restoreCategoryCheckboxes() {
    const saved = getSelectedCategories();
    document.querySelectorAll('.category-filter input.cat-cb').forEach(c => {
        c.checked = saved.has(c.value);
    });
}

// 날짜 라벨 — '20260819' -> '0819'
function formatWorkDay(v) {
    const s = String(v);
    return s.length === 8 ? s.slice(4) : s;
}

// 리스트 마커 색 — 실제 마커와 같은 css 규칙(.custom-marker.<markerColor> .pin-body, 없으면 green)을 그려 보고 읽는다.
function markerColorOf(d) {
    try {
        const wrap = document.createElement('div');
        wrap.className = 'custom-marker ' + (d.markerColor || 'green');
        wrap.style.cssText = 'position:absolute;left:-9999px;top:-9999px;';
        wrap.innerHTML = '<svg><path class="pin-body" d="M0 0"/></svg>';
        document.body.appendChild(wrap);
        const c = getComputedStyle(wrap.querySelector('.pin-body')).fill;
        wrap.remove();
        return c && c !== 'none' ? c : '';
    } catch (e) { return ''; }
}

// 카테고리 토글 패널 — DATASETS 기반 동적 생성 + 토글/외부클릭/ESC 처리
function populateCategoryFilter() {
    const panel = document.getElementById('category-panel');
    const toggleBtn = document.getElementById('category-toggle');
    if (!panel || !toggleBtn) return;

    const saved = getSelectedCategories();

    // 메뉴 순서 — 레지스트리 순서 그대로, menuOrder 가 작은 것이 위(미조치 = 메인 리스트라 맨 위, 영준님 2026-11-07).
    //   ★메뉴 표시 순서만이다. 마커 겹침 우선순위(MARKER_PRIORITY)·로드 순서·통계 순서와는 무관하다.
    // ★2026-12-15 두 구역(영준님 "리스트에 관리자 전용 나눠주고") — 위 = 공개, 아래 = '관리자 전용' 제목 줄 밑.
    //   관리자 전용 = 레지스트리 allowGroup 이 있는 리스트(전용 계정 그룹 — 광명 kmtest 자기 리스트 — 은 빼고).
    //   작업자 계정은 그 리스트가 DATASETS 에 없으니 아래 구역 자체가 안 생긴다(목록 하드코딩 없음).
    const _ex = (typeof authExclusiveGroup === 'function') ? authExclusiveGroup() : null;
    const adminOnly = d => !!d.allowGroup && d.allowGroup !== _ex;
    const menuList = DATASETS.map((d, i) => [d, i])
        .sort((a, b) => ((adminOnly(a[0]) ? 1 : 0) - (adminOnly(b[0]) ? 1 : 0))
            || ((a[0].menuOrder || 0) - (b[0].menuOrder || 0)) || (a[1] - b[1]))
        .map(x => x[0]);
    let _adminHead = false;
    menuList.forEach(d => {
        if (adminOnly(d) && !_adminHead) {
            _adminHead = true;
            const h = document.createElement('div');
            h.className = 'cat-section-title';
            h.textContent = '관리자 전용';
            panel.appendChild(h);
        }
        const lbl = document.createElement('label');
        const cb = document.createElement('input');
        cb.type = 'checkbox';
        cb.className = 'cat-cb';
        cb.id = 'cat-' + d.category;
        cb.value = d.category;
        cb.checked = saved.has(d.category);
        cb.addEventListener('change', onCategoryChange);
        lbl.appendChild(cb);
        lbl.appendChild(document.createTextNode(d.uiLabel));
        // 줄 끝 점 = 그 리스트 마커 색(CALM 톤 2026-12-15). 색은 css/marker.css 에서 읽는다 — 표를 따로 두지 않는다.
        const dotC = markerColorOf(d);
        if (dotC) { const dot = document.createElement('span'); dot.className = 'cat-dot'; dot.style.background = dotC; lbl.appendChild(dot); }
        panel.appendChild(lbl);

        // 날짜 트리 — dateField 가 있는 데이터셋만. 목록은 데이터에서 뽑는다(하드코딩 금지).
        const dates = datasetDates[d.category] || [];
        if (!dates.length) return;
        let selDates = getSelectedDates(d.category);
        // 자기수리: 부모가 켜져 있는데 켜진 날짜가 하나도 없으면 아무것도 안 보이는 죽은 상태다.
        //   (옛 저장값이나 중간에 끊긴 조작에서 생길 수 있다) 전체 켬으로 되돌린다.
        if (cb.checked && !dates.some(v => selDates.has(v))) {
            selDates = new Set(dates);
            setSelectedDates(d.category, selDates);
        }
        const box = document.createElement('div');
        box.className = 'date-subtree';
        dates.forEach(v => {
            const sub = document.createElement('label');
            const scb = document.createElement('input');
            scb.type = 'checkbox';
            scb.className = 'date-cb';
            scb.value = v;
            scb.dataset.cat = d.category;
            // 부모가 꺼져 있으면 자식도 꺼진 것으로 보인다 — 어차피 카테고리 필터에서
            //   통째로 걸러지므로, 체크된 자식만 남겨 두면 화면과 실제가 어긋난다.
            scb.checked = cb.checked && selDates.has(v);
            scb.addEventListener('change', () => onDateChange(d.category));
            sub.appendChild(scb);
            // 묶음 트리는 이름 + 계기 수, 날짜 트리는 '0819' 형식
            sub.appendChild(document.createTextNode(d.groupOrder
                ? `${v} ${sampleData.filter(r => r.category === d.category && String(r[d.dateField] || '') === v).length.toLocaleString()}`
                : formatWorkDay(v)));
            box.appendChild(sub);
        });
        panel.appendChild(box);
        // 부모 중간표시 동기화(일부 날짜만 켜진 상태로 재진입했을 때)
        const onCount = dates.filter(v => selDates.has(v)).length;
        cb.indeterminate = cb.checked && onCount < dates.length;
    });

    toggleBtn.addEventListener('click', () => {
        panel.classList.toggle('open');
    });

    document.addEventListener('click', (e) => {
        const filter = document.getElementById('category-filter');
        if (filter && !filter.contains(e.target)) {
            panel.classList.remove('open');
        }
    });

    document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') panel.classList.remove('open');
    });
}

// 카테고리 필터 — 체크된 카테고리만 표시 (localStorage 저장)
function getSelectedCategories() {
    // ★목록을 손으로 적지 않는다 — DATASETS 에서 파생한다(2026-09-15).
    //   손으로 적던 때는 데이터셋을 새로 올려도 여기 안 넣으면 **로드는 되는데 마커가 0개**였다.
    //   화면엔 아무 오류도 안 뜨고 카테고리 패널에만 나와서, 데이터가 잘못된 줄 알기 쉽다
    //   (실측 2026-09-15: LP무기록 201건이 sampleData 에 들어왔는데 마커 0개).
    //   DATASETS 는 onMap·adminOnly 가 이미 걸러진 목록이라 그대로 쓰면 된다.
    const ALL = DATASETS.map(d => d.category);
    const saved = localStorage.getItem(lsKey('ami_selected_categories'));
    if (saved) try {
        const set = new Set(JSON.parse(saved));
        // 새 카테고리는 **꺼진 채로** 둔다(2026-10-20 영준님 — 기본값 전부 끔). 본 것으로만 기록한다.
        const seenKey = lsKey('ami_seen_categories');
        const seen = new Set(JSON.parse(localStorage.getItem(seenKey) || '[]'));
        let changed = false, selChanged = false;
        //   ★예외: 레지스트리에 defaultOn 이 걸린 리스트는 처음 보는 순간 **켜 준다**(선조치 — 영준님 2026-10-30
        //     "업데이트 후 모두 체크"). 이미 본 뒤 작업자가 끈 것은 다시 켜지 않는다(seen 에 기록되므로).
        ALL.forEach(c => {
            if (seen.has(c)) return;
            seen.add(c); changed = true;
            if (DEFAULT_ON_CATEGORIES.includes(c) && !set.has(c)) { set.add(c); selChanged = true; }
        });
        if (changed) localStorage.setItem(seenKey, JSON.stringify([...seen]));
        if (selChanged) localStorage.setItem(lsKey('ami_selected_categories'), JSON.stringify([...set]));
        return set;
    } catch {}
    // 첫 진입 — **전부 끔**(2026-10-20 영준님). 전부 켜면 25미청구·불가까지 받아 느려지고 마커가 폭증한다.
    //   작업자가 메뉴 > 리스트에서 필요한 것만 켠다. 저장된 선택이 있는 사람은 위에서 그대로 쓴다.
    //   ★defaultOn 리스트(선조치)만은 첫 진입에도 켠다.
    const first = ALL.filter(c => DEFAULT_ON_CATEGORIES.includes(c));
    localStorage.setItem(lsKey('ami_seen_categories'), JSON.stringify(ALL));
    localStorage.setItem(lsKey('ami_selected_categories'), JSON.stringify(first));
    return new Set(first);
}
// 레지스트리 defaultOn — 새로 올라오면 기존 선택이 있는 사람에게도 켜진 채로 보이는 리스트.
const DEFAULT_ON_CATEGORIES = DATASETS.filter(d => d.defaultOn).map(d => d.category);
function setSelectedCategories(setObj) {
    localStorage.setItem(lsKey('ami_selected_categories'), JSON.stringify([...setObj]));
}

// ── 날짜 트리(합동시공 등 매일 쌓이는 데이터셋) ─────────────────────────────
//   category -> ['20260820','20260819', ...] 최신 먼저. sampleData 로드 직후 채운다.
let datasetDates = {};

function collectDatasetDates() {
    datasetDates = {};
    DATASETS.forEach(d => {
        if (!d.dateField) return;
        const set = new Set();
        sampleData.forEach(r => {
            if (r.category !== d.category) return;
            const v = r[d.dateField];
            if (v) set.add(String(v));
        });
        // 묶음 트리(groupOrder 지정 — 광명)는 정한 순서, 날짜 트리는 최신이 위
        datasetDates[d.category] = d.groupOrder
            ? d.groupOrder.filter(v => set.has(v)).concat([...set].filter(v => !d.groupOrder.includes(v)).sort())
            : [...set].sort().reverse();
    });
}

// 선택된 날짜 — 저장값이 없으면 전부 켬. **새로 생긴 날짜는 자동으로 켠다**
//   (매일 늘어나므로 하드코딩 금지. 카테고리 신규 자동ON과 같은 방식).
function getSelectedDates(cat) {
    const all = datasetDates[cat] || [];
    const selKey = lsKey('ami_selected_dates_' + cat);
    const seenKey = lsKey('ami_seen_dates_' + cat);
    // ★defaultOff(광명 묶음) — 첫 진입은 전부 끔, 새로 생긴 값도 자동으로 켜지 않는다(영준님 2026-10-30
    //   "항상 리스트는 모두 선택이 아닌 모두 해제로"). 날짜 트리(합동)는 예전대로 전부 켬.
    const ds = DATASETS.find(x => x.category === cat);
    const defaultOff = !!(ds && ds.defaultOff);
    const raw = localStorage.getItem(selKey);
    let set = null;
    if (raw) { try { set = new Set(JSON.parse(raw)); } catch { set = null; } }
    if (!set) {
        const init = defaultOff ? [] : all;
        localStorage.setItem(seenKey, JSON.stringify(all));
        localStorage.setItem(selKey, JSON.stringify(init));
        return new Set(init);
    }
    let seen;
    try { seen = new Set(JSON.parse(localStorage.getItem(seenKey) || '[]')); } catch { seen = new Set(); }
    let changed = false;
    all.forEach(v => { if (!seen.has(v)) { if (!defaultOff) set.add(v); seen.add(v); changed = true; } });
    if (changed) {
        localStorage.setItem(seenKey, JSON.stringify([...seen]));
        localStorage.setItem(selKey, JSON.stringify([...set]));
    }
    return set;
}
function setSelectedDates(cat, setObj) {
    localStorage.setItem(lsKey('ami_selected_dates_' + cat), JSON.stringify([...setObj]));
}

// 전체 마커 생성 (카테고리||주소 기준 그룹핑) — 지사·구·카테고리 필터링
function loadMarkers() {
    // 화면에 선택된 지사를 따른다 — 저장값이 무효라 화면만 임시 선택된 경우에도 둘이 어긋나지 않게
    const _jsel = document.getElementById('jisa-select');
    // 전용 그룹 계정은 지사·구로 거르지 않는다(위 populateJisaOptions 참고 — 옛 저장값도 무시).
    const selectedJisa = _LS_NS ? '' : ((_jsel && _jsel.value) || localStorage.getItem(lsKey('ami_selected_jisa')) || '');
    const selectedGuRaw = _LS_NS ? null : localStorage.getItem(lsKey('ami_selected_gu'));
    // ami_selected_gu 없으면(null) 선택 지사 전체 구 표시, 있으면 배열로 파싱
    const selectedGu = selectedGuRaw ? new Set(JSON.parse(selectedGuRaw)) : null;
    const selectedCats = getSelectedCategories();
    // 날짜 트리가 있는 카테고리는 날짜까지 걸러 낸다(합동시공 = 매일 누적).
    const selectedDates = {};
    DATASETS.forEach(d => {
        if (d.dateField && (datasetDates[d.category] || []).length) {
            selectedDates[d.category] = { field: d.dateField, set: getSelectedDates(d.category) };
        }
    });

    const grouped = {};
    sampleData.forEach(item => {
        const g = itemGuOf(item);
        if (selectedJisa && jisaOf(item) !== selectedJisa) return;
        const dsel = selectedDates[item.category];
        // 지도에서 직접 추가한 개소는 작업일이 없다 — 날짜 트리로 거르지 않는다
        if (dsel && !item._addedSite && !dsel.set.has(String(item[dsel.field] || ''))) return;
        // selectedGu가 null이면(미설정) 전체 구 표시, Set이면 체크된 구만 (빈 Set=전부 해제=아무것도 안 보임)
        if (selectedGu && !selectedGu.has(g === null ? '미분류' : g)) return;
        if (item.lat == null || item.lng == null) return;
        if (!selectedCats.has(item.category)) return;
        // 좌표 기준 그룹핑 — 같은 좌표(=같은 지점)면 한 마커로 합침.
        //   도로명으로 좌표 뽑아 인접 다른 지번이 같은 좌표에 박힌 케이스(재건축 한 건물 등) 통합.
        //   카테고리(실효/skt/tou) 다르면 다른 사업이라 별도 마커 유지.
        // ★좌표를 **정규화해서** 키를 만든다(영준님 2026-09-21 '연희맛로 20').
        //   예전엔 원값 문자열이라 값이 같아도 자릿수가 다르면(37.566847167 vs
        //   37.5668471674677) 다른 마커가 됐고, 아래 spreadOverlappingMarkers 는
        //   toFixed(6) 로 같다고 보고 **나선형으로 벌려 놓기까지** 했다.
        //   ★이 키는 status-key.js markerKeyOf 와 같은 자릿수(6)여야 한다.
        //   (분산은 2026-10-06 부터 거리 기준이라 이 키와 독립이다 — spreadOverlappingMarkers)
        const key = `${item.category}||${(+item.lat).toFixed(6)}||${(+item.lng).toFixed(6)}`;
        if (!grouped[key]) {
            grouped[key] = {
                meters: [],
                lat: item.lat,
                lng: item.lng,
                roadAddress: item.도로명주소,
                category: item.category,
                address: item.주소,   // 대표 지번(첫 레코드) — 표시용
                addresses: [],        // 합쳐진 구성 지번 전체(중복 좌표) — 표시용
                statusKeys: [],       // 이 마커가 읽고 쓰는 workStatus 키
            };
        }
        grouped[key].meters.push(item);
        if (item.주소 && !grouped[key].addresses.includes(item.주소)) {
            grouped[key].addresses.push(item.주소);
        }
        const sk = statusKeyOf(item, statusKeyIndex);
        if (sk && !grouped[key].statusKeys.includes(sk)) {
            grouped[key].statusKeys.push(sk);
        }
    });

    // 5m 이내로 붙은 마커들 — 화면 픽셀 간격으로 분산(합치지는 않는다)
    spreadOverlappingMarkers(grouped);

    Object.values(grouped).forEach(data => {
        createMarker(data.lat, data.lng, data.address, data.meters, data.category, data.addresses, data.statusKeys);
        // 분산된 마커는 줌이 바뀔 때 픽셀 간격을 다시 맞춘다(relayoutSpreadMarkers)
        if (data.spread) markers[markers.length - 1].spread = data.spread;
    });
    showNoListHint(selectedCats.size === 0);
    if (_fitOnFirstMarkers && markers.length) { _fitOnFirstMarkers = false; fitToFilteredMarkers(); }
    cullMarkers();
}

// 리스트가 하나도 안 켜져 있으면 지도 위에 한 줄 안내
function showNoListHint(on) {
    let el = document.getElementById('no-list-hint');
    if (!on) { if (el) el.style.display = 'none'; return; }
    if (!el) {
        el = document.createElement('div');
        el.id = 'no-list-hint';
        el.style.cssText = 'position:fixed;top:64px;left:50%;transform:translateX(-50%);z-index:900;'
            + 'background:rgba(17,24,39,0.85);color:#fff;font-size:13px;font-weight:700;padding:8px 14px;'
            + 'border-radius:999px;pointer-events:none;white-space:nowrap;';
        el.textContent = '메뉴 > 리스트에서 볼 리스트 선택';
        document.body.appendChild(el);
    }
    el.style.display = '';
}

// 합친 마커의 구성 상태 집계 — 보수적(하나라도 미완이면 미완색).
//   우선순위: fail > hold > (전부 complete면) complete > pending
//   ※ 인자는 표시용 주소가 아니라 workStatus 키 목록이다(js/status-key.js).
function aggregateState(addresses) {
    if (!addresses || !addresses.length) return 'pending';
    const states = addresses.map(a => (workStatus[a] && workStatus[a].state) || 'pending');
    if (states.some(s => s === 'fail')) return 'fail';
    if (states.some(s => s === 'hold')) return 'hold';
    if (states.every(s => s === 'complete')) return 'complete';
    return 'pending';
}
// 합친 마커의 added_meters 총합(구성 지번 전부)
function aggregateAddedCount(addresses) {
    if (!addresses || !addresses.length) return 0;
    return addresses.reduce((sum, a) => {
        const am = workStatus[a] && workStatus[a].added_meters;
        return sum + (am ? Object.keys(am).length : 0);
    }, 0);
}
// 합친 마커 재작업 여부(구성 지번 중 하나라도)
function aggregateRework(addresses) {
    return (addresses || []).some(a => workStatus[a] && workStatus[a].rework === true);
}

// 근접 마커 덩어리를 중심 기준 해바라기 나선(Sunflower spiral)으로 분산 — 아래 spreadOverlappingMarkers
// 마커 우선순위 — 겹칠 때 **중심에 남고 위에 그려지는** 순서(영준님 2026-09-20).
//   합동 > 실효 > SKT > 25미청구 > 25년 미청구불가. 목록에 없는 카테고리는 뒤로 밀린다.
//   ★두 군데서 쓴다: spreadOverlappingMarkers(중심 선점) · createMarker(zIndex).
//     나선으로 밀어도 겹치는 부분이 남아 **나중에 그려진 마커가 가린다** — zIndex 가 있어야
//     우선순위가 실제로 보인다(불가가 마지막에 그려져 미청구를 가리던 문제, 2026-09-20).
//   ★선조치(KDN 보강 추가분, 2026-10-30)이 맨 앞 — 실효·합동과 같은 주소에 겹쳐도 가려지면 안 된다.
//   ★미조치(2026-11-07)는 맨 뒤 — 다른 리스트와 같은 주소가 많아 위에 그려지면 그쪽 마커를 가린다.
//   한산교체(2026-11-19)는 미조치 바로 앞 — 미조치와 같은 주소가 있어도 가려지지 않게.
//   미보강(2026-12-15)은 한산교체 다음·미조치 앞 — 같은 주소에 남은 미조치(관리자 전용)가 공개 리스트를 가리지 않게.
const MARKER_PRIORITY = ['선조치', '합동', '실효', 'skt', '미청구', '미청구불가', '추가', '한산교체', '미보강', '미조치'];
function markerPriority(category) {
    const i = MARKER_PRIORITY.indexOf(category);
    return i === -1 ? MARKER_PRIORITY.length : i;
}

// ★근접 마커 분산 (영준님 2026-10-06 "안 합쳐도 되니 띄워놔 확실하게")
//   예전엔 toFixed(6) 로 **좌표가 정확히 같은** 마커만 벌렸고, 간격도 미터(2.8m)였다.
//   그래서 두 가지가 다 샜다.
//     1. 1m 떨어진 두 마커(중랑구 동일로 823-1 · 중화동 307-11, 25미청구)는 '같은 좌표'가 아니라서
//        벌리지 않았고, 화면에선 완전히 포개져 1개처럼 보였다(줌 1 에서도 3px 차이).
//     2. 벌린 곳도 2.8m 는 줌 4(기본 줌)에서 약 2px 이다. 마커 폭이 20px 이라 사실상 그대로 겹쳤다.
//   지금 규칙:
//     - SPREAD_NEAR_M 이내로 붙은 마커를 **연쇄로** 한 덩어리로 묶는다(union-find).
//       카테고리가 달라도 묶는다 — 겹쳐 보이는 건 카테고리와 무관하다.
//     - 덩어리 중심(평균 좌표)을 기준으로 해바라기 나선을 **픽셀 단위**로 편다.
//       간격이 화면 픽셀이라 어느 줌에서나 마커가 확실히 떨어져 보인다. 줌이 바뀌면
//       relayoutSpreadMarkers() 가 다시 좌표를 계산한다(initMap 의 zoom_changed).
//     - ★합치지는 않는다. 그룹 키(loadMarkers)는 그대로다 — 상태키·디테일에 영향 없음.
//   ※ 데이터 좌표(meters 의 lat/lng)는 건드리지 않는다. 화면 위치만 옮긴다.
const SPREAD_NEAR_M  = 5;    // 이 거리(m) 이내면 같은 덩어리
const SPREAD_STEP_PX = 30;   // 나선 간격(px) — 핀 20x26 + 여백. 26 은 줌4 실측에서 핀끝이 닿았다
const GOLDEN_ANGLE = Math.PI * (3 - Math.sqrt(5));   // ≈ 137.508°

function _clusterNearby(entries) {
    // entries: [{key, lat, lng}] -> 덩어리 배열(key 배열). 격자 버킷으로 이웃만 비교한다.
    const M_PER_DEG_LAT = 111320;
    const parent = entries.map((_, i) => i);
    const find = i => { while (parent[i] !== i) { parent[i] = parent[parent[i]]; i = parent[i]; } return i; };
    const union = (a, b) => { a = find(a); b = find(b); if (a !== b) parent[b] = a; };
    const cellOf = e => {
        const mLng = M_PER_DEG_LAT * Math.cos(e.lat * Math.PI / 180);
        return [Math.floor(e.lat * M_PER_DEG_LAT / SPREAD_NEAR_M), Math.floor(e.lng * mLng / SPREAD_NEAR_M)];
    };
    const grid = new Map();
    entries.forEach((e, i) => {
        const [cy, cx] = cellOf(e);
        const k = cy + ',' + cx;
        if (!grid.has(k)) grid.set(k, []);
        grid.get(k).push(i);
    });
    entries.forEach((e, i) => {
        const [cy, cx] = cellOf(e);
        const mLng = M_PER_DEG_LAT * Math.cos(e.lat * Math.PI / 180);
        for (let dy = -1; dy <= 1; dy++) for (let dx = -1; dx <= 1; dx++) {
            (grid.get((cy + dy) + ',' + (cx + dx)) || []).forEach(j => {
                if (j <= i) return;
                const o = entries[j];
                const dm = Math.hypot((o.lat - e.lat) * M_PER_DEG_LAT, (o.lng - e.lng) * mLng);
                if (dm <= SPREAD_NEAR_M) union(i, j);
            });
        }
    });
    const groups = new Map();
    entries.forEach((e, i) => {
        const r = find(i);
        if (!groups.has(r)) groups.set(r, []);
        groups.get(r).push(e.key);
    });
    return [...groups.values()];
}

// 덩어리 중심 + 픽셀 오프셋 -> 현재 줌에서의 화면 좌표
function spreadLatLng(sp) {
    const center = new kakao.maps.LatLng(sp.lat0, sp.lng0);
    if (!sp.dx && !sp.dy) return center;
    const proj = map.getProjection();
    const p = proj.containerPointFromCoords(center);
    return proj.coordsFromContainerPoint(new kakao.maps.Point(p.x + sp.dx, p.y + sp.dy));
}

// 줌이 바뀌면 분산된 마커 위치를 다시 계산한다(픽셀 간격 유지).
//   ★붙어 있는 마커만 — 나머지는 화면에 들어와 붙을 때(attachMarker) 그 줌으로 계산한다.
function relayoutSpreadMarkers() {
    const level = map.getLevel();
    markers.forEach(m => {
        if (m.spread && m.attached) { m.overlay.setPosition(spreadLatLng(m.spread)); m._spreadLevel = level; }
    });
}

function spreadOverlappingMarkers(grouped) {
    const entries = Object.entries(grouped).map(([key, d]) => ({ key, lat: +d.lat, lng: +d.lng }));
    const prioOf = key => markerPriority(grouped[key].category);
    _clusterNearby(entries).forEach(keys => {
        if (keys.length <= 1) return;
        // i=0 이 중심이므로 우선순위가 높은 것부터 앞에 둔다(동순위는 원래 순서 유지 — 안정 정렬).
        keys.sort((a, b) => prioOf(a) - prioOf(b));
        const lat0 = keys.reduce((s, k) => s + +grouped[k].lat, 0) / keys.length;
        const lng0 = keys.reduce((s, k) => s + +grouped[k].lng, 0) / keys.length;
        // Sunflower seed pattern: r = step·√i, θ = i·golden_angle (i=0 이 중심)
        keys.forEach((key, i) => {
            const r = SPREAD_STEP_PX * Math.sqrt(i);
            const angle = i * GOLDEN_ANGLE;
            // ★화면 위치는 붙일 때 그 줌으로 계산한다(attachMarker → spreadLatLng). 여기서 미리 하면
            //   덩어리마다 투영 계산을 돌려 만 개 단위 리스트에서 느리다. 모양은 같다(같은 함수·같은 오프셋).
            grouped[key].spread = { lat0, lng0, dx: r * Math.sin(angle), dy: -r * Math.cos(angle) };
        });
    });
}

// 고압철거 마커 라벨 — 숫자(건수) 대신 한전기준을 한 글자로 보여준다(영준님 지시 2026-08-18).
//   철거+재설치 -> '교' / 철거 -> '철'
//   ※데이터셋은 한전기준이 있는 168건만 남겼다(빈칸 83건 제외, apply_gapap_sheet2_fields.py).
//     그래서 빈칸용 라벨('고압')은 없앴고, 한 마커 안에서 교/철이 섞이는 개소도 현재 0곳이다.
//     그래도 원천이 바뀌어 섞이면 작업량이 큰 쪽('교')을 보여준다 — 가서 보니 교체더라는
//     누락을 막기 위한 보수적 선택. 계기별 실제 값은 디테일에서 계기마다 따로 표시된다.
// 마커 위 보조 뱃지 문구. 재작업='재'(빨강), 합동시공='합'(파랑), 둘 다면 '합재'.
//   ※한 슬롯(.marker-fraction)을 공유한다 — 두 개를 겹쳐 띄우면 서로 가린다.
function markerTagText(isHapdong, isRework) {
    if (isHapdong) return isRework ? '합재' : '합';
    return isRework ? '재' : '';
}

// 장애 마커 숫자 — 큰 숫자는 그룹 **전체 계기수**, 아래 작은 칸에 **장애 계기수**를 얹는다
//   (영준님 2026-08-31 "마커의 개수는 계기수(장애 계기수)"). 한 레코드가 MAC 그룹이라
//   같은 주소에 MAC 이 여럿이면 둘 다 합산한다. 323그룹 중 77개는 두 수가 다르다.
// 장애 마커 뱃지 — 모뎀 방식을 한눈에(영준님 2026-09-01). 현장에 뭘 들고 갈지가 갈린다.
//   한 마커에 방식이 섞이는 곳은 304개 중 2개뿐이라, 섞이면 '혼합' 으로 묶는다.
const JANGAE_TECH_SHORT = {
    'KS-PLC': 'PLC', 'K-DCU': 'KDCU', 'LTE_IV': 'LTE', 'SMGW-C': 'SMGW', 'HPGP': 'HPGP',
};
// 레지스트리 badgeFrom 뱃지 — 마커 안 계기들의 한 칸 값을 이름으로 바꿔 map 순서대로 '·' 로 잇는다(2026-11-10).
//   미조치: DCU통신방식 PLC -> 'PLC', K-DCU -> 'IoT', 둘 다면 'PLC·IoT'. map 에 없는 값은 안 쓴다(없으면 '').
//   ★리스트 이름으로 판정하지 않는다 — 새 리스트는 레지스트리 한 줄(js/datasets.js badgeFrom).
function registryBadgeText(category, meters) {
    const ds = DATASET_BY_CATEGORY[category];
    const bf = ds && ds.badgeFrom;
    if (!bf || !bf.field || !bf.map) return '';
    const seen = new Set();
    (meters || []).forEach(m => { const v = m && m[bf.field]; if (v != null && bf.map[v]) seen.add(bf.map[v]); });
    return [...new Set(Object.values(bf.map))].filter(t => seen.has(t)).join('·');
}

function jangaeTechLabel(meters) {
    const set = new Set((meters || []).map(m => (m && m.기술타입) || '').filter(Boolean));
    if (set.size === 0) return '';
    if (set.size > 1) return '혼합';
    return JANGAE_TECH_SHORT[[...set][0]] || [...set][0];
}

function jangaeMeterCount(meters) {
    return (meters || []).reduce((s, m) => s + (Number(m && m.계기수) || 0), 0);
}
function jangaeFailCount(meters) {
    return (meters || []).reduce((s, m) => s + (Number(m && m.장애수) || 0), 0);
}
// LP무기록 마커 뱃지 — **아미고가 아닌 계기타입만** 핀 위에 띄운다(영준님 2026-09-15
//   "아미고 아닌것들은 ae 라든지 g 라든지 위에 표시해줘").
//   이 리스트는 1,036마커 중 875가 아미고뿐이라(보안계기), 아미고까지 찍으면 온통 같은 글자가 되고
//   정작 눈여겨봐야 할 AE·G 가 묻힌다. 그래서 아미고는 **뱃지 없음**으로 두어 대비시킨다.
//   실측 분포: 아미고만 875 · AE 109 · G 50 · AE와 G 섞임 2.
//   섞인 2곳은 둘 다 보여준다('혼합'으로 뭉개면 무엇이 섞였는지 현장에서 알 수 없다).
function lpTypeLabel(meters) {
    const set = new Set((meters || [])
        .map(m => (m && m.계기타입) || '')
        .filter(t => t && t !== 'Amigo'));
    return set.size ? [...set].sort().join('·') : '';
}

function gapapMarkerLabel(meters) {
    const rules = new Set((meters || []).map(m => (m && m.한전기준) || ''));
    if (rules.has('철거+재설치')) return '교';
    if (rules.has('철거')) return '철';
    return '';   // 한전기준 없는 건은 데이터셋에 없다(있으면 라벨 없이 핀만)
}

// 단일 마커 등록 — ★DOM·오버레이는 아직 만들지 않는다(2026-11-08 영준님 "마커가 너무 많아서 버벅임").
//   미조치 한 지사만 1만 개가 넘는데 전부 DOM 오버레이로 붙이면 이동·확대마다 지도가 멈췄다.
//   여기서는 자료만 담고, 화면(+여백) 안에 들어올 때 cullMarkers → attachMarker 가 만들어 붙인다.
//   ★m.overlay / m.element 는 화면에 한 번도 안 들어온 마커면 null 이다 — 만지는 곳은 먼저 확인하라.
function createMarker(lat, lng, address, meters, category, addresses, statusKeys) {
    // 표시용 지번 목록(패널 제목 등). 단일이면 [address].
    const addrList = (addresses && addresses.length) ? addresses : [address];
    // 상태를 읽고 쓰는 키. 한 주소가 마커 여러 개로 갈리면 주소와 달라진다(js/status-key.js).
    const keyList = (statusKeys && statusKeys.length) ? statusKeys : addrList;
    markers.push({ lat: +lat, lng: +lng, address, addresses: addrList, statusKeys: keyList, meters, category,
                   overlay: null, element: null, attached: false });
}

// 마커 기준 좌표 — 분산 마커는 덩어리 중심(화면 오프셋은 수십 px 라 컬링 여백 안이다)
function markerLat(m) { return m.spread ? m.spread.lat0 : m.lat; }
function markerLng(m) { return m.spread ? m.spread.lng0 : m.lng; }
function markerPosition(m) {
    return m.spread ? spreadLatLng(m.spread) : new kakao.maps.LatLng(m.lat, m.lng);
}

// ── 화면 안 마커만 붙이기(viewport culling, 2026-11-08) ─────────────────────────
//   지도 범위 + 사방 CULL_MARGIN 화면만큼 안의 마커만 지도에 붙인다. idle 마다 새로 들어온 것은 붙이고
//   나간 것은 뗀다(뗀 마커는 DOM 을 버리지 않고 두었다가 다시 붙인다 — 상태색은 그대로 유지된다).
//   ★줌 아웃 동작은 markerPolicyForLevel() 한 곳에서 정한다(2026-11-08 영준님 승인 — 숨기기+안내).
//     화면에 보이는 마커 수만큼 카카오 SDK 가 동기 레이아웃을 돌려서, 미조치를 켜고 레벨 6 이상으로 빼면
//     수십 초 멈췄다. 그래서 미조치가 켜져 있으면 레벨 6 이상에서는 아무것도 안 붙이고 안내 글만 띄운다.
const CULL_MARGIN = 0.5;
const HIDE_LEVEL_WITH_MICHOCHI = 6;   // 이 레벨 이상(더 넓게 보기)이면 마커 대신 계기 수 동그라미 — 리스트 무관(2026-11-08, 이름은 옛 그대로)
let cullStats = { attached: 0, total: 0, level: null, ms: 0, policy: 'show' };
// (michochiOn() 은 지웠다 2026-11-10 — 레벨 6 동그라미·레벨 5 맞춤·줌 전 떼기가 2026-11-08 부터 리스트 무관이라
//   부르는 곳이 없었다. 리스트별로 되돌릴 일이 생기면 레지스트리 필드로 만든다.)
function markerPolicyForLevel(level) {   // 'show' = 범위 안 전부 / 'hide' = 하나도 안 붙임(미래: 'grid')
    // 레벨 6 이상은 리스트 무관 계기 수 동그라미(영준님 2026-11-08) — 마커는 하나도 안 붙인다
    if (level >= HIDE_LEVEL_WITH_MICHOCHI) return 'hide';
    return 'show';
}
// 숨김 안내 — 지도 위 작은 글자 한 줄(아이콘 없음)
function setZoomHint(visible) {
    let el = document.getElementById('zoom-hint');
    if (!el) {
        if (!visible) return;
        el = document.createElement('div');
        el.id = 'zoom-hint';
        el.textContent = '확대하면 마커가 보입니다';
        el.style.cssText = 'position:fixed;left:50%;bottom:88px;transform:translateX(-50%);z-index:20;'
            + 'background:rgba(0,0,0,0.65);color:#fff;font-size:13px;padding:6px 12px;border-radius:14px;'
            + 'pointer-events:none;white-space:nowrap;';
        document.body.appendChild(el);
    }
    el.style.display = visible ? '' : 'none';
}
function cullMarkers() {
    if (!map || typeof map.getBounds !== 'function') return;
    const t0 = performance.now();
    const b = map.getBounds();
    const sw = b.getSouthWest(), ne = b.getNorthEast();
    const dLat = (ne.getLat() - sw.getLat()) * CULL_MARGIN, dLng = (ne.getLng() - sw.getLng()) * CULL_MARGIN;
    const s = sw.getLat() - dLat, n = ne.getLat() + dLat, w = sw.getLng() - dLng, e = ne.getLng() + dLng;
    const level = map.getLevel();
    const policy = markerPolicyForLevel(level);
    const show = policy === 'show';
    // 넓게 보면 안내 글 대신 계기 수 동그라미(동그라미가 스스로 설명한다)
    if (show) clearClusterBubbles(); else renderClusterBubbles();
    let attached = 0;
    for (let i = 0; i < markers.length; i++) {
        const m = markers[i];
        const la = markerLat(m), ln = markerLng(m);
        const inView = show && la >= s && la <= n && ln >= w && ln <= e;
        if (inView) {
            if (!m.attached) attachMarker(m, level);
            attached++;
        } else if (m.attached) {
            m.overlay.setMap(null);
            m.attached = false;
        }
    }
    cullStats = { attached, total: markers.length, level, ms: Math.round(performance.now() - t0), policy };
}
// ── 넓게 보기 = 계기 수 동그라미 (2026-11-08, 영준님 확정) ─────────────────────────────
//   레벨 6 이상이면 리스트와 상관없이 마커 대신 동그라미. 칸은 **지도 좌표에 고정된 격자**다 —
//   레벨 6 칸 = 위도 0.00865° x 경도 0.01088°(390px 폰 화면 약 120px), 레벨이 하나 오르면 2배, 원점 위경도 0,0.
//   칸 집계는 **전체 마커**로 한다(화면 경계에 잘린 칸이 없게) — 지도를 밀어도 칸·숫자·위치가 그대로다.
//   동그라미 위치 = 칸 안 계기들의 평균 좌표(계기 수 가중), 글자 = '미완료/전체' 계기 수.
//   미완료 = 계기 자기 상태키가 완료·불가가 아니고, 개별불가(failedMeters — 마커 안 어느 키에든)도 아닌 것.
//   보류·미완은 미완료. 체크(checkedMeters)는 상태가 아니라 안 센다. 상태가 바뀌면 다시 센다(repaintMarker).
//   누르면 그 자리 중심으로 레벨 4. 오버레이 수십 개라 카카오 앵커 비용은 문제 안 된다(마커 수천 개와 다르다).
// ★2026-11-22 영준님 "지금으로 빌드해"(시안 proto/circle-units-20261122): 묶음 = **행정동**(js/hd-units.js),
//   모양 = 부채꼴 — 칠한 부분 = 남은 양, 글자 = '남음/전체'(위 '미완료/전체' 와 같은 숫자), 누르면 정보창
//   (행정동·계기·완료·불가·남음 + [확대] = 레벨 4). 위 격자는 경계 파일을 받기 전(또는 받기 실패) 대신 그리는 것으로 남는다.
//   지사·구를 바꿀 때·새 로그인 첫 진입 때 = 구 중심 · 레벨 6 고정(fitToFilteredMarkers) — 원이 바로 보인다.
//   평소 열 때는 마지막 위치·줌 그대로(2026-11-24).
const CLUSTER_TAP_LEVEL = 4;
const CLUSTER_BASE = { level: 6, lat: 0.00865, lng: 0.01088 };
const CLUSTER_MARGIN = 0.5;          // 화면 사방 반 화면 — 밀 때 바로 이어 보이게
let clusterBubbles = [];
let _cellCache = { markers: null, level: null, unit: null, cells: null };
let _clusterRedrawPending = false;
let clusterStats = { bubbles: 0, ms: 0 };
function cellDegFor(level) {
    const k = Math.pow(2, level - CLUSTER_BASE.level);
    return { lat: CLUSTER_BASE.lat * k, lng: CLUSTER_BASE.lng * k };
}
function markerMeterCounts(m) {
    if (m._mc) return m._mc;
    const keys = m.statusKeys || m.addresses || [m.address];
    const rows = (m.meters || []).filter(x => !x._addedSite);
    // 완료(c)·불가(f)도 따로 센다 — 원을 누르면 나오는 정보창용(2026-11-22). 불가 = 상태 불가 + 개별불가 계기.
    let pend = 0, c = 0, f = 0;
    for (const r of rows) {
        let k = null;
        try { k = statusKeyOf(r, statusKeyIndex); } catch (e) {}
        if (!k || !keys.includes(k)) k = keys[0];
        const st = (workStatus[k] && workStatus[k].state) || 'pending';
        if (st === 'complete') { c++; continue; }
        if (st === 'fail') { f++; continue; }
        const no = String(r.계기번호 || '');
        if (no && keys.some(kk => workStatus[kk] && workStatus[kk].failedMeters && workStatus[kk].failedMeters[no] !== undefined)) { f++; continue; }
        pend++;
    }
    // 지도에서 추가한 계기(added_meters)는 대표 키 상태로 센다
    const added = aggregateAddedCount(keys);
    const st0 = (workStatus[keys[0]] && workStatus[keys[0]].state) || 'pending';
    if (st0 === 'complete') c += added; else if (st0 === 'fail') f += added; else pend += added;
    m._mc = { total: rows.length + added, pend, c, f };
    return m._mc;
}
function invalidateClusterCount(m) {
    m._mc = null;
    _cellCache.markers = null;
    if (clusterBubbles.length && !_clusterRedrawPending) {
        _clusterRedrawPending = true;
        requestAnimationFrame(() => { _clusterRedrawPending = false; if (map && markerPolicyForLevel(map.getLevel()) === 'hide') renderClusterBubbles(); });
    }
}
function clusterCells(level) {
    // 2026-11-22 영준님 확정: 묶음 단위 = 행정동(js/hd-units.js). 경계 파일을 못 받으면 아래 지도 좌표 격자로 그린다.
    // 경계를 받는 중이면 아무것도 안 그린다(받으면 다시 그림) — 실패하면 hdLoading() 이 false 라 격자로 간다
    if (!hdReady() && hdLoading()) return [];
    const unit = hdReady() ? 'hd' : 'grid';
    if (_cellCache.markers === markers && _cellCache.level === level && _cellCache.unit === unit && _cellCache.cells) return _cellCache.cells;
    const cells = new Map();
    const cd = cellDegFor(level);
    for (const m of markers) {
        const la = markerLat(m), ln = markerLng(m);
        const mc = markerMeterCounts(m);
        if (!mc.total) continue;
        let k, name = '';
        if (unit === 'hd') {
            if (m._hd === undefined) m._hd = hdOf(la, ln);
            k = m._hd.key; name = m._hd.name;
        } else {
            k = Math.floor(la / cd.lat) + ':' + Math.floor(ln / cd.lng);
        }
        let c = cells.get(k);
        if (!c) { c = { name, n: 0, p: 0, c: 0, f: 0, w: 0, la: 0, ln: 0 }; cells.set(k, c); }
        const w = mc.total;
        c.n += mc.total; c.p += mc.pend; c.c += mc.c; c.f += mc.f; c.w += w; c.la += la * w; c.ln += ln * w;
    }
    const list = [...cells.values()].filter(c => c.n > 0)
        .map(c => ({ name: c.name, n: c.n, p: c.p, c: c.c, f: c.f, hd: unit === 'hd', lat: c.la / c.w, lng: c.ln / c.w }));
    _cellCache = { markers, level, unit, cells: list };
    return list;
}
function clearClusterBubbles() {
    clusterBubbles.forEach(o => o.setMap(null));
    clusterBubbles = [];
}
let _clusterMeasure = null;
function clusterLabelWidth(text) {
    if (!_clusterMeasure) _clusterMeasure = document.createElement('canvas').getContext('2d');
    _clusterMeasure.font = `700 11px ${getComputedStyle(document.body).fontFamily || 'sans-serif'}`;
    return _clusterMeasure.measureText(text).width;
}
function renderClusterBubbles() {
    if (!map) return;
    const t0 = performance.now();
    clearClusterBubbles();
    // 행정동 경계는 원이 처음 필요할 때 한 번 받는다 — 받으면 다시 그린다(그동안은 격자)
    if (!hdReady()) hdEnsure(() => { _cellCache.cells = null; if (map && markerPolicyForLevel(map.getLevel()) === 'hide') renderClusterBubbles(); });
    const level = map.getLevel();
    const cells = clusterCells(level);
    const b = map.getBounds(), sw = b.getSouthWest(), ne = b.getNorthEast();
    const dLat = (ne.getLat() - sw.getLat()) * CLUSTER_MARGIN, dLng = (ne.getLng() - sw.getLng()) * CLUSTER_MARGIN;
    const s = sw.getLat() - dLat, n = ne.getLat() + dLat, w = sw.getLng() - dLng, e = ne.getLng() + dLng;
    for (const c of cells) {
        if (c.lat < s || c.lat > n || c.lng < w || c.lng > e) continue;
        // 부채꼴 = 남은 양, 글자 '남음/전체'(js/hd-units.js hdBubbleSvg)
        const sv = hdBubbleSvg(c.p, c.n, clusterLabelWidth);
        const el = document.createElement('div');
        el.className = 'cluster-bubble';
        el.innerHTML = sv.html;
        el.style.cssText = `width:${sv.d}px;height:${sv.d}px;margin-left:${-sv.d / 2}px;margin-top:${-sv.d / 2}px;cursor:pointer;`
            + 'filter:drop-shadow(0 1px 2px rgba(0,0,0,.25));';
        const pos = new kakao.maps.LatLng(c.lat, c.lng);
        // 누르면 정보창(이름·계기·완료·불가·남음) — [확대] 가 지금처럼 그 자리 레벨 4
        el.addEventListener('click', ev => {
            ev.stopPropagation();
            hdInfoShow({ name: c.hd ? c.name : '이 구역', n: c.n, c: c.c, f: c.f, hd: c.hd },
                () => { map.setCenter(pos); map.setLevel(CLUSTER_TAP_LEVEL); });
        });
        // 크기를 알고 있으니 앵커는 0,0 + margin 으로 가운데 맞춤(카카오 크기 읽기를 해도 0 이라 무해)
        const o = new kakao.maps.CustomOverlay({ position: pos, content: el, xAnchor: 0, yAnchor: 0, zIndex: 200, clickable: true });
        o.setMap(map);
        clusterBubbles.push(o);
    }
    clusterStats = { bubbles: clusterBubbles.length, ms: Math.round(performance.now() - t0), unit: _cellCache.unit, cells: cells.length };
}

function detachAllMarkers() {
    for (let i = 0; i < markers.length; i++) {
        const m = markers[i];
        if (m.attached) { m.overlay.setMap(null); m.attached = false; }
    }
}
function attachMarker(m, level) {
    if (!m.overlay) buildMarkerOverlay(m);
    else if (m.spread && m._spreadLevel !== level) {
        m.overlay.setPosition(spreadLatLng(m.spread));
        m._spreadLevel = level;
    }
    m.overlay.setMap(map);
    m.attached = true;
}

// 마커 DOM·오버레이를 만든다(처음 화면에 들어올 때 한 번). 모양·색·뱃지·우선순위는 예전 createMarker 그대로.
function buildMarkerOverlay(m) {
    const { address, meters, category } = m;
    const addrList = m.addresses;
    const keyList = m.statusKeys;
    const state = aggregateState(keyList);
    const addedCount = aggregateAddedCount(keyList);
    // 지도에서 추가한 개소의 자리 행(_addedSite)은 계기가 아니다 — 계기 수는 added_meters 로 센다
    const meterCount = meters.filter(m => !m._addedSite).length + addedCount;
    const isSkt = category === 'skt';
    const isTou = category === 'tou';
    const isGapap = category === '고압';
    const isHapdong = category === '합동';
    const isJangae = category === '장애';
    const isLpNoApp = category === 'LP무기록';
    const isBulga = category === '미청구불가';
    const isSeonjochi = category === '선조치';
    const isAddedList = category === '추가';
    const isMichunggu = category === '미청구';

    const isApproximate = meters.some(m => m.좌표정확도 === 'approximate');
    let color = isApproximate ? 'yellow' : 'green';
    if (isAddedList) color = 'added';   // 추가 리스트 — 청록(2026-10-31)
    if (isSkt) color = 'skt';
    if (isTou) color = 'tou';
    if (isLpNoApp) color = 'lpnoapp';   // 확인용 리스트 — 진보라(영준님 2026-09-15)
    // 25년 미청구불가 — SKT 와 같은 라벤더. 가운데 흰 원은 유지한다(영준님 2026-09-20).
    //   ★색만 빌려 쓰는 것이고 미완 리스트라 흰 원 규칙은 green 을 따른다.
    //   ★approximate(주소 부정확)는 노란색이 이긴다 — 리스트 색보다 '주소를 못 믿는다' 가
    //     먼저 보여야 한다(영준님 2026-09-20). 안 그러면 불가 56건이 라벤더에 묻힌다.
    //   선조치 — 분홍(2026-10-30) · 25미청구 — 분홍(2026-11-07, 미조치 초록과 갈라 보이게) ·
    //   미조치(lte) — 진초록(2026-11-10 영준님 "초록인데 조금 색다르게해").
    //   ★색은 레지스트리 markerColor 에서 온다(2026-11-10) — 새 리스트는 레지스트리 한 줄 + css 한 줄.
    //     근사 좌표면 노랑이 이기는 것은 전부 같다.
    { const _ds = DATASET_BY_CATEGORY[category];
      if (_ds && _ds.markerColor && !isApproximate) color = _ds.markerColor; }
    // TOU/SKT/실효 모두 workStatus(완료/불가/보류)에 따라 마커 변형
    if (state === 'complete') color = 'gray';
    else if (state === 'hold') color = 'blue';
    else if (state === 'fail') color = 'red';
    // 좌표 부정확(approximate)이고 아직 미완이면 '?' — 고압도 예외 없이 이 규칙이 먼저다
    //   (영준님 2026-08-18: "? 는 교/철 무시. ? 우선." 교/철은 디테일에서 확인한다).
    const isUnknownSpot = isApproximate && state === 'pending';
    // SKT는 'SK', TOU는 'TOU', 고압은 한전기준 글자, 일반은 개수
    //   ★합동은 개수를 유지한다 — 한 건물에 계기가 여러 개면 모뎀도 그만큼이라 개수가
    //     현장에서 곧 작업량이다. 데이터셋 구분은 위에 붙는 '합' 뱃지로 한다(재방문 '재' 전례).
    let markerLabel;
    if (isSkt) markerLabel = 'SK';
    else if (isTou) markerLabel = 'TOU';
    else if (isGapap) markerLabel = isUnknownSpot ? '?' : gapapMarkerLabel(meters);
    else if (isJangae) markerLabel = isUnknownSpot ? '?' : jangaeMeterCount(meters);
    else markerLabel = isUnknownSpot ? '?' : meterCount;
    // rework(재)면 숫자 위에 '재' 뱃지. 재방문 데이터셋은 rework=true라 개수+'재'로 표시.
    const touHasRework = isTou && meters.some(m => m.tou_type === 'rework');
    const isRework = aggregateRework(keyList) || touHasRework;
    let tagText = markerTagText(isHapdong, isRework);
    if (isSeonjochi) tagText = isRework ? '선재' : '선';   // 리스트 뱃지 '선' — 노랑(근사)이어도 리스트가 보이게
    if (isAddedList) tagText = '추';
    // 개통 뱃지는 뺐다(영준님 2026-08-31 "개통은 표시 지워") — 개통 여부는 모달에서도 안 쓴다.
    if (isJangae) tagText = jangaeTechLabel(meters);   // 뱃지 = 모뎀 방식(PLC/KDCU/LTE/SMGW)
    if (isLpNoApp) tagText = lpTypeLabel(meters);      // 뱃지 = 아미고 아닌 계기타입(AE/G)
    const regBadge = registryBadgeText(category, meters);   // 레지스트리 badgeFrom(미조치 PLC / IoT)
    if (regBadge) tagText = regBadge;

    const markerContent = `
        <div class="custom-marker ${color}${isGapap ? ' gapap' : ''}${isJangae ? ' jangae' : ''}${isLpNoApp ? ' lpnoapp' : ''}">
            <svg viewBox="0 0 20 26" xmlns="http://www.w3.org/2000/svg">
                <path class="pin-body" d="M10 0C4.48 0 0 4.48 0 10c0 6.72 10 16 10 16s10-9.28 10-16C20 4.48 15.52 0 10 0z"/>
                <circle class="pin-circle" cx="10" cy="10" r="5.5" fill="white"/>
            </svg>
            <div class="marker-number">${markerLabel}</div>
            ${tagText ? `<div class="marker-fraction${isHapdong ? ' tag-hapdong' : ''}${isSeonjochi ? ' tag-seonjochi' : ''}${isAddedList ? ' tag-added' : ''}${regBadge ? ' tag-reg' : ''}">${tagText}</div>` : ''}
        </div>
    `;

    // DOM 엘리먼트로 직접 생성 (문자열 대신 — DOM 재구성 시 이벤트 유실 방지)
    const markerEl = document.createElement('div');
    markerEl.innerHTML = markerContent;

    // 클릭 이벤트를 직접 생성한 DOM에 붙임 — 합친 마커는 구성 지번 전체 전달
    markerEl.addEventListener('click', () => {
        showDetail(address, meters, addrList, keyList);
    });

    const customOverlay = new kakao.maps.CustomOverlay({
        position: markerPosition(m),
        content: markerEl,  // DOM 엘리먼트로 전달
        yAnchor: 1,
        // 우선순위가 높을수록 위에 그려진다. 안 주면 나중에 만든 마커가 이기므로
        //   레지스트리 등록 순서(불가가 마지막)가 그대로 화면 우선순위가 돼 버린다.
        zIndex: 100 - markerPriority(category)
    });

    m.overlay = customOverlay;
    m.element = markerEl;
    m._spreadLevel = map.getLevel();
    // 예전 흐름(만들고 → Firebase 수신 뒤 repaintMarker)과 똑같은 모양이 되게 한 번 칠한다
    repaintMarker(m);
}

// 마커 색상 갱신 (상태 변경 시 호출) — address는 변경된 단일 지번이지만,
//   합친 마커는 여러 지번 대표하므로 addresses에 포함하는 마커를 찾아 집계로 다시 칠한다.
//   ※ workStatus 키가 '주소' 단독이라 같은 지번이 category가 다른 마커(실효/재방문/tou/skt)에
//     동시에 존재할 수 있다. find로 첫 마커만 칠하면 나머지는 새로고침 전까지 옛 색으로 남아
//     화면과 데이터가 어긋난다. 해당 지번을 가진 마커를 전부 갱신한다.
function updateMarkerColor(statusKey) {
    markers.filter(m => (m.statusKeys || m.addresses || [m.address]).includes(statusKey))
           .forEach(marker => repaintMarker(marker));
}

// 마커 하나를 현재 workStatus 기준으로 다시 칠한다.
function repaintMarker(marker) {
    // 동그라미 계기 수(미완료)는 DOM 이 없는 마커도 다시 센다 — 상태가 바뀌었으니
    invalidateClusterCount(marker);
    // 아직 화면에 안 들어와 DOM 이 없는 마커 — 붙일 때 그 시점 상태로 칠한다(buildMarkerOverlay)
    if (!marker.element) return;
    const addrList = marker.statusKeys || marker.addresses || [marker.address];
    const state = aggregateState(addrList);
    const isApproximate = marker.meters.some(m => m.좌표정확도 === 'approximate');
    const isSkt = marker.category === 'skt';
    const isTou = marker.category === 'tou';
    const isGapap = marker.category === '고압';
    const isHapdong = marker.category === '합동';
    const isJangae = marker.category === '장애';
    const isLpNoApp = marker.category === 'LP무기록';
    const isBulga = marker.category === '미청구불가';
    const isSeonjochi = marker.category === '선조치';
    const isAddedList = marker.category === '추가';
    const isMichunggu = marker.category === '미청구';

    let color = isApproximate ? 'yellow' : 'green';
    if (isAddedList) color = 'added';
    if (isSkt) color = 'skt';
    if (isTou) color = 'tou';
    if (isLpNoApp) color = 'lpnoapp';   // 확인용 리스트 — 진보라(영준님 2026-09-15)
    // 25년 미청구불가 — SKT 와 같은 라벤더. 가운데 흰 원은 유지한다(영준님 2026-09-20).
    //   ★색만 빌려 쓰는 것이고 미완 리스트라 흰 원 규칙은 green 을 따른다.
    //   ★approximate(주소 부정확)는 노란색이 이긴다 — 리스트 색보다 '주소를 못 믿는다' 가
    //     먼저 보여야 한다(영준님 2026-09-20). 안 그러면 불가 56건이 라벤더에 묻힌다.
    //   선조치 — 분홍(2026-10-30) · 25미청구 — 분홍(2026-11-07, 미조치 초록과 갈라 보이게) ·
    //   미조치(lte) — 진초록(2026-11-10 영준님 "초록인데 조금 색다르게해").
    //   ★색은 레지스트리 markerColor 에서 온다(2026-11-10) — 새 리스트는 레지스트리 한 줄 + css 한 줄.
    //     근사 좌표면 노랑이 이기는 것은 전부 같다.
    { const _ds = DATASET_BY_CATEGORY[marker.category];
      if (_ds && _ds.markerColor && !isApproximate) color = _ds.markerColor; }
    // TOU/SKT/실효 모두 workStatus(완료/불가/보류)에 따라 마커 변형
    if (state === 'complete') color = 'gray';
    else if (state === 'hold') color = 'blue';
    else if (state === 'fail') color = 'red';

    const el = marker.element.querySelector('.custom-marker');
    // ★색 클래스만 갈아끼우면 gapap(글자라벨용) 클래스가 날아간다 — 함께 붙인다.
    if (el) el.className = `custom-marker ${color}${isGapap ? ' gapap' : ''}${isJangae ? ' jangae' : ''}`;

    const addedCount = aggregateAddedCount(addrList);
    const totalCount = marker.meters.filter(m => !m._addedSite).length + addedCount;
    const labelEl = marker.element.querySelector('.marker-number');
    const isUnknownSpot = isApproximate && state === 'pending';   // 고압 포함 — '?' 가 교/철보다 먼저
    if (labelEl) {
        if (isSkt) labelEl.textContent = 'SK';
        else if (isTou) labelEl.textContent = 'TOU';
        else if (isGapap) labelEl.textContent = isUnknownSpot ? '?' : gapapMarkerLabel(marker.meters);
        else if (isJangae) labelEl.textContent = isUnknownSpot ? '?' : jangaeMeterCount(marker.meters);
        else labelEl.textContent = isUnknownSpot ? '?' : totalCount;
    }

    // 보조 뱃지 동기화 (TOU는 항목 단위 rework 체크). 재방문은 rework=true라 숫자+'재'.
    //   ★합동은 '합' 뱃지를 항상 달고 있어야 한다 — 상태가 바뀔 때마다 이 함수가 돌므로
    //     여기서 문구·클래스를 매번 다시 맞춘다(createMarker 와 같은 규칙, markerTagText).
    const touHasRework = isTou && marker.meters.some(m => m.tou_type === 'rework');
    const isRework = aggregateRework(addrList) || touHasRework;
    const regBadge = registryBadgeText(marker.category, marker.meters);   // createMarker 와 같은 규칙
    const tagText = regBadge ? regBadge
                  : isJangae ? jangaeTechLabel(marker.meters)
                  : isLpNoApp ? lpTypeLabel(marker.meters)
                  : isSeonjochi ? (isRework ? '선재' : '선')   // createMarker 와 같은 규칙
                  : isAddedList ? '추'
                              : markerTagText(isHapdong, isRework);
    let fracEl = marker.element.querySelector('.marker-fraction');
    if (tagText) {
        if (!fracEl) {
            fracEl = document.createElement('div');
            el.appendChild(fracEl);
        }
        fracEl.className = `marker-fraction${isHapdong ? ' tag-hapdong' : ''}${isSeonjochi ? ' tag-seonjochi' : ''}${isAddedList ? ' tag-added' : ''}${regBadge ? ' tag-reg' : ''}`;
        fracEl.textContent = tagText;
    } else if (fracEl) {
        fracEl.remove();
    }
}

// 상태키 여러 개를 한 번에 다시 칠한다 — 초기 수신 중 묶음 반영용.
//   ★왜 필요한가: updateMarkerColor()는 호출마다 markers 전체를 훑는다(4천여 개).
//     초기 수신 1만여 건에 대해 건별로 부르면 훑기가 1만 번이라 폰이 멎는다.
//     그래서 예전엔 아예 안 그렸고(_initialLoadDone 가드), 그동안 옛 화면이 보였다.
//     묶음으로 받으면 훑기가 '배치당 1회'로 줄어 같은 일을 훨씬 싸게 한다.
//   반환: 실제로 다시 칠한 마커 수(검증·계측용).
function repaintMarkersForKeys(keySet) {
    if (!keySet || !keySet.size || !markers.length) return 0;
    let painted = 0;
    markers.forEach(m => {
        const ks = m.statusKeys || m.addresses || [m.address];
        for (let i = 0; i < ks.length; i++) {
            if (keySet.has(ks[i])) { repaintMarker(m); if (m.element) painted++; return; }   // DOM 없는 마커도 동그라미 수는 다시 센다
        }
    });
    return painted;
}

// 전체 마커 색상 일괄 갱신 (Firebase 동기화 후 호출)
function refreshAllMarkers() {
    markers.forEach(m => repaintMarker(m));
}

// 현재 위치 추적 토글
function toggleLocation() {
    const btn = document.getElementById('loc-btn');
    if (!locationActive) {
        if (!navigator.geolocation) { alert('위치 서비스를 지원하지 않는 브라우저입니다.'); return; }
        locationWatchId = navigator.geolocation.watchPosition(pos => {
            const latlng = new kakao.maps.LatLng(pos.coords.latitude, pos.coords.longitude);
            if (!locationOverlay) {
                const dot = document.createElement('div');
                dot.style.cssText = 'width:14px;height:14px;background:#3b82f6;border:2px solid white;border-radius:50%;box-shadow:0 0 0 4px rgba(59,130,246,0.25);';
                locationOverlay = new kakao.maps.CustomOverlay({ position: latlng, content: dot, zIndex: 10 });
                locationOverlay.setMap(map);
                map.setCenter(latlng);  // 최초 1회만 — 이후엔 마커만 갱신(지도 자유 이동)
            } else {
                locationOverlay.setPosition(latlng);
            }
        }, () => alert('위치를 가져올 수 없습니다.'), { enableHighAccuracy: true });
        locationActive = true;
        btn.classList.add('active');
    } else {
        if (locationWatchId !== null) navigator.geolocation.clearWatch(locationWatchId);
        if (locationOverlay) { locationOverlay.setMap(null); locationOverlay = null; }
        locationWatchId = null;
        locationActive = false;
        btn.classList.remove('active');
    }
}

// ── 검색 기능 ─────────────────────────────────────────
// ★모든 리스트 + 완료 아카이브를 찾는다(2026-11-10 영준님 "검색에 안되자나" · "완료아카이브도 검색되게").
//   예전엔 지금 받아 둔 리스트(sampleData)만 훑어서, 미조치를 꺼 두거나 다른 지사를 보고 있으면 결과가 없었다.
//   이제 data/search-index.json(scripts/gen_search_index.py — 레지스트리 전체 파일 + 아카이브)을 검색 창을
//   처음 열 때 한 번 받아 그걸 훑는다. 지도 첫 진입에는 받지 않는다.
// ★결과를 눌러도 지사·구·리스트 선택은 그대로 둔다(영준님 2026-11-10 "검색은 지사 상관없이 대상만 보이게").
//   그 대상 하나만 임시 마커로 띄워 그 자리로 가고 상세를 연다(리스트 이름 줄 포함).
//   - 지도에 올라가는 리스트의 행 = 평소 상세 그대로(상태 버튼 포함). 상태키는 그 리스트 규칙 그대로 —
//     받아 둔 행이면 지도 인덱스, 아니면 그 리스트 파일(지사별이면 그 지사 파일)을 받아 같은 함수로 만든다.
//   - 아카이브 행·지도에서 내린 리스트 행 = 읽기 전용 창(인덱스에 든 값만, 쓰기 길 없음).
//   임시 마커는 다른 결과를 고르거나, 검색 표시 줄의 x 또는 검색 창 닫기로 치운다.
const SEARCH_MIN = 4;
const SEARCH_MAX = 200;
const SEARCH_ADDR_PREFIX = '서울특별시 ';   // 인덱스는 이 앞머리를 떼고 싣는다(gen_search_index.py ADDR_PREFIX)
// 인덱스 슬롯 이름 — 레지스트리 표시명. 'a' 는 실효의 옛 완료 아카이브라 이름을 붙여 준다.
const SEARCH_NAME_OVERRIDE = { a: '실효계기' };
let _searchIdx = null;       // 해석해 둔 인덱스
let _searchIdxP = null;      // 받는 중인 약속
let _searchIdxGen = 0;       // 해제할 때마다 올린다 — 해제 뒤에 도착한 응답은 붙잡지 않는다
let _searchTarget = null;    // 지금 띄운 임시 마커 { overlay, ctx }

function _searchFull(a) {
    a = String(a || '');
    return a && !a.startsWith(SEARCH_ADDR_PREFIX) && /^\S+[구시군]\s/.test(a) ? SEARCH_ADDR_PREFIX + a : a;
}

function loadSearchIndex() {
    if (_searchIdx) return Promise.resolve(_searchIdx);
    if (_searchIdxP) return _searchIdxP;
    const t0 = performance.now();
    const gen = _searchIdxGen;
    _searchIdxP = fetch(amiDataUrl('./data/search-index.json'), { cache: 'no-cache' })
        .then(r => { if (!r.ok) throw new Error('HTTP ' + r.status); return amiResponseJson(r); })
        .then(raw => {
            const slots = raw.slots.map(([code, kind]) => {
                const reg = DATASET_REGISTRY.find(d => d.code === code) || null;
                const onMap = !!(reg && kind === 0 && DATASETS.includes(reg));
                const name = SEARCH_NAME_OVERRIDE[code] || (reg && (reg.uiLabel || reg.statsLabel || reg.category)) || code;
                return {
                    code, kind, reg, onMap, name,
                    visible: !!(reg && datasetVisibleToUser(reg)),
                    tag: kind === 1 ? `${name} · 완료 아카이브` : (onMap ? name : `${name} · 지도에서 내림`),
                };
            });
            const n = raw.rows.length / 3;
            const meters = new Array(n), site = new Int32Array(n), slot = new Uint16Array(n);
            for (let i = 0, j = 0; i < n; i++, j += 3) {
                meters[i] = raw.rows[j]; site[i] = raw.rows[j + 1]; slot[i] = raw.rows[j + 2];
            }
            const built = { slots, jisa: raw.jisa, sites: raw.sites, meters, site, slot, n, gen: raw.gen };
            if (gen !== _searchIdxGen) return built;     // 그사이 창을 닫았다 — 이번 결과만 쓰고 붙잡지 않는다
            _searchIdx = built;
            console.log('[search] 인덱스', n, '계기 ·', raw.sites.length, '개소 ·', Math.round(performance.now() - t0), 'ms');
            return _searchIdx;
        })
        .catch(e => { _searchIdxP = null; throw e; });
    return _searchIdxP;
}

function openSearch() {
    const overlay = document.getElementById('search-overlay');
    if (!overlay) return;
    overlay.classList.add('active');
    const input = document.getElementById('search-input');
    if (input) { input.value = ''; setTimeout(() => input.focus(), 50); }
    document.getElementById('search-results').innerHTML = '';
    document.getElementById('search-hint').textContent = `${SEARCH_MIN}자 이상 입력하세요`;
    // 처음 열 때 인덱스를 받기 시작한다(지도 첫 진입엔 안 받는다)
    loadSearchIndex().catch(e => console.warn('[search] 인덱스 실패:', e));
}

// 검색 창만 숨긴다(결과를 골랐을 때 — 임시 마커는 남는다)
function hideSearchPanel() {
    const overlay = document.getElementById('search-overlay');
    if (overlay) overlay.classList.remove('active');
}

// 검색 창 닫기 — 임시 마커도 치운다
function closeSearch() {
    hideSearchPanel();
    clearSearchTarget();
    releaseSearchIndex();
}

// 검색 인덱스 놓기(2026-12-15 메모리) — 해석해 둔 인덱스가 힙 약 22MB 를 차지하고 세션 내내 남았다.
//   검색 창을 닫고 임시 마커도 없을 때만 놓는다(임시 마커를 누르면 인덱스로 상세를 연다).
//   다시 열면 다시 받는다 — HTTP 캐시가 같은 파일이면 304 로 끝나 전송은 거의 없고 해석만 다시 한다.
function releaseSearchIndex() {
    const overlay = document.getElementById('search-overlay');
    if (_searchTarget || (overlay && overlay.classList.contains('active'))) return false;
    if (!_searchIdx && !_searchIdxP) return false;
    _searchIdx = null;
    _searchIdxP = null;
    _searchIdxGen++;
    return true;
}

async function runSearch() {
    let q = (document.getElementById('search-input').value || '').trim();
    const hintEl = document.getElementById('search-hint');
    const resultsEl = document.getElementById('search-results');
    if (q.length < SEARCH_MIN) {
        hintEl.textContent = `${SEARCH_MIN}자 이상 입력하세요`;
        resultsEl.innerHTML = '';
        return;
    }
    let idx = _searchIdx;
    if (!idx) {
        hintEl.textContent = '검색 자료 받는 중...';
        try { idx = await loadSearchIndex(); } catch (e) { idx = null; }
    }
    // 인덱스 앞머리('서울특별시 ')를 떼고 찾는다 — 붙여 친 검색어도 맞게
    const qa = q.startsWith(SEARCH_ADDR_PREFIX) ? q.slice(SEARCH_ADDR_PREFIX.length) : q;

    const results = [];
    const addrSeen = new Set();
    if (idx) {
        // 주소 매치는 개소 단위로 먼저 판정(9만 개소) — 계기행(23만)마다 문자열을 다시 보지 않는다
        const siteHit = new Uint8Array(idx.sites.length);
        idx.sites.forEach((s, i) => {
            if (!qa) return;
            if (String(s[0]).includes(qa)) siteHit[i] = 1;
            else if (String(s[1]).includes(qa)) siteHit[i] = 2;
        });
        for (let i = 0; i < idx.n; i++) {
            const sl = idx.slots[idx.slot[i]];
            if (!sl.visible) continue;
            const s = idx.sites[idx.site[i]];
            const meterNo = idx.meters[i];
            const addr = _searchFull(s[0]), road = _searchFull(s[1]);
            if (meterNo && meterNo.includes(q)) {
                results.push({ type: 'meter', primary: meterNo, secondary: addr,
                               tertiary: road && road !== addr ? road : '', row: i, slot: sl });
            } else if (siteHit[idx.site[i]]) {
                const key = idx.slot[i] + '||' + s[0];
                if (addrSeen.has(key)) continue;
                addrSeen.add(key);
                const addrMatched = siteHit[idx.site[i]] === 1;
                results.push({ type: 'address',
                               primary: addrMatched ? addr : (road || addr),
                               secondary: addrMatched ? (road && road !== addr ? road : '') : (addr && addr !== road ? addr : ''),
                               tertiary: '', row: i, slot: sl });
            }
        }
    }
    // 파일 없는 리스트(추가 — workStatus 에서 만든다)와 인덱스를 못 받은 경우는 받아 둔 행에서 찾는다
    const idxCats = new Set(idx ? idx.slots.map(s => s.reg && s.reg.category) : []);
    for (const item of sampleData) {
        if (idxCats.has(item.category)) continue;
        const meterNo = String(item.계기번호 || ''), road = String(item.도로명주소 || ''), addr = String(item.주소 || '');
        const reg = DATASETS.find(d => d.category === item.category);
        const sl = { name: (reg && reg.uiLabel) || item.category, tag: (reg && reg.uiLabel) || item.category, onMap: true, kind: 0, reg };
        if (meterNo.includes(q)) {
            results.push({ type: 'meter', primary: meterNo, secondary: addr, tertiary: road && road !== addr ? road : '', item, slot: sl });
        } else if (addr.includes(q) || road.includes(q)) {
            const key = item.category + '||' + addr;
            if (addrSeen.has(key)) continue;
            addrSeen.add(key);
            const am = addr.includes(q);
            results.push({ type: 'address', primary: am ? addr : (road || addr),
                           secondary: am ? (road && road !== addr ? road : '') : (addr && addr !== road ? addr : ''), tertiary: '', item, slot: sl });
        }
    }
    // 지도 리스트 행이 먼저, 아카이브·내린 리스트는 뒤
    results.sort((a, b) => (a.slot.onMap ? 0 : 1) - (b.slot.onMap ? 0 : 1));

    hintEl.textContent = `${results.length}건 검색됨` + (idx ? '' : ' (받아 둔 리스트만 — 검색 자료를 못 받음)');
    if (results.length === 0) {
        resultsEl.innerHTML = '<div class="search-empty">결과 없음</div>';
        return;
    }

    const shown = results.slice(0, SEARCH_MAX);
    const rows = shown.map((r, i) => {
        const jisa = r.item ? jisaOf(r.item) : idx.jisa[idx.sites[idx.site[r.row]][4]];
        const catClass = r.slot.onMap ? 'cat-real' : 'cat-arch';
        const sec = r.secondary ? `<div class="sr-secondary">${escapeSearchHtml(r.secondary)}</div>` : '';
        const ter = r.tertiary ? `<div class="sr-secondary">${escapeSearchHtml(r.tertiary)}</div>` : '';
        return `<div class="search-result-row" data-idx="${i}">
            <div class="sr-main">
                <div class="sr-primary">${escapeSearchHtml(r.primary)}</div>
                ${sec}${ter}
            </div>
            <div class="sr-meta">
                <span class="sr-cond">${escapeSearchHtml(jisa)}</span>
                <span class="sr-cond ${catClass}">${escapeSearchHtml(r.slot.tag)}</span>
            </div>
        </div>`;
    }).join('');

    resultsEl.innerHTML = rows + (results.length > SEARCH_MAX ? `<div class="search-empty">+ ${results.length - SEARCH_MAX}건 더 — 검색어를 좁혀주세요</div>` : '');
    resultsEl.querySelectorAll('.search-result-row').forEach((el, i) => {
        el.addEventListener('click', () => gotoSearchResult(shown[i]));
    });
}

// 결과 하나 -> 임시 마커 + 상세. 지사·구·리스트 선택은 건드리지 않는다.
async function gotoSearchResult(r) {
    const idx = _searchIdx;
    let lat, lng, label;
    if (r.item) {
        lat = r.item.lat; lng = r.item.lng;
    } else {
        const s = idx.sites[idx.site[r.row]];
        lat = s[2] == null ? null : s[2] / 1e6;
        lng = s[3] == null ? null : s[3] / 1e6;
    }
    if (lat == null || lng == null) {
        alert('좌표가 없는 항목입니다');
        return;
    }
    label = r.type === 'meter' ? r.primary : r.primary;
    // ★옛 임시 마커를 먼저 지운다 — 창이 아직 열려 있어 검색 인덱스를 놓지 않는다(releaseSearchIndex, 2026-12-15).
    //   거꾸로 하면 창이 닫힌 뒤 마커도 없어 인덱스가 놓이고, 아래 상세 열기가 인덱스 없이 돈다.
    clearSearchTarget();
    hideSearchPanel();
    const latlng = new kakao.maps.LatLng(lat, lng);
    map.setLevel(1);
    map.setCenter(latlng);
    showSearchPulse(latlng);

    const ctx = { r, lat, lng, label };
    _searchTarget = { overlay: makeSearchTargetMarker(latlng, ctx), ctx };
    showSearchTargetChip(r.slot.tag, label);
    await openSearchTargetDetail(ctx);
}

// 임시 마커 — 리스트 마커와 겹쳐도 구분되게 검정 핀. 누르면 상세를 다시 연다.
function makeSearchTargetMarker(latlng, ctx) {
    const el = document.createElement('div');
    el.className = 'search-target-marker';
    el.innerHTML = '<svg viewBox="0 0 20 26" xmlns="http://www.w3.org/2000/svg"><path d="M10 0C4.48 0 0 4.48 0 10c0 6.72 10 16 10 16s10-9.28 10-16C20 4.48 15.52 0 10 0z"/><circle cx="10" cy="10" r="4" fill="white"/></svg>';
    el.addEventListener('click', (e) => { e.stopPropagation(); openSearchTargetDetail(ctx); });
    const ov = new kakao.maps.CustomOverlay({ position: latlng, content: el, yAnchor: 1, xAnchor: 0.5, zIndex: 998 });
    ov.setMap(map);
    return ov;
}

function showSearchTargetChip(tag, label) {
    let el = document.getElementById('search-target-chip');
    if (!el) {
        el = document.createElement('div');
        el.id = 'search-target-chip';
        el.className = 'search-target-chip';
        document.body.appendChild(el);
    }
    el.innerHTML = `<span class="stc-text">검색 ${escapeSearchHtml(label)} · ${escapeSearchHtml(tag)}</span>`
        + '<button type="button" class="stc-x" aria-label="검색 표시 지우기">×</button>';
    el.querySelector('.stc-text').onclick = () => { if (_searchTarget) openSearchTargetDetail(_searchTarget.ctx); };
    el.querySelector('.stc-x').onclick = () => clearSearchTarget();
    el.style.display = '';
}

function clearSearchTarget() {
    if (_searchTarget && _searchTarget.overlay) _searchTarget.overlay.setMap(null);
    _searchTarget = null;
    const el = document.getElementById('search-target-chip');
    if (el) el.style.display = 'none';
    if (_searchPulseTimer) { clearTimeout(_searchPulseTimer); _searchPulseTimer = null; }
    if (_searchPulseOverlay) { _searchPulseOverlay.setMap(null); _searchPulseOverlay = null; }
    releaseSearchIndex();      // 창이 이미 닫혀 있으면 인덱스도 놓는다(검색 표시 줄의 x)
}

// 같은 좌표(마커 단위) 판정 — loadMarkers 의 그룹 키와 같은 자릿수(6)
function _sameSpot(item, lat, lng) {
    return item && item.lat != null && item.lng != null
        && (+item.lat).toFixed(6) === (+lat).toFixed(6) && (+item.lng).toFixed(6) === (+lng).toFixed(6);
}

// 지도 리스트 행의 상세 — 평소 상세(showDetail) 그대로, 상태키는 그 리스트 규칙.
//   받아 둔 행이면 지도 인덱스, 아니면 그 리스트 파일을 받아(sampleData 에는 안 넣는다) 같은 함수로 키를 만든다.
//   ★네임스페이스 리스트(지도에 올라가는 리스트는 전부 그렇다)는 키가 자기 리스트 행만으로 정해진다.
//     지사별 파일 하나로 키가 같은지는 빌더 게이트(key_diff)가 본다.
async function _liveRowsForSearch(r, lat, lng) {
    const reg = r.slot.reg;
    const cat = reg.category;
    let rows = sampleData.filter(it => it.category === cat && _sameSpot(it, lat, lng));
    if (rows.length) return { rows, keyIndex: statusKeyIndex };
    const jisa = _searchIdx.jisa[_searchIdx.sites[_searchIdx.site[r.row]][4]];
    const files = datasetFiles(reg, reg.fileByJisa ? jisa : undefined);
    const all = [];
    for (const f of files) {
        try { (await loadListCached(f)).forEach(x => all.push({ ...x, category: cat })); }
        catch (e) { console.warn('[search] 파일 받기 실패', f, e); }
    }
    const keyIndex = buildStatusKeyIndex(all);
    rows = all.filter(it => _sameSpot(it, lat, lng));
    return { rows, keyIndex };
}

async function openSearchTargetDetail(ctx) {
    const r = ctx.r;
    if (r.item) {
        const it = r.item;
        const group = sampleData.filter(s => s.category === it.category && _sameSpot(s, ctx.lat, ctx.lng));
        _openLiveDetail(it, group.length ? group : [it], statusKeyIndex, r.slot.tag);
        return;
    }
    if (!r.slot.onMap) { showSearchReadOnly(r); return; }
    const { rows, keyIndex } = await _liveRowsForSearch(r, ctx.lat, ctx.lng);
    if (!rows.length) { showSearchReadOnly(r); return; }   // 파일을 못 받으면 읽기 전용으로라도 보인다
    const s = _searchIdx.sites[_searchIdx.site[r.row]];
    const no = _searchIdx.meters[r.row];
    const it = (no && rows.find(x => String(x.계기번호 || '') === no))
        || rows.find(x => String(x.주소 || '') === _searchFull(s[0])) || rows[0];
    _openLiveDetail(it, rows, keyIndex, r.slot.tag);
}

function _openLiveDetail(it, group, keyIndex, tag) {
    const addrs = [...new Set(group.map(m => m.주소).filter(Boolean))];
    const keys = [...new Set(group.map(m => statusKeyOf(m, keyIndex)).filter(Boolean))];
    // 상세에 리스트 이름 줄 + 이 상세의 계기 자기 키 판정용 인덱스(js/detail.js showDetail 이 읽고 비운다)
    _detailSearchCtx = { listLine: tag, keyIndex };
    if (typeof showDetail === 'function') showDetail(it.주소, group, addrs, keys);
}

// 읽기 전용 창의 작업 기록 찾기(2026-11-27 영준님 — 아카이브 창에 결과가 안 보인다).
//   그 리스트 상태키 규칙 그대로(js/status-key.js): 네임스페이스 리스트 = '주소|리스트'
//   (갈렸으면 '주소|도로명|리스트[|좌표]'), plainKey(실효·옛 완료 아카이브) = 맨 주소(갈렸으면 '주소|도로명[|리스트[|좌표]]').
//   ★아카이브 개소는 지도 파일에 없어 갈림 사다리를 다시 못 돌린다 — 그래서 기본형을 먼저 보고,
//     없으면 같은 주소로 시작하는 갈린 키 중 이 리스트 것(도로명이 같은 것 우선)을 쓴다.
//   ★읽기만 한다. workStatus 는 지도가 이미 받아 둔 메모리 그대로다(전송 0).
function _searchRoKeys(addr, road, reg) {
    if (!addr || typeof workStatus !== 'object' || !workStatus) return [];
    const SEP = STATUS_KEY_SEP;
    const cat = (reg && !reg.plainKey && reg.category) ? keyCategoryOf(reg.category) : null;
    const isNs = c => NAMESPACED_CATEGORIES.includes(c);
    const exact = cat ? addr + SEP + cat : addr;
    if (workStatus[exact]) return [exact];
    const pre = addr + SEP, hit = [], other = [];
    for (const k of Object.keys(workStatus)) {
        if (!k.startsWith(pre)) continue;
        const p = k.split(SEP);          // [주소, 도로명, 리스트?, 좌표?]
        if (p.length < 2) continue;
        if (cat) { if (p.length < 3 || p[2] !== cat) continue; }
        else if (isNs(p[1]) || (p.length >= 3 && isNs(p[2]))) continue;
        (road && p[1] === road ? hit : other).push(k);
    }
    return hit.length ? hit.sort() : other.sort();
}

// updatedAt(ISO 문자열 또는 unix ms) -> KST 'MM/DD HH:mm'
function _searchRoTime(v) {
    if (v == null || v === '') return '';
    const d = new Date(typeof v === 'number' ? v : (/^\d+$/.test(String(v)) ? +v : String(v)));
    if (isNaN(d.getTime())) return '';
    const p = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Seoul', month: '2-digit', day: '2-digit',
        hour: '2-digit', minute: '2-digit', hour12: false }).formatToParts(d);
    const g = t => (p.find(x => x.type === t) || {}).value || '';
    return `${g('month')}/${g('day')} ${g('hour') === '24' ? '00' : g('hour')}:${g('minute')}`;
}

const SEARCH_RO_STATE = { complete: '완료', fail: '불가', hold: '보류' };

// 읽기 전용 창 — 아카이브·지도에서 내린 리스트. 인덱스에 든 값만 보인다(쓰기 길 없음).
function showSearchReadOnly(r) {
    const idx = _searchIdx;
    const siteIx = idx.site[r.row], slotIx = idx.slot[r.row];
    const s = idx.sites[siteIx];
    const meters = [];
    for (let i = 0; i < idx.n; i++) if (idx.site[i] === siteIx && idx.slot[i] === slotIx && idx.meters[i]) meters.push(idx.meters[i]);
    const addr = _searchFull(s[0]), road = _searchFull(s[1]);
    let el = document.getElementById('search-ro-overlay');
    if (!el) {
        el = document.createElement('div');
        el.id = 'search-ro-overlay';
        el.className = 'search-overlay';
        el.addEventListener('click', e => { if (e.target === el) el.classList.remove('active'); });
        document.body.appendChild(el);
    }
    const esc = escapeSearchHtml;
    const hit = idx.meters[r.row];
    // 작업 기록 — 상태는 첫 키(기본형 또는 도로명 같은 갈린 키), 계기 체크·불가는 찾은 키 전부의 합집합
    //   (지도 상세 markerKeys 와 같은 읽기 규칙)
    const keys = _searchRoKeys(addr, road, r.slot.reg);
    const recs = keys.map(k => workStatus[k]).filter(Boolean);
    const st = recs[0] || null;
    const stLabel = (st && SEARCH_RO_STATE[st.state]) || '기록 없음';
    const stCls = st && SEARCH_RO_STATE[st.state] ? ' st-' + st.state : ' st-none';
    const who = st && SEARCH_RO_STATE[st.state] ? [st.updatedByName || '', _searchRoTime(st.updatedAt)].filter(Boolean).join(' · ') : '';
    const reason = st && (st.state === 'fail' || st.state === 'hold') ? String(st.reason || '').trim() : '';
    const failOf = m => { for (const x of recs) if (x.failedMeters && x.failedMeters[m] !== undefined) return String(x.failedMeters[m] || '').trim(); return undefined; };
    const checkedOf = m => recs.some(x => Array.isArray(x.checkedMeters) && x.checkedMeters.includes(m));
    const meterLine = m => {
        const f = failOf(m);
        const mark = f !== undefined ? `<span class="sro-mfail">불가${f ? ' — ' + esc(f) : ''}</span>`
            : (checkedOf(m) ? '<span class="sro-mdone">작업함</span>' : '');
        return `<div class="sro-meter${m === hit ? ' hit' : ''}">${esc(m)}${mark ? ' ' + mark : ''}</div>`;
    };
    el.innerHTML = `<div class="search-modal search-ro">
        <div class="search-header"><h3>${esc(road || addr)}</h3>
            <button class="close-btn" onclick="document.getElementById('search-ro-overlay').classList.remove('active')">×</button></div>
        <div class="sro-body">
            <div class="sro-list">${esc(r.slot.tag)}</div>
            <div class="sro-note">읽기 전용 — 지도에 올라가 있지 않은 기록입니다</div>
            ${road && addr && road !== addr ? `<div class="sro-row"><span class="sro-k">지번</span>${esc(addr)}</div>` : ''}
            <div class="sro-row"><span class="sro-k">지사</span>${esc(idx.jisa[s[4]])}</div>
            <div class="sro-row"><span class="sro-k">상태</span><span class="sro-st${stCls}">${esc(stLabel)}</span>${who ? ` <span class="sro-who">${esc(who)}</span>` : ''}</div>
            ${reason ? `<div class="sro-row"><span class="sro-k">${st.state === 'hold' ? '보류' : '불가'}</span>${esc(reason)}</div>` : ''}
            <div class="sro-row"><span class="sro-k">계기</span>${meters.length}개</div>
            <div class="sro-meters">${meters.map(meterLine).join('')}</div>
        </div></div>`;
    el.classList.add('active');
}

// 임시 펄스 마커 — 10초 후 자동 사라짐
let _searchPulseOverlay = null;
let _searchPulseTimer = null;
function showSearchPulse(latlng) {
    if (_searchPulseTimer) { clearTimeout(_searchPulseTimer); _searchPulseTimer = null; }
    if (_searchPulseOverlay) { _searchPulseOverlay.setMap(null); _searchPulseOverlay = null; }
    const el = document.createElement('div');
    el.className = 'search-pulse';
    _searchPulseOverlay = new kakao.maps.CustomOverlay({
        position: latlng,
        content: el,
        yAnchor: 0.5,
        xAnchor: 0.5,
        zIndex: 999,
    });
    _searchPulseOverlay.setMap(map);
    _searchPulseTimer = setTimeout(() => {
        if (_searchPulseOverlay) { _searchPulseOverlay.setMap(null); _searchPulseOverlay = null; }
        _searchPulseTimer = null;
    }, 10000);
}

function escapeSearchHtml(s) {
    return String(s == null ? '' : s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}

// 카카오맵 SDK 로드 완료 후 지도 초기화 실행
kakao.maps.load(() => {
    initMap();
});
