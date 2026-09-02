# -*- coding: utf-8 -*-
"""
[검색 평가 배치] 질문 10개 × 하이브리드 검색 → 결과를 eval_results.json으로 저장
------------------------------------------------------------------------------
search_test.py와 같은 로직(벡터 + trigram + RRF)을 질문 목록에 반복 적용.
결과 파일은 rag/embed_load/eval_results.json — 보고서 생성용 원본.

실행:
  cd rag/embed_load
  python eval_search.py
"""
import json
import re
import sys
from pathlib import Path

import psycopg2
import requests

BASE = Path(__file__).resolve().parent
RAG = BASE.parent

EMB_URLS = ["https://api.upstage.ai/v1/embeddings",
            "https://api.upstage.ai/v1/solar/embeddings"]
EMB_MODEL = "solar-embedding-2-query"
DB = dict(host="localhost", port=5433, dbname="postgres",
          user="postgres", password="postgres")
TOPK = 10     # 차선별 후보 수
TOPN = 5      # 최종 결과 수
RRF_K = 60

# 질문 10개 — 유형(A/B/C/D)과 차선 특성(의미 갭·고유명사·지역조합)이 골고루
QUESTIONS = [
    ("Q01", "해외 전시회 참가비 지원해주는 사업 있어?",        "B형 주제 검색"),
    ("Q02", "울산에서 월세 지원받을 수 있는 거 있나?",          "의미 갭 (월세→임차료, D형)"),
    ("Q03", "소상공인 보증료 지원 사업 알려줘",                 "B형 직접 매칭"),
    ("Q04", "새희망홀씨 대출 조건이 뭐야?",                     "고유명사 (C형, trigram 우위 예상)"),
    ("Q05", "부산에서 소상공인 경영 컨설팅 받을 수 있는 곳",    "지역+주제 조합 (B형)"),
    ("Q06", "라이브커머스 판매방송 도와주는 사업 있나?",        "B형 신조어 주제"),
    ("Q07", "전세사기 당한 사람 대출 지원되는 거 있어?",        "C형 특수 대상"),
    ("Q08", "장애인 창업하면 지원받을 수 있는 사업",            "B형 대상 검색"),
    ("Q09", "폐업하고 다시 시작하는 소상공인 도와주는 제도",    "의미 갭 (재기→재도전/희망리턴, A·C형)"),
    ("Q10", "출산한 소상공인한테 주는 지원금 있어?",            "D형 (충북 출산 지원)"),
]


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


def row_dict(r):
    return {"chunk_id": r[0], "document_id": r[1], "title": r[2],
            "source": r[3] or "", "section": r[4] or "", "score": round(float(r[5]), 4)}


def lanes(cur, vec, q):
    cur.execute("""
        SELECT c.chunk_id, c.document_id, d.title, c.chunk_meta->>'source',
               c.chunk_meta->>'section', 1 - (c.embedding <=> %s::vector)
        FROM rag.chunk c JOIN rag.document d USING (document_id)
        WHERE NOT c.expired
        ORDER BY c.embedding <=> %s::vector LIMIT %s
    """, (vec, vec, TOPK))
    v = [row_dict(r) for r in cur.fetchall()]
    cur.execute("""
        SELECT c.chunk_id, c.document_id, d.title, c.chunk_meta->>'source',
               c.chunk_meta->>'section', similarity(c.chunk_text, %s)
        FROM rag.chunk c JOIN rag.document d USING (document_id)
        WHERE NOT c.expired
        ORDER BY similarity(c.chunk_text, %s) DESC LIMIT %s
    """, (q, q, TOPK))
    t = [row_dict(r) for r in cur.fetchall()]
    return v, t


def rrf(v, t):
    scores, info = {}, {}
    for rank, row in enumerate(v, 1):
        cid = row["chunk_id"]
        scores[cid] = scores.get(cid, 0) + 1 / (RRF_K + rank)
        info.setdefault(cid, dict(row))["v_rank"] = rank
    for rank, row in enumerate(t, 1):
        cid = row["chunk_id"]
        scores[cid] = scores.get(cid, 0) + 1 / (RRF_K + rank)
        info.setdefault(cid, dict(row))["t_rank"] = rank
    out = []
    for cid, s in sorted(scores.items(), key=lambda x: -x[1])[:TOPN]:
        d = info[cid]
        d["rrf"] = round(s, 5)
        out.append(d)
    return out


def main():
    key = load_key()
    conn = psycopg2.connect(**DB)
    results = []
    try:
        with conn.cursor() as cur:
            for qid, q, note in QUESTIONS:
                print(f"{qid}: {q}")
                vec = "[" + ",".join(f"{x:.6f}" for x in embed_query(key, q)) + "]"
                v, t = lanes(cur, vec, q)
                top = rrf(v, t)
                results.append({"qid": qid, "question": q, "note": note,
                                "vector_top": v, "trigram_top": t, "final_top5": top})
                print(f"     1위: {top[0]['title'][:40]}" if top else "     결과 없음")
    finally:
        conn.close()
    out = BASE / "eval_results.json"
    out.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n저장: {out}  (질문 {len(results)}개)")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main()
