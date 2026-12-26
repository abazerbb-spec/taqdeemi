// Taqdeemi — front-end (Arabic / English) — CREATED & POWERED BY Abazar Bakheet
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const SLOT_ORDER = ["passport", "degree", "internship", "postgraduate", "license", "experience", "good_standing", "name_change", "translation"];
const MULTI = new Set(["postgraduate", "license", "experience", "good_standing", "name_change", "translation"]);
const ICON = { passport: "🛂", degree: "🎓", internship: "🏥", postgraduate: "📜", license: "🪪", experience: "💼", good_standing: "✅", name_change: "📝", translation: "🌐", other: "❓" };
const CUR_SYM = { SAR: { ar: "ريال سعودي", en: "SAR" }, QAR: { ar: "ريال قطري", en: "QAR" }, AED: { ar: "درهم", en: "AED" }, OMR: { ar: "ريال عماني", en: "OMR" } };

const S = { cfg: null, mode: "new", addon: [], country: null, auth: null, id: null, files: [], case: null, step: 1, lang: localStorage.getItem("df_lang") || "ar" };
const ADDABLE = ["experience", "good_standing", "postgraduate", "license", "degree", "internship", "name_change", "translation"];

// ---------------- language ----------------
const t = (k) => (I18N[S.lang] && I18N[S.lang][k]) ?? I18N.ar[k] ?? k;
const L = (obj, key) => (S.lang === "en" && obj?.[key + "_en"]) || obj?.[key] || "";   // localized field of a data object
const docName = (type) => (S.lang === "en" ? DOC_EN[type] : S.cfg.doc_types[type]) || type;
const fieldName = (k) => (FIELD_TEXT[k] ? FIELD_TEXT[k][S.lang === "en" ? 1 : 0] : k);
const countryName = (c) => (S.lang === "en" ? COUNTRY_NAMES[c]?.en : c) || c;
const issueText = (i) => (S.lang === "en" ? i.message_en || i.message : i.message);

function applyLang() {
  document.documentElement.lang = S.lang;
  document.documentElement.dir = S.lang === "ar" ? "rtl" : "ltr";
  document.title = t("brand");
  $$("[data-i18n]").forEach((el) => (el.textContent = t(el.dataset.i18n)));
  $$("[data-i18n-ph]").forEach((el) => (el.placeholder = t(el.dataset.i18nPh)));
  $$(".top-actions .ghost").forEach((el) => {               // phones show only the icon
    const m = el.textContent.match(/^(\S+)\s+(.*)$/);
    if (m) el.innerHTML = `<span class="ico">${m[1]}</span><span class="lbl"> ${esc(m[2])}</span>`;
  });
  $$(".lang-switch button").forEach((b) => b.classList.toggle("on", b.dataset.lang === S.lang));
  if (!S.cfg) return;
  renderPromo();
  renderModes();
  applyMode();
  renderCountries();
  if (S.country) pickCountry(S.country, true);
  renderGroups(true);
  showPkgHint();
  if (S.id) renderSlots();
  if (S.case) renderReview();
  if (S.step === 5) pollRun();
}

// ---------------- helpers ----------------
async function api(path, opts = {}) {
  const r = await fetch(path, opts);
  const data = await r.json().catch(() => ({}));
  if (r.status === 401 && data.error === "login") { location.href = "/login"; throw new Error("login"); }
  if (!r.ok) throw new Error(data.error || `Error ${r.status}`);
  return data;
}
const post = (p, body) => api(p, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });

function toast(msg, err = false) {
  const el = $("#toast");
  el.textContent = msg;
  el.className = "toast" + (err ? " err" : "");
  clearTimeout(el._h);
  el._h = setTimeout(() => el.classList.add("hidden"), 3500);
}

function go(step) {
  S.step = step;
  $$(".step").forEach((s) => s.classList.add("hidden"));
  $("#step" + step).classList.remove("hidden");
  $$("#stepper button").forEach((b) => {
    const n = +b.dataset.step;
    b.classList.toggle("active", n === step);
    b.classList.toggle("done", n < step);
  });
  window.scrollTo({ top: 0, behavior: "smooth" });
}

function form() {
  return {
    authority: S.auth?.id, email: $("#fEmail").value.trim(), phone: $("#fPhone").value.trim(),
    profession_group: $("#fGroup").value, profession: $("#fProfession").value.trim(), reference: $("#fRef").value.trim(),
    mode: S.mode, case_number: $("#fCase").value.trim().toUpperCase(), passport_number: $("#fPassportNo").value.trim().toUpperCase(),
    addon_types: S.addon,
  };
}
const requiredFor = () => (S.mode !== "new" ? S.addon.slice() : S.auth ? S.auth.required[$("#fGroup").value] || ["passport", "degree"] : []);

// ---------------- money ----------------
const parseAmount = (str) => { const m = String(str || "").replace(/,/g, "").match(/(\d+(?:\.\d+)?)/); return m ? parseFloat(m[1]) : null; };
const fmt = (n, d = 0) => n.toLocaleString("en-US", { maximumFractionDigits: d, minimumFractionDigits: d });
function toSar(amount, from) { const r = S.cfg.rates || {}; return amount == null || !r[from] ? null : (amount / r[from]) * r.SAR; }
function equiv(priceStr, from) {
  const sar = toSar(parseAmount(priceStr), from);
  if (sar == null) return { sar: "—", usd: "—" };
  const usd = sar / S.cfg.rates.SAR;
  const vat = /ضريبة|VAT/.test(priceStr) ? t("vatShort") : "";
  return { sar: from === "SAR" ? "—" : `≈ ${fmt(Math.round(sar))} ${t("sar")}${vat}`, usd: `≈ $${fmt(usd, usd < 100 ? 1 : 0)}${vat}`, sarNum: sar, vat: !!vat };
}
const sarText = (n) => `${fmt(Math.round(n))} ${t("sar")}`;
const usdText = (n) => `$${fmt(n / S.cfg.rates.SAR)}`;
function serviceFee() {
  const st = S.cfg.settings;
  const docs = new Set(S.files.map((f) => f.slot));
  const extended = S.auth?.automation === "partial" || ["experience", "postgraduate", "good_standing", "internship"].some((x) => docs.has(x))
    || S.files.filter((f) => f.slot === "license").length > 1;
  return { amount: extended ? st.service_fee_full : st.service_fee_basic, extended };
}

// ---------------- animated promo ----------------
const PR = { i: 0, timer: null, paused: false, dur: 4500, fx: ["fx-slide", "fx-flip", "fx-zoom"] };
function renderPromo() {
  const slides = PROMO[S.lang] || PROMO.ar;
  const fee = fmt(Math.min(S.cfg?.settings?.service_fee_basic ?? 200, S.cfg?.settings?.service_fee_full ?? 300));
  $("#promoSlides").innerHTML = slides.map((sl, i) => `
    <div class="promo-slide${i === PR.i ? " on" : ""}" data-i="${i}">
      <div class="promo-icon"><span>${sl.icon}</span></div>
      <div class="promo-text">
        <div class="promo-tag">${esc(sl.tag)}</div>
        <div class="promo-title">${esc(sl.title.replace("{fee}", fee))}</div>
        <div class="promo-sub">${esc(sl.sub)}</div>
        <div class="promo-chips">${sl.chips.map((c, k) => `<span style="animation-delay:${0.35 + k * 0.12}s">${esc(c)}</span>`).join("")}</div>
      </div>
    </div>`).join("");
  $("#promoDots").innerHTML = slides.map((_, i) => `<button class="${i === PR.i ? "on" : ""}" data-i="${i}" aria-label="${i + 1}"></button>`).join("");
  $$("#promoDots button").forEach((b) => (b.onclick = () => showPromo(+b.dataset.i)));
  showPromo(PR.i, true);
}
function showPromo(i, first) {
  const slides = $$(".promo-slide");
  if (!slides.length) return;
  PR.i = (i + slides.length) % slides.length;
  const fx = PR.fx[PR.i % PR.fx.length];
  slides.forEach((el, k) => { el.className = "promo-slide" + (k === PR.i ? " on " + fx : ""); });
  $$("#promoDots button").forEach((b, k) => b.classList.toggle("on", k === PR.i));
  const bar = $("#promoBar");
  bar.style.transition = "none"; bar.style.width = "0%";
  requestAnimationFrame(() => requestAnimationFrame(() => { bar.style.transition = `width ${PR.dur}ms linear`; bar.style.width = "100%"; }));
  clearTimeout(PR.timer);
  PR.timer = setTimeout(() => { if (!PR.paused) showPromo(PR.i + 1); else PR.timer = setTimeout(() => showPromo(PR.i + 1), 1500); }, PR.dur);
}
function initPromo() {
  const el = $("#promo");
  el.onmouseenter = () => { PR.paused = true; };
  el.onmouseleave = () => { PR.paused = false; };
  let x0 = null;
  el.addEventListener("touchstart", (e) => (x0 = e.touches[0].clientX), { passive: true });
  el.addEventListener("touchend", (e) => { if (x0 == null) return; const dx = e.changedTouches[0].clientX - x0; if (Math.abs(dx) > 40) showPromo(PR.i + (dx < 0 ? 1 : -1) * (S.lang === "ar" ? -1 : 1)); x0 = null; });
  renderPromo();
}

// ---------------- request type ----------------
function renderModes() {
  $("#modeGrid").innerHTML = (S.cfg.modes || []).map((m) => `<div class="mode${S.mode === m.id ? " sel" : ""}" data-m="${m.id}">
      <div class="mode-icon">${m.icon}</div><div><div class="mode-name">${esc(S.lang === "en" ? m.en : m.ar)}</div>
      <div class="mode-desc">${esc(S.lang === "en" ? m.desc_en : m.desc_ar)}</div></div></div>`).join("");
  $$(".mode").forEach((el) => (el.onclick = () => { S.mode = el.dataset.m; renderModes(); applyMode(); if (S.auth) pickAuth(S.auth.id); }));
}

function applyMode() {
  const existing = S.mode !== "new";
  $("#existingBox").classList.toggle("hidden", !existing);
  $("#existingNote").textContent = S.mode === "addon" ? t("noteAddon") : t("noteMissing");
  $("#addonTitle").textContent = S.mode === "addon" ? t("addonTitleAddon") : t("addonTitleMissing");
  $("#emailLabel").textContent = existing ? t("emailExisting") : t("email");
  $("#phoneReq").classList.toggle("hidden", existing);
  $("#groupReq").classList.toggle("hidden", existing);
  const list = S.mode === "missing" ? [...ADDABLE, "passport"] : ADDABLE;
  $("#addonTypes").innerHTML = list.map((tp) => `<label class="chk${S.addon.includes(tp) ? " on" : ""}"><input type="checkbox" value="${tp}" ${S.addon.includes(tp) ? "checked" : ""}>
      <span>${ICON[tp] || "📄"} ${esc(docName(tp))}</span>${S.auth && S.mode === "addon" ? `<small>${esc(addonFeeText(tp))}</small>` : ""}</label>`).join("");
  $$("#addonTypes input").forEach((c) => (c.onchange = () => {
    S.addon = $$("#addonTypes input:checked").map((x) => x.value);
    c.closest(".chk").classList.toggle("on", c.checked);
    showPkgHint();
  }));
}

function addonFee(tp) {
  const f = S.auth?.addon_fees || {};
  return f[tp] || f.default || "";
}
function addonFeeText(tp) {
  const v = addonFee(tp);
  if (!v) return "";
  const e = equiv(v, S.auth.currency);
  const shown = S.lang === "en" ? (S.auth.addon_fees[tp + "_en"] || (tp in S.auth.addon_fees ? v : S.auth.addon_fees.default_en) || v) : v;
  return `${shown}${e.sar !== "—" ? " · " + e.sar : ""}`;
}

// ---------------- step 1 ----------------
function renderCountries() {
  $("#countryGrid").innerHTML = Object.keys(COUNTRY_NAMES).map((c) => {
    const n = S.cfg.authorities.filter((a) => a.country_ar === c).length;
    return `<div class="country${S.country === c ? " sel" : ""}" data-c="${esc(c)}">
      <div class="flag"><img src="https://flagcdn.com/w160/${COUNTRY_NAMES[c].code}.png" alt="" onerror="this.replaceWith(document.createTextNode('${COUNTRY_NAMES[c].flag}'))"></div><div class="cname">${esc(countryName(c))}</div>
      <div class="ccount">${n} ${n > 1 ? t("authMany") : t("authOne")}</div></div>`;
  }).join("");
  $$(".country").forEach((el) => (el.onclick = () => pickCountry(el.dataset.c)));
}

function pickCountry(c, keep) {
  S.country = c;
  renderCountries();
  const list = S.cfg.authorities.filter((a) => a.country_ar === c);
  $("#authorityBox").classList.remove("hidden");
  $("#authGrid").innerHTML = list.map((a) => `<div class="auth${S.auth?.id === a.id ? " sel" : ""}" data-a="${a.id}">
      <div class="aname">${esc(L(a, "name") || a.name_ar)}</div>
      <span class="badge ${a.automation}">${t(a.automation)}</span></div>`).join("");
  $$(".auth").forEach((el) => (el.onclick = () => pickAuth(el.dataset.a)));
  if (keep && S.auth && list.some((a) => a.id === S.auth.id)) return pickAuth(S.auth.id);
  if (list.length === 1) pickAuth(list[0].id);
  else if (!list.some((a) => a.id === S.auth?.id)) { S.auth = null; $("#authInfo").classList.add("hidden"); $("#toStep2").disabled = true; }
}

function pickAuth(id) {
  S.auth = S.cfg.authorities.find((a) => a.id === id);
  $$(".auth").forEach((el) => el.classList.toggle("sel", el.dataset.a === id));
  const a = S.auth;
  const cur = CUR_SYM[a.currency][S.lang];
  const pk = a.packages.length
    ? `<table><tr><th>${t("pkg")}</th><th>${t("includes")}</th><th>${t("price")} (${cur})</th><th>${t("inSar")}</th><th>${t("inUsd")}</th></tr>${a.packages.map((p) => {
        const e = equiv(p.price, a.currency);
        return `<tr><td>${esc(L(p, "name"))}</td><td>${esc(L(p, "includes"))}</td><td class="price">${esc(S.lang === "en" ? p.price_en : p.price)}</td><td class="eq">${e.sar}</td><td class="eq">${e.usd}</td></tr>`;
      }).join("")}</table>
       <p class="muted" style="margin-top:8px">${t("fx")}${a.currency === "AED" ? t("vatNote") : ""}</p>`
    : `<p class="muted">${esc(L(a, "fees"))}</p>`;
  const st = S.cfg.settings;
  const groups = S.cfg.professions.map((p) => `<tr><td>${esc(S.lang === "en" ? p.en : p.ar)}</td><td><div class="doc-chips">${(a.required[p.group] || []).map((x) => `<span class="badge req">${esc(docName(x))}</span>`).join("")}</div></td></tr>`).join("");
  $("#authInfo").innerHTML = `
    <div class="info-grid">
      <div class="card">
        <h3>${t("pkgs")}</h3>${pk}
        ${a.packages.length ? `<p class="muted">${esc(L(a, "fees"))}</p>` : ""}
        <p class="muted">${t("turnaround")}${esc(L(a, "turnaround"))}</p>
      </div>
      <div>
        ${L(a, "before_you_start") ? `<div class="callout ${a.automation === "partial" ? "warn" : "info"}"><b>${t("before")}</b> ${esc(L(a, "before_you_start"))}</div>` : ""}
        <div class="card${S.mode === "addon" ? " hl" : ""}"><h3>➕ ${t("addonFeesTitle")}</h3>
          ${Object.keys(a.addon_fees || {}).filter((k) => !["confirmed", "default_en"].includes(k)).map((k) => {
            const v = a.addon_fees[k]; const e = equiv(v, a.currency);
            return `<div class="fee-row"><span>${k === "default" ? t("perDoc") : esc(docName(k))}</span><b>${esc(S.lang === "en" && k === "default" ? a.addon_fees.default_en : v)} <small>${e.sar !== "—" ? e.sar : ""}</small></b></div>`;
          }).join("")}
          ${a.addon_fees && !a.addon_fees.confirmed ? `<p class="muted" style="margin:6px 0 0">⚠️ ${t("unconfirmed")}</p>` : ""}</div>
        <div class="card service-card"><h3>💼 ${t("serviceFeeTitle")}</h3>
          <div class="fee-row"><span>${t("serviceBasic")}</span><b>${sarText(st.service_fee_basic)} <small>(${usdText(st.service_fee_basic)})</small></b></div>
          <div class="fee-row"><span>${t("serviceFull")}</span><b>${sarText(st.service_fee_full)} <small>(${usdText(st.service_fee_full)})</small></b></div>
          <div class="fee-row"><span>${t("feeAddon")}</span><b>${sarText(st.service_fee_addon)} <small>(${usdText(st.service_fee_addon)})</small></b></div>
          <div class="fee-row"><span>${t("feeMissing")}</span><b>${sarText(st.service_fee_missing)} <small>(${usdText(st.service_fee_missing)})</small></b></div>
          <p class="muted" style="margin:8px 0 0">${t("serviceNote")}</p></div>
        <div class="card"><h3>${t("importantNotes")}</h3><ul class="clean">${(S.lang === "en" ? a.notes_en : a.notes).map((n) => `<li>${esc(n)}</li>`).join("")}</ul></div>
      </div>
    </div>
    <div class="card"><h3>${t("reqByGroup")}</h3>
      <table><tr><th>${t("groupCol")}</th><th>${t("requiredCol")}</th></tr>${groups}</table>
      ${a.recommended?.length ? `<p class="muted" style="margin-top:10px">${t("recommendedIf")}${a.recommended.map((x) => esc(docName(x))).join(S.lang === "en" ? ", " : "، ")}</p>` : ""}
    </div>`;
  $("#authInfo").classList.remove("hidden");
  $("#toStep2").disabled = false;
  $("#refWrap").classList.toggle("hidden", !a.reference_label);
  $("#refLabel").textContent = L(a, "reference_label");
  $("#refReq").classList.toggle("hidden", !a.reference_required);
  applyMode();
}

// ---------------- step 2 ----------------
function renderGroups(keep) {
  const cur = $("#fGroup").value;
  $("#fGroup").innerHTML = `<option value="">${t("choose")}</option>` + S.cfg.professions.map((p) => `<option value="${p.group}" data-label="${esc(p.label)}">${esc(S.lang === "en" ? p.en : p.ar)}</option>`).join("");
  if (keep) $("#fGroup").value = cur;
  $("#fGroup").onchange = () => {
    const opt = $("#fGroup").selectedOptions[0];
    if (opt?.dataset.label && !$("#fProfession").value) $("#fProfession").value = opt.dataset.label;
    showPkgHint();
  };
}

function showPkgHint() {
  const g = $("#fGroup").value;
  if (S.mode !== "new" && S.auth) {
    if (!S.addon.length) return $("#pkgHint").classList.add("hidden");
    $("#pkgHint").innerHTML = "📋 " + S.addon.map((x) => `<b>${esc(docName(x))}</b>${S.mode === "addon" ? " — " + esc(addonFeeText(x)) : ""}`).join(" · ");
    return $("#pkgHint").classList.remove("hidden");
  }
  if (!g || !S.auth) return $("#pkgHint").classList.add("hidden");
  const req = requiredFor().map(docName).join(S.lang === "en" ? ", " : "، ");
  $("#pkgHint").innerHTML = `📋 <b>${t("reqForGroup")}${esc(L(S.auth, "name") || S.auth.name_ar)}:</b> ${esc(req)}`;
  $("#pkgHint").classList.remove("hidden");
}

async function toStep3() {
  const f = form();
  if (!/^\S+@\S+\.\S+$/.test(f.email)) return toast(t("eEmail"), true);
  if (S.mode === "new") {
    if (f.phone.replace(/\D/g, "").length < 8) return toast(t("ePhone"), true);
    if (!f.profession_group) return toast(t("eGroup"), true);
  } else {
    if (!/^[A-Z0-9\-]{5,20}$/.test(f.case_number)) return toast(t("eCase"), true);
    if (!/^[A-Z0-9]{6,12}$/.test(f.passport_number)) return toast(t("ePassNo"), true);
    if (!f.addon_types.length) return toast(t("eAddon"), true);
  }
  if (S.mode === "new" && S.auth.reference_required && !f.reference) toast(L(S.auth, "reference_label") + t("eRefNeeded"), true);
  if (!S.id) S.id = (await post("/api/applicants", f)).id;
  else await post(`/api/applicants/${S.id}/form`, f);
  localStorage.setItem("df_last", S.id);
  renderSlots();
  go(3);
}

// ---------------- step 3 ----------------
function renderSlots() {
  const req = requiredFor();
  const rec = S.auth?.recommended || [];
  const order = S.mode === "new" ? SLOT_ORDER : ["passport", ...SLOT_ORDER.filter((x) => x !== "passport" && S.addon.includes(x))];
  $("#slots").innerHTML = order.map((type) => {
    let [title, desc] = SLOT_TEXT[type][S.lang];
    if (S.mode !== "new" && type === "passport" && !req.includes("passport")) desc = t("passportOptional");
    const level = req.includes(type) ? "req" : S.mode !== "new" ? "opt" : rec.includes(type) ? "rec" : "opt";
    return `<div class="slot${level === "req" ? " required" : ""}" data-slot="${type}">
      <div class="slot-head"><div class="slot-icon">${ICON[type]}</div>
        <div><div class="slot-title">${title}</div><div class="slot-desc">${desc}</div>
        <span class="badge ${level}">${t(level)}</span></div></div>
      <div class="file-list" data-slot="${type}"></div>
      <div class="slot-cta">${MULTI.has(type) ? t("dropMany") : t("dropOne")}</div>
      <input type="file" ${MULTI.has(type) ? "multiple" : ""} accept=".pdf,.jpg,.jpeg,.png,.webp,.tif,.tiff,.bmp,image/*" hidden>
      <button type="button" class="cam-btn" data-cam="${type}">${t("camera")}</button>
      <input type="file" class="cam-input" accept="image/*" capture="environment" hidden>
    </div>`;
  }).join("");
  $$(".slot").forEach(bindDrop);
  bindDrop($("#autoDrop"));
  renderFiles();
}

function bindDrop(el) {
  const input = $("input[type=file]:not(.cam-input)", el);
  const cam = $(".cam-input", el);
  const slot = el.dataset.slot || "auto";
  el.onclick = (e) => {
    if (e.target.closest(".file")) return;
    if (e.target.closest(".cam-btn")) { e.stopPropagation(); cam.click(); return; }
    input.click();
  };
  if (cam) cam.onchange = () => { upload(slot, cam.files); cam.value = ""; };
  input.onchange = () => { upload(slot, input.files); input.value = ""; };
  el.ondragover = (e) => { e.preventDefault(); el.classList.add("drag"); };
  el.ondragleave = () => el.classList.remove("drag");
  el.ondrop = (e) => { e.preventDefault(); el.classList.remove("drag"); upload(slot, e.dataTransfer.files); };
}

async function upload(slot, files) {
  if (!files?.length) return;
  if (slot !== "auto" && !MULTI.has(slot)) {
    for (const f of S.files.filter((x) => x.slot === slot)) await api(`/api/applicants/${S.id}/files/${encodeURIComponent(f.name)}`, { method: "DELETE" });
    files = [files[0]];
  }
  const fd = new FormData();
  fd.append("slot", slot);
  for (const f of files) {
    if (f.size > 40 * 1024 * 1024) return toast(t("tTooBig") + f.name, true);
    fd.append("files", f);
  }
  try {
    S.files = (await api(`/api/applicants/${S.id}/files`, { method: "POST", body: fd })).files;
    renderFiles();
    toast(t("tUploaded"));
  } catch (e) { toast(e.message, true); }
}

function renderFiles() {
  $$(".file-list").forEach((l) => (l.innerHTML = ""));
  $$(".slot").forEach((s) => s.classList.remove("has"));
  for (const f of S.files) {
    const list = $(`.file-list[data-slot="${f.slot}"]`) || $(`.file-list[data-slot="auto"]`);
    list.insertAdjacentHTML("beforeend", `<div class="file"><span>📄</span><span class="fname" title="${esc(f.display)}">${esc(f.display)}</span>
      <span class="muted">${(f.bytes / 1024 / 1024).toFixed(1)}MB</span><button data-del="${esc(f.name)}" title="${t("delete")}">✕</button></div>`);
    list.closest(".slot")?.classList.add("has");
  }
  $$("[data-del]").forEach((b) => (b.onclick = async (e) => {
    e.stopPropagation();
    S.files = (await api(`/api/applicants/${S.id}/files/${encodeURIComponent(b.dataset.del)}`, { method: "DELETE" })).files;
    renderFiles();
  }));
}

async function analyze() {
  const slots = new Set(S.files.map((f) => f.slot));
  if (!S.files.length) return toast(t("eUploadFirst"), true);
  if (S.mode === "new" && !slots.has("passport") && !slots.has("auto")) return toast(t("ePassport"), true);
  go(4);
  $("#review").classList.add("hidden");
  $("#analyzing").classList.remove("hidden");
  $("#analyzeLog").textContent = "";
  await post(`/api/applicants/${S.id}/analyze`, form());
  const poll = async () => {
    const st = await api(`/api/applicants/${S.id}/analyze`);
    $("#analyzeLog").textContent = st.log || "…";
    if (st.state === "running") return setTimeout(poll, 1200);
    $("#analyzing").classList.add("hidden");
    if (st.state === "error") { toast(st.error, true); go(3); return; }
    S.case = st.case;
    renderReview();
  };
  poll();
}

// ---------------- step 4 ----------------
const confClass = (c) => (c >= 0.85 ? "hi" : c >= 0.6 ? "mid" : "lo");

function renderReview() {
  const c = S.case;
  if (!c) return;
  $("#review").classList.remove("hidden");
  const ap = c.applicant || {};
  const pp = ap.passport || {};
  $("#applicantCard").innerHTML = `
    <div class="doc-top"><div class="doc-title"><span class="slot-icon">🛂</span><h3 style="margin:0">${t("fromPassport")}</h3></div>
      ${pp.checks_passed ? `<span class="verified">${t("mrzOk")}</span>` : `<span class="badge err">${t("mrzBad")}</span>`}</div>
    <div class="fields" data-applicant>
      ${[["given_names", "givenNames"], ["surname", "surname"], ["birth_date", "dob"], ["nationality_name", "nationality"], ["gender", "gender"]]
        .map(([k, l]) => `<label>${t(l)}<input data-k="${k}" value="${esc(ap[k] || "")}" dir="ltr"></label>`).join("")}
      <label>${t("passportNo")}<input data-k="passport_number" value="${esc(pp.passport_number || "")}" dir="ltr" ${pp.checks_passed ? "disabled" : ""}></label>
      <label>${t("passportExp")}<input data-k="expiry_date" value="${esc(pp.expiry_date || "")}" placeholder="YYYY-MM-DD" dir="ltr" ${pp.checks_passed ? "disabled" : ""}></label>
      ${[["name_ar", "nameAr", "rtl"], ["national_no", "nationalNo", "ltr"], ["place_of_birth", "pob", "ltr"], ["issue_date", "issueDate", "ltr"], ["place_of_issue", "poi", "ltr"]]
        .map(([k, l, dir]) => `<label>${t(l)}<input data-k="${k}" value="${esc(ap[k] || "")}" dir="${dir}"></label>`).join("")}
    </div>`;
  const typeOpts = (sel) => Object.keys(S.cfg.doc_types).filter((k) => k !== "passport").map((k) => `<option value="${k}"${k === sel ? " selected" : ""}>${esc(docName(k))}</option>`).join("");
  $("#docCards").innerHTML = c.documents.filter((d) => d.doc_type !== "passport" && !d.merged_into).map((d) => `
    <div class="card doc-card" data-doc="${d.id}">
      <div class="doc-top">
        <div class="doc-title"><span class="slot-icon">${ICON[d.doc_type] || "📄"}</span>
          <div><select data-type>${typeOpts(d.doc_type)}</select>
          <div class="src">${esc(d.source_files[0].split("__").pop())}${d.translation_file ? " + " + esc(d.translation_file.split("__").pop()) + " " + t("translationTag") : ""}</div></div></div>
        <span class="conf ${confClass(d.confidence)}">${t("accuracy")} ${Math.round((d.confidence || 0) * 100)}%</span>
      </div>
      <div class="fields">${Object.entries(d.fields || {}).map(([k, v]) => `<label>${esc(fieldName(k))}<input data-f="${esc(k)}" value="${esc(v)}" dir="auto"></label>`).join("") || `<p class="muted">${t("noFields")}</p>`}</div>
      ${d.notes && S.lang === "ar" ? `<p class="muted" style="margin-bottom:0">📝 ${esc(d.notes)}</p>` : ""}
    </div>`).join("");
  renderIssues();
  renderCost();
}

function renderCost() {
  const a = S.auth;
  if (!a) return;
  const st = S.cfg.settings;
  if (S.mode !== "new") {
    const svc = S.mode === "addon" ? st.service_fee_addon : st.service_fee_missing;
    let df = 0, vat = false, rows = "";
    if (S.mode === "addon") {
      for (const tp of S.addon) {
        const n = Math.max(1, (S.case?.documents || []).filter((d) => d.doc_type === tp && !d.merged_into).length);
        const e = equiv(addonFee(tp), a.currency);
        if (e.sarNum != null) { df += e.sarNum * n; vat = vat || e.vat; }
        rows += `<div class="fee-row"><span>${esc(docName(tp))}${n > 1 ? " ×" + n : ""}</span><b>${e.sarNum != null ? sarText(e.sarNum * n) : "—"}${e.vat ? t("vatShort") : ""}</b></div>`;
      }
    } else {
      rows = `<div class="fee-row"><span>${t("dfMissingFee")}</span><b>${t("free")}</b></div>`;
    }
    const total = df + svc;
    $("#pkgSide").innerHTML = `<div class="cost-pkg">${S.mode === "addon" ? t("dfAddonFee") : ""} · ${esc(form().case_number || "")}</div>${rows}
      <div class="fee-row"><span>${t("svcFee")} <small>(${S.mode === "addon" ? t("feeAddon") : t("feeMissing")})</small></span><b>${sarText(svc)}</b></div>
      <div class="fee-row total"><span>${t("total")}</span><b>${sarText(total)}${vat ? t("vatShort") : ""} <small>≈ ${usdText(total)}</small></b></div>
      ${S.mode === "addon" && a.addon_fees && !a.addon_fees.confirmed ? `<p class="muted" style="margin:6px 0 0">⚠️ ${t("unconfirmed")}</p>` : ""}`;
    return;
  }
  const group = S.case?.settings?.profession_group || $("#fGroup").value;
  const hint = S.lang === "en" ? S.case?.settings?.package_hint_en : S.case?.settings?.package_hint;
  const priceStr = (hint || "").split("—").pop();
  const e = equiv(priceStr, a.currency);
  const svc = serviceFee();
  let rows = `<div class="cost-pkg">${esc(hint || "")}</div>`;
  if (e.sarNum != null) {
    const total = e.sarNum + svc.amount;
    rows += `<div class="fee-row"><span>${t("dfFee")}</span><b>${sarText(e.sarNum)}${e.vat ? t("vatShort") : ""}</b></div>
      <div class="fee-row"><span>${t("svcFee")} <small>(${svc.extended ? t("feeFull") : t("feeBasic")})</small></span><b>${sarText(svc.amount)}</b></div>
      <div class="fee-row total"><span>${t("total")}</span><b>${sarText(total)} <small>≈ ${usdText(total)}</small></b></div>`;
  } else {
    rows += `<div class="fee-row"><span>${t("svcFee")}</span><b>${sarText(svc.amount)}</b></div><p class="muted">${esc(L(a, "fees"))}</p>`;
  }
  rows += `<p class="muted" style="margin:6px 0 0">${t("extraDocs")}</p>`;
  $("#pkgSide").innerHTML = rows;
}

function renderIssues() {
  const iss = S.case.issues || [];
  const errs = iss.filter((i) => i.level === "error").length;
  $("#statusBadge").innerHTML = errs ? `<div class="status-big err">⛔ ${errs} ${t("problems")}</div>` : `<div class="status-big ok">${t("ready")}</div>`;
  const icon = { error: "⛔", warning: "⚠️", info: "ℹ️" };
  $("#issues").innerHTML = iss.length ? iss.map((i) => `<div class="issue ${i.level}"><span>${icon[i.level]}</span><div>${esc(issueText(i))}${i.document ? `<small>${esc(i.document.split("__").pop())}</small>` : ""}</div></div>`).join("") : `<p class="muted">${t("noIssues")}</p>`;
  $("#toStep5").disabled = errs > 0;
}

function collectEdits() {
  const applicant = {};
  $$("[data-applicant] input[data-k]:not([disabled])").forEach((i) => (applicant[i.dataset.k] = i.value.trim()));
  const documents = $$(".doc-card").map((card) => {
    const fields = {};
    $$("input[data-f]", card).forEach((i) => (fields[i.dataset.f] = i.value.trim()));
    return { id: card.dataset.doc, doc_type: $("[data-type]", card).value, fields, reviewed: true };
  });
  return { applicant, documents };
}

async function saveCase(silent) {
  S.case = (await post(`/api/applicants/${S.id}/case`, collectEdits())).case;
  renderReview();
  if (!silent) toast(t("tSaved"));
}

// ---------------- step 5 ----------------
let runTimer = null;
const KIND = { captcha: ["🧩", "kCaptcha"], otp: ["🔐", "kOtp"], signature: ["✍️", "kSignature"], payment: ["💳", "kPayment"], terms: ["📄", "kTerms"], manual: ["🖐️", "kManual"] };

async function startRun(dry) {
  try {
    await post(`/api/applicants/${S.id}/submit`, { dry, lang: S.lang });
    $("#runLog").textContent = "";
    pollRun();
  } catch (e) { toast(e.message, true); }
}

async function pollRun() {
  clearTimeout(runTimer);
  const st = await api("/api/run");
  $("#runLog").textContent = st.lines.join("");
  $("#runLog").scrollTop = 1e9;
  const label = { idle: t("rsIdle"), running: t("rsRunning"), done: t("rsDone"), error: t("rsError") + (st.error || "") }[st.state];
  $("#runState").textContent = label;
  $("#btnRun").disabled = $("#btnDry").disabled = st.state === "running";
  if (st.waiting) {
    const [ic, key] = KIND[st.waiting.kind] || KIND.manual;
    $("#waitIcon").textContent = ic;
    $("#waitTitle").textContent = t(key);
    $("#waitMsg").textContent = st.waiting.message;
    const remote = !!st.waiting.remote;
    $("#remoteBox").classList.toggle("hidden", !remote);
    $("#waitModal .modal-box").classList.toggle("wide", remote);
    $("#waitHelp").textContent = t(remote ? "waitHelpRemote" : "waitHelp");
    $("#waitModal").classList.remove("hidden");
    if (remote) refreshScreen();
  } else { $("#waitModal").classList.add("hidden"); clearTimeout(screenTimer); }
  if (st.state === "running") runTimer = setTimeout(pollRun, 1000);
}

// ---------------- remote screen (cloud mode) ----------------
let screenTimer = null;
function refreshScreen() {
  clearTimeout(screenTimer);
  if ($("#waitModal").classList.contains("hidden") || $("#remoteBox").classList.contains("hidden")) return;
  const img = new Image();
  img.onload = () => { $("#remoteImg").src = img.src; screenTimer = setTimeout(refreshScreen, 1200); };
  img.onerror = () => { screenTimer = setTimeout(refreshScreen, 1500); };
  img.src = "/api/run/screen?t=" + Date.now();
}
async function remoteInput(cmd) {
  try { await post("/api/run/input", cmd); } catch (e) { toast(e.message, true); }
  setTimeout(refreshScreen, 600);
}
$("#remoteImg").addEventListener("click", (e) => {
  const r = e.target.getBoundingClientRect();
  remoteInput({ type: "click", x: (e.clientX - r.left) / r.width, y: (e.clientY - r.top) / r.height });
});
function sendRemoteText() {
  const v = $("#remoteText").value;
  if (!v) return;
  remoteInput({ type: "text", text: v });
  $("#remoteText").value = "";
}
$("#remoteSend").onclick = sendRemoteText;
$("#remoteText").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); sendRemoteText(); } });
$$("#remoteBox [data-key]").forEach((b) => (b.onclick = () => remoteInput({ type: "key", key: b.dataset.key })));
$("#remoteZoom").onclick = () => $("#remoteBox .remote-screen").classList.toggle("zoom");
$$("#remoteBox [data-scroll]").forEach((b) => (b.onclick = () => remoteInput({ type: "scroll", dy: +b.dataset.scroll })));

// ---------------- settings & history ----------------
const openModal = (id) => $(id).classList.remove("hidden");
$$("[data-close]").forEach((b) => (b.onclick = () => b.closest(".modal").classList.add("hidden")));

async function loadApplicant(id) {
  const d = await api(`/api/applicants/${id}`);
  S.id = id; S.files = d.files; S.case = d.case;
  const f = d.form || {};
  S.mode = f.mode || "new"; S.addon = f.addon_types || [];
  $("#fCase").value = f.case_number || ""; $("#fPassportNo").value = f.passport_number || "";
  renderModes(); applyMode();
  if (f.authority) {
    const a = S.cfg.authorities.find((x) => x.id === f.authority);
    if (a) { S.auth = a; pickCountry(a.country_ar, true); }
  }
  $("#fEmail").value = f.email || ""; $("#fPhone").value = f.phone || "";
  $("#fGroup").value = f.profession_group || ""; $("#fProfession").value = f.profession || ""; $("#fRef").value = f.reference || "";
  showPkgHint();
  renderSlots();
  if (S.case) { go(4); renderReview(); } else go(S.auth ? 3 : 1);
}

// ---------------- identity: about + footer ----------------
function renderIdentity() {
  const a = S.cfg.app || {};
  $("#copyright").textContent = `© 2026 ${a.name || "APP"} · Created & Powered by Abazar Bakheet · All rights reserved · v${a.version || "1"}`;
  $("#aboutName").textContent = a.name || "";
  $("#aboutVer").textContent = "VERSION " + (a.version || "");
  $("#aboutPhoto").innerHTML = a.photo ? `<img class="about-photo" src="/web/brand/abazar.jpg" alt="Abazar Bakheet">` : `<div class="about-initials">AB</div>`;
  const wa = (a.whatsapp || "").replace(/[^\d]/g, "");
  $("#aboutWa").href = wa ? `https://wa.me/${wa}` : "#";
  $("#aboutWa").classList.toggle("hidden", !wa);
  $("#aboutMail").href = a.email ? `mailto:${a.email}` : "#";
  $("#aboutMail").classList.toggle("hidden", !a.email);
}

async function openAbout() {
  renderIdentity();
  $("#phoneAccess").innerHTML = "";
  const ph = await api("/api/phone").catch(() => null);
  if (ph && ph.enabled && ph.url) {
    $("#phoneAccess").innerHTML = `<hr><h3>📱 ${t("phoneAccessTitle")}</h3><p class="muted">${t("phoneAccessHint")}</p>
      ${ph.qr ? `<img src="${ph.qr}" alt="" style="width:170px;border-radius:12px;background:#fff;padding:6px">` : ""}
      <div class="about-ver" style="margin-top:8px">${esc(ph.url)}</div>
      <div style="font:800 26px Inter,sans-serif;letter-spacing:.3em;color:var(--gold-1);margin-top:6px">${esc(ph.pin)}</div>`;
  }
  openModal("#aboutModal");
}

// ---------------- OCR health ----------------
async function checkOcr() {
  const h = await api("/api/health").catch(() => null);
  if (!h) return;
  const show = !h.tesseract && !h.ai;
  $("#ocrBanner").classList.toggle("hidden", !show);
  const btn = $("#btnInstallOcr");
  btn.classList.toggle("hidden", !h.windows);
  if (h.install === "running") { btn.disabled = true; btn.textContent = t("ocrInstalling"); setTimeout(checkOcr, 4000); }
  else { btn.disabled = false; btn.textContent = t("ocrInstall"); }
  if (h.install === "done" && h.tesseract && !S._ocrToast) { S._ocrToast = true; toast(t("ocrDone")); }
  if (h.install === "error" && !h.tesseract && !S._ocrFail) { S._ocrFail = true; toast(t("ocrFail"), true); }
}

// ---------------- init ----------------
(async function init() {
  applyLang();
  S.cfg = await api("/api/config");
  initPromo();
  applyLang();
  $$(".lang-switch button").forEach((b) => (b.onclick = () => { S.lang = b.dataset.lang; localStorage.setItem("df_lang", S.lang); applyLang(); }));
  $("#toStep2").onclick = () => { showPkgHint(); go(2); };
  $("#toStep3").onclick = toStep3;
  $$("[data-go]").forEach((b) => (b.onclick = () => go(+b.dataset.go)));
  $("#btnAnalyze").onclick = analyze;
  $("#btnSave").onclick = () => saveCase(false);
  $("#btnReanalyze").onclick = async () => { await saveCase(true); analyze(); };
  $("#toStep5").onclick = async () => { await saveCase(true); if (!S.case.issues.some((i) => i.level === "error")) { go(5); pollRun(); } };
  $("#btnRun").onclick = () => startRun(false);
  $("#btnDry").onclick = () => startRun(true);
  $("#btnContinue").onclick = async () => { $("#waitModal").classList.add("hidden"); await post("/api/run/continue"); pollRun(); };
  $$("#stepper button").forEach((b) => (b.onclick = () => {
    const n = +b.dataset.step;
    if (n === 1 || (n === 2 && S.auth) || (n === 3 && S.id) || (n >= 4 && S.case)) { go(n); if (n === 4) renderReview(); if (n === 5) pollRun(); }
  }));
  $("#btnSettings").onclick = () => {
    const st = S.cfg.settings;
    $("#sKeyState").textContent = st.has_key ? t("keySaved") : t("noKey");
    $("#sAI").checked = st.use_ai;
    $("#sFeeBasic").value = st.service_fee_basic;
    $("#sFeeFull").value = st.service_fee_full;
    $("#sFeeAddon").value = st.service_fee_addon;
    $("#sFeeMissing").value = st.service_fee_missing;
    $("#sWa").value = S.cfg.app?.whatsapp || "";
    $("#sMail").value = S.cfg.app?.email || "";
    openModal("#settingsModal");
  };
  $("#btnSaveSettings").onclick = async () => {
    const r = await post("/api/settings", { api_key: $("#sKey").value, use_ai: $("#sAI").checked,
      service_fee_basic: $("#sFeeBasic").value, service_fee_full: $("#sFeeFull").value,
      service_fee_addon: $("#sFeeAddon").value, service_fee_missing: $("#sFeeMissing").value,
      contact_whatsapp: $("#sWa").value, contact_email: $("#sMail").value });
    S.cfg.app = Object.assign(S.cfg.app || {}, { whatsapp: $("#sWa").value.trim(), email: $("#sMail").value.trim() });
    renderIdentity();
    Object.assign(S.cfg.settings, { has_key: r.has_key, use_ai: $("#sAI").checked, service_fee_basic: r.service_fee_basic, service_fee_full: r.service_fee_full,
      service_fee_addon: r.service_fee_addon, service_fee_missing: r.service_fee_missing });
    $("#sKey").value = "";
    $("#settingsModal").classList.add("hidden");
    toast(t("tSettingsSaved"));
    applyLang();
    checkOcr();
  };
  $("#btnHistory").onclick = async () => {
    const list = await api("/api/applicants");
    $("#historyList").innerHTML = list.length ? list.map((a) => `<div class="hist"><div><b>${esc(a.name || a.email || t("noName"))}</b><div class="muted"><span class="badge ${a.mode === "new" ? "full" : "rec"}">${t({ new: "modeNew", addon: "modeAddon", missing: "modeMissing" }[a.mode] || "modeNew")}</span> ${a.case_number ? esc(a.case_number) + " · " : ""}${esc(a.id)} · ${a.files} ${t("files")} ${a.analyzed ? t("analyzed") : ""}</div></div><button class="ghost" data-open="${esc(a.id)}">${t("open")}</button></div>`).join("") : `<p class="muted">${t("noHistory")}</p>`;
    $$("[data-open]").forEach((b) => (b.onclick = () => { $("#historyModal").classList.add("hidden"); loadApplicant(b.dataset.open); }));
    openModal("#historyModal");
  };
  $("#btnNew").onclick = () => { localStorage.removeItem("df_last"); location.reload(); };
  $("#btnInstallOcr").onclick = async () => { await post("/api/install_ocr"); checkOcr(); };
  $("#btnAbout").onclick = openAbout;
  renderIdentity();
  checkOcr();
  go(1);
  const last = localStorage.getItem("df_last");
  if (last) loadApplicant(last).catch(() => localStorage.removeItem("df_last"));
})();
