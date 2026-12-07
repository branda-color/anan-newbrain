"""列出 docs/issues/ 內每張共用 issue 的逐條驗收狀態，只讀不寫。"""

import re
import sys
from pathlib import Path

SECTION_HEADING = re.compile(r"^###\s*(Claude 規格|Gemini 交付|Codex 審查)\s*[｜|]")
SPEC_ITEM = re.compile(
    r"^\s*-\s*\*\*(AC-\d+|Q-\d+|F-\d+)\s*(修改為|新增|作廢|定案|裁決)?\*\*\s*([（(][^）)]*[）)])?\s*[：:]\s*(.*)"
)
META_FIELD = re.compile(r"^\s*-\s*\*{0,2}(交棒|整體結論)\*{0,2}\s*[：:]\*{0,2}\s*(.*)")
AC_ID = re.compile(r"AC-\d+")
FINDING_ID = re.compile(r"F-\d+")


def split_sections(text):
    """依三方段落標題切段，回傳 [(作者, 段落內各行)]；程式碼圍欄內是範例，整段略過不解析。"""
    sections = []
    in_fence = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        heading = SECTION_HEADING.match(line)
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


# 「未通過」含有「通過」兩字，負向與待定詞彙必須先比對；同時相容複審詞彙（已修正／仍存在／待驗證）
VERDICT_MAP = (
    ("未通過", "未通過"),
    ("仍存在", "未通過"),
    ("證據不足", "證據不足"),
    ("待補證據", "證據不足"),
    ("待驗證", "證據不足"),
    ("已修正", "通過"),
    ("通過", "通過"),
)
VERDICT_PRIORITY = {"通過": 0, "證據不足": 1, "未通過": 2}


def worst(*verdicts):
    return max(verdicts, key=VERDICT_PRIORITY.get)


def collect_records(sections):
    """依段落先後整理每條 AC 的紀錄，並找出尚未定案的阻擋問題。

    回傳 (records, open_blockers)：
    records 為 {AC 編號: {"text": 最新條文, "events": [(來源, 動作, 發現編號)]}}，依段落順序累積；
    open_blockers 為 {Q 編號: 受影響的 AC 編號集合}，已定案的問題會被移除。
    """
    records = {}
    open_blockers = {}
    finding_to_acs = {}
    # 跨輪保留尚未關閉的發現 {F 編號: 判定}，直到 Codex 在某輪標為通過或已修正
    open_findings = {}

    def record(ac_id):
        return records.setdefault(ac_id, {"text": "（規格段未定義）", "events": []})

    for author, lines in sections:
        if author == "Claude 規格":
            for line in lines:
                item = SPEC_ITEM.match(line)
                if not item:
                    continue
                item_id, action, note, body = item.groups()
                if item_id.startswith("F-"):
                    # 使用者裁決撤回的發現不再算未關閉；裁決維持則留給 Codex 下一輪判定
                    if action == "裁決" and "撤回" in body:
                        open_findings.pop(item_id, None)
                    continue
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
            # 同一輪複審若同一條 AC 拆成多個 F-XX 列，以最嚴格判定為準（未通過 > 證據不足 > 通過）
            round_verdicts = {}
            for cells in table_rows(lines):
                if len(cells) < 2:
                    continue
                verdict = next(
                    (canonical for keyword, canonical in VERDICT_MAP if keyword in cells[1]),
                    None,
                )
                if verdict is None:
                    continue
                explicit_acs = AC_ID.findall(cells[0])
                row_findings = FINDING_ID.findall(" ".join(cells))
                if explicit_acs:
                    for finding in row_findings:
                        finding_to_acs.setdefault(finding, set()).update(explicit_acs)
                ac_ids = set(explicit_acs)
                for finding in FINDING_ID.findall(cells[0]):
                    ac_ids.update(finding_to_acs.get(finding, set()))
                for ac_id in ac_ids:
                    round_verdicts[ac_id] = worst(round_verdicts.get(ac_id, "通過"), verdict)
                for finding in row_findings:
                    if verdict == "通過":
                        open_findings.pop(finding, None)
                    else:
                        open_findings[finding] = verdict

            # 本輪沒被提到的舊發現仍未關閉，一併計入該 AC 的判定
            for ac_id, verdict in round_verdicts.items():
                still_open = sorted(
                    (finding for finding in open_findings if ac_id in finding_to_acs.get(finding, ())),
                    key=lambda finding: int(finding[2:]),
                )
                for finding in still_open:
                    verdict = worst(verdict, open_findings[finding])
                record(ac_id)["events"].append(("審查", verdict, still_open))

    return records, open_blockers


def current_holder(sections):
    """依檔尾最後一段判斷整張 issue 目前輪到誰。"""
    if not sections:
        return "無法判讀（找不到三方段落標題）"
    author, lines = sections[-1]
    target = "整體結論" if author == "Codex 審查" else "交棒"
    value = ""
    for line in lines:
        matched = META_FIELD.match(line)
        if matched and matched.group(1) == target:
            value = matched.group(2)
            break

    if author != "Codex 審查":
        if "待使用者" in value:
            return "使用者（待裁決）" if "裁決" in value else "使用者（待定案）"
        if "Codex" in value:
            return "Codex（待審查）"
        if "Gemini" in value:
            return "Gemini（待實作）"
        # 交棒欄加入前的舊交付紀錄沒有這欄，沿用「交付後輪到 Codex」
        return "Codex（待審查）" if author == "Gemini 交付" else "無法判讀（缺少交棒欄）"
    # 需修正與待裁決可能同時出現，兩方都要列出，避免使用者漏看裁決
    needs_fix = "需修正" in value or "未通過" in value
    needs_ruling = "待定案" in value or "待裁決" in value
    if needs_fix and needs_ruling:
        return "Gemini（待修正）、使用者（待裁決）"
    if needs_fix:
        return "Gemini（待修正）"
    if "待補證據" in value:
        return "使用者（待補證據）"
    if needs_ruling:
        return "使用者（待裁決）"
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
    return lines, "使用者" in holder or bool(open_blockers)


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
