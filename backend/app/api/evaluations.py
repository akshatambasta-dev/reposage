"""Evaluation dataset listing and offline ablation runner endpoints."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from app.models.schemas import EvalRunRequest, EvalRunResult

router = APIRouter(prefix="/api/evaluations", tags=["evaluations"])


@router.get("/datasets", response_model=list[str])
def list_evaluation_datasets(request: Request) -> list[str]:
    return request.app.state.evaluation_runner.list_datasets()


@router.post("/run", response_model=EvalRunResult)
def run_evaluation(payload: EvalRunRequest, request: Request) -> EvalRunResult:
    try:
        return request.app.state.evaluation_runner.run(payload)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
