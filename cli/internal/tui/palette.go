package tui

import (
	"strings"
	"unicode/utf8"

	tea "charm.land/bubbletea/v2"
)

type paletteEntry struct {
	cmd  string
	desc string
	run  func(m *Model) tea.Cmd
}

type paletteState struct {
	open     bool
	query    string
	selected int
}

func (m *Model) paletteCommands() []paletteEntry {
	entries := make([]paletteEntry, 0, 14)
	for _, w := range m.availableWorkspaces() {
		ws := w
		entries = append(entries, paletteEntry{
			cmd:  ":" + strings.ToLower(ws.Label()),
			desc: "Switch to " + ws.Label() + " workspace",
			run:  func(m *Model) tea.Cmd { return m.switchWorkspace(ws) },
		})
	}
	if !m.picker && m.ws.active == wsWork {
		entries = append(entries,
			paletteEntry{cmd: ":ready", desc: "Available tasks", run: func(m *Model) tea.Cmd { return m.jumpTab(ready) }},
			paletteEntry{cmd: ":mine", desc: "My active tasks", run: func(m *Model) tea.Cmd { return m.jumpTab(mine) }},
			paletteEntry{cmd: ":submissions", desc: "My submissions & checks", run: func(m *Model) tea.Cmd { return m.jumpTab(submissions) }},
		)
	}
	entries = append(entries,
		paletteEntry{cmd: ":projects", desc: "Switch project", run: func(m *Model) tea.Cmd {
			if m.actor == "" {
				return nil
			}
			m.ws = workspaceState{active: wsWork}
			m.invalidate()
			m.clearPage()
			m.picker = true
			m.project, m.projectName = "", ""
			return m.begin(projectsRead)
		}},
		paletteEntry{cmd: ":refresh", desc: "Refresh current view", run: func(m *Model) tea.Cmd {
			if m.ws.active != wsWork {
				return m.fetchWorkspace(m.ws.active, m.ws.tabIdx)
			}
			return m.refreshCurrent()
		}},
		paletteEntry{cmd: ":theme", desc: "Toggle Dark / Light theme", run: func(m *Model) tea.Cmd {
			if m.colorEnabled() {
				m.themeToggle = !m.themeToggle
			}
			return nil
		}},
		paletteEntry{cmd: ":help", desc: "Keyboard reference", run: func(m *Model) tea.Cmd {
			m.help, m.handoff = true, false
			m.viewport.GotoTop()
			return nil
		}},
		paletteEntry{cmd: ":logout", desc: "Sign out to welcome screen", run: func(m *Model) tea.Cmd {
			if m.authProvider == nil {
				return nil
			}
			m.ws = workspaceState{active: wsWork}
			m.invalidate()
			m.clearPage()
			m.actor, m.actorLabel, m.project, m.projectName = "", "", "", ""
			m.adminRoles = nil
			m.client, m.token = nil, ""
			m.blocked = false
			m.auth = authState{active: true}
			if so, ok := m.authProvider.(SignOutAuthProvider); ok {
				go func() { _ = so.SignOut(m.ctx) }()
			}
			return nil
		}},
		paletteEntry{cmd: ":quit", desc: "Exit Workstream", run: func(m *Model) tea.Cmd {
			m.closed = true
			m.invalidate()
			m.stop()
			return tea.Quit
		}},
	)
	return entries
}

func (m *Model) filteredPalette() []paletteEntry {
	all := m.paletteCommands()
	q := strings.ToLower(strings.TrimPrefix(strings.TrimSpace(m.palette.query), ":"))
	if q == "" {
		return all
	}
	out := make([]paletteEntry, 0, len(all))
	for _, entry := range all {
		if strings.Contains(entry.cmd, q) || strings.Contains(strings.ToLower(entry.desc), q) {
			out = append(out, entry)
		}
	}
	return out
}

func (m *Model) openPalette() {
	m.palette = paletteState{open: true}
	m.help, m.handoff = false, false
}

func (m *Model) paletteKey(key tea.KeyPressMsg) tea.Cmd {
	k := key.String()
	matches := m.filteredPalette()
	switch k {
	case "esc":
		m.palette = paletteState{}
		return nil
	case "up", "ctrl+p":
		if len(matches) > 0 {
			m.palette.selected = (m.palette.selected - 1 + len(matches)) % len(matches)
		}
		return nil
	case "down", "ctrl+n":
		if len(matches) > 0 {
			m.palette.selected = (m.palette.selected + 1) % len(matches)
		}
		return nil
	case "enter":
		if m.palette.selected >= 0 && m.palette.selected < len(matches) {
			chosen := matches[m.palette.selected]
			m.palette = paletteState{}
			return chosen.run(m)
		}
		m.palette = paletteState{}
		return nil
	case "backspace":
		_, size := utf8.DecodeLastRuneInString(m.palette.query)
		if size > 0 {
			m.palette.query = m.palette.query[:len(m.palette.query)-size]
		}
		m.palette.selected = 0
		return nil
	default:
		if key.Text != "" && len(m.palette.query)+len(key.Text) <= 64 {
			m.palette.query += key.Text
			m.palette.selected = 0
		}
		return nil
	}
}

func (m *Model) renderPalette() string {
	styles := m.styles()
	boxWidth := min(58, max(34, m.width-6))
	inner := max(20, boxWidth-6)
	header := styles.brand.Render("QUICK JUMP") + "  " + styles.muted.Render("Esc close")
	prompt := styles.keyHint.Render(":") + " " + fitText(m.clean(m.palette.query), max(1, inner-4)) + styles.muted.Render("_")
	divider := styles.divider.Render(strings.Repeat("─", inner))

	matches := m.filteredPalette()
	rows := make([]string, 0, len(matches)+4)
	rows = append(rows, header, prompt, divider)
	if len(matches) == 0 {
		rows = append(rows, styles.muted.Render("  No matching command"))
	} else {
		for i, entry := range matches {
			prefix := "  "
			cmdText := padCells(entry.cmd, 15)
			desc := fitText(entry.desc, max(1, inner-18))
			if i == m.palette.selected {
				rows = append(rows, styles.focusBar.Render("▎")+styles.selected.Render(padCells(" "+cmdText+" "+desc, inner-1)))
			} else {
				rows = append(rows, styles.action.Render(prefix+cmdText)+" "+styles.secondary.Render(desc))
			}
		}
	}
	content := strings.Join(rows, "\n")
	if !m.colorEnabled() {
		return content
	}
	return styles.modal.Width(boxWidth).Render(content)
}
