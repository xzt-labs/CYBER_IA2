"use strict";

const captureButton = document.getElementById("capture");
const sendButton = document.getElementById("send");
const tokenInput = document.getElementById("token");
const preview = document.getElementById("preview");
const status = document.getElementById("status");

let pendingCapture = null;

captureButton.addEventListener("click", async () => {
  pendingCapture = null;
  preview.value = "";
  sendButton.disabled = true;
  captureButton.disabled = true;
  status.textContent = "Preparando captura desde la pestaña activa…";

  try {
    const [tab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
    if (!tab || !Number.isInteger(tab.id) || !tab.url) {
      throw new Error("No se pudo identificar la pestaña activa.");
    }

    const source = new URL(tab.url);
    if (source.protocol !== "https:" || source.hostname !== "chatgpt.com") {
      throw new Error("Abre una conversación en https://chatgpt.com/.");
    }

    // Do not depend on a manifest content script having been injected earlier.
    // activeTab grants this only after the user opens the extension action.
    try {
      await chrome.scripting.executeScript({
        target: { tabId: tab.id },
        files: ["content_script.js"]
      });
    } catch (error) {
      throw new Error(
        "Chrome no pudo inyectar el lector en esta pestaña. Recarga la extensión y ChatGPT. Detalle: "
        + (error?.message || "inyección rechazada")
      );
    }

    let captured;
    try {
      captured = await chrome.tabs.sendMessage(
        tab.id,
        { type: "CYBER_CAPTURE_VISIBLE" }
      );
    } catch (error) {
      throw new Error(
        "El lector se inyectó, pero no respondió al mensaje. Cierra y vuelve a abrir el popup. Detalle: "
        + (error?.message || "sin receptor")
      );
    }

    if (!captured || !captured.ok || !captured.capture) {
      throw new Error(captured?.error || "No se pudo capturar la respuesta.");
    }

    pendingCapture = captured.capture;
    preview.value = pendingCapture.text;
    sendButton.disabled = false;
    status.textContent = "Captura preparada. Revisa el texto y confirma el envío.";
  } catch (error) {
    status.textContent = error.message || "Error al capturar la respuesta.";
  } finally {
    captureButton.disabled = false;
  }
});

sendButton.addEventListener("click", async () => {
  if (!pendingCapture) {
    status.textContent = "Primero captura una respuesta.";
    return;
  }

  const token = tokenInput.value.trim();
  if (token.length < 20 || token.length > 256) {
    status.textContent = "Introduce el token local válido.";
    tokenInput.focus();
    return;
  }

  sendButton.disabled = true;
  captureButton.disabled = true;
  status.textContent = "Enviando la captura confirmada al backend local…";

  try {
    const delivered = await chrome.runtime.sendMessage({
      type: "CYBER_SEND_CAPTURE",
      capture: pendingCapture,
      token
    });
    if (!delivered || !delivered.ok) {
      throw new Error(delivered?.error || "CYBER rechazó la captura.");
    }

    pendingCapture = null;
    preview.value = "";
    tokenInput.value = "";
    status.textContent = delivered.message;
  } catch (error) {
    status.textContent = error.message || "No se pudo enviar la captura.";
    sendButton.disabled = !pendingCapture;
  } finally {
    captureButton.disabled = false;
  }
});
