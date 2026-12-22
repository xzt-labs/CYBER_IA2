"use strict";

(function installCyberResponseCapture(root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.CYBER_RESPONSE_CAPTURE = api;
})(globalThis, function createCyberResponseCapture() {
  const STOP_SELECTOR = [
    'button[data-testid*="stop" i]',
    'button[aria-label*="stop generating" i]',
    'button[aria-label="stop" i]',
    'button[aria-label*="detener generación" i]',
    'button[aria-label*="detener respuesta" i]',
    'button[aria-label="detener" i]',
    'button[title*="stop generating" i]',
    'button[title*="detener generación" i]'
  ].join(", ");

  const SEND_SELECTOR = [
    'button[data-testid="send-button"]',
    'button[aria-label*="send prompt" i]',
    'button[aria-label*="send message" i]',
    'button[aria-label*="enviar mensaje" i]',
    'button[aria-label*="enviar indicación" i]'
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

  function classifyGenerationState(document) {
    if (firstVisible(document, STOP_SELECTOR)) return "generating";
    if (firstVisible(document, SEND_SELECTOR)) return "completed";
    return "unknown";
  }

  function isStopControl(element) {
    if (!element || typeof element.closest !== "function") return false;
    const control = element.closest(STOP_SELECTOR);
    return Boolean(control && isVisible(control));
  }

  function shouldCaptureResponse(document, node, lastProcessedNode) {
    return Boolean(node && node !== lastProcessedNode
      && classifyGenerationState(document) === "completed");
  }

  return Object.freeze({
    STOP_SELECTOR,
    SEND_SELECTOR,
    classifyGenerationState,
    isStopControl,
    isVisible,
    shouldCaptureResponse
  });
});
