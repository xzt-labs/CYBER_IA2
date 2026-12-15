const API_BASE = (import.meta.env.VITE_CYBER_API_URL || "/api").replace(/\/$/, "");

async function request(path, options = {}) {
  const response = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers: { "Content-Type": "application/json", ...options.headers },
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(payload.detail || payload.error || `Error HTTP ${response.status}`);
  return payload;
}

export const cyberApi = {
  status: () => request("/status"),
  createTask: (objective) => request("/tasks", {
    method: "POST",
    body: JSON.stringify({ objective }),
  }),
  getTask: (taskId) => request(`/tasks/${encodeURIComponent(taskId)}`),
};

export function normalizeStatus(data) {
  return {
    service: data?.service || "CYBER API",
    status: data?.status || "unknown",
    provider: data?.provider || null,
    model: data?.model || null,
  };
}
