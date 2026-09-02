# -*- coding: utf-8 -*-
"""
소상공인24(sbiz24.kr) 지원사업 공고 수집기
=========================================
- 목록:   POST /api/combinePbanc/list          (페이징, 신청가능 공고 전체)
- A형:   POST /api/pbanc/{pbancSn}             공단(소진공) 직접 공고 → 본문 HTML 전체
         POST /api/cmmn/file                    첨부파일 목록(groupId=pbancdoc-{sn}, pbancdocView-{sn})
         GET  /api/cmmn/file/{fileId}           첨부파일 다운로드(주로 HWP)
- B형:   POST /api/exltdPbanc/{pbancId}        유관기관(기업마당 연계) 공고 → 개요(bizOutlCn)+원문URL

핵심: 모든 요청에 'Origin-Method: GET' 헤더 필수 (없으면 500)

출력 구조 (기본 ./data):
  data/
    announcements.jsonl      # 목록 정규화 (A/B 공통 메타) — 이후 파이프라인의 마스터 인덱스
    a_detail/{sn}.json       # A형 상세 메타 (본문 제외)
    a_html/{sn}.html         # A형 공고 본문 HTML (원문 그대로 — 정제는 다음 단계)
    a_attach/{sn}/*.hwp      # A형 첨부파일 + _files.json(메타)
    b_detail/{pbancId}.json  # B형 상세 (bizOutlCn 개요 + bizinfo 원문 URL + 첨부 URL 목록)
    state.json               # 증분수집 상태 (key -> regDt/mdfcnDt)

사용법:
  python collect_sbiz24.py                # 전체 수집 (이미 받은 것은 건너뜀)
  python collect_sbiz24.py --limit 20     # 앞 20건만 (테스트용)
  python collect_sbiz24.py --no-attach    # 첨부파일 다운로드 생략
  python collect_sbiz24.py --force        # 상태 무시하고 전부 다시
"""
import argparse
import hashlib
import json
import re
import sys
import time
from pathlib import Path

import requests

BASE = "https://www.sbiz24.kr"
HEADERS = {
    "Content-Type": "application/json",
    "Accept": "application/json",
    "Origin-Method": "GET",  # 필수! 없으면 500
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) sbiz24-rag-collector/0.1",
    "Referer": BASE + "/",
}
PAGE_SIZE = 200          # 목록 한 번에 가져올 건수 (200까지 동작 확인)
SLEEP = 0.4              # 요청 간격(초) — 서버 예의
TIMEOUT = 30
RETRY = 3

# 목록 API 요청 본문 (화면 기본 검색조건 그대로)
LIST_SEARCH = {
    "rcrtTypeCdNmList": [], "rcrtTypeCdNmListDisplay": None,
    "regionNmList": [], "regionNmListDisplay": None, "regionCdList": [],
    "departNmList": [], "departNmListDisplay": None,
    "tpbizCdList": [], "tpbizCdListDisplay": "",
    "bhis": {"from": None, "to": None},
    "wrkr": {"from": None, "to": None},
    "sls": {"from": None, "to": None},
    "aplySeYn": "N", "sbrPbancYn": "N", "itrstPbancYn": "N",
    "pbancNm": "", "ptPbancSortBy": None, "bizType": None, "searchBox": None,
}

# 목록에서 남길 메타 필드 (나머지 180여 개는 대부분 null)
LIST_KEEP = [
    "pbancGubun", "pbancSn", "pbancId", "pbancNm", "rcrtTypeCdNm",
    "aplyPsbltySe", "aplyPd", "bizType", "departNm", "pbancKindCd",
    "hstgNm", "regDt", "mdfcnDt",
]


def post_json(session, path, body):
    """POST + JSON, 재시도 포함."""
    url = BASE + path
    for i in range(RETRY):
        try:
            r = session.post(url, headers=HEADERS, json=body, timeout=TIMEOUT)
            if r.status_code == 200:
                return r.json()
            print(f"  ! {path} -> HTTP {r.status_code} (시도 {i+1}/{RETRY})")
        except requests.RequestException as e:
            print(f"  ! {path} -> {type(e).__name__} (시도 {i+1}/{RETRY})")
        time.sleep(2 * (i + 1))
    return None


def fetch_list(session):
    """목록 전체 페이징 수집 → 정규화 dict 리스트."""
    items, start, total = [], 0, None
    while True:
        body = {"sortModel": [], "search": LIST_SEARCH, "paging": True,
                "startRow": start, "endRow": start + PAGE_SIZE}
        res = post_json(session, "/api/combinePbanc/list", body)
        if not res or not res.get("result"):
            print("  ! 목록 조회 실패, 중단")
            break
        d = res["data"]["default"]
        total = d.get("total", total)
        batch = d.get("list") or []
        for it in batch:
            row = {k: it.get(k) for k in LIST_KEEP}
            # 공통 고유키: 유형(pbancGubun) + 해당 유형의 고유번호
            # A(공단)/D(지방정부): pbancSn, B(유관기관): pbancId, C(대출상품): pbancSn
            g = it.get("pbancGubun") or "?"
            row["key"] = f"{g}:{it.get('pbancSn') or it.get('pbancId')}"
            items.append(row)
        print(f"  목록 {start + len(batch)}/{total}")
        start += PAGE_SIZE
        if start >= (total or 0) or not batch:
            break
        time.sleep(SLEEP)
    return items


# 사이트 내부 관리용 필드 — RAG에 불필요해서 저장 제외
NOISE_KEYS = {"bmStdBizTypeDto", "bmSprtBizTypeDto", "maskingModel",
              "qlfcVrfcStngVl", "excelQlfcVrfcStngVl", "cmmnChgRsn",
              "attachFiles", "rcrtScaleStngInfo", "rcptRvwTrgtVl",
              "ascTiList", "ascTiCnList", "trgtMrktVl"}


def nonnull(d, skip_prefix="fbField"):
    """null/빈값/내부관리 필드를 재귀적으로 제거한 사본."""
    out = {}
    for k, v in d.items():
        if v is None or v == "" or k.startswith(skip_prefix) or k in NOISE_KEYS:
            continue
        if isinstance(v, dict):
            v = nonnull(v, skip_prefix)
            if not v:
                continue
        if isinstance(v, list) and not v:
            continue
        out[k] = v
    return out


def safe_name(name):
    return re.sub(r'[\\/:*?"<>|]', "_", name).strip() or "unnamed"


# ── 수정 감지용 "도장" ────────────────────────────────────────────
# 목록 API는 mdfcnDt를 전 유형 100% null로 주므로(2026-08-26 실측) 상세 응답에서 떠야 한다.
#   A/B/D : 상세의 mdfcnDt (없으면 regDt)
#   C     : 날짜 필드가 아예 없어 응답 내용의 해시로 대체 (휘발성 필드가 없어 안전)
def content_stamp(meta):
    return hashlib.sha256(
        json.dumps(meta, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]


def fetch_a_detail(session, sn, out, no_attach, prefix="a", old_stamp=None, force=False):
    """A형(공단)·D형(지방정부) 상세: 본문 HTML + 메타 + 첨부.
    두 유형은 같은 API를 쓰므로 prefix('a'/'d')로 저장 폴더만 구분."""
    res = post_json(session, f"/api/pbanc/{sn}", {})
    if not res or not res.get("result"):
        return False, None
    d = res["data"].get("default") or res["data"]
    stamp = d.get("mdfcnDt") or d.get("regDt") or ""
    if not force and old_stamp == stamp:
        return True, stamp                  # 변화 없음 — 저장·첨부 생략
    html = d.pop("pbancDtlCn", "") or ""
    (out / f"{prefix}_html" / f"{sn}.html").write_text(html, encoding="utf-8")
    meta = nonnull(d)
    (out / f"{prefix}_detail" / f"{sn}.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    if no_attach:
        return True, stamp
    # 첨부파일: 신청양식(pbancdoc-{sn}) + 공고문(pbancdocView-{sn}) 두 그룹
    files_meta = []
    for grp in (f"pbancdoc-{sn}", f"pbancdocView-{sn}"):
        res = post_json(session, "/api/cmmn/file",
                        {"search": {"groupId": grp, "tmprStrgYn": "N", "delYn": False}})
        if not res or not res.get("result"):
            continue
        lst = res["data"]["default"]
        lst = lst.get("list") if isinstance(lst, dict) else lst
        for f in (lst or []):
            files_meta.append({"groupId": grp, "fileId": f.get("fileId"),
                               "fileNm": f.get("fileNm"), "fileSz": f.get("fileSz")})
        time.sleep(SLEEP)
    if files_meta:
        adir = out / f"{prefix}_attach" / str(sn)
        adir.mkdir(parents=True, exist_ok=True)
        (adir / "_files.json").write_text(
            json.dumps(files_meta, ensure_ascii=False, indent=2), encoding="utf-8")
        for f in files_meta:
            dest = adir / safe_name(f["fileNm"] or f["fileId"])
            if dest.exists() and dest.stat().st_size == f.get("fileSz"):
                continue  # 이미 받음
            try:
                r = session.get(f"{BASE}/api/cmmn/file/{f['fileId']}",
                                headers=HEADERS, timeout=60)
                if r.status_code == 200:
                    dest.write_bytes(r.content)
                    print(f"    첨부 저장: {dest.name} ({len(r.content):,}B)")
            except requests.RequestException as e:
                print(f"    ! 첨부 실패 {f['fileNm']}: {e}")
            time.sleep(SLEEP)
    return True, stamp


def fetch_c_detail(session, sn, out, old_stamp=None, force=False):
    """C형(대출상품): 금리·한도·대상 등 구조화 필드 저장 (본문 HTML/첨부 없음)."""
    res = post_json(session, f"/api/loanProduct/{sn}", {})
    if not res or not res.get("result"):
        return False, None
    d = res["data"].get("default") or res["data"]
    meta = nonnull(d)
    stamp = content_stamp(meta)             # C형: 날짜가 없어 내용 해시로 판정
    if not force and old_stamp == stamp:
        return True, stamp                  # 변화 없음 — 저장 생략
    (out / "c_detail" / f"{sn}.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return True, stamp


def fetch_b_detail(session, pbanc_id, out, old_stamp=None, force=False):
    """B형(유관기관/기업마당): 개요 + 원문 URL + 첨부 URL 목록만 저장."""
    res = post_json(session, f"/api/exltdPbanc/{pbanc_id}", {})
    if not res or not res.get("result"):
        return False, None
    d = res["data"].get("default") or res["data"]
    stamp = d.get("mdfcnDt") or d.get("regDt") or ""
    if not force and old_stamp == stamp:
        return True, stamp                  # 변화 없음 — 저장 생략
    meta = nonnull(d)
    # 첨부는 두 필드로 나뉘어 있음 — 둘 다 수집해야 함
    #   txtOtptFileNm/txtFilePathNm     = 공고문 본체 (알맹이!)
    #   linkAtchFileNm/linkAtchFilePathNm = 신청서·양식 등 부속 서류
    # 각각 '@'로 복수 구분
    atts = []
    for k_name, k_path, kind in (("txtOtptFileNm", "txtFilePathNm", "공고문"),
                                 ("linkAtchFileNm", "linkAtchFilePathNm", "첨부")):
        names = [x.strip() for x in (meta.get(k_name) or "").split("@") if x.strip()]
        paths = [x.strip() for x in (meta.get(k_path) or "").split("@") if x.strip()]
        for n, u in zip(names, paths):
            atts.append({"name": n, "url": u, "kind": kind})
    meta["attachments"] = atts
    (out / "b_detail" / f"{pbanc_id}.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return True, stamp


def download_b_attachments(session, out):
    """B형 첨부 다운로드: b_detail/*.json에 기록된 bizinfo URL에서 받아
    b_attach/{pbancId}/ 에 저장. 이미 있는 파일은 건너뜀(재실행 안전)."""
    bdir = out / "b_detail"
    ok = skip = fail = 0
    jfiles = sorted(bdir.glob("*.json"))
    for n, jf in enumerate(jfiles, 1):
        try:
            meta = json.loads(jf.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        atts = meta.get("attachments") or []
        if not atts:
            continue
        adir = out / "b_attach" / jf.stem
        for a in atts:
            name, url = a.get("name"), a.get("url")
            if not url:
                continue
            dest = adir / safe_name(name or url.rsplit("=", 1)[-1])
            if dest.exists() and dest.stat().st_size > 0:
                skip += 1
                continue
            adir.mkdir(parents=True, exist_ok=True)
            try:
                r = session.get(url, timeout=90, headers={
                    "User-Agent": HEADERS["User-Agent"],
                    "Referer": "https://www.bizinfo.go.kr/"})
                if r.status_code == 200 and r.content:
                    dest.write_bytes(r.content)
                    ok += 1
                else:
                    fail += 1
                    print(f"    ! HTTP {r.status_code}: {dest.name}")
            except requests.RequestException as e:
                fail += 1
                print(f"    ! {type(e).__name__}: {dest.name}")
            time.sleep(SLEEP)
        if n % 50 == 0 or n == len(jfiles):
            print(f"  B형 첨부 진행 {n}/{len(jfiles)}공고 (받음 {ok}, 있음 {skip}, 실패 {fail})")
    print(f"  B형 첨부 완료 — 받음 {ok}, 이미있음 {skip}, 실패 {fail}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data")
    ap.add_argument("--limit", type=int, default=0, help="앞 N건만 (테스트)")
    ap.add_argument("--no-attach", action="store_true")
    ap.add_argument("--force", action="store_true", help="증분상태 무시하고 재수집")
    ap.add_argument("--all", action="store_true",
                    help="마감/예정 포함 전체 수집 (기본은 '신청가능'만)")
    args = ap.parse_args()

    out = Path(args.out)
    for sub in ("a_detail", "a_html", "a_attach", "b_detail", "b_attach",
                "c_detail", "d_detail", "d_html", "d_attach"):
        (out / sub).mkdir(parents=True, exist_ok=True)

    state_path = out / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}

    session = requests.Session()
    # 익명 세션 쿠키 확보 (메인 접속)
    try:
        session.get(BASE + "/", headers={"User-Agent": HEADERS["User-Agent"]}, timeout=TIMEOUT)
    except requests.RequestException:
        pass

    print("[1/4] 목록 수집")
    items = fetch_list(session)
    if not args.all:
        before = len(items)
        items = [i for i in items if i.get("aplyPsbltySe") == "신청가능"]
        print(f"  신청가능 필터: {before}건 -> {len(items)}건 (마감/예정 {before - len(items)}건 제외)")
    if args.limit:
        items = items[: args.limit]
    from collections import Counter
    dist = Counter(i.get("pbancGubun") or "?" for i in items)
    print(f"  총 {len(items)}건 — " + ", ".join(
        f"{g}형 {n}" for g, n in sorted(dist.items())) +
        "  (A=공단, B=유관기관, C=대출상품, D=지방정부)")

    with (out / "announcements.jsonl").open("w", encoding="utf-8") as f:
        for it in items:
            f.write(json.dumps(it, ensure_ascii=False) + "\n")

    print("[2/4] 상세 수집")
    ok = skip = fail = 0
    for i, it in enumerate(items, 1):
        key = it["key"]
        old = state.get(key)      # 장부의 옛 도장 (없으면 처음 보는 공고)
        g = it.get("pbancGubun")
        if g in ("A", "D") and it.get("pbancSn"):
            # A=공단 직접공고, D=지방정부사업 — 같은 상세 API(본문 HTML+첨부), 폴더는 분리
            done, stamp = fetch_a_detail(session, it["pbancSn"], out, args.no_attach,
                                         prefix=g.lower(), old_stamp=old, force=args.force)
        elif g == "C" and it.get("pbancSn"):
            # C=대출상품 — 전용 API(구조화 필드)
            done, stamp = fetch_c_detail(session, it["pbancSn"], out,
                                         old_stamp=old, force=args.force)
        elif g == "B" and it.get("pbancId"):
            # B=유관기관(기업마당 연계)
            done, stamp = fetch_b_detail(session, it["pbancId"], out,
                                         old_stamp=old, force=args.force)
        else:
            print(f"  ? 알 수 없는 유형: {it.get('key')} {str(it.get('pbancNm'))[:30]}")
            done, stamp = False, None
        if done:
            if stamp == old and not args.force:
                skip += 1         # 도장 같음 = 내용 그대로
            else:
                ok += 1
            state[key] = stamp
        else:
            fail += 1
        if i % 20 == 0 or i == len(items):
            print(f"  진행 {i}/{len(items)} (신규·변경 {ok}, 변화없음 {skip}, 실패 {fail})")
            state_path.write_text(json.dumps(state, ensure_ascii=False, indent=1),
                                  encoding="utf-8")
        time.sleep(SLEEP)

    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"  상세 완료 — 신규·변경 {ok}, 변화없음 {skip}, 실패 {fail}")

    if not args.no_attach:
        print("[3/4] B형(유관기관) 첨부 다운로드")
        download_b_attachments(session, out)

    print(f"[4/4] 완료 — 출력: {out.resolve()}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # Windows 콘솔 한글 대비
    main()
