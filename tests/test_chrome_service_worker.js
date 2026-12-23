"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const crypto = require("node:crypto").webcrypto;
const inputDetection = require("../chrome_extension/input_detection.js");

const EXTENSION_ID = "test-extension";
const TOKEN = "test-local-token-at-least-twenty-characters";
const TASK_ID = "chrome-session-test";
const TAB_ID = 17;

function makeHarness(initialState, fetchHandler) {
  let storedState = structuredClone(initialState);
  let messageListener = null;
  const fetchCalls = [];
  const tabMessages = [];
  let alarmListener = null;
  const chrome = {
    runtime: {
      id: EXTENSION_ID,
      onInstalled: { addListener() {} },
      onMessage: { addListener(listener) { messageListener = listener; } },
      sendMessage: async () => ({ ok: true }),
    },
    storage: {
      session: {
        get: async key => ({ [key]: structuredClone(storedState) }),
        set: async value => { storedState = structuredClone(value.cyberSession); },
      },
    },
    alarms: {
      create() {},
      clear: async () => true,
      onAlarm: { addListener(listener) { alarmListener = listener; } },
    },
    tabs: {
      onRemoved: { addListener() {} },
      sendMessage: async (tabId, message) => {
        tabMessages.push({ tabId, message });
        return { ok: true };
      },
      query: async () => [{ id: TAB_ID, url: "https://chatgpt.com/" }],
      get: async id => ({ id, url: "https://chatgpt.com/" }),
    },
    scripting: { executeScript: async () => [] },
    sidePanel: { setPanelBehavior: async () => ({}) },
  };
  const fetch = async (url, options) => {
    const parsed = new URL(url);
    const body = JSON.parse(options.body);
    fetchCalls.push({ path: parsed.pathname, body });
    const payload = await fetchHandler(parsed.pathname, body);
    return {
      ok: payload.status >= 200 && payload.status < 300,
      status: payload.status,
      json: async () => payload.body,
    };
  };
  const context = {
    chrome, fetch, importScripts() {},
    CYBER_INPUT_DETECTION: inputDetection,
    URL, crypto, console, setTimeout, clearTimeout,
    TextEncoder, TextDecoder, AbortController, AbortSignal,
    structuredClone,
  };
  vm.runInNewContext(
    fs.readFileSync(path.join(__dirname, "../chrome_extension/service_worker.js"), "utf8"),
    context,
    { filename: "service_worker.js" },
  );
  if (typeof messageListener !== "function") throw new Error("service worker did not register its message listener");
  const send = (message, sender) => new Promise((resolve, reject) => {
    let settled = false;
    const finish = value => {
      if (settled) return;
      settled = true;
      resolve(value);
    };
    try {
      const keepAlive = messageListener(message, sender, finish);
      if (keepAlive !== true && !settled) finish(undefined);
      setTimeout(() => {
        if (!settled) reject(new Error("service worker message timed out"));
      }, 3000);
    } catch (error) {
      reject(error);
    }
  });
  return {
    send,
    getState: () => structuredClone(storedState),
    fetchCalls,
    tabMessages,
    fireAlarm: alarm => alarmListener?.(alarm),
  };
}

const contentSender = {
  id: EXTENSION_ID,
  tab: { id: TAB_ID },
  url: "https://chatgpt.com/c/test",
};
const panelSender = {
  id: EXTENSION_ID,
  url: "chrome-extension://test-extension/panel.html",
};

async function testActivationUpdatesState() {
  const harness = makeHarness({
    active: true, activated: false, taskId: TASK_ID, tabId: TAB_ID,
    token: TOKEN, mode: "supervised", userInputs: [], pendingModelRequest: null,
  }, async pathname => {
    assert.equal(pathname, "/api/session/activate");
    return { status: 200, body: { activated: true } };
  });
  const response = await harness.send({
    type: "CYBER_ACTIVATION_DETECTED", task_id: TASK_ID,
  }, contentSender);
  assert.equal(response.ok, true);
  assert.equal(harness.getState().activated, true);
  assert.equal(harness.fetchCalls[0].body.phrase, "NEXUS-7 ACTIVAR CYBER");
}

async function testUserInstructionSubmitsCoreTaskAndReturnsCompletedResult() {
  const completedTask = {
    status: "completed",
    task_id: "chrome-execution-test",
    plan: [],
    completed_steps: ["inspect_git"],
    pending_steps: [],
    results: { inspect_git: { status: "completed", output: "{\"status\":\"\"}" } },
    execution: { provider: "test-executor", model: "test-model" },
    scope: { workspace: "/home/private/workspace", access: "read-only" },
    context: { private_marker: "must-not-reach-provider" },
  };
  const harness = makeHarness({
    active: true, activated: true, taskId: TASK_ID, tabId: TAB_ID,
    token: TOKEN, mode: "autonomous", userInputs: [], pendingModelRequest: null,
    taskRuntimeConfigured: true, tasksEnabled: true,
  }, async pathname => {
    if (pathname === "/api/session/input") return { status: 200, body: { accepted: true } };
    if (pathname === "/api/task/submit") {
      return {
        status: 200,
        body: {
          execution_started: true,
          execution_id: "chrome-execution-test",
          task_status: "completed",
          task: completedTask,
          plan: { plan_id: "plan-test" },
          pending_approval: null,
        },
      };
    }
    throw new Error("unexpected backend route " + pathname);
  });
  const response = await harness.send({
    type: "CYBER_USER_INPUT",
    task_id: TASK_ID,
    input_id: "input-test-1",
    text: "inspect the current Git status",
  }, contentSender);
  assert.equal(response.ok, true);
  assert.equal(response.execution_started, true);
  assert.equal(response.task_status, "completed");
  const state = harness.getState();
  assert.equal(state.task.status, "completed");
  assert.equal(state.executionId, "chrome-execution-test");
  assert.equal(state.pendingApproval, null);
  assert.deepEqual(harness.fetchCalls.map(call => call.path), [
    "/api/session/input", "/api/task/submit",
  ]);
  assert.equal(harness.fetchCalls[0].body.input_id, "input-test-1");
  assert.equal(harness.fetchCalls[0].body.text, "CYBER: inspect the current Git status");
  assert.equal(harness.fetchCalls[1].body.input_id, "input-test-1");
  assert.equal(harness.fetchCalls[1].body.objective, "inspect the current Git status");
  assert.equal(harness.tabMessages.length, 2);
  assert.equal(harness.tabMessages[0].message.type, "CYBER_RETURN_RESULT");
  assert.equal(harness.tabMessages[1].message.type, "CYBER_TASK_STATE_CHANGED");
  assert.match(harness.tabMessages[0].message.text, /CYBER_TASK_RESULT_V1/);
  assert.doesNotMatch(harness.tabMessages[0].message.text, /\/home\/private\/workspace/);
  assert.doesNotMatch(harness.tabMessages[0].message.text, /must-not-reach-provider/);
}

async function testPanelApprovalCallsCoreApprovalEndpointAndReturnsState() {
  const completedTask = {
    status: "completed",
    task_id: "chrome-execution-test",
    plan: [],
    completed_steps: ["inspect_git"],
    pending_steps: [],
    results: {},
    execution: { provider: "test-executor", model: "test-model" },
  };
  const harness = makeHarness({
    active: true, activated: true, taskId: TASK_ID, tabId: TAB_ID,
    token: TOKEN, mode: "supervised", userInputs: [],
    executionId: "chrome-execution-test",
    pendingApproval: { approval_id: "a".repeat(32), step_id: "inspect_git" },
    task: { status: "blocked" },
  }, async pathname => {
    assert.equal(pathname, "/api/task/approve");
    return {
      status: 200,
      body: {
        execution_started: true,
        execution_id: "chrome-execution-test",
        task: completedTask,
        task_status: "completed",
        pending_approval: null,
      },
    };
  });
  const response = await harness.send({
    type: "CYBER_APPROVE_TASK_STEP",
    task_id: TASK_ID,
    execution_id: "chrome-execution-test",
    approval_id: "a".repeat(32),
  }, panelSender);
  assert.equal(response.ok, true);
  assert.equal(response.approved, true);
  assert.equal(response.state.task.status, "completed");
  assert.equal(harness.getState().pendingApproval, null);
  assert.equal(harness.fetchCalls[0].body.execution_id, "chrome-execution-test");
  assert.equal(harness.tabMessages.length, 2);
  assert.equal(harness.tabMessages[0].message.type, "CYBER_RETURN_RESULT");
  assert.equal(harness.tabMessages[1].message.type, "CYBER_TASK_STATE_CHANGED");
}

async function testPanelRejectionCallsCoreAndLeavesTaskBlocked() {
  const harness = makeHarness({
    active: true, activated: true, taskId: TASK_ID, tabId: TAB_ID,
    token: TOKEN, mode: "supervised", executionId: "chrome-execution-test",
    pendingApproval: { approval_id: "c".repeat(32), step_id: "inspect_git" },
    task: { status: "blocked" },
  }, async pathname => {
    assert.equal(pathname, "/api/task/reject");
    return {
      status: 200,
      body: {
        rejected: true,
        execution_id: "chrome-execution-test",
        task_status: "cancelled",
        task: { status: "cancelled", results: {} },
        rejected_approval: { approval_id: "c".repeat(32) },
      },
    };
  });
  const response = await harness.send({
    type: "CYBER_REJECT_TASK_STEP",
    task_id: TASK_ID,
    execution_id: "chrome-execution-test",
    approval_id: "c".repeat(32),
  }, panelSender);
  assert.equal(response.ok, true);
  assert.equal(response.approved, false);
  assert.equal(response.state.pendingApproval, null);
  assert.match(response.state.status, /cancelada/i);
  assert.equal(response.state.task.status, "cancelled");
  assert.equal(harness.getState().task.status, "cancelled");
}

async function testProviderIsPolledPromptlyDuringTaskPlanning() {
  const requestId = "c".repeat(32);
  let resolveProviderResponse;
  const providerResponseReceived = new Promise(resolve => { resolveProviderResponse = resolve; });
  const harness = makeHarness({
    active: true, activated: true, taskId: TASK_ID, tabId: TAB_ID,
    token: TOKEN, mode: "autonomous", userInputs: [],
    pendingModelRequest: null, pendingApproval: null,
    planning: false, task: null, completedProviderRequestIds: [],
  }, async pathname => {
    if (pathname === "/api/session/input") {
      return { status: 200, body: { accepted: true } };
    }
    if (pathname === "/api/task/submit") {
      await providerResponseReceived;
      return {
        status: 200,
        body: {
          execution_started: true,
          execution_id: "chrome-execution-provider-poll",
          task_status: "completed",
          plan: { plan_id: "plan-provider-poll" },
          task: { status: "completed", objective: "Inspect Git status", plan: [], results: [] },
          pending_approval: null,
        },
      };
    }
    if (pathname === "/api/model/poll") {
      return {
        status: 200,
        body: {
          request: {
            protocol: "CYBER_MODEL_REQUEST_V1",
            task_id: TASK_ID,
            request_id: requestId,
            envelope: {
              protocol: "CYBER_MODEL_EXCHANGE_V1",
              messages: [{ role: "system", content: "Return a valid plan." }],
            },
          },
        },
      };
    }
    if (pathname === "/api/model/respond") {
      resolveProviderResponse();
      return { status: 200, body: { accepted: true } };
    }
    throw new Error("unexpected backend path " + pathname);
  });

  const inputPromise = harness.send({
    type: "CYBER_USER_INPUT", task_id: TASK_ID,
    input_id: "input-provider-poll", text: "inspect the current Git status",
  }, contentSender);

  const deadline = Date.now() + 5000;
  let providerMessage = null;
  while (Date.now() < deadline) {
    providerMessage = harness.tabMessages.find(item =>
      item.message.type === "CYBER_RETURN_RESULT"
      && item.message.providerRequestId === requestId
    );
    if (providerMessage) break;
    await new Promise(resolve => setTimeout(resolve, 20));
  }
  assert.ok(providerMessage, "provider request should be delivered without waiting for the 30-second alarm");
  assert.ok(providerMessage.message.text.includes("CYBER_PROVIDER_REQUEST_ID:" + requestId));

  const accepted = await harness.send({
    type: "CYBER_ASSISTANT_RESPONSE",
    task_id: TASK_ID,
    response_id: "response-provider-poll",
    request_id: requestId,
    text: "{\"plan\":\"valid\"}",
  }, contentSender);
  assert.equal(accepted.ok, true);

  const taskResponse = await inputPromise;
  assert.equal(taskResponse.ok, true);
  assert.equal(taskResponse.task_status, "completed");
  assert.ok(harness.getState().completedProviderRequestIds.includes(requestId));
  assert.ok(harness.fetchCalls.some(call => call.path === "/api/model/poll"));
}

async function testUserInputIsBlockedWhileAnotherTaskIsPlanning() {
  const harness = makeHarness({
    active: true, activated: true, taskId: TASK_ID, tabId: TAB_ID,
    token: TOKEN, mode: "autonomous", userInputs: [],
    pendingModelRequest: null, pendingApproval: null,
    planning: true, task: null,
  }, async () => {
    throw new Error("busy input must not call the backend");
  });
  const response = await harness.send({
    type: "CYBER_USER_INPUT",
    task_id: TASK_ID,
    input_id: "input-while-busy",
    text: "inspect the current Git status",
  }, contentSender);
  assert.equal(response.ok, false);
  assert.equal(response.busy, true);
  assert.equal(harness.fetchCalls.length, 0);
  assert.equal(harness.getState().active, true);
}

async function testConcurrentUserInputsAreSerialized() {
  let releaseRegistration;
  const registrationGate = new Promise(resolve => { releaseRegistration = resolve; });
  const harness = makeHarness({
    active: true, activated: true, taskId: TASK_ID, tabId: TAB_ID,
    token: TOKEN, mode: "autonomous", userInputs: [],
    pendingModelRequest: null, pendingApproval: null,
    planning: false, task: null,
  }, async pathname => {
    if (pathname === "/api/session/input") {
      await registrationGate;
      return { status: 200, body: { accepted: true } };
    }
    if (pathname === "/api/task/submit") {
      return { status: 503, body: { error: "runtime unavailable" } };
    }
    throw new Error("unexpected backend path " + pathname);
  });

  const firstPromise = harness.send({
    type: "CYBER_USER_INPUT", task_id: TASK_ID,
    input_id: "input-concurrent-1", text: "inspect the current Git status",
  }, contentSender);
  await new Promise(resolve => setTimeout(resolve, 0));
  const second = await harness.send({
    type: "CYBER_USER_INPUT", task_id: TASK_ID,
    input_id: "input-concurrent-2", text: "inspect the current Git status again",
  }, contentSender);
  assert.equal(second.ok, false);
  assert.equal(second.busy, true);
  assert.equal(harness.fetchCalls.length, 1);

  releaseRegistration();
  const first = await firstPromise;
  assert.equal(first.ok, false);
  assert.equal(harness.getState().planning, false);
  assert.equal(harness.fetchCalls.filter(call => call.path === "/api/task/submit").length, 1);
}

async function testStopDuringSessionCreationCancelsThePendingStart() {
  let releaseCreate;
  const createGate = new Promise(resolve => { releaseCreate = resolve; });
  const harness = makeHarness({ active: false, status: "Sesión inactiva." }, async pathname => {
    if (pathname === "/api/session") {
      await createGate;
      return {
        status: 200,
        body: {
          message: "CYBER session contract",
          task_runtime_configured: true,
          tasks_enabled: true,
        },
      };
    }
    if (pathname === "/api/session/stop") {
      return { status: 200, body: { stopped: true } };
    }
    throw new Error("unexpected backend path " + pathname);
  });

  const startPromise = harness.send({
    type: "CYBER_START_SESSION",
    objective: "Inspect Git status",
    mode: "autonomous",
    token: TOKEN,
  }, panelSender);
  await new Promise(resolve => setTimeout(resolve, 0));
  const stopPromise = harness.send({ type: "CYBER_STOP_SESSION" }, panelSender);
  await new Promise(resolve => setTimeout(resolve, 0));
  releaseCreate();
  const stop = await stopPromise;
  assert.equal(stop.ok, true);
  const start = await startPromise;
  assert.equal(start.ok, false);
  assert.equal(harness.getState().active, false);
  assert.equal(Object.hasOwn(harness.getState(), "token"), false);
  assert.ok(harness.fetchCalls.some(call => call.path === "/api/session/stop"));
  assert.equal(harness.tabMessages.some(item =>
    item.message.type === "CYBER_START_SESSION"
  ), false);
}

async function testOldStopDoesNotStopAReplacementSession() {
  let releaseStop;
  const stopGate = new Promise(resolve => { releaseStop = resolve; });
  const harness = makeHarness({
    active: true, activated: true, taskId: "chrome-old-session",
    tabId: TAB_ID, token: TOKEN, mode: "autonomous",
    pendingModelRequest: null, pendingApproval: null,
  }, async pathname => {
    if (pathname === "/api/session/stop") {
      await stopGate;
      return { status: 200, body: { stopped: true } };
    }
    if (pathname === "/api/session") {
      return {
        status: 200,
        body: {
          message: "new CYBER session contract",
          task_runtime_configured: true,
          tasks_enabled: true,
        },
      };
    }
    throw new Error("unexpected backend path " + pathname);
  });

  const stopPromise = harness.send({ type: "CYBER_STOP_SESSION" }, panelSender);
  const stopDeadline = Date.now() + 1000;
  while (Date.now() < stopDeadline
      && !harness.fetchCalls.some(call => call.path === "/api/session/stop")) {
    await new Promise(resolve => setTimeout(resolve, 5));
  }
  assert.ok(harness.fetchCalls.some(call => call.path === "/api/session/stop"));

  const start = await harness.send({
    type: "CYBER_START_SESSION",
    objective: "Inspect Git status",
    mode: "autonomous",
    token: "replacement-session-token-123456",
  }, panelSender);
  assert.equal(start.ok, true);
  const replacementTaskId = harness.getState().taskId;
  assert.notEqual(replacementTaskId, "chrome-old-session");

  releaseStop();
  const stopped = await stopPromise;
  assert.equal(stopped.ok, true);
  assert.equal(harness.getState().active, true);
  assert.equal(harness.getState().taskId, replacementTaskId);
  assert.equal(harness.tabMessages.some(item =>
    item.message.type === "CYBER_STOP_LISTENING"
  ), false);
}

async function testExpiredProviderRequestStopsSessionAndClearsPendingState() {
  const harness = makeHarness({
    active: true, activated: true, taskId: TASK_ID, tabId: TAB_ID,
    token: TOKEN, mode: "autonomous",
    pendingModelRequest: {
      task_id: TASK_ID, request_id: "d".repeat(32),
      expiresAt: Date.now() - 1000,
    },
  }, async pathname => {
    assert.equal(pathname, "/api/session/stop");
    return { status: 200, body: { stopped: true } };
  });
  harness.fireAlarm({ name: "cyber-provider-poll" });
  await new Promise(resolve => setTimeout(resolve, 25));
  const state = harness.getState();
  assert.equal(state.active, false);
  assert.equal(state.pendingModelRequest, null);
  assert.equal(Object.hasOwn(state, "token"), false);
  assert.equal(harness.fetchCalls.length, 1);
  assert.equal(harness.fetchCalls[0].path, "/api/session/stop");
}

async function testProviderResponseRequiresExactRequestCorrelation() {
  const requestId = "a".repeat(32);
  const harness = makeHarness({
    active: true, activated: true, taskId: TASK_ID, tabId: TAB_ID,
    token: TOKEN, mode: "autonomous",
    pendingModelRequest: {
      task_id: TASK_ID, request_id: requestId,
      expiresAt: Date.now() + 60000,
    },
    completedProviderRequestIds: [],
    processedResponseIds: [],
  }, async (pathname, body) => {
    assert.equal(pathname, "/api/model/respond");
    assert.equal(body.request_id, requestId);
    return { status: 200, body: { accepted: true } };
  });

  const wrong = await harness.send({
    type: "CYBER_ASSISTANT_RESPONSE",
    task_id: TASK_ID,
    response_id: "response-wrong",
    request_id: "b".repeat(32),
    text: "This response belongs to another request.",
  }, contentSender);
  assert.equal(wrong.ok, false);
  assert.equal(harness.fetchCalls.length, 0);
  assert.equal(harness.getState().pendingModelRequest.request_id, requestId);

  const accepted = await harness.send({
    type: "CYBER_ASSISTANT_RESPONSE",
    task_id: TASK_ID,
    response_id: "response-correct",
    request_id: requestId,
    text: "{\"plan\":\"valid\"}",
  }, contentSender);
  assert.equal(accepted.ok, true);
  assert.equal(harness.fetchCalls.length, 1);
  assert.equal(harness.getState().pendingModelRequest, null);
  assert.ok(harness.getState().completedProviderRequestIds.includes(requestId));

  const duplicate = await harness.send({
    type: "CYBER_ASSISTANT_RESPONSE",
    task_id: TASK_ID,
    response_id: "response-duplicate",
    request_id: requestId,
    text: "{\"plan\":\"valid\"}",
  }, contentSender);
  assert.equal(duplicate.ok, true);
  assert.equal(duplicate.duplicate, true);
  assert.equal(harness.fetchCalls.length, 1);
}

async function testApprovalMessageFromChatGPTTabIsRejected() {
  const harness = makeHarness({
    active: true, activated: true, taskId: TASK_ID, tabId: TAB_ID,
    token: TOKEN, mode: "supervised", executionId: "chrome-execution-test",
    pendingApproval: { approval_id: "b".repeat(32) },
  }, async () => {
    throw new Error("approval from content tab must not reach backend");
  });
  const response = await harness.send({
    type: "CYBER_APPROVE_TASK_STEP",
    task_id: TASK_ID,
    execution_id: "chrome-execution-test",
    approval_id: "b".repeat(32),
  }, contentSender);
  assert.equal(response.ok, false);
  assert.equal(harness.fetchCalls.length, 0);
}

async function testStopSessionClearsStoredToken() {
  const harness = makeHarness({
    active: true, activated: true, taskId: TASK_ID, tabId: TAB_ID,
    token: TOKEN, mode: "supervised", pendingModelRequest: null,
    pendingApproval: null,
  }, async pathname => {
    assert.equal(pathname, "/api/session/stop");
    return { status: 200, body: { stopped: true } };
  });
  const response = await harness.send({ type: "CYBER_STOP_SESSION" }, panelSender);
  assert.equal(response.ok, true);
  assert.equal(harness.getState().active, false);
  assert.equal(Object.hasOwn(harness.getState(), "token"), false);
  assert.equal(harness.fetchCalls[0].body.token, TOKEN);
}

(async () => {
  await testActivationUpdatesState();
  await testStopSessionClearsStoredToken();
  await testUserInstructionSubmitsCoreTaskAndReturnsCompletedResult();
  await testPanelApprovalCallsCoreApprovalEndpointAndReturnsState();
  await testPanelRejectionCallsCoreAndLeavesTaskBlocked();
  await testProviderResponseRequiresExactRequestCorrelation();
  await testExpiredProviderRequestStopsSessionAndClearsPendingState();
  await testStopDuringSessionCreationCancelsThePendingStart();
  await testOldStopDoesNotStopAReplacementSession();
  await testProviderIsPolledPromptlyDuringTaskPlanning();
  await testUserInputIsBlockedWhileAnotherTaskIsPlanning();
  await testConcurrentUserInputsAreSerialized();
  await testApprovalMessageFromChatGPTTabIsRejected();
  process.stdout.write("13 Chrome service-worker integration tests passed.\n");
})().catch(error => {
  process.stderr.write((error && error.stack) || String(error));
  process.exitCode = 1;
});
