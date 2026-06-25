from rlm_query.config import Config
from rlm_query.bash_guard import DEFAULT_ALLOWLIST

def test_defaults_and_derived():
    c = Config()
    assert c.threshold_tokens == 50000
    assert c.chars_per_token == 4
    assert c.threshold_bytes == 200000          # 50000 * 4
    assert c.chunk_budget_tokens == 8000
    assert c.chunk_budget_chars == 32000        # 8000 * 4
    assert c.max_parallel == 5
    assert c.max_attempts == 2
    assert c.prepass_enabled is True
    assert c.effort_map == "medium" and c.effort_reduce == "high"
    assert c.journal_path == ".recursive-context/journal"

def test_from_overrides_partial():
    c = Config.from_overrides({"threshold_tokens": 10000, "prepass_enabled": False})
    assert c.threshold_tokens == 10000 and c.threshold_bytes == 40000
    assert c.prepass_enabled is False
    assert c.chunk_budget_tokens == 8000        # untouched default

def test_from_overrides_rejects_unknown_key():
    import pytest
    with pytest.raises(ValueError):
        Config.from_overrides({"nope": 1})

def test_config_explore_defaults():
    c = Config()
    assert c.mode == "explore"
    assert c.explore_budget_usd == 1.0
    assert c.effort_explore == "high"
    assert c.explore_timeout == 300
    assert c.bash_allowlist == DEFAULT_ALLOWLIST

def test_config_explore_overrides():
    c = Config.from_overrides({"mode": "fixed", "explore_budget_usd": 2.5})
    assert c.mode == "fixed" and c.explore_budget_usd == 2.5

def test_config_rejects_unknown_explore_key():
    import pytest
    with pytest.raises(ValueError):
        Config.from_overrides({"explore_budgett": 2.0})
