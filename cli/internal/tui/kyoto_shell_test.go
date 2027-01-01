package tui

import (
	"context"
	"errors"
	"fmt"
	"io"
	"strings"
	"testing"

	tea "charm.land/bubbletea/v2"
	"charm.land/lipgloss/v2"
)

type fakeAuthProvider struct {
	host   string
	client Client
	token  string
	err    error
	modes  []AuthMode
}

func (f *fakeAuthProvider) APIHost() string { return f.host }

func (f *fakeAuthProvider) SignIn(_ context.Context, mode AuthMode, status io.Writer) (Client, string, error) {
	f.modes = append(f.modes, mode)
	fmt.Fprintln(status, "Opening Flow Identity...")
	if f.err != nil {
		return nil, "", f.err
	}
	return f.client, f.token, nil
}

func TestLoginScreenRendersBrandAndTransitionsOnSignIn(t *testing.T) {
	fake := &fakeClient{}
	auth := &fakeAuthProvider{host: "api.workstream.flow", client: fake, token: "fresh-token"}
	m := NewWithAuth(context.Background(), auth, false, false)
	defer m.Close()
	m.Update(tea.BackgroundColorMsg{Color: nil})
	m.darkBackground = true
	m.Update(tea.WindowSizeMsg{Width: 120, Height: 40})

	view := m.View().Content
	if !strings.Contains(view, "from Flow Research") || !strings.Contains(view, "Sign in in browser") || !strings.Contains(view, "Sign in with code") {
		t.Fatalf("login screen missing brand or options:\n%s", view)
	}
	if len(fake.calls) != 0 {
		t.Fatalf("login screen dispatched API calls before sign-in: %v", fake.calls)
	}

	// Press Enter to trigger browser login.
	_, cmd := m.Update(tea.KeyPressMsg{Code: tea.KeyEnter})
	if cmd == nil {
		t.Fatal("expected auth command on Enter")
	}
	for cmd != nil {
		msg := cmd()
		_, cmd = m.Update(msg)
		if !m.auth.active && m.actor != "" {
			break
		}
	}
	if len(auth.modes) != 1 || auth.modes[0] != AuthBrowser {
		t.Fatalf("expected browser auth mode, got %v", auth.modes)
	}
	if m.auth.active {
		t.Fatal("model remained in auth mode after successful sign-in")
	}
	if m.actor == "" {
		t.Fatal("expected profile bootstrap after successful sign-in")
	}
}

func TestLoginScreenDeviceModeErrorStaysOnLogin(t *testing.T) {
	auth := &fakeAuthProvider{host: "api.workstream.flow", err: errors.New("sign-in timed out")}
	m := NewWithAuth(context.Background(), auth, false, true)
	defer m.Close()
	m.Update(tea.WindowSizeMsg{Width: 100, Height: 30})

	_, cmd := m.Update(tea.KeyPressMsg{Code: 'd', Text: "d"})
	for cmd != nil {
		msg := cmd()
		_, cmd = m.Update(msg)
	}
	if !m.auth.active || !strings.Contains(m.View().Content, "sign-in timed out") {
		t.Fatalf("expected error on login screen, got:\n%s", m.View().Content)
	}
	if len(auth.modes) != 1 || auth.modes[0] != AuthDevice {
		t.Fatalf("expected device auth mode, got %v", auth.modes)
	}
}

func TestQuickJumpPaletteNavigatesAndTogglesTheme(t *testing.T) {
	f := &fakeClient{}
	m := boot(t, f)
	m.plain = false
	m.noColor = false
	m.backgroundKnown = true
	m.darkBackground = true
	m.Update(tea.WindowSizeMsg{Width: 120, Height: 40})
	press(t, m, "enter")

	// Open Quick Jump with ':'
	press(t, m, ":")
	if !m.palette.open || !strings.Contains(m.View().Content, "QUICK JUMP") {
		t.Fatalf("palette did not open:\n%s", m.View().Content)
	}
	// Type 'mine' and press Enter.
	for _, ch := range "mine" {
		m.Update(tea.KeyPressMsg{Code: ch, Text: string(ch)})
	}
	press(t, m, "enter")
	if m.palette.open || m.tab != mine {
		t.Fatalf("expected palette jump to mine tab, open=%v tab=%v", m.palette.open, m.tab)
	}

	// Toggle Dark/Light theme with 't'.
	before := m.isDarkTheme()
	press(t, m, "t")
	if m.isDarkTheme() == before {
		t.Fatal("t key did not toggle dark/light theme")
	}

	// Ensure color shell stays within exact terminal bounds.
	content := m.View().Content
	for _, line := range strings.Split(content, "\n") {
		if lipgloss.Width(line) > 120 {
			t.Fatalf("colored Kyoto shell line exceeds 120 cells: %q", line)
		}
	}
}

func TestVimJKNavigationMovesSelection(t *testing.T) {
	f := &fakeClient{}
	m := boot(t, f)
	m.plain = false
	press(t, m, "enter")
	m.rows = []row{
		{id: taskID, task: taskID, project: projectID, title: "First task", status: "ready"},
		{id: taskID, task: taskID, project: projectID, title: "Second task", status: "ready"},
	}
	m.selected = 0
	press(t, m, "j")
	if m.selected != 1 {
		t.Fatalf("expected j to select row 1, got %d", m.selected)
	}
	press(t, m, "k")
	if m.selected != 0 {
		t.Fatalf("expected k to select row 0, got %d", m.selected)
	}
}
