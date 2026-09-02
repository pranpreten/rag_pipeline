-- =====================================================================
-- 05. 설치 검증 — 전부 실행해서 아래 기대값과 비교
-- =====================================================================

-- ① 확장 확인 → vector, pg_search 두 줄이 나와야 함
SELECT extname, extversion FROM pg_extension
WHERE extname IN ('vector', 'pg_search');

-- ② 테이블 확인 → document, chunk 두 줄
SELECT table_name FROM information_schema.tables
WHERE table_schema = 'rag' ORDER BY 1;

-- ③ 인덱스 확인 → 총 5줄이 나와야 함
--     ix_chunk_bm25, ix_chunk_hnsw          (우리가 만든 것 2개)
--     chunk_pkey, document_pkey, uq_chunk   (제약이 자동 생성)
SELECT indexname FROM pg_indexes
WHERE schemaname = 'rag' ORDER BY 1;

-- ④ 함수 확인 → replace_document 한 줄
SELECT proname FROM pg_proc p
JOIN pg_namespace n ON n.oid = p.pronamespace
WHERE n.nspname = 'rag';

-- ⑤ 토크나이저 동작 확인 → 형태소 배열이 나오면 pg_search 정상
SELECT '소상공인 보증료를 지원합니다'::pdb.lindera(korean)::text[];

-- ⑥ (데이터 적재/복원 후) 총량 확인
--    기대: A 55+ / B 587+ / C 237 / D 5, 벡터누락 0
SELECT left(document_id, 1) AS 유형,
       count(*) FILTER (WHERE NOT expired) AS 활성,
       count(*) FILTER (WHERE expired)     AS 만료
FROM rag.document GROUP BY 1 ORDER BY 1;

SELECT count(*) FILTER (WHERE embedding IS NULL) AS 벡터누락,
       count(*) AS 총청크
FROM rag.chunk;

-- ⑦ (데이터 있을 때) BM25 검색 스모크 테스트 → 보증료 관련 공고가 상위면 정상
SELECT d.title, pdb.score(c.chunk_id) AS bm25
FROM rag.chunk c JOIN rag.document d USING (document_id)
WHERE c.chunk_text @@@ '보증료 지원' AND NOT c.expired
ORDER BY bm25 DESC LIMIT 5;
