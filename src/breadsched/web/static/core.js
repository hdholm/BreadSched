// Page state, DOM and number helpers, and the authenticated JSON API calls.

// The navigation: a view on its own, or a named group of views shown as a menu.
const NAV_GROUPS = [
  ["Dashboard"],
  ["Ledger", ["Accounts", "Register", "Find", "Enter", "Import", "Rules"]],
  ["Schedule", ["Scheduled", "Payroll", "Review"]],
  ["Planning", ["Plan", "Projection", "Savings Goals"]],
  ["Reports"],
  ["Benefits", ["FSA Dashboard", "Reimbursable Expenses"]],
  ["Book", ["Setup Guide", "Account", "Verify", "Guide"]],
];
const VIEWS = NAV_GROUPS.flatMap(([name, views]) => views || [name]);
const launchParams = new URLSearchParams(window.location.search);
let current = VIEWS.includes(launchParams.get("view")) ? launchParams.get("view") : "Dashboard";
let state = {
  accounts: [], account: launchParams.get("account"), plan: null, review: null,
  planPrintDetail: false, expenseCategory: null, expenseIndex: 0, expenseSort: "actual",
  expenseRollover: false,
  scenarioManager: null, scenarioPeriod: null, scenarioEvent: null, scenarioDrawdown: null,
  // A page opened for one scenario ("Open in new tab") starts on it; "" is Base.
  projectionData: null, projectionHandle: launchParams.get("scenario"),
  projectionCompareHandle: null,
  // A Help button opens a page on the Guide at its workflow's heading.
  guideTopic: launchParams.get("help"),
  projectionComparison: null,
};
let historicalEstimateDialog = null;
let importReviewDialog = null;
let dueReviewDialog = null;

const el = (tag, attrs = {}, ...kids) => {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    // A boolean attribute is present when true and left out when false:
    // disabled="false" would still disable a button.
    else if (v === true) node.setAttribute(k, "");
    else if (v !== null && v !== undefined && v !== false) node.setAttribute(k, v);
  }
  for (const kid of kids.flat()) {
    if (kid === null || kid === undefined) continue;
    node.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  }
  return node;
};

const svgEl = (tag, attrs = {}, text = null) => {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(attrs)) node.setAttribute(name, String(value));
  if (text !== null) node.append(document.createTextNode(String(text)));
  return node;
};

const depthClass = (kind, depth) => {
  const bounded = Math.min(12, Math.max(0, Number(depth) || 0));
  return `${kind} ${kind}-${bounded}`;
};

// ``places``: a commodity's decimal places, as a fund's shares have more than 2.
const money = (value, places = 2) => {
  const n = Number(value);
  const text = Math.abs(n).toLocaleString(undefined, {
    minimumFractionDigits: places, maximumFractionDigits: places,
  });
  return n < 0 ? `(${text})` : text;
};
const signedMoney = (value) => {
  if (value === null || value === undefined) return "—";
  const rendered = money(value);
  return Number(value) > 0 ? `+${rendered}` : rendered;
};
// The Group by choices every report offers, as ReportingPeriod names them.
const GROUPINGS = [["week", "Week"], ["biweek", "Two weeks"], ["month", "Month"],
  ["quarter", "Quarter"], ["year", "Year"]];
const cls = (value) => (Number(value) < 0 ? "num neg" : "num");
// Valuation completeness (#236): a textual label beside a partial or withheld
// value, and an expandable list of what was left out and how to include it.
const completenessFlag = (coverage, prefix = "") => {
  if (!coverage || coverage.status === "complete") return null;
  return el("span", {
    class: `completeness-flag ${coverage.status}`,
    title: (coverage.detail || []).join("\n"),
  }, `${prefix}${coverage.label}`);
};
const completenessDetails = (coverage, what) => {
  if (!coverage || coverage.status === "complete") return null;
  return el("details", { class: `completeness-details ${coverage.status}` },
    el("summary", {}, `${what}: ${coverage.label}`),
    el("ul", {}, ...(coverage.detail || []).map((line) => el("li", {}, line))));
};

const params = new URLSearchParams(window.location.hash.slice(1));
const apiToken = params.get("token") || "";
// Only the page the server opens on its own computer is given the local token,
// which lets it name files there; a page reached through a proxy sends files instead.
const localToken = params.get("local") || "";
// The book this page uses, on a host that serves several. Unlike the
// tokens it is no secret, so it stays in the address and a reload keeps it.
let bookId = params.get("book") || "";
const keepBookInAddress = () => history.replaceState(null, "",
  window.location.pathname + window.location.search
  + (bookId ? `#${new URLSearchParams({ book: bookId })}` : ""));
if (params.has("token")) keepBookInAddress();
const apiHeaders = () => ({
  "X-BreadSched-Token": apiToken,
  ...(localToken ? { "X-BreadSched-Local": localToken } : {}),
  ...(bookId ? { "X-BreadSched-Book": bookId } : {}),
});
// The fragment that carries this page's tokens, and its book, to another of its pages.
const tokenFragment = (withBook = true) => new URLSearchParams({
  token: apiToken,
  ...(localToken ? { local: localToken } : {}),
  ...(withBook && bookId ? { book: bookId } : {}),
}).toString();
const browserNumberFormat = (() => {
  const decimal = new Intl.NumberFormat().formatToParts(1.1)
    .find((part) => part.type === "decimal")?.value;
  return decimal === "," ? "comma" : "dot";
})();

async function get(path) {
  const response = await fetch(path, { headers: apiHeaders() });
  if (!response.ok) throw new Error((await response.json()).error || response.statusText);
  return response.json();
}
async function post(path, body) {
  const response = await fetch(path, {
    method: "POST",
    headers: { ...apiHeaders(), "Content-Type": "application/json" },
    // The page's own routes read numbers in the browser's format; the book API
    // (/api/v1) takes exact typed fields and refuses any other.
    body: JSON.stringify(path.startsWith("/api/v1/") ? (body || {})
      : { number_format: browserNumberFormat, ...(body || {}) }),
  });
  const payload = await response.json();
  if (!response.ok) {
    const error = new Error(payload.error || response.statusText);
    error.code = payload.code;
    error.fields = payload.fields || [];
    throw error;
  }
  return payload;
}

// Who is signed in. A page opened by BreadSched on its own computer
// carries a token; any other signs in once and keeps a session cookie, which script
// cannot read. A temporary password is changed before anything else.
async function signedIn() {
  for (;;) {
    const response = await fetch("/api/v1/me", { headers: apiHeaders() });
    if (response.ok) {
      const me = await response.json();
      if (!me.must_change) return me;
      await accountForm("Choose your password", "Change password", [
        ["current", "Temporary password", "current-password"],
        ["new", "New password (10 characters or more)", "new-password"],
      ], (values) => post("/api/v1/me/password", values));
      continue;
    }
    let entered = null;
    await accountForm("Sign in to BreadSched", "Sign in", [
      ["name", "User name", "username"],
      ["password", "Password", "current-password"],
    ], async (values) => {
      try {
        await post("/api/v1/session", { ...values, device: navigator.platform || "Browser" });
      } catch (error) {
        // With two-step sign-in on, the right password is followed by the app's code.
        if (error.code !== "signin.code_required") throw error;
        entered = values;
      }
    });
    if (entered) {
      await accountForm("Enter your code", "Sign in", [
        ["code", "Code from your authenticator app, or a recovery code", "one-time-code"],
      ], (values) => post("/api/v1/session", {
        ...entered, ...values, device: navigator.platform || "Browser",
      }));
    }
  }
}

// Signed in, and with a book: the only one this person may use here, the one the
// address names, or the one they choose. Answers that book, and how
// many there were to choose from.
async function ready() {
  await signedIn();
  const { books } = await get("/api/v1/books");
  let chosen = books.find((book) => book.id === bookId);
  if (!chosen && books.length === 1) [chosen] = books;
  if (!chosen && !books.length) {
    document.getElementById("view").replaceChildren(el("p", { class: "note" },
      "No book here has been shared with you yet. Ask its owner to share it."));
    return new Promise(() => {});
  }
  if (!chosen) chosen = await chooseBook(books);
  bookId = chosen.id;
  keepBookInAddress();
  return { book: chosen, choices: books.length };
}

const ROLE_NAMES = { owner: "Owner", editor: "Editor", viewer: "Viewer", entry: "Entry only" };

function chooseBook(books) {
  return new Promise((resolve) => {
    document.getElementById("view").replaceChildren(el("section", { class: "book-choice" },
      el("h2", {}, "Choose a book"),
      el("ul", {}, ...books.map((book) => el("li", {},
        el("button", { type: "button", class: "action", onclick: () => resolve(book) },
          book.name),
        el("span", { class: "note" }, ` ${ROLE_NAMES[book.role] || book.role}`))))));
  });
}

// Back to the choice of book: the page reloads with its tokens but no book.
function otherBooks() {
  window.location.hash = tokenFragment(false);
  window.location.reload();
}

function accountForm(title, action, fields, submit) {
  return new Promise((resolve) => {
    const inputs = fields.map(([name, label, autocomplete]) => [label, el("input", {
      name, autocomplete, required: "required",
      type: name === "name" || name === "code" ? "text" : "password",
      autocapitalize: "none",
    })]);
    const problem = el("p", { class: "note neg", role: "alert" });
    const button = el("button", { type: "submit", class: "action" }, action);
    const form = el("form", { class: "account-form" },
      el("h2", {}, title),
      ...inputs.map(([label, input]) => el("label", {}, label, input)),
      problem, button);
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      button.disabled = true;
      problem.textContent = "";
      try {
        await submit(Object.fromEntries(inputs.map(([, input]) => [input.name, input.value])));
        resolve();
      } catch (error) {
        problem.textContent = error.message;
        button.disabled = false;
      }
    });
    document.getElementById("view").replaceChildren(form);
    inputs[0][1].focus();
  });
}

// Contextual help: open this workflow's section of the browser guide in another
// tab, so a form or dialog in progress here is kept.
const helpButton = (topic) => el("button", {
  class: "action help", type: "button", "data-help": topic,
  title: "Open the guide section for this page in a new tab",
  onclick: () => openInNewTab("Guide", { help: topic }),
}, "Help");
const helpHeading = (text, topic, attrs = {}) => el("div", { class: "help-heading" },
  el("h2", attrs, text), helpButton(topic));

function say(text, kind) {
  const box = document.getElementById("message");
  box.textContent = text;
  box.className = kind || "ok";
  setTimeout(() => box.classList.add("hidden"), 4000);
}

function table(headers, rows) {
  // Rows are <tr> elements or arrays of cell values; an array becomes one row whose
  // cells follow the header's numeric alignment.
  const body = rows.map((row) => Array.isArray(row)
    ? el("tr", {}, ...row.map((cell, index) =>
      el("td", { class: headers[index]?.num ? "num" : null }, cell)))
    : row);
  return el("div", { class: "panel" },
    el("table", {},
      el("thead", {}, el("tr", {}, headers.map((h) =>
        el("th", { class: h.num ? "num" : null }, h.label ?? h)))),
      el("tbody", {}, body)));
}

// The columns of a table the person arranges: which show and in what order, kept in
// this browser by the table's key (each person's own choice, never the book's, as the
// desktop keeps it in each user's settings). Like the desktop, a choice is kept by
// column label: the columns hidden of those shown at first, the columns shown of
// those hidden at first (a column's shown is false), and the order. The first column
// names the row: it always shows, first.
function columnChoice(key) {
  const read = (name) => {
    try { return JSON.parse(localStorage.getItem(name) || "null"); }
    catch (_error) { return null; }
  };
  const found = read(`breadsched.columns.${key}`);
  if (found && typeof found === "object" && !Array.isArray(found)) {
    return { hidden: found.hidden || [], shown: found.shown || [], order: found.order || [] };
  }
  // Kept by an earlier version, which only hid Dashboard columns.
  const hidden = read(`breadsched.dashboard.columns.${key}`);
  return { hidden: Array.isArray(hidden) ? hidden : [], shown: [], order: [] };
}

function saveColumnChoice(key, choice) {
  try { localStorage.setItem(`breadsched.columns.${key}`, JSON.stringify(choice)); }
  catch (_error) { /* private browsing: the choice lasts this page only */ }
}

// Every column's index in the order the person arranged ``key``'s columns.
function orderedColumns(key, columns) {
  const labels = columns.map((column) => column.label);
  const chosen = columnChoice(key).order
    .map((label) => labels.indexOf(label)).filter((index) => index > 0);
  const rest = labels.map((_label, index) => index)
    .filter((index) => index > 0 && !chosen.includes(index));
  return columns.length ? [0, ...new Set(chosen), ...rest] : [];
}

function columnShows(choice, column, index) {
  if (index === 0) return true;
  return column.shown === false
    ? choice.shown.includes(column.label) : !choice.hidden.includes(column.label);
}

// The indexes of the columns ``key`` shows, in order.
function arrangedColumns(key, columns) {
  const choice = columnChoice(key);
  return orderedColumns(key, columns)
    .filter((index) => columnShows(choice, columns[index], index));
}

// A list of ``key``'s columns to show, hide, and order: a check box and an earlier
// and a later button for each, as the desktop's column menu has. Each change is kept
// at once and ``onChange`` runs. Configure Dashboard holds one for each Dashboard
// table, and each table on the Scheduled page has one in its Columns menu.
function columnChooser(key, columns, onChange = () => {}) {
  const list = el("div", { class: "column-chooser" });
  const fill = () => {
    const choice = columnChoice(key);
    const order = orderedColumns(key, columns);
    list.replaceChildren(...order.map((index, position) => {
      const column = columns[index];
      const check = el("input", { type: "checkbox", name: `column-${key}-${index}`,
        checked: columnShows(choice, column, index) ? "checked" : null,
        disabled: index === 0 ? "disabled" : null,
        onchange: (event) => {
          // A column hidden at first is listed once shown; any other once hidden.
          const now = columnChoice(key);
          const field = column.shown === false ? "shown" : "hidden";
          const listed = column.shown === false ? event.target.checked : !event.target.checked;
          now[field] = now[field].filter((label) => label !== column.label);
          if (listed) now[field].push(column.label);
          saveColumnChoice(key, now);
          onChange();
        } });
      const move = (step) => {
        const target = position + step;
        if (position === 0 || target < 1 || target >= order.length) return;
        const moved = [...order];
        [moved[position], moved[target]] = [moved[target], moved[position]];
        const now = columnChoice(key);
        now.order = moved.map((item) => columns[item].label);
        saveColumnChoice(key, now);
        fill();
        onChange();
      };
      const arrow = (step, text, title) => el("button", { type: "button", class: "action",
        title, "aria-label": `${title}: ${column.label}`,
        disabled: position === 0 || position + step < 1 || position + step >= order.length
          ? "disabled" : null,
        onclick: () => move(step) }, text);
      return el("div", { class: "row column-choice" },
        el("label", { class: "check" }, check, ` ${column.label}`),
        arrow(-1, "↑", "Move earlier"), arrow(1, "↓", "Move later"));
    }));
  };
  fill();
  return list;
}

// A table of ``rows`` (each an array of a cell per column, in the columns' own order)
// showing ``key``'s arranged columns, with a Columns menu to choose them; ``rowAttrs``
// gives each row's attributes. ``extra`` is a last, unchosen column (a row's actions).
function arrangedTable(key, title, columns, rows, { rowAttrs = () => ({}), extra = null } = {}) {
  const slot = el("div");
  const draw = () => {
    const shown = arrangedColumns(key, columns);
    const headers = [...shown.map((index) => ({ label: columns[index].label,
      num: columns[index].numeric })), ...(extra !== null ? [extra] : [])];
    const body = rows.map((row, position) => el("tr", rowAttrs(position),
      ...shown.map((index) => el("td", { class: columns[index].numeric ? "num" : null },
        row.cells[index])),
      ...(extra !== null ? [el("td", {}, row.extra)] : [])));
    slot.replaceChildren(table(headers, body));
  };
  draw();
  const menu = el("details", { class: "column-menu" },
    el("summary", { title: `Choose ${title} columns` }, "Columns"),
    columnChooser(key, columns, draw));
  return el("div", { class: "arranged-table", "data-table": key },
    el("div", { class: "table-heading" }, el("h3", {}, title), menu), slot);
}

// An engine chart (gen/engine/chart_model) as grouped columns with a legend, each
// column's exact amount on hover, and the table of its values beside it. The scale
// and marks follow presentation.charts: round ticks including zero, columns at most
// 24 wide with a 2-unit gap, a rounded data end and a square foot on the baseline.
function chartTicks(low, high, count = 4) {
  low = Math.min(low, 0); high = Math.max(high, 0);
  if (low === high) high = low + 1;
  const raw = (high - low) / count;
  const magnitude = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * magnitude).find((s) => s >= raw);
  const ticks = [];
  for (let value = Math.floor(low / step) * step; value < high + step * 0.999; value += step) {
    ticks.push(Math.round(value * 1e10) / 1e10);
  }
  return ticks;
}

function columnPath(x, y, width, height, negative) {
  const r = Math.min(4, width / 2, height);
  if (negative) {
    return `M${x},${y}h${width}v${height - r}a${r},${r} 0 0 1 ${-r},${r}`
      + `h${-(width - 2 * r)}a${r},${r} 0 0 1 ${-r},${-r}z`;
  }
  return `M${x},${y + height}v${-(height - r)}a${r},${r} 0 0 1 ${r},${-r}`
    + `h${width - 2 * r}a${r},${r} 0 0 1 ${r},${r}v${height - r}z`;
}

function chartLabelIndices(count, most = 8) {
  if (count <= most) return [...Array(count).keys()];
  const stride = Math.ceil(count / most);
  const chosen = [];
  for (let index = 0; index < count; index += stride) chosen.push(index);
  if (chosen[chosen.length - 1] !== count - 1) {
    if (count - 1 - chosen[chosen.length - 1] < stride) chosen[chosen.length - 1] = count - 1;
    else chosen.push(count - 1);
  }
  return chosen;
}

function chartPlotted(model) {
  // Per category, each series' plotted value: money, or percent in a share chart.
  return model.categories.map((_category, index) => model.series.map((series) => {
    const value = series.values[index];
    if (value === null || Number(value) === 0) return null;
    if (model.kind !== "share") return Number(value);
    const total = model.totals ? model.totals[index] : null;
    return total === null || total === undefined || Number(total) <= 0
      ? null : 100 * Number(value) / Number(total);
  }));
}

function splitChart(model, { width = 900 } = {}) {
  // One bar of its parts, each named with its amount below, wrapping onto more rows
  // when narrow (presentation.charts.chart_split_layout).
  const whole = Number(model.totals && model.totals[0]);
  const parts = model.series.filter((series) => Number(series.values[0]) >= 0);
  if (!(whole > 0) || !parts.length) return null;
  const top = 4, bar = 26, currency = model.currency ? ` ${model.currency}` : "";
  const label = model.currency ? `${model.title} (${model.currency})` : model.title;
  const svg = svgEl("svg", { role: "img", "aria-label": label });
  const legend = svgEl("g", { class: "chart-legend" });
  let x = 0, legendX = 0, legendY = top + bar + 18;
  parts.forEach((series, index) => {
    const share = Number(series.values[0]) / whole, extent = width * share;
    const colour = `var(--series-${series.slot})`;
    const text = `${series.name}  ${money(series.values[0])}`;
    const rect = svgEl("rect", { x, y: top, height: bar, fill: colour,
      width: Math.max(extent - (index < parts.length - 1 ? 2 : 0), 1) });
    rect.append(svgEl("title", {}, `${text}${currency} (${(100 * share).toFixed(1)}%)`));
    if (extent > 0) svg.append(rect);
    x += extent;
    const wide = 18 + 7 * text.length + 14;
    if (legendX && legendX + wide > width) { legendX = 0; legendY += 20; }
    legend.append(svgEl("rect", { x: legendX, y: legendY - 10, width: 12, height: 12, rx: 2,
      fill: colour }));
    legend.append(svgEl("text", { x: legendX + 18, y: legendY }, text));
    legendX += wide;
  });
  svg.append(legend);
  svg.setAttribute("viewBox", `0 0 ${width} ${legendY + 8}`);
  // Its title is the heading above it, with the figure it explains.
  return el("figure", { class: "model-chart split-chart own-height", "data-key": model.key }, svg);
}

function rankedChart(model, { collapseTable = false, withTable = true, width = 900 } = {}) {
  // A named bar a row, with an upright mark for the second series
  // (presentation.charts.chart_ranked_layout).
  const [bars, marks] = model.series;
  const all = model.series.flatMap((series) => series.values).filter((value) => value !== null)
    .map(Number);
  const most = Math.max(0, ...all);
  if (!model.categories.length || !(most > 0)) return null;
  const text = (value) => value === null ? "—" : money(value);
  const left = Math.min(7 * Math.max(...model.categories.map((name) => name.length)) + 10,
    width * 0.36);
  const room = Math.floor((left - 10) / 7);
  const right = 7 * Math.max(...bars.values.map((value) => text(value).length)) + 14;
  const scale = Math.max(width - left - right, 1) / most;
  const height = 30 + 26 * model.categories.length + 4;
  const currency = model.currency ? ` ${model.currency}` : "";
  const label = model.currency ? `${model.title} (${model.currency})` : model.title;
  const svg = svgEl("svg", { viewBox: `0 0 ${width} ${height}`, role: "img", "aria-label": label });
  const legend = svgEl("g", { class: "chart-legend" });
  const colour = `var(--series-${bars.slot})`;
  legend.append(svgEl("rect", { x: 0, y: 8, width: 12, height: 12, rx: 2, fill: colour }),
    svgEl("text", { x: 18, y: 18 }, bars.name));
  if (marks) {
    const x = 36 + 7 * bars.name.length;
    legend.append(svgEl("rect", { x, y: 6, width: 3, height: 16, class: "chart-usual" }),
      svgEl("text", { x: x + 10, y: 18 }, marks.name));
  }
  svg.append(legend);
  model.categories.forEach((name, index) => {
    const y = 30 + 26 * index + 6, value = bars.values[index];
    const extent = Math.max(Number(value || 0) * scale, 0);
    const mark = marks && marks.values[index] !== null && Number(marks.values[index]) >= 0
      ? left + Number(marks.values[index]) * scale : null;
    const row = svgEl("g", { class: "chart-legend" });
    row.append(svgEl("title", {}, [name, ...model.series.map((series) =>
      `${series.name}: ${text(series.values[index])}${currency}`)].join("\n")),
    svgEl("text", { x: 0, y: y + 11 }, name.length <= room ? name
      : `${name.slice(0, Math.max(room - 1, 1))}…`),
    svgEl("rect", { x: left, y, width: extent, height: 14, fill: colour }));
    if (mark !== null) {
      row.append(svgEl("rect", { x: mark - 1.5, y: y - 3, width: 3, height: 20, class: "chart-usual" }));
    }
    row.append(svgEl("text", { x: Math.max(left + extent, mark || 0) + 8, y: y + 11 }, text(value)));
    svg.append(row);
  });
  const valuesTable = table(["", ...model.series.map((series) => ({ label: series.name, num: true }))],
    model.categories.map((name, index) => el("tr", {}, el("td", {}, name),
      ...model.series.map((series) =>
        el("td", { class: cls(series.values[index]) }, text(series.values[index]))))));
  return el("figure", { class: "model-chart own-height", "data-key": model.key },
    el("figcaption", { class: "note" }, label), svg,
    !withTable ? null : collapseTable
      ? el("details", { class: "chart-values" }, el("summary", {}, "Chart values"), valuesTable)
      : valuesTable);
}

function pieChart(model, { collapseTable = false, withTable = true, width = 900,
  height = 280 } = {}) {
  // A donut (presentation.charts.chart_pie_layout): each slice is its value's share of
  // the whole the engine reported, titled with its exact amount, and a table beside it.
  const whole = model.totals && model.totals.length ? model.totals[0] : null;
  const values = model.series.length ? model.series[0].values : [];
  const share = (index) => {
    const value = values[index];
    return value === null || whole === null || Number(value) <= 0 || Number(whole) <= 0
      ? null : 100 * Number(value) / Number(whole);
  };
  const slices = model.categories.map((_c, index) => ({ index, share: share(index) }))
    .filter((item) => item.share !== null);
  if (!slices.length) return null;
  const outer = Math.min(height - 24, (width - 32) * 0.45) / 2;
  const inner = outer * (1 - 0.42);
  const cx = 16 + outer, cy = height / 2;
  const point = (radius, angle) =>
    `${(cx + radius * Math.sin(angle)).toFixed(2)},${(cy - radius * Math.cos(angle)).toFixed(2)}`;
  const currency = model.currency ? ` ${model.currency}` : "";
  const label = model.currency ? `${model.title} (${model.currency})` : model.title;
  const svg = svgEl("svg", { viewBox: `0 0 ${width} ${height}`, role: "img", "aria-label": label });
  let angle = 0;
  const legendX = 16 + 2 * outer + 24;
  const firstRow = cy - (slices.length * 20) / 2 + 15;
  slices.forEach((item, row) => {
    const start = angle, end = angle + 2 * Math.PI * item.share / 100;
    angle = end;
    const colour = `var(--series-${item.index % 8 + 1})`;
    const tip = `${model.categories[item.index]}: ${money(values[item.index])}${currency}`
      + ` (${item.share.toFixed(1)}%)`;
    let shape;
    if (end - start >= 2 * Math.PI - 1e-9) {
      shape = svgEl("circle", { cx, cy, r: (outer + inner) / 2, fill: "none", stroke: colour,
        "stroke-width": outer - inner });
    } else {
      const large = end - start > Math.PI ? 1 : 0;
      shape = svgEl("path", { class: "chart-slice", fill: colour,
        d: `M${point(outer, start)}A${outer},${outer} 0 ${large} 1 ${point(outer, end)}`
          + `L${point(inner, end)}A${inner},${inner} 0 ${large} 0 ${point(inner, start)}Z` });
    }
    shape.append(svgEl("title", {}, tip));
    svg.append(shape);
    const y = firstRow + 20 * row;
    const legend = svgEl("g", { class: "chart-legend" });
    legend.append(svgEl("rect", { x: legendX, y: y - 10, width: 12, height: 12, rx: 2, fill: colour }));
    legend.append(svgEl("text", { x: legendX + 18, y },
      `${model.categories[item.index]}  ${item.share.toFixed(0)}%`));
    svg.append(legend);
  });
  const valuesTable = table(["", { label: "Amount", num: true }, { label: "Share", num: true }],
    [...model.categories.map((category, index) => {
      const found = share(index);
      return el("tr", {}, el("td", {}, category),
        el("td", { class: cls(values[index]) }, values[index] === null ? "—" : money(values[index])),
        el("td", { class: "num" }, found === null ? "—" : `${found.toFixed(1)}%`));
    }), ...(whole === null ? [] : [el("tr", { class: "total" }, el("td", {}, "Total"),
      el("td", { class: cls(whole) }, money(whole)), el("td", {}, ""))])]);
  return el("figure", { class: "model-chart", "data-key": model.key },
    el("figcaption", { class: "note" }, label), svg,
    !withTable ? null : collapseTable
      ? el("details", { class: "chart-values" }, el("summary", {}, "Chart values"), valuesTable)
      : valuesTable);
}

function modelChart(model, { collapseTable = false, selected = null, onSelect = null,
  withTable = true, width = 900, height = 280 } = {}) {
  // An engine chart in its own form (presentation.charts), with exact values on hover
  // and a table beside it. With onSelect, each category is a button that picks it.
  // Drawn ``width`` by ``height`` and scaled to the page's width; the Dashboard draws
  // a chart again at its tile's own size, so its text stays legible (fitCharts).
  if (!model) return null;
  if (model.kind === "split") return splitChart(model, { width });
  if (model.kind === "ranked") return rankedChart(model, { collapseTable, withTable, width });
  if (model.kind === "pie") return pieChart(model, { collapseTable, withTable, width, height });
  const stacked = model.kind === "stacked" || model.kind === "share";
  const lines = model.kind === "line";
  const plotted = stacked ? chartPlotted(model) : null;
  const values = stacked
    ? plotted.flatMap((row) => [
      row.filter((value) => value > 0).reduce((a, b) => a + b, 0),
      row.filter((value) => value < 0).reduce((a, b) => a + b, 0)])
    : model.series.flatMap((series) => series.values)
      .filter((value) => value !== null && (lines || Number(value) !== 0))
      .map(Number);
  if (!model.categories.length || !values.some((value) => value !== 0)) return null;
  const left = 78, top = 34, right = 12, bottom = 30;
  const plotWidth = width - left - right, plotHeight = height - top - bottom;
  const ticks = chartTicks(Math.min(...values), Math.max(...values));
  const low = ticks[0], high = ticks[ticks.length - 1];
  const y = (value) => top + plotHeight * (high - value) / (high - low);
  const count = model.categories.length;
  const currency = model.currency ? ` ${model.currency}` : "";
  const percent = model.kind === "share";
  const label = model.currency ? `${model.title} (${model.currency})` : model.title;
  const svg = svgEl("svg", { viewBox: `0 0 ${width} ${height}`, role: "img",
    "aria-label": label });
  const xs = lines
    ? model.categories.map((_c, index) => left + (count > 1 ? plotWidth * index / (count - 1) : plotWidth / 2))
    : model.categories.map((_c, index) => left + plotWidth / count * (index + 0.5));
  const bands = lines
    ? xs.map((x, index) => {
      const start = index ? (xs[index - 1] + x) / 2 : left;
      const end = index < count - 1 ? (x + xs[index + 1]) / 2 : left + plotWidth;
      return [start, end - start];
    })
    : xs.map((_x, index) => [left + plotWidth / count * index, plotWidth / count]);
  if (model.partial_from !== null && model.partial_from !== undefined && model.partial_from < count) {
    const start = lines ? xs[model.partial_from] : bands[model.partial_from][0];
    svg.append(svgEl("rect", { x: start, y: top, class: "chart-partial",
      width: Math.max(width - right - start, 2), height: plotHeight }));
  }
  if (selected !== null && selected >= 0 && selected < count) {
    svg.append(svgEl("rect", { x: bands[selected][0], y: top, width: bands[selected][1],
      height: plotHeight, class: "chart-selected" }));
  }
  for (const value of ticks) {
    svg.append(svgEl("line", { x1: left, x2: width - right, y1: y(value), y2: y(value),
      class: value === 0 ? "chart-axis" : "chart-grid", "stroke-width": 1 }));
    svg.append(svgEl("text", { x: left - 8, y: y(value) + 4, "text-anchor": "end" },
      value.toLocaleString(undefined, { maximumFractionDigits: 0 }) + (percent ? "%" : "")));
  }
  const amount = (series, index) => series.values[index] === null ? "—"
    : `${money(series.values[index])}${currency}`;
  const tip = (index) => [model.categories[index], ...model.series.map((series, position) =>
    `${series.name}: ${percent && plotted[index][position] !== null
      ? `${plotted[index][position].toFixed(0)}% (${amount(series, index)})` : amount(series, index)}`),
  ...(model.notes && model.notes[index] ? [model.notes[index]] : [])]
    .join("\n");
  if (lines) {
    // Labels close together go on rows of their own (presentation.charts _marker_rows).
    // They are at the foot when the first line runs near the top.
    const placed = [];
    const heights = (model.markers || []).map((marker) => model.series[0].values[marker.index])
      .filter((value) => value !== null && value !== undefined).map((value) => y(Number(value)));
    const foot = heights.length
      && heights.reduce((a, b) => a + b, 0) / heights.length < top + plotHeight / 2;
    for (const marker of model.markers || []) {
      const x = xs[marker.index];
      if (x === undefined) continue;
      svg.append(svgEl("line", { x1: x, x2: x, y1: top, y2: top + plotHeight,
        class: "chart-marker", "stroke-width": 1 }));
      const start = Math.min(x + 4, width - right - 7 * marker.label.length);
      const extent = 7 * (marker.label.length + 1); // a space before the next label
      let row = 0;
      while (placed.some((other) => other.row === row && start < other.end
        && other.start < start + extent)) row += 1;
      placed.push({ row, start, end: start + extent });
      svg.append(svgEl("text", { x: start, y: foot ? top + plotHeight - 6 - 14 * row : top + 12 + 14 * row, class: "chart-marker-label" }, marker.label));
    }
    for (const series of model.series) {
      let path = "", drawing = false;
      series.values.forEach((value, index) => {
        if (value === null) { drawing = false; return; }
        // A balance holds until it moves, so a stepped line has a corner at each change.
        if (drawing && model.stepped) path += `H${xs[index].toFixed(1)}`;
        path += `${drawing ? "L" : "M"}${xs[index].toFixed(1)},${y(Number(value)).toFixed(1)}`;
        drawing = true;
      });
      svg.append(svgEl("path", { d: path, fill: "none", stroke: `var(--series-${series.slot})`,
        "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round" }));
    }
  } else {
    const baseline = y(0);
    const band = plotWidth / count;
    const columns = stacked ? 1 : model.series.length;
    const bar = Math.min(24, Math.max(1, (band * 0.7 - 2 * (columns - 1)) / columns));
    const group = bar * columns + 2 * (columns - 1);
    model.categories.forEach((category, index) => {
      if (stacked) {
        for (const negative of [false, true]) {
          const chosen = plotted[index].map((value, position) => [position, value])
            .filter(([, value]) => value !== null && (negative ? value < 0 : value > 0));
          let level = 0;
          chosen.forEach(([position, value], order) => {
            const series = model.series[position];
            const outer = order === chosen.length - 1;
            let [topY, bottomY] = [y(level), y(level + value)].sort((a, b) => a - b);
            level += value;
            let extent = Math.max(bottomY - topY, 1);
            if (!outer) {
              extent = Math.max(extent - 1, 0.5);
              if (!negative) topY += 1;
            }
            const x = xs[index] - group / 2;
            const path = svgEl("path", {
              d: outer ? columnPath(x, topY, bar, extent, negative)
                : `M${x},${topY}h${bar}v${extent}h${-bar}z`,
              fill: `var(--series-${series.slot})`,
            });
            const share = percent ? `${value.toFixed(0)}% (${amount(series, index)})` : amount(series, index);
            path.append(svgEl("title", {}, `${category}, ${series.name}: ${share}`));
            svg.append(path);
          });
        }
        return;
      }
      model.series.forEach((series, position) => {
        const value = series.values[index];
        if (value === null || Number(value) === 0) return;
        const number = Number(value);
        const [topY, bottomY] = [y(number), baseline].sort((a, b) => a - b);
        const path = svgEl("path", {
          d: columnPath(xs[index] - group / 2 + position * (bar + 2), topY, bar,
            Math.max(bottomY - topY, 1), number < 0),
          fill: `var(--series-${series.slot})`,
        });
        path.append(svgEl("title", {}, `${category}, ${series.name}: ${money(value)}${currency}`));
        svg.append(path);
      });
    });
  }
  if (lines || onSelect) {
    // A transparent band per category: every series' value on hover, and the
    // selection target.
    model.categories.forEach((category, index) => {
      const hit = svgEl("rect", { x: bands[index][0], y: top, width: bands[index][1],
        height: plotHeight, fill: "transparent", class: "chart-hit" });
      hit.append(svgEl("title", {}, tip(index)));
      if (onSelect) {
        hit.setAttribute("tabindex", "0");
        hit.setAttribute("role", "button");
        hit.setAttribute("aria-label", tip(index).replaceAll("\n", ", "));
        hit.classList.add("chart-choice");
        hit.addEventListener("click", () => onSelect(index));
        hit.addEventListener("keydown", (event) => {
          if (event.key === "Enter" || event.key === " ") { event.preventDefault(); onSelect(index); }
        });
      }
      // On top, so a click on a column selects its category; its title lists every value.
      svg.append(hit);
    });
  }
  // As many category labels as fit, about one per 90 units of width.
  for (const index of chartLabelIndices(count, Math.max(2, Math.min(8,
    Math.floor((width - left - right) / 90))))) {
    // A line's end points sit on the plot's edges: keep their labels inside.
    const anchor = !lines || (index > 0 && index < count - 1) ? "middle"
      : index === 0 ? "start" : "end";
    svg.append(svgEl("text", { x: xs[index], y: height - bottom + 16, "text-anchor": anchor },
      model.categories[index]));
  }
  const legend = svgEl("g", { class: "chart-legend" });
  let x = left;
  for (const series of model.series) {
    legend.append(lines
      ? svgEl("line", { x1: x, y1: 16, x2: x + 14, y2: 16, stroke: `var(--series-${series.slot})`,
        "stroke-width": 2, "stroke-linecap": "round" })
      : svgEl("rect", { x, y: 10, width: 12, height: 12, rx: 2,
        fill: `var(--series-${series.slot})` }));
    legend.append(svgEl("text", { x: x + 18, y: 20 }, series.name));
    x += 36 + 7 * series.name.length;
  }
  svg.append(legend);
  const totals = model.totals && model.totals.length ? model.totals : null;
  const cell = (series, position, index) => {
    if (percent) {
      const share = plotted[index][position];
      return el("td", { class: "num" }, share === null ? "—" : `${share.toFixed(1)}%`);
    }
    return el("td", { class: cls(series.values[index]) },
      series.values[index] === null ? "—" : money(series.values[index]));
  };
  const valuesTable = table(["", ...model.series.map((series) => ({ label: series.name, num: true })),
    ...(totals ? [{ label: "Total", num: true }] : []),
    ...((model.notes || []).some(Boolean) ? ["What changed"] : [])],
    model.categories.map((category, index) => el("tr", { class: index === selected ? "selected" : null },
      el("td", {}, category),
      ...model.series.map((series, position) => cell(series, position, index)),
      ...(totals ? [el("td", { class: cls(totals[index]) },
        totals[index] === null ? "—" : money(totals[index]))] : []),
      ...((model.notes || []).some(Boolean)
        ? [el("td", {}, model.notes[index].replaceAll("\n", "; "))] : []))));
  return el("figure", { class: "model-chart", "data-key": model.key },
    el("figcaption", { class: "note" }, label), svg,
    model.partial_note ? el("p", { class: "note neg chart-partial-note" }, model.partial_note) : null,
    !withTable ? null : collapseTable
      ? el("details", { class: "chart-values" }, el("summary", {}, "Chart values"), valuesTable)
      : valuesTable);
}

// Print the open dialog alone (style.css hides the page behind it while
// body.printing-dialog is set), as the realized gains, tax year, and budget jars
// dialogs do.
// A running search's list of earlier entries under a description, note or memo
// field, as the desktop register shows it (and GnuCash's): typing lists the earlier
// entries that match, narrowing with each key; Down and Up choose one, Enter or a
// click takes it, Escape closes the list. None is chosen until the person picks, so
// what was typed stays. `choices(text)` resolves to the entries (see entryChoices);
// `onPick(text)` runs after one is taken. Returns the wrapper to place in the form.
let earlierListCount = 0;
function earlierEntries(input, choices, onPick = null) {
  const id = `earlier-${++earlierListCount}`;
  const list = el("ul", { class:"earlier-entries", role:"listbox", id, hidden:"hidden",
    "aria-label":"Earlier entries like it" });
  input.setAttribute("role", "combobox");
  input.setAttribute("aria-autocomplete", "list");
  input.setAttribute("aria-controls", id);
  input.setAttribute("aria-expanded", "false");
  input.setAttribute("autocomplete", "off");
  let entries = [];
  let chosen = -1;
  let asked = 0;
  let timer = null;
  let quiet = false;
  const close = () => {
    list.hidden = true; chosen = -1;
    input.setAttribute("aria-expanded", "false");
    input.removeAttribute("aria-activedescendant");
  };
  const pick = (text) => {
    quiet = true;
    input.value = text;
    input.dispatchEvent(new Event("input", { bubbles:true }));
    quiet = false;
    close();
    input.focus();
    if (onPick) onPick(text);
  };
  // Placed against the window, so a register's scrolling panel never clips it:
  // below the field, or above it when there is more room there.
  const place = () => {
    if (list.hidden) return;
    const box = input.getBoundingClientRect();
    const below = window.innerHeight - box.bottom;
    list.style.left = `${Math.max(4, box.left)}px`;
    list.style.minWidth = `${box.width}px`;
    if (below < Math.min(list.scrollHeight, 224) + 8 && box.top > below) {
      list.style.top = "";
      list.style.bottom = `${window.innerHeight - box.top + 2}px`;
    } else {
      list.style.bottom = "";
      list.style.top = `${box.bottom + 2}px`;
    }
  };
  window.addEventListener("scroll", place, true);
  window.addEventListener("resize", place);
  const draw = () => {
    list.replaceChildren(...entries.map((text, index) => el("li", {
      role:"option", id:`${id}-${index}`, "aria-selected":index === chosen ? "true" : "false",
      class:index === chosen ? "chosen" : null,
      // Keep the typing in the field: a click picks without moving the focus.
      onmousedown:(event) => event.preventDefault(),
      onclick:() => pick(text),
    }, text.replace(/\s*\n\s*/g, " "))));
    list.hidden = !entries.length;
    place();
    input.setAttribute("aria-expanded", entries.length ? "true" : "false");
    if (chosen >= 0) input.setAttribute("aria-activedescendant", `${id}-${chosen}`);
    else input.removeAttribute("aria-activedescendant");
    list.querySelector(".chosen")?.scrollIntoView({ block:"nearest" });
  };
  const refresh = async () => {
    const text = input.value;
    const mine = ++asked;
    let found = [];
    try { found = await choices(text); } catch { /* a list is only a convenience */ }
    // A reply overtaken by more typing, or for a field no longer typed in, is stale.
    if (mine !== asked || document.activeElement !== input) return;
    entries = found; chosen = -1; draw();
  };
  input.addEventListener("input", () => {
    if (quiet) return;
    clearTimeout(timer);
    timer = setTimeout(refresh, 120);
  });
  // Before the field's own keys (Enter saves a register row, Up and Down move rows).
  input.addEventListener("keydown", (event) => {
    if (list.hidden || event.ctrlKey || event.altKey || event.metaKey) return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      chosen = event.key === "ArrowDown" ? Math.min(entries.length - 1, chosen + 1)
        : Math.max(0, chosen - 1);
      draw();
    } else if (event.key === "Escape") {
      close();
    } else if (event.key === "Enter" && chosen >= 0) {
      pick(entries[chosen]);
    } else {
      return;
    }
    event.preventDefault();
    event.stopImmediatePropagation();
  }, true);
  input.addEventListener("blur", () => { asked += 1; close(); });
  return el("span", { class:"earlier-field" }, input, list);
}

// The earlier entries for a field, from the book server's one list (`entry_choices`):
// `field` is description, notes or memo; `context()` gives account, description and
// exclude as they are when the person types.
function entryChoices(field, context = () => ({})) {
  return async (text) => {
    const query = new URLSearchParams({ field, text });
    for (const [key, value] of Object.entries(context())) if (value) query.set(key, value);
    return (await get(`/api/entry/choices?${query}`)).choices;
  };
}

function printDialog() {
  document.body.classList.add("printing-dialog");
  const done = () => {
    document.body.classList.remove("printing-dialog");
    window.removeEventListener("afterprint", done);
  };
  window.addEventListener("afterprint", done);
  window.print();
}
