"use strict";
// Alarma suave: tono generado con Web Audio (sin archivos de sonido) + vibración en bucle
// hasta que la persona confirma. Funciona mientras la app está abierta.

const Alarm = (() => {
  const SOUNDS = {
    campanitas: { label: "Campanitas", notes: [659.25, 783.99, 1046.5], gap: 0.32, decay: 1.8, partial: 2.76, partialGain: 0.18, type: "sine" },
    marimba: { label: "Marimba", notes: [523.25, 659.25, 783.99, 659.25], gap: 0.22, decay: 0.6, partial: 4.0, partialGain: 0.25, type: "sine" },
    suave: { label: "Suave", notes: [440, 554.37, 659.25], gap: 0.45, decay: 1.4, partial: 2.0, partialGain: 0.08, type: "triangle" },
  };
  const VIBRATION = [200, 100, 200, 100, 400];
  const LOOP_MS = 3200;

  let ctx = null;
  let timer = null;
  let loops = 0;

  const pref = (k, d) => { try { return localStorage.getItem(k) ?? d; } catch (_) { return d; } };
  const setPref = (k, v) => { try { localStorage.setItem(k, v); } catch (_) {} };

  function context() {
    if (!ctx) {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return null;
      ctx = new AC();
    }
    return ctx;
  }

  // Los navegadores solo permiten sonido después de un toque del usuario: lo "desbloqueamos" en el primero.
  function unlock() {
    const c = context();
    if (c && c.state === "suspended") c.resume().catch(() => {});
  }
  document.addEventListener("pointerdown", unlock, { passive: true });
  document.addEventListener("keydown", unlock);

  function bell(c, freq, at, s, volume) {
    const out = c.createGain();
    out.gain.setValueAtTime(0.0001, at);
    out.gain.exponentialRampToValueAtTime(volume, at + 0.02);
    out.gain.exponentialRampToValueAtTime(0.0001, at + s.decay);
    out.connect(c.destination);
    for (const [mult, g] of [[1, 1], [s.partial, s.partialGain]]) {
      const osc = c.createOscillator();
      const gain = c.createGain();
      osc.type = s.type;
      osc.frequency.value = freq * mult;
      gain.gain.value = g;
      osc.connect(gain).connect(out);
      osc.start(at);
      osc.stop(at + s.decay + 0.05);
    }
  }

  function playOnce(name, volume) {
    const s = SOUNDS[name];
    const c = context();
    if (!s || !c || c.state !== "running") return false;
    const t0 = c.currentTime + 0.05;
    s.notes.forEach((f, i) => bell(c, f, t0 + i * s.gap, s, volume));
    return true;
  }

  function cycle() {
    // Empieza bajito y sube poco a poco, para despertar sin asustar.
    const volume = Math.min(0.12 + loops * 0.06, 0.35);
    const sound = pref("rm_sound", "campanitas");
    if (sound !== "off") playOnce(sound, volume);
    if (pref("rm_vibrate", "1") === "1" && navigator.vibrate) navigator.vibrate(VIBRATION);
    loops += 1;
  }

  return {
    SOUNDS,
    start() {
      if (timer) return;
      loops = 0;
      unlock();
      cycle();
      timer = setInterval(cycle, LOOP_MS);
    },
    stop() {
      clearInterval(timer);
      timer = null;
      if (navigator.vibrate) navigator.vibrate(0);
    },
    get running() { return !!timer; },
    get audioBlocked() { const c = context(); return !c || c.state !== "running"; },
    test() {
      unlock();
      const sound = pref("rm_sound", "campanitas");
      setTimeout(() => {
        if (sound !== "off") playOnce(sound, 0.3);
        if (pref("rm_vibrate", "1") === "1" && navigator.vibrate) navigator.vibrate(VIBRATION);
      }, 60);
    },
    pref,
    setPref,
    canVibrate: "vibrate" in navigator,
  };
})();
