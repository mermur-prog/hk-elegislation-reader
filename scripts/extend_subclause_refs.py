#!/usr/bin/env python3
"""Extend [[ref:<cap>:<sec_id>|<label>]] spans across all 3,174 chapters to include
immediately trailing bracketed subsection/paragraph/subparagraph continuations
belonging to the same section, e.g.:
  [[ref:622:s21|section 21(1)]], (2), (3) and (4) -> [[ref:622:s21|section 21(1), (2), (3) and (4)]]
  [[ref:622:s21|第21(1)]]、(2)、(3)及(4)條         -> [[ref:622:s21|第21(1)、(2)、(3)及(4)條]]
Only absorbs legal clause markers like (1), (2A), (a), (ii), (B) — never prose parentheticals."""
from __future__ import annotations
import concurrent.futures
import json
import os
import re
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CH_DIR = ROOT / "public" / "chapters"

# Strict legal subclause marker: (1), (2A), (a), (ab), (i), (iv), (A), (AB)
CLAUSE_MARKER = r"\((?:[0-9]+[A-Za-z]*|[a-z]{1,2}|i{1,3}|iv|vi{0,3}|ix|x|xi{0,3}|[A-Z]{1,2})\)"
CLAUSE_CHAIN = rf"{CLAUSE_MARKER}(?:{CLAUSE_MARKER})*"

# Section ref target (main body s123 or schedule sch11:s63)
SEC_REF_HEAD = r"\[\[ref:([^|\]]+:(?:sch[0-9A-Za-z]+:)?s[0-9A-Za-z]+)\|([^\]]+)\]\]"

EN_EXTEND_RE = re.compile(
    rf"{SEC_REF_HEAD}((?:\s*(?:,|and|or|to)\s*{CLAUSE_CHAIN})+)"
)
TC_EXTEND_RE = re.compile(
    rf"{SEC_REF_HEAD}((?:\s*(?:、|及|或|至)\s*{CLAUSE_CHAIN})+(?:\s*條)?)"
)


def extend_text(text: str, lang: str) -> tuple[str, int]:
    if not text or "[[ref:" not in text:
        return text, 0
    rx = EN_EXTEND_RE if lang == "en" else TC_EXTEND_RE
    count = 0

    def repl(m):
        nonlocal count
        count += 1
        ref_key, label, tail = m.group(1), m.group(2), m.group(3)
        return f"[[ref:{ref_key}|{label}{tail}]]"

    new_text = rx.sub(repl, text)
    return new_text, count


def process_one(path_str: str) -> int:
    p = Path(path_str)
    ch = json.loads(p.read_text(encoding="utf-8"))
    tot = 0
    changed = False

    for sec in (ch.get("sections") or {}).values():
        if sec.get("status") in ("repealed", "omitted"):
            continue
        for field, lang in (("en", "en"), ("tc", "tc")):
            val = sec.get(field)
            if val:
                nv, n = extend_text(val, lang)
                if n:
                    sec[field] = nv
                    tot += n
                    changed = True

    for d in (ch.get("definitions") or {}).values():
        for field, lang in (("def_en", "en"), ("def_tc", "tc")):
            val = d.get(field)
            if val:
                nv, n = extend_text(val, lang)
                if n:
                    d[field] = nv
                    tot += n
                    changed = True

    if changed:
        p.write_text(json.dumps(ch, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return tot


def main():
    t0 = time.time()
    files = sorted(str(p) for p in CH_DIR.glob("*.json"))
    tot = 0
    with concurrent.futures.ProcessPoolExecutor(max_workers=min(8, os.cpu_count() or 4)) as ex:
        for n in ex.map(process_one, files, chunksize=40):
            tot += n
    print(f"Extended {tot:,} trailing subsection/paragraph cross-references across {len(files):,} chapters in {time.time()-t0:.1f}s.", flush=True)


if __name__ == "__main__":
    main()
