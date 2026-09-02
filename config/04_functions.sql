-- =====================================================================
-- 04. 함수 — 문서 교체 헬퍼
--     "문서 단위 통째 교체가 표준": 수정 공고 자동 교체(도장 비교)와
--     --force 재적재가 이 함수를 호출한다 (embed_load_*.py)
-- =====================================================================

CREATE OR REPLACE FUNCTION rag.replace_document(p_document_id varchar)
RETURNS void LANGUAGE sql AS $$
    -- 기존 청크 전부 삭제 (문서 행은 유지 — 제목·메타는 적재기가 UPSERT로 갱신)
    DELETE FROM rag.chunk WHERE document_id = p_document_id;
    -- 교체 이력: 버전 +1
    UPDATE rag.document
       SET version = version + 1, updated_at = now()
     WHERE document_id = p_document_id;
$$;

COMMENT ON FUNCTION rag.replace_document IS
  '기존 청크 삭제 + version 증가. 이후 적재기가 새 청크 INSERT — 반쪽 상태 방지를 위해 한 트랜잭션에서 수행됨';
