"""物探测试领域服务：测线数据、补传区段和测线覆盖回执。

原始数据缺了一段时，补传按“区段记录”办理：
- 补传失败也留回执，用原请求重试拿到同一次回执，不会多记区段；
- 已收到但未处理完的补段仍是缺段，剖面送审不能取用；
- 只有处理完成的补段才计入可用区间，同一重叠范围只算一次。
"""
from __future__ import annotations

from typing import Any

from app.services import coverage
from app.services.base import BaseModuleService
from app.store import store

SUPPLEMENT = "补传"
SUPPLEMENT_ACTIONS = (
    "补传区段", "补传", "提交补传", "登记补传", "补传原始数据", "补传数据", "上传补传数据",
    "继续补传",
)
RETRY_ACTIONS = ("重试补传", "重传", "重新补传")
PROCESS_ACTIONS = ("处理补传", "完成补传", "确认补传处理")

# 补传记录的处理状态映射到物探模块已有状态，列表显示保持统一。
_STATUS_BY_STATE = {
    coverage.PROCESSED: "已处理",
    coverage.RECEIVED: "已采集",
    coverage.PENDING: "待采集",
    coverage.FAILED: "待采集",
}
_FAILURE_WORDS = ("失败", "未收到", "未送达", "未上传")


def _state_of_supplement(values: dict[str, Any], raw: Any) -> str:
    result = values.get("补传结果")
    if result is not None:
        lowered = str(result).strip()
        if any(word in lowered for word in _FAILURE_WORDS):
            return coverage.FAILED
        if any(word in lowered for word in ("待补", "无原始数据", "未采集")):
            return coverage.PENDING
        if any(word in lowered for word in ("已收到", "待处理", "未处理", "未完成", "处理中", "已上传", "已采集")):
            return coverage.RECEIVED
        if any(word in lowered for word in ("已处理", "处理完成", "完成", "成功")):
            return coverage.PROCESSED
    processed = values.get("处理完成", values.get("processed"))
    if processed is not None:
        if isinstance(processed, str):
            processed = processed.strip().casefold() in ("true", "1", "yes", "y", "是", "完成", "已处理", "成功")
        if processed:
            return coverage.PROCESSED
        return coverage.RECEIVED if not coverage.is_absent(raw) else coverage.PENDING
    return coverage.state_from(
        values.get("区段状态") or values.get("状态"), raw=raw
    ) or coverage.PENDING


class SeismicSurveyService(BaseModuleService):
    MODULE = "seismic_survey"
    ENTITY = "物探数据"
    OPERATION_TERM = "上传数据"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "测线编号", "测试方法", "测线长度", "关联测线", "采集参数",
        "原始数据", "处理人", "测试日期", "备注说明",
    ]
    REQUIRED_FIELDS = ["测线编号", "测试方法", "测线长度"]
    STATUS_ORDER = ["待采集", "已采集", "已处理", "异常测线"]
    ACTION_RULES = {
        "上传数据": "已采集",
        "处理数据": "已处理",
        "标记异常": "异常测线",
    }
    NEGATIVE_ACTIONS = ["标记异常"]

    # -- 查询：结果附带覆盖回执，但不把派生结果写进库 -------------------------

    def list_entries(self, **kwargs: Any) -> tuple[list[dict[str, Any]], int]:
        rows, total = super().list_entries(**kwargs)
        return [self.present(row) for row in rows], total

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        row = super().get_entry(entry_id)
        return self.present(row) if row is not None else None

    @staticmethod
    def line_of(row: dict[str, Any]) -> str:
        return coverage.line_name(row)

    def present(self, row: dict[str, Any]) -> dict[str, Any]:
        line = self.line_of(row)
        if not line:
            return dict(row)
        if row.get("记录类型") == SUPPLEMENT:
            presented = dict(row)
            presented["覆盖回执"] = coverage.build_receipt(line)
            presented["补传回执"] = self.build_supplement_receipt(row)
            return presented
        return coverage.decorate_row(row)

    # -- 登记：普通测线和补传区段共用入口 -------------------------------------

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        if self._is_supplement(values):
            if not coverage.line_name(values):
                return None, ["测线编号"]
            values.setdefault("关联测线", coverage.line_name(values))
            saved, problems = self._save_supplement(values, entry=None)
            return (self.present(saved) if saved is not None else None), problems
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing
        row = {"id": self._next_id()}
        row.update({field: values.get(field) for field in self.LIST_FIELDS})
        line = str(row.get("测线编号") or "").strip()
        row["关联测线"] = line
        row["status"] = values.get("status") or self.STATUS_ORDER[0]
        row["pending"] = row["status"] != "已处理"
        row["abnormal"] = row["status"] == "异常测线"
        for key in (
            "记录类型", "区段记录", "可用区间", "已收到区段", "待补区段",
            "实测读数", "读数记录",
        ):
            if values.get(key) not in (None, ""):
                row[key] = values[key]
        store.rows(self.MODULE).append(row)
        return self.present(row), []

    @staticmethod
    def _is_supplement(values: dict[str, Any]) -> bool:
        if str(values.get("记录类型") or "") == SUPPLEMENT:
            return True
        # 带“关联测线 + 区段范围”的登记按补传办理，不再要求必填测线长度。
        if coverage.line_name(values) and any(
            key in values
            for key in (
                "补传区段", "区段起点", "起点", "start", "区段终点", "终点", "end",
                "补传结果", "补传状态",
            )
        ):
            return True
        return False

    def _next_id(self) -> int:
        rows = store.rows(self.MODULE)
        return max((int(row.get("id", 0)) for row in rows), default=0) + 1

    # -- 动作：补传 / 重试补传 / 处理补传 -------------------------------------

    def _run_action(
        self, entry_id: int, action: str, values: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any] | None, str, dict[str, Any]]:
        values = dict(values or {})
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档", {"ok": False}

        if action in SUPPLEMENT_ACTIONS:
            return self._supplement(entry, values)
        if action in RETRY_ACTIONS:
            return self._retry_supplement(entry, values)
        if action in PROCESS_ACTIONS:
            return self._process_supplement(entry, values)
        return super()._run_action(entry_id, action, values)

    def _find_supplement(self, line: str, key: str) -> dict[str, Any] | None:
        for row in store.rows(self.MODULE):
            if row.get("记录类型") != SUPPLEMENT or self.line_of(row) != line:
                continue
            if str(row.get("请求号") or "") == key:
                return row
        return None

    def _supplement(
        self, entry: dict[str, Any], values: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, str, dict[str, Any]]:
        line = self.line_of(entry)
        if not line:
            return None, "补传记录缺少测线编号", {"ok": False}
        if entry.get("记录类型") == SUPPLEMENT and not values:
            values = self.request_values(entry)
        values.setdefault("关联测线", line)
        if not values.get("测线编号"):
            values["测线编号"] = line

        key = str(values.get("请求号") or values.get("补传请求号") or "").strip()
        if not key:
            key = coverage.supplement_key(values)
        values["请求号"] = key

        existing = self._find_supplement(line, key)
        if existing is None and entry.get("记录类型") == SUPPLEMENT:
            existing = entry
        saved, problems = self._save_supplement(values, entry=existing)
        if saved is None:
            return None, f"补传区段不完整：{'、'.join(problems)}", {"ok": False}

        receipt = self.build_supplement_receipt(saved)
        state = saved.get("补传状态")
        ok = state in (coverage.PROCESSED, coverage.RECEIVED)
        if state == coverage.PROCESSED:
            message = (
                f"补传区段 {receipt['补传区段说明']} 已处理，"
                f"测线 {line} 当前可用区间 {receipt['可用区间说明']}"
            )
        elif state == coverage.RECEIVED:
            message = (
                f"补传区段 {receipt['补传区段说明']} 已收到，尚待处理；"
                f"测线 {line} 缺段 {receipt['缺段说明']}，可继续补传"
            )
        else:
            message = (
                f"补传区段 {receipt['补传区段说明']} 补传失败，"
                f"可凭请求号 {key} 用原请求重试；测线 {line} 缺段 {receipt['缺段说明']}"
            )
        return saved, message, {
            "ok": ok,
            "receipt": receipt,
            "回执": receipt,
            "补传回执": receipt,
        }

    def _supplement_for(
        self, entry: dict[str, Any], values: dict[str, Any]
    ) -> dict[str, Any] | None:
        """动作可能打在原测线上，也可能打在补传记录上，统一找到那条补传记录。"""
        if entry.get("记录类型") == SUPPLEMENT:
            return entry
        line = self.line_of(entry)
        key = str(values.get("请求号") or values.get("补传请求号") or "").strip()
        if key:
            return self._find_supplement(line, key)
        candidates = [
            row
            for row in store.rows(self.MODULE)
            if row.get("记录类型") == SUPPLEMENT
            and self.line_of(row) == line
            and row.get("补传状态") != coverage.PROCESSED
        ]
        return candidates[-1] if candidates else None

    def _retry_supplement(
        self, entry: dict[str, Any], values: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, str, dict[str, Any]]:
        supplement = self._supplement_for(entry, values)
        if supplement is None:
            return None, "没有可重试的补传记录", {"ok": False}
        entry = supplement
        merged = self.request_values(entry)
        merged.update(values)
        merged["请求号"] = entry.get("请求号")
        return self._supplement(entry, merged)

    def _process_supplement(
        self, entry: dict[str, Any], values: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, str, dict[str, Any]]:
        supplement = self._supplement_for(entry, values)
        if supplement is None:
            return None, "没有待处理的补传记录", {"ok": False}
        entry = supplement
        merged = self.request_values(entry)
        merged.update(values)
        merged.pop("补传结果", None)
        merged["处理完成"] = True
        return self._supplement(entry, merged)

    @staticmethod
    def request_values(row: dict[str, Any]) -> dict[str, Any]:
        values: dict[str, Any] = {
            "测线编号": row.get("测线编号"),
            "关联测线": row.get("关联测线") or row.get("测线编号"),
            "请求号": row.get("请求号"),
        }
        for key in ("补传区段", "区段起点", "区段终点", "原始数据", "补传区段明细"):
            if row.get(key) not in (None, ""):
                values[key] = row[key]
        return values

    def _save_supplement(
        self, values: dict[str, Any], entry: dict[str, Any] | None
    ) -> tuple[dict[str, Any] | None, list[str]]:
        line = str(values.get("关联测线") or values.get("测线编号") or "").strip()
        if not line:
            return None, ["关联测线"]
        rows = coverage.line_rows(line)
        if not rows:
            return None, [f"测线 {line} 尚未登记"]
        line_length = coverage.line_length(rows)
        if line_length is None:
            return None, ["测线长度"]

        ranges = coverage.parse_ranges(values.get("补传区段"))
        if not ranges:
            start = coverage.parse_number(values.get("区段起点"))
            end = coverage.parse_number(values.get("区段终点"))
            if start is not None and end is not None:
                ranges = [(min(start, end), max(start, end))]
        if not ranges:
            return None, ["补传区段"]
        clipped: list[tuple[float, float]] = []
        for start, end in ranges:
            start, end = min(start, end), max(start, end)
            start, end = max(0.0, start), min(line_length, end)
            if end - start > 1e-9:
                clipped.append((max(0.0, start), end))
        ranges = coverage.union(clipped)
        if not ranges:
            return None, ["补传区段"]

        raw = values.get("原始数据", values.get("raw_data"))
        state = _state_of_supplement(values, raw)
        key = str(values.get("请求号") or "").strip()
        if not key:
            # 不带请求号时由“测线 + 补传区段”推出，原请求重发自然得到同一个号。
            key = coverage.supplement_key(
                {"测线编号": line, "补传区段": [[a, b] for a, b in ranges]}
            )
        values["请求号"] = key
        if entry is None:
            # 原请求重发：命中同一请求号就更新原记录，不新增区段记录。
            entry = self._find_supplement(line, key)
        if entry is None:
            entry = {"id": self._next_id()}
            store.rows(self.MODULE).append(entry)

        receipt_id = str(values.get("补传回执编号") or entry.get("补传回执编号") or "").strip()
        if not receipt_id:
            # 请求号相同就是同一次补传，回执编号保持不变。
            receipt_id = coverage.supplement_receipt_id(line, key)

        entry.update(
            {
                "测线编号": line,
                "关联测线": line,
                "测试方法": values.get("测试方法") or entry.get("测试方法") or SUPPLEMENT,
                "测线长度": coverage.num(line_length),
                "采集参数": values.get("采集参数", entry.get("采集参数", "")),
                "原始数据": raw if raw not in (None, "") else entry.get("原始数据", ""),
                "处理人": values.get("处理人", entry.get("处理人", "")),
                "测试日期": values.get("测试日期", entry.get("测试日期", "")),
                "备注说明": values.get("备注说明", entry.get("备注说明", "")),
                "记录类型": SUPPLEMENT,
                "请求号": key,
                "补传回执编号": receipt_id,
                "补传区段": coverage.format_intervals(ranges),
                "区段起点": coverage.num(ranges[0][0]),
                "区段终点": coverage.num(ranges[-1][1]),
                "补传结果": values.get("补传结果", state),
                "补传状态": state,
                "status": _STATUS_BY_STATE[state],
                "pending": state != coverage.PROCESSED,
                "abnormal": state == coverage.FAILED,
            }
        )
        if len(ranges) == 1:
            entry.pop("补传区段明细", None)
        else:
            entry["补传区段明细"] = [
                [coverage.num(a), coverage.num(b)] for a, b in ranges
            ]
        for key_name in ("实测读数", "读数记录"):
            if key_name in values:
                entry[key_name] = values[key_name]
        return entry, []

    def build_supplement_receipt(self, row: dict[str, Any]) -> dict[str, Any]:
        line = self.line_of(row)
        line_receipt = coverage.build_receipt(line)
        ranges = coverage.parse_ranges(row.get("补传区段"))
        if row.get("补传区段明细"):
            ranges = [(float(a), float(b)) for a, b in row["补传区段明细"]]
        state = row.get("补传状态") or coverage.PENDING
        receipt = {
            "补传回执编号": row.get("补传回执编号"),
            "请求号": row.get("请求号"),
            "测线编号": line,
            "补传区段": [[coverage.num(a), coverage.num(b)] for a, b in ranges],
            "补传区段说明": coverage.format_intervals(ranges),
            "状态": state,
            "处理结果": row.get("补传结果"),
            "已收到": state in (coverage.RECEIVED, coverage.PROCESSED),
            "已处理": state == coverage.PROCESSED,
            "可继续补传": bool(line_receipt["缺段"]),
            "可继续重试": state != coverage.PROCESSED,
            "可用区间": line_receipt["可用区间"],
            "可用区间说明": line_receipt["可用区间说明"],
            "待补区段": line_receipt["待补区段"],
            "待补区段说明": line_receipt["待补区段说明"],
            "未处理区段": line_receipt["未处理区段"],
            "未处理区段说明": line_receipt["未处理区段说明"],
            "缺段": line_receipt["缺段"],
            "缺段说明": line_receipt["缺段说明"],
            "连续覆盖长度": line_receipt["连续覆盖长度"],
            "覆盖率": line_receipt["覆盖率"],
            "测线状态": line_receipt["状态"],
            "测线覆盖回执": line_receipt,
        }
        if state != coverage.PROCESSED:
            request = {
                "动作": "补传区段",
                "测线编号": line,
                "补传区段": receipt["补传区段"],
                "请求号": row.get("请求号"),
            }
            receipt["继续补传"] = request
            if state == coverage.FAILED:
                receipt["重试请求"] = dict(request, 动作="重试补传")
        return receipt

    # -- 覆盖回执读取 ---------------------------------------------------------

    def receipt_for_line(self, line: str) -> dict[str, Any]:
        return coverage.build_receipt(line)

    def receipt_for_entry(self, entry_id: int) -> dict[str, Any] | None:
        row = store.find(self.MODULE, entry_id)
        if row is None:
            return None
        line = self.line_of(row)
        return coverage.build_receipt(line) if line else None
