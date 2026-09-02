# -*- coding: utf-8 -*-
"""
[검색 테스트] 하이브리드 검색 미니 구현 — 벡터 + trigram + RRF
------------------------------------------------------------------------------
질문 하나를 받아 세 단계를 수행하고 결과를 나란히 보여준다:
  ① 벡터 차선  : 질문 → solar-embedding-2-query → 코사인 Top-K (HNSW)
  ② trigram 차선: 질문 원문 그대로 similarity() Top-K (GIN)
  ③ RRF 결합   : 두 순위표를 등수 기반으로 합산 → 최종 Top-N

검색기(에코아이티 담당)의 미니어처 — 우리 적재 품질을 미리 재보는 용도.

실행:
  cd rag/embed_load
  python search_test.py --q "해외 전시회 참가 지원사업 있어?"
  python search_test.py --q "울산에서 월세 지원되는 거 있나?" --topn 5
"""
import argparse
import re
import sys
from pathlib import Path

import psycopg2
import requests

BASE = Path(__file__).resolve().parent
RAG = BASE.parent

EMB_URLS = ["https://api.upstage.ai/v1/embeddings",
            "https://api.upstage.ai/v1/solar/embeddings"]
EMB_MODEL = "solar-embedding-2-query"     # ★ 질문은 -query (적재 때 -passage와 짝)
DB = dict(host="localhost", port=5433, dbname="postgres",
          user="postgres", password="postgres")

TOPK = 20    # 차선별로 뽑는 후보 수
RRF_K = 60   # RRF 상수 (표준값)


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


def embed_query(key, q):
    for url in EMB_URLS:
        r = requests.post(url, headers={"Authorization": f"Bearer {key}"},
                          json={"model": EMB_MODEL, "input": [q]}, timeout=60)
        if r.status_code == 200:
            return r.json()["data"][0]["embedding"]
    sys.exit(f"질문 임베딩 실패: HTTP {r.status_code} {r.text[:200]}")


def vector_lane(cur, vec, topk=TOPK):
    """① 벡터 차선 — 코사인 거리 오름차순 (embedding <=> 질문벡터)."""
    cur.execute("""
        SELECT c.chunk_id, c.document_id, d.title, c.chunk_meta->>'source',
               c.chunk_meta->>'section', 1 - (c.embedding <=> %s::vector) AS cos_sim
        FROM rag.chunk c JOIN rag.document d USING (document_id)
        WHERE NOT c.expired
        ORDER BY c.embedding <=> %s::vector
        LIMIT %s
    """, (vec, vec, topk))
    return cur.fetchall()


def trigram_lane(cur, q, topk=TOPK):
    """② trigram 차선 — 글자 조각 겹침 비율 내림차순."""
    cur.execute("""
        SELECT c.chunk_id, c.document_id, d.title, c.chunk_meta->>'source',
               c.chunk_meta->>'section', similarity(c.chunk_text, %s) AS trgm_sim
        FROM rag.chunk c JOIN rag.document d USING (document_id)
        WHERE NOT c.expired
        ORDER BY similarity(c.chunk_text, %s) DESC
        LIMIT %s
    """, (q, q, topk))
    return cur.fetchall()


def rrf(vec_rows, trgm_rows, k=RRF_K):
    """③ RRF — 각 순위표의 등수를 1/(k+등수)로 점수화해 합산."""
    scores, info = {}, {}
    for rank, row in enumerate(vec_rows, 1):
        cid = row[0]
        scores[cid] = scores.get(cid, 0) + 1 / (k + rank)
        info.setdefault(cid, {"row": row})["v_rank"] = rank
    for rank, row in enumerate(trgm_rows, 1):
        cid = row[0]
        scores[cid] = scores.get(cid, 0) + 1 / (k + rank)
        info.setdefault(cid, {"row": row})["t_rank"] = rank
    merged = sorted(scores.items(), key=lambda x: -x[1])
    return [(cid, s, info[cid]) for cid, s in merged]


def show(title, rows, score_name):
    print(f"\n─── {title} " + "─" * (46 - len(title)))
    for i, r in enumerate(rows[:10], 1):
        cid, doc, t, src, sec, score = r
        sec = f" > {sec}" if sec else ""
        print(f"{i:2}. [{score:.3f}] {t[:34]}")
        print(f"      {cid}  ({src or ''}{sec})"[:78])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--q", required=True, help="검색 질문")
    ap.add_argument("--topn", type=int, default=5, help="최종 결과 수")
    args = ap.parse_args()

    key = load_key()
    print(f"질문: {args.q}\n질문 임베딩 중({EMB_MODEL})...")
    vec = "[" + ",".join(f"{x:.6f}" for x in embed_query(key, args.q)) + "]"

    conn = psycopg2.connect(**DB)
    try:
        with conn.cursor() as cur:
            v = vector_lane(cur, vec)
            t = trigram_lane(cur, args.q)
    finally:
        conn.close()

    show("① 벡터 차선 (코사인 유사도)", v, "cos")
    show("② trigram 차선 (조각 겹침)", t, "trgm")

    print(f"\n═══ ③ RRF 최종 Top-{args.topn} " + "═" * 40)
    for i, (cid, score, x) in enumerate(rrf(v, t)[:args.topn], 1):
        _, doc, title, src, sec, _ = x["row"]
        vr = x.get("v_rank", "-")
        tr = x.get("t_rank", "-")
        sec = f" > {sec}" if sec else ""
        print(f"{i}. {title[:38]}")
        print(f"   {doc}  (벡터 {vr}위 / trigram {tr}위)  출처: {src or ''}{sec}"[:80])


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main()
