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
