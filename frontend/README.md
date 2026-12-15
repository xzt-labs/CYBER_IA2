# CYBER frontend

Interfaz web inicial de CYBER, asistente de ciberseguridad. React + Vite; no contiene lógica del motor ni ejecuta herramientas en el navegador.

## Desarrollo

```bash
cd frontend
cp .env.example .env
npm install
npm run dev
```

Configura `VITE_CYBER_API_URL` con la URL base de la API. El ejemplo usa `http://localhost:8000/api`.

## Contrato HTTP esperado

La API todavía debe implementarse en el backend. El frontend consume:

- `GET /status`: devuelve `{ "status": "online", "service": "CYBER API", "provider": "...", "model": "..." }`.
- `POST /tasks`: recibe `{ "objective": "..." }` y devuelve al menos `{ "task_id": "...", "status": "pending" }`.
- `GET /tasks/{task_id}`: devuelve el contrato de tarea con `task_id`, `status`, progreso, resultados y mensajes disponibles.

No hay respuestas simuladas: si la API no está disponible, la interfaz informa del error.

## Seguridad

- El navegador solo se comunica con la API HTTP configurada.
- No incluyas secretos en variables `VITE_*`: se incorporan al bundle público.
- El backend debe autenticar usuarios, validar entradas, aplicar permisos y límites y ejecutar solo herramientas registradas por CYBER.
- No exponer Ollama directamente a Internet ni configurar CORS abierto.
- La UI no presupone ejecución paralela ni aprobación humana persistente.
