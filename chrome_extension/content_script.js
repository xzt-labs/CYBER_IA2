"use strict";

// executeScript may be called for every capture. Keep exactly one listener
// in this isolated world so repeated clicks cannot race multiple responders.
if (!globalThis.__CYBER_CAPTURE_LISTENER_INSTALLED__) {
  globalThis.__CYBER_CAPTURE_LISTENER_INSTALLED__ = true;

  chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
    if (!message || message.type !== "CYBER_CAPTURE_VISIBLE") return false;

    if (location.origin !== "https://chatgpt.com") {
      sendResponse({ ok: false, error: "Esta pestaña no es chatgpt.com." });
      return false;
    }

    // Current ChatGPT DOM: assistant turn -> response body.
    // Keep the previous selector as a compatibility fallback.
    const currentResponses = Array.from(
      document.querySelectorAll(
        '[data-chatgpt-assistant-response] [data-response-body]'
      )
    );
    const legacyResponses = currentResponses.length
      ? []
      : Array.from(
          document.querySelectorAll('[data-message-author-role="assistant"]')
        );
    const responses = currentResponses.length ? currentResponses : legacyResponses;

    const visible = responses.filter((node) => {
      const rect = node.getBoundingClientRect();
      const style = getComputedStyle(node);
      return rect.width > 0 && rect.height > 0
        && style.display !== "none" && style.visibility !== "hidden";
    });
    const last = visible.at(-1);
    const text = last ? (last.innerText || "").trim() : "";

    if (!text) {
      sendResponse({
        ok: false,
        error: "No se encontró una respuesta visible. La estructura de ChatGPT puede haber cambiado."
      });
      return false;
    }
    if (text.length > 20000) {
      sendResponse({
        ok: false,
        error: "La respuesta supera el límite de 20.000 caracteres."
      });
      return false;
    }

    sendResponse({
      ok: true,
      capture: {
        text,
        title: document.title.slice(0, 200),
        url: location.href
      }
    });
    return false;
  });
}
