package tui

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"math/big"
	"os"
	"path/filepath"
	"strings"

	tea "charm.land/bubbletea/v2"
	"charm.land/lipgloss/v2"
	"github.com/Flow-Research/workstream/cli/internal/api"
)

// Narrow optional interfaces satisfied automatically by *api.Client for Project Manager workflows.
type pmProjectCreateClient interface {
	CreateProject(context.Context, api.ProjectCreate, string) (api.Result[api.Project], error)
}

type pmTaskCreateClient interface {
	CreateTask(context.Context, string, json.RawMessage, string) (api.Result[api.ManagerTask], error)
}

type pmGuidesClient interface {
	ProjectGuides(context.Context, string, api.PageQuery) (api.Result[api.ProjectGuidePage], error)
}

type pmGuideReadinessClient interface {
	GuideActivationReadiness(context.Context, string, string) (api.Result[api.GuideActivationReadiness], error)
}

type pmRolesReadClient interface {
	ProjectRoles(context.Context, string, int, *string, *string, *string) (api.Result[api.ProjectRolePage], error)
}

type pmRolesWriteClient interface {
	IssueProjectRole(context.Context, string, json.RawMessage, string) (api.Result[api.ProjectRoleReceipt], error)
	RevokeProjectRole(context.Context, string, string, json.RawMessage, string) (api.Result[api.ProjectRoleReceipt], error)
}

type pmContributionsClient interface {
	Contributions(context.Context, bool, api.ContributionFilters, io.Writer) error
	ContributionCSV(context.Context, bool, api.ContributionFilters, io.Writer) error
}

// Compile-time proof that *api.Client satisfies every PM TUI capability interface.
var (
	_ pmProjectCreateClient  = (*api.Client)(nil)
	_ pmTaskCreateClient     = (*api.Client)(nil)
	_ pmGuidesClient         = (*api.Client)(nil)
	_ pmGuideReadinessClient = (*api.Client)(nil)
	_ pmRolesReadClient      = (*api.Client)(nil)
	_ pmRolesWriteClient     = (*api.Client)(nil)
	_ pmContributionsClient  = (*api.Client)(nil)
)

type pmDashboardData struct {
	ProjectName     string
	ProjectID       string
	Summary         *api.ProjectWorkSummary
	ActiveGuideVer  string
	HasActiveGuide  bool
	TeamActiveCount int
	HasTeamCount    bool
	SummaryErr      string
}

var pmTaskFilterCycle = []string{"", "draft", "ready", "in_progress", "review_pending", "needs_revision", "accepted"}

func pmTabs() []string {
	return []string{"Dashboard", "Tasks", "Guides", "Team", "Submissions", "Records"}
}

func (m *Model) fetchManageProjects(ctx context.Context, gen uint64, tabIdx int) workspaceResponse {
	var rows []row
	var details []string
	if ac, ok := m.client.(adminClient); ok {
		if res, err := ac.ProjectCatalogue(ctx, 50, nil); err == nil {
			for _, p := range res.Value.Items {
				rows = append(rows, row{id: p.ProjectID, project: p.ProjectID, title: p.Name, status: p.Status})
				details = append(details, fmt.Sprintf(
					"%s\nStatus: %s\nProject ID: %s\n\nPress Enter to open Project Dashboard.\nPress p to create a new project.",
					p.Name, p.Status, p.ProjectID,
				))
			}
			return workspaceResponse{
				generation: gen, ws: wsManage, tabIdx: tabIdx, rows: rows, details: details,
				body: m.renderPMNoProject(),
			}
		}
	}
	if res, err := m.client.MyProjects(ctx, api.PageQuery{Limit: 50}); err == nil {
		for _, p := range res.Value.Items {
			rows = append(rows, row{id: p.ProjectID, project: p.ProjectID, title: p.Name, status: p.Status})
			details = append(details, fmt.Sprintf(
				"%s\nStatus: %s\nProject ID: %s\n\nPress Enter to open Project Dashboard.\nPress p to create a new project.",
				p.Name, p.Status, p.ProjectID,
			))
		}
		return workspaceResponse{
			generation: gen, ws: wsManage, tabIdx: tabIdx, rows: rows, details: details,
			body: m.renderPMNoProject(),
		}
	}
	return workspaceResponse{generation: gen, ws: wsManage, tabIdx: tabIdx, body: m.renderPMNoProject()}
}

func (m *Model) fetchManageTab(ctx context.Context, gen uint64, project string, tabIdx int) workspaceResponse {
	if project == "" {
		return m.fetchManageProjects(ctx, gen, tabIdx)
	}

	switch tabIdx {
	case 0: // Dashboard
		data := pmDashboardData{
			ProjectName: m.projectName,
			ProjectID:   project,
		}
		if mmc, ok := m.client.(manageMutationClient); ok {
			res, err := mmc.ProjectSummary(ctx, project)
			if err != nil {
				var failure *api.Failure
				if errorAsFailure(err, &failure) && failure.Status == 401 {
					return workspaceResponse{generation: gen, ws: wsManage, tabIdx: tabIdx, err: err}
				}
				data.SummaryErr = err.Error()
			} else {
				s := res.Value
				data.Summary = &s
			}
		}
		if mc, ok := m.client.(manageClient); ok {
			if res, err := mc.ActiveGuide(ctx, project); err == nil {
				data.HasActiveGuide = true
				data.ActiveGuideVer = extractActiveGuideVersion(res.Value)
			}
		}
		if rc, ok := m.client.(pmRolesReadClient); ok {
			active := "active"
			if res, err := rc.ProjectRoles(ctx, project, 100, nil, &active, nil); err == nil {
				data.TeamActiveCount = len(res.Value.Items)
				data.HasTeamCount = true
			}
		}
		return workspaceResponse{
			generation: gen,
			ws:         wsManage,
			tabIdx:     tabIdx,
			pmDash:     &data,
		}

	case 1: // Tasks
		mc, ok := m.client.(manageClient)
		if !ok {
			return workspaceResponse{generation: gen, ws: wsManage, tabIdx: tabIdx, body: "Manage client unavailable."}
		}
		var filters api.TaskFilters
		if m.ws.pmTaskFilter != "" {
			st := m.ws.pmTaskFilter
			filters.Status = &st
		}
		res, err := mc.Tasks(ctx, project, 50, nil, filters)
		if err != nil {
			return workspaceResponse{generation: gen, ws: wsManage, tabIdx: tabIdx, err: err}
		}
		rows := make([]row, 0, len(res.Value.Items))
		details := make([]string, 0, len(res.Value.Items))
		for _, t := range res.Value.Items {
			rows = append(rows, row{id: t.TaskID, task: t.TaskID, project: t.ProjectID, title: t.Title, status: t.Status})
			actionHint := ""
			if t.Status == "draft" {
				actionHint = "\n\nActions:  [a] Publish draft -> ready   [n] New draft task"
			} else {
				actionHint = "\n\nActions:  [n] New draft task   [f] Filter status"
			}
			details = append(details, fmt.Sprintf(
				"%s\nStatus: %s\nTask ID: %s\nProject ID: %s\nCreated: %s\nUpdated: %s%s",
				t.Title, t.Status, t.TaskID, t.ProjectID, t.CreatedAt, t.UpdatedAt, actionHint,
			))
		}
		body := "No tasks match this filter.\n\nPress n to create a new draft task, or f to change status filter."
		return workspaceResponse{generation: gen, ws: wsManage, tabIdx: tabIdx, rows: rows, details: details, body: body}

	case 2: // Guides
		if m.ws.pmGuideID != "" {
			return m.fetchManageGuideDetail(ctx, gen, project, m.ws.pmGuideID)
		}
		if gc, ok := m.client.(pmGuidesClient); ok {
			res, err := gc.ProjectGuides(ctx, project, api.PageQuery{Limit: 50})
			if err != nil {
				return workspaceResponse{generation: gen, ws: wsManage, tabIdx: tabIdx, err: err}
			}
			rows := make([]row, 0, len(res.Value.Items))
			details := make([]string, 0, len(res.Value.Items))
			for _, g := range res.Value.Items {
				rows = append(rows, row{id: g.GuideID, project: project, title: "Guide " + g.Version, status: g.Status})
				eff := "not yet active"
				if g.EffectiveAt != nil && *g.EffectiveAt != "" {
					eff = *g.EffectiveAt
				}
				hint := "\n\nPress Enter to open Guide Setup Control Center.\nActions:  [n] New guide   [u] Upload doc   [s] Run setup   [v] Review   [x] Revision   [a] Activate"
				if g.Status == "active" {
					hint = "\n\nThis guide version is currently active.\nPress Enter to inspect policies, or [n] to create a new version."
				}
				details = append(details, fmt.Sprintf(
					"Guide %s\nStatus: %s\nGuide ID: %s\nCreated: %s\nEffective: %s%s",
					g.Version, g.Status, g.GuideID, g.CreatedAt, eff, hint,
				))
			}
			return workspaceResponse{
				generation: gen, ws: wsManage, tabIdx: tabIdx, rows: rows, details: details,
				body: "No guides found for this project yet.\n\nPress n to create your first guide version.",
			}
		}
		// Fallback to ActiveGuide when client only implements manageClient.
		if mc, ok := m.client.(manageClient); ok {
			res, err := mc.ActiveGuide(ctx, project)
			if err != nil {
				return workspaceResponse{generation: gen, ws: wsManage, tabIdx: tabIdx, err: err}
			}
			return workspaceResponse{generation: gen, ws: wsManage, tabIdx: tabIdx, body: prettyJSON(res.Value)}
		}
		return workspaceResponse{generation: gen, ws: wsManage, tabIdx: tabIdx, body: "Guides client unavailable."}

	case 3: // Team
		rc, ok := m.client.(pmRolesReadClient)
		if !ok {
			return workspaceResponse{generation: gen, ws: wsManage, tabIdx: tabIdx, body: "Project team client unavailable."}
		}
		res, err := rc.ProjectRoles(ctx, project, 50, nil, nil, nil)
		if err != nil {
			return workspaceResponse{generation: gen, ws: wsManage, tabIdx: tabIdx, err: err}
		}
		rows := make([]row, 0, len(res.Value.Items))
		details := make([]string, 0, len(res.Value.Items))
		for _, g := range res.Value.Items {
			shortActor := g.ActorProfileID
			if len(shortActor) > 12 {
				shortActor = shortActor[:8] + "..." + shortActor[len(shortActor)-4:]
			}
			rows = append(rows, row{id: g.ID, project: project, title: g.Role + " · " + shortActor, status: g.Status})
			hint := "\n\nActions:  [n] Add member"
			if g.Status == "active" {
				hint += "   [x] Revoke member"
			}
			revokedLine := ""
			if g.RevokedAt != nil && *g.RevokedAt != "" {
				revokedLine = "\nRevoked At: " + *g.RevokedAt
			}
			details = append(details, fmt.Sprintf(
				"Role: %s\nStatus: %s\nActor ID: %s\nGrant ID: %s\nGranted At: %s\nReason: %s%s%s",
				g.Role, g.Status, g.ActorProfileID, g.ID, g.GrantedAt, g.GrantReason, revokedLine, hint,
			))
		}
		return workspaceResponse{
			generation: gen, ws: wsManage, tabIdx: tabIdx, rows: rows, details: details,
			body: "No project members granted yet.\n\nPress n to add a Submitter or Reviewer.",
		}

	case 4: // Submissions
		mc, ok := m.client.(manageClient)
		if !ok {
			return workspaceResponse{generation: gen, ws: wsManage, tabIdx: tabIdx, body: "Manage client unavailable."}
		}
		res, err := mc.ProjectSubmissions(ctx, project, api.ProjectWorkQuery{PageQuery: api.PageQuery{Limit: 50}})
		if err != nil {
			return workspaceResponse{generation: gen, ws: wsManage, tabIdx: tabIdx, err: err}
		}
		rows := make([]row, 0, len(res.Value.Items))
		details := make([]string, 0, len(res.Value.Items))
		for _, s := range res.Value.Items {
			rows = append(rows, row{id: s.SubmissionID, task: s.TaskID, project: s.ProjectID, title: s.Title, status: s.Status})
			details = append(details, fmt.Sprintf(
				"%s\nStatus: %s\nSubmitter: %s\nSubmitted: %s\nSubmission ID: %s\nTask ID: %s",
				s.Title, s.Status, s.SubmitterActorID, s.SubmittedAt, s.SubmissionID, s.TaskID,
			))
		}
		return workspaceResponse{
			generation: gen, ws: wsManage, tabIdx: tabIdx, rows: rows, details: details,
			body: "No submissions recorded for this project yet.",
		}

	default: // Records (Verified Contributions)
		cc, ok := m.client.(pmContributionsClient)
		if !ok {
			return workspaceResponse{generation: gen, ws: wsManage, tabIdx: tabIdx, body: "Contribution records client unavailable."}
		}
		var buf bytes.Buffer
		if err := cc.Contributions(ctx, true, api.ContributionFilters{Project: project}, &buf); err != nil {
			return workspaceResponse{generation: gen, ws: wsManage, tabIdx: tabIdx, err: err}
		}
		var envelope struct {
			Items []api.ContributionRecord `json:"items"`
		}
		if err := json.Unmarshal(buf.Bytes(), &envelope); err != nil {
			return workspaceResponse{generation: gen, ws: wsManage, tabIdx: tabIdx, err: err}
		}
		limit := min(50, len(envelope.Items))
		rows := make([]row, 0, limit)
		details := make([]string, 0, limit)
		for _, rec := range envelope.Items[:limit] {
			who := rec.Contributor
			if rec.DisplayName != nil && *rec.DisplayName != "" {
				who = *rec.DisplayName
			}
			title := rec.TaskTitle
			if title == "" {
				title = rec.Task
			}
			rows = append(rows, row{id: rec.ID, task: rec.Task, project: rec.Project, title: title + " · " + who, status: rec.Type})
			var awards strings.Builder
			if len(rec.Awards) == 0 {
				awards.WriteString("unpaid")
			} else {
				for i, a := range rec.Awards {
					if i > 0 {
						awards.WriteString(", ")
					}
					fmt.Fprintf(&awards, "%s %s (%s)", a.Quantity, a.Unit, a.Instrument)
				}
			}
			details = append(details, fmt.Sprintf(
				"%s\nType: %s\nContributor: %s (%s)\nAwards: %s\nRecorded: %s\nContribution ID: %s\n\nPress e to export verified CSV.",
				title, rec.Type, who, rec.Contributor, awards.String(), rec.RecordedAt, rec.ID,
			))
		}
		return workspaceResponse{
			generation: gen, ws: wsManage, tabIdx: tabIdx, rows: rows, details: details,
			body: "No verified contribution records yet.\n\nPress e to export CSV.",
		}
	}
}

func extractActiveGuideVersion(raw json.RawMessage) string {
	var envelope struct {
		Guide struct {
			Version string `json:"version"`
		} `json:"guide"`
		GuideVersion string `json:"guide_version"`
	}
	if json.Unmarshal(raw, &envelope) == nil {
		if envelope.Guide.Version != "" {
			return envelope.Guide.Version
		}
		if envelope.GuideVersion != "" {
			return envelope.GuideVersion
		}
	}
	return "active"
}

func (m *Model) renderPMNoProject() string {
	styles := m.styles()
	lines := []string{
		styles.heading.Render("PROJECT MANAGER DASHBOARD"),
		"",
		"No project selected yet.",
		"",
		styles.action.Render("[p]") + " Create a new project",
		styles.action.Render("[g]") + " Pick an existing project",
	}
	return strings.Join(lines, "\n")
}

func (m *Model) renderPMDashboard(width int) string {
	data := m.ws.pmDash
	if data == nil {
		return m.renderPMNoProject()
	}
	styles := m.styles()
	name := data.ProjectName
	if name == "" {
		name = data.ProjectID
	}

	// Guide status badge
	guideBadge := styles.caution.Render("⚠ No Active Guide")
	if data.HasActiveGuide {
		guideBadge = styles.success.Render("● Active Guide " + m.clean(data.ActiveGuideVer))
	}
	teamBadge := ""
	if data.HasTeamCount {
		teamBadge = "   " + styles.muted.Render(fmt.Sprintf("Team: %d active", data.TeamActiveCount))
	}

	header := styles.heading.Render("PROJECT DASHBOARD  ·  "+m.clean(name)) + "\n" +
		guideBadge + teamBadge + "   " + styles.muted.Render("ID: "+m.clean(data.ProjectID))

	if data.Summary == nil {
		errText := "Summary unavailable."
		if data.SummaryErr != "" {
			errText = m.clean(data.SummaryErr)
		}
		return header + "\n\n" + styles.error.Render(errText) + "\n\n" + m.renderPMQuickActions()
	}

	s := data.Summary
	countStr := func(key string) string {
		if v := s.Tasks[key]; v != nil {
			return v.String()
		}
		return "0"
	}
	bigStr := func(v *big.Int) string {
		if v == nil {
			return "0"
		}
		return v.String()
	}

	// Pipeline KPI Strip
	pipelineItems := []struct {
		label string
		val   string
		tone  lipgloss.Style
	}{
		{"DRAFT", countStr("draft"), styles.muted},
		{"READY", countStr("ready"), styles.action},
		{"ACTIVE", countStr("in_progress"), styles.action},
		{"CHECKING", countStr("evaluation_pending"), styles.caution},
		{"REVIEW", countStr("review_pending"), styles.caution},
		{"REVISION", countStr("needs_revision"), styles.error},
		{"ACCEPTED", countStr("accepted"), styles.success},
	}

	var pipelineRow string
	if !m.colorEnabled() || width < 72 {
		parts := make([]string, 0, len(pipelineItems))
		for _, it := range pipelineItems {
			parts = append(parts, fmt.Sprintf("%s: %s", it.label, it.val))
		}
		pipelineRow = "Task Pipeline:  " + strings.Join(parts, "  |  ")
	} else {
		cardW := max(11, (width-6)/len(pipelineItems)-1)
		cards := make([]string, 0, len(pipelineItems))
		for _, it := range pipelineItems {
			card := styles.card.Padding(0, 1).Width(cardW).
				Render(styles.muted.Render(it.label) + "\n" + it.tone.Bold(true).Render(it.val))
			cards = append(cards, card)
		}
		pipelineRow = lipgloss.JoinHorizontal(lipgloss.Top, cards...)
	}

	// Health & Submissions Cards
	rateStr := "—"
	if s.AcceptanceRate != nil {
		rateStr = fmt.Sprintf("%.1f%%", *s.AcceptanceRate*100)
	}
	infraFailures := bigStr(s.CheckerInfrastructureFailures)
	infraStyle := styles.success
	if s.CheckerInfrastructureFailures != nil && s.CheckerInfrastructureFailures.Sign() > 0 {
		infraStyle = styles.error
	}

	leftCardBody := strings.Join([]string{
		styles.heading.Render("LIVE HEALTH"),
		fmt.Sprintf("Acceptance Rate : %s", styles.success.Render(rateStr)),
		fmt.Sprintf("Assignments     : %s active  ·  %s closed", bigStr(s.Assignments.Active), bigStr(s.Assignments.Closed)),
		fmt.Sprintf("Checker Failures: %s", infraStyle.Render(infraFailures)),
	}, "\n")

	rightCardBody := strings.Join([]string{
		styles.heading.Render("SUBMISSION FUNNEL"),
		fmt.Sprintf("Eval Pending    : %s", bigStr(s.Submissions.EvaluationPending)),
		fmt.Sprintf("Review Pending  : %s", bigStr(s.Submissions.ReviewPending)),
		fmt.Sprintf("Outcomes        : %s ok · %s rev · %s rej",
			bigStr(s.Submissions.Accepted), bigStr(s.Submissions.NeedsRevision), bigStr(s.Submissions.Rejected)),
	}, "\n")

	var healthSection string
	if !m.colorEnabled() || width < 76 {
		healthSection = leftCardBody + "\n\n" + rightCardBody
	} else {
		halfW := max(30, (width-6)/2)
		box := styles.card.Padding(0, 1).Width(halfW)
		healthSection = lipgloss.JoinHorizontal(lipgloss.Top, box.Render(leftCardBody), "  ", box.Render(rightCardBody))
	}

	// Awards Section
	var awardsLines []string
	awardsLines = append(awardsLines, styles.heading.Render("EARNED AWARD TOTALS"))
	if len(s.AwardTotals) == 0 {
		awardsLines = append(awardsLines, styles.muted.Render("No awards committed yet."))
	} else {
		for _, a := range s.AwardTotals {
			awardsLines = append(awardsLines, fmt.Sprintf("  %s / %s : %s", a.Instrument, a.Unit, styles.action.Render(a.Quantity)))
		}
	}

	return strings.Join([]string{
		header,
		"",
		pipelineRow,
		"",
		healthSection,
		"",
		strings.Join(awardsLines, "\n"),
		"",
		m.renderPMQuickActions(),
	}, "\n")
}

func (m *Model) renderPMQuickActions() string {
	styles := m.styles()
	return styles.muted.Render("Quick Actions: ") +
		styles.action.Render("[n]") + " New Task   " +
		styles.action.Render("[p]") + " New Project   " +
		styles.action.Render("[2]") + " Tasks   " +
		styles.action.Render("[3]") + " Guides   " +
		styles.action.Render("[4]") + " Team   " +
		styles.action.Render("[5]") + " Submissions   " +
		styles.action.Render("[6]") + " Records"
}

func (m *Model) manageFooterHints() string {
	if m.project == "" {
		return "j/k select project  Enter open dashboard  p new project  r refresh  w role  : jump  q quit"
	}
	switch m.ws.tabIdx {
	case 0:
		return "n new task  p new project  1-6 tabs  g projects  r refresh  w role  : jump  q quit"
	case 1:
		filterLabel := "all"
		if m.ws.pmTaskFilter != "" {
			filterLabel = m.ws.pmTaskFilter
		}
		return fmt.Sprintf("j/k move  n new task  a publish  f status:%s  1-6 tabs  g projects  q quit", filterLabel)
	case 2:
		if m.ws.pmGuideID != "" {
			return "u upload  s setup  i proposals  v review  x revision  o approve  a activate  Esc back"
		}
		return "j/k move  Enter setup  n new guide  u upload  s setup  v review  a activate  1-6 tabs"
	case 3:
		return "j/k move  n add member  x revoke  1-6 tabs  g projects  r refresh  w role  q quit"
	case 4:
		return "j/k move  1-6 tabs  g projects  r refresh  w role  : jump  q quit"
	case 5:
		return "j/k move  e export CSV  1-6 tabs  g projects  r refresh  w role  : jump  q quit"
	default:
		return "j/k move  1-6 tabs  g projects  r refresh  w role  : jump  q quit"
	}
}

func (m *Model) exportProjectContributionsCSV() tea.Cmd {
	cc, ok := m.client.(pmContributionsClient)
	if !ok || m.project == "" {
		return nil
	}
	project := m.project
	ctx, cancel := context.WithCancel(m.ctx)
	m.cancel = cancel
	m.flow = flowState{
		kind:     flowExportCSV,
		step:     flowStepPending,
		title:    "Export Contributions CSV",
		targetID: project,
	}
	return func() tea.Msg {
		dir, err := os.Getwd()
		if err != nil {
			dir = os.TempDir()
		}
		filename := fmt.Sprintf("workstream-contributions-%s.csv", project[:8])
		outPath := filepath.Join(dir, filename)
		f, err := os.OpenFile(outPath, os.O_CREATE|os.O_WRONLY|os.O_TRUNC, 0o600)
		if err != nil {
			return flowResponseMsg{kind: flowExportCSV, err: err}
		}
		err = cc.ContributionCSV(ctx, true, api.ContributionFilters{Project: project}, f)
		closeErr := f.Close()
		if err != nil {
			_ = os.Remove(outPath)
			return flowResponseMsg{kind: flowExportCSV, err: err}
		}
		if closeErr != nil {
			return flowResponseMsg{kind: flowExportCSV, err: closeErr}
		}
		return flowResponseMsg{
			kind:    flowExportCSV,
			summary: fmt.Sprintf("Exported verified contribution CSV.\n\nSaved to: %s", outPath),
		}
	}
}
