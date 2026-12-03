from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest
from jsonschema import Draft202012Validator

from scripts import behavior_ownership as ownership


def _write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _partition(targets: list[str]) -> dict[str, object]:
    authority = {
        "schema": ownership.PARTITION_SCHEMA,
        "protected_base_commit": "a" * 40,
        "assignments": [
            {"group": ownership.group_for_target(target), "target": target}
            for target in targets
        ],
    }
    return {**authority, "authority_digest": ownership._digest(authority)}


def _mock_partition_git(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        ownership,
        "_git",
        lambda root, *arguments: "a" * 40 if arguments[0] == "rev-parse" else "",
    )
    monkeypatch.setattr(ownership, "_git_show_optional", lambda root, revision, path: None)


def test_repository_partition_is_exact_deterministic_and_digest_bound() -> None:
    value = json.loads((ownership.ROOT / ownership.PARTITION_PATH).read_text())
    mapping = ownership.validate_partition()
    assert len(mapping) == len(ownership.eligible_targets())
    assert list(mapping) == ownership.eligible_targets()
    authority = {key: value[key] for key in value if key != "authority_digest"}
    assert value["authority_digest"] == hashlib.sha256(ownership._json_bytes(authority)).hexdigest()
    assert ownership.build_partition(base_commit=value["protected_base_commit"]) == value


def test_inventory_uses_source_eligibility() -> None:
    targets = ownership.eligible_targets()
    assert targets == sorted(set(targets))
    assert "backend/scripts/behavior_source.py" in targets
    assert all(target.endswith(".py") and not target.endswith("/__init__.py") for target in targets)


@pytest.mark.parametrize(
    ("target", "group"),
    [
        ("backend/app/modules/authorization/kernel.py", "auth"),
        ("backend/app/modules/artifacts/service.py", "artifacts"),
        ("backend/app/modules/projects/service.py", "lifecycle"),
        ("backend/app/core/config.py", "shared"),
    ],
)
def test_partition_group_assignment_is_single_and_deterministic(target: str, group: str) -> None:
    assert ownership.group_for_target(target) == group


def test_module_and_callable_inventory_delegate_to_policy(tmp_path: Path) -> None:
    target = "backend/scripts/example.py"
    path = tmp_path / target
    path.parent.mkdir(parents=True)
    path.write_text("def outer():\n    def inner():\n        return 1\n    return inner()\n")
    assert ownership.module_name(target) == "scripts.example"
    assert ownership.callable_names(tmp_path, target) == [
        "scripts.example.outer",
        "scripts.example.outer.inner",
    ]
    with pytest.raises(ownership.BehaviorOwnershipError, match="ineligible_target"):
        ownership.module_name("README.md")
    with pytest.raises(ownership.BehaviorOwnershipError, match="unsafe_or_missing_target"):
        ownership.callable_names(tmp_path, "backend/scripts/missing.py")


@pytest.mark.parametrize(
    ("mutator", "error"),
    [
        (lambda value: value.update(schema="wrong"), "unsupported_partition_schema"),
        (lambda value: value.update(authority_digest="0" * 64), "partition_digest_mismatch"),
        (lambda value: value.update(assignments="wrong"), "partition_digest_mismatch"),
        (lambda value: value["assignments"].append(value["assignments"][0]), "partition_digest_mismatch"),
    ],
)
def test_partition_tampering_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mutator, error: str
) -> None:
    target = "backend/scripts/example.py"
    value = _partition([target])
    mutator(value)
    _write_json(tmp_path / ownership.PARTITION_PATH, value)
    monkeypatch.setattr(ownership, "eligible_targets", lambda root=ownership.ROOT: [target])
    _mock_partition_git(monkeypatch)
    with pytest.raises(ownership.BehaviorOwnershipError, match=error):
        ownership.validate_partition(tmp_path, trusted_revision=None)


def test_partition_rejects_duplicate_missing_wrong_group_and_relocation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = "backend/scripts/example.py"
    monkeypatch.setattr(ownership, "eligible_targets", lambda root=ownership.ROOT: [target])
    _mock_partition_git(monkeypatch)
    value = _partition([target])
    value["assignments"].append(value["assignments"][0])
    authority = {key: value[key] for key in value if key != "authority_digest"}
    value["authority_digest"] = ownership._digest(authority)
    _write_json(tmp_path / ownership.PARTITION_PATH, value)
    with pytest.raises(ownership.BehaviorOwnershipError, match="duplicate_partition_target"):
        ownership.validate_partition(tmp_path, trusted_revision=None)
    value = _partition([])
    _write_json(tmp_path / ownership.PARTITION_PATH, value)
    with pytest.raises(ownership.BehaviorOwnershipError, match="partition_target_mismatch"):
        ownership.validate_partition(tmp_path, trusted_revision=None)
    with pytest.raises(ownership.BehaviorOwnershipError, match="relocated_partition"):
        ownership.validate_partition(
            tmp_path, partition_path=tmp_path / "copy.json", trusted_revision=None
        )


def test_partition_rejects_untrusted_branch_copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = "backend/scripts/example.py"
    value = _partition([target])
    _write_json(tmp_path / ownership.PARTITION_PATH, value)
    monkeypatch.setattr(ownership, "eligible_targets", lambda root=ownership.ROOT: [target])
    monkeypatch.setattr(
        ownership,
        "_git",
        lambda root, *arguments: "a" * 40 if arguments[0] == "rev-parse" else "",
    )
    monkeypatch.setattr(
        ownership,
        "_git_show_optional",
        lambda root, revision, path: json.dumps({**value, "authority_digest": "0" * 64}),
    )
    with pytest.raises(ownership.BehaviorOwnershipError, match="invalid_trusted_partition"):
        ownership.validate_partition(tmp_path, trusted_revision="main")


def test_partition_requires_configured_trusted_revision_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CI custody cannot fall back to ancestry when trusted content is unavailable."""
    target = "backend/scripts/example.py"
    _write_json(tmp_path / ownership.PARTITION_PATH, _partition([target]))
    monkeypatch.setattr(ownership, "eligible_targets", lambda root=ownership.ROOT: [target])
    monkeypatch.setattr(
        ownership,
        "_git",
        lambda root, *arguments: "a" * 40 if arguments[0] == "rev-parse" else "",
    )
    monkeypatch.setattr(ownership, "_git_show_optional", lambda root, revision, path: None)
    with pytest.raises(ownership.BehaviorOwnershipError, match="trusted_partition_unavailable"):
        ownership.validate_partition(tmp_path, trusted_revision="origin/main")


def test_partition_accepts_only_the_approved_additive_foundation_transition(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Trusted assignments remain intact while one approved tracked target is added."""
    existing = "backend/scripts/existing.py"
    addition = "backend/scripts/authorization_boundary.py"
    trusted = _partition([existing])
    current = _partition([addition, existing])
    _write_json(tmp_path / ownership.PARTITION_PATH, current)
    monkeypatch.setattr(ownership, "AUTH_BOUNDARY_FOUNDATION_TARGETS", frozenset({addition}))
    monkeypatch.setattr(ownership, "eligible_targets", lambda root=ownership.ROOT: sorted({existing, addition}))
    monkeypatch.setattr(
        ownership,
        "_git",
        lambda root, *arguments: "a" * 40 if arguments[0] == "rev-parse" else "",
    )
    monkeypatch.setattr(
        ownership,
        "_git_show_optional",
        lambda root, revision, path: json.dumps(trusted),
    )
    assert ownership.validate_partition(tmp_path, trusted_revision="main") == {
        addition: "shared",
        existing: "shared",
    }


def test_partition_accepts_only_the_v01_migration_tool_removals() -> None:
    retained = "backend/app/core/config.py"
    removed = sorted(ownership.V01_BASELINE_REMOVED_TARGETS)
    trusted = _partition(sorted([retained, *removed]))
    current = _partition([retained])

    ownership._validate_additive_partition_transition(current, trusted)

    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(
            current,
            _partition(sorted([retained, *removed, "backend/scripts/extra.py"])),
        )


def test_partition_accepts_only_exact_02d_behavior_targets() -> None:
    """02D registers its route and public contract without wildcard authority."""
    retained = "backend/app/core/config.py"
    additions = {
        "backend/app/api/routes/artifact_submissions.py",
        "backend/app/modules/artifacts/api/submission_feedback.py",
    }
    trusted = _partition([retained])
    current = _partition(sorted({retained, *additions}))

    ownership._validate_additive_partition_transition(current, trusted)

    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(
            _partition(
                sorted({retained, *additions, "backend/app/api/routes/extra.py"})
            ),
            trusted,
        )


def test_partition_accepts_only_exact_cp04a_policy_targets() -> None:
    """CP04A adds only its reviewed policy and owner-port targets."""
    expected = frozenset(
        {
            "backend/app/modules/compensation/api/instruments.py",
            "backend/app/modules/compensation/api/policy_bindings.py",
            "backend/app/modules/compensation/policy_binding_service.py",
            "backend/app/modules/contributions/api/policies.py",
            "backend/app/modules/contributions/policy_validation.py",
            "backend/app/modules/contributions/repository.py",
            "backend/app/modules/contributions/service.py",
            "backend/app/modules/projects/api/contribution_policy.py",
            "backend/app/modules/projects/contribution_policy.py",
        }
    )
    assert ownership.ARCH_CP04A_CONTRIBUTION_POLICY_TARGETS == expected
    retained = "backend/app/core/config.py"
    trusted = _partition([retained])
    current = _partition(sorted({retained, *expected}))

    ownership._validate_additive_partition_transition(current, trusted)

    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(
            _partition(
                sorted(
                    {
                        retained,
                        *expected,
                        "backend/app/modules/contributions/extra.py",
                    }
                )
            ),
            trusted,
        )


def test_partition_rejects_reordered_trusted_assignments(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A recomputed digest cannot legitimize reordered trusted custody."""
    first = "backend/scripts/a.py"
    second = "backend/scripts/b.py"
    trusted = _partition([first, second])
    trusted["assignments"].reverse()
    authority = {key: trusted[key] for key in trusted if key != "authority_digest"}
    trusted["authority_digest"] = ownership._digest(authority)
    _write_json(tmp_path / ownership.PARTITION_PATH, _partition([first, second]))
    monkeypatch.setattr(ownership, "AUTH_BOUNDARY_FOUNDATION_TARGETS", frozenset())
    monkeypatch.setattr(ownership, "eligible_targets", lambda root=ownership.ROOT: [first, second])
    monkeypatch.setattr(
        ownership,
        "_git",
        lambda root, *arguments: "a" * 40 if arguments[0] == "rev-parse" else "",
    )
    monkeypatch.setattr(
        ownership,
        "_git_show_optional",
        lambda root, revision, path: json.dumps(trusted),
    )
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership.validate_partition(tmp_path, trusted_revision="main")


def test_partition_allows_the_module_boundary_foundation_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The reviewed general boundary validator has one exact additive slot."""
    existing = "backend/scripts/existing.py"
    addition = "backend/scripts/module_boundaries.py"
    trusted = _partition([existing])
    current = _partition([existing, addition])
    _write_json(tmp_path / ownership.PARTITION_PATH, current)
    monkeypatch.setattr(ownership, "AUTH_BOUNDARY_FOUNDATION_TARGETS", frozenset())
    monkeypatch.setattr(
        ownership, "MODULE_BOUNDARY_FOUNDATION_TARGETS", frozenset({addition})
    )
    monkeypatch.setattr(ownership, "POL_03A_CALLABLE_TARGETS", frozenset())
    monkeypatch.setattr(
        ownership, "eligible_targets", lambda root=ownership.ROOT: [existing, addition]
    )
    monkeypatch.setattr(
        ownership,
        "_git",
        lambda root, *arguments: "a" * 40 if arguments[0] == "rev-parse" else "",
    )
    monkeypatch.setattr(
        ownership,
        "_git_show_optional",
        lambda root, revision, path: json.dumps(trusted),
    )
    assert ownership.validate_partition(tmp_path, trusted_revision="main") == {
        existing: "shared",
        addition: "shared",
    }


def test_partition_allows_only_the_exact_local_pilot_helpers() -> None:
    """The local pilot adds three shared helper targets without wider custody."""
    existing = "backend/scripts/existing.py"
    expected = {
        "backend/scripts/ensure_local_minio_bucket.py",
        "backend/scripts/issue_local_flow_token.py",
        "backend/scripts/local_flow_tokens.py",
    }
    assert ownership.LOCAL_PILOT_HELPER_TARGETS == expected
    trusted = _partition([existing])
    ownership._validate_additive_partition_transition(
        _partition(sorted({existing, *expected})),
        trusted,
    )
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(
            _partition(sorted({existing, *expected, "backend/scripts/pilot_extra.py"})),
            trusted,
        )


@pytest.mark.parametrize("case", ("extra", "removal", "reassignment", "trusted_digest", "base"))
def test_partition_additive_transition_rejects_custody_drift(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: str,
) -> None:
    """The foundation transition cannot conceal any trusted-authority mutation."""
    existing = "backend/scripts/existing.py"
    addition = "backend/scripts/authorization_boundary.py"
    extra = "backend/scripts/extra.py"
    trusted = _partition([existing])
    current_targets = [addition, existing]
    approved = {addition}
    if case == "extra":
        current_targets.append(extra)
    elif case == "removal":
        current_targets.remove(existing)
    elif case == "reassignment":
        trusted["assignments"][0]["group"] = "auth"
        authority = {key: trusted[key] for key in trusted if key != "authority_digest"}
        trusted["authority_digest"] = ownership._digest(authority)
    elif case == "trusted_digest":
        trusted["authority_digest"] = "0" * 64
    elif case == "base":
        trusted["protected_base_commit"] = "b" * 40
        authority = {key: trusted[key] for key in trusted if key != "authority_digest"}
        trusted["authority_digest"] = ownership._digest(authority)
    current = _partition(sorted(current_targets))
    _write_json(tmp_path / ownership.PARTITION_PATH, current)
    monkeypatch.setattr(ownership, "AUTH_BOUNDARY_FOUNDATION_TARGETS", frozenset(approved))
    monkeypatch.setattr(ownership, "eligible_targets", lambda root=ownership.ROOT: sorted(current_targets))
    monkeypatch.setattr(
        ownership,
        "_git",
        lambda root, *arguments: "a" * 40 if arguments[0] == "rev-parse" else "",
    )
    monkeypatch.setattr(
        ownership,
        "_git_show_optional",
        lambda root, revision, path: json.dumps(trusted),
    )
    with pytest.raises(
        ownership.BehaviorOwnershipError,
        match="invalid_trusted_partition|untrusted_partition_change",
    ):
        ownership.validate_partition(tmp_path, trusted_revision="main")


def test_schema_separates_reviewed_candidate_and_structural_records() -> None:
    validator = Draft202012Validator(ownership.load_schema())
    reviewed = json.loads(
        (ownership.ROOT / ".ci/behavior-ownership/examples/reviewed.example.json").read_text()
    )
    assert not list(validator.iter_errors(reviewed))
    candidate = {
        "schema": ownership.CATALOGUE_SCHEMA,
        "behavior_id": "candidate:example",
        "status": "candidate",
        "group": "shared",
        "target": "backend/scripts/example.py",
        "callables": ["scripts.example.run"],
        "unresolved_reason": "review required",
    }
    assert not list(validator.iter_errors(candidate))
    structural = {
        "schema": ownership.CATALOGUE_SCHEMA,
        "behavior_id": "structural:example",
        "status": "structural_only",
        "group": "shared",
        "target": "backend/scripts/example.py",
        "reason": "constants only",
        "reviewed_by": ["reviewer"],
    }
    assert not list(validator.iter_errors(structural))
    structural["tests"] = ["backend/tests/test_example.py::test_value"]
    assert list(validator.iter_errors(structural))


def test_generator_is_deterministic_candidate_only(monkeypatch: pytest.MonkeyPatch) -> None:
    mapping = {
        "backend/scripts/a.py": "shared",
        "backend/scripts/b.py": "auth",
    }
    monkeypatch.setattr(ownership, "validate_partition", lambda root=ownership.ROOT, **kwargs: mapping)
    monkeypatch.setattr(ownership, "callable_names", lambda root, target: [target + ":run"])
    first = ownership.generate_candidates(group="shared")
    assert first == ownership.generate_candidates(group="shared")
    assert first["authoritative"] is False
    assert [item["target"] for item in first["candidates"]] == ["backend/scripts/a.py"]
    assert all(item["status"] == "candidate" for item in first["candidates"])
    with pytest.raises(ownership.BehaviorOwnershipError, match="invalid_group"):
        ownership.generate_candidates(group="unknown")


def test_record_semantics_reject_missing_callable_and_executable_structural(
    tmp_path: Path,
) -> None:
    target = "backend/scripts/example.py"
    path = tmp_path / target
    path.parent.mkdir(parents=True)
    path.write_text("def run():\n    return 1\n")
    reviewed = {
        "status": "reviewed",
        "target": target,
        "callables": ["scripts.example.missing"],
        "tests": ["backend/tests/test_example.py::test_run"],
        "outcomes": ["return"],
        "boundaries": [],
    }
    with pytest.raises(ownership.BehaviorOwnershipError, match="missing_catalogue_callable"):
        ownership._validate_record_semantics(tmp_path, reviewed)
    with pytest.raises(ownership.BehaviorOwnershipError, match="executable_structural_only"):
        ownership._validate_record_semantics(tmp_path, {"status": "structural_only", "target": target})


def test_structural_target_has_no_owned_tests(tmp_path: Path) -> None:
    assert ownership.run_owned_tests(
        tmp_path,
        [{"status": "candidate"}, {"status": "structural_only"}],
    ) == 0


def test_catalogue_empty_state_is_explicitly_incomplete(monkeypatch: pytest.MonkeyPatch) -> None:
    target = "backend/scripts/example.py"
    monkeypatch.setattr(
        ownership, "validate_partition", lambda root=ownership.ROOT, **kwargs: {target: "shared"}
    )
    monkeypatch.setattr(ownership, "_catalogue_files", lambda root: [])
    result = ownership.validate_catalogue()
    assert result["complete"] is False
    assert result["unresolved"] == [target]


def test_approved_foundation_target_cannot_remain_unresolved(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The additive partition path requires exact catalogue ownership evidence."""
    target = "backend/scripts/authorization_boundary.py"
    monkeypatch.setattr(
        ownership, "validate_partition", lambda root=ownership.ROOT, **kwargs: {target: "shared"}
    )
    monkeypatch.setattr(ownership, "_catalogue_files", lambda root: [])
    monkeypatch.setattr(ownership, "AUTH_BOUNDARY_FOUNDATION_TARGETS", frozenset({target}))
    with pytest.raises(
        ownership.BehaviorOwnershipError,
        match="unresolved_auth_boundary_foundation",
    ):
        ownership.validate_catalogue()


def test_pol03a_targets_are_narrow_and_keep_declarative_model_unresolved() -> None:
    """POL-03A admits only callable ownership while model metadata stays unresolved."""
    assert ownership.POL_03A_CALLABLE_TARGETS == {
        "backend/app/modules/authorization/api/project_guide_compilation.py",
        "backend/app/modules/projects/guide_compilation/contracts.py",
        "backend/app/modules/projects/guide_compilation/repository.py",
        "backend/app/modules/projects/guide_compilation/service.py",
        "backend/app/modules/projects/guide_compilation/validation.py",
    }
    assert ownership.POL_03B_REMOVED_TARGETS == {
        "backend/app/modules/projects/guide_compilation/authorization.py"
    }
    assert ownership.POL_03A_DECLARATIVE_MODEL_TARGET not in (
        ownership.POL_03A_CALLABLE_TARGETS
    )
    assert ownership.POL_04A_CALLABLE_TARGETS == {
        "backend/app/modules/projects/guide_compilation/context.py",
        "backend/app/modules/projects/guide_compilation/orchestrator.py",
    }
    assert ownership.POL_04A_PARTITION_TARGETS == {
        "backend/app/modules/projects/api/guide_compilation.py",
        *ownership.POL_04A_CALLABLE_TARGETS,
    }


def test_pol03a_partition_transition_accepts_only_declared_additions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    existing = "backend/scripts/existing.py"
    additions = sorted(
        ownership.POL_03A_CALLABLE_TARGETS
        | {ownership.POL_03A_DECLARATIVE_MODEL_TARGET}
    )
    trusted = _partition([existing])
    current = _partition(sorted([existing, *additions]))
    monkeypatch.setattr(ownership, "AUTH_BOUNDARY_FOUNDATION_TARGETS", frozenset())
    ownership._validate_additive_partition_transition(current, trusted)


def test_pol03a_partition_transition_rejects_undeclared_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    existing = "backend/scripts/existing.py"
    additions = sorted(
        ownership.POL_03A_CALLABLE_TARGETS
        | {ownership.POL_03A_DECLARATIVE_MODEL_TARGET}
    )
    trusted = _partition([existing])
    current = _partition(sorted([existing, *additions, "backend/scripts/extra.py"]))
    monkeypatch.setattr(ownership, "AUTH_BOUNDARY_FOUNDATION_TARGETS", frozenset())
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(current, trusted)


def test_changed_callable_parity_delegates_to_policy(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[object] = []

    def fake_changed(root: Path, base: str, head: str, target: str) -> list[str]:
        captured.extend([root, base, head, target])
        return ["scripts.example.run"]

    monkeypatch.setattr(ownership, "changed_callables", fake_changed)
    assert ownership.changed_callable_names(Path("/repo"), "base", "head", "target") == [
        "scripts.example.run"
    ]
    assert captured == [Path("/repo"), "base", "head", "target"]
    assert ownership.OBSERVABLE_OUTCOMES
    assert ownership.REAL_BOUNDARIES


def _catalogue_record(status: str, target: str, behavior_id: str) -> dict[str, object]:
    base: dict[str, object] = {
        "schema": ownership.CATALOGUE_SCHEMA,
        "behavior_id": behavior_id,
        "status": status,
        "group": "shared",
        "target": target,
    }
    if status == "reviewed":
        base.update(
            callables=[ownership.module_name(target) + ".run"],
            tests=["backend/tests/test_example.py::test_run"],
            outcomes=["return"],
            boundaries=[],
            reviewed_by=["reviewer"],
        )
    elif status == "candidate":
        base.update(
            callables=[ownership.module_name(target) + ".run"],
            unresolved_reason="review required",
        )
    else:
        base.update(reason="constants only", reviewed_by=["reviewer"])
    return base


def test_catalogue_validation_reports_reviewed_candidate_and_structural(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "scripts").mkdir()
    (tmp_path / ownership.SCHEMA_PATH).write_text(
        (ownership.ROOT / ownership.SCHEMA_PATH).read_text(), encoding="utf-8"
    )
    targets = [
        "backend/scripts/reviewed.py",
        "backend/scripts/candidate.py",
        "backend/scripts/structural.py",
    ]
    for target in targets[:2]:
        path = tmp_path / target
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("def run():\n    return 1\n", encoding="utf-8")
    structural = tmp_path / targets[2]
    structural.parent.mkdir(parents=True, exist_ok=True)
    structural.write_text("VALUE = 1\n", encoding="utf-8")
    test_file = tmp_path / "backend/tests/test_example.py"
    test_file.parent.mkdir(parents=True, exist_ok=True)
    test_file.write_text("def test_run():\n    pass\n", encoding="utf-8")
    for index, (status, target) in enumerate(zip(("reviewed", "candidate", "structural_only"), targets)):
        _write_json(
            tmp_path / f".ci/behavior-ownership/shared/{index}.json",
            _catalogue_record(status, target, f"behavior:{index}"),
        )
    monkeypatch.setattr(
        ownership,
        "validate_partition",
        lambda root=ownership.ROOT, **kwargs: {target: "shared" for target in targets},
    )
    monkeypatch.setattr(ownership, "_validate_remaps", lambda *args, **kwargs: None)
    monkeypatch.setattr(ownership, "_run_test_nodes", lambda *args, **kwargs: 0)
    _write_json(tmp_path / ownership.PARTITION_PATH, _partition(targets))
    result = ownership.validate_catalogue(tmp_path, group="shared")
    assert result == {
        "schema": ownership.CATALOGUE_SCHEMA,
        "group": "shared",
        "reviewed": 1,
        "candidates": 1,
        "structural_only": 1,
        "unresolved": [],
        "complete": False,
    }
    with pytest.raises(ownership.BehaviorOwnershipError, match="invalid_group"):
        ownership.validate_catalogue(tmp_path, group="wrong")


@pytest.mark.parametrize(
    ("field", "value", "error"),
    [
        ("outcomes", ["unknown"], "invalid_catalogue_outcome"),
        ("boundaries", ["mock"], "invalid_catalogue_boundary"),
        ("tests", ["not-a-node"], "invalid_catalogue_test"),
        ("callables", ["scripts.example.run", "scripts.example.run"], "duplicate_catalogue_callable"),
    ],
)
def test_reviewed_semantics_fail_closed(
    tmp_path: Path, field: str, value: object, error: str
) -> None:
    target = "backend/scripts/example.py"
    path = tmp_path / target
    path.parent.mkdir(parents=True)
    path.write_text("def run():\n    return 1\n", encoding="utf-8")
    test_file = tmp_path / "backend/tests/test_example.py"
    test_file.parent.mkdir(parents=True, exist_ok=True)
    test_file.write_text("def test_run():\n    pass\n", encoding="utf-8")
    record = _catalogue_record("reviewed", target, "behavior:example")
    record[field] = value
    with pytest.raises(ownership.BehaviorOwnershipError, match=error):
        ownership._validate_record_semantics(tmp_path, record)


def test_catalogue_rejects_schema_and_group_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "scripts").mkdir()
    (tmp_path / ownership.SCHEMA_PATH).write_text(
        (ownership.ROOT / ownership.SCHEMA_PATH).read_text(), encoding="utf-8"
    )
    target = "backend/scripts/example.py"
    path = tmp_path / target
    path.parent.mkdir(parents=True)
    path.write_text("def run():\n    return 1\n", encoding="utf-8")
    record = _catalogue_record("reviewed", target, "behavior:example")
    record["unexpected"] = True
    record_path = tmp_path / ".ci/behavior-ownership/shared/example.json"
    _write_json(record_path, record)
    monkeypatch.setattr(
        ownership, "validate_partition", lambda root=ownership.ROOT, **kwargs: {target: "shared"}
    )
    monkeypatch.setattr(ownership, "_validate_remaps", lambda *args, **kwargs: None)
    _write_json(tmp_path / ownership.PARTITION_PATH, _partition([target]))
    with pytest.raises(ownership.BehaviorOwnershipError, match="invalid_catalogue_record"):
        ownership.validate_catalogue(tmp_path)
    record.pop("unexpected")
    record["group"] = "auth"
    _write_json(record_path, record)
    with pytest.raises(ownership.BehaviorOwnershipError, match="wrong_catalogue_group"):
        ownership.validate_catalogue(tmp_path)


def test_catalogue_rejects_duplicate_identity_and_supersession(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "scripts").mkdir()
    (tmp_path / ownership.SCHEMA_PATH).write_text(
        (ownership.ROOT / ownership.SCHEMA_PATH).read_text(), encoding="utf-8"
    )
    targets = ["backend/scripts/a.py", "backend/scripts/b.py"]
    for target in targets:
        path = tmp_path / target
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("def run():\n    return 1\n", encoding="utf-8")
    test_file = tmp_path / "backend/tests/test_example.py"
    test_file.parent.mkdir(parents=True, exist_ok=True)
    test_file.write_text("def test_run():\n    pass\n", encoding="utf-8")
    records = [_catalogue_record("reviewed", target, "same:id") for target in targets]
    for index, record in enumerate(records):
        _write_json(tmp_path / f".ci/behavior-ownership/shared/{index}.json", record)
    monkeypatch.setattr(
        ownership,
        "validate_partition",
        lambda root=ownership.ROOT, **kwargs: {target: "shared" for target in targets},
    )
    monkeypatch.setattr(ownership, "_validate_remaps", lambda *args, **kwargs: None)
    monkeypatch.setattr(ownership, "_run_test_nodes", lambda *args, **kwargs: 0)
    _write_json(tmp_path / ownership.PARTITION_PATH, _partition(targets))
    with pytest.raises(ownership.BehaviorOwnershipError, match="duplicate_behavior_id"):
        ownership.validate_catalogue(tmp_path)
    for index, record in enumerate(records):
        record["behavior_id"] = f"behavior:{index}"
        record["supersedes_behavior_id"] = "protected:id"
        _write_json(tmp_path / f".ci/behavior-ownership/shared/{index}.json", record)
    with pytest.raises(ownership.BehaviorOwnershipError, match="duplicate_supersession"):
        ownership.validate_catalogue(tmp_path)


def test_catalogue_rejects_multiple_reviewed_owners_for_one_callable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "scripts").mkdir()
    (tmp_path / ownership.SCHEMA_PATH).write_text(
        (ownership.ROOT / ownership.SCHEMA_PATH).read_text(), encoding="utf-8"
    )
    target = "backend/scripts/example.py"
    path = tmp_path / target
    path.parent.mkdir(parents=True)
    path.write_text("def run():\n    return 1\n", encoding="utf-8")
    test_file = tmp_path / "backend/tests/test_example.py"
    test_file.parent.mkdir(parents=True)
    test_file.write_text("def test_run():\n    pass\n", encoding="utf-8")
    for index in range(2):
        _write_json(
            tmp_path / f".ci/behavior-ownership/shared/{index}.json",
            _catalogue_record("reviewed", target, f"behavior:{index}"),
        )
    _write_json(tmp_path / ownership.PARTITION_PATH, _partition([target]))
    monkeypatch.setattr(
        ownership,
        "validate_partition",
        lambda root=ownership.ROOT, **kwargs: {target: "shared"},
    )
    monkeypatch.setattr(ownership, "_validate_remaps", lambda *args, **kwargs: None)
    with pytest.raises(
        ownership.BehaviorOwnershipError, match="multiple_effective_callable_owners"
    ):
        ownership.validate_catalogue(tmp_path)


def test_owned_tests_runs_only_reviewed_nodes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict[str, object] = {}

    def fake_run(arguments, **kwargs):
        captured["arguments"] = arguments
        captured["kwargs"] = kwargs
        return subprocess.CompletedProcess(arguments, 7)

    monkeypatch.setattr(ownership.subprocess, "run", fake_run)
    code = ownership.run_owned_tests(
        tmp_path,
        [
            {"status": "reviewed", "tests": ["backend/tests/test_example.py::test_run"]},
            {"status": "candidate", "tests": ["backend/tests/test_example.py::test_ignored"]},
        ],
    )
    assert code == 7
    assert captured["arguments"][-1] == "tests/test_example.py::test_run"


def test_cli_inventory_generate_validate_and_errors(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(ownership, "eligible_targets", lambda root=ownership.ROOT: ["target"])
    monkeypatch.setattr(sys, "argv", ["behavior_ownership.py", "inventory"])
    assert ownership._main() == 0
    assert json.loads(capsys.readouterr().out) == ["target"]
    monkeypatch.setattr(ownership, "generate_candidates", lambda **kwargs: {"generated": kwargs})
    monkeypatch.setattr(sys, "argv", ["behavior_ownership.py", "generate", "--group", "auth"])
    assert ownership._main() == 0
    assert json.loads(capsys.readouterr().out)["generated"] == {"group": "auth"}
    monkeypatch.setattr(ownership, "validate_catalogue", lambda **kwargs: {"validated": kwargs})
    monkeypatch.setattr(ownership, "validate_partition", lambda **kwargs: {})
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "behavior_ownership.py",
            "validate",
            "--group",
            "shared",
            "--trusted-revision",
            "main",
            "--run-owned-tests",
        ],
    )
    assert ownership._main() == 0
    assert json.loads(capsys.readouterr().out)["validated"] == {
        "group": "shared",
        "trusted_revision": "main",
        "head_revision": "HEAD",
        "run_tests": True,
    }
    monkeypatch.setattr(
        ownership,
        "build_partition",
        lambda **kwargs: {"base": kwargs["base_commit"]},
    )
    monkeypatch.setattr(sys, "argv", ["behavior_ownership.py", "partition", "--base-commit", "abc"])
    assert ownership._main() == 0
    assert json.loads(capsys.readouterr().out) == {"base": "abc"}
    monkeypatch.setattr(
        ownership,
        "eligible_targets",
        lambda root=ownership.ROOT: (_ for _ in ()).throw(ownership.BehaviorOwnershipError("bad")),
    )
    monkeypatch.setattr(sys, "argv", ["behavior_ownership.py", "inventory"])
    assert ownership._main() == 2
    assert "behavior_ownership_error:bad" in capsys.readouterr().err


def _context_artifact(**overrides: object) -> dict[str, object]:
    node = "tests/test_example.py::test_run"
    authority: dict[str, object] = {
        "schema": ownership.CONTEXT_EVIDENCE_SCHEMA,
        "authoritative": False,
        "head_sha": "a" * 40,
        "lane": "context_evidence",
        "target": "backend/scripts/example.py",
        "test_module": "tests/test_example.py",
        "collection_complete": True,
        "execution_complete": True,
        "collected_nodes": [node],
        "completed_nodes": [node],
        "skipped_nodes": [],
        "deselected_nodes": [],
        "callables": [
            {
                "callable": "scripts.example.run",
                "start_line": 1,
                "end_line": 2,
                "contexts": [{"nodeid": node, "lines": [1, 2]}],
            }
        ],
        "elapsed_seconds": 1.25,
    }
    authority.update(overrides)
    return {**authority, "artifact_digest": ownership._digest(authority)}


def _prepare_context_identity(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    committed_source = "def run():\n    return 1\n"
    target = root / "backend/scripts/example.py"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(committed_source, encoding="utf-8")
    test_module = root / "backend/tests/test_example.py"
    test_module.parent.mkdir(parents=True, exist_ok=True)
    test_module.write_text("def test_run(): pass\n", encoding="utf-8")
    monkeypatch.setattr(ownership, "_tracked_at_revision", lambda *args: True)
    monkeypatch.setattr(
        ownership,
        "_git_show_optional",
        lambda root, revision, path: committed_source,
    )


def test_context_evidence_is_separate_digest_bound_candidate_input(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "context.json"
    artifact = _context_artifact()
    _write_json(path, artifact)
    monkeypatch.setattr(ownership, "_git", lambda root, *arguments: "a" * 40)
    _prepare_context_identity(tmp_path, monkeypatch)

    result = ownership.validate_context_evidence(tmp_path, path)

    assert result["authoritative"] is False
    assert result["schema"] == ownership.CONTEXT_EVIDENCE_SCHEMA
    assert result["node_count"] == 1
    assert "status" not in artifact
    assert artifact["schema"] != ownership.CATALOGUE_SCHEMA


def test_context_evidence_callable_spans_are_bound_to_committed_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "context.json"
    artifact = _context_artifact()
    _write_json(path, artifact)
    monkeypatch.setattr(ownership, "_git", lambda root, *arguments: "a" * 40)
    _prepare_context_identity(tmp_path, monkeypatch)
    (tmp_path / "backend/scripts/example.py").write_text(
        "def changed():\n    return 2\n", encoding="utf-8"
    )

    result = ownership.validate_context_evidence(tmp_path, path)

    assert result["callable_count"] == 1


@pytest.mark.parametrize(
    ("updates", "error"),
    [
        ({"head_sha": "b" * 40}, "stale_context_evidence"),
        ({"completed_nodes": []}, "incomplete_context_evidence"),
        ({"skipped_nodes": ["tests/test_example.py::test_run"]}, "weakened_context_evidence"),
        (
            {"deselected_nodes": ["tests/test_example.py::test_run"]},
            "weakened_context_evidence",
        ),
    ],
)
def test_context_evidence_rejects_stale_partial_skip_and_deselect(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    updates: dict[str, object],
    error: str,
) -> None:
    path = tmp_path / "context.json"
    _write_json(path, _context_artifact(**updates))
    monkeypatch.setattr(ownership, "_git", lambda root, *arguments: "a" * 40)
    _prepare_context_identity(tmp_path, monkeypatch)

    with pytest.raises(ownership.BehaviorOwnershipError, match=error):
        ownership.validate_context_evidence(tmp_path, path)


def test_context_evidence_rejects_missing_callable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "context.json"
    _write_json(path, _context_artifact(callables=[]))
    monkeypatch.setattr(ownership, "_git", lambda root, *arguments: "a" * 40)
    _prepare_context_identity(tmp_path, monkeypatch)

    with pytest.raises(
        ownership.BehaviorOwnershipError, match="incomplete_context_evidence"
    ):
        ownership.validate_context_evidence(tmp_path, path)


def test_context_evidence_rejects_digest_drift_and_overwrite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "context.json"
    artifact = _context_artifact()
    artifact["artifact_digest"] = "0" * 64
    _write_json(path, artifact)
    monkeypatch.setattr(ownership, "_git", lambda root, *arguments: "a" * 40)
    _prepare_context_identity(tmp_path, monkeypatch)
    with pytest.raises(ownership.BehaviorOwnershipError, match="digest_mismatch"):
        ownership.validate_context_evidence(tmp_path, path)
    with pytest.raises(ownership.BehaviorOwnershipError, match="output_exists"):
        ownership._write_exclusive(path, b"{}\n")


def test_build_context_evidence_reuses_lane_collection_and_completion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = "backend/scripts/example.py"
    target_path = tmp_path / target
    target_path.parent.mkdir(parents=True)
    target_path.write_text("def run():\n    return 1\n", encoding="utf-8")
    tests_dir = tmp_path / "backend/tests"
    tests_dir.mkdir(parents=True)
    (tests_dir / "test_example.py").write_text("def test_run(): pass\n", encoding="utf-8")
    node = "tests/test_example.py::test_run"
    monkeypatch.setattr(
        ownership,
        "_git",
        lambda root, *arguments: "a" * 40 if arguments[0] == "rev-parse" else "",
    )
    monkeypatch.setattr(
        ownership.test_lanes,
        "discover_test_modules",
        lambda *args: ("tests/test_example.py",),
    )
    monkeypatch.setattr(
        ownership.test_lanes,
        "collect_nodes",
        lambda *args, **kwargs: (0, [node], []),
    )
    monkeypatch.setattr(ownership, "_tracked_at_revision", lambda *args: True)

    def fake_run(arguments, *, cwd, env, check, timeout):
        assert env["PYTHONPATH"] == str(tmp_path / "backend")
        assert "UNRELATED_SECRET" not in env
        metadata = Path(env[ownership.test_lanes.COLLECTED_ENV]).parent
        for suffix in ("collected", "completed"):
            (metadata / f"context.{suffix}.jsonl").write_text(
                json.dumps(node) + "\n", encoding="utf-8"
            )
        (metadata / "context.skipped.jsonl").write_text("", encoding="utf-8")
        (metadata / "context.deselected.jsonl").write_text("", encoding="utf-8")
        Path(env["COVERAGE_FILE"]).write_bytes(b"coverage")
        assert "--cov-context=test" in arguments
        return subprocess.CompletedProcess(arguments, 0)

    monkeypatch.setattr(ownership.subprocess, "run", fake_run)
    monkeypatch.setattr(
        ownership,
        "_coverage_lines_by_context",
        lambda path, target_path, completed: {node: {1, 2}},
    )
    output = tmp_path / "context.json"

    artifact = ownership.build_context_evidence(
        tmp_path,
        target=target,
        test_module="tests/test_example.py",
        output=output,
    )

    assert output.stat().st_size <= ownership.CONTEXT_ARTIFACT_LIMIT_BYTES
    assert artifact["collected_nodes"] == [node]
    assert artifact["completed_nodes"] == [node]
    assert artifact["callables"][0]["contexts"] == [{"nodeid": node, "lines": [1, 2]}]

    ticks = iter((0.0, ownership.CONTEXT_RUNTIME_LIMIT_SECONDS + 1.0))
    monkeypatch.setattr(ownership.time, "monotonic", lambda: next(ticks))
    with pytest.raises(ownership.BehaviorOwnershipError, match="context_runtime_exceeded"):
        ownership.build_context_evidence(
            tmp_path,
            target=target,
            test_module="tests/test_example.py",
            output=tmp_path / "late-context.json",
        )


def test_context_output_rejects_size_and_missing_parent(tmp_path: Path) -> None:
    with pytest.raises(ownership.BehaviorOwnershipError, match="too_large"):
        ownership._write_exclusive(
            tmp_path / "large.json", b"x" * (ownership.CONTEXT_ARTIFACT_LIMIT_BYTES + 1)
        )
    with pytest.raises(ownership.BehaviorOwnershipError, match="output_parent"):
        ownership._write_exclusive(tmp_path / "missing/out.json", b"{}\n")


def test_context_identity_helpers_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    completed = subprocess.CompletedProcess(["git"], 0, stdout="", stderr="")
    monkeypatch.setattr(ownership.subprocess, "run", lambda *args, **kwargs: completed)
    assert ownership._tracked_at_revision(tmp_path, "HEAD", "backend/scripts/example.py")
    completed.returncode = 1
    assert not ownership._tracked_at_revision(
        tmp_path, "HEAD", "backend/scripts/example.py"
    )
    assert not ownership._tracked_at_revision(tmp_path, "HEAD", "../unsafe.py")
    assert ownership._context_node_is_valid(
        "tests/test_example.py::test_run", "tests/test_example.py"
    )
    assert not ownership._context_node_is_valid(
        "tests/test_other.py::test_run", "tests/test_example.py"
    )
    assert not ownership._context_target_is_valid(tmp_path, "../unsafe.py")


def test_coverage_context_reader_filters_noncompleted_and_requires_every_node(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    node = "tests/test_example.py::test_run"

    class FakeCoverageData:
        def __init__(self, *, basename: str) -> None:
            self.basename = basename
            self.contexts: list[str] | None = []

        def read(self) -> None:
            return None

        def measured_contexts(self) -> set[str]:
            return {f"{node}|run", "tests/test_other.py::test_other|run"}

        def set_query_contexts(self, contexts: list[str] | None) -> None:
            self.contexts = contexts

        def lines(self, filename: str) -> list[int]:
            assert filename.endswith("example.py")
            return [1, 2]

    monkeypatch.setattr(ownership, "CoverageData", FakeCoverageData)
    result = ownership._coverage_lines_by_context(
        tmp_path / "coverage", tmp_path / "example.py", {node}
    )
    assert result == {node: {1, 2}}
    with pytest.raises(ownership.BehaviorOwnershipError, match="missing_test_context"):
        ownership._coverage_lines_by_context(
            tmp_path / "coverage", tmp_path / "example.py", {node, "missing::node"}
        )


def test_coverage_context_reader_rejects_invalid_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class BrokenCoverageData:
        def __init__(self, *, basename: str) -> None:
            pass

        def read(self) -> None:
            raise ValueError("broken")

    monkeypatch.setattr(ownership, "CoverageData", BrokenCoverageData)
    with pytest.raises(ownership.BehaviorOwnershipError, match="invalid_context_coverage"):
        ownership._coverage_lines_by_context(
            tmp_path / "coverage", tmp_path / "example.py", {"tests/test_x.py::test_x"}
        )


@pytest.mark.parametrize(
    ("updates", "error"),
    [
        ({"schema": "wrong"}, "invalid_context_evidence_schema"),
        ({"elapsed_seconds": 121.0}, "invalid_context_elapsed"),
        ({"callables": "wrong"}, "invalid_context_callables"),
        (
            {
                "callables": [
                    {
                        "callable": "scripts.example.run",
                        "start_line": 2,
                        "end_line": 1,
                        "contexts": [],
                    }
                ]
            },
            "invalid_context_callables",
        ),
        (
            {
                "callables": [
                    {
                        "callable": "scripts.example.run",
                        "start_line": 1,
                        "end_line": 3,
                        "contexts": [],
                    }
                ]
            },
            "invalid_context_callables",
        ),
        ({"target": "../unsafe.py"}, "invalid_context_identity"),
        ({"test_module": "../unsafe.py"}, "invalid_context_identity"),
        ({"head_sha": "not-a-sha"}, "stale_context_evidence"),
        ({"collected_nodes": ["invalid node"], "completed_nodes": ["invalid node"]}, "incomplete_context_evidence"),
        ({"skipped_nodes": "wrong"}, "weakened_context_evidence"),
        (
            {
                "callables": [
                    {
                        "callable": "scripts.example.run",
                        "start_line": 1,
                        "end_line": 2,
                        "contexts": [{"nodeid": "missing::node", "lines": [3]}],
                    }
                ]
            },
            "invalid_context_callables",
        ),
    ],
)
def test_context_validator_rejects_invalid_shapes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    updates: dict[str, object],
    error: str,
) -> None:
    path = tmp_path / "context.json"
    _write_json(path, _context_artifact(**updates))
    monkeypatch.setattr(ownership, "_git", lambda root, *arguments: "a" * 40)
    _prepare_context_identity(tmp_path, monkeypatch)
    with pytest.raises(ownership.BehaviorOwnershipError, match=error):
        ownership.validate_context_evidence(tmp_path, path)


def test_context_validator_rejects_unsafe_and_unknown_shape(tmp_path: Path) -> None:
    with pytest.raises(ownership.BehaviorOwnershipError, match="unsafe_context_evidence"):
        ownership.validate_context_evidence(tmp_path, tmp_path / "missing.json")
    symlink = tmp_path / "symlink.json"
    symlink.symlink_to(tmp_path / "missing-target.json")
    with pytest.raises(ownership.BehaviorOwnershipError, match="unsafe_context_evidence"):
        ownership.validate_context_evidence(tmp_path, symlink)
    oversized = tmp_path / "oversized.json"
    with oversized.open("wb") as destination:
        destination.truncate(ownership.CONTEXT_ARTIFACT_LIMIT_BYTES + 1)
    with pytest.raises(ownership.BehaviorOwnershipError, match="too_large"):
        ownership.validate_context_evidence(tmp_path, oversized)
    path = tmp_path / "context.json"
    artifact = _context_artifact()
    artifact["unexpected"] = True
    _write_json(path, artifact)
    with pytest.raises(ownership.BehaviorOwnershipError, match="invalid_context_evidence_shape"):
        ownership.validate_context_evidence(tmp_path, path)


@pytest.mark.parametrize(
    ("case", "error"),
    [
        ("runtime", "invalid_context_runtime_limit"),
        ("target", "unsafe_or_missing_target"),
        ("module", "invalid_context_test_module"),
        ("missing_module", "missing_context_test_module"),
        ("dirty", "dirty_context_tree"),
        ("untracked", "untracked_context_input"),
        ("symlink_output", "context_output_exists_or_unsafe"),
        ("output", "context_output_exists_or_unsafe"),
        ("collection", "invalid_context_collection"),
        ("collection_timeout", "context_runtime_exceeded"),
    ],
)
def test_context_builder_fails_closed_before_execution(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: str,
    error: str,
) -> None:
    target = "backend/scripts/example.py"
    path = tmp_path / target
    path.parent.mkdir(parents=True)
    path.write_text("def run():\n    return 1\n", encoding="utf-8")
    tests = tmp_path / "backend/tests"
    tests.mkdir(parents=True)
    (tests / "test_example.py").write_text("def test_run(): pass\n", encoding="utf-8")
    output = tmp_path / "context.json"
    test_module = "../unsafe.py" if case == "module" else "tests/test_example.py"
    selected_target = "backend/scripts/missing.py" if case == "target" else target
    runtime = 0.0 if case == "runtime" else ownership.CONTEXT_RUNTIME_LIMIT_SECONDS
    monkeypatch.setattr(
        ownership,
        "_git",
        lambda root, *arguments: (
            "dirty" if arguments[0] == "status" and case == "dirty" else "a" * 40
            if arguments[0] == "rev-parse"
            else ""
        ),
    )
    monkeypatch.setattr(
        ownership.test_lanes,
        "discover_test_modules",
        lambda *args: () if case == "missing_module" else ("tests/test_example.py",),
    )
    monkeypatch.setattr(
        ownership,
        "_tracked_at_revision",
        lambda *args: case != "untracked",
    )
    def fake_collection(arguments, *, cwd, env, check, timeout=None):
        if case == "collection_timeout":
            raise subprocess.TimeoutExpired(arguments, timeout)
        if case != "collection":
            Path(env[ownership.test_lanes.COLLECTED_ENV]).write_text(
                json.dumps("tests/test_example.py::test_run") + "\n", encoding="utf-8"
            )
        Path(env[ownership.test_lanes.DESELECTED_ENV]).write_text("", encoding="utf-8")
        return subprocess.CompletedProcess(arguments, 1 if case == "collection" else 0)

    monkeypatch.setattr(ownership.subprocess, "run", fake_collection)
    if case == "output":
        output.write_text("existing", encoding="utf-8")
    if case == "symlink_output":
        output.symlink_to(tmp_path / "missing-context.json")

    with pytest.raises(ownership.BehaviorOwnershipError, match=error):
        ownership.build_context_evidence(
            tmp_path,
            target=selected_target,
            test_module=test_module,
            output=output,
            runtime_limit_seconds=runtime,
        )


@pytest.mark.parametrize(
    ("case", "error"),
    [
        ("failure", "context_test_failure"),
        ("incomplete", "incomplete_context_execution"),
        ("skipped", "weakened_context_execution"),
        ("deselected", "weakened_context_execution"),
        ("missing_coverage", "missing_context_coverage"),
        ("timeout", "context_runtime_exceeded"),
    ],
)
def test_context_builder_fails_closed_after_collection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: str,
    error: str,
) -> None:
    target = "backend/scripts/example.py"
    target_path = tmp_path / target
    target_path.parent.mkdir(parents=True)
    target_path.write_text("def run():\n    return 1\n", encoding="utf-8")
    tests = tmp_path / "backend/tests"
    tests.mkdir(parents=True)
    (tests / "test_example.py").write_text("def test_run(): pass\n", encoding="utf-8")
    node = "tests/test_example.py::test_run"
    monkeypatch.setattr(
        ownership,
        "_git",
        lambda root, *arguments: "a" * 40 if arguments[0] == "rev-parse" else "",
    )
    monkeypatch.setattr(
        ownership.test_lanes,
        "discover_test_modules",
        lambda *args: ("tests/test_example.py",),
    )
    monkeypatch.setattr(
        ownership.test_lanes,
        "collect_nodes",
        lambda *args, **kwargs: (0, [node], []),
    )
    monkeypatch.setattr(ownership, "_tracked_at_revision", lambda *args: True)
    monkeypatch.setattr(
        ownership,
        "_coverage_lines_by_context",
        lambda *args: {node: {1, 2}},
    )

    def fake_run(arguments, *, cwd, env, check, timeout):
        if case == "timeout":
            raise subprocess.TimeoutExpired(arguments, timeout)
        metadata = Path(env[ownership.test_lanes.COLLECTED_ENV]).parent
        collected = [node]
        completed = [f"{node}_other"] if case == "incomplete" else [node]
        for suffix, values in (
            ("collected", collected),
            ("completed", completed),
            ("skipped", [node] if case == "skipped" else []),
            ("deselected", [node] if case == "deselected" else []),
        ):
            (metadata / f"context.{suffix}.jsonl").write_text(
                "".join(json.dumps(value) + "\n" for value in values),
                encoding="utf-8",
            )
        if case != "missing_coverage":
            Path(env["COVERAGE_FILE"]).write_bytes(b"coverage")
        return subprocess.CompletedProcess(arguments, 1 if case == "failure" else 0)

    monkeypatch.setattr(ownership.subprocess, "run", fake_run)

    with pytest.raises(ownership.BehaviorOwnershipError, match=error):
        ownership.build_context_evidence(
            tmp_path,
            target=target,
            test_module="tests/test_example.py",
            output=tmp_path / "context.json",
        )


@pytest.mark.parametrize(
    "source",
    [
        "open('value.txt')\n",
        "if FLAG:\n    VALUE = 1\n",
        "VALUES = []\nVALUES.append(1)\n",
        "for item in VALUES:\n    VALUE = item\n",
        "raise RuntimeError('side effect')\n",
    ],
)
def test_structural_only_rejects_runtime_side_effects(tmp_path: Path, source: str) -> None:
    target = "backend/scripts/structural.py"
    path = tmp_path / target
    path.parent.mkdir(parents=True)
    path.write_text(source, encoding="utf-8")
    with pytest.raises(ownership.BehaviorOwnershipError, match="executable_structural_only"):
        ownership._validate_record_semantics(
            tmp_path, {"status": "structural_only", "target": target}
        )


def test_candidate_generator_reports_no_callable_target_as_unresolved(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = "backend/scripts/constants.py"
    monkeypatch.setattr(
        ownership,
        "validate_partition",
        lambda root=ownership.ROOT, **kwargs: {target: "shared"},
    )
    monkeypatch.setattr(ownership, "callable_names", lambda root, value: [])
    result = ownership.generate_candidates()
    assert result["candidates"] == []
    assert result["unresolved"] == [
        {"group": "shared", "target": target, "reason": "structural review required"}
    ]


def test_record_rejects_validly_shaped_missing_test_node(tmp_path: Path) -> None:
    target = "backend/scripts/example.py"
    path = tmp_path / target
    path.parent.mkdir(parents=True)
    path.write_text("def run():\n    return 1\n", encoding="utf-8")
    record = _catalogue_record("reviewed", target, "behavior:example")
    record["tests"] = ["backend/tests/test_missing.py::test_missing"]
    with pytest.raises(ownership.BehaviorOwnershipError, match="missing_catalogue_test"):
        ownership._validate_record_semantics(tmp_path, record)


def test_callable_inventory_rejects_symlink_target(tmp_path: Path) -> None:
    outside = tmp_path / "outside.py"
    outside.write_text("def leaked():\n    return 1\n", encoding="utf-8")
    target = tmp_path / "backend/scripts/example.py"
    target.parent.mkdir(parents=True)
    target.symlink_to(outside)
    with pytest.raises(ownership.BehaviorOwnershipError, match="unsafe_or_missing_target"):
        ownership.callable_names(tmp_path, "backend/scripts/example.py")


def test_partition_rejects_recomputed_group_reassignment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = "backend/scripts/example.py"
    value = _partition([target])
    value["assignments"][0]["group"] = "auth"
    authority = {key: value[key] for key in value if key != "authority_digest"}
    value["authority_digest"] = ownership._digest(authority)
    _write_json(tmp_path / ownership.PARTITION_PATH, value)
    monkeypatch.setattr(ownership, "eligible_targets", lambda root=ownership.ROOT: [target])
    _mock_partition_git(monkeypatch)
    with pytest.raises(ownership.BehaviorOwnershipError, match="partition_assignment_mismatch"):
        ownership.validate_partition(tmp_path, trusted_revision=None)


def test_partition_rejects_missing_invalid_shape_and_invalid_base(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(ownership.BehaviorOwnershipError, match="unsafe_or_missing_partition"):
        ownership.validate_partition(tmp_path, trusted_revision=None)
    _write_json(tmp_path / ownership.PARTITION_PATH, {})
    with pytest.raises(ownership.BehaviorOwnershipError, match="invalid_partition_shape"):
        ownership.validate_partition(tmp_path, trusted_revision=None)
    target = "backend/scripts/example.py"
    value = _partition([target])
    value["protected_base_commit"] = "invalid"
    authority = {key: value[key] for key in value if key != "authority_digest"}
    value["authority_digest"] = ownership._digest(authority)
    _write_json(tmp_path / ownership.PARTITION_PATH, value)
    monkeypatch.setattr(ownership, "eligible_targets", lambda root=ownership.ROOT: [target])
    with pytest.raises(ownership.BehaviorOwnershipError, match="invalid_partition_base_commit"):
        ownership.validate_partition(tmp_path, trusted_revision=None)


def _reviewed_remap(target: str, behavior_id: str, supersedes: str | None = None):
    record = {
        "status": "reviewed",
        "behavior_id": behavior_id,
        "target": target,
        "tests": ["backend/tests/test_example.py::test_run"],
        "outcomes": ["return"],
        "boundaries": [],
    }
    if supersedes is not None:
        record["supersedes_behavior_id"] = supersedes
    return record


def test_remap_requires_protected_ancestry_location_and_carried_evidence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    old = _reviewed_remap("backend/scripts/old.py", "protected:id")
    new = _reviewed_remap("backend/scripts/new.py", "new:id", "protected:id")
    monkeypatch.setattr(ownership, "_catalogue_at_revision", lambda root, revision: [old])
    monkeypatch.setattr(
        ownership,
        "_git_show_optional",
        lambda root, revision, path: "source" if path == new["target"] else None,
    )
    ownership._validate_remaps(Path("/repo"), [new], base_sha="base", head_sha="head")
    missing = dict(new, supersedes_behavior_id="missing:id")
    with pytest.raises(ownership.BehaviorOwnershipError, match="invalid_remap_ancestry"):
        ownership._validate_remaps(Path("/repo"), [missing], base_sha="base", head_sha="head")
    narrowed = dict(new, tests=[])
    with pytest.raises(ownership.BehaviorOwnershipError, match="narrowed_remap_evidence"):
        ownership._validate_remaps(Path("/repo"), [narrowed], base_sha="base", head_sha="head")
    monkeypatch.setattr(ownership, "_git_show_optional", lambda root, revision, path: "source")
    with pytest.raises(ownership.BehaviorOwnershipError, match="protected_location_still_exists"):
        ownership._validate_remaps(Path("/repo"), [new], base_sha="base", head_sha="head")


def test_remap_rejects_protected_replacement_and_multiple_owners(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    old = _reviewed_remap("backend/scripts/old.py", "protected:id")
    replacement = dict(old, tests=["backend/tests/test_example.py::test_weaker"])
    monkeypatch.setattr(ownership, "_catalogue_at_revision", lambda root, revision: [old])
    with pytest.raises(ownership.BehaviorOwnershipError, match="protected_owner_replacement"):
        ownership._validate_remaps(
            Path("/repo"), [replacement], base_sha="base", head_sha="head"
        )
    monkeypatch.setattr(ownership, "_catalogue_at_revision", lambda root, revision: [old, old])
    with pytest.raises(ownership.BehaviorOwnershipError, match="multiple_protected_owners"):
        ownership._validate_remaps(Path("/repo"), [], base_sha="base", head_sha="head")


def test_remap_requires_exactly_one_effective_owner(monkeypatch: pytest.MonkeyPatch) -> None:
    old = _reviewed_remap("backend/scripts/old.py", "protected:id")
    new = _reviewed_remap("backend/scripts/new.py", "new:id", "protected:id")
    monkeypatch.setattr(ownership, "_catalogue_at_revision", lambda root, revision: [old])
    monkeypatch.setattr(
        ownership,
        "_git_show_optional",
        lambda root, revision, path: "source" if path == new["target"] else None,
    )
    with pytest.raises(ownership.BehaviorOwnershipError, match="missing_effective_owner"):
        ownership._validate_remaps(Path("/repo"), [], base_sha="base", head_sha="head")
    with pytest.raises(ownership.BehaviorOwnershipError, match="multiple_effective_owners"):
        ownership._validate_remaps(Path("/repo"), [old, new], base_sha="base", head_sha="head")


def test_catalogue_fails_when_exact_test_collection_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = "backend/scripts/example.py"
    path = tmp_path / target
    path.parent.mkdir(parents=True)
    path.write_text("def run():\n    return 1\n", encoding="utf-8")
    test_file = tmp_path / "backend/tests/test_example.py"
    test_file.parent.mkdir(parents=True)
    test_file.write_text("def test_run():\n    pass\n", encoding="utf-8")
    (tmp_path / "scripts").mkdir()
    (tmp_path / ownership.SCHEMA_PATH).write_text(
        (ownership.ROOT / ownership.SCHEMA_PATH).read_text(), encoding="utf-8"
    )
    _write_json(
        tmp_path / ".ci/behavior-ownership/shared/example.json",
        _catalogue_record("reviewed", target, "behavior:example"),
    )
    _write_json(tmp_path / ownership.PARTITION_PATH, _partition([target]))
    monkeypatch.setattr(
        ownership,
        "validate_partition",
        lambda root=ownership.ROOT, **kwargs: {target: "shared"},
    )
    monkeypatch.setattr(ownership, "_validate_remaps", lambda *args, **kwargs: None)
    monkeypatch.setattr(ownership, "_run_test_nodes", lambda *args, **kwargs: 1)
    with pytest.raises(ownership.BehaviorOwnershipError, match="stale_catalogue_test"):
        ownership.validate_catalogue(tmp_path)


def test_low_level_invalid_inputs_fail_closed(tmp_path: Path) -> None:
    invalid = tmp_path / "invalid.json"
    invalid.write_text("not json", encoding="utf-8")
    with pytest.raises(ownership.BehaviorOwnershipError, match="bad_json"):
        ownership._read_json(invalid, "bad_json")
    with pytest.raises(
        ownership.BehaviorOwnershipError, match="unsafe_or_missing_catalogue_schema"
    ):
        ownership.load_schema(tmp_path)
    target = tmp_path / "backend/scripts/broken.py"
    target.parent.mkdir(parents=True)
    target.write_text("if:\n", encoding="utf-8")
    with pytest.raises(ownership.BehaviorOwnershipError, match="invalid_target_syntax"):
        ownership._is_strictly_structural(tmp_path, "backend/scripts/broken.py")


def test_candidate_supersession_and_invalid_group_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = "backend/scripts/example.py"
    path = tmp_path / target
    path.parent.mkdir(parents=True)
    path.write_text("def run():\n    return 1\n", encoding="utf-8")
    record = _catalogue_record("candidate", target, "candidate:id")
    record["supersedes_behavior_id"] = "protected:id"
    with pytest.raises(ownership.BehaviorOwnershipError, match="invalid_non_reviewed_supersession"):
        ownership._validate_record_semantics(tmp_path, record)
    monkeypatch.setattr(ownership, "validate_partition", lambda root=ownership.ROOT: {})
    with pytest.raises(ownership.BehaviorOwnershipError, match="invalid_group"):
        ownership.generate_candidates(group="wrong")


def test_structural_supersession_fails_with_typed_error(tmp_path: Path) -> None:
    target = "backend/scripts/constants.py"
    path = tmp_path / target
    path.parent.mkdir(parents=True)
    path.write_text("VALUE = 1\n", encoding="utf-8")
    record = _catalogue_record("structural_only", target, "structural:id")
    record["supersedes_behavior_id"] = "protected:id"
    with pytest.raises(
        ownership.BehaviorOwnershipError, match="invalid_non_reviewed_supersession"
    ):
        ownership._validate_record_semantics(tmp_path, record)


def test_catalogue_record_must_reside_in_declared_group(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "scripts").mkdir()
    (tmp_path / ownership.SCHEMA_PATH).write_text(
        (ownership.ROOT / ownership.SCHEMA_PATH).read_text(), encoding="utf-8"
    )
    target = "backend/scripts/example.py"
    path = tmp_path / target
    path.parent.mkdir(parents=True)
    path.write_text("def run():\n    return 1\n", encoding="utf-8")
    test_file = tmp_path / "backend/tests/test_example.py"
    test_file.parent.mkdir(parents=True)
    test_file.write_text("def test_run():\n    pass\n", encoding="utf-8")
    _write_json(
        tmp_path / ".ci/behavior-ownership/auth/misplaced.json",
        _catalogue_record("reviewed", target, "behavior:example"),
    )
    _write_json(tmp_path / ownership.PARTITION_PATH, _partition([target]))
    monkeypatch.setattr(
        ownership,
        "validate_partition",
        lambda root=ownership.ROOT, **kwargs: {target: "shared"},
    )
    with pytest.raises(ownership.BehaviorOwnershipError, match="misplaced_catalogue_record"):
        ownership.validate_catalogue(tmp_path)


def test_remap_rejects_missing_new_location(monkeypatch: pytest.MonkeyPatch) -> None:
    old = _reviewed_remap("backend/scripts/old.py", "protected:id")
    new = _reviewed_remap("backend/scripts/new.py", "new:id", "protected:id")
    monkeypatch.setattr(ownership, "_catalogue_at_revision", lambda root, revision: [old])
    monkeypatch.setattr(ownership, "_git_show_optional", lambda root, revision, path: None)
    with pytest.raises(ownership.BehaviorOwnershipError, match="missing_remap_location"):
        ownership._validate_remaps(Path("/repo"), [new], base_sha="base", head_sha="head")


def test_collect_only_runner_adds_collection_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: list[str] = []

    def fake_run(arguments, **kwargs):
        captured.extend(arguments)
        return subprocess.CompletedProcess(arguments, 0)

    monkeypatch.setattr(ownership.subprocess, "run", fake_run)
    assert ownership._run_test_nodes(
        tmp_path,
        [{"status": "reviewed", "tests": ["backend/tests/test_example.py::test_run"]}],
        collect_only=True,
    ) == 0
    assert "--collect-only" in captured


def test_finalization_partition_additions_are_exact_and_cannot_authorize_neighbors():
    expected = {
        "backend/app/modules/authorization/api/project_setup_finalization.py",
        "backend/app/modules/projects/guide_compilation/custody_payloads.py",
        "backend/app/modules/projects/guide_compilation/finalization.py",
        "backend/app/modules/projects/guide_compilation/finalization_payloads.py",
        "backend/app/modules/projects/api/setup_identity.py",
    }
    assert ownership.POL_04A2_CALLABLE_TARGETS == expected
    trusted = _partition([])
    ownership._validate_additive_partition_transition(_partition(sorted(expected)), trusted)
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(
            _partition(sorted(expected | {"backend/app/modules/projects/guide_compilation/live_finalization.py"})), trusted
        )


def test_partition_accepts_only_exact_task_project_authority_targets() -> None:
    """TASK authority registration cannot admit an unrelated neighboring owner."""
    expected = frozenset({
        "backend/app/modules/authorization/domain/task_authority.py",
        "backend/app/modules/authorization/task_authorization.py",
        "backend/app/modules/tasks/api/authorization.py",
        "backend/app/modules/tasks/api/transition_audit.py",
        "backend/app/modules/tasks/authorized_commands.py",
    })
    assert ownership.TASK_PROJECT_AUTHORITY_TARGETS == expected
    retained = "backend/app/core/config.py"
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(
        _partition(sorted({retained, *expected})), trusted
    )
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(
            _partition(sorted({retained, *expected, "backend/app/modules/tasks/extra.py"})),
            trusted,
        )


def test_partition_accepts_only_exact_project_catalogue_targets() -> None:
    expected = frozenset({
        "backend/app/api/deps/project_catalogue.py",
        "backend/app/api/routes/project_catalogue.py",
        "backend/app/modules/authorization/api/project_catalogue.py",
        "backend/app/modules/authorization/domain/project_catalogue.py",
        "backend/app/modules/authorization/project_catalogue.py",
    })
    assert ownership.PROJECT_CATALOGUE_TARGETS == expected
    retained = "backend/app/core/config.py"
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(
        _partition(sorted({retained, *expected})), trusted
    )
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(
            _partition(sorted({retained, *expected, "backend/app/api/routes/project_catalogue_admin.py"})),
            trusted,
        )


def test_partition_accepts_only_exact_cp05_authorization_targets() -> None:
    """CP05 registers five named targets without admitting another AUTH owner."""
    expected = frozenset({
        "backend/app/adapters/auth/contribution_policies.py",
        "backend/app/modules/authorization/contribution_policy_authorization.py",
        "backend/app/modules/authorization/domain/action_groups.py",
        "backend/app/modules/authorization/domain/contribution_policies.py",
        "backend/app/modules/authorization/domain/prepared_contribution_policies.py",
    })
    assert ownership.ARCH_CP05_POLICY_AUTH_TARGETS == expected
    retained = "backend/app/core/config.py"
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(_partition(sorted({retained, *expected})), trusted)
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(
            _partition(sorted({retained, *expected, "backend/app/modules/authorization/extra.py"})), trusted
        )


def test_partition_accepts_only_exact_automatic_request_target() -> None:
    """The request resolver addition cannot authorize adjacent lifecycle owners."""
    expected = {"backend/app/modules/projects/guide_compilation/automatic_request.py"}
    assert ownership.POL_04B1_PARTITION_TARGETS == expected
    retained = "backend/app/core/config.py"
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(
        _partition(sorted({retained, *expected})), trusted
    )
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(
            _partition(sorted({retained, *expected, "backend/app/modules/projects/guide_compilation/live_request.py"})), trusted
        )


def test_partition_accepts_only_exact_unified_cutover_replacement():
    expected = {
        'backend/app/adapters/project_agents/openai_workspace.py',
        'backend/app/adapters/project_agents/provider_resilience.py',
        'backend/app/core/project_guide_instructions.py',
        'backend/app/modules/projects/api/guide_documents.py',
        'backend/app/modules/projects/api/task_examples.py',
        'backend/app/modules/authorization/domain/guide_mutations.py',
        'backend/app/modules/authorization/domain/prepared_guide_mutations.py',
    'backend/app/modules/projects/guide_compilation/document_scope.py',
        'backend/app/interfaces/project_guide_runtime.py',
        'backend/app/modules/artifacts/guide_document_access.py',
        'backend/app/modules/artifacts/guide_documents.py',
        'backend/app/modules/checkers/api/pre_submit_catalogue.py',
        'backend/app/modules/projects/guide_compilation/diagnostics.py',
        'backend/app/modules/projects/guide_compilation/live.py',
        'backend/app/modules/projects/guide_compilation/runtime_resources.py',
        'backend/app/modules/projects/guide_compilation/source_state.py',
        'backend/scripts/guide_compilation_e2e.py',
    }
    removed = {
        'backend/app/modules/artifacts/guide_bindings.py',
        'backend/app/modules/artifacts/guide_docx.py',
        'backend/app/modules/artifacts/guide_extraction.py',
        'backend/app/modules/artifacts/guide_extraction_service.py',
        'backend/app/modules/artifacts/guide_extraction_worker.py',
        'backend/app/modules/artifacts/guide_images.py',
        'backend/app/modules/artifacts/guide_materialization.py',
        'backend/app/modules/artifacts/guide_ooxml.py',
        'backend/app/modules/artifacts/guide_pdf.py',
        'backend/app/modules/artifacts/guide_pptx.py',
        'backend/app/modules/artifacts/guide_setup.py',
        'backend/app/modules/artifacts/guide_sufficiency_material.py',
        'backend/app/modules/artifacts/guide_xlsx.py',
        'backend/scripts/check_guide_extractor_dependencies.py',
        'backend/scripts/week2_api_e2e.py',
    }
    assert ownership.POL_04B_PARTITION_TARGETS == expected
    assert ownership.POL_04B_REMOVED_TARGETS == removed
    retained = "backend/app/core/config.py"
    trusted = _partition(sorted({retained, *removed}))
    current = _partition(sorted({retained, *expected}))
    ownership._validate_additive_partition_transition(current, trusted)
    for invalid in [
        _partition(sorted(expected)),
        _partition(sorted({retained, *expected, "backend/app/modules/projects/extra.py"})),
    ]:
        with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
            ownership._validate_additive_partition_transition(invalid, trusted)


def test_partition_accepts_only_exact_external_api_drill_target() -> None:
    """Drill enrollment preserves closed target admission for neighboring scripts."""
    expected = {
        "backend/scripts/guide_document_api_drill.py",
        "backend/scripts/external_api_drill.py",
        "backend/scripts/admin_api_drill.py",
        "backend/scripts/admin_guard_probe.py",
    }
    assert ownership.API_DRILL_PARTITION_TARGETS == expected
    for target in expected:
        assert ownership.group_for_target(target) == "shared"
    retained = "backend/app/core/config.py"
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(
        _partition(sorted({retained, *expected})), trusted
    )
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(
            _partition(sorted({retained, *expected, "backend/scripts/extra_api_drill.py"})),
            trusted,
        )


def test_partition_accepts_only_exact_guide_document_lookup_target() -> None:
    expected = {"backend/app/modules/projects/document_upload.py"}
    assert ownership.POL_04B2_PARTITION_TARGETS == expected
    assert ownership.group_for_target(next(iter(expected))) == "lifecycle"
    retained = "backend/app/core/config.py"
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(
        _partition(sorted({retained, *expected})), trusted,
    )
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(
            _partition(sorted({retained, *expected, "backend/app/modules/projects/unregistered_upload.py"})),
            trusted,
        )


def test_partition_accepts_only_exact_auth12f4_targets() -> None:
    expected = {
        'backend/app/modules/authorization/domain/guide_manager_resources.py',
        'backend/app/modules/authorization/domain/guide_proposals.py',
        'backend/app/modules/authorization/domain/prepared_submission_policy.py',
        'backend/app/modules/authorization/guide_proposal_authorization.py',
        'backend/app/modules/authorization/prepared_proposal_replay.py',
    }
    assert ownership.AUTH_12F4_PARTITION_TARGETS == expected
    retained = "backend/app/core/config.py"
    trusted = _partition([retained])
    current = _partition(sorted({retained, *expected}))
    ownership._validate_additive_partition_transition(current, trusted)
    wrong_owner = _partition(sorted({retained, *expected}))
    next(item for item in wrong_owner["assignments"] if item["target"] == retained)["group"] = "lifecycle"
    for invalid in (
        _partition(sorted(expected)),
        _partition(sorted({retained, *expected, "backend/app/modules/authorization/extra.py"})),
        wrong_owner,
    ):
        with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
            ownership._validate_additive_partition_transition(invalid, trusted)


def test_partition_accepts_only_exact_auth12g_targets() -> None:
    expected = {
        'backend/app/modules/authorization/domain/post_policy.py',
        'backend/app/modules/authorization/post_policy_authorization.py',
    }
    assert ownership.AUTH_12G_PARTITION_TARGETS == expected
    retained = "backend/app/core/config.py"
    trusted = _partition([retained])
    current = _partition(sorted({retained, *expected}))
    ownership._validate_additive_partition_transition(current, trusted)
    wrong_owner = _partition(sorted({retained, *expected}))
    next(item for item in wrong_owner["assignments"] if item["target"] == retained)["group"] = "lifecycle"
    for invalid in (
        _partition(sorted(expected)),
        _partition(sorted({retained, *expected, "backend/app/modules/authorization/extra.py"})),
        wrong_owner,
    ):
        with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
            ownership._validate_additive_partition_transition(invalid, trusted)


def test_partition_accepts_only_exact_pre_submit_attempt_owner_addition() -> None:
    retained = "backend/app/core/config.py"
    attempt = "backend/app/modules/artifacts/pre_submit_attempts.py"
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(
        _partition(sorted([retained, attempt])), trusted,
    )
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(
            _partition(sorted([retained, attempt, "backend/app/modules/artifacts/other.py"])),
            trusted,
        )


def test_partition_accepts_only_exact_cp06_selected_policy_targets() -> None:
    """CP06 registers its three owners without admitting an adjacent module."""
    expected = frozenset({
        "backend/app/modules/contributions/api/validation.py",
        "backend/app/modules/contributions/policy_eligibility.py",
        "backend/app/modules/contributions/selected_policy_validation.py",
    })
    assert ownership.ARCH_CP06_SELECTED_POLICY_TARGETS == expected
    retained = "backend/app/core/config.py"
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(
        _partition(sorted({retained, *expected})), trusted
    )
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(
            _partition(sorted({retained, *expected, "backend/app/modules/contributions/extra.py"})),
            trusted,
        )



def test_partition_accepts_only_exact_cp07_guide_activation_targets() -> None:
    """Register four activation owners without admitting an adjacent module."""
    expected = frozenset({
        "backend/app/adapters/projects/contribution_validation.py",
        "backend/app/modules/projects/api/guide_activation.py",
        "backend/app/modules/projects/guide_activation/custody.py",
        "backend/app/modules/projects/guide_activation/service.py",
    })
    assert ownership.ARCH_CP07_GUIDE_ACTIVATION_TARGETS == expected
    retained = "backend/app/core/config.py"
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(
        _partition(sorted({retained, *expected})), trusted
    )
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(
            _partition(sorted({retained, *expected, "backend/app/modules/projects/guide_activation/extra.py"})),
            trusted,
        )


def test_partition_accepts_only_exact_auth12h_activation_targets() -> None:
    expected = {
        "backend/app/modules/authorization/domain/guide_activation.py",
        "backend/app/modules/authorization/guide_activation_authorization.py",
    }
    assert ownership.AUTH_12H_PARTITION_TARGETS == expected
    retained = "backend/app/modules/authorization/api/facts.py"
    ownership._validate_additive_partition_transition(_partition(sorted({retained, *expected})), _partition([retained]))
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(
            _partition(sorted({retained, *expected, "backend/app/modules/authorization/domain/activation_extra.py"})),
            _partition([retained]),
        )


def test_arch03a_partition_transition_accepts_only_exact_policy_lineage_relocation():
    old = "backend/app/modules/projects/policy_lineage.py"
    new = "backend/app/modules/projects/api/policy_lineage.py"
    for before, after in (([old], [old]), ([old], [new]), ([new], [new])):
        ownership._validate_additive_partition_transition(_partition(after), _partition(before))
    for before, after in (
        ([old], sorted([old, new])), ([old], []), ([new], [old]),
        ([], [new]), ([new], []), (sorted([old, new]), [new]),
        ([old], sorted([new, "backend/scripts/unapproved_owner.py"])),
    ):
        with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
            ownership._validate_additive_partition_transition(_partition(after), _partition(before))


def test_pilot04_partition_allows_only_the_selected_flow_and_retired_catalogues() -> None:
    """The selected checker cutover admits its exact owners and retirements."""
    retained = "backend/app/core/config.py"
    retired = ownership.PILOT_04_RETIRED_CATALOGUE_TARGETS
    trusted = _partition(sorted({retained, *retired}))
    selected = ownership.PILOT_04_SELECTED_FLOW_TARGETS
    assert retired.isdisjoint(selected)
    ownership._validate_additive_partition_transition(
        _partition(sorted({retained, *selected})), trusted
    )
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(
            _partition(sorted(selected)), trusted
        )
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(
            _partition(sorted({*selected, "backend/app/modules/checkers/unreviewed.py"})),
            trusted,
        )


def test_command_replay_partition_addition_does_not_authorize_neighbors() -> None:
    """Admit the exact replay owner without opening adjacent unreviewed paths."""
    retained = "backend/app/core/config.py"
    target = "backend/app/modules/tasks/command_replay.py"
    trusted = _partition([retained])
    assert ownership.TASK_COMMAND_REPLAY_TARGETS == {target}
    ownership._validate_additive_partition_transition(_partition(sorted([retained, target])), trusted)
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(
            _partition(sorted([retained, target, "backend/app/modules/tasks/unreviewed.py"])), trusted,
        )


@pytest.mark.parametrize("target", [
    "backend/app/modules/tasks/api/ready_queue.py",
    "backend/app/modules/tasks/api/management_queue.py",
    "backend/app/modules/tasks/api/task_detail.py",
    "backend/app/modules/tasks/api/audit_evidence.py",
])
def test_task_read_partition_additions_do_not_authorize_neighbors(target: str) -> None:
    """Only the explicit task read APIs may extend the trusted target set."""
    retained = "backend/app/core/config.py"
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(_partition(sorted([retained, target])), trusted)
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(
            _partition(sorted([retained, target, "backend/app/modules/tasks/api/unreviewed.py"])), trusted,
        )


def test_outbox_contract_partition_transition_is_exact():
    """Only the public contract addition and obsolete alias removal are admitted."""
    retained = "backend/app/core/config.py"
    removed = "backend/app/modules/actors/service_identities.py"
    added = "backend/app/modules/authorization/api/outbox_dispatch.py"
    trusted = _partition(sorted([retained, removed]))
    ownership._validate_additive_partition_transition(_partition(sorted([retained, added])), trusted)
    for targets in ([added], [retained, added, "backend/app/modules/authorization/api/unreviewed.py"]):
        with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
            ownership._validate_additive_partition_transition(_partition(sorted(targets)), trusted)


def test_outbox_delivery_partition_additions_are_exact():
    """Only four eligible delivery files are added; existing owners stay unchanged."""
    retained = "backend/app/core/config.py"
    targets = {
        "backend/app/modules/outbox/api.py",
        "backend/app/modules/outbox/registry.py", "backend/app/modules/outbox/delivery.py",
        "backend/app/modules/outbox/delivery_repository.py",
    }
    assert ownership.CON_02B_DELIVERY_TARGETS == targets
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(_partition(sorted([retained, *targets])), trusted)
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(
            _partition(sorted([retained, *targets, "backend/app/modules/outbox/unreviewed.py"])), trusted,
        )


def test_outbox_authority_partition_additions_are_exact():
    retained = "backend/app/core/config.py"
    targets = {
        "backend/app/modules/authorization/domain/outbox_dispatch.py",
        "backend/app/modules/authorization/outbox_dispatch_authorization.py",
        "backend/app/workers/outbox.py",
    }
    assert ownership.AUTH_OUTBOX_02_TARGETS == targets
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(_partition(sorted([retained, *targets])), trusted)
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(
            _partition(sorted([retained, *targets, "backend/app/workers/another_dispatcher.py"])), trusted,
        )


def test_assignment_invalidation_partition_additions_are_exact():
    retained = "backend/app/core/config.py"
    targets = {
        "backend/app/modules/audit/api.py", "backend/app/modules/audit/invalidation.py",
        "backend/app/modules/tasks/api/assignment_invalidation.py",
        "backend/app/modules/tasks/assignment_invalidation.py",
    }
    assert ownership.ARCH_03B9_TARGETS == targets
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(_partition(sorted([retained, *targets])), trusted)
    for neighbor in ("backend/app/modules/tasks/another_reconciler.py", "backend/app/modules/audit/unreviewed.py"):
        with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
            ownership._validate_additive_partition_transition(
                _partition(sorted([retained, *targets, neighbor])), trusted,
            )


def test_assignment_authority_partition_additions_are_exact():
    targets = {
        "backend/app/modules/authorization/domain/assignment_invalidation.py",
        "backend/app/modules/authorization/assignment_invalidation_authorization.py",
    }
    assert ownership.ARCH_03C1_TARGETS == targets
    retained = "backend/app/core/config.py"
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(_partition(sorted([retained, *targets])), trusted)
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(
            _partition(sorted([retained, *targets, "backend/app/modules/authorization/another_reconciler.py"])), trusted,
        )


def test_assignment_publication_partition_changes_are_exact():
    targets = {
        "backend/app/adapters/auth/assignment_invalidation_publication.py",
        "backend/app/modules/authorization/api/assignment_invalidation.py",
        "backend/app/workers/outbox_topology.py",
    }
    removed = "backend/app/modules/outbox/schemas.py"
    retained = "backend/app/modules/outbox/api.py"
    assert ownership.ARCH_03C2_TARGETS == targets
    assert ownership.ARCH_03C2_REMOVED_TARGETS == {removed}
    trusted = _partition(sorted([retained, removed]))
    ownership._validate_additive_partition_transition(_partition(sorted([retained, *targets])), trusted)
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(
            _partition(sorted([retained, *targets, "backend/app/workers/extra_dispatcher.py"])), trusted,
        )
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(_partition(sorted(targets)), trusted)


def test_public_policy_partition_additions_are_exact():
    targets = {
        "backend/app/api/deps/contribution_policies.py",
        "backend/app/api/routes/contribution_policies.py",
        "backend/app/modules/contributions/api/policy_http.py",
    }
    assert ownership.ARCH_CP05A_PUBLIC_POLICY_TARGETS == targets
    retained = "backend/app/core/config.py"
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(_partition(sorted([retained, *targets])), trusted)
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(
            _partition(sorted([retained, *targets, "backend/app/api/routes/extra_policy.py"])), trusted,
        )
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(_partition(sorted(targets)), trusted)


def test_public_task_queue_partition_additions_are_exact():
    targets = {
        "backend/app/modules/authorization/api/task_queues.py",
        "backend/app/modules/authorization/domain/project_reads.py",
        "backend/app/modules/authorization/domain/task_queues.py",
        "backend/app/modules/authorization/task_queue_read.py",
        "backend/app/modules/tasks/queue_router.py",
    }
    assert ownership.ARCH_03C4_TARGETS == targets
    retained = "backend/app/core/config.py"
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(_partition(sorted([retained, *targets])), trusted)
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(
            _partition(sorted([retained, *targets, "backend/app/modules/tasks/another_queue.py"])), trusted,
        )


def test_public_activation_partition_additions_are_exact():
    targets = {
        "backend/app/api/deps/guide_activation.py",
        "backend/app/api/routes/guide_activation.py",
        "backend/app/modules/projects/api/guide_activation_context.py",
        "backend/app/modules/contributions/api/published_selection.py",
    }
    assert ownership.AUTH_18_PUBLIC_ACTIVATION_TARGETS == targets
    retained = "backend/app/core/config.py"
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(_partition(sorted([retained, *targets])), trusted)
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(
            _partition(sorted([retained, *targets, "backend/app/api/routes/extra_activation.py"])), trusted,
        )
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(_partition(sorted(targets)), trusted)


def test_approved_guide_intake_removal_is_exact():
    removed = "backend/app/modules/tasks/pre_submit_context.py"
    retained = "backend/app/modules/tasks/repository.py"
    assert ownership.ARCH_03D_REMOVED_TARGETS == {removed}
    trusted = _partition(sorted([retained, removed]))
    ownership._validate_additive_partition_transition(_partition([retained]), trusted)
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(_partition([]), trusted)


def test_post_submit_materialization_partition_additions_are_exact():
    targets = {
        "backend/app/modules/checkers/api/materialization.py",
        "backend/app/modules/artifacts/post_submit_materialization.py",
        "backend/app/modules/artifacts/post_submit_selection.py",
        "backend/app/modules/tasks/api/submitted_bundle.py",
        "backend/app/modules/tasks/submitted_bundle.py",
    }
    assert ownership.ARCH_04B_MATERIALIZATION_TARGETS == targets
    assert ownership.ARCH_04B_SEAM_REMOVED_TARGETS == {
        "backend/app/modules/artifacts/api/submission_materialization.py"
    }
    retained = "backend/app/core/config.py"
    retired = "backend/app/modules/artifacts/api/submission_materialization.py"
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(_partition(sorted([retained, *targets])), trusted)
    prior_targets = (targets - {"backend/app/modules/checkers/api/materialization.py"}) | {
        retired
    }
    ownership._validate_additive_partition_transition(
        _partition(sorted([retained, *targets])),
        _partition(sorted([retained, *prior_targets])),
    )
    for forbidden in ("backend/app/modules/artifacts/download.py", "backend/app/modules/tasks/other_material.py"):
        with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
            ownership._validate_additive_partition_transition(_partition(sorted([retained, *targets, forbidden])), trusted)
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(_partition(sorted(targets)), trusted)


def test_checker_output_partition_additions_are_exact():
    targets = {
        "backend/app/modules/artifacts/checker_outputs.py",
        "backend/app/modules/artifacts/checker_output_custody.py",
        "backend/app/modules/artifacts/checker_output_bindings.py",
        "backend/app/modules/checkers/api/output_custody.py",
    }
    assert ownership.ARCH_04B2_OUTPUT_TARGETS == targets
    retained = "backend/app/core/config.py"
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(_partition(sorted([retained, *targets])), trusted)
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(
            _partition(sorted([retained, *targets, "backend/app/modules/artifacts/arbitrary_output.py"])), trusted)
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(_partition(sorted(targets)), trusted)


def test_post_submit_authority_partition_replacement_is_exact() -> None:
    """Retire the unavailable participant and register only the three AUTH owners."""
    retained = "backend/app/core/config.py"
    old = "backend/app/modules/checkers/execution_authority.py"
    additions = {
        "backend/app/modules/authorization/domain/post_submit.py",
        "backend/app/modules/authorization/post_submit_authorization.py",
        "backend/app/modules/authorization/prepared_post_submit_replay.py",
    }
    trusted = _partition(sorted({retained, old}))
    current = _partition(sorted({retained, *additions}))
    ownership._validate_additive_partition_transition(current, trusted)
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(
            _partition(sorted({retained, *additions, "backend/app/modules/authorization/extra.py"})), trusted,
        )
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(_partition(sorted(additions)), trusted)


def test_routing_source_registration_rejects_adjacent_runtime_targets():
    expected = {
        "backend/app/modules/tasks/api/accepted_effects.py",
        "backend/app/modules/tasks/api/post_submit_routing.py",
        "backend/app/modules/tasks/post_submit_routing/models.py",
    }
    assert ownership.ARCH_04E1A_SOURCE_TARGETS == expected
    retained = "backend/app/core/config.py"
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(
        _partition(sorted({retained, *expected})), trusted
    )
    for neighbor in (
        "backend/app/modules/tasks/post_submit_routing/service.py",
        "backend/app/modules/tasks/api/routing_authority.py",
    ):
        with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
            ownership._validate_additive_partition_transition(
                _partition(sorted({retained, *expected, neighbor})), trusted
            )


def test_review_packet_contract_addition_preserves_existing_ownership() -> None:
    retained = "backend/app/core/config.py"
    addition = "backend/app/modules/artifacts/api/review_packet.py"
    trusted = _partition([retained])
    current = _partition(sorted([retained, addition]))
    ownership._validate_additive_partition_transition(current, trusted)
    assert ownership.group_for_target(addition) == "artifacts"
    for targets in ([addition], [retained, addition, "backend/app/modules/artifacts/api/packet_reader.py"]):
        with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
            ownership._validate_additive_partition_transition(_partition(sorted(targets)), trusted)


def test_review_packet_storage_addition_preserves_existing_ownership() -> None:
    expected = {f"backend/app/modules/reviews/packet/{name}.py" for name in ("models", "schemas", "repository")}
    assert ownership.REV_03B_PACKET_TARGETS == expected
    retained = "backend/app/core/config.py"
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(_partition(sorted({retained, *expected})), trusted)
    for neighbor in ("backend/app/modules/reviews/packet/resolver.py", "backend/app/modules/reviews/claim.py"):
        with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
            ownership._validate_additive_partition_transition(_partition(sorted({retained, *expected, neighbor})), trusted)


def test_review_source_storage_addition_preserves_existing_ownership() -> None:
    expected = {f"backend/app/modules/reviews/decision/{name}.py" for name in ("models", "schemas")}
    assert ownership.REV_04A_SOURCE_TARGETS == expected
    retained = "backend/app/core/config.py"
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(_partition(sorted({retained, *expected})), trusted)
    for neighbor in ("backend/app/modules/reviews/decision/unapproved.py", "backend/app/modules/reviews/decision/authority.py"):
        with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
            ownership._validate_additive_partition_transition(_partition(sorted({retained, *expected, neighbor})), trusted)


def test_acceptance_storage_addition_preserves_existing_ownership() -> None:
    expected = {f"backend/app/modules/reviews/acceptance/{name}.py" for name in ("models", "schemas")}
    assert ownership.REV_04B_ACCEPTANCE_TARGETS == expected
    retained = "backend/app/core/config.py"
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(_partition(sorted({retained, *expected})), trusted)
    for neighbor in ("backend/app/modules/reviews/acceptance/service.py", "backend/app/modules/reviews/acceptance/authority.py"):
        with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
            ownership._validate_additive_partition_transition(_partition(sorted({retained, *expected, neighbor})), trusted)


def test_contribution_award_storage_has_exact_ownership() -> None:
    expected = {
        "backend/app/modules/contributions/records/models.py",
        "backend/app/modules/contributions/records/schemas.py",
        "backend/app/modules/compensation/awards/models.py",
    }
    assert ownership.CON_03C_STORAGE_TARGETS == expected
    retained = "backend/app/core/config.py"
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(_partition(sorted({retained, *expected})), trusted)
    for neighbor in ("backend/app/modules/contributions/records/service.py", "backend/app/modules/compensation/awards/service.py"):
        with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
            ownership._validate_additive_partition_transition(_partition(sorted({retained, *expected, neighbor})), trusted)


def test_lifecycle_fence_has_exact_ownership() -> None:
    expected = {
        "backend/app/modules/reviews/api/lifecycle.py",
        "backend/app/modules/reviews/lifecycle/models.py",
        "backend/app/modules/reviews/lifecycle/fence.py",
    }
    assert ownership.REV_12A1_FENCE_TARGETS == expected
    retained = "backend/app/core/config.py"
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(_partition(sorted({retained, *expected})), trusted)
    for neighbor in ("backend/app/modules/reviews/lifecycle/dispatcher.py", "backend/app/modules/reviews/lifecycle/authority.py"):
        with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
            ownership._validate_additive_partition_transition(_partition(sorted({retained, *expected, neighbor})), trusted)


def test_acceptance_source_contract_registration_excludes_execution() -> None:
    expected = {
        "backend/app/modules/authorization/api/acceptance_source.py",
        "backend/app/modules/authorization/acceptance_source_contracts.py",
    }
    assert ownership.AUTH_19A_SOURCE_CONTRACT_TARGETS == expected
    retained = "backend/app/core/config.py"
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(_partition(sorted({retained, *expected})), trusted)
    for neighbor in ("backend/app/modules/authorization/acceptance_source_authorization.py", "backend/app/modules/tasks/post_submit_routing/service.py"):
        with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
            ownership._validate_additive_partition_transition(_partition(sorted({retained, *expected, neighbor})), trusted)


def test_submitter_participation_has_exact_ownership_without_activation() -> None:
    expected = {
        "backend/app/modules/contributions/api/participation.py",
        "backend/app/modules/contributions/records/participant.py",
        "backend/app/modules/contributions/records/repository.py",
        "backend/app/modules/compensation/api/awards.py",
        "backend/app/modules/compensation/awards/participant.py",
    }
    assert ownership.CON_07_PARTICIPATION_TARGETS == expected
    assert {ownership.group_for_target(path) for path in expected} == {"lifecycle"}
    retained = "backend/app/core/config.py"
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(
        _partition(sorted({retained, *expected})), trusted
    )
    for neighbor in (
        "backend/app/modules/contributions/records/router.py",
        "backend/app/modules/compensation/awards/delivery.py",
    ):
        with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
            ownership._validate_additive_partition_transition(
                _partition(sorted({retained, *expected, neighbor})), trusted
            )


def test_shared_acceptance_has_exact_ownership_without_activation() -> None:
    expected = {
        "backend/app/modules/reviews/api/acceptance.py",
        "backend/app/modules/reviews/acceptance/repository.py",
        "backend/app/modules/reviews/acceptance/participant.py",
        "backend/app/modules/tasks/accepted_effects.py",
    }
    assert ownership.REV_04C_PARTICIPATION_TARGETS == expected
    assert {ownership.group_for_target(path) for path in expected} == {"lifecycle"}
    retained = "backend/app/core/config.py"
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(
        _partition(sorted({retained, *expected})), trusted
    )
    for neighbor in (
        "backend/app/modules/reviews/acceptance/router.py",
        "backend/app/modules/reviews/acceptance/activation.py",
    ):
        with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
            ownership._validate_additive_partition_transition(
                _partition(sorted({retained, *expected, neighbor})), trusted
            )


def test_acceptance_contract_relocation_requires_public_replacement() -> None:
    old = "backend/app/modules/reviews/acceptance/schemas.py"
    new = "backend/app/modules/reviews/api/acceptance.py"
    retained = "backend/app/core/config.py"
    trusted = _partition(sorted({old, retained}))
    ownership._validate_additive_partition_transition(_partition(sorted({new, retained})), trusted)
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(_partition([retained]), trusted)


def test_request_delivery_ownership_does_not_allow_registration():
    targets = ownership.ARCH_04E1BB7_DELIVERY_TARGETS
    assert targets == {
        "backend/app/modules/checkers/delivery_authority.py",
        "backend/app/modules/tasks/evaluation_delivery.py",
    }
    retained = "backend/app/core/config.py"
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(_partition(sorted({retained, *targets})), trusted)
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(_partition(sorted({
            retained, *targets, "backend/app/workers/evaluation_delivery.py",
        })), trusted)


@pytest.mark.parametrize(("filename", "targets"), [
    ("evaluation_guard.py", ownership.ARCH_04E1BB1_GUARD_TARGETS),
    ("source.py", ownership.ARCH_04E1BB2_SOURCE_TARGETS),
])
def test_evaluation_guard_ownership_does_not_allow_routing_activation(filename, targets):
    target = "backend/app/modules/tasks/post_submit_routing/" + filename
    assert targets == {target}
    assert ownership.group_for_target(target) == "lifecycle"
    retained = "backend/app/core/config.py"
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(_partition(sorted({retained, target})), trusted)
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(_partition(sorted({
            retained, target, "backend/app/modules/tasks/post_submit_routing/activation.py",
        })), trusted)


def test_assigned_guide_read_ownership_accepts_only_exact_new_modules():
    expected = {
        "backend/app/modules/artifacts/task_guide_documents.py",
        "backend/app/modules/tasks/api/guide_documents.py",
    }
    assert ownership.PILOT_13_GUIDE_READ_TARGETS == expected
    retained = "backend/app/core/config.py"
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(
        _partition(sorted({retained, *expected})), trusted
    )
    for neighbor in (
        "backend/app/modules/tasks/api/guide_examples.py",
        "backend/app/modules/artifacts/task_guide_urls.py",
    ):
        with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
            ownership._validate_additive_partition_transition(
                _partition(sorted({retained, *expected, neighbor})), trusted
            )


def test_scoped_lifecycle_controller_has_exact_ownership() -> None:
    expected = {
        "backend/app/modules/authorization/domain/lifecycle.py",
        "backend/app/modules/authorization/lifecycle_authorization.py",
        "backend/app/modules/authorization/prepared_lifecycle_replay.py",
        "backend/app/modules/authorization/prepared_admin_authority.py",
        "backend/app/modules/reviews/lifecycle/service.py",
    }
    assert ownership.REV_12A4A_CONTROL_TARGETS == expected
    retained = "backend/app/core/config.py"
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(_partition(sorted({retained, *expected})), trusted)
    for neighbor in ("backend/app/modules/reviews/lifecycle/fulfillment.py", "backend/app/modules/reviews/lifecycle/dispatcher.py"):
        with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
            ownership._validate_additive_partition_transition(_partition(sorted({retained, *expected, neighbor})), trusted)


def test_routing_outcome_ownership_excludes_delivery_activation():
    targets = ownership.ARCH_04E2B_OUTCOME_TARGETS
    assert targets == {
        "backend/app/adapters/tasks/routing_acceptance.py",
        "backend/app/modules/authorization/prepared_routing_replay.py",
        "backend/app/modules/tasks/api/routing_outcome.py",
        "backend/app/modules/tasks/post_submit_routing/outcome.py",
        "backend/app/modules/tasks/post_submit_routing/ports.py",
    }
    retained = "backend/app/core/config.py"
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(_partition(sorted({retained, *targets})), trusted)
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(_partition(sorted({
            retained, *targets, "backend/app/workers/routing_outcome.py",
        })), trusted)


def test_completion_delivery_ownership_does_not_allow_registration():
    targets = ownership.ARCH_04E1BB8_COMPLETION_TARGETS
    assert targets == {"backend/app/modules/tasks/evaluation_completion_delivery.py"}
    retained = "backend/app/core/config.py"
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(_partition(sorted({retained, *targets})), trusted)
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(_partition(sorted({
            retained, *targets, "backend/app/workers/evaluation_completion_delivery.py",
        })), trusted)


def test_replacement_context_ownership_does_not_allow_a_second_writer():
    targets = ownership.ARCH_04F3_REPLACEMENT_TARGETS
    assert targets == {"backend/app/modules/tasks/submission_context.py"}
    retained = "backend/app/core/config.py"
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(
        _partition(sorted({retained, *targets})), trusted,
    )
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(_partition(sorted({
            retained, *targets, "backend/app/modules/tasks/replacement_submission.py",
        })), trusted)


def test_retry_ownership_does_not_allow_a_parallel_checker_runner():
    targets = ownership.ARCH_04F4_RETRY_TARGETS
    assert targets == {
        "backend/app/modules/checkers/checker_retry.py",
        "backend/app/api/deps/checker_recovery.py",
        "backend/app/modules/authorization/checker_retry_authorization.py",
        "backend/app/modules/authorization/checker_retry_read.py",
        "backend/app/modules/authorization/domain/checker_retry.py",
        "backend/app/modules/authorization/domain/checker_retry_reads.py",
        "backend/app/modules/authorization/prepared_checker_retry_replay.py",
    }
    retained = "backend/app/core/config.py"
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(
        _partition(sorted({retained, *targets})), trusted,
    )
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(_partition(sorted({
            retained, *targets, "backend/app/modules/checkers/retry_runner.py",
        })), trusted)


def test_delivery_reconciliation_ownership_allows_only_the_source_specific_seams():
    targets = ownership.ARCH_04F5_DELIVERY_RECONCILIATION_TARGETS
    assert targets == {
        "backend/app/modules/authorization/domain/post_submit_deliveries.py",
        "backend/app/modules/authorization/post_submit_delivery_authorization.py",
        "backend/app/modules/authorization/post_submit_delivery_read.py",
        "backend/app/modules/checkers/api/delivery_reconciliation.py",
        "backend/app/modules/checkers/delivery_reconciliation.py",
        "backend/app/modules/checkers/delivery_reconciliation_handler.py",
    }
    retained = "backend/app/core/config.py"
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(
        _partition(sorted({retained, *targets})), trusted,
    )
    with pytest.raises(
        ownership.BehaviorOwnershipError,
        match="untrusted_partition_change",
    ):
        ownership._validate_additive_partition_transition(
            _partition(
                sorted(
                    {
                        retained,
                        *targets,
                        "backend/app/modules/checkers/generic_redrive.py",
                    }
                )
            ),
            trusted,
        )


def test_manager_authored_runtime_ownership_admits_only_its_adapter():
    targets = ownership.MANAGER_AUTHORED_GUIDE_RUNTIME_TARGETS
    assert targets == {"backend/app/adapters/project_agents/manager_authored.py"}
    retained = "backend/app/core/config.py"
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(
        _partition(sorted({retained, *targets})), trusted,
    )
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(
            _partition(sorted({retained, *targets,
                               "backend/app/adapters/project_agents/anthropic.py"})),
            trusted,
        )


def test_omnicore_runtime_ownership_admits_only_its_runtime_and_topology():
    targets = ownership.OMNICORE_GUIDE_RUNTIME_TARGETS
    assert targets == {
        "backend/app/adapters/project_agents/omnicore_agent.py",
        "backend/app/adapters/project_agents/omnicore_profile.py",
        "backend/app/workers/project_setup_topology.py",
    }
    retained = "backend/app/core/config.py"
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(
        _partition(sorted({retained, *targets})), trusted,
    )
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(
            _partition(sorted({retained, *targets,
                               "backend/app/adapters/project_agents/omnicore_fallback.py"})),
            trusted,
        )


def test_partition_allows_only_exact_guide_compilation_draft_target():
    targets = ownership.GUIDE_COMPILATION_DRAFT_TARGETS
    assert targets == {
        "backend/app/modules/projects/api/retained_activation.py",
        "backend/app/adapters/project_agents/compilation_draft.py",
        "backend/app/modules/projects/guide_compilation/retained_evidence.py",
    }
    retained = "backend/app/core/config.py"
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(
        _partition(sorted({retained, *targets})), trusted,
    )
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(
            _partition(sorted({retained, *targets,
                               "backend/app/adapters/project_agents/compilation_draft_neighbor.py"})),
            trusted,
        )


def test_openrouter_provider_ownership_replaces_the_superseded_policy_module():
    removed = "backend/app/adapters/project_agents/openrouter_policy.py"
    additions = {
        "backend/app/adapters/checkers/openrouter_model_provider.py",
        "backend/app/adapters/model_usage/openrouter.py",
    }
    retained = "backend/app/core/config.py"
    assert removed in ownership.NEUTRAL_GUIDE_RUNTIME_REMOVED_TARGETS
    assert removed not in ownership.NEUTRAL_GUIDE_RUNTIME_TARGETS
    assert additions <= ownership.CHECKER_MODEL_RUNTIME_TARGETS
    assert {ownership.group_for_target(target) for target in additions} == {
        "artifacts",
        "shared",
    }
    trusted = _partition(sorted({removed, retained}))
    current = _partition(sorted({retained, *additions}))
    ownership._validate_additive_partition_transition(current, trusted)

    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(_partition([retained]), trusted)
    for missing in additions:
        incomplete = additions - {missing}
        with pytest.raises(
            ownership.BehaviorOwnershipError,
            match="untrusted_partition_change",
        ):
            ownership._validate_additive_partition_transition(
                _partition(sorted({retained, *incomplete})),
                trusted,
            )


def test_revision_ownership_does_not_allow_a_parallel_exhaustion_writer():
    retained = "backend/app/core/config.py"
    trusted = _partition([retained])
    targets = ownership.PILOT_08_REVISION_TARGETS
    ownership._validate_additive_partition_transition(
        _partition(sorted({retained, *targets})), trusted,
    )
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(_partition(sorted({
            retained, *targets, "backend/app/workers/assignment_exhaustion.py",
        })), trusted)


def test_direct_aws_ownership_retires_only_the_exact_proof_targets():
    retained = "backend/app/core/config.py"
    retired = {
        "backend/app/adapters/artifacts/aws_live_proof.py",
        "backend/app/adapters/artifacts/aws_roles_anywhere.py",
        "backend/app/adapters/artifacts/aws_roles_anywhere_proof.py",
        "backend/app/core/aws_roles_anywhere.py",
        "backend/app/modules/artifacts/provider_activation.py",
        "backend/scripts/aws_artifact_provider_proof.py",
        "backend/scripts/aws_roles_anywhere_config.py",
    }
    replacements = {
        "backend/app/adapters/artifacts/aws_direct_user.py",
        "backend/scripts/aws_direct_user_config.py",
    }
    assert ownership.AWS_ARTIFACT_PROOF_REMOVED_TARGETS == retired
    assert ownership.AWS_DIRECT_USER_TARGETS == replacements
    trusted = _partition(sorted({retained, *retired}))
    current = _partition(sorted({retained, *replacements}))
    ownership._validate_additive_partition_transition(current, trusted)

    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(_partition([retained]), trusted)
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(_partition(sorted(replacements)), trusted)
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(
            _partition(sorted({retained, *replacements, "backend/scripts/extra_aws_proof.py"})),
            trusted,
        )


def test_art_operator_ownership_accepts_only_exact_new_modules():
    retained = "backend/app/core/config.py"
    additions = {
        "backend/app/modules/artifacts/api/operator_authority.py",
        "backend/app/modules/authorization/artifact_operator_authorization.py",
        "backend/app/modules/authorization/domain/artifact_operator.py",
    }
    assert ownership.AUTH_ART_OPERATOR_TARGETS == additions
    trusted = _partition([retained])
    current = _partition(sorted({retained, *additions}))
    ownership._validate_additive_partition_transition(current, trusted)

    unapproved = "backend/app/modules/authorization/domain/artifact_operator_override.py"
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(
            _partition(sorted({retained, *additions, unapproved})), trusted,
        )

    for target in additions:
        wrong_group = _partition(sorted({retained, *additions}))
        for assignment in wrong_group["assignments"]:
            if assignment["target"] == target:
                assignment["group"] = "shared"
        authority = {key: value for key, value in wrong_group.items() if key != "authority_digest"}
        wrong_group["authority_digest"] = ownership._digest(authority)
        with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
            ownership._validate_additive_partition_transition(wrong_group, trusted)


def test_finance_reward_partition_additions_are_exact():
    targets = {
        "backend/app/core/financial_wire.py",
        "backend/app/modules/compensation/api/fulfillment_contracts.py",
        "backend/app/modules/contributions/api/quantities.py",
        "backend/app/modules/contributions/api/reward_selection.py",
        "backend/app/modules/finance/api/contract_schema.py",
        "backend/app/modules/finance/api/fulfillment_contracts.py",
    }
    assert ownership.FINANCE_REWARD_TARGETS == targets
    retained = "backend/app/modules/tasks/revision/exhaustion.py"
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(_partition(sorted([retained, *targets])), trusted)
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(_partition(sorted([retained, *targets,
            "backend/app/modules/finance/api/other.py"])), trusted)
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(_partition(sorted(targets)), trusted)


def test_reward_recovery_partition_removal_is_exact():
    removed = {
        "backend/app/modules/tasks/api/revision_exhaustion.py",
        "backend/app/modules/tasks/revision/exhausted_notice.py",
        "backend/app/modules/tasks/revision/exhaustion_event.py",
        "backend/app/modules/tasks/revision/exhaustion_recovery.py",
    }
    retained = "backend/app/modules/tasks/revision/exhaustion.py"
    assert ownership.REWARD_RECOVERY_REMOVED_TARGETS == removed
    trusted = _partition(sorted([retained, *removed]))
    ownership._validate_additive_partition_transition(_partition([retained]), trusted)
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(_partition([]), trusted)


def test_fulfillment_root_partition_additions_are_exact():
    targets = {
        "backend/app/modules/compensation/api/fulfillment.py",
        "backend/app/modules/compensation/fulfillment/models.py",
        "backend/app/modules/compensation/fulfillment/service.py",
    }
    assert ownership.FULFILLMENT_ROOT_TARGETS == targets
    retained = "backend/app/modules/tasks/revision/exhaustion.py"
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(_partition(sorted([retained, *targets])), trusted)
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(_partition(sorted([retained, *targets,
            "backend/app/modules/compensation/fulfillment/other.py"])), trusted)
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(_partition(sorted(targets)), trusted)


def test_fulfillment_evidence_partition_additions_are_exact():
    """Receipt registration admits only the eight current targets and retains every owner."""
    targets = {
        "backend/app/api/routes/compensation_fulfillment.py",
        "backend/app/api/deps/compensation_fulfillment.py",
        "backend/app/modules/authorization/domain/fulfillment_evidence.py",
        "backend/app/modules/authorization/fulfillment_evidence_authorization.py",
        "backend/app/modules/authorization/prepared_fulfillment_replay.py",
        "backend/app/modules/compensation/api/fulfillment_evidence.py",
        "backend/app/modules/compensation/fulfillment/evidence_service.py",
        "backend/app/modules/compensation/fulfillment/projection.py",
    }
    assert ownership.FULFILLMENT_EVIDENCE_TARGETS == targets
    retained = "backend/app/modules/tasks/revision/exhaustion.py"
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(_partition(sorted([retained, *targets])), trusted)
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(
            _partition(sorted([retained, *targets, "backend/app/modules/authorization/unrelated.py"])), trusted,
        )
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(_partition(sorted(targets)), trusted)
def test_submission_intake_partition_addition_is_exact_and_retains_existing_targets() -> None:
    retained = "backend/app/core/config.py"
    target = "backend/app/modules/artifacts/api/submission_intake.py"
    additions = {
        "backend/app/modules/artifacts/api/submission_command.py",
        "backend/app/modules/artifacts/intake/foreground_command.py",
        "backend/app/api/submission_intake.py",
        target, "backend/app/modules/artifacts/intake/models.py",
        "backend/app/adapters/artifacts/source_cleanup.py",
        "backend/app/adapters/artifacts/source_cleanup_worker.py",
        "backend/app/workers/source_cleanup.py",
        "backend/app/workers/source_cleanup_topology.py",
        "backend/app/modules/artifacts/api/submission_cleanup.py",
        "backend/app/modules/artifacts/api/submission_finalization.py",
        "backend/app/modules/artifacts/api/submission_manifest.py",
        "backend/app/modules/artifacts/api/submission_recovery.py",
        "backend/app/modules/artifacts/intake/acceptance.py",
        "backend/app/modules/artifacts/intake/cleanup.py",
        "backend/app/modules/artifacts/intake/cleanup_execution.py",
        "backend/app/modules/artifacts/intake/finalization.py",
        "backend/app/modules/artifacts/intake/finalization_delivery.py",
        "backend/app/modules/artifacts/intake/progress.py",
        "backend/app/modules/artifacts/intake/recovery.py",
        "backend/app/modules/artifacts/intake/recovery_delivery.py",
        "backend/app/modules/artifacts/intake/registration.py",
        "backend/app/modules/artifacts/selected_pre_submit_source_contracts.py",
        "backend/app/modules/artifacts/selected_pre_submit_source_custody.py",
        "backend/app/modules/authorization/api/submission_cleanup.py",
        "backend/app/modules/authorization/api/submission_finalization.py",
        "backend/app/modules/authorization/domain/submission_recovery.py",
        "backend/app/modules/authorization/submission_recovery.py",
        "backend/app/modules/checkers/api/post_material_custody.py",
        "backend/app/modules/checkers/api/source_contracts.py",
        "backend/app/modules/checkers/selected_pre_submit_records.py",
        "backend/app/modules/tasks/accepted_submission.py",
        "backend/app/modules/artifacts/intake/capacity.py",
        "backend/app/modules/artifacts/intake/streaming.py",
        "backend/app/modules/authorization/api/submission_intake.py",
        "backend/app/modules/authorization/domain/submission_intake.py",
        "backend/app/modules/authorization/prepared_preflight.py",
        "backend/app/modules/authorization/submission_intake.py",
        "backend/app/modules/artifacts/intake/foreground_admission.py",
        "backend/app/modules/artifacts/intake/foreground_lease.py",
        "backend/app/modules/artifacts/intake/foreground_upload.py",
        "backend/app/adapters/artifacts/local_submission_source.py",
        "backend/app/modules/artifacts/intake/repository.py",
        "backend/app/modules/tasks/api/intake_custody.py",
        "backend/app/modules/tasks/api/pending_submission.py",
        "backend/app/modules/tasks/intake_custody.py",
        "backend/app/adapters/submission_feedback_email.py",
        "backend/app/interfaces/submission_feedback_email.py",
        "backend/app/modules/tasks/post_submit_routing/feedback_email.py",
        "backend/app/adapters/runner.py",
        "backend/app/core/runner_endpoints.py",
    }
    assert ownership.SUBMISSION_INTAKE_TARGETS == additions
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(_partition(sorted({retained, *additions})), trusted)
    for targets in (additions, {retained, *additions, "backend/app/modules/artifacts/api/intake_override.py"}):
        with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
            ownership._validate_additive_partition_transition(_partition(sorted(targets)), trusted)


def test_partition_allows_only_the_shared_adapter_package_relocation() -> None:
    retained = "backend/app/core/config.py"
    removed = "backend/app/interfaces/external_services.py"
    current = _partition([retained])
    ownership._validate_additive_partition_transition(
        current, _partition(sorted([retained, removed])),
    )
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(
            current,
            _partition(sorted([retained, removed, "backend/app/interfaces/forge_facts.py"])),
        )


def test_finance_storage_partition_additions_are_exact() -> None:
    """Finance storage registration admits only db/schema.py and finance/models.py."""
    targets = {
        "backend/app/db/schema.py",
        "backend/app/modules/finance/models.py",
    }
    assert ownership.FINANCE_STORAGE_TARGETS == targets
    retained = "backend/app/modules/tasks/revision/exhaustion.py"
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(_partition(sorted([retained, *targets])), trusted)
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(
            _partition(sorted([retained, *targets, "backend/app/modules/finance/other.py"])), trusted,
        )


def test_finance_worker_partition_additions_are_exact() -> None:
    """Finance worker registration admits only workers/finance.py and finance_topology.py."""
    targets = {
        "backend/app/workers/finance.py",
        "backend/app/workers/finance_topology.py",
    }
    assert ownership.FINANCE_WORKER_TARGETS == targets
    retained = "backend/app/modules/tasks/revision/exhaustion.py"
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(_partition(sorted([retained, *targets])), trusted)
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(
            _partition(sorted([retained, *targets, "backend/app/workers/other.py"])), trusted,
        )


def test_finance_core_and_paystack_partition_additions_are_exact() -> None:
    """Finance core primitives, services, HTTP adapters, and Paystack registration admits exact files."""
    targets = {
        "backend/app/adapters/finance/paystack.py",
        "backend/app/adapters/finance/workstream_http.py",
        "backend/app/api/deps/finance.py",
        "backend/app/interfaces/finance_payout.py",
        "backend/app/interfaces/fulfillment_currentness.py",
        "backend/app/modules/compensation/api/currentness.py",
        "backend/app/modules/compensation/fulfillment/currentness.py",
        "backend/app/modules/finance/admin_router.py",
        "backend/app/modules/finance/config_service.py",
        "backend/app/modules/finance/contributor_bank_service.py",
        "backend/app/modules/finance/conversion.py",
        "backend/app/modules/finance/crypto.py",
        "backend/app/modules/finance/errors.py",
        "backend/app/modules/finance/execution_service.py",
        "backend/app/modules/finance/me_router.py",
        "backend/app/modules/finance/operations.py",
        "backend/app/modules/finance/outbox_handlers.py",
        "backend/app/modules/finance/payout_batch_service.py",
        "backend/app/modules/finance/quote_service.py",
        "backend/app/modules/finance/router.py",
        "backend/app/modules/finance/schemas.py",
        "backend/app/modules/finance/webhook_router.py",
        "backend/app/modules/finance/workstream_router.py",
    }
    assert ownership.FINANCE_CORE_AND_PAYSTACK_TARGETS == targets
    retained = "backend/app/modules/tasks/revision/exhaustion.py"
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(_partition(sorted([retained, *targets])), trusted)
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(
            _partition(sorted([retained, *targets, "backend/app/adapters/finance/other.py"])), trusted,
        )
def test_submission_replay_retirement_requires_accepted_finalization_owners() -> None:
    owners = ownership.SUBMISSION_INTAKE_FINALIZATION_TARGETS
    retired = "backend/app/modules/tasks/submission_replay.py"
    trusted = _partition(sorted({retired, *owners}))
    ownership._validate_additive_partition_transition(_partition(sorted(owners)), trusted)
    for missing in owners:
        with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
            ownership._validate_additive_partition_transition(
                _partition(sorted(owners - {missing})), trusted,
            )


def test_preparation_read_retirement_preserves_live_feedback_ownership() -> None:
    """Only the retired paths leave the partition; live feedback remains registered."""
    retired = {
        "backend/app/api/routes/project_preparation_reads.py",
        "backend/app/api/deps/project_preparation_reads.py",
        "backend/app/modules/artifacts/preparation_reads.py",
        "backend/app/modules/artifacts/api/submission_preparation.py",
    }
    retained = "backend/app/core/config.py"
    feedback = "backend/app/modules/artifacts/api/submission_feedback.py"
    trusted = _partition(sorted({retained, *retired}))
    current = _partition(sorted({retained, feedback}))
    ownership._validate_additive_partition_transition(current, trusted)
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(_partition([retained]), trusted)
    with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
        ownership._validate_additive_partition_transition(_partition([feedback]), trusted)


def test_api_validation_partition_addition_does_not_admit_neighbors() -> None:
    retained = "backend/app/core/api_controls.py"
    added = sorted(ownership.API_CONTRACT_CONSOLIDATION_TARGETS)
    trusted = _partition([retained])
    ownership._validate_additive_partition_transition(_partition(sorted([retained, *added])), trusted)
    for targets in (added, [retained, "backend/app/core/api_validation_extra.py"],
                    [retained, "backend/app/api/task_import_extra.py"]):
        with pytest.raises(ownership.BehaviorOwnershipError, match="untrusted_partition_change"):
            ownership._validate_additive_partition_transition(_partition(sorted(targets)), trusted)
