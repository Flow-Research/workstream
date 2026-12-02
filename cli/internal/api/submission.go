package api

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"mime"
	"mime/multipart"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"time"
)

// MaxSubmissionZipBytes bounds the compressed submission ZIP, independently of guide uploads.
// Project limits may enforce a smaller allowance.
const MaxSubmissionZipBytes = 500 * 1024 * 1024

// SubmissionInput carries the contributor's exact assignment, optional project feedback, and optional finding responses JSON.
type SubmissionInput struct {
	Assignment           string
	Feedback             *string
	FindingResponsesJSON []byte
}

const MaxSubmissionFeedbackBytes = 4096

type SubmissionReceipt struct {
	OperationID     string            `json:"operation_id"`
	TaskID          string            `json:"task_id"`
	AssignmentID    string            `json:"assignment_id"`
	Status          string            `json:"status"`
	AcceptedAt      string            `json:"accepted_at"`
	TaskStatus      string            `json:"task_status_at_acceptance"`
	ProcessingStage string            `json:"processing_stage_at_acceptance"`
	Replayed        bool              `json:"replayed"`
	Feedback        []json.RawMessage `json:"pre_submission_results,omitempty"`
}

func submissionSelector(value string) bool { return len(value) <= 100 && validUUID(value) }

func (p SubmissionInput) validate(task string) error {
	if !submissionSelector(task) || !submissionSelector(p.Assignment) {
		return errors.New("task and assignment must be UUIDs")
	}
	if p.Feedback == nil {
		return nil
	}
	text := *p.Feedback
	if len(text) > MaxSubmissionFeedbackBytes || strings.TrimSpace(text) != text {
		return errors.New("feedback accepts at most 4096 bytes without leading or trailing whitespace")
	}
	for _, value := range []byte(text) {
		if value < 32 || value > 126 {
			return errors.New("feedback must be printable ASCII")
		}
	}
	return nil
}

func submissionFailure(err error) error {
	var failure *Failure
	if errors.As(err, &failure) {
		if failure.OutcomeUnknown {
			failure.RecoveryHint = "Observe the submission operation using the same actor and idempotency key, or explicitly replay the same task, assignment, ZIP bytes and feedback; do not create a new key while the outcome is unknown"
		} else if failure.Status == http.StatusRequestTimeout && failure.Code == "submission_upload_timeout" {
			failure.RecoveryHint = "The ZIP upload timed out before pre-submission checks started."
		}
	}
	return err
}

func submissionPreTimeout(raw []byte, contentType string) bool {
	if !canonicalMutationError(raw, contentType) {
		return false
	}
	var envelope struct {
		Error struct {
			Details   json.RawMessage `json:"details"`
			Retryable bool            `json:"retryable"`
		} `json:"error"`
	}
	var details struct {
		NextAction string `json:"next_action"`
	}
	return json.Unmarshal(raw, &envelope) == nil && envelope.Error.Retryable &&
		decode(envelope.Error.Details, &details, []string{"next_action"}, nil) == nil &&
		details.NextAction == "retry_new_key_after_terminal"
}

// SubmitSubmission streams one regular ZIP once and returns its committed acceptance snapshot.
func (c *Client) SubmitSubmission(ctx context.Context, task, key string, input SubmissionInput, source *os.File) (Result[SubmissionReceipt], error) {
	var result Result[SubmissionReceipt]
	if err := input.validate(task); err != nil {
		return result, err
	}
	if !submissionSelector(key) || source == nil {
		return result, errors.New("submission requires a caller UUID key and a regular ZIP file")
	}
	initial, err := source.Stat()
	if err != nil || !initial.Mode().IsRegular() || initial.Size() <= 0 || initial.Size() > MaxSubmissionZipBytes {
		return result, errors.New("ZIP must be a nonempty regular file of at most 500MiB")
	}
	expected, err := uploadSourceHash(source, initial.Size())
	if err != nil {
		return result, err
	}
	headers := http.Header{"X-Task-Assignment-Id": {input.Assignment}}
	if input.Feedback != nil {
		headers.Set("X-Submission-Feedback", *input.Feedback)
	}
	var body io.Reader = io.NewSectionReader(source, 0, initial.Size())
	contentLength := initial.Size()
	contentType := "application/zip"
	if len(input.FindingResponsesJSON) > 0 {
		if !json.Valid(input.FindingResponsesJSON) {
			return result, errors.New("--finding-responses-file must contain valid JSON")
		}
		var buf bytes.Buffer
		mw := multipart.NewWriter(&buf)
		if err := mw.WriteField("finding_responses", string(input.FindingResponsesJSON)); err != nil {
			return result, err
		}
		part, err := mw.CreateFormFile("bundle", filepath.Base(source.Name()))
		if err != nil {
			return result, err
		}
		if _, err := io.Copy(part, io.NewSectionReader(source, 0, initial.Size())); err != nil {
			return result, err
		}
		if err := mw.Close(); err != nil {
			return result, err
		}
		body = bytes.NewReader(buf.Bytes())
		contentLength = int64(buf.Len())
		contentType = mw.FormDataContentType()
	}
	response, err := c.openBodyRequest(ctx, c.submissionHTTP, http.MethodPost,
		"/api/v1/tasks/"+url.PathEscape(task)+"/submissions", "",
		body, contentLength, key, "application/json", contentType, headers)
	if err != nil {
		return result, submissionFailure(err)
	}
	defer response.Body.Close()
	raw, err := io.ReadAll(io.LimitReader(response.Body, maxSubmissionReadBytes+1))
	invalid := &Failure{Code: "invalid_api_response", Status: response.StatusCode, OutcomeUnknown: true}
	if err != nil || len(raw) > maxSubmissionReadBytes {
		return result, submissionFailure(invalid)
	}
	if response.StatusCode != http.StatusAccepted {
		failure := c.responseFailure(http.MethodPost, response, raw)
		var typed *Failure
		if errors.As(failure, &typed) {
			if response.StatusCode == http.StatusGatewayTimeout && typed.Code == "submission_pre_timeout" {
				if !c.safeMutationResponse(raw) || !submissionPreTimeout(raw, response.Header.Get("Content-Type")) {
					return result, submissionFailure(invalid)
				}
				typed.OutcomeUnknown = false
				typed.Details = json.RawMessage(`{"next_action":"retry_new_key_after_terminal"}`)
				typed.RecoveryHint = "The ZIP uploaded, but pre-submission checks timed out. No Submission was created. Retry this assignment with a new idempotency key."
			}
			if response.StatusCode == 422 && typed.Code == "pre_submission_checker_failed" {
				if typed.OutcomeUnknown || !c.safeMutationResponse(raw) {
					return result, submissionFailure(invalid)
				}
				details, err := preparationFeedback(raw)
				if err != nil {
					return result, submissionFailure(invalid)
				}
				typed.Details = details
			}
		}
		return result, submissionFailure(failure)
	}
	kind, _, typeErr := mime.ParseMediaType(response.Header.Get("Content-Type"))
	var value SubmissionReceipt
	_, decodeErr := contextObject(raw, &value, []string{"operation_id", "task_id", "assignment_id", "status", "accepted_at", "task_status_at_acceptance", "processing_stage_at_acceptance", "replayed", "pre_submission_results"}, nil)
	_, acceptedErr := time.Parse(time.RFC3339Nano, value.AcceptedAt)
	if typeErr != nil || kind != "application/json" || decodeErr != nil || acceptedErr != nil ||
		!validUUID(value.OperationID) || !sameUUID(value.TaskID, task) || !sameUUID(value.AssignmentID, input.Assignment) ||
		value.Status != "accepted" || value.TaskStatus != "evaluation_pending" || value.ProcessingStage != "finalization_pending" ||
		!c.safeMutationResponse(raw) || value.Feedback == nil || !validPreSubmissionResults(value.Feedback, true) ||
		(response.Header.Get("Content-Encoding") != "" && response.Header.Get("Content-Encoding") != "identity") {
		return result, submissionFailure(invalid)
	}
	finalHash, hashErr := uploadSourceHash(source, initial.Size())
	final, statErr := source.Stat()
	if hashErr != nil || statErr != nil || final.Size() != initial.Size() || !final.ModTime().Equal(initial.ModTime()) || finalHash != expected {
		return result, submissionFailure(&Failure{Code: "submission_source_changed", OutcomeUnknown: true})
	}
	return Result[SubmissionReceipt]{Raw: raw, Value: value}, nil
}
