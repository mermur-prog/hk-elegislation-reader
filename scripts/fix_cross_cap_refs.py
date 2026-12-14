#!/usr/bin/env python3
"""Global audit & repair of cross-ordinance section/unit references across all 3,174 chapters:
1. Re-links self-cap refs that actually belong to another Ordinance (e.g.
   '[[ref:622:s23|section 23]] of the Securities and Futures Ordinance ([[ref:cap:571|Cap. 571]])'
   or '[[ref:cap:571|第571章]])[[ref:622:s23|第23條]]') to the TRUE target Cap (e.g. 571:s23).
2. Unlinks self-cap refs that refer to 'that Ordinance' / 'the predecessor Ordinance' /
   '該條例' / '《前身條例》' / unresolved external Ordinances so they NEVER falsely link to
   the currently open Ordinance.
Applies cleanly to both section text (en/tc) and extracted definitions (def_en/def_tc)."""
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


def load_title_maps() -> tuple[dict[str, str], dict[str, str]]:
    """Build lowercase EN title -> cap and TC title -> cap from public/titles.js."""
    raw = TITLES_JS.read_text(encoding="utf-8")
    m = re.search(r"window\.HK_TITLES\s*=\s*(\{.*\})\s*;?\s*$", raw, re.S)
    titles = json.loads(m.group(1))
    en_to_cap: dict[str, str] = {}
    tc_to_cap: dict[str, str] = {}
    for cap, pair in titles.items():
        if not isinstance(pair, list) or len(pair) < 2:
            continue
        en, tc = (pair[0] or "").strip(), (pair[1] or "").strip()
        if en:
            en_to_cap[en.lower()] = cap
        if tc:
            tc_to_cap[tc] = cap
    return en_to_cap, tc_to_cap


# Global worker state
CAP_VALID_TARGETS: dict[str, set[str]] = {}
EN_TITLE_TO_CAP: dict[str, str] = {}
TC_TITLE_TO_CAP: dict[str, str] = {}


def init_worker(valid_targets: dict[str, set[str]], en_map: dict[str, str], tc_map: dict[str, str]):
    global CAP_VALID_TARGETS, EN_TITLE_TO_CAP, TC_TITLE_TO_CAP
    CAP_VALID_TARGETS = valid_targets
    EN_TITLE_TO_CAP = en_map
    TC_TITLE_TO_CAP = tc_map


def rewrite_chain(chain: str, cur_cap: str, target_cap: str | None) -> tuple[str, int, int]:
    """Rewrite [[ref:<cur_cap>:<tid>|label]] inside `chain` to target_cap (if valid) or strip to label."""
    relinked = 0
    unlinked = 0
    cap_esc = re.escape(cur_cap)
    valid_set = CAP_VALID_TARGETS.get(target_cap, set()) if target_cap else set()

    def repl(m):
        nonlocal relinked, unlinked
        tid, label = m.group(1), m.group(2)
        if target_cap and target_cap != cur_cap and tid in valid_set:
            relinked += 1
            return f"[[ref:{target_cap}:{tid}|{label}]]"
        unlinked += 1
        return label

    new_chain = re.sub(rf"\[\[ref:{cap_esc}:([^|\]]+)\|([^\]]+)\]\]", repl, chain)
    return new_chain, relinked, unlinked


def fix_text(text: str, lang: str, cap: str) -> tuple[str, int, int]:
    if not text or f"[[ref:{cap}:" not in text:
        return text, 0, 0

    relinked_total = 0
    unlinked_total = 0
    cap_esc = re.escape(cap)

    # A chain of 1+ self-cap refs (sections / units) connected by commas, and/or/to, or TC connectors
    en_ref = rf"\[\[ref:{cap_esc}:(?:s[0-9A-Za-z]+|P[0-9A-Za-z]+(?::D[0-9A-Za-z]+(?::SD[0-9A-Za-z]+)?)?|sch[0-9A-Za-z]+)\|[^\]]+\]\]"
    tc_ref = en_ref

    if lang == "en":
        # Pattern 1: <chain of self-cap refs> of [the <Title>] [([[ref:cap:X|...]])]
        #            or <chain> of (that|the predecessor|the repealed|any other|another) Ordinance
        en_chain_re = re.compile(
            rf"({en_ref}(?:\s*(?:,|and|or|to)\s*(?:{en_ref}|[0-9]+[A-Z]*(?:\([^)]+\))*|\([0-9a-zA-Z]+\)(?:\([0-9a-zA-Z]+\))*))*)"
            rf"(\s+of\s+(?:(?:the\s+)?(?P<title>[A-Z][A-Za-z0-9()’' ,\-&]{{2,95}}?(?:Ordinance|Regulations?|Rules|Order|By-laws?))(?:\s*\(\s*(?:\[\[ref:cap:(?P<cap1>[0-9A-Za-z]+)\|[^\]]+\]\]|Cap\.\s*(?P<cap2>[0-9A-Za-z]+))\s*\))?|"
            rf"(?:\[\[ref:cap:(?P<cap3>[0-9A-Za-z]+)\|[^\]]+\]\]|Cap\.\s*(?P<cap4>[0-9A-Za-z]+))|"
            rf"(?P<generic>(?:that|the\s+predecessor|the\s+repealed|the\s+former|any\s+other|another)\s+(?:Ordinance|Regulation|Rules|Order|enactment))))"
        )

        def repl_en(m):
            nonlocal relinked_total, unlinked_total
            chain = m.group(1)
            suffix = m.group(2)
            t_cap = m.group("cap1") or m.group("cap2") or m.group("cap3") or m.group("cap4")
            if not t_cap and m.group("title"):
                title_clean = re.sub(r"\s+", " ", m.group("title")).strip().lower()
                t_cap = EN_TITLE_TO_CAP.get(title_clean)
            if t_cap and t_cap.upper() == cap.upper():
                return m.group(0)
            new_chain, r, u = rewrite_chain(chain, cap, t_cap.upper() if t_cap else None)
            relinked_total += r
            unlinked_total += u
            return new_chain + suffix

        text = en_chain_re.sub(repl_en, text)
    else:
        # TC Pattern 1: 《Title》([[ref:cap:X|第X章]]) [的] <chain of self-cap refs>
        #               or ([[ref:cap:X|第X章]]) [的] <chain>
        #               or (該條例|《前身條例》|前身條例|任何其他條例|其他條例|《Title》) [的] <chain>
        tc_chain_re = re.compile(
            rf"(?P<prefix>(?:《(?P<title>[^》]{{2,45}})》\s*(?:[(（]\s*\[\[ref:cap:(?P<cap1>[0-9A-Za-z]+)\|[^\]]+\]\]\s*[)）])?|"
            rf"[(（]\s*\[\[ref:cap:(?P<cap2>[0-9A-Za-z]+)\|[^\]]+\]\]\s*[)）]|"
            rf"\[\[ref:cap:(?P<cap3>[0-9A-Za-z]+)\|[^\]]+\]\]|"
            rf"(?P<generic>該條例|前身條例|原有條例|任何其他條例|其他條例))[\s的]{{0,3}})"
            rf"(?P<chain>{tc_ref}(?:\s*(?:、|及|或|至)\s*(?:{tc_ref}|[0-9]+[A-Z]*(?:\([^)]+\))*))*)"
        )

        def repl_tc(m):
            nonlocal relinked_total, unlinked_total
            prefix = m.group("prefix")
            chain = m.group("chain")
            t_cap = m.group("cap1") or m.group("cap2") or m.group("cap3")
            if not t_cap and m.group("title"):
                t_cap = TC_TITLE_TO_CAP.get(m.group("title").strip())
            if t_cap and t_cap.upper() == cap.upper():
                return m.group(0)
            new_chain, r, u = rewrite_chain(chain, cap, t_cap.upper() if t_cap else None)
            relinked_total += r
            unlinked_total += u
            return prefix + new_chain

        text = tc_chain_re.sub(repl_tc, text)

    return text, relinked_total, unlinked_total


def process_one(path_str: str) -> tuple[int, int]:
    p = Path(path_str)
    ch = json.loads(p.read_text(encoding="utf-8"))
    cap = ch["cap"]
    total_r = 0
    total_u = 0
    changed = False

    for sec in (ch.get("sections") or {}).values():
        for field, lang in (("en", "en"), ("tc", "tc")):
            val = sec.get(field)
            if val:
                new_val, r, u = fix_text(val, lang, cap)
                if r or u:
                    sec[field] = new_val
                    total_r += r
                    total_u += u
                    changed = True

    for d in (ch.get("definitions") or {}).values():
        dcap = d.get("cap") or cap
        for field, lang in (("def_en", "en"), ("def_tc", "tc")):
            val = d.get(field)
            if val:
                new_val, r, u = fix_text(val, lang, dcap)
                if r or u:
                    d[field] = new_val
                    total_r += r
                    total_u += u
                    changed = True

    if changed:
        p.write_text(json.dumps(ch, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return total_r, total_u


def main():
    t0 = time.time()
    files = sorted(str(p) for p in CH_DIR.glob("*.json"))
    en_map, tc_map = load_title_maps()

    # Build lightweight lookup: cap -> set of valid section & unit IDs
    valid_targets: dict[str, set[str]] = {}
    for f in files:
        ch = json.loads(Path(f).read_text(encoding="utf-8"))
        c = ch["cap"].upper()
        s = set((ch.get("sections") or {}).keys())
        s.update((ch.get("units") or {}).keys())
        valid_targets[c] = s

    tot_r = 0
    tot_u = 0
    with concurrent.futures.ProcessPoolExecutor(
        max_workers=min(8, os.cpu_count() or 4),
        initializer=init_worker,
        initargs=(valid_targets, en_map, tc_map),
    ) as ex:
        for r, u in ex.map(process_one, files, chunksize=40):
            tot_r += r
            tot_u += u

    print(
        f"Audited & repaired {len(files):,} chapters in {time.time()-t0:.1f}s: "
        f"{tot_r:,} cross-ordinance refs re-linked to true target Cap, "
        f"{tot_u:,} false self-cap refs cleanly unlinked.",
        flush=True,
    )


if __name__ == "__main__":
    main()
