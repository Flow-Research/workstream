package tui

import (
	"context"
	"io"
	"strings"
	"sync"

	tea "charm.land/bubbletea/v2"
)

// AuthMode selects browser PKCE or headless device-code login inside the TUI.
type AuthMode int

const (
	AuthBrowser AuthMode = iota
	AuthDevice
)

// AuthProvider connects the in-TUI login screen to the CLI's native Flow Identity login owner.
type AuthProvider interface {
	APIHost() string
	SignIn(ctx context.Context, mode AuthMode, status io.Writer) (Client, string, error)
}

// RefreshableAuthProvider optionally supports silent OAuth refresh-token renewal before prompting login.
type RefreshableAuthProvider interface {
	AuthProvider
	Refresh(ctx context.Context) (Client, string, error)
}

// SignOutAuthProvider optionally supports signing out and returning to the welcome screen.
type SignOutAuthProvider interface {
	AuthProvider
	SignOut(ctx context.Context) error
}

type authRefreshMsg struct {
	client Client
	token  string
	retry  readKind
	err    error
}

type authStatusMsg struct {
	line string
}

type authDoneMsg struct {
	client Client
	token  string
	err    error
}

type authState struct {
	active  bool
	pending bool
	mode    AuthMode
	lines   []string
	errMsg  string
	stream  <-chan authStatusMsg
	done    <-chan authDoneMsg
}

type lineStreamWriter struct {
	ch  chan<- authStatusMsg
	mu  sync.Mutex
	buf string
}

func (w *lineStreamWriter) Write(p []byte) (int, error) {
	w.mu.Lock()
	defer w.mu.Unlock()
	w.buf += string(p)
	for {
		idx := strings.IndexByte(w.buf, '\n')
		if idx < 0 {
			break
		}
		line := strings.TrimSpace(w.buf[:idx])
		w.buf = w.buf[idx+1:]
		if line != "" {
			select {
			case w.ch <- authStatusMsg{line: line}:
			default:
			}
		}
	}
	return len(p), nil
}

func waitAuthStatus(ch <-chan authStatusMsg, done <-chan authDoneMsg) tea.Cmd {
	return func() tea.Msg {
		select {
		case msg, ok := <-ch:
			if ok {
				return msg
			}
			return <-done
		case res := <-done:
			return res
		}
	}
}

func (m *Model) beginAuth(mode AuthMode) tea.Cmd {
	if m.authProvider == nil || m.auth.pending {
		return nil
	}
	m.invalidate()
	ctx, cancel := context.WithCancel(m.ctx)
	m.cancel = cancel
	ch := make(chan authStatusMsg, 16)
	done := make(chan authDoneMsg, 1)
	m.auth.pending = true
	m.auth.mode = mode
	m.auth.errMsg = ""
	if mode == AuthBrowser {
		m.auth.lines = []string{"Opening browser..."}
	} else {
		m.auth.lines = []string{"Requesting sign-in code..."}
	}
	m.auth.stream = ch
	m.auth.done = done
	provider := m.authProvider
	go func() {
		w := &lineStreamWriter{ch: ch}
		client, token, err := provider.SignIn(ctx, mode, w)
		close(ch)
		done <- authDoneMsg{client: client, token: token, err: err}
	}()
	return waitAuthStatus(ch, done)
}

func (m *Model) authKey(key tea.KeyPressMsg) tea.Cmd {
	k := key.String()
	if k == "ctrl+c" || k == "q" {
		m.closed = true
		m.invalidate()
		m.stop()
		return tea.Quit
	}
	if k == "t" && m.colorEnabled() {
		m.themeToggle = !m.themeToggle
		return nil
	}
	if m.auth.pending {
		if k == "esc" {
			m.invalidate()
			m.auth.pending = false
			m.auth.lines = nil
			m.auth.errMsg = "Sign-in cancelled."
		}
		return nil
	}
	switch k {
	case "enter":
		return m.beginAuth(AuthBrowser)
	case "d":
		return m.beginAuth(AuthDevice)
	}
	return nil
}

func (m *Model) renderLoginView() string {
	styles := m.styles()
	brand := []string{
		"╦ ╦╔═╗╦═╗╦╔═╔═╗╔╦╗╦═╗╔═╗╔═╗╔╦╗",
		"║║║║ ║╠╦╝╠╩╗╚═╗ ║ ╠╦╝║╣ ╠═╣║║║",
		"╚╩╝╚═╝╩╚═╩ ╩╚═╝ ╩ ╩╚═╚═╝╩ ╩╩ ╩",
	}
	var b []string
	if m.width >= 48 && !m.plain {
		for _, line := range brand {
			b = append(b, styles.brand.Render(line))
		}
	} else {
		b = append(b, styles.brand.Render("WORKSTREAM"))
	}
	b = append(b, styles.brandSub.Render("from Flow Research"), "")

	if m.auth.pending {
		b = append(b, styles.heading.Render("Signing in..."))
		for _, line := range m.auth.lines {
			b = append(b, styles.secondary.Render("  "+fitText(m.clean(line), max(20, m.width-10))))
		}
		b = append(b, "", styles.muted.Render("Esc cancel  q quit"))
	} else {
		b = append(b,
			styles.keyHint.Render("[Enter]")+" "+styles.heading.Render("Sign in in browser")+"  "+styles.muted.Render("Flow Identity"),
			styles.keyHint.Render("[  d  ]")+" "+styles.heading.Render("Sign in with code")+"   "+styles.muted.Render("SSH / no browser"),
		)
		if m.auth.errMsg != "" {
			b = append(b, "", styles.error.Render(m.clean(m.auth.errMsg)))
		}
		if m.authProvider != nil && m.authProvider.APIHost() != "" {
			b = append(b, "", styles.muted.Render(m.clean(m.authProvider.APIHost())+"  ·  q quit"))
		} else {
			b = append(b, "", styles.muted.Render("q quit"))
		}
	}

	content := strings.Join(b, "\n")
	if !m.colorEnabled() || m.width < 54 {
		return content
	}
	cardWidth := min(60, max(44, m.width-6))
	return styles.card.Width(cardWidth).Render(content)
}
