"""Health response schemas."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict


class HealthResponse(BaseModel):
    """Response schema for the health endpoint."""

    status: str


class ReadinessResponse(BaseModel):
    """Response schema for the bounded readiness endpoint."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["ready"] = "ready"
