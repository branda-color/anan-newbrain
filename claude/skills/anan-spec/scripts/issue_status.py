"""列出 docs/issues/process 與 done 內每張共用 issue 的逐條驗收狀態，或啟動本機零 Token 看板。"""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import sys
import webbrowser

SECTION_HEADING = re.compile(r"^###\s*(Claude 規格|Gemini 交付|Codex 審查)\s*[｜|]")
SPEC_ITEM = re.compile(
    r"^\s*-\s*\*\*(AC-\d+|Q-\d+|F-\d+)\s*(修改為|新增|作廢|定案|裁決|分流)?\*\*\s*([（(][^）)]*[）)])?\s*[：:]\s*(.*)"
)
META_FIELD = re.compile(r"^\s*-\s*\*{0,2}(交棒|整體結論)\*{0,2}\s*[：:]\*{0,2}\s*(.*)")
SUBHEADING = re.compile(r"^#{2,4}\s+(.+)")
MERMAID_EDGE = re.compile(r'\[(?:"([^"]+)"|([^\]"]+))\]')
AC_ID = re.compile(r"AC-\d+")
FINDING_ID = re.compile(r"F-\d+")
# 阻擋問題主句下方縮排的子項：選項 X／建議／不決定會卡住，其餘列為補充說明
FINDING_HEADING = re.compile(r"^(?:#{2,5}\s+|\*\*)(F-\d+)\s*[｜|]\s*(.*?)(?:\*\*)?\s*$")
QUESTION_SUB_ITEM = re.compile(r"^\s+(?:[-*]|\d+[.、])\s+(.*)")
QUESTION_OPTION = re.compile(r"^(?:選項|方案)\s*([A-Za-zＡ-Ｚ0-9]+)\s*[：:]\s*(.*)")
QUESTION_FIELD = re.compile(r"^(\S*建議|不決定會卡住)\s*[：:]\s*(.*)")
SHORTCUT_LINE = re.compile(r"(?:#|//|/\*|--|<!--)\s*shortcut\s*:\s*(.+)", re.IGNORECASE)
DEBT_SKIP_DIRS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    "dist",
    "build",
    ".next",
    ".pytest_cache",
    ".mypy_cache",
}


def split_sections(text):
    """依三方段落標題切段，回傳 [(作者, 段落內各行)]；程式碼圍欄內是範例，整段略過不解析。"""
    sections = []
    fence = ""
    for line in text.splitlines():
        marker = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", line)
        if fence:
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                fence = ""
            continue
        if marker and (marker[1][0] == "~" or "`" not in marker[2]):
            fence = marker[1]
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


def parse_question(body, following, affected):
    """整理阻擋問題：主句是要決定什麼，緊接的縮排子項依『選項／建議／不決定會卡住』分類，其餘列為補充。"""
    question = {
        "affected": sorted(affected, key=lambda ac: int(ac[3:])),
        "question": body.strip(),
        "options": [],
        "recommendation": "",
        "impact": "",
        "details": [],
    }
    for line in following:
        if not line.strip():
            continue
        sub = QUESTION_SUB_ITEM.match(line)
        if not sub:
            break
        text = sub.group(1).replace("**", "").strip()
        option = QUESTION_OPTION.match(text)
        field = QUESTION_FIELD.match(text)
        if option:
            question["options"].append({"label": option.group(1), "text": option.group(2).strip()})
        elif field and field.group(1) == "不決定會卡住":
            question["impact"] = field.group(2).strip()
        elif field:
            question["recommendation"] = field.group(2).strip()
        else:
            question["details"].append(text)
    return question


def collect_records(sections):
    """依段落先後整理每條 AC 的紀錄，並找出尚未定案的阻擋問題。

    回傳 (records, open_blockers, findings, pending_triage)：
    records 為 {AC 編號: {"text": 最新條文, "events": [(來源, 動作, 發現編號)]}}，依段落順序累積；
    open_blockers 為 {Q 編號: parse_question 的結果}，已定案的問題會被移除；
    findings 為尚未關閉的問題追蹤 [{id, verdict, status, acs, evidence}]，evidence 取 Codex 最近一次提到它的表格列；
    pending_triage 為 {F 編號: parse_question 的結果}，Claude 已寫分流、尚待使用者裁決的發現。
    """
    records = {}
    open_blockers = {}
    pending_triage = {}
    # {F 編號: Codex 最近一次提到它的表格列證據}
    finding_evidence = {}
    finding_to_acs = {}
    # 跨輪保留尚未關閉的發現 {F 編號: 判定}，直到 Codex 在某輪標為通過或已修正
    open_findings = {}
    # Gemini 已交付修正或反證、尚待 Codex 複審的發現
    delivered_findings = set()
    # 裁決維持後進入處理中；交付後等複審，不因此關閉問題。
    assigned_findings = set()

    def record(ac_id):
        return records.setdefault(ac_id, {"text": "（規格段未定義）", "events": []})

    def remaining(ac_id):
        return sorted(
            (f for f in open_findings if ac_id in finding_to_acs.get(f, ())),
            key=lambda f: int(f[2:]),
        )

    for author, lines in sections:
        if author == "Claude 規格":
            for index, line in enumerate(lines):
                item = SPEC_ITEM.match(line)
                if not item:
                    continue
                item_id, action, note, body = item.groups()
                if item_id.startswith("F-") and action == "分流":
                    assigned_findings.discard(item_id)
                    # 分流段把 Codex 退件整理成選擇題等使用者裁決；舊格式審查沒把 F 放進表格時，由分流補上對應 AC
                    affected = set(AC_ID.findall(note or ""))
                    if affected:
                        finding_to_acs.setdefault(item_id, set()).update(affected)
                    open_findings.setdefault(item_id, "未通過")
                    delivered_findings.discard(item_id)
                    pending_triage[item_id] = parse_question(
                        body, lines[index + 1:], finding_to_acs.get(item_id, set())
                    )
                    for ac_id in finding_to_acs.get(item_id, ()):
                        record(ac_id)["events"].append(("審查", open_findings[item_id], remaining(ac_id)))
                    continue
                if item_id.startswith("F-"):
                    pending_triage.pop(item_id, None)
                    affected = set(AC_ID.findall(note or ""))
                    if affected:
                        finding_to_acs.setdefault(item_id, set()).update(affected)
                    if action == "裁決" and body.lstrip().startswith("維持"):
                        assigned_findings.add(item_id)
                        open_findings.setdefault(item_id, "未通過")
                    # 撤回關閉發現；維持則發現仍未解，Gemini 須照原發現修正。
                    # 裁決後重算受影響的 AC：還有未交付修正的發現就退回 Gemini，只剩已交付待審的發現則等 Codex
                    ruling = body.lstrip()
                    if action == "裁決" and item_id in open_findings and ruling.startswith(("撤回", "維持")):
                        if ruling.startswith("撤回"):
                            del open_findings[item_id]
                        delivered_findings.discard(item_id)
                        for ac_id in finding_to_acs.get(item_id, ()):
                            events = record(ac_id)["events"]
                            if events[-1][0] == "規格":
                                continue
                            outstanding = remaining(ac_id)
                            needs_fix = [f for f in outstanding if f not in delivered_findings]
                            if needs_fix:
                                events.append(("審查", worst(*(open_findings[f] for f in needs_fix)), needs_fix))
                            elif outstanding:
                                events.append(("交付", "", []))
                            else:
                                events.append(("裁決", "撤回", []))
                    continue
                if item_id.startswith("Q-"):
                    if action == "定案":
                        open_blockers.pop(item_id, None)
                    elif note and "阻擋" in note:
                        open_blockers[item_id] = parse_question(
                            body, lines[index + 1:], set(AC_ID.findall(note))
                        )
                    continue
                entry = record(item_id)
                if action != "作廢":
                    entry["text"] = body.strip()
                entry["events"].append(("規格", action or "定義", []))

        elif author == "Gemini 交付":
            # 複審時 Gemini 可能只寫 F-XX，透過先前 Codex 表格的對應關係找回 AC
            delivered_acs = set()
            for cells in table_rows(lines):
                row_acs = AC_ID.findall(cells[0])
                row_findings = FINDING_ID.findall(" ".join(cells))
                delivered_acs.update(row_acs)
                for finding in FINDING_ID.findall(cells[0]):
                    delivered_acs.update(finding_to_acs.get(finding, set()))
                # 只寫 AC 沒寫 F 的列視為整條重交，該 AC 的未解發現都等 Codex 複審
                delivered_findings.update(row_findings or [f for ac_id in row_acs for f in remaining(ac_id)])
            for ac_id in sorted(delivered_acs):
                record(ac_id)["events"].append(("交付", "", []))

        else:
            # 同一輪複審若同一條 AC 拆成多個 F-XX 列，以最嚴格判定為準（未通過 > 證據不足 > 通過）
            round_verdicts = {}
            # 以第一欄寫了 F 編號的列視為該發現的正式判定；只在證據欄順帶提到的不算
            round_findings = {f for cells in table_rows(lines) for f in FINDING_ID.findall(cells[0])}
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
                    assigned_findings.discard(finding)
                    delivered_findings.discard(finding)
                    finding_evidence[finding] = " ｜ ".join(cells[1:])
                    if verdict == "通過":
                        open_findings.pop(finding, None)
                    else:
                        open_findings[finding] = verdict

            # 只寫在小標題或粗體段落、沒進判定表的發現（如 `#### F-04｜P2｜標題`），仍列為未解，避免看板漏看
            for line in lines:
                heading = FINDING_HEADING.match(line)
                if not heading or heading.group(1) in round_findings:
                    continue
                finding = heading.group(1)
                assigned_findings.discard(finding)
                open_findings[finding] = "未通過"
                delivered_findings.discard(finding)
                finding_evidence[finding] = heading.group(2).strip()
                finding_to_acs.setdefault(finding, set()).update(AC_ID.findall(heading.group(2)))

            # 本輪沒被提到的舊發現仍未關閉，一併計入該 AC 的判定
            for ac_id, verdict in round_verdicts.items():
                still_open = remaining(ac_id)
                for finding in still_open:
                    assigned_findings.discard(finding)
                    verdict = worst(verdict, open_findings[finding])
                record(ac_id)["events"].append(("審查", verdict, still_open))
                # Codex 已審過這條 AC，仍未解的發現回到待 Gemini 修正
                delivered_findings.difference_update(still_open)

    findings = [
        {
            "id": finding,
            "verdict": verdict,
            "status": "待 Codex 複審" if finding in delivered_findings else "處理中" if finding in assigned_findings else "待裁決",
            "acs": sorted(finding_to_acs.get(finding, ()), key=lambda ac: int(ac[3:])),
            "evidence": finding_evidence.get(finding, ""),
        }
        for finding, verdict in sorted(open_findings.items(), key=lambda item: int(item[0][2:]))
    ]
    return records, open_blockers, findings, pending_triage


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
        if author == "Claude 規格" and "結案" in value:
            return "結案"
        if "待使用者" in value:
            return "使用者（待裁決）" if "裁決" in value else "使用者（待定案）"
        if "Codex" in value:
            return "Codex（待審查）"
        if "Gemini" in value:
            return "Gemini（待實作）"
        # 交棒欄加入前的舊交付紀錄沒有這欄，沿用「交付後輪到 Codex」
        return "Codex（待審查）" if author == "Gemini 交付" else "無法判讀（缺少交棒欄）"
    # 退件不直接交 Gemini：需修正、待補證據、待裁決都先回 Claude 整理分流，再由使用者拍板
    if any(word in value for word in ("需修正", "未通過", "待補證據", "待定案", "待裁決")):
        return "Claude（待分流）"
    if "通過" in value:
        return "結案"
    return "無法判讀（缺少整體結論）"


def ac_status(entry, blockers, holder):
    """以該條 AC 最後一筆紀錄決定狀態；未定案的阻擋問題優先於其他紀錄。"""
    source, action, findings = entry["events"][-1]
    if source == "規格" and action == "作廢":
        return "作廢"
    if blockers:
        return f"規格待確認（{'、'.join(blockers)} 阻擋中）"
    if source == "規格":
        return "規格待確認（待使用者定案）" if holder.startswith("使用者") else "待 Gemini 實作"
    if source == "裁決":
        return "發現已撤回，結案" if holder == "結案" else "發現已撤回，待 Codex 確認"
    if source == "交付":
        if holder == "使用者（待裁決）":
            return "Gemini 已交付，整單待使用者裁決"
        return "Gemini 已交付，待 Codex 審查"
    if action == "通過":
        return "Codex 審查通過"
    if action == "證據不足":
        return "待補證據"
    suffix = f"（{'、'.join(findings)}）" if findings else ""
    if holder.startswith("Gemini"):
        return f"需修正，退回 Gemini{suffix}"
    if holder.startswith("使用者"):
        return f"需修正，待使用者拍板{suffix}"
    return f"需修正，待 Claude 分流{suffix}"


def shorten(text, limit=20):
    return text if len(text) <= limit else text[:limit] + "…"


def extract_plain_and_flow(text):
    """取出第一份『白話懶人包』（無則退回『目標』）與流程步驟，以及最後一份『本版白話變更』。

    同名小標題每出現一次就另開一段，避免各版規格的內容被接在一起。
    """
    title = ""
    # {小標題: [每次出現時的內容行]}
    blocks = {}
    current = None
    fence = ""
    for line in text.splitlines():
        if not title and line.startswith("# "):
            title = line[2:].strip()
            continue
        marker = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", line)
        if fence:
            if current is not None:
                blocks[current][-1].append(line)
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                fence = ""
            continue
        if marker and (marker[1][0] == "~" or "`" not in marker[2]):
            fence = marker[1]
            if current is not None:
                blocks[current][-1].append(line)
            continue
        if SECTION_HEADING.match(line):
            current = None
            continue
        sub = SUBHEADING.match(line)
        if sub:
            current = sub.group(1).strip()
            blocks.setdefault(current, []).append([])
            continue
        if current is not None:
            blocks[current][-1].append(line)

    plain_lines = (blocks.get("白話懶人包") or blocks.get("目標") or [[]])[0]
    change_lines = (blocks.get("本版白話變更") or [[]])[-1]
    latest_change = " ".join(
        re.sub(r"^-\s*", "", line.strip()) for line in change_lines if line.strip()
    )
    flow = []
    plain_parts = []
    in_mermaid = False
    for line in plain_lines:
        stripped = line.strip()
        if stripped.startswith("```mermaid"):
            in_mermaid = True
            continue
        if in_mermaid:
            if stripped.startswith("```"):
                in_mermaid = False
                continue
            for quoted, bare in MERMAID_EDGE.findall(stripped):
                label = (quoted or bare).strip()
                if label and label not in flow:
                    flow.append(label)
            continue
        if stripped.startswith("- 流程圖"):
            continue
        cleaned = re.sub(r"^\s*-\s*改完有什麼差別[：:]\s*", "", line)
        if cleaned.strip() or plain_parts:
            plain_parts.append(cleaned)

    return title, "\n".join(plain_parts).strip() or "（尚未填寫白話懶人包）", flow, latest_change


def holder_column(holder):
    if holder == "結案":
        return "done"
    if "使用者" in holder or "Claude" in holder or holder.startswith("無法判讀"):
        return "user"
    if "Gemini" in holder:
        return "gemini"
    if "Codex" in holder:
        return "codex"
    return "user"


def status_key_for_ac(entry, blockers, holder):
    source, action, _ = entry["events"][-1]
    if source == "規格" and action == "作廢":
        return "void"
    if blockers:
        return "blocked"
    if source == "規格":
        return "blocked" if holder.startswith("使用者") else "pending"
    if source == "裁決":
        return "pass" if holder == "結案" else "review"
    if source == "交付":
        return "blocked" if holder == "使用者（待裁決）" else "review"
    if action == "通過":
        return "pass"
    if action == "證據不足":
        return "blocked"
    return "fail"


def parse_issue(path, folder_kind):
    text = path.read_text(encoding="utf-8-sig")
    sections = split_sections(text)
    records, open_blockers, findings, pending_triage = collect_records(sections)
    holder = current_holder(sections)
    title, plain, flow, latest_change = extract_plain_and_flow(text)

    # 下一棒沿用既有流程判讀；只讀最新段落，避免複製到上一輪指令。
    recipient = ""
    action = ""
    if holder.startswith("Gemini"):
        recipient, action = "Gemini", "依最新定案規格，以工單交付模式實作"
    elif holder.startswith("Codex"):
        recipient, action = "Codex", "審查最新一輪 Gemini 交付"
    elif holder.startswith("Claude"):
        recipient, action = "Claude", "查證最新審查發現並整理退件分流，交使用者拍板"
    elif holder.startswith("使用者"):
        recipient, action = "Claude", "整理目前待決問題或爭議，與我討論定案，尚未授權實作"
    elif holder == "結案" and folder_kind != "done":
        recipient, action = "Claude", "依結案流程將工單歸檔至 docs/issues/done 並提交"

    opener = ""
    if sections and recipient:
        for line in sections[-1][1]:
            match = re.match(r"^\s*-\s*下一棒開場白\s*[：:]\s*(.+)$", line)
            if match:
                opener = match[1].strip()
    opener_source = "本輪交棒段落"
    if not opener or opener == "無":
        opener = ""
        opener_source = "依目前流程產生（本輪未附開場白）"
        if recipient:
            root = Path(__file__).resolve().parents[4]
            entry, skill = {
                "Claude": ("claude/CLAUDE.md", "claude/skills/anan-spec/SKILL.md"),
                "Gemini": ("gemini/GEMINI.md", "gemini/skills/anan-dev/SKILL.md"),
                "Codex": ("codex/AGENTS.md", "codex/skills/anan-review/SKILL.md"),
            }[recipient]
            opener = f'先讀「{root / entry}」與「{root / skill}」，再讀工單「{path.resolve()}」，{action}。'

    acs = []
    for ac_id in sorted(records, key=lambda ac: int(ac[3:])):
        entry = records[ac_id]
        blockers = sorted(q_id for q_id, q in open_blockers.items() if ac_id in q["affected"])
        acs.append(
            {
                "id": ac_id,
                "text": entry["text"],
                "statusText": ac_status(entry, blockers, holder),
                "statusKey": status_key_for_ac(entry, blockers, holder),
            }
        )

    latest_summary = "（尚無段落）"
    if sections:
        last_author, last_lines = sections[-1]
        meta = [line.strip() for line in last_lines if line.strip().startswith("- ")][:3]
        latest_summary = f"{last_author}｜" + (" / ".join(meta) if meta else "已更新段落")

    blockers_list = [{"id": q_id, **q} for q_id, q in sorted(open_blockers.items())]
    triage_list = [
        {"id": f_id, **q} for f_id, q in sorted(pending_triage.items(), key=lambda item: int(item[0][2:]))
    ]

    return {
        "filename": path.name,
        "folder": folder_kind,
        "title": title or path.stem,
        "holder": holder,
        "nextRecipient": recipient,
        "nextOpener": opener,
        "openerSource": opener_source,
        "column": holder_column(holder),
        "plain": plain,
        "flow": flow,
        "latestChange": latest_change,
        "acs": acs,
        "blockers": blockers_list,
        "findings": findings,
        "triage": triage_list,
        "latest": latest_summary,
        "waitingForUser": "使用者" in holder or "Claude" in holder or bool(open_blockers),
        "misplacedInDone": folder_kind == "done" and holder != "結案",
    }


def resolve_issue_files(base_dir):
    """支援 docs/issues/{process,done}/ 分層目錄，並向下相容扁平目錄。"""
    process_dir = base_dir / "process"
    done_dir = base_dir / "done"
    if process_dir.is_dir() or done_dir.is_dir():
        process_files = sorted(process_dir.glob("*.md")) if process_dir.is_dir() else []
        done_files = sorted(done_dir.glob("*.md")) if done_dir.is_dir() else []
        return process_files, done_files, True
    return sorted(base_dir.glob("*.md")), [], False


def report_issue(path, folder_kind="flat"):
    """回傳 (輸出行, 是否需要使用者處理, 是否誤放進 done)。"""
    issue = parse_issue(path, folder_kind)
    tag = f"[{folder_kind}] " if folder_kind in ("process", "done") else ""
    lines = [f"{tag}{issue['filename']}｜目前輪到：{issue['holder']}"]
    for ac in issue["acs"]:
        lines.append(f"  {ac['id']} {shorten(ac['text'])} → {ac['statusText']}")
    for blocker in issue["blockers"]:
        lines.append(f"  待拍板 {blocker['id']}：{shorten(blocker['question'], 40)}")
        if not blocker["affected"]:
            lines.append(f"  注意：{blocker['id']} 標了阻擋但沒寫影響哪些 AC")
        if not blocker["recommendation"]:
            lines.append(f"  注意：{blocker['id']} 沒寫「建議：」")
    for finding in issue["findings"]:
        acs = "、".join(finding["acs"]) or "未對應 AC"
        lines.append(f"  問題追蹤 {finding['id']}（{acs}）{finding['status']}：{shorten(finding['evidence'], 40)}")
    for item in issue["triage"]:
        lines.append(f"  待拍板分流 {item['id']}：{shorten(item['question'], 40)}")
        if not item["recommendation"]:
            lines.append(f"  注意：{item['id']} 分流沒寫「建議：」")
    if issue["holder"] == "Claude（待分流）":
        lines.append("  Codex 退件：請 Claude 逐條整理 F-XX 分流，由使用者拍板後再交 Gemini")
    if issue["misplacedInDone"]:
        lines.append("  注意：此單放在 done/ 但狀態尚未結案，請移回 process/")
    return lines, issue["waitingForUser"], issue["misplacedInDone"]


def load_board_payload(base_dir):
    process_files, done_files, is_split = resolve_issue_files(base_dir)
    issues = [parse_issue(p, "process" if is_split else "flat") for p in process_files]
    # done/ 的單已歸檔、不需處理，看板只保留誤放進 done/ 的未結案單作為提醒。
    done_issues = (parse_issue(p, "done") for p in done_files)
    issues.extend(i for i in done_issues if i["misplacedInDone"])
    return {"baseDir": str(base_dir), "issues": issues}


BOARD_HTML = """<!DOCTYPE html>
<html lang="zh-Hant">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>anan-newbrain Issue 看板</title>
  <style>
    :root {
      --bg: #0f1117; --card: #181b23; --card-alt: #12151c; --border: #2a2f3d;
      --fg: #e6e9ef; --muted: #9aa3b2; --primary: #60a5fa; --warning: #fbbf24;
      --success: #34d399; --error: #f87171; --accent: #a78bfa;
    }
    * { box-sizing: border-box; }
    body { margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; background: var(--bg); color: var(--fg); font-size: 14px; }
    .wrap { max-width: 1280px; margin: 0 auto; padding: 20px; display: grid; gap: 18px; }
    .head { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 12px; border-bottom: 1px solid var(--border); padding-bottom: 14px; }
    .title { font-size: 18px; font-weight: 700; display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
    .pill { font-size: 12px; padding: 2px 10px; border-radius: 999px; border: 1px solid var(--border); background: var(--card); color: var(--muted); }
    .sub { font-size: 12px; color: var(--muted); margin-top: 4px; }
    .actions { display: flex; align-items: center; gap: 8px; font-size: 12px; }
    button.btn { background: var(--card); color: var(--fg); border: 1px solid var(--border); border-radius: 8px; padding: 6px 12px; cursor: pointer; font-size: 12px; }
    button.btn:hover { border-color: var(--primary); }
    .board { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; }
    @media (max-width: 960px) { .board { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
    @media (max-width: 600px) { .board { grid-template-columns: 1fr; } }
    .col { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 12px; display: flex; flex-direction: column; gap: 10px; }
    .col-head { display: flex; justify-content: space-between; align-items: center; font-size: 12px; font-weight: 700; }
    .dot { width: 8px; height: 8px; border-radius: 50%; display: inline-block; margin-right: 6px; }
    .card { text-align: left; width: 100%; background: var(--card-alt); border: 1px solid var(--border); border-radius: 10px; padding: 10px; cursor: pointer; color: inherit; display: grid; gap: 6px; }
    .card.active { border-color: var(--primary); }
    .card:hover { border-color: var(--muted); }
    .card-title { font-size: 13px; font-weight: 600; line-height: 1.4; }
    .card-plain { font-size: 12px; color: var(--muted); display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
    .bar { height: 5px; background: var(--card); border-radius: 999px; overflow: hidden; }
    .bar > div { height: 100%; background: var(--success); }
    .detail { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 18px; display: grid; grid-template-columns: minmax(0, 1fr); gap: 14px; }
    .detail-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; align-items: start; }
    .detail-grid > div { min-width: 0; align-content: start; grid-template-columns: minmax(0, 1fr); }
    @media (max-width: 820px) { .detail-grid { grid-template-columns: minmax(0, 1fr); } }
    .box { background: var(--card-alt); border: 1px solid var(--border); border-radius: 10px; padding: 12px; display: grid; grid-template-columns: minmax(0, 1fr); gap: 8px; min-width: 0; align-content: start; }
    .box > * { min-width: 0; overflow-wrap: anywhere; }
    .box-label { font-size: 12px; font-weight: 700; color: var(--muted); }
    .handoff-text { width: 100%; min-height: 90px; resize: vertical; background: var(--card); color: var(--fg); border: 1px solid var(--border); border-radius: 6px; padding: 10px; font: inherit; line-height: 1.6; }
    .flow { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; font-size: 12px; }
    .flow-step { padding: 4px 8px; border-radius: 6px; background: var(--card); border: 1px solid var(--border); }
    ul.acs { list-style: none; margin: 0; padding: 0; display: grid; gap: 8px; font-size: 12px; }
    ul.acs li { display: flex; justify-content: space-between; gap: 10px; padding-bottom: 6px; border-bottom: 1px solid var(--border); }
    ul.acs li > span:first-child { min-width: 0; overflow-wrap: anywhere; }
    ul.acs li:last-child { border-bottom: 0; padding-bottom: 0; }
    .warn { border-color: var(--warning); }
    .q-box { border-color: var(--warning); }
    .q { display: grid; gap: 6px; padding: 10px 0; border-bottom: 1px solid var(--border); font-size: 13px; line-height: 1.6; }
    .q:last-child { border-bottom: 0; padding-bottom: 0; }
    .q-head { display: flex; flex-wrap: wrap; align-items: baseline; gap: 8px; }
    .q-aff { font-size: 11px; color: var(--muted); }
    .q ul { margin: 0; padding-left: 18px; display: grid; gap: 4px; }
    .q-opt-label { display: inline-block; min-width: 1.6em; font-weight: 700; color: var(--primary); }
    .q-rec { padding: 6px 10px; border-left: 3px solid var(--success); background: var(--card); border-radius: 0 6px 6px 0; }
    .q-impact { color: var(--muted); font-size: 12px; }
    .q-missing { color: var(--error); font-size: 12px; }
    .card-q { font-size: 11px; color: var(--warning); }
    .c-user { color: var(--warning); } .c-gemini { color: var(--primary); } .c-codex { color: var(--accent); } .c-done { color: var(--success); } .c-fail { color: var(--error); }
    .md { line-height: 1.65; font-size: 13px; word-break: break-word; }
    .md > *:first-child { margin-top: 0; } .md > *:last-child { margin-bottom: 0; }
    .md h1, .md h2, .md h3, .md h4 { margin: 12px 0 6px; font-weight: 700; line-height: 1.4; color: var(--fg); }
    .md h1 { font-size: 16px; } .md h2 { font-size: 15px; } .md h3, .md h4 { font-size: 14px; }
    .md p { margin: 6px 0; }
    .md ul, .md ol { margin: 6px 0; padding-left: 20px; display: grid; gap: 4px; }
    .md blockquote { margin: 8px 0; padding: 6px 12px; border-left: 3px solid var(--primary); background: var(--card); color: var(--muted); border-radius: 0 6px 6px 0; }
    .md code { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 12px; background: var(--card); border: 1px solid var(--border); padding: 1px 5px; border-radius: 4px; }
    .md pre { margin: 8px 0; padding: 10px 12px; background: var(--card); border: 1px solid var(--border); border-radius: 8px; overflow-x: auto; }
    .md pre code { background: none; border: 0; padding: 0; }
    .md a { color: var(--primary); text-decoration: none; } .md a:hover { text-decoration: underline; }
    .md hr { border: 0; border-top: 1px solid var(--border); margin: 10px 0; }
    .md table { width: 100%; border-collapse: collapse; margin: 8px 0; font-size: 12px; }
    .md th, .md td { border: 1px solid var(--border); padding: 6px 8px; text-align: left; }
    .md th { background: var(--card); font-weight: 700; }
  </style>
</head>
<body>
  <div class="wrap">
    <div class="head">
      <div>
        <div class="title">anan-newbrain 三方協作看板 <span class="pill">0 Token · 即時讀檔</span></div>
        <div class="sub" id="dir-info">載入中…</div>
      </div>
      <div class="actions">
        <span class="pill" id="stats">0 張單</span>
        <button class="btn" onclick="refreshData()">立即重整</button>
      </div>
    </div>
    <div class="board" id="board"></div>
    <div class="detail" id="detail">目前沒有 issue。</div>
  </div>
  <script>
    const COLS = [
      { key: "user", label: "等妳拍板／Claude 分流", color: "var(--warning)", cls: "c-user" },
      { key: "gemini", label: "Gemini 施工／修正", color: "var(--primary)", cls: "c-gemini" },
      { key: "codex", label: "Codex 審查中", color: "var(--accent)", cls: "c-codex" },
      { key: "done", label: "Codex 通過／待 Claude 歸檔", color: "var(--success)", cls: "c-done" }
    ];
    let issues = [];
    let selected = null;

    function esc(s) {
      return String(s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
    }

    function plainSummary(md) {
      return String(md)
        .replace(/```[\\s\\S]*?```/g, " ")
        .replace(/`([^`]+)`/g, "$1")
        .replace(/!\\[([^\\]]*)\\]\\([^)]*\\)/g, "$1")
        .replace(/\\[([^\\]]+)\\]\\([^)]*\\)/g, "$1")
        .replace(/^\\s{0,3}(?:#{1,6}\\s+|>\\s?|[-*+]\\s+|\\d+[.)]\\s+)/gm, "")
        .replace(/(\\*\\*|__|\\*|_|~~)/g, "")
        .replace(/\\s+/g, " ")
        .trim();
    }

    function safeUrl(url) {
      const trimmed = url.trim();
      if (/^(https?:|mailto:|\\/|#)/i.test(trimmed)) return trimmed;
      if (!/^[a-z][a-z0-9+.-]*:/i.test(trimmed)) return trimmed;
      return "#";
    }

    function renderInlineMd(text) {
      const tokens = [];
      const hold = html => {
        const idx = tokens.length;
        tokens.push(html);
        return `\\u0000MD${idx}\\u0000`;
      };
      const formatStyled = s => esc(s)
        .replace(/\\*\\*(.+?)\\*\\*|__(.+?)__/g, (_, a, b) => `<strong>${a || b}</strong>`)
        .replace(/~~(.+?)~~/g, "<del>$1</del>")
        .replace(/(^|[^*\\w])\\*([^*]+?)\\*(?!\\*)/g, "$1<em>$2</em>")
        .replace(/(^|[^_\\w])_([^_]+?)_(?!_)/g, "$1<em>$2</em>");
      let out = String(text).replace(/`([^`]+)`/g, (_, code) => hold(`<code>${esc(code)}</code>`));
      out = out.replace(/\\[([^\\]]+)\\]\\(([^)]+)\\)/g, (_, label, url) =>
        hold(`<a href="${esc(safeUrl(url))}" target="_blank" rel="noopener noreferrer">${formatStyled(label)}</a>`)
      );
      return formatStyled(out).replace(/\\u0000MD(\\d+)\\u0000/g, (_, i) => tokens[Number(i)]);
    }

    function renderMarkdown(md) {
      const lines = String(md).replace(/\\r\\n?/g, "\\n").split("\\n");
      const html = [];
      let i = 0;
      const isTableSep = line => /^\\s*\\|?(?:\\s*:?-{3,}:?\\s*\\|)+\\s*:?-{3,}:?\\s*\\|?\\s*$/.test(line);
      const splitCells = line => line.trim().replace(/^\\|/, "").replace(/\\|$/, "").split("|").map(c => c.trim());

      while (i < lines.length) {
        const line = lines[i];
        const trimmed = line.trim();
        if (!trimmed) { i++; continue; }

        const fence = line.match(/^\\s{0,3}(`{3,}|~{3,})(.*)$/);
        if (fence) {
          const marker = fence[1][0];
          const len = fence[1].length;
          const lang = fence[2].trim();
          const code = [];
          i++;
          while (i < lines.length) {
            const end = lines[i].match(/^\\s{0,3}(`{3,}|~{3,})\\s*$/);
            if (end && end[1][0] === marker && end[1].length >= len) { i++; break; }
            code.push(lines[i++]);
          }
          html.push(`<pre><code${lang ? ` class="language-${esc(lang)}"` : ""}>${esc(code.join("\\n"))}</code></pre>`);
          continue;
        }

        const heading = line.match(/^\\s{0,3}(#{1,4})\\s+(.+?)\\s*#*$/);
        if (heading) {
          const lvl = heading[1].length;
          html.push(`<h${lvl}>${renderInlineMd(heading[2])}</h${lvl}>`);
          i++; continue;
        }

        if (/^\\s{0,3}([-*_])(?:\\s*\\1){2,}\\s*$/.test(line)) {
          html.push("<hr>");
          i++; continue;
        }

        if (trimmed.startsWith(">")) {
          const quote = [];
          while (i < lines.length && lines[i].trim().startsWith(">")) {
            quote.push(lines[i].replace(/^\\s*>\\s?/, ""));
            i++;
          }
          html.push(`<blockquote>${renderMarkdown(quote.join("\\n"))}</blockquote>`);
          continue;
        }

        if (line.includes("|") && i + 1 < lines.length && isTableSep(lines[i + 1])) {
          const headers = splitCells(line);
          i += 2;
          const rows = [];
          while (i < lines.length && lines[i].includes("|") && lines[i].trim()) {
            rows.push(splitCells(lines[i++]));
          }
          const ths = headers.map(h => `<th>${renderInlineMd(h)}</th>`).join("");
          const trs = rows.map(r => `<tr>${headers.map((_, idx) => `<td>${renderInlineMd(r[idx] || "")}</td>`).join("")}</tr>`).join("");
          html.push(`<table><thead><tr>${ths}</tr></thead><tbody>${trs}</tbody></table>`);
          continue;
        }

        const ulMatch = line.match(/^\\s*[-*+]\\s+(.*)$/);
        const olMatch = line.match(/^\\s*\\d+[.)]\\s+(.*)$/);
        if (ulMatch || olMatch) {
          const tag = ulMatch ? "ul" : "ol";
          const pattern = ulMatch ? /^\\s*[-*+]\\s+(.*)$/ : /^\\s*\\d+[.)]\\s+(.*)$/;
          const items = [];
          while (i < lines.length) {
            const m = lines[i].match(pattern);
            if (!m) break;
            items.push(`<li>${renderInlineMd(m[1])}</li>`);
            i++;
          }
          html.push(`<${tag}>${items.join("")}</${tag}>`);
          continue;
        }

        const para = [];
        while (i < lines.length) {
          const curLine = lines[i];
          if (!curLine.trim()) break;
          if (/^\\s{0,3}(?:`{3,}|~{3,}|#{1,4}\\s+|>)\\s*/.test(curLine)) break;
          if (/^\\s*(?:[-*+]\\s+|\\d+[.)]\\s+)/.test(curLine)) break;
          if (curLine.includes("|") && i + 1 < lines.length && isTableSep(lines[i + 1])) break;
          para.push(renderInlineMd(curLine.trim()));
          i++;
        }
        html.push(`<p>${para.join("<br>")}</p>`);
      }
      return html.join("");
    }

    function statusCls(k) {
      if (k === "pass") return "c-done";
      if (k === "fail") return "c-fail";
      if (k === "blocked") return "c-user";
      if (k === "review") return "c-codex";
      return "";
    }

    function renderBlocker(b) {
      const details = b.details.length ? `<ul>${b.details.map(d => `<li>${esc(d)}</li>`).join("")}</ul>` : "";
      const options = b.options.length
        ? `<ul>${b.options.map(o => `<li><span class="q-opt-label">${esc(o.label)}</span>${esc(o.text)}</li>`).join("")}</ul>`
        : "";
      const rec = b.recommendation
        ? `<div class="q-rec">建議：${esc(b.recommendation)}</div>`
        : '<div class="q-missing">（規格未寫建議）</div>';
      const impact = b.impact ? `<div class="q-impact">不決定會卡住：${esc(b.impact)}</div>` : "";
      return `<div class="q">
        <div class="q-head"><strong>${esc(b.id)}</strong><span class="q-aff">影響 ${esc(b.affected.join("、") || "未指定")}</span></div>
        <div>${esc(b.question)}</div>
        ${details}${options}${rec}${impact}
      </div>`;
    }

    function render() {
      const board = document.getElementById("board");
      board.innerHTML = "";
      COLS.forEach(col => {
        const list = issues.filter(i => i.column === col.key);
        const colEl = document.createElement("div");
        colEl.className = "col";
        colEl.innerHTML = `<div class="col-head ${col.cls}"><span><span class="dot" style="background:${col.color}"></span>${col.label}</span><span>${list.length}</span></div>`;
        list.forEach(item => {
          const valid = item.acs.filter(a => a.statusKey !== "void");
          const pass = valid.filter(a => a.statusKey === "pass").length;
          const pct = valid.length ? Math.round((pass / valid.length) * 100) : 0;
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "card" + (selected === item.filename ? " active" : "");
          btn.innerHTML = `
            <div class="card-title">${esc(item.title)}</div>
            <div class="card-plain">${esc(plainSummary(item.plain))}</div>
            <div class="card-q">${item.nextRecipient ? `下一棒：${esc(item.nextRecipient)}` : item.holder === "結案" ? "已歸檔，無需轉貼" : "下一棒待確認"}</div>
            ${item.blockers.length || item.triage.length ? `<div class="card-q">待拍板：${esc([...item.blockers, ...item.triage].map(b => b.id).join("、"))}</div>` : ""}
            ${item.findings.length ? `<div class="card-q">問題追蹤：${esc(item.findings.map(f => `${f.id} ${f.status}`).join("、"))}</div>` : ""}
            <div style="display:flex;justify-content:space-between;font-size:11px;color:var(--muted)">
              <span>${esc(item.folder)} · ${esc(item.holder)}</span>
              <span>${pass}/${valid.length} AC</span>
            </div>
            <div class="bar"><div style="width:${pct}%"></div></div>
          `;
          btn.onclick = () => { selected = item.filename; render(); };
          colEl.appendChild(btn);
        });
        board.appendChild(colEl);
      });

      const cur = issues.find(i => i.filename === selected) || issues[0];
      const detail = document.getElementById("detail");
      if (!cur) { detail.innerHTML = "目前沒有 issue。"; return; }
      selected = cur.filename;

      const flowHtml = cur.flow.length
        ? cur.flow.map((s, idx) => `<span class="flow-step">${esc(s)}</span>${idx < cur.flow.length - 1 ? '<span style="color:var(--muted)">→</span>' : ""}`).join("")
        : '<span style="color:var(--muted)">（未附 Mermaid 流程圖）</span>';

      const blockersHtml = cur.blockers.length
        ? `<div class="box q-box"><div class="box-label c-user">待妳拍板（${cur.blockers.length} 題）</div>${cur.blockers.map(renderBlocker).join("")}</div>`
        : "";

      const triageHtml = cur.triage.length
        ? `<div class="box q-box"><div class="box-label c-user">待妳拍板的退件（${cur.triage.length} 條）</div>${cur.triage.map(renderBlocker).join("")}</div>`
        : "";

      const findingsHtml = cur.findings.length
        ? `<div class="box"><div class="box-label">審查問題追蹤（${cur.findings.length} 條）</div>
            <ul class="acs">${cur.findings.map(f => `<li><span><strong>${esc(f.id)}</strong>（${esc(f.acs.join("、") || "未對應 AC")}）：${esc(f.evidence || "（審查表格未列此發現，請看原檔）")}</span><span class="${f.status === '處理中' ? 'c-gemini' : f.status === '待 Codex 複審' ? 'c-codex' : 'c-user'}" style="flex-shrink:0;font-weight:600">${esc(f.status)}</span></li>`).join("")}</ul></div>`
        : "";

      const acsHtml = cur.acs.length
        ? cur.acs.map(a => `<li><span><strong>${esc(a.id)}</strong>：${esc(a.text)}</span><span class="${statusCls(a.statusKey)}" style="flex-shrink:0;font-weight:600">${esc(a.statusText)}</span></li>`).join("")
        : '<li style="color:var(--muted)">尚未定義 AC</li>';

      detail.innerHTML = `
        <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:10px;flex-wrap:wrap;border-bottom:1px solid var(--border);padding-bottom:10px">
          <div>
            <div style="font-size:12px;color:var(--muted)">${esc(cur.folder)} / ${esc(cur.filename)} ｜ ${esc(cur.holder)}</div>
            <div style="font-size:16px;font-weight:700;margin-top:4px">${esc(cur.title)}</div>
          </div>
          ${cur.misplacedInDone ? '<span class="pill c-fail">警告：放在 done/ 但尚未結案</span>' : ""}
        </div>
        <div class="box">
          <div class="box-label" style="color:var(--primary)">下一棒／貼給誰：${esc(cur.nextRecipient || (cur.holder === "結案" ? "無（已歸檔）" : "待確認"))}</div>
          ${cur.nextOpener ? `
            <label for="handoff-text" class="sub">${esc(cur.openerSource)} · 複製後貼到 ${esc(cur.nextRecipient)} 的對話</label>
            <textarea id="handoff-text" class="handoff-text" readonly>${esc(cur.nextOpener)}</textarea>
            <div class="actions"><button type="button" class="btn" id="copy-handoff">複製開場白</button><span id="copy-status" role="status" aria-live="polite"></span></div>
          ` : `<div class="sub">${cur.holder === "結案" ? "接下來由妳依流程 push、合併，無需再轉交 AI。" : "請先查看原工單，確認目前輪到誰。"}</div>`}
        </div>
        ${blockersHtml}${triageHtml}${findingsHtml}
        <div class="detail-grid">
          <div style="display:grid;gap:12px">
            <div class="box"><div class="box-label" style="color:var(--primary)">白話懶人包</div><div class="md">${renderMarkdown(cur.plain)}</div></div>
            <div class="box"><div class="box-label">流程圖</div><div class="flow">${flowHtml}</div></div>
            ${cur.latestChange ? `<div class="box"><div class="box-label" style="color:var(--accent)">最新白話變更</div><div style="line-height:1.6">${esc(cur.latestChange)}</div></div>` : ""}
          </div>
          <div style="display:grid;gap:12px">
            <div class="box"><div class="box-label">驗收條件（AC）</div><ul class="acs">${acsHtml}</ul></div>
            <div class="box"><div class="box-label">最新交接段落</div><div style="font-size:12px;color:var(--muted);line-height:1.5">${esc(cur.latest)}</div></div>
          </div>
        </div>
      `;
      const copyButton = document.getElementById("copy-handoff");
      if (copyButton) copyButton.onclick = async () => {
        const field = document.getElementById("handoff-text");
        const status = document.getElementById("copy-status");
        try {
          await navigator.clipboard.writeText(field.value);
          status.textContent = `已複製，請貼給 ${cur.nextRecipient}`;
        } catch {
          field.focus();
          field.select();
          status.textContent = "無法自動複製，已選取文字，請按 Ctrl+C／⌘C。";
        }
      };
    }

    async function refreshData() {
      const res = await fetch("/api/issues");
      const data = await res.json();
      issues = data.issues || [];
      document.getElementById("dir-info").textContent = "讀取目錄：" + data.baseDir + "（專案內不產生任何 HTML 檔）";
      const waiting = issues.filter(i => i.waitingForUser).length;
      document.getElementById("stats").textContent = `共 ${issues.length} 張｜待妳處理 ${waiting} 張`;
      render();
    }

    refreshData();
    setInterval(refreshData, 5000);
  </script>
</body>
</html>
"""


def serve_board(base_dir, port, open_browser):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/api/issues":
                body = json.dumps(load_board_payload(base_dir), ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
                return
            if self.path == "/" or self.path.startswith("/?"):
                body = BOARD_HTML.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_error(404)

        def log_message(self, format, *args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://127.0.0.1:{port}"
    print(f"anan-newbrain 本機看板已啟動：{url}（讀取 {base_dir}，按 Ctrl+C 結束）")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n看板已關閉")
    finally:
        server.server_close()


def scan_shortcuts(root_dir):
    """掃描專案內所有註解中的 shortcut: 技術債標記，回傳 [(相對路徑, 行號, 說明)]。"""
    root = Path(root_dir).resolve()
    findings = []
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = Path(dirpath).relative_to(root)
        # 剪枝：跳過常見依賴/建置目錄，以及 docs/issues 避免把規格範例誤報為程式技術債
        dirnames[:] = sorted(
            d for d in dirnames
            if d not in DEBT_SKIP_DIRS and (rel_dir / d).as_posix() != "docs/issues"
        )
        for name in sorted(filenames):
            file_path = Path(dirpath) / name
            if file_path.suffix.lower() == ".md":
                continue
            try:
                if file_path.stat().st_size > 1_048_576:
                    continue
                content = file_path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            rel_path = file_path.relative_to(root).as_posix()
            for lineno, line in enumerate(content.splitlines(), start=1):
                match = SHORTCUT_LINE.search(line)
                if match:
                    note = re.sub(r"(?:\*/|-->)\s*$", "", match.group(1)).strip()
                    findings.append((rel_path, lineno, note))
    return findings


def main():
    parser = argparse.ArgumentParser(description="掃描共用 issue MD 進度、技術債標記或開啟本機看板")
    parser.add_argument("dir", nargs="?", default=None, help="issue 根目錄（預設 docs/issues；搭配 --debt 時預設為目前目錄）")
    parser.add_argument("--all", action="store_true", help="終端機模式一併列出 done/ 內的已結案 issue")
    parser.add_argument("--debt", action="store_true", help="掃描專案程式碼內的 shortcut: 技術債標記（零 Token）")
    parser.add_argument("--serve", action="store_true", help="開啟本機零 Token 視覺化看板")
    parser.add_argument("--port", type=int, default=8765, help="看板連接埠（預設 8765）")
    parser.add_argument("--no-browser", action="store_true", help="啟動看板時不自動開啟瀏覽器")
    args = parser.parse_args()

    # Windows 導向檔案或管線時預設不是 UTF-8，固定輸出編碼避免中文亂碼
    sys.stdout.reconfigure(encoding="utf-8")

    if args.debt:
        target = Path(args.dir or ".")
        if not target.is_dir():
            sys.exit(f"找不到掃描目錄：{target}")
        debts = scan_shortcuts(target)
        if not debts:
            print("目前沒有發現任何 shortcut: 技術債標記")
            return
        print(f"發現 {len(debts)} 筆 shortcut: 技術債：")
        for rel_path, lineno, note in debts:
            print(f"- {rel_path}:{lineno} — {note}")
        return

    issues_dir = Path(args.dir or "docs/issues")
    if not issues_dir.is_dir():
        sys.exit(f"找不到 issue 目錄：{issues_dir}")

    if args.serve:
        serve_board(issues_dir, args.port, not args.no_browser)
        return

    process_files, done_files, is_split = resolve_issue_files(issues_dir)
    if not process_files and not done_files:
        print(f"{issues_dir} 內沒有 issue")
        return

    needs_user = []
    misplaced_done = []

    for path in process_files:
        lines, user_turn, _ = report_issue(path, "process" if is_split else "flat")
        print("\n".join(lines) + "\n")
        if user_turn:
            needs_user.append(path.name)

    for path in done_files:
        lines, _, misplaced = report_issue(path, "done")
        if misplaced:
            misplaced_done.append(path.name)
        if args.all or misplaced:
            print("\n".join(lines) + "\n")

    if misplaced_done:
        print("注意：done/ 內有尚未結案的 issue：" + "、".join(misplaced_done))
    print("需要你處理：" + "、".join(needs_user) if needs_user else "目前沒有需要你處理的 issue")


if __name__ == "__main__":
    main()
