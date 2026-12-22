"use strict";

const assert = require("node:assert/strict");
const {
  classifyGenerationState,
  isStopControl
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

console.log("Chrome response capture state tests passed.");
