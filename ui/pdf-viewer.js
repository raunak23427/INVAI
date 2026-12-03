(() => {
  if (window.invaiPdfViewerReady) return;
  window.invaiPdfViewerReady = true;

  function setZoom(viewer, value) {
    const viewport = viewer.querySelector(".pdf-viewport");
    viewport.style.setProperty("--pdf-zoom", `${value}%`);
    if (value === "100") viewport.scrollLeft = 0;
  }

  document.addEventListener("change", event => {
    if (!event.target.matches("[data-pdf-zoom]")) return;
    setZoom(event.target.closest(".pdf-viewer"), event.target.value);
  });

  document.addEventListener("click", event => {
    const button = event.target.closest("[data-pdf-action]");
    if (!button) return;
    const viewer = button.closest(".pdf-viewer");
    switch (button.dataset.pdfAction) {
      case "fit":
        viewer.querySelector("[data-pdf-zoom]").value = "100";
        setZoom(viewer, "100");
        break;
      case "expand": {
        const dialog = document.createElement("dialog");
        dialog.className = "pdf-dialog";
        dialog.setAttribute("aria-label", "Expanded PDF preview");
        const workspace = viewer.querySelector(".pdf-workspace");
        viewer.appendChild(dialog);
        dialog.appendChild(workspace);
        button.dataset.pdfAction = "close";
        button.textContent = "Close preview";
        button.removeAttribute("aria-haspopup");
        dialog.addEventListener("close", () => {
          viewer.insertBefore(workspace, dialog);
          dialog.remove();
          button.dataset.pdfAction = "expand";
          button.textContent = "Expand";
          button.setAttribute("aria-haspopup", "dialog");
          button.focus({preventScroll: true});
        }, {once: true});
        dialog.showModal();
        button.focus();
        break;
      }
      case "close":
        button.closest("dialog").close();
        break;
    }
  });
})();
