import re

from app import architecture
from app.db import Database
from app.settings import Catalog, SettingsStore
from conftest import APP_DIR

CONFIG = APP_DIR / "config"


def build(tmp_path):
    catalog = Catalog(CONFIG)
    store = SettingsStore(CONFIG, Database(tmp_path / "db.sqlite3"), catalog, {"llm": "CPU", "embedding": "CPU", "reranker": "CPU"})
    compose = architecture.load_compose(APP_DIR / "compose" / "compose.yaml")
    return architecture.build(compose, catalog, store.current(), architecture.load_env_file(CONFIG / "images.env"))


def test_components_from_real_compose_with_resolved_images(tmp_path):
    data = build(tmp_path)
    ids = {c["id"] for c in data["components"]}
    assert ids == {"nginx", "backend", "chatqna", "socket-proxy", "metrics-manager"}
    for c in data["components"]:
        assert c["image"] and "${" not in c["image"], c
    assert [c["id"] for c in data["components"] if c["published"]] == ["nginx"]
    assert next(c for c in data["components"] if c["id"] == "metrics-manager")["image"].startswith("intel/metrics-manager:")
    assert {m["stage"]: m["device"] for m in data["models"]} == {"embedding": "CPU", "reranker": "CPU", "llm": "CPU"}


def test_mermaid_edge_labels_are_quoted(tmp_path):
    lines = build(tmp_path)["mermaid"].splitlines()
    edges = [ln for ln in lines if "-->|" in ln]
    assert edges and all(re.search(r'-->\|("[^"]*"|HTTP)\|', ln) for ln in edges), edges


def test_resolve_compose_variables():
    env = {"A": "img:1"}
    assert architecture.resolve("${A:?run make prereq}", env) == "img:1"
    assert architecture.resolve("${B:-fallback}", env) == "fallback"
    assert architecture.resolve("${B:?x}", env) == "<B not set>"
    assert architecture.resolve(None, env) is None
