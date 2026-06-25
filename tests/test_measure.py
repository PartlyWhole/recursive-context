from rlm_query.config import Config
from rlm_query.measure import gate

def test_gate_under_threshold_does_not_fire():
    c = Config(threshold_tokens=10)          # threshold_bytes == 40
    v = gate(total_bytes=39, config=c)
    assert v["fired"] is False
    assert v["corpus_bytes"] == 39
    assert v["corpus_tokens_est"] == 9       # 39 // 4
    assert v["threshold_in_effect"] == 40

def test_gate_at_threshold_does_not_fire_strict_gt():
    c = Config(threshold_tokens=10)          # threshold_bytes == 40
    assert gate(total_bytes=40, config=c)["fired"] is False

def test_gate_over_threshold_fires():
    c = Config(threshold_tokens=10)
    assert gate(total_bytes=41, config=c)["fired"] is True
