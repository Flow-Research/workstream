"""Verify scripts/demo_sandbox.py generated rules pass real backend validation."""

from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
from uuid import uuid4

from app.interfaces.project_agents import (
    PROJECT_GUIDE_COMPILATION_AGENT_NAME,
    PROJECT_GUIDE_COMPILATION_SCHEMA_VERSION,
    ProjectGuideCompilationResult,
)
from app.modules.authorization.schemas import ProjectRoleQualificationEvidence
from app.modules.checkers.api.external import ExternalCheckerRegistrySpec


def _load_demo_sandbox():
    repo_root = Path(__file__).resolve().parents[4]
    spec = importlib.util.spec_from_file_location(
        "workstream_demo_sandbox", repo_root / "scripts" / "demo_sandbox.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_demo_sandbox_manager_authored_rules_pass_backend_validator() -> None:
    demo_sandbox = _load_demo_sandbox()
    guide_bytes = (demo_sandbox.INCIDENT_EXAMPLE_DIR / "guide.md").read_bytes()
    rules = json.loads(demo_sandbox.build_manager_authored_rules(guide_bytes).decode("utf-8"))
    assert rules["format"] == "workstream.project_guide_rules.v1"

    doc_sha = "sha256:" + hashlib.sha256(guide_bytes).hexdigest()
    source_item_id = str(uuid4())
    document_version_id = str(uuid4())
    for field in ("findings", "requirements"):
        for item in rules[field]:
            item["evidence_refs"] = [
                {
                    "source_item_id": source_item_id,
                    "document_version_id": document_version_id,
                    "sha256": doc_sha,
                    "section": "Submission format",
                }
            ]

    body = {k: v for k, v in rules.items() if k != "format"}
    body.update(
        agent_name=PROJECT_GUIDE_COMPILATION_AGENT_NAME,
        agent_version="v1",
        schema_version=PROJECT_GUIDE_COMPILATION_SCHEMA_VERSION,
    )
    validated = ProjectGuideCompilationResult.model_validate(body)
    assert [req.suggestion_id for req in validated.requirements] == [
        demo_sandbox.PRE_REQUIREMENT_ID,
        demo_sandbox.POST_REQUIREMENT_ID,
    ]


def test_demo_sandbox_qualification_and_registry_specs_pass_backend_validators() -> None:
    demo_sandbox = _load_demo_sandbox()
    ProjectRoleQualificationEvidence.model_validate(demo_sandbox._canonical_demo_qualification())
    digest = demo_sandbox.deterministic_incident_source_digest()
    for phase in ("pre", "post"):
        ExternalCheckerRegistrySpec.model_validate(
            demo_sandbox.build_incident_registry_spec(phase, digest)
        )
