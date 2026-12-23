"use strict";

if (!globalThis.__CYBER_PROVIDER_RUNTIME__) {
  const runtime = {
    active: false, taskId: null, sessionGeneration: 0, conversationPath: null, observer: null,
    debounce: null, lastProcessedNode: null, lastProcessedUserNode: null,
    cancelled: false, activated: false, providerSubmittedTexts: new Set(),
    pendingProviderRequest: null, queuedInstruction: null,
    queuedInstructionReady: false,
    responseIdsByNode: new WeakMap(),
    processedUserNodes: new WeakSet(), retryTimer: null, responseRetryTimer: null,
    lastDiagnostic: ""
  };
  globalThis.__CYBER_PROVIDER_RUNTIME__ = runtime;

  function assistantNodes() {
    const modern = Array.from(document.querySelectorAll(
      '[data-chatgpt-assistant-response] [data-response-body]'
    ));
    return modern.length ? modern :
      Array.from(document.querySelectorAll('[data-message-author-role="assistant"]'));
  }
  function userNodes() {
    const primary = Array.from(document.querySelectorAll('[data-message-author-role="user"]'));
    if (primary.length) return primary;
    return Array.from(document.querySelectorAll('[data-testid*="conversation-turn"]'))
      .filter(node => node.querySelector('[data-message-author-role="user"]'));
  }
  function reportDiagnostic(stage, detail = {}) {
    const diagnostic = {
      type: "CYBER_INPUT_DIAGNOSTIC", task_id: runtime.taskId, stage,
      userNodeCount: userNodes().length,
      timestamp: new Date().toISOString(), ...detail
    };
    runtime.lastDiagnostic = stage;
    return chrome.runtime.sendMessage(diagnostic).catch(() => null);
  }
  function scheduleInputRetry() {
    if (!runtime.active || runtime.retryTimer) return;
    runtime.retryTimer = setTimeout(() => {
      runtime.retryTimer = null;
      inspectUserInput().catch(() => {});
    }, 1000);
  }
  function markUserNodeProcessed(node) {
    runtime.processedUserNodes.add(node);
    runtime.lastProcessedUserNode = node;
  }
  function visibleText(node) {
    if (!node) return "";
    const rect = node.getBoundingClientRect();
    const style = getComputedStyle(node);
    if (rect.width <= 0 || rect.height <= 0 || style.display === "none"
        || style.visibility === "hidden") return "";
    return (node.innerText || "").trim();
  }
  function composerNode() {
    const candidates = Array.from(document.querySelectorAll(
      'textarea#prompt-textarea, textarea[data-testid="prompt-textarea"], ' +
      '[contenteditable="true"][data-testid="lexical-editor"], ' +
      '[contenteditable="true"].ProseMirror, [contenteditable="true"][role="textbox"]'
    )).filter(element => {
      const rect = element.getBoundingClientRect();
      const style = getComputedStyle(element);
      return rect.width > 0 && rect.height > 0
        && style.display !== "none" && style.visibility !== "hidden";
    });
    const active = document.activeElement;
    if (candidates.includes(active)) return active;
    // Prefer the visible rich-text editor over any hidden compatibility textarea.
    return candidates.find(element => element.isContentEditable) || candidates[0] || null;
  }
  function sendButton() {
    const composer = composerNode();
    const form = composer?.closest("form");
    const scopedButtons = form ? Array.from(form.querySelectorAll("button")) : [];
    const globalButtons = Array.from(document.querySelectorAll(
      'button[data-testid*="send" i], button[aria-label*="send" i], button[aria-label*="enviar" i]'
    ));
    const candidates = [...new Set([...scopedButtons, ...globalButtons])];
    const isEnabled = button => !button.disabled && button.getAttribute("aria-disabled") !== "true";
    const labeled = candidates.find(button => {
      const label = [button.getAttribute("aria-label"), button.getAttribute("data-testid"),
        button.getAttribute("title")].filter(Boolean).join(" ").toLocaleLowerCase();
      return isEnabled(button) && /\b(send|enviar)\b/.test(label);
    });
    if (labeled) return labeled;
    const submit = scopedButtons.find(button => button.type === "submit" && isEnabled(button));
    if (submit) return submit;
    // ChatGPT's current composer may expose its send control only as a primary action.
    const primaryActions = [
      ...scopedButtons.filter(button => button.hasAttribute("data-composer-primary-action")),
      ...Array.from(document.querySelectorAll("button[data-composer-primary-action]"))
    ];
    return primaryActions.find(button =>
      isEnabled(button) && !button.hasAttribute("data-composer-voice-start")
    ) || null;
  }
  function setComposerText(text) {
    const composer = composerNode();
    if (!composer) throw new Error("No se encontró el compositor de ChatGPT.");
    composer.focus();
    if (composer instanceof HTMLTextAreaElement || composer instanceof HTMLInputElement) {
      const prototype = composer instanceof HTMLTextAreaElement
        ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
      const setter = Object.getOwnPropertyDescriptor(prototype, "value")?.set;
      if (!setter) throw new Error("No se pudo actualizar el compositor.");
      setter.call(composer, text);
      composer.dispatchEvent(new InputEvent("input", {
        bubbles: true, inputType: "insertText", data: text
      }));
    } else {
      const selection = window.getSelection();
      const range = document.createRange();
      range.selectNodeContents(composer);
      selection.removeAllRanges();
      selection.addRange(range);
      const inserted = document.execCommand("insertText", false, text);
      if (!inserted) composer.replaceChildren(document.createTextNode(text));
      // Explicitly notify React/Lexical after insertion so the send control can
      // recompute its enabled state even when execCommand's native event is lost.
      composer.dispatchEvent(new InputEvent("input", {
        bubbles: true, inputType: "insertText", data: text
      }));
    }
  }
  async function submitText(text) {
    if (typeof text !== "string" || !text.trim() || text.length > 40000) {
      throw new Error("Texto de sesión no válido.");
    }
    const taskId = runtime.taskId;
    const sessionGeneration = runtime.sessionGeneration;
    const normalizedText = text.trim();
    const initialComposerText = composerText(composerNode());
    if (initialComposerText && initialComposerText !== normalizedText
        && !runtime.providerSubmittedTexts.has(initialComposerText)) {
      throw new Error("El compositor contiene texto no enviado; CYBER no lo sobrescribirá.");
    }
    let inserted = initialComposerText === normalizedText;
    for (let attempt = 0; attempt < 1000; attempt += 1) {
      await new Promise(resolve => setTimeout(resolve, 120));
      if (!runtime.active || runtime.taskId !== taskId
          || runtime.sessionGeneration !== sessionGeneration) {
        throw new Error("La sesión cambió antes del envío.");
      }
      if (globalThis.CYBER_RESPONSE_CAPTURE?.classifyGenerationState(document) !== "completed") {
        continue;
      }
      const currentComposerText = composerText(composerNode());
      if (currentComposerText && currentComposerText !== normalizedText
          && !runtime.providerSubmittedTexts.has(currentComposerText)) {
        throw new Error("El compositor recibió texto del usuario; CYBER no lo sobrescribirá.");
      }
      if (!inserted) {
        setComposerText(text);
        inserted = true;
      }
      runtime.providerSubmittedTexts.add(normalizedText);
      if (runtime.providerSubmittedTexts.size > 32) {
        runtime.providerSubmittedTexts.delete(runtime.providerSubmittedTexts.values().next().value);
      }
      const button = sendButton();
      if (button && !button.disabled
          && !globalThis.CYBER_RESPONSE_CAPTURE?.isStopControl(button)) {
        button.click();
        return;
      }
    }
    throw new Error("ChatGPT no habilitó el botón Enviar en estado inactivo; el mensaje quedó sin enviar.");
  }
  function stopObserver() {
    if (runtime.observer) runtime.observer.disconnect();
    runtime.observer = null;
    if (runtime.debounce) clearTimeout(runtime.debounce);
    runtime.debounce = null;
    if (runtime.retryTimer) clearTimeout(runtime.retryTimer);
    runtime.retryTimer = null;
    if (runtime.responseRetryTimer) clearTimeout(runtime.responseRetryTimer);
    runtime.responseRetryTimer = null;
    runtime.sessionGeneration += 1;
    runtime.pendingProviderRequest = null;
    runtime.queuedInstruction = null;
    runtime.queuedInstructionReady = false;
    runtime.processingInput = false;
    runtime.providerSubmittedTexts.clear();
    runtime.responseIdsByNode = new WeakMap();
    runtime.active = false;
    runtime.taskId = null;
    runtime.conversationPath = null;
    runtime.lastProcessedNode = null;
    runtime.lastProcessedUserNode = null;
    runtime.cancelled = false;
    runtime.activated = false;
    runtime.processedUserNodes = new WeakSet();
  }
  async function inspectUserInput() {
    if (!runtime.active || !globalThis.CYBER_INPUT_DETECTION) {
      await reportDiagnostic("detector_unavailable", {
        detectionModuleLoaded: Boolean(globalThis.CYBER_INPUT_DETECTION)
      });
      return;
    }
    const nodes = userNodes();
    let unprocessedCount = 0;
    for (const node of nodes) {
      if (runtime.processedUserNodes.has(node)) continue;
      const rawText = visibleText(node);
      if (!rawText) continue;
      unprocessedCount += 1;
      const normalized = rawText.trim();
      const providerPending = runtime.pendingProviderRequest;
      if (providerPending && normalized.includes(providerPending.marker)) {
        providerPending.userNode = node;
        runtime.providerSubmittedTexts.delete(providerPending.promptText);
        markUserNodeProcessed(node);
        continue;
      }
      if (runtime.providerSubmittedTexts.has(normalized)) {
        runtime.providerSubmittedTexts.delete(normalized);
        markUserNodeProcessed(node);
        continue;
      }
      const decision = globalThis.CYBER_INPUT_DETECTION.classifyUserMessage(
        normalized, runtime.activated
      );
      if (decision.type === "ignore") {
        markUserNodeProcessed(node);
        continue;
      }
      if (decision.type === "unrelated") {
        markUserNodeProcessed(node);
        await chrome.runtime.sendMessage({
          type: "CYBER_UNRELATED_USER_INPUT", task_id: runtime.taskId
        }).catch(() => null);
        continue;
      }
      if (decision.type === "activate") {
        await reportDiagnostic("activation_phrase_detected");
        let response = null;
        try {
          response = await chrome.runtime.sendMessage({
            type: "CYBER_ACTIVATION_DETECTED", task_id: runtime.taskId
          });
        } catch (error) {
          await reportDiagnostic("activation_message_error", {
            error: String(error?.message || error).slice(0, 300)
          });
        }
        if (!response?.ok) {
          await reportDiagnostic("activation_rejected_or_unanswered", {
            error: String(response?.error || "No hubo confirmación del service worker.").slice(0, 300)
          });
          scheduleInputRetry();
          continue;
        }
        runtime.activated = true;
        markUserNodeProcessed(node);
        await reportDiagnostic("activation_acknowledged");
        continue;
      }
      if (decision.type === "instruction") {
        // A DOM-observed user message has already been submitted to ChatGPT.
        // It is too late to safely turn that same in-flight generation into a
        // correlated TaskPlanner provider exchange. Only pre-submit capture is accepted.
        markUserNodeProcessed(node);
        await reportDiagnostic("instruction_requires_pre_submit_capture");
      }
    }
    await reportDiagnostic("input_scan_completed", {
      unprocessedVisibleMessages: unprocessedCount,
      detectorActive: runtime.active,
      locallyActivated: runtime.activated
    });
  }
  function nodeAppearsAfter(reference, candidate) {
    if (!reference || !candidate || typeof reference.compareDocumentPosition !== "function") {
      return false;
    }
    return Boolean(reference.compareDocumentPosition(candidate) & 4);
  }
  function scheduleResponseRetry() {
    if (!runtime.active || runtime.responseRetryTimer) return;
    runtime.responseRetryTimer = setTimeout(() => {
      runtime.responseRetryTimer = null;
      inspectLatestResponse().catch(error => {
        reportDiagnostic("assistant_response_retry_error", {
          error: String(error?.message || error).slice(0, 300)
        });
      });
    }, 1000);
  }
  async function processQueuedInstruction() {
    if (!runtime.queuedInstruction) return;
    if (runtime.processingInput) {
      runtime.queuedInstructionReady = true;
      return;
    }
    if (globalThis.CYBER_RESPONSE_CAPTURE?.classifyGenerationState(document) !== "completed") {
      return;
    }
    const queued = runtime.queuedInstruction;
    if (composerText(composerNode()) !== queued) {
      runtime.queuedInstruction = null;
      runtime.queuedInstructionReady = false;
      await reportDiagnostic("queued_instruction_changed_before_processing");
      return;
    }
    runtime.queuedInstruction = null;
    runtime.queuedInstructionReady = false;
    await submitInterceptedCyberInstruction(queued);
  }
  async function inspectLatestResponse() {
    if (!runtime.active) return;
    if (runtime.conversationPath && location.pathname !== runtime.conversationPath) {
      chrome.runtime.sendMessage({
        type: "CYBER_SESSION_CONTEXT_CHANGED", task_id: runtime.taskId
      }).catch(() => {});
      stopObserver();
      return;
    }
    await inspectUserInput();
    if (runtime.cancelled) return;
    const nodes = assistantNodes();
    const node = nodes.at(-1);
    const text = visibleText(node);
    if (!runtime.conversationPath && location.pathname.startsWith("/c/")) {
      runtime.conversationPath = location.pathname;
    }
    if (node && text && text.length <= 20000 && node !== runtime.lastProcessedNode
        && globalThis.CYBER_RESPONSE_CAPTURE?.shouldCaptureResponse(
          document, node, runtime.lastProcessedNode
        )) {
      const pending = runtime.pendingProviderRequest;
      if (!pending || (
        pending.userNode && node !== pending.baselineAssistantNode
        && nodeAppearsAfter(pending.userNode, node)
      )) {
        let responseId = runtime.responseIdsByNode.get(node);
        if (!responseId) {
          responseId = crypto.randomUUID();
          runtime.responseIdsByNode.set(node, responseId);
        }
        const responseMessage = {
          type: "CYBER_ASSISTANT_RESPONSE", task_id: runtime.taskId,
          response_id: responseId, text
        };
        if (pending) responseMessage.request_id = pending.requestId;
        try {
          const acknowledgement = await chrome.runtime.sendMessage(responseMessage);
          if (!acknowledgement?.ok) {
            throw new Error(acknowledgement?.error || "CYBER no confirmó la captura de respuesta.");
          }
          runtime.lastProcessedNode = node;
          runtime.responseIdsByNode.delete(node);
          if (pending && runtime.pendingProviderRequest === pending) {
            runtime.pendingProviderRequest = null;
          }
        } catch (error) {
          await reportDiagnostic("assistant_response_delivery_error", {
            error: String(error?.message || error).slice(0, 300)
          });
          scheduleResponseRetry();
        }
      }
    }
    await processQueuedInstruction();
  }
  function composerText(composer) {
    if (!composer) return "";
    return (composer instanceof HTMLTextAreaElement || composer instanceof HTMLInputElement
      ? composer.value : composer.innerText || "").trim();
  }
  async function submitInterceptedCyberInstruction(queuedText = null) {
    if (!runtime.active || !runtime.activated) return;
    const taskId = runtime.taskId;
    const sessionGeneration = runtime.sessionGeneration;
    const composer = composerNode();
    const raw = queuedText || composerText(composer);
    if (!raw || raw.length > 8000) return;
    if (runtime.processingInput) {
      if (!runtime.queuedInstruction || runtime.queuedInstruction === raw) {
        runtime.queuedInstruction = raw;
        runtime.queuedInstructionReady = true;
      } else {
        await reportDiagnostic("instruction_queue_full");
      }
      return;
    }
    if (queuedText && composerText(composer) !== queuedText) {
      runtime.queuedInstruction = null;
      runtime.queuedInstructionReady = false;
      await reportDiagnostic("queued_instruction_changed_before_processing");
      return;
    }
    if (globalThis.CYBER_RESPONSE_CAPTURE?.classifyGenerationState(document) !== "completed") {
      if (!runtime.queuedInstruction || runtime.queuedInstruction === raw) {
        runtime.queuedInstruction = raw;
        runtime.queuedInstructionReady = false;
      } else {
        await reportDiagnostic("instruction_queue_full");
      }
      await reportDiagnostic("instruction_queued_until_chatgpt_idle");
      return;
    }
    const decision = globalThis.CYBER_INPUT_DETECTION.classifyUserMessage(raw, true);
    if (decision.type !== "instruction") return;
    if (runtime.queuedInstruction === raw) {
      runtime.queuedInstruction = null;
      runtime.queuedInstructionReady = false;
    }
    runtime.processingInput = true;
    runtime.cancelled = false;
    await reportDiagnostic("instruction_intercepted_before_chatgpt_submission");
    if (!runtime.active || runtime.taskId !== taskId
        || runtime.sessionGeneration !== sessionGeneration) return;
    try {
      const response = await chrome.runtime.sendMessage({
        type: "CYBER_USER_INPUT",
        task_id: taskId,
        input_id: crypto.randomUUID(),
        text: decision.text
      });
      if (!runtime.active || runtime.taskId !== taskId
          || runtime.sessionGeneration !== sessionGeneration) return;
      if (response?.busy) {
        if (!runtime.queuedInstruction || runtime.queuedInstruction === raw) {
          runtime.queuedInstruction = raw;
          runtime.queuedInstructionReady = false;
        } else {
          await reportDiagnostic("instruction_queue_full");
        }
        await reportDiagnostic("instruction_queued_while_task_busy");
        return;
      }
      if (!response?.ok) throw new Error(response?.error || "CYBER no aceptó la instrucción.");
      if (composerNode() === composer && composerText(composer) === raw) setComposerText("");
      await reportDiagnostic("instruction_submitted_to_cyber_task_runtime");
    } catch (error) {
      if (runtime.active && runtime.taskId === taskId
          && runtime.sessionGeneration === sessionGeneration) {
        await reportDiagnostic("instruction_delivery_error", {
          error: String(error?.message || error).slice(0, 300)
        });
      }
    } finally {
      if (runtime.taskId === taskId && runtime.sessionGeneration === sessionGeneration) {
        runtime.processingInput = false;
        if (runtime.queuedInstruction && runtime.queuedInstructionReady) {
          runtime.queuedInstructionReady = false;
          setTimeout(() => {
            processQueuedInstruction().catch(error => {
              reportDiagnostic("queued_instruction_resume_error", {
                error: String(error?.message || error).slice(0, 300)
              });
            });
          }, 0);
        }
      }
    }
  }
  document.addEventListener("keydown", event => {
    if (event.key !== "Enter" || event.shiftKey || event.isComposing) return;
    const composer = composerNode();
    if (!composer || !(event.target === composer || composer.contains(event.target))) return;
    const raw = composerText(composer);
    if (!runtime.active || !runtime.activated
        || globalThis.CYBER_INPUT_DETECTION.classifyUserMessage(raw, true).type !== "instruction") return;
    event.preventDefault();
    event.stopPropagation();
    event.stopImmediatePropagation();
    submitInterceptedCyberInstruction().catch(() => {});
  }, true);
  document.addEventListener("click", event => {
    const button = event.target?.closest?.("button");
    if (!button || button !== sendButton()) return;
    const composer = composerNode();
    const raw = composerText(composer);
    if (!runtime.active || !runtime.activated
        || globalThis.CYBER_INPUT_DETECTION.classifyUserMessage(raw, true).type !== "instruction") return;
    event.preventDefault();
    event.stopPropagation();
    event.stopImmediatePropagation();
    submitInterceptedCyberInstruction().catch(() => {});
  }, true);
  function reportGenerationCancelled() {
    if (!runtime.active || runtime.cancelled) return;
    runtime.cancelled = true;
    chrome.runtime.sendMessage({
      type: "CYBER_GENERATION_CANCELLED", task_id: runtime.taskId
    }).catch(() => {});
  }
  document.addEventListener("click", event => {
    if (globalThis.CYBER_RESPONSE_CAPTURE?.isStopControl(event.target)) {
      reportGenerationCancelled();
    }
  }, true);
  document.addEventListener("keydown", event => {
    if (event.key === "Escape"
        && globalThis.CYBER_RESPONSE_CAPTURE?.classifyGenerationState(document) === "generating") {
      reportGenerationCancelled();
    }
  }, true);
  function startObserver() {
    if (runtime.observer) runtime.observer.disconnect();
    runtime.observer = new MutationObserver(() => {
      if (!runtime.active) return;
      if (runtime.debounce) clearTimeout(runtime.debounce);
      runtime.debounce = setTimeout(() => {
        inspectLatestResponse().catch(error => {
          reportDiagnostic("observer_processing_error", {
            error: String(error?.message || error).slice(0, 300)
          });
        });
      }, 700);
    });
    runtime.observer.observe(document.body, {
      childList: true, subtree: true, characterData: true, attributes: true,
      attributeFilter: ["aria-label", "data-testid", "disabled", "title", "class", "style"]
    });
  }
  chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
    if (!message || ![
      "CYBER_START_SESSION", "CYBER_STOP_LISTENING", "CYBER_RETURN_RESULT",
      "CYBER_CANCEL_PROVIDER_REQUEST", "CYBER_TASK_STATE_CHANGED",
      "CYBER_CAPTURE_VISIBLE", "CYBER_INSERT_RESULT"
    ].includes(message.type)) return false;
    if (location.origin !== "https://chatgpt.com") {
      sendResponse({ ok: false, error: "Esta pestaña no es chatgpt.com." });
      return false;
    }
    if (message.type === "CYBER_START_SESSION") {
      if (typeof message.message !== "string" || typeof message.task_id !== "string") {
        sendResponse({ ok: false, error: "Contrato de sesión no válido." });
        return false;
      }
      runtime.sessionGeneration += 1;
      runtime.active = true;
      runtime.cancelled = false;
      runtime.activated = false;
      runtime.processingInput = false;
      runtime.pendingProviderRequest = null;
      runtime.queuedInstruction = null;
      runtime.queuedInstructionReady = false;
      runtime.responseIdsByNode = new WeakMap();
      runtime.processedUserNodes = new WeakSet();
      runtime.taskId = message.task_id;
      const sessionGeneration = runtime.sessionGeneration;
      runtime.conversationPath = location.pathname.startsWith("/c/") ? location.pathname : null;
      runtime.lastProcessedNode = assistantNodes().at(-1) || null;
      runtime.lastProcessedUserNode = userNodes().at(-1) || null;
      for (const node of userNodes()) runtime.processedUserNodes.add(node);
      runtime.providerSubmittedTexts.clear();
      startObserver();
      reportDiagnostic("listener_started", {
        detectionModuleLoaded: Boolean(globalThis.CYBER_INPUT_DETECTION),
        initialUserNodeCount: userNodes().length
      });
      submitText(message.message).then(() => {
        if (!runtime.active || runtime.taskId !== message.task_id
            || runtime.sessionGeneration !== sessionGeneration) {
          sendResponse({ ok: false, error: "La sesión cambió durante el envío del contrato." });
          return;
        }
        reportDiagnostic("contract_submitted");
        sendResponse({ ok: true });
      }).catch(error => {
        reportDiagnostic("contract_submission_failed", {
          error: String(error?.message || error).slice(0, 300)
        });
        stopObserver();
        sendResponse({ ok: false, error: error.message });
      });
      return true;
    }
    if (message.type === "CYBER_STOP_LISTENING") {
      stopObserver();
      sendResponse({ ok: true });
      return false;
    }
    if (message.type === "CYBER_CANCEL_PROVIDER_REQUEST") {
      if (runtime.pendingProviderRequest
          && runtime.pendingProviderRequest.requestId === message.request_id) {
        runtime.pendingProviderRequest = null;
      }
      sendResponse({ ok: true });
      return false;
    }
    if (message.type === "CYBER_TASK_STATE_CHANGED") {
      if (runtime.active && message.task_id === runtime.taskId) {
        processQueuedInstruction().catch(error => {
          reportDiagnostic("queued_instruction_resume_error", {
            error: String(error?.message || error).slice(0, 300)
          });
        });
      }
      sendResponse({ ok: true });
      return false;
    }
    if (message.type === "CYBER_RETURN_RESULT") {
      if (!runtime.active || typeof message.text !== "string") {
        sendResponse({ ok: false, error: "No hay una sesión activa para devolver el resultado." });
        return false;
      }
      if (message.autoSubmit === true
          && globalThis.CYBER_RESPONSE_CAPTURE?.classifyGenerationState(document) === "generating") {
        sendResponse({ ok: false, error: "ChatGPT aún está generando otra respuesta; no se enviará una solicitud correlacionada." });
        return false;
      }
      let providerPending = null;
      if (message.autoSubmit === true && message.providerRequestId !== undefined) {
        if (typeof message.providerRequestId !== "string"
            || !/^[a-f0-9]{32}$/i.test(message.providerRequestId)
            || !message.text.includes("CYBER_PROVIDER_REQUEST_ID:" + message.providerRequestId)
            || runtime.pendingProviderRequest) {
          sendResponse({ ok: false, error: "Solicitud de proveedor sin correlación válida o con otra solicitud pendiente." });
          return false;
        }
        providerPending = {
          requestId: message.providerRequestId,
          marker: "CYBER_PROVIDER_REQUEST_ID:" + message.providerRequestId,
          promptText: message.text.trim(),
          baselineAssistantNode: assistantNodes().at(-1) || null,
          userNode: null
        };
        runtime.pendingProviderRequest = providerPending;
      }
      const action = message.autoSubmit === true
        ? submitText(message.text)
        : Promise.resolve().then(() => setComposerText(message.text));
      action.then(() => sendResponse({ ok: true })).catch(error => {
        if (providerPending && runtime.pendingProviderRequest === providerPending) {
          runtime.pendingProviderRequest = null;
        }
        sendResponse({ ok: false, error: error.message });
      });
      return true;
    }
    if (message.type === "CYBER_CAPTURE_VISIBLE") {
      const text = visibleText(assistantNodes().at(-1));
      if (!text) {
        sendResponse({ ok: false, error: "No se encontró una respuesta visible." });
        return false;
      }
      if (text.length > 20000) {
        sendResponse({ ok: false, error: "La respuesta supera el límite de 20.000 caracteres." });
        return false;
      }
      sendResponse({ ok: true, capture: { text, title: document.title.slice(0, 200), url: location.href } });
      return false;
    }
    if (typeof message.text !== "string" || !message.text.trim() || message.text.length > 40000) {
      sendResponse({ ok: false, error: "Texto de resultado no válido." });
      return false;
    }
    try {
      setComposerText(message.text);
      sendResponse({ ok: true });
    } catch (error) {
      sendResponse({ ok: false, error: error.message });
    }
    return false;
  });
}
