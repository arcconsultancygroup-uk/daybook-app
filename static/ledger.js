"use strict";

let reviewView = "transactions";
let reviewRequest = 0;
let ledgerAccount = "", ledgerMonth = "";

function reviewNavigation() {
  return `<div class="seg" style="grid-template-columns:1fr 1fr">
    <button type="button" data-review-view="transactions" aria-pressed="${reviewView === "transactions"}">Transactions</button>
    <button type="button" data-review-view="ledger" aria-pressed="${reviewView === "ledger"}">Ledgers</button>
  </div>`;
}

function bindReviewNavigation(el) {
  el.querySelectorAll("[data-review-view]").forEach(button => button.onclick = () => {
    reviewView = button.dataset.reviewView;
    renderReview();
  });
}

function openLedgers() {
  reviewView = "ledger";
  go("review");
}

function shiftLedgerMonth(month, offset) {
  const [year, number] = month.split("-").map(Number);
  return new Date(Date.UTC(year, number - 1 + offset, 1)).toISOString().slice(0, 7);
}

async function renderLedger(el, request) {
  const accounts = ST.accounts;
  if (accounts.some(a => a.id === ledgerAccount) === false) {
    ledgerAccount = accounts.find(a => a.id === F.account)?.id || accounts[0]?.id || "";
  }
  const picker = `<label class="field">Account<select id="ledgerAccount">${accounts.map(a =>
    `<option value="${esc(a.id)}" ${ledgerAccount === a.id ? "selected" : ""}>${esc(a.name)}</option>`).join("")}</select></label>`;
  el.innerHTML = reviewNavigation() + (ledgerAccount ? `<section class="card">${picker}<p role="status" class="small">Reading ledger…</p></section>` :
    '<p class="card">Add a financial account to open a ledger.</p>');
  bindReviewNavigation(el);
  if (ledgerAccount === "") return;
  $("ledgerAccount").onchange = changeLedgerAccount;
  try {
    const ledger = await api("/api/ledger?" + new URLSearchParams({account: ledgerAccount, month: ledgerMonth}));
    if (request !== reviewRequest || (VIEW === "review") === false) return;
    ledgerMonth = ledger.month;
    const title = new Date(ledgerMonth + "-01T12:00:00").toLocaleDateString("en-GB", {month:"long",year:"numeric"});
    el.innerHTML = reviewNavigation() + `<section class="card ledger-card">
      ${picker}
      <div class="ledger-month"><button class="chip" id="ledgerPrevious" aria-label="Previous month">←</button>
        <h2>${esc(title)}</h2><button class="chip" id="ledgerNext" aria-label="Next month">→</button></div>
      ${ledger.rows.length ? `<div class="row ledger-totals"><span>In <b>${money(ledger.credits)}</b></span><span>Out <b>${money(ledger.debits)}</b></span></div>
        <p class="small muted">Statement lines for this account, including transfers. Open a line to inspect its source and review status.</p>` : '<p class="small muted">No statement lines for this month.</p>'}
      ${ledger.rows.map(t => `<details class="ledger-entry"><summary><span><b>${esc(t.payee_clean || "Statement entry")}</b><small>${shortDate(t.date)}</small></span>
        <span class="num ${t.pence > 0 ? "in" : ""}">${signed(t.pence)}</span></summary>
        <dl><dt>Source</dt><dd>${esc(t.filename || t.source || "Imported ledger")}</dd>
        <dt>Review status</dt><dd>${esc(t.status)}</dd><dt>Category</dt><dd>${esc(t.category || "Unclassified")}</dd>
        ${t.balance_pence == null ? "" : `<dt>Statement balance</dt><dd>${money(t.balance_pence)}</dd>`}
        ${t.note ? `<dt>Note</dt><dd>${esc(t.note)}</dd>` : ""}</dl></details>`).join("")}
    </section>`;
    bindReviewNavigation(el);
    $("ledgerAccount").onchange = changeLedgerAccount;
    $("ledgerPrevious").onclick = () => { ledgerMonth = shiftLedgerMonth(ledger.month, -1); renderReview(); };
    $("ledgerNext").onclick = () => { ledgerMonth = shiftLedgerMonth(ledger.month, 1); renderReview(); };
  } catch (error) {
    if (request === reviewRequest) el.querySelector("[role=status]").textContent = error.message;
  }
}

function changeLedgerAccount(event) {
  ledgerAccount = event.currentTarget.value;
  ledgerMonth = "";
  renderReview();
}

function renderAsk(el) {
  if ($("askForm")) return;
  const scopes = [["personal","Personal"], ...ST.ventures.filter(v => v.id !== "you").map(v => ["venture:" + v.id, v.name]),
    ...ST.accounts.map(a => ["account:" + a.id, a.name]), ["all","All accounts"]];
  el.innerHTML = `<section class="card ask-card">
    <p class="lede">Ask about spending, receipts or trends in your imported ledger. Your Mac runs the model locally.</p>
    <form id="askForm">
      <div class="ask-filters">
        <label class="field">Scope<select name="scope">${scopes.map(([id,name]) => `<option value="${esc(id)}">${esc(name)}</option>`).join("")}</select></label>
        <label class="field">Period<select name="period"><option value="month">Latest imported month</option><option value="30">Latest 30 recorded days</option><option value="all">All imported dates</option></select></label>
      </div>
      <label class="field">Question<textarea name="question" rows="3" maxlength="1200" required placeholder="Which spending categories were largest?"></textarea></label>
      <button class="btn good">Ask Daybook</button>
    </form>
    <p id="askStatus" class="small muted" role="status"></p>
    <div id="askAnswer" hidden></div>
  </section>`;
  $("askForm").onsubmit = async event => {
    event.preventDefault();
    const form = event.currentTarget, button = form.querySelector("button");
    const out = $("askAnswer"), status = $("askStatus");
    button.disabled = true;
    out.hidden = true;
    status.textContent = "Reading the ledger summary and asking the local model…";
    try {
      const reply = await api("/api/ask", Object.fromEntries(new FormData(form)));
      const e = reply.evidence;
      status.textContent = reply.model ? "Local model · " + reply.model : "";
      out.innerHTML = `<h2>Answer</h2><p class="ask-answer">${esc(reply.answer)}</p>
        <details><summary>Ledger evidence</summary><p class="small">${e.start ? e.start + " to " + e.end : "No imported dates"} · ${e.transaction_count} lines · ${e.provisional_count} provisional</p>
        ${tableOf(["Measure","Amount"], [["Money in",money(Math.round(e.money_in * 100))],["Money out",money(Math.round(e.money_out * 100))],["Net",money(Math.round(e.net * 100))]])}
        ${Object.keys(e.largest_spending_categories).length ? tableOf(["Spending category","Amount"], Object.entries(e.largest_spending_categories).map(([name,value]) => [esc(name),money(Math.round(value * 100))])) : ""}</details>`;
      out.hidden = false;
    } catch (error) {
      status.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  };
}
