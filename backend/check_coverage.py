"""后端回归检查：测线覆盖回执、补传幂等和剖面送审核对。

直接驱动领域服务（不需要额外测试依赖），用临时 sqlite 库，不碰工作库。
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

TMP = tempfile.mkdtemp(prefix="workbench-check-")
os.environ["WORKBENCH_DB"] = str(Path(TMP) / "check.sqlite3")

from app.services import SERVICES  # noqa: E402
from app.services import coverage  # noqa: E402
from app.store import store  # noqa: E402

seismic = SERVICES["seismic_survey"]
profile = SERVICES["profile_section"]


def check(condition: bool, label: str) -> None:
    if not condition:
        raise AssertionError(label)
    print(f"  OK  {label}")


def act(service, entry_id: int, action: str, **values):
    return service.run_action(entry_id, action, values)


line = "M-6"
row = next(r for r in store.rows("seismic_survey") if r["测线编号"] == line)
line_id = row["id"]

print("1. 初始回执：0-40、60-100 已核，40-60 缺段，20 米读数为 0")
receipt = coverage.build_receipt(line)
check(receipt["可用区间"] == [[0, 40], [60, 100]], "可用区间只含已核过的两段")
check(receipt["缺段"] == [[40, 60]], "缺段正是 40 至 60 米")
check(receipt["连续覆盖长度"] == 80, "连续覆盖 80 米")
check(receipt["待补区段说明"] == "40 至 60 米", "待补区段说明")
check(
    any(point["位置"] == 20 and point["读数"] == 0 for point in receipt["实测读数"]),
    "20 米处读数为 0 仍作为实测值保留",
)

print("2. 补传失败：留回执，可继续重试")
result, message, extra = act(
    seismic, line_id, "补传区段",
    **{"补传区段": "40 至 60 米", "补传结果": "补传失败"},
)
first_receipt = extra["receipt"]
check(extra["ok"] is False, "补传失败返回 ok=False")
check(first_receipt["状态"] == coverage.FAILED, "回执记录补传失败")
check(first_receipt["可继续重试"] is True, "回执给出重试入口")
check(first_receipt["缺段"] == [[40, 60]], "失败不改变缺段")
failed_id = result["id"]

print("3. 用原请求重试：同一回执，不多记区段")
retried, _, retried_extra = act(
    seismic, line_id, "补传区段",
    **{"补传区段": "40 至 60 米", "补传结果": "补传失败"},
)
check(
    retried_extra["receipt"]["补传回执编号"] == first_receipt["补传回执编号"],
    "重试拿到同一次回执编号",
)
check(retried["id"] == failed_id, "重试更新原记录，没有新增记录")
supplements = [r for r in store.rows("seismic_survey") if r.get("记录类型") == "补传"]
check(len(supplements) == 1, "补传区段只有一条记录")

print("4. 已收到但未处理完：仍算缺段，剖面送审退回")
received, message, received_extra = act(
    seismic, line_id, "补传区段",
    **{"补传区段": "40 至 60 米", "原始数据": "m6-40-60", "补传结果": "已收到待处理"},
)
check(received_extra["ok"] is True, "已收到是成功受理")
check(received_extra["receipt"]["已收到"] is True, "回执标记已收到")
check(received_extra["receipt"]["已处理"] is False, "回执标记尚未处理")
check(received_extra["receipt"]["缺段"] == [[40, 60]], "未处理完仍是缺段")
check(
    received_extra["receipt"]["补传回执编号"] == first_receipt["补传回执编号"],
    "同一请求的后续结果仍是同一次回执",
)

section, missing = profile.create_entry(
    {"剖面编号": "PROF-M6", "所属项目": "项目一", "关联测线": line, "剖面起点": "30", "剖面终点": "80"}
)
check(not missing, "剖面登记成功")
profile.run_action(section["id"], "开始编绘", {})
rejected, message, extra = profile.run_action(section["id"], "提交剖面", {})
check(store.find("profile_section", section["id"])["status"] == "编绘中", "退回不回退编绘状态")
check(extra["ok"] is False, "补段仅收到未处理时不能提交")
check(extra["missing"] == [[40, 60]], "退回的正是 40 至 60 米缺段")
check(extra["receipt"]["剖面缺段"] == [[40, 60]], "回执里带剖面范围内的缺段")
check(
    extra["receipt"]["继续补传"]["补传区段"] == [[40, 60]],
    "回执给出可继续补传的请求",
)


print("5. 同一范围另交 50-70：重叠只算一次，总覆盖不超过 100")
extra_cover, _, extra_cover_extra = act(
    seismic, line_id, "补传区段",
    **{"补传区段": "50 至 70 米", "原始数据": "m6-50-70", "补传结果": "已收到待处理"},
)
check(extra_cover_extra["ok"] is True, "另交区段受理")
after_overlap = coverage.build_receipt(line)
check(after_overlap["连续覆盖长度"] <= 100, "连续覆盖不超过测线长度 100 米")
check(after_overlap["连续覆盖长度"] == 80, "重叠区段没有重复计入")

print("6. 迟到的补传处理完成：审查员旧页面不影响提交判定")
done, message, done_extra = act(
    seismic, line_id, "处理补传", **{"请求号": first_receipt["请求号"]}
)
check(done_extra["ok"] is True, "补段处理完成")
check(done_extra["receipt"]["补传回执编号"] == first_receipt["补传回执编号"], "处理完成沿用同一回执")
check(done_extra["receipt"]["已处理"] is True, "回执标记已处理")
check(done_extra["receipt"]["缺段"] == [], "处理后缺段清空")
check(coverage.build_receipt(line)["连续覆盖长度"] == 100, "最终覆盖 100 米")

submitted, message, submitted_extra = profile.run_action(section["id"], "提交剖面", {})
check(submitted_extra["ok"] is True, "补段处理后剖面可以送审")
check(submitted_extra["receipt"]["剖面可用区间"] == [[30, 80]], "按实际处理结果取用 30-80 米")
check(store.find("profile_section", section["id"])["status"] == "已提交", "剖面状态已提交")

print("7. 换成已收到但未处理完的资料：再次退回 40-60 并留回执")
other = seismic.create_entry(
    {
        "测线编号": "M-7", "测试方法": "地震折射", "测线长度": "100",
        "区段记录": [
            {"起点": 0, "终点": 30, "状态": "已处理", "原始数据": "m7-0-30"},
        ],
    }
)[0]
act(
    seismic, other["id"], "补传区段",
    **{"测线编号": "M-7", "补传区段": "30 至 70 米", "原始数据": "m7-30-70", "补传结果": "已收到待处理"},
)
section2, _ = profile.create_entry(
    {"剖面编号": "PROF-M7", "所属项目": "项目一", "关联测线": "M-7", "剖面起点": "0", "剖面终点": "80"}
)
rejected2, message, extra2 = profile.run_action(section2["id"], "提交剖面", {})
check(extra2["ok"] is False, "未处理完的补段仍不能送审")
check(extra2["missing"] == [[30, 80]], "退回剖面内整段缺段 30 至 80 米")
check(extra2["receipt"]["未处理区段"] == [[30, 70]], "30-70 标为已收到待处理")
check(extra2["receipt"]["待补区段"] == [[70, 80]], "70-80 仍待补")
check(extra2["receipt"]["继续补传"]["补传区段"] == [[30, 80]], "回执可继续补传")

print("8. 读数为 0 的区段仍可完成处理")
zero_line = seismic.create_entry(
    {
        "测线编号": "M-8", "测试方法": "地震折射", "测线长度": "50",
        "区段记录": [{"起点": 0, "终点": 50, "状态": "已处理", "原始数据": "m8-raw"}],
        "实测读数": {"10": 0, "20": 0},
    }
)[0]
zero_receipt = coverage.build_receipt("M-8")
check(zero_receipt["缺段"] == [], "读数为 0 不产生缺段")
check(zero_receipt["连续覆盖长度"] == 50, "读数为 0 的测线覆盖完整")

print("\n全部检查通过")
