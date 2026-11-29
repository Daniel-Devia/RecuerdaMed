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
const VIEWS = ["hoy", "meds", "cuidar", "ajustes"];

function go(view) {
  if (!VIEWS.includes(view)) view = "hoy";
  for (const v of VIEWS) $(`#view-${v}`).hidden = v !== view;
  for (const b of document.querySelectorAll(".tab")) {
    if (b.dataset.go === view) b.setAttribute("aria-current", "page");
    else b.removeAttribute("aria-current");
  }
  if (location.hash !== `#${view}`) history.replaceState(null, "", `${location.pathname}#${view}`);
  ({ hoy: loadHoy, meds: loadMeds, cuidar: renderCuidar, ajustes: renderAjustes })[view]();
}

document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-go]");
  if (b) go(b.dataset.go);
});

function showWelcome() {
  for (const v of VIEWS) $(`#view-${v}`).hidden = true;
  $("#tabs").hidden = true;
  $("#notif-card").hidden = true;
  $("#viewing").hidden = true;
  $("#view-welcome").hidden = false;
  $("#invite-banner").hidden = !params.get("cuidar");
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
        invite: params.get("cuidar") || undefined,
      },
    });
    state.token = data.token;
    store.set("rm_token", data.token);
    state.me = data.me;
    cleanUrl();
    if (params.get("cuidar") && data.me.patients.length) toast(`Ahora cuidas a ${data.me.patients[0].name}`);
    params.delete("cuidar"); // ya se aceptó al registrarse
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
      "Después abre RecuerdaMed desde ese ícono.";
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
    toast("✅ Avisos activados. Ahora revisa «Asegura tus avisos» en Ajustes");
    await refreshNotifCard();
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
  box.append(sel);
  box.hidden = false;
}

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
  const meds = await api(`/api/medicamentos${viewingQuery()}`).catch((e) => (toast(e.message), null));
  if (!meds) return;
  $("#med-list").replaceChildren(...meds.map((m) => el("li", { class: "med" },
    el("div", { class: "name" }, m.name),
    el("div", { class: "meta" }, `🕒 ${m.times_label.join(" · ")}`),
    el("div", { class: "meta" }, m.end_date ? `Hasta el ${new Date(m.end_date + "T12:00").toLocaleDateString("es-CO", { day: "numeric", month: "long" })}` : "Sin fecha de fin"),
    m.notes ? el("div", { class: "meta" }, `ℹ️ ${m.notes}`) : null,
    el("div", { class: "actions" }, el("button", { class: "btn small ghost danger", onclick: (e) => {
      if (!confirm(`¿Quitar ${m.name}? Se cancelarán sus próximos avisos.`)) return;
      busy(e.currentTarget, async () => { await api(`/api/medicamentos/${m.id}`, { method: "DELETE" }); toast("Medicamento quitado"); loadMeds(); askCalendarUpdate(); });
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
  $("#btn-cal").textContent = { none: "Activar el seguro: agregar al calendario", stale: "Actualizar mi calendario", ok: "Volver a agregar al calendario" }[status] || "Agregar a mi calendario";
  $("#btn-cal").className = `btn ${status === "ok" ? "ghost" : "primary"}`;
}

async function refreshCalendarBanner() {
  const status = await calendarStatus();
  const b = $("#cal-banner");
  b.hidden = !(status === "none" || status === "stale");
  $("#cal-banner-text").textContent = status === "stale"
    ? "⚠️ Tus medicamentos cambiaron: actualiza el calendario del teléfono para que el seguro siga activo."
    : "🛟 Activa el seguro: agrega tus medicamentos al calendario del teléfono. Así suena aunque no haya internet.";
}

async function downloadCalendar() {
  const { url } = await api(`/api/calendario${viewingQuery()}`, { method: "POST" });
  if (!isIOS) toast("Se descargó recuerdamed.ics: ábrelo con tu app de Calendario");
  // iPhone abre directamente la hoja «Añadir al calendario»; Android descarga el archivo.
  location.href = url;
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

function addTimeInput(value = "08:00") {
  const input = el("input", { type: "time", value, required: true, "aria-label": "Hora de la toma" });
  const item = el("div", { class: "time-item" }, input,
    el("button", { type: "button", class: "btn ghost", "aria-label": "Quitar esta hora", onclick: () => {
      if ($("#times").children.length > 1) item.remove();
    } }, "✕"));
  $("#times").append(item);
}

function setTimes(list) {
  $("#times").replaceChildren();
  list.forEach((t) => addTimeInput(t));
}

$("#presets").addEventListener("click", (e) => {
  const chip = e.target.closest(".chip");
  if (!chip) return;
  for (const c of document.querySelectorAll("#presets .chip")) c.setAttribute("aria-pressed", String(c === chip));
  setTimes(chip.dataset.times.split(","));
});

$("#btn-time").addEventListener("click", () => addTimeInput("12:00"));
$("#btn-add").addEventListener("click", () => {
  const f = $("#form-med");
  f.reset();
  for (const c of document.querySelectorAll("#presets .chip")) c.setAttribute("aria-pressed", "false");
  setTimes(["08:00"]);
  f.hidden = false;
  $("#m-name").focus();
});
$("#btn-cancel").addEventListener("click", () => ($("#form-med").hidden = true));

$("#form-med").addEventListener("submit", (e) => {
  e.preventDefault();
  busy(e.submitter, async () => {
    const times = [...document.querySelectorAll("#times input")].map((i) => i.value).filter(Boolean);
    const days = $("#m-days").value;
    const res = await api("/api/medicamentos", {
      method: "POST",
      body: {
        name: $("#m-name").value.trim(),
        notes: $("#m-notes").value.trim(),
        times,
        days: days ? Number(days) : null,
        patient_id: viewingId(),
      },
    });
    $("#form-med").hidden = true;
    toast(res.next ? `Guardado. Próximo aviso: ${res.next}` : "Guardado");
    loadMeds();
    askCalendarUpdate();
  });
});

// ---------------------------------------------------------------- Cuidador
function renderCuidar() {
  const me = state.me;
  $("#cg-status").textContent = me.caregiver ? `👥 ${me.caregiver.name} recibe tus alertas.` : "Todavía no tienes un cuidador.";
  $("#btn-remove-cg").hidden = !me.caregiver;
  $("#btn-invite").textContent = me.caregiver ? "Cambiar de cuidador" : "Invitar a un familiar";
  $("#patient-list").replaceChildren(...me.patients.map((p) => el("li", { class: "patient-item" },
    el("span", {}, `👤 ${p.name}`),
    el("button", { class: "btn small ghost", onclick: () => { state.viewing = p.id; renderViewing(); go("hoy"); } }, "Ver sus tomas"))));
  $("#patients-empty").hidden = me.patients.length > 0;
}

$("#btn-invite").addEventListener("click", (e) => busy(e.currentTarget, async () => {
  const { url } = await api("/api/invitacion", { method: "POST" });
  $("#invite-url").value = url;
  const text = `Hola, quiero que seas mi cuidador en RecuerdaMed. Si olvido tomar mi medicamento, te llegará un aviso. Abre este enlace: ${url}`;
  $("#btn-wa").href = `https://wa.me/?text=${encodeURIComponent(text)}`;
  $("#btn-share").onclick = async () => {
    if (navigator.share) { try { await navigator.share({ title: "RecuerdaMed", text }); } catch (_) {} }
    else { await navigator.clipboard.writeText(url).catch(() => {}); toast("Enlace copiado"); }
  };
  $("#invite-box").hidden = false;
}));

$("#btn-remove-cg").addEventListener("click", (e) => {
  if (!confirm("¿Quitar a tu cuidador? Dejará de recibir tus alertas.")) return;
  busy(e.currentTarget, async () => { await api("/api/cuidador", { method: "DELETE" }); await reloadMe(); renderCuidar(); });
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

$("#btn-delete").addEventListener("click", (e) => {
  if (!confirm("¿Borrar todos tus datos? No se puede deshacer.")) return;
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
  const invite = params.get("cuidar");
  if (invite) {
    try {
      const { patient } = await api("/api/invitacion/aceptar", { method: "POST", body: { code: invite } });
      toast(`Ahora cuidas a ${patient.name}`);
      await reloadMe();
    } catch (e) { toast(e.message); }
    params.delete("cuidar");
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
  startApp();
}

window.addEventListener("hashchange", () => { if (state.me) go(location.hash.slice(1)); });

// Actualiza "Hoy" cada minuto y al volver a la app.
setInterval(() => { if (state.me && !$("#view-hoy").hidden) loadHoy(); }, 30000);
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible" && state.me && !$("#view-hoy").hidden) loadHoy();
});

boot();
