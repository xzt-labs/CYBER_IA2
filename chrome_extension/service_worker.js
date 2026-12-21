"use strict";

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (!message || message.type !== "CYBER_SEND_CAPTURE") return false;

  const extensionOrigin = `chrome-extension://${chrome.runtime.id}`;
  if (sender.id !== chrome.runtime.id || sender.url !== `${extensionOrigin}/popup.html`) {
    sendResponse({ ok: false, error: "Origen interno no autorizado." });
    return false;
  }

  const capture = message.capture;
  const token = message.token;
  let sourceUrl;
  try {
    sourceUrl = new URL(capture && capture.url);
  } catch {
    sourceUrl = null;
  }

  if (!capture || typeof capture.text !== "string"
      || typeof capture.title !== "string" || !sourceUrl
      || capture.text.trim().length < 1 || capture.text.length > 20000
      || sourceUrl.protocol !== "https:" || sourceUrl.hostname !== "chatgpt.com"
      || typeof token !== "string" || token.length < 20 || token.length > 256) {
    sendResponse({ ok: false, error: "Datos de captura o token no válidos." });
    return false;
  }

  fetch("http://127.0.0.1:8765/api/capture", {
    method: "POST",
    headers: {
      "Content-Type": "text/plain;charset=UTF-8"
    },
    body: JSON.stringify({ ...capture, extension_id: chrome.runtime.id, token }),
    cache: "no-store",
    credentials: "omit",
    redirect: "error"
  }).then(async (response) => {
    const body = await response.json().catch(() => ({}));
    if (!response.ok || body.accepted !== true) {
      sendResponse({ ok: false, error: body.error || `CYBER respondió HTTP ${response.status} sin confirmar la captura.` });
      return;
    }
    sendResponse({
      ok: true,
      message: `Captura recibida por CYBER (${body.characters} caracteres).`
    });
  }).catch(() => {
    sendResponse({
      ok: false,
      error: "No se pudo conectar con CYBER en 127.0.0.1:8765. Comprueba que el servidor esté activo."
    });
  });
  return true;
});
