"""统一 API 异常处理 — 把 pydantic 原生校验错误转成友好中文格式."""

from __future__ import annotations

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

# pydantic 错误类型 -> 中文模板 (ctx 里的值可代入)
_ERROR_TEMPLATES: dict[str, str] = {
    "missing": "必填字段, 不能为空",
    "string_too_short": "长度不足, 至少需要 {min_length} 个字符",
    "string_too_long": "长度超限, 最多 {max_length} 个字符",
    "string_pattern_mismatch": "格式不合法, 只接受指定取值",
    "int_parsing": "必须是整数",
    "float_parsing": "必须是数字",
    "bool_parsing": "必须是布尔值",
    "enum": "取值不在允许范围内: {expected}",
}

# 字段的友好中文名 (可选, 缺省回退英文名)
_FIELD_NAMES: dict[str, str] = {
    "project_path": "项目路径 project_path",
    "permission_mode": "权限模式 permission_mode",
    "name": "名称 name",
}


def _field_label(loc: list) -> str:
    """从 pydantic loc 提取字段名."""
    parts = [str(x) for x in loc if not isinstance(x, int)]
    if not parts:
        return "unknown"
    name = parts[-1]
    return _FIELD_NAMES.get(name, name)


def _format_errors(exc: RequestValidationError) -> list[dict]:
    """把错误列表转成 [{field, reason}] 结构."""
    out: list[dict] = []
    for e in exc.errors():
        field = _field_label(e.get("loc", []))
        etype = e.get("type", "")
        ctx = e.get("ctx") or {}
        template = _ERROR_TEMPLATES.get(etype)
        if template:
            try:
                reason = template.format(
                    **{k: v for k, v in ctx.items() if k in ("min_length", "max_length", "expected")}
                )
            except (KeyError, ValueError):
                reason = e.get("msg", "参数不合法")
        else:
            reason = e.get("msg", "参数不合法")
        out.append({"field": field, "reason": reason})
    return out


def register_exception_handlers(app: FastAPI) -> None:
    """注册统一异常处理器 (校验错误 -> 友好 JSON)."""

    @app.exception_handler(RequestValidationError)
    async def _validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={
                "success": False,
                "message": "请求参数校验失败",
                "errors": _format_errors(exc),
            },
        )