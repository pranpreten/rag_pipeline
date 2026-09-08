# -*- coding: utf-8 -*-
"""
[3단계: 청킹] B형(유관기관) 공고 → 청크 jsonl + 검수 뷰어
------------------------------------------------------------
입력:  ../24_data_pulling/data/b_detail/{id}.json   (메타 + 개요 bizOutlCn)
       ../parsing/b/{id}/{파일명}/raw.json           (첨부 DP 결과)
출력:  ./out/b/chunks_B{id}.jsonl / ./review/B{id}.html

A형과 다른 점
  · 웹본문 대신 개요(bizOutlCn) — 짧아서 통째로 1청크 (300자 넘으면 크기분할)
  · 첨부가 kind로 구분됨: 공고문(알맹이) / 첨부(양식류)
  · 제목 마커가 문서마다 다름 → **적응형 계층 판정** (아래 B1)

규칙
  B1. 적응형 경계: 1순위 숫자(1.)·로마자(Ⅰ.)·①·가. → 2개 이상이면 채택
      부족하면 □ → ○ → ▣ → ■ → ◇ 순으로 최상위 마커 승격
  B2. 채택된 마커보다 하위 마커는 내용으로 취급
  R7~R11. A형과 동일 (footer 제거 / 표 markdown / 1200자 분할 / 소형 병합 / 30자 미만 제거)
  안전망. 경계를 못 찾으면 문단 뭉치기

실행:
  cd rag/chunking
  python chunk_b.py --sn PBLN_000000000125537
  python chunk_b.py --all
"""
import argparse
import html as H
import json
import re
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent           # rag/chunking
RAG = BASE.parent
DATA = RAG / "24_data_pulling/data"
PARSE = RAG / "parsing/b"
OUT = BASE / "out/b"
REVIEW = BASE / "review"
LIMIT = 1200

RE_L1 = re.compile(r"^\s*\d{1,2}[.)]\s")                   # "1. 사업개요" / "1) 사업개요"
RE_L1_NODOT = re.compile(r"^\s*\d{1,2}\s+\S{1,25}$")       # "1 사업개요" (점 없는 스타일)
RE_L1_ROMAN = re.compile(r"^\s*([IVX]{1,4}|[Ⅰ-Ⅻ])[.)]?\s+\S")  # "I. 찾아가는" / "Ⅱ. 무료법률"
RE_L2 = re.compile(r"^\s*[①-⑳]")
RE_GA = re.compile(r"^\s*[가-하]\.\s")                      # "가. 신청자격"
MARKERS = ["□", "○", "●", "▣", "■", "◇", "▶"]        # 승격 후보 (우선순위 순)


# ── 메타 → 헤더 ──────────────────────────────────────────────
def build_header(sn):
    meta = json.loads((DATA / f"b_detail/{sn}.json").read_text(encoding="utf-8"))
    parts = [meta.get("linkPbancNm", ""),
             meta.get("jrsdInstNm", ""),                       # 소관기관
             meta.get("linkFlfmtInstNm", ""),                  # 수행기관
             f"대상: {meta.get('sprtTrgtNm', '')}" if meta.get("sprtTrgtNm") else "",
             f"분야: {meta.get('sprtFldLclsfNm', '')}" if meta.get("sprtFldLclsfNm") else "",
             f"접수: {meta.get('aplyPdEndKornNm', '')}" if meta.get("aplyPdEndKornNm") else ""]
    return "[" + " | ".join(p for p in parts if p) + "]", meta


# ── 웹 본문 정제 ─────────────────────────────────────────────
def clean_html(src):
    s = src if isinstance(src, str) else src.read_text(encoding="utf-8", errors="replace")
    s = re.sub(r"<!--.*?-->", "", s, flags=re.S)
    s = re.sub(r"<(script|style)[^>]*>.*?</\1>", "", s, flags=re.S | re.I)
    s = re.sub(r"</t[dh]>", " | ", s, flags=re.I)
    s = re.sub(r"</tr>", "\n", s, flags=re.I)
    s = re.sub(r"</(p|div|li|h[1-6]|table)>", "\n", s, flags=re.I)
    s = re.sub(r"<br[^>]*>", "\n", s, flags=re.I)
    s = re.sub(r"<[^>]+>", "", s)
    s = H.unescape(s).replace("\xa0", " ")
    lines = [re.sub(r"[ \t]+", " ", ln).strip(" |") for ln in s.split("\n")]
    return "\n".join(ln for ln in (l.strip() for l in lines) if ln)


def norm(s):
    return re.sub(r"[\s\W_]+", "", s)


def grams(s, n=8):
    return set(s[i:i + n] for i in range(0, max(0, len(s) - n + 1)))


# ── DP elements 기반 섹션 청킹 (R7~R10) ──────────────────────
def base_level(e):
    """1순위 경계: 숫자 / 로마자 / 동그라미숫자 / 가나다."""
    t = e["content"]["text"].strip()
    if re.match(r"^[□◦☞※<\[○●▣■◇▶]", t):
        return 0
    if "\n" in t:                        # 제목은 한 줄 — 여러 줄이면 목록/본문
        return 0
    short = len(t) < 50
    is_head = e["category"] == "heading1"
    if (RE_L1.match(t) or RE_L1_ROMAN.match(t)) and (is_head or short):
        return 1
    if RE_L1_NODOT.match(t) and is_head:
        return 1
    if (RE_L2.match(t) or RE_GA.match(t)) and (is_head or short):
        return 2
    return 0


def pick_marker(els):
    """B1: 문서의 경계 기준 판정. 반환 ('base'|마커문자|'heading', 설명)
    1순위 숫자·로마자·①·가. → 2순위 □○●▣■◇▶ 승격 → 3순위 DP heading1(짧은 줄)"""
    if sum(1 for e in els if base_level(e)) >= 2:
        return None                       # 1순위: 기본 규칙 사용
    for m in MARKERS:                     # 2순위: 마커 승격
        n = sum(1 for e in els
                if e["content"]["text"].strip().startswith(m)
                and len(e["content"]["text"].strip()) < 60
                and "\n" not in e["content"]["text"])
        if n >= 2:
            return m
    # 3순위: 마커가 아예 없는 문서 — DP가 제목이라 한 짧은 줄을 경계로 인정
    #   (예: "지원개요" "신청·접수" "문 의 처" 처럼 굵은 글씨만으로 목차를 만든 지자체 공고)
    n = sum(1 for e in els if is_bare_heading(e))
    if n >= 2:
        return "\x00heading"             # 특수 표식
    return None


def is_bare_heading(e):
    """마커 없는 제목: DP가 heading1으로 분류 + 한 줄 + 20자 미만 + 마커·숫자로 시작 안 함."""
    if e["category"] != "heading1":
        return False
    t = e["content"]["text"].strip()
    if not t or "\n" in t or len(t) >= 12:      # 실측: 진짜 목차는 4~11자
        return False                            # 15자+ = 공고번호·본문 문장
    if re.match(r"^[0-9\[(<【〈〔□○●▣■◇▶◦❍❑▪▫◎☞※-]", t):
        return False                            # 마커로 시작하면 위 단계에서 처리
    return True


def boundary_level(e, marker=None):
    """marker가 지정되면 그 마커로 시작하는 짧은 줄을 경계(레벨1)로 인정."""
    if marker == "\x00heading":
        return 1 if is_bare_heading(e) else 0
    if marker:
        t = e["content"]["text"].strip()
        if t.startswith(marker) and len(t) < 60 and "\n" not in t:
            return 1
        return 0                         # B2: 승격 모드에선 다른 마커는 전부 내용
    return base_level(e)


def render(e):
    return (e["content"]["markdown"] if e["category"] == "table"
            else e["content"]["text"]).strip()


def hard_split(text, limit=LIMIT):
    """□ 경계가 없어도 반드시 limit 이하로: 줄(표는 행) 단위로 눌러 담기.
    줄 하나가 limit를 넘는 초장문(개행 없는 통짜 표 등)은 limit 크기로
    가위질하되 100자씩 겹쳐(오버랩) 절단면의 문맥이 한쪽에는 온전히 남게 한다."""
    if len(text) <= limit:
        return [text]
    parts, cur = [], ""
    for line in text.split("\n"):
        if len(line) > limit:              # 개행 없는 초장문 → 가위질(+오버랩)
            if cur:
                parts.append(cur)
                cur = ""
            step = limit - 100             # 100자씩 겹치며 전진 (임의 절단 보상)
            parts.extend(line[i:i + limit] for i in range(0, len(line), step))
            continue
        if len(cur) + len(line) > limit and cur:
            parts.append(cur)
            cur = line
        else:
            cur += ("\n" if cur else "") + line
    if cur:
        parts.append(cur)
    return parts


def size_split(text, limit=LIMIT):
    if len(text) <= limit:
        return [text]
    pieces = re.split(r"\n(?=□)", text)          # 1차: □ 항목 경계
    parts, cur = [], ""
    for p in pieces:
        if len(cur) + len(p) > limit and cur:
            parts.append(cur)
            cur = p
        else:
            cur += ("\n" if cur else "") + p
    if cur:
        parts.append(cur)
    out = []
    for p in parts:                               # 2차: 그래도 크면 줄 단위 강제 분할
        out.extend(hard_split(p, limit))
    return out


def merge_small(pieces, min_chars=200, limit=LIMIT):
    """너무 잘게 난 조각(제목 한 줄 수준)은 앞 조각에 붙임."""
    merged = []
    for sec, t in pieces:
        if merged and len(t) < min_chars and len(merged[-1][1]) + len(t) < limit + 300:
            merged[-1] = (merged[-1][0], merged[-1][1] + "\n" + t)
        else:
            merged.append((sec, t))
    return merged


def chunk_elements(els, source_label):
    els = [e for e in els if e["category"] not in ("footer", "header")]  # R7
    marker = pick_marker(els)                                            # B1
    n_bound = sum(1 for e in els if boundary_level(e, marker))
    out = []
    if n_bound < 2:
        # 안전망: 구조 없는 문서(편람·매뉴얼·표덤프) → 문단 뭉치기
        paras = [render(e) for e in els if render(e)]
        cur = ""
        for p in paras:
            if len(p) > LIMIT:                    # 거대 단일 요소(대형 표)는 행 단위 분할
                if cur:
                    out.append(("", cur))
                    cur = ""
                out.extend(("", piece) for piece in hard_split(p))
            elif len(cur) + len(p) > 1000 and cur:
                out.append(("", cur))
                cur = p
            else:
                cur += ("\n" if cur else "") + p
        if cur:
            out.append(("", cur))
        return merge_small(out), "문단뭉치기"
    sections, path, buf = [], ["머리말"], []

    def flush():
        if buf:
            sections.append((" > ".join(path), "\n".join(buf)))
            buf.clear()

    for e in els:
        lv = boundary_level(e, marker)
        t = render(e)
        if lv == 1:
            flush()
            path[:] = [e["content"]["text"].strip()]
        elif lv == 2:
            flush()
            path[:] = [path[0], e["content"]["text"].strip()]
        if t:
            buf.append(t)
    flush()
    for sec_path, text in sections:
        for part in size_split(text):
            out.append((sec_path, part))
    label = "" if not marker else ("(제목줄)" if marker == "\x00heading" else f"(마커 {marker})")
    return merge_small(out), "섹션분할" + label


# ── 공고 1건 처리 ────────────────────────────────────────────
def chunk_sn(sn):
    header, meta = build_header(sn)
    chunks, notes = [], []

    def add(source, section, text):
        if len(text.strip()) < 30:      # R11
            return
        label = f"{source}{' > ' + section if section else ''}"
        chunks.append({"doc_key": f"B:{sn}", "chunk_index": len(chunks),
                       "source": source, "section": section,
                       "n_chars": len(text),
                       "text": f"{header}\n({label})\n{text.strip()}"})

    # 첨부 DP 결과 수집 (+ 같은 공고 안의 중복 문서 제거 — 예: 662의 hwp수정본/pdf원본)
    parse_dir = PARSE / sn
    loaded = []
    for rawp in (sorted(parse_dir.glob("*/raw.json")) if parse_dir.is_dir() else []):
        d = json.loads(rawp.read_text(encoding="utf-8"))
        loaded.append([rawp, d, d.get("content", {}).get("text") or ""])
    docs = []
    for item in loaded:
        dup_of = None
        g_new = grams(norm(item[2]))
        for kept in docs:
            g_old = grams(norm(kept[2]))
            inter = len(g_new & g_old)
            if g_new and g_old and inter / min(len(g_new), len(g_old)) >= 0.9:
                dup_of = kept
                break
        if dup_of is None:
            docs.append(item)
        elif "수정" in item[0].parent.name and "수정" not in dup_of[0].parent.name:
            notes.append(f"중복 문서 교체: '{dup_of[0].parent.name}' → 수정본 '{item[0].parent.name}' 사용")
            docs[docs.index(dup_of)] = item
        else:
            notes.append(f"중복 문서 스킵: '{item[0].parent.name}' ('{dup_of[0].parent.name}'과 90%+ 동일)")
    attach_texts = [t for _, _, t in docs]

    # 개요(bizOutlCn): B형은 짧은 요약이라 기본 포함. 첨부에 90%+ 포함되면 스킵
    overview = clean_html(meta.get("bizOutlCn") or "")
    ov_norm = norm(overview)
    if ov_norm:
        skip_why = ""
        if docs:
            og, ag = grams(ov_norm), grams(norm("".join(attach_texts)))
            cov = len(og & ag) / len(og) if og else 0
            if cov >= 0.9:
                skip_why = f"개요의 {cov:.0%}가 첨부에 포함 (R3)"
        if skip_why:
            notes.append(f"개요 스킵 — {skip_why}")
        else:
            # 신청방법·문의처는 개요에 없으므로 메타에서 덧붙임 (검색 가치 높음)
            extra = []
            if meta.get("bizAplyMthdExpln"):
                extra.append("신청방법: " + clean_html(meta["bizAplyMthdExpln"]))
            if meta.get("enqrNm"):
                extra.append("문의처: " + str(meta["enqrNm"]))
            if meta.get("pbancUrlAddr"):
                extra.append("원문: " + str(meta["pbancUrlAddr"]))
            full = overview + ("\n" + "\n".join(extra) if extra else "")
            for part in size_split(full):
                add("개요", "", part)

    # 첨부 청킹
    for rawp, d, _t in docs:
        fname = rawp.parent.name
        pieces, mode = chunk_elements(d.get("elements", []), fname)
        notes.append(f"첨부 '{fname}' → {mode}, {len(pieces)}조각")
        for section, text in pieces:
            add(f"첨부:{fname}", section, text)

    # 저장
    OUT.mkdir(parents=True, exist_ok=True)
    REVIEW.mkdir(parents=True, exist_ok=True)
    outp = OUT / f"chunks_B{sn}.jsonl"
    with open(outp, "w", encoding="utf-8") as f:
        for c in chunks:
            f.write(json.dumps(c, ensure_ascii=False) + "\n")
    write_review(sn, meta, chunks, notes)

    print(f"[B:{sn}] 청크 {len(chunks)}개 → {outp.name}")
    for n in notes:
        print(f"    {n}")
    return len(chunks)


# ── 검수 뷰어 ────────────────────────────────────────────────
def write_review(sn, meta, chunks, notes):
    cards = []
    for c in chunks:
        m_line, p_line, *body = c["text"].split("\n", 2)
        cards.append(f"""
    <div class="card"><div class="head"><span class="idx">c{c['chunk_index']:02d}</span>
      <span class="path">{H.escape(c['source'])}{' &gt; ' + H.escape(c['section']) if c['section'] else ''}</span>
      <span class="len">{c['n_chars']:,}자</span></div>
      <pre>{H.escape(body[0] if body else '')}</pre></div>""")
    page = f"""<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8">
<title>B:{sn} 청크 검수</title><style>
body{{font-family:'Malgun Gothic',sans-serif;background:#f4f6fa;margin:0;padding:24px;color:#223}}
h1{{font-size:19px;color:#1a2e5a}} .sub{{color:#678;font-size:13px;margin-bottom:6px}}
.note{{background:#fff8e6;border-left:4px solid #d69e2e;padding:6px 12px;font-size:13px;margin:4px 0}}
.card{{background:#fff;border:1px solid #dde5f0;border-left:6px solid #2b6cb0;border-radius:8px;margin:12px auto;max-width:920px;padding:12px 18px}}
.head{{display:flex;gap:12px;align-items:baseline;margin-bottom:6px}}
.idx{{font-family:Consolas,monospace;background:#1a2e5a;color:#fff;padding:1px 8px;border-radius:10px;font-size:12px}}
.path{{font-weight:700;font-size:13.5px;color:#2b6cb0}} .len{{margin-left:auto;color:#889;font-size:12px}}
pre{{white-space:pre-wrap;font-family:'Malgun Gothic',sans-serif;font-size:13px;line-height:1.6;margin:0;max-height:320px;overflow-y:auto}}
</style></head><body>
<h1>B:{sn} — {H.escape(meta.get("linkPbancNm", ""))}</h1>
<div class="sub">청크 {len(chunks)}개 · 카드 1장 = DB 1행 · 메타헤더는 전 청크 공통이라 생략 표시</div>
{''.join(f'<div class="note">{H.escape(n)}</div>' for n in notes)}
{''.join(cards)}</body></html>"""
    (REVIEW / f"B{sn}.html").write_text(page, encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--sn")
    g.add_argument("--all", action="store_true")
    args = ap.parse_args()
    if args.sn:
        chunk_sn(args.sn)
    else:
        total = 0
        for p in sorted((DATA / "b_detail").glob("*.json")):
            total += chunk_sn(p.stem)
        print(f"\n전체 완료 — 총 {total}개 청크")
    print("검수 뷰어: rag/chunking/review/")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main()
