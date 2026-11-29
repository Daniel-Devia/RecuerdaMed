"use strict";

const $ = (s) => document.querySelector(s);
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

const state = { key: store.get("rm_admin"), users: [], current: null };

async function api(path, { method = "GET", body } = {}) {
  const res = await fetch(`/api/admin${path}`, {
    method,
    headers: { "Content-Type": "application/json", "X-Admin-Key": state.key || "" },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (res.status === 401) {
    store.del("rm_admin");
    state.key = null;
    show("login");
    throw new Error("Clave incorrecta");
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const d = Array.isArray(data.detail) ? data.detail[0].msg : data.detail;
    throw new Error(d || "Algo salió mal");
  }
  return data;
}

async function busy(btn, fn) {
  if (btn) btn.disabled = true;
  try { return await fn(); } catch (e) { toast(e.message); } finally { if (btn) btn.disabled = false; }
}

function show(view) {
  for (const v of ["login", "list", "user"]) $(`#v-${v}`).hidden = v !== view;
  $("#btn-logout").hidden = view === "login";
}

const STATUS = { taken: ["✅ Tomada", "good"], missed: ["No confirmada", "bad"], notified: ["💊 Avisada", "mid"], confirming: ["🔔 Reconfirmando", "bad"], pending: ["Pendiente", ""] };

function adherencePill(a) {
  if (a.pct === null) return el("span", { class: "pill" }, "Sin datos");
  const cls = a.pct >= 90 ? "good" : a.pct >= 70 ? "mid" : "bad";
  return el("span", { class: `pill ${cls}`, title: `${a.taken} tomadas · ${a.missed} no confirmadas` }, `${a.pct}%`);
}

function caregiverOptions(select, excludeId, selectedId) {
  select.replaceChildren(el("option", { value: "" }, "— Sin familiar —"),
    ...state.users.filter((u) => u.id !== excludeId).map((u) => el("option", { value: u.id }, u.name)));
  select.value = selectedId ? String(selectedId) : "";
}

// ---------------------------------------------------------------- acceso
$("#f-login").addEventListener("submit", (e) => {
  e.preventDefault();
  state.key = $("#l-key").value.trim();
  busy(e.submitter, async () => {
    await loadList();
    store.set("rm_admin", state.key);
  });
});

$("#btn-logout").addEventListener("click", () => {
  store.del("rm_admin");
  state.key = null;
  $("#l-key").value = "";
  show("login");
});

// ---------------------------------------------------------------- lista
const CAL = { ok: ["🛟 Al día", "good"], stale: ["Desactualizado", "mid"], none: ["No agregado", "bad"], empty: ["—", ""] };

async function loadSystem() {
  const s = await api("/estado").catch(() => null);
  const box = $("#sys");
  if (!s) { box.hidden = true; return; }
  box.hidden = false;
  if (s.ok) {
    box.className = "banner ok";
    box.textContent = `✅ Recordatorios funcionando · última revisión hace ${s.minutes_since_last_tick} min`;
  } else {
    box.className = "banner bad";
    box.textContent = s.last_tick
      ? `🚨 Los recordatorios llevan ${Math.round(s.minutes_since_last_tick)} min sin revisarse. Revisa el reloj de Supabase o el servidor. El calendario de los teléfonos sigue avisando.`
      : "🚨 Los recordatorios aún no se han revisado nunca. Revisa la configuración del reloj (Supabase pg_cron).";
  }
}

async function loadList() {
  state.users = await api("/usuarios");
  loadSystem();
  show("list");
  const users = state.users;
  $("#s-total").textContent = users.length;
  $("#s-push").textContent = users.filter((u) => u.devices > 0).length;
  const taken = users.reduce((a, u) => a + u.adherence_7d.taken, 0);
  const total = taken + users.reduce((a, u) => a + u.adherence_7d.missed, 0);
  $("#s-adh").textContent = total ? `${Math.round((100 * taken) / total)}%` : "–";
  $("#empty").hidden = users.length > 0;
  $("#t-users").replaceChildren(...users.map((u) => el("tr", { class: "clickable", onclick: () => openUser(u.id) },
    el("td", {}, el("strong", {}, u.name), u.paused ? el("span", { class: "pill mid", style: "margin-left:8px" }, "En pausa") : null,
      u.patients.length ? el("div", { class: "muted", style: "font-size:14px" }, `Acompaña a: ${u.patients.join(", ")}`) : null,
      u.needs_accept ? el("div", { class: "muted", style: "font-size:14px" }, "⏳ Perfil preparado, sin aceptar") : null),
    el("td", { class: "num" }, String(u.active_meds)),
    el("td", {}, u.devices ? el("span", { class: "pill good" }, `${u.devices} disp.`) : el("span", { class: "pill bad" }, "Sin activar")),
    el("td", {}, u.caregivers.length ? u.caregivers.map((c) => c.name).join(", ") : el("span", { class: "muted" }, "—")),
    el("td", {}, el("span", { class: `pill ${CAL[u.calendar][1]}` }, CAL[u.calendar][0])),
    el("td", {}, adherencePill(u.adherence_7d)),
    el("td", {}, el("button", { class: "btn small ghost" }, "Ver")))));
}

$("#btn-new").addEventListener("click", () => {
  $("#f-new").reset();
  caregiverOptions($("#n-cg"), null, null);
  $("#f-new").hidden = false;
  $("#n-name").focus();
});
$("#btn-new-cancel").addEventListener("click", () => ($("#f-new").hidden = true));

$("#f-new").addEventListener("submit", (e) => {
  e.preventDefault();
  busy(e.submitter, async () => {
    const cg = $("#n-cg").value;
    const res = await api("/usuarios", {
      method: "POST",
      body: { name: $("#n-name").value.trim(), consent: true, caregiver_id: cg ? Number(cg) : null,
              timezone: Intl.DateTimeFormat().resolvedOptions().timeZone },
    });
    $("#f-new").hidden = true;
    showAccess(res.user.name, res.access_url);
    await loadList();
  });
});

function showAccess(name, url) {
  $("#ab-name").textContent = name;
  $("#ab-url").value = url;
  const text = `Hola ${name}, este es tu acceso a RecuerdaDoc para recibir los recordatorios de tus medicamentos. Ábrelo en tu celular: ${url}`;
  $("#ab-wa").href = `https://wa.me/?text=${encodeURIComponent(text)}`;
  $("#access-box").hidden = false;
  $("#access-box").scrollIntoView({ behavior: "smooth", block: "center" });
}
$("#ab-copy").addEventListener("click", async () => {
  try { await navigator.clipboard.writeText($("#ab-url").value); toast("Enlace copiado"); }
  catch (_) { $("#ab-url").select(); toast("Selecciona y copia el enlace"); }
});
$("#ab-close").addEventListener("click", () => { $("#access-box").hidden = true; $("#ab-url").value = ""; });

// ---------------------------------------------------------------- ficha
async function openUser(id) {
  const u = await api(`/usuarios/${id}`).catch((e) => (toast(e.message), null));
  if (!u) return;
  state.current = u;
  show("user");
  window.scrollTo(0, 0);
  $("#u-name").textContent = u.name;
  const since = new Date(u.created_at).toLocaleDateString("es-CO", { day: "numeric", month: "long", year: "numeric" });
  $("#u-meta").textContent = `Desde el ${since} · ${u.devices ? `avisos en ${u.devices} dispositivo(s)` : "avisos sin activar"} · ` +
    `tomas 7 días: ${u.adherence_7d.pct === null ? "sin datos" : u.adherence_7d.pct + "%"} · ` +
    `seguro: ${CAL[u.calendar][0]}` +
    (u.patients.length ? ` · acompaña a ${u.patients.join(", ")}` : "") +
    (u.needs_accept ? " · ⏳ aún no aceptó su perfil" : "");
  const taken = new Set(u.caregivers.map((c) => c.id));
  caregiverOptions($("#u-cg"), u.id, null);
  for (const o of [...$("#u-cg").options]) if (taken.has(Number(o.value))) o.remove();
  $("#u-cg").options[0].textContent = "— Agregar un familiar —";
  $("#u-cgs").replaceChildren(...(u.caregivers.length ? u.caregivers.map((c) => el("li", { class: "med-row" },
    el("span", {}, `👥 ${c.name}`),
    el("button", { class: "btn small ghost danger", onclick: (e) => {
      if (!confirm(`¿Quitar a ${c.name} como familiar de ${u.name}?`)) return;
      busy(e.currentTarget, async () => {
        await api(`/usuarios/${u.id}`, { method: "PATCH", body: { remove_caregiver_id: c.id } });
        await loadListQuiet(); openUser(u.id);
      });
    } }, "Quitar"))) : [el("li", { class: "muted" }, "Nadie la acompaña todavía.")]));
  $("#u-paused").checked = u.paused;

  $("#u-meds").replaceChildren(...(u.meds.length ? u.meds.map((m) => el("li", { class: "med-row" },
    el("div", {}, el("strong", {}, m.name),
      el("div", { class: "meta" }, `🕒 ${m.times_label.join(" · ")}${m.end_date ? ` · hasta el ${new Date(m.end_date + "T12:00").toLocaleDateString("es-CO", { day: "numeric", month: "long" })}` : ""}${m.notes ? ` · ${m.notes}` : ""}`)),
    el("button", { class: "btn small ghost danger", onclick: (e) => {
      if (!confirm(`¿Quitar ${m.name}?`)) return;
      busy(e.currentTarget, async () => { await api(`/medicamentos/${m.id}`, { method: "DELETE" }); openUser(u.id); });
    } }, "Quitar"))) : [el("li", { class: "muted" }, "Sin medicamentos activos.")]));

  $("#u-doses").replaceChildren(...(u.doses.length ? u.doses.map((d) => {
    const [label, cls] = STATUS[d.status];
    return el("tr", {},
      el("td", {}, new Date(d.day).toLocaleDateString("es-CO", { weekday: "short", day: "numeric", month: "short" })),
      el("td", { class: "num" }, d.time), el("td", {}, d.name), el("td", {}, el("span", { class: `pill ${cls}` }, label)));
  }) : [el("tr", {}, el("td", { colspan: "4", class: "muted" }, "Sin tomas en este periodo."))]));
}

$("#btn-back").addEventListener("click", () => busy(null, loadList));

$("#u-save").addEventListener("click", (e) => busy(e.currentTarget, async () => {
  const cg = $("#u-cg").value;
  await api(`/usuarios/${state.current.id}`, {
    method: "PATCH",
    body: { paused: $("#u-paused").checked, add_caregiver_id: cg ? Number(cg) : null },
  });
  toast("Guardado");
  await loadListQuiet();
  openUser(state.current.id);
}));

async function loadListQuiet() { state.users = await api("/usuarios"); }

$("#u-access").addEventListener("click", (e) => {
  if (!confirm(`Se creará un enlace nuevo para ${state.current.name} y el anterior dejará de funcionar. ¿Continuar?`)) return;
  busy(e.currentTarget, async () => {
    const { access_url } = await api(`/usuarios/${state.current.id}/acceso`, { method: "POST" });
    await loadList();
    showAccess(state.current.name, access_url);
  });
});

$("#f-med").addEventListener("submit", (e) => {
  e.preventDefault();
  busy(e.submitter, async () => {
    const times = $("#m-times").value.split(",").map((t) => t.trim()).filter(Boolean);
    const days = $("#m-days").value;
    await api(`/usuarios/${state.current.id}/medicamentos`, {
      method: "POST",
      body: { name: $("#m-name").value.trim(), notes: $("#m-notes").value.trim(), times, days: days ? Number(days) : null },
    });
    e.target.reset();
    toast("Medicamento agregado");
    openUser(state.current.id);
  });
});

$("#u-delete").addEventListener("click", (e) => {
  const name = state.current.name;
  if (prompt(`Esto borra a ${name} y todo su historial. No se puede deshacer.\nEscribe BORRAR para confirmar:`) !== "BORRAR") return;
  busy(e.currentTarget, async () => {
    await api(`/usuarios/${state.current.id}`, { method: "DELETE" });
    toast(`${name} eliminado`);
    await loadList();
  });
});

// ---------------------------------------------------------------- arranque
if (state.key) loadList().catch(() => show("login"));
else show("login");
