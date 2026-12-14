# Hong Kong e-Legislation Reader · 香港法例閱讀器

A static web reader for current Hong Kong legislation, covering 3,174 Ordinances, subsidiary legislation, and constitutional instruments (69,139 bilingual provisions) with inline statutory definitions and cross-reference navigation.

Live site: [hk-elegislation-reader.pages.dev](https://hk-elegislation-reader.pages.dev/)

香港現行法例靜態網頁閱讀器，收錄 3,174 章主體條例、附屬法例及憲制文書（共 69,139 條中英雙語條文），支援條文內法定釋義查閱及交叉引用導覽。

---

## Features · 主要功能

- **Index & Search · 法例索引與搜尋** — Browse Ordinances numerically with collapsible subsidiary legislation and instant keyword filtering in English or Traditional Chinese.
- **Scoped Definitions · 分層法定釋義** — Defined terms are underlined inline and open in a resizable side panel, resolving definitions by scope (Section, Subdivision, Division, Part, Ordinance, Principal Ordinance, and Cap. 1).
- **Cross-References · 交叉引用預覽** — Inspect and jump directly to referenced sections, Parts, Divisions, Subdivisions, and other Ordinances with target highlighting.
- **Bilingual Display · 雙語切換** — Switch between side-by-side bilingual, Traditional Chinese, and English views across both the index and legislation text.

## Updating Legislation Data · 更新法例資料

Current Hong Kong legislation XML is published weekly by the Department of Justice on [DATA.GOV.HK](https://data.gov.hk/en-data/dataset/hk-doj-hkel-legislation-current). To rebuild `public/` from the latest release:

```sh
python3 scripts/build_catalogue.py
python3 scripts/fetch_all_hkel.py
python3 scripts/build_all_chapters.py
python3 scripts/upgrade_database.py
python3 scripts/fix_cross_cap_refs.py
python3 scripts/clean_repealed_refs.py
python3 scripts/extend_subclause_refs.py
python3 scripts/validate_and_repair_refs.py
python3 scripts/strict_qa_repair.py
python3 scripts/normalize_formatting.py
rm -rf .cache
```

## Data Source, Disclaimer & License · 資料來源、免責聲明及授權 

- Legislation data is sourced from the Hong Kong e-Legislation dataset published by the Department of Justice via [DATA.GOV.HK](https://data.gov.hk/tc-data/dataset/hk-doj-hkel-legislation-current). Intellectual property rights in the legislation data remain with the Government of the Hong Kong Special Administrative Region.
- This reader is provided for reference only and does not constitute legal advice. For official and verified legal texts, refer to [Hong Kong e-Legislation](https://www.elegislation.gov.hk/).
- Source code is licensed under the [MIT License](LICENSE).
