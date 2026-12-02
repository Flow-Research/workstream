package api

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"
)

func TestIssueAdminAndProjectGrantsByTargetActorEmail(t *testing.T) {
	const (
		projectID = "01900000-0000-7000-8000-000000000002"
		actorID   = "01900000-0000-7000-8000-000000000001"
		grantID   = "01900000-0000-7000-8000-000000000003"
		qualID    = "01900000-0000-7000-8000-000000000004"
		key       = "01900000-0000-7000-8000-000000000005"
	)
	var hits int
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		hits++
		w.Header().Set("Content-Type", "application/json")
		switch r.URL.Path {
		case "/api/v1/admin-role-grants":
			w.WriteHeader(http.StatusCreated)
			_ = json.NewEncoder(w).Encode(map[string]any{
				"resource_type": "admin_role_grant",
				"resource_id":   grantID,
				"version":       1,
				"http_status":   201,
			})
		case "/api/v1/projects/" + projectID + "/role-grants":
			w.WriteHeader(http.StatusCreated)
			_ = json.NewEncoder(w).Encode(map[string]any{
				"id":                        grantID,
				"qualification_snapshot_id": qualID,
				"project_id":                projectID,
				"actor_profile_id":          actorID,
				"role":                      "submitter",
				"status":                    "active",
				"version":                   1,
			})
		default:
			w.WriteHeader(http.StatusNotFound)
		}
	}))
	defer srv.Close()

	client, err := New(srv.URL, "token")
	if err != nil {
		t.Fatalf("New: %v", err)
	}

	adminBody := json.RawMessage(`{"target_actor_email":"alice@example.test","role":"project_manager","scope_type":"project","scope_project_id":"` + projectID + `","reason":"Grant PM by email"}`)
	if _, err := client.IssueAdminGrant(context.Background(), adminBody, key); err != nil {
		t.Fatalf("IssueAdminGrant by email failed: %v", err)
	}
	adminBoth := json.RawMessage(`{"target_actor_profile_id":"` + actorID + `","target_actor_email":"alice@example.test","role":"project_manager","scope_type":"project","scope_project_id":"` + projectID + `","reason":"Both"}`)
	if _, err := client.IssueAdminGrant(context.Background(), adminBoth, key); err == nil {
		t.Fatal("expected IssueAdminGrant with both selectors to fail")
	}

	projBody := json.RawMessage(`{"target_actor_email":"bob@example.test","role":"submitter","qualification":{"skills_snapshot":{"availability":"unavailable","reference_ids":[],"unavailable_reason":"not_collected"},"reputation_snapshot":{"availability":"unavailable","reference_ids":[],"unavailable_reason":"not_collected"},"prior_project_work_refs":[],"external_expertise_refs":[]},"reason":"Grant submitter by email"}`)
	receipt, err := client.IssueProjectRole(context.Background(), projectID, projBody, key)
	if err != nil {
		t.Fatalf("IssueProjectRole by email failed: %v", err)
	}
	if receipt.Value.ActorProfileID != actorID {
		t.Fatalf("unexpected actor_profile_id: %s", receipt.Value.ActorProfileID)
	}
	projBoth := json.RawMessage(`{"target_actor_profile_id":"` + actorID + `","target_actor_email":"bob@example.test","role":"submitter","qualification":{"skills_snapshot":{"availability":"unavailable","reference_ids":[],"unavailable_reason":"not_collected"},"reputation_snapshot":{"availability":"unavailable","reference_ids":[],"unavailable_reason":"not_collected"},"prior_project_work_refs":[],"external_expertise_refs":[]},"reason":"Both"}`)
	if _, err := client.IssueProjectRole(context.Background(), projectID, projBoth, key); err == nil {
		t.Fatal("expected IssueProjectRole with both selectors to fail")
	}
	if hits != 2 {
		t.Fatalf("expected 2 upstream requests, got %d", hits)
	}
}
