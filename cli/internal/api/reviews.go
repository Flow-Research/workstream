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
	"os"
	"strconv"
	"strings"
	"unicode/utf8"
)

const maxReviewResponseBytes = 256 * 1024

// RawJSONResult carries a validated raw JSON body from a review endpoint.
type RawJSONResult struct {
	Raw json.RawMessage
}

// PacketDownloadReceipt summarizes a streamed review packet member download.
type PacketDownloadReceipt struct {
	Path        string `json:"path"`
	Bytes       int64  `json:"bytes"`
	ContentType string `json:"content_type"`
	PacketID    string `json:"packet_manifest_id,omitempty"`
}

const (
	reviewMutationRecoveryHint    = "review mutation outcome unknown; inspect current review state as observation only, then deliberately replay with unchanged arguments and the same --idempotency-key"
	lifecycleMutationRecoveryHint = "lifecycle transition outcome unknown; inspect 'workstream operations review lifecycle status' as observation only, then deliberately replay with unchanged arguments and the same --idempotency-key"
)

func (c *Client) reviewRequest(
	ctx context.Context,
	method string,
	path string,
	query string,
	body []byte,
	idempotencyKey string,
	expectedStatuses ...int,
) (RawJSONResult, error) {
	return c.reviewRequestWithHint(ctx, method, path, query, body, idempotencyKey, reviewMutationRecoveryHint, expectedStatuses...)
}

func (c *Client) reviewRequestWithHint(
	ctx context.Context,
	method string,
	path string,
	query string,
	body []byte,
	idempotencyKey string,
	recoveryHint string,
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
	if idempotencyKey != "" {
		req.Header.Set("Idempotency-Key", idempotencyKey)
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
			failure.RecoveryHint = recoveryHint
		}
		return result, failure
	}
	defer resp.Body.Close()
	raw, readErr := io.ReadAll(io.LimitReader(resp.Body, maxReviewResponseBytes+1))
	if readErr != nil {
		failure := &Failure{
			Code:           "network_error",
			Message:        "failed reading response",
			Retryable:      !mutation,
			OutcomeUnknown: mutation,
		}
		if mutation {
			failure.RecoveryHint = recoveryHint
		}
		return result, failure
	}
	if len(raw) > maxReviewResponseBytes {
		failure := &Failure{
			Code:           "invalid_api_response",
			Message:        "response exceeds size limit",
			OutcomeUnknown: mutation,
		}
		if mutation {
			failure.RecoveryHint = recoveryHint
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
		return result, parseReviewFailure(resp.StatusCode, raw, mutation, recoveryHint)
	}
	if !json.Valid(raw) || !c.safeMutationResponse(json.RawMessage(raw)) {
		failure := &Failure{
			Code:           "invalid_api_response",
			Message:        "invalid JSON response",
			OutcomeUnknown: mutation,
		}
		if mutation {
			failure.RecoveryHint = recoveryHint
		}
		return result, failure
	}
	return RawJSONResult{Raw: json.RawMessage(raw)}, nil
}

func parseReviewFailure(status int, raw []byte, mutation bool, recoveryHint string) error {
	var envelope struct {
		Error struct {
			Code          string `json:"code"`
			Message       string `json:"message"`
			CorrelationID string `json:"correlation_id"`
			Retryable     bool   `json:"retryable"`
		} `json:"error"`
		Detail any `json:"detail"`
	}
	if json.Unmarshal(raw, &envelope) == nil && envelope.Error.Code != "" {
		unknown := mutation && status >= 500
		failure := &Failure{
			Code:           envelope.Error.Code,
			Message:        envelope.Error.Message,
			Status:         status,
			CorrelationID:  envelope.Error.CorrelationID,
			Retryable:      envelope.Error.Retryable,
			OutcomeUnknown: unknown,
		}
		if unknown {
			failure.RecoveryHint = recoveryHint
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
		failure.RecoveryHint = recoveryHint
	}
	return failure
}

func (c *Client) ReviewCurrent(ctx context.Context, projectID string) (RawJSONResult, error) {
	if !validUUID(projectID) {
		return RawJSONResult{}, errors.New("--project-id is required and must be a UUID")
	}
	q := url.Values{"project_id": {projectID}}
	return c.reviewRequest(ctx, http.MethodGet, "/api/v1/reviews/current", q.Encode(), nil, "", http.StatusOK)
}

func (c *Client) ReviewClaim(ctx context.Context, idempotencyKey, queueEntryID, projectID string) (RawJSONResult, error) {
	if !validUUID(idempotencyKey) || !validUUID(queueEntryID) || !validUUID(projectID) {
		return RawJSONResult{}, errors.New("--idempotency-key, --queue-entry-id, and --project-id must be UUIDs")
	}
	payload := map[string]string{
		"queue_entry_id": queueEntryID,
		"project_id":     projectID,
	}
	encoded, err := json.Marshal(payload)
	if err != nil {
		return RawJSONResult{}, err
	}
	return c.reviewRequest(ctx, http.MethodPost, "/api/v1/reviews/claim", "", encoded, idempotencyKey, http.StatusOK, http.StatusCreated)
}

func (c *Client) ReviewRelease(ctx context.Context, leaseID, idempotencyKey, reason string) (RawJSONResult, error) {
	if !validUUID(leaseID) || !validUUID(idempotencyKey) {
		return RawJSONResult{}, errors.New("LEASE_ID and --idempotency-key must be UUIDs")
	}
	if strings.TrimSpace(reason) == "" {
		return RawJSONResult{}, errors.New("--reason is required")
	}
	encoded, err := json.Marshal(map[string]string{"reason": reason})
	if err != nil {
		return RawJSONResult{}, err
	}
	path := "/api/v1/reviews/leases/" + url.PathEscape(leaseID) + "/release"
	return c.reviewRequest(ctx, http.MethodPost, path, "", encoded, idempotencyKey, http.StatusOK)
}

func (c *Client) ReviewDeclinePreference(ctx context.Context, queueEntryID, idempotencyKey string) (RawJSONResult, error) {
	if !validUUID(queueEntryID) || !validUUID(idempotencyKey) {
		return RawJSONResult{}, errors.New("QUEUE_ENTRY_ID and --idempotency-key must be UUIDs")
	}
	path := "/api/v1/reviews/queues/" + url.PathEscape(queueEntryID) + "/decline-preference"
	return c.reviewRequest(ctx, http.MethodPost, path, "", []byte("{}"), idempotencyKey, http.StatusOK)
}

func (c *Client) ReviewContext(ctx context.Context, leaseID string) (RawJSONResult, error) {
	if !validUUID(leaseID) {
		return RawJSONResult{}, errors.New("LEASE_ID must be a UUID")
	}
	path := "/api/v1/reviews/leases/" + url.PathEscape(leaseID) + "/context"
	return c.reviewRequest(ctx, http.MethodGet, path, "", nil, "", http.StatusOK)
}

func (c *Client) SubmitReviewDecision(ctx context.Context, leaseID, idempotencyKey string, payload []byte) (RawJSONResult, error) {
	if !validUUID(leaseID) || !validUUID(idempotencyKey) {
		return RawJSONResult{}, errors.New("LEASE_ID and --idempotency-key must be UUIDs")
	}
	if !json.Valid(payload) {
		return RawJSONResult{}, errors.New("decision payload must be valid JSON")
	}
	path := "/api/v1/reviews/leases/" + url.PathEscape(leaseID) + "/decision"
	return c.reviewRequest(ctx, http.MethodPost, path, "", payload, idempotencyKey, http.StatusOK, http.StatusCreated)
}

func (c *Client) ReviewChain(ctx context.Context, taskID string, limit int, cursor string) (RawJSONResult, error) {
	if !validUUID(taskID) {
		return RawJSONResult{}, errors.New("TASK_ID must be a UUID")
	}
	q := url.Values{}
	if limit > 0 {
		q.Set("limit", strconv.Itoa(limit))
	}
	if cursor != "" {
		q.Set("cursor", cursor)
	}
	path := "/api/v1/tasks/" + url.PathEscape(taskID) + "/review-chain"
	return c.reviewRequest(ctx, http.MethodGet, path, q.Encode(), nil, "", http.StatusOK)
}

func (c *Client) AdminReviewQueue(ctx context.Context, projectID string, limit int) (RawJSONResult, error) {
	if !validUUID(projectID) {
		return RawJSONResult{}, errors.New("PROJECT_ID must be a UUID")
	}
	q := url.Values{}
	if limit > 0 {
		q.Set("limit", strconv.Itoa(limit))
	}
	path := "/api/v1/admin/projects/" + url.PathEscape(projectID) + "/reviews/queue"
	return c.reviewRequest(ctx, http.MethodGet, path, q.Encode(), nil, "", http.StatusOK)
}

func (c *Client) AdminForceReleaseReview(ctx context.Context, leaseID, idempotencyKey, reason string) (RawJSONResult, error) {
	if !validUUID(leaseID) || !validUUID(idempotencyKey) {
		return RawJSONResult{}, errors.New("LEASE_ID and --idempotency-key must be UUIDs")
	}
	if strings.TrimSpace(reason) == "" {
		return RawJSONResult{}, errors.New("--reason is required")
	}
	encoded, err := json.Marshal(map[string]string{"reason": reason})
	if err != nil {
		return RawJSONResult{}, err
	}
	path := "/api/v1/admin/reviews/leases/" + url.PathEscape(leaseID) + "/force-release"
	return c.reviewRequest(ctx, http.MethodPost, path, "", encoded, idempotencyKey, http.StatusOK)
}

func validReviewLifecyclePhase(phase string) bool {
	switch phase {
	case "disabled", "shadow", "live", "draining":
		return true
	default:
		return false
	}
}

func (c *Client) AdminReviewLifecycleStatus(ctx context.Context) (RawJSONResult, error) {
	res, err := c.reviewRequest(ctx, http.MethodGet, "/api/v1/operations/review-lifecycle", "", nil, "", http.StatusOK)
	if err != nil {
		return res, err
	}
	var payload struct {
		SingletonID       string   `json:"singleton_id"`
		Phase             string   `json:"phase"`
		Generation        *int64   `json:"generation"`
		AllowedNextPhases []string `json:"allowed_next_phases"`
	}
	if json.Unmarshal(res.Raw, &payload) != nil ||
		!validUUID(payload.SingletonID) ||
		!validReviewLifecyclePhase(payload.Phase) ||
		payload.Generation == nil || *payload.Generation < 0 ||
		payload.AllowedNextPhases == nil {
		return RawJSONResult{}, &Failure{Code: "invalid_api_response", Message: "invalid lifecycle status response"}
	}
	for _, next := range payload.AllowedNextPhases {
		if !validReviewLifecyclePhase(next) {
			return RawJSONResult{}, &Failure{Code: "invalid_api_response", Message: "invalid lifecycle status response"}
		}
	}
	return res, nil
}

func (c *Client) AdminReviewLifecycleTransition(ctx context.Context, idempotencyKey string, expectedGeneration int64, currentPhase, targetPhase, reason string) (RawJSONResult, error) {
	if !validUUID(idempotencyKey) {
		return RawJSONResult{}, errors.New("--idempotency-key must be a UUID")
	}
	if expectedGeneration < 0 || expectedGeneration >= 9223372036854775807 {
		return RawJSONResult{}, errors.New("--expected-generation must be between 0 and 9223372036854775806")
	}
	if !validReviewLifecyclePhase(currentPhase) || !validReviewLifecyclePhase(targetPhase) {
		return RawJSONResult{}, errors.New("--current-phase and --target-phase must be disabled, shadow, live, or draining")
	}
	if currentPhase == targetPhase {
		return RawJSONResult{}, errors.New("--current-phase and --target-phase must differ")
	}
	if expectedGeneration == 0 && currentPhase != "disabled" {
		return RawJSONResult{}, errors.New("--current-phase must be disabled when --expected-generation is 0")
	}
	if strings.TrimSpace(reason) == "" || utf8.RuneCountInString(reason) > 512 {
		return RawJSONResult{}, errors.New("--reason is required and must be at most 512 characters")
	}
	encoded, err := json.Marshal(map[string]any{
		"expected_generation": expectedGeneration,
		"current_phase":       currentPhase,
		"target_phase":        targetPhase,
		"reason":              reason,
	})
	if err != nil {
		return RawJSONResult{}, err
	}
	res, err := c.reviewRequestWithHint(ctx, http.MethodPost, "/api/v1/operations/review-lifecycle/transition", "", encoded, idempotencyKey, lifecycleMutationRecoveryHint, http.StatusOK, http.StatusCreated)
	if err != nil {
		return res, err
	}
	var receipt struct {
		OperationID string `json:"operation_id"`
		SingletonID string `json:"singleton_id"`
		Phase       string `json:"phase"`
		Generation  *int64 `json:"generation"`
		Replayed    *bool  `json:"replayed"`
	}
	if json.Unmarshal(res.Raw, &receipt) != nil ||
		!sameUUID(receipt.OperationID, idempotencyKey) ||
		!validUUID(receipt.SingletonID) ||
		!validReviewLifecyclePhase(receipt.Phase) ||
		receipt.Generation == nil || *receipt.Generation <= 0 ||
		receipt.Replayed == nil {
		return RawJSONResult{}, &Failure{
			Code:           "invalid_api_response",
			Message:        "invalid lifecycle transition response",
			OutcomeUnknown: true,
			RecoveryHint:   lifecycleMutationRecoveryHint,
		}
	}
	return res, nil
}

func (c *Client) downloadReviewPacketMember(ctx context.Context, path, destPath string) (PacketDownloadReceipt, error) {
	var receipt PacketDownloadReceipt
	if strings.TrimSpace(destPath) == "" {
		return receipt, errors.New("--out path is required")
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, c.origin+path, nil)
	if err != nil {
		return receipt, &Failure{Code: "request_build_error", Message: err.Error()}
	}
	req.Header.Set("Authorization", "Bearer "+c.token)
	resp, err := c.submissionHTTP.Do(req)
	if err != nil {
		return receipt, &Failure{Code: "network_error", Message: "download failed", Retryable: true}
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		raw, _ := io.ReadAll(io.LimitReader(resp.Body, maxReviewResponseBytes))
		return receipt, parseReviewFailure(resp.StatusCode, raw, false, "")
	}
	out, err := os.Create(destPath)
	if err != nil {
		return receipt, err
	}
	written, copyErr := io.Copy(out, resp.Body)
	closeErr := out.Close()
	if copyErr != nil {
		_ = os.Remove(destPath)
		return receipt, copyErr
	}
	if closeErr != nil {
		_ = os.Remove(destPath)
		return receipt, closeErr
	}
	return PacketDownloadReceipt{
		Path:        destPath,
		Bytes:       written,
		ContentType: resp.Header.Get("Content-Type"),
		PacketID:    resp.Header.Get("X-Workstream-Review-Packet-Id"),
	}, nil
}

func (c *Client) DownloadReviewSubmission(ctx context.Context, leaseID, destPath string) (PacketDownloadReceipt, error) {
	if !validUUID(leaseID) {
		return PacketDownloadReceipt{}, errors.New("LEASE_ID must be a UUID")
	}
	path := "/api/v1/reviews/leases/" + url.PathEscape(leaseID) + "/packet/submission"
	return c.downloadReviewPacketMember(ctx, path, destPath)
}

func (c *Client) DownloadReviewGuideItem(ctx context.Context, leaseID, ingestID, destPath string) (PacketDownloadReceipt, error) {
	if !validUUID(leaseID) || !validUUID(ingestID) {
		return PacketDownloadReceipt{}, errors.New("LEASE_ID and INGEST_ID must be UUIDs")
	}
	path := "/api/v1/reviews/leases/" + url.PathEscape(leaseID) + "/packet/guide-items/" + url.PathEscape(ingestID)
	return c.downloadReviewPacketMember(ctx, path, destPath)
}
