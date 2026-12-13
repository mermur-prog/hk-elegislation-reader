#!/usr/bin/env python3
"""Scan all 3,174 public/chapters/*.json files and upgrade definitions to be fully scope-aware
(section / subdivision / division / part / schedule / ordinance / cross-ordinance),
preventing Part-specific definitions (e.g. Cap. 571 Part XI s. 215) from being overwritten."""
from __future__ import annotations
import concurrent.futures
import json
import os
import re
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CH_DIR = ROOT / "public" / "chapters"

# Regex for bullet definition lines emitted by build_all_chapters.py:
# EN: • judge (法官) means—...   or   • judge means...
# TC: • 法官 (judge)指 ——...     or   • 法官指...
EN_DEF_RE = re.compile(r"^\s*•\s*([A-Za-z][A-Za-z0-9\s,'’\-/]+?)\s*(?:\(([^)]{1,40})\))?\s*(?:,|means|includes|has the|shall|in relation|—see|—|refers to|\()", re.I)
TC_DEF_RE = re.compile(r"^\s*•\s*([^\s(（]{1,24}?)\s*\(([A-Za-z][A-Za-z0-9\s,'’\-/]+?)\)")

# Scope cues in lead-in lines above definitions
SCOPE_PATTERNS_EN = [
    ("section", re.compile(r"\b(?:in|for the purposes of)\s+this\s+(?:section|subsection|rule|regulation|article|paragraph)\b", re.I)),
    ("subdivision", re.compile(r"\b(?:in|for the purposes of)\s+this\s+subdivision\b", re.I)),
    ("division", re.compile(r"\b(?:in|for the purposes of)\s+this\s+division\b", re.I)),
    ("part", re.compile(r"\b(?:in|for the purposes of)\s+this\s+part\b", re.I)),
    ("schedule", re.compile(r"\b(?:in|for the purposes of)\s+this\s+schedule\b", re.I)),
    ("ordinance", re.compile(r"\b(?:in|for the purposes of)\s+this\s+(?:ordinance|regulation|order|by-law|bylaw|notice)|in\s+these\s+(?:rules|regulations|by-laws)\b", re.I)),
]

SCOPE_PATTERNS_TC = [
    ("section", re.compile(r"(?:在|就)本(?:條|款|段)(?:中|而言)")),
    ("subdivision", re.compile(r"(?:在|就)本次分部(?:中|而言)")),
    ("division", re.compile(r"(?:在|就)本分部(?:中|而言)")),
    ("part", re.compile(r"(?:在|就)本部(?:中|而言)")),
    ("schedule", re.compile(r"(?:在|就)本附表(?:中|而言)")),
    ("ordinance", re.compile(r"(?:在|就)本(?:條例|規例|規則|命令|附例|公告)(?:中|而言)")),
]


def build_section_unit_maps(units: dict) -> tuple[dict[str, str], dict[str, str]]:
    """Map each sec_id -> its containing division ID and subdivision ID."""
    sec_to_div = {}
    sec_to_subdiv = {}
    for uid, u in (units or {}).items():
        kind = u.get("kind")
        for sid in u.get("sections") or []:
            if kind == "division":
                sec_to_div[sid] = uid
            elif kind == "subdivision":
                sec_to_subdiv[sid] = uid
    return sec_to_div, sec_to_subdiv


def detect_scope_from_text(line: str, heading_en: str, heading_tc: str, sec_id: str, part_id: str, div_id: str, subdiv_id: str, lang: str) -> tuple[str, str]:
    pats = SCOPE_PATTERNS_TC if lang == "tc" else SCOPE_PATTERNS_EN
    for scope_kind, rx in pats:
        if rx.search(line):
            if scope_kind == "section":
                return ("section", sec_id)
            if scope_kind == "subdivision" and subdiv_id:
                return ("subdivision", subdiv_id)
            if scope_kind == "division" and div_id:
                return ("division", div_id)
            if scope_kind == "part":
                return ("part", part_id)
            if scope_kind == "schedule":
                return ("schedule", part_id)
            if scope_kind == "ordinance":
                return ("ordinance", "")
    # Fallback using section heading / position
    he = (heading_en or "").lower()
    ht = heading_tc or ""
    if "part " in he or "部的釋義" in ht:
        return ("part", part_id)
    if "division" in he or "分部的釋義" in ht:
        return ("division", div_id or part_id)
    if "schedule" in he or "附表的釋義" in ht or str(part_id).startswith("S"):
        return ("schedule", part_id)
    if sec_id in ("s2", "s3") or "interpretation" in he or "釋義" in ht:
        return ("ordinance", "")
    return ("section", sec_id)


def extract_scoped_defs_from_chapter(ch: dict) -> dict[str, dict]:
    cap = ch["cap"]
    sections = ch.get("sections") or {}
    units = ch.get("units") or {}
    sec_to_div, sec_to_subdiv = build_section_unit_maps(units)

    # Start with existing inherited/cross-cap definitions (where d["cap"] != cap)
    out_defs: dict[str, dict] = {}
    for did, d in (ch.get("definitions") or {}).items():
        if d.get("cap") != cap:
            nd = dict(d)
            nd.setdefault("scope", "ordinance")
            nd.setdefault("scope_id", "")
            out_defs[did] = nd

    # Re-extract ALL local bullet definitions per section with exact scope!
    for sid, sec in sections.items():
        part_id = sec.get("part") or ""
        div_id = sec_to_div.get(sid, "")
        subdiv_id = sec_to_subdiv.get(sid, "")
        sec_num = (sec.get("num") or sid).rstrip(".")
        head_en = sec.get("heading_en") or ""
        head_tc = sec.get("heading_tc") or ""

        # Parse EN bullet defs in this section
        en_bullets: list[tuple[str, str, str, str, str]] = []  # (en_term, tc_alt, full_line, scope, scope_id)
        cur_scope, cur_scope_id = detect_scope_from_text("", head_en, head_tc, sid, part_id, div_id, subdiv_id, "en")
        for line in (sec.get("en") or "").splitlines():
            sline = line.strip()
            if not sline:
                continue
            if not sline.startswith("•"):
                # Update running scope whenever a lead-in specifies "In this Part / Division / section..."
                for sk, rx in SCOPE_PATTERNS_EN:
                    if rx.search(sline):
                        cur_scope, cur_scope_id = detect_scope_from_text(sline, head_en, head_tc, sid, part_id, div_id, subdiv_id, "en")
                        break
                continue
            body = sline[1:].strip()
            m = EN_DEF_RE.match(sline)
            if m:
                en_term = m.group(1).strip().rstrip(",;:")
                tc_alt = (m.group(2) or "").strip()
                if en_term and len(en_term) <= 80:
                    en_bullets.append((en_term, tc_alt, body, cur_scope, cur_scope_id))

        # Parse TC bullet defs in this section
        tc_by_en: dict[str, tuple[str, str, str, str]] = {}
        tc_by_tc: dict[str, tuple[str, str, str, str]] = {}
        cur_tc_scope, cur_tc_scope_id = detect_scope_from_text("", head_en, head_tc, sid, part_id, div_id, subdiv_id, "tc")
        for line in (sec.get("tc") or "").splitlines():
            sline = line.strip()
            if not sline:
                continue
            if not sline.startswith("•"):
                for sk, rx in SCOPE_PATTERNS_TC:
                    if rx.search(sline):
                        cur_tc_scope, cur_tc_scope_id = detect_scope_from_text(sline, head_en, head_tc, sid, part_id, div_id, subdiv_id, "tc")
                        break
                continue
            body = sline[1:].strip()
            m = TC_DEF_RE.match(sline)
            if m:
                tc_term = m.group(1).strip()
                en_alt = m.group(2).strip().lower()
                tc_by_en[en_alt] = (tc_term, body, cur_tc_scope, cur_tc_scope_id)
                tc_by_tc[tc_term] = (tc_term, body, cur_tc_scope, cur_tc_scope_id)

        # Merge EN + TC bullets for this section with unique scoped IDs
        for en_term, tc_alt, en_body, sc, sc_id in en_bullets:
            tc_match = tc_by_en.get(en_term.lower()) or (tc_by_tc.get(tc_alt) if tc_alt else None)
            tc_term = tc_match[0] if tc_match else tc_alt
            tc_body = tc_match[1] if tc_match else ""
            # Use TC scope if EN fell back to generic but TC explicitly matched
            final_scope, final_scope_id = sc, sc_id
            if tc_match and final_scope == "ordinance" and tc_match[2] != "ordinance":
                final_scope, final_scope_id = tc_match[2], tc_match[3]

            # Special rule: Schedule 1 Part 1 of SFO (Cap. 571) is ordinance-wide interpretation!
            if cap == "571" and sid == "s1" and str(part_id).startswith("S1"):
                final_scope, final_scope_id = "ordinance", ""

            scope_tag = f"{final_scope}:{final_scope_id}" if final_scope_id else final_scope
            did = f"cap{cap}:{scope_tag}:{en_term.lower()}"
            out_defs[did] = {
                "id": did,
                "cap": cap,
                "sec_id": sid,
                "sec": f"s. {sec_num}",
                "scope": final_scope,
                "scope_id": final_scope_id,
                "en": en_term,
                "tc": tc_term,
                "def_en": en_body,
                "def_tc": tc_body,
            }

    # Also keep any existing local definitions that weren't matched by bullet regex (safety net)
    existing_en_sec = {(d["en"].lower(), d["sec_id"]) for d in out_defs.values() if d.get("cap") == cap}
    for did, d in (ch.get("definitions") or {}).items():
        if d.get("cap") == cap and (d.get("en", "").lower(), d.get("sec_id", "")) not in existing_en_sec:
            nd = dict(d)
            sid = nd.get("sec_id", "")
            sec = sections.get(sid, {})
            sc, sc_id = detect_scope_from_text(
                "", sec.get("heading_en", ""), sec.get("heading_tc", ""),
                sid, sec.get("part", ""), sec_to_div.get(sid, ""), sec_to_subdiv.get(sid, ""), "en"
            )
            nd["scope"] = sc
            nd["scope_id"] = sc_id
            out_defs[did] = nd

    return out_defs


def process_one(path_str: str) -> tuple[str, int, int]:
    p = Path(path_str)
    ch = json.loads(p.read_text(encoding="utf-8"))
    new_defs = extract_scoped_defs_from_chapter(ch)
    scoped_count = sum(1 for d in new_defs.values() if d.get("cap") == ch["cap"] and d.get("scope") not in ("ordinance", None))
    ch["definitions"] = new_defs
    p.write_text(json.dumps(ch, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return (ch["cap"], len(new_defs), scoped_count)


def main():
    t0 = time.time()
    files = sorted(str(p) for p in CH_DIR.glob("*.json"))
    total_defs = 0
    total_scoped = 0
    with concurrent.futures.ProcessPoolExecutor(max_workers=min(8, os.cpu_count() or 4)) as ex:
        for cap, ndefs, nscoped in ex.map(process_one, files, chunksize=40):
            total_defs += ndefs
            total_scoped += nscoped
    print(f"Upgraded {len(files):,} chapters in {time.time()-t0:.1f}s: {total_defs:,} total definitions ({total_scoped:,} Part/Division/Subdivision/Section-scoped).", flush=True)

    # Quick audit on Cap. 571 s. 215
    c571 = json.loads((CH_DIR / "571.json").read_text(encoding="utf-8"))
    p11_defs = [d for d in c571["definitions"].values() if d.get("sec_id") == "s215"]
    print(f"Cap. 571 s. 215 (Part XI) scoped definitions: {len(p11_defs)} -> {[(d['tc'], d['en'], d['scope'], d['scope_id']) for d in p11_defs[:8]]}")


if __name__ == "__main__":
    main()
