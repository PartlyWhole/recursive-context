from __future__ import annotations
import glob, os

def resolve(globs: list[str], root: str = ".") -> list[tuple[str, int]]:
    seen: dict[str, int] = {}
    for pattern in globs:
        for abs_path in glob.glob(os.path.join(root, pattern), recursive=True):
            if os.path.isfile(abs_path):
                rel = os.path.relpath(abs_path, root)
                seen[rel] = os.path.getsize(abs_path)
    return sorted(seen.items())

def total_bytes(files: list[tuple[str, int]]) -> int:
    return sum(size for _, size in files)

def read_files(globs: list[str], root: str = ".") -> list[tuple[str, str]]:
    out = []
    for rel, _ in resolve(globs, root):
        with open(os.path.join(root, rel), "r", encoding="utf-8", errors="replace") as fh:
            out.append((rel, fh.read()))
    return out
