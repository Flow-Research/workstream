package command

import (
	"bytes"
	"encoding/json"
	"strings"
	"testing"

	"github.com/Flow-Research/workstream/cli/internal/api"
)

func TestWriteFailureRendersMessageViolationsRetryAndDetails(t *testing.T) {
	f := api.Failure{
		Code:                "task_import_json_invalid",
		Message:             "Correct the task JSON.",
		Status:              422,
		CorrelationID:       "019b9ba2-4100-7000-8000-000000000001",
		Retryable:           true,
		RetryAfter:          "15",
		Violations:          []api.Violation{{Path: []any{"body", "tasks", 0, "title"}, Code: "missing", Message: "Provide this required field."}},
		ViolationsTruncated: true,
		RecoveryHint:        "Fix the file and retry.",
		Details:             json.RawMessage(`{"info":"extra"}`),
	}
	var text bytes.Buffer
	writeFailure(&text, "text", f)
	out := text.String()
	for _, want := range []string{
		"Error: task_import_json_invalid (HTTP 422; correlation 019b9ba2-4100-7000-8000-000000000001)",
		"Correct the task JSON.",
		"body.tasks[0].title (missing): Provide this required field.",
		"(more validation errors omitted)",
		"Retryable: yes (retry after 15)",
		"Fix the file and retry.",
		`Details: {"info":"extra"}`,
	} {
		if !strings.Contains(out, want) {
			t.Fatalf("expected %q in text failure output:\n%s", want, out)
		}
	}
	if strings.Contains(out, "Intake findings:") {
		t.Fatalf("general Details must not be mislabeled as Intake findings:\n%s", out)
	}

	var pre bytes.Buffer
	writeFailure(&pre, "text", api.Failure{
		Code:    "pre_submission_checker_failed",
		Status:  422,
		Details: json.RawMessage(`[{"code":"missing_file"}]`),
	})
	if !strings.Contains(pre.String(), "Intake findings:") {
		t.Fatalf("expected Intake findings label for pre_submission_checker_failed:\n%s", pre.String())
	}
}

func TestRunValidationErrorIncludesMessageInJSON(t *testing.T) {
	var stdout, stderr bytes.Buffer
	code := Run([]string{"--output", "json", "profile", "update"}, &stdout, &stderr, func(string) string { return "" }, "test")
	if code != 2 {
		t.Fatalf("expected exit 2, got %d", code)
	}
	var envelope struct {
		Error struct {
			Code    string `json:"code"`
			Message string `json:"message"`
		} `json:"error"`
	}
	if err := json.Unmarshal(stderr.Bytes(), &envelope); err != nil {
		t.Fatalf("invalid json error: %v (%s)", err, stderr.String())
	}
	if envelope.Error.Code != "invalid_arguments" || envelope.Error.Message == "" {
		t.Fatalf("expected code and message in JSON error, got %+v", envelope.Error)
	}
}

func TestWriteProfileOmitsProjectGrants(t *testing.T) {
	var out bytes.Buffer
	err := writeProfile(&out, "text", api.Result[api.Profile]{
		Value: api.Profile{
			ActorProfileID: "019b9ba2-4100-7000-8000-000000000001",
			Status:         "active",
			AdminRoles:     []string{},
		},
	})
	if err != nil {
		t.Fatal(err)
	}
	if strings.Contains(out.String(), "Project grants:") {
		t.Fatalf("writeProfile must not print Project grants:\n%s", out.String())
	}
}
