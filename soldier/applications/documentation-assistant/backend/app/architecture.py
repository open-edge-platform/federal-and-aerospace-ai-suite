"""Architecture page data (static).

Built from the compose file (services, images, profiles), the model allowlist and
the current settings (placement). No runtime introspection of other containers.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from .settings import Catalog

SERVICES = {
    "nginx": {
        "name": "nginx + UI (Lit web components)", "kind": "business",
        "role": "Only published port. Serves the touch UI (Ask, Library, Settings, Prerequisites, "
                "Architecture, Demo; pdf.js viewer, bundled offline) and proxies /api to the backend (SSE unbuffered).",
        "apis": [{"interface": "HTTP (container :8080)", "standard": "yes", "spec": "HTTP/1.1"}],
    },
    "backend": {
        "name": "Documentation Assistant backend", "kind": "business",
        "role": "Upload limits, library + re-ingest, SOP answer assembly and citations, grounding rule, "
                "settings + pipeline switch, metrics normalizer, prerequisites.",
        "apis": [
            {"interface": "/api/v1/ask (SSE), /api/v1/documents, /api/v1/settings", "standard": "app REST (OpenAPI at /api/docs)",
             "spec": "REST + SSE"},
        ],
    },
    "chatqna": {
        "name": "chatqna-core (OEP sample application)", "kind": "oep",
        "role": "Ingestion (PyPDF, chunking), embedding, FAISS (saved to data/chatqna/index), reranking and LLM generation, in one process "
                "(optimum-intel/OpenVINO; OpenVINO GenAI for the LLM on NPU). Returns the retrieved sources "
                "with each answer (RETURN_SOURCES).",
        "apis": [
            {"interface": "/chat, /documents, /health, /devices, /model", "standard": "OEP REST (OpenAPI documented)",
             "spec": "chatqna-core API reference"},
        ],
    },
    "metrics-manager": {
        "name": "metrics-manager (OEP, with Telegraf)", "kind": "support",
        "role": "Collects CPU/GPU/NPU/memory/power series (Telegraf + metrics-manager CPU, GPU and NPU plugins) and app KPIs; "
                "writes JSONL for benchmarks.",
        "apis": [
            {"interface": "/api/v1/metrics/latest, POST /api/v1/metrics", "standard": "OEP REST (JSON)", "spec": "metrics-manager"},
            {"interface": "Telegraf :9273 /metrics", "standard": "yes", "spec": "Prometheus exposition"},
        ],
    },
    "socket-proxy": {
        "name": "Docker socket proxy", "kind": "support",
        "role": "Allows the backend exactly two Docker API calls: inspect and restart the chatqna container.",
        "apis": [{"interface": "GET /containers/<chatqna>/json, POST /containers/<chatqna>/restart", "standard": "yes",
                  "spec": "Docker Engine API (allowlisted subset)"}],
    },
}

EDGES = [
    ("nginx", "backend", "/api (REST + SSE)"),
    ("backend", "chatqna", "/chat (SSE + sources), /documents"),
    ("backend", "metrics-manager", "latest series, KPI push"),
    ("backend", "socket-proxy", "restart chatqna"),
]

STORES = [
    {"name": "FAISS (chatqna-core, data/chatqna/index)", "holds": "Chunk vectors + chunk text + source/page metadata",
     "persistence": "disk, saved on every change (memory only in ephemeral mode); dropped and rebuilt from "
                    "originals when the embedding model or its settings change"},
    {"name": "Originals (data/app/originals)", "holds": "Uploaded PDF/DOCX/TXT files (sha256 checked)",
     "persistence": "disk (tmpfs in ephemeral mode); purge removes all"},
    {"name": "SQLite (data/app/app.sqlite3)", "holds": "Settings, document list and status, switch history. No chat history.",
     "persistence": "disk (tmpfs in ephemeral mode)"},
    {"name": "Model cache (data/chatqna/model_cache)", "holds": "Approved HF snapshots + OpenVINO IR (INT8 LLM)",
     "persistence": "disk, seeded by make prereq"},
    {"name": "Metrics JSONL (metrics volume)", "holds": "Platform series + app KPIs (IDs and numbers only)",
     "persistence": "rotated; retention 300 s in memory"},
]


def load_compose(path: Path) -> dict:
    with path.open(encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def load_env_file(path: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.strip().partition("=")
            if sep and key and not key.startswith("#"):
                env[key.strip()] = value.strip().strip("'\"")
    return env


def resolve(value: str | None, env: dict[str, str]) -> str | None:
    """Expands compose-style ${VAR}, ${VAR:-default} and ${VAR:?message} from `env`."""
    if value is None:
        return None

    def repl(m: re.Match) -> str:
        name, op, arg = m.group(1), m.group(2), m.group(3) or ""
        if env.get(name):
            return env[name]
        return arg if op == ":-" else f"<{name} not set>"

    return re.sub(r"\$\{(\w+)(?:(:[-?])([^}]*))?\}", repl, value)


def build(compose: dict, catalog: Catalog, settings: dict, env: dict[str, str] | None = None) -> dict:
    env = env or {}
    components = []
    for sid, svc in (compose.get("services") or {}).items():
        meta = SERVICES.get(sid, {"name": sid, "kind": "support", "role": "", "apis": []})
        components.append({
            "id": sid, **meta,
            "image": resolve(svc.get("image"), env) or ("built locally" if svc.get("build") else None),
            "profiles": svc.get("profiles", ["core"]),
            "published": bool(svc.get("ports")),
        })
    ids = {c["id"] for c in components}
    models = []
    for stage in ("embedding", "reranker", "llm"):
        model = catalog.model(settings["models"][stage]) or {"id": settings["models"][stage]}
        device = settings["devices"][stage]
        models.append({
            "stage": stage, "id": model["id"], "params": model.get("params"), "use": model.get("use"),
            "backend": model.get("backend"), "device": device, "license": model.get("license"),
            "placement": catalog.placement(model["id"], device)["status"],
        })
    edges = [{"from": a, "to": b, "label": label} for a, b, label in EDGES if a in ids and b in ids]
    return {
        "components": components,
        "edges": edges,
        "models": models,
        "stores": STORES,
        "mermaid": mermaid(components, edges, models),
    }


def mermaid(components: list[dict], edges: list[dict], models: list[dict]) -> str:
    lines = ["flowchart LR", "  user([Technician]) -->|HTTP| nginx"]
    for c in components:
        label = c["name"].replace('"', "'")
        if c["id"] == "chatqna":
            placement = "<br/>".join(f"{m['stage']}: {m['id'].split('/')[-1]} · {m['device']}" for m in models)
            label = f"{label}<br/><small>{placement}</small>"
        lines.append(f'  {_node(c["id"])}["{label}"]:::{c["kind"]}')
    for e in edges:
        label = e["label"].replace('"', "'")
        lines.append(f'  {_node(e["from"])} -->|"{label}"| {_node(e["to"])}')
    lines.append('  chatqna --- faiss[("FAISS index")]:::store')
    lines.append('  backend --- sqlite[("SQLite + originals")]:::store')
    lines += [
        "  classDef business fill:#dbeafe,stroke:#1d4ed8,stroke-width:2px,color:#0f172a",
        "  classDef oep fill:#dcfce7,stroke:#15803d,stroke-width:2px,color:#0f172a",
        "  classDef support fill:#e5e7eb,stroke:#374151,stroke-width:2px,color:#0f172a",
        "  classDef store fill:#fef3c7,stroke:#b45309,stroke-width:2px,color:#0f172a",
    ]
    return "\n".join(lines)


def _node(sid: str) -> str:
    return sid.replace("-", "_")
