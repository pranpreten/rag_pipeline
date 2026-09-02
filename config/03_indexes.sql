-- =====================================================================
-- 03. 인덱스 — 검색의 두 지름길(HNSW·BM25). 이 둘이 전부다
--     데이터를 먼저 적재한 뒤 만들면 더 빠르지만, 빈 테이블에 만들어도 무방
-- =====================================================================

-- ── ① 벡터 검색 (HNSW, 코사인) ──────────────────────────────────────
-- 유효 문서만 대상(partial index) → 검색 쿼리에 WHERE NOT expired 가 있어야 이 인덱스를 탐
-- ※ 컨테이너 공유메모리 부족으로 실패하면 아래 SET 한 줄 먼저 실행 (병렬 빌드 끔)
--    SET max_parallel_maintenance_workers = 0;
CREATE INDEX IF NOT EXISTS ix_chunk_hnsw
    ON rag.chunk USING hnsw (embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 64)
    WHERE NOT expired;

-- ── ② 키워드 검색 (BM25 역색인, 한국어 형태소) ──────────────────────
-- 사용법: WHERE chunk_text @@@ '검색어' AND NOT expired
--         ORDER BY pdb.score(chunk_id) DESC LIMIT k
-- expired를 인덱스에 포함해야 만료 필터가 역색인 안에서 처리된다(푸시다운).
-- ※ domain은 넣지 않는다 — 전 행 'notice'라 필터 가치가 없고,
--   pdb.literal('columnar=true') 문법은 16-v0.25.0에서 거부됨
--   ("type modifier is not allowed for type literal", 2026-08-28 실측)
CREATE INDEX IF NOT EXISTS ix_chunk_bm25
    ON rag.chunk
    USING bm25 (chunk_id,
                (chunk_text::pdb.lindera(korean)),
                expired)
    WITH (key_field = 'chunk_id');

-- ── 우리가 만드는 인덱스는 위 둘뿐 ──────────────────────────────────
-- 나머지는 제약이 자동으로 만든다: chunk_pkey / document_pkey / uq_chunk
--   uq_chunk(document_id, chunk_index)는 선두 컬럼이 document_id라
--   FK 조회·replace_document()의 DELETE·expire_docs의 UPDATE까지 함께 커버한다.
--
-- (2026-08-28 정리) 아래 셋은 만들지 않는다 — 쓰는 쿼리가 없어서.
--   ix_chunk_domain : domain이 전 행 'notice' (카디널리티 1) — 옵티마이저가 안 씀
--   ix_chunk_doc    : uq_chunk 선두 컬럼과 중복
--   ix_chunk_meta   : jsonb_path_ops GIN은 @> 전용인데 코드는 ->> 로 꺼내 쓰기만 함
-- (참고) trigram 인덱스(ix_chunk_trgm)는 BM25 도입으로 폐기
