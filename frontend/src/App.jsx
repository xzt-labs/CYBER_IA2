import { useCallback, useEffect, useRef, useState } from "react";
import { cyberApi, normalizeStatus } from "./cyberApi.js";

const suggestions = [
  "Ayúdame a evaluar la seguridad de mi red.",
  "Explícame cómo interpretar un resultado de auditoría.",
  "Quiero investigar una posible vulnerabilidad.",
];

function StatusPill({ state }) {
  const online = ["online", "ok", "healthy"].includes(state);
  return <span className={`status-pill ${online ? "online" : "offline"}`}><i />{online ? "API conectada" : "API sin conexión"}</span>;
}

export default function App() {
  const [view, setView] = useState("chat");
  const [mode, setMode] = useState("guided");
  const [status, setStatus] = useState({ status: "unknown" });
  const [statusError, setStatusError] = useState("");
  const [messages, setMessages] = useState([{
    role: "assistant",
    content: "Soy CYBER, tu asistente de ciberseguridad. Puedo ayudarte a analizar problemas, comprender evidencias y trabajar con procedimientos de seguridad. Describe qué necesitas; antes de ejecutar cualquier acción, se aplicarán los permisos y controles del motor.",
  }]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [task, setTask] = useState(null);
  const [taskError, setTaskError] = useState("");
  const bottomRef = useRef(null);

  const refreshStatus = useCallback(async () => {
    try {
      const data = await cyberApi.status();
      setStatus(normalizeStatus(data));
      setStatusError("");
    } catch (error) {
      setStatus({ status: "offline" });
      setStatusError(error.message);
    }
  }, []);

  useEffect(() => { refreshStatus(); }, [refreshStatus]);
  useEffect(() => { bottomRef.current?.scrollIntoView({ behavior: "smooth" }); }, [messages]);

  useEffect(() => {
    if (!task?.task_id || ["completed", "failed", "cancelled"].includes(task.status)) return;
    const timer = window.setTimeout(async () => {
      try { setTask(await cyberApi.getTask(task.task_id)); }
      catch (error) { setTaskError(error.message); }
    }, 2500);
    return () => window.clearTimeout(timer);
  }, [task]);

  async function sendMessage(text = input) {
    const objective = text.trim();
    if (!objective || busy) return;
    setInput("");
    setTaskError("");
    setMessages((items) => [...items, { role: "user", content: objective }]);
    setBusy(true);
    try {
      const created = await cyberApi.createTask(objective);
      setTask(created);
      setMessages((items) => [...items, {
        role: "assistant",
        content: created.message || `Tarea recibida por CYBER. Estado: ${created.status || "recibida"}.`,
      }]);
    } catch (error) {
      setTaskError(error.message);
      setMessages((items) => [...items, {
        role: "system",
        content: `No se pudo enviar la tarea al motor: ${error.message}. No se ha ejecutado ninguna acción.`,
      }]);
    } finally { setBusy(false); }
  }

  return <div className="app-shell">
    <aside className="sidebar">
      <div className="brand"><div className="brand-mark">C</div><div><strong>CYBER</strong><small>SECURITY ASSISTANT</small></div></div>
      <div className="workspace-label">ESPACIO DE TRABAJO</div>
      <nav>
        <button className={view === "chat" ? "nav-item active" : "nav-item"} onClick={() => setView("chat")}><span>◈</span> Chat <kbd>01</kbd></button>
        <button className={view === "operations" ? "nav-item active" : "nav-item"} onClick={() => setView("operations")}><span>⌁</span> Operaciones <kbd>02</kbd></button>
        <button className={view === "workbench" ? "nav-item active" : "nav-item"} onClick={() => setView("workbench")}><span>⌘</span> Workbench <kbd>03</kbd></button>
      </nav>
      <div className="sidebar-bottom">
        <div className="connection-card"><span className="eyebrow">ESTADO DEL MOTOR</span><StatusPill state={status.status} />
          {status.model && <small className="model-name">{status.model}</small>}
          <button className="text-button" onClick={refreshStatus}>Comprobar conexión ↻</button>
        </div>
        <div className="user-chip"><div className="avatar">U</div><div><strong>Usuario</strong><small>Sesión de trabajo</small></div><span className="dots">•••</span></div>
      </div>
    </aside>

    <main className="main-area">
      <header className="topbar"><div><span className="breadcrumb">CYBER</span><span className="slash">/</span><span>{view === "chat" ? "Asistente" : view === "operations" ? "Operaciones" : "Workbench"}</span></div><div className="topbar-right"><span className="environment">INTERFAZ WEB</span><StatusPill state={status.status} /></div></header>
      {view === "chat" ? <section className="chat-layout">
        <div className="chat-heading"><div><span className="eyebrow cyan">ASISTENTE DE CIBERSEGURIDAD</span><h1>¿Qué vamos a proteger hoy?</h1><p>Describe tu objetivo en lenguaje natural. CYBER recibirá la tarea a través de su API.</p></div>
          <div className="mode-switch"><button className={mode === "guided" ? "selected" : ""} onClick={() => setMode("guided")}>Guiado</button><button className={mode === "advanced" ? "selected" : ""} onClick={() => setMode("advanced")}>Avanzado</button></div>
        </div>
        <div className="chat-content">
          <div className="messages"><div className="date-divider"><span>SESIÓN ACTUAL</span></div>
            {messages.map((message, index) => <article key={index} className={`message ${message.role}`}>
              <div className="message-avatar">{message.role === "assistant" ? "C" : message.role === "user" ? "U" : "!"}</div>
              <div className="message-body"><div className="message-meta">{message.role === "assistant" ? "CYBER" : message.role === "user" ? "TÚ" : "SISTEMA"} <span>·</span> {message.role === "system" ? "AVISO" : "MENSAJE"}</div><p>{message.content}</p></div>
            </article>)}
            {busy && <div className="working"><span className="loader" /> Enviando tarea a CYBER…</div>}
            <div ref={bottomRef} />
          </div>
          {messages.length === 1 && <div className="suggestions"><span className="eyebrow">PUEDES EMPEZAR POR</span><div>{suggestions.map((item) => <button key={item} onClick={() => sendMessage(item)}>{item}<span>↗</span></button>)}</div></div>}
        </div>
        <div className="composer-wrap"><form className="composer" onSubmit={(event) => { event.preventDefault(); sendMessage(); }}>
          <textarea value={input} onChange={(event) => setInput(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); sendMessage(); } }} placeholder="Describe tu tarea de ciberseguridad…" rows="2" />
          <div className="composer-footer"><span>Enter para enviar · Shift + Enter para nueva línea</span><button type="submit" disabled={!input.trim() || busy}>Enviar <span>↑</span></button></div>
        </form><p className="disclaimer">CYBER debe verificar evidencias y permisos antes de ejecutar acciones. No compartas contraseñas ni secretos.</p></div>
      </section> : <section className="secondary-view">
        <span className="eyebrow cyan">{view === "operations" ? "SEGUIMIENTO" : "CONFIGURACIÓN AVANZADA"}</span>
        <h1>{view === "operations" ? "Operaciones" : "Workbench"}</h1>
        <p>{view === "operations" ? "Consulta el estado de la última tarea enviada a CYBER." : "Vista inicial para inspeccionar la conexión y preparar la configuración avanzada de agentes y herramientas."}</p>
        {view === "operations" ? <div className="panel"><div className="panel-title">ÚLTIMA TAREA</div>{task ? <><strong>{task.task_id}</strong><p>Estado: <b>{task.status}</b></p><pre>{JSON.stringify(task, null, 2)}</pre></> : <p className="muted">Todavía no se han enviado tareas.</p>}{taskError && <p className="error-text">{taskError}</p>}</div> : <div className="panel"><div className="panel-title">CONEXIÓN CON CYBER</div><p>Estado: <b>{status.status}</b></p><p>Proveedor: {status.provider || "No informado"}</p><p>Modelo: {status.model || "No informado"}</p><p className="muted">La configuración de modelos, permisos y herramientas se habilitará cuando la API exponga esos recursos.</p>{statusError && <p className="error-text">{statusError}</p>}</div>}
      </section>}
    </main>
  </div>;
}
