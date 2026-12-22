"use strict";
const assert = require("node:assert/strict");
const { createHash, webcrypto } = require("node:crypto");
if (!globalThis.crypto) globalThis.crypto = webcrypto;
const { canonicalJson, parseCommand } = require("../chrome_extension/command_protocol.js");
const LAUNCHER = "<<<CYBER_EXECUTE_V1>>>";
const FENCE = String.fromCharCode(96).repeat(3);
const taskId = "chrome-test-task";
const payload = {
  protocolo: "CYBER_EXEC_V1", disparador: "EJECUTAR", task_id: taskId,
  action_id: "action-test-001", accion: { herramienta: "git.status", argumentos: {} }
};
const raw = JSON.stringify(payload, null, 2);
const fenced = FENCE + "json\n" + raw + "\n" + FENCE;
(async () => {
  for (const [label, body] of [["raw JSON after launcher", raw], ["fenced JSON block", fenced]]) {
    const command = await parseCommand(LAUNCHER + "\n" + body, taskId);
    const expected = createHash("sha256").update(canonicalJson(payload), "utf8").digest("hex");
    assert.equal(command.payload_hash, expected, label + " must produce the backend-compatible hash");
    assert.equal(command.accion.herramienta, "git.status");
  }
  const invalid = [
    ["missing launcher", raw],
    ["duplicate launcher", LAUNCHER + "\n" + raw + "\n" + LAUNCHER + "\n" + raw],
    ["trailing prose", LAUNCHER + "\n" + raw + "\nplease execute"],
    ["leading prose", "Do this: " + LAUNCHER + "\n" + raw],
    ["wrong task", LAUNCHER + "\n" + JSON.stringify({ ...payload, task_id: "other-task" })],
    ["forbidden tool", LAUNCHER + "\n" + JSON.stringify({ ...payload, accion: { herramienta: "shell.exec", argumentos: {} } })],
    ["extra field", LAUNCHER + "\n" + JSON.stringify({ ...payload, extra: true })],
    ["malformed JSON", LAUNCHER + "\n{not-json}"],
    ["wrong fence label", LAUNCHER + "\n" + FENCE + "text\n" + raw + "\n" + FENCE]
  ];
  for (const [label, input] of invalid) {
    await assert.rejects(() => parseCommand(input, taskId), undefined, label + " must be rejected");
  }
  console.log("Chrome command protocol tests passed.");
})().catch(error => { console.error(error); process.exitCode = 1; });
