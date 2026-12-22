# Controlled local runtime startup

The startup path is intentionally split into a read-only preflight and an optional
in-process local-agent construction. It is not a daemon or service manager.

## Preflight

From the repository root:

```bash
python scripts/start_runtime.py --workspace . --agent-id VERITAS --model qwen3.5:9b
```

The command checks Python 3.12+, the required `cryptography` dependency, a readable
workspace directory, the configured Ollama endpoint, and the exact installed model
name from `GET /api/tags`. It does not load a model, execute tools, scan networks,
or write files.

## Instantiate one local agent

Only after preflight succeeds:

```bash
python scripts/start_runtime.py --workspace . --agent-id VERITAS --model qwen3.5:9b --instantiate-agent
```

This calls the existing `build_ollama_workspace_agent` factory. It constructs an
in-process bounded executor with the existing Ollama gateway and workspace/Git tool
registry. It does not launch a persistent process, run a task, or change Ollama.

## Full autonomous controller

The report always marks the full controller as blocked in this startup path.
The repository composition API requires a real source-authenticator and an
operational investigator/research adapter. Neither is provisioned by this script.
No synthetic placeholder is substituted. The controller must remain fail-closed
until those production dependencies are explicitly supplied and independently tested.

## Provider boundary

This startup path continues to use the existing provider-neutral `ModelGateway`
contract and the existing `OllamaGateway` implementation unchanged. It does not
implement a ChatGPT Web adapter or claim that browser UI automation is a stable API.
