#!/usr/bin/env python3
"""Strip all [[ref:...|label]] tags from repealed/omitted sections and from
any inline repealed/omitted bracket status-note lines across all 3,174 chapters
so historical amendment citations (e.g. '(Repealed 12 of 2014 s. 5)' / '(由2014年第12號第5條廢除)')
never create false cross-references."""
from __future__ import annotations
import concurrent.futures
import json
import os
import re
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CH_DIR = ROOT / "public" / "chapters"

REF_TAG_RE = re.compile(r"\[\[ref:[^|\]]+\|([^\]]+)\]\]")
STATUS_LINE_RE = re.compile(
    r"^\s*(?:\([0-9A-Za-z]+\)\s*)?\((?:Repealed|Omitted|Expired|Spent|由.+廢除|已廢除|已略去|已失時效)",
    re.I,
)


def strip_refs(s: str) -> tuple[str, int]:
    new_s, n = REF_TAG_RE.subn(r"\1", s)
    return new_s, n


def clean_text(text: str, whole_sec_inactive: bool) -> tuple[str, int]:
    if not text or "[[ref:" not in text:
        return text, 0
    if whole_sec_inactive:
        return strip_refs(text)
    lines = text.split("\n")
    removed = 0
    for i, line in enumerate(lines):
        if "[[ref:" in line and STATUS_LINE_RE.match(line):
            lines[i], n = strip_refs(line)
            removed += n
    return ("\n".join(lines), removed) if removed else (text, 0)


def process_one(path_str: str) -> int:
    p = Path(path_str)
    ch = json.loads(p.read_text(encoding="utf-8"))
    total_removed = 0
    changed = False

    for sec in (ch.get("sections") or {}).values():
        inactive = sec.get("status") in ("repealed", "omitted")
        for field in ("en", "tc"):
            val = sec.get(field)
            if val:
                new_val, n = clean_text(val, inactive)
                if n:
                    sec[field] = new_val
                    total_removed += n
                    changed = True

    if changed:
        p.write_text(json.dumps(ch, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return total_removed


def main():
    t0 = time.time()
    files = sorted(str(p) for p in CH_DIR.glob("*.json"))
    tot = 0
    with concurrent.futures.ProcessPoolExecutor(max_workers=min(8, os.cpu_count() or 4)) as ex:
        for n in ex.map(process_one, files, chunksize=40):
            tot += n
    print(f"Cleaned {len(files):,} chapters in {time.time()-t0:.1f}s: removed {tot:,} false cross-references from repealed/omitted sections & status notes.", flush=True)


if __name__ == "__main__":
    main()
