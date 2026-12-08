// Smooth scrolling inside the center workspace stream (Lenis).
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

// Keep chat stream scrolled to newest message after HTMX appends.
document.body.addEventListener("htmx:afterSwap", (e) => {
  if (e.target && e.target.id === "chat-log" && stream) {
    stream.scrollTo({ top: stream.scrollHeight, behavior: "smooth" });
  }
});
