from __future__ import annotations

from fastapi import Depends, FastAPI, HTTPException, status

from app.analyzer import (
    AnalyzerTimeoutError,
    AnalyzerUpstreamError,
    MessageAnalyzer,
    get_active_model,
)
from app.schemas import AnalyzeMessageRequest, HealthResponse, MessageAnalysisResponse

app = FastAPI(
    title="AI Message Intelligence",
    description=(
        "Production-ready FastAPI service that classifies incoming business messages, "
        "extracts entities, enforces safety guardrails, and recommends the next action."
    ),
    version="1.0.0",
)


def get_analyzer() -> MessageAnalyzer:
    return MessageAnalyzer()


@app.get(
    "/health",
    response_model=HealthResponse,
    summary="Health check",
    description="Returns service health status and the configured Gemini model name.",
    tags=["System"],
)
def health_check() -> HealthResponse:
    return HealthResponse(status="ok", model=get_active_model())


@app.post(
    "/analyze-message",
    response_model=MessageAnalysisResponse,
    summary="Analyze a business message",
    description=(
        "Classifies an incoming business message, extracts explicit names/dates/actions, "
        "applies uncertainty safety guardrails, and returns recommended actions and draft replies."
    ),
    responses={
        422: {"description": "Validation error on request payload"},
        502: {"description": "Upstream Gemini API error or invalid response"},
        504: {"description": "Upstream Gemini API timeout"},
    },
    tags=["Analysis"],
)
def analyze_message(
    payload: AnalyzeMessageRequest,
    analyzer: MessageAnalyzer = Depends(get_analyzer),
) -> MessageAnalysisResponse:
    if not payload.message_text.strip():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="message_text cannot be blank.",
        )

    try:
        return analyzer.analyze(payload)
    except AnalyzerTimeoutError as exc:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail=str(exc),
        ) from exc
    except AnalyzerUpstreamError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc