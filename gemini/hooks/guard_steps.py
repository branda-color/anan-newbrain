#!/usr/bin/env python3
"""Antigravity PreInvocation hook: 偵測單輪工具迴圈與長對話膨脹，於門檻處注入煞車提醒。"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

TURN_INVOCATION_THRESHOLDS = (10, 20)
TOTAL_STEPS_THRESHOLDS = (45, 80)
MAX_TRACKED_CONVERSATIONS = 50


def _state_path(payload: dict) -> Path:
    artifact_dir = payload.get("artifactDirectoryPath")
    if isinstance(artifact_dir, str) and artifact_dir.strip():
        return Path(artifact_dir) / "scratch" / ".guard_steps_state.json"
    return Path(tempfile.gettempdir()) / "anan_guard_steps_state.json"


def _load_state(path: Path) -> dict:
    try:
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except (OSError, json.JSONDecodeError):
        pass
    return {}


def _save_state(path: Path, state: dict) -> None:
    try:
        if len(state) > MAX_TRACKED_CONVERSATIONS:
            keys = list(state.keys())[-MAX_TRACKED_CONVERSATIONS:]
            state = {k: state[k] for k in keys}
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def _highest_crossed(value: int, thresholds: tuple[int, ...]) -> int | None:
    crossed = [t for t in thresholds if value >= t]
    return max(crossed) if crossed else None


def evaluate(payload: dict) -> dict:
    conv_id = payload.get("conversationId")
    inv_num = payload.get("invocationNum")
    total_steps = payload.get("initialNumSteps")

    if not isinstance(conv_id, str) or not conv_id:
        return {}
    if not isinstance(inv_num, int) or not isinstance(total_steps, int):
        return {}

    state_file = _state_path(payload)
    state = _load_state(state_file)
    entry = state.get(conv_id)
    if not isinstance(entry, dict):
        entry = {"turn_bucket": 0, "total_bucket": 0}

    if inv_num == 0:
        entry["turn_bucket"] = 0

    notices: list[str] = []

    turn_bucket = _highest_crossed(inv_num, TURN_INVOCATION_THRESHOLDS)
    if turn_bucket is not None and turn_bucket > entry.get("turn_bucket", 0):
        entry["turn_bucket"] = turn_bucket
        notices.append(
            f"[Token 煞車] 本輪已連續呼叫模型 {inv_num} 次（通常代表除錯或試錯迴圈）。"
            "若同一問題已嘗試超過 3 次仍未解決，請立刻停止盲試，整理精簡錯誤與卡點回報使用者。"
        )

    total_bucket = _highest_crossed(total_steps, TOTAL_STEPS_THRESHOLDS)
    if (
        inv_num == 0
        and total_bucket is not None
        and total_bucket > entry.get("total_bucket", 0)
    ):
        entry["total_bucket"] = total_bucket
        notices.append(
            f"[Token 煞車] 本對話累積已達 {total_steps} 步，每步重送 Context 成本已明顯放大。"
            "完成手邊最小段落後請收斂結算；進複審或下一個模組建議開新對話接手。"
        )

    state[conv_id] = entry
    _save_state(state_file, state)

    if not notices:
        return {}

    return {
        "injectSteps": [
            {"systemMessage": {"systemMessage": "\n".join(notices)}}
        ]
    }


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
