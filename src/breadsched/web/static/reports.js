// Reports: report breadlets, their options, and a document drawn from report_document_json.

// One block of a breadlet's document. A chart's exact values are the table block
// after it, so a chart is drawn without its own table. With onLink, a card or row
// that links somewhere opens it, and an actions block is a row of buttons; a table
// with a key sorts by its column headers. With chooseColumns, such a table shows the
// columns the person arranged for its key, in their order (core.js arrangedColumns);
// otherwise a table shows the columns it shows at first.
function documentBlock(block, { onLink = null, chooseColumns = false } = {}) {
  const follow = (link) => () => onLink && onLink(link);
  if (block.type === "heading") return el("h2", {}, block.text);
  if (block.type === "paragraph") {
    if (block.bullet) return el("ul", {}, el("li", {}, block.text));
    return el("p", { class: block.warning ? "note neg" : "note" }, block.text);
  }
  if (block.type === "cards") {
    return el("div", { class: "cards" }, ...block.items.map((card) => {
      const body = [el("div", { class: "label" }, card.label),
        el("div", { class: card.alarm ? "value neg" : "value" }, card.value)];
      return card.link && onLink
        ? el("button", { type: "button", class: "card card-link", onclick: follow(card.link),
          title: `Open ${card.label}` }, ...body)
        : el("div", { class: "card" }, ...body);
    }));
  }
  if (block.type === "actions") {
    return el("div", { class: "toolbar" }, ...block.items.map((item) =>
      el("button", { class: "action", type: "button", onclick: follow(item.link) }, item.label)));
  }
  if (block.type === "chart") {
    const figure = modelChart(block.model, { withTable: false });
    // Kept so the Dashboard can draw it again to fit its tile (fitCharts).
    if (figure) figure.chartModel = block.model;
    return figure;
  }
  if (!block.rows.length) return el("p", { class: "note" }, block.empty);
  const arranged = block.key && chooseColumns;
  const shown = arranged ? arrangedColumns(block.key, block.columns)
    : block.columns.map((_c, index) => index).filter((index) => block.columns[index].shown !== false);
  const allShown = !arranged && shown.length === block.columns.length;
  const styles = { heading: "total-row", section: "total-row", total: "total-row", grand: "total-row" };
  const cellNode = (cell, index, row) => {
    const numeric = cell.numeric || (block.columns[index] && block.columns[index].numeric);
    const kind = numeric ? (cell.negative ? "num neg" : "num") : null;
    const attrs = { class: kind, title: cell.hint || null,
      colspan: cell.span > 1 ? cell.span : null,
      style: cell.indent ? `padding-left: ${0.5 + cell.indent}em` : null };
    const note = cell.note
      ? [cell.below ? el("br") : " ", el("span", { class: "note" }, cell.note)] : [];
    // A row that links somewhere opens it from its first cell.
    const text = index === 0 && row.link && onLink
      ? el("button", { type: "button", class: "link-button", onclick: follow(row.link) }, cell.text)
      : cell.text;
    return el("td", attrs, text, ...note);
  };
  // A table showing every column keeps its cells as they are (a cell may span
  // several); otherwise each shown column's cell, in the arranged order.
  const rowNode = (row) => el("tr", { class: styles[row.style] || null },
    ...(allShown ? row.cells.map((cell, index) => cellNode(cell, index, row))
      : shown.map((index) => row.cells[index] ? cellNode(row.cells[index], index, row) : el("td"))));
  const headers = shown.map((index) => ({ label: block.columns[index].label,
    num: block.columns[index].numeric }));
  const drawn = table(headers, block.rows.map(rowNode));
  if (block.key) {
    // Sortable: a header click orders the rows by that column (again reverses it).
    let sorted = { column: null, ascending: true };
    drawn.querySelectorAll("th").forEach((th, position) => {
      th.classList.add("sortable");
      th.tabIndex = 0;
      const sort = () => {
        const index = shown[position];
        sorted = { column: index, ascending: sorted.column === index ? !sorted.ascending : true };
        const value = (row) => {
          const cell = row.cells[index] || { text: "" };
          if (cell.sort !== null && cell.sort !== undefined) return cell.sort;
          const number = Number(String(cell.text).replaceAll(",", "").replace(/^\((.*)\)$/, "-$1"));
          return cell.numeric && !Number.isNaN(number) ? number : String(cell.text).toLowerCase();
        };
        const rows = [...block.rows].sort((a, b) => {
          const [x, y] = [value(a), value(b)];
          const order = typeof x === typeof y ? (x > y) - (x < y) : String(x).localeCompare(String(y));
          return sorted.ascending ? order : -order;
        });
        drawn.querySelector("tbody").replaceChildren(...rows.map(rowNode));
        drawn.querySelectorAll("th").forEach((other) => other.removeAttribute("aria-sort"));
        th.setAttribute("aria-sort", sorted.ascending ? "ascending" : "descending");
      };
      th.addEventListener("click", sort);
      th.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") { event.preventDefault(); sort(); }
      });
    });
    drawn.dataset.table = block.key;
  }
  return drawn;
}

function renderDocument(doc, { titled = true, onLink = null, chooseColumns = false } = {}) {
  const parts = titled
    ? [el("h2", { class: "document-title" }, doc.title),
      doc.subtitle ? el("p", { class: "note" }, doc.subtitle) : null]
    : [];
  for (const section of doc.sections) {
    for (const block of section.blocks) parts.push(documentBlock(block, { onLink, chooseColumns }));
  }
  return el("div", { class: "breadlet-document", "data-kind": doc.kind }, ...parts);
}

// Whether a question is asked, given the answers before it: as BreadletOption.shown
// decides on the server, which ignores the answer to a question not asked.
function optionShown(option, byKey, values, shown) {
  if (!option.shown_if) return true;
  const { key, values: wanted } = option.shown_if;
  const earlier = byKey[key];
  if (!earlier || !shown[key]) return false;
  const value = values[key];
  if (earlier.kind === "choices") return value.split(",").some((item) => wanted.includes(item));
  if (earlier.kind === "flag") return wanted.includes(value === "true" ? "yes" : "no");
  if (earlier.kind === "integer") {
    return value !== "" && Number(value) >= Math.min(...wanted.map(Number));
  }
  return wanted.includes(value);
}

// The options form a breadlet declares (gen/plug/_breadlets.BreadletOption). A
// question asked only after an earlier answer (shown_if) hides until then; each
// field carries its option's page, for a setup breadlet's guide.
function breadletOptions(breadlet) {
  const inputs = {};
  const byKey = Object.fromEntries(breadlet.options.map((option) => [option.key, option]));
  const fields = breadlet.options.map((option) => {
    let input;
    if (option.kind === "choice") {
      input = el("select", {}, ...option.choices.map(([value, label]) =>
        el("option", { value, selected: value === option.default ? "selected" : null }, label)));
    } else if (option.kind === "choices") {
      const chosen = String(option.default).split(",").map((item) => item.trim());
      input = el("span", { class: "choices", role: "group", "aria-label": option.label },
        ...option.choices.map(([value, label]) => el("label", {},
          el("input", { type: "checkbox", value,
            checked: chosen.includes(value) ? "checked" : null }), ` ${label}`)));
    } else if (option.kind === "flag") {
      input = el("input", { type: "checkbox" });
      input.checked = ["true", "yes", "1", "on"].includes(String(option.default).toLowerCase());
    } else {
      const type = { date: "date", integer: "number" }[option.kind] || "text";
      input = el("input", { type, value: option.default, min: option.minimum,
        max: option.maximum, placeholder: option.help || null,
        inputmode: option.kind === "money" || option.kind === "percent" ? "decimal" : null });
    }
    input.name = option.key;
    inputs[option.key] = input;
    return el("label", { title: option.help || null, "data-key": option.key,
      "data-page": option.page || null }, `${option.label} `, input);
  });
  const value = (input) => {
    if (input.classList && input.classList.contains("choices")) {
      return [...input.querySelectorAll("input:checked")].map((box) => box.value).join(",");
    }
    return input.type === "checkbox" ? String(input.checked) : input.value;
  };
  const values = () => Object.fromEntries(Object.entries(inputs).map(([key, input]) =>
    [key, value(input)]));
  // Shows each question only once the answers before it ask for it.
  const refresh = () => {
    const given = values();
    const shown = {};
    breadlet.options.forEach((option, index) => {
      shown[option.key] = optionShown(option, byKey, given, shown);
      fields[index].hidden = !shown[option.key];
    });
  };
  for (const input of Object.values(inputs)) {
    input.addEventListener("change", refresh);
    input.addEventListener("input", refresh);
  }
  refresh();
  return { fields, values, inputs, refresh };
}

async function runBreadlet(kind, id, values = {}) {
  const query = new URLSearchParams({ kind, id, ...values });
  return get(`/api/breadlet?${query}`);
}

// The interactive reports, listed before the report breadlets; a breadlet with the
// same key is the same report and is not listed twice. Each one either draws into
// the page (a section) or opens its own dialog over it.
const INTERACTIVE_REPORTS = [
  { id: "expense-explorer", name: "Expense Explorer",
    description: "Each category's plan and actual by period, its trend, and the merchants behind it",
    section: async (form) => expenseExplorerPanel(form) },
  { id: "budget-jars", name: "Budget Jars",
    description: "Each jar's fills, draws and level, by account and period",
    open: (form) => openBudgetJars(form.from, form.through, form.period) },
  { id: "net-worth", name: "Net Worth History",
    description: "What you own less what you owe at each period end, at market value",
    section: async () => netWorthHistory() },
  { id: "holdings", name: "Holdings and Cost Basis",
    description: "Each security holding's open lots and cost basis", open: () => openHoldings() },
  { id: "realized-gains", name: "Realized Gains",
    description: "Every sale with the lots it took, and yearly totals",
    open: () => openRealizedGains(null) },
  { id: "tax-year", name: "Tax Year",
    description: "One calendar year's gains, tax-relevant totals and income by source",
    open: () => openTaxYear(null) },
];

// This year's months ("2026-01"), from the book's first month (Plan bounds). The Plan
// opens these reports with its own range of months, so both use the same form.
async function reportRange() {
  const bounds = await get("/api/v1/plan/bounds");
  const today = new Date();
  const first = `${today.getFullYear()}-01`;
  const minimum = bounds.minimum.slice(0, 7);
  const from = first < minimum ? minimum : first;
  return { from, through: `${today.getFullYear()}-12`, period: "month" };
}

async function showReports() {
  const listed = await get("/api/breadlets?kind=report");
  const known = new Set(INTERACTIVE_REPORTS.map((item) => item.id));
  const reports = [...INTERACTIVE_REPORTS,
    ...listed.breadlets.filter((item) => !known.has(item.id))];
  const output = el("div", { class: "breadlet-output" });
  const controls = el("div", { class: "toolbar breadlet-options" });
  const picker = el("select", { "aria-label": "Report" }, ...reports.map((item) =>
    el("option", { value: item.id, selected: item.id === state.report ? "selected" : null },
      item.name)));
  const describe = el("p", { class: "note" });
  let run = async () => {};
  // Only the latest run may show its result: a slower one, of a report since left or of
  // an earlier range, must not replace it.
  let latest = 0;
  const show = async (load) => {
    const mine = ++latest;
    output.replaceChildren(el("p", { class: "note" }, "Running…"));
    try {
      const found = await load();
      if (mine === latest) output.replaceChildren(...(found ? [found] : []));
    } catch (error) { if (mine === latest) fail(error); }
  };
  const runButton = () => el("button", { class: "action primary", type: "button",
    onclick: () => run() }, "Run");
  const fail = (error) => output.replaceChildren(el("p", { class: "note neg" }, error.message));
  const choose = async () => {
    state.report = picker.value;
    const report = reports.find((item) => item.id === picker.value);
    describe.textContent = report.description;
    if (report.section || report.open) {
      // The interactive reports take a range where they have one, and keep their own controls.
      const range = state.reportRange || await reportRange();
      state.reportRange = range;
      const ranged = report.id === "expense-explorer" || report.id === "budget-jars";
      const fields = ranged ? [
        el("label", {}, "From ", el("input", { type: "month", name: "from", value: range.from })),
        el("label", {}, "Through ", el("input", { type: "month", name: "through", value: range.through })),
        el("label", {}, "Group by ", el("select", { name: "period" },
          ...[["month", "Month"], ["quarter", "Quarter"], ["year", "Year"]].map(([value, label]) =>
            el("option", { value, selected: value === range.period ? "selected" : null }, label)))),
      ] : [];
      const form = () => {
        if (!ranged) return {};
        const value = (name) => controls.querySelector(`[name=${name}]`).value;
        state.reportRange = { from: value("from"), through: value("through"),
          period: value("period"), scenario: state.reportRange?.scenario || null };
        return state.reportRange;
      };
      run = () => show(async () => {
        if (report.section) return report.section(form());
        await report.open(form());
        return null;
      });
      controls.replaceChildren(...fields, runButton());
      await run();
      return;
    }
    const form = breadletOptions(report);
    run = () => show(async () =>
      renderDocument((await runBreadlet("report", report.id, form.values())).document));
    controls.replaceChildren(...form.fields, runButton());
    await run();
  };
  picker.addEventListener("change", () => choose().catch(fail));
  const problems = listed.problems.map((item) =>
    el("p", { class: "note neg" }, `Add-on ${item.name} did not load: ${item.reason}`));
  const page = el("section", { class: "reports" },
    el("div", { class: "toolbar" }, el("label", {}, "Report ", picker)), describe, controls,
    ...problems, output, await breadletsPanel());
  choose().catch(fail);
  return page;
}

// Every breadlet and the added breadlet packages, to read: adding one runs its code
// as the computer account that runs BreadSched, so it is added on that computer
// (Preferences → Breadlets, or breadsched breadlets add), never from a browser.
async function breadletsPanel() {
  const listed = await get("/api/breadlets");
  const kinds = { importer:"Importer", exporter:"Exporter", report:"Report",
    dashboard:"Dashboard item", setup:"Setup guide" };
  return el("details", { class: "panel panel-pad-16 breadlets" },
    el("summary", {}, helpHeading("Breadlets", "breadlets")),
    el("p", { class: "note" }, "Breadlets add importers, exporters, reports, Dashboard "
      + "items, and setup guides. Add or remove a breadlet package on the computer that runs BreadSched: "
      + "Edit → Preferences → Breadlets there, or breadsched breadlets add."),
    el("h3", {}, "Added packages"),
    listed.packages.length
      ? el("ul", {}, ...listed.packages.map((item) => el("li", {},
        `${item.name} ${item.version}: ${item.breadlets.join(", ")}`)))
      : el("p", { class: "note" }, "None added."),
    table(["Breadlet", "Kind", "From"], listed.breadlets.map((item) =>
      [item.name, kinds[item.kind] || item.kind, item.source])));
}
