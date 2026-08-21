# -*- coding: utf-8 -*-
"""
[2단계: 파싱] D형(지방정부) 첨부파일 → Upstage Document Parse → 텍스트화
--------------------------------------------------------------------
입력:  ../24_data_pulling/data/d_attach/{sn}/
출력:  ./d/{sn}/{파일명}/raw.json, content.md, content.txt, elements.tsv

A형과 동일한 구조(공단 pbanc API 계열)라 parse_a.py를 그대로 이식.
선별 규칙 (파싱 전에 적용 — DP 과금 절약):
  R2. 같은 이름의 hwp/pdf 쌍 → PDF만 파싱
  R4. 순수 서식·양식 파일(이름에 서식/양식/신청서 포함, '공고'는 미포함) → 스킵
  R5. 파싱 결과 텍스트가 거의 없으면(이미지 문서) ocr=force로 1회 재시도

실행:
  cd rag/parsing
  python parse_d.py --sn 637      # 공고 1건만
  python parse_d.py --all         # D형 전체 (이미 파싱된 건 건너뜀)
"""
import argparse
import json
import re
import sys
from pathlib import Path

import requests

URL = "https://api.upstage.ai/v1/document-digitization"
BASE = Path(__file__).resolve().parent          # rag/parsing
RAG = BASE.parent                                # rag/
ATTACH = RAG / "24_data_pulling/data/d_attach"
OUT = BASE / "d"
PARSABLE = {".pdf", ".hwp", ".hwpx", ".docx", ".pptx", ".xlsx",
            ".png", ".jpg", ".jpeg", ".tiff", ".bmp"}


def load_key():
    import os
    if os.environ.get("UPSTAGE_API_KEY"):
        return os.environ["UPSTAGE_API_KEY"]
    for envp in (BASE / ".env", RAG.parent / "text2sql/app/.env"):
        if envp.exists():
            for line in envp.read_text(encoding="utf-8").splitlines():
                m = re.match(r"\s*UPSTAGE_API_KEY\s*=\s*(.+)\s*$", line)
                if m:
                    return m.group(1).strip().strip('"').strip("'")
    sys.exit("UPSTAGE_API_KEY를 찾을 수 없습니다 (.env 확인)")


def select_files(sn_dir: Path):
    """파싱 대상 선별: R2(쌍 중복), R4(순수 서식) 적용."""
    files = [p for p in sn_dir.iterdir()
             if p.is_file() and p.name != "_files.json" and p.suffix.lower() in PARSABLE]
    picked, skipped = [], []
    stems = {}
    for p in files:
        stems.setdefault(p.stem, []).append(p)
    for stem, group in stems.items():
        # R4: 순수 서식 (이름에 서식/양식/신청서 — 단 '공고'나 '요령' 포함 시 유지)
        if re.search(r"서식|양식|신청서", stem) and not re.search(r"공고|요령|안내", stem):
            skipped.append((group[0].name, "순수 서식"))
            continue
        # R2: hwp/pdf 쌍이면 pdf 우선
        exts = {p.suffix.lower(): p for p in group}
        if ".pdf" in exts:
            picked.append(exts[".pdf"])
            for e, p in exts.items():
                if e != ".pdf":
                    skipped.append((p.name, "PDF 쌍 존재"))
        else:
            picked.extend(group)
    return picked, skipped


def call_dp(key, path: Path, ocr="auto"):
    with open(path, "rb") as f:
        r = requests.post(URL, headers={"Authorization": f"Bearer {key}"},
                          files={"document": (path.name, f)},
                          data={"model": "document-parse", "ocr": ocr,
                                "output_formats": '["html", "markdown", "text"]',
                                "coordinates": "false"},
                          timeout=600)
    return r


def save_result(d: dict, outdir: Path):
    outdir.mkdir(parents=True, exist_ok=True)
    (outdir / "raw.json").write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    c = d.get("content", {})
    for fmt, ext in (("markdown", "md"), ("text", "txt")):
        if c.get(fmt):
            (outdir / f"content.{ext}").write_text(c[fmt], encoding="utf-8")
    with open(outdir / "elements.tsv", "w", encoding="utf-8") as f:
        f.write("id\tpage\tcategory\ttext_head\n")
        for e in d.get("elements", []):
            head = (e.get("content", {}).get("text") or "").replace("\n", " ")[:60]
            f.write(f"{e['id']}\t{e['page']}\t{e['category']}\t{head}\n")


def parse_sn(key, sn: str, force=False):
    sn_dir = ATTACH / sn
    if not sn_dir.is_dir():
        print(f"[{sn}] 첨부 없음 — 파싱 단계 해당사항 없음")
        return
    picked, skipped = select_files(sn_dir)
    print(f"[{sn}] 대상 {len(picked)}개 / 스킵 {len(skipped)}개")
    for name, why in skipped:
        print(f"    스킵({why}): {name}")
    for p in picked:
        outdir = OUT / sn / p.name
        if (outdir / "raw.json").exists() and not force:
            print(f"    이미 파싱됨: {p.name}")
            continue
        print(f"    DP 파싱: {p.name} ({p.stat().st_size:,}B)")
        r = call_dp(key, p)
        if r.status_code != 200:
            print(f"    ! HTTP {r.status_code}: {r.text[:200]}")
            continue
        d = r.json()
        text_len = len((d.get("content", {}).get("text") or "").strip())
        # R5: 텍스트가 거의 없으면 이미지 문서로 보고 OCR 강제 재시도
        if text_len < 100:
            print(f"    텍스트 {text_len}자 → 이미지 문서 의심, ocr=force 재시도")
            r2 = call_dp(key, p, ocr="force")
            if r2.status_code == 200:
                d2 = r2.json()
                if len((d2.get("content", {}).get("text") or "").strip()) > text_len:
                    d = d2
        save_result(d, outdir)
        pages = d.get("usage", {}).get("pages")
        print(f"    저장 완료 — {pages}페이지, 요소 {len(d.get('elements', []))}개")


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--sn", help="공고번호 1건 (예: 637)")
    g.add_argument("--all", action="store_true", help="D형 전체")
    ap.add_argument("--force", action="store_true", help="이미 파싱된 것도 다시")
    args = ap.parse_args()

    key = load_key()
    targets = [args.sn] if args.sn else sorted(p.name for p in ATTACH.iterdir() if p.is_dir())
    for sn in targets:
        parse_sn(key, sn, force=args.force)
    print("\n완료. 결과: rag/parsing/d/")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main()
