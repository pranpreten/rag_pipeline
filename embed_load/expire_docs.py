# -*- coding: utf-8 -*-
"""
[수집 후처리] 내린 공고 만료 처리
------------------------------------------------------------------------------
원리:  announcements.jsonl(수집기가 매 실행마다 새로 쓰는 "오늘 신청가능 목록")에
       없는 DB 문서 → expired=true (검색 노출 차단, 데이터는 보존)
       목록에 다시 나타난 문서 → expired=false 복구 (재공고·기간연장 대응)
       document와 chunk의 expired를 함께 갱신 (chunk 쪽은 검색 필터용 복사본)

실행 순서:  collect_sbiz24.py 직후에 실행 (목록이 최신이어야 함)
  python expire_docs.py --dry-run   # 미리보기만 — DB 변경 없음 (처음엔 반드시 이걸로)
  python expire_docs.py             # 실제 반영

안전장치:  활성 문서의 50% 초과를 만료하려 하면 중단
           (수집이 중간에 죽었거나 --limit 흔적이 남은 불량 목록 방어)
"""
import argparse
import json
import sys
from pathlib import Path

import psycopg2

BASE = Path(__file__).resolve().parent            # rag/embed_load
RAG = BASE.parent
ANN = RAG / "24_data_pulling/data/announcements.jsonl"
DB = dict(host="localhost", port=5433, dbname="postgres",
          user="postgres", password="postgres")   # ParadeDB


def live_ids():
    """오늘 목록의 각 줄 → document_id 변환 (A/C/D는 pbancSn, B는 pbancId)."""
    if not ANN.exists():
        sys.exit(f"목록 파일 없음: {ANN}\n수집(collect_sbiz24.py)을 먼저 실행하세요.")
    ids = set()
    for line in ANN.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        it = json.loads(line)
        g = it.get("pbancGubun")
        if g in ("A", "C", "D") and it.get("pbancSn"):
            ids.add(f"{g}:{it['pbancSn']}")
        elif g == "B" and it.get("pbancId"):
            ids.add(f"B:{it['pbancId']}")
    return ids


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="변경 없이 대상만 출력")
    args = ap.parse_args()

    live = live_ids()
    print(f"오늘 신청가능 목록: {len(live)}건 (announcements.jsonl)")

    conn = psycopg2.connect(**DB)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT document_id, title, expired FROM rag.document")
            rows = cur.fetchall()
            to_expire = [(d, t) for d, t, e in rows if d not in live and not e]
            to_revive = [(d, t) for d, t, e in rows if d in live and e]

            # 안전장치: 불량 목록 방어
            active = sum(1 for _, _, e in rows if not e)
            if active and len(to_expire) > active * 0.5:
                sys.exit(f"! 중단: 활성 {active}건 중 {len(to_expire)}건을 만료하려 함 (50% 초과)\n"
                         f"  수집이 정상 완료됐는지(announcements.jsonl이 온전한지) 확인 후 재실행하세요.")

            print(f"만료 대상 {len(to_expire)}건 / 복구 대상 {len(to_revive)}건")
            for d, t in to_expire[:20]:
                print(f"  만료: {d}  {(t or '')[:42]}")
            if len(to_expire) > 20:
                print(f"  ... 외 {len(to_expire) - 20}건")
            for d, t in to_revive[:10]:
                print(f"  복구: {d}  {(t or '')[:42]}")

            if args.dry_run:
                print("(dry-run — DB 변경 없음)")
                return

            for pairs, flag in ((to_expire, True), (to_revive, False)):
                if not pairs:
                    continue
                idlist = [d for d, _ in pairs]
                cur.execute("""UPDATE rag.document
                               SET expired = %s, updated_at = now()
                               WHERE document_id = ANY(%s)""", (flag, idlist))
                cur.execute("""UPDATE rag.chunk SET expired = %s
                               WHERE document_id = ANY(%s)""", (flag, idlist))
        conn.commit()
        print("반영 완료")
        with conn, conn.cursor() as cur:
            cur.execute("SELECT count(*) FILTER (WHERE NOT expired) AS 활성, "
                        "count(*) FILTER (WHERE expired) AS 만료 FROM rag.document")
            a, e = cur.fetchone()
            print(f"현재 상태: 활성 {a}건 / 만료 {e}건")
    finally:
        conn.close()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main()
