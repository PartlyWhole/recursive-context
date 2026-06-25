from rlm_query.corpus import resolve, total_bytes, read_files

def test_resolve_sorts_and_sizes(tmp_path):
    (tmp_path / "b.py").write_text("xx")       # 2 bytes
    (tmp_path / "a.py").write_text("yyyy")     # 4 bytes
    (tmp_path / "skip.txt").write_text("z")
    files = resolve(["*.py"], root=str(tmp_path))
    assert [p for p, _ in files] == ["a.py", "b.py"]   # sorted, root-relative
    assert dict(files) == {"a.py": 4, "b.py": 2}
    assert total_bytes(files) == 6

def test_read_files_returns_text_in_path_order(tmp_path):
    (tmp_path / "a.py").write_text("hello")
    out = read_files(["*.py"], root=str(tmp_path))
    assert out == [("a.py", "hello")]
