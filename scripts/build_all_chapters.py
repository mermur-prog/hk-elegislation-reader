#!/usr/bin/env python3
"""Parse ALL 3,174 Hong Kong ordinances, subsidiary legislation, and instruments directly from
the 8 official DATA.GOV.HK ZIP archives in .cache/hkel_zips/ into site/chapters/<cap>.json
and site/chapters/manifest.js using multi-core parallelism."""
from __future__ import annotations
import concurrent.futures
import json
import os
import re
import time
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ZIP_DIR = ROOT / ".cache" / "hkel_zips"
OUT_DIR = ROOT / "public" / "chapters"
NS_URI = "http://www.xml.gov.hk/schemas/hklm/1.0"
NS = {"h": NS_URI}
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"

ARCHIVE_FILES = {
    ("en", "1-300"): "hkel_c_leg_cap_1_cap_300_en.zip",
    ("tc", "1-300"): "hkel_c_leg_cap_1_cap_300_zh-Hant.zip",
    ("en", "301-600"): "hkel_c_leg_cap_301_cap_600_en.zip",
    ("tc", "301-600"): "hkel_c_leg_cap_301_cap_600_zh-Hant.zip",
    ("en", "601-end"): "hkel_c_leg_cap_601_cap_end_en.zip",
    ("tc", "601-end"): "hkel_c_leg_cap_601_cap_end_zh-Hant.zip",
    ("en", "instruments"): "hkel_c_instruments_en.zip",
    ("tc", "instruments"): "hkel_c_instruments_zh-Hant.zip",
}

CAP1_SHARED_TERMS_EN = {
    "person", "writing", "month", "ordinance", "subsidiary legislation", "hong kong",
    "gazette", "chief executive", "financial secretary", "secretary for justice",
    "public officer", "public body", "court of first instance", "court of appeal",
    "court of final appeal", "high court", "statutory declaration", "prescribed",
    "commencement", "repeal", "contravene", "document",
}


def local(tag: str) -> str:
    return tag.split("}", 1)[-1]


def clean_ws(s: str) -> str:
    return re.sub(r"[ \t\r\n]+", " ", s).strip()


def extract_ref_target(el: ET.Element, label: str, cap: str, valid_units: set[str], cur_sch: str = "") -> str:
    href = (el.attrib.get("href") or "").strip()
    if href:
        m_cap_sch_sec = re.search(r"/hk/cap([0-9A-Za-z]+)/(sch[0-9A-Za-z]+)/(s[0-9A-Za-z]+)", href, re.I)
        if m_cap_sch_sec:
            return f"{m_cap_sch_sec.group(1)}:{m_cap_sch_sec.group(2).lower()}:{m_cap_sch_sec.group(3)}"
        m_cap_sch = re.search(r"/hk/cap([0-9A-Za-z]+)/(sch[0-9A-Za-z]+)(?:$|/)", href, re.I)
        if m_cap_sch:
            return f"{m_cap_sch.group(1)}:{m_cap_sch.group(2).lower()}"
        m_cap_sec = re.search(r"/hk/cap([0-9A-Za-z]+)/(s[0-9A-Za-z]+)", href)
        if m_cap_sec:
            return f"{m_cap_sec.group(1)}:{m_cap_sec.group(2)}"
        m_cap = re.search(r"/hk/cap([0-9A-Za-z]+)", href)
        if m_cap:
            return f"cap:{m_cap.group(1)}"
        return f"href:{href}"

    # Schedule-qualified section references in label: "section 63 of Schedule 11" / "附表11第63條"
    m_en_sch_sec = re.search(r"\b(?:section|sections|s\.|ss\.)\s*([0-9]+[A-Z]*)[^\n]{0,40}\bof\s+Schedule\s+([0-9]+[A-Z]*)\b", label, re.I)
    if m_en_sch_sec:
        return f"{cap}:sch{m_en_sch_sec.group(2).upper()}:s{m_en_sch_sec.group(1)}"
    m_tc_sch_sec = re.search(r"附表\s*([0-9]+[A-Z]*)\s*第\s*([0-9]+[A-Z]*)\s*(?:\([^)]*\))?\s*條", label)
    if m_tc_sch_sec:
        return f"{cap}:sch{m_tc_sch_sec.group(1).upper()}:s{m_tc_sch_sec.group(2)}"

    if valid_units:
        m = re.search(r"\bSubdivision\s+([0-9]+[A-Z]*)\s+of\s+Division\s+([0-9]+[A-Z]*)\s+of\s+Part\s+([0-9]+[A-Z]*)\b", label, re.I)
        if m:
            uid = f"P{m.group(3).upper()}:D{m.group(2).upper()}:SD{m.group(1).upper()}"
            if uid in valid_units:
                return f"{cap}:{uid}"
        m = re.search(r"\bDivision\s+([0-9]+[A-Z]*)\s+of\s+Part\s+([0-9]+[A-Z]*)\b", label, re.I)
        if m:
            uid = f"P{m.group(2).upper()}:D{m.group(1).upper()}"
            if uid in valid_units:
                return f"{cap}:{uid}"
        m = re.search(r"\bPart\s+([0-9]+[A-Z]*)\b", label, re.I)
        if m:
            uid = f"P{m.group(1).upper()}"
            if uid in valid_units:
                return f"{cap}:{uid}"
        m = re.search(r"\bSchedule\s+([0-9]+[A-Z]*)\b", label, re.I)
        if m:
            uid = f"sch{m.group(1).upper()}"
            if uid in valid_units:
                return f"{cap}:{uid}"
            uid_low = f"sch{m.group(1).lower()}"
            if uid_low in valid_units:
                return f"{cap}:{uid_low}"
        m = re.search(r"第\s*([0-9]+[A-Z]*)\s*部\s*第\s*([0-9]+[A-Z]*)\s*分部\s*第\s*([0-9]+[A-Z]*)\s*次分部", label)
        if m:
            uid = f"P{m.group(1).upper()}:D{m.group(2).upper()}:SD{m.group(3).upper()}"
            if uid in valid_units:
                return f"{cap}:{uid}"
        m = re.search(r"第\s*([0-9]+[A-Z]*)\s*部\s*第\s*([0-9]+[A-Z]*)\s*分部", label)
        if m:
            uid = f"P{m.group(1).upper()}:D{m.group(2).upper()}"
            if uid in valid_units:
                return f"{cap}:{uid}"
        m = re.search(r"第\s*([0-9]+[A-Z]*)\s*部", label)
        if m:
            uid = f"P{m.group(1).upper()}"
            if uid in valid_units:
                return f"{cap}:{uid}"
        m = re.search(r"附表\s*([0-9]+[A-Z]*)", label)
        if m:
            for cand in (f"sch{m.group(1)}", f"sch{m.group(1).lower()}", f"sch{m.group(1).upper()}"):
                if cand in valid_units:
                    return f"{cap}:{cand}"

    m_en = re.search(r"\b(?:section|sections|s\.|ss\.|rule|rules|r\.|regulation|regulations|reg\.|order|article)\s*([0-9]+[A-Z]*)", label, re.I)
    if m_en:
        if cur_sch and not re.search(r"\bof\s+(?:this|the)\s+Ordinance\b", label, re.I):
            return f"{cap}:{cur_sch}:s{m_en.group(1)}"
        return f"{cap}:s{m_en.group(1)}"
    m_tc = re.search(r"第\s*([0-9]+[A-Z]*)\s*(?:\([^)]*\))?\s*條", label)
    if m_tc:
        if cur_sch and "本條例" not in label:
            return f"{cap}:{cur_sch}:s{m_tc.group(1)}"
        return f"{cap}:s{m_tc.group(1)}"
    return ""


def enrich_structural_refs(text: str, cap: str, valid_units: set[str]) -> str:
    if not valid_units:
        return text
    cap_esc = re.escape(cap)

    text = re.sub(
        rf"\[\[ref:{cap_esc}:(P[0-9A-Z]+:D[0-9A-Z]+)\|([^\]]+)\]\](\s*第\s*([0-9]+[A-Z]*)\s*次分部)",
        lambda m: f"[[ref:{cap}:{m.group(1)}:SD{m.group(4).upper()}|{m.group(2)}{m.group(3)}]]"
        if f"{m.group(1)}:SD{m.group(4).upper()}" in valid_units else m.group(0),
        text,
    )
    text = re.sub(
        rf"(Subdivision\s+([0-9]+[A-Z]*)\s+of\s+)\[\[ref:{cap_esc}:(P[0-9A-Z]+:D[0-9A-Z]+)\|([^\]]+)\]\]",
        lambda m: f"[[ref:{cap}:{m.group(3)}:SD{m.group(2).upper()}|{m.group(1)}{m.group(4)}]]"
        if f"{m.group(3)}:SD{m.group(2).upper()}" in valid_units else m.group(0),
        text,
        flags=re.I,
    )
    text = re.sub(
        rf"Sub\[\[ref:{cap_esc}:(P[0-9A-Z]+:D[0-9A-Z]+)\|division\s+([0-9]+[A-Z]*)([^\]]*)\]\]",
        lambda m: f"[[ref:{cap}:{m.group(1)}:SD{m.group(2).upper()}|Subdivision {m.group(2)}{m.group(3)}]]"
        if f"{m.group(1)}:SD{m.group(2).upper()}" in valid_units else m.group(0),
        text,
        flags=re.I,
    )

    segments = re.split(r"(\[\[ref:[^|\]]+\|[^\]]+\]\])", text)
    out = []
    for seg in segments:
        if seg.startswith("[[ref:"):
            out.append(seg)
            continue
        seg = re.sub(
            r"\bSubdivision\s+([0-9]+[A-Z]*)\s+of\s+Division\s+([0-9]+[A-Z]*)\s+of\s+Part\s+([0-9]+[A-Z]*)\b",
            lambda m: f"[[ref:{cap}:P{m.group(3).upper()}:D{m.group(2).upper()}:SD{m.group(1).upper()}|{m.group(0)}]]"
            if f"P{m.group(3).upper()}:D{m.group(2).upper()}:SD{m.group(1).upper()}" in valid_units else m.group(0),
            seg,
            flags=re.I,
        )
        seg = re.sub(
            r"第\s*([0-9]+[A-Z]*)\s*部\s*第\s*([0-9]+[A-Z]*)\s*分部\s*第\s*([0-9]+[A-Z]*)\s*次分部",
            lambda m: f"[[ref:{cap}:P{m.group(1).upper()}:D{m.group(2).upper()}:SD{m.group(3).upper()}|{m.group(0)}]]"
            if f"P{m.group(1).upper()}:D{m.group(2).upper()}:SD{m.group(3).upper()}" in valid_units else m.group(0),
            seg,
        )
        sub_segs = re.split(r"(\[\[ref:[^|\]]+\|[^\]]+\]\])", seg)
        rebuilt = []
        for s2 in sub_segs:
            if s2.startswith("[[ref:"):
                rebuilt.append(s2)
                continue
            s2 = re.sub(
                r"\bDivision\s+([0-9]+[A-Z]*)\s+of\s+Part\s+([0-9]+[A-Z]*)\b",
                lambda m: f"[[ref:{cap}:P{m.group(2).upper()}:D{m.group(1).upper()}|{m.group(0)}]]"
                if f"P{m.group(2).upper()}:D{m.group(1).upper()}" in valid_units else m.group(0),
                s2,
                flags=re.I,
            )
            s2 = re.sub(
                r"第\s*([0-9]+[A-Z]*)\s*部\s*第\s*([0-9]+[A-Z]*)\s*分部",
                lambda m: f"[[ref:{cap}:P{m.group(1).upper()}:D{m.group(2).upper()}|{m.group(0)}]]"
                if f"P{m.group(1).upper()}:D{m.group(2).upper()}" in valid_units else m.group(0),
                s2,
            )
            rebuilt.append(s2)
        out.append("".join(rebuilt))
    return "".join(out)


def collect_units(root: ET.Element):
    main = root.find("h:main", NS)
    if main is None:
        return {}
    units = {}

    def get_meta(el: ET.Element, fallback_num: str, sch_prefix: str = ""):
        num_el = el.find("h:num", NS)
        head_el = el.find("h:heading", NS)
        num_txt = clean_ws("".join(num_el.itertext())) if num_el is not None else fallback_num
        head_txt = clean_ws("".join(head_el.itertext())) if head_el is not None else ""
        secs = []
        seen = set()
        for s in list(el.iter(f"{{{NS_URI}}}section")) + list(el.iter(f"{{{NS_URI}}}article")):
            raw_sid = s.attrib.get("name") or s.attrib.get("temporalId") or s.attrib.get("id") or ""
            if not raw_sid:
                continue
            sid = f"{sch_prefix}:{raw_sid}" if sch_prefix else raw_sid
            if sid not in seen:
                seen.add(sid)
                secs.append(sid)
        return num_txt, head_txt, secs

    for child in main:
        tag = local(child.tag)
        if tag in ("part", "schedule"):
            pid = child.attrib.get("name") or child.attrib.get("id") or ""
            if not pid:
                continue
            sch_prefix = pid if tag == "schedule" else ""
            p_num, p_head, p_secs = get_meta(child, pid, sch_prefix)
            if not p_secs and tag == "schedule":
                p_secs = [f"{pid}:body"]
            if p_secs:
                units[pid] = {
                    "id": pid, "kind": tag, "part": pid,
                    "num": p_num, "heading": p_head, "sections": p_secs,
                }
            # Collect nested parts (inside schedules) and divisions/subdivisions
            for sub_el in child:
                stag = local(sub_el.tag)
                if stag == "part" and tag == "schedule":
                    sp_name = sub_el.attrib.get("name") or ""
                    if not sp_name:
                        continue
                    spid = f"{pid}:{sp_name}"
                    sp_num, sp_head, sp_secs = get_meta(sub_el, sp_name, sch_prefix)
                    if sp_secs:
                        units[spid] = {
                            "id": spid, "kind": "division", "part": pid,
                            "num": sp_num, "heading": sp_head, "sections": sp_secs,
                        }
                    for div in sub_el:
                        if local(div.tag) != "division":
                            continue
                        d_name = div.attrib.get("name") or ""
                        if not d_name:
                            continue
                        did = f"{spid}:{d_name}"
                        d_num, d_head, d_secs = get_meta(div, d_name, sch_prefix)
                        if d_secs:
                            units[did] = {
                                "id": did, "kind": "subdivision", "part": pid,
                                "num": d_num, "heading": d_head, "sections": d_secs,
                            }
                elif stag == "division":
                    d_name = sub_el.attrib.get("name") or ""
                    if not d_name:
                        continue
                    did = f"{pid}:{d_name}"
                    d_num, d_head, d_secs = get_meta(sub_el, d_name, sch_prefix)
                    if d_secs:
                        units[did] = {
                            "id": did, "kind": "division", "part": pid,
                            "num": d_num, "heading": d_head, "sections": d_secs,
                        }
                    for sub in sub_el:
                        if local(sub.tag) != "subdivision":
                            continue
                        sd_name = sub.attrib.get("name") or ""
                        if not sd_name:
                            continue
                        sdid = f"{did}:{sd_name}"
                        sd_num, sd_head, sd_secs = get_meta(sub, sd_name, sch_prefix)
                        if sd_secs:
                            units[sdid] = {
                                "id": sdid, "kind": "subdivision", "part": pid,
                                "num": sd_num, "heading": sd_head, "sections": sd_secs,
                            }
    return units


def parse_xml_root(root: ET.Element, cap: str, valid_units: set[str], lang_hint: str):
    main = root.find("h:main", NS)
    if main is None:
        return [], {}, []

    current_sch_id = ""

    def inline_text(el: ET.Element) -> str:
        parts: list[str] = []
        if el.text:
            parts.append(el.text)
        for child in el:
            tag = local(child.tag)
            if tag == "ref":
                label = clean_ws("".join(child.itertext()))
                tgt = extract_ref_target(child, label, cap, valid_units, current_sch_id)
                if tgt and label:
                    parts.append(f"[[ref:{tgt}|{label}]]")
                else:
                    parts.append(label)
            elif tag == "sourceNote":
                pass
            else:
                parts.append(inline_text(child))
            if child.tail:
                parts.append(child.tail)
        return "".join(parts)

    def render_section_body(sec: ET.Element) -> str:
        lines: list[str] = []

        def extract_note_text(el: ET.Element) -> str:
            return clean_ws("".join(el.itertext()))

        def is_status_source_note(txt: str) -> bool:
            low = txt.lower()
            return (
                "omitted" in low or "repealed" in low or "expired" in low
                or "not yet in operation" in low or "spent" in low
                or "略去" in txt or "廢除" in txt or "已失時效" in txt or "尚未實施" in txt
            )

        def walk(node: ET.Element, indent: int = 0, parent_status: str = "operational"):
            pad = "  " * indent
            node_status = node.attrib.get("status", parent_status)
            has_body = any(local(c.tag) in ("content", "leadIn", "text", "subsection", "paragraph", "subparagraph", "clause", "def") for c in node)
            for child in node:
                tag = local(child.tag)
                if tag in ("num", "heading", "crossHeading"):
                    continue
                elif tag in ("sourceNote", "editorialNote"):
                    nt = extract_note_text(child)
                    if nt and (node_status != "operational" or not has_body or is_status_source_note(nt)):
                        lines.append(f"{pad}{nt}")
                elif tag in ("content", "leadIn", "continued", "text"):
                    txt = enrich_structural_refs(clean_ws(inline_text(child)), cap, valid_units)
                    if txt:
                        lines.append(f"{pad}{txt}")
                elif tag == "def":
                    txt = enrich_structural_refs(clean_ws(inline_text(child)), cap, valid_units)
                    if txt:
                        lines.append(f"{pad}• {txt}")
                elif tag in ("subsection", "paragraph", "subparagraph", "clause"):
                    c_status = child.attrib.get("status", node_status)
                    num_el = child.find("h:num", NS)
                    num_txt = clean_ws("".join(num_el.itertext())) if num_el is not None else ""
                    first_inline = None
                    rest_children = []
                    for c2 in child:
                        t2 = local(c2.tag)
                        if t2 in ("num", "heading"):
                            continue
                        if first_inline is None and t2 in ("content", "leadIn", "text"):
                            first_inline = enrich_structural_refs(clean_ws(inline_text(c2)), cap, valid_units)
                        elif first_inline is None and t2 in ("sourceNote", "editorialNote"):
                            nt = extract_note_text(c2)
                            if nt and (c_status != "operational" or is_status_source_note(nt)):
                                first_inline = nt
                            else:
                                rest_children.append(c2)
                        else:
                            rest_children.append(c2)
                    if first_inline is None and c_status != "operational":
                        sp = child.attrib.get("startPeriod", "")
                        if c_status == "omitted":
                            first_inline = f"(已略去{f'——{sp}' if sp else ''})" if lang_hint == "tc" else f"(Omitted{f'—{sp}' if sp else ''})"
                        elif c_status == "repealed":
                            first_inline = f"(已廢除{f'——{sp}' if sp else ''})" if lang_hint == "tc" else f"(Repealed{f'—{sp}' if sp else ''})"
                        elif c_status == "pending":
                            first_inline = "(尚未實施)" if lang_hint == "tc" else "(Not yet in operation)"
                    if num_txt or first_inline:
                        lines.append(f"{pad}{num_txt} {first_inline or ''}".rstrip())
                    tmp = ET.Element("tmp")
                    tmp.attrib["status"] = c_status
                    for rc in rest_children:
                        tmp.append(rc)
                    walk(tmp, indent + 1, c_status)
                else:
                    txt = enrich_structural_refs(clean_ws(inline_text(child)), cap, valid_units)
                    if txt and len(list(child)) == 0:
                        lines.append(f"{pad}{txt}")
                    else:
                        walk(child, indent, node_status)

        sec_status = sec.attrib.get("status", "operational")
        walk(sec, 0, sec_status)

        if not lines and sec_status != "operational":
            sp = sec.attrib.get("startPeriod", "")
            if sec_status == "omitted":
                lines.append(f"(已略去{f'——{sp}' if sp else ''})" if lang_hint == "tc" else f"(Omitted{f'—{sp}' if sp else ''})")
            elif sec_status == "repealed":
                lines.append(f"(已廢除{f'——{sp}' if sp else ''})" if lang_hint == "tc" else f"(Repealed{f'—{sp}' if sp else ''})")
            elif sec_status == "pending":
                lines.append("(尚未實施)" if lang_hint == "tc" else "(Not yet in operation)")
        return "\n".join(lines)

    parts_out = []
    sections_by_id = {}
    defs_list = []

    def process_section(sec: ET.Element, part_id: str, forced_sid: str = ""):
        raw_sid = sec.attrib.get("name") or sec.attrib.get("temporalId") or sec.attrib.get("id") or ""
        sec_id = forced_sid or raw_sid
        if not sec_id:
            return
        num_el = sec.find("h:num", NS)
        head_el = sec.find("h:heading", NS)
        num_txt = clean_ws("".join(num_el.itertext())) if num_el is not None else raw_sid
        head_txt = clean_ws("".join(head_el.itertext())) if head_el is not None else ""
        status = sec.attrib.get("status", "operational")
        body = render_section_body(sec)

        sections_by_id[sec_id] = {
            "id": sec_id, "part": part_id, "num": num_txt,
            "heading": head_txt, "status": status, "text": body,
        }

        for d in sec.iter(f"{{{NS_URI}}}def"):
            terms = d.findall(f"{{{NS_URI}}}term")
            primary = ""
            alt = ""
            for t in terms:
                t_txt = clean_ws("".join(t.itertext()))
                if not t_txt:
                    continue
                t_lang = t.attrib.get(XML_LANG, "")
                if not t_lang:
                    if not primary:
                        primary = t_txt
                else:
                    if not alt:
                        alt = t_txt
            if not primary:
                continue
            def_text = enrich_structural_refs(clean_ws(inline_text(d)), cap, valid_units)
            defs_list.append({
                "sec_id": sec_id, "sec_num": num_txt.rstrip("."),
                "primary": primary, "alt": alt, "text": def_text,
            })

    direct_sec_ids = []
    for child in main:
        tag = local(child.tag)
        if tag in ("section", "article"):
            sid = child.attrib.get("name") or child.attrib.get("temporalId") or child.attrib.get("id") or ""
            if sid and sid not in sections_by_id:
                process_section(child, "MAIN")
                direct_sec_ids.append(sid)
        elif tag in ("part", "schedule", "chapter", "division"):
            if direct_sec_ids:
                parts_out.append({
                    "id": "MAIN", "kind": "part", "num": "主體條文", "heading": "", "sections": direct_sec_ids,
                })
                direct_sec_ids = []
            pid = child.attrib.get("name") or child.attrib.get("id") or f"{tag}_{len(parts_out)}"
            num_el = child.find("h:num", NS)
            head_el = child.find("h:heading", NS)
            p_num = clean_ws("".join(num_el.itertext())) if num_el is not None else pid
            p_head = clean_ws("".join(head_el.itertext())) if head_el is not None else ""
            is_sch = (tag == "schedule")
            current_sch_id = pid if is_sch else ""
            sec_ids = []
            for s in list(child.iter(f"{{{NS_URI}}}section")) + list(child.iter(f"{{{NS_URI}}}article")):
                raw_sid = s.attrib.get("name") or s.attrib.get("temporalId") or s.attrib.get("id") or ""
                if not raw_sid:
                    continue
                sid = f"{pid}:{raw_sid}" if is_sch else raw_sid
                if sid not in sections_by_id:
                    process_section(s, pid, forced_sid=sid)
                    sec_ids.append(sid)
            # Capture Schedules that have NO <section> children (e.g. tables, lists, forms, repealed schedules!)
            if is_sch and not sec_ids:
                body_sid = f"{pid}:body"
                body_txt = render_section_body(child)
                if not body_txt:
                    body_txt = clean_ws(inline_text(child))
                sections_by_id[body_sid] = {
                    "id": body_sid, "part": pid, "num": p_num,
                    "heading": p_head, "status": child.attrib.get("status", "operational"),
                    "text": body_txt,
                }
                sec_ids.append(body_sid)
            current_sch_id = ""
            if sec_ids:
                parts_out.append({
                    "id": pid, "kind": tag, "num": p_num, "heading": p_head, "sections": sec_ids,
                })

    if direct_sec_ids:
        parts_out.insert(0, {
            "id": "MAIN", "kind": "part", "num": "主體條文", "heading": "", "sections": direct_sec_ids,
        })

    if not sections_by_id:
        fallback_txt = clean_ws(inline_text(main))
        if not fallback_txt:
            # Check repealed/omitted note at root/meta level
            fallback_txt = clean_ws(" ".join(clean_ws("".join(n.itertext())) for n in root.iter(f"{{{NS_URI}}}sourceNote")))
        if fallback_txt:
            sections_by_id["s0"] = {
                "id": "s0", "part": "MAIN", "num": "全文",
                "heading": "", "status": "operational", "text": fallback_txt,
            }
            parts_out.append({
                "id": "MAIN", "kind": "part", "num": "全文", "heading": "", "sections": ["s0"],
            })

    return parts_out, sections_by_id, defs_list


def parse_chapter_worker(task: tuple) -> tuple[str, dict | None]:
    cap, meta, en_zip_path, en_member, tc_zip_path, tc_member = task
    try:
        en_root = None
        tc_root = None
        if en_zip_path and en_member:
            with zipfile.ZipFile(en_zip_path, "r") as zf:
                en_root = ET.fromstring(zf.read(en_member))
        if tc_zip_path and tc_member:
            with zipfile.ZipFile(tc_zip_path, "r") as zf:
                tc_root = ET.fromstring(zf.read(tc_member))
        if en_root is None and tc_root is None:
            return (cap, None)

        en_units = collect_units(en_root) if en_root is not None else {}
        tc_units = collect_units(tc_root) if tc_root is not None else {}
        valid_units = set(en_units.keys()) | set(tc_units.keys())

        merged_units = {}
        for uid in sorted(valid_units):
            eu = en_units.get(uid, {})
            tu = tc_units.get(uid, {})
            merged_units[uid] = {
                "id": uid,
                "kind": eu.get("kind") or tu.get("kind"),
                "part": eu.get("part") or tu.get("part"),
                "num_en": eu.get("num", uid),
                "num_tc": tu.get("num", uid),
                "heading_en": eu.get("heading", ""),
                "heading_tc": tu.get("heading", ""),
                "sections": eu.get("sections") or tu.get("sections") or [],
            }

        en_parts, en_secs, en_defs = parse_xml_root(en_root, cap, valid_units, "en") if en_root is not None else ([], {}, [])
        tc_parts, tc_secs, tc_defs = parse_xml_root(tc_root, cap, valid_units, "tc") if tc_root is not None else ([], {}, [])

        tc_parts_map = {p["id"]: p for p in tc_parts}
        base_parts = en_parts if en_parts else tc_parts
        merged_parts = []
        merged_sections = {}

        for p in base_parts:
            tp = tc_parts_map.get(p["id"], {})
            num_en = p["num"] if p["id"] != "MAIN" else "Main Provisions"
            num_tc = tp.get("num", p["num"]) if p["id"] != "MAIN" else "主體條文"
            merged_parts.append({
                "id": p["id"], "kind": p["kind"],
                "num_en": num_en, "num_tc": num_tc,
                "heading_en": p["heading"], "heading_tc": tp.get("heading", p["heading"]),
                "sections": p["sections"],
            })
            for sid in p["sections"]:
                es = en_secs.get(sid, {})
                ts = tc_secs.get(sid, {})
                merged_sections[sid] = {
                    "id": sid, "part": p["id"],
                    "num": es.get("num") or ts.get("num") or sid,
                    "heading_en": es.get("heading", ""), "heading_tc": ts.get("heading", ""),
                    "status": es.get("status") or ts.get("status") or "operational",
                    "en": es.get("text", ""), "tc": ts.get("text", ""),
                }

        tc_def_by_en = {}
        tc_def_by_tc = {}
        for d in tc_defs:
            if d["alt"]:
                key = d["alt"].lower()
                if key not in tc_def_by_en or d["sec_id"] in ("s2", "s3"):
                    tc_def_by_en[key] = d
            tkey = d["primary"]
            if tkey not in tc_def_by_tc or d["sec_id"] in ("s2", "s3"):
                tc_def_by_tc[tkey] = d

        definitions = {}
        for d in en_defs:
            en_term = d["primary"]
            tc_term = d["alt"]
            did = f"cap{cap}:{en_term.lower()}"
            if did in definitions and definitions[did]["sec_id"] in ("s2", "s3") and d["sec_id"] not in ("s2", "s3"):
                continue
            tc_match = tc_def_by_en.get(en_term.lower()) or (tc_def_by_tc.get(tc_term) if tc_term else None)
            definitions[did] = {
                "id": did, "cap": cap, "sec_id": d["sec_id"], "sec": f"s. {d['sec_num']}",
                "en": en_term, "tc": tc_match["primary"] if tc_match else tc_term,
                "def_en": d["text"], "def_tc": tc_match["text"] if tc_match else "",
            }

        return (cap, {
            "cap": cap, "parent": meta["parent"], "kind": meta["kind"],
            "version": meta["version"][:10], "status": meta["status"],
            "title_en": meta["en"], "title_tc": meta["tc"],
            "parts": merged_parts, "units": merged_units,
            "sections": merged_sections, "definitions": definitions,
        })
    except Exception as e:
        return (cap, {"_error": str(e)})


def index_zip_members(zip_path: Path) -> dict[str, str]:
    """Map chapter ID -> member path inside a ZIP."""
    mapping = {}
    if not zip_path.exists():
        return mapping
    with zipfile.ZipFile(zip_path, "r") as zf:
        for name in zf.namelist():
            if not name.endswith(".xml"):
                continue
            base = name.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
            # cap_622_20261116000000_en_c.xml or instrument_A101_...xml
            m = re.match(r"^(?:cap|instrument)_([0-9A-Za-z]+)_", base)
            if m:
                mapping[m.group(1)] = name
            else:
                m2 = re.match(r"^([A-Za-z][0-9A-Za-z]+)_", base)
                if m2:
                    mapping[m2.group(1)] = name
    return mapping


def main():
    t0 = time.time()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    cat_raw = (ROOT / "public/catalogue-data.js").read_text(encoding="utf-8")
    mc = re.search(r"window\.HK_CATALOGUE\s*=\s*(\{.*\});", cat_raw, re.S)
    cat = json.loads(mc.group(1)) if mc else {"rows": []}
    titles_raw = (ROOT / "public/titles.js").read_text(encoding="utf-8")
    m = re.search(r"window\.HK_TITLES\s*=\s*(\{.*\});", titles_raw, re.S)
    titles = json.loads(m.group(1)) if m else {}

    # Index all 8 ZIPs once
    en_index: dict[str, tuple[str, str]] = {}
    tc_index: dict[str, tuple[str, str]] = {}
    for (lang, key), fname in ARCHIVE_FILES.items():
        zp = ZIP_DIR / fname
        if not zp.exists():
            print(f"WARN: missing archive {zp}")
            continue
        members = index_zip_members(zp)
        target = en_index if lang == "en" else tc_index
        for cap_id, mem in members.items():
            target[cap_id] = (str(zp), mem)
    print(f"Indexed {len(en_index)} EN and {len(tc_index)} TC XML members from ZIPs in {time.time()-t0:.1f}s", flush=True)

    tasks = []
    for r in cat["rows"]:
        cap, kind, parent, ver, cur, pen, status = r[:7]
        t = titles.get(cap, [f"Cap. {cap}", f"第 {cap} 章"])
        meta = {
            "cap": cap, "kind": kind, "parent": parent or cap,
            "version": ver or "", "status": status or "",
            "en": t[0], "tc": t[1],
        }
        en_zp, en_mem = en_index.get(cap, ("", ""))
        tc_zp, tc_mem = tc_index.get(cap, ("", ""))
        if en_mem or tc_mem:
            tasks.append((cap, meta, en_zp, en_mem, tc_zp, tc_mem))

    print(f"Parsing {len(tasks)} chapters across {os.cpu_count() or 4} CPU cores...", flush=True)
    parsed: dict[str, dict] = {}
    errors = 0
    with concurrent.futures.ProcessPoolExecutor(max_workers=min(8, os.cpu_count() or 4)) as ex:
        for cap, obj in ex.map(parse_chapter_worker, tasks, chunksize=24):
            if obj is None:
                continue
            if "_error" in obj:
                errors += 1
                continue
            parsed[cap] = obj

    print(f"Parsed {len(parsed)} chapters ({errors} errors) in {time.time()-t0:.1f}s. Applying definition inheritance & writing JSONs...", flush=True)

    cap1_shared = {}
    if "1" in parsed:
        for did, d in parsed["1"]["definitions"].items():
            if d["en"].lower() in CAP1_SHARED_TERMS_EN:
                cap1_shared[did] = d

    manifest = {}
    total_secs = 0
    for cap, obj in sorted(parsed.items()):
        local_en = {d["en"].lower() for d in obj["definitions"].values() if d.get("en")}
        local_tc = {d["tc"] for d in obj["definitions"].values() if d.get("tc")}

        parent = obj["parent"]
        if parent != cap and parent in parsed:
            for did, d in parsed[parent]["definitions"].items():
                if d["en"].lower() not in local_en and (not d["tc"] or d["tc"] not in local_tc):
                    obj["definitions"][did] = d
                    local_en.add(d["en"].lower())
                    if d["tc"]:
                        local_tc.add(d["tc"])

        if cap != "1":
            for did, d in cap1_shared.items():
                if d["en"].lower() not in local_en and (not d["tc"] or d["tc"] not in local_tc):
                    obj["definitions"][did] = d

        out_path = OUT_DIR / f"{cap}.json"
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))

        manifest[cap] = {
            "sections": len(obj["sections"]),
            "parts": len(obj["parts"]),
            "defs": len(obj["definitions"]),
            "version": obj["version"],
            "parent": obj["parent"],
        }
        total_secs += len(obj["sections"])

    manifest_path = OUT_DIR / "manifest.js"
    with open(manifest_path, "w", encoding="utf-8") as f:
        f.write("// Generated by scripts/build_all_chapters.py\n")
        f.write("window.HK_FULL_CHAPTERS = ")
        json.dump(manifest, f, ensure_ascii=False, separators=(",", ":"))
        f.write(";\n")

    print(
        f"COMPLETE in {time.time()-t0:.1f}s: {len(manifest):,} chapters written to {OUT_DIR} "
        f"({total_secs:,} total sections).",
        flush=True,
    )


if __name__ == "__main__":
    main()
