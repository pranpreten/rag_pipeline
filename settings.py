# -*- coding: utf-8 -*-
"""
rag 파이프라인 공통 설정 — DB 접속 · Upstage URL · API 키를 여기 한 곳에서 관리

  우선순위:  환경변수  >  rag/.env  >  text2sql/app/.env (API 키만)  >  기본값
  기본값은 로컬 PoC(ParadeDB localhost:5433)와 동일 → .env 가 없어도 지금과 똑같이 동작

  같은 코드를 어디서 돌리든 코드는 그대로, 주소만 바깥에서:
    내 PC 터미널      RAG_DB_HOST=localhost              (기본값)
    Airflow 컨테이너  RAG_DB_HOST=host.docker.internal   (airflow/.env)
    실서버            RAG_DB_HOST=semas-intgdb-01        (rag/.env)

  각 스크립트에서:
    sys.path.insert(0, str(RAG))            # RAG = rag/ 폴더
    from settings import DB, EMB_URLS, DP_URL, load_key
"""
import os
import sys
from pathlib import Path

RAG_DIR = Path(__file__).resolve().parent               # rag/


def _load_dotenv(path: Path, only: set | None = None) -> None:
    """KEY=VALUE 파일을 읽어 os.environ 에 넣는다 (이미 있는 키는 건드리지 않음 = 환경변수 우선)"""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.split(" #", 1)[0].strip().strip('"').strip("'")
        if (only is None or k in only) and v:
            os.environ.setdefault(k, v)


_load_dotenv(RAG_DIR / ".env")
_load_dotenv(RAG_DIR.parent / "text2sql/app/.env", only={"UPSTAGE_API_KEY"})   # 예전 위치 호환


def _env(key: str, default: str) -> str:
    return os.environ.get(key, default)


# ── DB (ParadeDB) ──────────────────────────────────────────────────
DB = dict(host=_env("RAG_DB_HOST", "localhost"),
          port=int(_env("RAG_DB_PORT", "5433")),
          dbname=_env("RAG_DB_NAME", "postgres"),
          user=_env("RAG_DB_USER", "postgres"),
          password=_env("RAG_DB_PASSWORD", "postgres"))

# ── Upstage ────────────────────────────────────────────────────────
#   실서버에서는 내부 설치본 주소로 .env 에서 덮어씀 (인터넷 불필요)
DP_URL = _env("UPSTAGE_DP_URL", "https://api.upstage.ai/v1/document-digitization")
EMB_URLS = [_env("UPSTAGE_EMB_URL", "https://api.upstage.ai/v1/embeddings"),
            "https://api.upstage.ai/v1/solar/embeddings"]          # 구버전 경로 폴백
EMB_URL = EMB_URLS[0]


def load_key() -> str:
    """UPSTAGE_API_KEY — 없으면 어디를 봤는지 알려주고 종료"""
    key = os.environ.get("UPSTAGE_API_KEY", "").strip()
    if key:
        return key
    sys.exit("UPSTAGE_API_KEY를 찾을 수 없습니다 — 환경변수 또는 rag/.env 에 넣어주세요")


if __name__ == "__main__":                                # python settings.py → 현재 설정 확인
    shown = dict(DB, password="*" * len(DB["password"]))
    print("DB      ", shown)
    print("DP_URL  ", DP_URL)
    print("EMB_URL ", EMB_URL)
    k = os.environ.get("UPSTAGE_API_KEY", "")
    print("API_KEY ", (k[:6] + "…" + k[-4:]) if len(k) > 12 else ("(없음)" if not k else "(짧음)"))
