from pathlib import Path

def test_skill_md_has_frontmatter_and_invocation():
    text = Path("skill/SKILL.md").read_text()
    assert text.startswith("---")
    assert "name: recursive-context" in text
    assert "description:" in text
    assert "python -m rlm_query measure" in text
    assert "python -m rlm_query run" in text
    assert "CLAUDE_PLUGIN_ROOT" in text
