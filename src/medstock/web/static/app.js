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

  function getScrollTop() {
    const stream = document.getElementById("center-stream");
    if (lenis && typeof lenis.scroll === "number") return lenis.scroll;
    return stream ? stream.scrollTop : 0;
  }

  function scrollToY(y, immediate = true) {
    const stream = document.getElementById("center-stream");
    if (!stream) return;
    resize();
    const clamped = Math.max(0, Number(y) || 0);
    if (lenis) {
      lenis.scrollTo(clamped, { immediate: immediate || prefersReducedMotion(), duration: 0.3 });
    } else {
      stream.scrollTo({ top: clamped, behavior: immediate || prefersReducedMotion() ? "auto" : "smooth" });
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
    scrollToY(0, immediate);
  }

  return { init, destroy, resize, getScrollTop, scrollToY, toBottom, toTop };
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
  let raw = (el.textContent || "").trim();
  el.dataset.mdRaw = raw;
  // Unwrap if a compact local model wrapped its entire Markdown reply inside a fenced block.
  const outerFence = raw.match(/^```(?:markdown|md|text)?\s*\n([\s\S]*?)\n```$/i);
  if (outerFence) raw = outerFence[1];
  // Dedent uniform 4+ space leading margin so CommonMark does not turn the whole reply into <pre>.
  const nonEmpty = raw.split("\n").filter((l) => l.trim().length > 0);
  if (nonEmpty.length > 0) {
    const minIndent = Math.min(...nonEmpty.map((l) => (l.match(/^ */) || [""])[0].length));
    if (minIndent >= 4) {
      raw = raw.split("\n").map((l) => l.slice(minIndent)).join("\n");
    }
  }
  el.innerHTML = DOMPurify.sanitize(marked.parse(raw));
  el.classList.remove("whitespace-pre-wrap");
  el.querySelectorAll("table").forEach((tbl) => {
    const wrap = document.createElement("div");
    wrap.className = "md-table-wrap";
    wrap.setAttribute("data-lenis-prevent", "");
    tbl.parentNode.insertBefore(wrap, tbl);
    wrap.appendChild(tbl);
  });
  el.querySelectorAll("pre").forEach((pre) => {
    pre.setAttribute("data-lenis-prevent", "");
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
 * Pharmacy Command Hub (Ctrl+K / Cmd+K) item builder & live THIS TMT lookup helper.
 */
window.MedStockCmd = (() => {
  const isMac = typeof navigator !== "undefined" && /Mac|iPhone|iPad|iPod/i.test(navigator.platform || navigator.userAgent || "");

  function shortcutLabel() {
    return isMac ? "⌘K" : "Ctrl K";
  }

  function buildItems(ctx, t) {
    const rawQ = (ctx.cmdQuery || "").trim();
    const q = rawQ.toLowerCase();
    const scope = ctx.cmdScope || "all";
    const items = [];

    const pushIfScope = (targetScope, item) => {
      if (scope === "all" || scope === targetScope) items.push(item);
    };

    const matches = (item) => {
      if (!q) return true;
      const hay = `${item.label || ""} ${item.subtitle || ""} ${item.meta || ""} ${item.keywords || ""}`.toLowerCase();
      return q.split(/\s+/).every((tok) => hay.includes(tok));
    };

    // 1. Direct Instant Commands whenever the user types anything (never a dead end!)
    if (rawQ.length >= 2) {
      pushIfScope("all", {
        id: "direct-search",
        group: t.groupDirect,
        icon: "search",
        label: `${t.searchFor} "${rawQ}"`,
        subtitle: t.tabSearch,
        meta: "↵",
        metaTone: "accent",
        run: () => ctx.searchCorrected(rawQ),
      });
      if (ctx.items && ctx.items.some((x) => (x.name || "").trim())) {
        pushIfScope("all", {
          id: "direct-add-batch",
          group: t.groupDirect,
          icon: "plus",
          label: `${t.addBatch} "${rawQ}"`,
          subtitle: t.tabSearch,
          meta: "+1",
          metaTone: "muted",
          run: () => ctx.addMedicineAndSearch(rawQ),
        });
      }
      pushIfScope("all", {
        id: "direct-ask-ai",
        group: t.groupDirect,
        icon: "ai",
        label: `${t.askAiFor} "${rawQ}"`,
        subtitle: t.tabAssistant,
        meta: "AI",
        metaTone: "accent",
        run: () => ctx.askAiFromCmd(rawQ),
      });
    }

    // 2. Live THIS (TMT + TTMT) & My List suggestions from /api/suggest
    if (rawQ.length >= 2 && Array.isArray(ctx.cmdRemote) && ctx.cmdRemote.length) {
      ctx.cmdRemote.slice(0, 7).forEach((sug, idx) => {
        const srcTag = sug.source === "catalog" ? t.tagCatalog : (sug.source === "herbal" ? t.tagHerbal : t.tagTmt);
        pushIfScope("all", {
          id: `remote-${idx}-${sug.name}`,
          group: t.groupCatalog,
          icon: "pill",
          label: sug.name,
          subtitle: sug.subtitle || "",
          meta: srcTag,
          metaTone: sug.source === "catalog" ? "accent" : "muted",
          run: () => ctx.searchCorrected(sug.name),
        });
      });
    }

    // 3. High-Value Pharmacy Workflows
    const lowStockNames = (window.__CMD_STOCK__ || [])
      .filter((s) => s.status === "out" || s.status === "low" || s.flagged)
      .map((s) => s.name);

    const workflows = [];
    if (lowStockNames.length > 0) {
      workflows.push({
        id: "wf-low-stock",
        group: t.groupActions,
        icon: "bolt",
        label: `${t.compareLowStock} (${Math.min(5, lowStockNames.length)})`,
        subtitle: lowStockNames.slice(0, 3).join(", "),
        meta: `${lowStockNames.length} alert`,
        metaTone: "warn",
        keywords: "low out stock reorder batch compare urgent",
        run: () => ctx.searchFromStock(lowStockNames.slice(0, 5)),
      });
    }
    if (ctx.hasSnapshot) {
      workflows.push({
        id: "wf-live-refresh",
        group: t.groupActions,
        icon: "refresh",
        label: t.actionLiveRefresh,
        subtitle: t.tabSearch,
        meta: "Live",
        metaTone: "accent",
        keywords: "live refresh reload scrape update prices",
        run: () => {
          ctx.setTab("search");
          ctx.$nextTick(() => ctx.runLiveRefresh());
        },
      });
      workflows.push({
        id: "wf-ai-compare",
        group: t.groupActions,
        icon: "ai",
        label: t.actionAiCompare,
        subtitle: t.tabAssistant,
        meta: "AI",
        metaTone: "accent",
        keywords: "ai compare analyze table cheapest best value",
        run: () => ctx.askAiFromCmd(t.qpCompare),
      });
    }
    workflows.push({
      id: "wf-ai-reorder",
      group: t.groupActions,
      icon: "ai",
      label: t.actionAiReorder,
      subtitle: t.tabAssistant,
      meta: "AI",
      metaTone: "accent",
      keywords: "ai reorder today out low flagged stock",
      run: () => ctx.askAiFromCmd(t.qpReorder),
    });
    workflows.push({
      id: "wf-check-sup",
      group: t.groupActions,
      icon: "suppliers",
      label: t.actionCheckSuppliers,
      subtitle: t.suppliersTitle,
      meta: t.supplierRatio,
      metaTone: "muted",
      keywords: "check suppliers preflight login session status",
      run: () => ctx.checkSuppliersFromCmd(),
    });
    workflows.push({
      id: "wf-new-search",
      group: t.groupActions,
      icon: "plus",
      label: t.actionNewSearch,
      subtitle: t.tabSearch,
      meta: "/",
      metaTone: "muted",
      keywords: "new search clear reset",
      run: () => ctx.resetSearch(),
    });

    workflows.filter(matches).forEach((w) => pushIfScope("actions", w));

    // 4. Pharmacy Stock (Full list, prioritized: Flagged / Out / Low first)
    const stockList = (window.__CMD_STOCK__ || []).map((s, i) => {
      const needTxt = s.need > 0 ? `+${s.need}` : "";
      const meta = needTxt ? `${s.qty} ${s.unit} · Need ${needTxt}` : `${s.qty} ${s.unit}`;
      return {
        id: `stk-${i}`,
        group: t.groupStock,
        icon: "stock",
        status: s.status,
        label: s.name,
        subtitle: [s.sku, s.flagged ? "Flagged" : ""].filter(Boolean).join(" · "),
        meta,
        metaTone: s.status === "out" ? "danger" : (s.status === "low" ? "warn" : "muted"),
        keywords: `${s.sku || ""} ${s.status} stock inventory ${s.flagged ? "flagged" : ""}`,
        run: () => ctx.searchFromStock([s.name]),
      };
    });
    const matchedStock = stockList.filter(matches);
    const stockCap = scope === "stock" ? 30 : (q ? 5 : 4);
    matchedStock.slice(0, stockCap).forEach((s) => pushIfScope("stock", s));

    // 5. Suppliers & Live Cutoffs (1-click open portal in new tab)
    const supList = (window.__CMD_SUPPLIERS__ || []).map((s) => ({
      id: `sup-${s.id}`,
      group: t.groupSuppliers,
      icon: "external",
      label: s.name,
      subtitle: s.order_before ? `${s.order_before} → ${s.arrived}` : (s.arrived || ""),
      meta: s.cutoff_label || s.state,
      metaTone: s.cutoff_state === "open_today" ? "success" : (s.cutoff_state === "passed_today" ? "warn" : "muted"),
      keywords: `supplier shop portal cutoff delivery open ${s.name} ${s.order_before || ""} ${s.arrived || ""}`,
      run: () => {
        if (s.url) window.open(s.url, "_blank", "noopener,noreferrer");
        else ctx.suppliersOpen = true;
      },
    }));
    const matchedSups = supList.filter(matches);
    const supCap = scope === "suppliers" ? 12 : (q ? 4 : 3);
    matchedSups.slice(0, supCap).forEach((s) => pushIfScope("suppliers", s));

    // 6. Recent Searches (Instant snapshot restore via /api/history/{i})
    const histList = (window.__CMD_HISTORY__ || []).map((h, i) => ({
      id: `hist-${i}`,
      group: t.groupRecent,
      icon: "history",
      label: h.query,
      subtitle: `${h.count} ${t.itemsSuffix}`,
      meta: h.timestamp || "",
      metaTone: "muted",
      keywords: "recent history previous search",
      run: () => ctx.loadHistoryIndex(i, h.query),
    }));
    const matchedHist = histList.filter(matches);
    const histCap = scope === "recent" ? 12 : (q ? 4 : 3);
    matchedHist.slice(0, histCap).forEach((h) => pushIfScope("recent", h));

    // 7. Navigation & Preferences (quiet utility commands at bottom)
    const navItems = [
      { id: "nav-search", group: t.groupNav, icon: "search", label: t.actionTabSearch, meta: "1", metaTone: "muted", keywords: "compare prices view tab", run: () => ctx.setTab("search") },
      { id: "nav-stock", group: t.groupNav, icon: "box", label: t.actionTabStock, meta: "2", metaTone: "muted", keywords: "stock inventory reorder view tab", run: () => ctx.setTab("stock") },
      { id: "nav-chat", group: t.groupNav, icon: "ai", label: t.actionTabChat, meta: "3", metaTone: "muted", keywords: "assistant ai chat view tab", run: () => ctx.setTab("chat") },
      { id: "nav-suppliers", group: t.groupNav, icon: "suppliers", label: t.suppliersTitle, meta: t.supplierRatio, metaTone: "muted", keywords: "suppliers connections login modal", run: () => { ctx.suppliersOpen = true; } },
      { id: "nav-settings", group: t.groupNav, icon: "settings", label: t.settingsTitle, meta: "", metaTone: "muted", keywords: "settings preferences model theme language", run: () => { ctx.settingsOpen = true; } },
      { id: "nav-theme", group: t.groupNav, icon: "theme", label: t.actionToggleTheme, meta: ctx.dark ? t.dark : t.light, metaTone: "muted", keywords: "dark light mode theme appearance", run: () => ctx.toggleTheme() },
      { id: "nav-lang", group: t.groupNav, icon: "lang", label: t.actionToggleLang, meta: t.langUpper, metaTone: "muted", keywords: "english thai language switch th en", run: () => ctx.toggleLanguage() },
    ];
    if (scope === "actions" || q) {
      navItems.filter(matches).forEach((n) => pushIfScope("actions", n));
    } else if (scope === "all") {
      navItems.slice(4).forEach((n) => items.push(n));
    }

    return items.slice(0, scope === "all" ? 18 : 30);
  }

  return { isMac, shortcutLabel, buildItems };
})();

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
