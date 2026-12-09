/**
 * Client-side scroll controller for the MedStock workspace stream.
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

// Automatically scroll the stream to the latest response after HTMX appends a chat turn.
document.body.addEventListener("htmx:afterSwap", (e) => {
  if (e.target && e.target.id === "chat-log" && stream) {
    stream.scrollTo({ top: stream.scrollHeight, behavior: "smooth" });
  }
});
