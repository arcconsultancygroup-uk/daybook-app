// Names, venture, payee and fee for the hire planner come from the owner's config, never from this code
const hireSetup = () => Object.assign({title: "Hire planner", venture: "", payee: "", platform: "the platform", fee_note: "", fee_link: ""}, (typeof PROFILE === "object" && PROFILE.hire_planner) || {});
const plannerTitles = {month:"Month planner", subscriptions:"Subscriptions", get hire() { return hireSetup().title; }};
const plannerMoney = value => value === "" || !Number.isFinite(Number(value)) ? null : Math.round(Number(value) * 100);
const plannerDate = date => new Date(date + "T12:00:00Z");
const plannerISO = date => date.toISOString().slice(0,10);
function dayAfter(date) {
  const next = plannerDate(date);
  next.setUTCDate(next.getUTCDate() + 1);
  return plannerISO(next);
}
function lastMonthDay(month) {
  const [year, number] = month.split("-").map(Number);
  return plannerISO(new Date(Date.UTC(year, number, 0)));
}

let planView = "tools";
let planTool = "";

const planTools = {
  month: {description:"Check which payments fit the account balance.", mark:"M"},
  subscriptions: {description:"Compare the yearly cost of keeping or cutting payments.", mark:"S"},
  hire: {description:"Compare hire income, costs and platform fees.", mark:"H", personal:true}
};

function openPlan(view = "tools") {
  planView = view;
  planTool = "";
  go("plan");
}

function openPlanningTool(key) {
  planView = "tools";
  planTool = key;
  go("plan");
  $("plan-tool-title")?.focus({preventScroll:true});
}

function planningOptions() {
  const tools = Object.entries(planTools).filter(([key]) => key !== "hire" || Boolean(PROFILE.hire_planner?.title)).map(([key,tool]) => ({id:key, title:plannerTitles[key], ...tool}));
  const titles = new Set(tools.map(tool => tool.title));
  for (const sim of PROFILE.simulators || []) {
    if (typeof sim.url !== "string" || titles.has(sim.title) || (typeof sim.title === "string") === false) continue;
    if (URL.canParse(sim.url, location.origin) === false) continue;
    const url = new URL(sim.url, location.origin);
    if (url.origin !== location.origin || url.pathname.startsWith("/legacy/") === false) continue;
    tools.push({id:"sim:" + url.pathname, title:sim.title, url:url.pathname + url.search + url.hash,
      mark:"W", personal:true, description:sim.description || "Compare pay and Universal Credit in a work scenario."});
  }
  return tools;
}

function renderPlan() {
  const el = $("v-plan");
  if (planView === "ask" && $("askForm")) return;
  const tools = planningOptions();
  const tool = tools.find(item => item.id === planTool);
  el.innerHTML = `<div class="seg plan-segments" aria-label="Plan views">
    <button type="button" id="planToolsTab" aria-pressed="${planView === "tools"}">Planning tools</button>
    <button type="button" id="planAskTab" aria-pressed="${planView === "ask"}">Ask DayBook</button></div>
    <div id="planContent"></div>`;
  $("planToolsTab").onclick = () => openPlan("tools");
  $("planAskTab").onclick = () => openPlan("ask");
  const content = $("planContent");
  if (planView === "ask") return renderAsk(content);
  if (tool) {
    content.innerHTML = `<button type="button" class="chip plan-back" id="planBack">← Planning tools</button>
      <article class="card plan-workspace ${tool.url ? "plan-workspace-embedded" : ""}">
        <h2 id="plan-tool-title" tabindex="-1">${esc(tool.title)}</h2>
        <p class="lede">${esc(tool.description)}</p>
        ${tool.url ? `<iframe class="plan-frame" src="${esc(tool.url)}" title="${esc(tool.title)}"></iframe>`
          : '<div id="plannerBody" class="small" role="region" aria-label="Scenario workspace">Reading planning data…</div>'}
      </article>`;
    $("planBack").onclick = () => { openPlan(); $("planToolsTab").focus(); };
    if (tool.url === undefined) return openPlanner(tool.id, $("plannerBody"));
    const frame = content.querySelector(".plan-frame");
    frame.addEventListener("load", () => themePersonalPlanner(frame));
    return;
  }
  const group = (title, entries) => entries.length ? `<section class="plan-tool-group" aria-label="${title}">
    <h2>${title}</h2><div class="plan-tools">${entries.map(item => `<button type="button" class="card plan-card" data-planner="${esc(item.id)}">
      <span class="plan-mark" aria-hidden="true">${esc(item.mark)}</span>
      <span class="plan-card-title">${esc(item.title)}</span><span class="plan-card-description">${esc(item.description)}</span>
      <span class="plan-card-open" aria-hidden="true">→</span></button>`).join("")}</div></section>` : "";
  content.innerHTML = group("Budget and bills", tools.filter(item => item.personal === undefined)) +
    group("Personal scenarios", tools.filter(item => item.personal));
}

function themePersonalPlanner(frame) {
  const doc = frame.contentDocument;
  if (doc == null) return;
  const root = doc.documentElement, theme = getComputedStyle(document.body);
  const aliases = {"surface-1":"surface", "surface-2":"surface2", "text-primary":"ink",
    "text-secondary":"ink2", "muted":"muted", "bg":"surface", "border":"line", "grid":"line",
    "accent":"brand", "good":"good", "warning":"warn", "critical":"bad"};
  for (const [name, source] of Object.entries(aliases)) {
    root.style.setProperty("--" + name, theme.getPropertyValue("--" + source).trim());
  }
  root.style.colorScheme = document.documentElement.dataset.theme ||
    (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  if (doc.getElementById("daybook-personal-style")) return;
  const style = doc.createElement("style");
  style.id = "daybook-personal-style";
  style.textContent = `
    main{padding:6px 2px 14px}
    main > h1{display:none}
    .card,.tile,.flag{border-radius:12px}
    input[type=number],select{min-height:44px}
    :focus-visible{outline:2px solid var(--accent);outline-offset:2px}
    @media(max-width:420px){.tile{min-width:0;padding:9px}.tile .v{font-size:19px;overflow-wrap:anywhere}}
  `;
  doc.head.append(style);
}

async function openPlanner(kind, box) {
  const key = "scenario-" + kind;
  try {
    const sources = {month:"/api/planner", subscriptions:"/api/recurring", hire:"/api/tx?limit=500" + (hireSetup().venture ? "&venture=" + encodeURIComponent(hireSetup().venture) : "")};
    const [evidence, saved, debt] = await Promise.all([
      api(sources[kind]), api("/api/settings?key=" + key), kind === "subscriptions" ? api("/api/debts") : null
    ]);
    if (debt) evidence.sparePence = debt.spare_pence;
    if (!box.isConnected) return;
    let current;
    box.innerHTML = '<div id="plannerControls"></div><div id="plannerResult" aria-live="polite"></div><div id="plannerSaved"></div>';
    const tools = $("plannerControls"), result = $("plannerResult"), comparisons = $("plannerSaved");
    const slots = saved.value || {};
    function compare() {
      comparisons.innerHTML = `<div class="planner-compare"><h3>Compare saved scenarios</h3><div class="btns">
        ${["A","B"].map(slot => `<button class="btn ghost" data-planner-save="${slot}">Save to ${slot}</button>`).join("")}</div>
        <div class="planner-slots">${["A","B"].map(slot => `<div><b>Scenario ${slot}</b>
          ${slots[slot] ? `<p>${esc(slots[slot].summary)}</p><button class="chip" data-planner-load="${slot}">Load ${slot}</button>` : '<p class="muted">Empty</p>'}</div>`).join("")}</div></div>`;
    }
    comparisons.onclick = async event => {
      const save = event.target.closest("[data-planner-save]"), load = event.target.closest("[data-planner-load]");
      if (load) { current = structuredClone(slots[load.dataset.plannerLoad].inputs); render(); return; }
      if (!save) return;
      const summary = result.dataset.summary;
      if (!summary) { toast("Enter the scenario figures first"); return; }
      const slot = save.dataset.plannerSave;
      const next = {...slots, [slot]:{summary, inputs:structuredClone(current)}};
      save.disabled = true;
      try { await api("/api/settings", {[key]:next}); slots[slot] = next[slot]; compare(); toast("Scenario " + slot + " saved"); }
      catch (error) { save.disabled = false; toast(error.message); }
    };
    const definitions = {
      month: [{account:evidence.balances?.find(a => a.pence != null)?.id || "", month:evidence.today?.slice(0,7), opening:"", moves:{}, extras:[]}, renderMonth],
      subscriptions: [{selected:[]}, renderSubscriptionPlan],
      hire: [{hires:"", rate:"", cost:"0", fee:"20", taper:false, allowance:"", award:""}, renderHire]
    };
    const [initial, draw] = definitions[kind];
    current = initial;
    function render() { draw(tools,result,evidence,current,render); }
    render();
    compare();
  } catch (error) { if (box.isConnected) box.textContent = error.message; }
}

function projectMonth(opening, start, end, events) {
  const schedule = new Map();
  for (const event of events) {
    if (event.date < start || event.date > end) continue;
    if (!schedule.has(event.date)) schedule.set(event.date,[]);
    schedule.get(event.date).push(event);
  }
  let balance = opening;
  const daily = [], payments = [];
  for (let date = start; date <= end; date = dayAfter(date)) {
    for (const event of (schedule.get(date) || []).sort((a,b) => a.pence - b.pence)) {
      if (balance != null) balance += event.pence;
      payments.push({...event,balance,shortfall:balance != null && event.pence < 0 ? Math.max(0,-balance) : null});
    }
    daily.push({x:date,y:balance,label:"scheduled activity"});
  }
  return {balance,daily,payments};
}

function renderMonth(tools, result, evidence, state, redraw) {
  const account = evidence.balances.find(a => a.id === state.account);
  const end = lastMonthDay(state.month);
  tools.innerHTML = `<div class="planner-fields">
    <label class="field">Account<select id="planAccount">${evidence.balances.map(a => `<option value="${esc(a.id)}" ${a.id === state.account ? "selected" : ""}>${esc(a.name)}</option>`).join("")}</select></label>
    <label class="field">Forecast through<input id="planMonth" type="month" min="${evidence.today.slice(0,7)}" max="${evidence.end.slice(0,7)}" value="${esc(state.month)}"></label></div>
    <label class="field">Override today’s starting balance (£)<input id="planOpening" type="number" step="0.01" value="${esc(state.opening)}" placeholder="Use recorded balance"></label>
    <p class="small muted">${account?.pence == null ? "No recorded balance for this account." : `Recorded balance ${money(account.pence)} · ${esc(account.src)}${account.date === evidence.today ? "" : " · update the starting balance if it has changed"}`}</p>`;
  $("planAccount").onchange = e => { state.account = e.target.value; state.opening = ""; redraw(); };
  $("planMonth").onchange = e => { if (e.currentTarget.checkValidity() && e.target.value) { state.month = e.target.value; redraw(); } };
  $("planOpening").onchange = e => { state.opening = e.target.value; redraw(); };
  const events = evidence.events.filter(event => event.account === state.account).map(event => ({
    ...event,date:state.moves[event.id] || event.date
  })).concat(state.extras.filter(event => event.account === state.account));
  const opening = plannerMoney(state.opening) ?? account?.pence ?? null;
  const forecast = projectMonth(opening,evidence.today,end,events);
  const outgoing = forecast.payments.filter(p => p.pence < 0);
  const gaps = outgoing.filter(p => p.shortfall > 0);
  const uncertain = evidence.omitted.filter(item => item.account === state.account);
  const headline = opening == null ? "A starting balance is needed" : gaps.length
    ? `${gaps.length} payment${gaps.length === 1 ? "" : "s"} may be short` :
      outgoing.length ? "The listed payments fit this scenario" : "No outgoings are scheduled for this period";
  result.dataset.summary = `${account?.name || "Account"} through ${state.month} · ${headline}${forecast.balance == null ? "" : " · closing " + money(forecast.balance)}`;
  result.innerHTML = `<div class="planner-result"><h3>${headline}</h3>
    ${gaps.length ? `<p>First gap ${shortDate(gaps[0].date)} · <b>${esc(gaps[0].label)}</b> · ${money(gaps[0].shortfall)} short.</p>` : ""}
    ${forecast.balance == null ? "" : `<p>Projected closing balance <b class="num">${money(forecast.balance)}</b>.</p><div id="cashflowChart"></div>`}
    <p class="small muted">Forecast from ${shortDate(evidence.today)} through ${shortDate(end)}. Same-day outgoings are tested before income. Unknown spending and unverified payment dates are outside the forecast.</p>
    ${uncertain.length ? `<details><summary>${uncertain.length} possible regular payments need a confirmed date or pattern</summary><ul>${uncertain.map(item => `<li>${esc(item.name)}</li>`).join("")}</ul></details>` : ""}</div>
    <h3>Change a payment date</h3>
    ${forecast.payments.length ? forecast.payments.map(event => `<div class="planner-event">
      <div><b>${esc(event.label)}</b><br><span class="muted">${esc(event.evidence)}</span></div>
      <div class="num ${event.shortfall > 0 ? "neg" : ""}">${signed(event.pence)}${event.shortfall > 0 ? `<br><span class="tiny">${money(event.shortfall)} short</span>` : ""}</div>
      ${event.id.startsWith("extra:") ? `<button class="chip" data-remove-plan="${esc(event.id)}">Remove</button>` :
        `<input type="date" data-move-plan="${esc(event.id)}" aria-label="Scenario date for ${esc(event.label)}" min="${evidence.today}" max="${evidence.end}" value="${event.date}">`}</div>`).join("") :
      '<p class="muted">There are no scheduled payments in view.</p>'}
    <form id="planExtra"><h3>Add a what-if payment</h3><label class="field">Name<input name="label" required maxlength="100"></label>
      <div class="planner-fields"><label class="field">Date<input name="date" type="date" required min="${evidence.today}" max="${end}" value="${evidence.today}"></label>
      <label class="field">Amount (£, negative for spending)<input name="pence" type="number" step="0.01" required></label></div>
      <button class="chip">Add to scenario</button></form>`;
  const chart = $("cashflowChart");
  if (chart && forecast.daily.length > 1) lineChart(chart, forecast.daily);
  result.querySelectorAll("[data-move-plan]").forEach(i => i.onchange = () => {
    if (i.value && i.checkValidity()) { state.moves[i.dataset.movePlan] = i.value; redraw(); }
  });
  result.querySelectorAll("[data-remove-plan]").forEach(button => button.onclick = () => {
    state.extras = state.extras.filter(e => e.id !== button.dataset.removePlan); redraw();
  });
  $("planExtra").onsubmit = e => {
    e.preventDefault();
    const data = new FormData(e.currentTarget);
    const pence = plannerMoney(data.get("pence"));
    if (pence === 0 || pence == null || state.account === "" || state.account == null) return;
    state.extras.push({id:"extra:" + Date.now(),account:state.account,date:data.get("date"),pence,
      label:data.get("label").trim(),evidence:"Scenario only"});
    redraw();
  };
}

function renderSubscriptionPlan(tools,result,evidence,state,redraw) {
  const items = evidence.items.filter(item => !["Ended","Dismiss"].includes(item.review.action))
    .sort((a,b) => b.yearly - a.yearly);
  const selected = items.filter(i => state.selected.includes(i.id));
  const verified = selected.filter(i => i.review.confirmed).reduce((sum,i) => sum+i.yearly,0);
  const provisional = selected.filter(i => !i.review.confirmed).reduce((sum,i) => sum+i.yearly,0);
  const max = items[0]?.yearly || 1;
  result.dataset.summary = `${selected.length} selected · ${money(verified)} confirmed yearly cost · ${money(provisional)} to verify`;
  tools.innerHTML = '<p class="small muted">Select payments to compare the cost of keeping them with a scenario where they end. The app does not cancel payments.</p>';
  result.innerHTML = `<div class="planner-result"><h3>${money(verified)} a year from confirmed payments selected</h3>
    <p>${money(Math.round(verified / 12))} a month equivalent · ${money(provisional)} a year from selected payments still to verify.</p>
    <p class="small muted">Before notice costs or replacement services. Use the monthly figure as a budget comparison.</p>
    ${evidence.sparePence != null ? `<p class="small muted">Debt budget’s recorded monthly spare amount: ${money(evidence.sparePence)}. With these hypothetical cuts: ${money(evidence.sparePence + Math.round(verified / 12))}.</p>` : ""}</div>
    ${items.map(i => `<label class="subscription-mark"><input type="checkbox" data-sub-item="${i.id}" ${state.selected.includes(i.id) ? "checked" : ""}>
      <span class="grow"><b>${esc(i.name)}</b><span class="sub-cost muted">${esc(accName(i.account) || "Unassigned account")} · ${i.review.confirmed ? "Confirmed" : "To verify"}</span>
      <span class="priority-bar" style="display:block" data-priority="${esc(i.review.priority || i.priority)}" aria-hidden="true"><span style="width:${100*i.yearly/max}%"></span></span></span>
      <span class="num">${money(i.yearly)}</span></label>`).join("") || '<p class="muted">Add or import a regular payment to start a comparison.</p>'}`;
  result.querySelectorAll("[data-sub-item]").forEach(input => input.onchange = () => {
    const id = input.dataset.subItem;
    state.selected = input.checked ? [...state.selected,id] : state.selected.filter(item => item !== id);
    redraw();
    [...result.querySelectorAll("[data-sub-item]")].find(i => i.dataset.subItem === id)?.focus();
  });
}

function renderHire(tools,result,ledger,state,redraw) {
  const H = hireSetup(), want = H.payee.toLowerCase();
  const tagged = want ? ledger.filter(row => row.pence > 0 && row.lane !== "transfer" && row.payee_raw.toLowerCase().includes(want)) : [];
  const fields = [
    ["hires","Hires per assessment period","1"],["rate","Price per hire (£)","0.01"],
    ["cost","Your cost per hire (£)","0.01"],["fee","Platform fee (%)","0.01"]
  ];
  tools.innerHTML = `<p class="small muted">${tagged.length ? tagged.length + " " + esc(H.platform) + " payouts in the available lane history. Payouts are after fees, so hire prices remain inputs." : "Enter hire volume and price for the scenario."}</p>
    <div class="planner-fields">${fields.map(([key,label,step]) => `<label class="field">${label}<input type="number" min="0" ${key === "fee" ? 'max="100"' : ""} step="${step}" data-hire="${key}" value="${esc(state[key])}"></label>`).join("")}</div>
    ${H.fee_note ? `<p class="small muted">${esc(H.fee_note)}${H.fee_link ? ` <a href="${esc(H.fee_link)}" target="_blank" rel="noopener noreferrer">Fee guide</a>` : ""}</p>` : ""}
    <label class="check-row"><input id="hireTaper" type="checkbox" ${state.taper ? "checked" : ""}> Model a simple Universal Credit taper</label>
    ${state.taper ? `<div class="planner-fields">
      <label class="field">Remaining work allowance (£)<input type="number" min="0" step="0.01" data-hire="allowance" value="${esc(state.allowance)}"></label>
      <label class="field">UC before this extra income (£)<input type="number" min="0" step="0.01" data-hire="award" value="${esc(state.award)}"></label></div>
      <p class="small muted">Assumes the hire margin is counted as earnings and the minimum income floor has no effect. Check the actual award and assessment period. <a href="https://www.gov.uk/guidance/universal-credit-and-earnings" target="_blank" rel="noopener noreferrer">DWP earnings rules</a></p>` : ""}`;
  const update = () => {
    const hires = Number(state.hires), rate = plannerMoney(state.rate), unitCost = plannerMoney(state.cost);
    const fee = Number(state.fee), allowance = plannerMoney(state.allowance), award = plannerMoney(state.award);
    const badHires = state.hires === "" || state.hires == null || Number.isInteger(hires) === false || hires < 0;
    if (badHires || rate == null || rate < 0 || unitCost == null ||
        unitCost < 0 || state.fee === "" || fee < 0 || fee > 100) {
      result.dataset.summary = ""; result.innerHTML = '<p class="muted">Enter valid hire, price, cost and fee figures.</p>'; return;
    }
    const gross = hires * rate, platform = Math.round(gross * fee / 100), costs = hires * unitCost, margin = gross-platform-costs;
    const hasUc = typeof allowance === "number" && allowance >= 0 && typeof award === "number" && award >= 0;
    const taper = state.taper && hasUc
      ? Math.min(award,Math.round(Math.max(0,margin-allowance) * .55)) : null;
    const retained = margin - (taper ?? 0);
    result.dataset.summary = state.taper && taper == null ? "" : `${hires} hires · ${money(retained)} ${taper == null ? "margin before tax and UC" : "after modelled UC change, before tax"}`;
    const rows = [["Gross hire fees",gross],["Platform fees",platform],["Hire costs",costs],...(taper == null ? [] : [["Modelled UC reduction",taper]]),["Remaining before tax",retained]];
    const scale = Math.max(1,...rows.map(([,value]) => Math.abs(value)));
    result.innerHTML = `<div class="planner-result"><h3>${money(retained)} ${taper == null ? "before tax and UC" : "after modelled UC change, before tax"}</h3>
      ${state.taper && taper == null ? '<p class="muted">Enter both UC figures to see the taper scenario.</p>' : ""}
      <div class="priority-bars">${rows.map(([label,value]) => `<div><div class="row"><span class="grow">${label}</span><b class="num">${money(value)}</b></div>
      <div class="priority-bar" aria-hidden="true"><span style="width:${100*Math.abs(value)/scale}%"></span></div></div>`).join("")}</div></div>`;
  };
  tools.querySelectorAll("[data-hire]").forEach(input => input.oninput = () => { state[input.dataset.hire] = input.value; update(); });
  $("hireTaper").onchange = e => { state.taper = e.target.checked; redraw(); };
  update();
}
