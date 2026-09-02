# -*- coding: utf-8 -*-
"""backfill_d_meta.py — D형 doc_meta를 새 규격으로 통째 재조립.

새 embed_load_d가 만들 모습과 동일하게 재구성하고, 수집도장만 이어받는다.
청크·벡터·raw_json은 건드리지 않는다.

실행:
  cd rag/embed_load
  python backfill_d_meta.py
"""
import json

import psycopg2
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
DATA = BASE / "24_data_pulling/data/d_detail"
STATE = BASE / "24_data_pulling/data/state.json"

conn = psycopg2.connect(host="localhost", port=5433, dbname="postgres",
                        user="postgres", password="postgres")
stamps = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}


def rng(d):
    """{'from': .., 'to': ..} → 'from ~ to' 원문 조합. 둘 다 없으면 None."""
    d = d or {}
    return f"{d.get('from', '')} ~ {d.get('to', '')}".strip(" ~") or None


done = 0
for p in sorted(DATA.glob("*.json")):
    sn = p.stem
    doc_id = f"D:{sn}"
    meta = json.loads(p.read_text(encoding="utf-8"))
    rcpt = meta.get("rcptPd") or {}

    # ── 새 embed_load_d의 doc_meta 블록과 동일하게 재조립 ──
    doc_meta = {"기관": meta.get("bizMngSeCdNm"), "대상": meta.get("rcrtTypeCdNm"),
                "지역": meta.get("ctpvCdNm"),                     # D형 전용
                "지원사업유형": meta.get("sprtBizTypeNm"),
                "사업기간": rng(meta.get("bizPd")),
                "접수기간": rng(rcpt),
                "접수시작": rcpt.get("from"),
                "마감일": rcpt.get("to"),   # 원문 보존 — 날짜 비교 소비자는 left(,10)::date
                "dp_원본": f"parsing/d/{sn}/"}
    doc_meta = {k: v for k, v in doc_meta.items() if v}

    # ── 수집도장 승계: state.json 우선, 없으면 DB에 있던 것 ──
    stamp = stamps.get(doc_id)
    if not stamp:
        with conn.cursor() as cur:
            cur.execute("SELECT doc_meta->>'수집도장' FROM rag.document "
                        "WHERE document_id = %s", (doc_id,))
            row = cur.fetchone()
            stamp = row[0] if row else None
    if stamp:
        doc_meta["수집도장"] = stamp

    # ── 통째 교체 (|| 병합이 아니라 = ) ──
    with conn, conn.cursor() as cur:
        cur.execute("""UPDATE rag.document
                       SET doc_meta = %s::jsonb, updated_at = now()
                       WHERE document_id = %s""",
                    (json.dumps(doc_meta, ensure_ascii=False), doc_id))
        done += cur.rowcount

conn.close()
print(f"D형 doc_meta 재조립: {done}건")