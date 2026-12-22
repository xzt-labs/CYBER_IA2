"use strict";
(function installCyberCommandProtocol(root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.CYBER_COMMAND_PROTOCOL = api;
})(globalThis, function createCyberCommandProtocol() {
  const LAUNCHER = "<<<CYBER_EXECUTE_V1>>>";
  const FENCE = String.fromCharCode(96).repeat(3);
  function canonicalJson(value) {
    if (Array.isArray(value)) return "[" + value.map(canonicalJson).join(",") + "]";
    if (value && typeof value === "object") return "{" + Object.keys(value).sort().map(
      key => JSON.stringify(key) + ":" + canonicalJson(value[key])
    ).join(",") + "}";
    return JSON.stringify(value);
  }
  function extractPayload(text) {
    if (typeof text !== "string" || text.split(LAUNCHER).length - 1 !== 1) {
      throw new Error("Se requiere exactamente un lanzador CYBER_EXECUTE_V1.");
    }
    const launcherIndex = text.indexOf(LAUNCHER);
    if (text.slice(0, launcherIndex).trim()) {
      throw new Error("No se permite texto antes del lanzador de ejecución.");
    }
    const remainder = text.slice(launcherIndex + LAUNCHER.length).trim();
    let jsonText = remainder;
    if (remainder.startsWith(FENCE)) {
      const match = remainder.match(/^\x60\x60\x60json[ \t]*\r?\n?([\s\S]*?)\r?\n?\x60\x60\x60$/i);
      if (!match) throw new Error("La orden debe contener un único bloque Markdown json sin texto adicional.");
      jsonText = match[1].trim();
    } else if (remainder.startsWith("\x60\x60\x60")) {
      throw new Error("El bloque de orden debe usar la etiqueta json.");
    }
    try { return JSON.parse(jsonText); }
    catch { throw new Error("JSON de orden no válido o con contenido adicional."); }
  }
  async function sha256Hex(value) {
    if (!globalThis.crypto?.subtle) throw new Error("SHA-256 no está disponible en este contexto.");
    const digest = await globalThis.crypto.subtle.digest("SHA-256", new TextEncoder().encode(value));
    return Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, "0")).join("");
  }
  async function parseCommand(text, taskId) {
    const command = extractPayload(text);
    const keys = ["protocolo", "disparador", "task_id", "action_id", "accion"];
    if (!command || typeof command !== "object" || Array.isArray(command)
        || Object.keys(command).sort().join("|") !== [...keys].sort().join("|")
        || command.protocolo !== "CYBER_EXEC_V1" || command.disparador !== "EJECUTAR"
        || command.task_id !== taskId || typeof command.action_id !== "string"
        || !/^[A-Za-z0-9._:-]{1,128}$/.test(command.action_id)
        || !command.accion || typeof command.accion !== "object" || Array.isArray(command.accion)
        || Object.keys(command.accion).sort().join("|") !== "argumentos|herramienta"
        || command.accion.herramienta !== "git.status"
        || !command.accion.argumentos || typeof command.accion.argumentos !== "object"
        || Array.isArray(command.accion.argumentos) || Object.keys(command.accion.argumentos).length) {
      throw new Error("Orden fuera del contrato activo; solo git.status sin argumentos está permitido.");
    }
    command.payload_hash = await sha256Hex(canonicalJson(command));
    return command;
  }
  return Object.freeze({ canonicalJson, extractPayload, parseCommand });
});
