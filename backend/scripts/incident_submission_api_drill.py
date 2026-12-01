"""Exercise a fresh incident-summary assignment through the public HTTP API and deployed workers."""

import argparse
from decimal import Decimal
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from uuid import UUID, uuid4

import httpx


SUBMIT_TIMEOUT_SECONDS = 660
PACKAGE = Path(__file__).resolve().parents[2] / "examples/incident_summary/package.py"


def read(client, path, **params):
    response = client.get(path, params=params)
    response.raise_for_status()
    return response.json()


def award_terms(awards):
    return sorted((a["instrument"], a["unit"], Decimal(a["quantity"])) for a in awards)


def wait_for_outcome(client, path, key, expected):
    deadline = time.monotonic() + 600
    while time.monotonic() < deadline:
        view = read(client, path, idempotency_key=key)
        if view["processing_stage"] == expected:
            assert view["operation_state"] == "finalized" and view["submission_id"]
            return view
        if view["operationally_stalled"] or view["processing_stage"] not in {
            "finalization_pending", "evaluation_pending", "evaluation_running",
        }:
            raise AssertionError(f"Expected {expected}, observed {view['processing_stage']} ({view['failure_code']})")
        time.sleep(2)
    raise TimeoutError(f"Workers did not reach {expected} before the drill deadline")


def run(client, assignment_id, directory, expected):
    detail_path = f"/api/v1/actors/me/assignments/{assignment_id}"
    detail = read(client, detail_path)
    assignment = detail["assignment"]
    assert detail["next_action"] == "submit" and assignment["latest_submission"] is None
    task_id, project_id = assignment["task_id"], assignment["project_id"]
    profile_id = read(client, "/api/v1/actors/me")["actor_profile_id"]
    task_path = f"/api/v1/tasks/{task_id}"
    status_path = f"{task_path}/submission-operations"
    predecessor_id = None
    for kind in ("pre-missing", "incorrect", "correct"):
        archive = directory / f"{kind}.zip"
        subprocess.run([sys.executable, str(PACKAGE), kind, str(archive)], check=True, stdout=subprocess.DEVNULL)
        data = archive.read_bytes()
        key = str(uuid4())
        headers = {"Content-Type": "application/zip", "X-Task-Assignment-Id": assignment_id, "Idempotency-Key": key}
        response = client.post(f"{task_path}/submissions", headers=headers, content=data, timeout=SUBMIT_TIMEOUT_SECONDS)
        expected_status = 422 if kind == "pre-missing" else 202
        if response.status_code != expected_status:
            error = response.json().get("error", {})
            progress = client.get(status_path, params={"idempotency_key": key})
            state = progress.json() if progress.is_success else {}
            raise AssertionError(
                f"{kind} expected HTTP {expected_status}, got {response.status_code} "
                f"({error.get('code')}); operation stage={state.get('processing_stage')}, "
                f"failure={state.get('failure_code')}"
            )
        if kind == "pre-missing":
            error = response.json()["error"]
            assert error["code"] == "pre_submission_checker_failed"
            findings = error["details"]["results"]
            assert any(f["code"] == "summary_missing" for r in findings for f in r.get("findings", []))
            view = read(client, status_path, idempotency_key=key)
            assert view["operation_state"] == "rejected" and view["submission_id"] is None
            assert read(client, detail_path)["next_action"] == "submit"
            assert not read(client, "/api/v1/actors/me/submissions", task_id=task_id)["items"]
            print("PRE returned the missing-file finding and preserved the assignment with no Submission.", flush=True)
            continue
        receipt = response.json()
        assert receipt["assignment_id"] == assignment_id and receipt["task_id"] == task_id
        assert receipt["replayed"] is False and "submission_id" not in receipt
        replay = client.post(f"{task_path}/submissions", headers=headers, content=data, timeout=SUBMIT_TIMEOUT_SECONDS)
        assert replay.status_code == 202 and replay.json() == receipt | {"replayed": True}
        stage = "needs_revision" if kind == "incorrect" else expected
        result = wait_for_outcome(client, status_path, key, stage)
        assert result["pre_submission_results"] == receipt["pre_submission_results"]
        view = read(client, detail_path)
        assert view["current_status"] == stage and view["feedback_submission_id"] == result["submission_id"]
        findings = view["post_submission_results"]
        assert any(f["status"] == ("failed" if kind == "incorrect" else "passed") for f in findings)
        records = read(client, "/api/v1/actors/me/contributions", project_id=project_id)
        assert records["next_cursor"] is None, "Use an isolated drill project"
        own = [r for r in records["items"] if r["task_id"] == task_id]
        if stage != "accepted":
            assert not own and view["accepted_evidence"] is None
            if kind == "incorrect":
                assert view["next_action"] == "revise" and result["submission_version"] == 1
                predecessor_id = result["submission_id"]
            print(f"Submission version {result['submission_version']} reached {stage}.", flush=True)
            continue
        [record] = own
        digest = "sha256:" + hashlib.sha256(data).hexdigest()
        assert result["submission_version"] == 2 and record["artifact_hash"] == digest
        assert record["submission_id"] == result["submission_id"] and record["contributor_id"] == profile_id
        assert record["source_task_assignment_id"] == assignment_id and record["source_final_acceptance_id"]
        assert record["acceptance_source"] == "task_post_submit_route" and record["source_review_id"] is None
        assert record["source_review_lease_id"] is None and record["contribution_type"] == "accepted_submission"
        terms = assignment["compensation"]
        assert record["contribution_policy_version_id"] == terms["contribution_policy_version_id"]
        assert view["accepted_evidence"] == {
            "contribution_id": record["contribution_id"], "submission_id": result["submission_id"],
            "artifact_hash": digest, "awards": record["awards"],
        }
        expected_awards = terms["accepted_submission"]
        assert expected_awards != "unpaid", "The acceptance drill requires an approved award"
        assert award_terms(record["awards"]) == award_terms(expected_awards)
    history = read(client, "/api/v1/actors/me/submissions", task_id=task_id)
    assert history["next_cursor"] is None
    assert sorted((s["version"], s["submission_id"], s["status"]) for s in history["items"]) == [
        (1, predecessor_id, "needs_revision"), (2, result["submission_id"], expected),
    ]
    print(f"Verified PRE refusal, POST remediation, revision and {expected} for assignment {assignment_id}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base_url", help="Workstream API origin")
    parser.add_argument("assignment_id", type=UUID)
    parser.add_argument("expected_outcome", choices=("accepted", "review_pending"))
    args = parser.parse_args()
    origin = httpx.URL(args.base_url)
    if origin.scheme != "https" and not (
        origin.scheme == "http" and origin.host in {"127.0.0.1", "localhost", "::1"}
    ):
        parser.error("Use HTTPS for the deployed API or HTTP on loopback for an isolated drill.")
    with tempfile.TemporaryDirectory() as work, httpx.Client(
        base_url=origin, headers={"Authorization": "Bearer " + os.environ["WORKSTREAM_API_TOKEN"]},
        timeout=180,
    ) as client:
        run(client, str(args.assignment_id), Path(work), args.expected_outcome)
