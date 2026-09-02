# -*- coding: utf-8 -*-
"""
[4단계: 임베딩·적재] B형 청크 → solar-embedding-2-passage → rag.document/chunk
------------------------------------------------------------------------------
입력:  ../24_data_pulling/data/b_detail/{id}.json   (→ document 행)
       ../chunking/out/b/chunks_B{id}.jsonl          (→ chunk 행들)
출력:  DB (localhost:5433/postgres · ParadeDB, rag.document 1행 + rag.chunk N행)

실행:
  cd rag/embed_load
  python embed_load_b.py --sn PBLN_000000000125537
  python embed_load_b.py --all
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

import psycopg2
from psycopg2.extras import execute_values
import requests

BASE = Path(__file__).resolve().parent            # rag/embed_load
RAG = BASE.parent
DATA = RAG / "24_data_pulling/data"
CHUNKS = RAG / "chunking/out/b"
STATE = RAG / "24_data_pulling/data/state.json"   # 수집 도장 장부 (document_id → 수정일시)
PARSED = RAG / "parsing/b"          # 첨부 파싱 결과 (--parsed-only 판정용)

EMB_URLS = ["https://api.upstage.ai/v1/embeddings",
            "https://api.upstage.ai/v1/solar/embeddings"]  # 구버전 경로 폴백
EMB_MODEL = "solar-embedding-2-passage"   # 적재는 passage (질문 검색은 -query)
DB = dict(host="localhost", port=5433, dbname="postgres",
          user="postgres", password="postgres")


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


BATCH = 32          # 임베딩 API 1회 호출당 청크 수
SLEEP_BATCH = 0.6   # 배치 간 대기 (레이트리밋 예방)
RETRY = 5           # 429/5xx 재시도 횟수


def embed_passages(key, texts):
    """청크 텍스트 → 벡터. 429(레이트리밋) 만나면 점점 길게 기다렸다 재시도."""
    vectors = []
    for i in range(0, len(texts), BATCH):
        part = texts[i:i + BATCH]
        got = None
        for attempt in range(RETRY):
            last_err = None
            for url in EMB_URLS:
                try:
                    r = requests.post(url,
                                      headers={"Authorization": f"Bearer {key}",
                                               "Content-Type": "application/json"},
                                      json={"model": EMB_MODEL, "input": part}, timeout=180)
                except requests.RequestException as e:
                    last_err = f"{type(e).__name__}"
                    continue
                if r.status_code == 200:
                    data = sorted(r.json()["data"], key=lambda d: d["index"])
                    got = [d["embedding"] for d in data]
                    break
                last_err = f"HTTP {r.status_code}"
                if r.status_code in (429, 500, 502, 503, 504):
                    break          # 재시도 대상 → 폴백 URL 시도 없이 대기
            if got is not None:
                break
            wait = 10 * (attempt + 1)   # 10, 20, 30, 40초
            print(f"      {last_err} — {wait}초 대기 후 재시도 ({attempt + 1}/{RETRY})")
            time.sleep(wait)
        if got is None:
            raise RuntimeError(f"임베딩 실패 (배치 {i}~, {last_err})")
        vectors.extend(got)
        time.sleep(SLEEP_BATCH)
    return vectors


def load_one(sn, key, conn, stamps, force=False):
    """공고 1건: 청크 읽기 → 임베딩 → document 1행 + chunk N행 적재.
    이미 청크가 적재돼 있으면 건너뜀(이어받기). force=True면 교체."""
    doc_id = f"B:{sn}"
    stamp = stamps.get(doc_id)          # 이번 수집본의 도장(수정일시)
    if not force:
        with conn.cursor() as cur:
            cur.execute("""SELECT (SELECT count(*) FROM rag.chunk WHERE document_id = %s),
                                  (SELECT doc_meta->>'수집도장' FROM rag.document WHERE document_id = %s)""",
                        (doc_id, doc_id))
            n_db, db_stamp = cur.fetchone()
        if n_db:
            if db_stamp == stamp or not stamp:          # 도장 같음(또는 도장 정보 없음) → 기존 동작
                print(f"[{doc_id}] 이미 적재됨 — 건너뜀")
                return 0
            if db_stamp is None:                        # 이행기: 옛 적재분엔 도장이 없음 → 기록만
                with conn, conn.cursor() as cur:
                    cur.execute("""UPDATE rag.document
                                   SET doc_meta = doc_meta || jsonb_build_object('수집도장', %s)
                                   WHERE document_id = %s""", (stamp, doc_id))
                print(f"[{doc_id}] 이미 적재됨 — 도장 기록만")
                return 0
            print(f"[{doc_id}] 수집 도장 변경({db_stamp} → {stamp}) — 자동 교체")
            force = True
    meta = json.loads((DATA / f"b_detail/{sn}.json").read_text(encoding="utf-8"))
    cpath = CHUNKS / f"chunks_B{sn}.jsonl"
    if not cpath.exists():
        print(f"[B:{sn}] 청크 파일 없음 — 건너뜀")
        return 0
    chunks = [json.loads(l) for l in cpath.read_text(encoding="utf-8").splitlines() if l.strip()]
    if not chunks:
        print(f"[B:{sn}] 청크 0개 — 건너뜀")
        return 0
    print(f"[B:{sn}] {meta.get('linkPbancNm', '')[:36]} — 청크 {len(chunks)}개 임베딩 중...")
    vectors = embed_passages(key, [c["text"] for c in chunks])

    # B형 신청기간은 "2026-08-18 ~ 2026-08-25" 또는 "예산 소진시까지" 같은 문자열
    period = str(meta.get("aplyPdEndKornNm") or "")
    m = re.search(r"(\d{4}-\d{2}-\d{2})\s*~\s*(\d{4}-\d{2}-\d{2})", period)
    doc_meta = {"소관기관": meta.get("jrsdInstNm"), "수행기관": meta.get("linkFlfmtInstNm"),
                "대상": meta.get("sprtTrgtNm"),
                "분야_대": meta.get("sprtFldLclsfNm"), "분야_중": meta.get("sprtFldMclsfNm"),
                "접수기간": period or None,
                "접수시작": m.group(1) if m else None,
                "마감일": m.group(2) if m else None,      # 날짜형일 때만 (만료 배치용)
                "신청방법": re.sub(r"<[^>]+>", " ", str(meta.get("bizAplyMthdExpln") or "")).strip() or None,
                "문의처": meta.get("enqrNm"),
                "원문URL": meta.get("pbancUrlAddr"),
                "dp_원본": f"parsing/b/{sn}/"}
    doc_meta = {k: v for k, v in doc_meta.items() if v}

    if stamp:
        doc_meta["수집도장"] = stamp

    with conn, conn.cursor() as cur:
        if force:                                        # 교체: 옛 청크 삭제 + version+1
            cur.execute("SELECT rag.replace_document(%s)", (doc_id,))
        cur.execute("""
            INSERT INTO rag.document (document_id, domain, title, source_url, doc_meta, raw_json)
            VALUES (%s, 'notice', %s, %s, %s, %s)
            ON CONFLICT (document_id) DO UPDATE
            SET title = EXCLUDED.title, source_url = EXCLUDED.source_url,
                doc_meta = EXCLUDED.doc_meta, raw_json = EXCLUDED.raw_json,
                updated_at = now()
        """, (doc_id, meta.get("linkPbancNm"),
              f"https://www.sbiz24.kr/#/extldPbanc/{sn}", json.dumps(doc_meta, ensure_ascii=False),
              json.dumps(meta, ensure_ascii=False)
              ))
        rows = [(f"B{sn}_c{c['chunk_index']:03d}", doc_id, c["chunk_index"],
                 c["text"],
                 json.dumps({"source": c["source"], "section": c["section"]}, ensure_ascii=False),
                 "[" + ",".join(f"{x:.6f}" for x in v) + "]")
                for c, v in zip(chunks, vectors)]
        execute_values(cur, """
            INSERT INTO rag.chunk
              (chunk_id, document_id, chunk_index, chunk_text, chunk_meta, domain, embedding)
            VALUES %s
        """, rows, template="(%s, %s, %s, %s, %s, 'notice', %s::vector)", page_size=200)
    print(f"    → 적재 {len(rows)}행")
    return len(rows)


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--sn", help="공고 1건")
    g.add_argument("--all", action="store_true", help="B형 전체")
    ap.add_argument("--force", action="store_true", help="이미 적재된 문서도 재임베딩·교체")
    ap.add_argument("--parsed-only", action="store_true",
                    help="첨부 파싱이 끝난 공고만 적재 (개요만 있는 공고 제외)")
    args = ap.parse_args()

    if args.sn:
        targets = [args.sn]
    else:
        targets = sorted(re.search(r"chunks_B(.+)\.jsonl", p.name).group(1)
                         for p in CHUNKS.glob("chunks_B*.jsonl"))
    if args.parsed_only:
        before = len(targets)
        targets = [t for t in targets
                   if (PARSED / t).is_dir() and any((PARSED / t).glob("*/raw.json"))]
        print(f"--parsed-only: {before}건 -> {len(targets)}건 "
              f"(첨부 파싱 안 된 {before - len(targets)}건 제외)")
    print(f"대상 공고 {len(targets)}건\n")

    key = load_key()
    conn = psycopg2.connect(**DB)
    stamps = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    total, failed = 0, []
    try:
        for sn in targets:
            try:
                total += load_one(sn, key, conn, stamps, force=args.force)
            except Exception as e:
                conn.rollback()
                failed.append((sn, str(e)[:120]))
                print(f"    ! 실패: {e}")
        with conn, conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM rag.document")
            nd = cur.fetchone()[0]
            cur.execute("SELECT count(*) FROM rag.chunk")
            nc = cur.fetchone()[0]
    finally:
        conn.close()
    print(f"\n완료 — 이번 적재 {total}행 / 실패 {len(failed)}건")
    for sn, e in failed:
        print(f"  실패 B:{sn} — {e}")
    print(f"DB 현재 상태: rag.document {nd}행, rag.chunk {nc}행")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main()
