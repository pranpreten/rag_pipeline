# -*- coding: utf-8 -*-
"""
소상공인24 API 응답 확인용 — 요청 보내고 받은 그대로 보여준다

  python api_test.py list                      목록 (앞 2건)
  python api_test.py a 821                     A형 상세  (D형도 같은 API)
  python api_test.py b PBLN_000000000125890    B형 상세
  python api_test.py c 1                       C형 상세 (대출상품)
  python api_test.py file 821                  A형 첨부 목록

* 긴 값(본문 HTML 등)은 300자까지만 표시
* null·빈 값은 이름만 따로 모아서 표시
"""
import json
import sys

import requests

BASE = "https://www.sbiz24.kr"
H = {"Content-Type": "application/json", "Accept": "application/json",
     "Origin-Method": "GET",                    # 필수! 없으면 500
     "User-Agent": "Mozilla/5.0"}

LIST_SEARCH = {"aplySeYn": "N", "pbancNm": "", "rcrtTypeCdNmList": [],
               "regionNmList": [], "departNmList": [], "tpbizCdList": [],
               "bhis": {"from": None, "to": None},
               "wrkr": {"from": None, "to": None},
               "sls": {"from": None, "to": None}}


def short(v, limit=300):
    if isinstance(v, str) and len(v) > limit:
        return v[:limit].replace("\n", " ") + f" …(전체 {len(v):,}자)"
    return v


def dump(row, i):
    empty = [k for k, v in row.items() if v in (None, "", [], {})]
    filled = {k: v for k, v in row.items() if k not in empty}
    print(f"[{i}] 필드 {len(row)}개  —  값 있음 {len(filled)} / 빈 값 {len(empty)}")
    for k, v in filled.items():
        print(f"     {k:28} {short(v)!r}")
    if empty:
        print(f"\n     빈 값 {len(empty)}개: " + ", ".join(empty))
    print()


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return
    what = sys.argv[1]
    arg = sys.argv[2] if len(sys.argv) > 2 else None

    if what == "list":
        path = "/api/combinePbanc/list"
        body = {"sortModel": [], "search": LIST_SEARCH, "paging": True,
                "startRow": 0, "endRow": 2}
    elif what in ("a", "d"):
        path, body = f"/api/pbanc/{arg}", {}
    elif what == "b":
        path, body = f"/api/exltdPbanc/{arg}", {}
    elif what == "c":
        path, body = f"/api/loanProduct/{arg}", {}
    elif what == "file":
        path = "/api/cmmn/file"
        body = {"search": {"groupId": f"pbancdoc-{arg}",
                           "tmprStrgYn": "N", "delYn": False}}
    else:
        print(__doc__)
        return

    print(f"POST {BASE}{path}")
    print(f"body {json.dumps(body, ensure_ascii=False)[:180]}")
    print("=" * 76)

    r = requests.post(BASE + path, headers=H, json=body, timeout=30)
    print(f"HTTP {r.status_code}   응답 {len(r.content):,} bytes")
    print("=" * 76)
    if r.status_code != 200:
        print(r.text[:800])
        return

    res = r.json()
    print("응답 껍데기 키:", list(res), f"   result={res.get('result')}")
    d = res.get("data")
    if isinstance(d, dict):
        print("data 안의 키:", list(d))
        d = d.get("default", d)
    if isinstance(d, dict) and "list" in d:                 # 목록·파일목록 응답
        print(f"total={d.get('total')}  list={len(d['list'])}건")
        d = d["list"]
    print("-" * 76)

    rows = [d] if isinstance(d, dict) else (d if isinstance(d, list) else [])
    if not rows:
        print(json.dumps(d, ensure_ascii=False, indent=1)[:1500])
        return
    for i, row in enumerate(rows):
        if isinstance(row, dict):
            dump(row, i)
        else:
            print(f"[{i}] {row!r}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")   # Windows 콘솔 한글
    main()
