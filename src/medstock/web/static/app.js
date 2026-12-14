/**
 * Client-side scroll controller and Assistant Markdown renderer.
 * Binds Lenis smooth scrolling to the central viewport while preserving native
 * scrolling in auxiliary panes marked with `data-lenis-prevent`.
 */
const stream = document.getElementById("center-stream");
const content = document.getElementById("center-content");

if (stream && content && typeof Lenis !== "undefined") {
  const lenis = new Lenis({
    wrapper: stream,
    content: content,
    smoothWheel: true,
    duration: 0.9,
  });
  function raf(time) {
    lenis.raf(time);
    requestAnimationFrame(raf);
  }
  requestAnimationFrame(raf);
}

/** Render sanitized GitHub-Flavored Markdown (tables, headings, lists) in an Assistant reply. */
window.renderMarkdown = function renderMarkdown(el) {
  if (!el || el.dataset.mdRendered) return;
  if (typeof marked === "undefined" || typeof DOMPurify === "undefined") return;
  marked.setOptions({ gfm: true, breaks: true });
  const raw = el.textContent || "";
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

renderAllMarkdown(document);

document.body.addEventListener("htmx:afterSwap", (e) => {
  renderAllMarkdown(e.target);
  if (e.target && e.target.id === "chat-log") {
    const s = document.getElementById("center-stream");
    if (s) s.scrollTo({ top: s.scrollHeight, behavior: "smooth" });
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
      if (proc) { proc.disconnect(); proc = null; }
      if (source) { source.disconnect(); source = null; }
      if (stream) { stream.getTracks().forEach((t) => t.stop()); stream = null; }
      if (ctx) { await ctx.close(); ctx = null; }
      const total = chunks.reduce((n, c) => n + c.length, 0);
      const merged = new Float32Array(total);
      let pos = 0;
      for (const c of chunks) { merged.set(c, pos); pos += c.length; }
      chunks = [];
      return encodeWav(downsample(merged, inRate, 16000), 16000);
    },
  };
})();
