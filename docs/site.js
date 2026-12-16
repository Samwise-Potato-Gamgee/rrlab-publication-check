// Build the interactive page from the embedded report data.
(function () {
  "use strict";
  const data = JSON.parse(document.getElementById("page-data").textContent);
  const state = {
    countFilter: null,
    search: "",
    year: "",
    status: "",
    grade: "",
    reviewRun: data.agent.default_run || "",
    reviewFilter: "all",
    reviewDecisions: {},
  };
  const STORAGE_KEY = "rrlab_review_decisions_v2";

  // Escape text before placing it into HTML.
  function esc(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  // Return one element by id.
  function byId(id) {
    return document.getElementById(id);
  }

  // Return a safe http or https URL, or an empty string.
  function safeUrl(value) {
    const text = String(value || "").trim();
    if (!text) return "";
    try {
      const parsed = new URL(text, window.location.href);
      if (parsed.protocol === "http:" || parsed.protocol === "https:") return parsed.href;
    } catch (error) {
      return "";
    }
    return "";
  }

  // Return a link when the URL is safe, otherwise escaped text.
  function linkHtml(label, url) {
    const safe = safeUrl(url);
    if (!safe) return esc(label);
    return '<a href="' + esc(safe) + '" target="_blank" rel="noopener">' + esc(label) + "</a>";
  }

  // Return a coloured grade badge with plain text.
  function gradeBadge(grade, label) {
    const key = ["strong", "medium", "open"].includes(grade) ? grade : "open";
    return '<span class="grade grade-' + key + '">' + esc(label || key) + "</span>";
  }

  // Return a labelled paragraph only when the value is not empty.
  function lineHtml(label, value) {
    const text = String(value == null ? "" : value).trim();
    return text ? "<p><strong>" + esc(label) + ":</strong> " + esc(text) + "</p>" : "";
  }

  // Join non-empty metadata parts with semicolons.
  function metaParts(parts) {
    return parts.filter(function (part) { return String(part == null ? "" : part).trim(); }).join("; ");
  }

  // Render the short-result count buttons.
  function renderResult() {
    const defs = [
      { key: "all-lab", label: "lab papers", value: data.counts.lab_papers },
      { key: "found-simple", label: "found with simple import", value: data.counts.found_simple },
      { key: "found-full", label: "found with all rules", value: data.counts.found_full },
      { key: "missing", label: "missing", value: data.counts.missing },
      { key: "extra-confirmed", label: "extra papers", value: data.counts.extra_papers },
    ];
    const host = byId("count-buttons");
    host.innerHTML = "";
    defs.forEach(function (item) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "count-button";
      button.dataset.filter = item.key;
      let note = "";
      if (item.key === "extra-confirmed" && data.extra_versions > 0) {
        note = '<span class="count-note">' + esc(data.extra_versions) +
          " of them are other versions of papers on the lab list.</span>";
      }
      button.innerHTML = '<span class="count-number">' + esc(item.value) +
        "</span><span>" + esc(item.label) + "</span>" + note;
      button.addEventListener("click", function () {
        state.countFilter = item.key;
        state.search = "";
        state.year = "";
        state.status = "";
        state.grade = "";
        byId("paper-search").value = "";
        byId("filter-year").value = "";
        byId("filter-status").value = "";
        byId("filter-grade").value = "";
        document.querySelectorAll(".count-button").forEach(function (node) {
          node.classList.toggle("active", node.dataset.filter === item.key);
        });
        renderPapers();
        byId("papers").scrollIntoView({ behavior: "smooth", block: "start" });
      });
      host.appendChild(button);
    });
  }

  // Render a list of items with a title and a metadata line.
  function renderItemList(hostId, items, emptyText, metaFn) {
    const host = byId(hostId);
    if (!items.length) {
      host.innerHTML = '<p class="hint">' + esc(emptyText) + "</p>";
      return;
    }
    const list = document.createElement("ul");
    list.className = "item-list";
    items.forEach(function (item) {
      const li = document.createElement("li");
      li.innerHTML = '<div class="item-title">' + esc(item.title) +
        '</div><div class="item-meta">' + esc(metaFn(item)) + "</div>";
      list.appendChild(li);
    });
    host.innerHTML = "";
    host.appendChild(list);
  }

  // Return the currently selected review run record.
  function currentRun() {
    return (data.agent.runs || []).find(function (run) {
      return run.key === state.reviewRun;
    }) || null;
  }

  // Update the passed-on count for the currently selected review run.
  function updatePassedCount() {
    const run = currentRun();
    byId("passed-count").textContent = run ? String(run.passed_count) : "0";
  }

  // Render missing papers, open papers, passed count and name-check table.
  function renderLimits() {
    renderItemList("missing-list", data.missing, "No missing papers.", function (item) {
      return metaParts([item.year ? "Year " + item.year : "", item.reason ? "Reason: " + item.reason : ""]);
    });
    renderItemList("open-list", data.open_papers, "No papers graded open.", function (item) {
      return metaParts([item.year ? "Year " + item.year : "", item.reason]);
    });
    updatePassedCount();
    byId("open-passed-review").addEventListener("click", function () {
      state.reviewFilter = "passed";
      renderReview();
      byId("review").scrollIntoView({ behavior: "smooth", block: "start" });
    });
    const namesHost = byId("names-table");
    if (!data.names_to_check.length) {
      namesHost.innerHTML = '<p class="hint">No names to check.</p>';
      return;
    }
    let html = '<div class="table-wrap"><table><thead><tr><th>Paper</th><th>Name at the publisher</th><th>Raw name in OpenAlex</th><th>Linked author record</th></tr></thead><tbody>';
    data.names_to_check.forEach(function (item) {
      html += "<tr><td>" + esc(item.paper) + "</td><td>" + esc(item.publisher) +
        "</td><td>" + esc(item.openalex) + "</td><td>" + esc(item.linked) + "</td></tr>";
    });
    namesHost.innerHTML = html + "</tbody></table></div>";
  }

  // Break long chart labels into complete lines instead of cutting them.
  function wrapLabel(value, width) {
    const words = String(value || "").split(/\s+/);
    const lines = [];
    let line = "";
    words.forEach(function (word) {
      if (!word) return;
      if (line && (line + " " + word).length > width) {
        lines.push(line);
        line = word;
      } else {
        line = line ? line + " " + word : word;
      }
    });
    if (line) lines.push(line);
    return lines.length ? lines.join("\n") : String(value || "");
  }

  // Render the year, institution and topic charts.
  function initCharts() {
    if (!window.echarts) return;
    const colors = ["#245a52", "#8a2f2f", "#7a5a12"];
    const yearsEl = byId("chart-years");
    const yearsChart = window.echarts.init(yearsEl);
    yearsChart.setOption({
      color: colors,
      tooltip: { trigger: "axis" },
      legend: { bottom: 0 },
      grid: { left: 45, right: 15, top: 20, bottom: 55 },
      xAxis: { type: "category", data: data.charts.years.map(function (item) { return String(item.year); }) },
      yAxis: { type: "value", minInterval: 1 },
      series: [
        { name: "found", type: "bar", data: data.charts.years.map(function (item) { return item.found; }) },
        { name: "missing", type: "bar", data: data.charts.years.map(function (item) { return item.missing; }) },
        { name: "confirmed extra", type: "bar", data: data.charts.years.map(function (item) { return item.extra; }) },
      ],
    });

    // Build a horizontal bar chart with complete wrapped labels.
    function barOption(items, color) {
      return {
        color: [color],
        tooltip: { trigger: "axis", axisPointer: { type: "shadow" } },
        grid: { left: 150, right: 15, top: 10, bottom: 20, containLabel: false },
        xAxis: { type: "value", minInterval: 1 },
        yAxis: {
          type: "category",
          inverse: true,
          data: items.map(function (item) { return item.name; }),
          axisLabel: {
            interval: 0,
            width: 138,
            overflow: "break",
            formatter: function (value) { return wrapLabel(value, 24); },
            fontSize: 11,
            lineHeight: 14,
          },
        },
        series: [{ type: "bar", data: items.map(function (item) { return item.count; }), barMaxWidth: 24 }],
      };
    }

    function makeBarChart(elementId, items, color) {
      const element = byId(elementId);
      element.style.height = Math.max(220, items.length * 48 + 40) + "px";
      const chart = window.echarts.init(element);
      chart.setOption(barOption(items, color));
      return chart;
    }

    const instChart = makeBarChart("chart-institutions", data.charts.institutions, "#245a52");
    const topicChart = makeBarChart("chart-topics", data.charts.topics, "#7a5a12");
    window.addEventListener("resize", function () {
      yearsChart.resize();
      instChart.resize();
      topicChart.resize();
    });
  }

  // Check whether a paper matches the active count button.
  function matchesCount(paper, key) {
    if (!key) return true;
    if (key === "all-lab") return paper.source === "lab";
    if (key === "found-simple") return paper.source === "lab" && paper.simple_found;
    if (key === "found-full") return paper.source === "lab" && paper.full_found;
    if (key === "missing") return paper.source === "lab" && !paper.full_found;
    if (key === "extra-confirmed") return paper.source === "extra";
    return true;
  }

  // Build the notes and authors block for an opened paper row.
  function noteList(paper) {
    const boxes = [];
    if (paper.notes && paper.notes.length) {
      boxes.push("<div><h4>Notes</h4><ul>" + paper.notes.map(function (note) {
        return "<li>" + esc(note) + "</li>";
      }).join("") + "</ul></div>");
    }
    if (paper.authors && paper.authors.length) {
      boxes.push("<div><h4>Authors</h4><p>" + esc(paper.authors.join("; ")) + "</p></div>");
    }
    return boxes.join("");
  }

  // Build the expanded details for one paper row.
  function detailHtml(paper) {
    const parts = [];
    if (paper.lab) {
      const labLink = paper.lab.link ? " " + linkHtml("Lab link", paper.lab.link) : "";
      parts.push("<div><h4>Lab list</h4>" +
        lineHtml("Title", paper.lab.title) + lineHtml("Year", paper.lab.year) +
        "<p><strong>Venue:</strong> " + esc(paper.lab.venue) + labLink + "</p></div>");
    }
    if (paper.openalex) {
      const oaLink = linkHtml("OpenAlex record", paper.openalex.url);
      parts.push("<div><h4>OpenAlex</h4>" +
        lineHtml("Title", paper.openalex.title) + lineHtml("Year", paper.openalex.year) +
        "<p><strong>Venue:</strong> " + esc(paper.openalex.venue) + " " + oaLink + "</p></div>");
    } else {
      parts.push("<div><h4>OpenAlex</h4><p>Not available.</p></div>");
    }
    if (paper.publisher && paper.publisher.found) {
      const sourceLabel = paper.publisher.source === "arxiv" ? "arXiv" : "Crossref";
      const pubLink = linkHtml(sourceLabel + " record", paper.publisher.url);
      parts.push("<div><h4>Publisher data (" + esc(sourceLabel) + ")</h4>" +
        lineHtml("Title", paper.publisher.title) +
        lineHtml("Years", (paper.publisher.years || []).join(", ")) +
        lineHtml("Authors", paper.publisher.authors) +
        "<p><strong>Venue:</strong> " + esc(paper.publisher.container) + " " + pubLink + "</p></div>");
    } else {
      parts.push("<div><h4>Publisher data</h4><p>Not found in publisher data.</p></div>");
    }
    const links = [];
    if (paper.doi) links.push(linkHtml("DOI", "https://doi.org/" + paper.doi));
    if (paper.openalex_url) links.push(linkHtml("OpenAlex", paper.openalex_url));
    if (paper.lab_link) links.push(linkHtml("Lab list", paper.lab_link));
    parts.push("<div><h4>Match and grade</h4>" +
      lineHtml("Rule", paper.rule_label) +
      "<p><strong>Grade:</strong> " + gradeBadge(paper.grade, paper.grade_label) + " " +
      esc(paper.grade_reason) + "</p><p><strong>Links:</strong> " + links.join(" ") + "</p></div>");
    parts.push(noteList(paper));
    return '<div class="detail-box">' + parts.join("") + "</div>";
  }

  // Return a plain description of the active paper filter.
  function activeFilterText() {
    const parts = [];
    if (state.countFilter) {
      const button = document.querySelector('.count-button[data-filter="' + state.countFilter + '"]');
      parts.push(button ? button.querySelector("span:nth-child(2)").textContent : state.countFilter);
    }
    if (state.search) parts.push("search: " + state.search);
    if (state.year) parts.push("year: " + state.year);
    if (state.status) parts.push("status: " + state.status);
    if (state.grade) parts.push("grade: " + state.grade);
    return parts.length ? "Active filter: " + parts.join(", ") : "No filter";
  }

  // Render the paper table from the active filters.
  function renderPapers() {
    const body = byId("papers-body");
    const search = state.search.trim().toLowerCase();
    const filtered = data.papers.filter(function (paper) {
      if (!matchesCount(paper, state.countFilter)) return false;
      if (state.year && String(paper.year) !== state.year && String(paper.lab_year) !== state.year) return false;
      if (state.status && paper.status !== state.status) return false;
      if (state.grade && paper.grade !== state.grade) return false;
      if (search) {
        const text = [paper.title, paper.first_author, paper.venue].join(" ").toLowerCase();
        if (!text.includes(search)) return false;
      }
      return true;
    });
    byId("active-filter").textContent = activeFilterText();
    byId("papers-count").textContent = "Showing " + filtered.length + " of " + data.papers.length + " papers.";
    body.innerHTML = "";
    filtered.forEach(function (paper, index) {
      const row = document.createElement("tr");
      row.className = "paper-row";
      row.dataset.index = String(index);
      const statusText = paper.status === "extra" ? (paper.confirmed_extra ? "Extra (confirmed)" : "Extra (not confirmed)") : paper.status_label;
      row.innerHTML =
        '<td><button type="button" class="open-details" aria-expanded="false">' + esc(paper.title) + "</button></td>" +
        "<td>" + esc(paper.year || paper.lab_year || "") + "</td>" +
        "<td>" + esc(statusText) + "</td>" +
        "<td>" + gradeBadge(paper.grade, paper.grade_label) + "</td>" +
        "<td>" + esc(paper.first_author) + "</td>";
      const button = row.querySelector(".open-details");
      const detailRow = document.createElement("tr");
      detailRow.className = "detail-row";
      detailRow.id = "detail-row-" + index;
      detailRow.hidden = true;
      const detailCell = document.createElement("td");
      detailCell.colSpan = 5;
      detailCell.innerHTML = detailHtml(paper);
      detailRow.appendChild(detailCell);
      body.appendChild(row);
      body.appendChild(detailRow);
      button.addEventListener("click", function () {
        const isOpen = detailRow.hidden;
        detailRow.hidden = !isOpen;
        button.setAttribute("aria-expanded", isOpen ? "true" : "false");
      });
    });
  }

  // Clear all paper filters and show every paper.
  function clearPaperFilters() {
    state.countFilter = null;
    state.search = "";
    state.year = "";
    state.status = "";
    state.grade = "";
    byId("paper-search").value = "";
    byId("filter-year").value = "";
    byId("filter-status").value = "";
    byId("filter-grade").value = "";
    document.querySelectorAll(".count-button").forEach(function (node) {
      node.classList.remove("active");
    });
    renderPapers();
  }

  // Load review decisions from local storage.
  function loadDecisions() {
    try {
      const raw = window.localStorage.getItem(STORAGE_KEY);
      state.reviewDecisions = raw ? JSON.parse(raw) : {};
    } catch (error) {
      state.reviewDecisions = {};
    }
    if (!state.reviewDecisions || typeof state.reviewDecisions !== "object") state.reviewDecisions = {};
  }

  // Save all run-separated review decisions to local storage.
  function saveDecisions() {
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(state.reviewDecisions));
    } catch (error) {
      return;
    }
  }

  // Return the saved decision record for one run and case.
  function decisionFor(runKey, caseId) {
    const byRun = state.reviewDecisions[runKey] || {};
    return byRun[caseId] || {};
  }

  // Store one decision for the selected run and case.
  function setDecision(runKey, caseId, decision, comment) {
    if (!state.reviewDecisions[runKey]) state.reviewDecisions[runKey] = {};
    state.reviewDecisions[runKey][caseId] = { decision: decision, comment: comment };
    saveDecisions();
  }

  // Format one CSV cell with quotes.
  function csvCell(value) {
    return '"' + String(value == null ? "" : value).replace(/"/g, '""') + '"';
  }

  // Export the selected run's review decisions as a CSV file.
  function exportReview() {
    const run = currentRun();
    if (!run) return;
    const lines = ["run,case_id,title,problem,agent_verdict,decision,comment"];
    run.review.forEach(function (item) {
      const decision = decisionFor(run.key, item.case_id);
      lines.push([
        run.key, item.case_id, item.title, item.problem, item.answer,
        decision.decision ? decisionLabel(decision.decision) : "", decision.comment || "",
      ].map(csvCell).join(","));
    });
    const blob = new Blob([lines.join("\n") + "\n"], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = "review_decisions.csv";
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    window.setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
  }

  // Return the readable label for a stored review decision.
  function decisionLabel(value) {
    return { approve: "Approved", send_back: "Sent back" }[value] || value;
  }

  // Update the saved-decision text on one review card.
  function updateDecisionLabel(card, runKey, caseId) {
    const label = card.querySelector(".review-decision");
    const decision = decisionFor(runKey, caseId);
    label.textContent = decision.decision
      ? "Saved: " + decisionLabel(decision.decision) + (decision.comment ? " — " + decision.comment : "")
      : "No decision saved.";
  }

  // Build the review run selector and filter controls.
  function renderReviewControls() {
    const run = currentRun();
    const runs = data.agent.runs || [];
    let html = '<div class="review-toolbar">';
    html += '<label>Run <select id="review-run">';
    runs.forEach(function (item) {
      const selected = item.key === state.reviewRun ? " selected" : "";
      html += '<option value="' + esc(item.key) + '"' + selected + ">" + esc(item.label) +
        " (" + esc(item.quality.real.right) + " right on real cases)</option>";
    });
    html += "</select></label>";
    const filters = [
      ["all", "All"], ["right", "Right"], ["wrong", "Wrong"], ["passed", "Passed on"],
    ];
    html += '<div class="review-filters" role="group" aria-label="Review filter">';
    filters.forEach(function (pair) {
      const active = state.reviewFilter === pair[0] ? " active" : "";
      html += '<button type="button" class="review-filter' + active +
        '" data-filter="' + pair[0] + '">' + esc(pair[1]) + "</button>";
    });
    html += "</div>";
    html += '<button type="button" id="export-review">Export decisions as CSV</button>';
    html += "</div>";
    html += '<p id="review-active-filter" class="hint"></p>';
    if (runs.length) {
      const defaultRun = runs.find(function (item) { return item.key === data.agent.default_run; });
      byId("review-default-note").textContent = defaultRun
        ? "Default run: " + defaultRun.label + " (the run with the most right answers on real cases)."
        : "";
      if (run && state.reviewRun === data.agent.default_run) {
        byId("review-default-note").textContent += " Showing: " + run.label + ".";
      }
    }
    byId("review-controls").innerHTML = html;
    byId("review-run").addEventListener("change", function (event) {
      state.reviewRun = event.target.value;
      state.reviewFilter = "all";
      updatePassedCount();
      renderReview();
    });
    document.querySelectorAll(".review-filter").forEach(function (node) {
      node.addEventListener("click", function () {
        state.reviewFilter = node.dataset.filter;
        renderReview();
      });
    });
    byId("export-review").addEventListener("click", exportReview);
  }

  // Return the plain filter label for the review section.
  function reviewFilterLabel(value) {
    return { all: "All", right: "Right", wrong: "Wrong", passed: "Passed on" }[value] || "All";
  }

  // Render the review cards, run selector and saved decisions.
  function renderReview() {
    const host = byId("review-area");
    if (data.agent.unfinished) {
      host.innerHTML = '<p class="notice">Main runs are not finished yet.</p>';
      byId("review-controls").innerHTML = "";
      return;
    }
    renderReviewControls();
    const run = currentRun();
    if (!run) {
      host.innerHTML = '<p class="notice">No run available.</p>';
      return;
    }
    byId("review-active-filter").textContent = "Active filter: " + reviewFilterLabel(state.reviewFilter);
    host.innerHTML = "";
    const filtered = run.review.filter(function (item) {
      return state.reviewFilter === "all" || item.outcome === state.reviewFilter;
    });
    if (!filtered.length) {
      host.innerHTML = '<p class="hint">No cases in this filter.</p>';
      return;
    }
    filtered.forEach(function (item) {
      const card = document.createElement("details");
      card.className = "review-card";
      card.dataset.caseId = item.case_id;
      const facts = item.facts.length
        ? '<ul class="fact-list">' + item.facts.map(function (fact) {
          return "<li>[" + esc(fact.id) + "] " + esc(fact.text) + "</li>";
        }).join("") + "</ul>"
        : '<p class="hint">No cited facts available.</p>';
      const links = item.links.map(function (link) { return linkHtml(link.label, link.url); }).join(" ");
      const meta = metaParts([
        "Problem: " + item.problem,
        item.first_author ? "First author: " + item.first_author : "",
        item.lab_year ? "Lab year: " + item.lab_year : "",
        item.openalex_year ? "OpenAlex year: " + item.openalex_year : "",
        item.crossref_years ? "Crossref years: " + item.crossref_years : "",
        item.venue ? "Venue: " + item.venue : "",
      ]);
      const checkedMeta = metaParts([
        item.checked_sure ? "How sure: " + item.checked_sure : "",
        item.checked_comment ? "Comment: " + item.checked_comment : "",
        item.checked_proof ? "Proof: " + item.checked_proof : "",
      ]);
      card.innerHTML =
        '<summary><span class="review-title">' + esc(item.title) + "</span>" +
        '<span class="review-problem">' + esc(item.problem) + "</span>" +
        '<span class="review-verdict outcome-' + esc(item.outcome) + '">' +
        esc(item.answer) + " (" + esc(item.outcome_label) + ")</span></summary>" +
        '<div class="review-body">' +
        '<p class="review-meta">' + esc(meta) + "</p>" +
        (links ? '<p class="review-meta">Links: ' + links + "</p>" : "") +
        '<p><strong>Agent verdict:</strong> ' + esc(item.answer) + "</p>" +
        lineHtml("Agent reason", item.reason) +
        lineHtml("Note", item.note) +
        "<p><strong>Facts behind it:</strong></p>" + facts +
        '<p><strong>Reference answer:</strong> ' + esc(item.checked_answer) + "</p>" +
        (checkedMeta ? '<p class="review-meta">' + esc(checkedMeta) + "</p>" : "") +
        '<label class="review-meta">Comment<textarea class="review-comment"></textarea></label>' +
        '<div class="review-actions"><button type="button" class="approve">Approve</button>' +
        '<button type="button" class="send-back">Send back</button>' +
        '<span class="review-decision"></span></div></div>';
      host.appendChild(card);
      const saved = decisionFor(run.key, item.case_id);
      if (saved.comment) card.querySelector(".review-comment").value = saved.comment;
      updateDecisionLabel(card, run.key, item.case_id);
      card.querySelector(".approve").addEventListener("click", function () {
        const comment = card.querySelector(".review-comment").value;
        setDecision(run.key, item.case_id, "approve", comment);
        updateDecisionLabel(card, run.key, item.case_id);
      });
      card.querySelector(".send-back").addEventListener("click", function () {
        const comment = card.querySelector(".review-comment").value;
        setDecision(run.key, item.case_id, "send_back", comment);
        updateDecisionLabel(card, run.key, item.case_id);
      });
    });
  }

  // Format one quality table row for a run and group.
  function qualityRow(label, group) {
    const rightGiven = group.n ? Math.round(group.right_given * 100) + "%" : "";
    return "<tr><td>" + esc(label) + "</td><td>" + esc(group.right) +
      "</td><td>" + esc(group.wrong) + "</td><td>" + esc(group.passed) +
      "</td><td>" + esc(rightGiven) + "</td><td>" + esc(group.seconds.toFixed(2)) +
      "</td><td>$" + esc(Number(group.cost || 0).toFixed(4)) + "</td></tr>";
  }

  // Render the quality table, wrong answers and run summaries.
  function renderQuality() {
    const host = byId("quality-area");
    if (data.agent.unfinished) {
      host.innerHTML = '<p class="notice">Main runs are not finished yet.</p>';
      return;
    }
    let html = '<div class="table-wrap"><table><thead><tr><th>Run</th><th>Right</th><th>Wrong</th>' +
      "<th>Passed on</th><th>Right among given answers</th><th>Seconds per case</th><th>Cost</th></tr></thead><tbody>";
    ["real", "trap"].forEach(function (source) {
      const groupName = source === "real" ? "Real cases" : "Trap cases";
      html += '<tr class="group-row"><th colspan="7">' + esc(groupName) + "</th></tr>";
      (data.agent.runs || []).forEach(function (run) {
        html += qualityRow(run.label, run.quality[source]);
      });
      html += qualityRow("Simple comparison", run_simple(source));
    });
    html += "</tbody></table></div>";
    const deepseek = (data.agent.runs || []).find(function (run) { return run.key === "deepseek-flash_v2"; });
    if (deepseek) {
      html += '<p class="hint">DeepSeek returned model ' + esc(deepseek.returned_model || "unknown") +
        "; input tokens " + esc(deepseek.prompt_tokens) + ", output tokens " +
        esc(deepseek.completion_tokens) + ", cost $" + esc(Number(deepseek.meta_cost || 0).toFixed(4)) +
        " as an upper limit.</p>";
    }
    html += "<p>In the first run the agent made too few lookups and never opened the lab list, so many answers were stopped by the evidence check. " +
      "The second runs came after the first result was known, so they are not a blind test. " +
      "The local model sends nothing out, while DeepSeek received public paper data only. " +
      "Small counts mean single cases can change the result.</p>";
    (data.agent.runs || []).forEach(function (run) {
      const wrong = run.wrong_answers || [];
      html += '<details class="wrong-run"><summary>Wrong answers: ' + esc(run.label) +
        " (" + wrong.length + ")</summary>";
      if (!wrong.length) {
        html += '<p class="hint">No wrong answers.</p>';
      } else {
        html += '<div class="table-wrap"><table><thead><tr><th>Group</th><th>Title</th><th>Problem</th>' +
          "<th>Agent answer</th><th>Reference answer</th><th>Agent reason</th></tr></thead><tbody>";
        wrong.forEach(function (item) {
          html += "<tr><td>" + esc(item.group) + "</td><td>" + esc(item.title) +
            "</td><td>" + esc(item.problem) + "</td><td>" + esc(item.answer) +
            "</td><td>" + esc(item.correct) + "</td><td>" + esc(item.reason) + "</td></tr>";
        });
        html += "</tbody></table></div>";
      }
      html += "</details>";
    });
    host.innerHTML = html;
  }

  // Return the simple-comparison quality data for one source group.
  function run_simple(source) {
    const run = (data.agent.runs || [])[0];
    return run ? run.quality[source + "_simple"] : { n: 0, right: 0, wrong: 0, passed: 0, right_given: 0, seconds: 0, cost: 0 };
  }

  // Render the test-proof table.
  function renderTests() {
    const host = byId("tests-area");
    if (!data.test_proof.length) {
      host.innerHTML = '<p class="hint">No test proof file.</p>';
      return;
    }
    let html = '<div class="table-wrap"><table><thead><tr><th>Bug</th><th>Test that should catch it</th><th>Caught</th><th>Other tests that also failed</th></tr></thead><tbody>';
    data.test_proof.forEach(function (item) {
      html += "<tr><td>" + esc(item.bug) + "</td><td>" + esc(item.test) +
        "</td><td>" + esc(item.caught) + "</td><td>" + esc(item.others) + "</td></tr>";
    });
    host.innerHTML = html + "</tbody></table></div>";
  }

  // Render the audit record table.
  function renderAudit() {
    const host = byId("audit-area");
    let html = '<div class="table-wrap"><table><thead><tr><th>Date</th><th>What</th><th>Why</th><th>Who</th></tr></thead><tbody>';
    data.audit.forEach(function (item) {
      html += "<tr><td>" + esc(item.date) + "</td><td>" + esc(item.what) +
        "</td><td>" + esc(item.why) + "</td><td>" + esc(item.who) + "</td></tr>";
    });
    host.innerHTML = html + "</tbody></table></div>";
  }

  byId("data-date").textContent = data.date;
  byId("chart-basis").textContent = data.charts.basis;
  loadDecisions();
  renderResult();
  renderLimits();
  renderPapers();
  initCharts();
  renderReview();
  renderQuality();
  renderTests();
  renderAudit();
  byId("paper-search").addEventListener("input", function (event) {
    state.countFilter = null;
    state.search = event.target.value;
    renderPapers();
  });
  byId("filter-year").addEventListener("change", function (event) {
    state.countFilter = null;
    state.year = event.target.value;
    renderPapers();
  });
  byId("filter-status").addEventListener("change", function (event) {
    state.countFilter = null;
    state.status = event.target.value;
    renderPapers();
  });
  byId("filter-grade").addEventListener("change", function (event) {
    state.countFilter = null;
    state.grade = event.target.value;
    renderPapers();
  });
  byId("show-all-papers").addEventListener("click", clearPaperFilters);
})();
