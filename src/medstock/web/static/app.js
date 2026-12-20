/**
 * Client-side scroll controller, theme crossfade helper, clipboard utility,
 * Assistant Markdown renderer, and 16 kHz mono WAV voice capture.
 */

window.MedStockScroll = (() => {
  let lenis = null;
  let rafId = null;

  function prefersReducedMotion() {
    return window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  }

  function destroy() {
    if (rafId !== null) {
      cancelAnimationFrame(rafId);
      rafId = null;
    }
    if (lenis) {
      try { lenis.destroy(); } catch (_) {}
      lenis = null;
    }
  }

  function init() {
    destroy();
    const stream = document.getElementById("center-stream");
    const content = document.getElementById("center-content");
    if (!stream || !content || typeof Lenis === "undefined" || prefersReducedMotion()) return;

    lenis = new Lenis({
      wrapper: stream,
      content: content,
      smoothWheel: true,
      duration: 0.72,
      easing: (t) => 1 - Math.pow(1 - t, 3),
    });

    const tick = (time) => {
      if (!lenis) return;
      lenis.raf(time);
      rafId = requestAnimationFrame(tick);
    };
    rafId = requestAnimationFrame(tick);
  }

  function resize() {
    if (lenis && typeof lenis.resize === "function") {
      lenis.resize();
    }
  }

  function toBottom(immediate = false) {
    const stream = document.getElementById("center-stream");
    if (!stream) return;
    resize();
    const target = stream.scrollHeight;
    if (lenis) {
      lenis.scrollTo(target, { immediate: immediate || prefersReducedMotion(), duration: 0.45 });
    } else {
      stream.scrollTo({ top: target, behavior: immediate || prefersReducedMotion() ? "auto" : "smooth" });
    }
  }

  function toTop(immediate = false) {
    const stream = document.getElementById("center-stream");
    if (!stream) return;
    if (lenis) {
      lenis.scrollTo(0, { immediate: immediate || prefersReducedMotion(), duration: 0.35 });
    } else {
      stream.scrollTo({ top: 0, behavior: immediate || prefersReducedMotion() ? "auto" : "smooth" });
    }
  }

  return { init, destroy, resize, toBottom, toTop };
})();

window.MedStockTheme = {
  toggle(isDark) {
    const root = document.documentElement;
    const reduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (!reduced) {
      root.classList.add("theme-transitioning");
      window.setTimeout(() => root.classList.remove("theme-transitioning"), 340);
    }
    root.classList.toggle("dark", isDark);
    localStorage.setItem("theme", isDark ? "dark" : "light");
  },
};

window.MedStockCopy = async function copyText(text) {
  const val = String(text || "");
  if (!val) return false;
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(val);
      return true;
    }
  } catch (_) {}
  try {
    const ta = document.createElement("textarea");
    ta.value = val;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand("copy");
    document.body.removeChild(ta);
    return ok;
  } catch (_) {
    return false;
  }
};

/** Render sanitized GitHub-Flavored Markdown (tables, headings, lists) in an Assistant reply. */
window.renderMarkdown = function renderMarkdown(el) {
  if (!el || el.dataset.mdRendered) return;
  if (typeof marked === "undefined" || typeof DOMPurify === "undefined") return;
  marked.setOptions({ gfm: true, breaks: true });
  const raw = el.textContent || "";
  el.dataset.mdRaw = raw;
  el.innerHTML = DOMPurify.sanitize(marked.parse(raw));
  el.classList.remove("whitespace-pre-wrap");
  el.querySelectorAll("table").forEach((tbl) => {
    const wrap = document.createElement("div");
    wrap.className = "md-table-wrap";
    wrap.setAttribute("data-lenis-prevent", "");
    tbl.parentNode.insertBefore(wrap, tbl);
    wrap.appendChild(tbl);
  });
  el.dataset.mdRendered = "1";
};

function renderAllMarkdown(root) {
  (root || document).querySelectorAll("[data-markdown]:not([data-md-rendered])").forEach(window.renderMarkdown);
}

window.MedStockScroll.init();
renderAllMarkdown(document);

document.body.addEventListener("htmx:afterSwap", (e) => {
  const target = e.target;
  if (target && target.id === "app-shell") {
    window.MedStockScroll.init();
  } else {
    window.MedStockScroll.resize();
  }
  renderAllMarkdown(target);
  if (target && target.id === "chat-log") {
    window.setTimeout(() => window.MedStockScroll.toBottom(), 30);
  }
});

document.body.addEventListener("htmx:afterSettle", (e) => {
  if (e.target && e.target.id === "app-shell") {
    window.MedStockScroll.init();
  } else {
    window.MedStockScroll.resize();
  }
});

/**
 * Lightweight 16 kHz mono WAV recorder (Web Audio API — zero ffmpeg needed on backend).
 */
window.MedStockVoice = (() => {
  let ctx = null, stream = null, source = null, proc = null, chunks = [], inRate = 48000;

  function downsample(buffer, fromRate, toRate) {
    if (fromRate === toRate) return buffer;
    const ratio = fromRate / toRate;
    const outLen = Math.round(buffer.length / ratio);
    const out = new Float32Array(outLen);
    for (let i = 0; i < outLen; i++) {
      const start = Math.round(i * ratio);
      const end = Math.min(Math.round((i + 1) * ratio), buffer.length);
      let sum = 0;
      for (let j = start; j < end; j++) sum += buffer[j];
      out[i] = sum / Math.max(1, end - start);
    }
    return out;
  }

  function encodeWav(samples, sampleRate) {
    const buf = new ArrayBuffer(44 + samples.length * 2);
    const v = new DataView(buf);
    const str = (off, s) => { for (let i = 0; i < s.length; i++) v.setUint8(off + i, s.charCodeAt(i)); };
    str(0, "RIFF"); v.setUint32(4, 36 + samples.length * 2, true); str(8, "WAVE");
    str(12, "fmt "); v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
    v.setUint32(24, sampleRate, true); v.setUint32(28, sampleRate * 2, true);
    v.setUint16(32, 2, true); v.setUint16(34, 16, true);
    str(36, "data"); v.setUint32(40, samples.length * 2, true);
    let offset = 44;
    for (let i = 0; i < samples.length; i++, offset += 2) {
      const s = Math.max(-1, Math.min(1, samples[i]));
      v.setInt16(offset, s < 0 ? s * 0x8000 : s * 0x7fff, true);
    }
    return new Blob([buf], { type: "audio/wav" });
  }

  async function cleanup() {
    if (proc) { proc.disconnect(); proc = null; }
    if (source) { source.disconnect(); source = null; }
    if (stream) { stream.getTracks().forEach((t) => t.stop()); stream = null; }
    if (ctx) { try { await ctx.close(); } catch (_) {} ctx = null; }
  }

  return {
    async start() {
      chunks = [];
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      ctx = new (window.AudioContext || window.webkitAudioContext)();
      inRate = ctx.sampleRate || 48000;
      source = ctx.createMediaStreamSource(stream);
      proc = ctx.createScriptProcessor(4096, 1, 1);
      proc.onaudioprocess = (e) => chunks.push(new Float32Array(e.inputBuffer.getChannelData(0)));
      source.connect(proc);
      proc.connect(ctx.destination);
    },
    async stop() {
      await cleanup();
      const total = chunks.reduce((n, c) => n + c.length, 0);
      const merged = new Float32Array(total);
      let pos = 0;
      for (const c of chunks) { merged.set(c, pos); pos += c.length; }
      chunks = [];
      return encodeWav(downsample(merged, inRate, 16000), 16000);
    },
    async cancel() {
      await cleanup();
      chunks = [];
    },
  };
})();
