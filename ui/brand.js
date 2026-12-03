(() => {
  if (window.invaiBrandReady) return;
  window.invaiBrandReady = true;
  document.documentElement.classList.add("invai-ready");

  const mobile = matchMedia("(max-width: 767px)");
  const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");
  const markPrefix = "data:image/svg+xml;base64,";
  const sidebar = () => document.querySelector('[data-testid="stSidebar"]');
  const sidebarControl = (direction) =>
    [...document.querySelectorAll('button')].find(button =>
      button.textContent.trim() === `keyboard_double_arrow_${direction}`);

  function syncWorkspace() {
    for (const image of document.querySelectorAll(".workspace-brand-mark > img")) {
      if (!image.src.startsWith(markPrefix)) continue;
      const markup = atob(image.src.slice(markPrefix.length));
      const svg = new DOMParser().parseFromString(markup, "image/svg+xml").documentElement;
      if (svg.localName === "svg") image.replaceWith(document.importNode(svg, true));
    }
    const toggle = document.querySelector(".invai-menu");
    if (!toggle) return;
    const panel = sidebar();
    if (panel) {
      if (!panel.id) panel.id = "invai-navigation";
      toggle.setAttribute("aria-controls", panel.id);
    }
    const expanded = String(panel?.getAttribute("aria-expanded") === "true");
    if (toggle.getAttribute("aria-expanded") !== expanded) toggle.setAttribute("aria-expanded", expanded);
  }

  const observer = new MutationObserver(syncWorkspace);
  observer.observe(document.body, {childList: true, subtree: true, attributes: true, attributeFilter: ["aria-expanded"]});
  syncWorkspace();

  const root = document.documentElement;
  let pointerFrame = 0;
  let pointer = null;

  function resetPointer() {
    cancelAnimationFrame(pointerFrame);
    pointerFrame = 0;
    pointer = null;
    root.style.removeProperty("--invai-mark-x");
    root.style.removeProperty("--invai-mark-y");
  }

  document.addEventListener("pointermove", event => {
    if (event.pointerType !== "mouse" || reducedMotion.matches) return;
    pointer = event;
    if (pointerFrame) return;
    pointerFrame = requestAnimationFrame(() => {
      pointerFrame = 0;
      const position = (current, size) => Math.max(-1, Math.min(1, (2 * current / size) - 1));
      root.style.setProperty("--invai-mark-x", `${position(pointer.clientX, window.innerWidth) * 8}%`);
      root.style.setProperty("--invai-mark-y", `${position(pointer.clientY, window.innerHeight) * 16}%`);
    });
  }, {passive: true});
  root.addEventListener("pointerleave", resetPointer);
  window.addEventListener("blur", resetPointer);
  reducedMotion.addEventListener("change", resetPointer);

  document.addEventListener("click", event => {
    const menu = event.target.closest(".invai-menu");
    if (menu) {
      sidebarControl(menu.getAttribute("aria-expanded") === "true" ? "left" : "right")?.click();
      return;
    }
    if (mobile.matches && event.target.closest(".st-key-workspace_page label")) {
      sidebarControl("left")?.click();
    }
  });
})();
