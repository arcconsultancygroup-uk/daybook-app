/* Month navigation is independent of the Charts period selector. */
let calendarMonth = "";
let calendarDay = "";
const calendarKinds = {spent:"Recorded spend", forecast:"Predicted spend", income:"Money in"};
const calendarKey = (kind, label) => `<span class="chart-key"><i class="mark-${kind}" aria-hidden="true"></i>${esc(label)}</span>`;

function chartGuide(explanation, keys = "") {
  return `<div class="chart-readout">${keys ? `<div class="chart-keys">${keys}</div>` : ""}
    <details class="chart-guide"><summary title="${esc(explanation)}"><span aria-hidden="true">i</span> Chart info</summary><p>${esc(explanation)}</p></details></div>`;
}

function monthLabel(key) {
  return new Date(key + "-01T12:00:00").toLocaleDateString("en-GB", {month:"long", year:"numeric"});
}

function adjacentMonth(key, change) {
  const [year, month] = key.split("-").map(Number);
  const d = new Date(year, month - 1 + change, 1, 12);
  return d.getFullYear() + "-" + String(d.getMonth()+1).padStart(2, "0");
}

async function renderSpendingCalendar(el, request) {
  const q = new URLSearchParams({month:calendarMonth, account:AF.account});
  el.innerHTML = analysisTabs() + '<p class="small muted" role="status">Reading calendar…</p>';
  try {
    const data = await api("/api/analysis/calendar?" + q);
    if (el.dataset.request !== request) return;
    calendarMonth = data.month;
    const days = new Map();
    const totals = {spent:0, forecast:0, income:0};
    for (const record of data.records) {
      if (!days.has(record.day)) days.set(record.day, []);
      days.get(record.day).push(record);
      totals[record.kind] += record.amount;
    }
    const dateFor = n => data.month + "-" + String(n).padStart(2, "0");
    if (!calendarDay.startsWith(data.month)) {
      calendarDay = data.today.startsWith(data.month) ? data.today : [...days.keys()].sort()[0] || dateFor(1);
    }
    const amountsFor = rows => rows.reduce((acc, row) => { acc[row.kind] += row.amount; return acc; }, {spent:0, forecast:0, income:0});
    const maxSpend = Math.max(1, ...[...days.values()].map(rows => amountsFor(rows).spent));
    const dayName = day => new Date(day + "T12:00:00").toLocaleDateString("en-GB", {weekday:"long", day:"numeric", month:"long"});
    const forecastInRange = data.month >= data.today.slice(0,7) && data.month <= data.forecast_end.slice(0,7);
    const key = calendarKey("forecast", "Predicted spend") + calendarKey("income", "Money in");
    const scale = `<div class="calendar-scale" aria-label="Recorded spending scale">
      <span>Lower spend</span><span class="calendar-swatches" aria-hidden="true">${[1,2,3,4,5].map(level =>
        `<i data-heat="${level}"></i>`).join("")}</span><span>Higher spend</span>
    </div>`;
    const marks = Array.from({length:data.days}, (_,index) => {
      const n = index + 1, day = dateFor(n);
      const amounts = amountsFor(days.get(day) || []);
      const active = Object.keys(calendarKinds).filter(k => amounts[k] > 0);
      const description = active.map(k => calendarKinds[k] + " " + money(amounts[k])).join(", ") || "No entries";
      const level = amounts.spent ? Math.ceil(amounts.spent / maxSpend * 5) : 0;
      return `<button class="month-day" type="button" data-day="${day}" data-heat="${level}" aria-pressed="${calendarDay === day}"
        aria-label="${esc(dayName(day) + ", " + description)}" title="${esc(description)}" ${data.today === day ? 'aria-current="date"' : ""}>
        <span>${n}</span><span class="day-marks" aria-hidden="true">${active.filter(k => k !== "spent")
          .map(k => `<i class="mark-${k}"></i>`).join("")}</span></button>`;
    }).join("");
    const sorted = data.records.slice().sort((a,b) => a.day.localeCompare(b.day));
    el.innerHTML = analysisTabs() + `<section class="card month-card" aria-label="Spending calendar">
      <div class="month-heading"><h2>Spending calendar</h2><label class="field">Account<select id="monthAccount"><option value="">All accounts</option>
        ${ST.accounts.map(a => `<option value="${esc(a.id)}" ${a.id === AF.account ? "selected" : ""}>${esc(a.name)}</option>`).join("")}</select></label></div>
      <div class="month-nav"><button class="chip" data-shift="-1" aria-label="Previous month">‹</button><h3 aria-live="polite">${monthLabel(data.month)}</h3>
        <button class="chip" data-shift="1" aria-label="Next month">›</button></div>
      <div class="month-totals">${["spent","forecast"].map(k => `<div class="month-total ${k}">${calendarKey(k,calendarKinds[k])}<strong>${k === "forecast" && forecastInRange === false ? "Outside forecast" : money(totals[k])}</strong></div>`).join("")}</div>
      ${scale}
      <div class="month-grid" role="group" aria-label="${monthLabel(data.month)}">${["Mon","Tue","Wed","Thu","Fri","Sat","Sun"].map(label => `<span class="weekday">${label}</span>`).join("")}
        ${'<span aria-hidden="true"></span>'.repeat(data.offset)}${marks}</div>
      ${chartGuide("Select a day to inspect its entries. Cool stone shows lower recorded spending, gold shows the middle of the scale and warm clay shows higher recorded spending. Green dots mark money in. The scale is relative to the highest recorded day for the selected month and account. Dashed blue bars show scheduled or confirmed expected payments. The forecast runs from " + shortDate(data.today) + " to " + shortDate(data.forecast_end) + ". Empty days have no entries in the available records.", key)}
      <section id="calendarDayDetails" class="calendar-details" aria-live="polite"></section>
      ${sorted.length ? tableOf(["Date", "Entry", "Type", "Amount"], sorted.map(r => [shortDate(r.day),esc(r.name),calendarKinds[r.kind],money(r.amount)])) : ""}
    </section>`;
    const inspect = day => {
      calendarDay = day;
      const entries = days.get(day) || [];
      el.querySelectorAll(".month-day").forEach(b => b.setAttribute("aria-pressed", b.dataset.day === day));
      const amounts = amountsFor(entries);
      const summary = Object.keys(calendarKinds).filter(k => amounts[k] > 0)
        .map(k => `<span class="day-total day-total-${k}">${calendarKey(k,calendarKinds[k])}<b>${money(amounts[k])}</b></span>`).join("");
      $("calendarDayDetails").innerHTML = `<div class="day-heading"><h3>${esc(dayName(day))}</h3>
        ${summary ? `<div class="day-totals">${summary}</div>` : ""}</div>` + (entries.length ? entries.map(r =>
        `<div class="calendar-entry"><span class="chart-key"><i class="mark-${r.kind}" aria-hidden="true"></i><b>${esc(r.name)}</b></span>
          <b class="num">${money(r.amount)}</b><small>${calendarKinds[r.kind]} · ${esc(accName(r.account) || "Account unspecified")} · ${esc(r.source)}${r.status ? " · " + esc(r.status) : ""}</small></div>`).join("")
        : '<p class="small muted">No recorded payments or dated predictions for this day.</p>');
    };
    el.querySelectorAll(".month-day").forEach(b => b.onclick = () => { inspect(b.dataset.day); $("calendarDayDetails").scrollIntoView({block:"nearest"}); });
    el.querySelectorAll("[data-shift]").forEach(b => b.onclick = () => {
      calendarMonth = adjacentMonth(data.month, Number(b.dataset.shift));
      renderAnalysis();
    });
    $("monthAccount").onchange = e => { AF.account = e.target.value; renderAnalysis(); };
    inspect(calendarDay);
  } catch (error) {
    if (el.dataset.request === request) el.innerHTML = analysisTabs() + `<p class="card" role="status">${esc(error.message)}</p>`;
  }
}
