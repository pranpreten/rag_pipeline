"""검색 품질 검증 — 질문 4개를 벡터·BM25로 검색하고 RRF로 융합해 Top-5 출력.

사용법:  python eval_4q.py
출력(벡터 Top-5 / BM25 Top-5 / 최종 RRF Top-5)을 보고서 표에 옮겨 적는다.
"""
import os
import re
import sys
import requests
import psycopg2
from pathlib import Path

# ── 설정 ──────────────────────────────────────────────
DB = dict(host="localhost", port=5433, dbname="postgres",
          user="postgres", password="postgres")

EMB_URL = "https://api.upstage.ai/v1/embeddings"
EMB_MODEL = "solar-embedding-2-query"   # 질문용 모델 (문서 적재는 -passage — 섞으면 순위 뭉개짐)

# (유형, 벡터용 자연어 질문, BM25용 키워드) — 여기만 고치면 다른 질문으로 재실행 가능
QUESTIONS = [
    ("A", "소상공인 온라인 판로 지원 사업이 있나요?",  "온라인 판로 지원"),
    ("B", "부산 사상구 보증료 지원 신청 방법 알려줘",   "사상구 보증료 지원"),
    ("C", "소득 증빙 없이 받을 수 있는 대출 상품",      "소득기준 없음 대출"),
    ("D", "강원도에서 하는 소상공인 지원사업",          "강원 소상공인 지원"),
]

CAND = 20   # 융합 재료로 각 차선에서 뽑을 후보 수 (화면 표시는 Top-5만)

# ── 벡터 검색: 질문 벡터와 청크 벡터의 거리(<=>)가 가까운 순, 공고 단위로 접음 ──
VEC_SQL = f"""
SELECT d.document_id, d.title, round(min(c.embedding <=> %s::vector)::numeric, 4) AS 거리
FROM rag.chunk c JOIN rag.document d USING (document_id)
WHERE NOT c.expired AND c.embedding IS NOT NULL
GROUP BY d.document_id, d.title
ORDER BY 거리
LIMIT {CAND};
"""

# ── BM25 검색: @@@ 역색인 조회, pdb.score 점수가 높은 순, 공고 단위로 접음 ──
BM25_SQL = f"""
SELECT d.document_id, d.title, round(max(s.점수)::numeric, 2) AS 점수
FROM (SELECT chunk_id, document_id, pdb.score(chunk_id) AS 점수
      FROM rag.chunk
      WHERE chunk_text @@@ %s AND NOT expired) s
JOIN rag.document d USING (document_id)
GROUP BY d.document_id, d.title
ORDER BY 점수 DESC
LIMIT {CAND};
"""


def load_key():
    """UPSTAGE_API_KEY — 환경변수 → embed_load/.env → text2sql/app/.env 순으로 탐색."""
    if os.environ.get("UPSTAGE_API_KEY"):
        return os.environ["UPSTAGE_API_KEY"]
    here = Path(__file__).resolve().parent            # .../rag/embed_load
    candidates = (here / ".env",
                  here.parent.parent / "text2sql" / "app" / ".env")
    for envp in candidates:
        if envp.exists():
            for line in envp.read_text(encoding="utf-8").splitlines():
                m = re.match(r"\s*UPSTAGE_API_KEY\s*=\s*(.+)\s*$", line)
                if m:
                    return m.group(1).strip().strip('"').strip("'")
    sys.exit("UPSTAGE_API_KEY를 찾을 수 없습니다 (.env 확인)")


def embed(key, question):
    """질문 문장 하나 → 벡터 하나."""
    r = requests.post(EMB_URL, headers={"Authorization": f"Bearer {key}"},
                      json={"model": EMB_MODEL, "input": [question]}, timeout=60)
    r.raise_for_status()
    return r.json()["data"][0]["embedding"]


def rrf(vec_rows, bm_rows, k=60, topn=5):
    """두 검색 결과를 등수 기반으로 융합 (RRF).
    각 차선에서 등수 r인 공고에 1/(k+r)점을 주고 두 차선 점수를 합산."""
    score = {}                                        # {document_id: (합산점수, 제목)}
    for rows in (vec_rows, bm_rows):
        for rank, (doc_id, title, _) in enumerate(rows, 1):
            s, _ = score.get(doc_id, (0.0, title))
            score[doc_id] = (s + 1.0 / (k + rank), title)
    best = sorted(score.items(), key=lambda x: -x[1][0])[:topn]
    return [(doc_id, title, round(s, 4)) for doc_id, (s, title) in best]


def show(rows):
    """결과를 '순위. [문서ID] 공고명 (수치)' 형식으로 출력."""
    if not rows:
        print("   (결과 없음)")
    for i, (doc_id, title, num) in enumerate(rows, 1):
        print(f"   {i}. [{doc_id}] {title}  ({num})")


def main():
    key = load_key()
    conn = psycopg2.connect(**DB)
    for typ, question, keywords in QUESTIONS:
        print("\n" + "=" * 70)
        print(f"[{typ}형] 질문: {question}")
        vec = embed(key, question)
        with conn.cursor() as cur:
            cur.execute(VEC_SQL, (vec,))
            vec_rows = cur.fetchall()
            cur.execute(BM25_SQL, (keywords,))
            bm_rows = cur.fetchall()
        print(" ─ 벡터 검색 Top-5 (거리 낮을수록 유사)")
        show(vec_rows[:5])
        print(f" ─ BM25 검색 Top-5 (키워드: {keywords})")
        show(bm_rows[:5])
        print(" ─ 최종 융합(RRF) Top-5")
        show(rrf(vec_rows, bm_rows))
    conn.close()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main()