# -*- coding: utf-8 -*-
"""
Upstage Document Parse 테스트 — 공고 553 (수출지원사업 통합공고)
첨부 2개(같은 공고문의 HWP / PDF)를 각각 DP에 보내서:
  1) HWP를 SaaS가 직접 받아주는지 확인 (파이프라인 설계에 중요)
  2) PDF 파싱 결과(HTML/Markdown/Text + 요소 분류)를 확보 → 청킹 전략 재료

실행: rag/24_data_pulling 폴더에서  python parse_dp_553.py
키: 환경변수 UPSTAGE_API_KEY 또는 ../../text2sql/app/.env 에서 자동 로드
출력: data/dp_test/553/<파일명>/ 아래에 raw.json, content.html, content.md, content.txt, elements.tsv
"""
import json
import os
import re
import sys
from pathlib import Path

import requests

URL = "https://api.upstage.ai/v1/document-digitization"
HERE = Path(__file__).parent
TARGETS = [
    HERE / "data/a_attach/553/2026년도_중소기업_수출지원사업_통합공고.hwp",
    HERE / "data/a_attach/553/2026년도_중소기업_수출지원사업_통합공고.pdf",
]
OUT_BASE = HERE / "data/dp_test/553"


def load_key():
    if os.environ.get("UPSTAGE_API_KEY"):
        return os.environ["UPSTAGE_API_KEY"]
    for envp in (HERE / ".env", HERE / "../../text2sql/app/.env"):
        if envp.exists():
            for line in envp.read_text(encoding="utf-8").splitlines():
                m = re.match(r"\s*UPSTAGE_API_KEY\s*=\s*(.+)\s*$", line)
                if m:
                    return m.group(1).strip().strip('"').strip("'")
    sys.exit("UPSTAGE_API_KEY를 찾을 수 없습니다 (.env 확인)")


def parse_one(key, path: Path):
    print(f"\n=== {path.name} ({path.stat().st_size:,}B) ===")
    outdir = OUT_BASE / path.stem.replace(" ", "_") / path.suffix.lstrip(".")
    outdir.mkdir(parents=True, exist_ok=True)
    with open(path, "rb") as f:
        r = requests.post(
            URL,
            headers={"Authorization": f"Bearer {key}"},
            files={"document": (path.name, f)},
            data={
                "model": "document-parse",
                "output_formats": '["html", "markdown", "text"]',
                "coordinates": "false",
            },
            timeout=300,
        )
    print(f"  HTTP {r.status_code}")
    if r.status_code != 200:
        print("  응답:", r.text[:500])
        (outdir / "error.txt").write_text(r.text, encoding="utf-8")
        return

    d = r.json()
    (outdir / "raw.json").write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    c = d.get("content", {})
    for fmt, ext in (("html", "html"), ("markdown", "md"), ("text", "txt")):
        if c.get(fmt):
            (outdir / f"content.{ext}").write_text(c[fmt], encoding="utf-8")

    els = d.get("elements", [])
    with open(outdir / "elements.tsv", "w", encoding="utf-8") as f:
        f.write("id\tpage\tcategory\ttext_head\n")
        for e in els:
            head = (e.get("content", {}).get("text") or "").replace("\n", " ")[:60]
            f.write(f"{e['id']}\t{e['page']}\t{e['category']}\t{head}\n")

    from collections import Counter
    cats = Counter(e["category"] for e in els)
    print(f"  페이지 {d.get('usage', {}).get('pages')}, 요소 {len(els)}개: "
          + ", ".join(f"{k} {v}" for k, v in cats.most_common()))
    print(f"  저장 → {outdir}")


def main():
    key = load_key()
    for t in TARGETS:
        if not t.exists():
            print(f"! 파일 없음: {t}")
            continue
        try:
            parse_one(key, t)
        except requests.RequestException as e:
            print(f"  ! 요청 실패: {e}")
    print("\n완료. data/dp_test/553 폴더를 확인하세요.")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main()
