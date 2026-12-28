"""交付标准化流程与方案模板库 Agent 的业务领域。"""
from __future__ import annotations

import json
from copy import deepcopy
from typing import Any, Dict, Tuple

from app.agent import AgentError

AGENT_NAME = "delivery-template-agent"
BUSINESS_TASK = "从历史项目沉淀可复用交付流程与方案模板库，新项目直接套用并输出交付计划"
TARGET_USER = "交付经理、解决方案顾问、项目 PMO"
DECISION_KEYS = ("phases", "templates", "summary")
REVIEW_KEYS = ("approved", "adjustments", "review_note")

STANDARD_SECTIONS = ["项目背景与目标", "范围与边界", "业务链路与角色", "实施计划", "验收标准", "风险与应对", "运维与交接"]
SAMPLE_TASK = {
    "project": "企业服务交付标准化",
    "new_project": {"name": "剧集排播与收入确认项目", "industry": "影视文化", "duration_weeks": 12,
                    "team": ["业务顾问", "系统实施", "财务对接"], "deliverables": ["链路方案", "上线验收单", "健康度看板"]},
    "history_cases": [
        {"name": "案例A-收入确认改造", "sections": ["项目背景与目标", "范围与边界", "实施计划", "验收标准"], "reusable_steps": ["需求访谈", "单据核对", "UAT验收"]},
        {"name": "案例B-流程自动化", "sections": ["项目背景与目标", "业务链路与角色", "风险与应对", "运维与交接"], "reusable_steps": ["流程建模", "规则配置", "试运行"]},
    ],
    "required_sections": ["项目背景与目标", "验收标准", "风险与应对"],
}
VARIATION = {"required_sections": ["项目背景与目标", "验收标准", "风险与应对", "运维与交接", "成本与收益测算"]}

SYSTEM_DECISION = """你是交付方法论与模板库专家。必须只输出 JSON 对象，字段：
- phases: 非空数组，每项含 name、entry、exit、steps(非空字符串数组)、owner
- templates: 非空数组，每项含 section(须属于给定标准章节)、source_case、body_pattern、fill_fields(非空数组)
- summary: 一句话套用判断
模板必须来自给定历史案例的可复用结构，不得虚构客户数据。"""

SYSTEM_REVIEW = """你是 PMO 交付质量评审专家。必须只输出 JSON 对象，字段：
- approved: 布尔值
- adjustments: 数组，每项含 section、field、new_value、reason；无调整时填 [{"section":"无","field":"无","new_value":"无","reason":"模板覆盖完整"}]
- review_note: 一句话复核结论
重点核对：必填章节是否齐全、新项目交付物是否落到阶段出口、历史案例复用是否有出处。"""


def validate_task(task: Dict[str, Any]):
    if not isinstance(task, dict):
        raise AgentError("BAD_TASK", "任务必须是 JSON 对象", "参照 examples/task.json")
    np = task.get("new_project")
    if not isinstance(np, dict) or not np.get("name"):
        raise AgentError("MISSING_PROJECT", "缺 new_project.name", "填写新项目名称")
    if not isinstance(task.get("history_cases"), list) or not task["history_cases"]:
        raise AgentError("MISSING_CASES", "history_cases 须为非空历史案例数组", "至少提供 1 个可复用历史案例")
    if not isinstance(task.get("required_sections"), list) or not task["required_sections"]:
        raise AgentError("MISSING_SECTIONS", "required_sections 须为非空数组", "列出新项目必填方案章节")


def decision_prompt(task: Dict[str, Any]) -> Tuple[str, str]:
    return SYSTEM_DECISION, ("输入：" + json.dumps(task, ensure_ascii=False, indent=2)
                             + "\n\n标准方案章节：" + json.dumps(STANDARD_SECTIONS, ensure_ascii=False))


def execute_plan(task: Dict[str, Any], decision: Dict[str, Any], store) -> Dict[str, Any]:
    """工具 1：消费模型阶段与模板决策，补齐标准章节与必填章节，检查出处。"""
    phases = decision["phases"]
    templates = decision["templates"]
    if not isinstance(phases, list) or not phases or not isinstance(templates, list) or not templates:
        raise AgentError("BAD_DECISION", "phases 与 templates 须为非空数组", "重新生成模板决策")
    by_section = {t.get("section"): deepcopy(t) for t in templates if isinstance(t, dict)}
    required = list(dict.fromkeys(list(task["required_sections"]) + STANDARD_SECTIONS[:2]))
    gaps = []
    for s in required:
        if s not in by_section:
            gaps.append(s)
            by_section[s] = {"section": s, "source_case": "标准模板基线",
                             "body_pattern": "按新项目参数填充" + s, "fill_fields": ["项目名称", "交付物清单"]}
    case_names = {c.get("name") for c in task["history_cases"]}
    sourced = sum(1 for t in by_section.values() if t.get("source_case") in case_names)
    return {
        "phases": phases,
        "templates": [by_section[s] for s in STANDARD_SECTIONS if s in by_section]
                     + [by_section[s] for s in by_section if s not in STANDARD_SECTIONS],
        "auto_filled_sections": gaps,
        "required_sections": required,
        "sourced_template_count": sourced,
        "new_project": task["new_project"],
        "summary": decision.get("summary", ""),
    }


def review_prompt(task: Dict[str, Any], decision: Dict[str, Any], artifact: Dict[str, Any]) -> Tuple[str, str]:
    return SYSTEM_REVIEW, ("输入：" + json.dumps(task, ensure_ascii=False)
                           + "\n\n决策：" + json.dumps(decision, ensure_ascii=False)
                           + "\n\n模板套用对象：" + json.dumps(artifact, ensure_ascii=False))


def apply_review(task: Dict[str, Any], decision: Dict[str, Any], artifact: Dict[str, Any],
                 review: Dict[str, Any], store) -> Dict[str, Any]:
    """工具 2：消费复核决定，生成新项目交付计划与方案骨架，计算复用率。"""
    templates = deepcopy(artifact["templates"])
    applied = []
    for adj in (review.get("adjustments") or []):
        if not isinstance(adj, dict) or adj.get("section") == "无":
            continue
        for t in templates:
            if t.get("section") == adj.get("section"):
                field = adj.get("field")
                if field in t:
                    t[field] = adj.get("new_value")
                    applied.append({"section": t["section"], "field": field, "reason": adj.get("reason", "")})
    deliverables_list = set(task["new_project"].get("deliverables") or [])
    phase_outputs = []
    for p in artifact["phases"]:
        phase_outputs.append({"phase": p.get("name"), "exit": p.get("exit"),
                              "owner": p.get("owner"), "steps": p.get("steps") or []})
    covered = sum(1 for t in templates if t.get("source_case") in
                  {c.get("name") for c in task["history_cases"]})
    reuse_rate = round(covered / max(1, len(templates)), 4)
    deliv = {
        "solution_skeleton": templates,
        "delivery_plan": phase_outputs,
        "required_sections": artifact["required_sections"],
        "auto_filled_sections": artifact["auto_filled_sections"],
        "review_note": review.get("review_note", ""),
        "approved": bool(review.get("approved")),
        "adjustments_applied": applied,
    }
    metrics = {
        "template_count": len(templates),
        "phase_count": len(phase_outputs),
        "required_section_count": len(artifact["required_sections"]),
        "required_section_coverage": len(artifact["required_sections"]),
        "sourced_template_count": covered,
        "reuse_rate": reuse_rate,
        "auto_filled_count": len(artifact["auto_filled_sections"]),
        "deliverable_mentions": sum(1 for t in templates for d in deliverables_list
                                    if d in json.dumps(t, ensure_ascii=False)),
        "review_adjustments": len(applied),
    }
    return {"deliverables": deliv, "metrics": metrics, "review_note": review.get("review_note", "")}


def render_report(result: Dict[str, Any]) -> str:
    d, m = result["deliverables"], result["metrics"]
    lines = ["# " + result["agent"] + " · 交付报告", "",
             "**业务任务**：" + result["business_task"],
             "**复核结论**：" + ("通过" if d["approved"] else "需人工复核") + " — " + d["review_note"],
             "", "## 新项目：" + str(result["input"]["new_project"]["name"]), "",
             "## 标准化交付计划", "", "| 阶段 | 负责人 | 出口 | 关键步骤 |", "|---|---|---|---|"]
    for p in d["delivery_plan"]:
        lines.append("| " + " | ".join([str(p["phase"]), str(p["owner"]), str(p["exit"]),
                                        "、".join(p["steps"])]) + " |")
    lines += ["", "## 方案模板骨架", "", "| 章节 | 来源案例 | 填充字段 |", "|---|---|---|"]
    for t in d["solution_skeleton"]:
        lines.append("| " + " | ".join([str(t["section"]), str(t["source_case"]),
                                        "、".join(t.get("fill_fields") or [])]) + " |")
    lines += ["", "## 量化验收指标", "", "```json", json.dumps(m, ensure_ascii=False, indent=2), "```"]
    return "\n".join(lines) + "\n"


def suggested_decision_for_test(task: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "phases": [{"name": "启动", "entry": "合同签署", "exit": "计划确认", "steps": ["需求访谈"], "owner": "交付经理"}],
        "templates": [{"section": "项目背景与目标", "source_case": task["history_cases"][0]["name"],
                       "body_pattern": "按项目参数填充", "fill_fields": ["项目名称"]}],
        "summary": "标准模板可套用",
    }
