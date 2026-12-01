"use strict";
const profileViews = {today:"Today", review:"Review", ventures:"Map", debts:"Debts", analysis:"Analysis", plan:"Plan", ask:"Ask DayBook", ledger:"Ledgers"};

function activeAccount(account) {
  return (PROFILE.archived_accounts || []).includes(account.id) === false;
}

function drawProfileBadge() {
  const badge = $("profileBadge");
  badge.textContent = (PROFILE.owner_name || "Profile").trim().slice(0,1).toUpperCase();
  if (PROFILE.photo) {
    const img = document.createElement("img"); img.alt = ""; img.src = PROFILE.photo; badge.replaceChildren(img);
  }
  badge.onclick = () => openProfile().catch(e => toast(e.message));
}

async function profilePhoto(file) {
  if (file.size > 12000000) throw Error("Choose a photo smaller than 12 MB.");
  const image = await createImageBitmap(file);
  const canvas = document.createElement("canvas"); canvas.width = canvas.height = 192;
  const side = Math.min(image.width, image.height);
  canvas.getContext("2d").drawImage(image, (image.width-side)/2, (image.height-side)/2, side, side, 0, 0, 192, 192);
  image.close();
  return canvas.toDataURL("image/jpeg", 0.8);
}

async function openProfile(active = "") {
  const d = await api("/api/directory");
  const persist = async body => {
    await api("/api/directory", body); PROFILE = {}; await refresh(); await openProfile(active);
  };
  const groups = [["account","Financial accounts",d.accounts],["card","Payment cards",d.cards],["shortcut","Feature shortcuts",d.shortcuts]];
  const group = ([kind,title,items]) => `<details class="profile-details" ${active === kind ? "open" : ""}><summary><span>${title}</span><span class="profile-count">${items.filter(i => !i.archived).length}</span></summary>
    <div class="profile-list profile-detail-body">${items.map(i => `<div class="profile-record"><button class="chip" data-edit="${kind}" data-id="${esc(i.id)}">${esc(i.name)}${i.archived ? " · Archived" : ""}</button>
      ${kind === "shortcut" ? `<button class="chip" data-open="${esc(i.view)}">Open ${esc(profileViews[i.view])}</button>` : ""}
      ${kind === "card" ? `<small>${esc(d.accounts.find(a => a.id === i.account)?.name || "")}</small>` : ""}</div>`).join("")}
      <button class="btn ghost" data-edit="${kind}">Add ${kind === "shortcut" ? "feature shortcut" : kind}</button></div></details>`;
  sheet(`<div class="profile-identity">
    <span class="profile-avatar" aria-hidden="true">${d.photo ? `<img alt="" src="${esc(d.photo)}">` : esc(initials(d.name || "DayBook"))}</span>
    <div><h2>${esc(d.name || "Profile")}</h2><p class="muted small">Private DayBook</p></div></div>
    <div class="profile-list">
      <details class="profile-details" ${active === "profile" ? "open" : ""}><summary>Profile details</summary>
        <div class="profile-list profile-detail-body">
          <form id="profileName"><label class="field">Display name<input required maxlength="80" name="name" value="${esc(d.name)}"></label><button class="chip">Save name</button></form>
          <label class="field">Profile photo<input type="file" accept="image/*" id="profilePhoto"></label>
          ${d.photo ? '<button id="profileClear" class="chip">Remove photo</button>' : ""}
        </div></details>
      ${groups.map(group).join("")}
      <div class="profile-footer"><a class="btn ghost" href="/security">Sign-in settings</a><button class="btn" id="profileLogout">Log out</button></div>
    </div>`);
  const run = action => action.catch(e => toast(e.message));
  $("profileName").onsubmit = e => {e.preventDefault(); active = "profile"; run(persist({kind:"name",name:e.target.elements.name.value}));};
  $("profilePhoto").onchange = e => {const file=e.target.files[0]; if (file) { active = "profile"; run(profilePhoto(file).then(value => persist({kind:"photo",value}))); }};
  if ($("profileClear")) $("profileClear").onclick = () => { active = "profile"; run(persist({kind:"photo",value:""})); };
  $("profileLogout").onclick = () => run(api("/api/auth/logout",{}).then(() => location.replace("/")));
  $("sheetBody").querySelectorAll("[data-open]").forEach(b => b.onclick = () => {
    closeSheet();
    if (b.dataset.open === "ledger") openLedgers();
    else if (b.dataset.open === "ask") openPlan("ask");
    else if (b.dataset.open === "plan") openPlan();
    else go(b.dataset.open);
  });
  $("sheetBody").querySelectorAll("[data-edit]").forEach(b => b.onclick = () => {
    const kind=b.dataset.edit;
    active=kind;
    const item=groups.find(g => g[0] === kind)[2].find(i => i.id === b.dataset.id) || {};
    const opts=(arr,selected) => arr.map(([id,name]) => `<option value="${esc(id)}" ${id === selected ? "selected" : ""}>${esc(name)}</option>`).join("");
    let fields="";
    if (kind === "account") fields=`<label class="field">Provider<input name="provider" maxlength="80" value="${esc(item.provider || "")}"></label>
      <label class="field">Venture or personal owner<select name="venture" ${item.id ? "disabled" : ""}>${opts(ST.ventures.map(v => [v.id,v.name]),item.venture)}</select></label>`;
    if (kind === "card") fields=`<label class="field">Linked account<select required name="account">${opts(d.accounts.filter(a => !a.archived || a.id === item.account).map(a => [a.id,a.name]),item.account)}</select></label>
      <p class="small muted">Use a card nickname. Keep card numbers and security codes private.</p>`;
    if (kind === "shortcut") fields=`<label class="field">Feature<select name="view">${opts(Object.entries(profileViews),item.view)}</select></label>`;
    sheet(`<h2>${item.id ? "Edit" : "Add"} ${kind === "shortcut" ? "feature shortcut" : kind}</h2><form id="profileEditor" class="profile-list">
      <label class="field">Name<input required maxlength="80" name="name" value="${esc(item.name || "")}"></label>${fields}<button class="btn good">Save</button></form>
      ${item.id ? `<button class="chip" id="profileRemove">${kind === "shortcut" ? "Remove shortcut" : item.archived ? "Restore" : "Archive"}${kind === "shortcut" ? "" : " " + kind}</button>` : ""}
      <button class="chip" id="profileBack">Back to profile</button>`);
    $("profileBack").onclick = () => run(openProfile(kind));
    $("profileEditor").onsubmit = e => {e.preventDefault();run(persist({kind,id:item.id,...Object.fromEntries(new FormData(e.target))}));};
    if ($("profileRemove")) $("profileRemove").onclick = () => run(persist({kind,id:item.id,action:item.archived ? "restore" : "remove"}));
  });
}
