# -*- coding: utf-8 -*-
"""
[검색 테스트 v2] 하이브리드 — 벡터 + BM25(파이썬 프로토타입). trigram 차선은 제거함(2026-08-24)
------------------------------------------------------------------------------
BM25 차선은 DB 엔진 없이 파이썬에서 직접 계산하는 검증용 프로토타입:
  - 형태소 분석: kiwipiepy (Kiwi) — "지원사업을/지원사업이" → "지원사업"으로 통일
  - BM25 수식:   rank-bm25 (BM25Okapi)
  - 역색인 캐시: bm25_cache.pkl — 최초 1회만 전체 청크 토크나이즈(수십 초), 이후 즉시 로드
    (청크 수가 바뀌면 자동 재구축, --rebuild로 강제 재구축)

사전 설치:
  pip install rank-bm25 kiwipiepy

실행:
  cd rag/embed_load
  python search_test3.py --q "해외 전시회 참가비 지원해주는 사업 있어?"
"""
import argparse
import pickle
import re
import sys
from pathlib import Path

import psycopg2
import requests

BASE = Path(__file__).resolve().parent
RAG = BASE.parent
CACHE = BASE / "bm25_cache.pkl"

EMB_URLS = ["https://api.upstage.ai/v1/embeddings",
            "https://api.upstage.ai/v1/solar/embeddings"]
EMB_MODEL = "solar-embedding-2-query"
DB = dict(host="localhost", port=5432, dbname="postgres",
          user="postgres", password="postgres")
TOPK = 10
RRF_K = 60

# 색인에 남길 형태소 품사: 명사(N*), 동사·형용사 어간(VV/VA), 외국어(SL), 숫자(SN), 어근(XR)
KEEP_TAGS = ("NNG", "NNP", "NNB", "VV", "VA", "SL", "SN", "XR")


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


# ── BM25 차선 (파이썬 인메모리) ──────────────────────────────
# 토크나이저: 1순위 Kiwi(형태소) / 설치 실패 시 2-gram 폴백(두 글자씩 겹쳐 썰기)
RE_HANGUL = re.compile(r"[가-힣]+")
RE_WORD = re.compile(r"[A-Za-z0-9]+")


def get_tokenizer():
    """(이름, 토크나이즈 함수) 반환. Kiwi 없으면 bigram 폴백."""
    try:
        from kiwipiepy import Kiwi
        kiwi = Kiwi()

        def tok(text):
            return [t.form.lower() for t in kiwi.tokenize(text)
                    if t.tag[:3] in KEEP_TAGS or t.tag[:2] in KEEP_TAGS]
        return "kiwi", tok
    except ImportError:
        print("※ kiwipiepy 없음 → 2-gram 폴백 사용 (pip install kiwipiepy 권장)")

        def tok(text):
            out = [w.lower() for w in RE_WORD.findall(text)]
            for run in RE_HANGUL.findall(text):
                if len(run) == 1:
                    out.append(run)
                else:
                    out.extend(run[i:i + 2] for i in range(len(run) - 1))
            return out
        return "bigram", tok


def build_or_load_bm25(conn, tk_name, tok, rebuild=False):
    """전체 청크를 토크나이즈해 BM25 색인 구축. 결과는 pkl 캐시 (토크나이저별)."""
    try:
        from rank_bm25 import BM25Okapi
    except ImportError:
        sys.exit("rank-bm25가 없습니다 — pip install rank-bm25 kiwipiepy")
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM rag.chunk WHERE NOT expired")
        n_now = cur.fetchone()[0]
    if CACHE.exists() and not rebuild:
        with open(CACHE, "rb") as f:
            saved = pickle.load(f)
        if saved["n"] == n_now and saved.get("tk") == tk_name:
            print(f"BM25 캐시 로드 ({n_now:,}청크, 토크나이저={tk_name})")
            return saved["ids"], BM25Okapi(saved["tokens"])
        print("청크 수 또는 토크나이저 변경 — 색인 재구축")
    print(f"BM25 색인 구축 중 — {n_now:,}청크 토크나이즈({tk_name}) (최초 1회, 수십 초)...")
    ids, tokens = [], []
    with conn.cursor("bm25_read") as cur:      # 서버 커서 (메모리 절약)
        cur.itersize = 500
        cur.execute("SELECT chunk_id, chunk_text FROM rag.chunk WHERE NOT expired")
        for i, (cid, text) in enumerate(cur, 1):
            ids.append(cid)
            tokens.append(tok(text))
            if i % 1000 == 0:
                print(f"  {i:,} / {n_now:,}")
    with open(CACHE, "wb") as f:
        pickle.dump({"n": n_now, "tk": tk_name, "ids": ids, "tokens": tokens}, f)
    print(f"색인 완료 → 캐시 저장: {CACHE.name}")
    return ids, BM25Okapi(tokens)


def bm25_lane(conn, ids, bm25, tok, q, topk=TOPK):
    q_tokens = tok(q)
    scores = bm25.get_scores(q_tokens)
    order = sorted(range(len(scores)), key=lambda i: -scores[i])[:topk]
    picked = [(ids[i], float(scores[i])) for i in order if scores[i] > 0]
    if not picked:
        return [], q_tokens
    with conn.cursor() as cur:
        cur.execute("""
            SELECT c.chunk_id, c.document_id, d.title,
                   c.chunk_meta->>'source', c.chunk_meta->>'section'
            FROM rag.chunk c JOIN rag.document d USING (document_id)
            WHERE c.chunk_id = ANY(%s)
        """, ([p[0] for p in picked],))
        info = {r[0]: r for r in cur.fetchall()}
    rows = [info[cid] + (s,) for cid, s in picked if cid in info]
    return rows, q_tokens


# ── 벡터 차선 ────────────────────────────────────────────────
def vector_lane(cur, vec, topk=TOPK):
    cur.execute("""
        SELECT c.chunk_id, c.document_id, d.title, c.chunk_meta->>'source',
               c.chunk_meta->>'section', 1 - (c.embedding <=> %s::vector)
        FROM rag.chunk c JOIN rag.document d USING (document_id)
        WHERE NOT c.expired
        ORDER BY c.embedding <=> %s::vector LIMIT %s
    """, (vec, vec, topk))
    return cur.fetchall()


def rrf3(lanes, k=RRF_K):
    """lanes = {"벡터": rows, "BM25": rows} — 차선별 순위표를 등수 기반으로 결합."""
    scores, info = {}, {}
    for name, rows in lanes.items():
        for rank, row in enumerate(rows, 1):
            cid = row[0]
            scores[cid] = scores.get(cid, 0) + 1 / (k + rank)
            info.setdefault(cid, {"row": row, "ranks": {}})["ranks"][name] = rank
    merged = sorted(scores.items(), key=lambda x: -x[1])
    return [(cid, s, info[cid]) for cid, s in merged]


def show(title, rows):
    print(f"\n─── {title} " + "─" * (46 - len(title)))
    if not rows:
        print("  (일치 없음)")
    for i, r in enumerate(rows[:10], 1):
        cid, doc, t, src, sec, score = r
        sec = f" > {sec}" if sec else ""
        print(f"{i:2}. [{score:.3f}] {t[:34]}")
        print(f"      {cid}  ({src or ''}{sec})"[:78])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--q", required=True)
    ap.add_argument("--topn", type=int, default=5)
    ap.add_argument("--rebuild", action="store_true", help="BM25 색인 강제 재구축")
    args = ap.parse_args()

    key = load_key()
    tk_name, tok = get_tokenizer()
    conn = psycopg2.connect(**DB)
    try:
        ids, bm25 = build_or_load_bm25(conn, tk_name, tok, rebuild=args.rebuild)

        print(f"\n질문: {args.q}")
        vec = "[" + ",".join(f"{x:.6f}" for x in embed_query(key, args.q)) + "]"
        with conn.cursor() as cur:
            v = vector_lane(cur, vec)
        b, q_tokens = bm25_lane(conn, ids, bm25, tok, args.q)
        print(f"질문 토큰({tk_name}): {q_tokens}")
    finally:
        conn.close()

    show("① 벡터 (코사인)", v)
    show("② BM25 (단어 빈도×희귀도)", b)

    print(f"\n═══ ③ RRF 최종 Top-{args.topn} " + "═" * 36)
    for i, (cid, score, x) in enumerate(
            rrf3({"벡터": v, "BM25": b})[:args.topn], 1):
        _, doc, title, src, sec, _ = x["row"]
        rk = " / ".join(f"{n} {r}위" for n, r in x["ranks"].items())
        sec = f" > {sec}" if sec else ""
        print(f"{i}. {title[:38]}")
        print(f"   {doc}  ({rk})  출처: {src or ''}{sec}"[:80])


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main()
