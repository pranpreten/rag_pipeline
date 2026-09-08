# -*- coding: utf-8 -*-
"""오늘 바퀴 변경 요약 — 파이프라인 끝에 실행 (DB 읽기만, 변경 없음)"""
import sys
from pathlib import Path
import psycopg2

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from settings import DB

conn = psycopg2.connect(**DB)
cur = conn.cursor()

def q(sql):
    cur.execute(sql)
    return cur.fetchall()

print("=== 현황 ===")
for t, n in q("SELECT left(document_id,1), count(*) FROM rag.document WHERE NOT expired GROUP BY 1 ORDER BY 1"):
    print(f"  활성 {t}: {n}건")
(act,), (exp,) = q("SELECT count(*) FROM rag.document WHERE NOT expired"), q("SELECT count(*) FROM rag.document WHERE expired")
(chunks,) = q("SELECT count(*) FROM rag.chunk")[0],
print(f"  합계: 활성 {act} / 만료 {exp} / 청크 {chunks[0] if isinstance(chunks, tuple) else chunks}")

print("\n=== 오늘 신규 ===")
rows = q("SELECT document_id, left(title,40) FROM rag.document WHERE ingested_at::date = current_date ORDER BY document_id")
print(f"  {len(rows)}건")
for d, t in rows[:10]: print(f"  {d}  {t}")

print("\n=== 오늘 교체(수정 공고) ===")
rows = q("""SELECT document_id, version, left(title,40) FROM rag.document
            WHERE updated_at::date = current_date AND version > 1
              AND ingested_at::date < current_date ORDER BY updated_at""")
print(f"  {len(rows)}건")
for d, v, t in rows[:15]: print(f"  {d} (v{v})  {t}")

conn.close()