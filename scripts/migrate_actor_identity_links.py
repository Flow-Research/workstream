"""Migrate Workstream actor_identity_links from Keycloak sub to Flow portable subject.

Preserves every existing actor_profile_id, role grant, task, submission, and
ContributionRecord in place. Run with --dry-run first, then --execute.
"""
from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.modules.actors.models import ActorIdentityLink


async def migrate(mapping_file: Path, *, execute: bool) -> int:
    entries = json.loads(mapping_file.read_text(encoding="utf-8"))
    if not isinstance(entries, list):
        raise ValueError("Mapping file must be a JSON array from seed-keycloak-users")

    settings = get_settings()
    engine = create_async_engine(settings.database_url)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    updated = 0
    already_migrated = 0
    unmatched = 0
    conflicts: list[dict[str, str]] = []

    try:
        async with session_factory() as session:
            for item in entries:
                old_issuer = item["old_issuer"]
                old_subject = item["old_subject"]
                new_issuer = item["new_issuer"]
                new_subject = item["new_subject"]

                row = await session.scalar(
                    select(ActorIdentityLink).where(
                        ActorIdentityLink.issuer == old_issuer,
                        ActorIdentityLink.subject == old_subject,
                    )
                )
                existing_new = await session.scalar(
                    select(ActorIdentityLink).where(
                        ActorIdentityLink.issuer == new_issuer,
                        ActorIdentityLink.subject == new_subject,
                    )
                )
                if row is not None and existing_new is not None:
                    if row.actor_profile_id != existing_new.actor_profile_id:
                        conflicts.append(
                            {
                                "old_subject": old_subject,
                                "new_subject": new_subject,
                                "old_actor_profile_id": row.actor_profile_id,
                                "existing_new_actor_profile_id": existing_new.actor_profile_id,
                            }
                        )
                        continue
                    already_migrated += 1
                    continue

                if row is None:
                    if existing_new is not None:
                        already_migrated += 1
                    else:
                        unmatched += 1
                    continue

                if execute:
                    row.issuer = new_issuer
                    row.subject = new_subject
                updated += 1

            if conflicts:
                await session.rollback()
                payload = {"error": "actor_profile_id_conflict", "conflicts": conflicts}
                print(json.dumps(payload, indent=2))
                return 1

            if execute:
                await session.commit()
    finally:
        await engine.dispose()

    mode = "EXECUTED" if execute else "DRY-RUN"
    print(
        json.dumps(
            {
                "mode": mode,
                "updated": updated,
                "already_migrated": already_migrated,
                "unmatched": unmatched,
            },
            indent=2,
        )
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mapping-file", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    return asyncio.run(migrate(args.mapping_file, execute=args.execute))


if __name__ == "__main__":
    raise SystemExit(main())
