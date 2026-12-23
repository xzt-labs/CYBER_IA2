"use strict";

const assert = require("node:assert/strict");
const detection = require("../chrome_extension/input_detection.js");

assert.deepEqual(
  detection.classifyUserMessage("NEXUS-7 ACTIVAR CYBER", false),
  { type: "activate" },
);
assert.deepEqual(
  detection.classifyUserMessage("NEXUS-7 ACTIVAR CYBER", true),
  { type: "unrelated" },
);
assert.deepEqual(
  detection.classifyUserMessage("CYBER: revisar git status", false),
  { type: "ignore" },
);
assert.deepEqual(
  detection.classifyUserMessage("CYBER: revisar git status", true),
  { type: "instruction", text: "revisar git status" },
);
assert.deepEqual(
  detection.classifyUserMessage(" cyber: revisar git status ", true),
  { type: "instruction", text: "revisar git status" },
);
assert.deepEqual(
  detection.classifyUserMessage("revisar git status", true),
  { type: "unrelated" },
);
assert.deepEqual(
  detection.classifyUserMessage("CYBER:   ", true),
  { type: "unrelated" },
);
assert.deepEqual(
  detection.classifyUserMessage("CYBER: " + "x".repeat(8001), true),
  { type: "unrelated" },
);
assert.deepEqual(detection.classifyUserMessage(null, true), { type: "ignore" });

assert.equal(detection.shouldProcessAssistantResponse(true, true), true);
assert.equal(detection.shouldProcessAssistantResponse(false, true), false);
assert.equal(detection.shouldProcessAssistantResponse(true, false), false);

process.stdout.write("Chrome input detection tests: OK\n");
