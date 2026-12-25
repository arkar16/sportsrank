// Conference and weekly ranking pages opt in per table. Team histories and honors use the first table.
(() => {
  const collator = new Intl.Collator("en", { sensitivity: "base" });
  const initialized = new WeakSet();
  const textFields = new Set([
    "school", "team", "conference", "opponent conference", "best conference", "worst conference",
    "kind", "tournament champion", "runner-up", "status",
  ]);
  const yearFields = new Set(["season", "year", "academic year", "era"]);
  const conferenceRecordFields = new Set(["overall", "conf", "proj conf", "proj overall"]);
  const descendingFirst = new Set([
    ...yearFields, "cors rating", "cors", "record", "win %", "win_pct", "win rate", "win fraction", "final score",
    "teams", "mean cors", "median cors", "top 25", "avg margin", "best win (δ cors)",
    "rank change", "delta cors", "δ cors", "rating change", "average margin", "schedule strength",
    "moral record", "moral victories", "solid wins", "hollow wins",
  ]);

  function isConferenceRecord(field) {
    return field === "record" || conferenceRecordFields.has(field) || field.endsWith(" record");
  }

  function key(cell, field, conferenceTable) {
    const attr = cell?.getAttribute?.("data-sort-value");
    const raw = attr !== undefined && attr !== null ? attr : (cell?.textContent ?? "");
    const text = raw.trim();
    if (!text || text === "—" || text === "–" || text === "--") return null;
    if (textFields.has(field)) return text;
    if (conferenceTable && isConferenceRecord(field)) {
      const parts = /^(\d+(?:\.\d+)?)\s*[-–]\s*(\d+(?:\.\d+)?)(?:\s*[-–]\s*(\d+))?$/.exec(text);
      if (!parts) return null;
      const wins = Number(parts[1]);
      const losses = Number(parts[2]);
      const ties = Number(parts[3] ?? 0);
      const games = wins + losses + ties;
      return [games ? (wins + ties / 2) / games : -1, wins, -losses];
    }
    if (field === "record") {
      const parts = /^(\d+)\s*[-–]\s*(\d+)(?:\s*[-–]\s*(\d+))?$/.exec(text);
      return parts ? [Number(parts[1]), -Number(parts[2]), Number(parts[3] ?? 0)] : null;
    }
    if (field === "final score") {
      const parts = /^(\d+)\s*[-–]\s*(\d+)(?:\s*\(\d*OT\))?$/.exec(text);
      return parts ? [Number(parts[1]), Number(parts[2])] : null;
    }
    if (yearFields.has(field)) {
      const year = /^(\d{4})(?:s|\s*[-–]\s*\d{2})?(?:\s*\(.*\))?$/.exec(text);
      return year ? Number(year[1]) : null;
    }
    if (field === "as of") {
      if (/^preseason$/i.test(text)) return -1;
      if (/^final$/i.test(text)) return 1e9;
      const week = /^(?:through\s+)?week\s+(\d+)$/i.exec(text);
      return week ? Number(week[1]) : null;
    }
    const normalized = text
      .replace(/\u2212/g, "-")
      .replace(/^([+-]?\d{1,3}(?:,\d{3})+(?:\.\d+)?%?)$/, s => s.replace(/,/g, ""));
    if (conferenceTable) {
      const value = Number(normalized.replace(/^#(?=\d)/, "").replace(/(?<=\d)%$/, ""));
      if (!Number.isFinite(value)) return null;
      const result = normalized.endsWith("%") ? value / 100 : value;
      return result === 0 ? 0 : result;
    }
    if (!/^[+-]?(?:\d+\.?\d*|\.\d+)$/.test(normalized)) return null;
    const value = Number(normalized);
    if (!Number.isFinite(value)) return null;
    return value === 0 ? 0 : value;
  }

  function compare(left, right, field) {
    if (textFields.has(field)) return collator.compare(left, right);
    if (Array.isArray(left)) {
      return left[0] - right[0] || left[1] - right[1] || (left[2] ?? 0) - (right[2] ?? 0);
    }
    return left - right;
  }

  function enable(table, mode = "history") {
    if (!table || table.getAttribute?.("data-sort-init") === "1" || initialized.has(table)) return;
    initialized.add(table);
    table.setAttribute?.("data-sort-init", "1");
    const conferenceTable = mode === "conference" || mode === true;
    const headerRow = table?.tHead?.rows[0];
    const body = table?.tBodies[0];
    if (!headerRow || !body?.rows.length) return;
    const rows = Array.from(body.rows);
    let activeHeader;
    let ascending = true;
    let foundYearHeader = false;

    function setSort(header, direction) {
      activeHeader?.removeAttribute("aria-sort");
      activeHeader = header;
      ascending = direction;
      header.setAttribute("aria-sort", ascending ? "ascending" : "descending");
    }

    Array.from(headerRow.cells).forEach((header, column) => {
      if (header.hasAttribute?.("data-unsortable") || (header.getAttribute?.("data-unsortable") ?? null) !== null) {
        return;
      }
      const rawField = header.getAttribute?.("data-sort-field") ?? header.textContent ?? "";
      const field = rawField.trim().toLowerCase();
      const keys = rows.map(row => key(row.cells[column], field, conferenceTable));
      const button = document.createElement("button");
      button.type = "button";
      button.className = "sort-column";
      if ((header.getAttribute?.("data-sr-field") ?? null) !== null) {
        button.textContent = header.getAttribute("aria-label") || header.textContent.trim();
      } else {
        const ariaLabel = header.getAttribute?.("aria-label");
        if (ariaLabel) {
          button.setAttribute("aria-label", ariaLabel);
          header.removeAttribute?.("aria-label");
        }
        const label = document.createElement("span");
        label.className = "sort-label";
        const nodes = header.childNodes
          ? Array.from(header.childNodes)
          : Array.isArray(header.children)
            ? [...header.children]
            : [(header.textContent ?? "").trim()];
        for (const node of nodes) label.append(node);
        button.append(label);
      }

      const indicator = document.createElement("span");
      indicator.className = "sort-indicator";
      indicator.setAttribute("aria-hidden", "true");
      button.append(indicator);

      header.scope = "col";
      header.classList.add("sortable-column");
      header.replaceChildren(button);

      const existingSort = header.getAttribute?.("aria-sort");
      if (existingSort === "ascending" || existingSort === "descending") {
        setSort(header, existingSort === "ascending");
      } else if (mode !== "rankings" && !foundYearHeader && yearFields.has(field)) {
        foundYearHeader = true;
        const hasTrailingOnlyNulls = !keys.some((value, i) => value !== null && i > 0 && keys[i - 1] === null);
        const years = keys.filter(value => value !== null);
        const first = years[0];
        const last = years.at(-1);
        if (hasTrailingOnlyNulls && first < last && years.every((year, i) => i === 0 || year >= years[i - 1])) {
          setSort(header, true);
        } else if (hasTrailingOnlyNulls && first > last && years.every((year, i) => i === 0 || year <= years[i - 1])) {
          setSort(header, false);
        }
      }

      button.addEventListener("click", () => {
        const defaultsToDescending = descendingFirst.has(field) || (conferenceTable && isConferenceRecord(field));
        setSort(header, header === activeHeader ? !ascending : !defaultsToDescending);
        // Start in the archive order each time so equal keys keep that order.
        const order = rows.map((_, index) => index);
        order.sort((i, j) => {
          const left = keys[i];
          const right = keys[j];
          if (left === null || right === null) {
            return Number(left === null) - Number(right === null) || i - j;
          }
          return (ascending ? 1 : -1) * compare(left, right, field) || i - j;
        });
        for (const index of order) body.append(rows[index]);
      });
    });
  }

  const tables = document.querySelectorAll?.("main table[data-sortable]");
  if (tables?.length) {
    tables.forEach(table => {
      const sortMode = (table.getAttribute?.("data-sortable") || "").trim().toLowerCase();
      enable(table, sortMode === "rankings" ? "rankings" : "conference");
    });
  } else {
    enable(document.querySelector?.("main table"), "history");
  }
})();
