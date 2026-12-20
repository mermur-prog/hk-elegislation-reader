(() => {
  "use strict";

  const CAT = window.HK_CATALOGUE || { rows: [] };
  const TITLES = window.HK_TITLES || {};
  const FULL_CHAPTERS = window.HK_FULL_CHAPTERS || {};

  // Index ALL 3,174 Hong Kong ordinances & subsidiary legislation
  const allRecords = [];
  const byCap = new Map();
  const childrenByParent = new Map();

  for (const row of (CAT.rows || [])) {
    const [cap, kind, parent, version, , , status] = row;
    const t = TITLES[cap] || ["", ""];
    const rec = {
      cap,
      kind, // 'O' or 'S'
      parent: parent || cap,
      version: version || "",
      status: status || "",
      en: t[0] || `Cap. ${cap}`,
      tc: t[1] || `第 ${cap} 章`,
    };
    allRecords.push(rec);
    byCap.set(cap, rec);
    if (!childrenByParent.has(rec.parent)) childrenByParent.set(rec.parent, []);
    childrenByParent.get(rec.parent).push(rec);
  }

  // Dynamic cache for all 3,174 full official chapters: cap -> { data, matcherEn, matcherTc, enLookup, tcLookup }
  const chapterCache = new Map();
  const loadingChapters = new Set();

  function escapeRegex(s) {
    return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  }

  function compileChapterEntry(data) {
    // Map each section ID to its containing Division and Subdivision for strict scope resolution
    const secToDiv = new Map();
    const secToSubdiv = new Map();
    for (const [uid, u] of Object.entries(data.units || {})) {
      for (const sid of (u.sections || [])) {
        if (u.kind === "division") secToDiv.set(sid, uid);
        else if (u.kind === "subdivision") secToSubdiv.set(sid, uid);
      }
    }

    // Build structured Part -> Division -> Subdivision -> Section tree for left TOC
    const tocTree = (data.parts || []).map((part, partIdx) => {
      const nodes = []; // mixed array of { type: 'division', unit, children } or { type: 'section', sid }
      let curDivNode = null;
      let curSubdivNode = null;
      for (const sid of (part.sections || [])) {
        const divId = secToDiv.get(sid) || "";
        const subdivId = secToSubdiv.get(sid) || "";
        if (divId) {
          if (!curDivNode || curDivNode.id !== divId) {
            curDivNode = { type: "division", id: divId, unit: data.units[divId], children: [] };
            nodes.push(curDivNode);
            curSubdivNode = null;
          }
          if (subdivId) {
            if (!curSubdivNode || curSubdivNode.id !== subdivId) {
              curSubdivNode = { type: "subdivision", id: subdivId, unit: data.units[subdivId], sections: [] };
              curDivNode.children.push(curSubdivNode);
            }
            curSubdivNode.sections.push(sid);
          } else {
            curSubdivNode = null;
            curDivNode.children.push({ type: "section", sid });
          }
        } else {
          curDivNode = null;
          curSubdivNode = null;
          nodes.push({ type: "section", sid });
        }
      }
      return { part, partIdx, nodes };
    });

    // Group ALL definitions (across all scopes) by English term and Traditional Chinese term
    const enLookup = new Map(); // lower_en -> Array<def>
    const tcLookup = new Map(); // tc -> Array<def>
    const enTerms = [];
    const tcTerms = [];
    for (const def of Object.values(data.definitions || {})) {
      const enOk = def.en && (def.en.length >= 4 || (def.en.length === 3 && def.en === def.en.toUpperCase() && /^[A-Z]{3}$/.test(def.en)));
      if (enOk) {
        const key = def.en.toLowerCase();
        if (!enLookup.has(key)) {
          enLookup.set(key, []);
          enTerms.push(def.en);
        }
        enLookup.get(key).push(def);
      }
      if (def.tc && def.tc.length >= 2) {
        if (!tcLookup.has(def.tc)) {
          tcLookup.set(def.tc, []);
          tcTerms.push(def.tc);
        }
        tcLookup.get(def.tc).push(def);
      }
    }
    enTerms.sort((a, b) => b.length - a.length);
    tcTerms.sort((a, b) => b.length - a.length);
    return {
      data,
      secToDiv,
      secToSubdiv,
      tocTree,
      enLookup,
      tcLookup,
      matcherEn: enTerms.length ? new RegExp(`\\b(${enTerms.map(escapeRegex).join("|")})\\b`, "gi") : null,
      matcherTc: tcTerms.length ? new RegExp(`(${tcTerms.map(escapeRegex).join("|")})`, "g") : null,
    };
  }

  function resolveBestDefinition(candidates, cap, entry, secId) {
    if (!candidates || !candidates.length) return null;
    const secObj = secId && entry.data.sections && entry.data.sections[secId];
    const partId = secObj ? (secObj.part || "") : "";
    const divId = secId ? (entry.secToDiv.get(secId) || "") : "";
    const subdivId = secId ? (entry.secToSubdiv.get(secId) || "") : "";

    let best = null;
    let bestRank = 999;

    for (const d of candidates) {
      let rank = 999;
      const sc = d.scope || "ordinance";
      const scId = d.scope_id || "";
      if (d.cap === cap) {
        if (sc === "section") {
          if (secId && scId === secId) rank = 1;
        } else if (sc === "subdivision") {
          if (subdivId && scId === subdivId) rank = 2;
        } else if (sc === "division") {
          if (divId && scId === divId) rank = 3;
        } else if (sc === "part" || sc === "schedule") {
          if (partId && scId === partId) rank = 4;
        } else {
          // Ordinance-wide general interpretation
          rank = 5;
        }
      } else if (d.cap !== "1") {
        // Inherited from Principal Ordinance for subsidiary legislation
        if (sc === "ordinance") rank = 6;
      } else {
        // Cap. 1 universal interpretation
        if (sc === "ordinance") rank = 7;
      }
      if (rank < bestRank) {
        bestRank = rank;
        best = d;
      }
    }
    return best;
  }

  async function ensureChapter(cap) {
    if (chapterCache.has(cap)) return chapterCache.get(cap);
    if (!FULL_CHAPTERS[cap]) return null;
    loadingChapters.add(cap);
    const res = await fetch(`chapters/${encodeURIComponent(cap)}.json`, { cache: "no-store" });
    const data = await res.json();
    const entry = compileChapterEntry(data);
    chapterCache.set(cap, entry);
    loadingChapters.delete(cap);
    return entry;
  }

  // App state
  const state = {
    view: "index", // 'index' | 'reader'
    query: "",
    pageSize: 80,
    expandedSubs: new Set(), // parent cap IDs whose sub-legislation drawer is expanded
    lang: "both",  // 'both' | 'tc' | 'en'
    currentCap: null,
    currentPartIdx: 0,
    focusTarget: null, // { secId, tc, en } — stays highlighted until next click on main pane
    sidebarSectionKey: null, // e.g. "622:s619" — auto-clears only when switching sections
    sidebarStack: [],
    tocManualExpanded: new Set(), // branches explicitly opened by clicking in TOC (stay open until manually folded)
    tocAutoExpanded: new Set(),   // branches opened solely by scroll-spy (auto-fold when scrolled past)
    tocManualCollapsed: new Set(), // branches user explicitly folded while active
    tocHidden: false,
    activeTocSecId: null,
    // Full-ordinance keyword search inside right sidebar
    ordSearchQuery: "",
    ordSearchResults: [], // [{ partIdx, secId, secLabel, title, snippetHtml, hitCount }]
    ordSearchActiveIdx: -1,
    searchPanelOpen: true,
    defsPanelOpen: true,
  };

  function isTocOpen(uid) {
    return state.tocManualExpanded.has(uid) || state.tocAutoExpanded.has(uid);
  }

  function compareCap(a, b) {
    const parse = (c) => {
      const m = String(c).match(/^([A-Za-z]*)(\d+)(.*)$/);
      if (!m) return [1, "", 999999, String(c)];
      return [m[1] ? 1 : 0, m[1], Number(m[2]), m[3]];
    };
    const pa = parse(a), pb = parse(b);
    for (let i = 0; i < 4; i++) {
      if (pa[i] !== pb[i]) return pa[i] < pb[i] ? -1 : 1;
    }
    return 0;
  }

  function esc(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function getDefinitionById(id, preferredCap = state.currentCap) {
    if (preferredCap && chapterCache.has(preferredCap)) {
      const defs = chapterCache.get(preferredCap).data.definitions;
      if (defs && defs[id]) return defs[id];
    }
    for (const entry of chapterCache.values()) {
      if (entry.data.definitions && entry.data.definitions[id]) {
        return entry.data.definitions[id];
      }
    }
    return null;
  }

  function highlightDefinedTermsInPlain(escapedSegment, lang, cap, excludeTermId = null, secId = null) {
    const entry = chapterCache.get(cap);
    if (!entry) return escapedSegment;
    const matcher = lang === "tc" ? entry.matcherTc : entry.matcherEn;
    if (!matcher) return escapedSegment;
    return escapedSegment.replace(matcher, (match) => {
      const candidates = lang === "tc" ? entry.tcLookup.get(match) : entry.enLookup.get(match.toLowerCase());
      const def = resolveBestDefinition(candidates, cap, entry, secId);
      if (!def || def.id === excludeTermId) return match;
      const id = def.id;
      const isCross = def.cap !== cap;
      const isActive = state.sidebarStack.some(x => x.type === "term" && x.id === id);
      const cls = `def-term${isCross ? " cross-cap" : ""}${isActive ? " active-term" : ""}`;
      const scopeHint = def.scope && def.scope !== "ordinance" ? ` · ${def.scope} 適用` : "";
      const tip = `定義出處：Cap. ${def.cap} ${def.sec}${scopeHint}（點擊於側邊欄展開）`;
      return `<span class="${cls}" data-term-id="${esc(id)}" data-term-cap="${esc(cap)}" title="${esc(tip)}" tabindex="0" role="button">${match}</span>`;
    });
  }

  function stripRefTags(raw) {
    return String(raw || "").replace(/\[\[ref:[^|\]]+\|([^\]]+)\]\]/g, "$1");
  }

  function applySearchMarksToPlain(escapedText) {
    const q = state.ordSearchQuery;
    if (!q) return escapedText;
    const rx = new RegExp(`(${escapeRegex(esc(q))})`, "gi");
    return escapedText.replace(rx, `<mark class="search-hit">$1</mark>`);
  }

  function formatChapterText(raw, lang, cap, excludeTermId = null, secId = null) {
    const escaped = esc(raw);
    const parts = escaped.split(/(\[\[ref:[^|\]]+\|[^\]]+\]\])/g);
    const rendered = parts.map(seg => {
      const m = seg.match(/^\[\[ref:([^|\]]+)\|([^\]]+)\]\]$/);
      if (m) {
        const inner = state.ordSearchQuery ? applySearchMarksToPlain(m[2]) : m[2];
        return `<span class="xref-link" data-ref-key="${m[1]}" title="點擊於側邊欄預覽此引用" tabindex="0" role="button">${inner}</span>`;
      }
      const withDefs = highlightDefinedTermsInPlain(seg, lang, cap, excludeTermId, secId);
      if (!state.ordSearchQuery) return withDefs;
      // Highlight keyword only in text nodes outside HTML tags
      return withDefs.replace(/(<[^>]+>)|([^<]+)/g, (full, tag, txt) => (tag ? tag : applySearchMarksToPlain(txt)));
    }).join("");
    return rendered;
  }

  // ==================== VIEW 1: LEGISLATION INDEX ====================
  function renderIndex() {
    const q = state.query.trim().toLowerCase();
    const listEl = document.getElementById("index-list");
    const countEl = document.getElementById("index-count");

    const matchesText = (r) => {
      if (!q) return true;
      return (
        r.cap.toLowerCase().includes(q) ||
        r.tc.toLowerCase().includes(q) ||
        r.en.toLowerCase().includes(q)
      );
    };

    const groups = [];
    const seenParent = new Set();

    for (const r of allRecords) {
      const pKey = r.parent;
      if (seenParent.has(pKey)) continue;
      const family = childrenByParent.get(pKey) || [r];
      const principal = family.find(x => x.cap === pKey) || family[0];
      const subs = family.filter(x => x.cap !== principal.cap).sort((a, b) => compareCap(a.cap, b.cap));

      const pMatch = matchesText(principal);
      const matchingSubs = subs.filter(matchesText);

      if (pMatch || matchingSubs.length > 0) {
        seenParent.add(pKey);
        groups.push({
          principal,
          subs: q && !pMatch ? matchingSubs : subs,
          autoOpenSubs: !!(q && matchingSubs.length > 0),
        });
      }
    }

    // Strict numeric chapter order: Cap. 1, Cap. 2, Cap. 3, Cap. 4, ...
    groups.sort((a, b) => compareCap(a.principal.cap, b.principal.cap));

    // Sync Index hero copy & search placeholder with selected language (both / tc / en)
    const titleEl = document.getElementById("index-title");
    const descEl = document.getElementById("index-desc");
    const searchEl = document.getElementById("index-search");
    const backBtn = document.getElementById("back-to-index");
    if (backBtn) {
      backBtn.textContent = state.lang === "en" ? "← Back to Index" : "← 返回法例索引";
    }
    if (titleEl && descEl && searchEl) {
      if (state.lang === "en") {
        titleEl.textContent = "Index of Hong Kong Legislation";
        descEl.innerHTML = "Covers all <strong>3,174</strong> principal ordinances and subsidiary legislation. Search or select any chapter to read full statutory text with the interactive definition and cross-reference sidebar.";
        searchEl.placeholder = "Search Cap. number or title (e.g. 57, Employment, 622, Companies, 571)...";
      } else if (state.lang === "tc") {
        titleEl.textContent = "香港法例及附屬法例索引";
        descEl.innerHTML = "涵蓋全港 <strong>3,174</strong> 項主體條例及附屬法例。搜尋或點選任何法例即可進入條文閱讀器，並使用灰色虛線釋義及交叉引用側邊欄。";
        searchEl.placeholder = "搜尋章號或法例名稱（例如：57、僱傭、公司、622、證券、銀行）...";
      } else {
        titleEl.innerHTML = `香港法例及附屬法例索引<span style="display:block;font-size:13.5px;font-weight:500;color:var(--muted);margin-top:3px;font-family:var(--font-sans);">Index of Hong Kong Legislation</span>`;
        descEl.innerHTML = "涵蓋全港 <strong>3,174</strong> 項主體條例及附屬法例，點選任何法例即可查閱雙語全文、釋義及交叉引用。<br><span style=\"font-size:12px;color:#647478;\">All 3,174 Hong Kong ordinances &amp; subsidiary legislation with interactive definitions and cross-references.</span>";
        searchEl.placeholder = "搜尋章號／中英文法例名稱 · Search Cap. or title (e.g. 57, Companies, 622)...";
      }
    }

    countEl.textContent = state.lang === "en"
      ? `${groups.length.toLocaleString()} Ordinances · ${allRecords.length.toLocaleString()} Chapters`
      : `主體條例：${groups.length.toLocaleString()} 項 · 共 ${allRecords.length.toLocaleString()} 章`;

    const visibleGroups = groups.slice(0, state.pageSize);
    if (!visibleGroups.length) {
      listEl.innerHTML = `<div class="notice-card"><p>${state.lang === "en"
        ? `No legislation matched "${esc(state.query)}". Try another Cap. number or keyword.`
        : `找不到符合「${esc(state.query)}」的法例，請嘗試其他章號或關鍵字。`}</p></div>`;
      return;
    }

    const renderTitles = (rec) => {
      if (state.lang === "en") return `<div class="cap-tc">${esc(rec.en)}</div>`;
      if (state.lang === "tc") return `<div class="cap-tc">${esc(rec.tc)}</div>`;
      return `<div class="cap-tc">${esc(rec.tc)}</div><div class="cap-en">${esc(rec.en)}</div>`;
    };

    const rowsHtml = visibleGroups.map(({ principal: p, subs, autoOpenSubs }) => {
      const isOpen = autoOpenSubs || state.expandedSubs.has(p.cap);
      const subBtnText = state.lang === "en"
        ? `${isOpen ? "▾" : "▸"} ${subs.length} Sub-leg.`
        : `${isOpen ? "▾" : "▸"} ${subs.length} 項附屬法例`;
      return `
        <div class="cap-group">
          <div class="cap-row-wrap">
            <button class="cap-row" data-open-cap="${esc(p.cap)}">
              <span class="cap-num">Cap. ${esc(p.cap)}</span>
              <div class="cap-titles">${renderTitles(p)}</div>
            </button>
            <div class="cap-badges">
              ${subs.length ? `<button class="sub-toggle-btn ${isOpen ? "open" : ""}" data-toggle-subs="${esc(p.cap)}" aria-expanded="${isOpen}">${subBtnText}</button>` : ""}
            </div>
          </div>
          ${subs.length && isOpen ? `
            <div class="sub-list">
              ${subs.map(s => `
                <button class="sub-row" data-open-cap="${esc(s.cap)}">
                  <span class="cap-num">↳ Cap. ${esc(s.cap)}</span>
                  <div class="cap-titles">${renderTitles(s)}</div>
                  <div class="cap-badges">
                    <span class="badge">${state.lang === "en" ? "Subsidiary" : "附屬法例"}</span>
                  </div>
                </button>
              `).join("")}
            </div>
          ` : ""}
        </div>
      `;
    }).join("");

    const moreBtn = groups.length > state.pageSize
      ? `<div class="load-more-wrap"><button id="load-more-btn" class="load-more-btn">${state.lang === "en"
          ? `Show more ordinances (${(groups.length - state.pageSize).toLocaleString()} remaining)`
          : `顯示更多條例（尚餘 ${(groups.length - state.pageSize).toLocaleString()} 項）`}</button></div>`
      : "";

    listEl.innerHTML = `<div class="index-sheet">${rowsHtml}</div>${moreBtn}`;
  }

  // ==================== HANGING-INDENT CLAUSE RENDERER ====================
  function lineMatchesFocus(line, term, lang) {
    if (!term) return false;
    const trimmed = line.trim();
    const lowLine = trimmed.toLowerCase();
    const lowTerm = term.toLowerCase();
    if (lang === "tc") {
      return trimmed.startsWith(`• ${term}`) || trimmed.startsWith(`${term} `) || trimmed.startsWith(`${term}(`) || trimmed.startsWith(`${term}（`);
    }
    return lowLine.startsWith(`• ${lowTerm}`) || lowLine.startsWith(`${lowTerm} `) || lowLine.startsWith(`${lowTerm}(`) || lowLine.startsWith(`${lowTerm},`);
  }

  function classifyClauseLine(rawLine) {
    const leadingSpaces = (rawLine.match(/^ */) || [""])[0].length;
    const trimmed = rawLine.trim();
    if (!trimmed) return null;

    // Official HKeL bracketed omission / repeal / not-yet-in-operation annotations
    if (/^\((?:Repealed|Omitted|Not yet in operation|Adaptation|由.+廢除|已略去|已失時效|尚未實施|具追溯力)/i.test(trimmed)) {
      return { cls: "status-note", marker: "", body: trimmed };
    }

    if (trimmed.startsWith("• ")) {
      return { cls: "lvl-bullet", marker: "•", body: trimmed.slice(2) };
    }
    let m = trimmed.match(/^(\([0-9]+[A-Za-z]*\))\s*(.*)$/);
    if (m) return { cls: "has-marker lvl-1", marker: m[1], body: m[2] };

    m = trimmed.match(/^(\((?:i{1,3}|iv|v|vi{0,3}|ix|x|xi{0,3})\))\s*(.*)$/);
    if (m && (leadingSpaces >= 4 || m[1].length >= 4)) {
      return { cls: "has-marker lvl-3", marker: m[1], body: m[2] };
    }

    m = trimmed.match(/^(\([a-z]{1,2}\))\s*(.*)$/);
    if (m) return { cls: "has-marker lvl-2", marker: m[1], body: m[2] };

    m = trimmed.match(/^(\([A-Z]{1,2}\))\s*(.*)$/);
    if (m) return { cls: "has-marker lvl-4", marker: m[1], body: m[2] };

    if (leadingSpaces >= 6) return { cls: "lvl-3", marker: "", body: trimmed };
    if (leadingSpaces >= 4) return { cls: "lvl-2", marker: "", body: trimmed };
    if (leadingSpaces >= 2) return { cls: "lvl-1", marker: "", body: trimmed };
    return { cls: "", marker: "", body: trimmed };
  }

  function renderClauseLines(raw, lang, cap, secId, formatter) {
    const lines = String(raw || "").split("\n");
    const ft = state.focusTarget && state.focusTarget.secId === secId ? state.focusTarget : null;
    const term = ft ? (lang === "tc" ? ft.tc : ft.en) : "";
    let matchedIdx = -1;
    if (term) {
      matchedIdx = lines.findIndex(l => lineMatchesFocus(l, term, lang));
      if (matchedIdx === -1) {
        const low = term.toLowerCase();
        matchedIdx = lines.findIndex(l => l.toLowerCase().includes(low));
      }
    }
    return lines.map((line, idx) => {
      const parsed = classifyClauseLine(line);
      if (!parsed) return "";
      const focusCls = idx === matchedIdx ? " clause-focus" : "";
      const fullCls = `clause-line ${parsed.cls}${focusCls}`.trim();
      if (parsed.cls === "status-note") {
        return `<div class="${fullCls}"><span class="clause-text">${esc(parsed.body)}</span></div>`;
      }
      if (parsed.marker) {
        return `<div class="${fullCls}"><span class="clause-marker">${esc(parsed.marker)}</span><span class="clause-text">${formatter(parsed.body)}</span></div>`;
      }
      return `<div class="${fullCls}"><span class="clause-text">${formatter(parsed.body)}</span></div>`;
    }).join("");
  }

  function formatSectionRange(part, sectionsMap, lang) {
    if (!part || !part.sections || !part.sections.length) return "";
    const first = sectionsMap[part.sections[0]];
    const last = sectionsMap[part.sections[part.sections.length - 1]];
    const n1 = first ? first.num.replace(/\.$/, "") : "";
    const n2 = last ? last.num.replace(/\.$/, "") : "";
    if (!n1 || n1 === "全文") return "";
    if (n1 === n2) {
      return lang === "en" ? `Section ${n1}` : `第 ${n1} 條`;
    }
    return lang === "en" ? `Sections ${n1}–${n2}` : `第 ${n1}–${n2} 條`;
  }

  // ==================== VIEW 2: CONTINUOUS FULL-ORDINANCE READER + SIDEBAR ====================
  let partObserver = null;

  function renderPartSectionsHtml(entry, cap, partIdx) {
    const ch = entry.data;
    const part = (ch.parts || [])[partIdx];
    if (!part) return "";
    const gridClass = state.lang === "both" ? "sec-body-grid" : "sec-body-grid single";

    const renderUnitBanner = (u, clsPrefix) => {
      if (!u) return "";
      const urTc = formatSectionRange(u, ch.sections, "tc");
      const urEn = formatSectionRange(u, ch.sections, "en");
      const numStr = state.lang === "en"
        ? `${esc(u.num_en)}${urEn ? ` (${esc(urEn)})` : ""}`
        : state.lang === "tc"
          ? `${esc(u.num_tc)}${urTc ? `（${esc(urTc)}）` : ""}`
          : `${esc(u.num_tc)}${urTc ? `（${esc(urTc)}）` : ""} · ${esc(u.num_en)}${urEn ? ` (${esc(urEn)})` : ""}`;
      const titleStr = state.lang === "en"
        ? esc(u.heading_en)
        : state.lang === "tc"
          ? esc(u.heading_tc)
          : `${esc(u.heading_tc)}${u.heading_en ? ` <span style="font-weight:400;font-size:0.88em;color:var(--muted);">${esc(u.heading_en)}</span>` : ""}`;
      return `
        <div class="statute-${clsPrefix}-banner" id="unit-${esc(u.id)}" data-unit-id="${esc(u.id)}">
          <div class="statute-${clsPrefix}-num">${numStr}</div>
          ${u.heading_tc || u.heading_en ? `<div class="statute-${clsPrefix}-title">${titleStr}</div>` : ""}
        </div>
      `;
    };

    let lastDivId = "";
    let lastSubdivId = "";
    return (part.sections || []).map(sid => {
      const sec = ch.sections[sid];
      if (!sec) return "";
      const divId = entry.secToDiv.get(sid) || "";
      const subdivId = entry.secToSubdiv.get(sid) || "";
      let unitBanners = "";
      if (divId && divId !== lastDivId) {
        unitBanners += renderUnitBanner(ch.units && ch.units[divId], "div");
        lastDivId = divId;
        lastSubdivId = "";
      } else if (!divId) {
        lastDivId = "";
        lastSubdivId = "";
      }
      if (subdivId && subdivId !== lastSubdivId) {
        unitBanners += renderUnitBanner(ch.units && ch.units[subdivId], "subdiv");
        lastSubdivId = subdivId;
      } else if (!subdivId) {
        lastSubdivId = "";
      }
      const isSecFocus = state.focusTarget && state.focusTarget.secId === sec.id && !state.focusTarget.tc && !state.focusTarget.en;
      const numClean = sec.num.replace(/\.$/, "");
      const secNumLabel = numClean === "全文" ? "全文" : (state.lang === "en" ? `s. ${numClean}` : `第 ${numClean} 條`);
      const isInactiveSec = sec.status === "repealed" || sec.status === "omitted";
      const fmtTc = isInactiveSec ? esc : (l => formatChapterText(l, "tc", cap, null, sec.id));
      const fmtEn = isInactiveSec ? esc : (l => formatChapterText(l, "en", cap, null, sec.id));
      return `${unitBanners}
        <article class="section-block ${isSecFocus ? "section-focus" : ""}" id="sec-${esc(sec.id)}" data-sec-id="${esc(sec.id)}" data-part-id="${esc(sec.part || "")}" data-div-id="${esc(divId)}" data-subdiv-id="${esc(subdivId)}">
          <div class="section-head">
            <span class="sec-num">${esc(secNumLabel)}</span>
            <span class="sec-title">${state.lang === "en"
              ? esc(sec.heading_en)
              : state.lang === "tc"
                ? esc(sec.heading_tc)
                : `${esc(sec.heading_tc)}${sec.heading_en ? ` <span style="font-weight:500;color:var(--muted);">· ${esc(sec.heading_en)}</span>` : ""}`}</span>
          </div>
          <div class="${gridClass}">
            ${state.lang !== "en" ? `<div class="sec-col tc">${renderClauseLines(sec.tc, "tc", cap, sec.id, fmtTc)}</div>` : ""}
            ${state.lang !== "tc" ? `<div class="sec-col en">${renderClauseLines(sec.en, "en", cap, sec.id, fmtEn)}</div>` : ""}
          </div>
        </article>
      `;
    }).join("");
  }

  function ensurePartRendered(partIdx) {
    if (!state.currentCap || !chapterCache.has(state.currentCap)) return;
    const wrap = document.querySelector(`#reader-main [data-part-body="${partIdx}"]`);
    if (!wrap || wrap.dataset.hydrated === "1") return;
    const entry = chapterCache.get(state.currentCap);
    wrap.innerHTML = renderPartSectionsHtml(entry, state.currentCap, partIdx);
    wrap.dataset.hydrated = "1";
  }

  function syncActiveTermsDom() {
    const activeIds = new Set(state.sidebarStack.filter(x => x.type === "term").map(x => x.id));
    document.querySelectorAll("#reader-main [data-term-id]").forEach(el => {
      el.classList.toggle("active-term", activeIds.has(el.dataset.termId));
    });
  }

  function renderFullOfficialChapter(main, cap) {
    if (partObserver) {
      partObserver.disconnect();
      partObserver = null;
    }
    const entry = chapterCache.get(cap);
    if (loadingChapters.has(cap) || !entry) {
      const rec = byCap.get(cap);
      main.innerHTML = `<div class="notice-card"><h3>正在載入 Cap. ${esc(cap)} ${rec ? esc(rec.tc) : ""} 完整官方原文...</h3></div>`;
      return;
    }

    const ch = entry.data;
    const parts = ch.parts || [];
    const totalDefs = Object.keys(ch.definitions || {}).length;
    const totalSecs = Object.keys(ch.sections || {}).length;
    // Hydrate all parts immediately for normal ordinances; progressive hydration on scroll for giant (>140 sec) ordinances
    const hydrateAllNow = totalSecs <= 140;

    const kindBadge = ch.kind === "S"
      ? `附屬法例（主體 Cap. ${ch.parent}）`
      : "主體條例";

    // Build subsidiary legislation dropdown inside the Ordinance header
    const family = (childrenByParent.get(ch.parent) || []).filter(x => x.cap !== ch.parent).sort((a, b) => compareCap(a.cap, b.cap));
    const sublegDropdown = family.length ? `
      <select id="subleg-select" class="subleg-select" aria-label="附屬法例清單">
        <option value="">附屬法例（${family.length} 項）▾</option>
        ${ch.kind === "S" ? `<option value="${esc(ch.parent)}">↑ 返回主體條例 Cap. ${esc(ch.parent)}</option>` : ""}
        ${family.map(s => `<option value="${esc(s.cap)}" ${s.cap === ch.cap ? "selected" : ""}>Cap. ${esc(s.cap)} ${esc(state.lang === "en" ? s.en : s.tc)}</option>`).join("")}
      </select>
    ` : "";

    const headerHtml = `
      <div class="ord-header">
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:4px;">
          <span class="cap-pill" style="margin-bottom:0;">Cap. ${esc(ch.cap)} · ${esc(kindBadge)}（版本 ${esc(ch.version)} · ${totalDefs} 個釋義）</span>
          ${sublegDropdown}
        </div>
        <h1>${esc(state.lang === "en" ? ch.title_en : ch.title_tc)}</h1>
        ${state.lang === "both" ? `<div class="en-title">${esc(ch.title_en)}</div>` : ""}
        <div class="hint-bar">
          <span><span class="def-term" style="pointer-events:none;">灰色虛線</span>＝已定義詞語</span>
          <span><span class="def-term cross-cap" style="pointer-events:none;">灰色虛線↗</span>＝跨條例定義（主體條例／Cap. 1）</span>
          <span><span class="xref-link" style="pointer-events:none;">藍色底線</span>＝條文／部／附表／跨法例交叉引用</span>
        </div>
      </div>
    `;

    const focusIdx = Math.max(0, Math.min(state.currentPartIdx || 0, parts.length - 1));
    const partsHtml = parts.map((part, idx) => {
      const rTc = formatSectionRange(part, ch.sections, "tc");
      const rEn = formatSectionRange(part, ch.sections, "en");
      const bannerHtml = `
        <div class="statute-part-banner" id="unit-${esc(part.id)}" data-unit-id="${esc(part.id)}">
          <div class="statute-part-num">${state.lang === "en"
            ? `${esc(part.num_en)}${rEn ? ` (${esc(rEn)})` : ""}`
            : state.lang === "tc"
              ? `${esc(part.num_tc)}${rTc ? `（${esc(rTc)}）` : ""}`
              : `${esc(part.num_tc)}${rTc ? `（${esc(rTc)}）` : ""} · ${esc(part.num_en)}${rEn ? ` (${esc(rEn)})` : ""}`}</div>
          ${part.heading_tc || part.heading_en ? `<div class="statute-part-title">${state.lang === "en"
            ? esc(part.heading_en)
            : state.lang === "tc"
              ? esc(part.heading_tc)
              : `${esc(part.heading_tc)} <span style="font-weight:400;font-size:15px;color:var(--muted);">${esc(part.heading_en)}</span>`}</div>` : ""}
        </div>
      `;
      const shouldHydrate = hydrateAllNow || Math.abs(idx - focusIdx) <= 1;
      const bodyHtml = shouldHydrate
        ? renderPartSectionsHtml(entry, cap, idx)
        : `<div class="part-lazy-placeholder">${state.lang === "en" ? `Loading ${esc(part.num_en)}...` : `捲動至此自動載入 ${esc(part.num_tc)}...`}</div>`;
      return `
        <section class="statute-part-section" id="part-${esc(part.id)}" data-part-idx="${idx}" data-part-id="${esc(part.id)}">
          ${bannerHtml}
          <div class="part-sections-wrap" data-part-body="${idx}" data-hydrated="${shouldHydrate ? "1" : "0"}">${bodyHtml}</div>
        </section>
      `;
    }).join("");

    main.innerHTML = headerHtml + `<div class="statute-sheet">${partsHtml}</div>`;

    if (!hydrateAllNow && "IntersectionObserver" in window) {
      partObserver = new IntersectionObserver((entries) => {
        for (const ev of entries) {
          if (!ev.isIntersecting) continue;
          const wrap = ev.target;
          const pIdx = Number(wrap.dataset.partBody);
          if (wrap.dataset.hydrated !== "1") {
            ensurePartRendered(pIdx);
            partObserver.unobserve(wrap);
          }
        }
      }, { rootMargin: "1600px 0px" });
      main.querySelectorAll('[data-part-body][data-hydrated="0"]').forEach(el => partObserver.observe(el));
    }

    renderLeftToc(cap);
    requestAnimationFrame(() => updateScrollSpy(false));
  }

  // ==================== LEFT COLLAPSIBLE ORDINANCE TOC + SCROLL SPY ====================
  const TOC_CHEV_SVG = `<svg width="11" height="11" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4.5 2.5L8 6l-3.5 3.5"/></svg>`;

  function renderLeftToc(cap) {
    const tocBody = document.getElementById("toc-body");
    const tocTitle = document.getElementById("toc-title");
    const collapseBtn = document.getElementById("toc-collapse-all");
    const closeBtn = document.getElementById("toc-panel-close");
    const reopenTab = document.getElementById("toc-reopen-tab");
    const toggleBtn = document.getElementById("toggle-toc-btn");
    if (!tocBody) return;

    if (tocTitle) tocTitle.textContent = state.lang === "en" ? "Contents" : "條例目錄";
    if (collapseBtn) {
      const lbl = state.lang === "en" ? "Collapse all branches" : "收起全部展開層級";
      collapseBtn.title = lbl;
      collapseBtn.setAttribute("aria-label", lbl);
    }
    if (closeBtn) {
      const lbl = state.lang === "en" ? "Hide sidebar" : "收起左側目錄欄";
      closeBtn.title = lbl;
      closeBtn.setAttribute("aria-label", lbl);
    }
    if (reopenTab) {
      const sp = reopenTab.querySelector("span");
      if (sp) sp.textContent = state.lang === "en" ? "Index" : "目錄";
    }
    if (toggleBtn) toggleBtn.textContent = state.lang === "en" ? "☰ Index" : "☰ 目錄";

    const entry = chapterCache.get(cap);
    if (!entry) {
      tocBody.innerHTML = `<div style="padding:12px;color:var(--muted);font-size:12px;">${state.lang === "en" ? "Loading contents..." : "正在載入目錄..."}</div>`;
      return;
    }

    const ch = entry.data;
    const isBilingual = state.lang === "both";
    const renderUnitLabel = (numTc, headTc, numEn, headEn) => {
      if (state.lang === "en") {
        return `<span class="toc-code">${esc(numEn)}</span>${headEn ? `<span class="toc-text">${esc(headEn)}</span>` : ""}`;
      }
      if (state.lang === "tc") {
        return `<span class="toc-code">${esc(numTc)}</span>${headTc ? `<span class="toc-text">${esc(headTc)}</span>` : ""}`;
      }
      const enSub = `${numEn || ""}${headEn ? ` · ${headEn}` : ""}`.trim();
      return `
        <span class="toc-stack">
          <span class="toc-line-primary"><span class="toc-code">${esc(numTc)}</span>${headTc ? `<span class="toc-text">${esc(headTc)}</span>` : ""}</span>
          ${enSub ? `<span class="toc-sub-en">${esc(enSub)}</span>` : ""}
        </span>
      `;
    };

    const renderSecRow = (sid, partIdx) => {
      const s = ch.sections[sid];
      if (!s) return "";
      const n = s.num.replace(/\.$/, "");
      const numTxt = n === "全文" ? "全文" : (state.lang === "en" ? `s.${n}` : n);
      const headTc = s.heading_tc || s.heading_en || "";
      const headEn = s.heading_en || "";
      const fullTip = n === "全文"
        ? (isBilingual && headEn ? `${headTc} · ${headEn}` : (state.lang === "en" ? headEn : headTc))
        : (state.lang === "en"
            ? `s. ${n} ${headEn}`
            : isBilingual && headEn
              ? `第 ${n} 條 ${headTc} · ${headEn}`
              : `第 ${n} 條 ${headTc}`);
      const isAct = state.activeTocSecId === sid;
      const secBodyHtml = isBilingual
        ? `<span class="toc-stack"><span class="toc-text">${esc(headTc)}</span>${headEn ? `<span class="toc-sub-en">${esc(headEn)}</span>` : ""}</span>`
        : `<span class="toc-text">${esc(state.lang === "en" ? headEn : headTc)}</span>`;
      return `
        <div class="toc-row toc-sec-row${isAct ? " is-active" : ""}" data-toc-sec-row="${esc(sid)}">
          <button class="toc-btn" data-toc-sec="${esc(sid)}" data-toc-part-idx="${partIdx}" title="${esc(fullTip)}">
            <span class="toc-sec-num">${esc(numTxt)}</span>
            ${secBodyHtml}
          </button>
        </div>
      `;
    };

    const html = entry.tocTree.map(({ part, partIdx, nodes }) => {
      const pId = part.id;
      const pOpen = isTocOpen(pId);
      const pNum = state.lang === "en" ? part.num_en : part.num_tc;
      const pHead = state.lang === "en" ? part.heading_en : (part.heading_tc || part.heading_en);
      const pRange = formatSectionRange(part, ch.sections, state.lang === "en" ? "en" : "tc");
      const pTip = isBilingual
        ? `${part.num_tc}${part.heading_tc ? ` · ${part.heading_tc}` : ""} / ${part.num_en}${part.heading_en ? ` · ${part.heading_en}` : ""}${pRange ? ` (${pRange})` : ""}`
        : `${pNum}${pHead ? ` · ${pHead}` : ""}${pRange ? ` (${pRange})` : ""}`;

      const childrenHtml = nodes.map(node => {
        if (node.type === "section") {
          return renderSecRow(node.sid, partIdx);
        }
        // Division node
        const dId = node.id;
        const dUnit = node.unit;
        const dOpen = isTocOpen(dId);
        const dNum = state.lang === "en" ? dUnit.num_en : dUnit.num_tc;
        const dHead = state.lang === "en" ? dUnit.heading_en : (dUnit.heading_tc || dUnit.heading_en);
        const dRange = formatSectionRange(dUnit, ch.sections, state.lang === "en" ? "en" : "tc");
        const dTip = isBilingual
          ? `${dUnit.num_tc}${dUnit.heading_tc ? ` · ${dUnit.heading_tc}` : ""} / ${dUnit.num_en}${dUnit.heading_en ? ` · ${dUnit.heading_en}` : ""}${dRange ? ` (${dRange})` : ""}`
          : `${dNum}${dHead ? ` · ${dHead}` : ""}${dRange ? ` (${dRange})` : ""}`;

        const divChildrenHtml = node.children.map(child => {
          if (child.type === "section") {
            return renderSecRow(child.sid, partIdx);
          }
          // Subdivision node
          const sdId = child.id;
          const sdUnit = child.unit;
          const sdOpen = isTocOpen(sdId);
          const sdNum = state.lang === "en" ? sdUnit.num_en : sdUnit.num_tc;
          const sdHead = state.lang === "en" ? sdUnit.heading_en : (sdUnit.heading_tc || sdUnit.heading_en);
          const sdRange = formatSectionRange(sdUnit, ch.sections, state.lang === "en" ? "en" : "tc");
          const sdTip = isBilingual
            ? `${sdUnit.num_tc}${sdUnit.heading_tc ? ` · ${sdUnit.heading_tc}` : ""} / ${sdUnit.num_en}${sdUnit.heading_en ? ` · ${sdUnit.heading_en}` : ""}${sdRange ? ` (${sdRange})` : ""}`
            : `${sdNum}${sdHead ? ` · ${sdHead}` : ""}${sdRange ? ` (${sdRange})` : ""}`;
          return `
            <div class="toc-group">
              <div class="toc-row toc-subdiv-row" data-toc-unit-row="${esc(sdId)}">
                <button class="toc-chev" data-toc-toggle="${esc(sdId)}" aria-expanded="${sdOpen}" aria-label="展開或摺疊 ${esc(sdNum)}">${TOC_CHEV_SVG}</button>
                <button class="toc-btn" data-toc-unit="${esc(sdId)}" data-toc-part-idx="${partIdx}" title="${esc(sdTip)}">
                  ${renderUnitLabel(sdUnit.num_tc, sdUnit.heading_tc, sdUnit.num_en, sdUnit.heading_en)}
                </button>
              </div>
              <div class="toc-children${sdOpen ? "" : " collapsed"}" data-toc-children="${esc(sdId)}">
                ${child.sections.map(sid => renderSecRow(sid, partIdx)).join("")}
              </div>
            </div>
          `;
        }).join("");

        return `
          <div class="toc-group">
            <div class="toc-row toc-div-row" data-toc-unit-row="${esc(dId)}">
              <button class="toc-chev" data-toc-toggle="${esc(dId)}" aria-expanded="${dOpen}" aria-label="展開或摺疊 ${esc(dNum)}">${TOC_CHEV_SVG}</button>
              <button class="toc-btn" data-toc-unit="${esc(dId)}" data-toc-part-idx="${partIdx}" title="${esc(dTip)}">
                ${renderUnitLabel(dUnit.num_tc, dUnit.heading_tc, dUnit.num_en, dUnit.heading_en)}
              </button>
            </div>
            <div class="toc-children${dOpen ? "" : " collapsed"}" data-toc-children="${esc(dId)}">
              ${divChildrenHtml}
            </div>
          </div>
        `;
      }).join("");

      return `
        <div class="toc-group toc-part-group">
          <div class="toc-row toc-part-row" data-toc-unit-row="${esc(pId)}">
            <button class="toc-chev" data-toc-toggle="${esc(pId)}" aria-expanded="${pOpen}" aria-label="展開或摺疊 ${esc(pNum)}">${TOC_CHEV_SVG}</button>
            <button class="toc-btn" data-toc-part="${partIdx}" data-toc-part-id="${esc(pId)}" title="${esc(pTip)}">
              ${renderUnitLabel(part.num_tc, part.heading_tc, part.num_en, part.heading_en)}
            </button>
          </div>
          <div class="toc-children${pOpen ? "" : " collapsed"}" data-toc-children="${esc(pId)}">
            ${childrenHtml}
          </div>
        </div>
      `;
    }).join("");

    tocBody.innerHTML = html;
  }

  function syncTocDomExpanded() {
    const tocBody = document.getElementById("toc-body");
    if (!tocBody) return;
    tocBody.querySelectorAll("[data-toc-children]").forEach(chEl => {
      const uid = chEl.dataset.tocChildren;
      const open = isTocOpen(uid);
      chEl.classList.toggle("collapsed", !open);
    });
    tocBody.querySelectorAll("[data-toc-toggle]").forEach(chev => {
      const uid = chev.dataset.tocToggle;
      chev.setAttribute("aria-expanded", String(isTocOpen(uid)));
    });
  }

  let spyRaf = 0;
  function updateScrollSpy(autoReveal = true) {
    if (state.view !== "reader" || !state.currentCap) return;
    const blocks = document.querySelectorAll("#reader-main .section-block[data-sec-id]");
    if (!blocks.length) return;

    const triggerY = 148;
    let activeEl = blocks[0];
    for (const el of blocks) {
      const rect = el.getBoundingClientRect();
      if (rect.top <= triggerY) {
        activeEl = el;
      } else {
        break;
      }
    }

    const secId = activeEl.dataset.secId || "";
    const partId = activeEl.dataset.partId || "";
    const divId = activeEl.dataset.divId || "";
    const subdivId = activeEl.dataset.subdivId || "";
    state.activeTocSecId = secId;

    const tocBody = document.getElementById("toc-body");
    if (!tocBody) return;

    // Smart auto-fold: branches opened solely by scrolling fold back once scrolled past,
    // while branches manually opened by the user stay open until manually folded!
    const activeAncestors = new Set([partId, divId, subdivId].filter(Boolean));
    for (const uid of Array.from(state.tocManualCollapsed)) {
      if (!activeAncestors.has(uid)) {
        state.tocManualCollapsed.delete(uid);
      }
    }
    if (autoReveal) {
      const nextAuto = new Set();
      for (const uid of activeAncestors) {
        if (!state.tocManualExpanded.has(uid) && !state.tocManualCollapsed.has(uid)) {
          nextAuto.add(uid);
        }
      }
      let autoChanged = nextAuto.size !== state.tocAutoExpanded.size;
      if (!autoChanged) {
        for (const uid of nextAuto) {
          if (!state.tocAutoExpanded.has(uid)) { autoChanged = true; break; }
        }
      }
      if (autoChanged) {
        state.tocAutoExpanded = nextAuto;
        syncTocDomExpanded();
      }
    }

    // Clear previous active highlights and apply fresh highlights to Section + ancestor Subdivision/Division/Part
    tocBody.querySelectorAll(".is-active, .is-active-ancestor").forEach(el => {
      el.classList.remove("is-active", "is-active-ancestor");
    });

    for (const uid of [partId, divId, subdivId]) {
      if (!uid) continue;
      const row = tocBody.querySelector(`[data-toc-unit-row="${CSS.escape(uid)}"]`);
      if (row) row.classList.add("is-active-ancestor");
    }

    const secRow = secId ? tocBody.querySelector(`[data-toc-sec-row="${CSS.escape(secId)}"]`) : null;
    if (secRow) {
      secRow.classList.add("is-active");
      if (autoReveal) {
        const bodyRect = tocBody.getBoundingClientRect();
        const rowRect = secRow.getBoundingClientRect();
        if (rowRect.top < bodyRect.top + 16 || rowRect.bottom > bodyRect.bottom - 16) {
          secRow.scrollIntoView({ block: "nearest" });
        }
      }
    }
  }

  window.addEventListener("scroll", () => {
    if (state.view !== "reader") return;
    if (spyRaf) return;
    spyRaf = requestAnimationFrame(() => {
      spyRaf = 0;
      updateScrollSpy(true);
    });
  }, { passive: true });

  function renderReader() {
    const cap = state.currentCap;
    const main = document.getElementById("reader-main");

    if (FULL_CHAPTERS[cap]) {
      return renderFullOfficialChapter(main, cap);
    }

    const rec = byCap.get(cap);
    const titleTc = rec ? rec.tc : `第 ${cap} 章`;
    const titleEn = rec ? rec.en : `Cap. ${cap}`;
    const kindLabel = rec && rec.kind === "S"
      ? `附屬法例（主體：Cap. ${rec.parent}）`
      : "主體條例 Ordinance";
    const officialUrl = `https://www.elegislation.gov.hk/hk/cap${encodeURIComponent(cap)}!zh-Hant-HK`;

    main.innerHTML = `
      <div class="ord-header">
        <span class="cap-pill">Cap. ${esc(cap)} · ${esc(kindLabel)}</span>
        <h1>${esc(titleTc)}</h1>
        <div class="en-title">${esc(titleEn)}</div>
      </div>
      <div class="notice-card">
        <h3>暫時未能載入第 ${esc(cap)} 章全文</h3>
        <p>請稍後重試，或前往 <a href="${officialUrl}" target="_blank" rel="noopener">電子版香港法例官方原文 ↗</a> 查閱。</p>
      </div>
    `;
  }

  // ==================== FULL-ORDINANCE KEYWORD SEARCH (RIGHT SIDEBAR TOP) ====================
  function renderSearchPanel() {
    const panel = document.getElementById("sidebar-search-panel");
    const titleEl = document.getElementById("search-panel-title");
    const toggleBtn = document.getElementById("toggle-search-panel");
    const inp = document.getElementById("ord-search-input");
    const countEl = document.getElementById("ord-search-count");
    const prevBtn = document.getElementById("ord-search-prev");
    const nextBtn = document.getElementById("ord-search-next");
    const resultsEl = document.getElementById("ord-search-results");
    if (!panel || !resultsEl) return;

    panel.classList.toggle("collapsed", !state.searchPanelOpen);
    if (!state.searchPanelOpen) {
      panel.style.height = "";
      panel.classList.remove("resized");
    }
    if (toggleBtn) toggleBtn.setAttribute("aria-expanded", String(state.searchPanelOpen));
    if (titleEl) titleEl.textContent = state.lang === "en" ? "Search Ordinance" : "條例全文搜尋";
    if (inp) {
      inp.placeholder = state.lang === "en"
        ? "Search entire ordinance (press Enter)..."
        : "輸入關鍵字並按 Enter 搜尋整條條例...";
      if (inp.value !== state.ordSearchQuery && document.activeElement !== inp) {
        inp.value = state.ordSearchQuery;
      }
    }

    const q = state.ordSearchQuery;
    const res = state.ordSearchResults;
    const hasResults = res.length > 0;
    if (prevBtn) prevBtn.disabled = !hasResults;
    if (nextBtn) nextBtn.disabled = !hasResults;

    if (!q) {
      if (countEl) countEl.classList.add("hidden");
      resultsEl.classList.add("hidden");
      resultsEl.innerHTML = "";
      return;
    }

    const totalHits = res.reduce((acc, r) => acc + r.hitCount, 0);
    if (countEl) {
      countEl.classList.remove("hidden");
      if (hasResults) {
        countEl.textContent = state.lang === "en"
          ? `${state.ordSearchActiveIdx + 1}/${res.length} (${totalHits} hits)`
          : `${state.ordSearchActiveIdx + 1}/${res.length} 條 · 共 ${totalHits} 處`;
      } else {
        countEl.textContent = state.lang === "en" ? "0 matches" : "0 個結果";
      }
    }

    resultsEl.classList.remove("hidden");
    if (!hasResults) {
      resultsEl.innerHTML = `<div class="search-empty-msg">${state.lang === "en"
        ? `No matches for "${esc(q)}" in Cap. ${esc(state.currentCap)}.`
        : `於第 ${esc(state.currentCap)} 章找不到「${esc(q)}」。`}</div>`;
      return;
    }

    resultsEl.innerHTML = res.map((r, i) => `
      <button class="search-result-item${i === state.ordSearchActiveIdx ? " active" : ""}" data-search-idx="${i}">
        <div class="search-result-head">
          <span class="search-result-sec">${esc(r.secLabel)}</span>
          <span class="search-result-title">${esc(r.title)}</span>
          <span class="search-result-hits">${r.hitCount}×</span>
        </div>
        <div class="search-result-snippet">${r.snippetHtml}</div>
      </button>
    `).join("");

    const activeRow = resultsEl.querySelector(".search-result-item.active");
    if (activeRow) activeRow.scrollIntoView({ block: "nearest" });
  }

  function buildSearchSnippet(plainText, q) {
    const low = plainText.toLowerCase();
    const idx = low.indexOf(q.toLowerCase());
    if (idx === -1) return esc(plainText.slice(0, 96));
    const start = Math.max(0, idx - 32);
    const end = Math.min(plainText.length, idx + q.length + 58);
    const prefix = start > 0 ? "…" : "";
    const suffix = end < plainText.length ? "…" : "";
    const slice = plainText.slice(start, end).replace(/\s+/g, " ");
    const rx = new RegExp(`(${escapeRegex(esc(q))})`, "gi");
    return prefix + esc(slice).replace(rx, `<mark class="search-hit">$1</mark>`) + suffix;
  }

  function runOrdinanceSearch(rawQuery) {
    const q = String(rawQuery || "").trim();
    state.ordSearchQuery = q;
    state.ordSearchResults = [];
    state.ordSearchActiveIdx = -1;

    if (!q || !state.currentCap || !chapterCache.has(state.currentCap)) {
      renderSearchPanel();
      renderReader();
      return;
    }

    const entry = chapterCache.get(state.currentCap);
    const ch = entry.data;
    const rx = new RegExp(escapeRegex(q), "gi");
    const results = [];

    (ch.parts || []).forEach((part, partIdx) => {
      const schUnit = String(part.id || "").toLowerCase().startsWith("sch") ? part : null;
      for (const sid of (part.sections || [])) {
        const sec = ch.sections[sid];
        if (!sec) continue;
        if (sec.status === "repealed" || sec.status === "omitted") continue;
        const stripStatusLines = (txt) => String(txt || "").split("\n").filter(l => !/^\s*(?:\([0-9A-Za-z]+\)\s*)?\((?:Repealed|Omitted|Expired|Spent|由.+廢除|已廢除|已略去|已失時效)/i.test(l)).join("\n");
        const plainTc = stripRefTags(stripStatusLines(sec.tc || ""));
        const plainEn = stripRefTags(stripStatusLines(sec.en || ""));
        const headTc = sec.heading_tc || "";
        const headEn = sec.heading_en || "";
        const numClean = (sec.num || "").replace(/\.$/, "");

        const tcMatches = (headTc + "\n" + plainTc).match(rx);
        const enMatches = (headEn + "\n" + plainEn).match(rx);
        const numMatch = numClean && numClean.toLowerCase() === q.toLowerCase();
        const hitCount = (tcMatches ? tcMatches.length : 0) + (enMatches ? enMatches.length : 0) + (numMatch ? 1 : 0);
        if (!hitCount) continue;

        let secLabel = "";
        if (sid.endsWith(":body") && schUnit) {
          secLabel = state.lang === "en" ? schUnit.num_en : schUnit.num_tc;
        } else {
          const schPref = schUnit ? (state.lang === "en" ? `${schUnit.num_en} ` : `${schUnit.num_tc} `) : "";
          secLabel = numClean === "全文" ? "全文" : (state.lang === "en" ? `${schPref}s. ${numClean}` : `${schPref}第${numClean}條`);
        }

        const title = state.lang === "en" ? (headEn || headTc) : (headTc || headEn);
        // Prefer snippet in the language where the match actually occurred
        let snippetSource = "";
        if (state.lang === "en") {
          snippetSource = (enMatches ? (plainEn || headEn) : (plainTc || headTc));
        } else {
          snippetSource = (tcMatches ? (plainTc || headTc) : (plainEn || headEn));
        }
        results.push({
          partIdx,
          secId: sid,
          secLabel,
          title,
          snippetHtml: buildSearchSnippet(snippetSource, q),
          hitCount,
        });
      }
    });

    state.ordSearchResults = results;
    state.searchPanelOpen = true;
    if (results.length > 0) {
      state.currentPartIdx = results[0].partIdx;
      renderReader();
      navigateSearchResult(0);
    } else {
      renderSearchPanel();
      renderReader();
    }
  }

  function navigateSearchResult(idx) {
    const res = state.ordSearchResults;
    if (!res.length) return;
    const len = res.length;
    const nextIdx = ((idx % len) + len) % len;
    state.ordSearchActiveIdx = nextIdx;
    const item = res[nextIdx];

    state.currentPartIdx = item.partIdx;
    ensurePartRendered(item.partIdx);
    renderSearchPanel();

    const secEl = document.getElementById(`sec-${item.secId}`);
    if (secEl) {
      document.querySelectorAll("#reader-main mark.search-hit.active").forEach(m => m.classList.remove("active"));
      const firstHit = secEl.querySelector("mark.search-hit");
      if (firstHit) {
        firstHit.classList.add("active");
        firstHit.scrollIntoView({ behavior: "instant", block: "center" });
      } else {
        secEl.scrollIntoView({ behavior: "instant", block: "start" });
      }
      requestAnimationFrame(() => updateScrollSpy(false));
    }
  }

  function renderSidebar() {
    const body = document.getElementById("sidebar-body");
    const defsPanel = document.getElementById("sidebar-defs-panel");
    const defsToggle = document.getElementById("toggle-defs-panel");
    const headTitle = document.getElementById("sidebar-defs-title") || document.querySelector(".sidebar-head h2");
    if (defsPanel) defsPanel.classList.toggle("collapsed", !state.defsPanelOpen);
    if (defsToggle) defsToggle.setAttribute("aria-expanded", String(state.defsPanelOpen));
    renderSearchPanel();
    if (headTitle) {
      let scopeLabel = "";
      if (state.sidebarSectionKey && state.sidebarStack.length) {
        const [sCap, sId] = state.sidebarSectionKey.split(":");
        const entry = chapterCache.get(sCap);
        const secObj = entry && entry.data.sections[sId];
        if (secObj) {
          const n = secObj.num.replace(/\.$/, "");
          scopeLabel = n === "全文" ? "" : (state.lang === "en" ? ` · s. ${n}` : ` · 第 ${n} 條`);
        } else if (sId) {
          scopeLabel = ` · ${sId}`;
        }
      }
      headTitle.textContent = (state.lang === "en" ? "Definitions & Cross-Refs" : "釋義及交叉引用側邊欄") + scopeLabel;
    }

    if (!state.sidebarStack.length) {
      const tcEmpty = `
        <div><strong>點選條文內的灰色虛線詞語或藍色交叉引用</strong></div>
        <p style="margin-top:6px;">此欄將即時顯示有關詞語的法定釋義或所提述的條文；如釋義內包含其他界定詞語，可繼續點選以逐層展開查閱。</p>
      `;
      const enEmpty = `
        <div><strong>Select any dashed defined term or blue cross-reference</strong></div>
        <p style="margin-top:6px;">The statutory definition or referenced provision will appear here. Defined terms within a definition may be selected to expand nested definitions.</p>
      `;
      body.innerHTML = `<div class="empty-sidebar">${
        state.lang === "en"
          ? enEmpty
          : state.lang === "tc"
            ? tcEmpty
            : `${tcEmpty}<div style="margin-top:14px;padding-top:12px;border-top:1px dashed var(--line);">${enEmpty}</div>`
      }</div>`;
      return;
    }

    const wrapScroll = (innerHtml, item) => {
      const styleAttr = item.height ? ` style="height:${item.height}px"` : "";
      const cls = item.height ? "def-card-scroll resized" : "def-card-scroll";
      return `<div class="${cls}"${styleAttr}>${innerHtml}</div>`;
    };

    const resizeHandle = (idx) =>
      `<div class="card-resize-handle" data-resize-idx="${idx}" title="上下拖拉以延長或縮短此格高度" aria-label="調整高度"></div>`;

    const cards = state.sidebarStack.map((item, idx) => {
      if (item.type === "term") {
        const def = getDefinitionById(item.id, item.cap || state.currentCap);
        if (!def) return "";
        const isCross = def.cap !== state.currentCap;
        const depthCls = item.depth > 0 ? `nested depth-${Math.min(item.depth, 3)}` : "";
        const fmtCap = chapterCache.has(def.cap) ? def.cap : state.currentCap;
        const fmtSecId = def.sec_id || null;
        const tcHtml = def.def_tc ? formatChapterText(def.def_tc, "tc", fmtCap, def.id, fmtSecId) : "";
        const enHtml = def.def_en ? formatChapterText(def.def_en, "en", fmtCap, def.id, fmtSecId) : "";

        // Build explicit legal scope label (e.g. "Part XI" / "第XI部適用" vs "跨條例")
        let scopeTag = "";
        if (isCross) {
          scopeTag = state.lang === "en" ? " · Cross-cap" : " · 跨條例";
        } else if (def.scope && def.scope !== "ordinance") {
          const entry = chapterCache.get(def.cap);
          const u = entry && def.scope_id && entry.data.units && entry.data.units[def.scope_id];
          if (u) {
            scopeTag = state.lang === "en" ? ` · ${u.num_en}` : ` · ${u.num_tc}適用`;
          } else {
            const labelsTc = { section: "本條適用", subdivision: "本次分部適用", division: "本分部適用", part: "本部適用", schedule: "本附表適用" };
            const labelsEn = { section: "This section", subdivision: "This Subdivision", division: "This Division", part: "This Part", schedule: "This Schedule" };
            scopeTag = ` · ${state.lang === "en" ? (labelsEn[def.scope] || def.scope) : (labelsTc[def.scope] || def.scope)}`;
          }
        }

        // Count alternative definitions of this same term in other scopes of the chapter
        const curEntry = chapterCache.get(fmtCap);
        const allForTerm = curEntry && def.en ? (curEntry.enLookup.get(def.en.toLowerCase()) || []) : [];
        const otherCount = allForTerm.filter(d => d.id !== def.id && d.cap === def.cap).length;
        const otherHint = otherCount > 0
          ? `<div style="font-size:11px;color:var(--muted);margin-top:6px;">${state.lang === "en"
              ? `Note: ${otherCount} other scoped definition(s) of "${esc(def.en)}" exist in Cap. ${esc(def.cap)}.`
              : `註：本條例其他部／條文另有 ${otherCount} 個「${esc(def.tc || def.en)}」的定義。`}</div>`
          : "";

        let titleHtml = "";
        let bodyInner = "";
        if (state.lang === "tc") {
          titleHtml = esc(def.tc || def.en);
          bodyInner = `<div class="def-card-text">${tcHtml || enHtml}</div>${otherHint}`;
        } else if (state.lang === "en") {
          titleHtml = esc(def.en || def.tc);
          bodyInner = `<div class="def-card-text">${enHtml || tcHtml}</div>${otherHint}`;
        } else {
          titleHtml = `${esc(def.tc || def.en)} <span style="font-weight:500;color:var(--muted);font-size:12.5px;">${esc(def.en)}</span>`;
          bodyInner = `${tcHtml ? `<div class="def-card-text">${tcHtml}</div>` : ""}${enHtml ? `<div class="def-card-text en-sub">${enHtml}</div>` : ""}${otherHint}`;
        }

        const canJump = FULL_CHAPTERS[def.cap] && def.sec_id;
        // Include explicit Schedule label when a definition comes from a Schedule (e.g. Cap. 571 Sch. 1 s. 1)
        const defEntry = chapterCache.get(def.cap);
        const defSecObj = defEntry && def.sec_id && defEntry.data.sections && defEntry.data.sections[def.sec_id];
        const defSchUnit = defSecObj && defSecObj.part && String(defSecObj.part).toLowerCase().startsWith("sch") && defEntry.data.units && defEntry.data.units[defSecObj.part];
        const defLocLabel = defSchUnit
          ? (state.lang === "en" ? `${defSchUnit.num_en} ${def.sec}` : `${defSchUnit.num_tc} ${def.sec}`)
          : def.sec;
        return `
          <div class="def-card ${depthCls}" data-stack-idx="${idx}">
            <div class="def-card-head">
              <div class="def-term-title">${titleHtml}</div>
              <div style="display:flex;gap:4px;flex-wrap:wrap;justify-content:flex-end;">
                <span class="def-source-badge ${isCross || (def.scope && def.scope !== "ordinance") ? "cross" : ""}">Cap. ${esc(def.cap)} ${esc(defLocLabel)}${esc(scopeTag)}</span>
              </div>
            </div>
            ${wrapScroll(bodyInner, item)}
            <div class="def-card-actions">
              <span>${state.lang === "en"
                ? (item.depth === 0 ? "Root definition" : `Nested depth ${item.depth}`)
                : (item.depth === 0 ? "根層釋義" : `第 ${item.depth} 層嵌套釋義`)}</span>
              <div>
                ${canJump ? `<button class="mini-btn" data-open-cap="${esc(def.cap)}" data-open-sec="${esc(def.sec_id)}" data-focus-tc="${esc(def.tc || "")}" data-focus-en="${esc(def.en || "")}">${state.lang === "en" ? `Go to Cap. ${esc(def.cap)} ${esc(defLocLabel)}` : `跳至 Cap. ${esc(def.cap)} ${esc(defLocLabel)}`} →</button>` : ""}
                <button class="mini-btn" data-remove-idx="${idx}">✕ ${state.lang === "en" ? "Close" : "關閉"}</button>
              </div>
            </div>
            ${resizeHandle(idx)}
          </div>
        `;
      } else {
        // Cross-reference preview card for ANY loaded full chapter (Sections, Parts, Divisions, Subdivisions, Schedules!)
        const key = item.key || "";
        const colonIdx = key.indexOf(":");
        const prefix = colonIdx > 0 ? key.slice(0, colonIdx) : "";
        const targetId = colonIdx > 0 ? key.slice(colonIdx + 1) : "";

        if (prefix && prefix !== "cap" && prefix !== "href" && chapterCache.has(prefix)) {
          const tData = chapterCache.get(prefix).data;
          // 1. Structural unit (Part / Division / Subdivision / Schedule)
          const unit = tData.units && tData.units[targetId];
          if (unit) {
            const kindMapTc = { part: "部", division: "分部", subdivision: "次分部", schedule: "附表" };
            const kindMapEn = { part: "Part", division: "Division", subdivision: "Subdivision", schedule: "Schedule" };
            const badgeText = state.lang === "en"
              ? (kindMapEn[unit.kind] || unit.kind)
              : state.lang === "tc"
                ? (kindMapTc[unit.kind] || unit.kind)
                : `${kindMapTc[unit.kind] || ""} ${kindMapEn[unit.kind] || unit.kind}`.trim();
            const firstSecId = unit.sections[0] || "";
            const secButtons = unit.sections.map(sid => {
              const s = tData.sections[sid];
              if (!s) return "";
              const numClean = s.num.replace(/\.$/, "");
              const labelHtml = state.lang === "en"
                ? `<strong>s. ${esc(numClean)}</strong> ${esc(s.heading_en)}`
                : `<strong>第 ${esc(numClean)} 條</strong> ${esc(s.heading_tc)}`;
              return `<li><button class="unit-sec-btn" data-ref-key="${esc(prefix)}:${esc(sid)}">
                <span>${labelHtml}</span>
                <span style="color:var(--muted);font-size:11px;">${state.lang === "en" ? "Preview" : "預覽"}</span>
              </button></li>`;
            }).join("");

            const unitTitle = state.lang === "en"
              ? `Cap. ${esc(prefix)} ${esc(unit.num_en)}${unit.heading_en ? ` · ${esc(unit.heading_en)}` : ""}`
              : `Cap. ${esc(prefix)} ${esc(unit.num_tc)}${unit.heading_tc ? ` · ${esc(unit.heading_tc)}` : ""}`;
            const unitSub = state.lang === "both"
              ? `<div style="font-size:12px;color:var(--muted);margin-bottom:6px;">${esc(unit.num_en)}${unit.heading_en ? ` — ${esc(unit.heading_en)}` : ""}（共 ${unit.sections.length} 條）</div>`
              : `<div style="font-size:12px;color:var(--muted);margin-bottom:6px;">${state.lang === "en" ? `${unit.sections.length} sections` : `共 ${unit.sections.length} 條`}</div>`;

            return `
              <div class="def-card nested" data-stack-idx="${idx}">
                <div class="def-card-head">
                  <div class="def-term-title">${unitTitle}</div>
                  <span class="def-source-badge cross">${badgeText}</span>
                </div>
                ${wrapScroll(`${unitSub}<ul class="unit-sec-list">${secButtons}</ul>`, item)}
                <div class="def-card-actions">
                  ${firstSecId ? `<button class="mini-btn" data-open-cap="${esc(prefix)}" data-open-sec="${esc(firstSecId)}">${state.lang === "en" ? "Jump to first section" : "跳至主畫面此範圍首條"} →</button>` : `<span></span>`}
                  <button class="mini-btn" data-remove-idx="${idx}">✕ ${state.lang === "en" ? "Close" : "關閉"}</button>
                </div>
                ${resizeHandle(idx)}
              </div>
            `;
          }
          // 2. Specific section inside target chapter
          const sec = tData.sections && tData.sections[targetId];
          if (sec) {
            const numClean = sec.num.replace(/\.$/, "");
            const schUnit = sec.part && String(sec.part).toLowerCase().startsWith("sch") && tData.units && tData.units[sec.part];
            const schPrefixEn = schUnit ? `${schUnit.num_en} ` : "";
            const schPrefixTc = schUnit ? `${schUnit.num_tc} ` : "";
            const isWholeSch = targetId.endsWith(":body");
            const secTitle = state.lang === "en"
              ? (isWholeSch ? `Cap. ${esc(prefix)} ${esc(schUnit ? schUnit.num_en : numClean)} · ${esc(sec.heading_en)}` : `Cap. ${esc(prefix)} ${esc(schPrefixEn)}s. ${esc(numClean)} · ${esc(sec.heading_en)}`)
              : (isWholeSch ? `Cap. ${esc(prefix)} ${esc(schUnit ? schUnit.num_tc : numClean)} · ${esc(sec.heading_tc)}` : `Cap. ${esc(prefix)} ${esc(schPrefixTc)}第 ${esc(numClean)} 條 · ${esc(sec.heading_tc)}`);
            let secBody = "";
            if (state.lang === "tc") {
              secBody = `<div class="def-card-text">${renderClauseLines(sec.tc, "tc", prefix, "", l => formatChapterText(l, "tc", prefix, null, sec.id))}</div>`;
            } else if (state.lang === "en") {
              secBody = `<div class="def-card-text">${renderClauseLines(sec.en, "en", prefix, "", l => formatChapterText(l, "en", prefix, null, sec.id))}</div>`;
            } else {
              secBody = `<div class="def-card-text">${renderClauseLines(sec.tc, "tc", prefix, "", l => formatChapterText(l, "tc", prefix, null, sec.id))}</div><div class="def-card-text en-sub">${renderClauseLines(sec.en, "en", prefix, "", l => formatChapterText(l, "en", prefix, null, sec.id))}</div>`;
            }
            return `
              <div class="def-card nested" data-stack-idx="${idx}">
                <div class="def-card-head">
                  <div class="def-term-title">${secTitle}</div>
                  <span class="def-source-badge cross">${prefix !== state.currentCap ? (state.lang === "en" ? "Cross-cap section" : "跨條例條文預覽") : (state.lang === "en" ? "Section preview" : "條文原文預覽")}</span>
                </div>
                ${wrapScroll(secBody, item)}
                <div class="def-card-actions">
                  <button class="mini-btn" data-open-cap="${esc(prefix)}" data-open-sec="${esc(sec.id)}">${state.lang === "en" ? `Jump to Cap. ${esc(prefix)} s. ${esc(numClean)}` : `跳至 Cap. ${esc(prefix)} 第 ${esc(numClean)} 條`} →</button>
                  <button class="mini-btn" data-remove-idx="${idx}">✕ ${state.lang === "en" ? "Close" : "關閉"}</button>
                </div>
                ${resizeHandle(idx)}
              </div>
            `;
          }
        }

        if (prefix === "cap") {
          const targetCap = targetId;
          const rec = byCap.get(targetCap);
          const capTitle = rec
            ? (state.lang === "en" ? `Cap. ${esc(targetCap)} ${esc(rec.en)}` : `Cap. ${esc(targetCap)} ${esc(rec.tc)}`)
            : `Cap. ${esc(targetCap)}`;
          const isLoaded = !!FULL_CHAPTERS[targetCap];
          return `
            <div class="def-card nested" data-stack-idx="${idx}">
              <div class="def-card-head">
                <div class="def-term-title">${capTitle}</div>
                <span class="def-source-badge cross">${state.lang === "en" ? "Cross-ordinance" : "跨條例引用"}</span>
              </div>
              ${wrapScroll(`<div class="def-card-text">${rec ? (state.lang === "en" ? esc(rec.en) : `${esc(rec.tc)}（${rec.en}）`) : "External ordinance"}${isLoaded ? (state.lang === "en" ? "\nFull official text available locally." : "\n已內置完整官方原文，可直接打開閱讀。") : ""}</div>`, item)}
              <div class="def-card-actions">
                <button class="mini-btn" data-open-cap="${esc(targetCap)}">${state.lang === "en" ? `Open Cap. ${esc(targetCap)}` : `打開 Cap. ${esc(targetCap)}`} →</button>
                <button class="mini-btn" data-remove-idx="${idx}">✕ ${state.lang === "en" ? "Close" : "關閉"}</button>
              </div>
              ${resizeHandle(idx)}
            </div>
          `;
        }

        return `
          <div class="def-card nested" data-stack-idx="${idx}">
            <div class="def-card-head">
              <div class="def-term-title">${esc(item.label || key)}</div>
              <span class="def-source-badge cross">${state.lang === "en" ? "External ref" : "外部參考"}</span>
            </div>
            <div class="def-card-actions">
              <span>${esc(key)}</span>
              <button class="mini-btn" data-remove-idx="${idx}">✕ ${state.lang === "en" ? "Close" : "關閉"}</button>
            </div>
          </div>
        `;
      }
    }).join("");

    body.innerHTML = cards;
  }

  function showIndex() {
    if (partObserver) {
      partObserver.disconnect();
      partObserver = null;
    }
    state.view = "index";
    document.getElementById("view-index").classList.remove("hidden");
    document.getElementById("view-reader").classList.add("hidden");
    document.getElementById("back-to-index").classList.add("hidden");
    const tocToggle = document.getElementById("toggle-toc-btn");
    if (tocToggle) tocToggle.classList.add("hidden");
    renderIndex();
    window.scrollTo({ top: 0 });
  }

  async function openChapter(cap, secId = null, focusInfo = null) {
    const nextSecKey = secId ? `${cap}:${secId}` : null;
    if (nextSecKey !== state.sidebarSectionKey) {
      state.sidebarStack = [];
      state.sidebarSectionKey = nextSecKey;
    }
    const isNewCap = state.currentCap !== cap;
    state.view = "reader";
    state.currentCap = cap;
    state.focusTarget = secId
      ? { secId, tc: (focusInfo && focusInfo.tc) || "", en: (focusInfo && focusInfo.en) || "" }
      : null;
    if (isNewCap) {
      state.tocManualExpanded = new Set();
      state.tocAutoExpanded = new Set();
      state.tocManualCollapsed = new Set();
      state.activeTocSecId = null;
      state.ordSearchQuery = "";
      state.ordSearchResults = [];
      state.ordSearchActiveIdx = -1;
    }

    document.getElementById("view-index").classList.add("hidden");
    const readerLayout = document.getElementById("view-reader");
    readerLayout.classList.remove("hidden");
    readerLayout.classList.toggle("toc-hidden", state.tocHidden);
    document.getElementById("back-to-index").classList.remove("hidden");
    const tocToggle = document.getElementById("toggle-toc-btn");
    if (tocToggle) tocToggle.classList.remove("hidden");
    document.getElementById("lang-switch").classList.remove("hidden");

    if (FULL_CHAPTERS[cap]) {
      renderReader(); // show loading state immediately if uncached
      const entry = await ensureChapter(cap);
      if (entry && secId && entry.data.sections[secId]) {
        const pid = entry.data.sections[secId].part;
        const pIdx = entry.data.parts.findIndex(p => p.id === pid);
        state.currentPartIdx = pIdx >= 0 ? pIdx : 0;
        state.tocAutoExpanded = new Set([pid, entry.secToDiv.get(secId), entry.secToSubdiv.get(secId)].filter(Boolean));
      } else {
        state.currentPartIdx = 0;
        if (entry && entry.data.parts && entry.data.parts[0]) {
          state.tocAutoExpanded = new Set([entry.data.parts[0].id]);
        }
      }
    }

    renderReader();
    renderSidebar();
    if (secId) {
      const secEl = document.getElementById(`sec-${secId}`);
      const exactLine = secEl && secEl.querySelector(".clause-line.clause-focus");
      if (exactLine) {
        exactLine.scrollIntoView({ behavior: "instant", block: "center" });
      } else if (secEl) {
        secEl.scrollIntoView({ behavior: "instant", block: "start" });
      }
    } else {
      window.scrollTo({ top: 0 });
    }
  }

  function pulseSidebarCard(idx) {
    const card = document.querySelector(`[data-stack-idx="${idx}"]`);
    if (!card) return;
    card.scrollIntoView({ behavior: "smooth", block: "nearest" });
    card.classList.remove("pulse");
    void card.offsetWidth;
    card.classList.add("pulse");
    setTimeout(() => card.classList.remove("pulse"), 900);
  }

  function syncSidebarSectionScope(sourceSectionKey) {
    if (sourceSectionKey && sourceSectionKey !== state.sidebarSectionKey) {
      state.sidebarStack = [];
      state.sidebarSectionKey = sourceSectionKey;
    }
  }

  async function openTerm(termId, fromSidebarIdx = null, sourceSectionKey = null, termCap = state.currentCap) {
    const def = getDefinitionById(termId, termCap);
    if (!def) return;
    state.defsPanelOpen = true;
    // Lazily load the defining Ordinance (e.g. Cap. 1 or Principal Ordinance) so nested terms resolve in its true context!
    if (def.cap && def.cap !== state.currentCap && FULL_CHAPTERS[def.cap] && !chapterCache.has(def.cap)) {
      await ensureChapter(def.cap);
    }
    if (fromSidebarIdx === null) {
      syncSidebarSectionScope(sourceSectionKey);
    }
    const existingIdx = state.sidebarStack.findIndex(x => x.type === "term" && x.id === termId);
    if (existingIdx !== -1) {
      return pulseSidebarCard(existingIdx);
    }
    if (fromSidebarIdx === null) {
      state.sidebarStack.push({ type: "term", id: termId, cap: termCap, depth: 0 });
    } else {
      const parent = state.sidebarStack[fromSidebarIdx];
      state.sidebarStack.splice(fromSidebarIdx + 1, 0, {
        type: "term",
        id: termId,
        cap: termCap,
        depth: (parent ? parent.depth : 0) + 1,
      });
    }
    syncActiveTermsDom();
    renderSidebar();
  }

  async function openRef(refKey, label = "", sourceSectionKey = null) {
    state.defsPanelOpen = true;
    if (sourceSectionKey) {
      syncSidebarSectionScope(sourceSectionKey);
    }
    const existingIdx = state.sidebarStack.findIndex(x => x.type === "ref" && x.key === refKey);
    if (existingIdx !== -1) {
      return pulseSidebarCard(existingIdx);
    }
    // If referencing a section/unit in another full chapter, lazy-load it on the fly!
    const colonIdx = refKey.indexOf(":");
    const targetCap = colonIdx > 0 ? refKey.slice(0, colonIdx) : "";
    if (targetCap && targetCap !== "cap" && targetCap !== "href" && FULL_CHAPTERS[targetCap] && !chapterCache.has(targetCap)) {
      await ensureChapter(targetCap);
    }
    state.sidebarStack.push({ type: "ref", key: refKey, label });
    renderSidebar();
  }

  // Global delegated event handlers
  document.addEventListener("click", (e) => {
    if (e.target.closest("#home-btn") || e.target.closest("#back-to-index")) {
      return showIndex();
    }

    if (e.target.closest("#toggle-toc-btn") || e.target.closest("#toc-panel-close") || e.target.closest("#toc-reopen-tab")) {
      state.tocHidden = !state.tocHidden;
      const layout = document.getElementById("view-reader");
      if (layout) layout.classList.toggle("toc-hidden", state.tocHidden);
      return;
    }

    if (e.target.closest("#toc-collapse-all")) {
      state.tocManualExpanded.clear();
      state.tocAutoExpanded.clear();
      state.tocManualCollapsed.clear();
      return syncTocDomExpanded();
    }

    const tocToggleEl = e.target.closest("[data-toc-toggle]");
    if (tocToggleEl) {
      const uid = tocToggleEl.dataset.tocToggle;
      if (isTocOpen(uid)) {
        state.tocManualExpanded.delete(uid);
        state.tocAutoExpanded.delete(uid);
        state.tocManualCollapsed.add(uid);
      } else {
        state.tocManualCollapsed.delete(uid);
        state.tocManualExpanded.add(uid);
      }
      return syncTocDomExpanded();
    }

    const tocPartEl = e.target.closest("[data-toc-part]");
    if (tocPartEl) {
      const pIdx = Number(tocPartEl.dataset.tocPart);
      const pId = tocPartEl.dataset.tocPartId;
      if (pId) {
        state.tocManualCollapsed.delete(pId);
        state.tocManualExpanded.add(pId);
      }
      state.currentPartIdx = pIdx;
      ensurePartRendered(pIdx);
      syncTocDomExpanded();
      const target = document.getElementById(`part-${pId}`) || document.getElementById(`unit-${pId}`);
      if (target) target.scrollIntoView({ behavior: "instant", block: "start" });
      requestAnimationFrame(() => updateScrollSpy(false));
      return;
    }

    const tocUnitEl = e.target.closest("[data-toc-unit]");
    if (tocUnitEl) {
      const uid = tocUnitEl.dataset.tocUnit;
      const pIdx = Number(tocUnitEl.dataset.tocPartIdx);
      state.tocManualCollapsed.delete(uid);
      state.tocManualExpanded.add(uid);
      state.currentPartIdx = pIdx;
      ensurePartRendered(pIdx);
      syncTocDomExpanded();
      const target = document.getElementById(`unit-${uid}`);
      if (target) target.scrollIntoView({ behavior: "instant", block: "start" });
      requestAnimationFrame(() => updateScrollSpy(false));
      return;
    }

    const tocSecEl = e.target.closest("[data-toc-sec]");
    if (tocSecEl) {
      const sid = tocSecEl.dataset.tocSec;
      const pIdx = Number(tocSecEl.dataset.tocPartIdx);
      state.currentPartIdx = pIdx;
      ensurePartRendered(pIdx);
      const target = document.getElementById(`sec-${sid}`);
      if (target) target.scrollIntoView({ behavior: "instant", block: "start" });
      requestAnimationFrame(() => updateScrollSpy(false));
      return;
    }

    const toggleSubsBtn = e.target.closest("[data-toggle-subs]");
    if (toggleSubsBtn) {
      const pCap = toggleSubsBtn.dataset.toggleSubs;
      if (state.expandedSubs.has(pCap)) state.expandedSubs.delete(pCap);
      else state.expandedSubs.add(pCap);
      return renderIndex();
    }

    if (e.target.id === "load-more-btn") {
      state.pageSize += 80;
      return renderIndex();
    }

    if (e.target.closest("#toggle-search-panel")) {
      state.searchPanelOpen = !state.searchPanelOpen;
      return renderSearchPanel();
    }

    if (e.target.closest("#toggle-defs-panel")) {
      state.defsPanelOpen = !state.defsPanelOpen;
      return renderSidebar();
    }

    if (e.target.closest("#ord-search-prev")) {
      return navigateSearchResult(state.ordSearchActiveIdx - 1);
    }

    if (e.target.closest("#ord-search-next")) {
      return navigateSearchResult(state.ordSearchActiveIdx + 1);
    }

    const searchItemEl = e.target.closest("[data-search-idx]");
    if (searchItemEl) {
      return navigateSearchResult(Number(searchItemEl.dataset.searchIdx));
    }

    const langBtn = e.target.closest(".lang-btn");
    if (langBtn) {
      state.lang = langBtn.dataset.lang;
      document.querySelectorAll(".lang-btn").forEach(b => b.classList.toggle("active", b === langBtn));
      syncFeedbackModalLang();
      if (state.view === "index") {
        return renderIndex();
      }
      renderReader();
      return renderSidebar();
    }

    if (e.target.id === "clear-sidebar") {
      state.sidebarStack = [];
      state.sidebarSectionKey = null;
      syncActiveTermsDom();
      return renderSidebar();
    }

    const removeBtn = e.target.closest("[data-remove-idx]");
    if (removeBtn) {
      state.sidebarStack.splice(Number(removeBtn.dataset.removeIdx), 1);
      syncActiveTermsDom();
      return renderSidebar();
    }

    const getSourceSectionKey = (el) => {
      const secBlock = el.closest("[id^='sec-']");
      if (!secBlock || !state.currentCap) return null;
      return `${state.currentCap}:${secBlock.id.slice(4)}`;
    };

    const termEl = e.target.closest("[data-term-id]");
    if (termEl) {
      const inSidebar = termEl.closest("[data-stack-idx]");
      const srcSecKey = inSidebar ? null : getSourceSectionKey(termEl);
      return openTerm(termEl.dataset.termId, inSidebar ? Number(inSidebar.dataset.stackIdx) : null, srcSecKey, termEl.dataset.termCap || state.currentCap);
    }

    const refEl = e.target.closest("[data-ref-key]");
    if (refEl) {
      const inSidebar = refEl.closest("[data-stack-idx]");
      const srcSecKey = inSidebar ? null : getSourceSectionKey(refEl);
      return openRef(refEl.dataset.refKey, refEl.textContent, srcSecKey);
    }

    const openCapEl = e.target.closest("[data-open-cap]");
    if (openCapEl) {
      const focusInfo = (openCapEl.dataset.focusTc || openCapEl.dataset.focusEn)
        ? { tc: openCapEl.dataset.focusTc || "", en: openCapEl.dataset.focusEn || "" }
        : null;
      return openChapter(openCapEl.dataset.openCap, openCapEl.dataset.openSec || null, focusInfo);
    }

    if (state.focusTarget && e.target.closest("#reader-main")) {
      state.focusTarget = null;
      document.querySelectorAll(".clause-focus").forEach(el => el.classList.remove("clause-focus"));
      document.querySelectorAll(".section-focus").forEach(el => el.classList.remove("section-focus"));
    }
  });

  document.addEventListener("change", (e) => {
    if (e.target.id === "subleg-select" && e.target.value) {
      openChapter(e.target.value);
    }
  });

  document.addEventListener("input", (e) => {
    if (e.target.id === "index-search") {
      state.query = e.target.value;
      state.pageSize = 60;
      renderIndex();
    } else if (e.target.id === "ord-search-input" && e.target.value === "") {
      runOrdinanceSearch("");
    }
  });

  document.addEventListener("keydown", (e) => {
    if (e.target && e.target.id === "ord-search-input") {
      if (e.key === "Enter") {
        e.preventDefault();
        const val = e.target.value.trim();
        if (!val) {
          runOrdinanceSearch("");
        } else if (val === state.ordSearchQuery && state.ordSearchResults.length > 0) {
          navigateSearchResult(e.shiftKey ? state.ordSearchActiveIdx - 1 : state.ordSearchActiveIdx + 1);
        } else {
          runOrdinanceSearch(val);
        }
      } else if (e.key === "Escape") {
        e.target.value = "";
        runOrdinanceSearch("");
      }
      return;
    }
    // Keyboard accessibility for role="button" defined terms and cross-references
    if (e.key === "Enter" || e.key === " ") {
      const interactive = e.target && e.target.closest && e.target.closest("[data-term-id], [data-ref-key]");
      if (interactive) {
        e.preventDefault();
        interactive.click();
      }
    }
  });

  // Horizontal drag-to-resize for the right sidebar width (drag left/right edge)
  document.addEventListener("pointerdown", (e) => {
    const resizer = e.target.closest("#sidebar-resizer");
    if (!resizer) return;
    const layout = document.getElementById("view-reader");
    const pane = document.getElementById("right-pane");
    if (!layout || !pane) return;

    e.preventDefault();
    const startX = e.clientX;
    const startW = pane.getBoundingClientRect().width;
    resizer.classList.add("dragging");
    document.body.style.cursor = "ew-resize";

    const onMove = (ev) => {
      const maxW = Math.round(window.innerWidth * 0.68);
      const nextW = Math.max(260, Math.min(maxW, Math.round(startW + (startX - ev.clientX))));
      layout.style.setProperty("--sidebar-w", `${nextW}px`);
    };

    const onUp = () => {
      resizer.classList.remove("dragging");
      document.body.style.cursor = "";
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
    };

    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
  });

  // Vertical drag-to-resize splitter between Search Panel (top) and Definitions Panel (bottom)
  document.addEventListener("pointerdown", (e) => {
    const splitter = e.target.closest("#sidebar-split-resizer");
    if (!splitter) return;
    const pane = document.getElementById("right-pane");
    const searchPanel = document.getElementById("sidebar-search-panel");
    if (!pane || !searchPanel || searchPanel.classList.contains("collapsed")) return;

    e.preventDefault();
    const startY = e.clientY;
    const startH = searchPanel.getBoundingClientRect().height;
    const paneH = pane.getBoundingClientRect().height;
    splitter.classList.add("dragging");
    document.body.style.cursor = "ns-resize";

    const onMove = (ev) => {
      const maxH = Math.max(160, Math.round(paneH - 120));
      const nextH = Math.max(88, Math.min(maxH, Math.round(startH + (ev.clientY - startY))));
      searchPanel.classList.add("resized");
      searchPanel.style.height = `${nextH}px`;
    };

    const onUp = () => {
      splitter.classList.remove("dragging");
      document.body.style.cursor = "";
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
    };

    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
  });

  // Vertical drag-to-resize on each sidebar card's bottom border handle
  document.addEventListener("pointerdown", (e) => {
    const handle = e.target.closest(".card-resize-handle");
    if (!handle) return;
    const idx = Number(handle.dataset.resizeIdx);
    const card = handle.closest(".def-card");
    const scrollEl = card && card.querySelector(".def-card-scroll");
    if (!scrollEl) return;

    e.preventDefault();
    const startY = e.clientY;
    const startH = scrollEl.getBoundingClientRect().height;
    handle.classList.add("dragging");

    const onMove = (ev) => {
      const nextH = Math.max(56, Math.min(window.innerHeight * 0.8, Math.round(startH + (ev.clientY - startY))));
      scrollEl.classList.add("resized");
      scrollEl.style.height = `${nextH}px`;
      if (state.sidebarStack[idx]) state.sidebarStack[idx].height = nextH;
    };

    const onUp = () => {
      handle.classList.remove("dragging");
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
    };

    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
  });

  // ==================== FEEDBACK & ERROR REPORT MODAL ====================
  let feedbackCategory = "error";

  function getCurrentFeedbackContext() {
    if (state.view !== "reader" || !state.currentCap) return "";
    const entry = chapterCache.get(state.currentCap);
    const secId = state.activeTocSecId;
    if (entry && secId && entry.data.sections[secId]) {
      const s = entry.data.sections[secId];
      const n = (s.num || "").replace(/\.$/, "");
      return `Cap. ${state.currentCap} · ${n === "全文" ? "Full text" : `s. ${n}`}`;
    }
    return `Cap. ${state.currentCap}`;
  }

  function syncFeedbackModalLang() {
    const isEn = state.lang === "en";
    const openBtn = document.getElementById("open-feedback-btn");
    if (openBtn) openBtn.textContent = isEn ? "Feedback" : "意見／報錯";
    const title = document.getElementById("feedback-modal-title");
    if (title) title.textContent = isEn ? "Feedback & Error Report" : "意見反饋與條文報錯";
    const catMap = isEn
      ? { error: "Error Report", suggestion: "Suggestion", general: "Contact" }
      : { error: "條文報錯", suggestion: "功能建議", general: "一般聯絡" };
    document.querySelectorAll("[data-fb-cat]").forEach(b => {
      b.textContent = catMap[b.dataset.fbCat] || b.dataset.fbCat;
      b.classList.toggle("active", b.dataset.fbCat === feedbackCategory);
    });
    const lblName = document.getElementById("fb-label-name");
    const lblContact = document.getElementById("fb-label-contact");
    const lblMsg = document.getElementById("fb-label-msg");
    const hint = document.getElementById("fb-privacy-hint");
    const cancelBtn = document.getElementById("cancel-feedback-btn");
    const submitBtn = document.getElementById("submit-feedback-btn");
    const msgEl = document.getElementById("fb-message");
    if (lblName) lblName.textContent = isEn ? "Name (optional)" : "姓名／稱呼（選填）";
    if (lblContact) lblContact.textContent = isEn ? "Email / Contact (optional)" : "電郵或聯絡方式（選填）";
    if (lblMsg) lblMsg.textContent = isEn ? "Message *" : "留言內容 *";
    if (hint) hint.textContent = isEn ? "Sent directly to the site maintainer" : "提交後將直接發送至網站管理員";
    if (cancelBtn) cancelBtn.textContent = isEn ? "Cancel" : "取消";
    if (submitBtn && !submitBtn.disabled) submitBtn.textContent = isEn ? "Send" : "發送";
    if (msgEl) {
      msgEl.placeholder = isEn
        ? "Describe any legislative text or cross-reference issue, or share your comments..."
        : "請描述你發現的條文／交叉引用問題，或留下你的意見...";
    }
  }

  function openFeedbackModal() {
    const modal = document.getElementById("feedback-modal");
    if (!modal) return;
    syncFeedbackModalLang();
    const ctxPill = document.getElementById("feedback-context-pill");
    const ctx = getCurrentFeedbackContext();
    if (ctxPill) {
      if (ctx) {
        ctxPill.textContent = state.lang === "en" ? `Current location: ${ctx}` : `當前閱讀位置：${ctx}`;
        ctxPill.classList.remove("hidden");
      } else {
        ctxPill.classList.add("hidden");
      }
    }
    const statusEl = document.getElementById("fb-status");
    if (statusEl) {
      statusEl.classList.add("hidden");
      statusEl.classList.remove("ok", "err");
      statusEl.textContent = "";
    }
    modal.classList.remove("hidden");
    const msgEl = document.getElementById("fb-message");
    if (msgEl) msgEl.focus();
  }

  function closeFeedbackModal() {
    const modal = document.getElementById("feedback-modal");
    if (modal) modal.classList.add("hidden");
  }

  const fbForm = document.getElementById("feedback-form");
  if (fbForm) {
    fbForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const isEn = state.lang === "en";
      const name = (document.getElementById("fb-name")?.value || "").trim();
      const contact = (document.getElementById("fb-contact")?.value || "").trim();
      const message = (document.getElementById("fb-message")?.value || "").trim();
      const website = (document.getElementById("fb-website")?.value || "").trim();
      const statusEl = document.getElementById("fb-status");
      const submitBtn = document.getElementById("submit-feedback-btn");

      if (!message || message.length < 2) {
        if (statusEl) {
          statusEl.textContent = isEn ? "Please enter your message before sending." : "請先輸入留言內容再發送。";
          statusEl.className = "fb-status err";
        }
        return;
      }

      if (submitBtn) {
        submitBtn.disabled = true;
        submitBtn.textContent = isEn ? "Sending..." : "發送中...";
      }
      if (statusEl) statusEl.className = "fb-status hidden";

      try {
        const res = await fetch("/api/feedback", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            name,
            contact,
            category: feedbackCategory,
            message,
            context: getCurrentFeedbackContext(),
            website,
          }),
        });
        const data = await res.json().catch(() => ({}));
        if (res.ok && data.ok) {
          if (statusEl) {
            statusEl.textContent = isEn
              ? "Thank you! Your message has been sent."
              : "多謝你！留言已經成功發送。";
            statusEl.className = "fb-status ok";
          }
          fbForm.reset();
          setTimeout(() => closeFeedbackModal(), 1600);
        } else {
          if (statusEl) {
            statusEl.textContent = data.error || (isEn
              ? "Unable to send right now. Please try again later."
              : "暫時未能發送（如正在本機預覽，需於 Cloudflare Pages 線上版使用）。");
            statusEl.className = "fb-status err";
          }
        }
      } catch {
        if (statusEl) {
          statusEl.textContent = isEn
            ? "Network error while sending. Please try again later."
            : "發送失敗，請稍後再試。";
          statusEl.className = "fb-status err";
        }
      } finally {
        if (submitBtn) {
          submitBtn.disabled = false;
          submitBtn.textContent = isEn ? "Send" : "發送";
        }
      }
    });
  }

  document.addEventListener("click", (e) => {
    if (e.target.closest("#open-feedback-btn")) return openFeedbackModal();
    if (e.target.closest("#close-feedback-btn") || e.target.closest("#cancel-feedback-btn")) return closeFeedbackModal();
    if (e.target && e.target.id === "feedback-modal") return closeFeedbackModal();
    const catBtn = e.target.closest("[data-fb-cat]");
    if (catBtn) {
      feedbackCategory = catBtn.dataset.fbCat;
      document.querySelectorAll("[data-fb-cat]").forEach(b => b.classList.toggle("active", b === catBtn));
    }
  });

  document.addEventListener("keydown", (e) => {
    const modal = document.getElementById("feedback-modal");
    if (!modal || modal.classList.contains("hidden")) return;
    if (e.key === "Escape") {
      closeFeedbackModal();
    } else if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && fbForm) {
      e.preventDefault();
      fbForm.requestSubmit();
    }
  });

  // Start cleanly on the full Hong Kong Legislation Index
  syncFeedbackModalLang();
  showIndex();
})();
