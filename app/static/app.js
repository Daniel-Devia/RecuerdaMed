"use strict";

// ---------------------------------------------------------------- utilidades
const $ = (sel) => document.querySelector(sel);
const params = new URLSearchParams(location.search);
const store = {
  get(k) { try { return localStorage.getItem(k); } catch (_) { return null; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch (_) {} },
  del(k) { try { localStorage.removeItem(k); } catch (_) {} },
};

function el(tag, attrs = {}, ...children) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") n.className = v;
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else if (v !== undefined && v !== null && v !== false) n.setAttribute(k, v);
  }
  for (const c of children.flat()) if (c !== null && c !== undefined) n.append(c);
  return n;
}

let toastTimer;
function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (t.hidden = true), 3500);
}

const state = { token: store.get("rm_token"), me: null, viewing: null, doses: [], alarmed: new Set() };

async function api(path, { method = "GET", body } = {}) {
  const res = await fetch(path, {
    method,
    headers: { "Content-Type": "application/json", ...(state.token ? { Authorization: `Bearer ${state.token}` } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (res.status === 401) {
    state.token = null;
    store.del("rm_token");
    showWelcome();
    throw new Error("Tu sesión expiró");
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = Array.isArray(data.detail) ? data.detail[0].msg : data.detail;
    throw new Error(detail || "Algo salió mal. Inténtalo de nuevo.");
  }
  return data;
}

async function busy(btn, fn) {
  if (btn) btn.disabled = true;
  try { return await fn(); }
  catch (e) { toast(e.message); }
  finally { if (btn) btn.disabled = false; }
}

// ---------------------------------------------------------------- navegación
const VIEWS = ["hoy", "meds", "familia", "ajustes", "ayuda"];
const ALL_VIEWS = [...VIEWS, "welcome", "aceptar"];
let helpReturn = "hoy";

function hideAll() {
  for (const v of ALL_VIEWS) $(`#view-${v}`).hidden = true;
}

function go(view) {
  if (!VIEWS.includes(view)) view = "hoy";
  hideAll();
  $(`#view-${view}`).hidden = false;
  for (const b of document.querySelectorAll(".tab")) {
    if (b.dataset.go === view) b.setAttribute("aria-current", "page");
    else b.removeAttribute("aria-current");
  }
  if (location.hash !== `#${view}`) history.replaceState(null, "", `${location.pathname}#${view}`);
  renderViewingBanner(view);
  window.scrollTo(0, 0);
  ({ hoy: loadHoy, meds: loadMeds, familia: renderFamilia, ajustes: renderAjustes, ayuda: () => {} })[view]();
}

document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-go]");
  if (b) go(b.dataset.go);
  const h = e.target.closest("[data-help]");
  if (h) openHelp();
});

function openHelp() {
  helpReturn = state.me ? (location.hash.slice(1) || "hoy") : "welcome";
  if (state.me) go("ayuda");
  else { hideAll(); $("#view-ayuda").hidden = false; window.scrollTo(0, 0); }
}
$("#btn-help-back").addEventListener("click", () => {
  if (helpReturn === "welcome" || !state.me) showWelcome();
  else go(helpReturn === "ayuda" ? "hoy" : helpReturn);
});

const inviteCode = () => params.get("acompanar") || params.get("cuidar");

function showWelcome() {
  hideAll();
  $("#tabs").hidden = true;
  $("#notif-card").hidden = true;
  $("#viewing").hidden = true;
  $("#viewing-banner").hidden = true;
  $("#view-welcome").hidden = false;
  $("#invite-banner").hidden = !inviteCode();
}

// ---------------------------------------------------------------- registro
$("#form-welcome").addEventListener("submit", (e) => {
  e.preventDefault();
  busy(e.submitter, async () => {
    const data = await api("/api/registro", {
      method: "POST",
      body: {
        name: $("#w-name").value.trim(),
        consent: true, // aceptación al pulsar «Empezar» (aviso bajo el botón)
        timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
        invite: inviteCode() || undefined,
      },
    });
    state.token = data.token;
    store.set("rm_token", data.token);
    state.me = data.me;
    cleanUrl();
    if (inviteCode() && data.me.patients.length) toast(`Ahora acompañas a ${data.me.patients[0].name} ❤️`);
    params.delete("acompanar"); params.delete("cuidar"); // ya se aceptó al registrarse
    startApp();
  });
});

function cleanUrl() {
  history.replaceState(null, "", location.pathname + location.hash);
}

// ---------------------------------------------------------------- notificaciones push
const isIOS = /iphone|ipad|ipod/i.test(navigator.userAgent);
const isStandalone = matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;
const pushSupported = "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;

function b64ToUint8(b64) {
  const pad = "=".repeat((4 - (b64.length % 4)) % 4);
  const raw = atob((b64 + pad).replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from(raw, (c) => c.charCodeAt(0));
}

let swRegistration = null;

// navigator.serviceWorker.ready nunca se resuelve si el registro falló: esperamos como mucho 5 s.
async function swReady() {
  if (swRegistration) return swRegistration;
  const timeout = new Promise((_, rej) => setTimeout(() => rej(new Error("sw-timeout")), 5000));
  swRegistration = await Promise.race([navigator.serviceWorker.ready, timeout]);
  return swRegistration;
}

async function currentSubscription() {
  if (!pushSupported) return null;
  const reg = await swReady();
  return reg.pushManager.getSubscription();
}

async function subscribe() {
  const perm = await Notification.requestPermission();
  if (perm !== "granted") {
    throw new Error("Sin permiso no podemos avisarte. Actívalo en los ajustes del navegador.");
  }
  const reg = await swReady().catch(() => {
    throw new Error("Este navegador no pudo preparar los avisos. Prueba con Chrome o Safari.");
  });
  let sub = await reg.pushManager.getSubscription();
  if (!sub) {
    sub = await reg.pushManager.subscribe({
      userVisibleOnly: true,
      applicationServerKey: b64ToUint8(state.me.vapid_public_key),
    });
  }
  await api("/api/push/suscribir", { method: "POST", body: sub.toJSON() });
}

async function refreshNotifCard() {
  const card = $("#notif-card");
  const btn = $("#btn-notif");
  if (isIOS && !isStandalone) {
    card.hidden = false;
    btn.hidden = true;
    $("#notif-text").innerHTML =
      "En iPhone, los avisos solo funcionan si instalas la app: toca <strong>Compartir</strong> " +
      "(el cuadrado con la flecha ⬆️) y luego <strong>Añadir a pantalla de inicio</strong>. " +
      "Después abre RecuerdaDoc desde ese ícono.";
    return;
  }
  if (!pushSupported) {
    card.hidden = false;
    btn.hidden = true;
    $("#notif-text").textContent = "Este navegador no permite notificaciones. Prueba con Chrome, Edge o Safari actualizados.";
    return;
  }
  let sub;
  try {
    sub = await currentSubscription();
  } catch (_) {
    card.hidden = false;
    btn.hidden = true;
    $("#notif-text").textContent = "Este navegador no pudo preparar los avisos. Abre la app en Chrome (Android/ordenador) o Safari (iPhone).";
    return;
  }
  if (Notification.permission === "granted" && sub) {
    card.hidden = true;
    // Reenviamos la suscripción por si el servidor la perdió (es idempotente).
    api("/api/push/suscribir", { method: "POST", body: sub.toJSON() }).catch(() => {});
    return;
  }
  card.hidden = false;
  btn.hidden = false;
  $("#notif-text").textContent = Notification.permission === "denied"
    ? "Bloqueaste las notificaciones. Actívalas en los ajustes del navegador para este sitio y vuelve a intentarlo."
    : "Para recordarte tus tomas necesitamos permiso para enviarte notificaciones.";
}

$("#btn-notif").addEventListener("click", (e) =>
  busy(e.currentTarget, async () => {
    await subscribe();
    await refreshNotifCard();
    const dlg = $("#how-dialog");
    dlg.onclose = () => { if (dlg.returnValue === "guard") go("ajustes"); };
    dlg.returnValue = "";
    dlg.showModal();
  })
);

// ---------------------------------------------------------------- persona que se está viendo
function viewingId() {
  return state.viewing || state.me.id;
}

function viewingQuery() {
  return state.viewing && state.viewing !== state.me.id ? `?patient_id=${state.viewing}` : "";
}

function renderViewing() {
  const box = $("#viewing");
  box.replaceChildren();
  if (!state.me.patients.length) { box.hidden = true; return; }
  const sel = el("select", { "aria-label": "Ver medicamentos de", onchange: (e) => {
    state.viewing = Number(e.target.value);
    go(location.hash.slice(1) || "hoy");
  } },
    el("option", { value: state.me.id }, "Yo"),
    state.me.patients.map((p) => el("option", { value: p.id }, p.name)));
  sel.value = String(viewingId());
  sel.addEventListener("change", () => renderViewingBanner(location.hash.slice(1)));
  box.append(sel);
  box.hidden = false;
}

function renderViewingBanner(view) {
  const name = whoLabel();
  const show = !!name && (view === "hoy" || view === "meds");
  $("#viewing-banner").hidden = !show;
  if (show) $("#viewing-text").innerHTML = `👀 Estás viendo los remedios de <strong></strong>`;
  if (show) $("#viewing-text strong").textContent = name;
}
$("#btn-back-me").addEventListener("click", () => {
  state.viewing = null;
  renderViewing();
  go(location.hash.slice(1) || "hoy");
});

function whoLabel() {
  if (viewingId() === state.me.id) return null;
  return state.me.patients.find((p) => p.id === viewingId())?.name;
}

// ---------------------------------------------------------------- Hoy
const STATUS = {
  taken: "✅ Tomada",
  missed: "No confirmada",
  notified: "💊 Es la hora",
  confirming: "🔔 Confirma",
  pending: "Pendiente",
};

async function loadHoy() {
  const who = whoLabel();
  $("#hoy-title").textContent = who ? `Hoy · ${who}` : "Hoy";
  $("#hoy-date").textContent = new Date().toLocaleDateString("es-CO", { weekday: "long", day: "numeric", month: "long" });
  const data = await api(`/api/hoy${viewingQuery()}`).catch((e) => (toast(e.message), null));
  if (!data) return;
  state.doses = data.doses;
  refreshCalendarBanner();
  $("#guard-banner").hidden = viewingId() !== state.me.id || Guard.complete();
  Guard.wakeLock.acquire();
  const list = $("#dose-list");
  list.replaceChildren(...data.doses.map(renderDose));
  $("#hoy-empty").hidden = data.doses.length > 0;
  if (viewingId() !== state.me.id || $("#dose-dialog").open) return;

  // Abierta desde una notificación: /?dosis=12,13
  const fromLink = (params.get("dosis") || "").split(",").map(Number).filter(Boolean);
  if (fromLink.length) {
    cleanUrl();
    params.delete("dosis");
    const doses = data.doses.filter((d) => fromLink.includes(d.id) && d.status !== "taken");
    if (doses.length) openSlotDialog(doses, doses.some((d) => d.status === "confirming") ? "confirm" : "validate");
    return;
  }
  // Con la app abierta: 1) reconfirmación pendiente → alarma continua; 2) aviso nuevo → suena una vez.
  const slots = groupBySlot(data.doses.filter((d) => d.status === "confirming" || d.status === "notified"));
  const confirming = slots.find((g) => g.some((d) => d.status === "confirming"));
  if (confirming) return openSlotDialog(confirming, "confirm");
  const notice = slots.find((g) => !state.alarmed.has(`notice:${g[0].slot}`));
  if (notice) openSlotDialog(notice, "notice");
}

function groupBySlot(doses) {
  const map = new Map();
  for (const d of doses) map.set(d.slot, [...(map.get(d.slot) || []), d]);
  return [...map.values()];
}

function renderDose(d) {
  const due = d.status === "notified" || d.status === "confirming" || (d.status === "pending" && new Date(d.at) <= new Date());
  return el("li", { class: `dose ${d.status}`, id: `dose-${d.id}` },
    el("div", { class: "time" }, d.time),
    el("div", { class: "name" }, d.name),
    el("div", { class: "notes" }, d.notes || ""),
    el("div", { class: "actions" },
      el("span", { class: `status ${d.status}` }, STATUS[d.status]),
      d.status !== "taken" ? el("button", { class: `btn small ${due || d.status === "missed" ? "primary" : "ghost"}`,
        onclick: (e) => confirmDoses(e.currentTarget, [d]) }, `✅ Tomé ${d.name}`) : null,
      (d.status === "notified" || d.status === "confirming") ? el("button", { class: "btn small ghost",
        onclick: (e) => snoozeDoses(e.currentTarget, [d]) }, "⏰ 10 min") : null,
    ));
}

// Quita de la bandeja las notificaciones de esa hora (en este dispositivo).
async function closeSlotNotifications(doses) {
  try {
    const reg = await swReady();
    for (const tag of new Set(doses.map((d) => d.slot))) {
      for (const n of await reg.getNotifications({ tag })) n.close();
    }
  } catch (_) {}
}

async function confirmDoses(btn, doses) {
  return busy(btn, async () => {
    await api("/api/dosis/confirmar", { method: "POST", body: { ids: doses.map((d) => d.id) } });
    closeSlotNotifications(doses);
    toast(doses.length === 1 ? `✅ ¡Muy bien! Registré ${doses[0].name}` : `✅ ¡Muy bien! Registré ${doses.length} medicamentos`);
    await loadHoy();
  });
}

async function snoozeDoses(btn, doses) {
  return busy(btn, async () => {
    const { minutes } = await api("/api/dosis/posponer", { method: "POST", body: { ids: doses.map((d) => d.id) } });
    closeSlotNotifications(doses);
    toast(`⏰ Te lo recordamos en ${minutes} minutos`);
    await loadHoy();
  });
}

// ---------------------------------------------------------------- aviso y validación
// mode: "notice"  → aviso a la hora (suena una vez). Botones: «Ya la tomé» (pasa a validar) / «Voy a tomarla».
//       "confirm" → reconfirmación: alarma continua hasta marcar qué tomó (o posponer 10 min).
//       "validate"→ marcar qué tomó, sin alarma (la persona ya está atenta).
let slotDoses = [];
let hintTimer;

function openSlotDialog(doses, mode) {
  slotDoses = doses;
  const dlg = $("#dose-dialog");
  state.alarmed.add(`notice:${doses[0].slot}`);
  renderSlotDialog(mode);
  if (!dlg.open) dlg.showModal();
  Alarm.stop();
  if (mode === "confirm") Alarm.start();
  else if (mode === "notice") Alarm.test();
  const hint = $("#dd-sound-hint");
  const updateHint = () => (hint.hidden = mode === "validate" || Alarm.pref("rm_sound", "campanitas") === "off" || !Alarm.audioBlocked);
  clearInterval(hintTimer);
  hintTimer = setInterval(updateHint, 500);
  updateHint();
}

function renderSlotDialog(mode) {
  const many = slotDoses.length > 1;
  $("#dose-dialog").dataset.mode = mode;
  $("#dd-time").textContent = slotDoses[0].time;
  $("#dd-title").textContent = mode === "notice"
    ? (many ? "💊 Es hora de tomar tus medicamentos" : "💊 Es hora de tomar tu medicamento")
    : (many ? "🔔 ¿Cuáles tomaste? Márcalos" : "🔔 ¿Tomaste este medicamento?");
  $("#dd-help").textContent = mode === "notice"
    ? "Tómalo con calma. En unos minutos te pediremos que lo confirmes."
    : "Marca cada medicamento que ya tomaste y pulsa Confirmar.";

  const list = $("#dd-list");
  list.replaceChildren(...slotDoses.map((d) => el("li", {},
    mode === "notice"
      ? el("div", { class: "dd-med" }, el("strong", {}, d.name), d.notes ? el("span", {}, d.notes) : null)
      : el("label", { class: "dd-med check-big" },
          el("input", { type: "checkbox", value: d.id, onchange: updateConfirmButton }),
          el("span", {}, el("strong", {}, d.name), d.notes ? el("span", {}, d.notes) : null)))));
  // Con un solo medicamento lo dejamos marcado: solo falta pulsar Confirmar.
  if (mode !== "notice" && !many) list.querySelector("input").checked = true;

  $("#dd-took").textContent = many ? "✅ Ya las tomé" : "✅ Ya la tomé";
  $("#dd-later").textContent = many ? "👍 Voy a tomarlas" : "👍 Voy a tomarla";
  $("#dd-help").textContent = mode === "notice"
    ? (many ? "Tómalos con calma. En unos minutos te pediremos que confirmes cuáles tomaste." : $("#dd-help").textContent)
    : $("#dd-help").textContent;
  $("#dd-notice-actions").hidden = mode !== "notice";
  $("#dd-confirm-actions").hidden = mode === "notice";
  updateConfirmButton();
}

function updateConfirmButton() {
  const checked = $("#dd-list").querySelectorAll("input:checked").length;
  const btn = $("#dd-confirm");
  btn.disabled = checked === 0;
  btn.textContent = checked > 1 ? `✅ Confirmar los ${checked} que tomé` : "✅ Confirmar que la tomé";
}

function closeSlotDialog() {
  Alarm.stop();
  clearInterval(hintTimer);
  $("#dose-dialog").close();
}

// La reconfirmación no se puede cerrar con «Escape»: solo confirmando o posponiendo.
$("#dose-dialog").addEventListener("cancel", (e) => {
  if ($("#dose-dialog").dataset.mode === "confirm") e.preventDefault();
  else { Alarm.stop(); clearInterval(hintTimer); }
});

$("#dd-took").addEventListener("click", () => { Alarm.stop(); renderSlotDialog("validate"); });
$("#dd-later").addEventListener("click", () => { closeSlotDialog(); toast("👍 Tómalo con calma. Luego te pediremos confirmarlo."); });

$("#dd-confirm").addEventListener("click", (e) => busy(e.currentTarget, async () => {
  const ids = [...$("#dd-list").querySelectorAll("input:checked")].map((i) => Number(i.value));
  const done = slotDoses.filter((d) => ids.includes(d.id));
  const rest = slotDoses.filter((d) => !ids.includes(d.id));
  await api("/api/dosis/confirmar", { method: "POST", body: { ids } });
  toast(done.length === 1 ? `✅ ¡Muy bien! Registré ${done[0].name}` : `✅ ¡Muy bien! Registré ${done.length} medicamentos`);
  if (rest.length && $("#dose-dialog").dataset.mode === "confirm") {
    // Quedan medicamentos sin confirmar: la alarma sigue hasta validarlos todos.
    slotDoses = rest;
    renderSlotDialog("confirm");
  } else {
    closeSlotNotifications(slotDoses);
    closeSlotDialog();
  }
  await loadHoy();
}));

$("#dd-snooze").addEventListener("click", (e) => busy(e.currentTarget, async () => {
  const { minutes } = await api("/api/dosis/posponer", { method: "POST", body: { ids: slotDoses.map((d) => d.id) } });
  closeSlotNotifications(slotDoses);
  closeSlotDialog();
  toast(`⏰ Te lo recordamos en ${minutes} minutos`);
  await loadHoy();
}));

// ---------------------------------------------------------------- Medicamentos
async function loadMeds() {
  const who = whoLabel();
  $("#meds-title").textContent = who ? `Remedios de ${who}` : "Mis remedios";
  const meds = await api(`/api/medicamentos${viewingQuery()}`).catch((e) => (toast(e.message), null));
  if (!meds) return;
  $("#med-list").replaceChildren(...meds.map((m) => el("li", { class: "med" },
    el("div", { class: "name" }, m.name),
    el("div", { class: "meta" }, `🕒 ${m.times_label.join(" · ")}`),
    el("div", { class: "meta" }, m.end_date ? `Hasta el ${new Date(m.end_date + "T12:00").toLocaleDateString("es-CO", { day: "numeric", month: "long" })}` : "Sin fecha de fin"),
    m.notes ? el("div", { class: "meta" }, `ℹ️ ${m.notes}`) : null,
    el("div", { class: "actions" }, el("button", { class: "btn small ghost danger", onclick: (e) => {
      askConfirm(`¿Quitar ${m.name}?`, "Se cancelarán sus próximos avisos.", "Sí, quitar").then((ok) => ok && busy(e.currentTarget, async () => { await api(`/api/medicamentos/${m.id}`, { method: "DELETE" }); toast("Medicamento quitado"); loadMeds(); askCalendarUpdate(); }));
    } }, "Quitar")))));
  $("#meds-empty").hidden = meds.length > 0;
  updateCalendarCard(meds);
}

// ---------------------------------------------------------------- calendario del teléfono (el "seguro")
// El servidor sabe qué versión de los medicamentos quedó en el calendario: ok · stale · none · empty.
async function calendarStatus() {
  try { return (await api(`/api/calendario/estado${viewingQuery()}`)).status; } catch (_) { return "empty"; }
}

async function updateCalendarCard(meds) {
  const status = await calendarStatus();
  $("#cal-card").hidden = meds.length === 0;
  $("#cal-stale").hidden = status !== "stale";
  $("#cal-ok").hidden = status !== "ok";
  $("#btn-cal").textContent = { none: "Activar el respaldo: agregar al calendario", stale: "Actualizar mi calendario", ok: "Volver a agregar al calendario" }[status] || "Agregar a mi calendario";
  $("#btn-cal").className = `btn ${status === "ok" ? "ghost" : "primary"}`;
}

async function refreshCalendarBanner() {
  const status = await calendarStatus();
  const b = $("#cal-banner");
  b.hidden = !(status === "none" || status === "stale");
  $("#cal-banner-text").textContent = status === "stale"
    ? "⚠️ Tus medicamentos cambiaron: actualiza el calendario del teléfono para que el respaldo siga activo."
    : "📅 Activa el respaldo: agrega tus remedios al calendario del teléfono. Así suena aunque no haya internet.";
}

async function downloadCalendar() {
  const { url } = await api(`/api/calendario${viewingQuery()}`, { method: "POST" });
  // iPhone abre directamente la hoja «Añadir al calendario»; Android descarga el archivo.
  location.href = url;
  if (/android/i.test(navigator.userAgent)) setTimeout(() => $("#android-cal-dialog").showModal(), 800);
  else if (!isIOS) toast("Se descargó recuerdadoc.ics: ábrelo con tu calendario");
  setTimeout(() => { if (!$("#view-meds").hidden) loadMeds(); refreshCalendarBanner(); }, 1500);
}

$("#btn-cal").addEventListener("click", (e) => busy(e.currentTarget, downloadCalendar));
$("#cal-banner-btn").addEventListener("click", (e) => busy(e.currentTarget, downloadCalendar));

// Tras cualquier cambio de medicamentos, pedimos actualizar el seguro en ese momento.
function askCalendarUpdate() {
  const dlg = $("#cal-dialog");
  dlg.onclose = () => {
    if (dlg.returnValue === "update") busy(null, downloadCalendar);
  };
  dlg.returnValue = "";
  dlg.showModal();
}

// ---------------------------------------------------------------- formulario fácil
// La persona dice a qué hora es la primera toma y cuántas veces al día: la app reparte el día.
const form = { n: null, days: undefined, manual: false };

function computeTimes(first, n) {
  const [h, m] = first.split(":").map(Number);
  const start = h * 60 + m;
  const step = (24 * 60) / n;
  return Array.from({ length: n }, (_, i) => {
    const t = Math.round(start + i * step) % (24 * 60);
    return `${String(Math.floor(t / 60)).padStart(2, "0")}:${String(t % 60).padStart(2, "0")}`;
  });
}

function fmt12(hhmm) {
  const [h, m] = hhmm.split(":").map(Number);
  return `${h % 12 || 12}:${String(m).padStart(2, "0")} ${h < 12 ? "am" : "pm"}`;
}

function currentTimes() {
  if (form.manual) return [...document.querySelectorAll("#times input")].map((i) => i.value).filter(Boolean);
  return form.n ? computeTimes($("#m-first").value || "08:00", form.n) : [];
}

function renderSchedule() {
  const times = currentTimes();
  $("#m-schedule").hidden = !times.length;
  $("#m-preview").replaceChildren(...[...new Set(times)].sort().map((t) => el("span", { class: "time-chip" }, `🕒 ${fmt12(t)}`)));
}

function addTimeInput(value) {
  const input = el("input", { type: "time", value, required: true, "aria-label": "Hora de la toma", oninput: renderSchedule });
  const item = el("div", { class: "time-item" }, input,
    el("button", { type: "button", class: "btn ghost", "aria-label": "Quitar esta hora", onclick: () => {
      if ($("#times").children.length > 1) { item.remove(); renderSchedule(); }
    } }, "✕"));
  $("#times").append(item);
}

function pick(groupSel, btn) {
  for (const c of document.querySelectorAll(`${groupSel} .choice`)) c.setAttribute("aria-pressed", String(c === btn));
}

$("#m-freq").addEventListener("click", (e) => {
  const b = e.target.closest(".choice");
  if (!b) return;
  pick("#m-freq", b);
  form.n = Number(b.dataset.n);
  form.manual = false;
  $("#times").hidden = true;
  renderSchedule();
});
$("#m-first").addEventListener("input", () => { if (!form.manual) renderSchedule(); });

$("#btn-edit-times").addEventListener("click", () => {
  const times = currentTimes();
  $("#times").replaceChildren();
  times.forEach(addTimeInput);
  $("#times").append(el("button", { type: "button", class: "btn ghost", onclick: (e) => { e.currentTarget.before(addTimeInputEl("12:00")); renderSchedule(); } }, "+ Otra hora"));
  form.manual = true;
  $("#times").hidden = false;
});
function addTimeInputEl(value) {
  addTimeInput(value);
  return $("#times").lastElementChild;
}

$("#m-dur").addEventListener("click", (e) => {
  const b = e.target.closest(".choice");
  if (!b) return;
  pick("#m-dur", b);
  form.days = b.dataset.days;
  $("#m-custom").hidden = form.days !== "custom";
  if (form.days === "custom") $("#m-custom-days").focus();
});

$("#note-chips").addEventListener("click", (e) => {
  const b = e.target.closest(".chip");
  if (!b) return;
  const on = b.getAttribute("aria-pressed") !== "true";
  b.setAttribute("aria-pressed", String(on));
});

function selectedNotes() {
  const chips = [...document.querySelectorAll("#note-chips .chip[aria-pressed='true']")].map((c) => c.dataset.note);
  const extra = $("#m-notes").value.trim();
  return [...chips, extra].filter(Boolean).join(" · ");
}

$("#btn-add").addEventListener("click", () => {
  const f = $("#form-med");
  f.reset();
  Object.assign(form, { n: null, days: undefined, manual: false });
  for (const c of f.querySelectorAll("[aria-pressed]")) c.setAttribute("aria-pressed", "false");
  $("#times").replaceChildren();
  $("#times").hidden = true;
  $("#m-custom").hidden = true;
  renderSchedule();
  f.hidden = false;
  $("#btn-add").hidden = true;
  $("#m-name").focus();
});
$("#btn-cancel").addEventListener("click", () => { $("#form-med").hidden = true; $("#btn-add").hidden = false; });

$("#form-med").addEventListener("submit", (e) => {
  e.preventDefault();
  busy(e.submitter, async () => {
    const times = [...new Set(currentTimes())];
    if (!times.length) throw new Error("Elige cuántas veces al día (paso 3)");
    if (form.days === undefined) throw new Error("Elige por cuánto tiempo (paso 4)");
    let days = form.days === "" ? null : Number(form.days);
    if (form.days === "custom") {
      days = Number($("#m-custom-days").value);
      if (!days || days < 1) throw new Error("Escribe cuántos días");
    }
    const res = await api("/api/medicamentos", {
      method: "POST",
      body: { name: $("#m-name").value.trim(), notes: selectedNotes(), times, days, patient_id: viewingId() },
    });
    $("#form-med").hidden = true;
    $("#btn-add").hidden = false;
    toast(res.next ? `✅ Guardado. Próximo aviso: ${res.next}` : "✅ Guardado");
    await loadMeds();
    const p = state.me.patients.find((x) => x.id === viewingId());
    if (p && p.needs_accept) {
      // Perfil preparado para un familiar: el calendario lo agregará en su propio teléfono al aceptar.
      toast(`✅ Guardado. Cuando termines, envíale su enlace a ${p.name} desde Familia.`);
    } else {
      askCalendarUpdate();
    }
  });
});

// ---------------------------------------------------------------- Familia
function askConfirm(title, text, yes) {
  return new Promise((resolve) => {
    const dlg = $("#confirm-dialog");
    $("#cf-title").textContent = title;
    $("#cf-text").textContent = text;
    $("#cf-yes").textContent = yes;
    dlg.onclose = () => resolve(dlg.returnValue === "yes");
    dlg.returnValue = "";
    dlg.showModal();
  });
}

function shareLink({ title, text, url, message }) {
  $("#sh-title").textContent = title;
  $("#sh-text").textContent = text;
  $("#sh-url").value = url;
  $("#sh-wa").href = `https://wa.me/?text=${encodeURIComponent(`${message} ${url}`)}`;
  $("#sh-share").hidden = !navigator.share;
  $("#sh-share").onclick = async () => { try { await navigator.share({ title: "RecuerdaDoc", text: message, url }); } catch (_) {} };
  $("#sh-copy").onclick = async () => {
    try { await navigator.clipboard.writeText(url); toast("📋 Enlace copiado"); }
    catch (_) { $("#sh-url").select(); toast("Selecciona y copia el enlace"); }
  };
  $("#share-dialog").showModal();
}

function todayLine(t) {
  if (!t.total) return "Hoy no tiene tomas.";
  const parts = [`✅ ${t.taken} de ${t.total} tomadas hoy`];
  if (t.waiting) parts.push(`🔔 ${t.waiting} esperando confirmación`);
  if (t.missed) parts.push(`⚠️ ${t.missed} sin confirmar`);
  return parts.join(" · ");
}

async function renderFamilia() {
  await reloadMe().catch(() => {});
  renderViewing();
  const me = state.me;
  $("#patient-list").replaceChildren(...me.patients.map((p) => el("li", { class: `person-card ${p.today.missed ? "alert" : ""}` },
    el("div", { class: "person-head" }, el("strong", {}, `👤 ${p.name}`),
      p.needs_accept ? el("span", { class: "status notified" }, "⏳ Falta que acepte") : null),
    el("p", { class: "muted" }, p.needs_accept ? "Ya puedes cargar sus remedios. Después envíale su enlace." : todayLine(p.today)),
    el("div", { class: "person-actions" },
      el("button", { class: "btn primary", onclick: () => { state.viewing = p.id; renderViewing(); go(p.needs_accept ? "meds" : "hoy"); } },
        p.needs_accept ? "💊 Cargar sus remedios" : "👀 Ver sus tomas"),
      p.needs_accept ? el("button", { class: "btn primary", onclick: (e) => sendPatientLink(e.currentTarget, p) }, `📲 Enviar su enlace a ${p.name}`) : null,
      el("button", { class: "btn ghost", onclick: (e) => inviteFamily(e.currentTarget, p) }, "👥 Invitar a otro familiar"),
      el("button", { class: "btn link danger-text", onclick: async (e) => {
        if (!(await askConfirm(`¿Dejar de acompañar a ${p.name}?`, "Ya no verás sus tomas ni recibirás sus alertas.", "Sí, dejar de acompañar"))) return;
        busy(e.currentTarget, async () => { await api(`/api/acompanar/${p.id}`, { method: "DELETE" }); state.viewing = null; renderFamilia(); });
      } }, "Dejar de acompañar")))));
  if (!me.patients.length) $("#patient-list").replaceChildren(el("li", { class: "muted" }, "Todavía no acompañas a nadie."));

  $("#cg-list").replaceChildren(...(me.caregivers.length ? me.caregivers.map((c) => el("li", { class: "patient-item" },
    el("span", {}, `👥 ${c.name}`),
    el("button", { class: "btn small ghost danger", onclick: async (e) => {
      if (!(await askConfirm(`¿Quitar a ${c.name}?`, "Dejará de ver tus tomas y de recibir tus alertas.", "Sí, quitar"))) return;
      busy(e.currentTarget, async () => { await api(`/api/cuidador/${c.id}`, { method: "DELETE" }); renderFamilia(); });
    } }, "Quitar"))) : [el("li", { class: "muted" }, "Nadie te acompaña todavía.")]));
}

async function sendPatientLink(btn, p) {
  return busy(btn, async () => {
    const { url } = await api(`/api/acompanar/${p.id}/enlace`, { method: "POST" });
    shareLink({
      title: `📲 Enlace para ${p.name}`,
      text: `Envíaselo a ${p.name}. Al abrirlo en su celular verá sus remedios listos y solo tendrá que pulsar «Sí, empezar». Es personal: no lo compartas con nadie más.`,
      url,
      message: `Hola ${p.name} 👋 Te preparé tus recordatorios de remedios en RecuerdaDoc. Abre este enlace en tu celular y pulsa «Sí, empezar»:`,
    });
  });
}

async function inviteFamily(btn, p) {
  return busy(btn, async () => {
    const q = p ? `?patient_id=${p.id}` : "";
    const inv = await api(`/api/invitacion${q}`, { method: "POST" });
    const forMe = !p;
    shareLink({
      title: forMe ? "👥 Invita a tu familia" : `👥 Familiares de ${inv.patient}`,
      text: `Sirve para varios familiares durante ${inv.days} días: puedes enviarlo al grupo de WhatsApp de la familia. Cada uno escribe su nombre y empieza a recibir los avisos.`,
      url: inv.url,
      message: forMe
        ? "Hola familia ❤️ Uso RecuerdaDoc para mis remedios. Si alguna vez no confirmo una toma, les llegará un aviso. Entren aquí:"
        : `Hola familia ❤️ Estoy acompañando los remedios de ${inv.patient} con RecuerdaDoc. Entren aquí para recibir sus avisos también:`,
    });
  });
}

$("#btn-invite").addEventListener("click", (e) => inviteFamily(e.currentTarget, null));
$("#btn-add-patient").addEventListener("click", () => { $("#form-patient").hidden = false; $("#btn-add-patient").hidden = true; $("#p-name").focus(); });
$("#btn-cancel-patient").addEventListener("click", () => { $("#form-patient").hidden = true; $("#btn-add-patient").hidden = false; });
$("#form-patient").addEventListener("submit", (e) => {
  e.preventDefault();
  busy(e.submitter, async () => {
    const p = await api("/api/acompanar", { method: "POST", body: { name: $("#p-name").value.trim(), timezone: Intl.DateTimeFormat().resolvedOptions().timeZone } });
    $("#form-patient").reset();
    $("#form-patient").hidden = true;
    $("#btn-add-patient").hidden = false;
    await reloadMe();
    state.viewing = p.id;
    renderViewing();
    go("meds");
    toast(`Ahora agrega los remedios de ${p.name}`);
    $("#btn-add").click();
  });
});

// ---------------------------------------------------------------- Ajustes
function renderAjustes() {
  Guard.render($("#guard-steps"), $("#guard-progress"));
  $("#wake-card").hidden = !Guard.wakeLock.supported;
  $("#s-wake").checked = Guard.wakeLock.enabled;
  updateWakeStatus();
  $("#s-name").value = state.me.name;
  $("#s-paused").checked = state.me.paused;
  $("#s-sound").value = Alarm.pref("rm_sound", "campanitas");
  $("#s-vibrate").checked = Alarm.pref("rm_vibrate", "1") === "1";
  $("#s-vibrate-row").hidden = !Alarm.canVibrate; // iPhone no permite vibrar desde la web
  $("#s-devices").textContent = state.me.devices
    ? `Avisos activos en ${state.me.devices} dispositivo(s).`
    : "Aún no hay ningún dispositivo recibiendo avisos.";
}

$("#form-settings").addEventListener("submit", (e) => {
  e.preventDefault();
  busy(e.submitter, async () => {
    state.me = await api("/api/yo", { method: "PATCH", body: { name: $("#s-name").value.trim(), paused: $("#s-paused").checked } });
    toast(state.me.paused ? "⏸️ Recordatorios en pausa" : "Guardado");
  });
});

$("#s-sound").addEventListener("change", (e) => { Alarm.setPref("rm_sound", e.target.value); Alarm.test(); });
$("#s-vibrate").addEventListener("change", (e) => Alarm.setPref("rm_vibrate", e.target.checked ? "1" : "0"));
$("#btn-sound-test").addEventListener("click", () => Alarm.test());

// ---------------------------------------------------------------- asegurar avisos y modo alarma
function updateWakeStatus() {
  const on = Guard.wakeLock.active;
  $("#wake-status").textContent = Guard.wakeLock.enabled
    ? (on ? "🔆 Activo: la pantalla no se apagará mientras la app esté abierta."
      : Guard.wakeLock.denied ? "⚠️ Este navegador no permite mantener la pantalla encendida. Prueba con Chrome o Safari."
      : "Se activará al volver a la app.")
    : "";
  $("#wake-pill").hidden = !on;
}
Guard.wakeLock.onChange(updateWakeStatus);
$("#s-wake").addEventListener("change", async (e) => {
  await Guard.wakeLock.set(e.target.checked);
  updateWakeStatus();
  if (e.target.checked && !Guard.wakeLock.active) toast("Este navegador no permitió mantener la pantalla encendida");
});
$("#btn-test-2").addEventListener("click", (e) => $("#btn-test").click());

$("#btn-test").addEventListener("click", (e) => busy(e.currentTarget, async () => {
  const { delivered } = await api("/api/push/prueba", { method: "POST" });
  toast(delivered ? "Aviso enviado. Debería llegarte en unos segundos." : "No hay dispositivos con avisos activos.");
}));

$("#btn-resub").addEventListener("click", (e) => busy(e.currentTarget, async () => {
  if (!pushSupported) throw new Error("Este navegador no permite notificaciones.");
  await subscribe();
  await reloadMe();
  renderAjustes();
  toast("✅ Avisos activados en este dispositivo");
}));

$("#btn-delete").addEventListener("click", async (e) => {
  if (!(await askConfirm("¿Borrar todos tus datos?", "Se borrarán tus remedios, horarios e historial, y tu familia dejará de recibir tus avisos. No se puede deshacer.", "Sí, borrar todo"))) return;
  busy(e.currentTarget, async () => {
    await api("/api/yo", { method: "DELETE" });
    const sub = await currentSubscription().catch(() => null);
    if (sub) await sub.unsubscribe().catch(() => {});
    store.del("rm_token");
    state.token = null;
    toast("Datos borrados");
    showWelcome();
  });
});

// ---------------------------------------------------------------- arranque
async function reloadMe() {
  state.me = await api("/api/yo");
}

async function startApp() {
  $("#view-welcome").hidden = true;
  $("#tabs").hidden = false;
  const invite = inviteCode();
  if (invite) {
    try {
      const { patient } = await api("/api/invitacion/aceptar", { method: "POST", body: { code: invite } });
      toast(`Ahora acompañas a ${patient.name} ❤️`);
      await reloadMe();
    } catch (e) { toast(e.message); }
    params.delete("acompanar"); params.delete("cuidar");
    cleanUrl();
  }
  renderViewing();
  refreshNotifCard().catch(() => {});
  go(location.hash.slice(1) || "hoy");
}

async function boot() {
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch((e) => console.warn("Service worker no registrado:", e));
    navigator.serviceWorker.addEventListener("message", (e) => {
      if (e.data?.type === "refresh" && !$("#view-hoy").hidden) loadHoy();
    });
  }
  // Enlace de acceso creado desde el panel de administración: /?acceso=TOKEN
  const access = params.get("acceso");
  if (access) {
    state.token = access;
    store.set("rm_token", access);
    params.delete("acceso");
    cleanUrl(); // que el token no quede en el historial ni en la barra de direcciones
  }
  if (!state.token) { showWelcome(); return; }
  try {
    await reloadMe();
  } catch (_) { return; }
  if (state.me.needs_accept) return showAccept();
  startApp();
}

// Perfil preparado por un familiar: la persona solo revisa y acepta.
async function showAccept() {
  hideAll();
  $("#tabs").hidden = true;
  $("#view-aceptar").hidden = false;
  $("#acc-title").textContent = `Hola, ${state.me.name} 👋`;
  $("#acc-lead").textContent = state.me.prepared_by
    ? `${state.me.prepared_by} preparó tus recordatorios. Revísalos y pulsa «Sí, empezar».`
    : "Ya están listos tus recordatorios. Revísalos y pulsa «Sí, empezar».";
  const meds = await api("/api/medicamentos").catch(() => []);
  $("#acc-meds").replaceChildren(...(meds.length ? meds.map((m) => el("li", {},
    el("strong", {}, `💊 ${m.name}`), el("span", {}, `🕒 ${m.times_label.join(" · ")}`), m.notes ? el("span", {}, `ℹ️ ${m.notes}`) : null))
    : [el("li", { class: "muted" }, "Todavía no hay remedios cargados.")]));
}

$("#btn-accept").addEventListener("click", (e) => busy(e.currentTarget, async () => {
  const data = await api("/api/yo/aceptar", { method: "POST" });
  state.token = data.token;
  store.set("rm_token", data.token);
  state.me = data.me;
  toast("✅ ¡Listo! Ahora activa los avisos");
  startApp();
}));

window.addEventListener("hashchange", () => { if (state.me) go(location.hash.slice(1)); });

// Actualiza "Hoy" cada minuto y al volver a la app.
setInterval(() => { if (state.me && !$("#view-hoy").hidden) loadHoy(); }, 30000);
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible" && state.me && !$("#view-hoy").hidden) loadHoy();
});

boot();
