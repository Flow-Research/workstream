"""Add global per-contributor NGN bank payout accounts with single active default.

Revision ID: 0014_contributor_bank_accounts
Revises: 0013_finance_authority
Create Date: 2026-11-30
"""

from __future__ import annotations

from alembic import op

revision = "0014_contributor_bank_accounts"
down_revision = "0013_finance_authority"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("SET LOCAL search_path = pg_catalog, public, pg_temp")
    op.execute(
        """
        CREATE TABLE public.finance_contributor_bank_accounts (
            id UUID PRIMARY KEY,
            source_instance_id UUID NOT NULL,
            contributor_id UUID NOT NULL,
            currency VARCHAR(3) NOT NULL DEFAULT 'NGN',
            provider_key VARCHAR(32) NOT NULL DEFAULT 'paystack',
            bank_code VARCHAR(20) NOT NULL,
            bank_name VARCHAR(120) NOT NULL,
            account_name VARCHAR(160) NOT NULL,
            account_last4 VARCHAR(4) NOT NULL,
            encrypted_recipient_payload TEXT NOT NULL,
            masked_label VARCHAR(160) NOT NULL,
            recipient_fingerprint VARCHAR(71) NOT NULL,
            provider_recipient_id VARCHAR(128),
            is_default BOOLEAN NOT NULL DEFAULT false,
            status VARCHAR(16) NOT NULL DEFAULT 'active',
            created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT clock_timestamp(),
            updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT clock_timestamp(),
            CONSTRAINT ck_finance_contributor_bank_accounts_id_uuid7
                CHECK ((get_byte(uuid_send(id),6)>>4)=7 and (get_byte(uuid_send(id),8)&192)=128),
            CONSTRAINT ck_finance_contributor_bank_accounts_recipient_fingerprint_sha256
                CHECK (recipient_fingerprint ~ '^sha256:[0-9a-f]{64}$'),
            CONSTRAINT ck_finance_contributor_bank_accounts_currency_ngn
                CHECK (currency = 'NGN'),
            CONSTRAINT ck_finance_contributor_bank_accounts_provider_paystack
                CHECK (provider_key = 'paystack'),
            CONSTRAINT ck_finance_contributor_bank_accounts_account_last4_digits
                CHECK (account_last4 ~ '^[0-9]{4}$'),
            CONSTRAINT ck_finance_contributor_bank_accounts_status
                CHECK (status in ('active','revoked')),
            CONSTRAINT ck_finance_contributor_bank_accounts_default_requires_active
                CHECK (not (is_default = true and status <> 'active'))
        )
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX uq_finance_contributor_default_bank
        ON public.finance_contributor_bank_accounts (source_instance_id, contributor_id)
        WHERE is_default = true AND status = 'active'
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX uq_finance_contributor_active_bank_fingerprint
        ON public.finance_contributor_bank_accounts (source_instance_id, contributor_id, recipient_fingerprint)
        WHERE status = 'active'
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX uq_finance_active_provider_recipient_global
        ON public.finance_contributor_bank_accounts (source_instance_id, provider_key, provider_recipient_id)
        WHERE status = 'active' AND provider_recipient_id IS NOT NULL
        """
    )
    op.execute(
        """
        CREATE INDEX ix_finance_contributor_banks_lookup
        ON public.finance_contributor_bank_accounts (source_instance_id, contributor_id, status)
        """
    )


def downgrade() -> None:
    raise NotImplementedError("0014_contributor_bank_accounts is forward-only")
