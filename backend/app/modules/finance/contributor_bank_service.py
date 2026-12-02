"""Global per-contributor NGN bank payout account service (auto-verified via Paystack).

Contributors select from the official bank directory, resolve their 10-digit NUBAN
account name via Paystack, add multiple accounts, designate exactly one active
default account, and soft-revoke old accounts without losing historical plan audit.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.identifiers import new_record_id
from app.interfaces.finance_payout import (
    BankDirectoryEntry,
    FinancePayoutAdapter,
    FinancePayoutError,
)
from app.modules.finance.crypto import (
    DestinationCryptoError,
    compute_destination_digest,
    decrypt_destination_recipient,
    encrypt_destination_recipient,
)
from app.modules.finance.errors import (
    FinanceConflictError,
    FinanceNotFoundError,
    FinancePreconditionError,
    FinanceUnavailableError,
    FinanceValidationError,
)
from app.modules.finance.models import (
    FinanceContributorBankAccount,
    FinancePayeeDestinationVersion,
    FinancePayeeProjectProfile,
)


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class ContributorBankAccountView:
    """Masked non-secret view of one contributor bank account."""

    bank_account_id: UUID
    bank_code: str
    bank_name: str
    account_name: str
    account_last4: str
    masked_label: str
    currency: str
    is_default: bool
    status: str
    created_at: datetime


def _to_view(row: FinanceContributorBankAccount) -> ContributorBankAccountView:
    return ContributorBankAccountView(
        bank_account_id=row.id,
        bank_code=row.bank_code,
        bank_name=row.bank_name,
        account_name=row.account_name,
        account_last4=row.account_last4,
        masked_label=row.masked_label,
        currency=row.currency,
        is_default=row.is_default,
        status=row.status,
        created_at=row.created_at,
    )


async def list_supported_banks(
    payout_adapter: FinancePayoutAdapter,
    *,
    currency: str = "NGN",
) -> list[BankDirectoryEntry]:
    """Return active NGN banks from the configured payout provider."""
    try:
        return await payout_adapter.list_banks(currency=currency)
    except FinancePayoutError as exc:
        raise FinanceUnavailableError("BANK_DIRECTORY_UNAVAILABLE", exc.code) from None


async def add_contributor_bank_account(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    source_instance_id: UUID,
    contributor_id: UUID,
    bank_code: str,
    account_number: str,
    set_as_default: bool,
    encryption_key: bytes,
    encryption_key_id: str,
    payout_adapter: FinancePayoutAdapter,
) -> ContributorBankAccountView:
    """Resolve NUBAN + create Paystack recipient outside DB tx, then encrypt and persist."""
    if not account_number.isascii() or not account_number.isdigit() or len(account_number) != 10:
        raise FinanceValidationError(
            "INVALID_ACCOUNT_NUMBER", "NGN NUBAN account number must be exactly 10 digits."
        )
    if not bank_code or not bank_code.isascii() or len(bank_code) > 20:
        raise FinanceValidationError("INVALID_BANK_CODE", "Valid bank_code is required.")

    # External Paystack verification & recipient creation strictly outside any DB transaction
    try:
        resolved = await payout_adapter.resolve_bank_account(
            account_number=account_number,
            bank_code=bank_code,
        )
        created = await payout_adapter.create_transfer_recipient(
            name=resolved.account_name,
            account_number=account_number,
            bank_code=bank_code,
            currency="NGN",
        )
    except FinancePayoutError as exc:
        if "unavailable" in exc.code:
            raise FinanceUnavailableError("PAYOUT_PROVIDER_UNAVAILABLE", exc.code) from None
        raise FinanceValidationError("BANK_ACCOUNT_VERIFICATION_FAILED", exc.code) from None

    # Encrypt recipient_code bound by AAD to (source_instance_id, contributor_id, contributor_id)
    try:
        encrypted = encrypt_destination_recipient(
            recipient_code=created.recipient_code,
            currency="NGN",
            source_instance_id=source_instance_id,
            project_id=contributor_id,
            payee_id=contributor_id,
            key_id=encryption_key_id,
            key=encryption_key,
        )
    except DestinationCryptoError as exc:
        raise FinanceValidationError("ENCRYPTION_FAILED", str(exc)) from exc

    fingerprint = compute_destination_digest(
        source_instance_id=source_instance_id,
        project_id=contributor_id,
        payee_id=contributor_id,
        currency="NGN",
        recipient_code=created.recipient_code,
        provider_recipient_id=created.provider_recipient_id,
        provider_integration_id=created.provider_integration_id,
    )
    masked_label = f"{created.bank_name} ****{resolved.account_number_last4}"

    # Short DB transaction: serialize per contributor via advisory lock to enforce single default
    async with session_factory() as session:
        async with session.begin():
            await session.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
                {"lock_key": f"finance_bank:{source_instance_id}:{contributor_id}"},
            )
            existing_actives = list(
                (
                    await session.scalars(
                        select(FinanceContributorBankAccount)
                        .where(
                            FinanceContributorBankAccount.source_instance_id == source_instance_id,
                            FinanceContributorBankAccount.contributor_id == contributor_id,
                            FinanceContributorBankAccount.status == "active",
                        )
                        .with_for_update()
                        .execution_options(populate_existing=True)
                    )
                ).all()
            )
            for acct in existing_actives:
                if acct.recipient_fingerprint == fingerprint:
                    raise FinanceConflictError(
                        "BANK_ACCOUNT_ALREADY_EXISTS",
                        "This bank account is already saved on your profile.",
                    )
            make_default = set_as_default or len(existing_actives) == 0
            now = _now()
            if make_default:
                for acct in existing_actives:
                    if acct.is_default:
                        acct.is_default = False
                        acct.updated_at = now
                await session.flush()

            row = FinanceContributorBankAccount(
                id=new_record_id(),
                source_instance_id=source_instance_id,
                contributor_id=contributor_id,
                currency="NGN",
                provider_key="paystack",
                bank_code=created.bank_code,
                bank_name=created.bank_name,
                account_name=created.account_name,
                account_last4=resolved.account_number_last4,
                encrypted_recipient_payload=encrypted.ciphertext,
                masked_label=masked_label,
                recipient_fingerprint=fingerprint,
                provider_recipient_id=created.provider_recipient_id,
                is_default=make_default,
                status="active",
                created_at=now,
                updated_at=now,
            )
            session.add(row)
            await session.flush()
            return _to_view(row)


async def list_contributor_bank_accounts(
    session: AsyncSession,
    *,
    source_instance_id: UUID,
    contributor_id: UUID,
    include_revoked: bool = False,
) -> list[ContributorBankAccountView]:
    """List a contributor's bank accounts (default first, newest next)."""
    stmt = select(FinanceContributorBankAccount).where(
        FinanceContributorBankAccount.source_instance_id == source_instance_id,
        FinanceContributorBankAccount.contributor_id == contributor_id,
    )
    if not include_revoked:
        stmt = stmt.where(FinanceContributorBankAccount.status == "active")
    stmt = stmt.order_by(
        FinanceContributorBankAccount.is_default.desc(),
        FinanceContributorBankAccount.created_at.desc(),
    )
    rows = list((await session.scalars(stmt)).all())
    return [_to_view(r) for r in rows]


async def set_default_contributor_bank_account(
    session: AsyncSession,
    *,
    source_instance_id: UUID,
    contributor_id: UUID,
    bank_account_id: UUID,
) -> ContributorBankAccountView:
    """Atomically switch the contributor's sole active default bank account."""
    actives = list(
        (
            await session.scalars(
                select(FinanceContributorBankAccount)
                .where(
                    FinanceContributorBankAccount.source_instance_id == source_instance_id,
                    FinanceContributorBankAccount.contributor_id == contributor_id,
                    FinanceContributorBankAccount.status == "active",
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).all()
    )
    target = next((a for a in actives if a.id == bank_account_id), None)
    if target is None:
        raise FinanceNotFoundError("BANK_ACCOUNT_NOT_FOUND")
    now = _now()
    for acct in actives:
        if acct.id != target.id and acct.is_default:
            acct.is_default = False
            acct.updated_at = now
    await session.flush()
    target.is_default = True
    target.updated_at = now
    await session.flush()
    return _to_view(target)


async def revoke_contributor_bank_account(
    session: AsyncSession,
    *,
    source_instance_id: UUID,
    contributor_id: UUID,
    bank_account_id: UUID,
) -> ContributorBankAccountView:
    """Soft-revoke a contributor's bank account, clearing default if it was active default."""
    row = await session.scalar(
        select(FinanceContributorBankAccount)
        .where(
            FinanceContributorBankAccount.id == bank_account_id,
            FinanceContributorBankAccount.source_instance_id == source_instance_id,
            FinanceContributorBankAccount.contributor_id == contributor_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise FinanceNotFoundError("BANK_ACCOUNT_NOT_FOUND")
    if row.status == "revoked":
        raise FinanceConflictError("BANK_ACCOUNT_ALREADY_REVOKED")
    now = _now()
    row.is_default = False
    row.status = "revoked"
    row.updated_at = now
    await session.flush()
    return _to_view(row)


async def get_default_contributor_bank_account(
    session: AsyncSession,
    *,
    source_instance_id: UUID,
    contributor_id: UUID,
) -> FinanceContributorBankAccount | None:
    """Return the contributor's active default bank account for settlement planning."""
    return await session.scalar(
        select(FinanceContributorBankAccount).where(
            FinanceContributorBankAccount.source_instance_id == source_instance_id,
            FinanceContributorBankAccount.contributor_id == contributor_id,
            FinanceContributorBankAccount.status == "active",
            FinanceContributorBankAccount.is_default.is_(True),
        )
    )


def decrypt_contributor_bank_recipient(
    account: FinanceContributorBankAccount,
    *,
    encryption_key: bytes,
) -> str:
    """Decrypt the Paystack recipient_code for one contributor bank account."""
    return decrypt_destination_recipient(
        ciphertext=account.encrypted_recipient_payload,
        source_instance_id=account.source_instance_id,
        project_id=account.contributor_id,
        payee_id=account.contributor_id,
        key=encryption_key,
    )


async def materialize_default_bank_destination(
    session: AsyncSession,
    *,
    source_instance_id: UUID,
    project_id: UUID,
    payee_id: UUID,
    payee_profile_id: UUID,
    contributor_id: UUID,
    encryption_key: bytes,
    encryption_key_id: str = "k1",
) -> FinancePayeeDestinationVersion | None:
    """Materialize or reuse an active project destination from the contributor's default bank."""
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
        {"lock_key": f"finance_bank:{source_instance_id}:{contributor_id}"},
    )
    profile = await session.scalar(
        select(FinancePayeeProjectProfile)
        .where(
            FinancePayeeProjectProfile.id == payee_profile_id,
            FinancePayeeProjectProfile.source_instance_id == source_instance_id,
            FinancePayeeProjectProfile.project_id == project_id,
            FinancePayeeProjectProfile.payee_id == payee_id,
        )
        .with_for_update()
    )
    if profile is None:
        raise FinanceNotFoundError("PAYEE_NOT_FOUND")

    default_bank = await get_default_contributor_bank_account(
        session,
        source_instance_id=source_instance_id,
        contributor_id=contributor_id,
    )
    if default_bank is None:
        return None

    try:
        recipient_code = decrypt_contributor_bank_recipient(default_bank, encryption_key=encryption_key)
    except DestinationCryptoError as exc:
        raise FinancePreconditionError("DESTINATION_CRYPTO_FAILED", str(exc)) from exc

    project_fingerprint = compute_destination_digest(
        source_instance_id=source_instance_id,
        project_id=project_id,
        payee_id=payee_id,
        currency=default_bank.currency,
        recipient_code=recipient_code,
        provider_recipient_id=default_bank.provider_recipient_id,
        provider_integration_id=None,
    )
    existing = await session.scalar(
        select(FinancePayeeDestinationVersion).where(
            FinancePayeeDestinationVersion.payee_profile_id == payee_profile_id,
            FinancePayeeDestinationVersion.recipient_fingerprint == project_fingerprint,
            FinancePayeeDestinationVersion.status == "active",
        )
    )
    if existing is not None:
        return existing

    try:
        encrypted = encrypt_destination_recipient(
            recipient_code=recipient_code,
            source_instance_id=source_instance_id,
            project_id=project_id,
            payee_id=payee_id,
            currency=default_bank.currency,
            key=encryption_key,
            key_id=encryption_key_id,
        )
    except DestinationCryptoError as exc:
        raise FinancePreconditionError("DESTINATION_CRYPTO_FAILED", str(exc)) from exc

    now = _now()
    prior_actives = list(
        (
            await session.scalars(
                select(FinancePayeeDestinationVersion)
                .where(
                    FinancePayeeDestinationVersion.payee_profile_id == payee_profile_id,
                    FinancePayeeDestinationVersion.status == "active",
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).all()
    )
    for prior in prior_actives:
        prior.status = "revoked"
        prior.updated_at = now
    if prior_actives:
        await session.flush()

    max_ver = await session.scalar(
        select(func.coalesce(func.max(FinancePayeeDestinationVersion.version), 0)).where(
            FinancePayeeDestinationVersion.payee_profile_id == payee_profile_id,
        )
    )
    row = FinancePayeeDestinationVersion(
        id=new_record_id(),
        source_instance_id=source_instance_id,
        project_id=project_id,
        payee_profile_id=payee_profile_id,
        version=int(max_ver or 0) + 1,
        currency=default_bank.currency,
        provider_key=default_bank.provider_key,
        encrypted_recipient_payload=encrypted.ciphertext,
        masked_label=default_bank.masked_label[:120],
        recipient_fingerprint=project_fingerprint,
        provider_recipient_code=default_bank.provider_recipient_id,
        status="active",
        created_at=now,
        updated_at=now,
    )
    session.add(row)
    await session.flush()
    return row
