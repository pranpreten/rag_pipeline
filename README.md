# 소상공인 지원사업 문서 수집·검색 파이프라인

소상공인 지원사업 공고를 수집하고 첨부 문서를 파싱·청킹·임베딩하여 검색 가능한 데이터베이스로 적재하는 프로젝트다. 완성된 챗봇보다는 RAG에 필요한 문서 데이터와 검색 기반을 구축하는 데 초점이 있다.

## 전체 흐름

`공고 목록·상세·첨부 수집 → 문서 파싱 → 유형별 청킹 → 임베딩 → PostgreSQL 적재 → 벡터·BM25 검색`

- A·B·C·D 유형별 처리 코드
- 변경 상태를 기록하는 증분 수집
- Upstage Document Parse를 이용한 첨부 문서 처리
- 문서 구조와 크기를 고려한 청크 생성 및 HTML 검수
- 문서·청크 적재와 변경 문서 교체
- 벡터 검색·BM25·RRF 결합 결과 점검

## 주요 파일

| 경로 | 역할 |
|---|---|
| `24_data_pulling/collect_sbiz24.py` | 공고 수집 |
| `parsing/parse_a.py`, `parse_b.py`, `parse_d.py` | 유형별 첨부 파싱 |
| `chunking/chunk_a.py` ~ `chunk_d.py` | 유형별 청킹 |
| `embed_load/embed_load_a.py` ~ `embed_load_d.py` | 임베딩 생성과 적재 |
| `embed_load/eval_4q.py` | 네 유형의 예제 검색 점검 |
| `embed_load/expire_docs.py`, `report.py` | 만료 처리·보고 도구 |
| `config/01_extensions.sql` ~ `05_verify.sql` | DB 확장·스키마·인덱스·함수·검증 |
| `settings.py` | DB 및 외부 API 설정 |

## 실행 환경과 데이터

Python, requests, psycopg2와 PostgreSQL이 필요하다. DB에는 `vector`와 `pg_search` 확장 및 SQL 파일이 정의한 테이블·인덱스·함수가 필요하다. 수집 결과와 파싱 결과, DB 적재 데이터는 실행하면서 생성한다.

로컬 `.env` 또는 환경변수로 다음 항목을 준비한다.

| 설정 | 의미 |
|---|---|
| `UPSTAGE_API_KEY` | 파싱·임베딩 API 인증 |
| `RAG_DB_HOST`, `RAG_DB_PORT` | DB 서버 |
| `RAG_DB_NAME`, `RAG_DB_USER`, `RAG_DB_PASSWORD` | DB·계정 |
| `UPSTAGE_DP_URL`, `UPSTAGE_EMB_URL` | 필요 시 API 주소 변경 |

DB SQL은 01 → 02 → 03 → 04 순서로 적용하고 05로 검증한다. 기존 DB와 확장 버전의 호환성을 먼저 확인한다. 저장소의 `wheels/`는 특정 Linux/Python 환경용 파일이므로 다른 환경에 그대로 설치하지 않는다.

## 실행 예시

설정이 준비된 가상환경에서 저장소 루트를 기준으로 실행한다. 처음에는 소량의 공고를 수집해 출력과 입력 경로를 확인한다.

```bash
python -m pip install -r requirements.txt
python 24_data_pulling/collect_sbiz24.py --out 24_data_pulling/data --limit 5
```

다음은 수집된 A형 공고를 처리하는 흐름이다. 유형별로 대상이 있는지 확인한 뒤 실행한다.

```bash
python parsing/parse_a.py --all
python chunking/chunk_a.py --all
python embed_load/embed_load_a.py --all
python embed_load/eval_4q.py
```

개별 공고를 처리할 때는 각 스크립트의 `--sn` 옵션을 사용한다. B·C·D형은 해당 스크립트와 입력 구조를 사용한다. 수집기의 `--all`은 마감 공고까지 포함하는 옵션으로, 파싱·청킹 스크립트의 `--all`과 의미가 다르다.

## 결과 확인과 한계

수집 JSON·첨부 파일, 파싱 요소, 청크 JSON과 검수 화면, DB의 문서·청크 수를 단계별로 확인한다. 파싱·임베딩에는 API 호출이 발생하며 적재 단계는 DB를 변경한다.

`eval_4q.py`는 대표 질문의 검색 결과를 살펴보는 도구이며 전체 검색 정확도를 산출한 평가가 아니다. 첨부 다운로드 실패·파싱 누락·본문 변경은 다음 단계 결과에 영향을 준다. 별도 실행 환경 없이 Airflow 스케줄러까지 자동 설치·운영되는 프로젝트로 설명하지 않는다.

---

[GitHub 저장소](https://github.com/pranpreten/rag_pipeline) · [문서 작성 기준 코드](https://github.com/pranpreten/rag_pipeline/tree/40460b6f8e7c4f483301c99a537fd3e6e2bb13a2)
