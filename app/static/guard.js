"use strict";
// «Asegura tus avisos»: guía según el teléfono + modo alarma (pantalla siempre encendida).
// La web no puede pedir permiso de segundo plano: solo puede explicar qué ajustes tocar.

const Guard = (() => {
  const ua = navigator.userAgent;
  const platform = /iphone|ipad|ipod/i.test(ua) ? "ios" : /android/i.test(ua) ? "android" : "desktop";
  const samsung = /samsung|SM-/i.test(ua);

  const STEPS = {
    android: [
      ["bateria", "Batería sin restricciones",
        "Ajustes del teléfono → Aplicaciones → RecuerdaMed (o Chrome, si no la instalaste) → Batería → «Sin restricciones»."],
      ["notif", "Notificaciones con sonido",
        "Ajustes → Aplicaciones → RecuerdaMed (o Chrome) → Notificaciones → activadas, con sonido y «Mostrar en pantalla de bloqueo»."],
      ["ahorro", "Fuera del ahorro de batería",
        "Si usas «Ahorro de batería», añade RecuerdaMed (o Chrome) a las excepciones, o desactívalo de noche."],
      ...(samsung ? [["samsung", "Samsung: que no la duerma",
        "Ajustes → Batería → Límites de uso en segundo plano → quita RecuerdaMed y Chrome de «Aplicaciones en suspensión»."]] : []),
      ["prueba", "Prueba con la pantalla bloqueada",
        "Pulsa «Enviar aviso de prueba», bloquea el teléfono y comprueba que suena."],
    ],
    ios: [
      ["instalada", "App instalada en la pantalla de inicio",
        "En Safari: Compartir ⬆️ → «Añadir a pantalla de inicio». Abre siempre RecuerdaMed desde ese ícono."],
      ["notif", "Notificaciones con sonido y persistentes",
        "Ajustes → Notificaciones → RecuerdaMed → Permitir notificaciones, Sonidos activado y estilo de banner «Persistente»."],
      ["foco", "Permitida en «No molestar» y «Dormir»",
        "Ajustes → Concentración → No molestar (y Dormir) → Apps permitidas → añade RecuerdaMed."],
      ["silencio", "Sin modo silencio",
        "Si la campana del botón lateral está tachada 🔕, el aviso solo vibra. Desactiva el silencio para que suene."],
      ["prueba", "Prueba con la pantalla bloqueada",
        "Pulsa «Enviar aviso de prueba», bloquea el teléfono y comprueba que suena."],
    ],
    desktop: [
      ["notif", "Notificaciones del sistema",
        "Permite las notificaciones del navegador en los ajustes del ordenador (en Mac: Ajustes del Sistema → Notificaciones → Chrome o Safari)."],
      ["abierto", "Navegador abierto",
        "En el ordenador los avisos llegan mientras el navegador esté abierto (puede estar minimizado)."],
      ["prueba", "Prueba", "Pulsa «Enviar aviso de prueba»."],
    ],
  };

  const key = (id) => `rm_guard_${platform}_${id}`;
  const done = (id) => { try { return localStorage.getItem(key(id)) === "1"; } catch (_) { return false; } };
  const setDone = (id, v) => { try { localStorage.setItem(key(id), v ? "1" : "0"); } catch (_) {} };

  function render(container, progressEl) {
    const steps = STEPS[platform];
    container.replaceChildren(...steps.map(([id, title, how]) => {
      const li = document.createElement("li");
      const label = document.createElement("label");
      label.className = "dd-med check-big guard-step";
      const input = document.createElement("input");
      input.type = "checkbox";
      input.checked = done(id);
      input.addEventListener("change", () => { setDone(id, input.checked); update(); });
      const text = document.createElement("span");
      const strong = document.createElement("strong");
      strong.textContent = title;
      const small = document.createElement("span");
      small.textContent = how;
      text.append(strong, small);
      label.append(input, text);
      li.append(label);
      return li;
    }));
    function update() {
      const n = steps.filter(([id]) => done(id)).length;
      progressEl.textContent = n === steps.length ? "🛡️ ¡Listo! Tus avisos están asegurados en este teléfono."
        : `${n} de ${steps.length} pasos revisados`;
      progressEl.className = n === steps.length ? "banner ok" : "muted";
    }
    update();
  }

  function complete() { return STEPS[platform].every(([id]) => done(id)); }

  // ---------------------------------------------------------------- modo alarma (Screen Wake Lock)
  let lock = null;
  let denied = false;
  const supported = "wakeLock" in navigator;
  const enabled = () => { try { return localStorage.getItem("rm_wakelock") === "1"; } catch (_) { return false; } };
  const listeners = [];

  async function acquire() {
    if (!supported || !enabled() || document.visibilityState !== "visible" || lock) return;
    try {
      lock = await navigator.wakeLock.request("screen");
      denied = false;
      lock.addEventListener("release", () => { lock = null; notify(); });
    } catch (e) { lock = null; denied = e && e.name === "NotAllowedError"; }
    notify();
  }

  async function release() {
    if (lock) { try { await lock.release(); } catch (_) {} lock = null; }
    notify();
  }

  function notify() { listeners.forEach((fn) => fn(!!lock)); }

  // El sistema suelta el bloqueo al cambiar de app: lo pedimos de nuevo al volver.
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") acquire(); });

  return {
    platform,
    render,
    complete,
    wakeLock: {
      supported,
      get enabled() { return enabled(); },
      get active() { return !!lock; },
      get denied() { return denied; },
      async set(on) {
        try { localStorage.setItem("rm_wakelock", on ? "1" : "0"); } catch (_) {}
        if (on) await acquire(); else await release();
      },
      acquire,
      onChange(fn) { listeners.push(fn); },
    },
  };
})();
