package tui

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"strconv"
	"strings"

	tea "charm.land/bubbletea/v2"
	"github.com/Flow-Research/workstream/cli/internal/api"
)

// Compile-time verified Guide lifecycle capability interfaces satisfied by *api.Client.
type pmGuideCreateClient interface {
	CreateGuide(context.Context, string, json.RawMessage, string) (api.Result[api.GuideCreated], error)
}

type pmGuideDetailClient interface {
	ProjectGuide(context.Context, string, string) (api.Result[api.ProjectGuideDetail], error)
}

type pmGuideUploadClient interface {
	UploadGuideDocument(context.Context, string, string, string, *os.File, int64, string, string) (api.Result[api.GuideUploadReceipt], error)
}

type pmGuideSetupClient interface {
	GuideSetup(context.Context, string, string) (api.Result[api.GuideSetup], error)
	RequestGuideSetup(context.Context, string, string, string, string) (api.Result[api.GuideCompilationDispatch], error)
}

type pmGuidePolicyClient interface {
	ConfigureReviewPolicy(context.Context, string, string, json.RawMessage, string, string) (api.Result[api.PolicyConfigured], error)
	ConfigureRevisionPolicy(context.Context, string, string, json.RawMessage, string, string) (api.Result[api.PolicyConfigured], error)
}

type pmGuideInspectClient interface {
	GuideSufficiencyReports(context.Context, string, string) (api.Result[json.RawMessage], error)
	GuideArtifactPolicies(context.Context, string, string) (api.Result[json.RawMessage], error)
	GuidePreSubmitPolicy(context.Context, string, string) (api.Result[json.RawMessage], error)
}

type pmGuideApproveClient interface {
	ApproveGuidePreSubmission(context.Context, string, string, string, json.RawMessage, string) (api.Result[api.GuideApproval], error)
}

type pmGuideActivateClient interface {
	ActivateGuide(context.Context, string, string, json.RawMessage, string) (api.Result[api.GuideActivationReceipt], error)
}

var (
	_ pmGuideCreateClient   = (*api.Client)(nil)
	_ pmGuideDetailClient   = (*api.Client)(nil)
	_ pmGuideUploadClient   = (*api.Client)(nil)
	_ pmGuideSetupClient    = (*api.Client)(nil)
	_ pmGuidePolicyClient   = (*api.Client)(nil)
	_ pmGuideInspectClient  = (*api.Client)(nil)
	_ pmGuideApproveClient  = (*api.Client)(nil)
	_ pmGuideActivateClient = (*api.Client)(nil)
)

type pmGuideControlData struct {
	ProjectID string
	GuideID   string
	Detail    *api.ProjectGuideDetail
	Setup     *api.GuideSetup
	Readiness *api.GuideActivationReadiness
}

func (m *Model) activeGuideID() string {
	if m.ws.pmGuideID != "" {
		return m.ws.pmGuideID
	}
	if m.ws.active == wsManage && m.ws.tabIdx == 2 && m.ws.selected >= 0 && m.ws.selected < len(m.ws.rows) {
		return m.ws.rows[m.ws.selected].id
	}
	return ""
}

func (m *Model) fetchManageGuideDetail(ctx context.Context, gen uint64, project, guideID string) workspaceResponse {
	data := pmGuideControlData{ProjectID: project, GuideID: guideID}
	if gdc, ok := m.client.(pmGuideDetailClient); ok {
		res, err := gdc.ProjectGuide(ctx, project, guideID)
		if err != nil {
			return workspaceResponse{generation: gen, ws: wsManage, tabIdx: 2, err: err}
		}
		v := res.Value
		data.Detail = &v
	}
	if gsc, ok := m.client.(pmGuideSetupClient); ok {
		if res, err := gsc.GuideSetup(ctx, project, guideID); err == nil {
			v := res.Value
			data.Setup = &v
		}
	}
	if grc, ok := m.client.(pmGuideReadinessClient); ok {
		if res, err := grc.GuideActivationReadiness(ctx, project, guideID); err == nil {
			v := res.Value
			data.Readiness = &v
		}
	}
	return workspaceResponse{
		generation:    gen,
		ws:            wsManage,
		tabIdx:        2,
		pmGuideDetail: &data,
	}
}

func (m *Model) renderPMGuideControlCenter(width int) string {
	data := m.ws.pmGuideDetail
	if data == nil || data.Detail == nil {
		return "Loading guide details..."
	}
	styles := m.styles()
	g := data.Detail.Guide
	statusTone := styles.caution
	if g.Status == "active" {
		statusTone = styles.success
	} else if g.Status == "superseded" {
		statusTone = styles.muted
	}

	header := styles.heading.Render("GUIDE SETUP CONTROL CENTER  ·  "+m.clean(g.Version)) + "  " +
		statusTone.Render("["+m.clean(g.Status)+"]") + "\n" +
		styles.muted.Render("Guide ID: "+m.clean(g.GuideID)+"   Esc back to Guides list")

	// 1. Documents card
	var docLines []string
	docLines = append(docLines, styles.heading.Render("1. DOCUMENTS  ")+styles.action.Render("[u] Upload Doc"))
	if len(data.Detail.Documents) == 0 {
		docLines = append(docLines, styles.muted.Render("No document slots declared."))
	} else {
		for _, d := range data.Detail.Documents {
			st := styles.caution.Render(d.IngestState)
			if d.IngestState == "ready" || d.IngestState == "ingested" {
				st = styles.success.Render(d.IngestState)
			}
			sizeStr := ""
			if d.ByteCount != nil {
				sizeStr = fmt.Sprintf(" (%s bytes)", d.ByteCount.String())
			}
			docLines = append(docLines, fmt.Sprintf("  • %s [%s] — %s%s", m.clean(d.Label), m.clean(d.MediaType), st, sizeStr))
		}
	}

	// 2. Setup / Compilation card
	var setupLines []string
	setupLines = append(setupLines, styles.heading.Render("2. SETUP & COMPILATION  ")+styles.action.Render("[s] Run Setup  [i] Inspect Proposals"))
	if data.Setup == nil {
		setupLines = append(setupLines, styles.muted.Render("Not compiled yet — upload your guide doc, then press s to run setup."))
	} else {
		genStr := ""
		if data.Setup.SetupGeneration != nil {
			genStr = " (gen " + data.Setup.SetupGeneration.String() + ")"
		}
		setupLines = append(setupLines, fmt.Sprintf("  Status: %s%s   Step: %s", m.clean(data.Setup.Status), genStr, m.clean(data.Setup.CurrentStep)))
		if data.Setup.ErrorSummary != nil && *data.Setup.ErrorSummary != "" {
			setupLines = append(setupLines, "  "+styles.error.Render("Error: "+m.clean(*data.Setup.ErrorSummary)))
		}
	}

	// 3. Policies card (Review + Revision)
	var polLines []string
	polLines = append(polLines, styles.heading.Render("3. REVIEW & REVISION POLICIES  ")+styles.action.Render("[v] Review  [x] Revision"))
	if data.Detail.ReviewPolicy == nil {
		polLines = append(polLines, "  Review Policy  : "+styles.caution.Render("not configured"))
	} else {
		rp := data.Detail.ReviewPolicy
		hr := "OFF (auto-accept on passing checks)"
		if rp.HumanReviewRequired {
			hr = "ON (human review required)"
		}
		polLines = append(polLines, fmt.Sprintf("  Review Policy  : human_review=%s  (gen %v)", hr, rp.Generation))
	}
	if data.Detail.RevisionPolicy == nil {
		polLines = append(polLines, "  Revision Policy: "+styles.caution.Render("not configured"))
	} else {
		rv := data.Detail.RevisionPolicy
		polLines = append(polLines, fmt.Sprintf("  Revision Policy: max_rounds=%v  deadline=%vh  (gen %v)", rv.MaxRevisionRounds, rv.RevisionDeadlineHours, rv.Generation))
	}

	// 4. Activation Readiness card
	var readyLines []string
	readyLines = append(readyLines, styles.heading.Render("4. APPROVAL & ACTIVATION  ")+styles.action.Render("[o] Approve Pre  [a] Activate"))
	if data.Readiness == nil {
		readyLines = append(readyLines, styles.muted.Render("Press a to check activation readiness or activate."))
	} else if data.Readiness.Ready {
		readyLines = append(readyLines, "  "+styles.success.Render("✓ READY TO ACTIVATE — all prerequisites satisfied! Press a to activate."))
	} else {
		readyLines = append(readyLines, "  "+styles.caution.Render(fmt.Sprintf("⚠ %d prerequisite(s) remaining:", len(data.Readiness.Unmet))))
		for _, u := range data.Readiness.Unmet {
			readyLines = append(readyLines, fmt.Sprintf("    • %s: %s", m.clean(u.Reason), m.clean(u.Message)))
		}
	}

	blocks := []string{
		strings.Join(docLines, "\n"),
		strings.Join(setupLines, "\n"),
		strings.Join(polLines, "\n"),
		strings.Join(readyLines, "\n"),
	}
	var body string
	if !m.colorEnabled() || width < 64 {
		body = strings.Join(blocks, "\n\n")
	} else {
		cardW := max(50, width-4)
		box := styles.card.Padding(0, 1).Width(cardW)
		rendered := make([]string, 0, len(blocks))
		for _, b := range blocks {
			rendered = append(rendered, box.Render(b))
		}
		body = strings.Join(rendered, "\n")
	}
	return header + "\n\n" + body
}

func reviewPolicyIfMatch(rp *api.GuideReviewPolicyValues) string {
	if rp == nil || rp.PolicyID == "" || rp.Generation == nil {
		return `"no-current-policy"`
	}
	return fmt.Sprintf("%q", rp.PolicyID+"."+rp.Generation.String()+"."+strings.TrimPrefix(rp.PolicyHash, "sha256:"))
}

func revisionPolicyIfMatch(rv *api.GuideRevisionPolicyValues) string {
	if rv == nil || rv.PolicyID == "" || rv.Generation == nil {
		return `"no-current-policy"`
	}
	return fmt.Sprintf("%q", rv.PolicyID+"."+rv.Generation.String()+"."+strings.TrimPrefix(rv.PolicyHash, "sha256:"))
}

func (m *Model) openCreateGuideFlow() {
	if m.project == "" {
		return
	}
	if _, ok := m.client.(pmGuideCreateClient); !ok {
		return
	}
	m.flow = flowState{
		kind:        flowCreateGuide,
		step:        flowStepInput,
		title:       "Create Project Guide",
		targetID:    m.project,
		secondaryID: m.project,
		decision:    "text/markdown",
		inputLabel:  "Version | Document label | Example task (e.g. v1)",
		inputValue:  "v1",
		idemKey:     newUUIDv4(),
	}
}

func (m *Model) openUploadGuideDocFlow() {
	guideID := m.activeGuideID()
	if m.project == "" || guideID == "" {
		return
	}
	if _, ok := m.client.(pmGuideUploadClient); !ok {
		return
	}
	if _, ok := m.client.(pmGuideDetailClient); !ok {
		return
	}
	m.flow = flowState{
		kind:        flowUploadGuideDoc,
		step:        flowStepInput,
		title:       "Upload Guide Document",
		targetID:    guideID,
		secondaryID: m.project,
		inputLabel:  "Path to guide file (.md, .pdf, .txt)",
		idemKey:     newUUIDv4(),
	}
}

func (m *Model) openRunGuideSetupFlow() {
	guideID := m.activeGuideID()
	if m.project == "" || guideID == "" {
		return
	}
	if _, ok := m.client.(pmGuideSetupClient); !ok {
		return
	}
	m.flow = flowState{
		kind:        flowRunGuideSetup,
		step:        flowStepInput,
		title:       "Run Guide Setup / Compilation",
		targetID:    guideID,
		secondaryID: m.project,
		decision:    "assistant",
		inputLabel:  "Setup mode (Tab cycles assistant / manager_authored, Enter to review)",
		inputValue:  "assistant",
		idemKey:     newUUIDv4(),
	}
}

func (m *Model) openConfigReviewPolicyFlow() {
	guideID := m.activeGuideID()
	if m.project == "" || guideID == "" {
		return
	}
	if _, ok := m.client.(pmGuidePolicyClient); !ok {
		return
	}
	m.flow = flowState{
		kind:        flowConfigReviewPolicy,
		step:        flowStepInput,
		title:       "Configure Review Policy",
		targetID:    guideID,
		secondaryID: m.project,
		decision:    "human_review=true",
		inputLabel:  "Lease seconds | Preference seconds (Tab toggles human_review)",
		inputValue:  "3600 | 300",
		idemKey:     newUUIDv4(),
	}
}

func (m *Model) openConfigRevisionPolicyFlow() {
	guideID := m.activeGuideID()
	if m.project == "" || guideID == "" {
		return
	}
	if _, ok := m.client.(pmGuidePolicyClient); !ok {
		return
	}
	m.flow = flowState{
		kind:        flowConfigRevisionPolicy,
		step:        flowStepInput,
		title:       "Configure Revision Policy",
		targetID:    guideID,
		secondaryID: m.project,
		inputLabel:  "Max revision rounds | Deadline hours (e.g. 2 | 48)",
		inputValue:  "2 | 48",
		idemKey:     newUUIDv4(),
	}
}

func (m *Model) openInspectGuideBundleFlow() tea.Cmd {
	guideID := m.activeGuideID()
	ic, ok := m.client.(pmGuideInspectClient)
	if !ok || m.project == "" || guideID == "" {
		return nil
	}
	project := m.project
	ctx, cancel := context.WithCancel(m.ctx)
	m.cancel = cancel
	m.flow = flowState{
		kind:        flowInspectGuideBundle,
		step:        flowStepPending,
		title:       "Guide Sufficiency & Policy Proposals",
		targetID:    guideID,
		secondaryID: project,
	}
	return func() tea.Msg {
		var sb strings.Builder
		if res, err := ic.GuideSufficiencyReports(ctx, project, guideID); err == nil {
			sb.WriteString("SUFFICIENCY REPORTS:\n" + prettyJSON(res.Value) + "\n\n")
		} else {
			sb.WriteString("SUFFICIENCY REPORTS: " + err.Error() + "\n\n")
		}
		if res, err := ic.GuideArtifactPolicies(ctx, project, guideID); err == nil {
			sb.WriteString("ARTIFACT POLICIES:\n" + prettyJSON(res.Value) + "\n\n")
		} else {
			sb.WriteString("ARTIFACT POLICIES: " + err.Error() + "\n\n")
		}
		if res, err := ic.GuidePreSubmitPolicy(ctx, project, guideID); err == nil {
			sb.WriteString("PRE-SUBMIT POLICY:\n" + prettyJSON(res.Value))
		} else {
			sb.WriteString("PRE-SUBMIT POLICY: " + err.Error())
		}
		return flowResponseMsg{kind: flowInspectGuideBundle, summary: sb.String()}
	}
}

func (m *Model) openApprovePrePolicyFlow() {
	guideID := m.activeGuideID()
	if m.project == "" || guideID == "" {
		return
	}
	if _, ok := m.client.(pmGuideApproveClient); !ok {
		return
	}
	m.flow = flowState{
		kind:        flowApprovePrePolicy,
		step:        flowStepInput,
		title:       "Approve Pre-Submit & Artifact Policy",
		targetID:    guideID,
		secondaryID: m.project,
		inputLabel:  "Path to pre-submission approval JSON file",
		idemKey:     newUUIDv4(),
	}
}

func (m *Model) openActivateGuideFlow() {
	guideID := m.activeGuideID()
	if m.project == "" || guideID == "" {
		return
	}
	if _, ok := m.client.(pmGuideActivateClient); !ok {
		return
	}
	m.flow = flowState{
		kind:        flowActivateGuide,
		step:        flowStepInput,
		title:       "Activate Project Guide",
		targetID:    guideID,
		secondaryID: m.project,
		inputLabel:  "Path to activation JSON file (or leave empty to check readiness)",
		idemKey:     newUUIDv4(),
	}
}

func dispatchGuideFlow(ctx context.Context, client Client, f flowState) (flowResponseMsg, bool) {
	switch f.kind {
	case flowCreateGuide:
		gc := client.(pmGuideCreateClient)
		parts := strings.Split(strings.TrimSpace(f.inputValue), "|")
		version := strings.TrimSpace(parts[0])
		docLabel := "Project Guide"
		if len(parts) >= 2 && strings.TrimSpace(parts[1]) != "" {
			docLabel = strings.TrimSpace(parts[1])
		}
		exampleContent := "Complete the task according to the locked project guide and verify all required outputs."
		if len(parts) >= 3 && strings.TrimSpace(parts[2]) != "" {
			exampleContent = strings.TrimSpace(parts[2])
		}
		mediaType := f.decision
		if mediaType == "" {
			mediaType = "text/markdown"
		}
		payload, _ := json.Marshal(map[string]any{
			"version": version,
			"documents": []map[string]string{
				{"label": docLabel, "media_type": mediaType},
			},
			"task_examples": []map[string]any{
				{"content": exampleContent, "labels": []string{}},
			},
		})
		res, err := gc.CreateGuide(ctx, f.secondaryID, payload, f.idemKey)
		if err != nil {
			return flowResponseMsg{kind: f.kind, err: err, unknown: isUnknownOutcome(err)}, true
		}
		docID := ""
		if len(res.Value.Documents) > 0 {
			docID = "\nDocument Slot: " + res.Value.Documents[0].DocumentID
		}
		return flowResponseMsg{
			kind:    f.kind,
			summary: fmt.Sprintf("Guide created.\nVersion: %s\nGuide ID: %s\nStatus: %s%s\n\nNext: press Enter to open Guide Setup Control Center, then press u to upload the document.", res.Value.Version, res.Value.ID, res.Value.Status, docID),
		}, true

	case flowUploadGuideDoc:
		gdc := client.(pmGuideDetailClient)
		guc := client.(pmGuideUploadClient)
		detail, err := gdc.ProjectGuide(ctx, f.secondaryID, f.targetID)
		if err != nil {
			return flowResponseMsg{kind: f.kind, err: err}, true
		}
		var chosen *api.ProjectGuideDocument
		for i := range detail.Value.Documents {
			if detail.Value.Documents[i].IngestState != "ready" && detail.Value.Documents[i].IngestState != "ingested" {
				chosen = &detail.Value.Documents[i]
				break
			}
		}
		if chosen == nil && len(detail.Value.Documents) > 0 {
			chosen = &detail.Value.Documents[0]
		}
		if chosen == nil {
			return flowResponseMsg{kind: f.kind, err: errors.New("guide has no document slots to upload")}, true
		}
		path := strings.TrimSpace(f.inputValue)
		file, err := os.Open(path)
		if err != nil {
			return flowResponseMsg{kind: f.kind, err: errors.New("cannot open guide file")}, true
		}
		defer file.Close()
		info, err := file.Stat()
		if err != nil {
			return flowResponseMsg{kind: f.kind, err: err}, true
		}
		mediaType := chosen.MediaType
		if mediaType == "" {
			lower := strings.ToLower(path)
			switch {
			case strings.HasSuffix(lower, ".pdf"):
				mediaType = "application/pdf"
			case strings.HasSuffix(lower, ".txt"):
				mediaType = "text/plain"
			default:
				mediaType = "text/markdown"
			}
		}
		res, err := guc.UploadGuideDocument(ctx, f.secondaryID, f.targetID, chosen.DocumentID, file, info.Size(), mediaType, f.idemKey)
		if err != nil {
			return flowResponseMsg{kind: f.kind, err: err, unknown: isUnknownOutcome(err)}, true
		}
		return flowResponseMsg{
			kind:    f.kind,
			summary: fmt.Sprintf("Guide document uploaded.\nDocument ID: %s\nStatus: %s\nSHA-256: %s\n\nNext: press s to run setup/compilation.", res.Value.DocumentID, res.Value.Status, res.Value.SHA256),
		}, true

	case flowRunGuideSetup:
		gsc := client.(pmGuideSetupClient)
		mode := f.decision
		if mode == "" {
			mode = "assistant"
		}
		res, err := gsc.RequestGuideSetup(ctx, f.secondaryID, f.targetID, f.idemKey, mode)
		if err != nil {
			return flowResponseMsg{kind: f.kind, err: err, unknown: isUnknownOutcome(err)}, true
		}
		return flowResponseMsg{
			kind:    f.kind,
			summary: fmt.Sprintf("Guide setup dispatched (%s).\nOperation ID: %s\nSetup Run ID: %s\nStatus: %s", mode, res.Value.OperationID, res.Value.SetupRunID, res.Value.Status),
		}, true

	case flowConfigReviewPolicy:
		gpc := client.(pmGuidePolicyClient)
		ifMatch := `"no-current-policy"`
		if gdc, ok := client.(pmGuideDetailClient); ok {
			if detail, err := gdc.ProjectGuide(ctx, f.secondaryID, f.targetID); err == nil {
				ifMatch = reviewPolicyIfMatch(detail.Value.ReviewPolicy)
			}
		}
		parts := strings.Split(strings.TrimSpace(f.inputValue), "|")
		leaseSec, prefSec := 3600, 300
		if len(parts) >= 1 {
			if n, err := strconv.Atoi(strings.TrimSpace(parts[0])); err == nil && n > 0 {
				leaseSec = n
			}
		}
		if len(parts) >= 2 {
			if n, err := strconv.Atoi(strings.TrimSpace(parts[1])); err == nil && n >= 0 {
				prefSec = n
			}
		}
		humanRequired := f.decision != "human_review=false"
		payload, _ := json.Marshal(map[string]any{
			"human_review_required":                 humanRequired,
			"review_preference_window_seconds":      prefSec,
			"review_lease_duration_seconds":         leaseSec,
			"max_active_review_leases_per_reviewer": 3,
			"self_review_allowed":                   false,
			"reject_policy":                         "terminal",
			"finding_evidence_requirement":          "optional",
			"requires_second_review":                false,
			"allowed_decisions":                     []string{"accept", "needs_revision", "reject"},
			"minimum_finding_fields":                []string{},
		})
		res, err := gpc.ConfigureReviewPolicy(ctx, f.secondaryID, f.targetID, payload, f.idemKey, ifMatch)
		if err != nil {
			return flowResponseMsg{kind: f.kind, err: err, unknown: isUnknownOutcome(err)}, true
		}
		return flowResponseMsg{
			kind:    f.kind,
			summary: fmt.Sprintf("Review policy saved.\nhuman_review_required: %v\nPolicy ID: %s\nGeneration: %v", humanRequired, res.Value.ID, res.Value.PolicyGeneration),
		}, true

	case flowConfigRevisionPolicy:
		gpc := client.(pmGuidePolicyClient)
		ifMatch := `"no-current-policy"`
		if gdc, ok := client.(pmGuideDetailClient); ok {
			if detail, err := gdc.ProjectGuide(ctx, f.secondaryID, f.targetID); err == nil {
				ifMatch = revisionPolicyIfMatch(detail.Value.RevisionPolicy)
			}
		}
		parts := strings.Split(strings.TrimSpace(f.inputValue), "|")
		rounds, hours := 2, 48
		if len(parts) >= 1 {
			if n, err := strconv.Atoi(strings.TrimSpace(parts[0])); err == nil && n >= 0 {
				rounds = n
			}
		}
		if len(parts) >= 2 {
			if n, err := strconv.Atoi(strings.TrimSpace(parts[1])); err == nil && n > 0 {
				hours = n
			}
		}
		payload, _ := json.Marshal(map[string]any{
			"max_revision_rounds":         rounds,
			"revision_deadline_hours":     hours,
			"allowed_resubmission_states": []string{"needs_revision"},
		})
		res, err := gpc.ConfigureRevisionPolicy(ctx, f.secondaryID, f.targetID, payload, f.idemKey, ifMatch)
		if err != nil {
			return flowResponseMsg{kind: f.kind, err: err, unknown: isUnknownOutcome(err)}, true
		}
		return flowResponseMsg{
			kind:    f.kind,
			summary: fmt.Sprintf("Revision policy saved.\nMax rounds: %d  Deadline: %dh\nPolicy ID: %s\nGeneration: %v", rounds, hours, res.Value.ID, res.Value.PolicyGeneration),
		}, true

	case flowApprovePrePolicy:
		gac := client.(pmGuideApproveClient)
		gdc, ok := client.(pmGuideDetailClient)
		if !ok {
			return flowResponseMsg{kind: f.kind, err: errors.New("guide detail client unavailable")}, true
		}
		detail, err := gdc.ProjectGuide(ctx, f.secondaryID, f.targetID)
		if err != nil {
			return flowResponseMsg{kind: f.kind, err: err}, true
		}
		if detail.Value.LatestCompilationID == nil || *detail.Value.LatestCompilationID == "" {
			return flowResponseMsg{kind: f.kind, err: errors.New("guide has no completed setup compilation yet — run setup (s) first")}, true
		}
		raw, err := os.ReadFile(strings.TrimSpace(f.inputValue))
		if err != nil {
			return flowResponseMsg{kind: f.kind, err: errors.New("cannot read approval JSON file")}, true
		}
		res, err := gac.ApproveGuidePreSubmission(ctx, f.secondaryID, f.targetID, *detail.Value.LatestCompilationID, raw, f.idemKey)
		if err != nil {
			return flowResponseMsg{kind: f.kind, err: err, unknown: isUnknownOutcome(err)}, true
		}
		return flowResponseMsg{
			kind:    f.kind,
			summary: "Pre-submission & artifact policy approved.\n\n" + prettyJSON(res.Raw),
		}, true

	case flowActivateGuide:
		path := strings.TrimSpace(f.inputValue)
		if path == "" {
			grc, ok := client.(pmGuideReadinessClient)
			if !ok {
				return flowResponseMsg{kind: f.kind, err: errors.New("enter path to activation JSON file")}, true
			}
			res, err := grc.GuideActivationReadiness(ctx, f.secondaryID, f.targetID)
			if err != nil {
				return flowResponseMsg{kind: f.kind, err: err}, true
			}
			return flowResponseMsg{
				kind:    f.kind,
				summary: "Guide Activation Readiness:\n\n" + prettyJSON(res.Raw),
			}, true
		}
		gac := client.(pmGuideActivateClient)
		raw, err := os.ReadFile(path)
		if err != nil {
			return flowResponseMsg{kind: f.kind, err: errors.New("cannot read activation JSON file")}, true
		}
		res, err := gac.ActivateGuide(ctx, f.secondaryID, f.targetID, raw, f.idemKey)
		if err != nil {
			return flowResponseMsg{kind: f.kind, err: err, unknown: isUnknownOutcome(err)}, true
		}
		return flowResponseMsg{
			kind:    f.kind,
			summary: fmt.Sprintf("Guide activated!\nOperation ID: %s\nEffective At: %s", res.Value.OperationID, res.Value.EffectiveAt),
		}, true
	}
	return flowResponseMsg{}, false
}
