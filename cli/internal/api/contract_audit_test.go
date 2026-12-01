package api

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"math/big"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"testing"
)

func sha256Hex(data []byte) string {
	sum := sha256.Sum256(data)
	return hex.EncodeToString(sum[:])
}

func jsonNumber(n int) string { return strconv.Itoa(n) }

func newBigInt(n int64) *big.Int { return big.NewInt(n) }

const (
	auditTestActor   = "019b9ba2-4100-7000-8000-000000000001"
	auditTestProject = "019b9ba2-4100-7000-8000-000000000002"
	auditTestTask    = "019b9ba2-4100-7000-8000-000000000003"
	auditTestBatch   = "019b9ba2-4100-7000-8000-000000000004"
	auditTestSource  = "019b9ba2-4100-7000-8000-000000000005"
	auditTestPolicy  = "019b9ba2-4100-7000-8000-000000000006"
	auditTestKey     = "019b9ba2-4100-7000-8000-000000000007"
	auditTestTime    = "2026-10-01T12:00:00Z"
	auditTestHash    = "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
)

func newAuditTestClient(t *testing.T, handler http.HandlerFunc) (*Client, *httptest.Server) {
	t.Helper()
	server := httptest.NewServer(handler)
	t.Cleanup(server.Close)
	client, err := New(server.URL, "test-bearer-token")
	if err != nil {
		t.Fatalf("New client: %v", err)
	}
	return client, server
}

func TestProfileDecodesLiveShapeWithoutProjectRoleGrants(t *testing.T) {
	raw := json.RawMessage(`{
		"actor_profile_id": "` + auditTestActor + `",
		"actor_kind": "human",
		"status": "active",
		"domains": ["contributor"],
		"admin_roles": [],
		"display_name": "Ada",
		"contact_email": "ada@example.test",
		"created_at": "` + auditTestTime + `",
		"updated_at": "` + auditTestTime + `",
		"last_seen_at": null
	}`)
	result, err := decodeProfile(raw)
	if err != nil {
		t.Fatalf("decodeProfile failed on live shape: %v", err)
	}
	if result.Value.ActorProfileID != auditTestActor {
		t.Fatalf("unexpected actor: %+v", result.Value)
	}
	legacy := json.RawMessage(strings.Replace(string(raw), `"admin_roles": [],`, `"admin_roles": [], "project_role_grants": [],`, 1))
	if _, err := decodeProfile(legacy); err == nil {
		t.Fatal("expected legacy project_role_grants field to be rejected")
	}
}

func TestCanonicalMutationErrorWithViolationsIsKnownDenial(t *testing.T) {
	client, _ := newAuditTestClient(t, func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		w.Header().Set("X-Correlation-ID", auditTestKey)
		w.Header().Set("Retry-After", "30")
		w.WriteHeader(http.StatusUnprocessableEntity)
		_, _ = w.Write([]byte(`{
			"error": {
				"code": "task_import_json_invalid",
				"message": "Correct the task JSON using the documented fields and indexed errors.",
				"details": {},
				"correlation_id": "` + auditTestKey + `",
				"retryable": false,
				"violations": [
					{"path": ["body", "tasks", 0, "external_task_id"], "code": "duplicate_external_task_id", "message": "Use a different external identifier."}
				],
				"violations_truncated": true
			}
		}`))
	})
	_, err := client.PublishTask(context.Background(), auditTestProject, auditTestTask, auditTestKey, nil)
	var failure *Failure
	if !errors.As(err, &failure) {
		t.Fatalf("expected *Failure, got %T: %v", err, err)
	}
	if failure.OutcomeUnknown {
		t.Fatalf("canonical 422 with violations must NOT be OutcomeUnknown: %+v", failure)
	}
	if failure.Code != "task_import_json_invalid" || failure.Message == "" || failure.RetryAfter != "30" || !failure.ViolationsTruncated || len(failure.Violations) != 1 {
		t.Fatalf("unexpected parsed failure: %+v", failure)
	}
	if failure.Violations[0].Code != "duplicate_external_task_id" || len(failure.Violations[0].Path) != 4 {
		t.Fatalf("unexpected violation: %+v", failure.Violations[0])
	}
}

func TestTaskDetailCapturesCanEditAndETag(t *testing.T) {
	client, _ := newAuditTestClient(t, func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet || r.URL.Path != "/api/v1/projects/"+auditTestProject+"/tasks/"+auditTestTask {
			t.Fatalf("unexpected request: %s %s", r.Method, r.URL.Path)
		}
		w.Header().Set("Content-Type", "application/json")
		w.Header().Set("ETag", `"v1-etag"`)
		_, _ = w.Write([]byte(`{
			"task_id": "` + auditTestTask + `",
			"project_id": "` + auditTestProject + `",
			"task_size": "small",
			"title": "Draft task",
			"description": "Instructions",
			"task_type": null,
			"difficulty": null,
			"skill_tags": [],
			"estimated_time_minutes": null,
			"status": "draft",
			"acceptance_criteria": null,
			"rejection_criteria": null,
			"deadline_at": null,
			"created_at": "` + auditTestTime + `",
			"updated_at": "` + auditTestTime + `",
			"can_edit": true,
			"source_type": "manual",
			"source_ref": null,
			"source_payload_hash": null,
			"import_batch_id": null,
			"external_task_id": null,
			"created_by": "` + auditTestActor + `",
			"assigned_to": null,
			"pending_submission_operation": null
		}`))
	})
	result, err := client.Task(context.Background(), auditTestProject, auditTestTask)
	if err != nil {
		t.Fatalf("Task failed: %v", err)
	}
	if !result.Value.CanEdit || result.Value.ETag != `"v1-etag"` {
		t.Fatalf("expected CanEdit=true and ETag=\"v1-etag\", got CanEdit=%v ETag=%q", result.Value.CanEdit, result.Value.ETag)
	}
}

func TestEditDraftTaskAndPublishTask(t *testing.T) {
	var seenMethod, seenPath, seenIfMatch, seenKey string
	client, _ := newAuditTestClient(t, func(w http.ResponseWriter, r *http.Request) {
		seenMethod, seenPath = r.Method, r.URL.Path
		seenIfMatch, seenKey = r.Header.Get("If-Match"), r.Header.Get("Idempotency-Key")
		w.Header().Set("Content-Type", "application/json")
		if r.Method == http.MethodPatch {
			w.Header().Set("ETag", `"v2-etag"`)
			_, _ = w.Write([]byte(`{
				"id": "` + auditTestTask + `",
				"project_id": "` + auditTestProject + `",
				"task_size": "small",
				"locked_contribution_policy_version_id": null,
				"locked_guide_version": null,
				"locked_review_policy_id": null,
				"locked_review_policy_generation": null,
				"locked_review_policy_hash": null,
				"locked_revision_policy_id": null,
				"locked_revision_policy_generation": null,
				"locked_revision_policy_hash": null,
				"locked_guide_source_snapshot_id": null,
				"locked_guide_source_snapshot_hash": null,
				"locked_effective_project_submission_artifact_policy_id": null,
				"locked_effective_project_submission_artifact_policy_hash": null,
				"locked_pre_submit_checker_policy_id": null,
				"locked_pre_submit_checker_bundle_hash": null,
				"source_type": "manual",
				"source_ref": null,
				"source_payload_hash": null,
				"import_batch_id": null,
				"external_task_id": null,
				"title": "Edited title",
				"description": "Instructions",
				"task_type": null,
				"difficulty": null,
				"skill_tags": [],
				"estimated_time_minutes": null,
				"status": "draft",
				"acceptance_criteria": null,
				"rejection_criteria": null,
				"deadline_at": null,
				"created_by": "` + auditTestActor + `",
				"assigned_to": null,
				"created_at": "` + auditTestTime + `",
				"updated_at": "` + auditTestTime + `"
			}`))
			return
		}
		_, _ = w.Write([]byte(`{
			"id": "` + auditTestTask + `",
			"project_id": "` + auditTestProject + `",
			"task_size": "small",
			"locked_contribution_policy_version_id": "` + auditTestPolicy + `",
			"locked_guide_version": "v1",
			"locked_review_policy_id": "` + auditTestPolicy + `",
			"locked_review_policy_generation": 1,
			"locked_review_policy_hash": "` + auditTestHash + `",
			"locked_revision_policy_id": "` + auditTestPolicy + `",
			"locked_revision_policy_generation": 1,
			"locked_revision_policy_hash": "` + auditTestHash + `",
			"locked_guide_source_snapshot_id": "` + auditTestPolicy + `",
			"locked_guide_source_snapshot_hash": "` + auditTestHash + `",
			"locked_effective_project_submission_artifact_policy_id": "` + auditTestPolicy + `",
			"locked_effective_project_submission_artifact_policy_hash": "` + auditTestHash + `",
			"locked_pre_submit_checker_policy_id": "` + auditTestPolicy + `",
			"locked_pre_submit_checker_bundle_hash": "` + auditTestHash + `",
			"source_type": "manual",
			"source_ref": null,
			"source_payload_hash": null,
			"import_batch_id": null,
			"external_task_id": null,
			"title": "Edited title",
			"description": "Instructions",
			"task_type": null,
			"difficulty": null,
			"skill_tags": [],
			"estimated_time_minutes": null,
			"status": "ready",
			"acceptance_criteria": null,
			"rejection_criteria": null,
			"deadline_at": null,
			"created_by": "` + auditTestActor + `",
			"assigned_to": null,
			"created_at": "` + auditTestTime + `",
			"updated_at": "` + auditTestTime + `"
		}`))
	})
	edited, err := client.EditDraftTask(context.Background(), auditTestProject, auditTestTask, `"v1-etag"`, json.RawMessage(`{"title":"Edited title"}`), auditTestKey)
	if err != nil {
		t.Fatalf("EditDraftTask failed: %v", err)
	}
	if seenMethod != http.MethodPatch || seenIfMatch != `"v1-etag"` || seenKey != auditTestKey || edited.Value.ETag != `"v2-etag"` {
		t.Fatalf("unexpected edit call/result: method=%s ifMatch=%s key=%s etag=%s", seenMethod, seenIfMatch, seenKey, edited.Value.ETag)
	}
	reason := "Ready for contributors"
	published, err := client.PublishTask(context.Background(), auditTestProject, auditTestTask, auditTestKey, &reason)
	if err != nil {
		t.Fatalf("PublishTask failed: %v", err)
	}
	if seenMethod != http.MethodPost || !strings.HasSuffix(seenPath, "/publish") || published.Value.Status != "ready" {
		t.Fatalf("unexpected publish call/result: method=%s path=%s status=%s", seenMethod, seenPath, published.Value.Status)
	}
}

func TestImportTaskBatchV2AndPublishTaskBatch(t *testing.T) {
	payload := []byte(`{"tasks":[{"title":"Task 1","description":"Body 1","deadline_at":"2026-12-01T12:00:00Z"}]}`)
	var seenBody []byte
	client, _ := newAuditTestClient(t, func(w http.ResponseWriter, r *http.Request) {
		seenBody, _ = io.ReadAll(r.Body)
		w.Header().Set("Content-Type", "application/json")
		if strings.HasSuffix(r.URL.Path, "/publish") {
			_, _ = w.Write([]byte(`{
				"project_id": "` + auditTestProject + `",
				"batch_id": "` + auditTestBatch + `",
				"operation": "publish",
				"row_count": 1,
				"tasks": [{
					"task_id": "` + auditTestTask + `",
					"row_index": 0,
					"status": "ready",
					"locked_guide_version": "v1",
					"locked_contribution_policy_version_id": "` + auditTestPolicy + `",
					"locked_context_hash": "` + auditTestHash + `"
				}]
			}`))
			return
		}
		w.WriteHeader(http.StatusCreated)
		_, _ = w.Write([]byte(`{
			"batch_id": "` + auditTestBatch + `",
			"project_id": "` + auditTestProject + `",
			"source_id": "` + auditTestSource + `",
			"sha256": "sha256:` + sha256Hex(payload) + `",
			"byte_count": ` + jsonNumber(len(payload)) + `,
			"schema_version": "workstream.task_import.v2",
			"mapping_version": "workstream.task_import.draft_mapping.v2",
			"label": null,
			"row_count": 1,
			"created_at": "` + auditTestTime + `",
			"tasks": [{
				"id": "` + auditTestTask + `",
				"project_id": "` + auditTestProject + `",
				"task_size": "small",
				"locked_contribution_policy_version_id": null,
				"locked_guide_version": null,
				"locked_review_policy_id": null,
				"locked_review_policy_generation": null,
				"locked_review_policy_hash": null,
				"locked_revision_policy_id": null,
				"locked_revision_policy_generation": null,
				"locked_revision_policy_hash": null,
				"locked_guide_source_snapshot_id": null,
				"locked_guide_source_snapshot_hash": null,
				"locked_effective_project_submission_artifact_policy_id": null,
				"locked_effective_project_submission_artifact_policy_hash": null,
				"locked_pre_submit_checker_policy_id": null,
				"locked_pre_submit_checker_bundle_hash": null,
				"source_type": "json_import",
				"source_ref": "task-import-source:` + auditTestSource + `",
				"source_payload_hash": "sha256:` + sha256Hex(payload) + `",
				"import_batch_id": "` + auditTestBatch + `",
				"external_task_id": null,
				"title": "Task 1",
				"description": "Body 1",
				"task_type": null,
				"difficulty": null,
				"skill_tags": [],
				"estimated_time_minutes": null,
				"status": "draft",
				"acceptance_criteria": null,
				"rejection_criteria": null,
				"deadline_at": "2026-12-01T12:00:00Z",
				"created_by": "` + auditTestActor + `",
				"assigned_to": null,
				"created_at": "` + auditTestTime + `",
				"updated_at": "` + auditTestTime + `"
			}]
		}`))
	})
	imported, err := client.ImportTaskBatch(context.Background(), auditTestProject, payload, auditTestKey)
	if err != nil {
		t.Fatalf("ImportTaskBatch failed: %v", err)
	}
	if string(seenBody) != string(payload) || imported.Value.Tasks[0].ExternalTaskID != nil {
		t.Fatalf("unexpected import request/result: body=%s tasks=%+v", string(seenBody), imported.Value.Tasks)
	}
	published, err := client.PublishTaskBatch(context.Background(), auditTestProject, auditTestBatch, auditTestKey, nil)
	if err != nil {
		t.Fatalf("PublishTaskBatch failed: %v", err)
	}
	if published.Value.Operation != "publish" || len(published.Value.Tasks) != 1 || published.Value.Tasks[0].Status != "ready" {
		t.Fatalf("unexpected batch publish result: %+v", published.Value)
	}
}

func TestAuditEventAllowsTaskPublishedAndTaskDraftEdited(t *testing.T) {
	for _, eventType := range []string{"TaskPublished", "TaskDraftEdited"} {
		decision := auditTestKey
		raw := json.RawMessage(`{
			"event_id": "` + auditTestTask + `",
			"event_type": "` + eventType + `",
			"from_status": "draft",
			"to_status": "ready",
			"actor_id": "` + auditTestActor + `",
			"created_at": "` + auditTestTime + `",
			"assignment_id": null,
			"authorization_decision_id": "` + decision + `"
		}`)
		var event AuditTaskEvent
		if err := json.Unmarshal(raw, &event); err != nil {
			t.Fatal(err)
		}
		if !validAuditEvent(raw, event) {
			t.Fatalf("expected %s to be a valid audit event", eventType)
		}
	}
}

func TestScreeningRemovedFromTaskFiltersButRetainedInTaskCounts(t *testing.T) {
	screening := "screening"
	if _, err := (TaskFilters{Status: &screening}).encode("limit=10"); err == nil {
		t.Fatal("expected screening to be rejected in TaskFilters")
	}
	counts := TaskStatusCounts{}
	for _, s := range taskCountStatuses {
		counts[s] = newBigInt(0)
	}
	if _, ok := validTaskCounts(counts); !ok {
		t.Fatal("expected validTaskCounts to accept all 9 backend TaskStatusCounts keys including screening")
	}
}
