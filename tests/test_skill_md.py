from pathlib import Path

def test_skill_md_has_frontmatter_and_invocation():
    text = Path("skill/skills/recursive-context/SKILL.md").read_text()
    assert text.startswith("---")
    assert "name: recursive-context" in text
    assert "description:" in text
    assert "python3 -m rlm_query measure" in text
    assert "python3 -m rlm_query run" in text
    assert "CLAUDE_PLUGIN_ROOT" in text
    assert "--mode" in text
