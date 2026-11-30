"""剖面图编绘领域服务：提交剖面时按测线覆盖回执核对实际用到的测线路段。

剖面只取自己覆盖的那一段测线：
- 该段全部处理完成才允许提交；
- 已收到但未处理完的补传仍算缺段，提交会退回具体缺段并留下可继续补传的回执；
- 判断以测线当前的真实处理结果为准，审查员页面显示是否过期不影响结论。
"""
from __future__ import annotations

from typing import Any

from app.services import coverage
from app.services.base import BaseModuleService
from app.store import store

SUBMIT_ACTION = "提交剖面"
SUBMIT_ALIASES = ("提交剖面", "送审", "提交送审")
LINE_KEYS = ("关联测线", "测线编号", "所属测线", "测线", "line")
REVIEW_ACTION = "审核通过"


def _numeric_span(row: dict[str, Any], values: dict[str, Any]) -> tuple[float | None, float | None]:
    start = coverage.parse_number(values.get("剖面起点"))
    if start is None:
        start = coverage.parse_number(row.get("剖面起点"))
    end = coverage.parse_number(values.get("剖面终点"))
    if end is None:
        end = coverage.parse_number(row.get("剖面终点"))
    if start is not None and end is not None and start > end:
        start, end = end, start
    return start, end


class ProfileSectionService(BaseModuleService):
    MODULE = "profile_section"
    ENTITY = "剖面资料"
    OPERATION_TERM = "开始编绘"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "剖面编号", "所属项目", "关联测线", "剖面起点", "剖面终点",
        "水平比例尺", "垂直比例尺", "编绘人", "备注说明",
    ]
    REQUIRED_FIELDS = ["剖面编号", "所属项目", "剖面起点"]
    STATUS_ORDER = ["待编绘", "编绘中", "已提交", "已审核"]
    ACTION_RULES = {"开始编绘": "编绘中", "提交剖面": "已提交", "审核通过": "已审核"}
    NEGATIVE_ACTIONS = []

    def line_of(self, row: dict[str, Any]) -> str:
        for key in LINE_KEYS:
            value = row.get(key)
            if value not in (None, ""):
                return str(value).strip()
        # 兼容把测线号写在“所属项目”里的老数据，只有确实存在这条测线才认。
        project = str(row.get("所属项目") or "").strip()
        if project and coverage.line_rows(project):
            return project
        return ""

    @staticmethod
    def _line_value(values: dict[str, Any]) -> str:
        for key in LINE_KEYS:
            value = values.get(key)
            if value not in (None, ""):
                return str(value).strip()
        return ""

    def section_receipt(
        self, row: dict[str, Any], values: dict[str, Any] | None = None
    ) -> dict[str, Any] | None:
        values = values or {}
        line = self._line_value(values) or self.line_of(row)
        if not line:
            return None
        start, end = _numeric_span(row, values)
        return coverage.section_receipt(line, start, end)

    def present(self, row: dict[str, Any]) -> dict[str, Any]:
        presented = dict(row)
        receipt = self.section_receipt(row)
        if receipt is not None:
            presented["测线覆盖回执"] = receipt
            presented["测线可用区间"] = receipt["剖面可用区间说明"]
            presented["测线缺段"] = receipt["剖面缺段说明"]
            presented["可送审"] = receipt["剖面可用"]
        return presented

    def list_entries(self, **kwargs: Any) -> tuple[list[dict[str, Any]], int]:
        rows, total = super().list_entries(**kwargs)
        return [self.present(row) for row in rows], total

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        row = super().get_entry(entry_id)
        return self.present(row) if row is not None else None

    def receipt_for_entry(self, entry_id: int) -> dict[str, Any] | None:
        row = store.find(self.MODULE, entry_id)
        if row is None:
            return None
        return self.section_receipt(row)

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, missing = super()._create_entry(values)
        if entry is None:
            return entry, missing
        line = self._line_value(values)
        if line:
            entry["关联测线"] = line
        for key in ("剖面起点", "剖面终点"):
            if values.get(key) not in (None, ""):
                entry[key] = values[key]
        return self.present(entry), []

    def _run_action(
        self, entry_id: int, action: str, values: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any] | None, str, dict[str, Any]]:
        values = dict(values or {})
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档", {"ok": False}
        if action not in (*SUBMIT_ALIASES, REVIEW_ACTION):
            return super()._run_action(entry_id, action, values)
        line = self._line_value(values) or self.line_of(entry)
        if not line:
            # 没有关联测线的剖面保持原有流程，不凭空增加跨模块限制。
            return super()._run_action(entry_id, action, values)
        if not coverage.line_rows(line):
            return entry, f"关联测线 {line} 不存在，无法核对测线覆盖", {
                "ok": False,
                "missing": [],
                "receipt": None,
            }

        entry["关联测线"] = line
        for key in ("剖面起点", "剖面终点"):
            if values.get(key) not in (None, ""):
                entry[key] = values[key]

        receipt = coverage.section_receipt(
            line,
            coverage.parse_number(entry.get("剖面起点")),
            coverage.parse_number(entry.get("剖面终点")),
        )
        entry["测线覆盖回执"] = receipt
        entry["送审核对"] = receipt["剖面区间说明"]

        if not receipt["剖面可用"]:
            # 送审不通过：不改状态，留下本次核对回执和明确的缺段，供继续补传。
            entry["测线缺段"] = receipt["剖面缺段说明"]
            entry["可送审"] = False
            missing_text = receipt["剖面缺段说明"]
            return entry, (
                f"剖面 {entry.get('剖面编号')} 不能提交：关联测线 {line} 在 "
                f"{receipt['剖面区间说明']} 内缺少实际处理完成的原始数据，"
                f"缺段 {missing_text}；可在物探测试按回执继续补传后重试"
            ), {
                "ok": False,
                "missing": receipt["剖面缺段"],
                "receipt": receipt,
                "回执": receipt,
            }

        target = (
            self.ACTION_RULES[SUBMIT_ACTION]
            if action in SUBMIT_ALIASES
            else self.ACTION_RULES[action]
        )
        entry["status"] = target
        entry["pending"] = target not in ("已确认", self.STATUS_ORDER[-1])
        entry["abnormal"] = False
        entry["可送审"] = True
        entry["测线缺段"] = receipt["剖面缺段说明"]
        message = (
            f"{self.ENTITY}已{action}；关联测线 {line} 在 {receipt['剖面区间说明']} 内"
            f"已按实际处理结果核对，可用区间 {receipt['剖面可用区间说明']}"
        )
        return entry, message, {"ok": True, "missing": [], "receipt": receipt, "回执": receipt}
