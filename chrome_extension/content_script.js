"use strict";

// executeScript may run repeatedly; install only one message listener.
if (!globalThis.__CYBER_BRIDGE_LISTENER_INSTALLED__) {
  globalThis.__CYBER_BRIDGE_LISTENER_INSTALLED__ = true;

  chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
    if (!message || !["CYBER_CAPTURE_VISIBLE", "CYBER_INSERT_RESULT"].includes(message.type)) return false;
    if (location.origin !== "https://chatgpt.com") {
      sendResponse({ ok: false, error: "Esta pestaña no es chatgpt.com." });
      return false;
    }

    if (message.type === "CYBER_CAPTURE_VISIBLE") {
      const currentResponses = Array.from(
        document.querySelectorAll('[data-chatgpt-assistant-response] [data-response-body]')
      );
      const legacyResponses = currentResponses.length ? [] :
        Array.from(document.querySelectorAll('[data-message-author-role="assistant"]'));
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
        sendResponse({ ok: false, error: "No se encontró una respuesta visible. La estructura de ChatGPT puede haber cambiado." });
        return false;
      }
      if (text.length > 20000) {
        sendResponse({ ok: false, error: "La respuesta supera el límite de 20.000 caracteres." });
        return false;
      }
      sendResponse({
        ok: true,
        capture: { text, title: document.title.slice(0, 200), url: location.href }
      });
      return false;
    }

    if (typeof message.text !== "string" || !message.text.trim() || message.text.length > 40000) {
      sendResponse({ ok: false, error: "Texto de resultado no válido." });
      return false;
    }
    const composer = document.querySelector(
      'textarea#prompt-textarea, textarea[data-testid="prompt-textarea"], ' +
      '[contenteditable="true"][data-testid="lexical-editor"], ' +
      '[contenteditable="true"].ProseMirror, [contenteditable="true"][role="textbox"]'
    );
    if (!composer) {
      sendResponse({ ok: false, error: "No se encontró el compositor de ChatGPT." });
      return false;
    }

    composer.focus();
    if (composer instanceof HTMLTextAreaElement || composer instanceof HTMLInputElement) {
      const prototype = composer instanceof HTMLTextAreaElement
        ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
      const setter = Object.getOwnPropertyDescriptor(prototype, "value")?.set;
      if (!setter) {
        sendResponse({ ok: false, error: "No se pudo actualizar el compositor." });
        return false;
      }
      setter.call(composer, message.text);
      composer.dispatchEvent(new InputEvent("input", {
        bubbles: true, inputType: "insertText", data: message.text
      }));
    } else {
      const selection = window.getSelection();
      const range = document.createRange();
      range.selectNodeContents(composer);
      selection.removeAllRanges();
      selection.addRange(range);
      const inserted = document.execCommand("insertText", false, message.text);
      if (!inserted) {
        composer.replaceChildren(document.createTextNode(message.text));
        composer.dispatchEvent(new InputEvent("input", {
          bubbles: true, inputType: "insertText", data: message.text
        }));
      }
    }
    sendResponse({ ok: true });
    return false;
  });
}