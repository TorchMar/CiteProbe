(() => {
  "use strict";
  const state = JSON.parse(document.getElementById("citeprobe-state").textContent);
  const records = state.records, breakdowns = state.breakdowns, categories = state.categories;
  let currentWork = "all", selectedCategory = "";
  const $ = (selector) => document.querySelector(selector);
  const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (char) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[char]);
  const workRows = () => currentWork === "all" ? breakdowns : breakdowns.filter((row) => row.target_work_id === currentWork);
  const workRecords = () => currentWork === "all" ? records : records.filter((row) => row.target_work_id === currentWork);
  const visibleTraces = () => currentWork === "all" ? state.traces : state.traces.filter((row) =>
    row.target_work_id === currentWork || workRecords().some((record) => record.citing_work_id === row.citing_work_id));
  const sum = (rows, key) => rows.reduce((total, row) => total + (row[key] || 0), 0);
  function updateSummary() {
    const rows = workRows(), selected = sum(rows, "selected_for_fulltext");
    const fulltext = workRecords().filter((record) => record.verification_status === "Verified_FullText").length;
    const positive = workRecords().filter((record) => record.included_in_positive_impact);
    const independent = positive.filter((record) => record.independence === "独立第三方").length;
    const related = positive.filter((record) => record.independence === "含目标学者或合作团队").length;
    const pending = positive.length - independent - related;
    $("#kpi-raw").textContent = sum(rows, "raw_citation_records").toLocaleString();
    $("#kpi-dedup").textContent = sum(rows, "deduplicated_total").toLocaleString();
    $("#kpi-selected").textContent = selected.toLocaleString();
    $("#kpi-fulltext").textContent = "全文解析 " + fulltext + " / " + selected + " · " + (selected ? Math.round(fulltext / selected * 100) : 0) + "%";
    $("#kpi-positive").textContent = positive.length;
    $("#kpi-independent").textContent = "独立第三方 " + independent + " · 自引/合作者 " + related + " · 待核验 " + pending;
    $("#kpi-resource").textContent = workRecords().filter((row) => row.citation_category === "Resource_Reuse_Only").length;
    $("#kpi-traces").textContent = visibleTraces().length;
    $("#kpi-audit").textContent = "审计 " + (state.audit && state.audit.passed ? "通过" : "待复核");
  }
  function drawFunnel() {
    const rows = workRows(), visible = workRecords();
    const values = [sum(rows, "raw_citation_records"), sum(rows, "deduplicated_total"),
      sum(rows, "selected_for_fulltext"), visible.filter((r) => r.verification_status === "Verified_FullText").length,
      sum(rows, "positive_impact_count")];
    const labels = ["双库记录", "版本去重", "正文精查", "全文解析", "正向影响"];
    const max = Math.max(values[0], 1);
    $("#funnel-chart").innerHTML = labels.map((label, index) =>
      '<li><span>' + label + '</span><strong>' + values[index].toLocaleString() +
      (index === 0 ? ' 条' : ' 篇') + '</strong>' + bar(values[index], max) + '</li>').join("");
  }
  function bar(count, total) {
    return '<svg class="chart-bar" viewBox="0 0 100 4" preserveAspectRatio="none" aria-hidden="true">' +
      '<rect width="' + (total ? count / total * 100 : 0) + '" height="4"/></svg>';
  }
  function drawCategories() {
    const visible = workRecords();
    $("#category-note").textContent = "共 " + visible.length + " 篇。细线表示所占比例，点击类别筛选证据。";
    $("#category-chart").innerHTML = Object.keys(categories).map((category) => {
      const count = visible.filter((record) => record.citation_category === category).length;
      return '<button type="button" class="category-item" data-category="' + esc(category) + '">' +
        '<span>' + esc(categories[category]) + '</span><strong>' + count + ' 篇</strong>' +
        bar(count, visible.length) + '</button>';
    }).join("");
  }
  function drawRelations() {
    const svg = $("#relation-chart"), ns = "http://www.w3.org/2000/svg";
    const visible = workRecords().filter((record) => record.notable_authors.length);
    svg.replaceChildren();
    svg.toggleAttribute("hidden", !visible.length);
    $("#relation-empty").hidden = !!visible.length;
    const groups = new Map();
    for (const record of visible) {
      if (!groups.has(record.target_work_id)) groups.set(record.target_work_id, []);
      groups.get(record.target_work_id).push(record);
    }
    const width = 204, height = 114, pitch = 126, columns = [0, 233, 466];
    const roles = {first: "第一作者", last: "末位作者", corresponding: "通讯作者", sole: "独著", coauthor: "共同作者"};
    const edges = [], nodes = [];
    let top = 8;
    for (const [workId, group] of groups) {
      const work = state.works.find((item) => item.work_id === workId);
      const workY = top;
      nodes.push(node(columns[0], workY, "paper", workId, work?.title || workId,
        group.length + " 篇施引论文", group[0].evidence_id));
      for (const record of group) {
        const key = record.evidence_id, evidenceY = top;
        edges.push(edge(columns[0] + width, workY, columns[1], evidenceY, key));
        nodes.push(node(columns[1], evidenceY, "evidence", key, record.citing_title, categories[record.citation_category], key));
        for (const author of record.notable_authors) {
          edges.push(edge(columns[1] + width, evidenceY, columns[2], top, key));
          nodes.push(node(columns[2], top, sourceClass(author.verification_source_type),
            roles[author.author_role] || author.author_role, author.name + " 所在团队", author.honor_title, key));
          top += pitch;
        }
      }
    }
    svg.setAttribute("viewBox", "0 0 670 " + top);
    svg.setAttribute("width", "670");
    svg.setAttribute("height", String(top));
    svg.append(...edges, ...nodes);

    function edge(x1, y1, x2, y2, key) {
      const path = document.createElementNS(ns, "path");
      const middle = (x1 + x2) / 2;
      const start = y1 + height / 2, end = y2 + height / 2;
      path.setAttribute("d", `M ${x1} ${start} C ${middle} ${start}, ${middle} ${end}, ${x2} ${end}`);
      path.setAttribute("class", "relation-edge");
      path.dataset.edge = key;
      return path;
    }
    function node(x, y, kind, label, title, detail, key) {
      const box = document.createElementNS(ns, "foreignObject");
      for (const [attribute, value] of Object.entries({x, y, width, height})) box.setAttribute(attribute, value);
      const button = document.createElement("button");
      button.type = "button";
      button.className = "relation-node " + kind;
      button.dataset.edge = key;
      button.title = title + " · " + detail;
      for (const [tag, content] of [["span", label], ["strong", title], ["small", detail]]) {
        const line = document.createElement(tag);
        line.textContent = content;
        button.append(line);
      }
      button.addEventListener("mouseenter", () => highlightEdge(key));
      button.addEventListener("mouseleave", () => highlightEdge(""));
      button.addEventListener("focus", () => highlightEdge(key));
      button.addEventListener("blur", () => highlightEdge(""));
      button.addEventListener("click", () => openRecord(key));
      box.append(button);
      return box;
    }
  }
  function sourceClass(source) {
    if (source === "static_fellow_snapshot") return "source-snapshot";
    if (source === "official_homepage") return "source-homepage";
    return "source-metric";
  }
  function highlightEdge(key) {
    document.querySelectorAll(".relation-edge").forEach((edge) => edge.classList.toggle("active", !!key && edge.dataset.edge === key));
    document.querySelectorAll(".relation-node").forEach((node) =>
      node.classList.toggle("active", !!key && node.dataset.edge === key));
  }
  function filterRecords() {
    const query = $("#evidence-search").value.toLocaleLowerCase();
    const category = $("#category-filter").value, source = $("#source-filter").value, tier = $("#tier-filter").value;
    let shown = 0;
    document.querySelectorAll(".evidence-row").forEach((row) => {
      const record = records.find((item) => item.evidence_id === row.dataset.eid);
      const text = [record.citing_title, record.decision_rationale, ...record.authors.map((a) => a.name),
        ...record.mentions.map((m) => m.verbatim_quote)].join(" ").toLocaleLowerCase();
      row.hidden = !((currentWork === "all" || record.target_work_id === currentWork)
        && (!category || record.citation_category === category) && (!source || record.independence === source)
        && (!tier || record.version_read.source_tier.startsWith(tier)) && (!query || text.includes(query)));
      if (!row.hidden) shown += 1;
    });
    $("#evidence-count").textContent = shown ? "显示 " + shown + " 篇" : "没有符合筛选条件的论文";
    document.querySelectorAll(".category-item").forEach((button) =>
      button.setAttribute("aria-pressed", String(button.dataset.category === category)));
  }
  const drawer = $("#ev-drawer");
  function closeDrawer() {
    drawer.classList.remove("open"); drawer.setAttribute("aria-hidden", "true"); $("#drawer-scrim").classList.remove("open");
  }
  function openRecord(evidenceId) {
    const record = records.find((item) => item.evidence_id === evidenceId);
    if (!record) return;
    const version = record.version_read || {}, tier = version.source_tier || "L4_none";
    const versions = record.merged_versions.map((item) => "<li>" + esc(item.source) + " · " + esc(item.version_label) +
      (item.url ? ' <a href="' + esc(item.url) + '" target="_blank" rel="noreferrer">原始版本</a>' : "") + "</li>").join("");
    const authors = record.notable_authors.length ? record.notable_authors.map((author) =>
      "<p><strong>" + esc(author.name) + " 所在团队</strong> · " + esc(author.author_role) + " · " + esc(author.affiliation || "机构未标注") + "</p>" +
      "<p>" + esc(author.honor_title) + " · " + esc(author.verification_source_type) + " · " + esc(author.verification_snippet) + "</p>" +
      (author.verification_url ? '<a href="' + esc(author.verification_url) + '" target="_blank" rel="noreferrer">核验来源</a>' : "")).join("") :
      "<p>本条未命中需要展示的高声望学者身份。</p>";
    const contexts = record.contexts.map((context) => {
      const mention = context.mention;
      return '<div class="quote-context"><span class="para-label">' + esc(mention.location_label) + " · " + esc(mention.section_title) +
        (mention.was_expanded ? " · T2 扩读" : "") + "</span>" +
        context.paragraphs.map((paragraph) => '<p class="para-label">' + esc(paragraph.para_idx) + " · " + esc(paragraph.section_title) +
          '</p><p>' + paragraph.highlight_html + "</p>").join("") +
        (context.paragraphs.length ? "" : "<p><mark>" + esc(mention.verbatim_quote) + "</mark></p>") + "</div>";
    }).join("");
    const traceCards = record.traces.map((trace) => '<div class="trace-card"><strong>' + esc(trace.trigger_code) +
      "</strong><p>" + esc(trace.observed_gap) + "</p><p>" + esc(trace.action_taken) + " " + esc(trace.action_result) +
      '</p><p class="delta">' + esc(trace.conclusion_delta) + "</p></div>").join("");
    $("#drawer-content").innerHTML = '<span class="drawer-id">' + esc(record.evidence_id) + " / " + esc(record.target_work_id) +
      '</span><h2 class="drawer-title">' + esc(record.citing_title) + '</h2><div class="badge-row"><span class="badge">' +
      esc(categories[record.citation_category]) + '</span><span class="badge">' + esc(record.verification_status) +
      '</span><span class="badge">' + esc(record.independence) + '</span><span class="badge ' +
      (record.included_in_positive_impact ? "" : "negative") + '">' +
      (record.included_in_positive_impact ? "计入正向影响" : "不计入正向影响") +
      '</span></div><section class="drawer-block"><h3>文献与版本</h3><p>' + record.citing_year + " · " +
      esc(record.citing_venue || "刊物未标注") + " · " + esc(tier) + "</p><p>" + esc(version.version_label) + "</p>" +
      (version.read_url ? '<a href="' + esc(version.read_url) + '" target="_blank" rel="noreferrer">打开读取版本</a>' : "") +
      (versions ? "<ul>" + versions + "</ul>" : "") + '</section><section class="drawer-block"><h3>核查理由</h3><p>' +
      esc(record.decision_rationale) + '</p></section><section class="drawer-block"><h3>原文与邻接段落</h3>' +
      (contexts || (tier === "L4_none" ? "<p>未获取全文，本条按未知项归档。</p>" : "<p>没有可展示的原文短引。</p>")) +
      '</section><section class="drawer-block"><h3>学者身份与顺位</h3>' + authors +
      '</section><section class="drawer-block"><h3>自主决策与反事实</h3>' +
      (traceCards || "<p>本条没有关联的决策轨迹。</p>") + "</section>";
    drawer.classList.add("open"); drawer.setAttribute("aria-hidden", "false"); $("#drawer-scrim").classList.add("open");
  }
  document.querySelectorAll("[data-eid]").forEach((button) => button.addEventListener("click", () => openRecord(button.dataset.eid)));
  $("#drawer-close").addEventListener("click", closeDrawer); $("#drawer-scrim").addEventListener("click", closeDrawer);
  document.addEventListener("keydown", (event) => { if (event.key === "Escape") closeDrawer(); });
  $("#category-chart").addEventListener("click", (event) => {
    const button = event.target.closest(".category-item");
    if (!button) return;
    selectedCategory = selectedCategory === button.dataset.category ? "" : button.dataset.category;
    $("#category-filter").value = selectedCategory;
    filterRecords();
  });
  for (const id of ["evidence-search", "category-filter", "source-filter", "tier-filter"]) {
    $("#" + id).addEventListener("input", () => {
      selectedCategory = $("#category-filter").value;
      filterRecords();
    });
  }
  document.querySelectorAll(".work-tab").forEach((button) => button.addEventListener("click", () => {
    currentWork = button.dataset.work;
    document.querySelectorAll(".work-tab").forEach((tab) => tab.classList.toggle("active", tab === button));
    updateSummary(); drawFunnel(); drawCategories(); drawRelations(); filterRecords();
  }));
  updateSummary(); drawFunnel(); drawCategories(); drawRelations(); filterRecords();
})();
