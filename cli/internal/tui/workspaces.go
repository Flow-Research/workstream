package tui

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"strings"
	"time"

	tea "charm.land/bubbletea/v2"
	"github.com/Flow-Research/workstream/cli/internal/api"
)

type workspace int

const (
	wsWork workspace = iota
	wsReview
	wsManage
	wsFinance
	wsAdmin
)

func (w workspace) Label() string {
	return [...]string{"Work", "Review", "Manage", "Finance", "Admin"}[w]
}

// Optional role capability interfaces satisfied directly by *api.Client without
// widening the base contributor Client interface used by existing unit tests.
type adminClient interface {
	ProjectCatalogue(context.Context, int, *string) (api.Result[api.ProjectCataloguePage], error)
	AdminRoleGrants(context.Context, *string, api.AdminGrantQuery) (api.Result[api.AdminRoleGrantPage], error)
	AdminRoleDefinitions(context.Context) (api.Result[api.AdminRoleDefinitions], error)
}

type manageClient interface {
	Tasks(context.Context, string, int, *string, api.TaskFilters) (api.Result[api.TaskPage], error)
	ActiveGuide(context.Context, string) (api.Result[json.RawMessage], error)
	ProjectSubmissions(context.Context, string, api.ProjectWorkQuery) (api.Result[api.ProjectSubmissionPage], error)
}

type financeClient interface {
	ContributionPolicyVersions(context.Context, string, api.PageQuery) (api.Result[api.ContributionPolicyVersionPage], error)
}

type reviewClient interface {
	ReviewCurrent(context.Context, string) (api.RawJSONResult, error)
}

type earningsClient interface {
	MySummary(context.Context, *string) (api.Result[api.ContributorWorkSummary], error)
}

type workspaceResponse struct {
	generation    uint64
	ws            workspace
	tabIdx        int
	rows          []row
	details       []string
	body          string
	reviewLeaseID string
	reviewQueueID string
	err           error
}

type workspaceState struct {
	active        workspace
	tabIdx        int
	rows          []row
	details       []string
	selected      int
	body          string
	reviewLeaseID string
	reviewQueueID string
	loading       bool
	errMsg        string
}

func (m *Model) availableWorkspaces() []workspace {
	list := []workspace{wsWork}
	if _, ok := m.client.(reviewClient); ok {
		list = append(list, wsReview)
	}
	if _, ok := m.client.(manageClient); ok {
		list = append(list, wsManage)
	}
	if _, ok := m.client.(financeClient); ok {
		list = append(list, wsFinance)
	}
	if len(m.adminRoles) > 0 {
		if _, ok := m.client.(adminClient); ok {
			list = append(list, wsAdmin)
		}
	}
	return list
}

func (m *Model) workspaceTabs(w workspace) []string {
	switch w {
	case wsReview:
		return []string{"Queue"}
	case wsManage:
		return []string{"Tasks", "Active Guide", "Submissions", "Summary"}
	case wsFinance:
		return []string{"Pay Rates"}
	case wsAdmin:
		return []string{"Projects", "Role Grants", "Roles", "Stuck Checks"}
	default:
		return []string{"Ready", "Mine", "Submissions"}
	}
}

func (m *Model) switchWorkspace(target workspace) tea.Cmd {
	allowed := m.availableWorkspaces()
	found := false
	for _, w := range allowed {
		if w == target {
			found = true
			break
		}
	}
	if !found {
		return nil
	}
	if target == wsWork {
		m.ws = workspaceState{active: wsWork}
		if m.project == "" {
			m.picker = true
			return m.begin(projectsRead)
		}
		return m.begin(pageRead)
	}
	m.invalidate()
	m.ws = workspaceState{active: target, tabIdx: 0, loading: true}
	return m.fetchWorkspace(target, 0)
}

func (m *Model) cycleWorkspace() tea.Cmd {
	list := m.availableWorkspaces()
	if len(list) <= 1 {
		return nil
	}
	idx := 0
	for i, w := range list {
		if w == m.ws.active {
			idx = i
			break
		}
	}
	return m.switchWorkspace(list[(idx+1)%len(list)])
}

func (m *Model) fetchWorkspace(w workspace, tabIdx int) tea.Cmd {
	m.invalidate()
	m.ws.active = w
	m.ws.tabIdx = tabIdx
	m.ws.loading = true
	m.ws.errMsg = ""
	m.ws.rows = nil
	m.ws.details = nil
	m.ws.selected = 0
	m.ws.body = ""
	gen := m.generation
	project := m.project
	client := m.client
	ctx, cancel := context.WithCancel(m.ctx)
	m.cancel = cancel

	return func() (msg tea.Msg) {
		defer func() {
			if recover() != nil {
				msg = workspaceResponse{generation: gen, ws: w, tabIdx: tabIdx, err: &api.Failure{Code: "request_failed"}}
			}
		}()
		switch w {
		case wsAdmin:
			ac, ok := client.(adminClient)
			if !ok {
				return workspaceResponse{generation: gen, ws: w, tabIdx: tabIdx, body: "Admin client unavailable."}
			}
			switch tabIdx {
			case 0: // System Projects
				res, err := ac.ProjectCatalogue(ctx, 50, nil)
				if err != nil {
					return workspaceResponse{generation: gen, ws: w, tabIdx: tabIdx, err: err}
				}
				rows := make([]row, 0, len(res.Value.Items))
				details := make([]string, 0, len(res.Value.Items))
				for _, p := range res.Value.Items {
					rows = append(rows, row{id: p.ProjectID, project: p.ProjectID, title: p.Name, status: p.Status})
					details = append(details, fmt.Sprintf(
						"%s\nStatus: %s\nProject ID: %s\n\nPress Enter to open this project in Manage / Finance / Work.",
						p.Name, p.Status, p.ProjectID,
					))
				}
				return workspaceResponse{generation: gen, ws: w, tabIdx: tabIdx, rows: rows, details: details}
			case 1: // Role Grants
				res, err := ac.AdminRoleGrants(ctx, nil, api.AdminGrantQuery{Scope: "system", Limit: 50})
				if err != nil {
					return workspaceResponse{generation: gen, ws: w, tabIdx: tabIdx, err: err}
				}
				rows := make([]row, 0, len(res.Value.Items))
				details := make([]string, 0, len(res.Value.Items))
				for _, g := range res.Value.Items {
					scope := g.ScopeType
					if g.ScopeProjectID != nil && *g.ScopeProjectID != "" {
						scope += " · " + *g.ScopeProjectID
					}
					rows = append(rows, row{id: g.GrantID, title: g.Role + " (" + g.ScopeType + ")", status: g.Status})
					details = append(details, fmt.Sprintf(
						"Role: %s\nStatus: %s\nScope: %s\nTarget Actor: %s\nGranted At: %s\nReason: %s\nGrant ID: %s",
						g.Role, g.Status, scope, g.TargetActorProfileID, g.GrantedAt, g.GrantReason, g.GrantID,
					))
				}
				return workspaceResponse{generation: gen, ws: w, tabIdx: tabIdx, rows: rows, details: details}
			case 2: // Role Definitions
				res, err := ac.AdminRoleDefinitions(ctx)
				if err != nil {
					return workspaceResponse{generation: gen, ws: w, tabIdx: tabIdx, err: err}
				}
				rows := make([]row, 0, len(res.Value.Items))
				details := make([]string, 0, len(res.Value.Items))
				for _, rd := range res.Value.Items {
					rows = append(rows, row{id: rd.Role, title: rd.Role, status: fmt.Sprintf("%d perms", len(rd.PermissionIDs))})
					details = append(details, fmt.Sprintf(
						"Role: %s\nScopes: %s\n\nPermissions (%d):\n- %s",
						rd.Role, strings.Join(rd.AllowedScopes, ", "), len(rd.PermissionIDs), strings.Join(rd.PermissionIDs, "\n- "),
					))
				}
				return workspaceResponse{generation: gen, ws: w, tabIdx: tabIdx, rows: rows, details: details}
			default: // Stuck Checks (Operator Retry Sources)
				if project == "" {
					return workspaceResponse{generation: gen, ws: w, tabIdx: tabIdx, body: "Select a project first (Admin -> Projects -> Enter) to inspect stuck checker runs."}
				}
				oc, ok := client.(operatorClient)
				if !ok {
					return workspaceResponse{generation: gen, ws: w, tabIdx: tabIdx, body: "Operator retry client unavailable."}
				}
				res, err := oc.CheckerRetrySources(ctx, project, 50, "")
				if err != nil {
					return workspaceResponse{generation: gen, ws: w, tabIdx: tabIdx, err: err}
				}
				rows := make([]row, 0, len(res.Value.Items))
				details := make([]string, 0, len(res.Value.Items))
				for _, item := range res.Value.Items {
					rows = append(rows, row{
						id:      item.Source.SourceRunID,
						project: project,
						title:   item.Source.SourceRunID,
						status:  item.RecoveryState,
					})
					actionHint := ""
					if item.RecoveryState == "eligible" {
						actionHint = "\n\nPress a to authorize an operator checker retry."
					}
					details = append(details, fmt.Sprintf(
						"Source Run ID: %s\nRecovery State: %s\nSubmission ID: %s\nCreated: %s\nCompleted: %s%s",
						item.Source.SourceRunID, item.RecoveryState, item.Source.SubmissionID, item.CreatedAt, item.CompletedAt, actionHint,
					))
				}
				return workspaceResponse{generation: gen, ws: w, tabIdx: tabIdx, rows: rows, details: details}
			}

		case wsManage:
			if project == "" {
				return workspaceResponse{generation: gen, ws: w, tabIdx: tabIdx, body: "Select a project first (press g, or open Admin -> Projects and press Enter)."}
			}
			mc, ok := client.(manageClient)
			if !ok {
				return workspaceResponse{generation: gen, ws: w, tabIdx: tabIdx, body: "Manage client unavailable."}
			}
			switch tabIdx {
			case 0: // Tasks
				res, err := mc.Tasks(ctx, project, 50, nil, api.TaskFilters{})
				if err != nil {
					return workspaceResponse{generation: gen, ws: w, tabIdx: tabIdx, err: err}
				}
				rows := make([]row, 0, len(res.Value.Items))
				details := make([]string, 0, len(res.Value.Items))
				for _, t := range res.Value.Items {
					rows = append(rows, row{id: t.TaskID, task: t.TaskID, project: t.ProjectID, title: t.Title, status: t.Status})
					details = append(details, fmt.Sprintf(
						"%s\nStatus: %s\nTask ID: %s\nProject ID: %s\nCreated: %s\nUpdated: %s",
						t.Title, t.Status, t.TaskID, t.ProjectID, t.CreatedAt, t.UpdatedAt,
					))
				}
				return workspaceResponse{generation: gen, ws: w, tabIdx: tabIdx, rows: rows, details: details}
			case 1: // Active Guide
				res, err := mc.ActiveGuide(ctx, project)
				if err != nil {
					return workspaceResponse{generation: gen, ws: w, tabIdx: tabIdx, err: err}
				}
				return workspaceResponse{generation: gen, ws: w, tabIdx: tabIdx, body: prettyJSON(res.Value)}
			case 2: // Submissions
				res, err := mc.ProjectSubmissions(ctx, project, api.ProjectWorkQuery{PageQuery: api.PageQuery{Limit: 50}})
				if err != nil {
					return workspaceResponse{generation: gen, ws: w, tabIdx: tabIdx, err: err}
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
				return workspaceResponse{generation: gen, ws: w, tabIdx: tabIdx, rows: rows, details: details}
			default: // Summary
				mmc, ok := client.(manageMutationClient)
				if !ok {
					return workspaceResponse{generation: gen, ws: w, tabIdx: tabIdx, body: "Project summary client unavailable."}
				}
				res, err := mmc.ProjectSummary(ctx, project)
				if err != nil {
					return workspaceResponse{generation: gen, ws: w, tabIdx: tabIdx, err: err}
				}
				s := res.Value
				var sb strings.Builder
				fmt.Fprintf(&sb, "Project Summary (%s)\n\nAssignments: active=%v  closed=%v\nSubmissions: eval_pending=%v  review_pending=%v  accepted=%v  needs_revision=%v  rejected=%v\n",
					s.ProjectID, s.Assignments.Active, s.Assignments.Closed,
					s.Submissions.EvaluationPending, s.Submissions.ReviewPending, s.Submissions.Accepted,
					s.Submissions.NeedsRevision, s.Submissions.Rejected)
				if s.CheckerInfrastructureFailures != nil {
					fmt.Fprintf(&sb, "Checker infrastructure failures: %s\n", s.CheckerInfrastructureFailures.String())
				}
				if len(s.AwardTotals) > 0 {
					sb.WriteString("\nEarned Award Totals (earned, not payment proof):\n")
					for _, a := range s.AwardTotals {
						fmt.Fprintf(&sb, "  %s / %s: %s\n", a.Instrument, a.Unit, a.Quantity)
					}
				}
				return workspaceResponse{generation: gen, ws: w, tabIdx: tabIdx, body: sb.String()}
			}

		case wsFinance:
			if project == "" {
				return workspaceResponse{generation: gen, ws: w, tabIdx: tabIdx, body: "Select a project first (press g, or open Admin -> Projects and press Enter)."}
			}
			fc, ok := client.(financeClient)
			if !ok {
				return workspaceResponse{generation: gen, ws: w, tabIdx: tabIdx, body: "Finance client unavailable."}
			}
			res, err := fc.ContributionPolicyVersions(ctx, project, api.PageQuery{Limit: 50})
			if err != nil {
				return workspaceResponse{generation: gen, ws: w, tabIdx: tabIdx, err: err}
			}
			rows := make([]row, 0, len(res.Value.Items))
			details := make([]string, 0, len(res.Value.Items))
			for _, v := range res.Value.Items {
				ver := ""
				if v.VersionNumber != nil {
					ver = " v" + v.VersionNumber.String()
				}
				rows = append(rows, row{id: v.ContributionPolicyVersionID, title: v.Name + ver, status: v.VersionStatus})
				var sb strings.Builder
				fmt.Fprintf(&sb, "%s%s\nStatus: %s\nPolicy ID: %s\nVersion ID: %s\n", v.Name, ver, v.VersionStatus, v.ContributionPolicyID, v.ContributionPolicyVersionID)
				if v.InstrumentType != nil && v.UnitCode != nil {
					fmt.Fprintf(&sb, "Instrument: %s (%s)\n", *v.InstrumentType, *v.UnitCode)
				}
				sb.WriteString("\nPay Schedule:\n")
				for _, r := range v.Rules {
					if r.CompensationMode == "unpaid" {
						fmt.Fprintf(&sb, "  %s: unpaid\n", r.ContributionType)
						continue
					}
					for _, d := range r.Definitions {
						size := "standard"
						if d.TaskSize != nil && *d.TaskSize != "" {
							size = *d.TaskSize
						}
						fmt.Fprintf(&sb, "  %s [%s]: %s %s (%s)\n", r.ContributionType, size, d.Quantity, d.UnitCode, d.InstrumentType)
					}
				}
				details = append(details, sb.String())
			}
			return workspaceResponse{generation: gen, ws: w, tabIdx: tabIdx, rows: rows, details: details}

		case wsReview:
			if project == "" {
				return workspaceResponse{generation: gen, ws: w, tabIdx: tabIdx, body: "Select a project first (press g, or open Admin -> Projects and press Enter)."}
			}
			rc, ok := client.(reviewClient)
			if !ok {
				return workspaceResponse{generation: gen, ws: w, tabIdx: tabIdx, body: "Review client unavailable."}
			}
			res, err := rc.ReviewCurrent(ctx, project)
			if err != nil {
				return workspaceResponse{generation: gen, ws: w, tabIdx: tabIdx, err: err}
			}
			var parsed struct {
				Selection string `json:"selection"`
				Lease     *struct {
					LeaseID      string `json:"lease_id"`
					SubmissionID string `json:"submission_id"`
					TaskID       string `json:"task_id"`
					ExpiresAt    string `json:"expires_at"`
				} `json:"lease"`
				Offer *struct {
					QueueEntryID string `json:"queue_entry_id"`
					TaskID       string `json:"task_id"`
					SubmissionID string `json:"submission_id"`
				} `json:"offer"`
			}
			var leaseID, queueID string
			body := prettyJSON(res.Raw)
			if json.Unmarshal(res.Raw, &parsed) == nil && parsed.Selection != "" {
				switch parsed.Selection {
				case "active_lease":
					if parsed.Lease != nil {
						leaseID = parsed.Lease.LeaseID
						body = fmt.Sprintf("Active Review Lease\n\nLease ID: %s\nTask ID: %s\nSubmission ID: %s\nExpires At: %s\n\nPress a to record decision (accept / needs_revision / reject), or x to release lease.",
							parsed.Lease.LeaseID, parsed.Lease.TaskID, parsed.Lease.SubmissionID, parsed.Lease.ExpiresAt)
					}
				case "offer":
					if parsed.Offer != nil {
						queueID = parsed.Offer.QueueEntryID
						body = fmt.Sprintf("Review Offer Available\n\nQueue Entry ID: %s\nTask ID: %s\nSubmission ID: %s\n\nPress a to claim this review lease.",
							parsed.Offer.QueueEntryID, parsed.Offer.TaskID, parsed.Offer.SubmissionID)
					}
				case "empty":
					body = "No reviews waiting in this project's queue right now.\n\nPress r to refresh."
				}
			}
			return workspaceResponse{generation: gen, ws: w, tabIdx: tabIdx, body: body, reviewLeaseID: leaseID, reviewQueueID: queueID}
		}
		return workspaceResponse{generation: gen, ws: w, tabIdx: tabIdx}
	}
}

func prettyJSON(raw []byte) string {
	var out bytes.Buffer
	if json.Indent(&out, raw, "", "  ") == nil {
		return out.String()
	}
	return string(raw)
}

func (m *Model) receiveWorkspace(msg workspaceResponse) tea.Cmd {
	if msg.generation != m.generation || msg.ws != m.ws.active {
		return nil
	}
	m.ws.loading = false
	m.observed = time.Now()
	if msg.err != nil {
		var failure *api.Failure
		if ok := errorAsFailure(msg.err, &failure); ok && failure.Status == 401 {
			return m.failed(msg.err, false)
		}
		m.ws.errMsg = msg.err.Error()
		return nil
	}
	m.ws.rows = msg.rows
	m.ws.details = msg.details
	m.ws.body = msg.body
	m.ws.reviewLeaseID = msg.reviewLeaseID
	m.ws.reviewQueueID = msg.reviewQueueID
	m.ws.selected = 0
	m.viewport.GotoTop()
	return nil
}

func errorAsFailure(err error, target **api.Failure) bool {
	f, ok := err.(*api.Failure)
	if ok {
		*target = f
		return true
	}
	return false
}

func (m *Model) workspaceKey(key tea.KeyPressMsg) tea.Cmd {
	k := key.String()
	tabs := m.workspaceTabs(m.ws.active)
	switch k {
	case "w":
		return m.cycleWorkspace()
	case "r":
		return m.fetchWorkspace(m.ws.active, m.ws.tabIdx)
	case "tab":
		if len(tabs) > 1 {
			return m.fetchWorkspace(m.ws.active, (m.ws.tabIdx+1)%len(tabs))
		}
	case "shift+tab":
		if len(tabs) > 1 {
			return m.fetchWorkspace(m.ws.active, (m.ws.tabIdx+len(tabs)-1)%len(tabs))
		}
	case "1", "2", "3", "4":
		idx := int(k[0] - '1')
		if idx < len(tabs) && idx != m.ws.tabIdx {
			return m.fetchWorkspace(m.ws.active, idx)
		}
	case "a":
		m.openWorkspaceAction()
	case "x":
		m.openReviewReleaseFlow()
	case "up", "k":
		if len(m.ws.rows) > 0 {
			m.ws.selected = max(0, m.ws.selected-1)
			m.viewport.GotoTop()
		} else {
			m.viewport.ScrollUp(1)
		}
	case "down", "j":
		if len(m.ws.rows) > 0 {
			m.ws.selected = min(len(m.ws.rows)-1, m.ws.selected+1)
			m.viewport.GotoTop()
		} else {
			m.viewport.ScrollDown(1)
		}
	case "pgdown", "pgup":
		return m.scroll(k)
	case "enter":
		// Pressing Enter on an Admin -> Projects row selects that project for Manage/Finance/Work.
		if m.ws.active == wsAdmin && m.ws.tabIdx == 0 && m.ws.selected >= 0 && m.ws.selected < len(m.ws.rows) {
			chosen := m.ws.rows[m.ws.selected]
			m.project, m.projectName = chosen.id, chosen.title
			return m.switchWorkspace(wsManage)
		}
	case "esc":
		return m.switchWorkspace(wsWork)
	}
	return nil
}

func (m *Model) workspaceBody() string {
	if m.ws.loading {
		return "Loading " + strings.ToLower(m.ws.active.Label()) + "..."
	}
	if m.ws.errMsg != "" {
		return m.styles().error.Render(m.clean(m.ws.errMsg)) + "\n\nr refresh  w switch workspace"
	}
	if len(m.ws.details) > 0 && m.ws.selected >= 0 && m.ws.selected < len(m.ws.details) {
		return m.ws.details[m.ws.selected]
	}
	if m.ws.body != "" {
		return m.ws.body
	}
	return "No items."
}
