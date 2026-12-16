package command

import (
	"bytes"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

const (
	cmdFinSourceID  = "019b9ba2-4100-7000-8000-000000000201"
	cmdFinProjectID = "019b9ba2-4100-7000-8000-000000000202"
	cmdFinBindingID = "019b9ba2-4100-7000-8000-000000000203"
	cmdFinPayeeID   = "019b9ba2-4100-7000-8000-000000000204"
	cmdFinContribID = "019b9ba2-4100-7000-8000-000000000205"
	cmdFinDestID    = "019b9ba2-4100-7000-8000-000000000206"
	cmdFinRuleID    = "019b9ba2-4100-7000-8000-000000000207"
	cmdFinObligID   = "019b9ba2-4100-7000-8000-000000000208"
	cmdFinAttemptID = "019b9ba2-4100-7000-8000-000000000209"
	cmdFinBankAccID = "019b9ba2-4100-7000-8000-000000000210"
	cmdFinDigest71  = "sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
)

func TestFinanceCommandsAll30Dispatch(t *testing.T) {
	statusByKey := map[string]int{
		"POST /api/v1/finance/me/bank-accounts":                                                                                201,
		"PUT /api/v1/finance/admin/source-instances/" + cmdFinSourceID:                                                         201,
		"PUT /api/v1/finance/admin/source-instances/" + cmdFinSourceID + "/bindings/" + cmdFinBindingID:                        201,
		"POST /api/v1/finance/admin/projects/" + cmdFinProjectID + "/payout-batches/release":                                   202,
		"POST /api/v1/finance/admin/source-instances/" + cmdFinSourceID + "/projects/" + cmdFinProjectID + "/payees":           201,
		"POST /api/v1/finance/admin/source-instances/" + cmdFinSourceID + "/projects/" + cmdFinProjectID + "/payees/" + cmdFinPayeeID + "/destinations": 201,
		"POST /api/v1/finance/admin/source-instances/" + cmdFinSourceID + "/projects/" + cmdFinProjectID + "/payees/" + cmdFinPayeeID + "/arrangements": 201,
		"POST /api/v1/finance/admin/rules/drafts":                                                                              201,
		"POST /api/v1/finance/admin/obligations/" + cmdFinObligID + "/fulfillment-authorizations":                              202,
	}

	var hitKeys []string
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		key := r.Method + " " + r.URL.Path
		hitKeys = append(hitKeys, key)
		w.Header().Set("Content-Type", "application/json")
		code := http.StatusOK
		if c, ok := statusByKey[key]; ok {
			code = c
		}
		w.WriteHeader(code)
		if r.URL.Path == "/api/v1/finance/admin/obligations" {
			_, _ = w.Write([]byte(`[]`))
		} else {
			_, _ = w.Write([]byte(`{"ok":true}`))
		}
	}))
	defer srv.Close()

	env := func(key string) string {
		switch key {
		case "WORKSTREAM_API_URL":
			return srv.URL
		case "WORKSTREAM_TOKEN":
			return "test-token"
		default:
			return ""
		}
	}

	invocations := [][]string{
		{"finance", "me", "earnings"},
		{"finance", "me", "banks"},
		{"finance", "me", "bank-accounts", "list"},
		{"finance", "me", "bank-accounts", "add", "--bank-code", "058", "--account-number", "0123456789"},
		{"finance", "me", "bank-accounts", "set-default", cmdFinBankAccID},
		{"finance", "me", "bank-accounts", "remove", cmdFinBankAccID},
		{"finance", "source", "get", cmdFinSourceID},
		{"finance", "source", "configure", cmdFinSourceID, "--enabled=true"},
		{"finance", "bindings", "list", cmdFinSourceID, "--project-id", cmdFinProjectID},
		{"finance", "bindings", "configure", cmdFinSourceID, cmdFinBindingID, "--unit-code", "NGN", "--enabled=true"},
		{"finance", "execution", "set", cmdFinProjectID, "--source-instance-id", cmdFinSourceID, "--enabled=true", "--expected-revision", "1", "--payout-cadence", "weekly"},
		{"finance", "payout-batches", "preview", cmdFinProjectID},
		{"finance", "payout-batches", "release", cmdFinProjectID, "--max-total-kobo", "100000"},
		{"finance", "payees", "create", cmdFinSourceID, cmdFinProjectID, "--contributor-id", cmdFinContribID, "--verification-reference", "kyc-1"},
		{"finance", "payees", "get", cmdFinSourceID, cmdFinProjectID, cmdFinPayeeID},
		{"finance", "payees", "suspend", cmdFinSourceID, cmdFinProjectID, cmdFinPayeeID, "--suspended=true", "--reason", "hold"},
		{"finance", "destinations", "create", cmdFinSourceID, cmdFinProjectID, cmdFinPayeeID, "--recipient-code", "RCP_1234", "--verification-reference", "ver-1"},
		{"finance", "destinations", "activate", cmdFinSourceID, cmdFinProjectID, cmdFinPayeeID, cmdFinDestID, "--expected-destination-digest", cmdFinDigest71},
		{"finance", "destinations", "revoke", cmdFinSourceID, cmdFinProjectID, cmdFinPayeeID, cmdFinDestID, "--reason", "rotated"},
		{"finance", "arrangements", "create", cmdFinSourceID, cmdFinProjectID, cmdFinPayeeID, "--instrument-type", "money", "--unit-code", "NGN", "--mode", "money_ngn"},
		{"finance", "rules", "create-draft", "--source-instance-id", cmdFinSourceID, "--project-id", cmdFinProjectID, "--instrument-type", "money", "--unit-code", "NGN", "--points-credit-enabled=false"},
		{"finance", "rules", "get", cmdFinRuleID},
		{"finance", "rules", "update-draft", cmdFinRuleID, "--expected-revision", "1", "--points-credit-enabled=true", "--ngn-per-point", "50"},
		{"finance", "rules", "publish", cmdFinRuleID, "--expected-revision", "2"},
		{"finance", "obligations", "list", "--project-id", cmdFinProjectID},
		{"finance", "obligations", "get", cmdFinObligID},
		{"finance", "obligations", "plan", cmdFinObligID},
		{"finance", "obligations", "replace-plan", cmdFinObligID, "--expected-plan-hash", cmdFinDigest71, "--reason", "destination_change"},
		{"finance", "obligations", "authorize", cmdFinObligID, "--expected-plan-hash", cmdFinDigest71, "--expected-source-award-digest", cmdFinDigest71, "--prior-payment-checked=true", "--prior-payment-result", "not_fulfilled", "--verification-reference", "ver-1"},
		{"finance", "transfers", "submit-otp", cmdFinAttemptID, "--expected-attempt-revision", "1", "--otp", "123456"},
	}

	if len(invocations) != 30 {
		t.Fatalf("expected 30 CLI commands, got %d", len(invocations))
	}

	for _, args := range invocations {
		var stdout, stderr bytes.Buffer
		code := Run(args, &stdout, &stderr, env, "test")
		if code != 0 {
			t.Fatalf("command %v exited %d: stdout=%q stderr=%q", args, code, stdout.String(), stderr.String())
		}
	}
	if len(hitKeys) != 30 {
		t.Fatalf("expected 30 HTTP hits, got %d", len(hitKeys))
	}
}

func TestFinanceCommandsRejectMissingRequiredFlags(t *testing.T) {
	var stdout, stderr bytes.Buffer
	code := Run([]string{"finance", "me", "bank-accounts", "add"}, &stdout, &stderr, func(string) string { return "" }, "test")
	if code != 2 {
		t.Fatalf("expected exit 2, got %d (%s)", code, stderr.String())
	}
	if !strings.Contains(stderr.String(), "--bank-code is required") {
		t.Fatalf("unexpected stderr: %s", stderr.String())
	}

	stdout.Reset()
	stderr.Reset()
	code = Run([]string{"finance", "transfers", "submit-otp", cmdFinAttemptID}, &stdout, &stderr, func(string) string { return "" }, "test")
	if code != 2 {
		t.Fatalf("expected exit 2, got %d (%s)", code, stderr.String())
	}
	if !strings.Contains(stderr.String(), "--expected-attempt-revision is required") {
		t.Fatalf("unexpected stderr: %s", stderr.String())
	}
}
