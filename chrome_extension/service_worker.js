"use strict";

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (!message || !["CYBER_SEND_CAPTURE", "CYBER_EXECUTE_COMMAND"].includes(message.type)) return false;

  const extensionOrigin = "chrome-extension://" + chrome.runtime.id;
  if (sender.id !== chrome.runtime.id || sender.url !== extensionOrigin + "/popup.html") {
    sendResponse({ ok: false, error: "Origen interno no autorizado." });
    return false;
  }

  const token = message.token;
  if (typeof token !== "string" || token.length < 20 || token.length > 256) {
    sendResponse({ ok: false, error: "Token local no válido." });
    return false;
  }

  let endpoint;
  let body;
  if (message.type === "CYBER_SEND_CAPTURE") {
    const capture = message.capture;
    let sourceUrl;
    try { sourceUrl = new URL(capture && capture.url); } catch { sourceUrl = null; }
    if (!capture || typeof capture.text !== "string" || typeof capture.title !== "string"
        || !sourceUrl || capture.text.trim().length < 1 || capture.text.length > 20000
        || sourceUrl.protocol !== "https:" || sourceUrl.hostname !== "chatgpt.com") {
      sendResponse({ ok: false, error: "Datos de captura no válidos." });
      return false;
    }
    endpoint = "/api/capture";
    body = { ...capture, extension_id: chrome.runtime.id, token };
  } else {
    const command = message.command;
    if (!command || typeof command !== "object" || Array.isArray(command)) {
      sendResponse({ ok: false, error: "Orden no válida." });
      return false;
    }
    endpoint = "/api/command";
    body = { command, extension_id: chrome.runtime.id, token };
  }

  fetch("http://127.0.0.1:8765" + endpoint, {
    method: "POST",
    headers: { "Content-Type": "text/plain;charset=UTF-8" },
    body: JSON.stringify(body),
    cache: "no-store",
    credentials: "omit",
    redirect: "error"
  }).then(async (response) => {
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      sendResponse({ ok: false, error: data.error || "CYBER respondió HTTP " + response.status + "." });
      return;
    }
    if (message.type === "CYBER_SEND_CAPTURE" && data.accepted === true) {
      sendResponse({ ok: true, message: "Captura recibida por CYBER (" + data.characters + " caracteres)." });
      return;
    }
    if (message.type === "CYBER_EXECUTE_COMMAND" && data.result
        && data.result.protocolo === "CYBER_RESULT_V1") {
      sendResponse({ ok: true, result: data.result });
      return;
    }
    sendResponse({ ok: false, error: "Respuesta de CYBER no coincide con el protocolo esperado." });
  }).catch(() => {
    sendResponse({
      ok: false,
      error: "No se pudo conectar con CYBER en 127.0.0.1:8765. Comprueba que el servidor esté activo."
    });
  });
  return true;
});