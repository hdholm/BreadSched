// Accounts, their settings editors, transaction documents, FSA claims,
// reconciliation, and the register.

function openFsaYearsEditor(account) {
  const backdrop = el("div", {
    class:"detail-backdrop",
    onclick:(event)=>{ if (event.target === backdrop) backdrop.remove(); },
  });
  const rows = el("div", { class:"stack" });
  const addRow = (year={}) => {
    const row = el("div", { class:"row" },
      el("input", { type:"date", value:year.start || "", title:"Funding year start" }),
      el("input", { type:"date", value:year.through || "", title:"Funding year through" }),
      el("input", { value:year.election || "", placeholder:"Election" }),
      el("input", { type:"date", value:year.runout_through || "", title:"Run-out through" }),
      el("input", { value:year.carryover_limit || "", placeholder:"Carryover limit",
        title:"The most unused election the plan carries into the next plan year" }),
      el("input", { type:"date", value:year.grace_through || "",
        title:"Grace period through: services up to it may be claimed against this year" }));
    row.append(el("button", { class:"action", type:"button", onclick:()=>row.remove() }, "Remove"));
    rows.append(row);
  };
  (account.fsa_years || []).forEach(addRow);
  const dependentCare = el("input", { type:"checkbox", name:"dependent_care",
    checked:account.fsa_dependent_care ? "checked" : null });
  const save = async () => {
    const years = Array.from(rows.children).map((row) => {
      const inputs = row.querySelectorAll("input");
      return {
        start: inputs[0].value, through: inputs[1].value,
        election: inputs[2].value.trim(), runout_through: inputs[3].value,
        carryover_limit: inputs[4].value.trim() || null, grace_through: inputs[5].value || null,
      };
    });
    await post("/api/account/fsa-years", { handle:account.handle, years,
      dependent_care:dependentCare.checked });
    backdrop.remove();
    say("FSA funding years saved.");
    render();
  };
  const body = el("section", { class:"detail-dialog wide" },
    el("h2", {}, `FSA funding years — ${account.full_name}`),
    el("p", { class:"note" },
      "Election availability is independent of the custodial ledger balance. "
      + "A run-out date permits explicitly assigned prior-year claims after year-end."),
    el("label", {}, dependentCare, " Dependent care FSA: pays only what has been contributed "
      + "so far; claims need no EOB; nothing carries over"),
    rows,
    el("div", { class:"toolbar" },
      el("button", { class:"action", type:"button", onclick:()=>addRow() }, "Add funding year"),
      el("span", { class:"spacer" }),
      el("button", { class:"action", type:"button", onclick:()=>backdrop.remove() }, "Cancel"),
      el("button", { class:"action primary", type:"button", onclick:()=>save().catch((error)=>say(error.message,"error")) }, "Save")));
  backdrop.append(body);
  document.body.append(backdrop);
}

// How an ordinary asset (a car, furniture) loses value; nothing is posted.
function openDepreciationEditor(account) {
  const terms = account.depreciation;
  const backdrop = el("div", {
    class:"detail-backdrop",
    onclick:(event)=>{ if (event.target === backdrop) backdrop.remove(); },
  });
  const on = el("input", { type:"checkbox", checked:terms.percent ? "checked" : null });
  const percent = el("input", { inputmode:"decimal", value:terms.percent || terms.proposed,
    "aria-label":"Percent of its value lost each year" });
  const value = el("input", { inputmode:"decimal", placeholder:"Optional",
    value:terms.stated_value == null ? "" : money(terms.stated_value) });
  const valuedOn = el("input", { type:"date", value:terms.valued_on || "" });
  const sync = () => {
    for (const field of [percent, value, valuedOn]) field.disabled = !on.checked;
  };
  on.addEventListener("change", sync);
  sync();
  const save = async () => {
    await post("/api/account/depreciation", {
      handle:account.handle, percent:on.checked ? percent.value.trim() || "0" : "",
      stated_value:value.value.trim(), valued_on:valuedOn.value,
    });
    backdrop.remove();
    say(on.checked ? `${account.name} loses value over time.` : `${account.name} keeps its value.`);
    render();
  };
  backdrop.append(el("section", {class:"detail-dialog", role:"dialog",
    "aria-label":"Loss of value"},
    el("h2", {}, `Loss of value — ${account.full_name}`),
    el("p", {class:"note"},
      "For things that are worth less each year, such as a car, furniture, or appliances. "
      + "Net worth, the Dashboard, and the Projection use the reduced value. Nothing is "
      + "posted: the register keeps what you paid."),
    el("label", {class:"row"}, on, " Loses value over time"),
    el("div", {class:"scenario-fields"},
      el("label", {}, "Percent of its value each year", percent)),
    el("p", {class:"note"}, "Each purchase loses value from its own date. If you know what "
      + "it was worth on a later date, enter that and it continues from there."),
    el("div", {class:"scenario-fields"},
      el("label", {}, "Known value", value),
      el("label", {}, "Worth that on", valuedOn)),
    el("div", {class:"toolbar"},
      el("span", {class:"spacer"}),
      el("button", {class:"action", type:"button", onclick:()=>backdrop.remove()}, "Cancel"),
      el("button", {class:"action primary", type:"button",
        onclick:()=>save().catch((error)=>say(error.message,"error"))}, "Save"))));
  document.body.append(backdrop);
}

function openCardPaymentEditor(account, accounts) {
  const backdrop = el("div", {
    class:"detail-backdrop",
    onclick:(event)=>{ if (event.target === backdrop) backdrop.remove(); },
  });
  const full = el("input", {
    type:"checkbox", checked:account.pays_in_full ? "checked" : null,
  });
  const usual = el("input", {
    inputmode:"decimal", value:account.usual_payment || "", placeholder:"100.00",
  });
  const day = el("input", {
    type:"number", min:"1", max:"28", value:account.payment_day || "",
    placeholder:"1–28",
  });
  const sources = accounts.filter((item)=>
    !item.placeholder && ["BANK", "CASH"].includes(item.type)
    && (!item.hidden || item.handle === account.card_payment_account));
  const payment = el("select", {},
    el("option", {value:""}, "Choose when recording payment"),
    sources.map((item)=>el("option", {
      value:item.handle,
      selected:item.handle === account.card_payment_account ? "selected" : null,
    }, item.full_name)));
  const sync = () => { usual.disabled = full.checked; };
  full.addEventListener("change", sync);
  sync();
  const save = async () => {
    await post("/api/account/card", {
      handle:account.handle,
      pays_in_full:full.checked,
      usual_payment:usual.value.trim(),
      payment_day:day.value,
      payment_account:payment.value,
    });
    backdrop.remove();
    say("Credit-card payment settings saved.");
    render();
  };
  const body = el("section", {class:"detail-dialog"},
    el("h2", {}, `Card payment — ${account.full_name}`),
    el("p", {class:"note"},
      "The account owns this monthly payment definition. An explicit scheduled "
      + "payment takes precedence, so the same card is never forecast twice."),
    el("label", {class:"row"}, full, " Pay the current balance in full"),
    el("label", {}, "Usual payment when carrying a balance", usual),
    el("label", {}, "Payment day", day),
    el("label", {}, "Paid from", payment),
    el("div", {class:"toolbar"},
      el("span", {class:"spacer"}),
      el("button", {class:"action", type:"button", onclick:()=>backdrop.remove()},
        "Cancel"),
      el("button", {class:"action primary", type:"button",
        onclick:()=>save().catch((error)=>say(error.message,"error"))}, "Save")));
  backdrop.append(body);
  document.body.append(backdrop);
}

async function openLoanEditor() {
  const options = await get("/api/loan/options");
  if (!options.liabilities.length || !options.expenses.length
      || !options.payment_accounts.length) {
    throw new Error("A loan needs a visible liability, interest expense, and Bank or Cash account.");
  }
  const backdrop = el("div", {
    class:"detail-backdrop",
    onclick:(event)=>{ if (event.target === backdrop) backdrop.remove(); },
  });
  const field = (label, control) => el("label", {}, label, control);
  const select = (items) => el("select", {}, items.map((item)=>
    el("option", {value:item.handle}, item.name)));
  const name = el("input", {placeholder:"Mortgage"});
  const principal = el("input", {inputmode:"decimal", placeholder:"200000.00"});
  const rate = el("input", {inputmode:"decimal", placeholder:"6.0"});
  const years = el("input", {type:"number", min:"1", max:"100", value:"25"});
  const start = el("input", {type:"date", value:new Date().toISOString().slice(0, 10)});
  const liability = select(options.liabilities);
  const interest = select(options.expenses);
  const payment = select(options.payment_accounts);
  const opening = el("input", {type:"checkbox", checked:"checked"});
  const preview = el("div", {class:"stack"});
  const values = () => ({
    name:name.value.trim(), principal:principal.value.trim(), annual_rate:rate.value.trim(),
    years:years.value, start:start.value, liability:liability.value,
    interest_account:interest.value, payment_account:payment.value,
    opening_balance:opening.checked,
  });
  const showPreview = async () => {
    const result = await post("/api/loan/preview", values());
    preview.replaceChildren(
      el("p", {class:"note"},
        `Monthly payment ${money(result.payment)}; total interest ${money(result.total_interest)}.`),
      table(["Payment", {label:"Amount", num:true}, {label:"Interest", num:true},
        {label:"Principal", num:true}, {label:"Balance", num:true}],
      result.rows.map((row)=>el("tr", {},
        el("td", {}, row.period),
        el("td", {class:"num"}, money(row.payment)),
        el("td", {class:"num"}, money(row.interest)),
        el("td", {class:"num"}, money(row.principal)),
        el("td", {class:"num"}, money(row.balance))))));
  };
  const save = async () => {
    const result = await post("/api/loan/save", values());
    backdrop.remove();
    say(`${result.name} created with a monthly payment of ${money(result.payment)}.`);
    render();
  };
  const body = el("section", {class:"detail-dialog wide"},
    el("h2", {}, "Set up a loan"),
    el("p", {class:"note"},
      "Preview the calculated principal and interest split before creating the formula schedule."),
    field("Name", name), field("Amount borrowed", principal),
    field("Annual rate (%)", rate), field("Term (years)", years),
    field("First payment", start), field("Loan account", liability),
    field("Interest expense", interest), field("Paid from", payment),
    el("label", {class:"row"}, opening,
      " Record what is currently owed as an opening balance"),
    preview,
    el("div", {class:"toolbar"},
      el("button", {class:"action", type:"button",
        onclick:()=>showPreview().catch((error)=>say(error.message,"error"))}, "Preview"),
      el("span", {class:"spacer"}),
      el("button", {class:"action", type:"button", onclick:()=>backdrop.remove()}, "Cancel"),
      el("button", {class:"action primary", type:"button",
        onclick:()=>save().catch((error)=>say(error.message,"error"))}, "Create loan")));
  backdrop.append(body);
  document.body.append(backdrop);
}

// Each security's cost basis: open lots, sales (each can name its lots), and gains.
async function openHoldings(expanded = null) {
  const data = await get("/api/holdings");
  document.querySelector(".holdings-backdrop")?.remove();
  const backdrop = el("div", {
    class:"detail-backdrop holdings-backdrop",
    onclick:(event)=>{ if (event.target === backdrop) backdrop.remove(); },
  });
  const optional = (value) => value === null ? "—" : money(value);
  const rows = data.holdings.map((item) => el("tr", {},
    el("td", {}, item.name),
    el("td", { class:"num" }, item.quantity),
    el("td", { class:"num" }, money(item.cost)),
    el("td", { class:"num" }, optional(item.market_value)),
    el("td", { class:item.unrealized_gain === null ? "num" : cls(item.unrealized_gain) },
      optional(item.unrealized_gain))));
  const details = data.holdings.map((item) => el("details", { class:"panel holding",
      open:item.account === expanded ? "" : null },
    el("summary", {}, `${item.name}: ${item.text}`),
    item.lots.length ? table(["Bought", { label:"Shares", num:true }, { label:"Cost", num:true }],
      item.lots.map((lot) => el("tr", {}, el("td", {}, lot.acquired),
        el("td", { class:"num" }, lot.quantity), el("td", { class:"num" }, money(lot.cost)))))
      : el("p", { class:"note" }, "No shares held."),
    item.sales.length ? table(["Sold", { label:"Shares", num:true },
      { label:"Proceeds", num:true }, { label:"Cost", num:true }, { label:"Gain", num:true },
      "Lots", ""],
      item.sales.map((sale) => el("tr", {}, el("td", {}, sale.sold),
        el("td", { class:"num" }, sale.quantity), el("td", { class:"num" }, money(sale.proceeds)),
        el("td", { class:"num" }, money(sale.cost)),
        el("td", { class:cls(sale.gain) }, money(sale.gain)),
        el("td", {}, sale.specific ? "named lots" : "account's method"),
        el("td", {}, el("button", { class:"action", type:"button",
          "aria-label":`Choose the lots sold on ${sale.sold}`,
          onclick:()=>openSaleLots(sale.transaction, sale.split,
            () => openHoldings(item.account).catch((error) => say(error.message, "error")))
            .catch((error)=>say(error.message, "error")) }, "Choose lots…"))))) : null,
    item.moves.length ? el("ul", { class:"holding-moves" },
      ...item.moves.map((move) => el("li", {}, move.text))) : null,
    ...item.problems.map((problem) => el("p", { class:"note neg" }, problem))));
  backdrop.append(el("section", { class:"detail-dialog holdings-dialog" },
    el("h2", {}, "Holdings and cost basis"),
    el("p", { class:"note" },
      "Lots come from each security account's transactions: a sale takes the lots it "
      + "names, otherwise the oldest shares first, or the average cost where the account "
      + "says so. Gains compare with the latest quote; the lots are never stored."),
    data.holdings.length
      ? table(["Holding", { label:"Shares", num:true }, { label:"Cost", num:true },
          { label:"Market value", num:true }, { label:"Unrealized", num:true }], rows)
      : el("p", { class:"note" }, "No security holdings."),
    ...(data.charts || []).map((chart) => modelChart(chart, { collapseTable: true })),
    ...details,
    el("div", { class:"toolbar" }, el("span", { class:"spacer" }),
      el("button", { class:"action", type:"button",
        onclick:()=>openRealizedGains(null).catch((error)=>say(error.message, "error")) },
        "Realized gains…"),
      el("button", { class:"action", type:"button", onclick:()=>backdrop.remove() }, "Close"))));
  document.body.append(backdrop);
}

// Name the lots one sale sells; shares left unassigned sell by the account's method.
async function openSaleLots(transaction, split, onSaved) {
  const query = `transaction=${encodeURIComponent(transaction)}&split=${encodeURIComponent(split)}`;
  const data = await get(`/api/holdings/sale-lots?${query}`);
  const backdrop = el("div", {
    class:"detail-backdrop",
    onclick:(event)=>{ if (event.target === backdrop) backdrop.remove(); },
  });
  const named = Object.fromEntries(data.picks.map((pick) => [pick.lot, pick.quantity]));
  const inputs = data.offered.map((lot) => ({ lot, input: el("input", {
    value:named[lot.lot] || "", placeholder:"0", inputmode:"decimal",
    "aria-label":`Shares to sell from the lot bought ${lot.acquired}` }) }));
  const message = el("p", { class:"note neg", role:"alert" });
  const store = async (picks) => {
    try {
      await post("/api/holdings/sale-lots", { transaction, split, picks });
    } catch (error) { message.textContent = error.message; return; }
    backdrop.remove();
    if (onSaved) onSaved();
  };
  const method = data.method === "average" ? "average cost" : "oldest shares first";
  backdrop.append(el("section", { class:"detail-dialog" },
    helpHeading("Choose the lots a sale sells", "specific-lots"),
    el("p", {}, data.sale),
    el("p", { class:"note" }, "Enter the shares to sell from each lot. Shares you do not "
      + `assign are sold by the account's method (${method}).`),
    inputs.length ? table(["Lot", "Shares to sell"], inputs.map(({ lot, input }) =>
      [lot.text, input])) : el("p", { class:"note" }, "No lots were held before this sale."),
    message,
    el("div", { class:"toolbar" }, el("span", { class:"spacer" }),
      el("button", { class:"action", type:"button", onclick:()=>backdrop.remove() }, "Cancel"),
      el("button", { class:"action", type:"button", onclick:()=>store([]) },
        "Use the account's method"),
      el("button", { class:"action primary", type:"button", onclick:()=>store(
        inputs.filter(({ input }) => input.value.trim() && Number(input.value) !== 0)
          .map(({ lot, input }) => ({ lot:lot.lot, quantity:input.value.trim() }))) },
        "Save"))));
  document.body.append(backdrop);
}

// Realized gains by year, with every sale and the lots it took; prints on its own.
async function openRealizedGains(year) {
  const data = await get(year ? `/api/realized-gains?year=${year}` : "/api/realized-gains");
  document.querySelector(".gains-backdrop")?.remove();
  const backdrop = el("div", {
    class:"detail-backdrop gains-backdrop printable-dialog",
    onclick:(event)=>{ if (event.target === backdrop) backdrop.remove(); },
  });
  const choice = el("select", { "aria-label":"Year",
    onchange:()=>openRealizedGains(choice.value || null)
      .catch((error)=>say(error.message, "error")) },
    el("option", { value:"" }, "All years"),
    ...data.available_years.slice().reverse().map((value) =>
      el("option", { value:String(value) }, String(value))));
  choice.value = data.year ? String(data.year) : "";
  const reopen = () => openRealizedGains(data.year)
    .catch((error) => say(error.message, "error"));
  const totals = data.years.map((total) => el("tr", {},
    el("td", {}, String(total.year)), el("td", {}, total.currency || "mixed"),
    el("td", { class:"num" }, String(total.sales)),
    el("td", { class:"num" }, money(total.proceeds)),
    el("td", { class:"num" }, money(total.cost)),
    el("td", { class:cls(total.gain) }, money(total.gain))));
  const sales = data.sales.map((sale) => el("tr", {},
    el("td", {}, sale.sold), el("td", {}, sale.account_name),
    el("td", { class:"num" }, sale.quantity), el("td", { class:"num" }, money(sale.proceeds)),
    el("td", { class:"num" }, money(sale.cost)), el("td", { class:cls(sale.gain) }, money(sale.gain)),
    el("td", {}, ...sale.lots.map((lot) => el("div", {}, lot.text))),
    el("td", {}, sale.specific ? "named lots" : "account's method"),
    el("td", { class:"screen-only" }, el("button", { class:"action", type:"button",
      "aria-label":`Choose the lots sold on ${sale.sold}`,
      onclick:()=>openSaleLots(sale.transaction, sale.split, reopen)
        .catch((error)=>say(error.message, "error")) }, "Choose lots…"))));
  backdrop.append(el("section", { class:"detail-dialog gains-dialog" },
    helpHeading("Realized gains", "specific-lots"),
    el("p", { class:"note" }, "Each sale's gain is its proceeds less the cost of the lots it "
      + "took. Amounts in different currencies are totalled separately."),
    el("div", { class:"toolbar screen-only" }, el("label", {}, "Year ", choice)),
    el("h3", {}, data.year ? `By year: ${data.year}` : "By year"),
    totals.length ? table(["Year", "Currency", { label:"Sales", num:true },
      { label:"Proceeds", num:true }, { label:"Cost", num:true }, { label:"Gain", num:true }], totals)
      : el("p", { class:"note" }, "No sales."),
    el("h3", {}, "Sales"),
    sales.length ? table(["Sold", "Account", { label:"Shares", num:true },
      { label:"Proceeds", num:true }, { label:"Cost", num:true }, { label:"Gain", num:true },
      "Lots", "Chosen by", ""], sales) : el("p", { class:"note" }, "No sales."),
    ...data.problems.map((problem) => el("p", { class:"note neg" }, problem)),
    el("div", { class:"toolbar screen-only" }, el("span", { class:"spacer" }),
      el("button", { class:"action", type:"button", onclick:printDialog }, "Print"),
      el("button", { class:"action", type:"button", onclick:()=>backdrop.remove() }, "Close"))));
  document.body.append(backdrop);
}

// One calendar year: gains by term, tax-relevant accounts and tags, income by source.
async function openTaxYear(year) {
  const data = await get(year ? `/api/tax-year?year=${year}` : "/api/tax-year");
  document.querySelector(".tax-backdrop")?.remove();
  const backdrop = el("div", {
    class:"detail-backdrop tax-backdrop printable-dialog",
    onclick:(event)=>{ if (event.target === backdrop) backdrop.remove(); },
  });
  const years = data.available_years.includes(data.year)
    ? data.available_years : [data.year, ...data.available_years];
  const choice = el("select", { "aria-label":"Tax year",
    onchange:()=>openTaxYear(choice.value).catch((error)=>say(error.message, "error")) },
    ...years.map((value) => el("option", { value:String(value) }, String(value))));
  choice.value = String(data.year);
  const reopen = () => openTaxYear(data.year).catch((error) => say(error.message, "error"));
  const gainTotals = data.gain_totals.map((total) => el("tr", {},
    el("td", {}, total.label), el("td", {}, total.currency),
    el("td", { class:"num" }, String(total.lines)),
    el("td", { class:"num" }, money(total.proceeds)), el("td", { class:"num" }, money(total.cost)),
    el("td", { class:cls(total.gain) }, money(total.gain))));
  const gains = data.gains.map((line) => el("tr", {},
    el("td", {}, line.account_name), el("td", { class:"num" }, line.quantity),
    el("td", {}, line.acquired || "Various"), el("td", {}, line.sold), el("td", {}, line.label),
    el("td", { class:"num" }, money(line.proceeds)), el("td", { class:"num" }, money(line.cost)),
    el("td", { class:cls(line.gain) }, money(line.gain))));
  const accounts = data.accounts.map((item) => el("tr", {},
    el("td", {}, item.name), el("td", {}, item.currency),
    el("td", { class:"num" }, String(item.transactions)),
    el("td", { class:cls(item.amount) }, money(item.amount)), el("td", {}, item.marked_by)));
  const tags = data.tags.map((item) => el("tr", {},
    el("td", {}, item.tag), el("td", {}, item.currency),
    el("td", { class:"num" }, String(item.transactions)),
    el("td", { class:"num" }, money(item.spent)), el("td", { class:"num" }, money(item.received))));
  const income = [
    ...data.income.map((item) => el("tr", {},
      el("td", {}, item.name), el("td", {}, item.currency),
      el("td", { class:"num" }, String(item.transactions)),
      el("td", { class:cls(item.amount) }, money(item.amount)))),
    ...data.income_totals.map((total) => el("tr", { class:"total" },
      el("td", {}, "Total"), el("td", {}, total.currency), el("td", {}),
      el("td", { class:cls(total.amount) }, money(total.amount)))),
  ];
  const num = (label) => ({ label, num:true });
  backdrop.append(el("section", { class:"detail-dialog tax-dialog" },
    helpHeading(`Tax year ${data.year}`, "tax-year"),
    el("p", { class:"note" }, "Calendar year, US rules: a lot is long-term when sold more than "
      + "a year after its purchase. Amounts in different currencies are totalled separately. "
      + "This summarizes the book; it is not tax advice or a tax form."),
    el("div", { class:"toolbar screen-only" }, el("label", {}, "Year ", choice),
      el("button", { class:"action", type:"button",
        onclick:()=>openTaxMarks(reopen).catch((error)=>say(error.message, "error")) },
      "Tax-relevant accounts and tags…")),
    el("h3", {}, "Realized gains by term"),
    gainTotals.length ? table(["Term", "Currency", num("Lines"), num("Proceeds"), num("Cost"),
      num("Gain")], gainTotals) : el("p", { class:"note" }, "No sales this year."),
    gains.length ? table(["Security", num("Shares"), "Acquired", "Sold", "Term", num("Proceeds"),
      num("Cost"), num("Gain")], gains) : null,
    el("h3", {}, "Tax-relevant accounts"),
    accounts.length ? table(["Account", "Currency", num("Transactions"), num("Total"),
      "Marked by"], accounts) : el("p", { class:"note" }, "No account is marked tax-relevant."),
    el("h3", {}, "Tax-relevant tags"),
    tags.length ? table(["Tag", "Currency", num("Transactions"), num("Spent"), num("Received")],
      tags) : el("p", { class:"note" }, "No tag is marked tax-relevant."),
    el("h3", {}, "Income by source"),
    income.length ? table(["Source", "Currency", num("Transactions"), num("Amount")], income)
      : el("p", { class:"note" }, "No income this year."),
    ...data.problems.map((problem) => el("p", { class:"note neg" }, problem)),
    el("div", { class:"toolbar screen-only" }, el("span", { class:"spacer" }),
      el("button", { class:"action", type:"button", onclick:printDialog }, "Print"),
      el("button", { class:"action", type:"button", onclick:()=>backdrop.remove() }, "Close"))));
  document.body.append(backdrop);
}

// Choose the accounts (with those beneath them) and tags the tax year totals.
async function openTaxMarks(onSaved) {
  const data = await get("/api/tax-marks");
  const backdrop = el("div", {
    class:"detail-backdrop tax-marks-backdrop",
    onclick:(event)=>{ if (event.target === backdrop) backdrop.remove(); },
  });
  const accountBoxes = data.accounts.map((item) => ({ item, box: el("input", {
    type:"checkbox", checked:item.relevant ? "" : null, "aria-label":`${item.name} is tax-relevant` }) }));
  const tagBoxes = data.tags.map((item) => ({ item, box: el("input", {
    type:"checkbox", checked:item.relevant ? "" : null, "aria-label":`Tag ${item.tag} is tax-relevant` }) }));
  const message = el("p", { class:"note neg", role:"alert" });
  const save = async () => {
    const accounts = {};
    for (const { item, box } of accountBoxes) {
      if (box.checked !== item.relevant) accounts[item.account] = box.checked;
    }
    const tags = {};
    for (const { item, box } of tagBoxes) {
      if (box.checked !== item.relevant) tags[item.tag] = box.checked;
    }
    try {
      await post("/api/tax-marks", { accounts, tags });
    } catch (error) { message.textContent = error.message; return; }
    backdrop.remove();
    if (onSaved) onSaved();
  };
  const origin = (item) => item.breadsched === null
    ? (item.gnucash ? "GnuCash" : "") : (item.gnucash !== item.breadsched ? "BreadSched" : "");
  backdrop.append(el("section", { class:"detail-dialog" },
    helpHeading("Tax-relevant accounts and tags", "tax-year"),
    el("p", { class:"note" }, "A marked account counts with the accounts beneath it. Until you "
      + "change it here, an account follows GnuCash's \"tax related\" mark."),
    el("h3", {}, "Tags"),
    tagBoxes.length ? table(["", "Tag"], tagBoxes.map(({ item, box }) => [box, item.tag]))
      : el("p", { class:"note" }, "The book has no tags yet."),
    el("h3", {}, "Accounts"),
    table(["", "Account", "Marked by"], accountBoxes.map(({ item, box }) =>
      [box, item.name, origin(item)])),
    message,
    el("div", { class:"toolbar" }, el("span", { class:"spacer" }),
      el("button", { class:"action", type:"button", onclick:()=>backdrop.remove() }, "Cancel"),
      el("button", { class:"action primary", type:"button", onclick:save }, "Save"))));
  document.body.append(backdrop);
}

async function openSecurityPriceEditor() {
  const data = await get("/api/commodities");
  const backdrop = el("div", {
    class:"detail-backdrop",
    onclick:(event)=>{ if (event.target === backdrop) backdrop.remove(); },
  });
  const security = el("select", {},
    el("option", { value:"" }, "New security…"),
    data.securities.map((item)=>el("option", { value:item.handle },
      `${item.mnemonic} — ${item.fullname}`)));
  const mnemonic = el("input", { placeholder:"INDEX" });
  const fullname = el("input", { placeholder:"Index fund" });
  const namespace = el("input", { value:"FUND", placeholder:"FUND" });
  const fraction = el("input", { value:"10000", inputmode:"numeric" });
  const currency = el("select", {}, data.currencies.length
    ? data.currencies.map((item)=>
        el("option", { value:item.handle }, `${item.mnemonic} — ${item.fullname}`))
    : [el("option", { value:"" }, "USD — US Dollar (create)")]);
  const when = el("input", { type:"date", value:new Date().toISOString().slice(0,10) });
  const price = el("input", { inputmode:"decimal", placeholder:"125.25" });
  const update = () => {
    const item = data.securities.find((candidate)=>candidate.handle === security.value);
    const creating = !item;
    [mnemonic, fullname, namespace, fraction].forEach((field)=>field.disabled = !creating);
    if (item) {
      mnemonic.value = item.mnemonic;
      fullname.value = item.fullname;
      namespace.value = item.namespace;
      fraction.value = item.fraction;
      if (item.price !== null) price.value = item.price;
      if (item.price_date) when.value = item.price_date;
      if (item.currency) currency.value = item.currency;
    } else {
      mnemonic.value = "";
      fullname.value = "";
      namespace.value = "FUND";
      fraction.value = "10000";
      price.value = "";
      when.value = new Date().toISOString().slice(0,10);
    }
  };
  security.addEventListener("change", update);
  const save = async () => {
    await post("/api/commodity/price", {
      commodity:security.value, mnemonic:mnemonic.value, fullname:fullname.value,
      namespace:namespace.value, fraction:fraction.value, currency:currency.value,
      date:when.value, price:price.value,
    });
    backdrop.remove();
    say("Security price saved.");
    render();
  };
  const form = el("section", { class:"detail-dialog" },
    el("h2", {}, "Security price"),
    el("p", { class:"note" },
      "Prices value the exact security quantities already stored in transactions. "
      + "They do not rewrite historical ledger amounts."),
    el("div", { class:"scenario-fields" },
      el("label", {}, "Security", security),
      el("label", {}, "Symbol", mnemonic),
      el("label", {}, "Full name", fullname),
      el("label", {}, "Namespace", namespace),
      el("label", {}, "Smallest-unit denominator", fraction),
      el("label", {}, "Quote currency", currency),
      el("label", {}, "As of", when),
      el("label", {}, "Price per unit", price)),
    el("div", { class:"toolbar" },
      el("span", { class:"spacer" }),
      el("button", { class:"action", type:"button", onclick:()=>backdrop.remove() }, "Cancel"),
      el("button", { class:"action primary", type:"button",
        onclick:()=>save().catch((error)=>say(error.message,"error")) }, "Save price")));
  backdrop.append(form);
  document.body.append(backdrop);
  update();
}

async function openCurrencyRateEditor() {
  const data = await get("/api/commodities");
  const backdrop = el("div", {
    class:"detail-backdrop",
    onclick:(event)=>{ if (event.target === backdrop) backdrop.remove(); },
  });
  const choices = () => data.currencies.map((item)=>
    el("option", { value:item.handle }, `${item.mnemonic} — ${item.fullname}`));
  const source = el("select", {}, choices());
  const target = el("select", {}, choices());
  if (data.currencies.length > 1) target.value = data.currencies[1].handle;
  const when = el("input", { type:"date", value:new Date().toISOString().slice(0,10) });
  const rate = el("input", { inputmode:"decimal", placeholder:"1.25" });
  const save = async () => {
    const quote = await post("/api/currency/quote", {
      from:source.value, to:target.value, date:when.value, rate:rate.value,
    });
    backdrop.remove();
    say(`Manual rate saved for ${quote.date} (${quote.source}).`);
    render();
  };
  backdrop.append(el("section", { class:"detail-dialog" },
    el("h2", {}, "Exchange rate"),
    el("p", { class:"note" },
      "Enter target-currency units per one source-currency unit. "
      + "The dated manual quote leaves imported quotes and ledger amounts intact. "
      + "Accounts show the selected quote date and source or a missing-quote warning."),
    el("div", { class:"scenario-fields" },
      el("label", {}, "From currency", source),
      el("label", {}, "To currency", target),
      el("label", {}, "As of", when),
      el("label", {}, "Target units per source unit", rate)),
    el("div", { class:"toolbar" },
      el("span", { class:"spacer" }),
      el("button", { class:"action", type:"button", onclick:()=>backdrop.remove() }, "Cancel"),
      el("button", { class:"action primary", type:"button",
        onclick:()=>save().catch((error)=>say(error.message,"error")) }, "Save rate"))));
  document.body.append(backdrop);
}


async function openOnlineQuotes() {
  // Choose each commodity's quote source, keep the Alpha Vantage key, and fetch.
  const data = await get("/api/quotes");
  const backdrop = el("div", {
    class:"detail-backdrop",
    onclick:(event)=>{ if (event.target === backdrop) backdrop.remove(); },
  });
  const hint = "tsp (Thrift Savings Plan funds), alphavantage (stocks and funds, with "
    + "your key), currency (exchange rates, for currencies), or a Finance::Quote method "
    + "such as usa or nyse; choose from the list";
  // Every source known here, BreadSched's own and the installed Finance::Quote's (#317).
  const choices = el("datalist", { id:"quote-source-choices" },
    ...(data.sources || []).map((name) => el("option", { value:name })));
  const entries = data.commodities.map((item) => {
    const input = el("input", { value:item.quote_source, list:"quote-source-choices",
      placeholder:item.currency ? "currency" : "none", title:hint,
      "aria-label":`Quote source for ${item.mnemonic}` });
    return { item, input };
  });
  const key = el("input", { type:"password", autocomplete:"off",
    placeholder:data.alphavantage_key ? "saved — type to replace" : "not set",
    "aria-label":"Alpha Vantage API key" });
  const results = el("div", { class:"note", role:"status" });
  const saveSources = async () => {
    const warnings = [];
    for (const { item, input } of entries) {
      if (input.value.trim() === item.quote_source) continue;
      const saved = await post("/api/quotes/source",
        { commodity:item.handle, source:input.value.trim() });
      item.quote_source = input.value.trim();
      if (saved.warning) warnings.push(`${item.mnemonic}: ${saved.warning}`);
    }
    if (key.value.trim()) {
      await post("/api/quotes/key", { key:key.value.trim() });
      key.value = "";
      key.placeholder = "saved — type to replace";
    }
    return warnings;
  };
  const fetchQuotes = async (button) => {
    button.disabled = true;
    results.textContent = "Getting quotes…";
    try {
      const warnings = await saveSources();
      const outcome = await post("/api/quotes/update", {});
      results.replaceChildren(
        ...warnings.map((text) => el("div", { class:"negative" }, text)),
        ...outcome.stored.map((item) => el("div", {},
          `${item.symbol}: ${item.price} ${item.currency} on ${item.date} (${item.source})`
          + (item.changed ? "" : ", unchanged"))),
        ...outcome.failures.map((item) => el("div", { class:"negative" },
          `${item.symbol}: not updated — ${item.reason}`)));
      if (!outcome.stored.length && !outcome.failures.length) {
        results.textContent = "No commodity has a quote source.";
      }
      render();
    } finally { button.disabled = false; }
  };
  const getButton = el("button", { class:"action primary", type:"button" }, "Get quotes");
  getButton.addEventListener("click", () => fetchQuotes(getButton)
    .catch((error) => { results.textContent = error.message; say(error.message, "error"); }));
  backdrop.append(el("section", { class:"detail-dialog" },
    helpHeading("Online quotes", "online-quotes"),
    choices,
    el("p", { class:"note" },
      "Give a security or currency a quote source, then choose Get quotes. Fetched "
      + "prices are stored with their source and date; nothing is fetched unless you ask."),
    data.commodities.length
      ? table(["Commodity", "Name", "Quote source"], entries.map(({ item, input }) =>
        [item.mnemonic, item.fullname, input]))
      : el("p", { class:"note" }, "The book has no securities or foreign currencies."),
    el("div", { class:"scenario-fields" }, el("label", {}, "Alpha Vantage API key", key)),
    el("p", { class:"note" }, `${data.finance_quote.reason}.`
      + (data.finance_quote.available ? "" : " Its other sources cannot be used.")),
    results,
    el("div", { class:"toolbar" },
      el("span", { class:"spacer" }),
      el("button", { class:"action", type:"button", onclick:()=>backdrop.remove() }, "Close"),
      el("button", { class:"action", type:"button", onclick:()=>saveSources()
        .then((warnings) => {
          if (warnings.length) {
            results.replaceChildren(...warnings.map((text) =>
              el("div", { class:"negative" }, text)));
          } else {
            results.textContent = "Sources saved.";
          }
        })
        .catch((error) => say(error.message, "error")) }, "Save sources"),
      getButton)));
  document.body.append(backdrop);
}

// Tags and linked documents for one transaction. Documents stay outside the book,
// in the attachment folder beside it; a missing file is marked, never dropped.
// A file opens only if the page can show it safely; anything else is saved.
const SAFE_DOCUMENT_TYPES = ["application/pdf", "image/png", "image/jpeg", "image/gif",
  "image/webp", "text/plain"];

async function openDocument(transaction, item) {
  if (item.kind === "web") {
    window.open(item.location, "_blank", "noopener");
    return;
  }
  const query = new URLSearchParams({ transaction, location:item.location });
  const response = await fetch(`/api/attachment/content?${query}`, { headers:apiHeaders() });
  if (!response.ok) throw new Error((await response.json()).error || response.statusText);
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const type = (response.headers.get("Content-Type") || "").split(";")[0];
  if (SAFE_DOCUMENT_TYPES.includes(type)) {
    window.open(url, "_blank", "noopener");
  } else {
    const link = el("a", { href:url, download:item.location.split(/[\\/]/).pop() });
    document.body.append(link);
    link.click();
    link.remove();
  }
  setTimeout(() => URL.revokeObjectURL(url), 60000);
}

function openTransactionDocuments(row) {
  const backdrop = el("div", {
    class:"detail-backdrop",
    onclick:(event)=>{ if (event.target === backdrop) close(); },
  });
  let changed = false;
  const close = () => { backdrop.remove(); if (changed) render(); };
  const tags = el("input", { value:row.tags.join(", "), "aria-label":"Tags",
    placeholder:"Comma-separated, e.g. Tax, Home repair" });
  const list = el("div", { class:"stack" });
  const address = el("input", { placeholder:"https://… or a file in the attachment folder",
    "aria-label":"Document address" });
  const file = el("input", { type:"file", "aria-label":"Document file" });
  const act = async (work) => {
    try {
      const result = await work();
      changed = true;
      row.tags = result.tags;
      row.documents = result.documents;
      show();
      return result;
    } catch (error) { say(error.message, "error"); return null; }
  };
  const show = () => {
    list.replaceChildren(...(row.documents.length ? row.documents.map((item) => el("div",
      { class:"row" },
      el("span", { class:item.missing ? "negative" : (item.owner === "source" ? "muted" : ""),
        title:item.missing ? `Not found at ${item.path || item.location}` : (item.path || "") },
        item.location, item.missing ? " — missing" : "",
        item.owner === "source" ? " (linked in GnuCash)" : ""),
      el("button", { class:"action", type:"button", disabled:item.missing ? "disabled" : null,
        onclick:()=>openDocument(row.handle, item).catch((error)=>say(error.message,"error")) },
        "Open"),
      item.owner === "breadsched" ? el("button", { class:"action", type:"button",
        onclick:()=>{
          const to = window.prompt(
            `Where is ${item.location} now? Give its place in the attachment folder.`,
            item.location);
          if (to) act(()=>post("/api/transaction/attachment/relink",
            { transaction:row.handle, location:item.location, to }));
        } }, "Relink…") : null,
      item.owner === "breadsched" ? el("button", { class:"action", type:"button",
        title:"Unlink; the file itself is kept",
        onclick:()=>act(()=>post("/api/transaction/attachment/remove",
          { transaction:row.handle, location:item.location })) }, "Remove") : null))
      : [el("p", { class:"muted" }, "No linked documents.")]));
  };
  show();
  const upload = async () => {
    if (!file.files.length) throw new Error("Choose a file to attach.");
    const query = new URLSearchParams({ transaction:row.handle, filename:file.files[0].name });
    const response = await fetch(`/api/attachment/upload?${query}`, {
      method:"POST", headers:{ ...apiHeaders(), "Content-Type":"application/octet-stream" },
      body:file.files[0],
    });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || response.statusText);
    file.value = "";
    return payload;
  };
  backdrop.append(el("section", { class:"detail-dialog" },
    el("h2", {}, `Tags & documents: ${row.description}`),
    el("div", { class:"scenario-fields" },
      el("label", {}, "Tags", tags),
      el("button", { class:"action", type:"button",
        onclick:()=>act(()=>post("/api/transaction/tags",
          { transaction:row.handle, tags:tags.value.split(",") })).then((result)=>{
          if (result) { tags.value = result.tags.join(", "); say("Tags saved."); }
        }) }, "Save tags")),
    el("h3", {}, "Documents"),
    list,
    el("div", { class:"toolbar" }, file,
      el("button", { class:"action", type:"button",
        title:"Copy the file into the attachment folder beside the book and link it",
        onclick:()=>act(upload) }, "Attach file")),
    el("div", { class:"toolbar" }, address,
      el("button", { class:"action", type:"button",
        onclick:()=>act(()=>post("/api/transaction/attachment/link",
          { transaction:row.handle, location:address.value })).then((result)=>{
          if (result) address.value = "";
        }) }, "Link")),
    el("div", { class:"toolbar" },
      el("span", { class:"spacer" }),
      el("button", { class:"action primary", type:"button", onclick:close }, "Done"))));
  document.body.append(backdrop);
}


async function openFsaClaimsEditor(initialHandle=null, draft=null) {
  const data = await get("/api/fsa/claims");
  const backdrop = el("div", {
    class:"detail-backdrop",
    onclick:(event)=>{ if (event.target === backdrop) backdrop.remove(); },
  });
  const list = el("div", { class:"stack" });
  const act = (work) => work().catch((error)=>say(error.message, "error"));
  let editingHandle = null;
  const service = el("input", { type:"date" });
  const provider = el("input", { placeholder:"Provider" });
  const description = el("input", { placeholder:"Description" });
  const eob = el("input", { placeholder:"EOB patient responsibility" });
  const eobNote = el("input", { placeholder:"Why the EOB changed (kept in the history)",
    "aria-label":"EOB change note" });
  // A payer covering part of this expense leaves the FSA the rest (#192).
  const payer = el("select", { "aria-label":"Payer covers part",
    title:"A reimbursable expense whose payer covers part of this bill" },
    el("option", { value:"" }, "No payer covers part"),
    ...(data.candidates.receivables || []).map((item) =>
      el("option", { value:item.handle }, item.label)));
  const paymentSelect = el("select", { multiple:"multiple", size:"5" });
  const refundSelect = el("select", { multiple:"multiple", size:"4" });
  const allocations = el("div", { class:"stack" });

  const linkValue = (item) => JSON.stringify({
    transaction:item.transaction, split:item.split,
  });
  const selectLinks = (select, links) => {
    const wanted = new Set((links || []).map((link)=>JSON.stringify(link)));
    Array.from(select.options).forEach((option)=>{ option.selected = wanted.has(option.value); });
    select._showLinked?.();
  };
  // The transactions a list links, each with Open, which shows it in its account's
  // register (#506); leaving a claim with unsaved changes asks first.
  const linkedList = (select) => {
    const shown = el("ul", { class:"note claim-linked" });
    select._showLinked = () => shown.replaceChildren(...Array.from(select.selectedOptions)
      .map((option) => el("li", {}, option.textContent, " ",
        el("button", { class:"action", type:"button",
          title:"Show this transaction in its account's register",
          onclick:()=>{
            if (claimChanged() && !window.confirm(
              "Leave this claim? Its unsaved changes are discarded.")) return;
            const link = JSON.parse(option.value);
            backdrop.remove();
            jumpTo(option.dataset.account, link.transaction);
          } }, "Open"))));
    select.addEventListener("change", () => select._showLinked());
    // A claim loaded before the list was built shows its links at once.
    select._showLinked();
    return shown;
  };
  const claimWindow = () => {
    if (!service.value) return null;
    const years = data.candidates.fsa_accounts.flatMap((account) =>
      (account.years || []).filter((year) =>
        year.start <= service.value && service.value <= year.through));
    if (!years.length) return null;
    return { start:years.map((year)=>year.start).sort()[0] };
  };
  const focusCandidateDate = (select) => {
    if (!service.value) return;
    requestAnimationFrame(() => {
      const option = Array.from(select.options).find(
        (item)=>item.dataset.date >= service.value);
      if (option) option.scrollIntoView({ block:"start" });
    });
  };
  const candidateOptions = (rows) => rows.map((item) => el("option", {
    value:linkValue(item), "data-date":item.date, "data-account":item.account,
  }, `${item.date} ${item.description} — ${item.account_name}${item.memo ? ` · ${item.memo}` : ""} — ${money(item.amount)}`));
  const refreshClaimCandidates = (paymentLinks=null, refundLinks=null) => {
    const window = claimWindow();
    const within = (item) => !window || window.start <= item.date;
    const currentPayments = paymentLinks || Array.from(paymentSelect.selectedOptions).map(
      (option)=>JSON.parse(option.value));
    const currentRefunds = refundLinks || Array.from(refundSelect.selectedOptions).map(
      (option)=>JSON.parse(option.value));
    paymentSelect.replaceChildren(...candidateOptions(data.candidates.payments.filter(within)));
    refundSelect.replaceChildren(...candidateOptions(data.candidates.refunds.filter(within)));
    selectLinks(paymentSelect, currentPayments);
    selectLinks(refundSelect, currentRefunds);
    focusCandidateDate(paymentSelect);
    focusCandidateDate(refundSelect);
  };
  service.addEventListener("change", ()=>refreshClaimCandidates());
  const addAllocation = (initial=null) => {
    const accountSelect = el("select", {}, data.candidates.fsa_accounts.map((account) =>
      el("option", { value:account.handle }, account.name)));
    const yearSelect = el("select");
    const reimburse = el("select", { multiple:"multiple", size:"4" });
    // Money paid back into the FSA, such as an over-reimbursement.
    const repay = el("select", { multiple:"multiple", size:"3", "aria-label":"Repaid to the FSA" });
    const target = el("input", { placeholder:"Target amount (optional)" });
    const rejections = el("div", { class:"stack" });
    const addRejection = (value=null) => {
      const attempted = el("input", { type:"date", value:value?.attempted_on || "" });
      const amount = el("input", { placeholder:"Rejected amount",
        value:value?.amount ? money(value.amount[0] / value.amount[1]) : "" });
      const reason = el("input", { placeholder:"Reason", value:value?.reason || "" });
      const row = el("div", { class:"row" }, attempted, amount, reason,
        el("button", { class:"action", type:"button", onclick:()=>row.remove() }, "Remove"));
      row._rejectionFields = { attempted, amount, reason };
      rejections.append(row);
    };
    const refresh = () => {
      const account = data.candidates.fsa_accounts.find(
        (item)=>item.handle === accountSelect.value);
      const wantedYear = initial?.funding_year_start || yearSelect.value;
      yearSelect.replaceChildren(...((account?.years || []).map((year) =>
        el("option", { value:year.start }, `${year.start} – ${year.through}`))));
      if (wantedYear) yearSelect.value = wantedYear;
      const selectedYear = (account?.years || []).find(
        (year)=>year.start === yearSelect.value);
      reimburse.replaceChildren(...data.candidates.reimbursements
        .filter((item)=>item.account === accountSelect.value)
        .filter((item)=>!selectedYear || (
          selectedYear.start <= item.date
          && item.date <= (selectedYear.runout_through || selectedYear.through)))
        .map((item)=>el("option", {
          value:linkValue(item), "data-date":item.date, "data-account":item.account,
        }, `${item.date} ${item.description} — ${money(item.amount)}`)));
      if (initial) selectLinks(reimburse, initial.reimbursements);
      const wantedRepayments = initial ? initial.repayments
        : Array.from(repay.selectedOptions).map((option)=>JSON.parse(option.value));
      repay.replaceChildren(...(data.candidates.repayments || [])
        .filter((item)=>item.account === accountSelect.value)
        .map((item)=>el("option", { value:linkValue(item), "data-date":item.date,
          "data-account":item.account },
          `${item.date} ${item.description} — ${money(item.amount)}`)));
      selectLinks(repay, wantedRepayments);
      reimburse._showLinked();
      focusCandidateDate(reimburse);
    };
    accountSelect.onchange = ()=>{ initial = null; refresh(); };
    yearSelect.onchange = ()=>{ initial = null; refresh(); };
    const row = el("div", { class:"card" },
      el("div", { class:"row" }, accountSelect, yearSelect, target,
        el("button", { class:"action", type:"button", onclick:()=>row.remove() },
          "Remove allocation")),
      el("label", {}, "Reimbursement/payment splits"), reimburse, linkedList(reimburse),
      el("label", {}, "Repaid to the FSA"), repay, linkedList(repay),
      el("strong", {}, "Rejected/failed reimbursement attempts"), rejections,
      el("button", { class:"action", type:"button", onclick:()=>addRejection() },
        "Add rejected attempt"));
    row._claimFields = { accountSelect, yearSelect, target, reimburse, repay, rejections };
    allocations.append(row);
    if (initial) {
      accountSelect.value = initial.account;
      if (initial.target) target.value = String(initial.target[0] / initial.target[1]);
      (initial.rejections || []).forEach(addRejection);
    }
    refresh();
  };
  const clearForm = () => {
    editingHandle = null;
    service.value = ""; provider.value = ""; description.value = ""; eob.value = "";
    eobNote.value = "";
    payer.value = "";
    refreshClaimCandidates([], []);
    allocations.replaceChildren();
    loaded = JSON.stringify(claimPayload());
  };
  const loadClaim = (claim) => {
    clearForm(); editingHandle = claim.handle;
    service.value = claim.service_date; provider.value = claim.provider || "";
    description.value = claim.description || "";
    eob.value = claim.eob_responsibility || "";
    payer.value = claim.receivable || "";
    refreshClaimCandidates(claim.payments, claim.refunds);
    (claim.allocations || []).forEach((allocation)=>addAllocation(allocation));
    loaded = JSON.stringify(claimPayload());
  };
  const eventText = (event) => {
    const amount = (value) => value === null ? "none" : money(value);
    const what = event.kind === "eob_changed"
      ? `EOB changed from ${amount(event.previous)} to ${amount(event.current)}`
      : (event.kind === "closed" ? "Closed" : "Reopened");
    return `${event.on} ${what}${event.note ? `: ${event.note}` : ""}`;
  };
  const reload = async () => {
    const fresh = await get("/api/fsa/claims");
    data.claims = fresh.claims;
    renderList();
  };
  const renderList = () => {
    const claimRows = data.claims.length ? data.claims.map((claim) => {
      const why = el("input", { placeholder:claim.closed_on ? "Why reopen" : "Why close",
        "aria-label":claim.closed_on ? "Why reopen" : "Why close" });
      const closing = claim.closed_on
        ? el("button", { class:"action", type:"button", onclick:()=>act(async()=>{
          await post("/api/fsa/claim/reopen", { handle:claim.handle, note:why.value.trim() });
          say("FSA claim reopened."); await reload();
        }) }, "Reopen")
        : el("button", { class:"action", type:"button",
          title:"Stop pursuing what is left to reimburse; it is recorded as given up",
          onclick:()=>act(async()=>{
            await post("/api/fsa/claim/close", { handle:claim.handle, reason:why.value.trim() });
            say("FSA claim closed."); await reload();
          }) }, "Close claim");
      const owed = [
        Number(claim.repaid) ? `repaid to the FSA ${money(claim.repaid)}` : null,
        Number(claim.over_reimbursed) ? `to repay ${money(claim.over_reimbursed)}` : null,
        Number(claim.overpaid) ? `overpaid ${money(claim.overpaid)}` : null,
        claim.closed_on ? `closed ${claim.closed_on}`
          + (claim.close_reason ? ` (${claim.close_reason})` : "")
          + `, gave up ${money(claim.forgone)}` : null,
      ].filter(Boolean);
      return el("div", { class:"card" },
        el("strong", {}, `${claim.service_date} ${claim.provider || "FSA claim"}`),
        el("span", {}, ` ${claim.status_label} — paid ${money(claim.net_paid)}, `
          + `reimbursed ${money(claim.reimbursed)}, rejected ${money(claim.rejected)}, `
          + `remaining ${money(claim.remaining)}`
          + (owed.length ? `; ${owed.join("; ")}` : "")),
        claim.shared ? el("p", { class:claim.shared.needs_review ? "note negative" : "note" },
          claim.shared.text) : null,
        (claim.events || []).length ? el("ul", { class:"note claim-history" },
          ...claim.events.map((event)=>el("li", {}, eventText(event)))) : null,
        el("div", { class:"row" },
          why, closing,
          el("button", { class:"action", type:"button", onclick:()=>loadClaim(claim) }, "Edit"),
          el("button", { class:"action destructive", type:"button", onclick:async()=>{
            if (!window.confirm(`Delete the claim ${claim.description || claim.provider || ""}?`
              + " Its transactions are unchanged.")) return;
            await post("/api/fsa/claim/delete", { handle:claim.handle });
            data.claims = data.claims.filter((item)=>item.handle !== claim.handle);
            if (editingHandle === claim.handle) clearForm();
            renderList();
          }}, "Delete")));
    }) : [el("p", { class:"note" }, "No FSA claims yet.")];
    list.replaceChildren(...claimRows);
  };
  // The claim as the form has it, as Save claim sends it.
  const claimPayload = () => {
    const payments = Array.from(paymentSelect.selectedOptions).map(
      (option)=>JSON.parse(option.value));
    const refunds = Array.from(refundSelect.selectedOptions).map(
      (option)=>JSON.parse(option.value));
    const allocationPayload = Array.from(allocations.children).map((row) => {
      const fields = row._claimFields;
      const targetValue = fields.target.value.trim();
      const rejections = Array.from(fields.rejections.children).map((rejectionRow) => {
        const r = rejectionRow._rejectionFields;
        return { attempted_on:r.attempted.value, amount:r.amount.value.trim(), reason:r.reason.value.trim() };
      });
      return {
        account:fields.accountSelect.value,
        funding_year_start:fields.yearSelect.value,
        target:targetValue || null,
        reimbursements:Array.from(fields.reimburse.selectedOptions).map(
          (option)=>JSON.parse(option.value)),
        repayments:Array.from(fields.repay.selectedOptions).map(
          (option)=>JSON.parse(option.value)),
        rejections,
      };
    });
    return {
      handle:editingHandle,
      service_date:service.value,
      provider:provider.value.trim(),
      description:description.value.trim(),
      eob_responsibility:eob.value.trim(), payments, refunds, allocations:allocationPayload,
      receivable:payer.value || null,
      eob_note:eobNote.value.trim(),
    };
  };
  const claimChanged = () => JSON.stringify(claimPayload()) !== loaded;
  const save = async () => {
    await post("/api/fsa/claim/save", claimPayload());
    backdrop.remove(); say(editingHandle ? "FSA claim updated." : "FSA claim saved."); render();
  };
  let loaded = null;
  refreshClaimCandidates([], []);
  renderList();
  loaded = JSON.stringify(claimPayload());
  if (initialHandle) {
    const initial = data.claims.find((claim)=>claim.handle === initialHandle);
    if (initial) loadClaim(initial);
  }
  // A new claim started from a register transaction (FSA claim…): unsaved until
  // Save claim; a cost already claimed opens that claim instead.
  if (draft) {
    const existing = draft.existing
      ? data.claims.find((claim)=>claim.handle === draft.existing) : null;
    if (existing) loadClaim(existing);
    else if (draft.claim) {
      loadClaim(draft.claim);
      editingHandle = null;
      loaded = null;  // not saved yet, however it is left
    }
    const notes = draft.claim
      ? ["New claim from the transaction; nothing is saved until Save claim.", ...draft.notes]
      : draft.notes;
    if (notes.length) say(notes.join(" "));
  }
  const form = el("section", { class:"detail-dialog wide" },
    el("h2", {}, "FSA claims"), list,
    el("h3", {}, "Claim / service episode"),
    el("p", { class:"note" },
      "Service and EOB information is separate from ledger dates. Provider refunds reduce "
      + "the net amount paid; rejected reimbursement attempts are tracked without creating ledger activity."),
    el("div", { class:"row" }, service, provider, description, eob),
    el("label", {}, "EOB change note", eobNote),
    el("label", {}, "Payer covers part", payer),
    el("label", {}, "Healthcare payments"), paymentSelect, linkedList(paymentSelect),
    el("label", {}, "Provider refunds / credits"), refundSelect, linkedList(refundSelect),
    el("h3", {}, "FSA allocations"), allocations,
    el("div", { class:"toolbar" },
      el("button", { class:"action", type:"button", onclick:()=>addAllocation() },
        "Add FSA allocation"),
      el("button", { class:"action", type:"button", onclick:clearForm }, "New claim"),
      el("span", { class:"spacer" }),
      el("button", { class:"action", type:"button", onclick:()=>backdrop.remove() }, "Close"),
      el("button", { class:"action primary", type:"button",
        onclick:()=>save().catch((error)=>say(error.message,"error")) }, "Save claim")));
  backdrop.append(form); document.body.append(backdrop);
}


function openAccountDetails(account) {
  const backdrop = el("div", {
    class:"detail-backdrop",
    onclick:(event)=>{ if (event.target === backdrop) backdrop.remove(); },
  });
  const value = (item) => item === null || item === undefined || item === "" ? "—" : String(item);
  const metadata = [
    ["Full name", account.full_name], ["Code", account.code],
    ["Description", account.description], ["Local notes", account.notes],
    ["Commodity", account.commodity], ["Commodity SCU", account.commodity_scu],
    ["Placeholder", account.placeholder ? "Yes" : "No"],
    ["Hidden", account.hidden ? "Yes" : "No"],
  ].map(([name, item]) => el("tr", {}, el("td", {}, name), el("td", {}, value(item))));
  const source = account.source_guid || account.source_type
    ? el("div", {},
        el("h3", {}, "Read-only GnuCash provenance"),
        table(["Field", "Type", "Value"], [
          el("tr", {}, el("td", {}, "Source GUID"), el("td", {}, "guid"),
            el("td", {}, value(account.source_guid))),
          el("tr", {}, el("td", {}, "Source account type"), el("td", {}, "type"),
            el("td", {}, value(account.source_type))),
          ...(account.source_fields || []).map((field) => el("tr", {},
            el("td", {}, field.name), el("td", {}, field.value_type),
            el("td", {}, value(field.value)))),
        ]))
    : el("p", {class:"note"}, "This is a native BreadSched account.");
  const content = el("section", {class:"detail-dialog wide"},
    el("h2", {}, account.name),
    table(["Account field", "Value"], metadata), source,
    el("div", {class:"toolbar"}, el("span", {class:"spacer"}),
      el("button", {class:"action", type:"button", onclick:()=>backdrop.remove()}, "Close")));
  backdrop.append(content); document.body.append(backdrop);
}

async function showAccounts() {
  const [summary, accounts] = await Promise.all([
    get("/api/summary"), get("/api/accounts"),
  ]);
  state.accounts = accounts;
  const cards = el("div", { class: "cards" },
    [["Cash on hand", summary.cash], ["Net worth", summary.net_worth],
     ["Accounts", summary.accounts], ["Transactions", summary.transactions]]
      .map(([label, value]) => el("div", { class: "card" },
        el("div", { class: "label" }, label),
        el("div", { class: "value" },
          value === null ? "Missing reporting-currency quote"
            : typeof value === "string" ? money(value) : value))));

  const rows = accounts.map((account) => el("tr", {},
    el("td", { class: depthClass("indent", account.depth) },
      account.placeholder
        ? el("span", { class: "muted" }, account.name)
        : el("span", {
            class: "clickable",
            onclick: () => { state.account = account.handle; switchTo("Register"); },
          }, account.name)),
    el("td", {}, el("select", {
      onchange: async (event) => {
        await post("/api/account/type", {
          handle: account.handle, type: event.target.value,
        });
        render();
      },
    }, ([
      ["BANK", "Bank"], ["CASH", "Cash"], ["ASSET", "Asset"],
      ["INVESTMENT", "Investment"], ["RETIREMENT", "Retirement"],
      ["FSA", "FSA / benefit"], ["ESCROW", "Escrow"], ["RECEIVABLE", "Receivable"],
      ["CREDIT CARD", "Credit card"], ["LOAN", "Loan"],
      ["LIABILITY", "Liability"], ["INCOME", "Income"],
      ["EXPENSE", "Expense"], ["EQUITY", "Equity"],
    ]).map(([value, label]) => el("option", {
      value, selected: account.type === value ? "selected" : null,
    }, label)))),
    el("td", {}, account.emergency_fund_eligible
      ? el("input", {
          type:"checkbox", checked:account.emergency_fund_included ? "checked" : null,
          title:"Carry recurring activity in the no-income emergency fund",
          onchange: async (event) => {
            await post("/api/account/emergency-fund", {
              handle:account.handle, included:event.target.checked,
            });
            account.emergency_fund_included = event.target.checked;
          },
        })
      : el("span", { class:"muted", title:"This type is always excluded" }, "—")),
    el("td", {}, account.type === "FSA"
      ? el("button", { class:"action", type:"button", onclick:()=>openFsaYearsEditor(account) },
          `${(account.fsa_years || []).length} funding year${(account.fsa_years || []).length === 1 ? "" : "s"}…`)
      : ["INVESTMENT", "RETIREMENT"].includes(account.type)
        ? el("select", {
            "aria-label":`Cost of shares sold in ${account.name}`,
            title:"How a sale's cost comes from this security's lots",
            onchange: async (event) => {
              try {
                await post("/api/account/cost-basis", {
                  handle:account.handle, method:event.target.value });
                say(`${account.name}: cost basis saved.`);
              } catch (error) { say(error.message, "error"); }
            },
          }, [["fifo", "First in, first out"], ["average", "Average cost"]].map(
            ([value, label]) => el("option", {
              value, selected:account.cost_basis_method === value ? "selected" : null,
            }, label)))
        : account.type === "ASSET" && !account.placeholder
          ? el("button", { class:"action", type:"button",
              onclick:()=>openDepreciationEditor(account) },
              account.depreciation.percent
                ? `Loses ${account.depreciation.percent}% a year…` : "Loss of value…")
          : el("span", { class:"muted" }, "—")),
    el("td", {}, account.type === "CREDIT CARD"
      ? el("button", {class:"action", type:"button",
          onclick:()=>openCardPaymentEditor(account, accounts)},
          account.payment_day ? `Day ${account.payment_day}…` : "Configure…")
      : el("span", {class:"muted"}, "—")),
    el("td", { class:"num" }, account.valuation_source === "market"
      ? `${account.quantity} ${account.commodity}` : "—"),
    el("td", { class:"num" }, account.valuation_source === "market"
      ? `${money(account.price)} ${account.currency}` : "—"),
    el("td", { class:"muted" }, account.price_date || "—"),
    el("td", { class:"muted" }, account.quote_evidence || "—"),
    el("td", {}, el("button", {class:"action", type:"button",
      onclick:()=>openAccountDetails(account)}, "Details…")),
    el("td", { class: cls(account.balance) },
      account.balance === null ? (account.rollup_missing_quotes?.length
        ? "Missing reporting-currency quote" : "Mixed currencies") : money(account.balance))));

  return el("div", {}, cards,
    el("div", { class:"toolbar" },
      el("button", { class:"action", type:"button",
        onclick:()=>openSecurityPriceEditor().catch((error)=>say(error.message,"error")) },
      "Security price…"),
      el("button", { class:"action", type:"button",
        onclick:()=>openCurrencyRateEditor().catch((error)=>say(error.message,"error")) },
      "Exchange rate…"),
      el("button", { class:"action", type:"button",
        onclick:()=>openHoldings().catch((error)=>say(error.message,"error")) },
      "Holdings and cost basis…"),
      el("button", { class:"action", type:"button",
        onclick:()=>openTaxYear(null).catch((error)=>say(error.message,"error")) },
      "Tax year…"),
      el("button", { class:"action", type:"button",
        onclick:()=>openOnlineQuotes().catch((error)=>say(error.message,"error")) },
      "Online quotes…")),
    el("p", { class: "note" },
      "Click an account to open its register. Parent rows show the total of "
      + "everything beneath them. Investment values use the latest dated price "
      + "when one is available; otherwise they retain their ledger value."),
    table(["Account", "Type", "Emergency", "Settings", "Card payment",
           { label:"Units", num:true },
           { label:"Price", num:true }, "As of", "Quote source", "Metadata",
           { label: "Value", num: true }], rows));
}

async function openReconciliation(account, order = {sort:"date", descending:false}) {
  // The statement's entries come in the order chosen by a column heading (#377).
  const data = await get(`/api/reconciliation?account=${encodeURIComponent(account.handle)}`
    + `&sort=${order.sort}&descending=${order.descending}`);
  const backdrop = el("div", {
    class:"detail-backdrop",
    onclick:(event)=>{ if (event.target === backdrop) backdrop.remove(); },
  });
  const reload = async (next = order) => {
    backdrop.remove();
    await openReconciliation(account, next);
  };
  // A fund reconciles in shares, a foreign account in its own currency: amounts
  // show in the account's commodity, named when it is not the book's currency.
  const places = data.places ?? 2;
  const shown = (value) => (data.unit
    ? `${money(value, places)} ${data.unit}` : money(value, places));
  const endingLabel = data.unit ? `Ending balance (${data.unit})` : "Ending balance";
  let content;
  if (!data.open) {
    // A month after the last statement, or the latest month end (#403).
    const statementDate = el("input", {
      type:"date", value:data.default_statement_date || new Date().toISOString().slice(0, 10),
    });
    const ending = el("input", {inputmode:"decimal", placeholder:money(0, places)});
    let reopenButton = null;
    // The start page's statement lines, each {node, line, amount, add} (#492).
    const lines = [];
    const actions = [
      el("button", {class:"action primary", type:"button", onclick:async()=>{
        // An amount typed on a line but not added is not dropped silently (#492).
        const unadded = lines.filter((item) => !item.add.disabled && item.amount.value.trim());
        if (unadded.length) {
          const named = unadded.map((item) =>
            `“${item.description.value.trim() || "a line"}” (${item.amount.value.trim()})`).join(", ");
          if (!window.confirm(`${named} has an amount that is not in the book yet. `
              + "Choose OK to start without it and discard the amount, or Cancel to go "
              + "back and add it.")) {
            unadded[0].add.focus();
            return;
          }
          unadded.forEach((item) => { item.amount.value = ""; });
        }
        try {
          await post("/api/reconciliation/start", {
            account:account.handle,
            statement_date:statementDate.value,
            ending_balance:ending.value.trim(),
          });
          await reload();
        } catch (error) {
          if (error.code === "reconciliation.statement_date.not_after_completed" && reopenButton) {
            // An earlier statement is changed by reopening it: point at the button.
            say(`That statement is already reconciled. To change it, choose “${reopenButton.textContent}”.`, "error");
            reopenButton.classList.add("primary", "attention");
            reopenButton.focus();
          } else say(error.message, "error");
        }
      }}, "Start reconciliation"),
    ];
    const completed = data.history.find((item)=>item.status === "completed");
    if (completed) {
      reopenButton = el("button", {class:"action", type:"button", onclick:async()=>{
        try {
          await post("/api/reconciliation/reopen", {handle:completed.handle});
          await reload();
        } catch (error) { say(error.message, "error"); }
      }}, `Reopen ${completed.statement_date}`);
      actions.push(reopenButton);
    }
    // Charges and credits added to recent statements come back without amounts,
    // and one more line is always there to type into (#403).
    const others = state.accounts.filter((item) => item.handle !== account.handle
      && !item.placeholder && item.depth > 0 && !item.hidden);
    const interest = others.find((item) => /interest/i.test(item.full_name));
    const lineRow = (line) => {
      const description = el("input", {value:line.description, "aria-label":"Statement line description"});
      const other = el("select", {"aria-label":"Statement line account"}, others.map((item) =>
        el("option", {value:item.handle, selected:item.handle === line.account ? "selected" : null},
          item.full_name)));
      // Dated on the statement until a date of its own is typed.
      const when = el("input", {type:"date", value:statementDate.value,
        "aria-label":"Statement line date"});
      when.dataset.follows = "statement";
      when.addEventListener("input", () => { delete when.dataset.follows; });
      statementDate.addEventListener("input", () => {
        if (when.dataset.follows) when.value = statementDate.value;
      });
      const amount = el("input", {inputmode:"decimal", placeholder:"0.00", class:"num",
        "aria-label":"Statement line amount",
        title:"Positive raises the balance, as interest charged on a card or earned on savings"});
      const add = el("button", {class:"action", type:"button", onclick:async()=>{
        try {
          await post(`/api/v1/accounts/${encodeURIComponent(account.handle)}/statement-entries`, {
            other_account:other.value, post_date:when.value || statementDate.value,
            description:description.value.trim(), amount:amount.value.trim(),
          });
          say(`Added ${description.value.trim()} on ${when.value || statementDate.value}, cleared.`);
          if (!item.added.includes(other.value)) item.added.push(other.value);
          amount.value = "";
          if (line.remembered) {
            [description, when, other, amount, add].forEach((node) => { node.disabled = true; });
            add.textContent = "Added";
          }
        } catch (error) { say(error.message, "error"); }
      }}, "Add");
      const node = el("div", {class:"toolbar statement-line"}, description, when, other, amount, add);
      // The other account of each entry added from the line (#505).
      const item = {node, line, description, amount, add, added:[]};
      // Clicking or typing in a line chooses it, for the minus button.
      node.addEventListener("focusin", () => choose(item));
      lines.push(item);
      return node;
    };
    let chosen = null;
    const removeLine = el("button", {class:"action", type:"button", disabled:true,
      "aria-label":"Remove the chosen line",
      title:"Remove the chosen line; its account is not offered on the next statement",
      onclick:async()=>{
        if (!chosen) return;
        const item = chosen;
        // The next statement offers no line for its account, nor for one an entry
        // added from it used (#505).
        const forget = item.line.remembered ? [item.line.account] : [];
        item.added.forEach((handle) => { if (!forget.includes(handle)) forget.push(handle); });
        for (const handle of forget) {
          try {
            await post(`/api/v1/accounts/${encodeURIComponent(account.handle)}`
              + "/statement-lines/forget",
              {description:item.description.value.trim(), other_account:handle});
          } catch (error) { say(error.message, "error"); return; }
        }
        item.node.remove();
        lines.splice(lines.indexOf(item), 1);
        choose(null);
      }}, "−");
    const choose = (item) => {
      lines.forEach((each) => each.node.classList.toggle("chosen", each === item));
      chosen = item;
      removeLine.disabled = !item;
    };
    const addLine = el("button", {class:"action", type:"button", "aria-label":"Add a line",
      title:"Add a line to type a charge or credit into",
      onclick:()=>{
        const node = lineRow({description:"", account:""});
        lineList.append(node);
        node.querySelector("input").focus();
      }}, "+");
    const remembered = (data.remembered_lines || []).map((line) => ({...line, remembered:true}));
    const blank = {description:"Interest", account:interest?.handle || ""};
    if (remembered.some((line) => line.description === blank.description
        && line.account === blank.account)) blank.description = "";
    const lineList = el("div", {class:"stack statement-line-list"},
      ...remembered.map(lineRow), lineRow(blank));
    content = el("div", {class:"stack"},
      el("p", {class:"note"},
        "Already-cleared entries start checked. Ledger states change only when the "
        + "statement difference is zero and you finish."),
      el("label", {}, "Statement date", statementDate),
      el("label", {}, endingLabel, ending),
      // Quick charges and credits are amounts in the book's currency; shares or
      // another currency are entered in the register.
      data.unit ? null : el("section", {class:"statement-lines"},
        el("div", {class:"toolbar"},
          el("h3", {}, "Add a charge or credit from the statement"),
          el("span", {class:"spacer"}), addLine, removeLine),
        lineList),
      el("div", {class:"toolbar"}, actions));
  } else {
    const session = data.open;
    const ending = el("input", {
      inputmode:"decimal", value:String(session.ending_balance),
    });
    const checks = session.candidates.map((item)=>{
      const check = el("input", {
        type:"checkbox", checked:item.selected ? "checked" : null,
        value:item.split,
      });
      // An entry dated after the statement is listed, marked, in case its date
      // is wrong (#362); it is never checked unless you check it.
      const state = item.state === "c" ? "cleared" : "not cleared";
      return {item, check, row:el("tr", {class:item.after_statement ? "after-statement" : null},
        el("td", {}, check),
        el("td", {}, item.date),
        // The check number: sometimes all a statement lists for an entry.
        el("td", {}, item.num || ""),
        el("td", {}, item.description || "(no description)"),
        el("td", {class:`num ${cls(item.amount)}`}, shown(item.amount)),
        el("td", {class:"muted"}, item.after_statement ? `${state}, after statement` : state),
        // Edit opens the row's transaction in the register, checks kept (#374).
        el("td", {}, el("button", {class:"action", type:"button",
          title:"Save the checks and edit this transaction in the register",
          onclick:()=>editFromReconciliation(item).catch((error)=>say(error.message, "error")),
        }, "Edit")))};
    });
    const saveChecks = () => post("/api/reconciliation/update", {
      handle:session.handle,
      ending_balance:ending.value.trim(),
      selected_splits:checks.filter(({check})=>check.checked).map(({item})=>item.split),
    });
    const save = async () => {
      await saveChecks();
      await reload();
    };
    // A heading orders the entries by its column; the same one again reverses it.
    // The checks are saved first, so a new order never loses one.
    const sortHeading = (label, key) => {
      const current = session.sort === key;
      const arrow = current ? (session.descending ? " ▼" : " ▲") : "";
      return el("button", {class:"sort-heading", type:"button",
        title:key === "checked" ? "Checked first"
          : key === "num" ? "Order by number" : `Order by ${label.toLowerCase()}`,
        onclick:async()=>{
          try {
            await saveChecks();
            await reload({sort:key, descending:current ? !session.descending : false});
          } catch (error) { say(error.message, "error"); }
        }}, label + arrow);
    };
    const editFromReconciliation = async (item) => {
      await saveChecks();
      backdrop.remove();
      state.account = account.handle;
      state.reconcileReturn = account.handle;
      current = "Register";
      await editRow(item.split);
    };
    content = el("div", {class:"stack"},
      el("p", {class:"note"}, `Statement through ${session.statement_date}`),
      el("label", {}, endingLabel, ending),
      el("p", {class:session.balanced ? "note" : "note negative"},
        `Prior reconciled ${shown(session.opening_balance)} · Funds in `
        + `${shown(session.selected_in)} · Funds out ${shown(session.selected_out)} · Checked `
        + `${shown(session.selected_balance)} · Difference ${shown(session.difference)}`),
      table([sortHeading("✓", "checked"), sortHeading("Date", "date"),
        sortHeading("Num", "num"), sortHeading("Description", "description"),
        {label:sortHeading("Amount", "amount"), num:true}, "State", ""],
        checks.map(({row})=>row)),
      el("div", {class:"toolbar"},
        el("button", {class:"action", type:"button", onclick:()=>save().catch(
          (error)=>say(error.message, "error"))}, "Save checks"),
        el("button", {class:"action", type:"button", onclick:async()=>{
          await post("/api/reconciliation/cancel", {handle:session.handle});
          await reload();
        }}, "Cancel reconciliation"),
        el("span", {class:"spacer"}),
        el("button", {class:"action primary", type:"button", disabled:!session.balanced,
          onclick:async()=>{
            try {
              await post("/api/reconciliation/complete", {handle:session.handle});
            } catch (error) { say(error.message, "error"); return; }
            say("Statement reconciled.");
            // A card statement still owing something offers its payment.
            const offer = await get(`/api/v1/reconciliations/${encodeURIComponent(session.handle)}`
              + "/card-payment").then((reply)=>reply.offer, ()=>null);
            if (offer && Number(offer.amount) > 0) {
              showCardPayment(backdrop, offer);
              return;
            }
            backdrop.remove();
            render();
          }}, "Finish")));
  }
  const body = el("section", {class:"detail-dialog wide"},
    helpHeading(`Reconcile — ${data.account.name}`, "reconcile"),
    data.reimbursement_notice ? el("p", {class:"note"}, data.reimbursement_notice) : null,
    data.claim_link_notice ? el("p", {class:"note"}, data.claim_link_notice) : null,
    content,
    el("div", {class:"toolbar"}, el("span", {class:"spacer"}),
      el("button", {class:"action", type:"button", onclick:()=>backdrop.remove()}, "Close")));
  backdrop.append(body);
  document.body.append(backdrop);
}

function showCardPayment(backdrop, offer) {
  // The payment a reconciled card statement owes: change any field, then Pay.
  // A payment short of the statement asks for its minimum before it is saved.
  const sources = state.accounts.filter((item) => !item.placeholder && item.depth > 0
    && !item.hidden && item.handle !== offer.account);
  const when = el("input", {type:"date", value:offer.post_date, "aria-label":"Payment date"});
  const amount = el("input", {inputmode:"decimal", class:"num", "aria-label":"Payment amount",
    value:shownDecimal(offer.amount)});
  const from = el("select", {"aria-label":"Paid from"},
    el("option", {value:""}, "Choose the account it is paid from"),
    sources.map((item) => el("option", {value:item.handle,
      selected:item.handle === offer.pay_from ? "selected" : null}, item.full_name)));
  const description = el("input", {value:offer.description, "aria-label":"Payment description"});
  const minimum = el("input", {inputmode:"decimal", class:"num", "aria-label":"Minimum payment",
    value:offer.minimum_payment ? shownDecimal(offer.minimum_payment) : "", placeholder:"0.00"});
  const minimumLabel = el("label", {hidden:true}, "Statement's minimum payment", minimum);
  const outcome = el("p", {class:"note"});
  const due = `${money(offer.amount)} is due on ${offer.due_date}`
    + (offer.schedule_name ? ` (${offer.schedule_name})` : "");
  const pay = el("button", {class:"action primary", type:"button", onclick:async()=>{
    const value = entryDecimal(amount.value);
    if (!value || !from.value) {
      say("Enter the amount and the account it is paid from.", "error");
      return;
    }
    const negative = value.startsWith("-") ? value.slice(1) : `-${value}`;
    const body = {definition:{
      post_date:when.value, description:description.value.trim(), num:"", notes:"",
      currency:offer.currency, investment_activity:null, tags:null,
      splits:[
        {account:offer.account, value:{value, commodity:offer.currency}, quantity:null,
          handle:null, memo:"", planning_flow:null, investment_activity:null},
        {account:from.value, value:{value:negative, commodity:offer.currency}, quantity:null,
          handle:null, memo:"", planning_flow:null, investment_activity:null},
      ],
    }};
    const typedMinimum = entryDecimal(minimum.value);
    if (!minimumLabel.hidden && typedMinimum) body.minimum_payment = typedMinimum;
    try {
      const paid = await post(`/api/v1/reconciliations/${encodeURIComponent(offer.statement)}`
        + "/card-payment", body);
      outcome.textContent = paid.settled
        ? `Paid ${money(paid.paid)}: the payment due is settled.`
          + (Number(paid.remaining) > 0 ? ` ${money(paid.remaining)} of the statement carries forward.` : "")
        : `Paid ${money(paid.paid)}, below the minimum payment: ${money(paid.remaining)}`
          + " of the statement is still due.";
      pay.disabled = true;
      say("Payment saved.");
    } catch (error) {
      if (error.code === "card.payment.minimum_needed") {
        minimumLabel.hidden = false;
        minimum.focus();
      }
      say(error.message, "error");
    }
  }}, "Pay");
  const body = el("section", {class:"detail-dialog"},
    helpHeading("Pay the statement?", "reconcile"),
    el("p", {class:"note"}, `The statement through ${offer.statement_date} is reconciled. `
      + `${due}. Paying less than the statement asks for its minimum payment.`),
    el("label", {}, "Date", when), el("label", {}, "Amount", amount),
    el("label", {}, "Paid from", from), el("label", {}, "Description", description),
    minimumLabel, outcome,
    el("div", {class:"toolbar"}, el("span", {class:"spacer"}),
      el("button", {class:"action", type:"button", onclick:()=>{ backdrop.remove(); render(); }},
        "Close"),
      pay));
  backdrop.replaceChildren(body);
}

// Jump, as the desktop's: an account's register, on one transaction. Find opens its
// rows the same way.
function jumpTo(account, transaction) {
  if (entryDirty() && !window.confirm(
    "Discard the transaction you were entering or editing?")) return;
  state.entryDrafts = {};
  state.editing = null;
  state.account = account;
  state.registerFilter = "";
  current = "Register";
  render().then(() => {
    const row = document.querySelector(
      `tr[data-transaction="${CSS.escape(transaction)}"]`);
    if (!row) return;
    row.classList.add("jumped");
    row.scrollIntoView({ block: "center" });
    row.querySelector("button")?.focus();
  });
}

async function showRegister() {
  if (!state.accounts.length) state.accounts = await get("/api/accounts");
  const usable = state.accounts.filter((a) => !a.placeholder && a.depth > 0);
  if (!state.account && usable.length) state.account = usable[0].handle;
  if (!state.account) return el("p", { class: "note" }, "No accounts yet.");

  const filterText = state.registerFilter || "";
  const data = await get(`/api/register?account=${encodeURIComponent(state.account)}`
    + (filterText ? `&filter=${encodeURIComponent(filterText)}` : ""));
  const selectedAccount = usable.find((item) => item.handle === state.account);
  const picker = el("select", {
    onchange: (event) => {
      const next = event.target.value;
      if (entryDirty() && !window.confirm(
        "Discard the transaction you were entering or editing?")) {
        event.target.value = state.account;
        return;
      }
      state.entryDrafts = {};
      state.editing = null;
      state.account = next;
      render();
    },
  }, usable.map((a) => el("option", {
    value: a.handle, selected: a.handle === state.account ? "selected" : null,
  }, a.full_name)));

  const trackFsaClaim = async (transaction) => {
    try {
      const draft = await get(
        `/api/fsa/claim-draft?transaction=${encodeURIComponent(transaction)}`);
      await openFsaClaimsEditor(null, draft);
    } catch (error) { say(error.message, "error"); }
  };
  const jumpControl = (row) => {
    const others = [...new Map(row.splits
      .filter((split) => split.account !== state.account)
      .map((split) => [split.account, split.account_name])).entries()];
    if (!others.length) return null;
    if (others.length === 1) {
      return el("button", { class: "action", type: "button",
        title: `Open ${others[0][1]}'s register on this transaction`,
        onclick: () => jumpTo(others[0][0], row.handle) }, "Jump");
    }
    // Several other accounts: choose the one to jump to.
    return el("select", { "aria-label": "Jump to account",
      title: "Open another account's register on this transaction",
      onchange: (event) => { if (event.target.value) jumpTo(event.target.value, row.handle); } },
      el("option", { value: "" }, "Jump to…"),
      others.map(([handle, name]) => el("option", { value: handle }, name)));
  };
  const makeScheduled = async (transaction) => {
    try {
      const schedules = await get("/api/scheduled?days=90");
      const draft = await post("/api/scheduled/draft", {transaction});
      openScheduledEditor(schedules, draft);
    } catch (error) { say(error.message, "error"); }
  };
  // Shares and Price columns: a security's register, a cash register a security moved
  // through, or one whose entry has just chosen a security for a split (#407).
  const trades = Boolean(data.security || data.trades || state.registerTrades === state.account);
  data.trades = trades && !data.security;
  const rows = [];
  for (const row of data.rows) {
    if (state.editing && state.editing.split === row.split) {
      rows.push(...registerEntry(data, usable, row));
      continue;
    }
    const amount = Number(row.amount);
    // As in the desktop register, clicking a row edits it where it is.
    rows.push(el("tr", { class:"editable", "data-transaction": row.handle, onclick:(event)=>{
      if (event.target.closest("button, a, input, select, textarea")) return;
      editRow(row.split);
    } },
      el("td", {}, row.date),
      el("td", { class: "muted" }, row.num),
      el("td", {},
        el("div", {}, row.description),
        row.notes ? el("div", {class:"muted"}, row.notes) : null,
        row.tags.length ? el("div", {class:"muted"}, `Tags: ${row.tags.join(", ")}`) : null,
        row.documents.length ? el("div", {class:
          row.documents.some((item)=>item.missing) ? "negative" : "muted"},
          `Documents: ${row.documents.length}`
          + (row.documents.some((item)=>item.missing)
            ? ` (${row.documents.filter((item)=>item.missing).length} missing)` : "")) : null),
      el("td", { class: "muted" }, row.transfer),
      el("td", {}, reconcileButton(row)),
      // A security's register shows each row's shares and price (#323), and a cash
      // register its security leg's (#407).
      trades ? el("td", { class: "num" }, row.shares || "") : null,
      trades ? el("td", { class: "num" }, row.price || "") : null,
      el("td", { class: "num" }, amount > 0 ? money(row.amount) : ""),
      el("td", { class: "num" }, amount < 0 ? money(String(row.amount).slice(1)) : ""),
      data.security
        ? el("td", { class: `num ${String(row.share_balance).startsWith("-") ? "neg" : ""}` },
          row.share_balance)
        : el("td", { class: cls(row.balance) }, money(row.balance)),
      el("td", {}, el("div", { class:"row" },
        el("button", { class:"action", type:"button", title:"Edit this transaction in its row",
          onclick:()=>editRow(row.split) },
          "Edit"),
        jumpControl(row),
        el("button", { class:"action", type:"button",
          title:"Tag this transaction and link receipts, statements, or web pages",
          onclick:()=>openTransactionDocuments(row) }, "Tags & documents…"),
        el("button", { class:"action", type:"button",
          onclick:()=>makeScheduled(row.handle) }, "Make scheduled…"),
        el("button", { class:"action", type:"button",
          title:"Count each split, for part or all of its amount, toward a planned item",
          onclick:()=>openTransactionMatch(row.handle, render) }, "Match to plan…"),
        el("button", { class:"action", type:"button",
          title:"Start an FSA claim for this healthcare cost, its FSA account and year "
            + "inferred from the transaction's accounts",
          onclick:()=>trackFsaClaim(row.handle) }, "FSA claim…"),
        el("button", { class:"action", type:"button",
          title:"Track this expense as owed back by an insurer, employer, or other payer",
          onclick:()=>{ state.receivableFrom = row.handle; switchTo("Reimbursable Expenses"); } },
          "Reimbursable…")))));
  }
  rows.push(...registerEntry(data, usable, null));

  return el("div", {},
    el("div", { class: "toolbar" }, picker,
      el("button", {class:"action", type:"button",
        onclick:()=>openInNewTab("Register", { account: state.account }) },
        "Open in new tab"),
      el("button", {class:"action", type:"button",
        title:"To the blank transaction at the end (Ctrl+End or Shift+Page Down)",
        onclick:()=>editRow(null).catch((error)=>say(error.message, "error")) }, "Blank"),
      el("button", {class:"action", type:"button", onclick:()=>{
        const account = usable.find((item)=>item.handle === state.account);
        if (account) openReconciliation(account).catch((error)=>say(error.message,"error"));
      }}, "Reconcile…"),
      state.reconcileReturn === state.account ? el("button", {class:"action primary",
        type:"button", onclick:()=>{
          const account = usable.find((item)=>item.handle === state.account);
          state.reconcileReturn = null;
          if (account) openReconciliation(account).catch((error)=>say(error.message,"error"));
        }}, "Back to reconciliation") : null,
      el("button", {class:"action", type:"button",
        title:"Find and replace, starting with this account",
        onclick:()=>findFrom(state.account) }, "Find…"),
      // Filters by anything a transaction holds, amounts included (#382).
      el("input", { type:"search", class:"register-filter", value:filterText,
        placeholder:"Filter this register", "aria-label":"Filter this register",
        title:"Date, number, description, notes, tags, memos, accounts, or an amount",
        oninput:(event)=>{
          state.registerFilter = event.target.value;
          clearTimeout(state.registerFilterTimer);
          state.registerFilterTimer = setTimeout(()=>render().then(()=>{
            const box = document.querySelector("input.register-filter");
            if (box) { box.focus(); box.setSelectionRange(box.value.length, box.value.length); }
          }), 250);
        } }),
      el("span", { class: "muted" }, `${data.rows.length} entries`)),
    data.summary ? el("p", { class: "note register-summary" }, data.summary) : null,
    table(["Date", "Num", "Description", "Transfer", "R",
           ...(trades ? [{ label: "Shares", num: true }, { label: "Price", num: true }] : []),
           { label: data.debit_label, num: true }, { label: data.credit_label, num: true },
           { label: data.security ? "Shares Held" : "Balance", num: true }, ""], rows));
}


// Find opened from a register: its account alone, and what its filter holds (#512).
function findFrom(account) {
  if (entryDirty() && !window.confirm(
    "Discard the transaction you were entering or editing?")) return;
  state.entryDrafts = {};
  state.editing = null;
  state.find = { accounts:[account], no_subaccounts:"true", text:state.registerFilter || "" };
  current = "Find";
  render();
}

// Replace in what the criteria find (#512). Listing shows every change before and
// after and writes nothing; the server makes the checked ones together, or none.
function replaceSection({ search, chosen, replaced }) {
  const pick = (label, options) => el("select", { "aria-label": label },
    options.map(([value, text]) => el("option", { value }, text)));
  const accounts = state.accounts.filter((a) => a.type !== "ROOT" && !a.placeholder)
    .map((a) => [a.handle, a.full_name]);
  const what = pick("Change", [["description", "Description"], ["notes", "Notes"],
    ["memo", "Memo"], ["tag", "Tag"], ["account", "Account"]]);
  const find = el("input", { "aria-label": "Text to find" });
  const put = el("input", { "aria-label": "Replacement",
    placeholder: "Blank removes what is found" });
  const from = pick("Account to move from", accounts);
  const to = pick("Account to move to", accounts);
  const matchCase = el("input", { type: "checkbox" });
  const whole = el("input", { type: "checkbox" });
  const caseLabel = el("label", { class: "check" }, matchCase, " Match case");
  const wholeLabel = el("label", { class: "check" }, whole, " Replace the whole field");
  const list = el("div", { class: "replace-changes" });
  const show = () => {
    const account = what.value === "account";
    find.hidden = put.hidden = caseLabel.hidden = account;
    from.hidden = to.hidden = !account;
    wholeLabel.hidden = account || what.value === "tag";
    find.placeholder = what.value === "tag" ? "Blank adds the tag" : "";
    list.replaceChildren();
    if (account && chosen().length === 1) from.value = chosen()[0];
  };
  what.addEventListener("change", show);
  const request = () => ({ search: search(), field: what.value,
    find: what.value === "account" ? from.value : find.value,
    replacement: what.value === "account" ? to.value : put.value,
    match_case: what.value !== "account" && matchCase.checked,
    whole: !wholeLabel.hidden && whole.checked });
  const preview = async () => {
    // What is listed is what is replaced, whatever is typed above afterwards.
    const asked = request();
    const { changes } = await post("/api/replace/preview", asked);
    if (!changes.length) {
      list.replaceChildren(el("p", { class: "note" },
        "Nothing to replace in what these choices find."));
      return;
    }
    const checks = changes.map((change) => el("input", { type: "checkbox",
      "aria-label": `Change ${change.date} ${change.description}`,
      checked: change.problem ? null : "checked", disabled: change.problem ? "disabled" : null,
      onchange: () => count() }));
    const status = el("span", { class: "muted" });
    const apply = el("button", { class: "action primary", type: "button", onclick: async () => {
      apply.disabled = true;
      try {
        const choices = changes.filter((_change, index) => checks[index].checked)
          .map(({ transaction, split, before }) => ({ transaction, split, before }));
        const done = await post("/api/replace", { ...asked, choices });
        list.replaceChildren();
        say(`Made ${done.changes} change(s) in ${done.transactions} transaction(s).`);
        await replaced();
      } catch (error) { say(`Nothing was changed: ${error.message}`, "error"); count(); }
    } }, "Replace checked");
    const count = () => {
      const made = checks.filter((check) => check.checked).length;
      const blocked = changes.filter((change) => change.problem).length;
      status.textContent = `${made} of ${changes.length} change(s) checked.`
        + (blocked ? ` ${blocked} cannot be made; each says why.` : "");
      apply.disabled = !made;
    };
    const all = (on) => () => {
      checks.forEach((check) => { if (!check.disabled) check.checked = on; });
      count();
    };
    list.replaceChildren(
      el("div", { class: "toolbar" },
        el("button", { class: "action", type: "button", onclick: all(true) }, "Check all"),
        el("button", { class: "action", type: "button", onclick: all(false) }, "Check none"),
        apply, status),
      table(["", "Date", "Description", "Account", { label: "Amount", num: true }, "Before",
        "After", "Cannot change"], changes.map((change, index) => el("tr", {},
        el("td", {}, checks[index]), el("td", {}, change.date), el("td", {}, change.description),
        el("td", {}, change.account_name), el("td", { class: "num" }, money(change.amount)),
        el("td", {}, change.before), el("td", {}, change.after),
        el("td", { class: "muted" }, change.problem || "")))));
    count();
  };
  const section = el("details", { class: "panel panel-pad-16 no-print replace" },
    el("summary", {}, "Replace"),
    el("form", { class: "entry replace-form", onsubmit: (event) => {
      event.preventDefault();
      preview().catch((error) => { list.replaceChildren(); say(error.message, "error"); });
    } },
      el("label", {}, "Change", what),
      el("label", {}, "Find", find, from),
      el("label", {}, "Replace with", put, to),
      caseLabel, wholeLabel,
      el("button", { class: "action primary", type: "submit" }, "List changes")),
    list);
  show();
  return section;
}

// Find transactions across every register, sorted, grouped, and totalled (#382).
// The search is the shared transaction query; it matches legs, so an amount finds
// the leg that has it (67 finds a 67.00 charge, never check 1067). Each transaction
// found shows every leg, as a register does: matched ones in Amount, which the
// totals add, the rest in Other legs.
async function showFind() {
  if (!state.accounts.length) state.accounts = await get("/api/accounts");
  const saved = state.find || {};
  const field = (label, control) => el("label", {}, label, control);
  const input = (name, attrs = {}) => el("input", { name, value: saved[name] || "", ...attrs });
  const select = (name, options) => el("select", { name }, options.map(([value, label]) =>
    el("option", { value, selected: value === (saved[name] || options[0][0]) ? "selected" : null },
      label)));
  // Any collection of accounts (#408); none chosen searches every one.
  const chosen = new Set(saved.accounts || []);
  const accountChoice = el("select", { name: "accounts", multiple: "multiple", size: "6",
    "aria-label": "Accounts to search" },
    state.accounts.filter((a) => a.type !== "ROOT").map((a) => el("option", {
      value: a.handle, selected: chosen.has(a.handle) ? "selected" : null }, a.full_name)));
  const groupings = [["account", "Account"], ["month", "Month"], ["year", "Year"],
    ["tag", "Tag"], ["description", "Description"], ["notes", "Notes"]];
  // Subtotals nest in the order chosen: by this, then by that (#408).
  const subtotalChoice = (index) => el("select", { name: `subtotal${index}`,
    "aria-label": index ? `Then subtotal by (${index + 1})` : "Subtotal by" },
    [["", index ? "(no more)" : "No groups"], ...groupings].map(([value, label]) =>
      el("option", { value,
        selected: value === ((saved.subtotals || [])[index] || "") ? "selected" : null }, label)));
  const results = el("div", { class: "find-results" });
  const readCriteria = () => {
    state.find = Object.fromEntries(new FormData(form).entries());
    state.find.accounts = [...accountChoice.selectedOptions].map((option) => option.value);
    state.find.subtotals = [0, 1, 2].map((index) => form.elements[`subtotal${index}`].value);
    const stop = state.find.subtotals.indexOf("");
    if (stop >= 0) state.find.subtotals = state.find.subtotals.slice(0, stop);
    state.find.no_subaccounts = form.elements.subaccounts.checked ? "" : "true";
  };
  const form = el("form", { class: "entry find-form", onsubmit: (event) => {
    event.preventDefault();
    readCriteria();
    run().catch((error) => say(error.message, "error"));
  } },
    field("Text", input("text", { placeholder: "Anything a transaction holds" })),
    field("Accounts", accountChoice),
    el("label", { class: "check" }, el("input", { type: "checkbox", name: "subaccounts",
      checked: saved.no_subaccounts === "true" ? null : "checked" }), " Include subaccounts"),
    field("From", input("start", { type: "date" })),
    field("To", input("end", { type: "date" })),
    field("Amount exactly", input("amount", { inputmode: "decimal" })),
    field("At least", input("min", { inputmode: "decimal" })),
    field("At most", input("max", { inputmode: "decimal" })),
    field("Direction", select("direction", [["any", "In or out"], ["debit", "Money in (debit)"],
      ["credit", "Money out (credit)"]])),
    field("Reconciled", select("reconciled", [["any", "Yes or no"], ["yes", "Yes"], ["no", "No"]])),
    field("Tag", input("tag")),
    field("Sort by", select("sort", [["date", "Date"], ["amount", "Amount"], ["account", "Account"],
      ["description", "Description"]])),
    el("label", { class: "check" }, el("input", { type: "checkbox", name: "descending",
      checked: saved.descending ? "checked" : null }), " Descending"),
    field("Subtotal by", subtotalChoice(0)),
    field("Then by", subtotalChoice(1)),
    field("Then by", subtotalChoice(2)),
    el("button", { class: "action primary", type: "submit" }, "Find"));
  const totals = (map) => Object.entries(map).map(([code, value]) => `${money(value)} ${code}`)
    .join(", ") || money("0");
  const criteria = () => {
    const values = state.find || {};
    const query = new URLSearchParams();
    for (const name of ["text", "start", "end", "amount", "min", "max", "direction",
      "reconciled", "tag", "sort"]) {
      if (values[name]) query.set(name, values[name]);
    }
    for (const handle of values.accounts || []) query.append("account", handle);
    for (const level of values.subtotals || []) query.append("subtotal", level);
    if (values.no_subaccounts === "true") query.set("no_subaccounts", "true");
    if (values.descending) query.set("descending", "true");
    return query;
  };
  const run = async () => {
    const data = await get(`/api/find?${criteria()}`);
    const grouped = (data.subtotals || []).length > 0;
    const rows = [];
    const indent = (depth) => ({ style: `padding-left:${depth * 1.5}em` });
    const splitRows = (group) => {
      for (const entry of group.entries) {
        rows.push(el("tr", { class: "find-transaction", "data-transaction": entry.transaction,
          ondblclick: () => jumpTo(entry.account, entry.transaction) },
          el("td", {}, entry.date), el("td", {}, entry.num),
          el("td", { colspan: "4" }, entry.description)));
        for (const leg of entry.legs) {
          rows.push(el("tr", { class: leg.matched ? "find-leg matched" : "find-leg",
            ondblclick: () => jumpTo(leg.account, entry.transaction) },
            el("td", { colspan: "2" }), el("td", { class: "muted" }, leg.memo),
            el("td", {}, el("button", { class: "action", type: "button",
              title: "Open this register on this transaction",
              onclick: () => jumpTo(leg.account, entry.transaction) }, leg.account_name)),
            el("td", { class: "num" }, leg.matched ? money(leg.amount) : ""),
            el("td", { class: "num muted" }, leg.matched ? "" : money(leg.amount))));
        }
      }
    };
    const nested = (group) => {
      rows.push(el("tr", { class: "find-group" },
        el("th", { colspan: "6", ...indent(group.depth) }, group.key)));
      if (group.children.length) group.children.forEach(nested);
      else splitRows(group);
      rows.push(el("tr", { class: "total" },
        el("th", { colspan: "4", ...indent(group.depth) }, `Subtotal: ${group.key}`),
        el("td", { class: "num" }, totals(group.totals)), el("td")));
    };
    for (const group of data.groups) {
      if (grouped) nested(group); else splitRows(group);
    }
    rows.push(el("tr", { class: "total" },
      el("th", { colspan: "4" },
        `Total: ${data.splits} split(s) in ${data.transactions} transaction(s)`),
      el("td", { class: "num" }, totals(data.totals)), el("td")));
    results.replaceChildren(
      el("div", { class: "toolbar no-print" },
        el("button", { class: "action", type: "button", onclick: () => window.print() },
          "Print…")),
      el("h2", { class: "print-only" }, "Transaction detail"),
      table(["Date", "Num", "Description", "Account", { label: "Amount", num: true },
        { label: "Other legs", num: true }], rows));
  };
  if (state.find) run().catch((error) => say(error.message, "error"));
  return el("div", {},
    el("p", { class: "note" }, "Search every register, or the accounts chosen. "
      + "An amount finds the leg of that size, "
      + "in or out; text finds anything a transaction holds. Each transaction shows all its "
      + "legs; the totals add the ones found, in the Amount column. Choose an account, or "
      + "double-click a row, to open that register on the transaction."),
    el("div", { class: "panel panel-pad-16 no-print" }, form),
    replaceSection({ search: () => { readCriteria(); return criteria().toString(); },
      chosen: () => [...accountChoice.selectedOptions].map((option) => option.value),
      replaced: run }), results);
}
