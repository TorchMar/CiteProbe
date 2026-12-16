(() => {
  "use strict";

  const stateEl = document.getElementById("citeprobe-state");
  if (!stateEl) return;
  const state = JSON.parse(stateEl.textContent);
  const records = state.records || [];
  const breakdowns = state.breakdowns || [];
  const categories = state.categories || {};
  const works = state.works || [];

  let currentWork = "all";
  let selectedCategory = "";
  let relationScope = "focus";
  let activeRecordId = "";
  let lastTriggerEl = null;

  const $ = (selector) => document.querySelector(selector);
  const $$ = (selector) => Array.from(document.querySelectorAll(selector));

  const esc = (value) =>
    String(value ?? "").replace(/[&<>"']/g, (ch) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[ch]
    );

  const safeUrl = (raw) => {
    const str = String(raw ?? "").trim();
    if (!/^https?:\/\//i.test(str)) return "";
    try {
      const u = new URL(str);
      return (u.protocol === "http:" || u.protocol === "https:") && u.hostname ? u.href : "";
    } catch {
      return "";
    }
  };

  const CAT_COLORS = {
    Method_Adoption: { fill: "#186a47", track: "#e7f5ee" },
    Method_Extension: { fill: "#1b6278", track: "#e7f3f7" },
    Positive_Evaluation: { fill: "#2f7443", track: "#ebf5ed" },
    Resource_Reuse_Only: { fill: "#a45c14", track: "#fef4e8" },
    Background_Mention: { fill: "#5a6b7a", track: "#eff2f5" },
    Negative_Or_Limitation: { fill: "#a6363c", track: "#fdf0f1" },
    Unknown_No_FullText: { fill: "#7a8089", track: "#f2f3f5", dashed: true },
  };

  const POSITIVE_CATS = ["Method_Adoption", "Method_Extension", "Positive_Evaluation"];
  const NON_POSITIVE_CATS = [
    "Resource_Reuse_Only",
    "Background_Mention",
    "Negative_Or_Limitation",
    "Unknown_No_FullText",
  ];

  const workRows = () =>
    currentWork === "all"
      ? breakdowns
      : breakdowns.filter((row) => row.target_work_id === currentWork);

  const workRecords = () =>
    currentWork === "all"
      ? records
      : records.filter((row) => row.target_work_id === currentWork);

  const visibleTraces = () => {
    if (currentWork === "all") return state.traces || [];
    const currentCitingIds = new Set(workRecords().map((r) => r.citing_work_id));
    return (state.traces || []).filter(
      (row) => row.target_work_id === currentWork || (row.citing_work_id && currentCitingIds.has(row.citing_work_id))
    );
  };

  const sum = (rows, key) => rows.reduce((total, row) => total + (row[key] || 0), 0);

  function renderWorkBanner() {
    const banner = $("#active-work-banner");
    if (!banner) return;
    if (currentWork === "all") {
      banner.hidden = true;
      banner.innerHTML = "";
      return;
    }
    const work = works.find((w) => w.work_id === currentWork);
    if (!work || !work.title || work.title === work.work_id) {
      banner.hidden = true;
      return;
    }
    const methodTags = (work.core_method_anchors || [])
      .map((a) => `<span class="anchor-tag">核心方法：${esc(a)}</span>`)
      .join("");
    const resTags = (work.resource_anchors || [])
      .map((a) => `<span class="anchor-tag res">资源检索线索：${esc(a)}</span>`)
      .join("");
    banner.innerHTML =
      `<div><strong lang="en">${esc(work.work_id)} · ${esc(work.title)}</strong>` +
      (work.venue || work.year
        ? ` <span class="tab-year">(${esc([work.venue, work.year].filter(Boolean).join(" · "))})</span>`
        : "") +
      (methodTags || resTags ? `<div class="anchor-tags">${methodTags}${resTags}</div>` : "") +
      `</div>` +
      `<button type="button" class="ghost-btn" id="banner-back-all">返回全部代表作</button>`;
    banner.hidden = false;
    const backBtn = $("#banner-back-all");
    if (backBtn) backBtn.addEventListener("click", () => setWork("all"));
  }

  function updateSummary() {
    const rows = workRows();
    const visible = workRecords();
    const raw = sum(rows, "raw_citation_records");
    const dedup = sum(rows, "deduplicated_total");
    const selected = sum(rows, "selected_for_fulltext");
    const fetched = visible.filter((r) => r.has_fulltext).length;
    const verified = visible.filter((r) => r.verification_status === "Verified_FullText").length;
    const budgetStopped = visible.filter((r) =>
      (r.traces || []).some((trace) => trace.trigger_code === "T6_Stop_Unknown_Or_Budget") && r.has_fulltext
    ).length;
    const noFulltext = visible.filter((r) => !r.has_fulltext).length;
    const positive = visible.filter((r) => r.included_in_positive_impact);
    const independent = positive.filter((r) => r.independence === "独立第三方").length;
    const related = positive.filter((r) => r.independence === "含目标学者或合作团队").length;
    const pending = positive.length - independent - related;
    const resourceCount = visible.filter((r) => r.citation_category === "Resource_Reuse_Only").length;

    $("#kpi-raw").textContent = raw.toLocaleString();
    const dedupSavedPct = raw > 0 ? Math.round(((raw - dedup) / raw) * 100) : 0;
    const rawSub = $("#kpi-raw-sub");
    if (rawSub) {
      rawSub.textContent = currentWork === "all" ? "OpenAlex 与 Semantic Scholar" : `${currentWork} 双库原始检索`;
    }
    $("#kpi-dedup").textContent = dedup.toLocaleString();
    const dedupSub = $("#kpi-dedup-sub");
    if (dedupSub) {
      dedupSub.textContent = raw > 0 ? `合并重复率 ${dedupSavedPct}%` : "无重复记录";
    }
    $("#kpi-selected").textContent = selected.toLocaleString();

    if (selected === 0) {
      $("#kpi-fulltext").textContent = "暂无抽样精查样本";
    } else {
      $("#kpi-fulltext").textContent =
        `全文取得 ${fetched}/${selected} · 核查完成 ${verified} · 预算止损 ${budgetStopped} · 无全文 ${noFulltext}`;
    }

    $("#kpi-positive").textContent = String(positive.length);
    const chips = [
      `<span class="split-chip">独立第三方 ${independent}</span>`,
      `<span class="split-chip coauth">合著延续 ${related}</span>`,
    ];
    if (pending > 0) {
      chips.push(`<span class="split-chip">待核验 ${pending}</span>`);
    }
    $("#kpi-independent").innerHTML = chips.join("");

    $("#kpi-resource").textContent = String(resourceCount);
    $("#kpi-traces").textContent = String(visibleTraces().length);
    const auditPassed = !state.audit || state.audit.passed;
    $("#kpi-audit").textContent = auditPassed ? "T1-T6 闭环 · 审计通过" : "审计待复核";

    const indepBanner = $("#independence-banner");
    if (indepBanner) {
      const scopePrefix = currentWork === "all" ? "全量独立性口径说明" : `${currentWork} 独立性口径说明`;
      indepBanner.textContent =
        `${scopePrefix}：计入正向实质影响的 ${positive.length} 篇施引中，` +
        `独立第三方团队 ${independent} 篇，含目标学者或核心合作者合著的延续性工作 ${related} 篇` +
        (pending > 0 ? `，作者信息待核验 ${pending} 篇。` : "。");
    }
  }

  function drawFunnel() {
    const wrap = $("#funnel-chart");
    if (!wrap) return;
    const rows = workRows();
    const visible = workRecords();
    const raw = sum(rows, "raw_citation_records");
    const dedup = sum(rows, "deduplicated_total");
    const selected = sum(rows, "selected_for_fulltext");
    const fetched = visible.filter((r) => r.has_fulltext).length;
    const positive = sum(rows, "positive_impact_count");

    const stages = [
      { label: "双库原始记录", count: raw, unit: "条", rate: "基线 100%", fill: "#5a7c6b" },
      {
        label: "多版本去重",
        count: dedup,
        unit: "篇",
        rate: raw ? `留存 ${((dedup / raw) * 100).toFixed(1)}%` : "—",
        fill: "#446f5b",
      },
      {
        label: "抽样正文精查",
        count: selected,
        unit: "篇",
        rate: dedup ? `抽样 ${((selected / dedup) * 100).toFixed(1)}%` : "—",
        fill: "#2f674e",
      },
      {
        label: "公开全文获取",
        count: fetched,
        unit: "篇",
        rate: selected ? `获取率 ${((fetched / selected) * 100).toFixed(1)}%` : "—",
        fill: "#216046",
      },
      {
        label: "正向实质影响",
        count: positive,
        unit: "篇",
        rate: selected ? `占精查 ${((positive / selected) * 100).toFixed(1)}%` : "—",
        fill: "#15573c",
      },
    ];

    const maxVal = Math.max(raw, 1);
    const centerX = 248;
    const maxBarW = 228;
    const barH = 26;
    const stepPitch = 43;
    const topPad = 10;

    const widths = stages.map((st) => {
      if (st.count <= 0) return 6;
      const ratio = Math.min(1, st.count / maxVal);
      return Math.max(22, Math.round(Math.pow(ratio, 0.36) * maxBarW));
    });

    let connectors = "";
    let bars = "";
    stages.forEach((st, idx) => {
      const y = topPad + idx * stepPitch;
      const w = widths[idx];
      const x = centerX - w / 2;

      if (idx < stages.length - 1) {
        const nextW = widths[idx + 1];
        const nextX = centerX - nextW / 2;
        const yBottom = y + barH;
        const nextY = topPad + (idx + 1) * stepPitch;
        connectors +=
          `<polygon points="${x},${yBottom} ${x + w},${yBottom} ${nextX + nextW},${nextY} ${nextX},${nextY}" ` +
          `fill="#e8efeb" opacity="0.85"/>`;
      }

      bars +=
        `<g>` +
        `<text x="4" y="${y + 17}" font-size="13" font-weight="600" fill="#2b3a34">${esc(st.label)}</text>` +
        `<rect x="${centerX - maxBarW / 2}" y="${y}" width="${maxBarW}" height="${barH}" rx="4" fill="#f1f4f2"/>` +
        `<rect x="${x}" y="${y}" width="${w}" height="${barH}" rx="4" fill="${st.fill}"/>` +
        `<text x="444" y="${y + 17}" text-anchor="end" font-size="13.5" font-weight="700" fill="#16211d">${st.count.toLocaleString()} ${st.unit}</text>` +
        `<text x="534" y="${y + 17}" text-anchor="end" font-size="11.5" fill="#617169">${esc(st.rate)}</text>` +
        `</g>`;
    });

    wrap.innerHTML =
      `<svg class="funnel-svg" viewBox="0 0 540 220" role="img" aria-label="五阶引用收敛漏斗图">` +
      connectors +
      bars +
      `</svg>`;
  }

  function renderCategoryButton(catKey, visibleCount, recordsInScope) {
    const count = recordsInScope.filter((r) => r.citation_category === catKey).length;
    const pct = visibleCount > 0 ? ((count / visibleCount) * 100).toFixed(1) : "0.0";
    const pctNum = visibleCount > 0 ? (count / visibleCount) * 100 : 0;
    const barW = count > 0 ? Math.max(4, (pctNum / 100) * 220) : 0;
    const palette = CAT_COLORS[catKey] || { fill: "#5a6b7a", track: "#eff2f5" };
    const isPressed = selectedCategory === catKey;

    const patternDef = palette.dashed
      ? `<defs><pattern id="diag-unk" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">` +
        `<rect width="3" height="6" fill="${palette.fill}" opacity="0.75"/></pattern></defs>`
      : "";
    const barFill = palette.dashed ? "url(#diag-unk)" : palette.fill;

    return (
      `<button type="button" class="category-item" data-category="${esc(catKey)}" aria-pressed="${isPressed}">` +
      `<span class="cat-name-wrap"><i class="cat-swatch" style="background:${palette.fill}"></i>${esc(categories[catKey] || catKey)}</span>` +
      `<svg class="cat-bar-svg" viewBox="0 0 220 12" preserveAspectRatio="none" aria-hidden="true">` +
      patternDef +
      `<rect x="0" y="1" width="220" height="10" rx="3" fill="#eff2f0"/>` +
      (barW > 0 ? `<rect x="0" y="1" width="${barW.toFixed(1)}" height="10" rx="3" fill="${barFill}"/>` : "") +
      `</svg>` +
      `<span class="cat-metric"><strong>${count} 篇</strong><span>${pct}%</span></span>` +
      `</button>`
    );
  }

  function drawCategories() {
    const visible = workRecords();
    const total = visible.length;
    const posTotal = visible.filter((r) => r.included_in_positive_impact).length;
    const note = $("#category-note");
    if (note) {
      note.textContent =
        `当前精查 ${total} 篇（计入正向实质影响 ${posTotal} 篇）；点击类别联动筛选证据检索台。`;
    }
    const clearBtn = $("#clear-category-btn");
    if (clearBtn) clearBtn.hidden = !selectedCategory;

    const chart = $("#category-chart");
    if (!chart) return;
    chart.innerHTML =
      `<div class="cat-group-label">计入正向实质影响（方法采纳 · 扩展 · 正面评价）</div>` +
      POSITIVE_CATS.filter((k) => k in categories)
        .map((k) => renderCategoryButton(k, total, visible))
        .join("") +
      `<div class="cat-group-label">独立剥离、背景过滤与未知项</div>` +
      NON_POSITIVE_CATS.filter((k) => k in categories)
        .map((k) => renderCategoryButton(k, total, visible))
        .join("");
  }

  function sourcePriority(src) {
    if (src === "static_fellow_snapshot") return 3;
    if (src === "official_homepage") return 2;
    return 1;
  }

  function sourceClass(source) {
    if (source === "static_fellow_snapshot") return "source-snapshot";
    if (source === "official_homepage") return "source-homepage";
    return "source-metric";
  }

  function drawRelations() {
    const svg = $("#relation-chart");
    const head = $("#relation-head");
    const emptyBox = $("#relation-empty");
    const scopeGroup = $("#relation-scope-group");
    const btnFocus = $("#rel-scope-focus");
    const btnAll = $("#rel-scope-all");
    const noteEl = $("#relation-note");
    if (!svg) return;

    const ns = "http://www.w3.org/2000/svg";
    const allNotable = workRecords().filter((r) => r.notable_authors && r.notable_authors.length > 0);
    const focusNotable = allNotable.filter(
      (r) =>
        r.included_in_positive_impact ||
        r.notable_authors.some((a) => a.verification_source_type !== "openalex_metric_only")
    );

    svg.replaceChildren();

    if (allNotable.length === 0) {
      svg.setAttribute("hidden", "");
      if (head) head.hidden = true;
      if (scopeGroup) scopeGroup.hidden = true;
      if (emptyBox) emptyBox.hidden = false;
      return;
    }

    if (emptyBox) emptyBox.hidden = true;
    if (head) head.hidden = false;
    svg.removeAttribute("hidden");

    const hasDistinctFocus = focusNotable.length > 0 && focusNotable.length < allNotable.length;
    if (scopeGroup) {
      scopeGroup.hidden = !hasDistinctFocus;
    }
    if (btnFocus) {
      btnFocus.textContent = `重点脉络 (${focusNotable.length} 篇)`;
      btnFocus.classList.toggle("active", relationScope === "focus" && hasDistinctFocus);
    }
    if (btnAll) {
      btnAll.textContent = `全部团队 (${allNotable.length} 篇)`;
      btnAll.classList.toggle("active", relationScope === "all" || !hasDistinctFocus);
    }

    const activeRecords =
      relationScope === "focus" && hasDistinctFocus ? focusNotable : allNotable;

    if (noteEl) {
      noteEl.textContent =
        relationScope === "focus" && hasDistinctFocus
          ? `当前展示正向实质影响及命中认证会士/主页的 ${activeRecords.length} 篇核心脉络（共 ${allNotable.length} 篇可切至「全部团队」查看）。`
          : `当前展示全部 ${activeRecords.length} 篇含高声望学者团队的施引脉络，同一代表作内重复出现的学者团队已自动归并。`;
    }

    const groups = new Map();
    for (const record of activeRecords) {
      if (!groups.has(record.target_work_id)) groups.set(record.target_work_id, []);
      groups.get(record.target_work_id).push(record);
    }

    const canvasEl = $("#relation-canvas");
    const canvasW = Math.max(840, Math.round((canvasEl && canvasEl.clientWidth) || 1100));
    const col0X = 8;
    const col0W = Math.round(canvasW * 0.205);
    const col1X = Math.round(canvasW * 0.225);
    const col1W = Math.round(canvasW * 0.39);
    const col2X = Math.round(canvasW * 0.635);
    const col2W = canvasW - col2X - 8;

    const nodeH = 58;
    const rowGap = 8;
    const pitch = nodeH + rowGap;

    const bgRects = [];
    const edgeEls = [];
    const nodeEls = [];
    let cursorY = 6;
    const isFocusActive = relationScope === "focus" && hasDistinctFocus;
    const authorsForGraph = (rec) => {
      if (!isFocusActive || rec.included_in_positive_impact) return rec.notable_authors;
      const certified = rec.notable_authors.filter((a) => a.verification_source_type !== "openalex_metric_only");
      return certified.length ? certified : rec.notable_authors;
    };

    for (const [workId, group] of groups) {
      const workMeta = works.find((w) => w.work_id === workId);
      // Deduplicate scholar team nodes within this target work
      const scholarMap = new Map();
      for (const rec of group) {
        for (const auth of authorsForGraph(rec)) {
          const normKey = String(auth.name || "").trim().toLowerCase();
          if (!scholarMap.has(normKey)) {
            scholarMap.set(normKey, {
              id: `${workId}::${normKey}`,
              author: auth,
              roles: new Set([auth.role_label || auth.author_role]),
              eids: [rec.evidence_id],
            });
          } else {
            const entry = scholarMap.get(normKey);
            entry.roles.add(auth.role_label || auth.author_role);
            if (!entry.eids.includes(rec.evidence_id)) entry.eids.push(rec.evidence_id);
            if (
              sourcePriority(auth.verification_source_type) >
              sourcePriority(entry.author.verification_source_type)
            ) {
              entry.author = auth;
            }
          }
        }
      }
      const uniqueScholars = Array.from(scholarMap.values());
      const maxRows = Math.max(group.length, uniqueScholars.length, 1);
      const groupInnerH = maxRows * pitch - rowGap;
      const groupBoxH = groupInnerH + 20;
      const groupTop = cursorY;

      const bg = document.createElementNS(ns, "rect");
      bg.setAttribute("x", "2");
      bg.setAttribute("y", String(groupTop));
      bg.setAttribute("width", String(canvasW - 4));
      bg.setAttribute("height", String(groupBoxH));
      bg.setAttribute("rx", "8");
      bg.setAttribute("class", "relation-group-bg");
      bgRects.push(bg);

      const evStartY = groupTop + 10;
      const schStartY = groupTop + 10;
      const workNodeH = Math.min(76, Math.max(nodeH, groupInnerH));
      const workY = groupTop + 10;

      // Left column: Target Representative Work node
      const workEids = group.map((r) => r.evidence_id);
      const workScholarIds = uniqueScholars.map((s) => s.id);
      nodeEls.push(
        createNode({
          x: col0X,
          y: workY,
          w: col0W,
          h: workNodeH,
          kind: "paper",
          topLeft: workId,
          topRight: workMeta && workMeta.year ? String(workMeta.year) : "",
          title: (workMeta && workMeta.title) || workId,
          sub: `关联 ${group.length} 篇施引 · ${uniqueScholars.length} 支团队`,
          tooltip: `${workId} · ${(workMeta && workMeta.title) || workId}（点击切换至该代表作视角）`,
          hoverSpec: { workId, eids: workEids, scholars: workScholarIds },
          onClick: () => setWork(currentWork === workId ? "all" : workId),
          metaAttrs: { work: workId },
        })
      );

      const scholarYByKey = new Map();
      uniqueScholars.forEach((sch, sIdx) => {
        const sy = schStartY + sIdx * pitch;
        scholarYByKey.set(sch.id, sy);
        const rolesStr = Array.from(sch.roles).join("/");
        const displayName =
          sch.author.display_team_name ||
          (sch.author.team_phrasing_required !== false
            ? `${sch.author.name} 所在团队`
            : sch.author.name);
        const linkNote =
          sch.eids.length > 1 ? `关联 ${sch.eids.length} 篇 (${sch.eids.join(", ")})` : sch.author.honor_title;
        nodeEls.push(
          createNode({
            x: col2X,
            y: sy,
            w: col2W,
            h: nodeH,
            kind: sourceClass(sch.author.verification_source_type),
            topLeft: rolesStr,
            topRight: sch.author.source_label || "",
            title: displayName,
            sub: sch.eids.length > 1 ? `${sch.author.honor_title} · ${sch.eids.length} 篇` : linkNote,
            tooltip: `${rolesStr} · ${displayName} · ${sch.author.honor_title}（关联证据：${sch.eids.join("、")}）`,
            hoverSpec: { workId, eids: sch.eids, scholars: [sch.id] },
            onClick: (btn) => openRecord(sch.eids[0], btn),
            metaAttrs: { work: workId, scholar: sch.id },
          })
        );
      });

      group.forEach((rec, rIdx) => {
        const ey = evStartY + rIdx * pitch;
        const linkedScholars = Array.from(
          new Set(
            authorsForGraph(rec).map((a) => `${workId}::${String(a.name || "").trim().toLowerCase()}`)
          )
        );
        edgeEls.push(
          createEdge(col0X + col0W, workY + workNodeH / 2, col1X, ey + nodeH / 2, {
            work: workId,
            eid: rec.evidence_id,
          })
        );
        for (const schId of linkedScholars) {
          const sy = scholarYByKey.get(schId);
          if (sy !== undefined) {
            edgeEls.push(
              createEdge(col1X + col1W, ey + nodeH / 2, col2X, sy + nodeH / 2, {
                work: workId,
                eid: rec.evidence_id,
                scholar: schId,
              })
            );
          }
        }
        nodeEls.push(
          createNode({
            x: col1X,
            y: ey,
            w: col1W,
            h: nodeH,
            kind: "evidence",
            topLeft: rec.evidence_id,
            topRight: rec.category_label,
            title: rec.citing_title,
            sub: `${rec.citing_year} · ${rec.independence}`,
            tooltip: `${rec.evidence_id} · ${rec.citing_title} · ${rec.category_label}（点击打开溯源抽屉）`,
            hoverSpec: { workId, eids: [rec.evidence_id], scholars: linkedScholars },
            onClick: (btn) => openRecord(rec.evidence_id, btn),
            metaAttrs: { work: workId, eid: rec.evidence_id },
          })
        );
      });

      cursorY += groupBoxH + 10;
    }

    const totalH = Math.max(cursorY, 100);
    svg.setAttribute("viewBox", `0 0 ${canvasW} ${totalH}`);
    svg.setAttribute("width", String(canvasW));
    svg.setAttribute("height", String(totalH));
    svg.append(...bgRects, ...edgeEls, ...nodeEls);

    function createEdge(x1, y1, x2, y2, attrs) {
      const path = document.createElementNS(ns, "path");
      const mid = (x1 + x2) / 2;
      path.setAttribute("d", `M ${x1} ${y1} C ${mid} ${y1}, ${mid} ${y2}, ${x2} ${y2}`);
      path.setAttribute("class", "relation-edge");
      for (const [k, v] of Object.entries(attrs)) path.dataset[k] = v;
      return path;
    }

    function createNode(cfg) {
      const fo = document.createElementNS(ns, "foreignObject");
      fo.setAttribute("x", String(cfg.x));
      fo.setAttribute("y", String(cfg.y));
      fo.setAttribute("width", String(cfg.w));
      fo.setAttribute("height", String(cfg.h));

      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `relation-node ${cfg.kind}`;
      btn.title = cfg.tooltip;
      for (const [k, v] of Object.entries(cfg.metaAttrs || {})) btn.dataset[k] = v;

      const topLine = document.createElement("span");
      topLine.className = "rnode-top";
      const tl = document.createElement("span");
      tl.textContent = cfg.topLeft;
      topLine.append(tl);
      if (cfg.topRight) {
        const tr = document.createElement("span");
        tr.textContent = cfg.topRight;
        topLine.append(tr);
      }

      const titleLine = document.createElement("strong");
      titleLine.className = "rnode-title";
      titleLine.textContent = cfg.title;

      const subLine = document.createElement("small");
      subLine.className = "rnode-sub";
      subLine.textContent = cfg.sub;

      btn.append(topLine, titleLine, subLine);
      btn.addEventListener("mouseenter", () => applyRelationHighlight(cfg.hoverSpec));
      btn.addEventListener("mouseleave", () => applyRelationHighlight(null));
      btn.addEventListener("focus", () => applyRelationHighlight(cfg.hoverSpec));
      btn.addEventListener("blur", () => applyRelationHighlight(null));
      btn.addEventListener("click", () => cfg.onClick(btn));
      fo.append(btn);
      return fo;
    }
  }

  function applyRelationHighlight(spec) {
    const edges = $$(".relation-edge");
    const nodes = $$(".relation-node");
    if (!spec) {
      edges.forEach((e) => e.classList.remove("active", "dim"));
      nodes.forEach((n) => n.classList.remove("active", "dim"));
      return;
    }
    const eidSet = new Set(spec.eids || []);
    const schSet = new Set(spec.scholars || []);

    edges.forEach((edge) => {
      const matchWork = edge.dataset.work === spec.workId;
      const matchEid = eidSet.has(edge.dataset.eid);
      const matchScholar = !edge.dataset.scholar || schSet.has(edge.dataset.scholar);
      const isHit = matchWork && matchEid && matchScholar;
      edge.classList.toggle("active", isHit);
      edge.classList.toggle("dim", !isHit);
    });

    nodes.forEach((node) => {
      let isHit = false;
      if (node.dataset.eid) {
        isHit = eidSet.has(node.dataset.eid);
      } else if (node.dataset.scholar) {
        isHit = schSet.has(node.dataset.scholar);
      } else if (node.dataset.work) {
        isHit = node.dataset.work === spec.workId;
      }
      node.classList.toggle("active", isHit);
      node.classList.toggle("dim", !isHit);
    });
  }

  function filterRecords() {
    const query = ($("#evidence-search")?.value || "").trim().toLocaleLowerCase();
    const category = $("#category-filter")?.value || "";
    const source = $("#source-filter")?.value || "";
    const tier = $("#tier-filter")?.value || "";

    let shown = 0;
    const scopedTotal = workRecords().length;

    $$(".evidence-row").forEach((row) => {
      const record = records.find((item) => item.evidence_id === row.dataset.eid);
      if (!record) return;
      const searchable = [
        record.evidence_id,
        record.citing_title,
        record.citing_venue,
        record.decision_rationale,
        ...(record.authors || []).map((a) => a.name),
        ...(record.notable_authors || []).map((a) => a.name),
        ...(record.mentions || []).map((m) => m.verbatim_quote),
      ]
        .join(" ")
        .toLocaleLowerCase();

      const matches =
        (currentWork === "all" || record.target_work_id === currentWork) &&
        (!category || record.citation_category === category) &&
        (!source || record.independence === source) &&
        (!tier || (record.version_read && record.version_read.source_tier.startsWith(tier))) &&
        (!query || searchable.includes(query));

      row.hidden = !matches;
      if (matches) shown += 1;
    });

    const countEl = $("#evidence-count");
    if (countEl) {
      countEl.textContent = shown
        ? `显示 ${shown} / ${scopedTotal} 篇`
        : "无匹配证据（可点击重置筛选）";
    }

    const hasAnyFilter = Boolean(
      currentWork !== "all" || query || category || source || tier
    );
    const resetBtn = $("#reset-filters-btn");
    if (resetBtn) resetBtn.hidden = !hasAnyFilter;

    const clearCatBtn = $("#clear-category-btn");
    if (clearCatBtn) clearCatBtn.hidden = !category;

    $$(".category-item").forEach((button) => {
      button.setAttribute("aria-pressed", String(button.dataset.category === category));
    });
  }

  function setWork(workId) {
    currentWork = workId || "all";
    $$(".work-tab").forEach((tab) => {
      tab.classList.toggle("active", tab.dataset.work === currentWork);
    });
    const workSelect = $("#work-filter");
    if (workSelect && workSelect.value !== currentWork) {
      workSelect.value = currentWork;
    }
    renderWorkBanner();
    updateSummary();
    drawFunnel();
    drawCategories();
    drawRelations();
    filterRecords();
  }

  function resetAllFilters() {
    selectedCategory = "";
    if ($("#evidence-search")) $("#evidence-search").value = "";
    if ($("#category-filter")) $("#category-filter").value = "";
    if ($("#source-filter")) $("#source-filter").value = "";
    if ($("#tier-filter")) $("#tier-filter").value = "";
    setWork("all");
  }

  const drawer = $("#ev-drawer");
  const scrim = $("#drawer-scrim");

  function closeDrawer() {
    if (!drawer || !drawer.classList.contains("open")) return;
    drawer.classList.remove("open");
    drawer.setAttribute("aria-hidden", "true");
    if (scrim) scrim.classList.remove("open");
    activeRecordId = "";
    $$(".evidence-row.active-row").forEach((r) => r.classList.remove("active-row"));
    if (lastTriggerEl && typeof lastTriggerEl.focus === "function") {
      lastTriggerEl.focus({ preventScroll: true });
    }
    lastTriggerEl = null;
  }

  function formatVersionLine(item) {
    const srcLabel = item.source_label || item.source || "文献记录";
    const details =
      item.detail_label ||
      [
        item.venue,
        item.year,
        item.arxiv_id ? `arXiv:${item.arxiv_id}` : "",
        item.doi ? `DOI:${item.doi}` : "",
      ]
        .filter(Boolean)
        .join(" · ");
    const linkUrl = safeUrl(item.url);
    return (
      `<li class="version-item">` +
      `<span><span class="version-src">${esc(srcLabel)}</span>` +
      (details ? ` <span class="version-detail">· ${esc(details)}</span>` : "") +
      `</span>` +
      (linkUrl
        ? `<a href="${esc(linkUrl)}" target="_blank" rel="noreferrer">查看原始记录</a>`
        : "") +
      `</li>`
    );
  }

  function openRecord(evidenceId, triggerEl) {
    const record = records.find((item) => item.evidence_id === evidenceId);
    if (!record || !drawer) return;
    lastTriggerEl = triggerEl || document.activeElement;
    activeRecordId = evidenceId;

    $$(".evidence-row").forEach((row) => {
      row.classList.toggle("active-row", row.dataset.eid === evidenceId);
    });

    const version = record.version_read || {};
    const tierLabel = version.tier_label || version.source_tier || "L4 未获取公开全文";
    const parserLabel = version.parser_label || "";
    const readUrl = safeUrl(version.read_url);

    const mergedList = (record.merged_versions || []).map(formatVersionLine).join("");

    const overlapNotice =
      record.overlap && record.overlap.length
        ? `<div class="coauthor-disclosure-box">合著与自引透明披露：本文作者包含目标学者或核心合作团队成员 <strong lang="en">${esc(
            record.overlap.join(", ")
          )}</strong>，已标记为延续性合著工作。</div>`
        : "";

    const authorsHtml =
      record.notable_authors && record.notable_authors.length
        ? record.notable_authors
            .map((author) => {
              const teamName =
                author.display_team_name ||
                (author.team_phrasing_required !== false
                  ? `${author.name} 所在团队`
                  : author.name);
              const roleLabel = author.role_label || author.author_role;
              const srcLabel = author.source_label || author.verification_source_type;
              const vUrl = safeUrl(author.verification_url);
              return (
                `<div class="author-card">` +
                `<div class="author-card-top">` +
                `<strong>${esc(teamName)}</strong>` +
                `<span class="cat-pill cat-Method_Extension">${esc(roleLabel)} · ${esc(srcLabel)}</span>` +
                `</div>` +
                `<p class="author-card-meta">${esc(author.honor_title)} · ${esc(
                  author.affiliation || "机构未标注"
                )}</p>` +
                (author.verification_snippet
                  ? `<p class="author-card-snippet">${esc(author.verification_snippet)}</p>`
                  : "") +
                (vUrl
                  ? `<a href="${esc(vUrl)}" target="_blank" rel="noreferrer">打开官方核验凭证</a>`
                  : "") +
                `</div>`
              );
            })
            .join("")
        : `<p class="chart-note">本条施引未命中高声望学者核验阈值或本地会士快照。</p>`;

    const contextsHtml =
      record.contexts && record.contexts.length
        ? record.contexts
            .map((ctx) => {
              const m = ctx.mention || {};
              const locParts = [m.location_label, m.section_title].filter(Boolean).join(" · ");
              const parasHtml = (ctx.paragraphs || [])
                .map((p) => {
                  const tagText = p.is_target
                    ? p.is_expanded_anchor
                      ? "扩展命中段"
                      : "命中段落"
                    : "邻接上下文";
                  const tagCls = p.is_target ? "para-tag hit" : "para-tag";
                  return (
                    `<div class="quote-para ${p.is_target ? "is-target" : ""}">` +
                    `<div class="para-header"><span class="${tagCls}">${tagText}</span>` +
                    `<span>段落 ${esc(p.para_idx)}${p.section_title ? " · " + esc(p.section_title) : ""}</span></div>` +
                    `<div class="para-text" lang="en">${p.highlight_html}</div>` +
                    `</div>`
                  );
                })
                .join("");

              const fallbacksHtml = (ctx.fallback_quotes || [])
                .map(
                  (fq) =>
                    `<div class="quote-para is-target">` +
                    `<div class="para-header"><span class="para-tag hit">原文短引回查</span>` +
                    `<span>${esc([fq.location_label, fq.section_title].filter(Boolean).join(" · "))}</span></div>` +
                    `<div class="para-text" lang="en">${fq.quote_html}</div>` +
                    `</div>`
                )
                .join("");

              return (
                `<div class="quote-window">` +
                `<div class="quote-window-head">` +
                `<span>${esc(locParts || "施引正文锚点窗口")}</span>` +
                (record.has_t2_expansion
                  ? `<span class="trace-micro">触发 T2 跨段扩读</span>`
                  : m.was_expanded
                    ? `<span class="trace-micro">邻接扩展段定位</span>`
                    : "") +
                `</div>` +
                parasHtml +
                fallbacksHtml +
                `</div>`
              );
            })
            .join("")
        : version.source_tier === "L4_none"
          ? `<p class="chart-note">公开渠道未获取到第四级公开全文，系统已严格遵守克制红线 R4 停止推断并按未知项归档。</p>`
          : `<p class="chart-note">本条记录未提取到需要额外展示的短引片段。</p>`;

    const tracesHtml =
      record.traces && record.traces.length
        ? `<div class="trace-timeline">` +
          record.traces
            .map(
              (tr) =>
                `<div class="trace-card">` +
                `<div class="trace-head">` +
                `<span class="trace-code-pill">${esc(tr.trigger_label || tr.trigger_code)}</span>` +
                `<span class="trace-id-mono" lang="en">${esc(tr.trace_id || "")}</span>` +
                `</div>` +
                `<p class="trace-step"><b>观测缺口：</b>${esc(tr.observed_gap)}</p>` +
                `<p class="trace-step"><b>自主动作：</b>${esc(tr.action_taken)} ${esc(tr.action_result)}</p>` +
                `<div class="trace-delta"><b>反事实影响：</b>${esc(tr.conclusion_delta)}</div>` +
                `</div>`
            )
            .join("") +
          `</div>`
        : `<p class="chart-note">本条施引未触发额外的动态异常或扩读轨迹。</p>`;

    $("#drawer-content").innerHTML =
      `<div class="drawer-id-line"><span>${esc(record.evidence_id)}</span><span>·</span><span>关联代表作 ${esc(
        record.target_work_id
      )}</span></div>` +
      `<h2 class="drawer-title" lang="en">${esc(record.citing_title)}</h2>` +
      `<div class="badge-row">` +
      `<span class="cat-pill cat-${esc(record.citation_category)}">${esc(record.category_label)}</span>` +
      `<span class="badge neutral">${esc(record.verification_label || record.verification_status)}</span>` +
      `<span class="badge ${record.independence === "含目标学者或合作团队" ? "negative" : "neutral"}">${esc(
        record.independence
      )}</span>` +
      `<span class="badge ${record.included_in_positive_impact ? "" : "negative"}">${
        record.included_in_positive_impact ? "计入正向实质影响" : "不计入正向实质影响"
      }</span>` +
      (record.has_t2_expansion ? `<span class="badge t2">T2 扩读核实</span>` : "") +
      `</div>` +
      overlapNotice +
      `<section class="drawer-block"><h3>施引文献与多源版本归并</h3>` +
      `<p class="drawer-meta-line">${esc(record.citing_year)} · ${esc(
        record.citing_venue || "发表载体未标注"
      )} · ${esc(tierLabel)}${parserLabel ? " · " + esc(parserLabel) : ""}</p>` +
      `<p class="drawer-meta-line">所读版本：<span lang="en">${esc(version.version_label || "未读取全文")}</span>` +
      (readUrl
        ? ` · <a href="${esc(readUrl)}" target="_blank" rel="noreferrer">打开所读全文链接</a>`
        : "") +
      `</p>` +
      (mergedList ? `<ul class="version-list">${mergedList}</ul>` : "") +
      `</section>` +
      `<section class="drawer-block"><h3>分类核定依据</h3>` +
      `<div class="rationale-box">${esc(record.decision_rationale)}</div></section>` +
      `<section class="drawer-block"><h3>施引原文命中段落与邻接上下文</h3>${contextsHtml}</section>` +
      `<section class="drawer-block"><h3>高声望学者团队与核验凭证</h3>${authorsHtml}</section>` +
      `<section class="drawer-block"><h3>自主决策时间轴与反事实影响</h3>${tracesHtml}</section>`;

    drawer.classList.add("open");
    drawer.setAttribute("aria-hidden", "false");
    drawer.scrollTop = 0;
    if (scrim) scrim.classList.add("open");
    const closeBtn = $("#drawer-close");
    if (closeBtn) closeBtn.focus({ preventScroll: true });
  }

  // Global event delegation for all evidence triggers ([W1-E01] chips, sidebar rows, static index chips)
  document.addEventListener("click", (event) => {
    const caseTab = event.target.closest(".defense-case-tab");
    if (caseTab) {
      const activeIndex = caseTab.dataset.caseIndex;
      $$(".defense-case-tab").forEach((button) => {
        const active = button === caseTab;
        button.classList.toggle("active", active);
        button.setAttribute("aria-selected", String(active));
      });
      $$("[data-case-card]").forEach((card) => {
        card.hidden = card.dataset.caseCard !== activeIndex;
      });
      const evidenceId = state.defense_cases?.[Number(activeIndex)]?.evidence_id;
      const drawerButton = $("#defense-case .spotlight-actions [data-eid]");
      if (drawerButton && evidenceId) drawerButton.dataset.eid = evidenceId;
      return;
    }
    const eidBtn = event.target.closest("[data-eid]");
    if (eidBtn) {
      openRecord(eidBtn.dataset.eid, eidBtn);
      return;
    }
    const catBtn = event.target.closest(".category-item");
    if (catBtn) {
      selectedCategory =
        selectedCategory === catBtn.dataset.category ? "" : catBtn.dataset.category;
      const catFilter = $("#category-filter");
      if (catFilter) catFilter.value = selectedCategory;
      filterRecords();
      return;
    }
    const scopeBtn = event.target.closest("[data-rel-scope]");
    if (scopeBtn) {
      relationScope = scopeBtn.dataset.relScope;
      drawRelations();
    }
  });

  $("#drawer-close")?.addEventListener("click", closeDrawer);
  $("#drawer-scrim")?.addEventListener("click", closeDrawer);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") closeDrawer();
  });

  $("#clear-category-btn")?.addEventListener("click", () => {
    selectedCategory = "";
    if ($("#category-filter")) $("#category-filter").value = "";
    filterRecords();
  });

  $("#reset-filters-btn")?.addEventListener("click", resetAllFilters);

  $("#work-filter")?.addEventListener("change", (event) => {
    setWork(event.target.value);
  });

  for (const id of ["evidence-search", "category-filter", "source-filter", "tier-filter"]) {
    const el = $("#" + id);
    if (!el) continue;
    const handler = () => {
      selectedCategory = $("#category-filter")?.value || "";
      filterRecords();
    };
    el.addEventListener("input", handler);
    el.addEventListener("change", handler);
  }

  $$(".work-tab").forEach((button) => {
    button.addEventListener("click", () => setWork(button.dataset.work));
  });

  let resizeTimer = null;
  window.addEventListener("resize", () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(drawRelations, 140);
  });

  let printDetailsState = null;
  let printRelationScope = null;
  window.addEventListener("beforeprint", () => {
    printDetailsState = $$("details").map((details) => details.open);
    $$("details").forEach((details) => { details.open = true; });
    printRelationScope = relationScope;
    if (relationScope === "all") {
      relationScope = "focus";
      drawRelations();
    }
  });
  window.addEventListener("afterprint", () => {
    if (printDetailsState) {
      $$("details").forEach((details, index) => {
        details.open = printDetailsState[index] ?? details.open;
      });
    }
    if (printRelationScope !== null) {
      relationScope = printRelationScope;
      drawRelations();
    }
    printDetailsState = null;
    printRelationScope = null;
  });

  renderWorkBanner();
  updateSummary();
  drawFunnel();
  drawCategories();
  drawRelations();
  filterRecords();
})();
