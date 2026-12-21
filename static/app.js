"use strict";

const objective = document.getElementById("objective");
const runButton = document.getElementById("run-button");
const result = document.getElementById("result");
const runState = document.getElementById("run-state");
const statusTitle = document.getElementById("status-title");
const statusDetail = document.getElementById("status-detail");
const statusDot = document.getElementById("status-dot");
const charCount = document.getElementById("char-count");

function setReady(ready, title, detail) {
  runButton.disabled = !ready;
  statusDot.classList.toggle("ready", ready);
  statusTitle.textContent = title;
  statusDetail.textContent = detail;
}

async function refreshStatus() {
  try {
    const response = await fetch("/api/status", { cache: "no-store" });
    const data = await response.json();
    if (data.ready) {
      setReady(true, "Backend configurado", "Modelo y clave detectados. La clave permanece en el backend.");
    } else {
      const missing = [];
      if (!data.api_key_configured) missing.push("OPENAI_API_KEY");
      if (!data.model_configured) missing.push("OPENAI_MODEL");
      setReady(false, "Falta configuración", "Configura en el terminal del backend: " + missing.join(" y ") + ".");
    }
  } catch (_error) {
    setReady(false, "Backend no disponible", "Inicia web_app.py desde el workspace experimental.");
  }
}

objective.addEventListener("input", () => {
  charCount.textContent = objective.value.length + " / 2000";
});

runButton.addEventListener("click", async () => {
  const text = objective.value.trim();
  if (!text || text.length > 2000 || runButton.disabled) return;

  runButton.disabled = true;
  runState.textContent = "Ejecutando…";
  result.textContent = "GPT está procesando el objetivo. CYBER controlará cualquier solicitud de herramienta.";
  try {
    const response = await fetch("/api/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ objective: text }),
      cache: "no-store",
    });
    const data = await response.json();
    if (!response.ok) {
      runState.textContent = "Ejecución rechazada o fallida.";
      result.textContent = JSON.stringify(data, null, 2);
      return;
    }
    runState.textContent = "Ejecución finalizada. Revisa status y evidencias; una respuesta no equivale por sí sola a aceptación.";
    result.textContent = JSON.stringify(data.result, null, 2);
  } catch (_error) {
    runState.textContent = "No se pudo completar la solicitud.";
    result.textContent = "No se recibió una respuesta válida del backend local.";
  } finally {
    await refreshStatus();
  }
});

refreshStatus();
