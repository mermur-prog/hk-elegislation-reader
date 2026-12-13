#!/usr/bin/env python3
"""Fetch official DATA.GOV.HK HKeL current legislation lists (EN & zh-Hant)
and generate public/catalogue-data.js and public/titles.js independently."""
from __future__ import annotations
import json
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PUB = ROOT / "public"
CACHE = ROOT / ".cache"

URLS = {
    "en": "https://resource.data.one.gov.hk/doj/data/hkel_list_c_all_en.xml",
    "tc": "https://resource.data.one.gov.hk/doj/data/hkel_list_c_all_zh-Hant.xml",
}


def fetch_xml(lang: str, url: str) -> bytes:
    CACHE.mkdir(parents=True, exist_ok=True)
    cache_path = CACHE / f"hkel_list_{lang}.xml"
    if cache_path.exists() and cache_path.stat().st_size > 0:
        return cache_path.read_bytes()
    req = urllib.request.Request(url, headers={"User-Agent": "HKLegislationReader/1.0"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = resp.read()
    cache_path.write_bytes(data)
    return data


def parse_chapters(root: ET.Element, title_tag: str) -> dict[str, dict]:
    out = {}
    for ch in root.findall("Chapter"):
        cap = (ch.findtext("CapNo") or "").strip()
        if not cap:
            continue
        title = (ch.findtext(title_tag) or "").strip()
        kind = (ch.findtext("LegislationType") or "O").strip()
        parent = (ch.findtext("PrincipalOrdinance") or cap).strip()
        ver_el = ch.find("Version/VersionDate")
        version = (ver_el.text or "").strip() if ver_el is not None else ""
        status = ver_el.attrib.get("statusCategory", "InEffect") if ver_el is not None else "InEffect"
        out[cap] = {
            "cap": cap,
            "kind": kind,
            "parent": parent or cap,
            "version": version,
            "status": status,
            "title": title,
        }
    return out


def main():
    PUB.mkdir(parents=True, exist_ok=True)
    en_root = ET.fromstring(fetch_xml("en", URLS["en"]))
    tc_root = ET.fromstring(fetch_xml("tc", URLS["tc"]))

    updated_at = en_root.attrib.get("UpdatedDateTime", "")
    en_recs = parse_chapters(en_root, "ChapterTitleEnglish")
    tc_recs = parse_chapters(tc_root, "ChapterTitleTraditionalChinese")

    all_caps = sorted(set(en_recs.keys()) | set(tc_recs.keys()))
    rows = []
    titles = {}
    for cap in all_caps:
        er = en_recs.get(cap) or tc_recs[cap]
        tr = tc_recs.get(cap) or en_recs[cap]
        rows.append([cap, er["kind"], er["parent"], er["version"], "true", "false", er["status"]])
        titles[cap] = [er["title"] or f"Cap. {cap}", tr["title"] or f"第 {cap} 章"]

    with open(PUB / "catalogue-data.js", "w", encoding="utf-8") as f:
        f.write(f"// Generated directly from official DATA.GOV.HK HKeL lists ({updated_at}).\n")
        f.write("// Data source: Department of Justice, HKSAR Government via DATA.GOV.HK.\n")
        f.write("window.HK_CATALOGUE = ")
        json.dump({"updatedAt": updated_at, "rows": rows}, f, ensure_ascii=False, separators=(",", ":"))
        f.write(";\n")

    with open(PUB / "titles.js", "w", encoding="utf-8") as f:
        f.write(f"// Generated directly from official DATA.GOV.HK HKeL lists ({updated_at}).\n")
        f.write("window.HK_TITLES = ")
        json.dump(titles, f, ensure_ascii=False, separators=(",", ":"))
        f.write(";\n")

    print(f"Wrote public/catalogue-data.js ({len(rows)} rows) and public/titles.js ({len(titles)} titles), updatedAt={updated_at}")


if __name__ == "__main__":
    main()
