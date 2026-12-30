// Scenarios: dated events, assumptions, and the scenario manager.

// A child scenario inherits its parent's items, live: each list names an
// inherited item's source, and leftOutTable lists the inherited items a scenario
// leaves out, each with Inherit again.
function originNote(item) {
  return item.inherited ? `From ${item.scenario_source}` : "This scenario";
}

async function setInherited(handle, kind, key, inherit) {
  await post("/api/scenario/inherited", { handle, kind, key, inherit });
}

function leftOutTable(handle, kind, rows, describe) {
  if (!rows || !rows.length) return null;
  return el("div", { class: "left-out" },
    el("h4", {}, "Left out of this scenario"),
    table(["Item", "From", "Action"], rows.map((row) => el("tr", {},
      el("td", {}, describe(row)),
      el("td", {}, row.scenario_source),
      el("td", {}, el("button", {
        class: "action", type: "button",
        onclick: async () => {
          try {
            await setInherited(handle, kind, row.key, true);
            say("Inherited again.");
            render();
          } catch (error) { say(error.message, "error"); }
        },
      }, "Inherit again"))))));
}

async function scenarioEventPanel(handle, fromMonth) {
  const data = await get(`/api/scenario/events?handle=${encodeURIComponent(handle)}`);
  const mode = state.scenarioEvent;
  const baselineOptions = data.baseline.map((item) => el("option", { value:item.handle }, item.name));
  const actions = el("div", { class:"toolbar compact" },
    el("button", { class:"action", type:"button", onclick:()=>{ state.scenarioEvent={kind:"add"}; render(); } }, "Add estimate…"),
    el("button", { class:"action", type:"button", onclick:()=>{ state.scenarioEvent={kind:"alter"}; render(); } }, "Alter baseline…"),
    el("button", { class:"action", type:"button", onclick:()=>{ state.scenarioEvent={kind:"suppress"}; render(); } }, "Suppress baseline…"));
  let editor = null;
  if (mode && mode.kind === "suppress") {
    const select = el("select", { name:"source" }, baselineOptions);
    editor = el("form", { class:"toolbar", onsubmit:async(e)=>{ e.preventDefault(); const v=Object.fromEntries(new FormData(e.target)); await post("/api/scenario/event/suppress", {handle, source_schedule:v.source}); state.scenarioEvent=null; say("Baseline schedule suppressed in this scenario."); render(); } },
      el("label", {}, "Baseline schedule ", select), el("button", {class:"action primary"}, "Suppress"), el("button", {class:"action", type:"button", onclick:()=>{state.scenarioEvent=null;render();}}, "Cancel"));
  } else if (mode && (mode.kind === "add" || mode.kind === "alter" || mode.kind === "edit")) {
    const simpleBase = data.baseline.filter(x=>x.simple);
    let source = mode.kind === "alter" ? simpleBase.find(x=>x.handle===mode.source) || simpleBase[0] : null;
    const categories = data.accounts;
    const sourceSelect = mode.kind === "alter" ? el("select", {name:"source", onchange:e=>{state.scenarioEvent={kind:"alter",source:e.target.value};render();}}, simpleBase.map(x=>el("option",{value:x.handle,selected:x.handle===source?.handle?"selected":null},x.name))) : null;
    const existing = mode.kind === "alter" ? data.changes.find((x)=>x.source_schedule===source?.handle && x.enabled)
      : mode.kind === "edit" ? data.changes.find((x)=>x.handle===mode.estimate) : null;
    const editSource = mode.draft || existing || source;
    const category = editSource?.category || categories[0]?.handle || "";
    const funding = editSource?.funding || data.accounts.find(a=>a.handle!==category)?.handle || "";
    const planningFlow = editSource?.planning_flow || "";
    const investmentActivity = editSource?.investment_activity || "";
    const growthPolicy = editSource?.growth_policy || "auto";
    let refreshTimeline = () => {};
    const changed = () => refreshTimeline();
    const versions = versionsEditor(data.accounts, editSource?.versions || [],
      async (chosen) => (await post("/api/scenario/event/version-start",
        { ...saveBody(), new_version:chosen })).version, changed);
    const skipEditor = occurrenceTimelineEditor(
      "Skip occurrences", editSource?.skipped || [], false, changed);
    const preview = schedulePreviewNode();
    const additionalSplits = planningSplitEditor(
      data.accounts, editSource?.additional_splits || [], changed);
    let changeCount = versions.count();
    try { changeCount += skipEditor.values().length; } catch (_e) { changeCount += 1; }
    const changesSection = el("details", {class:"form-section", open:changeCount ? "open" : null},
      el("summary", {}, changeCount ? `Future changes (${changeCount})` : "Future changes"),
      versions.node, skipEditor.node);
    // One body for saving and for the preview of what a save would store.
    const saveBody = () => { const v=Object.fromEntries(new FormData(form)); return {handle, source_schedule:mode.kind==="alter"?v.source:null, estimate:mode.kind==="edit"?mode.estimate:null, name:v.name, growth_policy:v.growth_policy, category:v.category, funding:v.funding, category_planning_flow:v.category_planning_flow || null, planning_flow:v.planning_flow || null, investment_activity:v.investment_activity || null, amount:v.amount, additional_splits:additionalSplits.values(), versions:versions.values(), skipped:skipEditor.values(), frequency:v.frequency, interval:v.interval, start:v.start, end:v.end, count:v.count, weekend:v.weekend, estimate_evidence:editSource?.estimate_evidence || null}; };
    const form = el("form", { class:"scenario-fields", onsubmit:async(e)=>{e.preventDefault(); await post("/api/scenario/event/save", saveBody()); state.scenarioEvent=null; say("Scenario event saved."); render(); } },
      sourceSelect ? el("label", {}, "Baseline schedule", sourceSelect) : null,
      el("label", {}, "Name", el("input", {name:"name", required:"required", value:editSource?.name || ""})),
      el("label", {}, "Category / investment account", el("select", {name:"category"}, categories.map(a=>el("option",{value:a.handle,selected:a.handle===category?"selected":null},a.name)))),
      el("label", {}, "Paid from / into", el("select", {name:"funding"}, data.accounts.map(a=>el("option",{value:a.handle,selected:a.handle===funding?"selected":null},a.name)))),
      el("label", {}, "Amount", el("input", {name:"amount", required:"required", inputmode:"decimal", value:editSource?.amount || ""})),
      preview.node,
      el("label", {}, "Repeats", frequencyControl(editSource ? {frequency_key:editSource.frequency, interval:editSource.interval} : null)),
      el("label", {}, "First occurrence", el("input", {name:"start", type:"date", required:"required", value:editSource?.start || `${fromMonth}-01`})),
      el("label", {}, "End date (optional)", el("input", {name:"end", type:"date", value:editSource?.end || ""})),
      el("label", {}, "Occurrence count (optional)", el("input", {name:"count", type:"number", min:"1", step:"1", value:editSource?.count || ""})),
      el("p", {class:"note"}, "Use either an end date or an occurrence count, not both."),
      // Splits, future changes, and defaults set once are folded away (#383).
      el("details", {class:"form-section"}, el("summary", {}, "Splits"), additionalSplits.node),
      changesSection,
      el("details", {class:"form-section"}, el("summary", {}, "Advanced"),
      el("label", {}, "Projection growth", el("select", {name:"growth_policy"},
        [["auto","Automatic from schedule contents"],["none","No growth - fixed nominal amount"],
         ["income","Income growth"],["inflation","Expense inflation"]].map(([value,label])=>
          el("option",{value,selected:value===growthPolicy?"selected":null},label)))),
      el("label", {}, "Category planning purpose", el("select", {name:"category_planning_flow"},
        [["","Ordinary category activity"],["retirement_saving","Retirement saving"],
         ["benefit_funding","Benefit / FSA funding"],["debt_principal","Debt principal"],
         ["retirement_income","Retirement distribution"]].map(([value,label])=>
          el("option",{value,selected:value===(editSource?.category_planning_flow || "")?"selected":null},label)))),
      el("label", {}, "Planning purpose override", el("select", {name:"planning_flow"},
        [["","Ordinary transfer"],["retirement_saving","Retirement saving"],
         ["benefit_funding","Benefit / FSA funding"],["debt_principal","Debt principal"],
         ["retirement_income","Retirement distribution"]].map(([value,label])=>
          el("option",{value,selected:value===planningFlow?"selected":null},label)))),
      el("label", {}, "Investment activity", el("select", {name:"investment_activity"},
        INVESTMENT_ACTIVITY_OPTIONS.map(([value,label])=>
          el("option",{value,selected:value===investmentActivity?"selected":null},label)))),
      el("label", {}, "Weekend", el("select", {name:"weekend"}, [["none","Leave on the day"],["previous","Move to Friday before"],["next","Move to Monday after"]].map(([v,l])=>el("option",{value:v,selected:v===(editSource?.weekend||"none")?"selected":null},l))))),
      el("div", {class:"toolbar"}, el("button",{class:"action primary"},"Save scenario change"), el("button",{class:"action",type:"button",onclick:()=>{state.scenarioEvent=null;render();}},"Cancel")));
    const refreshOccurrenceOptions = async () => {
      const values = Object.fromEntries(new FormData(form).entries());
      if (!values.start) return;
      try {
        const payload = {
          frequency:values.frequency, interval:values.interval, start:values.start, end:values.end || null,
          count:values.count || null, weekend:values.weekend, amount:values.amount,
        };
        try { payload.skipped = skipEditor.values(); } catch (_error) {}
        const result = await post("/api/scheduled/occurrences", payload);
        skipEditor.setOptions(result.occurrences);
      } catch (_error) {
        skipEditor.setOptions([]);
      }
      try {
        preview.show((await post("/api/scenario/event/preview", saveBody())).preview || []);
      } catch (_error) {
        preview.show([]);
      }
    };
    [form.elements.frequency, form.elements.interval, form.elements.start, form.elements.end,
      form.elements.count, form.elements.weekend]
      .forEach((control)=>control.addEventListener("change", refreshOccurrenceOptions));
    form.elements.start.addEventListener("input", refreshOccurrenceOptions);
    refreshTimeline = refreshOccurrenceOptions;
    form.elements.amount.addEventListener("change", refreshOccurrenceOptions);
    refreshOccurrenceOptions();
    editor = form;
  }
  const changes = data.changes.length ? table(["Change", "Baseline", "State", "Source", "Action"],
    data.changes.map((change) => el("tr", {},
      el("td", {}, change.name),
      el("td", {}, change.source_name || "Scenario-only estimate"),
      el("td", {}, change.enabled ? "Active" : "Suppressed"),
      el("td", {}, originNote(change)),
      el("td", {}, el("div", { class: "toolbar compact" },
        change.source_schedule === null ? el("button", {
          class: "action", type: "button",
          onclick: () => { state.scenarioEvent = {kind:"edit", estimate:change.handle}; render(); },
        }, "Edit") : null,
        el("button", {
          class: "action destructive", type: "button",
          onclick: async () => {
            if (!confirm(change.inherited ? "Leave this event out of this scenario?" : "Remove this scenario event?")) return;
            try {
              await post("/api/scenario/event/remove", { handle, event: change.handle });
              say(change.inherited ? "Left out of this scenario." : "Scenario event removed.");
              render();
            } catch (error) { say(error.message, "error"); }
          },
        }, change.inherited ? "Leave out" : "Remove"))))))
    : el("p", { class:"note" }, "No scenario-specific recurring changes yet.");
  const leftOut = leftOutTable(handle, "schedule_overrides", data.left_out, (row) => row.name || row.key);
  return el("div", {class:"panel scenario-events"}, el("h3",{},`Scenario events — ${data.scenario.name}`), actions, editor, changes, leftOut);
}

const ASSUMPTION_FIELDS = [
  ["Income growth", "income_growth"],
  ["Expense inflation", "expense_inflation"],
  ["Investment return", "investment_return"],
  ["Cash interest", "cash_interest"],
  ["Liability interest", "liability_interest"],
];

function rateToPercent(value) {
  // Rounded so that a binary fraction such as 0.07 * 100 shows as 7.
  return value === null || value === undefined || value === ""
    ? "" : String(Number((Number(value) * 100).toFixed(6)));
}

function percentToRate(value) {
  return String(value).trim() === "" ? "" : String(Number((Number(value) / 100).toFixed(8)));
}

function assumptionInputs(assumptions, prefix = "") {
  return el("div", { class: "assumption-grid" }, ASSUMPTION_FIELDS.map(([label, field]) =>
    el("label", {}, label,
      el("span", { class: "rate-input" },
        el("input", {
          type: "number", min: "-100", max: "100", step: "0.01",
          name: `${prefix}${field}`, value: rateToPercent(assumptions[field]),
        }),
        el("span", { class: "muted" }, "%")))));
}

function scenarioAssumptionInputs(scenario) {
  const overrides = new Set(scenario.assumption_overrides || []);
  return el("div", { class: "assumption-grid" }, ASSUMPTION_FIELDS.map(([label, field]) =>
    el("label", {}, label,
      el("span", { class: "rate-input" },
        el("input", {
          type: "number", min: "-100", max: "100", step: "0.01",
          name: field, value: rateToPercent(scenario.assumptions[field]),
        }),
        el("span", { class: "muted" }, "%")),
      scenario.base ? null : el("span", { class: "note" },
        el("input", {
          type: "checkbox", name: `override_${field}`,
          checked: overrides.has(field) ? "checked" : null,
        }),
        overrides.has(field)
          ? ` Scenario override`
          : ` Inherited from ${scenario.assumption_sources?.[field] || "parent"}`))));
}

function readAssumptionOverrides(form) {
  const values = new FormData(form);
  return ASSUMPTION_FIELDS.filter(([, field]) => values.has(`override_${field}`))
    .map(([, field]) => field);
}

function readAssumptions(form, prefix = "") {
  const values = new FormData(form);
  return Object.fromEntries(ASSUMPTION_FIELDS.map(([, field]) =>
    [field, percentToRate(values.get(`${prefix}${field}`))]));
}

// What the projection does when cash runs short (lib/shortfall.py).
function shortfallInputs(rule, source) {
  const percent = (label, name, title) => el("label", { title }, label,
    el("span", { class: "rate-input" },
      el("input", { type: "number", min: "0", max: "100", step: "0.01",
        name: `shortfall_${name}`, value: rateToPercent(rule[name]) }),
      el("span", { class: "muted" }, "%")));
  return el("fieldset", { class: "shortfall-rule" },
    el("legend", {}, "When cash runs short"),
    el("label", { class: "shortfall-switch" },
      el("input", { type: "checkbox", name: "shortfall_enabled",
        checked: rule.enabled ? "checked" : null }),
      " Pause contributions, then sell investments"),
    el("p", { class: "note" }, "What is still missing shows as Unfunded, a debt at the "
      + `borrowing rate. Turned off, cash goes below zero instead. Set in ${source}.`),
    el("div", { class: "assumption-grid" },
      el("label", { title: "Cash is kept at this amount while there is anything to sell" },
        "Minimum cash", el("input", { type: "number", min: "0", step: "0.01",
          name: "shortfall_minimum_cash", value: rule.minimum_cash })),
      percent("Tax on investment sales", "investment_tax",
        "The part of each sale from a taxable account that goes in tax"),
      percent("Tax on retirement withdrawals", "retirement_tax",
        "The part of each withdrawal from a retirement account that goes in tax"),
      el("label", { title: "Retirement accounts are not used before this date; blank is never" },
        "Use retirement accounts from", el("input", { type: "date",
          name: "shortfall_retirement_from", value: rule.retirement_from || "" })),
      percent("Borrowing rate", "borrowing_rate",
        "The yearly rate charged on bills that nothing covers")));
}

function readShortfall(form) {
  const values = new FormData(form);
  return {
    enabled: values.has("shortfall_enabled"),
    minimum_cash: values.get("shortfall_minimum_cash") || "0",
    retirement_from: values.get("shortfall_retirement_from") || null,
    ...Object.fromEntries(["investment_tax", "retirement_tax", "borrowing_rate"].map((name) =>
      [name, percentToRate(values.get(`shortfall_${name}`)) || "0"])),
  };
}

function accountAssumptionInputs(accounts, assumptions) {
  const overrides = assumptions.per_account || {};
  if (!accounts.length) return el("p", {class:"note"},
    "No investment or liability accounts are available for account-specific rates.");
  return el("div", {class:"assumption-grid"}, accounts.map((account) => {
    const inherited = account.class === "liability" ? "liability default" : "investment default";
    return el("label", {}, account.name,
      el("span", {class:"rate-input"},
        el("input", {
          type:"number", min:"-100", max:"100", step:"0.01",
          name:`account_rate_${account.handle}`,
          value: rateToPercent(overrides[account.handle] ?? ""),
          placeholder: inherited,
        }),
        el("span", {class:"muted"}, "%")));
  }));
}

function readAccountAssumptions(form, accounts) {
  const values = new FormData(form);
  return Object.fromEntries(accounts.map((account) => [
    account.handle, percentToRate(values.get(`account_rate_${account.handle}`)),
  ]).filter(([, value]) => value !== ""));
}

// Projection keeps its last result; a changed list of scenarios needs a new one.
function forgetProjection() {
  state.projectionData = null;
  state.projectionComparison = null;
  state.projectionCompareHandle = null;
}

async function showScenarios() {
  const data = await get("/api/scenarios");
  const requested = state.scenarioManager || "";
  let selected = data.scenarios.find((item) => (item.handle || "") === requested);
  if (!selected) {
    selected = data.scenarios[0];
    state.scenarioManager = selected.handle || "";
  }

  const picker = el("select", {
    onchange: (event) => {
      state.scenarioManager = event.target.value;
      state.scenarioPeriod = null;
      state.scenarioDrawdown = null;
      render();
    },
  }, data.scenarios.map((scenario) => el("option", {
    value: scenario.handle || "",
    selected: (scenario.handle || "") === (selected.handle || "") ? "selected" : null,
  }, scenario.name)));

  const base = selected.base;
  const scenariosByHandle = new Map(data.scenarios
    .filter((scenario) => scenario.handle)
    .map((scenario) => [scenario.handle, scenario]));
  const wouldCreateParentCycle = (candidate) => {
    const seen = new Set();
    let ancestor = candidate;
    while (ancestor?.parent_handle && !seen.has(ancestor.handle)) {
      if (ancestor.parent_handle === selected.handle) return true;
      seen.add(ancestor.handle);
      ancestor = scenariosByHandle.get(ancestor.parent_handle);
    }
    return false;
  };
  const form = el("form", { class: "scenario-editor", onsubmit: async (event) => {
    event.preventDefault();
    const values = new FormData(event.target);
    try {
      const assumptions = readAssumptions(event.target);
      assumptions.per_account = readAccountAssumptions(
        event.target, data.projection_accounts || []);
      const saved = await post("/api/scenario/save", {
        handle: selected.handle,
        name: values.get("name"),
        description: values.get("description"),
        parent_handle: base ? null : values.get("parent_handle"),
        assumptions,
        assumption_overrides: base ? undefined : readAssumptionOverrides(event.target),
      });
      forgetProjection();
      state.scenarioManager = saved.handle || "";
      say(base ? "Base scenario assumptions saved in this book." : "Scenario saved.");
      render();
    } catch (error) { say(error.message, "error"); }
  } },
    el("div", { class: "scenario-fields" },
      el("label", {}, "Name", el("input", {
        name: "name", value: selected.name, disabled: base ? "disabled" : null,
      })),
      el("label", {}, "Description", el("input", {
        name: "description", value: selected.description || "", disabled: base ? "disabled" : null,
      })),
      base ? null : el("label", {}, "Inherit assumptions from", el("select", {
        name: "parent_handle",
      }, [
        el("option", {
          value: "", selected: selected.parent_handle ? null : "selected",
        }, "Base scenario"),
        ...data.scenarios.filter((scenario) => !scenario.base
            && scenario.handle !== selected.handle && !wouldCreateParentCycle(scenario))
          .map((scenario) => el("option", {
            value: scenario.handle,
            selected: scenario.handle === selected.parent_handle ? "selected" : null,
          }, scenario.name)),
      ]))),
    el("h3", {}, base ? "Base annual assumptions" : "Annual assumptions"),
    scenarioAssumptionInputs(selected),
    el("details", {class:"panel"},
      el("summary", {}, "Account-specific projection rates"),
      el("p", {class:"note"},
        "Optional overrides take precedence over the account's own rate and the scenario default."),
      accountAssumptionInputs(data.projection_accounts || [], selected.assumptions)),
    el("div", { class: "toolbar" },
      el("button", { class: "action primary", type: "submit" }, "Save changes"),
      el("button", {
        class: "action", type: "button",
        onclick: async () => {
          try {
            const clone = await post("/api/scenario/duplicate", { handle: selected.handle });
            forgetProjection();
            state.scenarioManager = clone.handle;
            state.scenarioPeriod = null;
            say(`Created "${clone.name}".`);
            render();
          } catch (error) { say(error.message, "error"); }
        },
      }, "Duplicate…"),
      base ? null : el("button", {
        class: "action destructive", type: "button",
        onclick: async () => {
          if (!confirm(`Delete scenario "${selected.name}"?`)) return;
          try {
            await post("/api/scenario/delete", { handle: selected.handle });
            forgetProjection();
            if (state.projectionHandle === selected.handle) state.projectionHandle = null;
            state.scenarioManager = "";
            state.scenarioPeriod = null;
            if (state.plan && state.plan.scenario === selected.handle) state.plan.scenario = null;
            say("Scenario deleted. Base scenario was not changed.");
            render();
          } catch (error) { say(error.message, "error"); }
        },
      }, "Delete…")));

  const periodRows = base ? [] : [...selected.periods]
    .sort((a, b) => a.start.localeCompare(b.start) || (a.end || "9999").localeCompare(b.end || "9999"))
    .map((period) => {
      const changed = ASSUMPTION_FIELDS
        .filter(([, field]) => period[field] !== null)
        .map(([label]) => label)
        .join(", ") || "No rate overrides";
      return el("tr", {},
        el("td", {}, period.start),
        el("td", {}, period.end || "onward"),
        el("td", {}, period.description || changed),
        el("td", { class: "muted" }, changed),
        el("td", {}, originNote(period)),
        el("td", {},
          el("div", { class: "toolbar compact" },
            el("button", {
              class: "action", type: "button",
              onclick: () => { state.scenarioPeriod = period.key; render(); },
            }, "Edit"),
            el("button", {
              class: "action destructive", type: "button",
              onclick: async () => {
                if (!confirm("Delete this dated assumption?")) return;
                try {
                  await post("/api/scenario/period/delete", {
                    handle: selected.handle, index: period.index,
                    inherited_key: period.inherited ? period.key : null,
                  });
                  state.scenarioPeriod = null;
                  say("Dated assumption period deleted.");
                  render();
                } catch (error) { say(error.message, "error"); }
              },
            }, "Delete"))));
    });

  let periodEditor = null;
  if (!base && state.scenarioPeriod !== null) {
    const editing = state.scenarioPeriod === "new" ? null
      : selected.periods.find((period) => period.key === state.scenarioPeriod);
    if (state.scenarioPeriod !== "new" && !editing) state.scenarioPeriod = null;
    else {
      const assumptions = Object.fromEntries(ASSUMPTION_FIELDS.map(([, field]) =>
        [field, editing ? editing[field] : null]));
      periodEditor = el("form", { class: "panel period-editor", onsubmit: async (event) => {
        event.preventDefault();
        const values = new FormData(event.target);
        const rates = readAssumptions(event.target, "period_");
        try {
          await post("/api/scenario/period/save", {
            handle: selected.handle,
            index: editing ? editing.index : null,
            inherited_key: editing && editing.inherited ? editing.key : null,
            start: values.get("start"), end: values.get("end"),
            description: values.get("description"), ...rates,
            per_account: readAccountAssumptions(
              event.target, data.projection_accounts || []),
          });
          state.scenarioPeriod = null;
          say("Dated assumptions saved.");
          render();
        } catch (error) { say(error.message, "error"); }
      } },
        el("h3", {}, editing ? "Edit dated assumptions" : "Add dated assumptions"),
        el("p", { class: "note" },
          "Blank rates inherit the value already in force. Later-starting overlapping periods win for values they override."),
        el("div", { class: "scenario-fields" },
          el("label", {}, "Start", el("input", {
            type: "date", name: "start", required: "required",
            value: editing ? editing.start : new Date().toISOString().slice(0, 10),
          })),
          el("label", {}, "Through (blank = onward)", el("input", {
            type: "date", name: "end", value: editing ? (editing.end || "") : "",
          })),
          el("label", {}, "Description", el("input", {
            name: "description", value: editing ? (editing.description || "") : "",
          }))),
        assumptionInputs(assumptions, "period_"),
        el("details", {class:"panel"},
          el("summary", {}, "Dated account-specific projection rates"),
          el("p", {class:"note"},
            "Blank values inherit the account rate already in force for this date."),
          accountAssumptionInputs(
            data.projection_accounts || [],
            {per_account: editing ? (editing.per_account || {}) : {}})),
        el("div", { class: "toolbar" },
          el("button", { class: "action primary", type: "submit" }, "Save dated assumptions"),
          el("button", {
            class: "action", type: "button",
            onclick: () => { state.scenarioPeriod = null; render(); },
          }, "Cancel")));
    }
  }

  return el("div", {},
    el("div", { class: "toolbar" },
      el("button", { class: "action", onclick: () => switchTo("Plan") }, "← Back to Plan"),
      el("label", {}, "Scenario ", picker)),
    el("h2", {}, "Manage scenarios"),
    el("p", { class: "note" },
      "Base scenario assumptions apply to the default plan. A saved scenario inherits everything from its parent (Base or another saved scenario): its assumptions, dated assumptions, scenario events, drawdowns, and goal and reimbursement changes, including later changes to the parent. Change or leave out anything in the scenario itself; the parent is unchanged."),
    el("div", { class: "panel scenario-panel" }, form),
    base
      ? el("p", { class: "note" },
          "Dated assumption periods belong to saved scenarios. Base uses the book's baseline scheduled and estimated activity.")
      : el("div", {},
          el("div", { class: "toolbar" },
            el("h3", { class: "push-right" }, "Dated assumptions"),
            el("span", { class: "muted" }, `${selected.schedule_changes} scenario event change(s)`),
            el("button", {
              class: "action", type: "button",
              onclick: () => { state.scenarioPeriod = "new"; render(); },
            }, "Add dated assumptions…")),
          periodRows.length
            ? table(["Start", "Through", "Description", "Overrides", "Source", "Action"], periodRows)
            : el("p", { class: "note" }, "No dated assumption periods."),
          leftOutTable(selected.handle, "assumption_periods",
            (selected.left_out || {}).assumption_periods,
            (row) => `${row.item.start} — ${row.item.end || "onward"}${row.item.description ? `: ${row.item.description}` : ""}`),
          periodEditor,
          drawdownSection(data, selected),
          leftOutTable(selected.handle, "goal_overrides",
            (selected.left_out || {}).goal_overrides,
            (row) => `Savings goal change: ${(data.left_out_names || {})[row.key] || row.key}`),
          leftOutTable(selected.handle, "reimbursement_overrides",
            (selected.left_out || {}).reimbursement_overrides,
            (row) => `Expected reimbursement change: ${(data.left_out_names || {})[row.key] || row.key}`)));
}

// Retirement drawdowns: monthly withdrawals a saved scenario projects from a
// holding account into cash. The service validates; a refusal changes nothing.
function drawdownSection(data, selected) {
  const sources = data.drawdown_sources || [];
  const targets = data.drawdown_targets || [];
  const nameOf = (handle) => ([...sources, ...targets].find((item) => item.handle === handle)
    || { name: handle }).name;
  // Rounded to 8 places only to hide binary floating-point noise in display.
  const percent = (rate) => String(Number((Number(rate) * 100).toFixed(8)));
  const describe = (drawdown) => drawdown.annual_rate !== null
    ? `${percent(drawdown.annual_rate)}% of the balance a year`
    : `${money(drawdown.annual_amount)} a year${drawdown.escalate ? ", rising with inflation" : ""}`;
  const rows = selected.drawdowns.map((drawdown) => el("tr", {},
    el("td", {}, nameOf(drawdown.account)),
    el("td", {}, nameOf(drawdown.into)),
    el("td", {}, drawdown.start),
    el("td", {}, drawdown.end || "onward"),
    el("td", {}, describe(drawdown)),
    el("td", {}, originNote(drawdown)),
    el("td", {},
      el("div", { class: "toolbar compact" },
        el("button", {
          class: "action", type: "button",
          onclick: () => { state.scenarioDrawdown = drawdown.handle; render(); },
        }, "Edit"),
        el("button", {
          class: "action destructive", type: "button",
          onclick: async () => {
            if (!confirm("Delete this drawdown?")) return;
            try {
              await post("/api/scenario/drawdown/delete", {
                handle: selected.handle, drawdown: drawdown.handle,
              });
              state.scenarioDrawdown = null;
              say("Drawdown removed.");
              render();
            } catch (error) { say(error.message, "error"); }
          },
        }, "Remove")))));

  let editor = null;
  const editing = selected.drawdowns.find((item) => item.handle === state.scenarioDrawdown);
  if (state.scenarioDrawdown !== "new" && !editing) state.scenarioDrawdown = null;
  if (state.scenarioDrawdown !== null) {
    const choose = (name, items, value) => el("select", { name, required: "required" },
      items.map((item) => el("option", {
        value: item.handle, selected: item.handle === value ? "selected" : null,
      }, item.name)));
    const byRate = editing ? editing.annual_rate !== null : false;
    editor = el("form", { class: "panel drawdown-editor", onsubmit: async (event) => {
      event.preventDefault();
      const values = new FormData(event.target);
      const method = values.get("method");
      const share = String(values.get("annual_rate") || "").trim();
      try {
        await post("/api/scenario/drawdown/save", {
          handle: selected.handle,
          drawdown: editing ? editing.handle : null,
          account: values.get("account"), into: values.get("into"),
          start: values.get("start"), end: values.get("end"), method,
          annual_amount: values.get("annual_amount"),
          annual_percent: share,
          escalate: values.get("escalate") === "on",
        });
        state.scenarioDrawdown = null;
        say("Drawdown saved.");
        render();
      } catch (error) { say(error.message, "error"); }
    } },
      el("h3", {}, editing ? "Edit drawdown" : "Add drawdown"),
      el("p", { class: "note" },
        "Withdrawals happen monthly on the start date's day. A fixed yearly amount is taken in twelve parts; a share of the balance takes a twelfth of that share of the projected balance each month. A withdrawal never takes more than the account holds."),
      el("div", { class: "scenario-fields" },
        el("label", {}, "Withdraw from", choose("account", sources, editing && editing.account)),
        el("label", {}, "Pay into", choose("into", targets, editing && editing.into)),
        el("label", {}, "Start", el("input", {
          type: "date", name: "start", required: "required",
          value: editing ? editing.start : new Date().toISOString().slice(0, 10),
        })),
        el("label", {}, "Through (blank = onward)", el("input", {
          type: "date", name: "end", value: editing ? (editing.end || "") : "",
        }))),
      el("fieldset", {},
        el("legend", {}, "Withdraw"),
        el("label", {}, el("input", {
          type: "radio", name: "method", value: "amount", checked: byRate ? null : "checked",
        }), " A fixed yearly amount "),
        el("input", {
          name: "annual_amount", inputmode: "decimal", "aria-label": "Yearly amount",
          value: editing && editing.annual_amount !== null ? editing.annual_amount : "",
        }),
        el("label", {}, el("input", {
          type: "checkbox", name: "escalate",
          checked: !editing || editing.escalate ? "checked" : null,
        }), " Rise with expense inflation each year"),
        el("br"),
        el("label", {}, el("input", {
          type: "radio", name: "method", value: "rate", checked: byRate ? "checked" : null,
        }), " A yearly share of the balance (%) "),
        el("input", {
          name: "annual_rate", inputmode: "decimal", "aria-label": "Yearly share percent",
          value: byRate ? percent(editing.annual_rate) : "",
        })),
      el("div", { class: "toolbar" },
        el("button", { class: "action primary", type: "submit" }, "Save drawdown"),
        el("button", {
          class: "action", type: "button",
          onclick: () => { state.scenarioDrawdown = null; render(); },
        }, "Cancel")));
  }

  return el("div", {},
    el("div", { class: "toolbar" },
      el("h3", { class: "push-right" }, "Retirement drawdowns"),
      el("button", {
        class: "action", type: "button",
        disabled: sources.length && targets.length ? null : "disabled",
        onclick: () => { state.scenarioDrawdown = "new"; render(); },
      }, "Add drawdown…")),
    rows.length
      ? table(["From", "Into", "Start", "Through", "Withdraws", "Source", "Action"], rows)
      : el("p", { class: "note" }, sources.length && targets.length
        ? "No drawdowns. Add one to model living on retirement or investment savings."
        : "A drawdown needs a retirement or investment account and a cash account."),
    leftOutTable(selected.handle, "drawdowns", (selected.left_out || {}).drawdowns,
      (row) => `${nameOf(row.item.account)} → ${nameOf(row.item.into)}, ${row.item.start}: ${describe(row.item)}`),
    editor);
}
