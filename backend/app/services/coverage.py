"""测线覆盖回执：把物探原始数据区段折算成可用区间、未处理区段和缺段。

物探模块和剖面模块共用这一份计算：
- 只有已经处理完成的区段才算可用；
- 已收到但还没处理完的区段算“未处理”，仍是缺段，但可以继续办理；
- 完全没有原始数据的区段算“待补”；
- 仪器实测读数为 0 是有效数据，不能当成缺测。
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Iterable, Mapping

from app.store import store

PROCESSED = "已处理"
RECEIVED = "已收到待处理"
PENDING = "待补"
FAILED = "补传失败"

_EPS = 1e-9
_RANGE_RE = re.compile(
    r"(-?\d+(?:\.\d+)?)\s*(?:米|m)?\s*(?:-|~|～|—|–|至|到)\s*(-?\d+(?:\.\d+)?)"
)
_NUMBER_RE = re.compile(r"-?\d+(?:\.\d+)?")

START_KEYS = ("区段起点", "起点", "起始", "起始米", "开始", "start", "from", "开始位置")
END_KEYS = ("区段终点", "终点", "结束", "结束米", "终止米", "end", "to", "结束位置")
STATE_KEYS = ("区段状态", "状态", "处理状态", "state", "segment_status")
RAW_KEYS = ("原始数据", "数据", "raw_data", "raw")
READING_KEYS = ("读数", "实测值", "测量值", "reading", "value")
PROCESSED_KEYS = ("处理完成", "已处理", "processed", "process_done")
POSITION_KEYS = ("位置", "测点", "点号", "depth", "position", "米")

PENDING_WORDS = ("待补", "缺", "无数据", "无原始数据", "未采集", "未上传", "失败", "空", "异常", "未收到")
RECEIVED_WORDS = ("已收到", "待处理", "未处理", "未完成", "已采集", "已上传", "处理中", "收到")
PROCESSED_WORDS = ("已处理", "已核", "可用", "完成", "成功", "已确认")

ABSENT_WORDS = (
    "", "无", "无数据", "无原始数据", "缺失", "缺段", "待补", "未采集",
    "未上传", "失败", "空", "-", "—", "null", "none", "None", "nan",
)

# 同一条测线里，可以携带区段的各种字段名（兼容新旧叫法）。
LINE_KEYS = ("关联测线", "测线编号", "所属测线", "测线", "line")
SEGMENT_FIELDS = (
    "区段记录", "测线区段", "区段明细", "覆盖区段", "采集区段", "原始数据区段",
    "补传记录", "segments", "sections",
)
PROCESSED_FIELDS = (
    "可用区间", "可用区段", "已核区段", "已核过区段", "已处理区段", "已处理区间",
)
RECEIVED_FIELDS = ("已收到区段", "未处理区段", "待处理区段", "已采集区段")
PENDING_FIELDS = ("待补区段", "缺失区段", "缺段")


def num(value: Any) -> float | int:
    value = float(value)
    return int(round(value)) if abs(value - round(value)) < _EPS else round(value, 3)


def parse_number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    match = _NUMBER_RE.search(str(value).replace(",", ""))
    if match is None:
        return None
    return float(match.group(0))


def parse_ranges(value: Any) -> list[tuple[float, float]]:
    if value is None or isinstance(value, bool):
        return []
    if isinstance(value, Mapping):
        start = _pick(value, START_KEYS)
        end = _pick(value, END_KEYS)
        if start is not None and end is not None:
            parsed_start, parsed_end = parse_number(start), parse_number(end)
            if parsed_start is not None and parsed_end is not None:
                return [(parsed_start, parsed_end)]
        for key in ("区段", "区间", "范围", "range", "span"):
            if key in value:
                return parse_ranges(value[key])
        return []
    if isinstance(value, (list, tuple)):
        if len(value) == 2 and all(
            isinstance(item, (int, float)) and not isinstance(item, bool)
            for item in value
        ):
            return [(float(value[0]), float(value[1]))]
        ranges: list[tuple[float, float]] = []
        for item in value:
            ranges.extend(parse_ranges(item))
        return ranges
    return [(float(a), float(b)) for a, b in _RANGE_RE.findall(str(value))]


def _pick(mapping: Mapping[str, Any], keys: Iterable[str]) -> Any:
    for key in keys:
        if key in mapping and mapping[key] not in (None, ""):
            return mapping[key]
    return None


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def is_absent(value: Any) -> bool:
    """判断原始数据是否缺席；数字 0 是有效读数，不能被当成空值。"""
    if value is None or value is False:
        return True
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return False
    if isinstance(value, (list, tuple, dict)):
        return len(value) == 0
    text = _text(value).strip()
    return text in ABSENT_WORDS or text.startswith("无原始") or text.lower() in ("none", "null")


def state_from(
    value: Any,
    *,
    processed: Any = None,
    raw: Any = None,
    default: str | None = None,
) -> str | None:
    """从中文说明或布尔标记判断区段状态；先认“待补/已收到”，再认“已处理”。"""
    if isinstance(processed, str):
        lowered = processed.strip().casefold()
        if lowered in ("true", "1", "yes", "y", "done", "完成", "已处理", "是", "成功"):
            processed = True
        elif lowered in ("false", "0", "no", "n", "未完成", "未处理", "否", "失败"):
            processed = False
    if processed is True:
        return PROCESSED
    if processed is False:
        return PENDING if is_absent(raw) else RECEIVED
    text = _text(value).strip()
    if text:
        if any(word in text for word in PENDING_WORDS):
            return PENDING if "失败" not in text else FAILED
        if any(word in text for word in RECEIVED_WORDS):
            return RECEIVED
        if any(word in text for word in PROCESSED_WORDS):
            return PROCESSED
    if default is not None:
        return default
    return PENDING if is_absent(raw) else RECEIVED


def state_from_row_status(status: Any) -> str:
    text = _text(status)
    if text == "已处理":
        return PROCESSED
    if text == "已采集":
        return RECEIVED
    return PENDING


# ---------------------------------------------------------------------------
# 区间运算：所有长度都按并集计算，重叠区段只算一次
# ---------------------------------------------------------------------------


def _pairs(items: Iterable[Any]) -> list[tuple[float, float]]:
    return [
        (float(item[0]), float(item[1]))
        for item in items
        if len(item) >= 2 and float(item[1]) - float(item[0]) > _EPS
    ]


def union(intervals: Iterable[Any]) -> list[tuple[float, float]]:
    merged: list[tuple[float, float]] = []
    for start, end in sorted(_pairs(intervals)):
        if merged and start <= merged[-1][1] + _EPS:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def subtract(base: Iterable[Any], covers: Iterable[Any]) -> list[tuple[float, float]]:
    result = _pairs(base)
    for cover_start, cover_end in union(covers):
        remaining: list[tuple[float, float]] = []
        for start, end in result:
            if cover_end <= start + _EPS or cover_start >= end - _EPS:
                remaining.append((start, end))
                continue
            if cover_start > start + _EPS:
                remaining.append((start, min(cover_start, end)))
            if cover_end < end - _EPS:
                remaining.append((max(cover_end, start), end))
        result = remaining
    return union(result)


def intersect(first: Iterable[Any], second: Iterable[Any]) -> list[tuple[float, float]]:
    second_union = union(second)
    return subtract(first, subtract(first, second_union))


def total_length(intervals: Iterable[Any]) -> float:
    return sum(end - start for start, end in union(intervals))


def format_interval(start: float, end: float) -> str:
    return f"{num(start)} 至 {num(end)} 米"


def format_intervals(intervals: Iterable[Any]) -> str:
    items = [format_interval(start, end) for start, end in union(intervals)]
    return "、".join(items) if items else "无"


_LENGTH_RE = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*(?:米|m|M)?\s*$")


def parse_number_if_numeric(value: Any) -> float | None:
    """长度只认真正的数字，示例文字里的编号数字不能当成测线长度。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    match = _LENGTH_RE.match(str(value))
    return float(match.group(1)) if match else None


def parse_length(row: Mapping[str, Any]) -> float | None:
    for key in ("测线长度", "长度", "length"):
        parsed = parse_number_if_numeric(row.get(key))
        if parsed is not None and parsed > 0:
            return parsed
    return None


def _clamp(start: float, end: float, length: float | None) -> tuple[float, float] | None:
    if start > end:
        start, end = end, start
    if length is not None:
        start = max(0.0, min(start, length))
        end = max(0.0, min(end, length))
    if end - start <= _EPS:
        return None
    return start, end


def _item_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, str):
        text = value.strip()
        if not text or text in ("无", "没有", "—", "-"):
            return []
        if text.startswith("[") or text.startswith("{"):
            try:
                return _item_list(json.loads(text))
            except (TypeError, ValueError):
                return [text]
        return [text]
    if isinstance(value, Mapping):
        return [value]
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


def normalize_segment(
    raw: Any,
    length: float | None,
    *,
    default_state: str | None = None,
) -> list[dict[str, Any]]:
    """把各种写法的区段统一成 {起点, 终点, 状态, 读数?}。"""
    if isinstance(raw, Mapping):
        start = parse_number(_pick(raw, START_KEYS))
        end = parse_number(_pick(raw, END_KEYS))
        if start is None or end is None:
            ranges = parse_ranges(raw)
            if not ranges:
                return []
            start, end = ranges[0]
        reading = _pick(raw, READING_KEYS)
        raw_data = _pick(raw, RAW_KEYS)
        state = state_from(
            _pick(raw, STATE_KEYS),
            processed=_pick(raw, PROCESSED_KEYS),
            raw=raw_data,
            default=default_state,
        )
        # 有读数（哪怕是 0）说明仪器确实采到数据，按已收到/已处理处理，绝不按缺测丢弃。
        if reading is not None and state == PENDING and _pick(raw, STATE_KEYS) is None:
            state = default_state or RECEIVED
    else:
        ranges = parse_ranges(raw)
        if not ranges:
            return []
        start, end = ranges[0]
        reading = None
        raw_data = raw
        if len(ranges) > 1:
            result: list[dict[str, Any]] = []
            for one_start, one_end in ranges:
                result.extend(
                    normalize_segment(
                        {"起点": one_start, "终点": one_end, "状态": _text(raw)},
                        length,
                        default_state=default_state,
                    )
                )
            return result
        state = state_from(_text(raw), raw=raw_data, default=default_state)

    clamp = _clamp(start, end, length)
    if clamp is None:
        return []
    segment: dict[str, Any] = {
        "起点": num(clamp[0]),
        "终点": num(clamp[1]),
        "状态": state or PENDING,
    }
    if reading is not None:
        segment["读数"] = reading
    if raw_data not in (None, ""):
        segment["原始数据"] = raw_data
    return [segment]


def _collection_state(field: str) -> str | None:
    if field in PROCESSED_FIELDS:
        return PROCESSED
    if field in RECEIVED_FIELDS:
        return RECEIVED
    if field in PENDING_FIELDS:
        return PENDING
    return None


def _segments_from_field(
    field: str, value: Any, length: float | None
) -> list[dict[str, Any]]:
    default = _collection_state(field)
    items = _item_list(value)
    # 一个字段可能直接写成 [0, 40]，把它当成一段而不是两个数字。
    if (
        default is not None
        and isinstance(value, (list, tuple))
        and len(value) == 2
        and all(isinstance(item, (int, float)) and not isinstance(item, bool) for item in value)
    ):
        items = [tuple(value)]
    segments: list[dict[str, Any]] = []
    for item in items:
        segments.extend(normalize_segment(item, length, default_state=default))
    return segments


# ---------------------------------------------------------------------------
# 单条记录里的区段
# ---------------------------------------------------------------------------


def row_segments(
    row: Mapping[str, Any], length: float | None = None
) -> list[dict[str, Any]]:
    length = parse_length(row) if length is None else length
    segments: list[dict[str, Any]] = []

    # 补传记录：区段和它的处理状态是显式分开存的，按补传状态折算。
    ranges = parse_ranges(row.get("补传区段"))
    if row.get("记录类型") == "补传" or (ranges and row.get("补传状态")):
        if ranges:
            state = str(row.get("补传状态") or PENDING)
            if state == FAILED:
                state = PENDING
            for range_start, range_end in ranges:
                clamp = _clamp(range_start, range_end, length)
                if clamp is None:
                    continue
                segments.append(
                    {
                        "起点": num(clamp[0]),
                        "终点": num(clamp[1]),
                        "状态": state,
                    }
                )
        return segments

    for field in SEGMENT_FIELDS:
        if field in row and _item_list(row.get(field)):
            default = _collection_state(field)
            for item in _item_list(row.get(field)):
                segments.extend(normalize_segment(item, length, default_state=default))
    for field in (*PROCESSED_FIELDS, *RECEIVED_FIELDS, *PENDING_FIELDS):
        if field in row:
            segments.extend(_segments_from_field(field, row.get(field), length))

    start = parse_number(_pick(row, START_KEYS))
    end = parse_number(_pick(row, END_KEYS))
    if start is not None and end is not None:
        segments.extend(
            normalize_segment(
                {"起点": start, "终点": end},
                length,
                default_state=state_from(
                    row.get("区段状态") or row.get("状态"),
                    processed=_pick(row, PROCESSED_KEYS),
                    raw=row.get("原始数据"),
                    default=state_from_row_status(row.get("status")),
                ),
            )
        )

    if not segments:
        raw = row.get("原始数据")
        ranges = parse_ranges(raw)
        if ranges:
            default = state_from_row_status(row.get("status"))
            for range_start, range_end in ranges:
                segments.extend(
                    normalize_segment(
                        {"起点": range_start, "终点": range_end},
                        length,
                        default_state=default,
                    )
                )
        elif length is not None and not is_absent(raw):
            segments.append(
                {"起点": 0, "终点": num(length), "状态": state_from_row_status(row.get("status"))}
            )

    if not segments and length is not None and row.get("status") in (
        "已处理", "已采集", "待采集", "异常测线"
    ):
        segments.append(
            {
                "起点": 0,
                "终点": num(length),
                "状态": state_from_row_status(row.get("status")),
            }
        )
    return segments


def row_readings(row: Mapping[str, Any]) -> list[dict[str, Any]]:
    """仪器实测值单独列出，读数为 0 同样是有效记录，不参与缺段判定。"""
    readings = _pick(row, ("实测读数", "读数记录", "readings", "测点读数"))
    if readings is None:
        return []
    points: list[dict[str, Any]] = []
    items: Iterable[Any]
    if isinstance(readings, Mapping):
        items = list(readings.items())
    else:
        items = readings if isinstance(readings, (list, tuple)) else []
    for item in items:
        if isinstance(item, Mapping):
            position = parse_number(_pick(item, POSITION_KEYS))
            reading = _pick(item, READING_KEYS)
        elif isinstance(item, (list, tuple)) and len(item) == 2:
            position, reading = parse_number(item[0]), item[1]
        else:
            continue
        if position is None or reading is None:
            continue
        points.append({"记录": row.get("id"), "位置": num(position), "读数": reading})
    return points


def line_name(row: Mapping[str, Any]) -> str:
    for key in ("关联测线", "测线编号", "所属测线", "测线", "line"):
        value = row.get(key)
        if value not in (None, ""):
            return _text(value).strip()
    return ""


def line_rows(line: str) -> list[dict[str, Any]]:
    wanted = _text(line).strip().casefold()
    if not wanted:
        return []
    return [
        row
        for row in store.rows("seismic_survey")
        if _text(row.get("测线编号")).strip().casefold() == wanted
    ]


def line_length(rows: list[Mapping[str, Any]]) -> float | None:
    lengths = [parse_length(row) for row in rows]
    lengths = [length for length in lengths if length is not None]
    if lengths:
        return max(lengths)
    endpoints = [segment["终点"] for row in rows for segment in row_segments(row)]
    return max(endpoints) if endpoints else None


def _buckets(
    rows: list[Mapping[str, Any]], length: float | None
) -> dict[str, list[tuple[float, float]]]:
    buckets: dict[str, list[tuple[float, float]]] = {
        PROCESSED: [], RECEIVED: [], PENDING: []
    }
    for row in rows:
        for segment in row_segments(row, length):
            state = segment.get("状态")
            if state == FAILED or state not in buckets:
                state = PENDING
            buckets[state].append((segment["起点"], segment["终点"]))
    return buckets


def build_receipt(line: str) -> dict[str, Any]:
    """按测线当前的真实处理结果生成覆盖回执，调用方页面新旧不影响结果。"""
    rows = line_rows(line)
    length = line_length(rows) if rows else None
    buckets = _buckets(rows, length)

    processed = union(buckets[PROCESSED])
    received = subtract(union(buckets[RECEIVED]), processed)
    pending = subtract(union(buckets[PENDING]), union(processed + received))
    if length is not None:
        extent = [(0.0, length)]
        missing = subtract(extent, processed)
        pending_gaps = subtract(missing, received)
        received_gaps = intersect(missing, received)
    else:
        missing = union(pending + received)
        pending_gaps = pending
        received_gaps = received
    coverage = total_length(processed)
    if length is not None:
        coverage = min(coverage, length)

    if not rows:
        status = "无测线"
    elif length is None:
        status = "未登记测线长度"
    elif not missing:
        status = "可用"
    elif received_gaps and not pending_gaps:
        status = "已收到待处理"
    else:
        status = "待补传"

    return {
        "回执编号": f"COV-{line}",
        "测线编号": line,
        "测线长度": num(length) if length is not None else None,
        "可用区间": [[num(start), num(end)] for start, end in processed],
        "可用区间说明": format_intervals(processed),
        "待补区段": [[num(start), num(end)] for start, end in pending_gaps],
        "待补区段说明": format_intervals(pending_gaps),
        "未处理区段": [[num(start), num(end)] for start, end in received_gaps],
        "未处理区段说明": format_intervals(received_gaps),
        "缺段": [[num(start), num(end)] for start, end in missing],
        "缺段说明": format_intervals(missing),
        "连续覆盖长度": num(coverage),
        "覆盖率": round(coverage / length * 100, 1) if length else None,
        "状态": status,
        "可继续补传": bool(missing),
        "区段": [
            {
                "记录": row.get("id"),
                "起点": num(segment["起点"]),
                "终点": num(segment["终点"]),
                "状态": segment.get("状态"),
                "读数": segment.get("读数"),
            }
            for row in rows
            for segment in row_segments(row, length)
        ],
        "实测读数": [
            point for row in rows for point in row_readings(row)
        ],
    }


def section_receipt(line: str, start: float | None, end: float | None) -> dict[str, Any]:
    """把测线回执裁到某张剖面实际用到的区段。"""
    receipt = build_receipt(line)
    length = receipt.get("测线长度")
    span_start = 0.0 if start is None else float(start)
    if end is None and length is not None:
        span_end = float(length)
    else:
        span_end = float(end) if end is not None else span_start
    if span_start > span_end:
        span_start, span_end = span_end, span_start
    span = [(span_start, span_end)]
    processed = intersect(receipt["可用区间"], span)
    missing = intersect(receipt["缺段"], span)
    received = intersect(receipt["未处理区段"], span)
    pending = intersect(receipt["待补区段"], span)
    if span_end - span_start > _EPS and not missing:
        missing = subtract(span, processed)
    section = dict(receipt)
    if missing:
        # 退回时留下可以照着继续补传的请求，物探模块能直接接单。
        section["继续补传"] = {
            "动作": "补传区段",
            "测线编号": line,
            "补传区段": [[num(a), num(b)] for a, b in missing],
        }
    section.update(
        {
            # 回执按剖面范围裁剪；整条测线的情况仍保留在“测线*”字段里。
            "测线可用区间": receipt["可用区间"],
            "测线可用区间说明": receipt["可用区间说明"],
            "测线缺段": receipt["缺段"],
            "测线缺段说明": receipt["缺段说明"],
            "测线待补区段": receipt["待补区段"],
            "测线待补区段说明": receipt["待补区段说明"],
            "测线未处理区段": receipt["未处理区段"],
            "测线未处理区段说明": receipt["未处理区段说明"],
            "缺段": [[num(a), num(b)] for a, b in missing],
            "缺段说明": format_intervals(missing),
            "待补区段": [[num(a), num(b)] for a, b in pending],
            "待补区段说明": format_intervals(pending),
            "未处理区段": [[num(a), num(b)] for a, b in received],
            "未处理区段说明": format_intervals(received),
            "剖面起点": num(span_start),
            "剖面终点": num(span_end),
            "剖面区间说明": format_interval(span_start, span_end),
            "剖面可用区间": [[num(a), num(b)] for a, b in processed],
            "剖面可用区间说明": format_intervals(processed),
            "剖面缺段": [[num(a), num(b)] for a, b in missing],
            "剖面缺段说明": format_intervals(missing),
            "剖面未处理区段": [[num(a), num(b)] for a, b in received],
            "剖面未处理区段说明": format_intervals(received),
            "剖面待补区段": [[num(a), num(b)] for a, b in pending],
            "剖面待补区段说明": format_intervals(pending),
            "剖面连续覆盖长度": num(total_length(processed)),
            "剖面可用": not missing,
        }
    )
    if not missing:
        section["状态"] = "可用"
    elif received and not pending:
        section["状态"] = "已收到待处理"
    else:
        section["状态"] = "待补传"
    return section


def decorate_row(row: Mapping[str, Any]) -> dict[str, Any]:
    """列表/详情附带覆盖回执，持久化记录本身保持原样。"""
    line = _text(row.get("测线编号")).strip()
    presented = dict(row)
    if not line:
        return presented
    receipt = build_receipt(line)
    presented["可用区间"] = receipt["可用区间说明"]
    presented["待补区段"] = receipt["待补区段说明"]
    presented["缺段"] = receipt["缺段说明"]
    presented["连续覆盖长度"] = receipt["连续覆盖长度"]
    presented["测线覆盖回执"] = receipt
    return presented


# ---------------------------------------------------------------------------
# 补传请求的幂等标识
# ---------------------------------------------------------------------------


def stable_key(payload: Mapping[str, Any]) -> str:
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha1(encoded.encode("utf-8")).hexdigest()[:10]


def supplement_key(values: Mapping[str, Any]) -> str:
    """补传请求号：显式传号优先，否则按“测线 + 补传区段”生成，重发原请求得到同一个号。"""
    explicit = (
        values.get("请求号")
        or values.get("补传请求号")
        or values.get("request_id")
        or values.get("requestId")
    )
    if explicit:
        return _text(explicit).strip()
    line = _text(values.get("测线编号") or values.get("关联测线")).strip()
    ranges = parse_ranges(values.get("补传区段"))
    if not ranges:
        start = parse_number(_pick(values, START_KEYS))
        end = parse_number(_pick(values, END_KEYS))
        if start is not None and end is not None:
            ranges = [(min(start, end), max(start, end))]
    if not ranges:
        # 没有区段时退回整份请求的指纹，至少保证同一请求重发时同号。
        fingerprint = {
            key: values.get(key)
            for key in ("测线编号", "补传区段", "区段起点", "区段终点", "原始数据")
            if values.get(key) not in (None, "", [])
        }
        return f"REQ-{stable_key(fingerprint)}"
    normalized = [[num(start), num(end)] for start, end in union(ranges)]
    return f"REQ-{stable_key({'测线编号': line, '补传区段': normalized})}"


def supplement_receipt_id(line: str, key: str) -> str:
    digest = hashlib.sha1(f"{line}|{key}".encode("utf-8")).hexdigest()[:8].upper()
    return f"SUP-{line}-{digest}"
