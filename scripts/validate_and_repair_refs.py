#!/usr/bin/env python3
"""Global referential integrity validator & repairer across all 3,174 chapters:
1. Repairs broken Schedule-prefixed section refs whose target actually lives in the
   Main Body (e.g. 622:sch6C:s820B -> 622:s820B, 622:sch6C:s820E -> 622:s820E).
2. Fixes case mismatches in Schedule IDs (e.g. 622:sch6a:s1 -> 622:sch6A:s1).
3. Resolves or strips any remaining broken target or raw `href:...` ref so ZERO
   dead links or '外部參考' gibberish cards exist anywhere in the 3,174-chapter database."""
from __future__ import annotations
import concurrent.futures
import json
import os
import re
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CH_DIR = ROOT / "public" / "chapters"

REF_RE = re.compile(r"\[\[ref:([^|\]]+)\|([^\]]+)\]\]")

# Worker globals
CAP_TARGETS: dict[str, set[str]] = {}
CAP_TARGETS_LOWER: dict[str, dict[str, str]] = {}
ALL_CAPS: set[str] = set()


def init_worker(targets, targets_lower, all_caps):
    global CAP_TARGETS, CAP_TARGETS_LOWER, ALL_CAPS
    CAP_TARGETS = targets
    CAP_TARGETS_LOWER = targets_lower
    ALL_CAPS = all_caps


def repair_text(text: str) -> tuple[str, int, int]:
    if not text or "[[ref:" not in text:
        return text, 0, 0
    repaired = 0
    stripped = 0

    def repl(m):
        nonlocal repaired, stripped
        key, label = m.group(1), m.group(2)

        # 1. cap:<C>
        if key.startswith("cap:"):
            c = key[4:]
            if c in ALL_CAPS:
                return m.group(0)
            if c.upper() in ALL_CAPS:
                repaired += 1
                return f"[[ref:cap:{c.upper()}|{label}]]"
            stripped += 1
            return label

        # 2. href:...
        if key.startswith("href:"):
            stripped += 1
            return label

        # 3. <target_cap>:<target_id>
        colon = key.find(":")
        if colon <= 0:
            stripped += 1
            return label
        t_cap = key[:colon]
        t_id = key[colon + 1:]

        valid = CAP_TARGETS.get(t_cap)
        if valid is None:
            # Try uppercase cap
            if t_cap.upper() in CAP_TARGETS:
                t_cap = t_cap.upper()
                valid = CAP_TARGETS[t_cap]
            else:
                stripped += 1
                return label

        # Exact match!
        if t_id in valid:
            return m.group(0)

        # Case-insensitive match (e.g. sch6a:s1 -> sch6A:s1 or sch6a -> sch6A)
        lower_map = CAP_TARGETS_LOWER.get(t_cap, {})
        ci_hit = lower_map.get(t_id.lower())
        if ci_hit:
            repaired += 1
            return f"[[ref:{t_cap}:{ci_hit}|{label}]]"

        # Broken schedule-prefixed section ref (e.g. sch6C:s820B -> s820B in Main Body!)
        m_sch_sec = re.match(r"^sch[0-9A-Za-z]+:(s[0-9A-Za-z]+)$", t_id, re.I)
        if m_sch_sec:
            main_sid = m_sch_sec.group(1)
            if main_sid in valid:
                repaired += 1
                return f"[[ref:{t_cap}:{main_sid}|{label}]]"
            ci_main = lower_map.get(main_sid.lower())
            if ci_main:
                repaired += 1
                return f"[[ref:{t_cap}:{ci_main}|{label}]]"

        # Dead/non-existent target -> strip cleanly so no '外部參考' gibberish ever appears
        stripped += 1
        return label

    new_text = REF_RE.sub(repl, text)
    return new_text, repaired, stripped


def process_one(path_str: str) -> tuple[int, int]:
    p = Path(path_str)
    ch = json.loads(p.read_text(encoding="utf-8"))
    tot_r = 0
    tot_s = 0
    changed = False

    for sec in (ch.get("sections") or {}).values():
        for field in ("en", "tc"):
            val = sec.get(field)
            if val:
                nv, r, s = repair_text(val)
                if r or s:
                    sec[field] = nv
                    tot_r += r
                    tot_s += s
                    changed = True

    for d in (ch.get("definitions") or {}).values():
        for field in ("def_en", "def_tc"):
            val = d.get(field)
            if val:
                nv, r, s = repair_text(val)
                if r or s:
                    d[field] = nv
                    tot_r += r
                    tot_s += s
                    changed = True

    if changed:
        p.write_text(json.dumps(ch, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return tot_r, tot_s


def main():
    t0 = time.time()
    files = sorted(str(p) for p in CH_DIR.glob("*.json"))
    targets: dict[str, set[str]] = {}
    targets_lower: dict[str, dict[str, str]] = {}
    all_caps: set[str] = set()

    for f in files:
        ch = json.loads(Path(f).read_text(encoding="utf-8"))
        c = ch["cap"]
        all_caps.add(c)
        s = set((ch.get("sections") or {}).keys())
        s.update((ch.get("units") or {}).keys())
        targets[c] = s
        targets_lower[c] = {k.lower(): k for k in s}

    tot_r = 0
    tot_s = 0
    with concurrent.futures.ProcessPoolExecutor(
        max_workers=min(8, os.cpu_count() or 4),
        initializer=init_worker,
        initargs=(targets, targets_lower, all_caps),
    ) as ex:
        for r, s in ex.map(process_one, files, chunksize=40):
            tot_r += r
            tot_s += s

    print(
        f"Validated & repaired all {len(files):,} chapters in {time.time()-t0:.1f}s: "
        f"{tot_r:,} broken/case-mismatched refs repaired to valid targets, "
        f"{tot_s:,} dead/external href refs cleanly stripped (0 broken refs remaining).",
        flush=True,
    )


if __name__ == "__main__":
    main()
