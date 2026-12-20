"""Tests for dropbrief.archdiff — the arch-delta primitive (residual value)."""

from __future__ import annotations

from dropbrief import ArchDelta, FieldDelta
from dropbrief.archdiff import compute_arch_delta, flatten, reproduce_reddit_finding, summarize


def _delta(cur: dict, prior: dict) -> ArchDelta:
    return compute_arch_delta(cur, prior, "Qwen/Qwen3.8-27B", "Qwen/Qwen3.6-27B")


def test_flatten_dotted_paths():
    flat = flatten({"a": 1, "b": {"c": 2, "d": {"e": 3}}, "_name_or_path": "x"})
    assert flat == {"a": 1, "b.c": 2, "b.d.e": 3}
    # bookkeeping keys are dropped so they don't mask an identical-arch verdict
    assert "_name_or_path" not in flat


def test_identical_configs_mean_identical_arch():
    cfg = {
        "model_type": "qwen3",
        "architectures": ["Qwen3ForCausalLM"],
        "hidden_size": 5120,
        "num_attention_heads": 40,
        "num_hidden_layers": 64,
        "num_key_value_heads": 8,
        "intermediate_size": 13824,
        "max_position_embeddings": 32768,
        "vocab_size": 152064,
        "_name_or_path": "Qwen/Qwen3.8-27B",  # noise — must not count
    }
    delta = _delta(cfg, {**cfg, "_name_or_path": "Qwen/Qwen3.6-27B"})
    assert delta.is_identical_arch is True
    assert delta.changed_fields == []
    assert delta.unchanged_count == 9


def test_detects_added_removed_changed():
    cur = {"model_type": "qwen3", "hidden_size": 5120, "new_field": 1, "rope": {"theta": 1000000}}
    prior = {
        "model_type": "qwen3",
        "hidden_size": 5120,
        "dropped_field": 9,
        "rope": {"theta": 10000},
    }
    delta = _delta(cur, prior)
    kinds = {f.field: f.change for f in delta.changed_fields}
    assert kinds == {"new_field": "added", "dropped_field": "removed", "rope.theta": "changed"}
    assert delta.is_identical_arch is False
    added = next(f for f in delta.changed_fields if f.field == "new_field")
    assert added.old is None and added.new == 1
    changed = next(f for f in delta.changed_fields if f.field == "rope.theta")
    assert changed.old == 10000 and changed.new == 1000000


def test_summarize_identical():
    delta = _delta({"a": 1}, {"a": 1})
    s = summarize(delta)
    assert "完全一致" in s
    assert "0 项变更" in s


def test_summarize_changed_lists_fields():
    delta = _delta({"a": 1}, {"a": 2})
    s = summarize(delta)
    assert "1 项架构变更" in s
    assert "a" in s


def test_reproduce_reddit_finding_cites_identical_arch():
    # The Qwen3.8-27B identical-arch delta reproduces the registered
    # /r/LocalLLaMA/comments/1voblcs finding — the citation is auto-attached.
    citation = reproduce_reddit_finding(_delta({"a": 1}, {"a": 1}))
    assert citation is not None
    assert "1voblcs" in citation
    assert "reddit" in citation


def test_reproduce_reddit_finding_silent_on_changed_arch():
    assert reproduce_reddit_finding(_delta({"a": 1}, {"a": 2})) is None


def test_reproduce_reddit_finding_silent_on_unregistered_model():
    delta = compute_arch_delta({"a": 1}, {"a": 1}, "Some/Unknown-Drop", "Some/Prior")
    assert reproduce_reddit_finding(delta) is None


def test_zero_compared_fields_is_indeterminate_not_identical():
    delta = _delta({}, {})
    assert delta.is_identical_arch is False
    assert delta.changed_fields == []
    assert delta.unchanged_count == 0
    summary = summarize(delta)
    for forbidden in ("完全一致", "0 个配置字段逐一相同", "能力增益来自训练"):
        assert forbidden not in summary
    assert "无法判定" in summary
    assert reproduce_reddit_finding(delta) is None


def test_list_reordering_is_not_an_arch_change():
    delta = _delta({"architectures": ["B", "A"], "x": 1}, {"architectures": ["A", "B"], "x": 1})
    assert delta.is_identical_arch is True
    assert delta.changed_fields == []
    assert "完全一致" in summarize(delta)
    citation = reproduce_reddit_finding(delta)
    assert citation is not None and "1voblcs" in citation


def test_list_content_and_duplicates_still_reported_as_changed():
    subset = _delta({"architectures": ["A", "B"]}, {"architectures": ["A"]})
    assert subset.is_identical_arch is False
    assert [f.field for f in subset.changed_fields] == ["architectures"]

    duplicates = _delta(
        {"architectures": ["A", "A", "B"]}, {"architectures": ["A", "B", "B"]}
    )
    assert duplicates.is_identical_arch is False
    assert [f.field for f in duplicates.changed_fields] == ["architectures"]
