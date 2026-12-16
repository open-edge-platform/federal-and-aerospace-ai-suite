# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import shutil

import pytest
import yaml

from app import chatqna_config as cc
from app.db import Database
from app.settings import Catalog, SettingsError, SettingsStore, npu_export_complete
from conftest import APP_DIR

CONFIG = APP_DIR / "config"


@pytest.fixture
def store(tmp_path):
    catalog = Catalog(CONFIG)
    return SettingsStore(CONFIG, Database(tmp_path / "db.sqlite3"), catalog, {"llm": "GPU"})


@pytest.fixture
def restricted_config(tmp_path):
    """A config copy whose matrix marks embedding on NPU to_verify and the LLM on NPU unsupported."""
    config = tmp_path / "config"
    shutil.copytree(CONFIG, config)
    matrix = yaml.safe_load((config / "xpu-matrix.yaml").read_text())
    matrix["models"]["google/gemma-4-E2B-it"]["NPU"] = {"status": "unsupported", "reason": "test"}
    matrix["models"]["microsoft/Phi-3.5-mini-instruct"]["NPU"] = {"status": "unsupported", "reason": "test"}
    matrix["models"]["google/embeddinggemma-2"]["NPU"] = {"status": "to_verify", "reason": "test"}
    (config / "xpu-matrix.yaml").write_text(yaml.safe_dump(matrix))
    defaults = yaml.safe_load((config / "settings.default.yaml").read_text())
    defaults["devices"] = {"llm": "GPU", "embedding": "CPU", "reranker": "CPU"}
    (config / "settings.default.yaml").write_text(yaml.safe_dump(defaults))
    return config


def test_render_default_gemma4_english_has_placeholders_and_sources_flag(store):
    text = cc.render_config(store.current(), store.catalog, cc.load_prompts(CONFIG))
    doc = yaml.safe_load(text)
    ms = doc["model_settings"]
    assert ms["LLM_MODEL_ID"] == "google/gemma-4-E2B-it"
    assert ms["RETURN_SOURCES"] is True
    assert doc["device_settings"] == {"EMBEDDING_DEVICE": "NPU", "RERANKER_DEVICE": "NPU", "LLM_DEVICE": "GPU"}
    prompt = ms["PROMPT_TEMPLATE"]
    # The Gemma 4 tokenizer adds no <bos>; no <|think|> keeps thinking off.
    assert prompt.startswith("<bos><|turn>system\n") and "NOT_FOUND" in prompt
    assert "<|think|>" not in prompt
    assert prompt.rstrip("\n").endswith("<turn|>\n<|turn>model")
    # LangChain f-string: formatting with only these two keys must work.
    assert "QQQ" in prompt.format(context="CCC", question="QQQ")


def test_render_phi3(store):
    settings = store.current()
    settings["models"]["llm"] = "microsoft/Phi-3.5-mini-instruct"
    prompt = yaml.safe_load(cc.render_config(settings, store.catalog, cc.load_prompts(CONFIG)))["model_settings"][
        "PROMPT_TEMPLATE"
    ]
    assert prompt.startswith("<|system|>") and "QQQ" in prompt.format(context="CCC", question="QQQ")


def test_every_prompt_format_is_defined():
    prompts = cc.load_prompts(CONFIG)
    for m in Catalog(CONFIG).models_for("llm"):
        assert cc.render_prompt(prompts, m["prompt_format"], "en")
        assert cc.render_retrieval_prompt(prompts, m["prompt_format"], "pl").count("{question}") == 1


def test_render_embedding_settings_per_model(store):
    prompts = cc.load_prompts(CONFIG)
    ms = yaml.safe_load(cc.render_config(store.current(), store.catalog, prompts))["model_settings"]
    assert ms["EMBEDDING_MODEL_ID"] == "google/embeddinggemma-2"
    assert ms["EMBEDDING_POOLING"] == "mean"
    assert ms["EMBEDDING_QUERY_PREFIX"] == "task: search result | query: "
    assert ms["EMBEDDING_DOCUMENT_PREFIX"] == "title: none | text: "
    assert ms["EMBEDDING_INFERENCE_PRECISION"] == "f32"
    assert ms["NPU_EMBEDDING_BATCH"] == 1
    settings = store.current()
    settings["models"]["embedding"] = "ibm-granite/granite-embedding-125m-english"
    ms = yaml.safe_load(cc.render_config(settings, store.catalog, prompts))["model_settings"]
    # No `embedding:` block: chatqna-core keeps its stock pooling and prefixes.
    assert not any(k.startswith("EMBEDDING_") and k != "EMBEDDING_MODEL_ID" for k in ms)
    assert "NPU_EMBEDDING_BATCH" not in ms


def test_export_block_only_on_llms_with_a_known_mode():
    for m in Catalog(CONFIG).models:
        export = m.get("export")
        if export is None:
            continue
        if export.get("kind") == "embedding":
            assert m["stage"] == "embedding" and set(export) == {"kind"}
            assert m["embedding"]["pooling"] in {"cls", "mean"}
            continue
        assert m["stage"] == "llm"
        for key in ("weight_compression", "npu_weight_compression"):
            wc = export[key]
            assert wc["mode"] in {"INT4_ASYM", "INT4_SYM", "INT8_ASYM"} and (
                wc["group_size"] > 0 or wc["group_size"] == -1
            )
            assert 0 < wc["ratio"] <= 1
        # The NPU runs int4 symmetric channel-wise weights.
        assert (
            export["npu_weight_compression"]["mode"] == "INT4_SYM"
            and export["npu_weight_compression"]["group_size"] == -1
        )


def test_render_polish_and_neural_chat(store):
    prompts = cc.load_prompts(CONFIG)
    settings = store.current() | {"language": "pl"}
    assert (
        "Polish"
        in yaml.safe_load(cc.render_config(settings, store.catalog, prompts))["model_settings"]["PROMPT_TEMPLATE"]
    )
    settings = store.current()
    settings["models"]["llm"] = "Intel/neural-chat-7b-v3-3"
    prompt = yaml.safe_load(cc.render_config(settings, store.catalog, prompts))["model_settings"]["PROMPT_TEMPLATE"]
    assert prompt.startswith("### System:")
    settings["models"]["llm"] = "mistralai/Mistral-7B-Instruct-v0.3"
    prompt = yaml.safe_load(cc.render_config(settings, store.catalog, prompts))["model_settings"]["PROMPT_TEMPLATE"]
    assert prompt.startswith("[INST] ") and prompt.rstrip().endswith("[/INST]")


def test_language_reminder_follows_the_question():
    prompts = cc.load_prompts(CONFIG)
    pl = cc.render_prompt(prompts, "phi3", "pl").format(context="CCC", question="QQQ")
    assert "QQQ\nAnswer in Polish" in pl and pl.index("Answer in Polish") < pl.index("<|assistant|>")
    en = cc.render_prompt(prompts, "phi3", "en").format(context="CCC", question="QQQ")
    assert "Question: QQQ\nEnd every numbered step with the one source label" in en
    nc = cc.render_prompt(prompts, "neural_chat", "en").format(context="CCC", question="QQQ")
    assert "QQQ\nEnd every numbered step" in nc and nc.rstrip().endswith("### Assistant:")
    no_reminder = dict(prompts, reminders={"en": ""})
    assert "Question: QQQ<|end|>" in cc.render_prompt(no_reminder, "phi3", "en").format(context="CCC", question="QQQ")


def test_retrieval_rewrite_only_for_polish(store):
    prompts = cc.load_prompts(CONFIG)
    en = yaml.safe_load(cc.render_config(store.current(), store.catalog, prompts))["model_settings"]
    assert en["RETRIEVAL_TRANSLATE_PROMPT"] == "" and en["RERANK_TOP_N"] == cc.RERANK_TOP_N
    pl = yaml.safe_load(cc.render_config(store.current() | {"language": "pl"}, store.catalog, prompts))[
        "model_settings"
    ]
    rewrite = pl["RETRIEVAL_TRANSLATE_PROMPT"]
    assert rewrite.startswith("<bos><|turn>user\n") and "into English" in rewrite
    assert "QQQ<turn|>\n<|turn>model" in rewrite.replace("{question}", "QQQ")
    for fmt in ("neural_chat", "mistral"):
        assert cc.render_retrieval_prompt(prompts, fmt, "pl").count("{question}") == 1


def test_installed_models(tmp_path):
    from conftest import seed_model

    catalog = Catalog(CONFIG, model_cache_dir=tmp_path)
    assert not catalog.installed("google/gemma-4-E2B-it")
    seed_model(tmp_path, "google/gemma-4-E2B-it")
    assert catalog.installed("google/gemma-4-E2B-it")
    store = SettingsStore(CONFIG, Database(tmp_path / "db.sqlite3"), catalog, {"llm": "GPU"})
    with pytest.raises(SettingsError) as exc:
        store.preview({"min_relevance": 0.2})
    assert exc.value.code == "model_not_installed" and "make prereq" in exc.value.message


def test_installed_per_device(tmp_path):
    from conftest import seed_model

    catalog = Catalog(CONFIG, model_cache_dir=tmp_path)
    phi, granite = "microsoft/Phi-3.5-mini-instruct", "ibm-granite/granite-embedding-125m-english"
    seed_model(tmp_path, phi)
    seed_model(tmp_path, granite)
    assert catalog.installed(phi, "GPU") and catalog.installed(phi, "CPU")
    assert not catalog.installed(phi, "NPU")
    assert catalog.installed(granite, "NPU")  # encoders use the same IR on every device
    (tmp_path / phi / "npu").mkdir()
    (tmp_path / phi / "npu" / "openvino_model.xml").write_text("x")
    assert not npu_export_complete(tmp_path / phi / "npu") and not catalog.installed(phi, "NPU")
    seed_model(tmp_path, phi, npu=True)
    assert catalog.installed(phi, "NPU")
    assert not Catalog(CONFIG, model_cache_dir=tmp_path).installed("Intel/neural-chat-7b-v3-3", "NPU")


def test_default_devices_from_env(tmp_path):
    db = Database(tmp_path / "db.sqlite3")
    store = SettingsStore(CONFIG, db, Catalog(CONFIG), {"llm": "cpu", "embedding": "GPU", "reranker": ""})
    assert store.current()["devices"] == {"llm": "CPU", "embedding": "GPU", "reranker": "NPU"}
    assert SettingsStore(CONFIG, db, Catalog(CONFIG)).current()["devices"] == {
        "llm": "GPU",
        "embedding": "NPU",
        "reranker": "NPU",
    }


def test_render_rejects_braces():
    prompts = {"formats": {"phi3": "{instructions} {context} {question}"}, "profiles": {"sop": {"en": "use {x}"}}}
    with pytest.raises(cc.RenderError):
        cc.render_prompt(prompts, "phi3", "en")


def test_write_config_atomic(tmp_path):
    cc.write_config(tmp_path, "a: 1\n")
    assert cc.read_config(tmp_path) == "a: 1\n"
    assert [p.name for p in tmp_path.iterdir()] == ["config.yaml"]


def test_preview_restart_detection(store):
    merged, restart = store.preview({"min_relevance": 0.2})
    assert restart is False and merged["min_relevance"] == 0.2
    _, restart = store.preview({"devices": {"llm": "CPU"}})
    assert restart is True
    _, restart = store.preview({"limits": {"max_documents": 5}})
    assert restart is False


@pytest.mark.parametrize(
    "patch",
    [
        {"devices": {"llm": "NPU"}},
        {"models": {"llm": "microsoft/Phi-3.5-mini-instruct"}, "devices": {"llm": "NPU"}},
        {"devices": {"llm": "CPU", "embedding": "GPU", "reranker": "NPU"}},
    ],
)
def test_accelerator_placements_allowed(store, patch):
    merged, restart = store.preview(patch)
    assert restart is True and merged["devices"].items() >= patch["devices"].items()


@pytest.mark.parametrize("patch", [{"devices": {"llm": "NPU"}}, {"devices": {"embedding": "NPU"}}])
def test_matrix_rejects_placement(tmp_path, restricted_config, patch):
    store = SettingsStore(restricted_config, Database(tmp_path / "db.sqlite3"), Catalog(restricted_config))
    with pytest.raises(SettingsError) as exc:
        store.preview(patch)
    assert exc.value.code == "placement_not_allowed"


@pytest.mark.parametrize(
    "patch,code",
    [
        ({"models": {"llm": "example-org/not-allowlisted"}}, "model_not_allowed"),
        ({"language": "de"}, "unknown_language"),
        ({"models": {"llm": "Intel/neural-chat-7b-v3-3"}, "language": "pl"}, "language_not_supported"),
        ({"limits": {"max_documents": 0}}, "invalid_limit"),
        ({"bogus": 1}, "unknown_setting"),
    ],
)
def test_preview_rejects(store, patch, code):
    with pytest.raises(SettingsError) as exc:
        store.preview(patch)
    assert exc.value.code == code


def test_experimental_placement_opt_in(tmp_path, restricted_config):
    catalog = Catalog(restricted_config, allow_experimental=True)
    store = SettingsStore(restricted_config, Database(tmp_path / "db.sqlite3"), catalog)
    _, restart = store.preview({"devices": {"embedding": "NPU"}})
    assert restart is True


def test_save_keeps_only_overrides(store):
    merged, _ = store.preview({"language": "pl"})
    store.save(merged)
    assert store.db.get_json("settings") == {"language": "pl"}
    assert store.current()["language"] == "pl"
