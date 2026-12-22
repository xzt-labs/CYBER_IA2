"use strict";

const mode = document.getElementById("mode");
const objective = document.getElementById("objective");
const token = document.getElementById("token");
const start = document.getElementById("start");
const stop = document.getElementById("stop");
const status = document.getElementById("status");
const activation = document.getElementById("activation");
const approval = document.getElementById("approval");
const command = document.getElementById("command");
const approve = document.getElementById("approve");
const reject = document.getElementById("reject");
const result = document.getElementById("result");
const assistantResponse = document.getElementById("assistant-response");
const diagnostics = document.getElementById("diagnostics");
const plan = document.getElementById("plan");

let pendingAction = null;
let active = false;

function updateState(state) {
  active = Boolean(state?.active);
  start.disabled = active;
  stop.disabled = !active;
  mode.disabled = active;
  objective.disabled = active;
  token.disabled = active;
  status.textContent = state?.status || (active ? "Sesión activa." : "Sesión inactiva.");
  activation.textContent = state?.activated
    ? "Activación: detectada; acepta mensajes CYBER:."
    : (active ? "Activación: pendiente de NEXUS-7 ACTIVAR CYBER." : "Activación: sesión inactiva.");
  if (state?.lastAssistantResponse) {
    assistantResponse.textContent = state.lastAssistantResponse.text;
  }
  if (diagnostics) {
    diagnostics.textContent = Array.isArray(state?.inputDiagnostics) && state.inputDiagnostics.length
      ? state.inputDiagnostics.map(item => JSON.stringify(item)).join("\n")
      : "Sin eventos del detector todavía. Inicia una sesión y envía la frase de activación en la pestaña vinculada.";
  }
  if (state?.result) result.textContent = JSON.stringify(state.result, null, 2);
  if (plan && state?.plan) {
    plan.textContent = JSON.stringify({ planning_only: true, execution_started: false,
      plan: state.plan, task_steps: state.planSteps || [] }, null, 2);
  }
  if (state?.pending) {
    pendingAction = state.pending;
    command.textContent = JSON.stringify(pendingAction, null, 2);
    approval.classList.remove("hidden");
  } else {
    pendingAction = null;
    approval.classList.add("hidden");
  }
}

start.addEventListener("click", async () => {
  start.disabled = true;
  status.textContent = "Validando y creando la sesión en CYBER…";
  try {
    const response = await chrome.runtime.sendMessage({
      type: "CYBER_START_SESSION",
      mode: mode.value,
      objective: objective.value,
      token: token.value
    });
    if (!response?.ok) throw new Error(response?.error || "No se pudo iniciar la sesión.");
    token.value = "";
    updateState(response.state);
  } catch (error) {
    status.textContent = error.message || "Error al iniciar.";
    start.disabled = false;
  }
});

stop.addEventListener("click", async () => {
  stop.disabled = true;
  status.textContent = "Deteniendo sesión…";
  try {
    const response = await chrome.runtime.sendMessage({ type: "CYBER_STOP_SESSION" });
    if (!response?.ok) throw new Error(response?.error || "No se pudo detener.");
    updateState(response.state);
  } catch (error) {
    status.textContent = error.message || "Error al detener.";
    stop.disabled = false;
  }
});

approve.addEventListener("click", async () => {
  if (!pendingAction) return;
  approve.disabled = true;
  try {
    const response = await chrome.runtime.sendMessage({
      type: "CYBER_APPROVE_ACTION",
      action_id: pendingAction.action_id
    });
    if (!response?.ok) throw new Error(response?.error || "CYBER rechazó la autorización.");
    updateState(response.state);
  } catch (error) {
    status.textContent = error.message || "No se pudo aprobar la orden.";
  } finally {
    approve.disabled = false;
  }
});

reject.addEventListener("click", async () => {
  if (!pendingAction) return;
  reject.disabled = true;
  try {
    const response = await chrome.runtime.sendMessage({
      type: "CYBER_REJECT_ACTION",
      action_id: pendingAction.action_id
    });
    if (!response?.ok) throw new Error(response?.error || "No se pudo rechazar.");
    updateState(response.state);
  } catch (error) {
    status.textContent = error.message || "No se pudo rechazar.";
  } finally {
    reject.disabled = false;
  }
});

chrome.runtime.onMessage.addListener((message) => {
  if (message?.type === "CYBER_PANEL_STATE") updateState(message.state);
});

chrome.runtime.sendMessage({ type: "CYBER_GET_STATE" }).then((response) => {
  if (response?.ok) updateState(response.state);
}).catch(() => {
  status.textContent = "No se pudo consultar el estado de CYBER Bridge.";
});
