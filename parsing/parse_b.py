# -*- coding: utf-8 -*-
"""
[2단계: 파싱] B형(유관기관) 첨부파일 → Upstage Document Parse → 텍스트화
--------------------------------------------------------------------
입력:  ../24_data_pulling/data/b_attach/{sn}/
출력:  ./a/{sn}/{파일명}/raw.json, content.md, content.txt, elements.tsv

선별 규칙 (파싱 전에 적용 — DP 과금 절약):
  R2. 같은 이름의 hwp/pdf 쌍 → PDF만 파싱
  R4. 순수 서식·양식 파일(이름에 서식/양식/신청서 포함, '공고'는 미포함) → 스킵
  R5. 파싱 결과 텍스트가 거의 없으면(이미지 문서) ocr=force로 1회 재시도

실행:
  cd rag/parsing
  python parse_b.py --sn 553      # 공고 1건만
  python parse_b.py --all         # B형 전체 (이미 파싱된 건 건너뜀)
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

import requests

URL = "https://api.upstage.ai/v1/document-digitization"
BASE = Path(__file__).resolve().parent          # rag/parsing
RAG = BASE.parent                                # rag/
ATTACH = RAG / "24_data_pulling/data/b_attach"
OUT = BASE / "b"
PARSABLE = {".pdf", ".hwp", ".hwpx", ".docx", ".pptx", ".xlsx",
            ".png", ".jpg", ".jpeg", ".tiff", ".bmp"}
SLEEP_FILE = 0.8    # 파일 간 대기 (레이트리밋 예방)
RETRY = 4           # 429/5xx 재시도 횟수
RETRY_CODES = {429, 500, 502, 503, 504}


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
        # DP 요청당 50MB 제한 — 초과 파일은 스킵
        group = [g for g in group if g.stat().st_size <= 40 * 1024 * 1024
                 or skipped.append((g.name, f"{g.stat().st_size/1e6:.0f}MB 초과"))]
        if not group:
            continue
        # R4: 순수 서식 (이름에 서식/양식/신청서/신청서류/동의서 — 단 '공고'나 '요령' 포함 시 유지)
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
    """DP 호출 + 429/5xx 재시도(10→20→30초). 재시도 불가 오류는 즉시 반환."""
    last = None
    for attempt in range(RETRY):
        try:
            with open(path, "rb") as f:
                r = requests.post(URL, headers={"Authorization": f"Bearer {key}"},
                                  files={"document": (path.name, f)},
                                  data={"model": "document-parse", "ocr": ocr,
                                        "output_formats": '["html", "markdown", "text"]',
                                        "coordinates": "false"},
                                  timeout=600)
        except requests.RequestException as e:
            last = f"{type(e).__name__}: {e}"
            wait = 10 * (attempt + 1)
            print(f"      {last[:60]} — {wait}초 후 재시도 ({attempt + 1}/{RETRY})")
            time.sleep(wait)
            continue
        if r.status_code == 200 or r.status_code not in RETRY_CODES:
            return r                                   # 성공 or 재시도 무의미(413/415 등)
        last = f"HTTP {r.status_code}"
        wait = 10 * (attempt + 1)
        print(f"      {last} — {wait}초 후 재시도 ({attempt + 1}/{RETRY})")
        time.sleep(wait)
    return None                                        # 재시도 모두 소진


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


def pick_sample(ids, n):
    """기관이 골고루 섞이도록 표본 추출 — 기관별로 돌아가며 1건씩."""
    ann = RAG / "24_data_pulling/data/announcements.jsonl"
    inst = {}
    if ann.exists():
        for line in ann.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            if r.get("pbancId"):
                inst[r["pbancId"]] = r.get("departNm") or "(미상)"
    buckets = {}
    for i in ids:
        buckets.setdefault(inst.get(i, "(미상)"), []).append(i)
    picked, order = [], sorted(buckets, key=lambda k: -len(buckets[k]))
    while len(picked) < n and any(buckets.values()):
        for k in order:
            if buckets[k] and len(picked) < n:
                picked.append(buckets[k].pop(0))
    return picked


FAIL_LOG = None   # main에서 설정


def log_fail(sn, fname, why):
    """실패 목록을 파일로 기록 — 나중에 원인 확인·재시도용."""
    if FAIL_LOG is None:
        return
    FAIL_LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(FAIL_LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps({"sn": sn, "file": fname, "why": why},
                           ensure_ascii=False) + "\n")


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
        if r is None or r.status_code != 200:
            why = "재시도 소진" if r is None else f"HTTP {r.status_code}: {r.text[:200]}"
            print(f"    ! 실패 — {why}")
            log_fail(sn, p.name, why)
            time.sleep(SLEEP_FILE)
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
        time.sleep(SLEEP_FILE)


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--sn", help="공고 ID 1건 (예: PBLN_000000000125537)")
    g.add_argument("--all", action="store_true", help="B형 전체")
    g.add_argument("--sample", type=int, metavar="N",
                   help="표본 N건만 — 기관이 겹치지 않게 골고루 선택")
    ap.add_argument("--force", action="store_true", help="이미 파싱된 것도 다시")
    args = ap.parse_args()

    global FAIL_LOG
    FAIL_LOG = OUT / "_failed.jsonl"
    key = load_key()
    if args.sn:
        targets = [args.sn]
    else:
        targets = sorted(p.name for p in ATTACH.iterdir() if p.is_dir())
        if args.sample:
            targets = pick_sample(targets, args.sample)
            print(f"표본 {len(targets)}건 선택 (기관 분산)\n")
    for sn in targets:
        parse_sn(key, sn, force=args.force)
    if FAIL_LOG.exists():
        lines = [l for l in FAIL_LOG.read_text(encoding="utf-8").splitlines() if l.strip()]
        print(f"\n실패 {len(lines)}건 — 목록: {FAIL_LOG}")
        from collections import Counter
        c = Counter(json.loads(l)["why"].split(":")[0] for l in lines)
        for k, v in c.most_common():
            print(f"   {k}: {v}건")
    print("\n완료. 결과: rag/parsing/b/")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main()
