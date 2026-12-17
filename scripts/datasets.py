"""데이터셋 레지스트리 (파이썬 거울) — 정본은 js/datasets.js.

새 리스트는 **js/datasets.js 에 한 줄 추가하고 여기에도 같은 줄을 넣는다.**
둘이 어긋나면 scripts/test_datasets_parity.py 가 잡는다(CI 대신 손으로 돌린다).

필드 뜻은 js/datasets.js 주석 참고. 파이썬에서 쓰는 것만 담는다.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

DATASETS = [
    {"code": "s", "file": "data/site-data.json", "category": "실효",
     "uiLabel": "실효계기", "statsLabel": "실효", "plainKey": True,
     # 2026-11-07 지도 메뉴에서 내림 — 남은 15계기는 미조치로. 통계·라벨은 아카이브로 남는다.
     "onMap": False,
     # 완료·불가 개소 아카이브(2026-11-07) — 자기 리스트에 붙인다. 'a'(완료아카이브) 글롭과 이름이 겹치지 않게 silhyo-
     "archivesGlob": "data/silhyo-completed-archive-*.json"},
    # 선조치 — KDN 보강공사 추가분(2026-10-30). 상태키 '주소|선조치'.
    #   2026-11-02 통계에 자기 리스트로 넣음(noStats 뺌, 영준님 "통계도 선조치 안 해 놨네").
    {"code": "p", "file": "data/seonjochi-data.json", "category": "선조치", "uiLabel": "선조치",
     # 2026-11-22 지도 메뉴에서 내림(onMap False, 영준님) — 파일·workStatus 그대로. js/datasets.js 주석 참조
     "statsLabel": "선조치", "archivesGlob": "data/seonjochi-completed-archive-*.json", "onMap": False},
    # 2026-11-07 지도에서 내렸다가 2026-11-19 11/12 요청분으로 다시 올림
    # 한산교체 — 하자 한산 계기(이미 교체됨), 계기번호 = 철거 한산 계기. 상태키 '주소|한산교체'. js/datasets.js 주석 참조
    {"code": "e", "file": "data/hansan-data.json", "category": "한산교체", "uiLabel": "한산교체",
     "statsLabel": "한산교체"},
    # 미보강(2026-12-15) — 공개 리스트. 생성 scripts/build_mibogang_data.py, 원래 리스트에서 떼기 scripts/mibogang_moved.py
    {"code": "b", "fileByJisa": "data/mibogang/*.json", "category": "미보강", "uiLabel": "미보강",
     "statsLabel": "미보강"},
    # 미보강(완료)·미보강(불가)(2026-12-15) — 관리자 전용, 라벨 인덱스 제외(noLabel), 원래 리스트에서 안 뗌
    {"code": "d", "file": "data/mibogang-done.json", "category": "미보강완료", "uiLabel": "미보강(완료)",
     "statsLabel": "미보강(완료)", "deferred": True, "noLabel": True, "allowGroup": "owner", "statsEvenIfGroup": True},
    {"code": "f", "file": "data/mibogang-bulga.json", "category": "미보강불가", "uiLabel": "미보강(불가)",
     "statsLabel": "미보강(불가)", "deferred": True, "noLabel": True, "allowGroup": "owner", "statsEvenIfGroup": True},
    # 재방문 폐기(2026-09-09) — js/datasets.js 주석 참조
    # 고압철거 지도 내림(2026-09-09) — 남은 할 일 0건. "미착수 4건" 은 키 이스케이프 오판이었다.
    #   파일·workStatus 는 남기고 onMap=False 라 통계 분모에는 그대로 있다. js/datasets.js 주석 참조
    {"code": "g", "file": "data/gapap-data.json", "category": "고압", "uiLabel": "고압철거",
     "onMap": False},
    # 2026-11-17 dateField 뺌 — 날짜 트리 없앰(영준님 지시). js/datasets.js 주석 참조
    # 2026-11-22 완료 개소 아카이브(archive_done_sites.py --only h, 완료만). js/datasets.js 주석 참조
    {"code": "h", "file": "data/hapdong-data.json", "category": "합동", "uiLabel": "합동시공", "markerColor": "lte",
     "archives": ["data/hapdong-data-archive.json"],
     "archivesGlob": "data/hapdong-completed-archive-*.json"},
    # 2026-11-19 지도 메뉴에서 내림(onMap False, 영준님) — 파일·workStatus 그대로. js/datasets.js 주석 참조
    {"code": "k", "file": "data/skt-data.json", "category": "skt", "uiLabel": "SKT", "onMap": False},
    # 한 레코드가 계기 묶음이라 통계 인덱스에서 계기 단위로 펼친다.
    # 장애 지도 내림(2026-09-09) — 미착수 0건. 파일·workStatus 는 남긴다.
    #   onMap=False 라 통계 분모에는 그대로 있다. js/datasets.js 주석 참조
    #   2026-12-17 관리자 전용으로 다시 올림 — onMap 뺌, allowGroup owner + statsEvenIfGroup(분모 그대로) + deferred.
    {"code": "j", "file": "data/jangae-data.json", "category": "장애", "uiLabel": "장애",
     "metersKey": "계기목록", "deferred": True, "markerColor": "jangaelist",
     "allowGroup": "owner", "statsEvenIfGroup": True},
    # LP 무기록(확인용) — 관리자 혼자(allowGroup owner). js/datasets.js 주석 참조. 2026-10-30 복원.
    #   ★allowGroup 이 걸린 리스트는 통계 분모에 넣지 않는다(실적이 아니다) — stats_sources() 가 건너뛴다.
    # 2026-11-08 지도 메뉴에서 내림(onMap False) — 파일·workStatus 그대로
    {"code": "n", "file": "data/lpnoapp-data.json", "category": "LP무기록",
     "uiLabel": "LP 무기록(확인용)", "allowGroup": "owner", "onMap": False},
    # 25년 미청구 — 주소 확보분 7,366만 지도에 올린다(결손 1,628 은 michunggu-pending.json).
    #   ★allowGroup 이 걸려 있어 stats_sources() 가 건너뛴다 = 통계 분모에 안 들어간다.
    #     작업 지시가 나가고 공개로 바꿀 때 그 점을 함께 판단해야 한다. js/datasets.js 주석 참조
    {"code": "m", "file": "data/michunggu-data.json", "category": "미청구",
     "uiLabel": "25미청구", "statsLabel": "25미청구", "deferred": True,
     "allowGroup": "owner", "statsEvenIfGroup": True,  # ★2026-12-08 당분간 비공개(관리자만) — 되돌리기 = 이 줄 삭제(js 도)
     "archivesGlob": "data/michunggu-completed-archive-*.json"},
    # 25년 미청구불가 — js/datasets.js 주석 참조. 전 작업자 공개.
    {"code": "u", "file": "data/michunggu-bulga-data.json", "category": "미청구불가",
     "uiLabel": "25년 미청구불가", "statsLabel": "25년 미청구불가", "deferred": True,
     "allowGroup": "owner", "statsEvenIfGroup": True,  # ★2026-12-08 당분간 비공개(관리자만) — 되돌리기 = 이 줄 삭제(js 도)
     "archivesGlob": "data/michunggu-bulga-completed-archive-*.json"},
    # 미조치 — 미설치 고객 리스트(11/06) AE·G·아미고 + 실효 잔여(2026-11-07). js/datasets.js 주석 참조
    #   ★지사별 파일(2026-11-08) — 58MB 한 파일을 매번 통째로 해석하던 것이 지도 첫 진입을 멈췄다.
    #     fileByJisa 의 "*" 자리에 넣는 조각은 scripts/jisa_split.py JISA_SLUG(= js/datasets.js JISA_FILE_SLUG).
    {"code": "c", "fileByJisa": "data/michochi/*.json", "category": "미조치", "uiLabel": "미조치",
     "statsLabel": "미조치", "archivesGlob": "data/michochi-completed-archive-*.json", "deferred": True,
     "allowGroup": "owner", "statsEvenIfGroup": True,  # ★2026-12-08 당분간 비공개(관리자만) — 되돌리기 = 이 줄 삭제(js 도)
     # 마커 위 PLC / IoT 글씨(2026-11-10), HPGP 글씨(2026-12-02) — js/datasets.js badgeFrom 과 같아야 한다(test_datasets_parity)
     "badgeFrom": {"field": "DCU통신방식", "map": {"PLC": "PLC", "K-DCU": "IoT", "HPGP": "HPGP"}},
     # 2026-11-10 DCU 있는 계기만 — 없는 계기는 아래 미조치(lte). 2026-12-02 부터 DCU 통신방식 PLC·K-DCU·HPGP
     # 헬퍼·아미큐 라벨·통계 모두 넣는다(2026-11-09 영준님). 11/08 엔 통계 noStats 였다.
     },
    # 미조치(lte) — 미조치 중 DCU 없는 계기(2026-11-10). 상태키 '주소|미조치lte'(2026-11-12 미조치와 분리 —
    #   영준님 "모든리스트 개별동작하게"). 옛 공유 기록은 scripts/migrate_michochi_lte_keys.py 가 옮긴다.
    #   js/datasets.js 주석 참조. 같은 빌더 scripts/build_michochi_data.py 가 계기 단위로 나눈다.
    {"code": "l", "fileByJisa": "data/michochi-lte/*.json", "category": "미조치lte",
     "uiLabel": "미조치(lte)", "statsLabel": "미조치(lte)", "deferred": True,
     "allowGroup": "owner", "statsEvenIfGroup": True,  # ★2026-12-08 당분간 비공개(관리자만) — 되돌리기 = 이 줄 삭제(js 도)
     "archivesGlob": "data/michochi-lte-completed-archive-*.json"},
     # 11/30 의 HPGP 글씨(badgeFrom)는 2026-12-02 HPGP 를 미조치로 옮기며 뺐다 — lte 는 대장미등재만
    # 지도에는 안 올라가고 통계 분모에만 들어간다.
    {"code": "a", "category": "완료아카이브", "onMap": False, "statsLabel": "완료 아카이브", "plainKey": True,
     "archivesGlob": "data/site-data-completed-archive-*.json"},
    # 광명지사 — 다른 회사 작업분, kmtest 전용(js/datasets.js 주석 참조).
    #   allowGroup 이고 statsEvenIfGroup 이 없어 stats_sources() 가 건너뛴다 = 통계 분모 제외.
    {"code": "w", "file": "data/gwangmyeong-data.json", "category": "광명", "uiLabel": "광명지사",
     "allowGroup": "kmtest", "dateField": "묶음"},
    # 추가 — 지도에서 직접 찍어 넣은 개소(2026-10-31). 파일 없음(workStatus site 기록). noStats = 통계 분모 제외.
    {"code": "x", "category": "추가", "uiLabel": "추가", "source": "workStatus", "noStats": True},
]

def dataset_files(d):
    """그 리스트의 지도 파일 경로들(ROOT 기준 상대경로 문자열). file 하나거나, fileByJisa 면 지사마다 하나.
    ★지도 파일을 읽는 스크립트는 d["file"] 대신 이걸 써라 — 지사별로 나눈 리스트(미조치)는 file 이 없다."""
    if d.get("file"):
        return [d["file"]]
    if d.get("fileByJisa"):
        from jisa_split import JISA_SLUG
        return [d["fileByJisa"].replace("*", s) for s in JISA_SLUG.values()]
    return []


MAP_DATASETS = [d for d in DATASETS if d.get("onMap", True) and dataset_files(d)]
CATEGORY_BY_CODE = {d["code"]: d["category"] for d in DATASETS if d.get("category")}


def status_category(d):
    """그 리스트가 상태키에 박는 이름 = 그 리스트 category.
    ★2026-11-12 부터 리스트끼리 키를 같이 쓰지 않는다(영준님 "모든리스트 개별동작하게"). 예전 statusCategory
    필드는 없앴다 — 레지스트리에 다시 넣으면 scripts/test_status_key_registry.py 가 실패한다."""
    return d.get("category")


# 지도 카테고리 -> 상태키 카테고리 / 네임스페이스 카테고리(plainKey 아닌 것 전부) — js/status-key.js 와 같은 규칙
STATUS_CATEGORY_OF = {d["category"]: status_category(d) for d in DATASETS if d.get("category")}
STATUS_CATEGORY_BY_CODE = {d["code"]: status_category(d) for d in DATASETS if d.get("category")}
NAMESPACED_FROM_REGISTRY = tuple(dict.fromkeys(status_category(d) for d in DATASETS
                                               if d.get("category") and not d.get("plainKey")))


def codes_of_status_category(cat):
    """상태키 카테고리 -> 그 키를 쓰는 리스트 코드들. 2026-11-12 부터 늘 하나('미조치' -> ('c',))."""
    return tuple(d["code"] for d in DATASETS if d.get("category") and status_category(d) == cat)


def archive_paths(code):
    """그 리스트의 아카이브 파일들(archives + archivesGlob, 있는 것만). 지도 파일은 빼고."""
    import glob
    d = next(x for x in DATASETS if x["code"] == code)
    paths = [ROOT / a for a in d.get("archives", [])]
    if d.get("archivesGlob"):
        paths += [Path(p) for p in sorted(glob.glob(str(ROOT / d["archivesGlob"])))]
    return [p for p in paths if p.exists()]


def archived_meters(code, norm=lambda v: str(v or "").strip()):
    """그 리스트 아카이브에 이미 들어간 계기번호 집합(norm 적용).

    ★빌더가 다시 돌 때 끝나서 아카이브로 옮긴 계기를 지도에 되살리지 않게 쓴다(2026-11-07).
    """
    import json
    out = set()
    for p in archive_paths(code):
        for r in json.loads(p.read_text(encoding="utf-8")):
            v = norm(r.get("계기번호"))
            if v:
                out.add(v)
    return out


def stats_sources():
    """통계 인덱스가 읽을 (코드, 파일경로, metersKey) 목록. 없는 파일은 건너뛴다."""
    import glob
    out = []
    for d in DATASETS:
        # 확인용 계정제한 리스트는 실적 분모가 아니다 — 인덱스에 넣지 않는다.
        #   ★예외: statsEvenIfGroup 이 True 면 넣는다. 지도는 아직 일부 계정에만 열어두고
        #     통계에는 실적으로 잡아야 하는 리스트가 있다(25년 미청구 — 영준님 2026-09-18).
        if d.get("allowGroup") and not d.get("statsEvenIfGroup"):
            continue
        if d.get("noStats"):
            continue
        paths = [ROOT / f for f in dataset_files(d)]
        for a in d.get("archives", []):
            paths.append(ROOT / a)
        if d.get("archivesGlob"):
            paths += [Path(p) for p in sorted(glob.glob(str(ROOT / d["archivesGlob"])))]
        for p in paths:
            if p.exists():
                out.append((d["code"], p, d.get("metersKey")))
    return out
