"use strict";

(function installCyberResponseCapture(root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.CYBER_RESPONSE_CAPTURE = api;
})(globalThis, function createCyberResponseCapture() {
  const STOP_SELECTOR = [
    'button[data-testid*="stop" i]',
    'button[aria-label*="stop" i]',
    'button[aria-label*="detener" i]',
    'button[title*="stop" i]',
    'button[title*="detener" i]'
  ].join(", ");

  const SEND_SELECTOR = [
    'button[data-testid*="send" i]',
    'button[aria-label*="send" i]',
    'button[aria-label*="enviar" i]',
    'button[title*="send" i]',
    'button[title*="enviar" i]'
  ].join(", ");

  const COMPOSER_SELECTOR = [
    'textarea#prompt-textarea',
    'textarea[data-testid="prompt-textarea"]',
    '[contenteditable="true"][data-testid="lexical-editor"]',
    '[contenteditable="true"].ProseMirror',
    '[contenteditable="true"][role="textbox"]'
  ].join(", ");

  function isVisible(element) {
    if (!element || typeof element.getBoundingClientRect !== "function") return false;
    const rect = element.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return false;
    const style = element.ownerDocument?.defaultView?.getComputedStyle
      ? element.ownerDocument.defaultView.getComputedStyle(element)
      : null;
    return !style || (style.display !== "none" && style.visibility !== "hidden");
  }

  function firstVisible(document, selector) {
    return Array.from(document.querySelectorAll(selector)).find(isVisible) || null;
  }

  function hasEnabledComposerSubmit(document) {
    const composer = firstVisible(document, COMPOSER_SELECTOR);
    const form = composer?.closest("form");
    if (!form) return false;
    return Array.from(form.querySelectorAll('button[type="submit"], button[data-testid*="send" i]'))
      .some(button => isVisible(button) && !button.disabled
        && button.getAttribute("aria-disabled") !== "true");
  }

  function classifyGenerationState(document) {
    // A visible stop control always wins: never capture a partial generation.
    if (firstVisible(document, STOP_SELECTOR)) return "generating";
    // ChatGPT has changed the send button's test id and accessible label over time.
    // Fall back only to an enabled submit control scoped to the actual composer form.
    if (firstVisible(document, SEND_SELECTOR) || hasEnabledComposerSubmit(document)) return "completed";
    return "unknown";
  }

  function isStopControl(element) {
    if (!element || typeof element.closest !== "function") return false;
    const control = element.closest(STOP_SELECTOR);
    return Boolean(control && isVisible(control));
  }

  function hasFinalResponseMarker(node) {
    if (!node || typeof node.closest !== "function") return false;
    const marker = node.closest("[data-final-response]");
    return Boolean(marker && isVisible(marker));
  }

  function shouldCaptureResponse(document, node, lastProcessedNode) {
    if (!node || node === lastProcessedNode) return false;
    // Never capture while ChatGPT exposes a visible stop control, even if an
    // earlier/retained response node still carries data-final-response.
    if (firstVisible(document, STOP_SELECTOR)) return false;
    // Current ChatGPT response bodies are nested in a visible
    // [data-final-response] container. This is a stronger completion signal
    // than composer buttons, whose labels/markup change across UI releases.
    if (hasFinalResponseMarker(node)) return true;
    return classifyGenerationState(document) === "completed";
  }

  return Object.freeze({
    STOP_SELECTOR,
    SEND_SELECTOR,
    COMPOSER_SELECTOR,
    classifyGenerationState,
    hasEnabledComposerSubmit,
    isStopControl,
    isVisible,
    shouldCaptureResponse
  });
});
