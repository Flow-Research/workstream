package tui

import (
	"context"
	"encoding/json"
	"errors"
	"math/big"
	"os"
	"path/filepath"
	"strings"
	"testing"

	tea "charm.land/bubbletea/v2"
	"github.com/Flow-Research/workstream/cli/internal/api"
)

// fullFakeClient satisfies Client + all role & mutation capability interfaces.
type fullFakeClient struct {
	fakeClient
	submittedZip    bool
	submitUnknown   bool
	skippedTask     bool
	publishedTask   bool
	retriedChecker  bool
	claimedReview   bool
	decidedReview   string
	releasedReview  bool
	reviewSelection string
}

func (f *fullFakeClient) Profile(ctx context.Context) (api.Result[api.Profile], error) {
	res, err := f.fakeClient.Profile(ctx)
	name := "Abiola Adeshina"
	res.Value.DisplayName = &name
	res.Value.AdminRoles = []string{"access_administrator", "project_manager", "finance_authority"}
	return res, err
}

func (f *fullFakeClient) SubmitSubmission(_ context.Context, task, key string, input api.SubmissionInput, source *os.File) (api.Result[api.SubmissionReceipt], error) {
	f.submittedZip = true
	if f.submitUnknown {
		f.submitUnknown = false
		return api.Result[api.SubmissionReceipt]{}, &api.Failure{Code: "transport_lost", OutcomeUnknown: true}
	}
	return api.Result[api.SubmissionReceipt]{Value: api.SubmissionReceipt{
		OperationID:     "01a23f99-0000-7000-8000-000000000099",
		TaskID:          task,
		AssignmentID:    input.Assignment,
		Status:          "accepted",
		TaskStatus:      "submitted",
		ProcessingStage: "pre_checks_passed",
	}}, nil
}

func (f *fullFakeClient) SubmissionOperation(_ context.Context, _, op, key string) (api.Result[api.SubmissionProgress], error) {
	if (op == "") == (key == "") {
		return api.Result[api.SubmissionProgress]{}, errors.New("pass exactly one of operation ID or idempotency key")
	}
	return api.Result[api.SubmissionProgress]{Raw: json.RawMessage(`{"stage":"submitted","status":"ok"}`)}, nil
}

func (f *fullFakeClient) SkipTask(_ context.Context, selector, _ string, _ *string) (api.Result[api.ClaimedTask], error) {
	f.skippedTask = true
	return api.Result[api.ClaimedTask]{Value: api.ClaimedTask{
		Task: api.MutationTask{ID: selector, Status: "ready"},
	}}, nil
}

func (f *fullFakeClient) ProjectCatalogue(_ context.Context, _ int, _ *string) (api.Result[api.ProjectCataloguePage], error) {
	return api.Result[api.ProjectCataloguePage]{Value: api.ProjectCataloguePage{
		Items: []api.ProjectCatalogueEntry{{ProjectID: projectID, Name: "Aster Research", Status: "active"}},
	}}, nil
}

func (f *fullFakeClient) AdminRoleGrants(_ context.Context, _ *string, q api.AdminGrantQuery) (api.Result[api.AdminRoleGrantPage], error) {
	if q.Scope != "system" && q.Scope != "project" {
		return api.Result[api.AdminRoleGrantPage]{}, errors.New("--scope must be system or project")
	}
	return api.Result[api.AdminRoleGrantPage]{Value: api.AdminRoleGrantPage{
		Items: []api.AdminRoleGrant{{GrantID: "01a23a00-0000-7000-8000-000000000001", TargetActorProfileID: actorID, Role: "access_administrator", ScopeType: "system", Status: "active", GrantReason: "bootstrap"}},
	}}, nil
}

func (f *fullFakeClient) AdminRoleDefinitions(_ context.Context) (api.Result[api.AdminRoleDefinitions], error) {
	return api.Result[api.AdminRoleDefinitions]{Value: api.AdminRoleDefinitions{
		Items: []api.AdminRoleDefinition{{Role: "access_administrator", AllowedScopes: []string{"system"}, PermissionIDs: []string{"admin.roles.read"}}},
	}}, nil
}

func (f *fullFakeClient) CheckerRetrySources(_ context.Context, _ string, _ int, _ string) (api.Result[api.CheckerRetrySourcePage], error) {
	return api.Result[api.CheckerRetrySourcePage]{Value: api.CheckerRetrySourcePage{
		ProjectID: projectID,
		Items: []api.CheckerRetrySourceItem{{
			Source:        api.CheckerRetrySource{SourceRunID: "01a23a00-0000-7000-8000-000000000077", SubmissionID: submissionID},
			RecoveryState: "eligible",
			CreatedAt:     "2026-12-03T10:00:00Z",
			CompletedAt:   "2026-12-03T10:01:00Z",
		}},
	}}, nil
}

func (f *fullFakeClient) RetryChecker(_ context.Context, _, _, _, _ string) (api.Result[api.CheckerRetryReceipt], error) {
	f.retriedChecker = true
	return api.Result[api.CheckerRetryReceipt]{Value: api.CheckerRetryReceipt{
		ReceiptID: "01a23a00-0000-7000-8000-000000000088",
		Successor: api.CheckerRetrySuccessor{RunID: "01a23a00-0000-7000-8000-000000000089"},
	}}, nil
}

func (f *fullFakeClient) Tasks(_ context.Context, _ string, _ int, _ *string, _ api.TaskFilters) (api.Result[api.TaskPage], error) {
	return api.Result[api.TaskPage]{Value: api.TaskPage{
		Items: []api.TaskSummary{{TaskID: taskID, ProjectID: projectID, Title: "Draft Audit Task", Status: "draft"}},
	}}, nil
}

func (f *fullFakeClient) ActiveGuide(_ context.Context, _ string) (api.Result[json.RawMessage], error) {
	return api.Result[json.RawMessage]{Value: json.RawMessage(`{"guide_version":"v3","status":"active"}`)}, nil
}

func (f *fullFakeClient) ProjectSubmissions(_ context.Context, _ string, _ api.ProjectWorkQuery) (api.Result[api.ProjectSubmissionPage], error) {
	return api.Result[api.ProjectSubmissionPage]{Value: api.ProjectSubmissionPage{Items: nil}}, nil
}

func (f *fullFakeClient) ProjectSummary(_ context.Context, _ string) (api.Result[api.ProjectWorkSummary], error) {
	return api.Result[api.ProjectWorkSummary]{Value: api.ProjectWorkSummary{
		ProjectID:   projectID,
		Assignments: api.AssignmentCounts{Active: big.NewInt(2), Closed: big.NewInt(5)},
		Submissions: api.AttemptCounts{Accepted: big.NewInt(5), EvaluationPending: big.NewInt(1), ReviewPending: big.NewInt(0), NeedsRevision: big.NewInt(0), Rejected: big.NewInt(0)},
		AwardTotals: []api.CompensationAward{{Instrument: "money", Unit: "USD", Quantity: "127.500000000000000000"}},
	}}, nil
}

func (f *fullFakeClient) PublishTask(_ context.Context, _, selector, _ string, _ *string) (api.Result[api.ManagerTask], error) {
	f.publishedTask = true
	return api.Result[api.ManagerTask]{Value: api.ManagerTask{MutationTask: api.MutationTask{ID: selector, Status: "ready"}}}, nil
}

func (f *fullFakeClient) ContributionPolicyVersions(_ context.Context, _ string, _ api.PageQuery) (api.Result[api.ContributionPolicyVersionPage], error) {
	inst, unit, sz := "money", "USD", "medium"
	return api.Result[api.ContributionPolicyVersionPage]{Value: api.ContributionPolicyVersionPage{
		Items: []api.ContributionPolicyVersionItem{{
			ContributionPolicyVersion: api.ContributionPolicyVersion{
				ProjectID: projectID, ContributionPolicyID: "01a23a00-0000-7000-8000-000000000010",
				ContributionPolicyVersionID: "01a23a00-0000-7000-8000-000000000011",
				Name:                        "Sized USD Policy", VersionNumber: big.NewInt(2), VersionStatus: "published",
				InstrumentType: &inst, UnitCode: &unit,
				Rules: []api.ContributionPolicyRule{{
					ContributionType: "accepted_submission", CompensationMode: "compensated",
					Definitions: []api.ContributionPolicyDefinition{{TaskSize: &sz, InstrumentType: "money", UnitCode: "USD", Quantity: "42.500000000000000000"}},
				}},
			},
		}},
	}}, nil
}

func (f *fullFakeClient) ReviewCurrent(_ context.Context, _ string) (api.RawJSONResult, error) {
	if f.reviewSelection == "active_lease" {
		return api.RawJSONResult{Raw: json.RawMessage(`{"selection":"active_lease","lease":{"lease_id":"01a23a00-0000-7000-8000-000000000050","task_id":"` + taskID + `","submission_id":"` + submissionID + `","expires_at":"2026-12-03T22:00:00Z"}}`)}, nil
	}
	return api.RawJSONResult{Raw: json.RawMessage(`{"selection":"offer","offer":{"queue_entry_id":"01a23a00-0000-7000-8000-000000000040","task_id":"` + taskID + `","submission_id":"` + submissionID + `"}}`)}, nil
}

func (f *fullFakeClient) ReviewClaim(_ context.Context, _, _, _ string) (api.RawJSONResult, error) {
	f.claimedReview = true
	f.reviewSelection = "active_lease"
	return api.RawJSONResult{Raw: json.RawMessage(`{"lease_id":"01a23a00-0000-7000-8000-000000000050"}`)}, nil
}

func (f *fullFakeClient) ReviewRelease(_ context.Context, _, _, _ string) (api.RawJSONResult, error) {
	f.releasedReview = true
	f.reviewSelection = "offer"
	return api.RawJSONResult{Raw: json.RawMessage(`{"status":"released"}`)}, nil
}

func (f *fullFakeClient) SubmitReviewDecision(_ context.Context, _, _ string, payload []byte) (api.RawJSONResult, error) {
	var body map[string]any
	_ = json.Unmarshal(payload, &body)
	f.decidedReview, _ = body["decision"].(string)
	return api.RawJSONResult{Raw: json.RawMessage(`{"decision":"` + f.decidedReview + `"}`)}, nil
}

func runCmd(m *Model, cmd tea.Cmd) {
	for cmd != nil {
		msg := cmd()
		_, cmd = m.Update(msg)
	}
}

func TestEndToEndContributorSubmitZipUnknownReplayAndSkip(t *testing.T) {
	f := &fullFakeClient{submitUnknown: true}
	m := New(context.Background(), f, "tok", false, true)
	defer m.Close()
	_, cmd := m.Update(tea.WindowSizeMsg{Width: 120, Height: 40})
	runCmd(m, cmd)

	// Open project -> Mine -> inspect task.
	press(t, m, "enter")
	press(t, m, "2")
	press(t, m, "enter")

	// Create a real temp .zip file.
	zipPath := filepath.Join(t.TempDir(), "work.zip")
	if err := os.WriteFile(zipPath, []byte("PK\x05\x06"+strings.Repeat("\x00", 18)), 0o600); err != nil {
		t.Fatal(err)
	}

	// Press 's' to open Submit ZIP flow.
	press(t, m, "s")
	if m.flow.kind != flowSubmitZip {
		t.Fatalf("expected flowSubmitZip, got %v", m.flow.kind)
	}
	for _, ch := range zipPath {
		m.Update(tea.KeyPressMsg{Code: ch, Text: string(ch)})
	}
	press(t, m, "enter")
	press(t, m, "s") // acknowledge key saved
	_, cmd = m.Update(tea.KeyPressMsg{Code: 'y', Text: "y"})
	runCmd(m, cmd)
	if !f.submittedZip || !m.flow.unknown || !strings.Contains(m.View().Content, "Outcome unknown") {
		t.Fatalf("expected unknown outcome recovery screen, got:\n%s", m.View().Content)
	}

	// Explicit unchanged replay with 'p' -> 's' -> 'y'.
	press(t, m, "p")
	press(t, m, "s")
	_, cmd = m.Update(tea.KeyPressMsg{Code: 'y', Text: "y"})
	runCmd(m, cmd)
	if m.flow.errMsg != "" || !strings.Contains(m.View().Content, "pre_checks_passed") {
		t.Fatalf("expected replay success, got:\n%s", m.View().Content)
	}
	if strings.Contains(m.View().Content, `\u000A`) {
		t.Fatalf("expected readable newlines in flow result summary, got escaped \\u000A:\n%s", m.View().Content)
	}
	_, cmd = m.Update(tea.KeyPressMsg{Code: 'o', Text: "o"})
	runCmd(m, cmd)
	if m.flow.errMsg != "" || !strings.Contains(m.View().Content, "Observed operation") {
		t.Fatalf("expected observe operation success, got err=%q view:\n%s", m.flow.errMsg, m.View().Content)
	}
	press(t, m, "enter") // close modal

	// Test voluntary Skip Task ('x').
	press(t, m, "x")
	press(t, m, "enter")
	press(t, m, "s")
	_, cmd = m.Update(tea.KeyPressMsg{Code: 'y', Text: "y"})
	runCmd(m, cmd)
	if !f.skippedTask || !strings.Contains(m.View().Content, "Task skipped") {
		t.Fatalf("expected skip confirmation, got:\n%s", m.View().Content)
	}
}

func TestEndToEndAdminManageFinanceAndReviewWorkspaces(t *testing.T) {
	f := &fullFakeClient{reviewSelection: "offer"}
	m := New(context.Background(), f, "tok", false, true)
	defer m.Close()
	_, cmd := m.Update(tea.WindowSizeMsg{Width: 120, Height: 40})
	runCmd(m, cmd)

	// Switch to Admin workspace and inspect Projects, Role Grants, Roles.
	runCmd(m, m.switchWorkspace(wsAdmin))
	if len(m.ws.rows) != 1 || m.ws.rows[0].title != "Aster Research" {
		t.Fatalf("expected Admin project catalogue row, got %+v", m.ws.rows)
	}
	// Press Enter on Admin -> Projects to open project in Manage!
	_, cmd = m.Update(tea.KeyPressMsg{Code: tea.KeyEnter})
	runCmd(m, cmd)
	if m.ws.active != wsManage || m.project != projectID {
		t.Fatalf("expected Manage workspace for %s, got ws=%v project=%s", projectID, m.ws.active, m.project)
	}

	// Publish draft task in Manage ('a' -> 's' -> 'y').
	press(t, m, "a")
	press(t, m, "s")
	_, cmd = m.Update(tea.KeyPressMsg{Code: 'y', Text: "y"})
	runCmd(m, cmd)
	if !f.publishedTask {
		t.Fatal("expected PublishTask to be dispatched")
	}
	press(t, m, "enter")

	// Check Manage -> Summary (tab 4).
	_, cmd = m.Update(tea.KeyPressMsg{Code: '4', Text: "4"})
	runCmd(m, cmd)
	if !strings.Contains(m.View().Content, "127.500000000000000000") {
		t.Fatalf("expected exact award total in Manage Summary, got:\n%s", m.View().Content)
	}

	// Switch to Finance -> Pay Rates.
	runCmd(m, m.switchWorkspace(wsFinance))
	if !strings.Contains(m.View().Content, "42.500000000000000000") {
		t.Fatalf("expected exact sized decimal rate in Finance, got:\n%s", m.View().Content)
	}

	// Switch to Admin -> Stuck Checks (tab 4) and authorize Operator Retry ('a').
	runCmd(m, m.switchWorkspace(wsAdmin))
	_, cmd = m.Update(tea.KeyPressMsg{Code: '4', Text: "4"})
	runCmd(m, cmd)
	press(t, m, "a")
	press(t, m, "enter")
	press(t, m, "s")
	_, cmd = m.Update(tea.KeyPressMsg{Code: 'y', Text: "y"})
	runCmd(m, cmd)
	if !f.retriedChecker {
		t.Fatal("expected RetryChecker to be dispatched")
	}
	press(t, m, "enter")

	// Switch to Review -> Claim Offer ('a') -> Record Decision ('a') -> Release ('x').
	runCmd(m, m.switchWorkspace(wsReview))
	press(t, m, "a")
	press(t, m, "s")
	_, cmd = m.Update(tea.KeyPressMsg{Code: 'y', Text: "y"})
	runCmd(m, cmd)
	if !f.claimedReview {
		t.Fatal("expected ReviewClaim to be dispatched")
	}
	_, cmd = m.Update(tea.KeyPressMsg{Code: tea.KeyEnter})
	runCmd(m, cmd)

	// Now in active_lease: record accept decision.
	press(t, m, "a")
	press(t, m, "enter")
	press(t, m, "s")
	_, cmd = m.Update(tea.KeyPressMsg{Code: 'y', Text: "y"})
	runCmd(m, cmd)
	if f.decidedReview != "accept" {
		t.Fatalf("expected accept review decision, got %q", f.decidedReview)
	}
	press(t, m, "enter")

	// Release lease with 'x'.
	press(t, m, "x")
	press(t, m, "enter")
	press(t, m, "s")
	_, cmd = m.Update(tea.KeyPressMsg{Code: 'y', Text: "y"})
	runCmd(m, cmd)
	if !f.releasedReview {
		t.Fatal("expected ReviewRelease to be dispatched")
	}
}
