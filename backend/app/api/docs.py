"""API 文档页面路由 — 使用 Scalar 替换默认 Swagger UI."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

router = APIRouter()

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


@router.get("/docs", include_in_schema=False)
async def api_docs() -> FileResponse:
    """Scalar API 文档页面 (替代 /docs 默认 Swagger UI)."""
    return FileResponse(STATIC_DIR / "api-docs.html")


router.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")