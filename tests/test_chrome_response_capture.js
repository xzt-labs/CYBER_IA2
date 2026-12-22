"use strict";

const assert = require("node:assert/strict");
const {
  classifyGenerationState,
  isStopControl,
  shouldCaptureResponse
} = require("../chrome_extension/response_capture.js");

function control(testId, ariaLabel = "") {
  return {
    dataset: { testid: testId },
    getAttribute(name) {
      if (name === "data-testid") return testId;
      if (name === "aria-label") return ariaLabel;
      return null;
    },
    getBoundingClientRect() {
      return { width: 24, height: 24 };
    },
    ownerDocument: {
      defaultView: {
        getComputedStyle() {
          return { display: "block", visibility: "visible" };
        }
      }
    },
    closest(selector) {
      return selector.includes("stop") || selector.includes("Stop") ? this : null;
    }
  };
}

function fakeDocument({ stop = [], send = [] } = {}) {
  return {
    querySelectorAll(selector) {
      if (selector.includes('data-testid*="stop"') || selector.includes("stop generating")
          || selector.includes("detener generación") || selector.includes('aria-label="stop"')) {
        return stop;
      }
      return send;
    }
  };
}

assert.equal(
  classifyGenerationState(fakeDocument({ stop: [control("stop-button")], send: [control("send-button")] })),
  "generating",
  "A visible stop control takes precedence while generation is active."
);

assert.equal(
  classifyGenerationState(fakeDocument({ send: [control("send-button", "Send prompt")] })),
  "completed",
  "A visible send control identifies the completed/idle composer state."
);

assert.equal(
  classifyGenerationState(fakeDocument()),
  "unknown",
  "Unknown ChatGPT DOM states must fail closed."
);

assert.equal(
  isStopControl({ closest: () => control("stop-button") }),
  true,
  "The stop control can be recognized from a click target."
);


const assistantNode = {};
const marker = {
  getBoundingClientRect() {
    return { width: 600, height: 120 };
  },
  ownerDocument: {
    defaultView: {
      getComputedStyle() {
        return { display: "block", visibility: "visible" };
      }
    }
  }
};
const finalResponseNode = {
  closest(selector) {
    return selector === "[data-final-response]" ? marker : null;
  }
};
const generatingDocument = fakeDocument({ stop: [control("stop-button")] });
const completedDocument = fakeDocument({ send: [control("send-button", "Send prompt")] });

assert.equal(
  shouldCaptureResponse(generatingDocument, assistantNode, null),
  false,
  "A partial response must not be dispatched while generation is active."
);
assert.equal(
  shouldCaptureResponse(fakeDocument(), assistantNode, null),
  false,
  "An unrecognized UI state must fail closed."
);
assert.equal(
  shouldCaptureResponse(completedDocument, assistantNode, null),
  true,
  "A new response may be dispatched only after completion is positively identified."
);

assert.equal(
  shouldCaptureResponse(fakeDocument(), finalResponseNode, null),
  true,
  "A visible ChatGPT data-final-response container identifies a completed response."
);
assert.equal(
  shouldCaptureResponse(generatingDocument, finalResponseNode, null),
  false,
  "A visible stop control takes precedence over a retained final-response marker."
);
assert.equal(
  shouldCaptureResponse(completedDocument, assistantNode, assistantNode),
  false,
  "The same response node must not be dispatched twice."
);


const {
  ACTIVATION_PHRASE,
  classifyUserMessage,
  shouldProcessAssistantResponse
} = require("../chrome_extension/input_detection.js");

assert.equal(ACTIVATION_PHRASE, "NEXUS-7 ACTIVAR CYBER");
assert.equal(
  shouldProcessAssistantResponse(false, false),
  false,
  "Assistant responses are not processed before activation."
);
assert.equal(
  shouldProcessAssistantResponse(true, false),
  false,
  "Ordinary conversation replies after activation are ignored."
);
assert.equal(
  shouldProcessAssistantResponse(true, true),
  true,
  "Only a reply awaited after a registered CYBER instruction enters the protocol."
);
assert.equal(
  shouldProcessAssistantResponse(false, true),
  false,
  "A pending flag alone cannot bypass the activation gate."
);

assert.deepEqual(
  classifyUserMessage("NEXUS-7 ACTIVAR CYBER", false),
  { type: "activate" },
  "Only the exact activation phrase activates CYBER."
);
assert.deepEqual(
  classifyUserMessage("CYBER: revisa git", false),
  { type: "ignore" },
  "CYBER instructions are ignored before activation."
);
assert.deepEqual(
  classifyUserMessage("NEXUS-7 ACTIVAR CYBER", true),
  { type: "unrelated" },
  "Repeated activation does not reactivate CYBER and invalidates any pending response."
);
assert.deepEqual(
  classifyUserMessage("hola, ¿cómo estás?", true),
  { type: "unrelated" },
  "Ordinary conversation is ignored and invalidates any pending CYBER reply after activation."
);
assert.deepEqual(
  classifyUserMessage("CYBER:  revisa el estado del repositorio  ", true),
  { type: "instruction", text: "revisa el estado del repositorio" },
  "An activated CYBER-prefixed message is extracted without its prefix."
);
assert.deepEqual(
  classifyUserMessage("cyber: comprueba git status", true),
  { type: "instruction", text: "comprueba git status" },
  "The CYBER prefix is case-insensitive."
);
assert.deepEqual(
  classifyUserMessage("CYBER:", true),
  { type: "unrelated" },
  "An empty CYBER message cannot be mistaken for a response-triggering instruction."
);
assert.deepEqual(
  classifyUserMessage("CYBER: " + "x".repeat(8001), true),
  { type: "unrelated" },
  "Oversized CYBER messages cannot be mistaken for valid instructions."
);

console.log("Chrome response capture and input detection tests passed.");
