"use strict";

(function installCyberInputDetection(root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.CYBER_INPUT_DETECTION = api;
})(globalThis, function createCyberInputDetection() {
  const ACTIVATION_PHRASE = "NEXUS-7 ACTIVAR CYBER";

  function classifyUserMessage(text, activated) {
    if (typeof text !== "string") return { type: "ignore" };
    const normalized = text.trim();
    if (normalized === ACTIVATION_PHRASE) {
      return { type: activated ? "already_activated" : "activate" };
    }
    if (!activated) return { type: "ignore" };
    const match = normalized.match(/^CYBER:\s*([\s\S]+)$/i);
    if (!match) return { type: "unrelated" };
    const instruction = match[1].trim();
    if (!instruction || instruction.length > 8000) return { type: "ignore" };
    return { type: "instruction", text: instruction };
  }

  function shouldProcessAssistantResponse(activated, awaitingCyberResponse) {
    return activated === true && awaitingCyberResponse === true;
  }

  return Object.freeze({
    ACTIVATION_PHRASE, classifyUserMessage, shouldProcessAssistantResponse
  });
});
