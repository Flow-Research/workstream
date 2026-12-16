package api

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestReviewClientEndpointsAndDownload(t *testing.T) {
	projectID := "0194f0f0-0000-7000-8000-000000000000"
	leaseID := "0194f0f0-0000-7000-8000-000000000001"
	idemKey := "0194f0f0-0000-7000-8000-000000000002"
	packetID := "0194f0f0-0000-7000-8000-000000000003"
	queueEntryID := "0194f0f0-0000-7000-8000-000000000004"

	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/api/v1/reviews/current":
			if r.URL.Query().Get("project_id") != projectID {
				t.Fatalf("missing project_id query param")
			}
			w.Header().Set("Content-Type", "application/json")
			_, _ = w.Write([]byte(`{"selection":"none"}`))
		case "/api/v1/reviews/claim":
			if r.Header.Get("Idempotency-Key") != idemKey {
				t.Fatalf("missing Idempotency-Key")
			}
			w.Header().Set("Content-Type", "application/json")
			w.WriteHeader(http.StatusCreated)
			_, _ = w.Write([]byte(`{"lease_id":"` + leaseID + `"}`))
		case "/api/v1/reviews/leases/" + leaseID + "/packet/submission":
			w.Header().Set("Content-Type", "application/zip")
			w.Header().Set("X-Workstream-Review-Packet-Id", packetID)
			_, _ = w.Write([]byte("PK\x03\x04test-zip-bytes"))
		default:
			w.WriteHeader(http.StatusNotFound)
		}
	}))
	defer server.Close()

	client, err := New(server.URL, "test-token")
	if err != nil {
		t.Fatalf("New client: %v", err)
	}
	cur, err := client.ReviewCurrent(context.Background(), projectID)
	if err != nil || string(cur.Raw) != `{"selection":"none"}` {
		t.Fatalf("ReviewCurrent failed: %v (%s)", err, string(cur.Raw))
	}
	claimed, err := client.ReviewClaim(context.Background(), idemKey, queueEntryID, projectID)
	if err != nil || len(claimed.Raw) == 0 {
		t.Fatalf("ReviewClaim failed: %v", err)
	}
	outPath := filepath.Join(t.TempDir(), "sub.zip")
	receipt, err := client.DownloadReviewSubmission(context.Background(), leaseID, outPath)
	if err != nil {
		t.Fatalf("DownloadReviewSubmission failed: %v", err)
	}
	if receipt.PacketID != packetID || receipt.Bytes != 18 {
		t.Fatalf("unexpected download receipt: %+v", receipt)
	}
	data, err := os.ReadFile(outPath)
	if err != nil || string(data) != "PK\x03\x04test-zip-bytes" {
		t.Fatalf("unexpected downloaded bytes: %q (%v)", string(data), err)
	}
}

func TestAdminReviewLifecycleClientEndpoints(t *testing.T) {
	idemKey := "0194f0f0-0000-7000-8000-000000000009"
	singletonID := "0194f0f0-0000-7000-8000-000000000098"
	decisionID := "0194f0f0-0000-7000-8000-000000000097"
	transitionCalls := 0

	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		switch r.URL.Path {
		case "/api/v1/operations/review-lifecycle":
			if r.Method != http.MethodGet {
				t.Fatalf("expected GET, got %s", r.Method)
			}
			_, _ = w.Write([]byte(`{"singleton_id":"` + singletonID + `","phase":"disabled","generation":0,"new_effects_enabled":false,"allowed_next_phases":["shadow"],"created_at":"2026-12-15T00:00:00Z"}`))
		case "/api/v1/operations/review-lifecycle/transition":
			if r.Method != http.MethodPost {
				t.Fatalf("expected POST, got %s", r.Method)
			}
			if r.Header.Get("Idempotency-Key") != idemKey {
				t.Fatalf("missing Idempotency-Key")
			}
			var decoded map[string]any
			if err := json.NewDecoder(r.Body).Decode(&decoded); err != nil {
				t.Fatalf("decode POST body: %v", err)
			}
			if decoded["expected_generation"] != float64(0) ||
				decoded["current_phase"] != "disabled" ||
				decoded["target_phase"] != "shadow" ||
				decoded["reason"] != "Enter shadow" {
				t.Fatalf("unexpected POST body: %#v", decoded)
			}
			transitionCalls++
			switch transitionCalls {
			case 1:
				w.WriteHeader(http.StatusCreated)
				_, _ = w.Write([]byte(`{"operation_id":"` + idemKey + `","singleton_id":"` + singletonID + `","previous_phase":"disabled","phase":"shadow","generation":1,"new_effects_enabled":false,"authorization_decision_event_id":"` + decisionID + `","created_at":"2026-12-15T00:00:01Z","replayed":false}`))
			case 2:
				w.WriteHeader(http.StatusOK)
				_, _ = w.Write([]byte(`{"operation_id":"` + idemKey + `","singleton_id":"` + singletonID + `","previous_phase":"disabled","phase":"shadow","generation":1,"new_effects_enabled":false,"authorization_decision_event_id":"` + decisionID + `","created_at":"2026-12-15T00:00:01Z","replayed":true}`))
			case 3:
				w.WriteHeader(http.StatusForbidden)
				_, _ = w.Write([]byte(`{"error":{"code":"forbidden","message":"Active system-scoped Operator authority is required.","retryable":false}}`))
			case 4:
				w.WriteHeader(http.StatusConflict)
				_, _ = w.Write([]byte(`{"error":{"code":"lifecycle_transition_conflict","message":"lifecycle operation conflicts","retryable":false}}`))
			case 5:
				w.WriteHeader(http.StatusServiceUnavailable)
				_, _ = w.Write([]byte(`{"error":{"code":"lifecycle_unavailable","message":"unavailable","retryable":true}}`))
			default:
				w.WriteHeader(http.StatusCreated)
				_, _ = w.Write([]byte(`{"operation_id":"0194f0f0-0000-7000-8000-000000000000","singleton_id":"` + singletonID + `","phase":"shadow","generation":1,"replayed":false}`))
			}
		default:
			w.WriteHeader(http.StatusNotFound)
		}
	}))
	defer server.Close()

	client, err := New(server.URL, "test-token")
	if err != nil {
		t.Fatalf("New client: %v", err)
	}
	status, err := client.AdminReviewLifecycleStatus(context.Background())
	if err != nil || len(status.Raw) == 0 {
		t.Fatalf("AdminReviewLifecycleStatus failed: %v", err)
	}
	tr1, err := client.AdminReviewLifecycleTransition(context.Background(), idemKey, 0, "disabled", "shadow", "Enter shadow")
	if err != nil || !strings.Contains(string(tr1.Raw), `"replayed":false`) {
		t.Fatalf("AdminReviewLifecycleTransition (201) failed: %v (%s)", err, string(tr1.Raw))
	}
	tr2, err := client.AdminReviewLifecycleTransition(context.Background(), idemKey, 0, "disabled", "shadow", "Enter shadow")
	if err != nil || !strings.Contains(string(tr2.Raw), `"replayed":true`) {
		t.Fatalf("AdminReviewLifecycleTransition replay (200) failed: %v (%s)", err, string(tr2.Raw))
	}

	var failure *Failure
	if _, err := client.AdminReviewLifecycleTransition(context.Background(), idemKey, 0, "disabled", "shadow", "Enter shadow"); !errors.As(err, &failure) || failure.Status != 403 || failure.Code != "forbidden" || failure.OutcomeUnknown {
		t.Fatalf("expected 403 forbidden (OutcomeUnknown=false), got %v", err)
	}
	if _, err := client.AdminReviewLifecycleTransition(context.Background(), idemKey, 0, "disabled", "shadow", "Enter shadow"); !errors.As(err, &failure) || failure.Status != 409 || failure.Code != "lifecycle_transition_conflict" || failure.OutcomeUnknown {
		t.Fatalf("expected 409 conflict, got %v", err)
	}
	if _, err := client.AdminReviewLifecycleTransition(context.Background(), idemKey, 0, "disabled", "shadow", "Enter shadow"); !errors.As(err, &failure) || failure.Status != 503 || failure.Code != "lifecycle_unavailable" || !failure.OutcomeUnknown {
		t.Fatalf("expected 503 unavailable with OutcomeUnknown=true, got %v", err)
	}
	if _, err := client.AdminReviewLifecycleTransition(context.Background(), idemKey, 0, "disabled", "shadow", "Enter shadow"); !errors.As(err, &failure) || failure.Code != "invalid_api_response" || !failure.OutcomeUnknown {
		t.Fatalf("expected invalid_api_response on operation_id mismatch, got %v", err)
	}

	if _, err := client.AdminReviewLifecycleTransition(context.Background(), "not-a-uuid", 0, "disabled", "shadow", "x"); err == nil {
		t.Fatalf("expected error on invalid UUID")
	}
	if _, err := client.AdminReviewLifecycleTransition(context.Background(), idemKey, 0, "disabled", "disabled", "x"); err == nil {
		t.Fatalf("expected error on identical phases")
	}
	if _, err := client.AdminReviewLifecycleTransition(context.Background(), idemKey, -1, "disabled", "shadow", "x"); err == nil {
		t.Fatalf("expected error on negative generation")
	}
	if _, err := client.AdminReviewLifecycleTransition(context.Background(), idemKey, 0, "shadow", "live", "x"); err == nil {
		t.Fatalf("expected error on gen=0 non-disabled phase")
	}
	if _, err := client.AdminReviewLifecycleTransition(context.Background(), idemKey, 0, "unknown", "shadow", "x"); err == nil {
		t.Fatalf("expected error on invalid phase")
	}
	if _, err := client.AdminReviewLifecycleTransition(context.Background(), idemKey, 0, "disabled", "shadow", "   "); err == nil {
		t.Fatalf("expected error on blank reason")
	}
	if _, err := client.AdminReviewLifecycleTransition(context.Background(), idemKey, 0, "disabled", "shadow", strings.Repeat("a", 513)); err == nil {
		t.Fatalf("expected error on >512 rune reason")
	}
}
