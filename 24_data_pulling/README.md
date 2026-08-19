# 소상공인24 공고 수집기 (RAG 1단계: 데이터 수집)

## 무엇을 하는가
소상공인24(sbiz24.kr) "지원사업 통합조회"의 신청가능 공고 전체(약 1,300여 건)를 내부 API로 수집합니다.

| 유형 | 설명 | 수집 내용 |
|---|---|---|
| A형 (공단지원사업) | 소진공 직접 공고 (~54건) | 본문 HTML 전체 + 메타 + 첨부 다운로드 |
| B형 (유관기관지원사업) | 기업마당(bizinfo) 연계 (~578건) | 사업개요 + 메타 + 첨부파일 다운로드(bizinfo에서 수신) |
| C형 (대출상품) | 정책금융 상품 (~237건) | 금리·한도·대상·상환방식 등 구조화 필드 (본문/첨부 없음) |
| D형 (지방정부사업) | 지자체 직접 등록 (~5건) | A형과 동일 (본문 HTML + 첨부) |

## 실행 방법
```bash
pip install requests                    # 이미 있으면 생략
python collect_sbiz24.py --limit 20     # 처음엔 20건으로 테스트 권장
python collect_sbiz24.py                # 전체 수집 (재실행 시 변경분만)
```
옵션: `--no-attach`(첨부 생략), `--force`(전부 재수집), `--out 폴더`(기본 ./data)

## 출력 구조
```
data/
  announcements.jsonl      # 마스터 인덱스 (전 공고 공통 메타, 1줄=1공고)
  a_detail/{sn}.json       # A형 상세 메타
  a_html/{sn}.html         # A형 공고 본문 원문 HTML  ← 다음 단계(정제·청킹)의 입력
  a_attach/{sn}/*.hwp      # A형 첨부파일             ← Upstage Document Parse 입력
  b_detail/{PBLN_...}.json # B형 개요+원문URL          ← 개요 텍스트가 청킹 입력
  b_attach/{PBLN_...}/     # B형 첨부파일(PDF/HWP 등)  ← Document Parse 입력
  c_detail/{sn}.json       # C형 대출상품 (금리·한도·대상 등 구조화 필드)
  d_detail/ d_html/ d_attach/  # D형 지방정부사업 (A형과 동일 구조)
  state.json               # 증분수집 상태 (지우면 처음부터)
```

## 기술 메모
- 모든 API는 POST + JSON이며 **`Origin-Method: GET` 헤더 필수** (없으면 500)
- 로그인 불필요, 요청 간 0.4초 대기(서버 예의), 실패 시 3회 재시도
- 증분 기준: 공고 key(A:{pbancSn} / B:{pbancId}) + mdfcnDt/regDt — 재실행하면 새 공고·수정 공고만 받음
- API 구조 상세는 프로젝트 메모리(rag_sbiz24_api.md) 참고

## 다음 단계 (예정)
1. a_html 정제(표→텍스트) + 청킹 → 2. 첨부 HWP는 Upstage Document Parse → 3. solar-embedding-2(1024차원) → rag.chunk(pgvector) 적재 → 4. 검색+답변 파이프라인
