#!/usr/bin/env python3
"""Antigravity PreToolUse hook: 防止 WSL 呼叫 Windows (*.exe) 或 docker 指令時因未關閉 stdin 或缺少 NotificationTimeoutSeconds 而無聲卡死。"""

from __future__ import annotations

import json
import re
import sys

DEFAULT_NOTIFY_TIMEOUT_SEC = 30
_WIN_OR_DOCKER_RE = re.compile(
    r"(?:^|[\s;|&(])(?:[^\s;|&\"']+\.exe|docker)(?:$|[\s;|&)])",
    re.IGNORECASE,
)
_HAS_STDIN_RE = re.compile(r"<\s*/dev/null|<<")


def evaluate(payload: dict) -> dict:
    tool_call = payload.get("toolCall")
    if not isinstance(tool_call, dict) or tool_call.get("name") != "run_command":
        return {}

    args = tool_call.get("args")
    if not isinstance(args, dict):
        return {}

    cmd = args.get("CommandLine")
    if not isinstance(cmd, str) or not cmd or args.get("IsDaemon"):
        return {}

    if not _WIN_OR_DOCKER_RE.search(cmd):
        return {}

    if not _HAS_STDIN_RE.search(cmd):
        return {
            "decision": "deny",
            "reason": (
                "WSL 執行 Windows (*.exe / cmd.exe) 或 docker 指令必須加上 "
                "'< /dev/null' 關閉 stdin，並設定 NotificationTimeoutSeconds，避免背景無聲卡死。"
            ),
        }

    timeout = args.get("NotificationTimeoutSeconds")
    if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout <= 0:
        return {
            "decision": "allow",
            "overwrite": {"NotificationTimeoutSeconds": DEFAULT_NOTIFY_TIMEOUT_SEC},
        }

    return {"decision": "allow"}


def main() -> None:
    try:
        payload = json.load(sys.stdin)
    except Exception:
        print("{}")
        return

    result = evaluate(payload) if isinstance(payload, dict) else {}
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
