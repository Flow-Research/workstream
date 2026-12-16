package api

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"mime"
	"net/http"
	"net/url"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"
)

const (
	maxFinanceResponseBytes        = 1024 * 1024
	maxFinancePreviewResponseBytes = 8 * 1024 * 1024
	providerBackedFinanceTimeout   = 35 * time.Second
	financeMutationRecoveryHint    = "finance mutation outcome unknown; inspect current finance state as observation only before retrying"
)

type financeRequestOptions struct {
	sensitive   []string
	maxBytes    int64
	timeout     time.Duration
	expectArray bool
}

func containsSensitiveText(haystack string, secrets []string) bool {
	if haystack == "" || len(secrets) == 0 {
		return false
	}
	trimmedHaystack := strings.TrimSpace(haystack)
	lowerHaystack := strings.ToLower(haystack)
	for _, raw := range secrets {
		s := strings.TrimSpace(raw)
		if s == "" {
			continue
		}
		if len(s) >= 4 {
			if strings.Contains(lowerHaystack, strings.ToLower(s)) {
				return true
			}
			continue
		}
		// Short 1-3 char secrets (e.g. short OTP): match whole token/word so legitimate UUIDs
		// or timestamps containing coincidental digits are not falsely flagged.
		if strings.EqualFold(trimmedHaystack, s) {
			return true
		}
		for _, tok := range strings.FieldsFunc(lowerHaystack, func(r rune) bool {
			return !((r >= 'a' && r <= 'z') || (r >= '0' && r <= '9'))
		}) {
			if tok == strings.ToLower(s) {
				return true
			}
		}
	}
	return false
}

func decodedJSONContainsSensitive(raw []byte, secrets []string) bool {
	if len(secrets) == 0 {
		return false
	}
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.UseNumber()
	for {
		tok, err := decoder.Token()
		if err == io.EOF {
			return false
		}
		if err != nil {
			return true
		}
		switch v := tok.(type) {
		case string:
			if containsSensitiveText(v, secrets) {
				return true
			}
		case json.Number:
			if containsSensitiveText(v.String(), secrets) {
				return true
			}
		}
	}
}

func isValidTopLevelJSONKind(raw []byte, expectArray bool) bool {
	trimmed := bytes.TrimSpace(raw)
	if len(trimmed) == 0 {
		return false
	}
	if expectArray {
		return trimmed[0] == '['
	}
	return trimmed[0] == '{'
}

func isTenASCIIDigits(value string) bool {
	if len(value) != 10 {
		return false
	}
	for i := 0; i < len(value); i++ {
		if value[i] < '0' || value[i] > '9' {
			return false
		}
	}
	return true
}

func (c *Client) financeRequest(
	ctx context.Context,
	method string,
	path string,
	query string,
	body []byte,
	sensitive []string,
	expectedStatuses ...int,
) (RawJSONResult, error) {
	return c.financeRequestWithOptions(ctx, method, path, query, body, financeRequestOptions{
		sensitive: sensitive,
	}, expectedStatuses...)
}

func (c *Client) financeRequestWithOptions(
	ctx context.Context,
	method string,
	path string,
	query string,
	body []byte,
	opts financeRequestOptions,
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
		return result, &Failure{Code: "invalid_request", Message: "invalid request"}
	}
	mutation := method != http.MethodGet
	if mutation {
		req.GetBody = nil
		if req.Body == nil || req.Body == http.NoBody {
			req.Body = io.NopCloser(bytes.NewReader(nil))
		}
	}
	req.Header.Set("Authorization", "Bearer "+c.token)
	req.Header.Set("Accept", "application/json")
	req.Header.Set("Accept-Encoding", "identity")
	if body != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	httpClient := c.http
	if opts.timeout > 0 {
		cloned := *c.http
		cloned.Timeout = opts.timeout
		httpClient = &cloned
	}
	resp, err := httpClient.Do(req)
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
	limit := opts.maxBytes
	if limit <= 0 {
		limit = maxFinanceResponseBytes
	}
	raw, readErr := io.ReadAll(io.LimitReader(resp.Body, limit+1))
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
	if int64(len(raw)) > limit {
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
		return result, c.parseFinanceFailure(method, resp, raw, opts.sensitive)
	}
	mediaType, _, mediaErr := mime.ParseMediaType(resp.Header.Get("Content-Type"))
	if mediaErr != nil || !strings.EqualFold(mediaType, "application/json") ||
		!json.Valid(raw) || !isValidTopLevelJSONKind(raw, opts.expectArray) ||
		!c.safeMutationResponse(json.RawMessage(raw)) ||
		decodedJSONContainsSensitive(raw, opts.sensitive) {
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

func violationPathContainsSensitive(path []any, secrets []string) bool {
	for _, elem := range path {
		if containsSensitiveText(fmt.Sprint(elem), secrets) {
			return true
		}
	}
	return false
}

func (c *Client) parseFinanceFailure(method string, resp *http.Response, raw []byte, sensitive []string) error {
	mutation := method != http.MethodGet
	baseErr := c.responseFailure(method, resp, raw)
	failure, ok := baseErr.(*Failure)
	if !ok {
		failure = &Failure{
			Code:   fmt.Sprintf("http_%d", resp.StatusCode),
			Status: resp.StatusCode,
		}
	}
	// responseFailure treats POST/PUT/PATCH as mutations; include DELETE as well and
	// require a canonical ApiError envelope on 4xx mutations to prove rollback.
	canonical := canonicalMutationError(raw, resp.Header.Get("Content-Type"))
	failure.OutcomeUnknown = mutation && (resp.StatusCode < 400 || resp.StatusCode >= 500 || !canonical)
	if failure.OutcomeUnknown {
		failure.Retryable = false
		failure.RecoveryHint = financeMutationRecoveryHint
		if resp.StatusCode < 400 || resp.StatusCode >= 500 {
			failure.Message = ""
			failure.Violations = nil
			failure.ViolationsTruncated = false
		}
	}
	if containsSensitiveText(failure.Code, sensitive) {
		failure.Code = "api_error"
	}
	if containsSensitiveText(failure.CorrelationID, sensitive) {
		failure.CorrelationID = ""
	}
	if containsSensitiveText(failure.Message, sensitive) {
		failure.Message = ""
	}
	if len(failure.Violations) > 0 {
		filtered := failure.Violations[:0]
		for _, v := range failure.Violations {
			if !containsSensitiveText(v.Message, sensitive) &&
				!containsSensitiveText(v.Code, sensitive) &&
				!violationPathContainsSensitive(v.Path, sensitive) {
				filtered = append(filtered, v)
			}
		}
		failure.Violations = filtered
	}
	failure.Details = nil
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
	return c.financeRequest(ctx, http.MethodGet, "/api/v1/finance/me/earnings", "", nil, nil, http.StatusOK)
}

func (c *Client) FinanceMeBanks(ctx context.Context) (RawJSONResult, error) {
	return c.financeRequest(ctx, http.MethodGet, "/api/v1/finance/me/banks", "", nil, nil, http.StatusOK)
}

func (c *Client) FinanceMeBankAccountsList(ctx context.Context) (RawJSONResult, error) {
	return c.financeRequest(ctx, http.MethodGet, "/api/v1/finance/me/bank-accounts", "", nil, nil, http.StatusOK)
}

func (c *Client) FinanceMeBankAccountsAdd(ctx context.Context, bankCode, accountNumber string, setAsDefault bool) (RawJSONResult, error) {
	bankCode = strings.TrimSpace(bankCode)
	accountNumber = strings.TrimSpace(accountNumber)
	if len(bankCode) < 2 || len(bankCode) > 20 {
		return RawJSONResult{}, errors.New("--bank-code must be 2-20 characters")
	}
	if !isTenASCIIDigits(accountNumber) {
		return RawJSONResult{}, errors.New("--account-number must be an exact 10-digit ASCII NUBAN")
	}
	encoded, err := marshalFinanceBody(map[string]any{
		"bank_code":      bankCode,
		"account_number": accountNumber,
		"set_as_default": setAsDefault,
	})
	if err != nil {
		return RawJSONResult{}, err
	}
	return c.financeRequestWithOptions(ctx, http.MethodPost, "/api/v1/finance/me/bank-accounts", "", encoded, financeRequestOptions{
		sensitive: []string{accountNumber},
		timeout:   providerBackedFinanceTimeout,
	}, http.StatusCreated)
}

func (c *Client) FinanceMeBankAccountsSetDefault(ctx context.Context, bankAccountID string) (RawJSONResult, error) {
	if !validUUID(bankAccountID) {
		return RawJSONResult{}, errors.New("BANK_ACCOUNT_ID must be a UUID")
	}
	path := "/api/v1/finance/me/bank-accounts/" + url.PathEscape(bankAccountID) + "/default"
	return c.financeRequest(ctx, http.MethodPost, path, "", nil, nil, http.StatusOK)
}

func (c *Client) FinanceMeBankAccountsRevoke(ctx context.Context, bankAccountID string) (RawJSONResult, error) {
	if !validUUID(bankAccountID) {
		return RawJSONResult{}, errors.New("BANK_ACCOUNT_ID must be a UUID")
	}
	path := "/api/v1/finance/me/bank-accounts/" + url.PathEscape(bankAccountID)
	return c.financeRequest(ctx, http.MethodDelete, path, "", nil, nil, http.StatusOK)
}

// --- Finance Authority: Sources & Bindings ---

func (c *Client) FinanceSourceGet(ctx context.Context, sourceInstanceID string) (RawJSONResult, error) {
	if !validUUID(sourceInstanceID) {
		return RawJSONResult{}, errors.New("SOURCE_INSTANCE_ID must be a UUID")
	}
	path := "/api/v1/finance/admin/source-instances/" + url.PathEscape(sourceInstanceID)
	return c.financeRequest(ctx, http.MethodGet, path, "", nil, nil, http.StatusOK)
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
	path := "/api/v1/finance/admin/source-instances/" + url.PathEscape(sourceInstanceID)
	return c.financeRequest(ctx, http.MethodPut, path, "", encoded, nil, http.StatusOK, http.StatusCreated)
}

func (c *Client) FinanceBindingsList(ctx context.Context, sourceInstanceID, projectID string) (RawJSONResult, error) {
	if !validUUID(sourceInstanceID) || !validUUID(projectID) {
		return RawJSONResult{}, errors.New("SOURCE_INSTANCE_ID and --project-id must be UUIDs")
	}
	q := url.Values{"project_id": {projectID}}
	path := "/api/v1/finance/admin/source-instances/" + url.PathEscape(sourceInstanceID) + "/bindings"
	return c.financeRequest(ctx, http.MethodGet, path, q.Encode(), nil, nil, http.StatusOK)
}

func (c *Client) FinanceBindingConfigure(ctx context.Context, sourceInstanceID, bindingID, unitCode string, enabled bool, expectedRevision *int64) (RawJSONResult, error) {
	if !validUUID(sourceInstanceID) || !validUUID(bindingID) {
		return RawJSONResult{}, errors.New("SOURCE_INSTANCE_ID and BINDING_ID must be UUIDs")
	}
	unitCode = strings.TrimSpace(unitCode)
	if unitCode == "" || utf8.RuneCountInString(unitCode) > 64 {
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
	path := "/api/v1/finance/admin/source-instances/" + url.PathEscape(sourceInstanceID) + "/bindings/" + url.PathEscape(bindingID)
	return c.financeRequest(ctx, http.MethodPut, path, "", encoded, nil, http.StatusOK, http.StatusCreated)
}

// --- Finance Authority: Project Execution & Payout Batches ---

type FinanceProjectExecutionInput struct {
	SourceInstanceID      string
	Enabled               bool
	ExpectedRevision      int64
	PayoutCadence         *string
	PayoutCutoffWeekday   *int
	PayoutCutoffHourUTC   *int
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
	path := "/api/v1/finance/admin/projects/" + url.PathEscape(projectID) + "/execution"
	return c.financeRequest(ctx, http.MethodPost, path, "", encoded, nil, http.StatusOK)
}

func (c *Client) FinancePayoutBatchPreview(ctx context.Context, projectID, cutoffAt string) (RawJSONResult, error) {
	if !validUUID(projectID) {
		return RawJSONResult{}, errors.New("PROJECT_ID must be a UUID")
	}
	q := url.Values{}
	if strings.TrimSpace(cutoffAt) != "" {
		q.Set("cutoff_at", strings.TrimSpace(cutoffAt))
	}
	path := "/api/v1/finance/admin/projects/" + url.PathEscape(projectID) + "/payout-batches/preview"
	return c.financeRequestWithOptions(ctx, http.MethodGet, path, q.Encode(), nil, financeRequestOptions{
		maxBytes: maxFinancePreviewResponseBytes,
	}, http.StatusOK)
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
		ref := strings.TrimSpace(*in.VerificationReference)
		if ref == "" || len(ref) > 128 {
			return RawJSONResult{}, errors.New("--verification-reference must be 1-128 ASCII characters")
		}
		payload["verification_reference"] = ref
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
	path := "/api/v1/finance/admin/projects/" + url.PathEscape(projectID) + "/payout-batches/release"
	return c.financeRequest(ctx, http.MethodPost, path, "", encoded, nil, http.StatusAccepted)
}

// --- Finance Authority: Payees, Destinations & Arrangements ---

func financePayeeBasePath(sourceInstanceID, projectID string) string {
	return fmt.Sprintf(
		"/api/v1/finance/admin/source-instances/%s/projects/%s/payees",
		url.PathEscape(sourceInstanceID),
		url.PathEscape(projectID),
	)
}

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
	return c.financeRequest(ctx, http.MethodPost, financePayeeBasePath(sourceInstanceID, projectID), "", encoded, nil, http.StatusCreated)
}

func (c *Client) FinancePayeeGet(ctx context.Context, sourceInstanceID, projectID, payeeID string) (RawJSONResult, error) {
	if !validUUID(sourceInstanceID) || !validUUID(projectID) || !validUUID(payeeID) {
		return RawJSONResult{}, errors.New("SOURCE_INSTANCE_ID, PROJECT_ID, and PAYEE_ID must be UUIDs")
	}
	path := financePayeeBasePath(sourceInstanceID, projectID) + "/" + url.PathEscape(payeeID)
	return c.financeRequest(ctx, http.MethodGet, path, "", nil, nil, http.StatusOK)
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
	path := financePayeeBasePath(sourceInstanceID, projectID) + "/" + url.PathEscape(payeeID) + "/suspension"
	return c.financeRequest(ctx, http.MethodPost, path, "", encoded, nil, http.StatusOK)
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
	path := financePayeeBasePath(sourceInstanceID, projectID) + "/" + url.PathEscape(payeeID) + "/destinations"
	return c.financeRequest(ctx, http.MethodPost, path, "", encoded, []string{recipientCode}, http.StatusCreated)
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
	path := financePayeeBasePath(sourceInstanceID, projectID) + "/" + url.PathEscape(payeeID) + "/destinations/" + url.PathEscape(destinationID) + "/activation"
	return c.financeRequest(ctx, http.MethodPost, path, "", encoded, nil, http.StatusOK)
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
	path := financePayeeBasePath(sourceInstanceID, projectID) + "/" + url.PathEscape(payeeID) + "/destinations/" + url.PathEscape(destinationID) + "/revocation"
	return c.financeRequest(ctx, http.MethodPost, path, "", encoded, nil, http.StatusOK)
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
	if unitCode == "" || utf8.RuneCountInString(unitCode) > 64 {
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
	path := financePayeeBasePath(sourceInstanceID, projectID) + "/" + url.PathEscape(payeeID) + "/arrangements"
	return c.financeRequest(ctx, http.MethodPost, path, "", encoded, nil, http.StatusCreated)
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
	if unitCode == "" || utf8.RuneCountInString(unitCode) > 64 {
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
	return c.financeRequest(ctx, http.MethodPost, "/api/v1/finance/admin/rules/drafts", "", encoded, nil, http.StatusCreated)
}

func (c *Client) FinanceRuleGet(ctx context.Context, ruleID string) (RawJSONResult, error) {
	if !validUUID(ruleID) {
		return RawJSONResult{}, errors.New("RULE_ID must be a UUID")
	}
	path := "/api/v1/finance/admin/rules/" + url.PathEscape(ruleID)
	return c.financeRequest(ctx, http.MethodGet, path, "", nil, nil, http.StatusOK)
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
	path := "/api/v1/finance/admin/rules/" + url.PathEscape(ruleID)
	return c.financeRequest(ctx, http.MethodPut, path, "", encoded, nil, http.StatusOK)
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
	path := "/api/v1/finance/admin/rules/" + url.PathEscape(ruleID) + "/publication"
	return c.financeRequest(ctx, http.MethodPost, path, "", encoded, nil, http.StatusOK)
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
	return c.financeRequestWithOptions(ctx, http.MethodGet, "/api/v1/finance/admin/obligations", q.Encode(), nil, financeRequestOptions{
		expectArray: true,
	}, http.StatusOK)
}

func (c *Client) FinanceObligationGet(ctx context.Context, obligationID string) (RawJSONResult, error) {
	if !validUUID(obligationID) {
		return RawJSONResult{}, errors.New("OBLIGATION_ID must be a UUID")
	}
	path := "/api/v1/finance/admin/obligations/" + url.PathEscape(obligationID)
	return c.financeRequest(ctx, http.MethodGet, path, "", nil, nil, http.StatusOK)
}

func (c *Client) FinanceObligationPlan(ctx context.Context, obligationID string) (RawJSONResult, error) {
	if !validUUID(obligationID) {
		return RawJSONResult{}, errors.New("OBLIGATION_ID must be a UUID")
	}
	path := "/api/v1/finance/admin/obligations/" + url.PathEscape(obligationID) + "/planning"
	return c.financeRequest(ctx, http.MethodPost, path, "", []byte("{}"), nil, http.StatusOK)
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
	path := "/api/v1/finance/admin/obligations/" + url.PathEscape(obligationID) + "/plan-replacements"
	return c.financeRequest(ctx, http.MethodPost, path, "", encoded, nil, http.StatusOK)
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
	path := "/api/v1/finance/admin/obligations/" + url.PathEscape(obligationID) + "/fulfillment-authorizations"
	return c.financeRequest(ctx, http.MethodPost, path, "", encoded, nil, http.StatusAccepted)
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
	path := "/api/v1/finance/admin/transfer-attempts/" + url.PathEscape(attemptID) + "/otp"
	return c.financeRequestWithOptions(ctx, http.MethodPost, path, "", encoded, financeRequestOptions{
		sensitive: []string{otp},
		timeout:   providerBackedFinanceTimeout,
	}, http.StatusOK)
}
