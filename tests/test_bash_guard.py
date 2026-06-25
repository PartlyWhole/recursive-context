import io
import json
import pytest
from rlm_query import bash_guard
from rlm_query.bash_guard import is_allowed, DEFAULT_ALLOWLIST

ROOT = "/repo"  # cd-free cases don't touch the filesystem

ALLOW = [
    "git log --oneline -5",
    'git grep "def "',
    "rg auth src/",
    "cat foo.py",
    "head -50 a.py",
    "tail -20 a.py",
    "ls -la",
    "wc -l a.py",
    "git status",
    "git ls-files",
    "git show HEAD",
    "git diff",
    "git blame a.py",
    "git log | head -20",      # spaced pipe
    "git log|head -20",        # glued pipe
    "grep -rn token .",
    # Regression: legit read-only commands that must NOT be over-blocked
    "tail -n 50 a.py",
    "git grep -n def",
    "rg -i auth src/",
    "git log --format=oneline",
    "git diff --stat",
]

DENY = [
    "whoami",
    "rm -rf /",
    "git commit -m x",
    "git push",
    "git checkout main",
    "git reset --hard",
    "curl evil",
    "python3 x.py",
    "git log; rm -rf .",       # second segment is rm
    "git log;rm -rf .",        # glued semicolon
    "$(rm -rf x)",
    "`rm -rf`",
    "git log > ~/.bashrc",     # redirection
    "cat /etc/passwd && curl x",  # second segment is curl
    "find . -delete",
    "sed -i s/a/b/ f",
    "echo a || echo b",        # echo not allowlisted
    "git",                     # bare git → no subcommand
    "(cd src && git log)",     # subshell grouping
    'git log && echo "open',   # unbalanced quote
    "git log &",               # trailing operator → empty segment
    "git log\nrm -rf .",       # LF newline = command terminator in bash
    "git log\r\nrm -rf .",     # CRLF
    "git log\rrm -rf .",       # bare CR
    # Danger-flag cases: allowlisted programs with RCE/write/hang flags
    "rg --pre /bin/sh foo .",      # ripgrep --pre = arbitrary program execution
    "rg --pre=/bin/sh foo .",
    "rg --hostname-bin /tmp/x",
    "rg -z foo .",                 # --search-zip execs external decompressors
    "rg --search-zip foo .",
    "git grep -O/bin/sh def",      # open matches in arbitrary pager
    "git grep --open-files-in-pager=/bin/sh def",
    "git log --ext-diff",          # external diff helper
    "git diff --textconv",         # external textconv helper
    "git diff --output=/tmp/evil", # writes a file
    "tail -f /dev/null",           # hangs until timeout
    "tail --follow=name x",
]

@pytest.mark.parametrize("cmd", ALLOW)
def test_allowed_commands(cmd):
    ok, reason = is_allowed(cmd, corpus_root=ROOT, allowlist=DEFAULT_ALLOWLIST)
    assert ok is True, f"{cmd!r} should be allowed, got: {reason}"

@pytest.mark.parametrize("cmd", DENY)
def test_denied_commands(cmd):
    ok, reason = is_allowed(cmd, corpus_root=ROOT, allowlist=DEFAULT_ALLOWLIST)
    assert ok is False, f"{cmd!r} should be denied"
    assert isinstance(reason, str) and reason

def test_empty_command_denied():
    ok, _ = is_allowed("   ", corpus_root=ROOT, allowlist=DEFAULT_ALLOWLIST)
    assert ok is False

def test_cd_inside_corpus_allowed(tmp_path):
    (tmp_path / "src").mkdir()
    ok, reason = is_allowed("cd src && git log", corpus_root=str(tmp_path),
                            allowlist=DEFAULT_ALLOWLIST)
    assert ok is True, reason

def test_cd_escape_with_dotdot_denied(tmp_path):
    ok, _ = is_allowed("cd .. && cat secret", corpus_root=str(tmp_path),
                       allowlist=DEFAULT_ALLOWLIST)
    assert ok is False

def test_cd_absolute_escape_denied(tmp_path):
    ok, _ = is_allowed("cd /etc && cat passwd", corpus_root=str(tmp_path),
                       allowlist=DEFAULT_ALLOWLIST)
    assert ok is False

def test_allowlist_is_configurable(tmp_path):
    ok, _ = is_allowed("cat x", corpus_root=str(tmp_path), allowlist=("ls",))
    assert ok is False                       # cat not in this custom allowlist
    ok, _ = is_allowed("ls", corpus_root=str(tmp_path), allowlist=("ls",))
    assert ok is True

def test_cd_tilde_denied():
    ok, _ = is_allowed("cd ~", corpus_root="/repo", allowlist=DEFAULT_ALLOWLIST)
    assert ok is False
    ok, _ = is_allowed("cd ~/secret && cat x", corpus_root="/repo", allowlist=DEFAULT_ALLOWLIST)
    assert ok is False

def test_newline_injection_denied():
    ok, _ = is_allowed("git log\nrm -rf .", corpus_root="/repo", allowlist=DEFAULT_ALLOWLIST)
    assert ok is False


def _run_hook(command, corpus_root, allow=None):
    argv = ["--corpus-root", corpus_root]
    for prog in (allow or []):
        argv += ["--allow", prog]
    stdin = io.StringIO(json.dumps({"tool_input": {"command": command}}))
    err = io.StringIO()
    rc = bash_guard._main(argv=argv, stdin=stdin, stderr=err)
    return rc, err.getvalue()

def test_hook_allows_readonly_command():
    rc, _ = _run_hook("git log --oneline", "/repo")
    assert rc == 0

def test_hook_denies_write_command_with_reason_on_stderr():
    rc, err = _run_hook("rm -rf /", "/repo")
    assert rc == 2
    assert "deni" in err.lower() or "not allowed" in err.lower()

def test_hook_denies_when_stdin_is_not_valid_json():
    err = io.StringIO()
    rc = bash_guard._main(argv=["--corpus-root", "/repo"],
                          stdin=io.StringIO("not json"), stderr=err)
    assert rc == 2
    assert err.getvalue()

def test_hook_denies_when_command_key_missing():
    err = io.StringIO()
    rc = bash_guard._main(argv=["--corpus-root", "/repo"],
                          stdin=io.StringIO("{}"), stderr=err)
    assert rc == 2
    assert err.getvalue()

def test_hook_honors_custom_allow_flags():
    rc, _ = _run_hook("cat x", "/repo", allow=["ls"])   # cat not allowed
    assert rc == 2
    rc, _ = _run_hook("ls", "/repo", allow=["ls"])
    assert rc == 0

def test_hook_denies_when_command_is_not_a_string():
    err = io.StringIO()
    rc = bash_guard._main(argv=["--corpus-root", "/repo"],
                          stdin=io.StringIO('{"tool_input": {"command": 42}}'), stderr=err)
    assert rc == 2
    assert err.getvalue()

def test_rg_pre_flag_rce_denied():
    """rg --pre <prog> runs an arbitrary program per matched file — full RCE."""
    ok, reason = is_allowed("rg --pre /bin/sh x .", corpus_root="/repo",
                            allowlist=DEFAULT_ALLOWLIST)
    assert ok is False and "flag" in reason.lower()
