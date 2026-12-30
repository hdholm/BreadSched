// Typing transactions: the register's blank row and edited rows, and the Enter view.

// ---------------------------------------------------------------- register entry
//
// The register's last row is a blank transaction (#158), as in the desktop
// register: type a new entry where it will appear, press Enter to save it, or
// choose Split for one line per split. "Edit" turns an existing row into the same
// fields. Amounts are exact: each is kept as a scaled BigInt, never a float, and
// sent as a [numerator, denominator] pair.

const ENTRY_SCALE = 6;
const ENTRY_DENOMINATOR = (10n ** BigInt(ENTRY_SCALE)).toString();

function entryUnits(text, format = browserNumberFormat) {
  // Undefined for unreadable text, null for blank. Typed text follows the
  // browser's convention; the server always sends dot decimals ("dot").
  let clean = String(text ?? "").trim().replace(/\s/g, "");
  if (!clean) return null;
  if (format === "comma") clean = clean.replace(/\./g, "").replace(",", ".");
  else clean = clean.replace(/,/g, "");
  const match = /^(-)?(\d*)(?:\.(\d*))?$/.exec(clean);
  if (!match || (!match[2] && !match[3])) return undefined;
  const fraction = match[3] || "";
  if (fraction.length > ENTRY_SCALE) return undefined;
  const units = BigInt((match[2] || "0") + fraction.padEnd(ENTRY_SCALE, "0"));
  return match[1] ? -units : units;
}

function entryText(units) {
  const negative = units < 0n;
  const digits = (negative ? -units : units).toString().padStart(ENTRY_SCALE + 1, "0");
  let fraction = digits.slice(-ENTRY_SCALE).replace(/0+$/, "");
  if (fraction.length < 2) fraction = fraction.padEnd(2, "0");
  const whole = digits.slice(0, -ENTRY_SCALE);
  const decimal = browserNumberFormat === "comma" ? "," : ".";
  return `${negative ? "-" : ""}${whole}${decimal}${fraction}`;
}

function entryValue(units) {
  return [units.toString(), ENTRY_DENOMINATOR];
}

// Shares keep every digit the security records, so they travel as decimal text
// rather than scaled units (#323). These convert between the browser's typed
// convention and the server's dot decimals.
function entryDecimal(text, format = browserNumberFormat) {
  // Undefined for unreadable text, null for blank; otherwise dot-decimal text.
  let clean = String(text ?? "").trim().replace(/\s/g, "");
  if (!clean) return null;
  if (format === "comma") clean = clean.replace(/\./g, "").replace(",", ".");
  else clean = clean.replace(/,/g, "");
  return /^-?(\d+\.?\d*|\.\d+)$/.test(clean) ? clean : undefined;
}

function shownDecimal(text) {
  // Dot-decimal text from the server, in the browser's convention.
  if (text === null || text === undefined) return "";
  return browserNumberFormat === "comma" ? String(text).replace(".", ",") : String(text);
}

function sizeText(text) {
  return String(text ?? "").replace(/^-/, "");
}

// What typed text means comes from the server's shared entry rules
// (gen/services/entry_input), the same ones the desktop register uses.
const ENTRY_DATE_KEYS = new Set("+-=_[]tTmMhHyYrR");
const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

function plainKey(event) {
  return !event.ctrlKey && !event.metaKey && !event.altKey && event.key.length === 1;
}

async function entryDate(text, base) {
  const query = new URLSearchParams({ text });
  if (ISO_DATE.test(base || "")) query.set("base", base);
  return (await get(`/api/entry/date?${query}`)).date;
}

function isArithmetic(text) {
  // A calculation rather than one number: an operator after the first character.
  const clean = String(text ?? "").trim().replace(/^[-+]/, "").replace(/^\((.*)\)$/, "$1");
  return /[-+*/()]/.test(clean);
}

async function entryAmount(text) {
  const query = new URLSearchParams({ text, number_format:browserNumberFormat });
  const { amount } = await get(`/api/entry/amount?${query}`);
  return amount === null ? null : entryUnits(amount, "dot");
}

// Typed-but-unsaved state survives the register repainting, keyed by what is
// being entered: "blank" for the new row, or the edited split's handle.
function entryDraft(key) {
  state.entryDrafts ??= {};
  return state.entryDrafts[key];
}

function entryDirty() {
  return Object.values(state.entryDrafts || {}).some((draft) => draft && draft.dirty);
}

// Closing or reloading the page with a transaction being typed asks first (#504);
// moving between pages keeps it, as each register's draft is kept until saved.
// app.js listens with this at start-up.
function askBeforeUnload(event) {
  if (!entryDirty()) return;
  event.preventDefault();
  event.returnValue = "";
}

function leaveEntry(proceed) {
  // Switching accounts or editing another row asks before losing typed input.
  if (entryDirty() && !window.confirm(
    "Discard the transaction you were entering or editing?")) return;
  state.entryDrafts = {};
  state.editing = null;
  proceed();
}

const RECONCILE_TIPS = {
  n: "Not cleared: click to mark it cleared",
  c: "Cleared: click to mark it not cleared",
  y: "Reconciled: reopen its statement to change it",
};

function reconcileButton(row) {
  // The R column: n and c toggle through the shared reconciliation service.
  return el("button", { class:"action reconcile", type:"button",
    title:RECONCILE_TIPS[row.reconcile] || "",
    "aria-label":`Reconcile state ${row.reconcile} for ${row.description}`,
    onclick:async (event) => {
      event.stopPropagation();
      try {
        const { reconcile } = await post("/api/register/cleared",
          { transaction:row.handle, split:row.split });
        say(`Marked ${row.description} ${reconcile === "c" ? "cleared" : "not cleared"}.`);
        render();
      } catch (error) { say(error.message, "error"); }
    } }, row.reconcile);
}

async function editRow(split) {
  // Clicking a row, or Up/Down, leaves the row being edited by saving it when it
  // changed; the blank row's typing is kept as it is.
  const current = state.editing?.split;
  if (current === split) return true;
  if (current) {
    const draft = entryDraft(current);
    if (draft?.dirty) {
      const commit = state.entryCommits?.[current];
      if (!commit || !(await commit())) return false;
    }
    delete state.entryDrafts?.[current];
  }
  state.editing = split ? { split, focus:true } : null;
  if (!split) state.entryFocus = { key:"blank", field:"date" };
  render();
  return true;
}

function blankLine() {
  return { handle:null, account:"", memo:"", increase:"", decrease:"", shares:"", price:"",
    settled:{} };
}

function rememberSide(holder, field) {
  // The amount column about to change, if it holds one: an amount cleared and then
  // worked out again returns to it.
  if (holder[field].trim()) holder.side = field;
}

function tradeCells(holder) {
  return { shares:(holder.shares || "").trim(), price:(holder.price || "").trim(),
    increase:(holder.increase || "").trim(), decrease:(holder.decrease || "").trim() };
}

function chooseTradeField(changed, choices) {
  // Which of the other two values changes to match (#407): a choice, or "" to cancel.
  return new Promise((resolve) => {
    const backdrop = el("div", { class:"detail-backdrop trade-question" });
    const done = (value) => { backdrop.remove(); resolve(value); };
    const dialog = el("section", { class:"detail-dialog", role:"alertdialog",
      "aria-label":`You changed the ${changed}` },
      el("h2", {}, `You changed the ${changed}.`),
      el("p", {}, "Shares, price, and amount were all filled in. Which should change to "
        + "match? Cancel puts back what you changed."),
      el("div", { class:"toolbar" },
        el("button", { class:"action", type:"button", onclick:()=>done("") }, "Cancel"),
        ...choices.map((choice, index) => el("button", {
          class: index === 0 ? "action primary" : "action", type:"button",
          onclick:()=>done(choice) }, `Change the ${choice}`))));
    backdrop.addEventListener("keydown", (event) => { if (event.key === "Escape") done(""); });
    backdrop.append(dialog);
    document.body.append(backdrop);
    dialog.querySelector("button.primary")?.focus();
  });
}

// One entry row of the register, the blank one or a stored transaction being edited:
// its draft, its fields, and what typing, Split, and Save do.
class RegisterEntry {
  constructor(data, usable, row) {
    this.data = data;
    this.usable = usable;
    this.row = row;
    this.key = this.row ? this.row.split : "blank";
    this.editing = Boolean(this.row);
    this.stored = this.editing ? this.row.handle : null;
    this.selected = this.usable.find((item) => item.handle === state.account);
    const referenced = new Set(this.editing ? this.row.splits.map((split) => split.account) : []);
    this.accounts = this.usable.filter((item) => !item.hidden || referenced.has(item.handle));
    this.transfers = this.accounts.filter((item) => item.handle !== state.account);
    // An account holding a security takes shares and a price as well (#323).
    this.security = Boolean(this.data.security);
    // A cash register with Shares and Price columns: its split lines in a security
    // take shares there (#407).
    this.trades = this.security || Boolean(this.data.trades);
    this.holdsShares = new Set(this.data.security_accounts || []);
    this.span = this.trades ? "11" : "9";
    this.noun = this.editing ? "Edited transaction" : "New transaction";
  }

  rows() {
    // The table rows to show: one, and one per split line once split.
    if (!this.editing && (!this.selected || this.selected.hidden)) {
      return [el("tr", { class:"entry-row" }, el("td", { colspan:this.span, class:"note" },
        "Hidden accounts remain readable but take no new transactions."))];
    }
    if (!this.editing && !this.transfers.length) {
      return [el("tr", { class:"entry-row" }, el("td", { colspan:this.span, class:"note" },
        "No other visible account to transfer to."))];
    }
    this.draft = entryDraft(this.key) || this.startDraft();
    this.makeFields();
    state.entryCommits ??= {};
    state.entryCommits[this.key] = () => this.commit();
    const result = [this.mainRow()];
    this.focusable = { description:this.description, date:this.dateInput };
    if (this.draft.split) {
      this.imbalanceRow = this.makeImbalanceRow();
      this.draft.lines.forEach((line, index) => result.push(this.lineRow(line, index)));
      result.push(this.imbalanceRow);
      this.updateImbalance();
    }
    this.takeFocus();
    return result;
  }

  // ------------------------------------------------------------------ the draft

  startDraft() {
    // Blank, or the stored transaction: two accounts, or a line for each split.
    const mine = this.editing
      ? this.row.splits.find((split) => split.handle === this.row.split) : null;
    const others = this.editing ? this.row.splits.filter((split) => split !== mine) : [];
    const simple = !this.editing || (others.length === 1 && others[0].account !== mine.account);
    const mineUnits = mine ? entryUnits(mine.value, "dot") : null;
    const draft = {
      dirty:false,
      date: this.lastDate(),
      num: this.editing ? this.row.num : "",
      description: this.editing ? this.row.description : "",
      transfer: this.editing && simple ? others[0].account : "",
      transferTouched: this.editing,
      increase: this.editing && simple && mineUnits > 0n ? entryText(mineUnits) : "",
      decrease: this.editing && simple && mineUnits < 0n ? entryText(-mineUnits) : "",
      handles: this.editing && simple ? [mine.handle, others[0].handle] : [null, null],
      // Shares as a size beside an amount; signed only without one (a share split).
      shares: this.editing && simple && mine.quantity
        ? shownDecimal(mineUnits ? sizeText(mine.quantity) : mine.quantity) : "",
      price: this.editing && simple ? shownDecimal(this.row.price || "") : "",
      split: this.editing && !simple,
      lines: this.editing && !simple ? [mine, ...others].filter(Boolean).map((split) => {
        const units = entryUnits(split.value, "dot");
        return { handle:split.handle, account:split.account, memo:split.memo || "",
          increase: units > 0n ? entryText(units) : "",
          decrease: units < 0n ? entryText(-units) : "",
          shares: split.quantity ? shownDecimal(units ? sizeText(split.quantity) : split.quantity)
            : "",
          price: "" };
      }) : [],
    };
    if (draft.split) draft.lines.push(blankLine());
    draft.settled = tradeCells(draft);
    for (const line of draft.lines) line.settled = tradeCells(line);
    state.entryDrafts[this.key] = draft;
    return draft;
  }

  touch() {
    this.draft.dirty = true;
  }

  lastDate() {
    return this.editing ? this.row.date
      : (state.entryLastDate || new Date().toISOString().slice(0, 10));
  }

  // ----------------------------------------------------------------- the fields

  makeFields() {
    this.dateInput = this.input("date", { placeholder:"YYYY-MM-DD", label:"date", size:"10",
      title:"A date such as 2026-03-15, 3/15, or 15; + and - move a day, ] and [ a month, t is today" });
    this.numInput = this.input("num", { placeholder:"Num", label:"number", size:"5",
      title:"+ and - step the number; in an empty field, from the last one" });
    this.stepWithKeys();
    this.description = this.input("description",
      { placeholder:"Description", label:"description" });
    this.transfer = this.accountSelect(this.draft.transfer, this.transfers,
      `${this.noun} transfer account`,
      (value) => { this.draft.transfer = value; this.draft.transferTouched = true; });
    if (!this.draft.transfer) this.draft.transfer = this.transfer.value;
    [this.increase, this.decrease] = this.amountPair(this.draft, this.noun);
    // An expense takes money out of this account, so Tab from an expense transfer
    // goes to the Withdrawal or Charge column, once (#369).
    this.transfer.addEventListener("keydown", (event) => {
      if (event.key !== "Tab" || event.shiftKey || this.security || this.draft.split) return;
      const chosen = this.transfers.find((item) => item.handle === this.transfer.value);
      if (chosen?.class !== "expense") return;
      event.preventDefault();
      this.decrease.focus();
    });
    [this.sharesInput, this.priceInput] = this.security
      ? this.tradeInputs(this.draft, this.noun, this.increase, this.decrease, () => state.account)
      : [null, null];
    this.imbalance = el("td", { class:"num" });
    this.splitButton = el("button", { class: this.draft.split ? "action primary" : "action",
      type:"button", "aria-pressed":String(this.draft.split),
      title:"Enter this transaction as several splits, in place" }, "Split");
    this.saveButton = el("button", { class:"action primary", type:"button" },
      this.editing ? "Save" : "Enter");
    this.cancelButton = this.editing
      ? el("button", { class:"action", type:"button" }, "Cancel") : null;
    this.splitButton.addEventListener("click", () => {
      if (this.draft.split) this.joinSplits(); else this.openSplits("line-0");
    });
    this.saveButton.addEventListener("click", () => { this.commit(); });
    this.cancelButton?.addEventListener("click", () => this.cancel());
    this.description.addEventListener("change", () => { this.propose(); });
    // Typing lists the earlier descriptions in this account that match; picking one
    // proposes from its latest use, as leaving the field does.
    this.descriptionField = earlierEntries(this.description,
      entryChoices("description", () => ({ account:state.account, exclude:this.stored })),
      () => this.propose());
  }

  stepWithKeys() {
    // Keys that move the date by a day or a month, and the number by one.
    this.dateInput.addEventListener("keydown", async (event) => {
      // A shortcut applies to a whole date; while one is being typed, keys type.
      if (!plainKey(event) || !ENTRY_DATE_KEYS.has(event.key)
        || !ISO_DATE.test(this.draft.date)) return;
      event.preventDefault();
      try {
        this.draft.date = await entryDate(event.key, this.draft.date);
        this.dateInput.value = this.draft.date; this.touch();
      } catch (error) { say(error.message, "error"); }
    });
    this.dateInput.addEventListener("change", () => { this.settleDate(); });
    this.numInput.addEventListener("keydown", async (event) => {
      if (!plainKey(event) || !"+=-_".includes(event.key)) return;
      if (this.draft.num.trim() && !/\d$/.test(this.draft.num.trim())) return;
      event.preventDefault();
      try {
        const query = new URLSearchParams({ account:state.account, text:this.draft.num,
          step:"+=".includes(event.key) ? "1" : "-1" });
        const { num } = await get(`/api/entry/num?${query}`);
        if (num === this.draft.num) return;
        this.draft.num = num; this.numInput.value = num; this.touch();
      } catch (error) { say(error.message, "error"); }
    });
  }

  async settleDate() {
    if (ISO_DATE.test(this.draft.date)) return true;
    try {
      this.draft.date = await entryDate(this.draft.date, this.lastDate());
      this.dateInput.value = this.draft.date;
      return true;
    } catch (error) { return false; }
  }

  input(field, attrs = {}) {
    const node = el("input", { value:this.draft[field],
      "aria-label":`${this.noun} ${attrs.label || field}`, ...attrs, label:null });
    node.addEventListener("input", () => { this.draft[field] = node.value; this.touch(); });
    return node;
  }

  async settleAmount(holder, up, down) {
    // Show a calculation's result; a negative one moves to the other column.
    for (const [field, other, node, otherNode] of [
      ["increase", "decrease", up, down], ["decrease", "increase", down, up]]) {
      if (!isArithmetic(holder[field])) continue;
      const units = await entryAmount(holder[field]);
      if (units === null || units === undefined) continue;
      holder[field] = units < 0n ? "" : entryText(units);
      holder[other] = units < 0n ? entryText(-units) : holder[other];
      if (node) node.value = holder[field];
      if (otherNode) otherNode.value = holder[other];
      this.touch();
    }
  }

  amountPair(holder, label) {
    // Typing in one amount clears the other, so the direction is never ambiguous.
    const up = el("input", { value:holder.increase, inputmode:"decimal", class:"num",
      placeholder:"0.00", "aria-label":`${label} ${this.data.debit_label.toLowerCase()}` });
    const down = el("input", { value:holder.decrease, inputmode:"decimal", class:"num",
      placeholder:"0.00", "aria-label":`${label} ${this.data.credit_label.toLowerCase()}` });
    up.addEventListener("input", () => {
      rememberSide(holder, "increase"); holder.increase = up.value; this.touch();
      if (up.value) { holder.decrease = ""; down.value = ""; }
      this.updateImbalance();
    });
    down.addEventListener("input", () => {
      rememberSide(holder, "decrease"); holder.decrease = down.value; this.touch();
      if (down.value) { holder.increase = ""; up.value = ""; }
      this.updateImbalance();
    });
    const settle = async () => {
      try { await this.settleAmount(holder, up, down); this.updateImbalance(); }
      catch (error) { say(error.message, "error"); }
    };
    up.addEventListener("change", settle);
    down.addEventListener("change", settle);
    return [up, down];
  }

  async fillTrade(holder, changed, nodes, account) {
    // Any two of shares, price, and amount give the third, by the server's
    // shared rule (gen/services/entry_input.read_entry_trade).
    const field = changed === "amount"
      ? (holder.increase.trim() || (!holder.decrease.trim() && holder.settled?.increase)
        ? "increase" : "decrease") : changed;
    if ((holder[field] || "").trim() === (holder.settled?.[field] ?? "")) return;
    // With all three already filled, changing one changes neither of the others
    // until you say which (#407); Cancel puts it back.
    const before = holder.settled || {};
    let recompute = "";
    if (before.shares && before.price && (before.increase || before.decrease)
        && (holder[field] || "").trim()) {
      const choices = ["shares", "price", "amount"].filter((item) => item !== changed);
      recompute = await chooseTradeField(changed, choices);
      if (!recompute) {
        for (const [key, value] of Object.entries(before)) {
          holder[key] = value;
          if (nodes[key]) nodes[key].value = value;
        }
        this.touch();
        this.updateImbalance();
        return;
      }
    }
    const amountText = holder.increase.trim() || holder.decrease.trim();
    const selling = holder.shares.trim().startsWith("-");
    // What this fill reads; a cell typed while it runs is read by its own fill.
    const sent = tradeCells(holder);
    const query = new URLSearchParams({ account, shares:holder.shares, price:holder.price,
      amount:amountText, changed, number_format:browserNumberFormat });
    if (recompute) query.set("recompute", recompute);
    const filled = await get(`/api/entry/trade?${query}`);
    const written = {};
    if (filled.shares !== null) {
      written.shares = (selling && !amountText && !filled.amount ? "-" : "")
        + shownDecimal(filled.shares);
    }
    if (filled.price !== null) written.price = shownDecimal(filled.price);
    if (filled.amount !== null) {
      const target = amountText ? (sent.increase ? "increase" : "decrease")
        : this.tradeSide(holder, selling);
      written[target] = entryText(entryUnits(filled.amount, "dot"));
      written[target === "increase" ? "decrease" : "increase"] = "";
    }
    for (const [key, value] of Object.entries(written)) {
      if ((holder[key] || "").trim() !== sent[key]) continue;  // typed meanwhile
      holder[key] = value;
      if (nodes[key]) nodes[key].value = value;
      sent[key] = value.trim();
    }
    holder.settled = sent;
    this.touch();
    this.updateImbalance();
  }

  tradeSide(holder, selling) {
    // Where an amount worked out from shares and a price goes when neither column
    // holds one: Sell for negative shares, the column a cleared amount stood in, or
    // on a split line the one that balances the others; otherwise Buy.
    if (selling) return "decrease";
    if (holder.side) return holder.side;
    const rest = this.draft.split ? this.othersTotal(holder) : undefined;
    return rest !== undefined && rest > 0n ? "decrease" : "increase";
  }

  tradeInputs(holder, label, up, down, accountOf) {
    // The Shares and Price cells of a security's row or split line.
    const shares = el("input", { value:holder.shares, inputmode:"decimal", class:"num",
      placeholder:"Shares", "aria-label":`${label} shares` });
    const price = el("input", { value:holder.price, inputmode:"decimal", class:"num",
      placeholder:"Price", "aria-label":`${label} price` });
    shares.addEventListener("input", () => { holder.shares = shares.value; this.touch(); });
    price.addEventListener("input", () => { holder.price = price.value; this.touch(); });
    const nodes = { shares, price, increase:up, decrease:down };
    const settle = (changed) => () => {
      const account = accountOf();
      if (!this.holdsShares.has(account)) return;
      holder.filling = this.fillTrade(holder, changed, nodes, account)
        .catch((error) => say(error.message, "error"));
    };
    // Enter may save before a typed cell's change event: read what is unread first.
    holder.refill = () => {
      const now = tradeCells(holder);
      const unread = ["price", "shares", "increase", "decrease"]
        .find((key) => now[key] !== (holder.settled?.[key] ?? ""));
      if (unread) settle(unread === "increase" || unread === "decrease" ? "amount" : unread)();
    };
    shares.addEventListener("change", settle("shares"));
    price.addEventListener("change", settle("price"));
    up.addEventListener("change", settle("amount"));
    down.addEventListener("change", settle("amount"));
    return [shares, price];
  }

  quantityOf(holder, value) {
    // Signed shares as dot-decimal text, signed like the amount; undefined if unreadable.
    const text = entryDecimal(holder.shares);
    if (text === null || text === undefined) return text;
    const size = sizeText(text);
    if (value > 0n) return size;
    if (value < 0n) return `-${size}`;
    return text;
  }

  accountSelect(value, choices, label, onchange, blank) {
    const node = el("select", { "aria-label":label },
      blank ? el("option", { value:"" }, blank) : null,
      ...choices.map((item) => el("option", { value:item.handle,
        selected:item.handle === value ? "selected" : null }, item.full_name)));
    if (!blank && !value && choices.length) node.value = choices[0].handle;
    node.addEventListener("change", () => { onchange(node.value); this.touch(); });
    // Typing completes account paths segment by segment: "Ex:Gr" picks
    // Expenses:Groceries, as in the desktop register.
    let typed = "";
    // The matches are listed under the choice while a path is typed.
    const list = el("div", { class:"completion", role:"listbox",
      "aria-label":`${label}: matching accounts`, hidden:"hidden" });
    const hideList = () => { list.hidden = true; list.replaceChildren(); };
    const showList = (found) => {
      if (!list.isConnected) node.after(list);
      list.replaceChildren(...found.map((item, index) => el("button", {
        type:"button", class: index === 0 ? "action primary" : "action", role:"option",
        // mousedown would otherwise blur the choice and hide the list first.
        onmousedown:(event) => event.preventDefault(),
        onclick:() => {
          node.value = item.handle; onchange(item.handle); this.touch();
          typed = ""; hideList(); node.focus();
        } }, item.full_name)));
      list.hidden = !found.length;
    };
    node.addEventListener("blur", () => { typed = ""; hideList(); });
    node.addEventListener("keydown", async (event) => {
      if (event.key === "Backspace" && typed) typed = typed.slice(0, -1);
      else if (plainKey(event) && (event.key !== " " || typed)) typed += event.key;
      else return;
      event.preventDefault();
      if (!typed) { hideList(); return; }
      const wanted = typed;
      try {
        const query = new URLSearchParams({ text:wanted });
        const { accounts:found } = await get(`/api/entry/accounts?${query}`);
        if (wanted !== typed) return;  // a later key is already being looked up
        const offered = found.filter((item) =>
          choices.some((choice) => choice.handle === item.handle)).slice(0, 8);
        showList(offered);
        const match = offered[0];
        if (!match) { say(`No account matches “${wanted}”.`, "error"); return; }
        node.value = match.handle;
        onchange(match.handle); this.touch();
        say(`“${wanted}” → ${match.full_name}`);
      } catch (error) { say(error.message, "error"); }
    });
    return node;
  }

  async propose() {
    if (this.editing) return;  // a stored transaction is never proposed over
    const amountsEmpty = !this.draft.increase.trim() && !this.draft.decrease.trim()
      && !this.draft.lines.some((line) => line.increase.trim() || line.decrease.trim());
    if (!this.draft.description.trim()) return;
    try {
      const query = new URLSearchParams(
        { account:state.account, description:this.draft.description });
      const { suggestion } = await get(`/api/entry/suggest?${query}`);
      if (!suggestion) return;
      const filled = [];
      if (amountsEmpty && !this.draft.transferTouched
          && (this.draft.split || suggestion.splits.length > 2)) {
        this.draft.split = true;
        this.draft.lines = suggestion.splits.map((split) => {
          const units = entryUnits(split.value, "dot");
          return { ...blankLine(), account:split.account, memo:split.memo || "",
            increase: units > 0n ? entryText(units) : "",
            decrease: units < 0n ? entryText(-units) : "" };
        });
        this.draft.lines.push(blankLine());
        filled.push(`${suggestion.splits.length} splits`);
        state.entryFocus = { key:this.key, field:"line-0" };
      } else if (!this.draft.split) {
        // Fill the fields in place, so the cursor stays where the user moved it.
        if (!this.draft.transferTouched && suggestion.transfer
            && this.transfers.some((item) => item.handle === suggestion.transfer)) {
          this.draft.transfer = suggestion.transfer;
          this.transfer.value = suggestion.transfer;
          filled.push(suggestion.transfer_name);
        }
        if (amountsEmpty && suggestion.amount) {
          const units = entryUnits(suggestion.amount, "dot");
          if (units > 0n) this.increase.value = this.draft.increase = entryText(units);
          else if (units < 0n) this.decrease.value = this.draft.decrease = entryText(-units);
          if (units) filled.push(entryText(units < 0n ? -units : units));
        }
      }
      if (filled.length) {
        this.draft.dirty = true;
        say(`Proposed from ${suggestion.date} “${suggestion.description}”: `
          + `${filled.join(", ")}. Edit anything, then press Enter.`);
        if (this.draft.split) render();
      }
    } catch (error) { say(error.message, "error"); }
  }

  // ------------------------------------------------------------ the split lines

  lineUnits() {
    return this.draft.lines.map((line) => {
      const up = entryUnits(line.increase);
      const down = entryUnits(line.decrease);
      if (up === undefined || down === undefined) return undefined;
      if (up !== null) return up;
      if (down !== null) return -down;
      return null;
    });
  }

  lineIsEmpty(line) {
    return !line.account && !line.memo.trim() && !line.increase.trim()
      && !line.decrease.trim() && !(line.shares || "").trim();
  }

  updateImbalance() {
    if (!this.draft.split) return;
    const values = this.lineUnits();
    if (values.some((value) => value === undefined)) { this.imbalance.textContent = "—"; return; }
    const total = values.reduce((sum, value) => sum + (value ?? 0n), 0n);
    this.imbalance.textContent = total === 0n ? "Balanced"
      : money(entryText(total).replace(",", "."));
    this.imbalance.className = total === 0n ? "num" : "num neg";
    // The empty last line shows the rest, in the column that balances it; choosing
    // its account takes it (#369).
    const last = this.draft.lines[this.draft.lines.length - 1];
    for (const line of this.draft.lines) {
      if (!line.nodes) continue;
      line.nodes.up.placeholder = "0.00";
      line.nodes.down.placeholder = "0.00";
      line.nodes.up.classList.remove("rest");
      line.nodes.down.classList.remove("rest");
    }
    const rest = total === 0n ? null : -total;
    if (last?.nodes && rest !== null && this.lineIsEmpty(last)) {
      const node = rest > 0n ? last.nodes.up : last.nodes.down;
      node.placeholder = entryText(rest > 0n ? rest : -rest);
      node.classList.add("rest");
    }
  }

  takeRest(line) {
    // A line given an account with no amount yet takes what balances the entry.
    if (line.increase.trim() || line.decrease.trim()) return;
    const total = this.othersTotal(line);
    if (total === undefined || total === 0n) return;
    if (total < 0n) line.increase = entryText(-total); else line.decrease = entryText(total);
    if (line.nodes) {
      line.nodes.up.value = line.increase;
      line.nodes.down.value = line.decrease;
    }
    this.touch();
  }

  othersTotal(line) {
    // What the other split lines add up to; undefined while one is unreadable.
    const others = this.draft.lines.filter((item) => item !== line);
    const units = others.map((item) => {
      const up = entryUnits(item.increase);
      const down = entryUnits(item.decrease);
      if (up === undefined || down === undefined) return undefined;
      return up !== null ? up : down !== null ? -down : 0n;
    });
    if (units.some((value) => value === undefined)) return undefined;
    return units.reduce((sum, value) => sum + value, 0n);
  }

  openSplits(focus) {
    const up = entryUnits(this.draft.increase);
    const down = entryUnits(this.draft.decrease);
    const value = up ? up : (down ? -down : null);
    this.draft.lines = [
      { ...blankLine(), handle:this.draft.handles[0], account:state.account,
        increase:value > 0n ? entryText(value) : "", decrease:value < 0n ? entryText(-value) : "",
        shares:this.draft.shares, price:this.draft.price, settled:{ ...this.draft.settled } },
      { ...blankLine(), handle:this.draft.handles[1], account:this.draft.transfer,
        increase:value < 0n ? entryText(-value) : "", decrease:value > 0n ? entryText(value) : "" },
      blankLine(),
    ];
    const stored = this.editing
      ? this.row.splits.find((split) => split.handle === this.draft.handles[1]) : null;
    if (stored?.quantity && this.holdsShares.has(stored.account)
        && stored.account === this.draft.transfer
        && entryUnits(stored.value, "dot") === -(value ?? 0n)) {
      // Unchanged, the other side keeps the shares it was saved with.
      const line = this.draft.lines[1];
      line.shares = shownDecimal(value ? sizeText(stored.quantity) : stored.quantity);
      line.settled = tradeCells(line);
    }
    this.draft.split = true;
    if (this.holdsShares.has(this.draft.transfer)) state.registerTrades = state.account;
    state.entryFocus = { key:this.key, field:focus };
    this.touch();
    render();
  }

  joinSplits() {
    // Back to one other account, when no more than two splits are filled in.
    const filled = this.draft.lines.filter((line) => line.account || line.memo.trim()
      || line.increase.trim() || line.decrease.trim());
    const mine = filled.find((line) => line.account === state.account);
    if (filled.length > 2 || (filled.length && !mine)) {
      return this.fail("Remove splits until two remain, one in this account, or keep splitting.",
        null);
    }
    const other = filled.find((line) => line !== mine);
    this.draft.increase = mine ? mine.increase : "";
    this.draft.decrease = mine ? mine.decrease : "";
    this.draft.shares = mine ? mine.shares : "";
    this.draft.price = mine ? mine.price : "";
    this.draft.settled = mine ? { ...mine.settled } : {};
    if (other?.account) { this.draft.transfer = other.account; this.draft.transferTouched = true; }
    this.draft.handles = [mine?.handle ?? null, other?.handle ?? null];
    this.draft.split = false;
    this.draft.lines = [];
    this.touch();
    render();
  }

  // --------------------------------------------------------------------- saving

  fail(message, node) {
    say(message, "error");
    node?.focus();
  }

  async commit() {
    for (const holder of [this.draft, ...this.draft.lines]) {
      await holder.filling;
      holder.refill?.();
      await holder.filling;
    }
    if (!(await this.settleDate())) {
      return this.fail("Enter a date such as 2026-03-15, 3/15, 15, or t.", this.dateInput);
    }
    try {
      if (this.draft.split) {
        for (const line of this.draft.lines) await this.settleAmount(line, null, null);
      } else await this.settleAmount(this.draft, this.increase, this.decrease);
    } catch (error) {
      return this.fail("Enter an amount, or arithmetic such as 12.50+3.",
        this.draft.split ? null : this.increase);
    }
    if (!this.draft.description.trim()) return this.fail("Enter a description.", this.description);
    const splits = this.draft.split ? this.readLines() : this.readTwoAccounts();
    if (!splits) return;
    if (this.editing && !this.keepsReconciled(splits)) {
      return this.fail("Not saved: a reconciled split would change.", null);
    }
    return this.save(splits);
  }

  readLines() {
    // The splits typed one per line; undefined, once said why, if they cannot be saved.
    const values = this.lineUnits();
    const splits = [];
    for (const [index, line] of this.draft.lines.entries()) {
      const value = values[index];
      if (value === undefined) return this.fail("Enter a valid amount.", null);
      if (value === null && !line.account) {
        if (line.memo.trim()) return this.fail("Choose an account for this split.", null);
        continue;
      }
      if (!line.account) return this.fail("Choose an account for this split.", null);
      let quantity = null;
      if (this.holdsShares.has(line.account)) {
        quantity = this.quantityOf(line, value ?? 0n);
        if (quantity === undefined) return this.fail("Enter shares such as 12.345.", null);
        if (quantity === null) return this.fail("Enter the shares for this split.", null);
      }
      if ((value === null || value === 0n) && quantity === null) {
        return this.fail("Enter an amount for this split.", null);
      }
      splits.push({ account:line.account, value:entryValue(value ?? 0n), memo:line.memo,
        handle:line.handle, quantity });
    }
    if (splits.length < 2) return this.fail("A transaction needs at least two splits.", null);
    const total = values.reduce((sum, value) => sum + (value ?? 0n), 0n);
    if (total !== 0n) {
      return this.fail(`The splits are out of balance by ${entryText(total)}.`, null);
    }
    // An edited transaction may move out of this account entirely, such as a
    // purchase entered on the wrong card (#364); a new one must belong here.
    if (!this.editing && !splits.some((split) => split.account === state.account)) {
      return this.fail("One split must be in this register's account.", null);
    }
    return splits;
  }

  readTwoAccounts() {
    // This account's split and the other account's; undefined, once said why, if
    // they cannot be saved.
    const up = entryUnits(this.draft.increase);
    const down = entryUnits(this.draft.decrease);
    if (up === undefined || down === undefined) {
      return this.fail("Enter a valid amount.", this.increase);
    }
    let value = up ?? (down === null ? null : -down);
    let quantity = null;
    if (this.security) {
      quantity = this.quantityOf(this.draft, value ?? 0n);
      if (quantity === undefined) {
        return this.fail("Enter shares such as 12.345.", this.sharesInput);
      }
      if (quantity === null) {
        return this.fail("Enter the shares bought or sold, or a price and an amount.",
          this.sharesInput);
      }
      // Shares with no amount: a share split, or shares moved in kind.
      if (value === null) value = 0n;
    }
    if (value === null) {
      return this.fail(`Enter an amount under ${this.data.debit_label} or ${this.data.credit_label}.`,
        this.increase);
    }
    if ((up ?? down ?? 1n) <= 0n) {
      return this.fail("Amount must be greater than zero.", this.increase);
    }
    if (!this.draft.transfer) return this.fail("Choose a visible transfer account.", this.transfer);
    return [
      { account:state.account, value:entryValue(value), handle:this.draft.handles[0], quantity },
      { account:this.draft.transfer, value:entryValue(-value), handle:this.draft.handles[1] },
    ];
  }

  keepsReconciled(splits) {
    // A split reconciled against a statement that would change or go asks first (#403).
    const changed = this.row.splits.filter((old) => old.reconciled && !splits.some((split) =>
      split.handle === old.handle && split.account === old.account
      && BigInt(split.value[0]) === entryUnits(old.value, "dot")));
    return !changed.length || window.confirm(
      `This changes a split already reconciled against a statement (${changed.map(
        (split) => split.account_name).join(", ")}). Save anyway?`);
  }

  async save(splits) {
    try {
      await post("/api/register/entry", {
        handle:this.stored, date:this.draft.date, num:this.draft.num,
        description:this.draft.description.trim(), splits,
      });
      delete state.entryDrafts[this.key];
      if (this.editing && !splits.some((split) => split.account === state.account)) {
        state.editing = null;
        say(`Saved ${this.draft.description.trim()}; it moved out of this register.`);
      } else if (this.editing) {
        state.editing = null;
        say(`Saved changes to ${this.draft.description.trim()}.`);
      } else {
        state.entryLastDate = this.draft.date;
        say(`Posted ${this.draft.description.trim()}.`);
      }
      render();
      return true;
    } catch (error) {
      if (!this.draft.split && this.holdsShares.has(this.draft.transfer)
          && ["transaction.quantity.required", "transaction.quantity.conversion"]
            .includes(error.code)) {
        // This row's Shares are its own account's; the other account's are typed on
        // that account's split line.
        const other = this.accounts.find((item) => item.handle === this.draft.transfer);
        this.openSplits("line-1-shares");
        say(`Enter the shares for ${other.full_name} on its split line.`, "error");
        return false;
      }
      say(error.message, "error");
      return false;
    }
  }

  async move(step) {
    // Up/Down: save this row if it changed, then edit the one above or below.
    // Below the last transaction is the blank row.
    const order = this.data.rows.map((item) => item.split);
    const index = this.editing ? order.indexOf(this.row.split) : order.length;
    const target = index + step;
    if (target < 0 || (!this.editing && target >= order.length)) return;
    if (!this.editing && this.draft.dirty && !(await this.commit())) return;
    await editRow(target < order.length ? order[target] : null);
  }

  cancel() {
    delete state.entryDrafts[this.key];
    if (this.editing) state.editing = null;
    render();
  }

  keys(event) {
    if ((event.ctrlKey && event.key === "End") || (event.shiftKey && event.key === "PageDown")) {
      // To the blank transaction, saving the row left if it changed (GnuCash's Blank).
      event.preventDefault();
      editRow(null);
    } else if ((event.key === "ArrowUp" || event.key === "ArrowDown")
        && event.target.tagName === "INPUT" && !event.altKey && !event.ctrlKey) {
      event.preventDefault();
      this.move(event.key === "ArrowUp" ? -1 : 1);
    } else if (event.key === "Enter" && event.target.tagName !== "BUTTON") {
      event.preventDefault();
      this.commit();
    } else if (event.key === "Escape") {
      event.preventDefault();
      this.cancel();
    }
  }

  // ------------------------------------------------------------- the table rows

  mainRow() {
    return el("tr", { class:"entry-row", onkeydown:(event) => this.keys(event) },
      el("td", {}, this.dateInput), el("td", {}, this.numInput), el("td", {}, this.descriptionField),
      el("td", {}, this.draft.split ? el("span", { class:"muted" }, "-- Split --") : this.transfer),
      el("td", { class:"muted" }, this.editing ? this.row.reconcile : ""),
      this.trades ? el("td", { class:"num" }, this.draft.split ? null : this.sharesInput) : null,
      this.trades ? el("td", { class:"num" }, this.draft.split ? null : this.priceInput) : null,
      el("td", { class:"num" }, this.draft.split ? null : this.increase),
      el("td", { class:"num" }, this.draft.split ? null : this.decrease),
      el("td", {}),
      el("td", {}, el("div", { class:"row" }, this.splitButton, this.saveButton, this.cancelButton)));
  }

  makeImbalanceRow() {
    return el("tr", { class:"entry-row entry-line" },
      el("td", {}), el("td", {}), el("td", { class:"muted" }, "Imbalance"),
      el("td", {}), el("td", {}), ...(this.trades ? [el("td", {}), el("td", {})] : []),
      el("td", {}), el("td", {}), this.imbalance, el("td", {}));
  }

  lineRow(line, index) {
    const label = `${this.editing ? "Edited" : "New"} split ${index + 1}`;
    const memo = el("input", { value:line.memo, placeholder:"Memo", "aria-label":`${label} memo` });
    this.focusable[`line-${index}`] = memo;
    const grow = () => {
      // A trailing empty line is always ready for the next split; it is added
      // in place, so the field being typed in keeps the cursor.
      if (index !== this.draft.lines.length - 1) return;
      const next = blankLine();
      this.draft.lines.push(next);
      this.imbalanceRow.before(this.lineRow(next, this.draft.lines.length - 1));
    };
    memo.addEventListener("input", () => { line.memo = memo.value; this.touch(); grow(); });
    const account = this.accountSelect(line.account, this.accounts, `${label} account`, (value) => {
      line.account = value;
      if (value) this.takeRest(line);
      grow();
      this.updateImbalance();
      if (!this.trades && this.holdsShares.has(value)) {
        // The register gains its Shares and Price columns; the draft is kept.
        state.registerTrades = state.account;
        render();
      }
    }, "(choose account)");
    const [up, down] = this.amountPair(line, label);
    line.nodes = { up, down };
    up.addEventListener("input", grow);
    down.addEventListener("input", grow);
    const [lineShares, linePrice] = this.trades
      ? this.tradeInputs(line, label, up, down, () => line.account) : [null, null];
    lineShares?.addEventListener("input", grow);
    if (lineShares) this.focusable[`line-${index}-shares`] = lineShares;
    return el("tr", { class:"entry-row entry-line", onkeydown:(event) => this.keys(event) },
      el("td", {}), el("td", {}), el("td", {}, earlierEntries(memo, entryChoices("memo",
        () => ({ description:this.draft.description, exclude:this.stored })))),
      el("td", {}, account), el("td", {}),
      this.trades ? el("td", { class:"num" }, lineShares) : null,
      this.trades ? el("td", { class:"num" }, linePrice) : null,
      el("td", { class:"num" }, up),
      el("td", { class:"num" }, down),
      el("td", {}), el("td", {}));
  }

  takeFocus() {
    const wanted = state.entryFocus?.key === this.key
      ? this.focusable[state.entryFocus.field] : null;
    if (wanted || (this.editing && state.editing?.focus)) {
      state.entryFocus = null;
      if (state.editing) state.editing.focus = false;
      setTimeout(() => (wanted || this.description).focus(), 0);
    }
  }
}

function registerEntry(data, usable, row) {
  return new RegisterEntry(data, usable, row).rows();
}

async function showEntry() {
  if (!state.accounts.length) state.accounts = await get("/api/accounts");
  const claimData = await get("/api/fsa/claims");
  const openClaims = (claimData.claims || []).filter(
    (claim) => !["fully_reimbursed", "closed"].includes(claim.status));
  const usable = state.accounts.filter((a) => !a.placeholder && !a.hidden && a.depth > 0);
  const options = (name) => el("select", { name },
    usable.map((a) => el("option", { value: a.full_name }, a.full_name)));

  const addDescription = el("input", { name: "description", required: "required" });
  const addNotes = el("textarea", { name: "notes", rows: "3" });
  const form = el("form", { class: "entry", onsubmit: async (event) => {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(event.target).entries());
    try {
      await post("/api/transaction", data);
      say("Transaction posted.");
      event.target.reset();
    } catch (error) { say(error.message, "error"); }
  } },
    el("label", {}, "Date",
      el("input", { type: "date", name: "date", value: new Date().toISOString().slice(0, 10) })),
    el("label", {}, "Description", earlierEntries(addDescription, entryChoices("description"))),
    el("label", {}, "Notes", earlierEntries(addNotes,
      entryChoices("notes", () => ({ description:addDescription.value })))),
    el("label", {}, "From (money leaves)", options("from")),
    el("label", {}, "To (money arrives)", options("to")),
    el("label", {}, "Amount", el("input", { name: "amount", required: "required", placeholder: "0.00" })),
    el("label", { class: "investment-activity", hidden: "hidden" },
      "Investment activity (optional)",
      el("select", { name: "investment_activity" },
        el("option", { value: "" }, "Ordinary transaction"),
        el("option", { value: "contribution" }, "Contribution"),
        el("option", { value: "withdrawal" }, "Taxable withdrawal"),
        el("option", { value: "retirement_distribution" }, "Retirement distribution"),
        el("option", { value: "dividend" }, "Reinvested dividend"),
        el("option", { value: "interest" }, "Reinvested interest"),
        el("option", { value: "fee" }, "Investment fee"),
        el("option", { value: "rollover" }, "Retirement rollover"))),
    openClaims.length ? el("label", {}, "FSA claim (optional)",
      el("select", { name: "fsa_claim" },
        el("option", { value: "" }, "Do not attach"),
        openClaims.map((claim) => el("option", { value: claim.handle },
          `${claim.service_date} ${claim.provider || claim.description || "FSA claim"}`)))) : null,
    openClaims.length ? el("label", {}, "FSA claim role",
      el("select", { name: "fsa_role" },
        el("option", { value: "payment" }, "Healthcare payment"),
        el("option", { value: "refund" }, "Provider refund"),
        el("option", { value: "reimbursement" }, "FSA reimbursement"),
        el("option", { value: "repayment" }, "Repaid to the FSA"),
        el("option", { value: "direct_payment" }, "Paid from the FSA card"),
        el("option", { value: "direct_refund" }, "Refunded to the FSA card"))) : null,
    el("button", { class: "action primary", type: "submit" }, "Post"));

  // Investment activity applies only to an investment or retirement account (#383).
  const investing = new Set(usable.filter((a) => ["INVESTMENT", "RETIREMENT"].includes(a.type))
    .map((a) => a.full_name));
  const showInvestment = () => {
    form.querySelector(".investment-activity").hidden = !(
      investing.has(form.elements.from.value) || investing.has(form.elements.to.value)
      || form.elements.investment_activity.value);
  };
  form.elements.from.addEventListener("change", showInvestment);
  form.elements.to.addEventListener("change", showInvestment);
  form.addEventListener("reset", () => setTimeout(showInvestment, 0));
  showInvestment();
  return el("div", {},
    el("p", { class: "note" },
      "Two-split entry. For anything more involved, use the desktop interface."),
    el("div", { class: "panel panel-pad-16" }, form));
}
