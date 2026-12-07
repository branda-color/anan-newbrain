"""列出 docs/issues/ 內每張共用 issue 的逐條驗收狀態，只讀不寫。"""

import re
import sys
from pathlib import Path

SECTION_HEADING = re.compile(r"^###\s*(Claude 規格|Gemini 交付|Codex 審查)｜")
SPEC_ITEM = re.compile(r"^\s*-\s*\*\*(AC-\d+|Q-\d+)\s*(修改為|新增|作廢|定案)?\*\*(（[^）]*）)?：(.*)")
AC_ID = re.compile(r"AC-\d+")
FINDING_ID = re.compile(r"F-\d+")


def split_sections(text):
    """依三方段落標題切段，回傳 [(作者, 段落內各行)]；程式碼圍欄內的行不當成標題。"""
    sections = []
    in_fence = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
        heading = None if in_fence else SECTION_HEADING.match(line)
        if heading:
            sections.append((heading.group(1), []))
        elif sections:
            sections[-1][1].append(line)
    return sections


def table_rows(lines):
    """取出 Markdown 表格各列的儲存格，略過表頭下方的分隔列。"""
    rows = []
    for line in lines:
        if not line.lstrip().startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if all(set(cell) <= set("-: ") for cell in cells):
            continue
        rows.append(cells)
    return rows


# 「未通過」含有「通過」兩字，必須先比對
VERDICTS = ("未通過", "證據不足", "通過")


def collect_records(sections):
    """依段落先後整理每條 AC 的紀錄，並找出尚未定案的阻擋問題。

    回傳 (records, open_blockers)：
    records 為 {AC 編號: {"text": 最新條文, "events": [(來源, 動作, 發現編號)]}}，依段落順序累積；
    open_blockers 為 {Q 編號: 受影響的 AC 編號集合}，已定案的問題會被移除。
    """
    records = {}
    open_blockers = {}
    finding_to_acs = {}

    def record(ac_id):
        return records.setdefault(ac_id, {"text": "（規格段未定義）", "events": []})

    for author, lines in sections:
        if author == "Claude 規格":
            for line in lines:
                item = SPEC_ITEM.match(line)
                if not item:
                    continue
                item_id, action, note, body = item.groups()
                if item_id.startswith("Q-"):
                    if action == "定案":
                        open_blockers.pop(item_id, None)
                    elif note and "阻擋" in note:
                        open_blockers[item_id] = set(AC_ID.findall(note))
                    continue
                entry = record(item_id)
                if action != "作廢":
                    entry["text"] = body.strip()
                entry["events"].append(("規格", action or "定義", []))

        elif author == "Gemini 交付":
            # 複審時 Gemini 可能只寫 F-XX，透過先前 Codex 表格的對應關係找回 AC
            delivered = set()
            for cells in table_rows(lines):
                delivered.update(AC_ID.findall(cells[0]))
                for finding in FINDING_ID.findall(cells[0]):
                    delivered.update(finding_to_acs.get(finding, set()))
            for ac_id in sorted(delivered):
                record(ac_id)["events"].append(("交付", "", []))

        else:
            for cells in table_rows(lines):
                if len(cells) < 2:
                    continue
                verdict = next((name for name in VERDICTS if name in cells[1]), None)
                if verdict is None:
                    continue
                ac_ids = AC_ID.findall(cells[0])
                findings = FINDING_ID.findall(" ".join(cells))
                for finding in findings:
                    finding_to_acs.setdefault(finding, set()).update(ac_ids)
                for ac_id in ac_ids:
                    record(ac_id)["events"].append(("審查", verdict, findings))

    return records, open_blockers


def current_holder(sections):
    """依檔尾最後一段判斷整張 issue 目前輪到誰。"""
    if not sections:
        return "無法判讀（找不到三方段落標題）"
    author, lines = sections[-1]
    if author == "Gemini 交付":
        return "Codex（待審查）"

    field = "交棒：" if author == "Claude 規格" else "整體結論："
    value = next((line.split(field, 1)[1] for line in lines if field in line), "")
    if author == "Claude 規格":
        if "待使用者" in value:
            return "使用者（待定案）"
        if "Gemini" in value:
            return "Gemini（待實作）"
        return "無法判讀（缺少交棒欄）"
    if "需修正" in value:
        return "Gemini（待修正）"
    if "待補證據" in value:
        return "使用者（待補證據）"
    if "通過" in value:
        return "結案"
    return "無法判讀（缺少整體結論）"


def ac_status(entry, blockers, waiting_for_user):
    """以該條 AC 最後一筆紀錄決定狀態；未定案的阻擋問題優先於其他紀錄。"""
    source, action, findings = entry["events"][-1]
    if source == "規格" and action == "作廢":
        return "作廢"
    if blockers:
        return f"規格待確認（{'、'.join(blockers)} 阻擋中）"
    if source == "規格":
        return "規格待確認（待使用者定案）" if waiting_for_user else "待 Gemini 實作"
    if source == "交付":
        return "Gemini 已交付，待 Codex 審查"
    if action == "通過":
        return "Codex 審查通過"
    if action == "證據不足":
        return "待補證據"
    suffix = f"（{'、'.join(findings)}）" if findings else ""
    return f"需修正，退回 Gemini{suffix}"


def shorten(text, limit=20):
    return text if len(text) <= limit else text[:limit] + "…"


def report_issue(path):
    """回傳 (輸出行, 是否需要使用者處理)。"""
    sections = split_sections(path.read_text(encoding="utf-8-sig"))
    records, open_blockers = collect_records(sections)
    holder = current_holder(sections)
    waiting_for_user = holder.startswith("使用者")

    lines = [f"{path.name}｜目前輪到：{holder}"]
    for ac_id in sorted(records, key=lambda ac: int(ac[3:])):
        entry = records[ac_id]
        blockers = sorted(q_id for q_id, ac_ids in open_blockers.items() if ac_id in ac_ids)
        lines.append(f"  {ac_id} {shorten(entry['text'])} → {ac_status(entry, blockers, waiting_for_user)}")
    for q_id, ac_ids in sorted(open_blockers.items()):
        if not ac_ids:
            lines.append(f"  注意：{q_id} 標了阻擋但沒寫影響哪些 AC")
    return lines, waiting_for_user or bool(open_blockers)


def main():
    issues_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("docs/issues")
    if not issues_dir.is_dir():
        sys.exit(f"找不到 issue 目錄：{issues_dir}")
    # Windows 導向檔案或管線時預設不是 UTF-8，固定輸出編碼避免中文亂碼
    sys.stdout.reconfigure(encoding="utf-8")

    paths = sorted(issues_dir.glob("*.md"))
    if not paths:
        print(f"{issues_dir} 內沒有 issue")
        return
    needs_user = []
    for path in paths:
        lines, user_turn = report_issue(path)
        print("\n".join(lines) + "\n")
        if user_turn:
            needs_user.append(path.name)
    print("需要你處理：" + "、".join(needs_user) if needs_user else "目前沒有需要你處理的 issue")


if __name__ == "__main__":
    main()
