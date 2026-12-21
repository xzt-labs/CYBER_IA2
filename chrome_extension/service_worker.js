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
  if (!capture || typeof capture.text !== "string"
      || typeof capture.title !== "string" || typeof capture.url !== "string"
      || capture.text.length < 1 || capture.text.length > 20000
      || !capture.url.startsWith("https://chatgpt.com/")
      || typeof token !== "string" || token.length < 20 || token.length > 256) {
    sendResponse({ ok: false, error: "Datos de captura o token no válidos." });
    return false;
  }

  fetch("http://127.0.0.1:8765/api/capture", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "Authorization": `Bearer ${token}`,
      "X-CYBER-Extension-ID": chrome.runtime.id
    },
    body: JSON.stringify(capture),
    cache: "no-store"
  }).then(async (response) => {
    const body = await response.json().catch(() => ({}));
    if (!response.ok) {
      sendResponse({ ok: false, error: body.error || `CYBER respondió HTTP ${response.status}.` });
      return;
    }
    sendResponse({ ok: true, message: "Captura entregada al backend local CYBER." });
  }).catch(() => {
    sendResponse({
      ok: false,
      error: "No se pudo conectar con CYBER en 127.0.0.1:8765. Comprueba que el servidor esté activo."
    });
  });
  return true;
});
