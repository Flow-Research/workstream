"""Top-level API router composition."""

from __future__ import annotations

from app.api.routes.guide_proposals import router as guide_proposal_router, initial_router as guide_compilation_router
from app.api.routes.guide_activation import router as guide_activation_router
from app.api.routes.post_policy import router as post_policy_router
from app.api.routes.contribution_policies import router as contribution_policy_router
from app.api.routes.contributions import router as contributions_router
from app.api.routes.reviews import router as reviews_router
from app.api.routes.contributor_reads import router as contributor_reads_router
from app.api.routes.project_guide_reads import router as project_guide_reads_router
from app.api.routes.project_work_reads import router as project_work_reads_router
from app.api.routes.project_catalogue import router as project_catalogue_router
from app.api.routes.compensation_fulfillment import router as compensation_fulfillment_router
from app.adapters.finance import create_finance_router

from fastapi import APIRouter, Depends

from app.api.deps.api_controls import enforce_read_only_api_rate_limit
from app.api.routes.auth import actors_router
from app.api.routes.health import router as health_router
from app.modules.checkers.router import router as checkers_router
from app.api.routes.artifact_submissions import router as artifact_submission_router
from app.modules.artifacts.router import router as artifacts_router
from app.api.routes.artifact_task_import_sources import router as task_import_source_router
from app.modules.authorization.router import router as authorization_router
from app.modules.projects.router import router as projects_router
from app.modules.projects.create_router import router as project_create_router
from app.modules.projects.guide_mutation_router import router as guide_mutation_router
from app.modules.projects.policy_mutation_router import router as policy_mutation_router
from app.modules.tasks.router import router as tasks_router

api_router = APIRouter()
api_router.include_router(health_router, prefix="/api/v1")
api_router.include_router(actors_router, prefix="/api/v1")
api_router.include_router(contributor_reads_router, prefix="/api/v1")
api_router.include_router(project_catalogue_router, prefix="/api/v1")
api_router.include_router(
    authorization_router,
    prefix="/api/v1",
    dependencies=[Depends(enforce_read_only_api_rate_limit)],
)
api_router.include_router(project_create_router, prefix="/api/v1")
api_router.include_router(guide_mutation_router, prefix="/api/v1")
api_router.include_router(policy_mutation_router, prefix="/api/v1")
api_router.include_router(projects_router, prefix="/api/v1")
api_router.include_router(project_guide_reads_router, prefix="/api/v1")
api_router.include_router(project_work_reads_router, prefix="/api/v1")
api_router.include_router(tasks_router, prefix="/api/v1")
api_router.include_router(checkers_router, prefix="/api/v1")
api_router.include_router(artifacts_router, prefix="/api/v1")
api_router.include_router(task_import_source_router, prefix="/api/v1")
api_router.include_router(artifact_submission_router, prefix="/api/v1")

api_router.include_router(guide_proposal_router, prefix="/api/v1")
api_router.include_router(guide_compilation_router, prefix="/api/v1")
api_router.include_router(post_policy_router, prefix="/api/v1")
api_router.include_router(contribution_policy_router, prefix="/api/v1")
api_router.include_router(contributions_router, prefix="/api/v1")
api_router.include_router(reviews_router, prefix="/api/v1")

api_router.include_router(guide_activation_router, prefix="/api/v1")
api_router.include_router(compensation_fulfillment_router, prefix="/api/v1")
api_router.include_router(create_finance_router(), prefix="/api/v1")
