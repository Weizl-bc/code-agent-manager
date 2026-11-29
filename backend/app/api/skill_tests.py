"""Skill 测试框架 API 路由."""

from __future__ import annotations

import gzip
import json
import logging
import mimetypes

from fastapi import APIRouter, HTTPException, Query, Request, status
from fastapi.responses import FileResponse, Response

from ..services.skill_iteration_service import (
    SkillIterationConflictError,
    SkillIterationNotFoundError,
    SkillIterationService,
    SkillIterationValidationError,
)
from ..services.skill_test_service import (
    SkillTestConflictError,
    SkillTestNotFoundError,
    SkillTestService,
    SkillTestValidationError,
)
from .schemas import (
    CreateSkillTestRequest,
    SetSkillTestScoreRequest,
    SetSkillTestVerdictRequest,
    SkillTestResponse,
    SkillTestSummaryResponse,
    SkillTestsListResponse,
    SkillTestTraceResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/skill-tests", tags=["skill-tests"])

_service: SkillTestService | None = None
_iteration_service: SkillIterationService | None = None


def set_skill_test_service(service: SkillTestService) -> None:
    global _service
    _service = service


def set_skill_iteration_service(service: SkillIterationService) -> None:
    global _iteration_service
    _iteration_service = service


def _get_service() -> SkillTestService:
    if _service is None:
        raise RuntimeError("SkillTestService not initialized")
    return _service


def _handle_error(exc: Exception) -> HTTPException:
    if isinstance(exc, (SkillTestNotFoundError, SkillIterationNotFoundError)):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, (SkillTestConflictError, SkillIterationConflictError)):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, (SkillTestValidationError, SkillIterationValidationError, ValueError)):
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        )
    return HTTPException(status_code=500, detail=str(exc))


def _response(run) -> SkillTestResponse:
    return SkillTestResponse(**run.to_dict())


def _summary(run) -> SkillTestSummaryResponse:
    return SkillTestSummaryResponse(**run.to_dict())


_LITE_DROP_TOP = ("params", "rendered_prompt", "final_output")
_LITE_DROP_EVIDENCE = frozenset({"script_calls"})


def _lite_payload(data: dict) -> dict:
    """详情页轮询视图: 去掉入参/prompt/脚本输出等大字段, 保留状态与计数.

    全量详情仍走默认接口 (技能脚本会从 params 读取原始输入), 页面只在打开
    详情弹窗时按需拉一次全量。
    """
    data = dict(data)
    for key in _LITE_DROP_TOP:
        data[key] = {} if key == "params" else ""
    evidence = data.get("evidence")
    if isinstance(evidence, dict):
        data["evidence"] = {
            k: v for k, v in evidence.items() if k not in _LITE_DROP_EVIDENCE
        }
    return data


@router.post("", status_code=status.HTTP_201_CREATED, response_model=SkillTestResponse)
async def create_skill_test(req: CreateSkillTestRequest) -> SkillTestResponse:
    try:
        run = _get_service().create(
            name=req.name,
            skill_source=req.skill_source,
            skill_slug=req.skill_slug,
            skill_text=req.skill_text,
            params=req.params,
            template=req.template,
            provider_id=req.provider_id,
            model=req.model,
            context_window=req.context_window,
            timeout_seconds=req.timeout_seconds,
        )
    except Exception as exc:
        raise _handle_error(exc)
    return _response(run)


@router.get("", response_model=SkillTestsListResponse)
async def list_skill_tests(
    iteration_id: str | None = Query(default=None),
    version_id: str | None = Query(default=None),
    test_set_id: str | None = Query(default=None),
    batch_id: str | None = Query(default=None),
    legacy: bool = Query(default=False),
) -> SkillTestsListResponse:
    runs = _get_service().list(
        iteration_id=iteration_id,
        version_id=version_id,
        test_set_id=test_set_id,
        batch_id=batch_id,
        legacy=legacy,
    )
    items = [_summary(r) for r in reversed(runs)]
    return SkillTestsListResponse(items=items, total=len(items))


@router.get("/{run_id}", response_model=SkillTestResponse)
async def get_skill_test(
    run_id: str, request: Request, lite: bool = Query(default=False)
) -> Response:
    try:
        data = _get_service().get(run_id).to_dict()
        if lite:
            data = _lite_payload(data)
    except Exception as exc:
        raise _handle_error(exc)
    body = json.dumps(
        SkillTestResponse(**data).model_dump(), ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    headers = {"Vary": "Accept-Encoding"}
    if "gzip" in (request.headers.get("accept-encoding") or "").lower():
        # 全量详情可到 MB 级, 公网不压缩会超过前端 15s 超时
        body = gzip.compress(body, compresslevel=6)
        headers["Content-Encoding"] = "gzip"
    return Response(content=body, media_type="application/json", headers=headers)


@router.get("/{run_id}/trace", response_model=SkillTestTraceResponse)
async def get_skill_test_trace(run_id: str) -> SkillTestTraceResponse:
    try:
        return SkillTestTraceResponse(**_get_service().trace(run_id))
    except Exception as exc:
        raise _handle_error(exc)


@router.post("/{run_id}/stop", response_model=SkillTestResponse)
async def stop_skill_test(run_id: str) -> SkillTestResponse:
    try:
        return _response(_get_service().stop(run_id))
    except Exception as exc:
        raise _handle_error(exc)


@router.post("/{run_id}/rerun", status_code=status.HTTP_201_CREATED, response_model=SkillTestResponse)
async def rerun_skill_test(run_id: str) -> SkillTestResponse:
    try:
        return _response(_get_service().rerun(run_id))
    except Exception as exc:
        raise _handle_error(exc)


@router.put("/{run_id}/verdict", response_model=SkillTestResponse)
async def set_skill_test_verdict(run_id: str, req: SetSkillTestVerdictRequest) -> SkillTestResponse:
    try:
        return _response(_get_service().set_verdict(run_id, req.verdict, req.note))
    except Exception as exc:
        raise _handle_error(exc)


@router.put("/{run_id}/score", response_model=SkillTestResponse)
async def set_skill_test_score(run_id: str, req: SetSkillTestScoreRequest) -> SkillTestResponse:
    try:
        return _response(
            _get_service().set_score(run_id, req.score, req.reason, scored_by="manual")
        )
    except Exception as exc:
        raise _handle_error(exc)


@router.post("/{run_id}/judge", status_code=status.HTTP_202_ACCEPTED)
async def judge_skill_test(run_id: str) -> dict:
    if _iteration_service is None:
        raise HTTPException(status_code=500, detail="SkillIterationService not initialized")
    try:
        _iteration_service.request_judge(run_id)
    except Exception as exc:
        raise _handle_error(exc)
    return {"run_id": run_id, "status": "judging"}


@router.delete("/{run_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_skill_test(run_id: str) -> None:
    try:
        _get_service().delete(run_id)
    except Exception as exc:
        raise _handle_error(exc)


@router.get("/{run_id}/artifacts")
async def list_artifacts(run_id: str) -> dict:
    try:
        return _get_service().list_artifacts(run_id)
    except Exception as exc:
        raise _handle_error(exc)


@router.get("/{run_id}/artifacts/text")
async def artifact_text(run_id: str, path: str = Query(...)) -> dict:
    try:
        return _get_service().read_artifact_text(run_id, path)
    except Exception as exc:
        raise _handle_error(exc)


@router.get("/{run_id}/artifacts/raw")
async def artifact_raw(run_id: str, path: str = Query(...), download: bool = Query(False)):
    try:
        full, name = _get_service().artifact_file(run_id, path)
    except Exception as exc:
        raise _handle_error(exc)
    media = mimetypes.guess_type(name)[0] or "application/octet-stream"
    return FileResponse(
        full,
        media_type=media,
        filename=name if download else None,
        content_disposition_type="attachment" if download else "inline",
    )


@router.get("/{run_id}/artifacts/zip")
async def artifact_zip(run_id: str):
    try:
        data = _get_service().build_artifact_zip(run_id)
    except Exception as exc:
        raise _handle_error(exc)
    return Response(
        content=data,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="artifacts-{run_id[:8]}.zip"'},
    )