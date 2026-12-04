"""Manager review over one exact immutable compilation result."""

from contextlib import asynccontextmanager
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.hashing import canonical_json_hash
from app.modules.authorization.api import (
    ActorIdentityFacts,
    AuthorizationDenied,
    AuthorizationUnavailable,
    PreparedAuthorizationInvalid,
)
from app.modules.authorization.api.guide_proposal_review import (
    GuideProposalAuthorizationFacts,
    GuideProposalAuthorizationLocator,
    GuideProposalAuthorizationPort,
    PreparedGuideProposalOperation,
)
from app.modules.projects.api.guide_compilation import ProjectGuideSetupFinalizationError
from app.modules.projects.api.guide_proposals import (
    GuideProposalError,
    GuideProposalSelection,
    GuideProposalApproval,
    GuideProposalApprovalReceipt,
    GuideProposalCorrection,
    GuideProposalCorrectionReceipt,
)
from app.modules.checkers.api.external import ExternalCheckerRegistryPort
from app.modules.model_usage.api import ModelProfileReaderPort
from app.modules.projects.api.guide_proposal_package import GuideProposalReviewPackage

from .proposal_repository import GuideProposalRepository
from .repository import GuideCompilationIntegrityError


class GuideProposalService:
    """Use caller-owned transactions and explicitly supplied request authority."""

    def __init__(
        self,
        session: AsyncSession,
        authorization: GuideProposalAuthorizationPort,
        registry: ExternalCheckerRegistryPort | None = None,
        profiles: ModelProfileReaderPort | None = None,
        *,
        cached_image_digests: frozenset[str] | None = None,
        runner_unavailable: bool = False,
    ) -> None:
        self.session = session
        self.authorization = authorization
        self.repository = GuideProposalRepository(session)
        self.registry = registry
        self.profiles = profiles
        self.cached_image_digests = cached_image_digests
        self.runner_unavailable = runner_unavailable

    async def review_package(
        self,
        selection: GuideProposalSelection,
        *,
        actor: ActorIdentityFacts,
        request_id: UUID,
    ) -> GuideProposalReviewPackage:
        """Authorize the exact complete safe response; never read a latest substitute."""
        self._require_transaction()
        locator = GuideProposalAuthorizationLocator(
            project_id=selection.project_id,
            guide_id=selection.guide_id,
            compilation_id=selection.compilation_id,
            actor_profile_id=actor.actor_profile_id,
            identity_link_id=actor.identity_link_id,
            action_id="project.guide_compilation.review_package.read",
            operation_id=uuid5(
                NAMESPACE_URL,
                f"workstream.guide-proposal-read:{actor.actor_profile_id}:{request_id}",
            ),
            request_id=request_id,
        )
        async with self._bounded_errors():
            async with self.authorization.prepare_proposal_operation(locator) as prepared:
                if not isinstance(prepared, PreparedGuideProposalOperation):
                    raise GuideProposalError("authority_unavailable")
                locked = await self.repository.lock(selection)
                package = await self.repository.package(locked)
                facts = GuideProposalAuthorizationFacts(
                    locator=locator,
                    finalization_id=locked.target.finalization_id,
                    artifact_policy_id=locked.target.artifact_policy_id,
                    setup_run_id=locked.target.setup_run_id,
                    setup_generation=locked.target.setup_generation,
                    target_digest=locked.target.digest,
                    request_digest=canonical_json_hash(selection.model_dump(mode="json")),
                    output_digest=canonical_json_hash(package.model_dump(mode="json")),
                    current_approval_operation_id=package.current_approval_operation_id,
                    current_approval_output_digest=package.current_approval_output_digest,
                )
                await prepared.authorize_read(facts)
            return package

    async def approve(
        self,
        command: GuideProposalApproval,
        *,
        actor: ActorIdentityFacts,
        request_id: UUID,
    ) -> GuideProposalApprovalReceipt:
        """Approve through the sole approval owner, without committing or invoking a model."""
        from .proposal_approval import approve_proposal

        self._require_transaction()
        if self.registry is None:
            raise GuideProposalError("proposal_unavailable")
        async with self._bounded_errors():
            return await approve_proposal(
                self.session,
                self.authorization,
                command,
                actor=actor,
                request_id=request_id,
                registry=self.registry,
                profiles=self.profiles,
                cached_image_digests=self.cached_image_digests,
                runner_unavailable=self.runner_unavailable,
            )

    def _require_transaction(self) -> None:
        if (
            not self.session.in_transaction()
            or self.session.in_nested_transaction()
            or self.session.new
            or self.session.dirty
            or self.session.deleted
        ):
            raise GuideProposalError("proposal_unavailable")

    async def request_correction(
        self,
        command: GuideProposalCorrection,
        *,
        actor: ActorIdentityFacts,
        request_id: UUID,
    ) -> GuideProposalCorrectionReceipt:
        """Allocate a successor while leaving provider execution separately authorized."""
        from .proposal_correction import request_proposal_correction

        self._require_transaction()
        async with self._bounded_errors():
            return await request_proposal_correction(
                self.session,
                self.authorization,
                command,
                actor=actor,
                request_id=request_id,
            )

    @staticmethod
    @asynccontextmanager
    async def _bounded_errors():
        try:
            yield
        except GuideProposalError:
            raise
        except AuthorizationDenied:
            raise GuideProposalError("authority_unavailable") from None
        except (AuthorizationUnavailable, PreparedAuthorizationInvalid):
            raise GuideProposalError("authorization_service_unavailable") from None
        except (
            GuideCompilationIntegrityError,
            ProjectGuideSetupFinalizationError,
            ValidationError,
            ValueError,
        ):
            raise GuideProposalError("proposal_unavailable") from None
        except SQLAlchemyError:
            raise GuideProposalError("storage_unavailable") from None
