package tui

import (
	"bytes"
	"context"
	"crypto/rand"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"strings"
	"unicode/utf8"

	tea "charm.land/bubbletea/v2"
	"github.com/Flow-Research/workstream/cli/internal/api"
)

// Extended mutation interfaces satisfied automatically by *api.Client.
type submissionClient interface {
	SubmitSubmission(context.Context, string, string, api.SubmissionInput, *os.File) (api.Result[api.SubmissionReceipt], error)
	SubmissionOperation(context.Context, string, string, string) (api.Result[api.SubmissionProgress], error)
	SkipTask(context.Context, string, string, *string) (api.Result[api.ClaimedTask], error)
}

type reviewMutationClient interface {
	reviewClient
	ReviewClaim(context.Context, string, string, string) (api.RawJSONResult, error)
	ReviewRelease(context.Context, string, string, string) (api.RawJSONResult, error)
	SubmitReviewDecision(context.Context, string, string, []byte) (api.RawJSONResult, error)
}

type manageMutationClient interface {
	manageClient
	ProjectSummary(context.Context, string) (api.Result[api.ProjectWorkSummary], error)
	PublishTask(context.Context, string, string, string, *string) (api.Result[api.ManagerTask], error)
}

type operatorClient interface {
	adminClient
	CheckerRetrySources(context.Context, string, int, string) (api.Result[api.CheckerRetrySourcePage], error)
	RetryChecker(context.Context, string, string, string, string) (api.Result[api.CheckerRetryReceipt], error)
}

type flowKind int

const (
	flowNone flowKind = iota
	flowSubmitZip
	flowSkipTask
	flowReviewClaim
	flowReviewDecide
	flowReviewRelease
	flowPublishTask
	flowRetryChecker
	flowCreateProject
	flowCreateTask
	flowCreateGuide
	flowUploadGuideDoc
	flowRunGuideSetup
	flowConfigReviewPolicy
	flowConfigRevisionPolicy
	flowInspectGuideBundle
	flowApprovePrePolicy
	flowActivateGuide
	flowAddMember
	flowRevokeMember
	flowGuideReadiness
	flowExportCSV
)

type flowStep int

const (
	flowStepInput flowStep = iota
	flowStepConfirm
	flowStepPending
	flowStepDone
)

type flowState struct {
	kind          flowKind
	step          flowStep
	title         string
	targetID      string
	secondaryID   string // assignmentID, projectID, or queueEntryID
	inputLabel    string
	inputValue    string
	decision      string // accept | needs_revision | reject
	idemKey       string
	acknowledged  bool
	unknown       bool
	operationID   string
	resultSummary string
	errMsg        string
}

type flowResponseMsg struct {
	kind           flowKind
	summary        string
	operationID    string
	newProjectID   string
	newProjectName string
	unknown        bool
	err            error
}

func newUUIDv4() string {
	var b [16]byte
	_, _ = rand.Read(b[:])
	b[6] = (b[6] & 0x0f) | 0x40
	b[8] = (b[8] & 0x3f) | 0x80
	return fmt.Sprintf("%08x-%04x-%04x-%04x-%012x", b[0:4], b[4:6], b[6:8], b[8:10], b[10:16])
}

func (m *Model) canSubmitZip() bool {
	if m.ws.active != wsWork || !m.detail || m.tab != mine || m.task == nil {
		return false
	}
	_, ok := m.client.(submissionClient)
	return ok
}

func (m *Model) openSubmitZipFlow() {
	if !m.canSubmitZip() {
		return
	}
	assignmentID := m.selectedResource()
	m.flow = flowState{
		kind:        flowSubmitZip,
		step:        flowStepInput,
		title:       "Submit Work (ZIP)",
		targetID:    m.task.TaskID,
		secondaryID: assignmentID,
		inputLabel:  "Path to .zip file",
		idemKey:     newUUIDv4(),
	}
}

func (m *Model) openSkipTaskFlow() {
	if !m.canSubmitZip() {
		return
	}
	m.flow = flowState{
		kind:       flowSkipTask,
		step:       flowStepInput,
		title:      "Skip Task (Voluntary)",
		targetID:   m.task.TaskID,
		inputLabel: "Optional reason (Enter to continue)",
		idemKey:    newUUIDv4(),
	}
}

func (m *Model) openWorkspaceAction() tea.Cmd {
	switch m.ws.active {
	case wsManage:
		if m.ws.tabIdx == 1 && m.ws.selected >= 0 && m.ws.selected < len(m.ws.rows) {
			if _, ok := m.client.(manageMutationClient); !ok {
				return nil
			}
			r := m.ws.rows[m.ws.selected]
			if r.status != "draft" {
				return nil
			}
			m.flow = flowState{
				kind:        flowPublishTask,
				step:        flowStepConfirm,
				title:       "Publish Draft Task",
				targetID:    r.id,
				secondaryID: m.project,
				idemKey:     newUUIDv4(),
			}
		} else if m.ws.tabIdx == 2 && m.activeGuideID() != "" {
			if _, ok := m.client.(pmGuideActivateClient); ok {
				m.openActivateGuideFlow()
				return nil
			}
			return m.openGuideReadinessFlow(m.activeGuideID())
		}
	case wsAdmin:
		if m.ws.tabIdx == 3 && m.ws.selected >= 0 && m.ws.selected < len(m.ws.rows) {
			if _, ok := m.client.(operatorClient); !ok {
				return nil
			}
			r := m.ws.rows[m.ws.selected]
			if r.status != "eligible" {
				return nil
			}
			m.flow = flowState{
				kind:        flowRetryChecker,
				step:        flowStepInput,
				title:       "Retry Stuck Checker Run",
				targetID:    r.id,
				secondaryID: m.project,
				inputLabel:  "Retry reason (required)",
				inputValue:  "Operator retry after infrastructure failure",
				idemKey:     newUUIDv4(),
			}
		}
	case wsReview:
		if _, ok := m.client.(reviewMutationClient); !ok {
			return nil
		}
		if m.ws.reviewLeaseID != "" {
			m.flow = flowState{
				kind:       flowReviewDecide,
				step:       flowStepInput,
				title:      "Record Review Decision",
				targetID:   m.ws.reviewLeaseID,
				decision:   "accept",
				inputLabel: "Decision summary (1=accept  2=needs_revision  3=reject)",
				inputValue: "Satisfies all guide criteria.",
				idemKey:    newUUIDv4(),
			}
		} else if m.ws.reviewQueueID != "" {
			m.flow = flowState{
				kind:        flowReviewClaim,
				step:        flowStepConfirm,
				title:       "Claim Review Offer",
				targetID:    m.ws.reviewQueueID,
				secondaryID: m.project,
				idemKey:     newUUIDv4(),
			}
		}
	}
	return nil
}

func (m *Model) openCreateProjectFlow() {
	if _, ok := m.client.(pmProjectCreateClient); !ok {
		return
	}
	m.flow = flowState{
		kind:       flowCreateProject,
		step:       flowStepInput,
		title:      "Create New Project",
		targetID:   "new-project",
		inputLabel: "Project name (or Name | custom-slug)",
		idemKey:    newUUIDv4(),
	}
}

func (m *Model) openCreateTaskFlow() {
	if m.project == "" {
		return
	}
	if _, ok := m.client.(pmTaskCreateClient); !ok {
		return
	}
	m.flow = flowState{
		kind:        flowCreateTask,
		step:        flowStepInput,
		title:       "Create Draft Task",
		targetID:    m.project,
		secondaryID: m.project,
		decision:    "medium",
		inputLabel:  "Title | Description (description optional)",
		idemKey:     newUUIDv4(),
	}
}

func (m *Model) openAddMemberFlow() {
	if m.project == "" {
		return
	}
	if _, ok := m.client.(pmRolesWriteClient); !ok {
		return
	}
	m.flow = flowState{
		kind:        flowAddMember,
		step:        flowStepInput,
		title:       "Add Project Member",
		targetID:    m.project,
		secondaryID: m.project,
		decision:    "submitter",
		inputLabel:  "Member email or actor UUID",
		idemKey:     newUUIDv4(),
	}
}

func (m *Model) openRevokeMemberFlow() {
	if m.ws.active != wsManage || m.ws.tabIdx != 3 || m.ws.selected < 0 || m.ws.selected >= len(m.ws.rows) {
		return
	}
	if _, ok := m.client.(pmRolesWriteClient); !ok {
		return
	}
	r := m.ws.rows[m.ws.selected]
	if r.status != "active" {
		return
	}
	m.flow = flowState{
		kind:        flowRevokeMember,
		step:        flowStepInput,
		title:       "Revoke Project Member",
		targetID:    r.id,
		secondaryID: m.project,
		inputLabel:  "Revocation reason (required)",
		inputValue:  "Removed from project by project manager",
		idemKey:     newUUIDv4(),
	}
}

func (m *Model) openGuideReadinessFlow(guideID string) tea.Cmd {
	rc, ok := m.client.(pmGuideReadinessClient)
	if !ok || m.project == "" || guideID == "" {
		return nil
	}
	project := m.project
	ctx, cancel := context.WithCancel(m.ctx)
	m.cancel = cancel
	m.flow = flowState{
		kind:        flowGuideReadiness,
		step:        flowStepPending,
		title:       "Guide Activation Readiness",
		targetID:    guideID,
		secondaryID: project,
	}
	return func() tea.Msg {
		res, err := rc.GuideActivationReadiness(ctx, project, guideID)
		if err != nil {
			return flowResponseMsg{kind: flowGuideReadiness, err: err}
		}
		return flowResponseMsg{
			kind:    flowGuideReadiness,
			summary: "Guide Readiness (" + guideID + "):\n\n" + prettyJSON(res.Raw),
		}
	}
}

func (m *Model) openReviewReleaseFlow() {
	if m.ws.active != wsReview || m.ws.reviewLeaseID == "" {
		return
	}
	if _, ok := m.client.(reviewMutationClient); !ok {
		return
	}
	m.flow = flowState{
		kind:       flowReviewRelease,
		step:       flowStepInput,
		title:      "Release Review Lease",
		targetID:   m.ws.reviewLeaseID,
		inputLabel: "Release reason (required)",
		inputValue: "Releasing lease back to queue",
		idemKey:    newUUIDv4(),
	}
}

func (m *Model) flowKey(key tea.KeyPressMsg) tea.Cmd {
	k := key.String()
	if k == "ctrl+c" {
		m.closed = true
		m.invalidate()
		m.stop()
		return tea.Quit
	}
	if m.flow.step == flowStepPending {
		return nil
	}
	switch m.flow.step {
	case flowStepInput:
		if m.flow.kind == flowReviewDecide && (k == "1" || k == "2" || k == "3") && m.flow.inputValue == "" {
			m.flow.decision = [...]string{"accept", "needs_revision", "reject"}[int(k[0]-'1')]
			return nil
		}
		switch k {
		case "esc":
			m.flow = flowState{}
			return nil
		case "tab":
			switch m.flow.kind {
			case flowReviewDecide:
				switch m.flow.decision {
				case "accept":
					m.flow.decision = "needs_revision"
				case "needs_revision":
					m.flow.decision = "reject"
				default:
					m.flow.decision = "accept"
				}
			case flowCreateTask:
				switch m.flow.decision {
				case "small":
					m.flow.decision = "medium"
				case "medium":
					m.flow.decision = "large"
				default:
					m.flow.decision = "small"
				}
			case flowAddMember:
				if m.flow.decision == "submitter" {
					m.flow.decision = "reviewer"
				} else {
					m.flow.decision = "submitter"
				}
			case flowCreateGuide:
				switch m.flow.decision {
				case "text/markdown":
					m.flow.decision = "application/pdf"
				case "application/pdf":
					m.flow.decision = "text/plain"
				default:
					m.flow.decision = "text/markdown"
				}
			case flowRunGuideSetup:
				if m.flow.decision == "assistant" {
					m.flow.decision = "manager_authored"
				} else {
					m.flow.decision = "assistant"
				}
				m.flow.inputValue = m.flow.decision
			case flowConfigReviewPolicy:
				if m.flow.decision == "human_review=true" {
					m.flow.decision = "human_review=false"
				} else {
					m.flow.decision = "human_review=true"
				}
			}
			return nil
		case "enter":
			if err := m.validateFlowInput(); err != nil {
				m.flow.errMsg = err.Error()
				return nil
			}
			m.flow.errMsg = ""
			m.flow.step = flowStepConfirm
			m.flow.acknowledged = false
			return nil
		case "backspace":
			_, size := utf8.DecodeLastRuneInString(m.flow.inputValue)
			if size > 0 {
				m.flow.inputValue = m.flow.inputValue[:len(m.flow.inputValue)-size]
			}
		default:
			if key.Text != "" && len(m.flow.inputValue)+len(key.Text) <= 500 {
				m.flow.inputValue += key.Text
			}
		}
	case flowStepConfirm:
		switch k {
		case "esc":
			m.flow = flowState{}
		case "s":
			m.flow.acknowledged = true
		case "y":
			if m.flow.acknowledged {
				return m.dispatchFlow()
			}
		}
	case flowStepDone:
		switch k {
		case "esc", "enter":
			kind := m.flow.kind
			m.flow = flowState{}
			if m.ws.active != wsWork {
				return m.fetchWorkspace(m.ws.active, m.ws.tabIdx)
			}
			if kind == flowSubmitZip || kind == flowSkipTask {
				return m.refreshCurrent()
			}
		case "p":
			if m.flow.unknown {
				m.flow.step = flowStepConfirm
				m.flow.acknowledged = false
				m.flow.errMsg = ""
			}
		case "o":
			if m.flow.kind == flowSubmitZip && m.flow.operationID != "" {
				return m.observeSubmissionOperation()
			}
		}
	}
	return nil
}

func (m *Model) validateFlowInput() error {
	val := strings.TrimSpace(m.flow.inputValue)
	switch m.flow.kind {
	case flowSubmitZip:
		if val == "" {
			return errors.New("enter a path to a .zip file")
		}
		info, err := os.Stat(val)
		if err != nil || !info.Mode().IsRegular() || info.Size() <= 0 {
			return errors.New("file must exist and be a non-empty regular .zip file")
		}
		if info.Size() > api.MaxSubmissionZipBytes {
			return errors.New("ZIP exceeds maximum allowed size")
		}
	case flowUploadGuideDoc, flowApprovePrePolicy:
		if val == "" {
			return errors.New("enter a path to a regular file")
		}
		info, err := os.Stat(val)
		if err != nil || !info.Mode().IsRegular() || info.Size() <= 0 {
			return errors.New("file must exist and be a non-empty regular file")
		}
	case flowActivateGuide:
		if val != "" {
			info, err := os.Stat(val)
			if err != nil || !info.Mode().IsRegular() || info.Size() <= 0 {
				return errors.New("activation JSON file must exist and be non-empty")
			}
		}
	case flowRetryChecker, flowReviewRelease, flowReviewDecide, flowCreateProject, flowCreateTask, flowCreateGuide, flowAddMember, flowRevokeMember:
		if val == "" {
			return errors.New("a short text value is required")
		}
	}
	return nil
}

func slugifyProjectName(name string) string {
	var b strings.Builder
	prevDash := false
	for _, r := range strings.ToLower(strings.TrimSpace(name)) {
		if (r >= 'a' && r <= 'z') || (r >= '0' && r <= '9') {
			b.WriteRune(r)
			prevDash = false
		} else if !prevDash && b.Len() > 0 {
			b.WriteByte('-')
			prevDash = true
		}
	}
	out := strings.Trim(b.String(), "-")
	if out == "" {
		return "project"
	}
	if len(out) > 80 {
		out = strings.TrimRight(out[:80], "-")
	}
	return out
}

func (m *Model) dispatchFlow() tea.Cmd {
	f := m.flow
	m.flow.step = flowStepPending
	m.flow.errMsg = ""
	client := m.client
	ctx, cancel := context.WithCancel(m.ctx)
	m.cancel = cancel

	return func() (msg tea.Msg) {
		defer func() {
			if recover() != nil {
				msg = flowResponseMsg{kind: f.kind, err: &api.Failure{Code: "request_failed", OutcomeUnknown: true}, unknown: true}
			}
		}()
		if res, handled := dispatchGuideFlow(ctx, client, f); handled {
			return res
		}
		switch f.kind {
		case flowSubmitZip:
			sc := client.(submissionClient)
			file, err := os.Open(strings.TrimSpace(f.inputValue))
			if err != nil {
				return flowResponseMsg{kind: f.kind, err: errors.New("cannot open ZIP file")}
			}
			defer file.Close()
			res, err := sc.SubmitSubmission(ctx, f.targetID, f.idemKey, api.SubmissionInput{Assignment: f.secondaryID}, file)
			if err != nil {
				return flowResponseMsg{kind: f.kind, err: err, unknown: isUnknownOutcome(err)}
			}
			r := res.Value
			var sb strings.Builder
			fmt.Fprintf(&sb, "Status: %s\nOperation ID: %s\nTask Status: %s\nStage: %s\nReplayed: %v",
				r.Status, r.OperationID, r.TaskStatus, r.ProcessingStage, r.Replayed)
			if len(r.Feedback) > 0 {
				fmt.Fprintf(&sb, "\n\nPre-submission checks (%d):\n", len(r.Feedback))
				for _, item := range r.Feedback {
					sb.WriteString("  " + string(item) + "\n")
				}
			}
			return flowResponseMsg{kind: f.kind, summary: sb.String(), operationID: r.OperationID}

		case flowSkipTask:
			sc := client.(submissionClient)
			var reason *string
			if trimmed := strings.TrimSpace(f.inputValue); trimmed != "" {
				reason = &trimmed
			}
			res, err := sc.SkipTask(ctx, f.targetID, f.idemKey, reason)
			if err != nil {
				return flowResponseMsg{kind: f.kind, err: err, unknown: isUnknownOutcome(err)}
			}
			return flowResponseMsg{kind: f.kind, summary: fmt.Sprintf("Task skipped.\nTask ID: %s\nStatus: %s", res.Value.Task.ID, res.Value.Task.Status)}

		case flowPublishTask:
			mc := client.(manageMutationClient)
			res, err := mc.PublishTask(ctx, f.secondaryID, f.targetID, f.idemKey, nil)
			if err != nil {
				return flowResponseMsg{kind: f.kind, err: err, unknown: isUnknownOutcome(err)}
			}
			return flowResponseMsg{kind: f.kind, summary: fmt.Sprintf("Task published.\nTask ID: %s\nStatus: %s", res.Value.ID, res.Value.Status)}

		case flowRetryChecker:
			oc := client.(operatorClient)
			res, err := oc.RetryChecker(ctx, f.secondaryID, f.targetID, strings.TrimSpace(f.inputValue), f.idemKey)
			if err != nil {
				return flowResponseMsg{kind: f.kind, err: err, unknown: isUnknownOutcome(err)}
			}
			return flowResponseMsg{kind: f.kind, summary: fmt.Sprintf("Checker retry authorized.\nReceipt ID: %s\nSuccessor Run: %s", res.Value.ReceiptID, res.Value.Successor.RunID)}

		case flowReviewClaim:
			rc := client.(reviewMutationClient)
			res, err := rc.ReviewClaim(ctx, f.idemKey, f.targetID, f.secondaryID)
			if err != nil {
				return flowResponseMsg{kind: f.kind, err: err, unknown: isUnknownOutcome(err)}
			}
			return flowResponseMsg{kind: f.kind, summary: "Review lease claimed.\n\n" + prettyJSON(res.Raw)}

		case flowReviewRelease:
			rc := client.(reviewMutationClient)
			res, err := rc.ReviewRelease(ctx, f.targetID, f.idemKey, strings.TrimSpace(f.inputValue))
			if err != nil {
				return flowResponseMsg{kind: f.kind, err: err, unknown: isUnknownOutcome(err)}
			}
			return flowResponseMsg{kind: f.kind, summary: "Review lease released.\n\n" + prettyJSON(res.Raw)}

		case flowReviewDecide:
			rc := client.(reviewMutationClient)
			findings := []map[string]string{}
			if f.decision == "needs_revision" {
				findings = append(findings, map[string]string{
					"finding_kind": "blocking",
					"area":         "submission",
					"issue":        strings.TrimSpace(f.inputValue),
					"required_fix": "Address the noted issue and resubmit.",
				})
			}
			payload, _ := json.Marshal(map[string]any{
				"decision": f.decision,
				"summary":  strings.TrimSpace(f.inputValue),
				"findings": findings,
			})
			res, err := rc.SubmitReviewDecision(ctx, f.targetID, f.idemKey, payload)
			if err != nil {
				return flowResponseMsg{kind: f.kind, err: err, unknown: isUnknownOutcome(err)}
			}
			return flowResponseMsg{kind: f.kind, summary: "Review decision recorded (" + f.decision + ").\n\n" + prettyJSON(res.Raw)}

		case flowCreateProject:
			pc := client.(pmProjectCreateClient)
			parts := strings.SplitN(strings.TrimSpace(f.inputValue), "|", 2)
			name := strings.TrimSpace(parts[0])
			slug := slugifyProjectName(name)
			if len(parts) == 2 && strings.TrimSpace(parts[1]) != "" {
				slug = strings.TrimSpace(parts[1])
			}
			res, err := pc.CreateProject(ctx, api.ProjectCreate{Name: name, Slug: slug}, f.idemKey)
			if err != nil {
				return flowResponseMsg{kind: f.kind, err: err, unknown: isUnknownOutcome(err)}
			}
			return flowResponseMsg{
				kind:           f.kind,
				newProjectID:   res.Value.ID,
				newProjectName: res.Value.Name,
				summary:        fmt.Sprintf("Project created.\nName: %s\nSlug: %s\nProject ID: %s\nStatus: %s", res.Value.Name, slug, res.Value.ID, res.Value.Status),
			}

		case flowCreateTask:
			tc := client.(pmTaskCreateClient)
			parts := strings.SplitN(strings.TrimSpace(f.inputValue), "|", 2)
			title := strings.TrimSpace(parts[0])
			desc := title
			if len(parts) == 2 && strings.TrimSpace(parts[1]) != "" {
				desc = strings.TrimSpace(parts[1])
			}
			size := f.decision
			if size == "" {
				size = "medium"
			}
			payload, _ := json.Marshal(map[string]any{
				"title":       title,
				"description": desc,
				"task_size":   size,
				"skill_tags":  []string{},
			})
			res, err := tc.CreateTask(ctx, f.secondaryID, payload, f.idemKey)
			if err != nil {
				return flowResponseMsg{kind: f.kind, err: err, unknown: isUnknownOutcome(err)}
			}
			return flowResponseMsg{
				kind:    f.kind,
				summary: fmt.Sprintf("Draft task created.\nTitle: %s\nSize: %s\nTask ID: %s\nStatus: %s", res.Value.Title, res.Value.TaskSize, res.Value.ID, res.Value.Status),
			}

		case flowAddMember:
			rc := client.(pmRolesWriteClient)
			target := strings.TrimSpace(f.inputValue)
			role := f.decision
			if role == "" {
				role = "submitter"
			}
			bodyMap := map[string]any{
				"role":   role,
				"reason": "Granted by project manager in TUI",
			}
			if strings.Contains(target, "@") {
				bodyMap["target_actor_email"] = target
			} else {
				bodyMap["target_actor_profile_id"] = target
			}
			payload, _ := json.Marshal(bodyMap)
			res, err := rc.IssueProjectRole(ctx, f.secondaryID, payload, f.idemKey)
			if err != nil {
				return flowResponseMsg{kind: f.kind, err: err, unknown: isUnknownOutcome(err)}
			}
			return flowResponseMsg{
				kind:    f.kind,
				summary: fmt.Sprintf("Member added.\nActor: %s\nRole: %s\nGrant ID: %s\nStatus: %s", res.Value.ActorProfileID, res.Value.Role, res.Value.ID, res.Value.Status),
			}

		case flowRevokeMember:
			rc := client.(pmRolesWriteClient)
			payload, _ := json.Marshal(map[string]string{
				"reason": strings.TrimSpace(f.inputValue),
			})
			res, err := rc.RevokeProjectRole(ctx, f.secondaryID, f.targetID, payload, f.idemKey)
			if err != nil {
				return flowResponseMsg{kind: f.kind, err: err, unknown: isUnknownOutcome(err)}
			}
			return flowResponseMsg{
				kind:    f.kind,
				summary: fmt.Sprintf("Member grant revoked.\nActor: %s\nRole: %s\nStatus: %s", res.Value.ActorProfileID, res.Value.Role, res.Value.Status),
			}
		}
		return flowResponseMsg{kind: f.kind, err: errors.New("unsupported action")}
	}
}

func (m *Model) observeSubmissionOperation() tea.Cmd {
	sc, ok := m.client.(submissionClient)
	if !ok {
		return nil
	}
	f := m.flow
	m.flow.step = flowStepPending
	ctx, cancel := context.WithCancel(m.ctx)
	m.cancel = cancel
	return func() tea.Msg {
		res, err := sc.SubmissionOperation(ctx, f.targetID, f.operationID, "")
		if err != nil {
			return flowResponseMsg{kind: f.kind, err: err, operationID: f.operationID}
		}
		var buf bytes.Buffer
		_ = json.Indent(&buf, res.Raw, "", "  ")
		return flowResponseMsg{kind: f.kind, summary: "Observed operation:\n\n" + buf.String(), operationID: f.operationID}
	}
}

func isUnknownOutcome(err error) bool {
	var f *api.Failure
	return errors.As(err, &f) && f.OutcomeUnknown
}

func (m *Model) receiveFlow(msg flowResponseMsg) {
	if m.flow.kind != msg.kind {
		return
	}
	m.flow.step = flowStepDone
	m.flow.unknown = msg.unknown
	if msg.operationID != "" {
		m.flow.operationID = msg.operationID
	}
	if msg.err != nil {
		m.flow.errMsg = msg.err.Error()
		return
	}
	m.flow.errMsg = ""
	m.flow.resultSummary = msg.summary
	if msg.newProjectID != "" {
		m.project = msg.newProjectID
		m.projectName = msg.newProjectName
	}
}

func (m *Model) renderFlowModal() string {
	styles := m.styles()
	boxWidth := min(70, max(40, m.width-6))
	inner := max(26, boxWidth-6)
	var lines []string
	lines = append(lines, styles.brand.Render(strings.ToUpper(m.flow.title)), styles.divider.Render(strings.Repeat("─", inner)))

	switch m.flow.step {
	case flowStepInput:
		switch m.flow.kind {
		case flowReviewDecide:
			lines = append(lines, styles.heading.Render("Decision: "+m.flow.decision)+"  "+styles.muted.Render("(Tab to cycle)"))
		case flowCreateTask:
			lines = append(lines, styles.heading.Render("Task Size: "+m.flow.decision)+"  "+styles.muted.Render("(Tab to cycle)"))
		case flowAddMember:
			lines = append(lines, styles.heading.Render("Project Role: "+m.flow.decision)+"  "+styles.muted.Render("(Tab to cycle)"))
		case flowCreateGuide:
			lines = append(lines, styles.heading.Render("Document Media Type: "+m.flow.decision)+"  "+styles.muted.Render("(Tab to cycle)"))
		case flowRunGuideSetup:
			lines = append(lines, styles.heading.Render("Setup Mode: "+m.flow.decision)+"  "+styles.muted.Render("(Tab to cycle)"))
		case flowConfigReviewPolicy:
			lines = append(lines, styles.heading.Render("Review Mode: "+m.flow.decision)+"  "+styles.muted.Render("(Tab to toggle)"))
		}
		lines = append(lines,
			styles.secondary.Render(m.flow.inputLabel),
			styles.keyHint.Render("> ")+fitText(m.clean(m.flow.inputValue), max(1, inner-4))+styles.muted.Render("_"),
		)
		if m.flow.errMsg != "" {
			lines = append(lines, "", styles.error.Render(m.clean(m.flow.errMsg)))
		}
		lines = append(lines, "", styles.muted.Render("Enter review  Esc cancel"))

	case flowStepConfirm:
		lines = append(lines,
			"Target ID: "+m.clean(m.flow.targetID),
			"Idempotency-Key: "+styles.keyHint.Render(m.clean(m.flow.idemKey)),
		)
		if m.flow.inputValue != "" {
			lines = append(lines, "Input: "+fitText(m.clean(m.flow.inputValue), max(1, inner-8)))
		}
		switch m.flow.kind {
		case flowReviewDecide:
			lines = append(lines, "Decision: "+styles.heading.Render(m.flow.decision))
		case flowCreateTask:
			lines = append(lines, "Task Size: "+styles.heading.Render(m.flow.decision))
		case flowAddMember:
			lines = append(lines, "Project Role: "+styles.heading.Render(m.flow.decision))
		}
		if m.flow.acknowledged {
			lines = append(lines, "", styles.success.Render("✓ Key saved — press y to send one request"))
		} else {
			lines = append(lines, "", styles.caution.Render("Press s to confirm you saved Target ID + Idempotency-Key"))
		}
		lines = append(lines, "", styles.muted.Render("s saved  y send  Esc cancel"))

	case flowStepPending:
		lines = append(lines, styles.heading.Render("Sending one request..."), "", styles.muted.Render("Ctrl+C cancel"))

	case flowStepDone:
		if m.flow.errMsg != "" {
			lines = append(lines, styles.error.Render(m.clean(m.flow.errMsg)))
			if m.flow.unknown {
				lines = append(lines, "", styles.caution.Render("Outcome unknown — press p to explicitly replay the exact same request."))
			}
		} else {
			lines = append(lines, styles.success.Render("✓ Completed"), "", m.prose(m.flow.resultSummary))
		}
		hint := "Enter / Esc close"
		if m.flow.unknown {
			hint = "p replay  " + hint
		}
		if m.flow.kind == flowSubmitZip && m.flow.operationID != "" {
			hint = "o observe  " + hint
		}
		lines = append(lines, "", styles.muted.Render(hint))
	}

	content := strings.Join(lines, "\n")
	if !m.colorEnabled() {
		return content
	}
	return styles.modal.Width(boxWidth).Render(content)
}
