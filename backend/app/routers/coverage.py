"""测线覆盖回执接口：物探与剖面共用，查询某条测线实际可用的区段。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from app.services.coverage import build_receipt, line_rows
from app.services import coverage

router = APIRouter(prefix="/api/coverage", tags=["测线覆盖回执"])


@router.get("/{line}")
def get_receipt(line: str) -> dict[str, Any]:
    if not line_rows(line):
        raise HTTPException(status_code=404, detail=f"测线 {line} 尚未登记")
    return build_receipt(line)


@router.get("/{line}/section")
def get_section_receipt(
    line: str, start: float | None = None, end: float | None = None
) -> dict[str, Any]:
    if not line_rows(line):
        raise HTTPException(status_code=404, detail=f"测线 {line} 尚未登记")
    return coverage.section_receipt(line, start, end)
