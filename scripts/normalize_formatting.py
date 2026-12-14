#!/usr/bin/env python3
"""Global formatting normalization across all 3,174 chapters for clean, uniform,
reader-friendly statutory typography:
1. Eliminate 4,731 stray/random single bullets (e.g. Cap. 622 s. 13 TC):
   When a marker-only line '(1)' or '(a)' is followed by a single '• <prose>' line
   (caused by HKeL XML wrapping inline prose in <def>), merge cleanly into '(1) <prose>'.
2. Merge 935 orphaned marker-only lines '(1)' / '(a)' with their immediately following
   plain prose line.
3. Expand collapsed inline '(a) ... (b) ... (c) ...' sub-paragraphs after '——' / '—'
   onto properly indented hanging-indent lines (fixing Cap. 622 s. 13(1) TC and ~9,400
   other clauses & definitions).
4. Normalize non-breaking spaces (\\xa0) and redundant whitespace cleanly."""
from __future__ import annotations
import concurrent.futures
import json
import os
import re
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CH_DIR = ROOT / "public" / "chapters"

MARKER_ONLY_RE = re.compile(r"^( *)(\((?:[0-9]+[A-Za-z]*|[a-z]{1,2}|i{1,3}|iv|vi{0,3}|ix|x|[A-Z]{1,2})\))$")
STARTS_WITH_MARKER_RE = re.compile(r"^\((?:[0-9]+[A-Za-z]*|[a-z]{1,2}|i{1,3}|iv|vi{0,3}|ix|x|[A-Z]{1,2})\)")


def split_inline_paragraphs(line: str, lang: str) -> tuple[list[str], int]:
    """If a line contains '——' (TC) or '—' (EN) followed by collapsed inline '(a)... (b)...',
    split cleanly onto indented hanging-indent lines."""
    dash = "——" if lang == "tc" else "—"
    dash_idx = line.find(dash)
    if dash_idx == -1:
        return [line], 0

    after = line[dash_idx + len(dash):]
    # Must contain both (a) and (b) after the dash to be a true collapsed paragraph list
    if lang == "tc":
        if not (re.search(r"\(a\)", after) and re.search(r"\(b\)", after)):
            return [line], 0
    else:
        if not (re.search(r"\s\(a\)\s", after) and re.search(r"\s\(b\)\s", after)):
            return [line], 0

    lead_spaces = len(line) - len(line.lstrip(" "))
    child_pad = " " * (lead_spaces + 2)
    head = line[:dash_idx + len(dash)].rstrip()
    rest = after.strip()

    # Split before each top-level paragraph marker (a), (b), (c)...
    if lang == "tc":
        parts = [p.strip() for p in re.split(r"\s+(?=\([a-z]\))", rest) if p.strip()]
    else:
        parts = [p.strip() for p in re.split(r"\s+(?=\([a-z]\)\s)", rest) if p.strip()]

    if len(parts) < 2:
        return [line], 0

    # Verify sequential (a), (b) start so we never split mid-sentence references like "(a) or (b)"
    if not (parts[0].startswith("(a)") and parts[1].startswith("(b)")):
        return [line], 0

    # Extra guard: don't split short inline refs like "(a) or (b)" where chunks are tiny (< 10 chars)
    if len(parts[0]) < 10 and len(parts[1]) < 10:
        return [line], 0

    out = [head]
    for idx, p in enumerate(parts):
        ps = p.strip()
        if not ps:
            continue
        # Check if the LAST paragraph has a trailing concluding clause after comma/space in TC (e.g. "， 則前者即屬後者的控權公司。")
        if lang == "tc" and idx == len(parts) - 1:
            m_tail = re.search(r"([，,]\s+)(則[^\n]+)$", ps)
            if m_tail:
                para_part = ps[:m_tail.start() + 1].rstrip()
                tail_part = m_tail.group(2).strip()
                out.append(f"{child_pad}{para_part}")
                out.append(f"{' ' * lead_spaces}{tail_part}")
                continue
        out.append(f"{child_pad}{ps}")
    return out, 1


def normalize_text(text: str, lang: str) -> tuple[str, dict]:
    counts = {"orphan_bullet": 0, "orphan_plain": 0, "expanded_inline": 0, "nbsp": 0}
    if not text:
        return text, counts

    if "\xa0" in text:
        counts["nbsp"] += 1
        text = text.replace("\xa0", " ")

    raw_lines = text.split("\n")
    merged: list[str] = []
    i = 0
    n = len(raw_lines)
    while i < n:
        line = raw_lines[i]
        # Clean multiple internal spaces while preserving leading indentation
        lead = len(line) - len(line.lstrip(" "))
        body_clean = re.sub(r"[ \t]{2,}", " ", line[lead:]).rstrip()
        line = (" " * lead) + body_clean

        m = MARKER_ONLY_RE.match(line)
        if m and i + 1 < n:
            nxt_raw = raw_lines[i + 1]
            nxt_lead = len(nxt_raw) - len(nxt_raw.lstrip(" "))
            nxt_clean = re.sub(r"[ \t]{2,}", " ", nxt_raw[nxt_lead:]).strip()
            if nxt_clean.startswith("• "):
                # Check whether there are multiple consecutive bullets (a real list) vs a single prose <def>
                has_next_bullet = (i + 2 < n and raw_lines[i + 2].strip().startswith("• "))
                if not has_next_bullet:
                    merged.append(f"{m.group(1)}{m.group(2)} {nxt_clean[2:].strip()}")
                    counts["orphan_bullet"] += 1
                    i += 2
                    continue
            elif nxt_clean and not STARTS_WITH_MARKER_RE.match(nxt_clean) and not nxt_clean.startswith("•"):
                merged.append(f"{m.group(1)}{m.group(2)} {nxt_clean}")
                counts["orphan_plain"] += 1
                i += 2
                continue

        merged.append(line)
        i += 1

    # Pass 2: Expand collapsed inline (a)... (b)... (c)... after —— / —
    final_lines: list[str] = []
    for line in merged:
        expanded, did = split_inline_paragraphs(line, lang)
        if did:
            counts["expanded_inline"] += 1
        final_lines.extend(expanded)

    return "\n".join(final_lines), counts


def process_one(path_str: str) -> dict:
    p = Path(path_str)
    ch = json.loads(p.read_text(encoding="utf-8"))
    agg = {"orphan_bullet": 0, "orphan_plain": 0, "expanded_inline": 0, "nbsp": 0}
    changed = False

    for sec in (ch.get("sections") or {}).values():
        for fld, lang in (("tc", "tc"), ("en", "en")):
            val = sec.get(fld)
            if val:
                nv, c = normalize_text(val, lang)
                if nv != val:
                    sec[fld] = nv
                    changed = True
                for k, v in c.items():
                    agg[k] += v

    for d in (ch.get("definitions") or {}).values():
        for fld in ("def_tc", "def_en"):
            val = d.get(fld)
            if val and "\xa0" in val:
                d[fld] = re.sub(r"[ \t]{2,}", " ", val.replace("\xa0", " ")).strip()
                changed = True

    if changed:
        p.write_text(json.dumps(ch, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return agg


def main():
    t0 = time.time()
    files = sorted(str(p) for p in CH_DIR.glob("*.json"))
    tot = {"orphan_bullet": 0, "orphan_plain": 0, "expanded_inline": 0, "nbsp": 0}
    with concurrent.futures.ProcessPoolExecutor(max_workers=min(8, os.cpu_count() or 4)) as ex:
        for res in ex.map(process_one, files, chunksize=40):
            for k, v in res.items():
                tot[k] += v
    print(f"Normalized formatting across {len(files):,} chapters in {time.time()-t0:.1f}s:")
    print(json.dumps(tot, indent=2))


if __name__ == "__main__":
    main()
