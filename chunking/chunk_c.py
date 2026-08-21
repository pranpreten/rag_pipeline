# -*- coding: utf-8 -*-
"""
[3단계: 청킹] C형(대출상품) — 템플릿 렌더링 방식
--------------------------------------------------------------------
입력:  ../24_data_pulling/data/c_detail/{sn}.json
출력:  ./out/c/chunks_C{sn}.jsonl   (상품 1건 = 청크 1개)

C형은 본문·첨부가 없고 구조화 필드 ~30개가 전부라서
"자르기"가 아니라 "필드 → 문장 조립(템플릿)"으로 청크를 만든다.
  - 실측: 상품 1건 전체 필드 글자수 최소 166 / 중앙 380 / 최대 1,136자
    → 항상 LIMIT(1200자) 안 → 상품 1건 = 청크 1개 확정
  - 값 규칙: "-"·빈 값 = 정보 없음 → 그 줄 생략 / "없음" = 유의미한 답 → 유지
  - 라벨·단위는 소상공인24 상세화면 표기를 그대로 따름
    (대출한도(만원), 금리(%), 총대출기간(년) — 값에 단위를 붙이지 않고 라벨에 박음)

실행:
  cd rag/chunking
  python chunk_c.py --sn 391      # 상품 1건만
  python chunk_c.py --all         # C형 전체
"""
import argparse
import json
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent           # rag/chunking
RAG = BASE.parent
DATA = RAG / "24_data_pulling/data"
OUT = BASE / "out/c"


def val(meta, key):
    """필드값 정리: '-'·빈 값은 None(→줄 생략), '없음'은 그대로 유지."""
    v = str(meta.get(key) or "").strip()
    return v if v and v != "-" else None


def line(label, v):
    """'라벨: 값' 한 줄. 값이 None이면 빈 문자열(생략)."""
    return f"{label}: {v}" if v else ""


def build_header(sn, meta):
    """메타헤더 — 모든 청크(=1개) 맨 앞 한 줄. B형과 같은 형식."""
    parts = [f"대출상품 C:{sn}",
             val(meta, "fncGdsNm") or "",
             f"제공: {val(meta, 'pvsnInstNm')}" if val(meta, "pvsnInstNm") else "",
             f"취급: {val(meta, 'trmtInstNm')}" if val(meta, "trmtInstNm") else "",
             f"대상: {val(meta, 'trgtCn')}" if val(meta, "trgtCn") else "",
             f"용도: {val(meta, 'useUsgVl')}" if val(meta, "useUsgVl") else "",
             f"지역: {val(meta, 'srvcPvsnRgnVl')}" if val(meta, "srvcPvsnRgnVl") else ""]
    return "[" + " | ".join(p for p in parts if p) + "]"


def render_period(meta):
    """총대출기간 — 화면처럼 상환/거치를 조합: '3(상환 3 / 거치 1)'."""
    total = val(meta, "totalLoanPdCn")
    rpmt = val(meta, "maxRpmtPdCn")       # 최대상환기간
    pstm = val(meta, "maxRpmtPstmPdVl")   # 최대거치기간
    if not total:
        return None
    sub = " / ".join(s for s in (f"상환 {rpmt}" if rpmt else "",
                                 f"거치 {pstm}" if pstm else "") if s)
    return f"{total} ({sub})" if sub else total


def render_ir(meta):
    """금리 — 화면처럼 금리구분을 괄호로: '2.0~3.5(고정금리)'."""
    ir = val(meta, "irVl")
    typ = val(meta, "irTypeVl")
    if not ir:
        return None
    return f"{ir}({typ})" if typ else ir


# 섹션별 템플릿: (섹션제목, [(화면 라벨, 렌더러)])
# 렌더러는 필드 키(str) 또는 조합 함수
SECTIONS = [
    ("상품개요", [
        ("금리(%)", render_ir),
        ("대출한도(만원)", "loanLimitVl"),
        ("운영기한", "gdsOperPdCn"),
    ]),
    ("지원대상요건", [
        ("대상", "trgtCn"),
        ("지원대상 상세조건", "sprtTrgtDtlCndCn"),
        ("소득기준", "earnInfoCn"),
        ("신용조건", "crdtScrCn"),
        ("연령대", "ageVl"),
        ("서비스제공지역", "srvcPvsnRgnVl"),
        ("특이사항", "excptnMttr"),
    ]),
    ("대출조건", [
        ("용도", "useUsgVl"),
        ("상환방법", "rpmtMthdCn"),
        ("총대출기간(년)", render_period),
        ("중도상환수수료", "mdwRpmtFeeCn"),
        ("대출부대비용", "loanIntCstCn"),
        ("연체이자율(%)", "odIntRtVl"),
        ("우대/가산금리 조건", "pfIrCndCn"),
        ("기타 참고사항", "etcRfrncMttrCn"),
    ]),
    ("신청·문의", [
        ("신청(가입)방법", "joinMthdCn"),
        ("취급기관", "trmtInstNm"),
        ("제공기관", "pvsnInstNm"),
        ("문의처", "rfrnMttr"),
        ("관련사이트", "rltnSiteAddr"),
    ]),
]


def chunk_sn(sn):
    fpath = DATA / f"c_detail/{sn}.json"
    if not fpath.exists():
        print(f"[C:{sn}] c_detail 없음 — 건너뜀")
        return 0
    meta = json.loads(fpath.read_text(encoding="utf-8"))
    header = build_header(sn, meta)

    body = []
    for title, fields in SECTIONS:
        lines = []
        for label, ren in fields:
            v = ren(meta) if callable(ren) else val(meta, ren)
            if v:
                lines.append(f"{label}: {v}")
        if lines:                          # 섹션에 남은 줄이 없으면 섹션째 생략
            body.append(f"({title})\n" + "\n".join(lines))

    text = header + "\n" + "\n".join(body)
    OUT.mkdir(parents=True, exist_ok=True)
    rec = {"doc_key": f"C:{sn}", "chunk_index": 0, "source": "상품",
           "section": "", "n_chars": len(text), "text": text}
    (OUT / f"chunks_C{sn}.jsonl").write_text(
        json.dumps(rec, ensure_ascii=False) + "\n", encoding="utf-8")
    name = (val(meta, "fncGdsNm") or "")[:36]
    print(f"[C:{sn}] {name} — 청크 1개 ({len(text):,}자)")
    return 1


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--sn", help="상품 1건 (예: 391)")
    g.add_argument("--all", action="store_true", help="C형 전체")
    args = ap.parse_args()
    if args.sn:
        chunk_sn(args.sn)
    else:
        total = 0
        for p in sorted((DATA / "c_detail").glob("*.json"),
                        key=lambda p: int(p.stem) if p.stem.isdigit() else 0):
            total += chunk_sn(p.stem)
        print(f"\n전체 완료 — 총 {total}개 청크")
    print("결과: rag/chunking/out/c/")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main()
