from __future__ import annotations
import re
from dataclasses import dataclass

# Boundary signals: markdown headings and common top-level definition keywords.
DEF_RE = re.compile(
    r"^\s{0,3}(#{1,6}\s|def\s|class\s|(export\s+)?(async\s+)?function\b|"
    r"func\s|fn\s|public\s|private\s|protected\s|interface\s|struct\s|type\s)"
)

@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    path: str
    start_line: int     # 1-indexed inclusive
    end_line: int       # 1-indexed inclusive
    text: str
    content_type: str

def _fence_mask(lines: list[str]) -> list[bool]:
    """Mark lines that are inside (or delimit) a ``` fenced block."""
    mask = [False] * len(lines)
    in_fence = False
    for i, ln in enumerate(lines):
        if ln.lstrip().startswith("```"):
            mask[i] = True
            in_fence = not in_fence
        else:
            mask[i] = in_fence
    return mask

def _unit_starts(lines: list[str], fence: list[bool]) -> list[int]:
    """0-indexed start of each unit: after a blank line, or at a def/heading line.
    Never inside a fence."""
    starts = [0]
    for i in range(1, len(lines)):
        if fence[i]:
            continue
        after_blank = lines[i - 1].strip() == "" and lines[i].strip() != ""
        if after_blank or DEF_RE.match(lines[i]):
            starts.append(i)
    return sorted(set(starts))

def _units(lines: list[str]) -> list[tuple[int, int]]:
    starts = _unit_starts(lines, _fence_mask(lines))
    return [(s, starts[k + 1] if k + 1 < len(starts) else len(lines))
            for k, s in enumerate(starts)]

def _window_split_indices(lines, s, e, budget_chars, overlap_lines):
    """Split line range [s, e) into windows <= budget_chars, overlapping by overlap_lines."""
    windows, i = [], s
    while i < e:
        j, cur = i, 0
        while j < e:
            add = len(lines[j]) + (1 if j > i else 0)
            if cur + add > budget_chars and j > i:
                break
            cur += add
            j += 1
        windows.append((i, j))
        if j >= e:
            break
        i = max(j - overlap_lines, i + 1)   # advance with overlap; guarantee progress
    return windows

def chunk_file(path, text, *, content_type, budget_chars, overlap_lines):
    if text == "":
        return []
    # Fix B: strip trailing \r from each line so CRLF files are handled cleanly.
    lines = [ln.rstrip("\r") for ln in text.split("\n")]
    # Fix C: a file ending with \n produces a spurious trailing empty element;
    # drop it so end_line is not inflated by 1.
    if lines and lines[-1] == "":
        lines = lines[:-1]
    if not lines:
        return []
    groups: list[tuple[int, int]] = []
    cur_s = cur_e = None
    cur_len = 0
    for (s, e) in _units(lines):
        ulen = len("\n".join(lines[s:e]))
        if ulen > budget_chars:
            if cur_s is not None:
                groups.append((cur_s, cur_e)); cur_s = cur_e = None; cur_len = 0
            groups.extend(_window_split_indices(lines, s, e, budget_chars, overlap_lines))
            continue
        if cur_s is None:
            cur_s, cur_e, cur_len = s, e, ulen
        elif cur_len + 1 + ulen <= budget_chars:
            cur_e, cur_len = e, cur_len + 1 + ulen
        else:
            groups.append((cur_s, cur_e))
            cur_s, cur_e, cur_len = s, e, ulen
    if cur_s is not None:
        groups.append((cur_s, cur_e))
    # Fix A: expand groups that are a single oversized line into character slices.
    chunks = []
    i = 0
    for (s, e) in groups:
        if e - s == 1:
            line_text = lines[s]
            line_no = s + 1     # 1-indexed
            if len(line_text) > budget_chars:
                for offset in range(0, len(line_text), budget_chars):
                    slice_text = line_text[offset:offset + budget_chars]
                    chunks.append(Chunk(
                        chunk_id=f"{path}#{i:04d}", path=path,
                        start_line=line_no, end_line=line_no,
                        text=slice_text, content_type=content_type,
                    ))
                    i += 1
                continue
        chunks.append(Chunk(
            chunk_id=f"{path}#{i:04d}", path=path,
            start_line=s + 1, end_line=e, text="\n".join(lines[s:e]),
            content_type=content_type,
        ))
        i += 1
    return chunks
