"""Top-level Finance API router combining contributor, webhook, workstream, and admin surfaces."""

from __future__ import annotations

from fastapi import APIRouter

from app.modules.finance.admin_router import router as admin_router
from app.modules.finance.me_router import router as me_router
from app.modules.finance.webhook_router import router as webhook_router
from app.modules.finance.workstream_router import router as workstream_router

router = APIRouter()
router.include_router(me_router)
router.include_router(webhook_router)
router.include_router(workstream_router)
router.include_router(admin_router)
