#!/usr/bin/env python3
"""Comprehensive database upgrade across all 3,174 public/chapters/*.json files:
1. Overhaul scoped defined terms (section / subdivision / division / part / schedule / ordinance):
   - Remove noisy pseudo-terms (e.g. "In this Ordinance", "In subsection")
   - Fix scope misclassifications (stop defaulting Part/Division/Subdivision "Interpretation" sections to ordinance-wide; fix sch1/schN schedule detection)
   - Extract inline non-bullet section/subdivision/division/part definitions in both EN and TC
   - Support fullwidth parentheses and broader TC/EN definition patterns
2. Scan all 3,174 chapters to enrich missing cross-references:
   - Roman & Arabic Part / Division / Subdivision / Schedule references (including context-relative "Division 4" / "第4分部" / "Subdivision 2" / "第2次分部")
   - Plain-text same-ordinance section references (single & compound: "section 98", "s. 56", "sections 12 and 13", "第98條", "第12及13條", "第12、13及14條", "第12至15條")
   - Cross-ordinance Cap. references ("Cap. 571", "第571章") verified against the 3,174-chapter index
"""
from __future__ import annotations
import concurrent.futures
import json
import os
import re
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CH_DIR = ROOT / "public" / "chapters"

# ==================== 1. SCOPED DEFINITIONS ====================

BAD_EN_TERM_PREFIX_RE = re.compile(
    r"^(?:in\s+(?:this|the|a|an|any|subsections?|sections?|parts?|divisions?|subdivisions?|schedules?|paragraphs?|relation|respect|order|accordance)|"
    r"for\s+the\s+purposes?|subject\s+to|unless\s+|where\s+|if\s+|when\s+|without\s+|"
    r"notwithstanding|despite|except|pursuant|under\s+(?:this|sections?|subsections?|parts?)|"
    r"the\s+expression|the\s+reference|a\s+reference|any\s+reference|nothing\s+in|references\s+to)\b",
    re.I,
)
BAD_TC_TERM_RE = re.compile(r"^(?:在本|就本|除文意|凡|如|除非|在不|根據|第\(|第\d)")

EN_BULLET_DEF_RE = re.compile(
    r"^\s*•\s*[“\"]?([A-Za-z][A-Za-z0-9\s,'’\-/]+?)[”\"]?\s*(?:\(([^)]{1,40})\))?\s*(?:,|means|includes|has the|shall|in relation|—see|—|refers to|\()",
    re.I,
)
TC_BULLET_DEF_RE = re.compile(
    r"^\s*•\s*[“「]?([^\s(（“「”」，,]{1,24}?)[”」]?\s*(?:[(（]([A-Za-z][A-Za-z0-9\s,'’\-/]+?)[)）])?\s*(?:指|包括|具有|的涵義|——|—|見|，|；)"
)

# Inline (non-bullet) scoped definitions inside numbered subsections, e.g.:
# (3) In this section, “relevant period” (有關期間) means ...
# (2) For the purposes of this Subdivision, "specified person" means ...
EN_INLINE_DEF_RE = re.compile(
    r"\b(?:in|for\s+the\s+purposes?\s+of)\s+this\s+(section|subsection|subdivision|division|part|schedule|ordinance)\b"
    r"[^“\"”\n]{0,65}[“\"]([A-Za-z][A-Za-z0-9\s,'’\-/]{1,65}?)[”\"]\s*(?:\(([^)]{1,30})\))?\s*(?:,|means|includes|has\s+the\s+same\s+meaning|refers\s+to)",
    re.I,
)
TC_INLINE_DEF_RE = re.compile(
    r"(?:在|就)本(條|款|次分部|分部|部|附表|條例)(?:中|而言)[^「“\n]{0,30}"
    r"(?:[“「]([^\s(（“「”」，,]{1,22})[”」]\s*(?:[(（]([A-Za-z][A-Za-z0-9\s,'’\-/]{1,65})[)）])?|"
    r"([^\s(（“「”」，,]{2,18})\s*[(（]([A-Za-z][A-Za-z0-9\s,'’\-/]{1,65})[)）])\s*(?:指|包括|具有)"
)

SCOPE_PATTERNS_EN = [
    ("section", re.compile(r"\b(?:in|for\s+the\s+purposes?\s+of)\s+(?:this\s+(?:section|subsection|rule|regulation|article|paragraph|clause)|subsections?\s*\(\d+[A-Za-z]*\)|paragraphs?\s*\([a-z]+\))", re.I)),
    ("subdivision", re.compile(r"\b(?:in|for\s+the\s+purposes?\s+of)\s+this\s+subdivision\b", re.I)),
    ("division", re.compile(r"\b(?:in|for\s+the\s+purposes?\s+of)\s+this\s+division\b", re.I)),
    ("part", re.compile(r"\b(?:in|for\s+the\s+purposes?\s+of)\s+this\s+part\b", re.I)),
    ("schedule", re.compile(r"\b(?:in|for\s+the\s+purposes?\s+of)\s+this\s+schedule\b", re.I)),
    ("ordinance", re.compile(r"\b(?:in|for\s+the\s+purposes?\s+of)\s+this\s+(?:ordinance|regulation|order|by-law|bylaw|notice)\b|\bin\s+these\s+(?:rules|regulations|by-laws)\b", re.I)),
]

SCOPE_PATTERNS_TC = [
    ("section", re.compile(r"(?:在|就)本(?:條|款|段|節)(?:中|而言)|(?:在|就)第\s*\(\d+[A-Za-z]*\)\s*款(?:中|而言)")),
    ("subdivision", re.compile(r"(?:在|就)本次分部(?:中|而言)")),
    ("division", re.compile(r"(?:在|就)本分部(?:中|而言)")),
    ("part", re.compile(r"(?:在|就)本部(?:中|而言)")),
    ("schedule", re.compile(r"(?:在|就)本附表(?:中|而言)")),
    ("ordinance", re.compile(r"(?:在|就)本(?:條例|規例|規則|命令|附例|公告)(?:中|而言)")),
]


def is_valid_en_term(term: str) -> bool:
    t = term.strip()
    if not t or len(t) < 2 or len(t) > 75:
        return False
    if BAD_EN_TERM_PREFIX_RE.match(t):
        return False
    if len(t) <= 2 and not t.isupper():
        return False
    return True


def is_valid_tc_term(term: str) -> bool:
    t = term.strip()
    if not t or len(t) < 2 or len(t) > 28:
        return False
    if BAD_TC_TERM_RE.match(t):
        return False
    return True


def build_section_unit_maps(units: dict) -> tuple[dict[str, str], dict[str, str]]:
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


def resolve_scope_pair(scope_kind: str, sec_id: str, part_id: str, div_id: str, subdiv_id: str) -> tuple[str, str]:
    if scope_kind in ("section", "subsection"):
        return ("section", sec_id)
    if scope_kind == "subdivision":
        return ("subdivision", subdiv_id) if subdiv_id else (("division", div_id) if div_id else ("part", part_id))
    if scope_kind == "division":
        return ("division", div_id) if div_id else ("part", part_id)
    if scope_kind == "part":
        return ("part", part_id) if part_id else ("ordinance", "")
    if scope_kind == "schedule":
        return ("schedule", part_id) if part_id else ("ordinance", "")
    return ("ordinance", "")


def detect_default_scope(heading_en: str, heading_tc: str, sec_id: str, part_id: str, div_id: str, subdiv_id: str) -> tuple[str, str]:
    he = (heading_en or "").lower()
    ht = heading_tc or ""
    if "subdivision" in he or "次分部" in ht:
        return resolve_scope_pair("subdivision", sec_id, part_id, div_id, subdiv_id)
    if "division" in he or "分部" in ht:
        return resolve_scope_pair("division", sec_id, part_id, div_id, subdiv_id)
    if "part " in he or "部的釋義" in ht or "部釋義" in ht:
        return resolve_scope_pair("part", sec_id, part_id, div_id, subdiv_id)
    if "schedule" in he or "附表的釋義" in ht or str(part_id).lower().startswith("sch"):
        return resolve_scope_pair("schedule", sec_id, part_id, div_id, subdiv_id)
    # Only treat generic "Interpretation" / "釋義" as ordinance-wide when in preliminary Part (P1 / empty) or s2 / s3!
    if "interpretation" in he or "釋義" in ht:
        if sec_id in ("s2", "s3") or part_id in ("", "P0", "P1"):
            return ("ordinance", "")
        if subdiv_id:
            return ("subdivision", subdiv_id)
        if div_id:
            return ("division", div_id)
        if part_id:
            return ("part", part_id)
        return ("ordinance", "")
    return ("section", sec_id)


def detect_scope_from_line(line: str, sec_id: str, part_id: str, div_id: str, subdiv_id: str, lang: str) -> tuple[str, str] | None:
    pats = SCOPE_PATTERNS_TC if lang == "tc" else SCOPE_PATTERNS_EN
    for sk, rx in pats:
        if rx.search(line):
            return resolve_scope_pair(sk, sec_id, part_id, div_id, subdiv_id)
    return None


def extract_scoped_defs(ch: dict, sec_to_div: dict[str, str], sec_to_subdiv: dict[str, str]) -> dict[str, dict]:
    cap = ch["cap"]
    sections = ch.get("sections") or {}

    # Keep inherited/cross-cap definitions (where d["cap"] != cap), filtering out any bad pseudo-terms
    out_defs: dict[str, dict] = {}
    for did, d in (ch.get("definitions") or {}).items():
        if d.get("cap") != cap:
            en_t = d.get("en", "")
            tc_t = d.get("tc", "")
            if (en_t and not is_valid_en_term(en_t)) and not is_valid_tc_term(tc_t):
                continue
            nd = dict(d)
            nd.setdefault("scope", "ordinance")
            nd.setdefault("scope_id", "")
            out_defs[did] = nd

    for sid, sec in sections.items():
        part_id = sec.get("part") or ""
        div_id = sec_to_div.get(sid, "")
        subdiv_id = sec_to_subdiv.get(sid, "")
        sec_num = (sec.get("num") or sid).rstrip(".")
        head_en = sec.get("heading_en") or ""
        head_tc = sec.get("heading_tc") or ""

        default_scope, default_scope_id = detect_default_scope(head_en, head_tc, sid, part_id, div_id, subdiv_id)

        # ---- Parse EN definitions (both bullets and inline) ----
        en_items: list[tuple[str, str, str, str, str]] = []  # (en_term, tc_alt, body, scope, scope_id)
        cur_sc, cur_sc_id = default_scope, default_scope_id
        for line in (sec.get("en") or "").splitlines():
            sline = line.strip()
            if not sline:
                continue
            if not sline.startswith("•"):
                # Check for inline definition first
                m_in = EN_INLINE_DEF_RE.search(sline)
                if m_in:
                    sc_kind = m_in.group(1).lower()
                    en_term = m_in.group(2).strip().rstrip(",;:")
                    tc_alt = (m_in.group(3) or "").strip()
                    if is_valid_en_term(en_term):
                        isc, isc_id = resolve_scope_pair(sc_kind, sid, part_id, div_id, subdiv_id)
                        en_items.append((en_term, tc_alt, sline, isc, isc_id))
                # Update running lead-in scope for subsequent bullet definitions
                upd = detect_scope_from_line(sline, sid, part_id, div_id, subdiv_id, "en")
                if upd:
                    cur_sc, cur_sc_id = upd
                continue

            body = sline[1:].strip()
            m = EN_BULLET_DEF_RE.match(sline)
            if m:
                en_term = m.group(1).strip().rstrip(",;:")
                tc_alt = (m.group(2) or "").strip()
                if is_valid_en_term(en_term):
                    en_items.append((en_term, tc_alt, body, cur_sc, cur_sc_id))

        # ---- Parse TC definitions (both bullets and inline) ----
        tc_by_en: dict[str, tuple[str, str, str, str]] = {}
        tc_by_tc: dict[str, tuple[str, str, str, str]] = {}
        cur_tc_sc, cur_tc_sc_id = default_scope, default_scope_id
        tc_scope_map = {"條": "section", "款": "section", "次分部": "subdivision", "分部": "division", "部": "part", "附表": "schedule", "條例": "ordinance"}

        for line in (sec.get("tc") or "").splitlines():
            sline = line.strip()
            if not sline:
                continue
            if not sline.startswith("•"):
                m_in = TC_INLINE_DEF_RE.search(sline)
                if m_in:
                    sc_kind = tc_scope_map.get(m_in.group(1), "section")
                    tc_term = (m_in.group(2) or m_in.group(4) or "").strip()
                    en_alt = (m_in.group(3) or m_in.group(5) or "").strip().lower()
                    if is_valid_tc_term(tc_term):
                        isc, isc_id = resolve_scope_pair(sc_kind, sid, part_id, div_id, subdiv_id)
                        if en_alt:
                            tc_by_en[en_alt] = (tc_term, sline, isc, isc_id)
                        tc_by_tc[tc_term] = (tc_term, sline, isc, isc_id)
                upd = detect_scope_from_line(sline, sid, part_id, div_id, subdiv_id, "tc")
                if upd:
                    cur_tc_sc, cur_tc_sc_id = upd
                continue

            body = sline[1:].strip()
            m = TC_BULLET_DEF_RE.match(sline)
            if m:
                tc_term = m.group(1).strip()
                en_alt = (m.group(2) or "").strip().lower()
                if is_valid_tc_term(tc_term):
                    if en_alt:
                        tc_by_en[en_alt] = (tc_term, body, cur_tc_sc, cur_tc_sc_id)
                    tc_by_tc[tc_term] = (tc_term, body, cur_tc_sc, cur_tc_sc_id)

        # Merge EN + TC definitions with unique scoped IDs
        matched_tc_keys = set()
        for en_term, tc_alt, en_body, sc, sc_id in en_items:
            tc_match = tc_by_en.get(en_term.lower()) or (tc_by_tc.get(tc_alt) if tc_alt else None)
            tc_term = tc_match[0] if tc_match else (tc_alt if is_valid_tc_term(tc_alt) else "")
            tc_body = tc_match[1] if tc_match else ""
            if tc_match:
                matched_tc_keys.add(tc_match[0])

            final_scope, final_scope_id = sc, sc_id
            # If EN fell back to generic ordinance but TC explicitly resolved narrower scope, trust TC
            if tc_match and final_scope == "ordinance" and tc_match[2] != "ordinance":
                final_scope, final_scope_id = tc_match[2], tc_match[3]

            # Special rule: Cap. 571 Schedule 1 s1/s1A/s1B are ordinance-wide interpretation
            if cap == "571" and str(part_id).lower() == "sch1" and sid in ("s1", "s1A", "s1B", "sch1:s1", "sch1:s1A", "sch1:s1B"):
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

        # Also add any TC-only inline/bullet definitions that had no EN bullet match
        for tc_term, (t_name, t_body, t_sc, t_sc_id) in tc_by_tc.items():
            if tc_term in matched_tc_keys:
                continue
            scope_tag = f"{t_sc}:{t_sc_id}" if t_sc_id else t_sc
            did = f"cap{cap}:{scope_tag}:tc:{tc_term}"
            if did not in out_defs:
                out_defs[did] = {
                    "id": did,
                    "cap": cap,
                    "sec_id": sid,
                    "sec": f"s. {sec_num}",
                    "scope": t_sc,
                    "scope_id": t_sc_id,
                    "en": "",
                    "tc": t_name,
                    "def_en": "",
                    "def_tc": t_body,
                }

    return out_defs


# ==================== 2. FULL CROSS-REFERENCE ENRICHMENT ====================

ROMAN_VALS = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100}

def roman_to_int(s: str) -> int | None:
    s = s.upper()
    if not s or any(c not in ROMAN_VALS for c in s):
        return None
    total = 0
    prev = 0
    for c in reversed(s):
        v = ROMAN_VALS[c]
        if v < prev:
            total -= v
        else:
            total += v
            prev = v
    return total if total > 0 else None


def build_unit_lookups(units: dict) -> tuple[dict[str, str], dict[str, str]]:
    """Map normalized Part/Schedule labels (Arabic AND Roman, e.g. 'XI'->'P11', 'IIIAA'->'P3AA', '11'->'P11') -> unit_id."""
    part_lookup: dict[str, str] = {}
    sch_lookup: dict[str, str] = {}
    for uid, u in (units or {}).items():
        kind = u.get("kind")
        if kind == "part":
            # Extract from uid (e.g. P3AA -> 3AA)
            if uid.startswith("P"):
                part_lookup[uid[1:].upper()] = uid
            # Extract from num_en ("Part XI", "Part IIIAA", "Part 12")
            m_en = re.search(r"\bPart\s+([0-9A-Za-z]+)\b", u.get("num_en") or "", re.I)
            if m_en:
                tok = m_en.group(1).upper()
                part_lookup[tok] = uid
            # Extract from num_tc ("第XI部", "第12部")
            m_tc = re.search(r"第\s*([0-9A-Za-z]+)\s*部", u.get("num_tc") or "")
            if m_tc:
                part_lookup[m_tc.group(1).upper()] = uid
        elif kind == "schedule":
            m_id = re.match(r"^sch([0-9A-Za-z]+)$", uid, re.I)
            if m_id:
                sch_lookup[m_id.group(1).upper()] = uid
            m_en = re.search(r"\bSchedule\s+([0-9A-Za-z]+)\b", u.get("num_en") or "", re.I)
            if m_en:
                sch_lookup[m_en.group(1).upper()] = uid
            m_tc = re.search(r"附表\s*([0-9A-Za-z]+)", u.get("num_tc") or "")
            if m_tc:
                sch_lookup[m_tc.group(1).upper()] = uid
    return part_lookup, sch_lookup


REF_SPLIT_RE = re.compile(r"(\[\[ref:[^|\]]+\|[^\]]+\]\])")

# Regexes for plain-text cross-references (applied ONLY to segments outside [[ref:...]])
EN_SUBDIV_DIV_PART_RE = re.compile(r"\bSubdivision\s+([0-9]+[A-Z]*)\s+of\s+Division\s+([0-9]+[A-Z]*)\s+of\s+Part\s+([0-9A-Za-z]+)\b", re.I)
EN_DIV_PART_RE = re.compile(r"\bDivision\s+([0-9]+[A-Z]*)\s+of\s+Part\s+([0-9A-Za-z]+)\b", re.I)
EN_PART_RE = re.compile(r"\bPart\s+([0-9]+[A-Z]*|[IVX]+[A-Z]*)\b(?!\s+of\s+(?:the\s+|Schedule|Cap\.))")
EN_SCH_RE = re.compile(r"\bSchedule\s+([0-9]+[A-Z]*)\b(?!\s+to\s+(?:the\s+|Cap\.))")
EN_REL_SUBDIV_RE = re.compile(r"\bSubdivision\s+([0-9]+[A-Z]*)\b(?!\s+of\s+Division)")
EN_REL_DIV_RE = re.compile(r"\bDivision\s+([0-9]+[A-Z]*)\b(?!\s+of\s+Part)")
EN_CAP_RE = re.compile(r"\bCap\.\s*([0-9]+[A-Z]*)\b")
EN_SUB_CHAIN = r"(?:\([0-9a-zA-Z]+\)(?:\s*(?:,|and|or|to)\s*\([0-9a-zA-Z]+\))*)*"
EN_SEC_SINGLE_RE = re.compile(
    rf"\b((?:section|s\.|rule|r\.|regulation|reg\.|article)\s*([0-9]+[A-Z]*){EN_SUB_CHAIN})"
    r"(?!\s+of\s+(?:the\s+|Cap\.|that\s+|Schedule))",
    re.I,
)
EN_SEC_MULTI_RE = re.compile(
    rf"\b(sections?|ss?\.|rules?|regulations?)\s+([0-9]+[A-Z]*{EN_SUB_CHAIN}(?:\s*(?:,|and|or|to)\s*(?:section\s+|s\.\s*)?[0-9]+[A-Z]*{EN_SUB_CHAIN})+)"
    r"(?!\s+of\s+(?:the\s+|Cap\.|that\s+|Schedule))",
    re.I,
)

TC_SUBDIV_DIV_PART_RE = re.compile(r"第\s*([0-9A-Za-z]+)\s*部\s*第\s*([0-9]+[A-Z]*)\s*分部\s*第\s*([0-9]+[A-Z]*)\s*次分部")
TC_DIV_PART_RE = re.compile(r"第\s*([0-9A-Za-z]+)\s*部\s*第\s*([0-9]+[A-Z]*)\s*分部")
TC_PART_RE = re.compile(r"(?<!》)(?<!章)(?<!附表[0-9])(?<!附表[0-9A-Z])第\s*([0-9]+[A-Z]*|[IVX]+[A-Z]*)\s*部")
TC_SCH_RE = re.compile(r"(?<!》)(?<!章)附表\s*([0-9]+[A-Z]*)")
TC_REL_SUBDIV_RE = re.compile(r"第\s*([0-9]+[A-Z]*)\s*次分部")
TC_REL_DIV_RE = re.compile(r"(?<!部)第\s*([0-9]+[A-Z]*)\s*分部")
TC_CAP_RE = re.compile(r"第\s*([0-9]+[A-Z]*)\s*章")
TC_SUB_CHAIN = r"(?:\([^)（）]{1,12}\)(?:\s*(?:、|及|或|至)\s*\([^)（）]{1,12}\))*)*"
TC_SEC_CHAIN_RE = re.compile(
    rf"(?<!》)(?<!章)(?<!條例)第\s*([0-9]+[A-Z]*{TC_SUB_CHAIN}(?:\s*(?:、|及|或|至)\s*(?:第\s*)?[0-9]+[A-Z]*{TC_SUB_CHAIN})*)\s*條"
)

# Continuation lists immediately following an ALREADY-tagged [[ref:...]] token:
# e.g. [[ref:622:s500|section 500]], 501, 502 or 503
#      [[ref:571:s17|section 17]] (investment of funds) or 241
#      [[ref:622:s100|section 100(1)(a)]] or (b) or (2)(c) or 108(1)(a) or (b)
CONT_EN_SEC_RE = re.compile(
    rf"(\[\[ref:([^:]+):s[0-9A-Za-z]+\|[^\]]+\]\])"
    rf"((?:\s*\([^()]{{1,55}}\))?(?:\s*(?:,|and|or|to)\s*(?:\([0-9a-zA-Z]+\)(?:\([0-9a-zA-Z]+\))*|[0-9]+[A-Z]*{EN_SUB_CHAIN}(?:\s*\([^()]{{1,55}}\))?))+)"
)
CONT_TC_SEC_RE = re.compile(
    rf"(\[\[ref:([^:]+):s[0-9A-Za-z]+\|[^\]]+\]\])"
    rf"((?:\s*(?:、|及|或|至)\s*(?:第\s*)?[0-9]+[A-Z]*{TC_SUB_CHAIN})+(?:\s*條)?)"
)
CONT_UNIT_EN_RE = re.compile(
    r"(\[\[ref:([^:]+):(P[0-9A-Za-z]+(?::D[0-9A-Za-z]+(?::SD[0-9A-Za-z]+)?)?|sch[0-9A-Za-z]+)\|[^\]]+\]\])"
    r"((?:\s*(?:,|and|or|to)\s*[0-9A-Za-z]+)+)"
)
CONT_UNIT_TC_RE = re.compile(
    r"(\[\[ref:([^:]+):(P[0-9A-Za-z]+(?::D[0-9A-Za-z]+(?::SD[0-9A-Za-z]+)?)?|sch[0-9A-Za-z]+)\|[^\]]+\]\])"
    r"((?:\s*(?:、|及|或|至)\s*[0-9A-Za-z]+)+)"
)


def apply_outside_refs(text: str, fn) -> str:
    if not text:
        return text
    parts = REF_SPLIT_RE.split(text)
    for i in range(0, len(parts), 2):
        if parts[i]:
            parts[i] = fn(parts[i])
    return "".join(parts)


def enrich_text_refs(
    text: str,
    lang: str,
    cap: str,
    part_id: str,
    div_id: str,
    valid_secs: set[str],
    valid_units: set[str],
    part_lookup: dict[str, str],
    sch_lookup: dict[str, str],
    all_caps: set[str],
) -> tuple[str, int]:
    if not text:
        return text, 0
    added = 0

    def tag(ref_key: str, label: str) -> str:
        nonlocal added
        added += 1
        return f"[[ref:{ref_key}|{label}]]"

    # 0. Schedule-qualified section & part references FIRST (prevents main-body collision!):
    #    e.g. "section 63(2), 64(2), 65(2) or 66(2) of Schedule 11" -> sch11:s63, sch11:s64, ...
    #    e.g. "附表11第63(2)、64(2)、65(2)或66(2)條" -> sch11:s63, sch11:s64, ...
    #    Also repairs any pre-existing XML [[ref:cap:s63|section 63... of Schedule 11]] -> cap:sch11:s63!
    cap_esc = re.escape(cap)
    is_in_sch = str(part_id).lower().startswith("sch")

    def resolve_sec_id(num: str, explicit_sch: str = "") -> str | None:
        if explicit_sch:
            cand = f"{explicit_sch}:s{num}"
            return cand if cand in valid_secs else None
        if is_in_sch:
            cand = f"{part_id}:s{num}"
            if cand in valid_secs:
                return cand
        return f"s{num}" if f"s{num}" in valid_secs else None

    if lang == "en":
        # Repair pre-existing XML refs like [[ref:622:s63|section 63(2), 64(2) of Schedule 11]]
        text = re.sub(
            rf"\[\[ref:{cap_esc}:s([0-9]+[A-Z]*)\|([^\]]*?\bof\s+Schedule\s+([0-9]+[A-Z]*)\b[^\]]*)\]\]",
            lambda m: (
                f"[[ref:{cap}:{sch_lookup[m.group(3).upper()]}:s{m.group(1)}|{m.group(2)}]]"
                if m.group(3).upper() in sch_lookup and f"{sch_lookup[m.group(3).upper()]}:s{m.group(1)}" in valid_secs
                else m.group(0)
            ),
            text,
            flags=re.I,
        )
        # Match plain-text "section(s) X, Y or Z of Schedule S"
        en_sch_sec_re = re.compile(
            rf"\b(sections?|ss?\.?)\s+([0-9]+[A-Z]*{EN_SUB_CHAIN}(?:\s*(?:,|and|or|to)\s*[0-9]+[A-Z]*{EN_SUB_CHAIN})*)\s+of\s+Schedule\s+([0-9]+[A-Z]*)\b",
            re.I,
        )
        def repl_en_sch_sec(m):
            prefix, body, s_tok = m.group(1), m.group(2), m.group(3).upper()
            sch_id = sch_lookup.get(s_tok)
            if not sch_id:
                return m.group(0)
            def repl_n(nm):
                sid = resolve_sec_id(nm.group(1), sch_id)
                return tag(f"{cap}:{sid}", nm.group(0)) if sid else nm.group(0)
            new_body = re.sub(rf"(?<!\()\b([0-9]+[A-Z]*){EN_SUB_CHAIN}(?!\))", repl_n, body)
            sch_tag = tag(f"{cap}:{sch_id}", f"Schedule {m.group(3)}") if sch_id in valid_units else f"Schedule {m.group(3)}"
            return f"{prefix} {new_body} of {sch_tag}"
        text = apply_outside_refs(text, lambda s: en_sch_sec_re.sub(repl_en_sch_sec, s))

        # 1. Subdivision of Division of Part
        text = apply_outside_refs(text, lambda s: EN_SUBDIV_DIV_PART_RE.sub(
            lambda m: (
                tag(f"{cap}:{part_lookup[m.group(3).upper()]}:D{m.group(2).upper()}:SD{m.group(1).upper()}", m.group(0))
                if m.group(3).upper() in part_lookup and f"{part_lookup[m.group(3).upper()]}:D{m.group(2).upper()}:SD{m.group(1).upper()}" in valid_units
                else m.group(0)
            ), s
        ))
        # 2. Division of Part
        text = apply_outside_refs(text, lambda s: EN_DIV_PART_RE.sub(
            lambda m: (
                tag(f"{cap}:{part_lookup[m.group(2).upper()]}:D{m.group(1).upper()}", m.group(0))
                if m.group(2).upper() in part_lookup and f"{part_lookup[m.group(2).upper()]}:D{m.group(1).upper()}" in valid_units
                else m.group(0)
            ), s
        ))
        # 3. Part (Arabic or Roman)
        text = apply_outside_refs(text, lambda s: EN_PART_RE.sub(
            lambda m: tag(f"{cap}:{part_lookup[m.group(1).upper()]}", m.group(0)) if m.group(1).upper() in part_lookup else m.group(0), s
        ))
        # 4. Schedule
        text = apply_outside_refs(text, lambda s: EN_SCH_RE.sub(
            lambda m: tag(f"{cap}:{sch_lookup[m.group(1).upper()]}", m.group(0)) if m.group(1).upper() in sch_lookup else m.group(0), s
        ))
        # 5. Context-relative Subdivision / Division
        if div_id:
            text = apply_outside_refs(text, lambda s: EN_REL_SUBDIV_RE.sub(
                lambda m: tag(f"{cap}:{div_id}:SD{m.group(1).upper()}", m.group(0)) if f"{div_id}:SD{m.group(1).upper()}" in valid_units else m.group(0), s
            ))
        if part_id:
            text = apply_outside_refs(text, lambda s: EN_REL_DIV_RE.sub(
                lambda m: tag(f"{cap}:{part_id}:D{m.group(1).upper()}", m.group(0)) if f"{part_id}:D{m.group(1).upper()}" in valid_units else m.group(0), s
            ))
        # 6. Cross-ordinance Cap. N
        text = apply_outside_refs(text, lambda s: EN_CAP_RE.sub(
            lambda m: tag(f"cap:{m.group(1).upper()}", m.group(0)) if m.group(1).upper() in all_caps and m.group(1).upper() != cap else m.group(0), s
        ))
        # 7. Compound sections: "sections 12, 13 and 14" / "sections 12 to 15"
        def repl_en_multi(m):
            prefix = m.group(1)
            body = m.group(2)
            def repl_num(nm):
                sid = resolve_sec_id(nm.group(1))
                return tag(f"{cap}:{sid}", nm.group(0)) if sid else nm.group(0)
            new_body = re.sub(r"(?<!\()\b([0-9]+[A-Z]*)(?:\([^)]+\))*(?!\))", repl_num, body)
            return f"{prefix} {new_body}"
        text = apply_outside_refs(text, lambda s: EN_SEC_MULTI_RE.sub(repl_en_multi, s))
        # 8. Single section: "section 98" / "s. 56(2)"
        text = apply_outside_refs(text, lambda s: EN_SEC_SINGLE_RE.sub(
            lambda m: tag(f"{cap}:{resolve_sec_id(m.group(2))}", m.group(1)) if resolve_sec_id(m.group(2)) else m.group(0), s
        ))
    else:
        # TC
        # 0. Schedule-qualified TC refs FIRST: "附表11第63(2)、64(2)條" -> sch11:s63, sch11:s64
        tc_sch_sec_re = re.compile(
            rf"附表\s*([0-9]+[A-Z]*)\s*第\s*([0-9]+[A-Z]*{TC_SUB_CHAIN}(?:\s*(?:、|及|或|至)\s*(?:第\s*)?[0-9]+[A-Z]*{TC_SUB_CHAIN})*)\s*條"
        )
        tc_item_re_sch = re.compile(rf"(?:第\s*)?([0-9]+[A-Z]*){TC_SUB_CHAIN}")
        def repl_tc_sch_sec(m):
            s_tok, body = m.group(1).upper(), m.group(2)
            sch_id = sch_lookup.get(s_tok)
            if not sch_id:
                return m.group(0)
            sch_head = tag(f"{cap}:{sch_id}", f"附表{m.group(1)}") if sch_id in valid_units else f"附表{m.group(1)}"
            matches = list(tc_item_re_sch.finditer(body))
            if not matches:
                return m.group(0)
            out_parts = []
            pos = 0
            for idx, im in enumerate(matches):
                if im.start() > pos:
                    out_parts.append(body[pos:im.start()])
                sid = resolve_sec_id(im.group(1), sch_id)
                span_txt = im.group(0)
                if idx == 0:
                    span_txt = "第" + span_txt
                if idx == len(matches) - 1:
                    span_txt = span_txt + "條"
                out_parts.append(tag(f"{cap}:{sid}", span_txt) if sid else span_txt)
                pos = im.end()
            if pos < len(body):
                out_parts.append(body[pos:])
            return sch_head + "".join(out_parts)
        text = apply_outside_refs(text, lambda s: tc_sch_sec_re.sub(repl_tc_sch_sec, s))

        # 1. 第X部第Y分部第Z次分部
        text = apply_outside_refs(text, lambda s: TC_SUBDIV_DIV_PART_RE.sub(
            lambda m: (
                tag(f"{cap}:{part_lookup[m.group(1).upper()]}:D{m.group(2).upper()}:SD{m.group(3).upper()}", m.group(0))
                if m.group(1).upper() in part_lookup and f"{part_lookup[m.group(1).upper()]}:D{m.group(2).upper()}:SD{m.group(3).upper()}" in valid_units
                else m.group(0)
            ), s
        ))
        # 2. 第X部第Y分部
        text = apply_outside_refs(text, lambda s: TC_DIV_PART_RE.sub(
            lambda m: (
                tag(f"{cap}:{part_lookup[m.group(1).upper()]}:D{m.group(2).upper()}", m.group(0))
                if m.group(1).upper() in part_lookup and f"{part_lookup[m.group(1).upper()]}:D{m.group(2).upper()}" in valid_units
                else m.group(0)
            ), s
        ))
        # 3. 第X部
        text = apply_outside_refs(text, lambda s: TC_PART_RE.sub(
            lambda m: tag(f"{cap}:{part_lookup[m.group(1).upper()]}", m.group(0)) if m.group(1).upper() in part_lookup else m.group(0), s
        ))
        # 4. 附表X
        text = apply_outside_refs(text, lambda s: TC_SCH_RE.sub(
            lambda m: tag(f"{cap}:{sch_lookup[m.group(1).upper()]}", m.group(0)) if m.group(1).upper() in sch_lookup else m.group(0), s
        ))
        # 5. Context-relative 次分部 / 分部
        if div_id:
            text = apply_outside_refs(text, lambda s: TC_REL_SUBDIV_RE.sub(
                lambda m: tag(f"{cap}:{div_id}:SD{m.group(1).upper()}", m.group(0)) if f"{div_id}:SD{m.group(1).upper()}" in valid_units else m.group(0), s
            ))
        if part_id:
            text = apply_outside_refs(text, lambda s: TC_REL_DIV_RE.sub(
                lambda m: tag(f"{cap}:{part_id}:D{m.group(1).upper()}", m.group(0)) if f"{part_id}:D{m.group(1).upper()}" in valid_units else m.group(0), s
            ))
        # 6. Cross-ordinance 第X章
        text = apply_outside_refs(text, lambda s: TC_CAP_RE.sub(
            lambda m: tag(f"cap:{m.group(1).upper()}", m.group(0)) if m.group(1).upper() in all_caps and m.group(1).upper() != cap else m.group(0), s
        ))
        # 7. Unified TC section chain (handles single & multi-section + bracketed subsections/paragraphs)
        #    e.g. 第35(3)及(4)條, 第28(1)(b)或29(1)或(3)條, 第100(1)(a)或(b)或(2)(c)或108(1)(a)或(b)條, 第201及202條
        tc_item_re = re.compile(rf"(?:第\s*)?([0-9]+[A-Z]*){TC_SUB_CHAIN}")
        def repl_tc_chain(m):
            full = m.group(0)
            body = m.group(1)
            matches = list(tc_item_re.finditer(body))
            if not matches:
                return full
            if len(matches) == 1:
                sid = resolve_sec_id(matches[0].group(1))
                return tag(f"{cap}:{sid}", full) if sid else full
            # Multiple sections in one chain: wrap each section's exact span cleanly!
            out_parts = []
            pos = 0
            for idx, im in enumerate(matches):
                if im.start() > pos:
                    out_parts.append(body[pos:im.start()])
                sid = resolve_sec_id(im.group(1))
                span_txt = im.group(0)
                if idx == 0:
                    span_txt = "第" + span_txt
                if idx == len(matches) - 1:
                    span_txt = span_txt + "條"
                out_parts.append(tag(f"{cap}:{sid}", span_txt) if sid else span_txt)
                pos = im.end()
            if pos < len(body):
                out_parts.append(body[pos:])
            return "".join(out_parts)
        text = apply_outside_refs(text, lambda s: TC_SEC_CHAIN_RE.sub(repl_tc_chain, s))

    # 9. Continuation lists immediately following an existing [[ref:...]] tag
    #    e.g. "[[ref:622:s500|section 500]], 501, 502 or 503" -> tag 501, 502, 503 too!
    def repl_cont_sec(m):
        head, ref_cap, tail = m.group(1), m.group(2), m.group(3)
        if ref_cap != cap:
            return m.group(0)
        def repl_num(nm):
            num = nm.group(1)
            sid = f"s{num}"
            return tag(f"{cap}:{sid}", nm.group(0)) if sid in valid_secs else nm.group(0)
        # Only match section numbers NOT inside parentheses (so (1), (2) aren't turned into s1, s2!)
        if lang == "en":
            new_tail = re.sub(r"(?<!\()\b([0-9]+[A-Z]*)(?:\([^)]+\))*(?!\))", repl_num, tail)
        else:
            new_tail = re.sub(r"(?<!\()(?<!（)(?:第\s*)?([0-9]+[A-Z]*)(?:\([^)]+\))*(?!\))(?!）)", repl_num, tail)
        return head + new_tail

    def repl_cont_unit(m):
        head, ref_cap, uid, tail = m.group(1), m.group(2), m.group(3), m.group(4)
        if ref_cap != cap:
            return m.group(0)
        def resolve_sibling(tok: str) -> str | None:
            t_up = tok.upper()
            if uid.startswith("sch"):
                return sch_lookup.get(t_up)
            if ":SD" in uid:
                base = uid.rsplit(":SD", 1)[0]
                cand = f"{base}:SD{t_up}"
                return cand if cand in valid_units else None
            if ":D" in uid:
                base = uid.rsplit(":D", 1)[0]
                cand = f"{base}:D{t_up}"
                return cand if cand in valid_units else None
            if uid.startswith("P"):
                return part_lookup.get(t_up)
            return None
        def repl_tok(nm):
            tok = nm.group(1)
            if tok.lower() in ("and", "or", "to"):
                return nm.group(0)
            sib = resolve_sibling(tok)
            return tag(f"{cap}:{sib}", nm.group(0)) if sib else nm.group(0)
        new_tail = re.sub(r"\b([0-9A-Za-z]+)\b", repl_tok, tail) if lang == "en" else re.sub(r"([0-9A-Za-z]+)", repl_tok, tail)
        return head + new_tail

    if lang == "en":
        text = CONT_EN_SEC_RE.sub(repl_cont_sec, text)
        text = CONT_UNIT_EN_RE.sub(repl_cont_unit, text)
    else:
        text = CONT_TC_SEC_RE.sub(repl_cont_sec, text)
        text = CONT_UNIT_TC_RE.sub(repl_cont_unit, text)

    return text, added


ALL_CAPS_GLOBAL: set[str] = set()


def init_worker(all_caps: set[str]):
    global ALL_CAPS_GLOBAL
    ALL_CAPS_GLOBAL = all_caps


def process_one(path_str: str) -> tuple[str, int, int, int]:
    p = Path(path_str)
    ch = json.loads(p.read_text(encoding="utf-8"))
    cap = ch["cap"]
    units = ch.get("units") or {}
    sections = ch.get("sections") or {}
    sec_to_div, sec_to_subdiv = build_section_unit_maps(units)

    # Pass 1: Enrich missing cross-references in section bodies FIRST so extracted definitions also carry them
    valid_secs = set(sections.keys())
    valid_units = set(units.keys())
    part_lookup, sch_lookup = build_unit_lookups(units)
    added_refs = 0

    for sid, sec in sections.items():
        pid = sec.get("part") or ""
        did = sec_to_div.get(sid, "")
        if sec.get("en"):
            new_en, n1 = enrich_text_refs(sec["en"], "en", cap, pid, did, valid_secs, valid_units, part_lookup, sch_lookup, ALL_CAPS_GLOBAL)
            sec["en"] = new_en
            added_refs += n1
        if sec.get("tc"):
            new_tc, n2 = enrich_text_refs(sec["tc"], "tc", cap, pid, did, valid_secs, valid_units, part_lookup, sch_lookup, ALL_CAPS_GLOBAL)
            sec["tc"] = new_tc
            added_refs += n2

    # Pass 2: Scoped definitions (bullet + inline, cleaned of pseudo-terms)
    new_defs = extract_scoped_defs(ch, sec_to_div, sec_to_subdiv)
    scoped_count = sum(1 for d in new_defs.values() if d.get("cap") == cap and d.get("scope") not in ("ordinance", None))
    ch["definitions"] = new_defs

    p.write_text(json.dumps(ch, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return (cap, len(new_defs), scoped_count, added_refs)


def main():
    t0 = time.time()
    files = sorted(str(p) for p in CH_DIR.glob("*.json"))
    all_caps = {Path(f).stem.upper() for f in files}
    total_defs = 0
    total_scoped = 0
    total_added_refs = 0
    with concurrent.futures.ProcessPoolExecutor(
        max_workers=min(8, os.cpu_count() or 4),
        initializer=init_worker,
        initargs=(all_caps,),
    ) as ex:
        for cap, ndefs, nscoped, nrefs in ex.map(process_one, files, chunksize=40):
            total_defs += ndefs
            total_scoped += nscoped
            total_added_refs += nrefs
    print(
        f"Upgraded {len(files):,} chapters in {time.time()-t0:.1f}s: "
        f"{total_defs:,} definitions ({total_scoped:,} Part/Div/Subdiv/Section-scoped), "
        f"+{total_added_refs:,} newly flagged cross-references.",
        flush=True,
    )


if __name__ == "__main__":
    main()
