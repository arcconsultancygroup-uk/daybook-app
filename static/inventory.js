"use strict";

let inventoryFilter = "all";
let inventoryGroup = "owner";
let inventorySearch = "";
let inventorySelection = null;

const inventoryFilters = [
  ["all", "All items", () => true],
  ["out", "Out on loan or hire", item => Boolean(item.active)],
  ["due", "Due today or overdue", item => item.due],
  ["repair", "Awaiting repair", item => item.status === "Awaiting repair"],
  ["unvalued", "No value recorded", item => item.recorded_pence == null],
  ["evidence", "Value needs evidence", item => item.recorded_pence != null && item.evidenced_pence == null],
  ["stale", "Valuation over six months old", item => item.stale],
  ["unknown", "Location or status unknown", item => item.location === null || item.location === "" || item.status === "Status unknown"]
];

function openInventory(filter = "all", selection = null) {
  inventorySelection = selection;
  inventoryFilter = filter;
  inventorySearch = "";
  MAPMODE = "inventory";
  store.set("mp-map", MAPMODE);
  go("ventures");
}

function inventoryFacts(items) {
  return items.reduce((sum, item) => sum + (item.evidenced_pence ?? 0), 0);
}

function inventoryGroups(items, key, name) {
  const groups = new Map();
  for (const item of items) {
    const id = item[key] || "";
    if (groups.has(id) === false) groups.set(id, {id, name: name(item), rows: []});
    groups.get(id).rows.push(item);
  }
  return [...groups.values()].sort((a, b) => a.name.localeCompare(b.name));
}

const inventoryOwner = item => item.owner === "you" ? "You" : item.owner_name || "Owner unknown";
const inventoryUser = item => item.user_name || "No venture assigned";

async function renderInventory(box) {
  box.innerHTML = '<section class="card" role="status">Reading inventory…</section>';
  try {
    const data = await api("/api/inventory");
    if (box.isConnected === false) return;
    const refresh = () => renderInventory(box);
    const activeFilter = inventoryFilters.find(([key]) => key === inventoryFilter) || inventoryFilters[0];
    const filtered = data.items.filter(activeFilter[2]).filter(item =>
      inventorySelection == null || (item[inventorySelection.key] || "") === inventorySelection.id).filter(item =>
      [item.name, inventoryOwner(item), inventoryUser(item), item.location, item.active?.holder]
        .some(value => String(value || "").toLowerCase().includes(inventorySearch.toLowerCase())));
    const groups = inventoryGroup === "owner" ? inventoryGroups(filtered, "owner", inventoryOwner) :
      inventoryGroups(filtered, "used_by", inventoryUser);
    const itemButton = item => `<button class="inventory-item" data-inventory-item="${item.id}">
      <span><strong>${esc(item.name)}${item.quantity > 1 ? " × " + item.quantity : ""}</strong>
        <small>${esc(item.active ? "With " + item.active.holder : item.location || "Location unknown")}</small></span>
      <span><span class="inventory-state ${item.due || item.status === "Awaiting repair" ? "attention" : ""}">${esc(item.status)}</span>
        <small>${item.recorded_pence == null ? "Value unknown" : money(item.recorded_pence)}</small></span></button>`;
    box.innerHTML = `<section class="card inventory-register"><div class="row"><h2 class="grow">Inventory register</h2>
      <button class="chip" id="inventoryAdd">Add item</button></div>
      <form id="inventorySearch" class="inventory-search">
        <label class="field">Find an item<input name="query" value="${esc(inventorySearch)}" placeholder="Name, owner, venture or location"></label>
        <button class="chip">Search</button></form>
      <div class="inventory-filters">
        <label class="field">Show<select id="inventoryFilter">${inventoryFilters.map(([key,label]) =>
          `<option value="${key}" ${inventoryFilter === key ? "selected" : ""}>${label}</option>`).join("")}</select></label>
        <label class="field">Group by<select id="inventoryGroup"><option value="owner" ${inventoryGroup === "owner" ? "selected" : ""}>Owner</option>
          <option value="user" ${inventoryGroup === "user" ? "selected" : ""}>Venture</option></select></label>
      </div>
      ${inventorySelection ? `<button class="chip" id="inventorySelection">Clear ${esc(inventorySelection.label)} filter</button>` : ""}
      <p class="small muted">${filtered.length} ${filtered.length === 1 ? "record" : "records"}</p>
      ${groups.map(group => `<details class="inventory-group" open><summary>${esc(group.name)} <small>${group.rows.length}</small></summary>
        ${group.rows.map(itemButton).join("")}</details>`).join("") ||
        `<p class="small muted">${data.items.length ? "No items match these filters." : "Add a physical asset to start your inventory."}</p>`}</section>
      <section class="card"><div class="row"><h2 class="grow">Kit bundles</h2><button class="chip" id="inventoryAddBundle" ${data.items.length ? "" : "disabled"}>Add bundle</button></div>
        ${data.bundles.map(bundle => `<details class="inventory-group"><summary>${esc(bundle.name)} <small>${bundle.items.length}</small></summary>
          ${bundle.items.map(id => itemButton(data.items.find(item => item.id === id))).join("")}
          <button class="chip" data-inventory-bundle="${bundle.id}">Edit bundle</button></details>`).join("") ||
          '<p class="small muted">Group existing items into kits you use together.</p>'}</section>`;
    $("inventoryAdd").onclick = () => openAsset({onSaved:refresh}).catch(e => toast(e.message));
    $("inventoryAddBundle").onclick = () => editInventoryBundle(data, {}, refresh);
    $("inventorySearch").onsubmit = e => {
      e.preventDefault(); inventorySearch = new FormData(e.currentTarget).get("query").trim(); refresh();
    };
    $("inventoryFilter").onchange = e => { inventoryFilter = e.target.value; refresh(); };
    if ($("inventorySelection")) $("inventorySelection").onclick = () => { inventorySelection = null; refresh(); };
    $("inventoryGroup").onchange = e => { inventoryGroup = e.target.value; refresh(); };
    box.querySelectorAll("[data-inventory-item]").forEach(button => button.onclick = () =>
      openInventoryItem(data, data.items.find(item => item.id === Number(button.dataset.inventoryItem)), refresh));
    box.querySelectorAll("[data-inventory-bundle]").forEach(button => button.onclick = () =>
      editInventoryBundle(data, data.bundles.find(bundle => bundle.id === Number(button.dataset.inventoryBundle)), refresh));
  } catch (e) {
    if (box.isConnected) box.innerHTML = `<p class="card" role="status">${esc(e.message)}</p>`;
  }
}

function inventoryForm(id, endpoint, obtain, refresh) {
  $(id).onsubmit = async event => {
    event.preventDefault();
    const form = event.currentTarget, button = form.querySelector('button[type="submit"]');
    button.disabled = true;
    try {
      await api(endpoint, obtain(new FormData(form)));
      closeSheet();
      await refresh();
    } catch (e) {
      form.querySelector('[role="status"]').textContent = e.message;
      button.disabled = false;
    }
  };
}

function openInventoryItem(data, item, refresh) {
  const a = item.active;
  sheet(`<h2>${esc(item.name)}</h2>
    <dl class="inventory-metadata"><dt>Owner</dt><dd>${esc(inventoryOwner(item))}</dd><dt>Used by</dt><dd>${esc(inventoryUser(item))}</dd>
      <dt>Status</dt><dd>${esc(item.status)}</dd><dt>Storage location</dt><dd>${esc(item.location || "Unknown")}</dd>
      <dt>Condition</dt><dd>${esc(item.condition || "Unknown")}</dd>
      <dt>Recorded value</dt><dd>${item.recorded_pence == null ? "Unknown" : money(item.recorded_pence)}</dd>
      ${item.paid_pence == null ? "" : `<dt>Price paid</dt><dd>${money(item.paid_pence)}${item.paid_on ? " · " + item.paid_on : ""}</dd>`}
      ${item.valued_on ? `<dt>Valued on</dt><dd>${esc(item.valued_on)}</dd>` : ""}
      ${item.evidence ? `<dt>Valuation evidence</dt><dd>${esc(item.evidence)}</dd>` : ""}</dl>
    ${a ? `<p class="small"><b>With ${esc(a.holder)}</b> since ${esc(a.out_on)}${a.due_on ? " · Due " + esc(a.due_on) : ""}</p>` : ""}
    <div class="inventory-actions">
      <button class="btn ghost" id="inventoryEditAsset">Edit asset</button>
      <button class="btn ghost" id="inventoryDetails">Edit location and condition</button>
      ${a ? '<button class="btn good" id="inventoryReturn">Record return</button>' :
        '<button class="btn good" id="inventoryLend">Record loan or hire</button>'}
    </div>
    <h3>Loan and hire history</h3>
    ${item.history.length ? `<ul class="inventory-history">${item.history.map(record =>
      `<li><strong>${esc(record.kind)} · ${esc(record.holder)}</strong>
        <small>Out ${esc(record.out_on)}${record.due_on ? " · Due " + esc(record.due_on) : ""}
        ${record.returned_on ? " · Returned " + esc(record.returned_on) : ""}</small>
        ${record.returned_condition ? `<small>Returned condition · ${esc(record.returned_condition)}</small>` : ""}
        ${record.returned_location ? `<small>Returned to ${esc(record.returned_location)}</small>` : ""}</li>`).join("")}</ul>` :
      '<p class="small muted">No loans or hires recorded.</p>'}`);
  $("inventoryEditAsset").onclick = () => openAsset({id:item.id,onSaved:refresh}).catch(e => toast(e.message));
  $("inventoryDetails").onclick = () => editInventoryItem(data,item,"details",refresh);
  if (a) $("inventoryReturn").onclick = () => editInventoryItem(data,item,"return",refresh);
  else $("inventoryLend").onclick = () => editInventoryItem(data,item,"lend",refresh);
}

function editInventoryItem(data, item, action, refresh) {
  const labels = {details:"Location and condition", lend:"Record loan or hire", return:"Record return"};
  const options = (values, selected, placeholder) => (placeholder ? `<option value="">${placeholder}</option>` : "") +
    values.map(value => `<option ${value === selected ? "selected" : ""}>${esc(value)}</option>`).join("");
  sheet(`<h2>${labels[action]}</h2><p class="small muted">${esc(item.name)}
    ${item.quantity > 1 ? " · Applies to all " + item.quantity + " units on this record." : ""}</p>
    <form id="inventoryItemForm">
      ${action === "lend" ? `<label class="field">Arrangement<select name="kind"><option>Loan</option><option>Hire</option></select></label>
        <label class="field">Who has it<input name="holder" required maxlength="120"></label>
        <label class="field">Due back<input type="date" name="due_on" min="${data.today}"></label>` :
        `<label class="field">Location<input name="location" maxlength="160" value="${esc(item.location || "")}"></label>
        <label class="field">Condition<select name="condition">${options(data.conditions,item.condition,"Unknown")}</select></label>
        <label class="field">Availability<select name="availability">${options(data.availability,item.availability,action === "return" ? "" : "Unknown")}</select></label>`}
      <button class="btn good" type="submit">Save ${action === "return" ? "return" : action === "lend" ? "checkout" : "details"}</button>
      <p class="small" role="status"></p></form>`);
  inventoryForm("inventoryItemForm", "/api/inventory", form => ({id:item.id,action,...Object.fromEntries(form)}),refresh);
}

function editInventoryBundle(data,bundle,refresh) {
  sheet(`<h2>${bundle.id ? "Edit bundle" : "Add kit bundle"}</h2>
    <form id="inventoryBundleForm">
      <label class="field">Bundle name<input name="name" maxlength="80" required value="${esc(bundle.name || "")}"></label>
      <fieldset class="inventory-members"><legend>Items in this bundle</legend>
        ${data.items.map(item => `<label class="move"><input type="checkbox" name="item" value="${item.id}"
          ${bundle.items?.includes(item.id) ? "checked" : ""}><span>${esc(item.name)}</span></label>`).join("")}</fieldset>
      <button class="btn good" type="submit">Save bundle</button><p class="small" role="status"></p></form>`);
  inventoryForm("inventoryBundleForm", "/api/inventory/bundle", form =>
    ({id:bundle.id,name:form.get("name"),items:form.getAll("item").map(Number)}),refresh);
}

async function renderInventoryAnalysis(el, request) {
  el.innerHTML = analysisTabs() + '<section class="card" role="status">Reading inventory…</section>';
  try {
    const {items} = await api("/api/inventory");
    if (el.dataset.request !== request) return;
    const byOwner = inventoryGroups(items,"owner",inventoryOwner);
    const byKind = inventoryGroups(items,"kind",item => item.kind);
    const table = (key, label, groups) => `<details class="table"><summary>Value by ${label.toLowerCase()}</summary>
      <table><thead><tr><th scope="col">${label}</th><th scope="col">Records</th><th scope="col">Evidenced value</th></tr></thead>
        <tbody>${groups.map(group => `<tr><td><button class="chip" data-inventory-key="${key}" data-inventory-selection="${esc(group.id)}">${esc(group.name)}</button></td>
          <td class="num">${group.rows.length}</td><td class="num">${group.rows.some(item => item.evidenced_pence != null) ? money(inventoryFacts(group.rows)) : "—"}</td></tr>`).join("")}</tbody></table></details>`;
    const total = items.some(item => item.evidenced_pence != null) ? money(inventoryFacts(items)) : "—";
    el.innerHTML = analysisTabs() + `<section class="card inventory-summary"><h2>Inventory summary</h2>
      <p class="lede">Evidenced resale value uses dated sold listings and recorded quantities. Each asset contributes once.</p>
      <div class="inventory-value"><span>Evidenced resale value</span><strong>${total}</strong></div>
      <div class="inventory-summary-grid">${inventoryFilters.map(([key,label,filter]) =>
        `<button class="inventory-metric" data-inventory-filter="${key}"><strong>${items.filter(filter).length}</strong><span>${label}</span></button>`).join("")}</div>
      ${items.length ? table("owner","Owner",byOwner) + table("kind","Category",byKind) : '<p class="small muted">Add an item in Map to start tracking inventory.</p>'}
      </section>`;
    el.querySelectorAll("[data-inventory-key]").forEach(button => button.onclick = () =>
      openInventory("all",{key:button.dataset.inventoryKey,id:button.dataset.inventorySelection,label:button.textContent}));
    el.querySelectorAll("[data-inventory-filter]").forEach(button => button.onclick = () => openInventory(button.dataset.inventoryFilter));
  } catch (e) {
    if (el.dataset.request === request) el.innerHTML = analysisTabs() + `<p class="card" role="status">${esc(e.message)}</p>`;
  }
}
