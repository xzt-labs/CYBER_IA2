"use strict";

if (!globalThis.__CYBER_BRIDGE_RUNTIME__) {
  const runtime = {
    active: false, taskId: null, conversationPath: null, observer: null,
    debounce: null, lastProcessedNode: null, lastProcessedUserNode: null,
    cancelled: false, bridgeSubmittedTexts: new Set(), processedUserIds: new Set()
  };
  globalThis.__CYBER_BRIDGE_RUNTIME__ = runtime;

  function assistantNodes() {
    const modern = Array.from(document.querySelectorAll(
      '[data-chatgpt-assistant-response] [data-response-body]'
    ));
    return modern.length ? modern :
      Array.from(document.querySelectorAll('[data-message-author-role="assistant"]'));
  }
  function userNodes() {
    return Array.from(document.querySelectorAll('[data-message-author-role="user"]'));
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
      'button[data-testid*="send" i], button[aria-label*="send" i], ' +
      'button[aria-label*="enviar" i], button[title*="send" i], button[title*="enviar" i]'
    ));
    const candidates = [...new Set([...scopedButtons, ...globalButtons])];
    const isVisible = button => {
      const rect = button.getBoundingClientRect();
      const style = getComputedStyle(button);
      return rect.width > 0 && rect.height > 0
        && style.display !== "none" && style.visibility !== "hidden";
    };
    const isEnabled = button => isVisible(button)
      && !button.disabled && button.getAttribute("aria-disabled") !== "true";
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
  function composerDiagnostics() {
    const composer = composerNode();
    const form = composer?.closest("form") || null;
    const buttons = [...new Set([
      ...(form ? Array.from(form.querySelectorAll("button")) : []),
      ...Array.from(document.querySelectorAll(
        'button[data-testid*="send" i], button[aria-label*="send" i], ' +
        'button[aria-label*="enviar" i], button[title*="send" i], ' +
        'button[title*="enviar" i], button[data-composer-primary-action]'
      ))
    ])];
    return {
      composerFound: Boolean(composer),
      composerTag: composer?.tagName || null,
      contentEditable: Boolean(composer?.isContentEditable),
      valueLength: typeof composer?.value === "string" ? composer.value.length : null,
      textLength: typeof composer?.innerText === "string" ? composer.innerText.length : null,
      formFound: Boolean(form),
      sendCandidates: buttons.map(button => ({
        testId: button.getAttribute("data-testid"),
        ariaLabel: button.getAttribute("aria-label"),
        title: button.getAttribute("title"),
        type: button.type || null,
        disabled: Boolean(button.disabled),
        ariaDisabled: button.getAttribute("aria-disabled"),
        primaryAction: button.hasAttribute("data-composer-primary-action"),
        visible: (() => {
          const rect = button.getBoundingClientRect();
          const style = getComputedStyle(button);
          return rect.width > 0 && rect.height > 0
            && style.display !== "none" && style.visibility !== "hidden";
        })()
      }))
    };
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
      if (!inserted) {
        throw new Error(
          "El editor de ChatGPT rechazó la inserción de texto. Diagnóstico: "
          + JSON.stringify(composerDiagnostics())
        );
      }
      composer.dispatchEvent(new InputEvent("input", {
        bubbles: true, inputType: "insertText", data: text
      }));
    }
  }
  async function submitText(text) {
    if (typeof text !== "string" || !text.trim() || text.length > 40000) {
      throw new Error("Texto de sesión no válido.");
    }
    setComposerText(text);
    for (let attempt = 0; attempt < 30; attempt += 1) {
      await new Promise(resolve => setTimeout(resolve, 120));
      if (!runtime.active) throw new Error("La sesión fue detenida antes del envío.");
      const button = sendButton();
      if (button) {
        runtime.bridgeSubmittedTexts.add(text.trim());
        if (runtime.bridgeSubmittedTexts.size > 32) {
          runtime.bridgeSubmittedTexts.delete(runtime.bridgeSubmittedTexts.values().next().value);
        }
        button.click();
        return;
      }
    }
    throw new Error(
      "ChatGPT no habilitó el botón Enviar; el mensaje quedó sin enviar. Diagnóstico: "
      + JSON.stringify(composerDiagnostics())
    );
  }
  function stopObserver() {
    if (runtime.observer) runtime.observer.disconnect();
    runtime.observer = null;
    if (runtime.debounce) clearTimeout(runtime.debounce);
    runtime.debounce = null;
    runtime.active = false;
    runtime.taskId = null;
    runtime.conversationPath = null;
    runtime.cancelled = false;
  }
  function inspectUserInput() {
    if (!runtime.active) return;
    const node = userNodes().at(-1);
    if (!node || node === runtime.lastProcessedUserNode) return;
    const text = visibleText(node);
    if (!text || text.length > 8000) return;
    const normalized = text.trim();
    if (runtime.bridgeSubmittedTexts.has(normalized)) {
      runtime.bridgeSubmittedTexts.delete(normalized);
      runtime.lastProcessedUserNode = node;
      return;
    }
    const inputId = crypto.randomUUID();
    if (runtime.processedUserIds.has(inputId)) return;
    runtime.processedUserIds.add(inputId);
    runtime.lastProcessedUserNode = node;
    runtime.cancelled = false;
    chrome.runtime.sendMessage({
      type: "CYBER_USER_INPUT", task_id: runtime.taskId,
      input_id: inputId, text: normalized
    }).catch(() => {});
  }
  function inspectLatestResponse() {
    if (!runtime.active) return;
    if (runtime.conversationPath && location.pathname !== runtime.conversationPath) {
      chrome.runtime.sendMessage({
        type: "CYBER_SESSION_CONTEXT_CHANGED", task_id: runtime.taskId
      }).catch(() => {});
      stopObserver();
      return;
    }
    inspectUserInput();
    if (runtime.cancelled) return;
    const nodes = assistantNodes();
    const node = nodes.at(-1);
    const text = visibleText(node);
    if (!runtime.conversationPath && location.pathname.startsWith("/c/")) {
      runtime.conversationPath = location.pathname;
    }
    if (!node || !text || text.length > 20000 || node === runtime.lastProcessedNode) return;
    if (!globalThis.CYBER_RESPONSE_CAPTURE?.shouldCaptureResponse(
      document, node, runtime.lastProcessedNode
    )) return;
    runtime.lastProcessedNode = node;
    chrome.runtime.sendMessage({
      type: "CYBER_ASSISTANT_RESPONSE", task_id: runtime.taskId,
      response_id: crypto.randomUUID(), text
    }).catch(() => {});
  }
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
      runtime.debounce = setTimeout(inspectLatestResponse, 700);
    });
    runtime.observer.observe(document.body, {
      childList: true, subtree: true, characterData: true, attributes: true,
      attributeFilter: ["aria-label", "data-testid", "disabled", "title", "class", "style"]
    });
  }
  chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
    if (!message || ![
      "CYBER_START_SESSION", "CYBER_STOP_LISTENING", "CYBER_RETURN_RESULT",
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
      runtime.active = true;
      runtime.cancelled = false;
      runtime.taskId = message.task_id;
      runtime.conversationPath = location.pathname.startsWith("/c/") ? location.pathname : null;
      runtime.lastProcessedNode = assistantNodes().at(-1) || null;
      runtime.lastProcessedUserNode = userNodes().at(-1) || null;
      runtime.bridgeSubmittedTexts.clear();
      runtime.processedUserIds.clear();
      startObserver();
      submitText(message.message).then(() => sendResponse({ ok: true })).catch(error => {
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
    if (message.type === "CYBER_RETURN_RESULT") {
      if (!runtime.active || typeof message.text !== "string") {
        sendResponse({ ok: false, error: "No hay una sesión activa para devolver el resultado." });
        return false;
      }
      const action = message.autoSubmit === true
        ? submitText(message.text)
        : Promise.resolve().then(() => setComposerText(message.text));
      action.then(() => sendResponse({ ok: true })).catch(error => {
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
