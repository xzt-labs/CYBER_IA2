"use strict";

const button = document.getElementById("capture");
const tokenInput = document.getElementById("token");
const status = document.getElementById("status");

button.addEventListener("click", async () => {
  const token = tokenInput.value;
  if (!token || token.length < 20 || token.length > 256) {
    status.textContent = "Introduce el token local válido.";
    return;
  }

  button.disabled = true;
  status.textContent = "Leyendo la última respuesta visible…";
  try {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!tab || !tab.id || !tab.url || !tab.url.startsWith("https://chatgpt.com/")) {
      throw new Error("Abre una conversación en https://chatgpt.com/.");
    }

    const captured = await chrome.tabs.sendMessage(tab.id, { type: "CYBER_CAPTURE_VISIBLE" });
    if (!captured || !captured.ok) {
      throw new Error(captured?.error || "No se pudo capturar la respuesta.");
    }

    status.textContent = "Enviando captura al backend local…";
    const delivered = await chrome.runtime.sendMessage({
      type: "CYBER_SEND_CAPTURE",
      capture: captured.capture,
      token
    });
    if (!delivered || !delivered.ok) {
      throw new Error(delivered?.error || "CYBER rechazó la captura.");
    }
    status.textContent = delivered.message;
    tokenInput.value = "";
  } catch (error) {
    status.textContent = error.message || "Error al capturar o enviar.";
  } finally {
    button.disabled = false;
  }
});
