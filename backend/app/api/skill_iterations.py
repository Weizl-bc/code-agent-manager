"""Skill 迭代测试框架 API 路由."""

from __future__ import annotations

import logging
from urllib.parse import quote

from fastapi import APIRouter, File, HTTPException, Query, Response, UploadFile, status

from ..services.skill_iteration_service import (
    SkillIterationConflictError,
    SkillIterationNotFoundError,
    SkillIterationService,
    SkillIterationValidationError,
)
from ..services.skill_test_service import SkillTestService
from .schemas import (
    AddSkillIterationParamKeysRequest,
    CreateSkillIterationRequest,
    CreateSkillTestCaseRequest,
    CreateSkillTestSetRequest,
    CreateSkillVersionRequest,
    SkillFilePayload,
    SkillIterationComparisonResponse,
    SkillIterationDetailResponse,
    SkillIterationResponse,
    SkillIterationSummary,
    SkillIterationsListResponse,
    SkillTestCaseResponse,
    SkillTestCasesListResponse,
    SkillTestBatchResponse,
    SkillTestBatchesListResponse,
    SkillTestSummaryResponse,
    SkillTestsListResponse,
    SkillTestSetResponse,
    SkillTestSetsListResponse,
    SkillVersionResponse,
    SkillVersionFileResponse,
    SkillVersionFilesListResponse,
    SkillVersionsListResponse,
    SkillZipExtractResponse,
    StartBatchRequest,
    UpdateSkillIterationRequest,
    UpdateSkillTestCaseRequest,
    UpdateSkillTestSetRequest,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/skill-iterations", tags=["skill-iterations"])

_service: SkillIterationService | None = None
_runs: SkillTestService | None = None


def set_skill_iteration_service(
    service: SkillIterationService, runs: SkillTestService
) -> None:
    global _service, _runs
    _service = service
    _runs = runs


def _get_service() -> SkillIterationService:
    if _service is None:
        raise RuntimeError("SkillIterationService not initialized")
    return _service


def _handle_error(exc: Exception) -> HTTPException:
    if isinstance(exc, SkillIterationNotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, SkillIterationConflictError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, (SkillIterationValidationError, ValueError)):
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        )
    return HTTPException(status_code=500, detail=str(exc))


# ------------------------------------------------------------- iterations


@router.post("", status_code=status.HTTP_201_CREATED, response_model=SkillIterationResponse)
async def create_iteration(req: CreateSkillIterationRequest) -> SkillIterationResponse:
    try:
        it = _get_service().create_iteration(
            name=req.name,
            skill_source=req.skill_source,
            skill_slug=req.skill_slug,
            skill_text=req.skill_text,
            param_keys=req.param_keys,
            template=req.template,
            description=req.description,
            default_provider_id=req.default_provider_id,
            default_model=req.default_model,
            timeout_seconds=req.timeout_seconds,
            context_window=req.context_window,
            judge_enabled=req.judge_enabled,
            judge_provider_id=req.judge_provider_id,
            judge_model=req.judge_model,
            judge_rubric=req.judge_rubric,
            initial_params=req.initial_params,
            files=[f.model_dump() for f in req.files],
        )
    except Exception as exc:
        raise _handle_error(exc)
    return SkillIterationResponse(**it.to_dict())


@router.post("/extract-zip", response_model=SkillZipExtractResponse)
async def extract_zip(file: UploadFile = File(...)) -> SkillZipExtractResponse:
    try:
        data = await file.read()
        result = _get_service().extract_zip(data)
    except Exception as exc:
        raise _handle_error(exc)
    return SkillZipExtractResponse(**result)


@router.get("", response_model=SkillIterationsListResponse)
async def list_iterations() -> SkillIterationsListResponse:
    items = [SkillIterationSummary(**d) for d in _get_service().list_iterations()]
    return SkillIterationsListResponse(items=items, total=len(items))


@router.get("/{iteration_id}", response_model=SkillIterationDetailResponse)
async def get_iteration(iteration_id: str) -> SkillIterationDetailResponse:
    try:
        return SkillIterationDetailResponse(**_get_service().get_detail(iteration_id))
    except Exception as exc:
        raise _handle_error(exc)


@router.put("/{iteration_id}", response_model=SkillIterationResponse)
async def update_iteration(
    iteration_id: str, req: UpdateSkillIterationRequest
) -> SkillIterationResponse:
    try:
        it = _get_service().update_iteration(
            iteration_id, req.model_dump(exclude_unset=True)
        )
    except Exception as exc:
        raise _handle_error(exc)
    return SkillIterationResponse(**it.to_dict())


@router.put("/{iteration_id}/param-keys", response_model=SkillIterationResponse)
async def add_param_keys(
    iteration_id: str, req: AddSkillIterationParamKeysRequest
) -> SkillIterationResponse:
    try:
        it = _get_service().add_param_keys(iteration_id, req.keys)
    except Exception as exc:
        raise _handle_error(exc)
    return SkillIterationResponse(**it.to_dict())


@router.delete("/{iteration_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_iteration(iteration_id: str) -> None:
    try:
        _get_service().delete_iteration(iteration_id)
    except Exception as exc:
        raise _handle_error(exc)


# --------------------------------------------------------------- versions


@router.get("/{iteration_id}/versions", response_model=SkillVersionsListResponse)
async def list_versions(iteration_id: str) -> SkillVersionsListResponse:
    try:
        items = [SkillVersionResponse(**v) for v in _get_service().list_versions(iteration_id)]
    except Exception as exc:
        raise _handle_error(exc)
    return SkillVersionsListResponse(items=items, total=len(items))


@router.post(
    "/{iteration_id}/versions",
    status_code=status.HTTP_201_CREATED,
    response_model=SkillVersionResponse,
)
async def add_version(iteration_id: str, req: CreateSkillVersionRequest) -> SkillVersionResponse:
    try:
        v = _get_service().add_version(
            iteration_id, skill_text=req.skill_text, change_note=req.change_note,
            files=[f.model_dump() for f in req.files] if req.files is not None else None,
            copy_from_version_id=req.copy_from_version_id,
        )
    except Exception as exc:
        raise _handle_error(exc)
    return SkillVersionResponse(
        **v.to_dict(), name_normalized=bool(getattr(v, "name_normalized", False))
    )


@router.delete("/{iteration_id}/versions/{version_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_version(iteration_id: str, version_id: str) -> None:
    try:
        _get_service().delete_version(version_id)
    except Exception as exc:
        raise _handle_error(exc)


@router.get("/{iteration_id}/versions/{version_id}/files", response_model=SkillVersionFilesListResponse)
async def list_version_files(iteration_id: str, version_id: str) -> SkillVersionFilesListResponse:
    try:
        items = [SkillVersionFileResponse(**f) for f in _get_service().list_version_files(version_id)]
    except Exception as exc:
        raise _handle_error(exc)
    return SkillVersionFilesListResponse(items=items, total=len(items))


@router.post("/{iteration_id}/versions/{version_id}/files", response_model=SkillVersionFileResponse)
async def add_version_file(
    iteration_id: str, version_id: str, req: SkillFilePayload
) -> SkillVersionFileResponse:
    try:
        _get_service().add_version_file(
            version_id, path=req.path, content=req.content, encoding=req.encoding
        )
        files = _get_service().list_version_files(version_id)
        match = next((f for f in files if f["path"] == req.path), None)
    except Exception as exc:
        raise _handle_error(exc)
    return SkillVersionFileResponse(**(match or {"path": req.path, "content": req.content, "encoding": req.encoding}))


@router.delete("/{iteration_id}/versions/{version_id}/files", status_code=status.HTTP_204_NO_CONTENT)
async def delete_version_file(
    iteration_id: str, version_id: str, path: str = Query(...)
) -> None:
    try:
        _get_service().delete_version_file(version_id, path)
    except Exception as exc:
        raise _handle_error(exc)


@router.get("/{iteration_id}/versions/{version_id}/package.zip")
async def download_version_package(iteration_id: str, version_id: str) -> Response:
    try:
        data, filename = _get_service().build_version_zip(iteration_id, version_id)
    except Exception as exc:
        raise _handle_error(exc)
    disposition = (
        f"attachment; filename=\"skill-package.zip\"; "
        f"filename*=UTF-8''{quote(filename)}"
    )
    return Response(
        content=data,
        media_type="application/zip",
        headers={"Content-Disposition": disposition},
    )


# -------------------------------------------------------------- test sets


@router.get("/{iteration_id}/test-sets", response_model=SkillTestSetsListResponse)
async def list_sets(iteration_id: str) -> SkillTestSetsListResponse:
    try:
        items = [SkillTestSetResponse(**s) for s in _get_service().list_sets(iteration_id)]
    except Exception as exc:
        raise _handle_error(exc)
    return SkillTestSetsListResponse(items=items, total=len(items))


@router.post(
    "/{iteration_id}/test-sets",
    status_code=status.HTTP_201_CREATED,
    response_model=SkillTestSetResponse,
)
async def add_set(iteration_id: str, req: CreateSkillTestSetRequest) -> SkillTestSetResponse:
    try:
        s = _get_service().add_set(iteration_id, name=req.name, description=req.description)
    except Exception as exc:
        raise _handle_error(exc)
    return SkillTestSetResponse(**s.to_dict())


@router.put("/{iteration_id}/test-sets/{set_id}", response_model=SkillTestSetResponse)
async def update_set(
    iteration_id: str, set_id: str, req: UpdateSkillTestSetRequest
) -> SkillTestSetResponse:
    try:
        s = _get_service().update_set(set_id, name=req.name, description=req.description)
    except Exception as exc:
        raise _handle_error(exc)
    return SkillTestSetResponse(**s.to_dict())


@router.delete("/{iteration_id}/test-sets/{set_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_set(iteration_id: str, set_id: str) -> None:
    try:
        _get_service().delete_set(set_id)
    except Exception as exc:
        raise _handle_error(exc)


# ------------------------------------------------------------------ cases


@router.get("/{iteration_id}/test-sets/{set_id}/cases", response_model=SkillTestCasesListResponse)
async def list_cases(iteration_id: str, set_id: str) -> SkillTestCasesListResponse:
    try:
        items = [SkillTestCaseResponse(**c) for c in _get_service().list_cases(set_id)]
    except Exception as exc:
        raise _handle_error(exc)
    return SkillTestCasesListResponse(items=items, total=len(items))


@router.post(
    "/{iteration_id}/test-sets/{set_id}/cases",
    status_code=status.HTTP_201_CREATED,
    response_model=SkillTestCaseResponse,
)
async def add_case(
    iteration_id: str, set_id: str, req: CreateSkillTestCaseRequest
) -> SkillTestCaseResponse:
    try:
        c = _get_service().add_case(
            set_id, name=req.name, params=req.params, expected=req.expected
        )
    except Exception as exc:
        raise _handle_error(exc)
    return SkillTestCaseResponse(**c.to_dict())


@router.put("/{iteration_id}/test-sets/{set_id}/cases/{case_id}", response_model=SkillTestCaseResponse)
async def update_case(
    iteration_id: str, set_id: str, case_id: str, req: UpdateSkillTestCaseRequest
) -> SkillTestCaseResponse:
    try:
        c = _get_service().update_case(
            case_id, name=req.name, params=req.params, expected=req.expected
        )
    except Exception as exc:
        raise _handle_error(exc)
    return SkillTestCaseResponse(**c.to_dict())


@router.delete(
    "/{iteration_id}/test-sets/{set_id}/cases/{case_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_case(iteration_id: str, set_id: str, case_id: str) -> None:
    try:
        _get_service().delete_case(case_id)
    except Exception as exc:
        raise _handle_error(exc)


# ------------------------------------------------------------- batch runs


@router.post(
    "/{iteration_id}/runs",
    status_code=status.HTTP_201_CREATED,
    response_model=SkillTestBatchResponse,
)
async def start_batch(iteration_id: str, req: StartBatchRequest) -> SkillTestBatchResponse:
    try:
        b = _get_service().start_batch(
            iteration_id,
            version_id=req.version_id,
            test_set_id=req.test_set_id,
            provider_id=req.provider_id,
            model=req.model,
            context_window=req.context_window,
            timeout_seconds=req.timeout_seconds,
        )
    except Exception as exc:
        raise _handle_error(exc)
    return SkillTestBatchResponse(**b.to_dict())


@router.get("/{iteration_id}/runs", response_model=SkillTestsListResponse)
async def list_runs(
    iteration_id: str,
    version_id: str | None = Query(default=None),
    test_set_id: str | None = Query(default=None),
    batch_id: str | None = Query(default=None),
) -> SkillTestsListResponse:
    try:
        runs = _get_service().list_runs(
            iteration_id, version_id=version_id, test_set_id=test_set_id, batch_id=batch_id
        )
    except Exception as exc:
        raise _handle_error(exc)
    items = [SkillTestSummaryResponse(**r.to_dict()) for r in reversed(runs)]
    return SkillTestsListResponse(items=items, total=len(items))


@router.get("/{iteration_id}/batches", response_model=SkillTestBatchesListResponse)
async def list_batches(iteration_id: str) -> SkillTestBatchesListResponse:
    try:
        items = [SkillTestBatchResponse(**b) for b in _get_service().list_batches(iteration_id)]
    except Exception as exc:
        raise _handle_error(exc)
    return SkillTestBatchesListResponse(items=items, total=len(items))


@router.post("/{iteration_id}/batches/{batch_id}/stop", response_model=SkillTestBatchResponse)
async def stop_batch(iteration_id: str, batch_id: str) -> SkillTestBatchResponse:
    try:
        b = _get_service().stop_batch(batch_id)
    except Exception as exc:
        raise _handle_error(exc)
    return SkillTestBatchResponse(**b.to_dict())


@router.get("/{iteration_id}/comparison", response_model=SkillIterationComparisonResponse)
async def comparison(
    iteration_id: str,
    test_set_id: str = Query(...),
    base_version_id: str | None = Query(default=None),
    target_version_id: str | None = Query(default=None),
) -> SkillIterationComparisonResponse:
    try:
        data = _get_service().comparison(
            iteration_id,
            test_set_id=test_set_id,
            base_version_id=base_version_id,
            target_version_id=target_version_id,
        )
    except Exception as exc:
        raise _handle_error(exc)
    return SkillIterationComparisonResponse(**data)