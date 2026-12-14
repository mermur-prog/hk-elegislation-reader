#!/usr/bin/env python3
"""Strict QA repair pass across all 3,174 chapters fixing every data issue caught by audit_all.py:
1. Eliminate all nested [[ref:...[[ref:...]]]] tags and broken refs -> 0.
2. Link unlinked cross-ordinance section refs:
   - EN: 'section 137B of the Banking Ordinance ([[ref:cap:155|Cap. 155]])' -> [[ref:155:s137B|section 137B]]
   - TC: '([[ref:cap:155|第155章]])第137B條' -> [[ref:155:s137B|第137B條]]
3. Repair remaining self-cap mislinks next to external Ordinances (including flush '(1)', glosses,
   amending Ordinances '(Amendment)', schedule-prefixed refs, and TC '該條例' / '[[ref:cap:X]]').
4. Repair Schedule-Part & Schedule-Section mislinks ('Part I of Schedule 1' / '附表1第I部' -> sch1:P1 or unlink).
5. Re-link remaining plain-text 'Cap. X' / '第X章' outside repealed/historical notes.
6. Fix 'scope_id: MAIN' -> 'ordinance' and prune noisy pseudo-definitions ('In these rules', 'a person', etc.)."""
from __future__ import annotations
import concurrent.futures
import json
import os
import re
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CH_DIR = ROOT / "public" / "chapters"
TITLES_JS = ROOT / "public" / "titles.js"

REF_RE = re.compile(r"\[\[ref:([^|\]]+)\|([^\]]+)\]\]")
REF_SPLIT_RE = re.compile(r"(\[\[ref:[^|\]]+\|[^\]]+\]\])")

NOISY_DEF_EN_RE = re.compile(
    r"^(?:in\s+these\s+(?:rules|regulations|by-laws|orders)|the\s+ordinance|a\s+person|"
    r"the\s+extinguishment\s+at|the\s+term\s+|in\s+this\s+|for\s+the\s+purposes?)\b",
    re.I,
)
ROMAN_MAP = {
    "I": "1", "II": "2", "III": "3", "IV": "4", "V": "5", "VI": "6", "VII": "7",
    "VIII": "8", "IX": "9", "X": "10", "XI": "11", "XII": "12", "XIII": "13",
    "XIV": "14", "XV": "15", "XVI": "16", "XVII": "17", "XVIII": "18", "XIX": "19", "XX": "20",
}


def load_title_maps():
    raw = TITLES_JS.read_text(encoding="utf-8")
    m = re.search(r"window\.HK_TITLES\s*=\s*(\{.*\})\s*;?\s*$", raw, re.S)
    titles = json.loads(m.group(1))
    en_to_cap, tc_to_cap = {}, {}
    for cap, pair in titles.items():
        if isinstance(pair, list) and len(pair) >= 2:
            if pair[0]:
                en_to_cap[pair[0].strip().lower()] = cap
            if pair[1]:
                tc_to_cap[pair[1].strip()] = cap
    return en_to_cap, tc_to_cap


CAP_TARGETS: dict[str, set[str]] = {}
CAP_TARGETS_LOWER: dict[str, dict[str, str]] = {}
ALL_CAPS: set[str] = set()
EN_TITLES: dict[str, str] = {}
TC_TITLES: dict[str, str] = {}


def init_worker(targets, targets_lower, all_caps, en_t, tc_t):
    global CAP_TARGETS, CAP_TARGETS_LOWER, ALL_CAPS, EN_TITLES, TC_TITLES
    CAP_TARGETS = targets
    CAP_TARGETS_LOWER = targets_lower
    ALL_CAPS = all_caps
    EN_TITLES = en_t
    TC_TITLES = tc_t


def apply_outside_refs(text: str, fn) -> str:
    parts = REF_SPLIT_RE.split(text)
    for i in range(0, len(parts), 2):
        if parts[i]:
            parts[i] = fn(parts[i])
    return "".join(parts)


def resolve_target(cap: str, tid: str) -> str | None:
    valid = CAP_TARGETS.get(cap)
    if not valid:
        return None
    if tid in valid:
        return tid
    return CAP_TARGETS_LOWER.get(cap, {}).get(tid.lower())


def fix_nested(text: str) -> tuple[str, int]:
    """Unwrap any accidental nested [[ref:A|...[[ref:B|lbl]]...]] cleanly."""
    n = 0
    while re.search(r"\[\[ref:[^\]]*\[\[ref:", text):
        # Replace inner [[ref:...|lbl]] inside an outer [[ref:...]] with lbl
        new_t = re.sub(
            r"(\[\[ref:[^|\]]+\|[^\]]*?)\[\[ref:[^|\]]+\|([^\]]+)\]\]([^\]]*\]\])",
            r"\1\2\3",
            text,
        )
        if new_t == text:
            # Fallback: strip outermost
            new_t = re.sub(r"\[\[ref:[^|\]]+\|(?=\[\[ref:)", "", text)
            if new_t == text:
                break
        text = new_t
        n += 1
    return text, n


def norm_part_tok(tok: str) -> str:
    t = tok.strip().upper()
    m = re.match(r"^([IVX]+)([A-Z]*)$", t)
    if m and m.group(1) in ROMAN_MAP:
        return "P" + ROMAN_MAP[m.group(1)] + m.group(2)
    return "P" + t


def repair_text(text: str, lang: str, cap: str, inactive: bool) -> tuple[str, dict]:
    c = {"nested": 0, "sch_unit": 0, "cross_relink": 0, "cross_unlink": 0, "new_cross": 0, "new_cap": 0, "broken": 0}
    if not text:
        return text, c

    # 1. Fix any nested refs first
    if "[[ref:" in text:
        text, nn = fix_nested(text)
        c["nested"] += nn

    if inactive:
        return text, c

    cap_esc = re.escape(cap)
    self_ref_pat = rf"\[\[ref:{cap_esc}:(?:s[0-9A-Za-z]+|P[0-9A-Za-z]+(?::D[0-9A-Za-z]+)?|sch[0-9A-Za-z]+:s[0-9A-Za-z]+)\|[^\]]+\]\]"

    # 2. Repair Schedule-Part / Schedule-Section mislinks BEFORE cross-cap pass:
    #    e.g. [[ref:10:P1|Part I]] of [[ref:10:sch1|Schedule 1]] -> [[ref:10:sch1:P1|Part I]] (or unlink)
    #    e.g. [[ref:10:sch1|附表1]][[ref:10:P1|第I部]] -> [[ref:10:sch1:P1|第I部]] (or unlink)
    if lang == "en":
        sch_part_en = re.compile(
            rf"\[\[ref:{cap_esc}:(P[0-9A-Za-z]+(?::D[0-9A-Za-z]+)?|s[0-9A-Za-z]+)\|([^\]]+)\]\]"
            rf"(\s+of\s+(?:the\s+)?(?:\[\[ref:{cap_esc}:(sch[0-9A-Za-z]+)\|[^\]]+\]\]|Schedule\s+([0-9]+[A-Z]*)|Schedule\b))"
        )
        def repl_sp_en(m):
            tid, lbl, suffix, sch_a, sch_b = m.group(1), m.group(2), m.group(3), m.group(4), m.group(5)
            sch_id = sch_a or (f"sch{sch_b}" if sch_b else "sch0")
            c["sch_unit"] += 1
            cand = resolve_target(cap, f"{sch_id}:{tid}")
            if not cand and sch_id == "sch0":
                cand = resolve_target(cap, f"sch1:{tid}")
            if cand:
                return f"[[ref:{cap}:{cand}|{lbl}]]{suffix}"
            return lbl + suffix
        text = sch_part_en.sub(repl_sp_en, text)
    else:
        sch_part_tc = re.compile(
            rf"(\[\[ref:{cap_esc}:(sch[0-9A-Za-z]+)\|[^\]]+\]\]|附表\s*([0-9]+[A-Z]*))\s*"
            rf"\[\[ref:{cap_esc}:(P[0-9A-Za-z]+(?::D[0-9A-Za-z]+)?|s[0-9A-Za-z]+)\|([^\]]+)\]\]"
        )
        def repl_sp_tc(m):
            prefix, sch_a, sch_b, tid, lbl = m.group(1), m.group(2), m.group(3), m.group(4), m.group(5)
            sch_id = sch_a or f"sch{sch_b}"
            c["sch_unit"] += 1
            cand = resolve_target(cap, f"{sch_id}:{tid}")
            if cand:
                return f"{prefix}[[ref:{cap}:{cand}|{lbl}]]"
            return prefix + lbl
        text = sch_part_tc.sub(repl_sp_tc, text)

    # 3. Repair remaining self-cap mislinks next to external Ordinances (expanded patterns)
    def rewrite_self_chain(chain: str, target_cap: str | None) -> str:
        def r_one(rm):
            tid, lbl = rm.group(1), rm.group(2)
            # Strip any accidental local sch prefix when re-linking to another cap
            clean_tid = re.sub(r"^sch[0-9A-Za-z]+:", "", tid) if ":" in tid else tid
            if target_cap and target_cap != cap:
                hit = resolve_target(target_cap, clean_tid)
                if hit:
                    c["cross_relink"] += 1
                    return f"[[ref:{target_cap}:{hit}|{lbl}]]"
            c["cross_unlink"] += 1
            return lbl
        return re.sub(rf"\[\[ref:{cap_esc}:([^|\]]+)\|([^\]]+)\]\]", r_one, chain)

    if lang == "en":
        # Linear-time (zero backtracking) match for 1..6 self-cap refs + optional short suffix before 'of <External Ordinance>'
        en_mis = re.compile(
            rf"({self_ref_pat}(?:\([0-9a-zA-Z]+\)){{0,3}}(?: (?:,|and|or|to) (?:{self_ref_pat}|[0-9]+[A-Z]*(?:\([0-9a-zA-Z]+\)){{0,2}}|\([0-9a-zA-Z]+\))|,\s*(?:{self_ref_pat}|[0-9]+[A-Z]*(?:\([0-9a-zA-Z]+\)){{0,2}}|\([0-9a-zA-Z]+\))){{0,6}}(?:\s*\([^()]{{1,35}}\))?)"
            rf"(\s+of\s+(?:(?:the\s+)?(?P<title>[A-Z][A-Za-z0-9()’' ,.\-&]{{2,95}}?(?:Ordinance|Regulations?|Rules|Order|By-laws?))(?:\s+(?:19|20)\d\d)?(?:\s*\(\s*(?:\[\[ref:cap:(?P<cap1>[0-9A-Za-z]+)\|[^\]]+\]\]|Cap\.\s*(?P<cap2>[0-9A-Za-z]+))[^\)]*\))?|"
            rf"(?:\[\[ref:cap:(?P<cap3>[0-9A-Za-z]+)\|[^\]]+\]\]|Cap\.\s*(?P<cap4>[0-9A-Za-z]+))|"
            rf"(?P<generic>(?:that|the\s+predecessor|the\s+repealed|the\s+former|any\s+other|another)\s+(?:Ordinance|Regulation|Rules|Order|enactment))))"
        )
        def repl_en_mis(m):
            chain, suffix = m.group(1), m.group(2)
            title = (m.group("title") or "").strip()
            t_cap = m.group("cap1") or m.group("cap2") or m.group("cap3") or m.group("cap4")
            # Amending ordinances (e.g. "Inland Revenue (Amendment) (No. 5) Ordinance") are NOT current Cap!
            if "(amendment)" in title.lower():
                t_cap = None
            elif not t_cap and title:
                t_cap = EN_TITLES.get(re.sub(r"\s+", " ", title).lower())
            if t_cap and t_cap.upper() == cap.upper():
                return m.group(0)
            return rewrite_self_chain(chain, t_cap.upper() if t_cap else None) + suffix
        text = en_mis.sub(repl_en_mis, text)

        # 4. Link UNLINKED cross-ordinance EN sections:
        #    "section 137B of the Banking Ordinance ([[ref:cap:155|Cap. 155]])"
        en_new_cross = re.compile(
            r"(?<!\|)\b((?:section|s\.|regulation|reg\.|rule|r\.|article)\s*([0-9]+[A-Z]*)(?:\([0-9a-zA-Z]+\))*)"
            r"(\s+of\s+(?:the\s+)?[A-Z][A-Za-z0-9()’' ,\-&]{2,95}?\(\s*\[\[ref:cap:([0-9A-Za-z]+)\|[^\]]+\]\]\s*\))"
        )
        def repl_en_new(m):
            full_sec, num, suffix, t_cap = m.group(1), m.group(2), m.group(3), m.group(4)
            if t_cap.upper() == cap.upper():
                return m.group(0)
            hit = resolve_target(t_cap, f"s{num}") or resolve_target(t_cap.upper(), f"s{num}")
            if hit:
                c["new_cross"] += 1
                actual_cap = t_cap if t_cap in CAP_TARGETS else t_cap.upper()
                return f"[[ref:{actual_cap}:{hit}|{full_sec}]]{suffix}"
            return m.group(0)
        text = en_new_cross.sub(repl_en_new, text)

        # 5. Re-link remaining plain-text Cap. X (outside repealed/historical notes)
        if "Cap." in text and not re.search(r"^\s*\((?:Repealed|Omitted)", text, re.I):
            def link_caps_en(seg):
                def rc(m):
                    tc = m.group(1).upper()
                    if tc in ALL_CAPS and tc != cap.upper():
                        # Skip historical editions like "Cap. 155 1983 Ed."
                        after = seg[m.end():m.end() + 12]
                        if re.match(r"\s+19\d\d\s+Ed", after):
                            return m.group(0)
                        c["new_cap"] += 1
                        return f"[[ref:cap:{tc}|{m.group(0)}]]"
                    return m.group(0)
                return re.sub(r"\bCap\.\s*([0-9]+[A-Z]*)\b", rc, seg)
            text = apply_outside_refs(text, link_caps_en)
    else:
        # TC: repair remaining self-cap mislinks after ([[ref:cap:X|...]]) / 《Title》 / 該條例
        tc_mis = re.compile(
            rf"(?P<prefix>(?:《(?P<title>[^》]{{2,45}})》\s*(?:[(（]\s*\[\[ref:cap:(?P<cap1>[0-9A-Za-z]+)\|[^\]]+\]\]\s*[)）])?|"
            rf"[(（]?\s*\[\[ref:cap:(?P<cap2>[0-9A-Za-z]+)\|[^\]]+\]\]\s*[)）]?|"
            rf"(?P<generic>該條例|前身條例|原有條例|任何其他條例|其他條例))[\s的]{{0,3}})"
            rf"(?P<chain>{self_ref_pat}(?:\s*(?:、|及|或|至)\s*(?:{self_ref_pat}|[0-9]+[A-Z]*(?:\([^)]+\)){{0,2}})){{0,6}})"
        )
        def repl_tc_mis(m):
            prefix, chain = m.group("prefix"), m.group("chain")
            title = (m.group("title") or "").strip()
            t_cap = m.group("cap1") or m.group("cap2")
            if "修訂)" in title or "修訂）" in title:
                t_cap = None
            elif not t_cap and title:
                t_cap = TC_TITLES.get(title)
            if t_cap and t_cap.upper() == cap.upper():
                # Keep self-cap link ONLY if it literally references this same Cap by number
                return m.group(0)
            return prefix + rewrite_self_chain(chain, t_cap.upper() if t_cap else None)
        text = tc_mis.sub(repl_tc_mis, text)

        # 4. Link UNLINKED cross-ordinance TC sections: "([[ref:cap:155|第155章]])第137B條"
        tc_new_cross = re.compile(
            r"(\[\[ref:cap:([0-9A-Za-z]+)\|[^\]]+\]\][)）]\s*)"
            r"(第\s*([0-9]+[A-Z]*)(?:\([^)（）]{1,12}\))*\s*條)"
        )
        def repl_tc_new(m):
            prefix, t_cap, full_sec, num = m.group(1), m.group(2), m.group(3), m.group(4)
            if t_cap.upper() == cap.upper():
                return m.group(0)
            hit = resolve_target(t_cap, f"s{num}") or resolve_target(t_cap.upper(), f"s{num}")
            if hit:
                c["new_cross"] += 1
                actual_cap = t_cap if t_cap in CAP_TARGETS else t_cap.upper()
                return f"{prefix}[[ref:{actual_cap}:{hit}|{full_sec}]]"
            return m.group(0)
        text = tc_new_cross.sub(repl_tc_new, text)

        # 5. Re-link remaining plain-text 第X章
        if "章" in text and not re.search(r"^\s*\((?:由.+廢除|已廢除|已略去|已失時效)", text):
            def link_caps_tc(seg):
                def rc(m):
                    tc = m.group(1).upper()
                    if tc in ALL_CAPS and tc != cap.upper():
                        c["new_cap"] += 1
                        return f"[[ref:cap:{tc}|{m.group(0)}]]"
                    return m.group(0)
                return re.sub(r"第\s*([0-9]+[A-Z]*)\s*章", rc, seg)
            text = apply_outside_refs(text, link_caps_tc)

    # 6. Final strict integrity check: guarantee 0 broken refs
    def validate_one(m):
        key, lbl = m.group(1), m.group(2)
        if key.startswith("cap:"):
            if key[4:] in ALL_CAPS:
                return m.group(0)
            c["broken"] += 1
            return lbl
        if key.startswith("href:"):
            c["broken"] += 1
            return lbl
        ci = key.find(":")
        if ci <= 0:
            c["broken"] += 1
            return lbl
        tc, tid = key[:ci], key[ci + 1:]
        hit = resolve_target(tc, tid)
        if hit:
            return f"[[ref:{tc}:{hit}|{lbl}]]" if hit != tid else m.group(0)
        c["broken"] += 1
        return lbl

    if "[[ref:" in text:
        text = REF_RE.sub(validate_one, text)

    return text, c


def process_one(path_str: str) -> dict:
    p = Path(path_str)
    ch = json.loads(p.read_text(encoding="utf-8"))
    cap = ch["cap"]
    totals = {"nested": 0, "sch_unit": 0, "cross_relink": 0, "cross_unlink": 0, "new_cross": 0, "new_cap": 0, "broken": 0, "scope_fixed": 0, "bad_defs_pruned": 0}
    changed = False

    for sec in (ch.get("sections") or {}).values():
        inactive = sec.get("status") in ("repealed", "omitted")
        for field, lang in (("en", "en"), ("tc", "tc")):
            val = sec.get(field)
            if val:
                nv, c = repair_text(val, lang, cap, inactive)
                if nv != val:
                    sec[field] = nv
                    changed = True
                for k, v in c.items():
                    totals[k] += v

    # Clean definitions: fix scope_id='MAIN', prune noisy pseudo-terms, and repair refs inside def bodies
    defs = ch.get("definitions") or {}
    new_defs = {}
    for did, d in defs.items():
        en_t = (d.get("en") or "").strip()
        if d.get("cap") == cap and en_t and (len(en_t) > 65 or NOISY_DEF_EN_RE.match(en_t)):
            totals["bad_defs_pruned"] += 1
            changed = True
            continue
        if d.get("scope") == "part" and d.get("scope_id") == "MAIN":
            d["scope"] = "ordinance"
            d["scope_id"] = ""
            totals["scope_fixed"] += 1
            changed = True
        dcap = d.get("cap") or cap
        for field, lang in (("def_en", "en"), ("def_tc", "tc")):
            val = d.get(field)
            if val:
                nv, c = repair_text(val, lang, dcap, False)
                if nv != val:
                    d[field] = nv
                    changed = True
                for k, v in c.items():
                    totals[k] += v
        new_defs[did] = d

    if len(new_defs) != len(defs):
        ch["definitions"] = new_defs

    if changed:
        p.write_text(json.dumps(ch, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return totals


def main():
    t0 = time.time()
    files = sorted(str(p) for p in CH_DIR.glob("*.json"))
    en_t, tc_t = load_title_maps()
    targets, targets_lower, all_caps = {}, {}, set()
    for f in files:
        ch = json.loads(Path(f).read_text(encoding="utf-8"))
        c = ch["cap"]
        all_caps.add(c)
        s = set((ch.get("sections") or {}).keys()) | set((ch.get("units") or {}).keys())
        targets[c] = s
        targets_lower[c] = {k.lower(): k for k in s}

    agg = {}
    with concurrent.futures.ProcessPoolExecutor(
        max_workers=min(8, os.cpu_count() or 4),
        initializer=init_worker,
        initargs=(targets, targets_lower, all_caps, en_t, tc_t),
    ) as ex:
        for res in ex.map(process_one, files, chunksize=40):
            for k, v in res.items():
                agg[k] = agg.get(k, 0) + v

    print(f"Strict QA repair completed across {len(files):,} chapters in {time.time()-t0:.1f}s:")
    print(json.dumps(agg, indent=2))


if __name__ == "__main__":
    main()
