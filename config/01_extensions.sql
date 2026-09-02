-- =====================================================================
-- 01. 확장 설치 — 반드시 제일 먼저 실행
--     대상: ParadeDB (paradedb/paradedb:16-v0.25.0) 의 postgres DB
--     ※ ParadeDB 이미지에는 vector·pg_search가 이미 생성돼 있을 수 있음
--        → IF NOT EXISTS 필수 (있으면 조용히 넘어감)
--     ※ 문장을 한 psql -c 에 묶지 말 것 — 앞이 실패하면 뒤가 안 돎
-- =====================================================================

CREATE EXTENSION IF NOT EXISTS vector;      -- pgvector: 벡터 타입 + HNSW 인덱스
CREATE EXTENSION IF NOT EXISTS pg_search;   -- ParadeDB: BM25 역색인 + 한국어 토크나이저(lindera)

-- (참고) pg_trgm은 과거 임시 키워드 차선용 — BM25 도입으로 미사용, 설치 안 함
