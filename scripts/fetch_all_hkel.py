#!/usr/bin/env python3
"""Download all 8 official DATA.GOV.HK current HKeL ZIP archives (EN & zh-Hant) into .cache/hkel_zips/."""
from __future__ import annotations
import concurrent.futures
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / ".cache" / "hkel_zips"

ARCHIVES = [
    ("en", "1-300", "https://resource.data.one.gov.hk/doj/data/hkel_c_leg_cap_1_cap_300_en.zip"),
    ("tc", "1-300", "https://resource.data.one.gov.hk/doj/data/hkel_c_leg_cap_1_cap_300_zh-Hant.zip"),
    ("en", "301-600", "https://resource.data.one.gov.hk/doj/data/hkel_c_leg_cap_301_cap_600_en.zip"),
    ("tc", "301-600", "https://resource.data.one.gov.hk/doj/data/hkel_c_leg_cap_301_cap_600_zh-Hant.zip"),
    ("en", "601-end", "https://resource.data.one.gov.hk/doj/data/hkel_c_leg_cap_601_cap_end_en.zip"),
    ("tc", "601-end", "https://resource.data.one.gov.hk/doj/data/hkel_c_leg_cap_601_cap_end_zh-Hant.zip"),
    ("en", "instruments", "https://resource.data.one.gov.hk/doj/data/hkel_c_instruments_en.zip"),
    ("tc", "instruments", "https://resource.data.one.gov.hk/doj/data/hkel_c_instruments_zh-Hant.zip"),
]


def download_one(lang: str, key: str, url: str) -> tuple[str, int]:
    fname = url.rsplit("/", 1)[-1]
    dest = OUT_DIR / fname
    req_head = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "HKLawReader/1.0"})
    with urllib.request.urlopen(req_head, timeout=30) as r:
        expected = int(r.headers.get("Content-Length") or 0)
    if dest.exists() and expected and dest.stat().st_size == expected:
        print(f"[SKIP] {fname} already complete ({expected:,} bytes)", flush=True)
        return (fname, expected)

    tmp = dest.with_suffix(".zip.part")
    req = urllib.request.Request(url, headers={"User-Agent": "HKLawReader/1.0"})
    downloaded = 0
    with urllib.request.urlopen(req, timeout=300) as resp, open(tmp, "wb") as out:
        while True:
            chunk = resp.read(1024 * 1024)
            if not chunk:
                break
            out.write(chunk)
            downloaded += len(chunk)
    tmp.replace(dest)
    print(f"[DONE] {fname} ({downloaded:,} bytes)", flush=True)
    return (fname, downloaded)


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    total = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        futs = [ex.submit(download_one, *a) for a in ARCHIVES]
        for fut in concurrent.futures.as_completed(futs):
            fname, n = fut.result()
            total += n
    print(f"ALL 8 ARCHIVES READY: {total:,} bytes in {OUT_DIR}", flush=True)


if __name__ == "__main__":
    main()
