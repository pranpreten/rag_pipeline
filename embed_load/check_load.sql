-- ① 문서별 청크 수 (기본)
SELECT d.document_id,
       left(d.title, 40)          AS 공고명,
       count(c.chunk_id)          AS 청크수,
       sum(length(c.chunk_text))  AS 총글자수,
       max(length(c.chunk_text))  AS 최대청크
  FROM rag.document d
  LEFT JOIN rag.chunk c ON c.document_id = d.document_id
 GROUP BY d.document_id, d.title
 ORDER BY 청크수 DESC;

-- ② 전체 요약 (한 줄)
SELECT count(DISTINCT document_id) AS 문서수,
       count(*)                    AS 청크수,
       round(avg(length(chunk_text)))  AS 평균글자,
       count(*) FILTER (WHERE embedding IS NULL) AS 벡터없음
  FROM rag.chunk;

-- ③ 특정 공고의 청크 목록 (출처·목차 확인)
SELECT chunk_index,
       chunk_meta->>'section' AS 목차,
       left(chunk_meta->>'source', 25) AS 출처,
       length(chunk_text) AS 글자수,
       left(chunk_text, 60) AS 미리보기
  FROM rag.chunk
 WHERE document_id = 'A:553'
 ORDER BY chunk_index;

-- ④ 이상 징후 점검 (벡터 누락 / 너무 짧거나 긴 청크)
SELECT chunk_id, document_id, length(chunk_text) AS 글자수,
       (embedding IS NULL) AS 벡터없음
  FROM rag.chunk
 WHERE embedding IS NULL OR length(chunk_text) < 100 OR length(chunk_text) > 3000
 ORDER BY 글자수;
