package tui

import (
	"context"
	"encoding/json"
	"math/big"
	"os"
	"path/filepath"
	"strings"
	"testing"

	tea "charm.land/bubbletea/v2"
	"github.com/Flow-Research/workstream/cli/internal/api"
)

type pmPhase1FakeClient struct {
	fullFakeClient
	createdGuide   bool
	uploadedDoc    bool
	dispatchedMode string
	reviewHumanReq *bool
	revisionSaved  bool
	inspected      bool
	approvedPre    bool
	activatedGuide bool
}

func (f *pmPhase1FakeClient) CreateGuide(_ context.Context, _ string, _ json.RawMessage, _ string) (api.Result[api.GuideCreated], error) {
	f.createdGuide = true
	return api.Result[api.GuideCreated]{Value: api.GuideCreated{
		ID:        "01a23a00-0000-7000-8000-000000000052",
		ProjectID: projectID,
		Version:   "v4",
		Status:    "draft",
		Documents: []api.GuideDocument{{DocumentID: "01a23a00-0000-7000-8000-000000000053", Label: "Project Guide", MediaType: "text/markdown", Order: 1}},
	}}, nil
}

func (f *pmPhase1FakeClient) ProjectGuide(_ context.Context, _, guide string) (api.Result[api.ProjectGuideDetail], error) {
	compID := "01a23a00-0000-7000-8000-000000000059"
	return api.Result[api.ProjectGuideDetail]{Value: api.ProjectGuideDetail{
		Guide: api.ProjectGuideRecord{
			GuideID: guide, ProjectID: projectID, Version: "v4", Status: "draft",
		},
		Documents: []api.ProjectGuideDocument{{
			DocumentID:  "01a23a00-0000-7000-8000-000000000053",
			Label:       "Project Guide",
			MediaType:   "text/markdown",
			IngestState: "pending_upload",
		}},
		LatestCompilationID: &compID,
	}}, nil
}

func (f *pmPhase1FakeClient) UploadGuideDocument(_ context.Context, _, _, docID string, _ *os.File, size int64, _, _ string) (api.Result[api.GuideUploadReceipt], error) {
	f.uploadedDoc = true
	return api.Result[api.GuideUploadReceipt]{Value: api.GuideUploadReceipt{
		DocumentID: docID, SHA256: "sha256:abc", ByteCount: size, Status: "uploaded",
	}}, nil
}

func (f *pmPhase1FakeClient) GuideSetup(_ context.Context, _, guide string) (api.Result[api.GuideSetup], error) {
	return api.Result[api.GuideSetup]{Value: api.GuideSetup{
		ID: "01a23a00-0000-7000-8000-000000000054", ProjectID: projectID, GuideID: guide,
		SetupGeneration: big.NewInt(1), Status: "completed", CurrentStep: "compiled",
	}}, nil
}

func (f *pmPhase1FakeClient) RequestGuideSetup(_ context.Context, _, _, _, mode string) (api.Result[api.GuideCompilationDispatch], error) {
	f.dispatchedMode = mode
	return api.Result[api.GuideCompilationDispatch]{Value: api.GuideCompilationDispatch{
		OperationID: "01a23a00-0000-7000-8000-000000000055", SetupRunID: "01a23a00-0000-7000-8000-000000000054",
		SetupGeneration: big.NewInt(1), Status: "queued",
	}}, nil
}

func (f *pmPhase1FakeClient) ConfigureReviewPolicy(_ context.Context, _, _ string, body json.RawMessage, _, _ string) (api.Result[api.PolicyConfigured], error) {
	var parsed struct {
		HumanReviewRequired bool `json:"human_review_required"`
	}
	_ = json.Unmarshal(body, &parsed)
	f.reviewHumanReq = &parsed.HumanReviewRequired
	return api.Result[api.PolicyConfigured]{Value: api.PolicyConfigured{
		ID: "01a23a00-0000-7000-8000-000000000056", PolicyGeneration: big.NewInt(1),
	}}, nil
}

func (f *pmPhase1FakeClient) ConfigureRevisionPolicy(_ context.Context, _, _ string, _ json.RawMessage, _, _ string) (api.Result[api.PolicyConfigured], error) {
	f.revisionSaved = true
	return api.Result[api.PolicyConfigured]{Value: api.PolicyConfigured{
		ID: "01a23a00-0000-7000-8000-000000000057", PolicyGeneration: big.NewInt(1),
	}}, nil
}

func (f *pmPhase1FakeClient) GuideSufficiencyReports(_ context.Context, _, _ string) (api.Result[json.RawMessage], error) {
	f.inspected = true
	return api.Result[json.RawMessage]{Value: json.RawMessage(`[{"status":"sufficient"}]`)}, nil
}

func (f *pmPhase1FakeClient) GuideArtifactPolicies(_ context.Context, _, _ string) (api.Result[json.RawMessage], error) {
	return api.Result[json.RawMessage]{Value: json.RawMessage(`[{"policy":"zip"}]`)}, nil
}

func (f *pmPhase1FakeClient) GuidePreSubmitPolicy(_ context.Context, _, _ string) (api.Result[json.RawMessage], error) {
	return api.Result[json.RawMessage]{Value: json.RawMessage(`{"checks":[]}`)}, nil
}

func (f *pmPhase1FakeClient) ApproveGuidePreSubmission(_ context.Context, _, _, _ string, _ json.RawMessage, _ string) (api.Result[api.GuideApproval], error) {
	f.approvedPre = true
	return api.Result[api.GuideApproval]{Raw: json.RawMessage(`{"approved":true}`)}, nil
}

func (f *pmPhase1FakeClient) ActivateGuide(_ context.Context, _, _ string, _ json.RawMessage, _ string) (api.Result[api.GuideActivationReceipt], error) {
	f.activatedGuide = true
	return api.Result[api.GuideActivationReceipt]{Value: api.GuideActivationReceipt{
		OperationID: "01a23a00-0000-7000-8000-000000000058", EffectiveAt: "2026-12-04T14:00:00Z",
	}}, nil
}

func TestPMPhase1ProjectsHomeAndFullGuideLifecycle(t *testing.T) {
	f := &pmPhase1FakeClient{}
	m := New(context.Background(), f, "tok", false, true)
	defer m.Close()
	_, cmd := m.Update(tea.WindowSizeMsg{Width: 120, Height: 40})
	runCmd(m, cmd)

	// 1. Switch directly to Manage with NO project selected -> PM Projects Picker (never touches Admin!).
	m.project, m.projectName = "", ""
	runCmd(m, m.switchWorkspace(wsManage))
	if m.ws.active != wsManage || len(m.ws.rows) != 1 || m.ws.rows[0].title != "Aster Research" {
		t.Fatalf("expected PM projects picker inside Manage, got ws=%v rows=%+v", m.ws.active, m.ws.rows)
	}

	// 2. Press Enter -> opens Project Dashboard directly!
	_, cmd = m.Update(tea.KeyPressMsg{Code: tea.KeyEnter})
	runCmd(m, cmd)
	if m.project != projectID || !strings.Contains(m.View().Content, "PROJECT DASHBOARD") {
		t.Fatalf("expected PM Dashboard after Enter, got project=%s view:\n%s", m.project, m.View().Content)
	}

	// 3. Press g inside Manage -> stays in Manage Projects Picker (never bounces to Work!).
	_, cmd = m.Update(tea.KeyPressMsg{Code: 'g', Text: "g"})
	runCmd(m, cmd)
	if m.ws.active != wsManage || m.project != "" || len(m.ws.rows) != 1 {
		t.Fatalf("expected g to stay in Manage Projects Picker, got ws=%v project=%s", m.ws.active, m.project)
	}
	_, cmd = m.Update(tea.KeyPressMsg{Code: tea.KeyEnter})
	runCmd(m, cmd)

	// 4. Tab 3: Guides -> Create Guide ('n').
	_, cmd = m.Update(tea.KeyPressMsg{Code: '3', Text: "3"})
	runCmd(m, cmd)
	press(t, m, "n")
	press(t, m, "enter")
	press(t, m, "s")
	_, cmd = m.Update(tea.KeyPressMsg{Code: 'y', Text: "y"})
	runCmd(m, cmd)
	if !f.createdGuide {
		t.Fatal("expected CreateGuide to be dispatched")
	}
	press(t, m, "enter")

	// 5. Press Enter on Guide -> opens Guide Setup Control Center!
	_, cmd = m.Update(tea.KeyPressMsg{Code: tea.KeyEnter})
	runCmd(m, cmd)
	if !strings.Contains(m.View().Content, "GUIDE SETUP CONTROL CENTER") {
		t.Fatalf("expected Guide Setup Control Center, got:\n%s", m.View().Content)
	}

	// 6. Upload Guide Document ('u').
	docPath := filepath.Join(t.TempDir(), "guide.md")
	_ = os.WriteFile(docPath, []byte("# Guide\n"), 0o600)
	press(t, m, "u")
	for _, ch := range docPath {
		m.Update(tea.KeyPressMsg{Code: ch, Text: string(ch)})
	}
	press(t, m, "enter")
	press(t, m, "s")
	_, cmd = m.Update(tea.KeyPressMsg{Code: 'y', Text: "y"})
	runCmd(m, cmd)
	if !f.uploadedDoc {
		t.Fatal("expected UploadGuideDocument to be dispatched")
	}
	press(t, m, "enter")

	// 7. Run Guide Setup ('s' + Tab -> manager_authored).
	press(t, m, "s")
	press(t, m, "tab")
	press(t, m, "enter")
	press(t, m, "s")
	_, cmd = m.Update(tea.KeyPressMsg{Code: 'y', Text: "y"})
	runCmd(m, cmd)
	if f.dispatchedMode != "manager_authored" {
		t.Fatalf("expected manager_authored setup mode, got %q", f.dispatchedMode)
	}
	press(t, m, "enter")

	// 8. Inspect Sufficiency & Proposals ('i').
	_, cmd = m.Update(tea.KeyPressMsg{Code: 'i', Text: "i"})
	runCmd(m, cmd)
	if !f.inspected {
		t.Fatal("expected GuideSufficiencyReports to be dispatched")
	}
	press(t, m, "enter")

	// 9. Configure Review Policy ('v' + Tab -> human_review=false).
	press(t, m, "v")
	press(t, m, "tab")
	press(t, m, "enter")
	press(t, m, "s")
	_, cmd = m.Update(tea.KeyPressMsg{Code: 'y', Text: "y"})
	runCmd(m, cmd)
	if f.reviewHumanReq == nil || *f.reviewHumanReq {
		t.Fatalf("expected human_review_required=false, got %v", f.reviewHumanReq)
	}
	press(t, m, "enter")

	// 10. Configure Revision Policy ('x').
	press(t, m, "x")
	press(t, m, "enter")
	press(t, m, "s")
	_, cmd = m.Update(tea.KeyPressMsg{Code: 'y', Text: "y"})
	runCmd(m, cmd)
	if !f.revisionSaved {
		t.Fatal("expected ConfigureRevisionPolicy to be dispatched")
	}
	press(t, m, "enter")

	// 11. Approve Pre-Submit Policy ('o') + Activate Guide ('a').
	jsonPath := filepath.Join(t.TempDir(), "payload.json")
	_ = os.WriteFile(jsonPath, []byte(`{"ok":true}`), 0o600)

	press(t, m, "o")
	for _, ch := range jsonPath {
		m.Update(tea.KeyPressMsg{Code: ch, Text: string(ch)})
	}
	press(t, m, "enter")
	press(t, m, "s")
	_, cmd = m.Update(tea.KeyPressMsg{Code: 'y', Text: "y"})
	runCmd(m, cmd)
	if !f.approvedPre {
		t.Fatal("expected ApproveGuidePreSubmission to be dispatched")
	}
	press(t, m, "enter")

	press(t, m, "a")
	for _, ch := range jsonPath {
		m.Update(tea.KeyPressMsg{Code: ch, Text: string(ch)})
	}
	press(t, m, "enter")
	press(t, m, "s")
	_, cmd = m.Update(tea.KeyPressMsg{Code: 'y', Text: "y"})
	runCmd(m, cmd)
	if !f.activatedGuide {
		t.Fatal("expected ActivateGuide to be dispatched")
	}
	press(t, m, "enter")

	// 12. Esc exits Guide Setup Control Center back to Guides list (stays in Manage!).
	_, cmd = m.Update(tea.KeyPressMsg{Code: tea.KeyEscape})
	runCmd(m, cmd)
	if m.ws.active != wsManage || m.ws.tabIdx != 2 || m.ws.pmGuideID != "" {
		t.Fatalf("expected Esc to return to Guides list, got ws=%v tab=%d guide=%q", m.ws.active, m.ws.tabIdx, m.ws.pmGuideID)
	}
}
