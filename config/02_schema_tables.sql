-- =====================================================================
-- 02. 스키마 + 테이블 — RAG 저장소의 뼈대
--     구조: rag.document(공고 원장, 1행) : rag.chunk(검색 조각, N행)
-- =====================================================================

CREATE SCHEMA IF NOT EXISTS rag;

-- ── 문서 원장 ────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS rag.document (
    document_id   varchar(120) PRIMARY KEY,       -- 예: A:553, B:PBLN_..., C:357, D:637
    domain        varchar(20)  NOT NULL,          -- law / notice / report (컬렉션 구분)
    title         text         NOT NULL,          -- 공고명/상품명
    source_url    text,                           -- 출처 링크 (답변 하단 표기용)
    file_hash     char(64),                       -- SHA-256 예약 컬럼 (현재 미사용)
    version       integer      NOT NULL DEFAULT 1,     -- 교체(replace)마다 +1
    expired       boolean      NOT NULL DEFAULT false, -- 마감 공고 검색 차단 스위치 (expire_docs.py가 관리)
    raw_json      jsonb,                          -- 미사용 — 원본은 파일 폴더에 보관, doc_meta에 경로 포인터
    doc_meta      jsonb        NOT NULL DEFAULT '{}'::jsonb,
        -- 유형별 화이트리스트 필드(필터·출처표기용) + "수집도장"(수정 감지용, embed_load가 기록)
    ingested_at   timestamptz  NOT NULL DEFAULT now(),
    updated_at    timestamptz  NOT NULL DEFAULT now(),
    CONSTRAINT ck_domain CHECK (domain IN ('law', 'notice', 'report'))
);

COMMENT ON TABLE rag.document IS
  '문서 원장 — 갱신·만료의 관리 단위. 내용 변경 시 이 문서의 청크 전부 삭제 후 재적재(replace_document)';
COMMENT ON COLUMN rag.document.doc_meta IS
  'notice(A/B/D): 기관·대상·분야·접수기간·문의처·원문URL·dp_원본·수집도장 / notice(C): 유형=대출상품·금리·한도 등';

-- ── 청크 (원문 조각 + 벡터) ──────────────────────────────────────────
CREATE TABLE IF NOT EXISTS rag.chunk (
    chunk_id     varchar(150) PRIMARY KEY,        -- 예: A553_c006, BPBLN_..._c002
    document_id  varchar(120) NOT NULL
                 REFERENCES rag.document(document_id) ON DELETE CASCADE,
    chunk_index  integer      NOT NULL,           -- 문서 내 순번 (0부터)
    chunk_text   text         NOT NULL,           -- 원문 조각 (맨 앞에 메타헤더 1줄 포함)
    chunk_meta   jsonb        NOT NULL DEFAULT '{}'::jsonb,   -- {source: 개요/첨부:파일명, section: 목차경로}
    domain       varchar(20)  NOT NULL,           -- document.domain 비정규화 (검색 필터 속도)
    expired      boolean      NOT NULL DEFAULT false,         -- document.expired 비정규화
    embedding    vector(1024),                    -- solar-embedding-2-passage (질의는 -query 모델)
    token_count  integer,
    created_at   timestamptz  NOT NULL DEFAULT now(),
    CONSTRAINT uq_chunk UNIQUE (document_id, chunk_index)
);

COMMENT ON TABLE rag.chunk IS
  '청크 1행 = 검색 최소 단위. expired/domain은 필터 성능 위해 문서에서 비정규화 (expire_docs.py가 동기 갱신)';
