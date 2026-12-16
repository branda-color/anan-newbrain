#!/usr/bin/env python3
"""Antigravity PreToolUse hook: 限制讀檔工具無界全讀大檔，避免消耗過多 Token。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

MAX_FULL_READ_LINES = 200
MAX_SLICE_LINES = 250
# agy CLI 的讀檔工具是 read_file（參數 Path）；Antigravity IDE／2.0 為 view_file（參數 AbsolutePath）。
READ_TOOL_NAMES = ("read_file", "view_file")


def _is_binary_sample(path: Path) -> bool:
    with path.open("rb") as f:
        chunk = f.read(8192)
    return b"\x00" in chunk


def _count_lines(path: Path) -> int:
    with path.open("r", encoding="utf-8", errors="ignore") as f:
        return sum(1 for _ in f)


def _to_int(value: object) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def evaluate(payload: dict) -> dict:
    tool_call = payload.get("toolCall")
    if not isinstance(tool_call, dict):
        return {}

    if tool_call.get("name") not in READ_TOOL_NAMES:
        return {}

    args = tool_call.get("args")
    if not isinstance(args, dict):
        return {}

    raw_path = args.get("Path") or args.get("AbsolutePath")
    if not isinstance(raw_path, str) or not raw_path.strip():
        return {}

    target = Path(raw_path)
    if not target.is_file():
        return {}

    try:
        if _is_binary_sample(target):
            return {}
        total_lines = _count_lines(target)
    except OSError:
        return {}

    if total_lines <= MAX_FULL_READ_LINES:
        return {}

    start = _to_int(args.get("StartLine"))
    end = _to_int(args.get("EndLine"))

    if start is None and end is None:
        return {
            "decision": "deny",
            "reason": (
                f"檔案共有 {total_lines} 行（超過 {MAX_FULL_READ_LINES} 行上限），"
                "禁止無區間全讀。請先用搜尋定位目標行號，再帶 StartLine 與 EndLine 分段讀取。"
            ),
        }

    effective_start = max(1, start if start is not None else 1)
    effective_end = min(total_lines, end if end is not None else total_lines)
    requested_lines = max(0, effective_end - effective_start + 1)

    if requested_lines > MAX_SLICE_LINES:
        return {
            "decision": "deny",
            "reason": (
                f"本次要求讀取 {requested_lines} 行（第 {effective_start}–{effective_end} 行，"
                f"超過單次 {MAX_SLICE_LINES} 行上限）。請縮小 StartLine/EndLine 區間分段讀取。"
            ),
        }

    return {}


def main() -> int:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
    except Exception:
        print("{}")
        return 0

    result = evaluate(payload if isinstance(payload, dict) else {})
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
