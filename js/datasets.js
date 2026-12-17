// 데이터셋 레지스트리 — 지도·통계·인덱스 생성기가 **모두 이 파일 하나**를 읽는다.
//
// ★새 리스트를 올릴 때 여기 한 줄만 추가하면 지도 마커·카테고리 패널·통계 리스트 선택·
//   통계 인덱스가 전부 따라온다. 예전에는 같은 정보를 네 군데(js/map.js DATASETS,
//   stats.html LIST_CATEGORY·LIST_OPTS, scripts/gen_stats_index.py, js/status-key.js)에
//   따로 적어야 했고, 한 군데를 빠뜨리면 그 리스트만 통계에서 0으로 잡혔다
//   (영준님 2026-09-03 "리스트 올리면 코드가 알아서 정상으로 읽어야지").
//
// 파이썬 쪽 거울 = scripts/datasets.py. 둘이 어긋나면 scripts/test_datasets_parity.py 가 잡는다.
//
// 필드
//   code       통계 인덱스의 리스트 코드(1글자). 인덱스 파일에 `l` 로 실린다.
//   file       지도가 읽는 데이터 파일
//   archives   통계 분모에만 더하는 파일들(지도에는 안 올라가지만 누적 실적이라 분모엔 있어야 한다)
//   category   상태키 네임스페이스 이름. js/status-key.js NAMESPACED_CATEGORIES 와 짝이다
//   label      마커에 찍을 글자. null 이면 계기 개수 숫자
//   uiLabel    지도 카테고리 패널 표시명
//   statsLabel 통계 리스트 선택 버튼 표시명(없으면 uiLabel)
//   dateField  있으면 카테고리 밑에 날짜 체크박스 트리를 자동 생성
//   metersKey  한 레코드가 계기 묶음인 데이터셋의 계기 배열 필드명.
//              지정하면 통계 인덱스가 계기 단위로 펼친다(안 펼치면 한 함체가 1계기로 잡힌다)
//   onMap      false 면 지도에 안 올린다(통계 분모 전용)
//   defaultOn  true 면 처음 보는 순간 켜진 채로(기존 선택이 있어도). js/map.js getSelectedCategories
//   noStats    true 면 통계 분모·선택지에서 뺀다(scripts/datasets.py stats_sources 와 짝)
//   source     'workStatus' 면 파일 없이 workStatus 의 site 기록으로 행을 만든다(추가 리스트, js/add-site.js)
//   menuOrder  리스트 메뉴 순서(작을수록 위, 없으면 0 = 레지스트리 순서). 마커 겹침 우선순위와는 무관
//   noLabel    true 면 헬퍼·아미큐 리스트 라벨 인덱스(data/meter-list-index.json)에서 뺀다(파일 크기 — 미조치)
//   fileByJisa file 대신 지사별 파일 템플릿. '*' 자리에 JISA_FILE_SLUG(아래) 조각. 지도는 고른 지사 파일만 받는다
//              (js/map.js loadDataset). 파일 목록은 datasetFiles(d) — 스크립트는 scripts/datasets.py dataset_files
//   allowGroup 지정하면 그 계정 그룹에만 보인다(js/auth.js AUTH_GROUPS). 통계 분모에서도 빠진다
//              ★2026-12-08 영준님 "합동시공 / 한산교체를 제외한 리스트를 당분간 비공개로 돌릴거야 당연히 나빼고" —
//                25미청구·25년불가·미조치·미조치(lte) 에 allowGroup 'owner' + statsEvenIfGroup(통계 분모·헬퍼/아미큐
//                라벨은 그대로). 숨는 곳 = 다른 계정의 지도 메뉴·마커·검색(그 리스트 완료 아카이브 행 포함).
//                되돌리기 = 그 네 리스트의 '2026-12-08 당분간 비공개' 줄을 지운다(js·py 둘 다)
//   ── 2026-11-10 리스트 처리 레지스트리화(영준님 "어느 리스트가 들어오더라도 알아서 반영") ──
//   plainKey   true 면 상태키가 맨 주소(갈리면 도로명 사다리) — 실효·완료아카이브만. 없으면 '주소|<키 카테고리>'
//              네임스페이스다(js/status-key.js NAMESPACED_CATEGORIES 를 여기서 만든다 — 새 리스트는 자동 네임스페이스)
//   ★상태키 카테고리 = 늘 자기 category 다 — 리스트끼리 상태키를 같이 쓰지 않는다(2026-11-12 영준님 "모든리스트
//              개별동작하게"). 예전 statusCategory(미조치(lte) 가 '주소|미조치' 를 같이 쓰던 것)는 없앴고,
//              레지스트리에 다시 넣으면 scripts/test_status_key_registry.py 가 실패한다
//   deferred   true 면 처음엔 안 받고 그 리스트를 켤 때 받는다(큰 리스트, js/map.js)
//   markerColor 마커 색 클래스(css/common.css .custom-marker.<값>). 근사 좌표면 노랑이 이긴다
//   badgeFrom  마커 위 글씨를 계기 칸 값에서 { field, map } — 마커 안 계기들의 field 값을 map 으로 바꿔
//              map 순서대로 '·' 로 잇는다(map 에 없는 값은 안 씀). 미조치 = DCU통신방식 PLC -> 'PLC', K-DCU -> 'IoT'
//              (영준님 2026-11-10 "Kdcu = iot"). js/map.js registryBadgeText
// 지사 -> 파일 이름 조각. scripts/jisa_split.py JISA_SLUG 와 같아야 한다(test_datasets_parity 가 본다).
//   영문인 이유: 한글 파일명은 맥 파일시스템·URL 에서 정규화(NFC/NFD)가 갈릴 수 있다.
const JISA_FILE_SLUG = {
    '강북성북지사': 'gangbuk', '광진성동지사': 'gwangjin', '노원도봉지사': 'nowon',
    '동대문중랑지사': 'dongdaemun', '마포용산지사': 'mapo', '서대문은평지사': 'seodaemun',
    '서울본부직할': 'jikhal', '미분류': 'unclassified',
};
/** 그 리스트의 지도 파일 — jisa 를 주면 그 지사 것만, 안 주면 전부. 지사별이 아닌 리스트는 file 하나. */
function datasetFiles(d, jisa) {
    if (d.file) return [d.file];
    if (!d.fileByJisa) return [];
    const js = jisa ? [jisa] : Object.keys(JISA_FILE_SLUG);
    return js.filter(j => JISA_FILE_SLUG[j]).map(j => d.fileByJisa.replace('*', JISA_FILE_SLUG[j]));
}

const DATASET_REGISTRY = [
    { code: 's', file: './data/site-data.json', category: '실효', label: null, uiLabel: '실효계기',
      statsLabel: '실효', plainKey: true,
      // ★2026-11-07 지도 메뉴에서 내렸다(onMap:false). 남은 15계기는 미조치로 옮겼고(지도 파일은 빈 배열),
      //   통계 분모·리스트 라벨은 아카이브로 그대로 남는다.
      onMap: false,
      // 완료·불가 개소 아카이브(2026-11-07) — 통계 분모·리스트 라벨 전용, 지도에는 안 올린다.
      //   'a'(완료아카이브) 글롭과 이름이 겹치지 않게 silhyo- 로 둔다.
      archivesGlob: 'data/silhyo-completed-archive-*.json' },
    // 선조치 — KDN 보강공사 추가분(주덕기 과장 2026-10-30). 이미 모뎀이 시설된 곳을 한전이 LP 실패로
    //   재시공 요청한 개소다. ★현장 앱 작성은 신규가 아니라 **교체**(상세 모달에 고정 문구).
    //   ★상태키는 '주소|선조치' 네임스페이스 — 예전에 우리가 작업한 주소가 많아서 맨 주소 키면
    //     옛 완료를 물려받아 회색으로 뜬다(js/status-key.js NAMESPACED_CATEGORIES).
    //   ★통계에 자기 리스트로 나온다(영준님 2026-11-02 "통계도 선조치 안 해 놨네"). 예전엔 noStats 였다.
    //     다른 리스트 분모와 섞지 않는다 — 리스트 선택 '선조치' 한 줄, 상태키 '주소|선조치'.
    //   ★마커는 전용색(분홍) + '선' 뱃지, 겹치면 맨 위(js/map.js MARKER_PRIORITY 첫째).
    //   생성 scripts/build_seonjochi_data.py
    //   ★defaultOn — 업데이트 후 모두에게 켜진 채로(기존 선택 저장된 작업자 포함, 영준님 2026-10-30).
    { code: 'p', file: './data/seonjochi-data.json', category: '선조치', label: '선', uiLabel: '선조치',
      // 2026-11-07 지도 메뉴에서 내렸다가(남은 계기 0) 2026-11-19 11/12 요청분 21계기로 다시 올렸다(onMap 기본).
      //   10/28 판 53계기는 다 끝나 아카이브(20261107)에 그대로 — 되살리지 않는다.
      //   ★2026-11-22 다시 지도 메뉴에서 내렸다(onMap:false, 영준님 "선조치도 아무것도 없는데 리스트 없애") —
      //     파일·workStatus·상태키 '주소|선조치' 그대로, 통계 분모·리스트 라벨·검색은 남는다(SKT 와 같다).
      statsLabel: '선조치', defaultOn: true, markerColor: 'seonjochi', archivesGlob: 'data/seonjochi-completed-archive-*.json',
      onMap: false },
    // 한산교체 — 하자 한산 계기, 이미 다른 계기로 교체됨(주덕기 과장 2026-11-18 "계기 불량 교체", 영준님 2026-11-19 "올려라").
    //   파일의 계기번호 = **철거된 한산 계기**다(새 계기번호는 안 왔다). 상세에 '철거 한산 계기' 로 적는다.
    //   상태키 '주소|한산교체'(맨 주소 아님 — 다른 리스트 옛 완료를 물려받지 않게). 마커 = 갈색(markerColor 'hansan').
    //   이번 업데이트에 모두 켜진 채로(defaultOn). kmtest 에는 안 보인다(공개 리스트 = 전용 그룹 제외).
    //   생성 scripts/build_hansan_data.py
    { code: 'e', file: './data/hansan-data.json', category: '한산교체', label: null, uiLabel: '한산교체',
      statsLabel: '한산교체', defaultOn: true, markerColor: 'hansan' },
    // 미보강(2026-12-15, 영준님) — 주덕기 과장 12/15 '1130_통합통계 미보강수량 리스트'(KDN 통합통계상 아직 보강 안 된 계기)
    //   중 우리 리스트에 있으나 미작업(묶음 3·25불가 편입)과 우리가 받은 적 없는 영업 교체(묶음 4). 합동·한산교체에 지금 있는
    //   계기는 그쪽에 그대로 둔다. ★공개(전 작업 계정, kmtest 제외) — 미조치·25리스트는 관리자 전용 그대로.
    //   다른 리스트에서 온 계기는 원래 행의 칸을 전부 물려받고 '원래리스트'·'이전상태키'(옛 기록 읽기 전용, js/detail.js)를 더한다.
    //   상태키 '주소|미보강'(새로 시작 — 옛 workStatus 는 지우지도 옮기지도 않는다). 마커 = 기본 초록(예전 미조치 색).
    //   생성 scripts/build_mibogang_data.py · 전 리스트에서 떼기 scripts/mibogang_moved.py(미조치·25 빌더 영구 축).
    { code: 'b', fileByJisa: './data/mibogang/*.json', category: '미보강', label: null, uiLabel: '미보강',
      statsLabel: '미보강', defaultOn: true },
    // 미보강(완료)·미보강(불가)(2026-12-15 영준님 "1, 2번은 관리자 리스트를 올리라고") — 같은 엑셀의 묶음 1(우리가 끝냈는데
    //   KDN 통합통계에 안 올라옴)·묶음 2(25·26년 불가 기록). 관리자 전용, 통계는 관리자 통계에만, 헬퍼/아미큐 라벨엔 안 넣음.
    //   전 리스트에서 떼지 않는다(겹쳐 보여 주는 리스트). 상태키 '주소|미보강완료' / '주소|미보강불가'.
    { code: 'd', file: './data/mibogang-done.json', category: '미보강완료', label: null, uiLabel: '미보강(완료)',
      statsLabel: '미보강(완료)', deferred: true, markerColor: 'mbdone', noLabel: true,
      allowGroup: 'owner', statsEvenIfGroup: true },
    { code: 'f', file: './data/mibogang-bulga.json', category: '미보강불가', label: null, uiLabel: '미보강(불가)',
      statsLabel: '미보강(불가)', deferred: true, markerColor: 'mbbulga', noLabel: true,
      allowGroup: 'owner', statsEvenIfGroup: true },
    // 재방문은 2026-09-09 리스트업에서 폐기했다. 주소 단위 workStatus 로 '재' 를 붙이던 목록이라
    //   한 계기 완료가 그 주소 전체에 '재' 를 씌웠다(창천동 5-49 20계기 전건 오탐). 계기 단위로 다시
    //   세니 127건 중 재방문으로 남을 것이 하나도 없었다 — 82건은 애초에 미착수(실효), 43건은 이미 처리됨.
    //   진짜 재방문은 '시공했는데 30일 넘게 LP 없음' 이고, 그건 보강현황으로 매번 다시 계산한다.
    // { code: 'r', file: './data/rework-data.json', category: '재방문', label: '재', uiLabel: '재방문' },
    // 고압철거 — 2026-09-09 지도에서 내렸다(영준님 지시). Firebase `|고압` 215키가
    //   완료 177 · 불가 33 · 보류 1 · 기록없음 0 으로 **남은 할 일이 0건**이다.
    //   ★같은 날 "미착수 4건이 남았다"며 잠깐 되살렸다가 되돌렸다. 그 4건은 미착수가 아니라
    //     **키 이스케이프 때문에 대조에서만 안 맞은 것**이었다 — 주소에 `.` 나 `/` 가 들어 있으면
    //     앱은 encodeKey 로 바꿔 저장하는데(`.`->`_dot_`, `/`->`_sl_`) 맨 주소로 대조하면
    //     그 개소만 통째로 어긋나 '기록 없음 = 미착수' 로 잡힌다.
    //     (공덕역 지하철·한강철교 LTE RRU·염리동 WIBRO·소망교회 무인중계기 — 실제로는 완료 3·불가 1)
    //     집계할 때는 반드시 scripts/status_key.py 의 encode_key 를 통과시켜라.
    //   ★파일과 Firebase `|고압` workStatus 는 남긴다(누적 실적·재사용).
    //     주석 처리가 아니라 onMap:false 인 이유는 장애 항목 주석과 같다.
    { code: 'g', file: './data/gapap-data.json', category: '고압', label: '고', uiLabel: '고압철거',
      onMap: false },
    // 합동시공 — 다른 지역 계기팀이 계기만 갈고 간 개소(모뎀 미시공). 매일 그날치가 쌓인다.
    //   ★2026-11-17 날짜 트리 없앰(영준님 "합동 날짜 리스트는 없애고 합동리스트만 남길것임") —
    //     dateField 를 빼서 populateCategoryFilter 가 날짜 체크박스를 만들지 않는다. 옛 저장값
    //     (ami_selected_dates_합동)이 남아 있어도 dateField 가 없으면 loadMarkers 가 날짜로 거르지 않는다.
    //   ★같은 날부터 지도에서 빼지 않고 쌓는다(build_hapdong_data.py STACK_MODE). 11/11 이전에
    //     백업으로 간 것은 백업에 그대로 있고, 통계는 누적 실적이라 그 백업까지 분모에 넣는다.
    //   ★2026-11-22 완료 개소를 완료 아카이브로(영준님 "합동 완료된 리스트는 완료 아카이브에 넣어 놓자") —
    //     scripts/archive_done_sites.py --only h, 완료(complete)만(불가·보류는 지도에 남김).
    //     빌더는 그 아카이브 키(CONS_TGT_SEQNO)를 지도에 다시 안 올린다. 통계 분모·라벨·검색은 아카이브로 그대로.
    //   ★2026-12-16 마커 색 = 미조치(lte) 진초록 #166534(영준님 "합동시공 색을 미조치 엘티이 색으로 변경") — markerColor 'lte' 를 같이 씀.
    { code: 'h', file: './data/hapdong-data.json', category: '합동', label: '합', uiLabel: '합동시공', markerColor: 'lte',
      archives: ['./data/hapdong-data-archive.json'], archivesGlob: 'data/hapdong-completed-archive-*.json' },
    // SKT 중계기 — SKT 중계기가 붙은 개소에 AMI 모뎀을 설치해 달라는 요청(주덕기 반장 2026-08-21).
    //   ★올라간 것은 **미작업 41건뿐**이다. 완료 187·작업불요 53 을 함께 올리면 할 일이 묻힌다
    //   (영준님 지시). 원본 281건은 data/skt-full-20260814.json 에 따로 보관한다.
    //   ★2026-11-19 지도 메뉴에서 내렸다(onMap:false, 영준님 "Skt 내리자") — 파일·workStatus 는 그대로,
    //     통계 분모·리스트 라벨은 남는다.
    { code: 'k', file: './data/skt-data.json', category: 'skt', label: 'SK', uiLabel: 'SKT', onMap: false },
    // 장애 — 주덕기 과장 '모뎀작업리스트' 첫 시트(장애 대상). 다른 데이터셋과 단위가 다르다:
    //   한 레코드 = 모뎀 MAC 그룹 하나(계기가 아니라). `계기목록`에 그 그룹 계기가 전부 들어 있고,
    //   장애 시트에 있던 계기만 `장애:true` 다. 나머지는 시트2(모뎀작업리스트)에서 끌어온 정상 계기다.
    //   ★한 주소에 MAC 이 둘 이상인 곳이 20개 있다 — 모달에서 MAC 별로 트리를 따로 그린다.
    //   ★2026-09-09 저녁 지도에서 내렸다(영준님 지시). 한전 9/8 보강현황과 대조하니 2,804계기가
    //     LP 수신 해결 1,894 · 시공했고 LP 대기 324 · 보강현황에 없음 586 으로 **미착수 0** 이었다.
    //   ★재방문과 달리 파일은 지우지 않는다 — 재방문은 판정 자체가 틀린 목록이라 버렸고,
    //     장애는 판정이 맞았고 다 끝난 것이라 보관한다(통계 분모·재사용).
    //     Firebase 의 `|장애` workStatus 253개도 작업 이력이라 남긴다.
    //   ★주석 처리가 아니라 `onMap: false` 다 — 주석 처리하면 stats_sources() 가 이 파일을 못 읽어
    //     통계 분모에서도 함께 빠진다(지시는 '지도에서만 내린다' 였다).
    //     지도에 되살리려면 onMap 을 지우고 map.js 의 ALL 에 '장애' 를 다시 넣으면 된다.
    //   ※같은 날 고압철거도 함께 내렸다가 되살렸다 — 고압은 미착수 4건이 남아 있었다.
    //     장애는 미착수 0건이라 내린 채로 둔다.
    //   ★2026-12-17 관리자 전용으로 다시 올림(영준님 "그때 장애리스트 나에게만 띄워줘") — onMap:false 뺌,
    //     allowGroup owner + statsEvenIfGroup(통계 분모 그대로) + deferred, 마커 탄 주황(markerColor 'jangaelist'), 데이터 그대로.
    { code: 'j', file: './data/jangae-data.json', category: '장애', label: null, uiLabel: '장애',
      metersKey: '계기목록', deferred: true, markerColor: 'jangaelist',
      allowGroup: 'owner', statsEvenIfGroup: true },
    // LP 무기록(확인용) — 보강현황 9/8판에서 **한전이 숨긴 행**(우리 대상에서 뺀 것) 중
    //   awms 26년시공앱·불가앱에 우리 기록이 전혀 없는데 LP 는 올라온 개소(2026-09-15 전 지사로 확대).
    //   누가 어떻게 붙였는지 확인하려고 띄우는 **임시 리스트**다(영준님 2026-09-15).
    //   2026-09-20 f9e91ae 에서 내렸다가 2026-10-30 되살렸다 — 파일은 그 직전 판 그대로.
    //   ★allowGroup 'owner' = 우영준(관리자) 혼자(영준님 2026-10-30 "나만 보이게끔"). 예전엔 staff(+윤용운)였다.
    //     계정 목록은 js/auth.js 의 AUTH_GROUPS 가 단일 출처다.
    //   ★통계 분모에 넣지 않는다(실적이 아니라 확인용). archives 도 없다.
    //   ★label 은 null = 마커에 **계기 개수**를 찍는다(한 DCU·한 모뎀에 여러 계기가 물린 구조).
    { code: 'n', file: './data/lpnoapp-data.json', category: 'LP무기록', label: null,
      // ★2026-11-08 지도 메뉴에서 내렸다(onMap:false, 영준님) — 파일·workStatus 는 그대로.
      uiLabel: 'LP 무기록(확인용)', allowGroup: 'owner', onMap: false },
    // 25년 미청구 — 한전 원장(미청구2.xlsx)에서 상태='미청구' 인 계기 중 우리가 갈 곳.
    //   대상 정의: 미청구 13,182 − 고압 637 − modem_work(20260908) 945 − Sheet2 2,654 = 8,994
    //   ★계기교체 축은 제외 사유가 아니다(영준님 2026-09-18) — 25년 미청구는 **모뎀** 공사
    //     건이고, 그 개소 계기가 뒤에 교체·재사용됐어도 달려 있는 모뎀은 25년 자재 그대로다.
    //     같은 사업(모뎀)으로 26년에 다시 시공한 것만 뺀다. 그게 modem_work 다.
    //   ★여기 올라간 것은 **주소를 확보한 7,366계기**뿐이다. 주소가 없어 좌표를 못 만든
    //     1,628계기는 data/michunggu-pending.json 에 있고, 주덕기 과장 회신이 오면 승격한다.
    //   ★label: null = 마커에 **계기 개수**를 찍는다(실효와 같다). 한 모뎀에 여러 계기가
    //     물린 구조라 개소당 몇 계기인지가 현장에서 곧 작업량이다.
    //   ★allowGroup:'staff' — 작업 지시 전에 작업자 화면에 뜨면 혼선이 생긴다(영준님).
    //     공개 시점은 PM 판단이고, 계정 목록은 js/auth.js 의 AUTH_GROUPS 가 단일 출처다.
    //   생성 스크립트 scripts/build_michunggu_dataset_20260918.py
    //   ★statsEvenIfGroup — 지도는 staff 에만 열어두되 통계 분모·선택지에는 넣는다.
    //     확인용 리스트(LP무기록)와 달리 이건 실제 작업 대상이라 실적이다(영준님 2026-09-18).
    { code: 'm', file: './data/michunggu-data.json', category: '미청구', label: null,
      deferred: true, markerColor: 'michunggu',
      allowGroup: 'owner', statsEvenIfGroup: true,   // ★2026-12-08 당분간 비공개(관리자만) — 되돌리기 = 이 줄 삭제
      uiLabel: '25미청구', statsLabel: '25미청구', archivesGlob: 'data/michunggu-completed-archive-*.json' },
    // 25년 미청구불가 — 25년 불가 중 '가서 다시 해볼 수 있는' 사유만 추린 것.
    //   판정 정본 research/불가사유_분류_확정_20260920.json (사유조합 945종 중 대상 505종).
    //   ★리스트에는 판정 메타(분류·판정자)를 싣지 않는다 — 대상으로 정해진 것만 올라온다.
    //   ★모뎀 MAC 을 싣지 않는다 — 불가 건은 MAC 칸에 계기번호가 들어가 있다(11,009/11,015).
    //   디테일에 불가사유(비고1)·불가상세(비고2)가 들어간다.
    //   생성 scripts/build_michunggu_bulga_20260920.py
    //   ★화면 라벨은 '25년불가'(영준님 2026-09-20). category 는 workStatus 키라 그대로 둔다 —
    //   바꾸면 이미 쌓인 완료 기록이 끊긴다([[jongno_workstatus_address_key_partial]]).
    { code: 'u', file: './data/michunggu-bulga-data.json', category: '미청구불가', label: null,
      uiLabel: '25년불가', statsLabel: '25년불가', deferred: true, markerColor: 'bulga',
      allowGroup: 'owner', statsEvenIfGroup: true,   // ★2026-12-08 당분간 비공개(관리자만) — 되돌리기 = 이 줄 삭제
      archivesGlob: 'data/michunggu-bulga-completed-archive-*.json' },
    // 미조치 — 주덕기 과장 미설치 고객 리스트(11/06) 중 AE·G·아미고(계기번호 3~4자리 기준), 이미 시공한 계기는
    //   PM 이 뺐다 + 실효 잔여 15계기(2026-11-07, 영준님 이름 '미조치').
    //   ★상태키 '주소|미조치' 네임스페이스 — 실효·합동·미청구의 옛 완료가 같은 주소에 많다.
    //   ★14만 계기·5만 8천 개소라 기본 꺼짐이고(defaultOn 없음), 켤 때만 받는다(js/map.js DEFERRED_CATEGORIES).
    //   마커 = 기본 초록, '조' 뱃지 없음(영준님 2026-11-07 "조 위에 글자 없애고") — 11/10 부터 PLC / IoT 글씨(badgeFrom). 겹침 우선순위는 맨 뒤.
    //   ★메뉴 맨 위(menuOrder -1) — 메인 리스트(영준님 2026-11-07). 메뉴 표시 순서만 바꾼다(js/map.js populateCategoryFilter).
    //   상세에 LP 하루 수신 x/96(아미고확인필요 행만)·상 구분·계약종별·계약상태·미설치 개소 수.
    //   생성 scripts/build_michochi_data.py (좌표 scripts/michochi_geocode.py)
    //   ★지사별 파일(2026-11-08) — 58MB 한 파일을 매번 통째로 해석하던 것이 첫 진입을 멈췄다. 고른 지사 파일만 받는다.
    { code: 'c', fileByJisa: './data/michochi/*.json', category: '미조치', label: null, uiLabel: '미조치', menuOrder: -1,
      statsLabel: '미조치', archivesGlob: 'data/michochi-completed-archive-*.json', deferred: true,
      markerColor: 'michochi',   // ★2026-12-15 남색 — 기본 초록은 새 공개 리스트 미보강이 가져갔다
      allowGroup: 'owner', statsEvenIfGroup: true,   // ★2026-12-08 당분간 비공개(관리자만) — 되돌리기 = 이 줄 삭제
      // ★마커 위 PLC / IoT 글씨(2026-11-10 영준님 "위에 plc / iot 글씨"). 둘 다 있으면 'PLC·IoT'. 상세엔 추가 없음.
      //   2026-12-02 HPGP 도 이 리스트로 와서 'HPGP' 글씨(섞이면 이어붙임, 예 'PLC·HPGP').
      badgeFrom: { field: 'DCU통신방식', map: { 'PLC': 'PLC', 'K-DCU': 'IoT', 'HPGP': 'HPGP' } },
      // ★2026-11-10 DCU 있는 개소만(변대주 대장 dcu_master 에서 찾은 계기). 없는 계기는 아래 미조치(lte).
      //   2026-12-02 영준님 "지도 hpgp를 미조치리스트로 옮기고 Lte만 남기는" — DCU 통신방식 PLC·K-DCU·HPGP.
      // ★헬퍼·아미큐 리스트 라벨에는 넣는다(2026-11-09 영준님 "리스트업할 때마다 잘 넣어") — 인덱스가 커져도
      //   헬퍼는 ETag 확인이라 안 바뀌면 304. 예전 noLabel(크기 때문에 뺌)은 되돌렸다.
      // ★통계에 넣는다(2026-11-09 영준님 "미조치 통계 적용"). 11/08 엔 크기 때문에 noStats 였다.
    },
    // 미조치(lte) — 미조치 중 DCU 가 없는 계기(대장출처 '대장미등재', 2026-11-10 영준님 "dcu 없는 것은 lte 개소로
    //   리스트 분리하고 색깔도 바꿀거야"). 같은 빌더(scripts/build_michochi_data.py)가 계기 단위로 나눈다 —
    //   한 주소에 양쪽 계기가 있으면 두 리스트에 다 나오고, 마커마다 그 리스트 계기만 싣는다.
    //   ★상태키는 '주소|미조치lte' — 미조치와 따로다(2026-11-12 영준님 "모든리스트 개별동작하게"). 11/10~11/12 엔
    //     '주소|미조치' 를 같이 써서 섞인 개소 한쪽 완료가 다른 쪽에도 찍혔다. 그 사이 기록은
    //     scripts/migrate_michochi_lte_keys.py 가 새 키로 옮긴다(옛 키는 남김).
    //   마커 = 진초록(markerColor 'lte'), 미조치(에메랄드)와 구별. 기본 꺼짐·켤 때만 받음(deferred).
    { code: 'l', fileByJisa: './data/michochi-lte/*.json', category: '미조치lte',
      label: null, uiLabel: '미조치(lte)', statsLabel: '미조치(lte)', menuOrder: -0.5, deferred: true,
      markerColor: 'lte', archivesGlob: 'data/michochi-lte-completed-archive-*.json',
      allowGroup: 'owner', statsEvenIfGroup: true,   // ★2026-12-08 당분간 비공개(관리자만) — 되돌리기 = 이 줄 삭제
    },
      // 마커 글씨 없음 — 11/30 의 HPGP 글씨(badgeFrom)는 2026-12-02 HPGP 를 미조치로 옮기며 뺐다.
      //   이제 lte 계기는 전부 대장미등재(DCU통신방식 빈값).
    // 완료 아카이브 — 실효에서 완료돼 빠진 건들. 지도에는 안 올라가고 통계 분모에만 들어간다.
    //   파일이 날짜별로 늘어나므로 glob 으로 잡는다(archivesGlob).
    { code: 'a', category: '완료아카이브', onMap: false, statsLabel: '완료 아카이브', plainKey: true,
      archivesGlob: 'data/site-data-completed-archive-*.json' },
    // 광명지사 — 다른 회사 작업분(2026-10-30 영준님 지시). kmtest 계정에만 보인다(전용 그룹).
    //   ★우리 작업과 섞이지 않는다: 지도(allowGroup) · 상태키('주소|광명' 네임스페이스) ·
    //     통계(allowGroup 이고 statsEvenIfGroup 없음 -> 분모·선택지 제외).
    //   지사·구 필터 대신 리스트 밑 '묶음' 체크박스(합동 날짜 트리와 같은 장치, dateField 재사용).
    //   묶음 표는 빌더 GROUP_BY_AREA 하나 — groupOrder 는 그 순서와 같아야 한다.
    //   defaultOff — 첫 진입 전부 끔(영준님 2026-10-30). 생성 scripts/build_gwangmyeong_data.py
    { code: 'w', file: './data/gwangmyeong-data.json', category: '광명', label: '광',
      uiLabel: '광명지사', allowGroup: 'kmtest', dateField: '묶음', defaultOff: true,
      groupOrder: ['광명동', '철산·하안', '소하·일직', '학온·옥길'] },
    // 추가 — 작업자가 지도에서 직접 찍어 넣은 개소(영준님 2026-10-31). **파일이 없다** — workStatus 에서 만든다.
    //   기록 = workStatus/<'지번주소|추가'> 의 site 하위 + added_meters(계기). js/add-site.js 가 행을 만든다.
    //   ★다른 리스트를 골라 넣은 개소(합동·실효 등)도 같은 방식이고, 그 리스트의 마커로 그려진다 — 이 항목은
    //     '추가' 를 고른 개소의 자리다. source:'workStatus' = 파일 대신 workStatus 에서 온다는 표시.
    //   ★noStats — 통계 분모 제외(일별 실적에는 그 리스트로 잡힌다, stats.html). defaultOn — 켜진 채로.
    //   마커 = 청록 + '추' 뱃지(js/map.js). kmtest(전용 그룹)에는 안 보인다(allowGroup 없는 공개 리스트).
    { code: 'x', category: '추가', label: null, uiLabel: '추가', source: 'workStatus',
      noStats: true, defaultOn: true },
    // TOU 는 내려둔 상태다(2026-08-02). 되살리려면 아래 줄을 되돌리고
    //   getSelectedCategories 의 ALL 에도 다시 넣어야 한다.
    // { code: 't', file: './data/tou-data.json', category: 'tou', label: 'TOU', uiLabel: 'TOU' },
];

/** 계정 제한이 걸린 데이터셋이 이 사용자에게 보이는가 (2026-09-15 신설).
 *
 * ★왜 여기서 거르나: 지도는 DATASETS 를 **다섯 군데**에서 쓴다(로드·카테고리 패널·
 *   선택 카테고리·마커·날짜 트리). 화면마다 계정을 검사하면 한 군데만 빠뜨려도 새어 나간다.
 *   목록 자체를 걸러 두면 아래 모든 곳이 자동으로 따라온다.
 * ★실제 판정은 js/auth.js 의 authAllows() 가 한다 — '관리자 + 윤용운' 조합이
 *   map.html·stats.html 에도 있어서, 판정을 한 함수로 모아 두지 않으면 또 어긋난다.
 * ★평가 시점이 안전한 이유: map.html 은 이 파일보다 **먼저** authRequire() 를 부른다
 *   (미로그인이면 로그인 화면으로 보내므로, 여기 도달했다는 건 세션이 있다는 뜻이다).
 *   stats.html 도 auth.js 를 먼저 싣는다.
 * ★세션을 못 읽으면 **숨기는 쪽**으로 넘어진다 — 새는 것보다 안 보이는 편이 낫다.
 */
function datasetVisibleToUser(d) {
    // ★인증 계층이 아예 없는 곳(node 도구·검사 드라이버)은 '화면'이 아니다 — 전체를 본다.
    //   여기서 숨기면 scripts/test_status_key_parity.py 가 파이썬 거울과 어긋났다고 잡는다.
    //   브라우저 화면에는 auth.js 가 항상 먼저 실려 있으므로 이 갈래로 빠지지 않는다.
    if (typeof authAllowsGroup !== 'function') return true;
    try {
        // ★전용 그룹 계정(다른 회사 — 광명 kmtest)은 **그 그룹 리스트만** 본다(2026-10-30).
        //   allowGroup 없는 공개 리스트도 숨긴다. 판정 중 예외가 나면 아래 catch 로 숨긴다.
        const ex = (typeof authExclusiveGroup === 'function') ? authExclusiveGroup() : null;
        // ★단 '추가'(source:'workStatus')는 파일이 없고 기록이 소속 경로(js/config.js WS_DATASET)에 따로 쌓이므로
        //   전용 그룹에도 보인다 — 광명이 추가한 개소는 workStatus/gwangmyeong 에만 있다(2026-10-31).
        if (ex) return d.allowGroup === ex || d.source === 'workStatus';
        // ★강북 계정은 '추가' 리스트 자체가 없다(영준님 2026-11-01 "추가는 강북에 없애야지?").
        //   추가 길을 다 막았으니(js/config.js ORG_CAN_ADD) 줄도 없앤다. 7월 관리자 추가 계기는
        //   기존 개소 상세 안 '추가' 표시(added_meters)로 보이고 이 리스트와 무관하다.
        if (d.source === 'workStatus') return typeof ORG_CAN_ADD !== 'undefined' && ORG_CAN_ADD;
        if (!d.allowGroup) return true;
        return authAllowsGroup(d.allowGroup);
    } catch (e) {
        return false;
    }
}

// 지도에 올리는 데이터셋만. ★이름이 `DATASETS` 인 이유: js/map.js 가 이 이름을 쓴다.
//   ★map.js 에서 다시 선언하면 안 된다 — 클래식 스크립트는 전역을 공유해서 const 중복선언이
//     SyntaxError 를 내고 map.js 가 통째로 안 돈다(2026-09-03 지도 먹통 사고).
//   source:'workStatus'(추가)는 파일이 없지만 지도에 올린다.
const DATASETS = DATASET_REGISTRY.filter(
    d => d.onMap !== false && (d.file || d.fileByJisa || d.source === 'workStatus') && datasetVisibleToUser(d));
const MAP_DATASETS = DATASETS;

/** 통계 인덱스 코드 -> 상태키 카테고리(= 그 리스트 category). 네임스페이스 판정·workStatus 조회에 쓴다.
 *  ★2026-11-12 부터 리스트마다 자기 키다(미조치(lte) 'l' -> '미조치lte'). */
const DATASET_CATEGORY_BY_CODE = Object.fromEntries(
    DATASET_REGISTRY.filter(d => d.category).map(d => [d.code, d.category])
);
/** 지도 카테고리(category) -> 레지스트리 항목. 마커 색 등 리스트별 표시를 여기서 꺼낸다. */
const DATASET_BY_CATEGORY = Object.fromEntries(DATASET_REGISTRY.filter(d => d.category).map(d => [d.category, d]));

/** 통계 리스트 선택 버튼 목록. '전체 누적'은 코드가 아니라 모드라 따로 붙인다.
 *
 * done: 지도에서 내린 리스트 = 남은 할 일이 없는 '끝난 실적'이다. 통계는 누적이라 분모에는
 *   그대로 두되, 화면에서 '지금 할 일'과 섞이면 진척을 오해한다(영준님 2026-09-09).
 *   ★onMap 에서 파생한다 — 따로 표를 두면 리스트를 내릴 때 한쪽을 빠뜨린다.
 */
//   ★계정 제한이 걸린 리스트는 통계 선택지에서도 뺀다(확인용이라 실적 분모가 아니다).
//     단 statsEvenIfGroup 이 걸린 것은 실적이라 남긴다 — scripts/datasets.py stats_sources() 와 짝이다.
const DATASET_STATS_OPTS = DATASET_REGISTRY
    .filter(d => datasetVisibleToUser(d) && !d.noStats && (!d.allowGroup || d.statsEvenIfGroup))
    .map(d => ({
        key: d.code, label: d.statsLabel || d.uiLabel || d.category,
        done: d.onMap === false,
    }));

if (typeof module !== 'undefined' && module.exports) {
    module.exports = { DATASET_REGISTRY, DATASETS, MAP_DATASETS,
                       DATASET_CATEGORY_BY_CODE, DATASET_BY_CATEGORY, DATASET_STATS_OPTS, JISA_FILE_SLUG, datasetFiles };
}
