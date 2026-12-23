// The setup guide: a setup breadlet's questions a page at a time, then what it
// proposes (the accounts and beginning plan), written only when the household
// chooses to (POST /api/setup/apply, the book server's apply_setup).

async function showSetupGuide() {
  const listed = await get("/api/breadlets?kind=setup");
  if (!listed.breadlets.length) {
    return el("p", { class: "note" }, "No setup guide is installed.");
  }
  const page = el("section", { class: "setup-guide" });
  const breadlet = listed.breadlets.find((item) => item.id === "household-setup")
    || listed.breadlets[0];
  const form = breadletOptions(breadlet);
  const pages = [...new Set(breadlet.options.map((option) => option.page || breadlet.name))];
  let step = 0;
  let proposal = null;
  const heading = el("h2");
  const body = el("div", { class: "setup-questions" }, ...form.fields);
  const message = el("p", { class: "note neg", role: "alert", hidden: "" });
  const buttons = el("div", { class: "toolbar" });
  const say = (text) => { message.textContent = text; message.hidden = !text; };

  const ask = () => {
    proposal = null;
    heading.textContent = `Step ${step + 1} of ${pages.length + 1}: ${pages[step]}`;
    form.refresh();
    // Only this page's questions show; an unanswered earlier answer may hide some.
    form.fields.forEach((field) => {
      if (field.dataset.page !== pages[step]) field.hidden = true;
    });
    body.replaceChildren(...form.fields);
    buttons.replaceChildren(
      el("button", { class: "action", type: "button", disabled: step === 0 ? "" : null,
        onclick: () => { step -= 1; say(""); ask(); } }, "Back"),
      step + 1 < pages.length
        ? el("button", { class: "action primary", type: "button",
          onclick: () => { step += 1; say(""); ask(); } }, "Next")
        : el("button", { class: "action primary", type: "button", onclick: () => review() },
          "Review"));
    const first = form.fields.find((field) => !field.hidden);
    if (first) first.querySelector("input, select")?.focus();
  };

  const review = async () => {
    say("");
    let found;
    try {
      found = await post("/api/setup/propose", { id: breadlet.id, answers: form.values() });
    } catch (error) {
      // An answer it cannot use: back to the page with that question.
      const option = breadlet.options.find((item) => (error.fields || []).includes(item.key));
      if (option) step = Math.max(0, pages.indexOf(option.page || breadlet.name));
      ask();
      say(error.message);
      return;
    }
    proposal = found.proposal;
    heading.textContent = `Step ${pages.length + 1} of ${pages.length + 1}: Review`;
    body.replaceChildren(
      el("p", { class: "note" }, "Nothing is written until you choose Set up the book. "
        + "Accounts the book already has are used as they are, and the whole setup "
        + "is one step Undo takes back."),
      renderDocument(found.document));
    buttons.replaceChildren(
      el("button", { class: "action", type: "button",
        onclick: () => { step = pages.length - 1; ask(); } }, "Back"),
      el("button", { class: "action primary", type: "button", onclick: () => apply() },
        "Set up the book"));
  };

  const apply = async () => {
    say("");
    let applied;
    try {
      applied = (await post("/api/setup/apply", { proposal })).setup;
    } catch (error) {
      say(error.message);
      return;
    }
    const plural = (count, noun) => `${count} ${noun}${count === 1 ? "" : "s"}`;
    heading.textContent = "The book is set up";
    body.replaceChildren(el("p", {},
      `Added ${plural(applied.created.length, "account")} and `
      + `${plural(applied.schedules.length, "scheduled transaction")}`
      + (applied.existing.length
        ? `; ${plural(applied.existing.length, "account")} already in the book were used as they are.`
        : ".")));
    buttons.replaceChildren(
      el("button", { class: "action primary", type: "button", onclick: () => switchTo("Accounts") },
        "Open Accounts"),
      el("button", { class: "action", type: "button", onclick: () => switchTo("Scheduled") },
        "Open Scheduled"),
      el("button", { class: "action", type: "button", onclick: () => switchTo("Plan") },
        "Open Plan"));
  };

  page.append(
    el("p", { class: "note" }, breadlet.description),
    heading, message, body, buttons);
  ask();
  return page;
}
