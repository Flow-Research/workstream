package api

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"strconv"
	"strings"
)

const (
	maxFinanceResponseBytes    = 1024 * 1024
	financeMutationRecoveryHint = "finance mutation outcome unknown; inspect current finance state as observation only before retrying"
)

func (c *Client) financeRequest(
	ctx context.Context,
	method string,
	path string,
	query string,
	body []byte,
	expectedStatuses ...int,
) (RawJSONResult, error) {
	var result RawJSONResult
	var reader io.Reader
	if body != nil {
		reader = bytes.NewReader(body)
	}
	target := c.origin + path
	if query != "" {
		target += "?" + query
	}
	req, err := http.NewRequestWithContext(ctx, method, target, reader)
	if err != nil {
		return result, &Failure{Code: "request_build_error", Message: err.Error()}
	}
	mutation := method != http.MethodGet
	if mutation {
		req.GetBody = nil
	}
	req.Header.Set("Authorization", "Bearer "+c.token)
	req.Header.Set("Accept", "application/json")
	if body != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	resp, err := c.http.Do(req)
	if err != nil {
		failure := &Failure{
			Code:           "network_error",
			Message:        "request failed",
			Retryable:      !mutation,
			OutcomeUnknown: mutation,
		}
		if mutation {
			failure.RecoveryHint = financeMutationRecoveryHint
		}
		return result, failure
	}
	defer resp.Body.Close()
	raw, readErr := io.ReadAll(io.LimitReader(resp.Body, maxFinanceResponseBytes+1))
	if readErr != nil {
		failure := &Failure{
			Code:           "network_error",
			Message:        "failed reading response",
			Retryable:      !mutation,
			OutcomeUnknown: mutation,
		}
		if mutation {
			failure.RecoveryHint = financeMutationRecoveryHint
		}
		return result, failure
	}
	if len(raw) > maxFinanceResponseBytes {
		failure := &Failure{
			Code:           "invalid_api_response",
			Message:        "response exceeds size limit",
			OutcomeUnknown: mutation,
		}
		if mutation {
			failure.RecoveryHint = financeMutationRecoveryHint
		}
		return result, failure
	}
	matched := false
	for _, s := range expectedStatuses {
		if resp.StatusCode == s {
			matched = true
			break
		}
	}
	if !matched {
		return result, parseFinanceFailure(resp.StatusCode, raw, mutation)
	}
	if !json.Valid(raw) || !c.safeMutationResponse(json.RawMessage(raw)) {
		failure := &Failure{
			Code:           "invalid_api_response",
			Message:        "invalid JSON response",
			OutcomeUnknown: mutation,
		}
		if mutation {
			failure.RecoveryHint = financeMutationRecoveryHint
		}
		return result, failure
	}
	return RawJSONResult{Raw: json.RawMessage(raw)}, nil
}

func parseFinanceFailure(status int, raw []byte, mutation bool) error {
	var envelope struct {
		Error struct {
			Code                string          `json:"code"`
			Message             string          `json:"message"`
			CorrelationID       string          `json:"correlation_id"`
			Retryable           bool            `json:"retryable"`
			Violations          []Violation     `json:"violations"`
			ViolationsTruncated bool            `json:"violations_truncated"`
			Details             json.RawMessage `json:"details"`
		} `json:"error"`
	}
	if json.Unmarshal(raw, &envelope) == nil && envelope.Error.Code != "" {
		unknown := mutation && status >= 500
		failure := &Failure{
			Code:                envelope.Error.Code,
			Message:             envelope.Error.Message,
			Status:              status,
			CorrelationID:       envelope.Error.CorrelationID,
			Retryable:           envelope.Error.Retryable,
			Violations:          envelope.Error.Violations,
			ViolationsTruncated: envelope.Error.ViolationsTruncated,
			Details:             envelope.Error.Details,
			OutcomeUnknown:      unknown,
		}
		if unknown {
			failure.RecoveryHint = financeMutationRecoveryHint
		}
		return failure
	}
	failure := &Failure{
		Code:           fmt.Sprintf("http_%d", status),
		Message:        fmt.Sprintf("request failed with HTTP %d", status),
		Status:         status,
		OutcomeUnknown: mutation,
	}
	if mutation {
		failure.RecoveryHint = financeMutationRecoveryHint
	}
	return failure
}

func marshalFinanceBody(payload any) ([]byte, error) {
	encoded, err := json.Marshal(payload)
	if err != nil {
		return nil, err
	}
	return encoded, nil
}

// --- Contributor Self-Service (/api/v1/finance/me/*) ---

func (c *Client) FinanceMeEarnings(ctx context.Context) (RawJSONResult, error) {
	return c.financeRequest(ctx, http.MethodGet, "/api/v1/finance/me/earnings", "", nil, http.StatusOK)
}

func (c *Client) FinanceMeBanks(ctx context.Context) (RawJSONResult, error) {
	return c.financeRequest(ctx, http.MethodGet, "/api/v1/finance/me/banks", "", nil, http.StatusOK)
}

func (c *Client) FinanceMeBankAccountsList(ctx context.Context) (RawJSONResult, error) {
	return c.financeRequest(ctx, http.MethodGet, "/api/v1/finance/me/bank-accounts", "", nil, http.StatusOK)
}

func (c *Client) FinanceMeBankAccountsAdd(ctx context.Context, bankCode, accountNumber string, setAsDefault bool) (RawJSONResult, error) {
	bankCode = strings.TrimSpace(bankCode)
	accountNumber = strings.TrimSpace(accountNumber)
	if len(bankCode) < 2 || len(bankCode) > 20 {
		return RawJSONResult{}, errors.New("--bank-code must be 2-20 characters")
	}
	if len(accountNumber) != 10 {
		return RawJSONResult{}, errors.New("--account-number must be an exact 10-digit NUBAN")
	}
	encoded, err := marshalFinanceBody(map[string]any{
		"bank_code":      bankCode,
		"account_number": accountNumber,
		"set_as_default": setAsDefault,
	})
	if err != nil {
		return RawJSONResult{}, err
	}
	return c.financeRequest(ctx, http.MethodPost, "/api/v1/finance/me/bank-accounts", "", encoded, http.StatusCreated)
}

func (c *Client) FinanceMeBankAccountsSetDefault(ctx context.Context, bankAccountID string) (RawJSONResult, error) {
	if !validUUID(bankAccountID) {
		return RawJSONResult{}, errors.New("BANK_ACCOUNT_ID must be a UUID")
	}
	return c.financeRequest(ctx, http.MethodPost, "/api/v1/finance/me/bank-accounts/"+bankAccountID+"/default", "", nil, http.StatusOK)
}

func (c *Client) FinanceMeBankAccountsRevoke(ctx context.Context, bankAccountID string) (RawJSONResult, error) {
	if !validUUID(bankAccountID) {
		return RawJSONResult{}, errors.New("BANK_ACCOUNT_ID must be a UUID")
	}
	return c.financeRequest(ctx, http.MethodDelete, "/api/v1/finance/me/bank-accounts/"+bankAccountID, "", nil, http.StatusOK)
}

// --- Finance Authority: Sources & Bindings ---

func (c *Client) FinanceSourceGet(ctx context.Context, sourceInstanceID string) (RawJSONResult, error) {
	if !validUUID(sourceInstanceID) {
		return RawJSONResult{}, errors.New("SOURCE_INSTANCE_ID must be a UUID")
	}
	return c.financeRequest(ctx, http.MethodGet, "/api/v1/finance/admin/source-instances/"+sourceInstanceID, "", nil, http.StatusOK)
}

func (c *Client) FinanceSourceConfigure(ctx context.Context, sourceInstanceID string, enabled bool, expectedRevision *int64) (RawJSONResult, error) {
	if !validUUID(sourceInstanceID) {
		return RawJSONResult{}, errors.New("SOURCE_INSTANCE_ID must be a UUID")
	}
	encoded, err := marshalFinanceBody(map[string]any{
		"enabled":           enabled,
		"expected_revision": expectedRevision,
	})
	if err != nil {
		return RawJSONResult{}, err
	}
	return c.financeRequest(ctx, http.MethodPut, "/api/v1/finance/admin/source-instances/"+sourceInstanceID, "", encoded, http.StatusOK, http.StatusCreated)
}

func (c *Client) FinanceBindingsList(ctx context.Context, sourceInstanceID, projectID string) (RawJSONResult, error) {
	if !validUUID(sourceInstanceID) || !validUUID(projectID) {
		return RawJSONResult{}, errors.New("SOURCE_INSTANCE_ID and --project-id must be UUIDs")
	}
	q := url.Values{"project_id": {projectID}}
	return c.financeRequest(ctx, http.MethodGet, "/api/v1/finance/admin/source-instances/"+sourceInstanceID+"/bindings", q.Encode(), nil, http.StatusOK)
}

func (c *Client) FinanceBindingConfigure(ctx context.Context, sourceInstanceID, bindingID, unitCode string, enabled bool, expectedRevision *int64) (RawJSONResult, error) {
	if !validUUID(sourceInstanceID) || !validUUID(bindingID) {
		return RawJSONResult{}, errors.New("SOURCE_INSTANCE_ID and BINDING_ID must be UUIDs")
	}
	unitCode = strings.TrimSpace(unitCode)
	if unitCode == "" || len(unitCode) > 64 {
		return RawJSONResult{}, errors.New("--unit-code must be 1-64 characters")
	}
	encoded, err := marshalFinanceBody(map[string]any{
		"unit_code":         unitCode,
		"enabled":           enabled,
		"expected_revision": expectedRevision,
	})
	if err != nil {
		return RawJSONResult{}, err
	}
	return c.financeRequest(ctx, http.MethodPut, "/api/v1/finance/admin/source-instances/"+sourceInstanceID+"/bindings/"+bindingID, "", encoded, http.StatusOK, http.StatusCreated)
}

// --- Finance Authority: Project Execution & Payout Batches ---

type FinanceProjectExecutionInput struct {
	SourceInstanceID     string
	Enabled              bool
	ExpectedRevision     int64
	PayoutCadence        *string
	PayoutCutoffWeekday  *int
	PayoutCutoffHourUTC  *int
	PayoutCutoffMinuteUTC *int
}

func (c *Client) FinanceProjectExecutionSet(ctx context.Context, projectID string, in FinanceProjectExecutionInput) (RawJSONResult, error) {
	if !validUUID(projectID) || !validUUID(in.SourceInstanceID) {
		return RawJSONResult{}, errors.New("PROJECT_ID and --source-instance-id must be UUIDs")
	}
	if in.ExpectedRevision < 1 {
		return RawJSONResult{}, errors.New("--expected-revision must be >= 1")
	}
	payload := map[string]any{
		"source_instance_id": in.SourceInstanceID,
		"enabled":            in.Enabled,
		"expected_revision":  in.ExpectedRevision,
	}
	if in.PayoutCadence != nil {
		if *in.PayoutCadence != "immediate" && *in.PayoutCadence != "weekly" {
			return RawJSONResult{}, errors.New("--payout-cadence must be immediate or weekly")
		}
		payload["payout_cadence"] = *in.PayoutCadence
	}
	if in.PayoutCutoffWeekday != nil {
		if *in.PayoutCutoffWeekday < 0 || *in.PayoutCutoffWeekday > 6 {
			return RawJSONResult{}, errors.New("--payout-cutoff-weekday must be 0-6")
		}
		payload["payout_cutoff_weekday"] = *in.PayoutCutoffWeekday
	}
	if in.PayoutCutoffHourUTC != nil {
		if *in.PayoutCutoffHourUTC < 0 || *in.PayoutCutoffHourUTC > 23 {
			return RawJSONResult{}, errors.New("--payout-cutoff-hour-utc must be 0-23")
		}
		payload["payout_cutoff_hour_utc"] = *in.PayoutCutoffHourUTC
	}
	if in.PayoutCutoffMinuteUTC != nil {
		if *in.PayoutCutoffMinuteUTC < 0 || *in.PayoutCutoffMinuteUTC > 59 {
			return RawJSONResult{}, errors.New("--payout-cutoff-minute-utc must be 0-59")
		}
		payload["payout_cutoff_minute_utc"] = *in.PayoutCutoffMinuteUTC
	}
	encoded, err := marshalFinanceBody(payload)
	if err != nil {
		return RawJSONResult{}, err
	}
	return c.financeRequest(ctx, http.MethodPost, "/api/v1/finance/admin/projects/"+projectID+"/execution", "", encoded, http.StatusOK)
}

func (c *Client) FinancePayoutBatchPreview(ctx context.Context, projectID, cutoffAt string) (RawJSONResult, error) {
	if !validUUID(projectID) {
		return RawJSONResult{}, errors.New("PROJECT_ID must be a UUID")
	}
	q := url.Values{}
	if strings.TrimSpace(cutoffAt) != "" {
		q.Set("cutoff_at", strings.TrimSpace(cutoffAt))
	}
	return c.financeRequest(ctx, http.MethodGet, "/api/v1/finance/admin/projects/"+projectID+"/payout-batches/preview", q.Encode(), nil, http.StatusOK)
}

type FinancePayoutBatchReleaseInput struct {
	CutoffAt              *string
	MaxTotalKobo          *int64
	VerificationReference *string
	PriorPaymentChecked   *bool
	PriorPaymentResult    *string
}

func (c *Client) FinancePayoutBatchRelease(ctx context.Context, projectID string, in FinancePayoutBatchReleaseInput) (RawJSONResult, error) {
	if !validUUID(projectID) {
		return RawJSONResult{}, errors.New("PROJECT_ID must be a UUID")
	}
	payload := map[string]any{}
	if in.CutoffAt != nil {
		payload["cutoff_at"] = strings.TrimSpace(*in.CutoffAt)
	}
	if in.MaxTotalKobo != nil {
		if *in.MaxTotalKobo < 1 {
			return RawJSONResult{}, errors.New("--max-total-kobo must be >= 1")
		}
		payload["max_total_kobo"] = *in.MaxTotalKobo
	}
	if in.VerificationReference != nil {
		if len(*in.VerificationReference) > 200 {
			return RawJSONResult{}, errors.New("--verification-reference must be <= 200 characters")
		}
		payload["verification_reference"] = *in.VerificationReference
	}
	if in.PriorPaymentChecked != nil {
		payload["prior_payment_checked"] = *in.PriorPaymentChecked
	}
	if in.PriorPaymentResult != nil {
		v := strings.TrimSpace(*in.PriorPaymentResult)
		if v == "" || len(v) > 64 {
			return RawJSONResult{}, errors.New("--prior-payment-result must be 1-64 characters")
		}
		payload["prior_payment_result"] = v
	}
	encoded, err := marshalFinanceBody(payload)
	if err != nil {
		return RawJSONResult{}, err
	}
	return c.financeRequest(ctx, http.MethodPost, "/api/v1/finance/admin/projects/"+projectID+"/payout-batches/release", "", encoded, http.StatusAccepted)
}

// --- Finance Authority: Payees, Destinations & Arrangements ---

func (c *Client) FinancePayeeCreate(ctx context.Context, sourceInstanceID, projectID, contributorID, verificationReference string) (RawJSONResult, error) {
	if !validUUID(sourceInstanceID) || !validUUID(projectID) || !validUUID(contributorID) {
		return RawJSONResult{}, errors.New("SOURCE_INSTANCE_ID, PROJECT_ID, and --contributor-id must be UUIDs")
	}
	verificationReference = strings.TrimSpace(verificationReference)
	if verificationReference == "" || len(verificationReference) > 128 {
		return RawJSONResult{}, errors.New("--verification-reference must be 1-128 characters")
	}
	encoded, err := marshalFinanceBody(map[string]any{
		"contributor_id":         contributorID,
		"verification_reference": verificationReference,
	})
	if err != nil {
		return RawJSONResult{}, err
	}
	path := fmt.Sprintf("/api/v1/finance/admin/source-instances/%s/projects/%s/payees", sourceInstanceID, projectID)
	return c.financeRequest(ctx, http.MethodPost, path, "", encoded, http.StatusCreated)
}

func (c *Client) FinancePayeeGet(ctx context.Context, sourceInstanceID, projectID, payeeID string) (RawJSONResult, error) {
	if !validUUID(sourceInstanceID) || !validUUID(projectID) || !validUUID(payeeID) {
		return RawJSONResult{}, errors.New("SOURCE_INSTANCE_ID, PROJECT_ID, and PAYEE_ID must be UUIDs")
	}
	path := fmt.Sprintf("/api/v1/finance/admin/source-instances/%s/projects/%s/payees/%s", sourceInstanceID, projectID, payeeID)
	return c.financeRequest(ctx, http.MethodGet, path, "", nil, http.StatusOK)
}

func (c *Client) FinancePayeeSuspend(ctx context.Context, sourceInstanceID, projectID, payeeID string, suspended bool, reason string) (RawJSONResult, error) {
	if !validUUID(sourceInstanceID) || !validUUID(projectID) || !validUUID(payeeID) {
		return RawJSONResult{}, errors.New("SOURCE_INSTANCE_ID, PROJECT_ID, and PAYEE_ID must be UUIDs")
	}
	reason = strings.TrimSpace(reason)
	if reason == "" || len(reason) > 200 {
		return RawJSONResult{}, errors.New("--reason must be 1-200 characters")
	}
	encoded, err := marshalFinanceBody(map[string]any{
		"suspended": suspended,
		"reason":    reason,
	})
	if err != nil {
		return RawJSONResult{}, err
	}
	path := fmt.Sprintf("/api/v1/finance/admin/source-instances/%s/projects/%s/payees/%s/suspension", sourceInstanceID, projectID, payeeID)
	return c.financeRequest(ctx, http.MethodPost, path, "", encoded, http.StatusOK)
}

func (c *Client) FinanceDestinationCreate(ctx context.Context, sourceInstanceID, projectID, payeeID, recipientCode, currency, verificationReference string) (RawJSONResult, error) {
	if !validUUID(sourceInstanceID) || !validUUID(projectID) || !validUUID(payeeID) {
		return RawJSONResult{}, errors.New("SOURCE_INSTANCE_ID, PROJECT_ID, and PAYEE_ID must be UUIDs")
	}
	recipientCode = strings.TrimSpace(recipientCode)
	if len(recipientCode) < 4 || len(recipientCode) > 128 {
		return RawJSONResult{}, errors.New("--recipient-code must be 4-128 characters")
	}
	if currency == "" {
		currency = "NGN"
	}
	if currency != "NGN" {
		return RawJSONResult{}, errors.New("--currency must be NGN")
	}
	verificationReference = strings.TrimSpace(verificationReference)
	if verificationReference == "" || len(verificationReference) > 128 {
		return RawJSONResult{}, errors.New("--verification-reference must be 1-128 characters")
	}
	encoded, err := marshalFinanceBody(map[string]any{
		"recipient_code":         recipientCode,
		"currency":               currency,
		"verification_reference": verificationReference,
	})
	if err != nil {
		return RawJSONResult{}, err
	}
	path := fmt.Sprintf("/api/v1/finance/admin/source-instances/%s/projects/%s/payees/%s/destinations", sourceInstanceID, projectID, payeeID)
	return c.financeRequest(ctx, http.MethodPost, path, "", encoded, http.StatusCreated)
}

func (c *Client) FinanceDestinationActivate(ctx context.Context, sourceInstanceID, projectID, payeeID, destinationID, expectedDigest string) (RawJSONResult, error) {
	if !validUUID(sourceInstanceID) || !validUUID(projectID) || !validUUID(payeeID) || !validUUID(destinationID) {
		return RawJSONResult{}, errors.New("SOURCE_INSTANCE_ID, PROJECT_ID, PAYEE_ID, and DESTINATION_ID must be UUIDs")
	}
	expectedDigest = strings.TrimSpace(expectedDigest)
	if len(expectedDigest) != 71 {
		return RawJSONResult{}, errors.New("--expected-destination-digest must be exactly 71 characters (sha256:<64-hex>)")
	}
	encoded, err := marshalFinanceBody(map[string]any{
		"expected_destination_digest": expectedDigest,
	})
	if err != nil {
		return RawJSONResult{}, err
	}
	path := fmt.Sprintf("/api/v1/finance/admin/source-instances/%s/projects/%s/payees/%s/destinations/%s/activation", sourceInstanceID, projectID, payeeID, destinationID)
	return c.financeRequest(ctx, http.MethodPost, path, "", encoded, http.StatusOK)
}

func (c *Client) FinanceDestinationRevoke(ctx context.Context, sourceInstanceID, projectID, payeeID, destinationID, reason string) (RawJSONResult, error) {
	if !validUUID(sourceInstanceID) || !validUUID(projectID) || !validUUID(payeeID) || !validUUID(destinationID) {
		return RawJSONResult{}, errors.New("SOURCE_INSTANCE_ID, PROJECT_ID, PAYEE_ID, and DESTINATION_ID must be UUIDs")
	}
	reason = strings.TrimSpace(reason)
	if reason == "" || len(reason) > 200 {
		return RawJSONResult{}, errors.New("--reason must be 1-200 characters")
	}
	encoded, err := marshalFinanceBody(map[string]any{
		"reason": reason,
	})
	if err != nil {
		return RawJSONResult{}, err
	}
	path := fmt.Sprintf("/api/v1/finance/admin/source-instances/%s/projects/%s/payees/%s/destinations/%s/revocation", sourceInstanceID, projectID, payeeID, destinationID)
	return c.financeRequest(ctx, http.MethodPost, path, "", encoded, http.StatusOK)
}

type FinanceArrangementCreateInput struct {
	InstrumentType              string
	UnitCode                    string
	Mode                        string
	DestinationID               *string
	AgreementReference          *string
	AgreementSHA256             *string
	ExpectedActiveArrangementID *string
}

func (c *Client) FinanceArrangementCreate(ctx context.Context, sourceInstanceID, projectID, payeeID string, in FinanceArrangementCreateInput) (RawJSONResult, error) {
	if !validUUID(sourceInstanceID) || !validUUID(projectID) || !validUUID(payeeID) {
		return RawJSONResult{}, errors.New("SOURCE_INSTANCE_ID, PROJECT_ID, and PAYEE_ID must be UUIDs")
	}
	if in.InstrumentType != "money" && in.InstrumentType != "project_points" {
		return RawJSONResult{}, errors.New("--instrument-type must be money or project_points")
	}
	unitCode := strings.TrimSpace(in.UnitCode)
	if unitCode == "" || len(unitCode) > 64 {
		return RawJSONResult{}, errors.New("--unit-code must be 1-64 characters")
	}
	if in.Mode != "money_ngn" && in.Mode != "points_credit" && in.Mode != "points_to_ngn" {
		return RawJSONResult{}, errors.New("--mode must be money_ngn, points_credit, or points_to_ngn")
	}
	if in.DestinationID != nil && !validUUID(*in.DestinationID) {
		return RawJSONResult{}, errors.New("--destination-id must be a UUID")
	}
	if in.ExpectedActiveArrangementID != nil && !validUUID(*in.ExpectedActiveArrangementID) {
		return RawJSONResult{}, errors.New("--expected-active-arrangement-id must be a UUID")
	}
	encoded, err := marshalFinanceBody(map[string]any{
		"instrument_type":                in.InstrumentType,
		"unit_code":                      unitCode,
		"mode":                           in.Mode,
		"destination_id":                 in.DestinationID,
		"agreement_reference":            in.AgreementReference,
		"agreement_sha256":               in.AgreementSHA256,
		"expected_active_arrangement_id": in.ExpectedActiveArrangementID,
	})
	if err != nil {
		return RawJSONResult{}, err
	}
	path := fmt.Sprintf("/api/v1/finance/admin/source-instances/%s/projects/%s/payees/%s/arrangements", sourceInstanceID, projectID, payeeID)
	return c.financeRequest(ctx, http.MethodPost, path, "", encoded, http.StatusCreated)
}

// --- Finance Authority: Rules ---

func (c *Client) FinanceRuleDraftCreate(ctx context.Context, sourceInstanceID, projectID, instrumentType, unitCode string, pointsCreditEnabled bool, ngnPerPoint *string) (RawJSONResult, error) {
	if !validUUID(sourceInstanceID) || !validUUID(projectID) {
		return RawJSONResult{}, errors.New("--source-instance-id and --project-id must be UUIDs")
	}
	if instrumentType != "money" && instrumentType != "project_points" {
		return RawJSONResult{}, errors.New("--instrument-type must be money or project_points")
	}
	unitCode = strings.TrimSpace(unitCode)
	if unitCode == "" || len(unitCode) > 64 {
		return RawJSONResult{}, errors.New("--unit-code must be 1-64 characters")
	}
	encoded, err := marshalFinanceBody(map[string]any{
		"source_instance_id":    sourceInstanceID,
		"project_id":            projectID,
		"instrument_type":       instrumentType,
		"unit_code":             unitCode,
		"points_credit_enabled": pointsCreditEnabled,
		"ngn_per_point":         ngnPerPoint,
	})
	if err != nil {
		return RawJSONResult{}, err
	}
	return c.financeRequest(ctx, http.MethodPost, "/api/v1/finance/admin/rules/drafts", "", encoded, http.StatusCreated)
}

func (c *Client) FinanceRuleGet(ctx context.Context, ruleID string) (RawJSONResult, error) {
	if !validUUID(ruleID) {
		return RawJSONResult{}, errors.New("RULE_ID must be a UUID")
	}
	return c.financeRequest(ctx, http.MethodGet, "/api/v1/finance/admin/rules/"+ruleID, "", nil, http.StatusOK)
}

func (c *Client) FinanceRuleDraftUpdate(ctx context.Context, ruleID string, expectedRevision int64, pointsCreditEnabled bool, ngnPerPoint *string) (RawJSONResult, error) {
	if !validUUID(ruleID) {
		return RawJSONResult{}, errors.New("RULE_ID must be a UUID")
	}
	if expectedRevision < 1 {
		return RawJSONResult{}, errors.New("--expected-revision must be >= 1")
	}
	encoded, err := marshalFinanceBody(map[string]any{
		"expected_revision":     expectedRevision,
		"points_credit_enabled": pointsCreditEnabled,
		"ngn_per_point":         ngnPerPoint,
	})
	if err != nil {
		return RawJSONResult{}, err
	}
	return c.financeRequest(ctx, http.MethodPut, "/api/v1/finance/admin/rules/"+ruleID, "", encoded, http.StatusOK)
}

func (c *Client) FinanceRulePublish(ctx context.Context, ruleID string, expectedRevision int64, expectedActiveRuleID *string) (RawJSONResult, error) {
	if !validUUID(ruleID) {
		return RawJSONResult{}, errors.New("RULE_ID must be a UUID")
	}
	if expectedRevision < 1 {
		return RawJSONResult{}, errors.New("--expected-revision must be >= 1")
	}
	if expectedActiveRuleID != nil && !validUUID(*expectedActiveRuleID) {
		return RawJSONResult{}, errors.New("--expected-active-rule-id must be a UUID")
	}
	encoded, err := marshalFinanceBody(map[string]any{
		"expected_revision":       expectedRevision,
		"expected_active_rule_id": expectedActiveRuleID,
	})
	if err != nil {
		return RawJSONResult{}, err
	}
	return c.financeRequest(ctx, http.MethodPost, "/api/v1/finance/admin/rules/"+ruleID+"/publication", "", encoded, http.StatusOK)
}

// --- Finance Authority: Obligations & Transfer OTP ---

func (c *Client) FinanceObligationsList(ctx context.Context, projectID, status string, limit int) (RawJSONResult, error) {
	if !validUUID(projectID) {
		return RawJSONResult{}, errors.New("--project-id must be a UUID")
	}
	if limit < 1 || limit > 100 {
		return RawJSONResult{}, errors.New("--limit must be 1-100")
	}
	q := url.Values{
		"project_id": {projectID},
		"limit":      {strconv.Itoa(limit)},
	}
	if strings.TrimSpace(status) != "" {
		q.Set("status", strings.TrimSpace(status))
	}
	return c.financeRequest(ctx, http.MethodGet, "/api/v1/finance/admin/obligations", q.Encode(), nil, http.StatusOK)
}

func (c *Client) FinanceObligationGet(ctx context.Context, obligationID string) (RawJSONResult, error) {
	if !validUUID(obligationID) {
		return RawJSONResult{}, errors.New("OBLIGATION_ID must be a UUID")
	}
	return c.financeRequest(ctx, http.MethodGet, "/api/v1/finance/admin/obligations/"+obligationID, "", nil, http.StatusOK)
}

func (c *Client) FinanceObligationPlan(ctx context.Context, obligationID string) (RawJSONResult, error) {
	if !validUUID(obligationID) {
		return RawJSONResult{}, errors.New("OBLIGATION_ID must be a UUID")
	}
	return c.financeRequest(ctx, http.MethodPost, "/api/v1/finance/admin/obligations/"+obligationID+"/planning", "", []byte("{}"), http.StatusOK)
}

func (c *Client) FinanceObligationReplacePlan(ctx context.Context, obligationID, expectedPlanHash, reason string) (RawJSONResult, error) {
	if !validUUID(obligationID) {
		return RawJSONResult{}, errors.New("OBLIGATION_ID must be a UUID")
	}
	expectedPlanHash = strings.TrimSpace(expectedPlanHash)
	if len(expectedPlanHash) != 71 {
		return RawJSONResult{}, errors.New("--expected-plan-hash must be exactly 71 characters (sha256:<64-hex>)")
	}
	switch reason {
	case "destination_change", "arrangement_change", "finance_rule_change", "authority_change":
	default:
		return RawJSONResult{}, errors.New("--reason must be destination_change, arrangement_change, finance_rule_change, or authority_change")
	}
	encoded, err := marshalFinanceBody(map[string]any{
		"expected_plan_hash": expectedPlanHash,
		"reason":             reason,
	})
	if err != nil {
		return RawJSONResult{}, err
	}
	return c.financeRequest(ctx, http.MethodPost, "/api/v1/finance/admin/obligations/"+obligationID+"/plan-replacements", "", encoded, http.StatusOK)
}

type FinanceObligationAuthorizeInput struct {
	ExpectedPlanHash          string
	ExpectedSourceAwardDigest string
	AgreementReference        *string
	AgreementSHA256           *string
	PriorPaymentChecked       bool
	PriorPaymentResult        string
	VerificationReference     string
	ExpectedPreviousAttemptID *string
}

func (c *Client) FinanceObligationAuthorize(ctx context.Context, obligationID string, in FinanceObligationAuthorizeInput) (RawJSONResult, error) {
	if !validUUID(obligationID) {
		return RawJSONResult{}, errors.New("OBLIGATION_ID must be a UUID")
	}
	planHash := strings.TrimSpace(in.ExpectedPlanHash)
	awardDigest := strings.TrimSpace(in.ExpectedSourceAwardDigest)
	if len(planHash) != 71 || len(awardDigest) != 71 {
		return RawJSONResult{}, errors.New("--expected-plan-hash and --expected-source-award-digest must each be exactly 71 characters (sha256:<64-hex>)")
	}
	verRef := strings.TrimSpace(in.VerificationReference)
	if verRef == "" || len(verRef) > 128 {
		return RawJSONResult{}, errors.New("--verification-reference must be 1-128 characters")
	}
	if in.ExpectedPreviousAttemptID != nil && !validUUID(*in.ExpectedPreviousAttemptID) {
		return RawJSONResult{}, errors.New("--expected-previous-attempt-id must be a UUID")
	}
	encoded, err := marshalFinanceBody(map[string]any{
		"expected_plan_hash":           planHash,
		"expected_source_award_digest": awardDigest,
		"agreement_reference":          in.AgreementReference,
		"agreement_sha256":             in.AgreementSHA256,
		"prior_payment_checked":        in.PriorPaymentChecked,
		"prior_payment_result":         in.PriorPaymentResult,
		"verification_reference":       verRef,
		"expected_previous_attempt_id": in.ExpectedPreviousAttemptID,
	})
	if err != nil {
		return RawJSONResult{}, err
	}
	return c.financeRequest(ctx, http.MethodPost, "/api/v1/finance/admin/obligations/"+obligationID+"/fulfillment-authorizations", "", encoded, http.StatusAccepted)
}

func (c *Client) FinanceTransferSubmitOTP(ctx context.Context, attemptID string, expectedAttemptRevision int64, otp string) (RawJSONResult, error) {
	if !validUUID(attemptID) {
		return RawJSONResult{}, errors.New("ATTEMPT_ID must be a UUID")
	}
	if expectedAttemptRevision < 1 {
		return RawJSONResult{}, errors.New("--expected-attempt-revision must be >= 1")
	}
	otp = strings.TrimSpace(otp)
	if otp == "" || len(otp) > 32 {
		return RawJSONResult{}, errors.New("--otp must be 1-32 characters")
	}
	encoded, err := marshalFinanceBody(map[string]any{
		"expected_attempt_revision": expectedAttemptRevision,
		"otp":                       otp,
	})
	if err != nil {
		return RawJSONResult{}, err
	}
	return c.financeRequest(ctx, http.MethodPost, "/api/v1/finance/admin/transfer-attempts/"+attemptID+"/otp", "", encoded, http.StatusOK)
}
