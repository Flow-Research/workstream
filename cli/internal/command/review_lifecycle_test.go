package command

import (
	"bytes"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"
)

func TestOperationsReviewLifecycleCommands(t *testing.T) {
	idemKey := "0194f0f0-0000-7000-8000-000000000101"
	singletonID := "0194f0f0-0000-7000-8000-000000000102"
	decisionID := "0194f0f0-0000-7000-8000-000000000103"
	calls := 0

	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		switch r.URL.Path {
		case "/api/v1/operations/review-lifecycle":
			_, _ = w.Write([]byte(`{"singleton_id":"` + singletonID + `","phase":"disabled","generation":0,"new_effects_enabled":false,"allowed_next_phases":["shadow"],"created_at":"2026-12-15T00:00:00Z"}`))
		case "/api/v1/operations/review-lifecycle/transition":
			calls++
			switch calls {
			case 1:
				w.WriteHeader(http.StatusCreated)
				_, _ = w.Write([]byte(`{"operation_id":"` + idemKey + `","singleton_id":"` + singletonID + `","previous_phase":"disabled","phase":"shadow","generation":1,"new_effects_enabled":false,"authorization_decision_event_id":"` + decisionID + `","created_at":"2026-12-15T00:00:01Z","replayed":false}`))
			case 2:
				w.WriteHeader(http.StatusOK)
				_, _ = w.Write([]byte(`{"operation_id":"` + idemKey + `","singleton_id":"` + singletonID + `","previous_phase":"disabled","phase":"shadow","generation":1,"new_effects_enabled":false,"authorization_decision_event_id":"` + decisionID + `","created_at":"2026-12-15T00:00:01Z","replayed":true}`))
			case 3:
				w.WriteHeader(http.StatusForbidden)
				_, _ = w.Write([]byte(`{"error":{"code":"forbidden","message":"Active system-scoped Operator authority is required.","retryable":false}}`))
			default:
				w.WriteHeader(http.StatusConflict)
				_, _ = w.Write([]byte(`{"error":{"code":"lifecycle_transition_conflict","message":"lifecycle operation conflicts","retryable":false}}`))
			}
		default:
			w.WriteHeader(http.StatusNotFound)
		}
	}))
	defer server.Close()

	env := func(name string) string {
		switch name {
		case "WORKSTREAM_API_URL":
			return server.URL
		case "WORKSTREAM_TOKEN":
			return "operator-token"
		default:
			return ""
		}
	}

	var out, errs bytes.Buffer
	code := Run([]string{"operations", "review", "lifecycle", "transition", "--current-phase", "disabled"}, &out, &errs, env, "test")
	if code != 2 || !bytes.Contains(errs.Bytes(), []byte("invalid_arguments")) {
		t.Fatalf("expected exit 2 invalid_arguments for missing flags, got code=%d stderr=%s", code, errs.String())
	}

	out.Reset()
	errs.Reset()
	if code := Run([]string{"operations", "review", "lifecycle", "status"}, &out, &errs, env, "test"); code != 0 {
		t.Fatalf("status command failed: code=%d stderr=%s", code, errs.String())
	}
	var statusPayload map[string]any
	if err := json.Unmarshal(out.Bytes(), &statusPayload); err != nil || statusPayload["phase"] != "disabled" {
		t.Fatalf("unexpected status stdout: %s (%v)", out.String(), err)
	}

	args := []string{
		"operations", "review", "lifecycle", "transition",
		"--expected-generation", "0",
		"--current-phase", "disabled",
		"--target-phase", "shadow",
		"--reason", "Enable shadow",
		"--idempotency-key", idemKey,
	}
	out.Reset()
	errs.Reset()
	if code := Run(args, &out, &errs, env, "test"); code != 0 || !bytes.Contains(out.Bytes(), []byte(`"replayed":false`)) {
		t.Fatalf("transition (201) failed: code=%d out=%s err=%s", code, out.String(), errs.String())
	}

	out.Reset()
	errs.Reset()
	if code := Run(args, &out, &errs, env, "test"); code != 0 || !bytes.Contains(out.Bytes(), []byte(`"replayed":true`)) {
		t.Fatalf("transition replay (200) failed: code=%d out=%s err=%s", code, out.String(), errs.String())
	}

	out.Reset()
	errs.Reset()
	if code := Run(args, &out, &errs, env, "test"); code == 0 || !bytes.Contains(errs.Bytes(), []byte("forbidden")) {
		t.Fatalf("expected 403 forbidden error, got code=%d stderr=%s", code, errs.String())
	}

	out.Reset()
	errs.Reset()
	if code := Run(args, &out, &errs, env, "test"); code == 0 || !bytes.Contains(errs.Bytes(), []byte("lifecycle_transition_conflict")) {
		t.Fatalf("expected 409 conflict error, got code=%d stderr=%s", code, errs.String())
	}
}
