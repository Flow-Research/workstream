package api

import (
	"context"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

const (
	finSourceID  = "019b9ba2-4100-7000-8000-000000000101"
	finProjectID = "019b9ba2-4100-7000-8000-000000000102"
	finBindingID = "019b9ba2-4100-7000-8000-000000000103"
	finPayeeID   = "019b9ba2-4100-7000-8000-000000000104"
	finContribID = "019b9ba2-4100-7000-8000-000000000105"
	finDestID    = "019b9ba2-4100-7000-8000-000000000106"
	finRuleID    = "019b9ba2-4100-7000-8000-000000000107"
	finObligID   = "019b9ba2-4100-7000-8000-000000000108"
	finAttemptID = "019b9ba2-4100-7000-8000-000000000109"
	finBankAccID = "019b9ba2-4100-7000-8000-000000000110"
	finDigest71  = "sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
)

func TestFinanceClientAll30Endpoints(t *testing.T) {
	type captured struct {
		method string
		path   string
		query  string
		body   string
	}
	var got captured
	statusToReturn := http.StatusOK
	bodyToReturn := `{"ok":true}`

	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		raw, _ := io.ReadAll(r.Body)
		got = captured{
			method: r.Method,
			path:   r.URL.Path,
			query:  r.URL.RawQuery,
			body:   strings.TrimSpace(string(raw)),
		}
		if r.Header.Get("Authorization") != "Bearer test-token" {
			t.Errorf("missing bearer header")
		}
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(statusToReturn)
		_, _ = w.Write([]byte(bodyToReturn))
	}))
	defer srv.Close()

	c, err := New(srv.URL, "test-token")
	if err != nil {
		t.Fatal(err)
	}
	ctx := context.Background()

	strPtr := func(s string) *string { return &s }
	intPtr := func(i int) *int { return &i }
	int64Ptr := func(i int64) *int64 { return &i }
	boolPtr := func(b bool) *bool { return &b }

	cases := []struct {
		name       string
		status     int
		respBody   string
		call       func() (RawJSONResult, error)
		wantMethod string
		wantPath   string
		wantQuery  string
		checkBody  func(t *testing.T, raw string)
	}{
		// 6 /me/* routes
		{
			name: "me_earnings", status: 200,
			call:       func() (RawJSONResult, error) { return c.FinanceMeEarnings(ctx) },
			wantMethod: "GET", wantPath: "/api/v1/finance/me/earnings",
		},
		{
			name: "me_banks", status: 200,
			call:       func() (RawJSONResult, error) { return c.FinanceMeBanks(ctx) },
			wantMethod: "GET", wantPath: "/api/v1/finance/me/banks",
		},
		{
			name: "me_bank_accounts_list", status: 200,
			call:       func() (RawJSONResult, error) { return c.FinanceMeBankAccountsList(ctx) },
			wantMethod: "GET", wantPath: "/api/v1/finance/me/bank-accounts",
		},
		{
			name: "me_bank_accounts_add", status: 201,
			call:       func() (RawJSONResult, error) { return c.FinanceMeBankAccountsAdd(ctx, "058", "0123456789", true) },
			wantMethod: "POST", wantPath: "/api/v1/finance/me/bank-accounts",
			checkBody: func(t *testing.T, raw string) {
				var m map[string]any
				if err := json.Unmarshal([]byte(raw), &m); err != nil {
					t.Fatal(err)
				}
				if m["bank_code"] != "058" || m["account_number"] != "0123456789" || m["set_as_default"] != true {
					t.Fatalf("unexpected body: %s", raw)
				}
			},
		},
		{
			name: "me_bank_accounts_set_default", status: 200,
			call:       func() (RawJSONResult, error) { return c.FinanceMeBankAccountsSetDefault(ctx, finBankAccID) },
			wantMethod: "POST", wantPath: "/api/v1/finance/me/bank-accounts/" + finBankAccID + "/default",
		},
		{
			name: "me_bank_accounts_revoke", status: 200,
			call:       func() (RawJSONResult, error) { return c.FinanceMeBankAccountsRevoke(ctx, finBankAccID) },
			wantMethod: "DELETE", wantPath: "/api/v1/finance/me/bank-accounts/" + finBankAccID,
		},
		// 24 /admin/* routes
		{
			name: "source_get", status: 200,
			call:       func() (RawJSONResult, error) { return c.FinanceSourceGet(ctx, finSourceID) },
			wantMethod: "GET", wantPath: "/api/v1/finance/admin/source-instances/" + finSourceID,
		},
		{
			name: "source_configure_null_rev", status: 201,
			call:       func() (RawJSONResult, error) { return c.FinanceSourceConfigure(ctx, finSourceID, true, nil) },
			wantMethod: "PUT", wantPath: "/api/v1/finance/admin/source-instances/" + finSourceID,
			checkBody: func(t *testing.T, raw string) {
				if !strings.Contains(raw, `"expected_revision":null`) {
					t.Fatalf("expected explicit null expected_revision, got %s", raw)
				}
			},
		},
		{
			name: "bindings_list", status: 200,
			call:       func() (RawJSONResult, error) { return c.FinanceBindingsList(ctx, finSourceID, finProjectID) },
			wantMethod: "GET", wantPath: "/api/v1/finance/admin/source-instances/" + finSourceID + "/bindings",
			wantQuery: "project_id=" + finProjectID,
		},
		{
			name: "binding_configure_null_rev", status: 201,
			call: func() (RawJSONResult, error) {
				return c.FinanceBindingConfigure(ctx, finSourceID, finBindingID, "NGN", true, nil)
			},
			wantMethod: "PUT", wantPath: "/api/v1/finance/admin/source-instances/" + finSourceID + "/bindings/" + finBindingID,
			checkBody: func(t *testing.T, raw string) {
				if !strings.Contains(raw, `"expected_revision":null`) || !strings.Contains(raw, `"unit_code":"NGN"`) {
					t.Fatalf("unexpected body: %s", raw)
				}
			},
		},
		{
			name: "project_execution_set", status: 200,
			call: func() (RawJSONResult, error) {
				return c.FinanceProjectExecutionSet(ctx, finProjectID, FinanceProjectExecutionInput{
					SourceInstanceID:      finSourceID,
					Enabled:               true,
					ExpectedRevision:      1,
					PayoutCadence:         strPtr("weekly"),
					PayoutCutoffWeekday:   intPtr(4),
					PayoutCutoffHourUTC:   intPtr(18),
					PayoutCutoffMinuteUTC: intPtr(0),
				})
			},
			wantMethod: "POST", wantPath: "/api/v1/finance/admin/projects/" + finProjectID + "/execution",
		},
		{
			name: "payout_batch_preview", status: 200,
			call: func() (RawJSONResult, error) {
				return c.FinancePayoutBatchPreview(ctx, finProjectID, "2026-12-18T18:00:00Z")
			},
			wantMethod: "GET", wantPath: "/api/v1/finance/admin/projects/" + finProjectID + "/payout-batches/preview",
			wantQuery: "cutoff_at=2026-12-18T18%3A00%3A00Z",
		},
		{
			name: "payout_batch_release", status: 202,
			call: func() (RawJSONResult, error) {
				return c.FinancePayoutBatchRelease(ctx, finProjectID, FinancePayoutBatchReleaseInput{
					MaxTotalKobo:        int64Ptr(500000),
					PriorPaymentChecked: boolPtr(true),
					PriorPaymentResult:  strPtr("not_fulfilled"),
				})
			},
			wantMethod: "POST", wantPath: "/api/v1/finance/admin/projects/" + finProjectID + "/payout-batches/release",
		},
		{
			name: "payee_create", status: 201,
			call: func() (RawJSONResult, error) {
				return c.FinancePayeeCreate(ctx, finSourceID, finProjectID, finContribID, "kyc-001")
			},
			wantMethod: "POST", wantPath: "/api/v1/finance/admin/source-instances/" + finSourceID + "/projects/" + finProjectID + "/payees",
		},
		{
			name: "payee_get", status: 200,
			call:       func() (RawJSONResult, error) { return c.FinancePayeeGet(ctx, finSourceID, finProjectID, finPayeeID) },
			wantMethod: "GET", wantPath: "/api/v1/finance/admin/source-instances/" + finSourceID + "/projects/" + finProjectID + "/payees/" + finPayeeID,
		},
		{
			name: "payee_suspend", status: 200,
			call: func() (RawJSONResult, error) {
				return c.FinancePayeeSuspend(ctx, finSourceID, finProjectID, finPayeeID, true, "compliance hold")
			},
			wantMethod: "POST", wantPath: "/api/v1/finance/admin/source-instances/" + finSourceID + "/projects/" + finProjectID + "/payees/" + finPayeeID + "/suspension",
		},
		{
			name: "destination_create", status: 201,
			call: func() (RawJSONResult, error) {
				return c.FinanceDestinationCreate(ctx, finSourceID, finProjectID, finPayeeID, "RCP_123456", "NGN", "ver-1")
			},
			wantMethod: "POST", wantPath: "/api/v1/finance/admin/source-instances/" + finSourceID + "/projects/" + finProjectID + "/payees/" + finPayeeID + "/destinations",
		},
		{
			name: "destination_activate", status: 200,
			call: func() (RawJSONResult, error) {
				return c.FinanceDestinationActivate(ctx, finSourceID, finProjectID, finPayeeID, finDestID, finDigest71)
			},
			wantMethod: "POST", wantPath: "/api/v1/finance/admin/source-instances/" + finSourceID + "/projects/" + finProjectID + "/payees/" + finPayeeID + "/destinations/" + finDestID + "/activation",
		},
		{
			name: "destination_revoke", status: 200,
			call: func() (RawJSONResult, error) {
				return c.FinanceDestinationRevoke(ctx, finSourceID, finProjectID, finPayeeID, finDestID, "rotated")
			},
			wantMethod: "POST", wantPath: "/api/v1/finance/admin/source-instances/" + finSourceID + "/projects/" + finProjectID + "/payees/" + finPayeeID + "/destinations/" + finDestID + "/revocation",
		},
		{
			name: "arrangement_create_nulls", status: 201,
			call: func() (RawJSONResult, error) {
				return c.FinanceArrangementCreate(ctx, finSourceID, finProjectID, finPayeeID, FinanceArrangementCreateInput{
					InstrumentType: "money", UnitCode: "NGN", Mode: "money_ngn",
				})
			},
			wantMethod: "POST", wantPath: "/api/v1/finance/admin/source-instances/" + finSourceID + "/projects/" + finProjectID + "/payees/" + finPayeeID + "/arrangements",
			checkBody: func(t *testing.T, raw string) {
				for _, k := range []string{`"destination_id":null`, `"agreement_reference":null`, `"agreement_sha256":null`, `"expected_active_arrangement_id":null`} {
					if !strings.Contains(raw, k) {
						t.Fatalf("expected %s in %s", k, raw)
					}
				}
			},
		},
		{
			name: "rule_draft_create", status: 201,
			call: func() (RawJSONResult, error) {
				return c.FinanceRuleDraftCreate(ctx, finSourceID, finProjectID, "money", "NGN", false, nil)
			},
			wantMethod: "POST", wantPath: "/api/v1/finance/admin/rules/drafts",
			checkBody: func(t *testing.T, raw string) {
				if !strings.Contains(raw, `"ngn_per_point":null`) {
					t.Fatalf("expected explicit null ngn_per_point, got %s", raw)
				}
			},
		},
		{
			name: "rule_get", status: 200,
			call:       func() (RawJSONResult, error) { return c.FinanceRuleGet(ctx, finRuleID) },
			wantMethod: "GET", wantPath: "/api/v1/finance/admin/rules/" + finRuleID,
		},
		{
			name: "rule_draft_update", status: 200,
			call: func() (RawJSONResult, error) {
				return c.FinanceRuleDraftUpdate(ctx, finRuleID, 1, true, strPtr("100.00"))
			},
			wantMethod: "PUT", wantPath: "/api/v1/finance/admin/rules/" + finRuleID,
		},
		{
			name: "rule_publish", status: 200,
			call:       func() (RawJSONResult, error) { return c.FinanceRulePublish(ctx, finRuleID, 2, nil) },
			wantMethod: "POST", wantPath: "/api/v1/finance/admin/rules/" + finRuleID + "/publication",
			checkBody: func(t *testing.T, raw string) {
				if !strings.Contains(raw, `"expected_active_rule_id":null`) {
					t.Fatalf("expected explicit null expected_active_rule_id, got %s", raw)
				}
			},
		},
		{
			name: "obligations_list", status: 200, respBody: `[{"obligation_id":"` + finObligID + `"}]`,
			call:       func() (RawJSONResult, error) { return c.FinanceObligationsList(ctx, finProjectID, "planned", 25) },
			wantMethod: "GET", wantPath: "/api/v1/finance/admin/obligations",
			wantQuery: "limit=25&project_id=" + finProjectID + "&status=planned",
		},
		{
			name: "obligation_get", status: 200,
			call:       func() (RawJSONResult, error) { return c.FinanceObligationGet(ctx, finObligID) },
			wantMethod: "GET", wantPath: "/api/v1/finance/admin/obligations/" + finObligID,
		},
		{
			name: "obligation_plan", status: 200,
			call:       func() (RawJSONResult, error) { return c.FinanceObligationPlan(ctx, finObligID) },
			wantMethod: "POST", wantPath: "/api/v1/finance/admin/obligations/" + finObligID + "/planning",
			checkBody: func(t *testing.T, raw string) {
				if raw != "{}" {
					t.Fatalf("expected {}, got %q", raw)
				}
			},
		},
		{
			name: "obligation_replace_plan", status: 200,
			call: func() (RawJSONResult, error) {
				return c.FinanceObligationReplacePlan(ctx, finObligID, finDigest71, "destination_change")
			},
			wantMethod: "POST", wantPath: "/api/v1/finance/admin/obligations/" + finObligID + "/plan-replacements",
		},
		{
			name: "obligation_authorize", status: 202,
			call: func() (RawJSONResult, error) {
				return c.FinanceObligationAuthorize(ctx, finObligID, FinanceObligationAuthorizeInput{
					ExpectedPlanHash:          finDigest71,
					ExpectedSourceAwardDigest: finDigest71,
					PriorPaymentChecked:       true,
					PriorPaymentResult:        "not_fulfilled",
					VerificationReference:     "verify-001",
				})
			},
			wantMethod: "POST", wantPath: "/api/v1/finance/admin/obligations/" + finObligID + "/fulfillment-authorizations",
			checkBody: func(t *testing.T, raw string) {
				for _, k := range []string{`"agreement_reference":null`, `"agreement_sha256":null`, `"expected_previous_attempt_id":null`} {
					if !strings.Contains(raw, k) {
						t.Fatalf("expected %s in %s", k, raw)
					}
				}
			},
		},
		{
			name: "transfer_submit_otp", status: 200,
			call:       func() (RawJSONResult, error) { return c.FinanceTransferSubmitOTP(ctx, finAttemptID, 1, "987654") },
			wantMethod: "POST", wantPath: "/api/v1/finance/admin/transfer-attempts/" + finAttemptID + "/otp",
		},
	}

	if len(cases) != 30 {
		t.Fatalf("expected 30 endpoint cases, got %d", len(cases))
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			statusToReturn = tc.status
			if tc.respBody != "" {
				bodyToReturn = tc.respBody
			} else {
				bodyToReturn = `{"ok":true}`
			}
			res, err := tc.call()
			if err != nil {
				t.Fatalf("unexpected error: %v", err)
			}
			if len(res.Raw) == 0 {
				t.Fatalf("expected raw json response")
			}
			if got.method != tc.wantMethod || got.path != tc.wantPath || got.query != tc.wantQuery {
				t.Fatalf("got %s %s?%s, want %s %s?%s", got.method, got.path, got.query, tc.wantMethod, tc.wantPath, tc.wantQuery)
			}
			if tc.checkBody != nil {
				tc.checkBody(t, got.body)
			}
		})
	}
}

func TestFinanceClientValidationAndMutationUncertainty(t *testing.T) {
	status := http.StatusServiceUnavailable
	contentType := "application/json"
	respBody := `{"error":{"code":"provider_ambiguous","message":"Rejected test-token and SUPER_SECRET_OTP_9911","retryable":true,"correlation_id":"019b9ba2-4100-7000-8000-000000000999","details":{"secret":"test-token"},"violations":[],"violations_truncated":false}}`

	var lastReqHasNonNilBody bool
	var lastReqGetBodyNil bool
	var lastAcceptEncoding string
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		lastAcceptEncoding = r.Header.Get("Accept-Encoding")
		w.Header().Set("Content-Type", contentType)
		w.WriteHeader(status)
		_, _ = w.Write([]byte(respBody))
	}))
	defer srv.Close()

	c, err := New(srv.URL, "test-token")
	if err != nil {
		t.Fatal(err)
	}
	// Wrap transport to inspect outgoing req.Body & req.GetBody on bodyless mutations.
	baseTransport := c.http.Transport
	c.http.Transport = roundTripFunc(func(req *http.Request) (*http.Response, error) {
		lastReqHasNonNilBody = req.Body != nil && req.Body != http.NoBody
		lastReqGetBodyNil = req.GetBody == nil
		return baseTransport.RoundTrip(req)
	})
	ctx := context.Background()

	// Bad UUIDs / NUBAN / digest fail locally without HTTP call
	if _, err := c.FinanceMeBankAccountsAdd(ctx, "058", "123", true); err == nil {
		t.Fatalf("expected error for short NUBAN")
	}
	if _, err := c.FinanceSourceGet(ctx, "not-a-uuid"); err == nil {
		t.Fatalf("expected error for invalid UUID")
	}
	if _, err := c.FinanceObligationReplacePlan(ctx, finObligID, "short", "destination_change"); err == nil {
		t.Fatalf("expected error for short digest")
	}

	// 1. 503 on OTP mutation: OutcomeUnknown=true, Retryable=false, zero OTP/token/Details leakage
	_, err = c.FinanceTransferSubmitOTP(ctx, finAttemptID, 1, "SUPER_SECRET_OTP_9911")
	fail, ok := err.(*Failure)
	if !ok {
		t.Fatalf("expected *Failure, got %T (%v)", err, err)
	}
	if !fail.OutcomeUnknown || fail.Retryable {
		t.Fatalf("expected OutcomeUnknown=true & Retryable=false on 503 mutation, got %+v", fail)
	}
	if lastAcceptEncoding != "identity" {
		t.Fatalf("expected Accept-Encoding: identity, got %q", lastAcceptEncoding)
	}
	if strings.Contains(fail.Message, "SUPER_SECRET_OTP_9911") ||
		strings.Contains(fail.Message, "test-token") ||
		len(fail.Details) != 0 {
		t.Fatalf("secret or raw details leaked into failure: %+v", fail)
	}

	// 2. Canonical 422 on OTP reflecting bearer token and OTP scrubs message, keeps OutcomeUnknown=false
	status = http.StatusUnprocessableEntity
	_, err = c.FinanceTransferSubmitOTP(ctx, finAttemptID, 1, "SUPER_SECRET_OTP_9911")
	fail = err.(*Failure)
	if fail.OutcomeUnknown {
		t.Fatalf("expected canonical 422 OutcomeUnknown=false, got %+v", fail)
	}
	if strings.Contains(fail.Message, "SUPER_SECRET_OTP_9911") || strings.Contains(fail.Message, "test-token") {
		t.Fatalf("secret leaked in 422 message: %+v", fail)
	}

	// 3. Non-canonical proxy 403 & 302 redirect on mutations mark OutcomeUnknown=true, Retryable=false
	status = http.StatusForbidden
	respBody = `{"error":{"code":"waf_blocked"}}`
	_, err = c.FinanceMeBankAccountsSetDefault(ctx, finBankAccID)
	fail = err.(*Failure)
	if !fail.OutcomeUnknown || fail.Retryable {
		t.Fatalf("expected OutcomeUnknown=true & Retryable=false on non-canonical 403 mutation, got %+v", fail)
	}
	if !lastReqHasNonNilBody || !lastReqGetBodyNil {
		t.Fatalf("expected non-nil Body and nil GetBody on bodyless POST mutation (HTTP/2 non-replay guard)")
	}

	status = http.StatusFound
	respBody = `{"redirect":true}`
	_, err = c.FinanceMeBankAccountsRevoke(ctx, finBankAccID)
	fail = err.(*Failure)
	if !fail.OutcomeUnknown || fail.Retryable || fail.Code != "redirect_refused" {
		t.Fatalf("expected redirect_refused + OutcomeUnknown=true on 302 DELETE mutation, got %+v", fail)
	}
	if !lastReqHasNonNilBody || !lastReqGetBodyNil {
		t.Fatalf("expected non-nil Body and nil GetBody on bodyless DELETE mutation (HTTP/2 non-replay guard)")
	}

	// 4. PUT 200 update path with non-null expected_revision works on source & binding configure
	status = http.StatusOK
	respBody = `{"ok":true}`
	rev := int64(3)
	if _, err := c.FinanceSourceConfigure(ctx, finSourceID, false, &rev); err != nil {
		t.Fatalf("source configure 200 update failed: %v", err)
	}
	if _, err := c.FinanceBindingConfigure(ctx, finSourceID, finBindingID, "NGN", false, &rev); err != nil {
		t.Fatalf("binding configure 200 update failed: %v", err)
	}

	// 5. Non-JSON Content-Type on 200 fails closed
	contentType = "text/html"
	if _, err := c.FinanceMeEarnings(ctx); err == nil {
		t.Fatalf("expected invalid_api_response on text/html")
	}

	// 6. Non-ASCII-digit 10-char NUBAN and >128-char batch verification_reference rejected locally
	if _, err := c.FinanceMeBankAccountsAdd(ctx, "058", "012345678A", true); err == nil {
		t.Fatalf("expected error for non-digit NUBAN")
	}
	tooLongRef := strings.Repeat("a", 129)
	if _, err := c.FinancePayoutBatchRelease(ctx, finProjectID, FinancePayoutBatchReleaseInput{
		VerificationReference: &tooLongRef,
	}); err == nil {
		t.Fatalf("expected error for >128-char verification_reference")
	}

	// 7. 40 two-byte UTF-8 rune unit code (80 bytes, 40 runes <= 64) accepted
	contentType = "application/json"
	status = http.StatusOK
	respBody = `{"ok":true}`
	if _, err := c.FinanceBindingConfigure(ctx, finSourceID, finBindingID, strings.Repeat("é", 40), true, &rev); err != nil {
		t.Fatalf("expected 40-rune unit_code to succeed, got %v", err)
	}

	// 8. 200 JSON null on object endpoint rejected with OutcomeUnknown=true on mutation
	respBody = `null`
	_, err = c.FinanceTransferSubmitOTP(ctx, finAttemptID, 1, "654321")
	fail = err.(*Failure)
	if !fail.OutcomeUnknown || fail.Code != "invalid_api_response" {
		t.Fatalf("expected invalid_api_response + OutcomeUnknown on null OTP body, got %+v", fail)
	}

	// 9. JSON-escaped OTP in decoded success payload rejected with OutcomeUnknown=true
	respBody = `{"echo":"\u0036\u0035\u0034\u0033\u0032\u0031"}`
	_, err = c.FinanceTransferSubmitOTP(ctx, finAttemptID, 1, "654321")
	fail = err.(*Failure)
	if !fail.OutcomeUnknown || fail.Code != "invalid_api_response" {
		t.Fatalf("expected decoded escaped OTP rejection, got %+v", fail)
	}

	// 10. Short 3-char OTP scrubbed from error message and violation path
	status = http.StatusUnprocessableEntity
	respBody = `{"error":{"code":"invalid_otp","message":"Invalid OTP 123","retryable":false,"correlation_id":"019b9ba2-4100-7000-8000-000000000999","violations":[{"path":["body","123"],"code":"bad","message":"rejected"}],"violations_truncated":false}}`
	_, err = c.FinanceTransferSubmitOTP(ctx, finAttemptID, 1, "123")
	fail = err.(*Failure)
	if strings.Contains(fail.Message, "123") || len(fail.Violations) != 0 {
		t.Fatalf("short OTP leaked into failure: %+v", fail)
	}
}

type roundTripFunc func(*http.Request) (*http.Response, error)

func (f roundTripFunc) RoundTrip(req *http.Request) (*http.Response, error) {
	return f(req)
}
