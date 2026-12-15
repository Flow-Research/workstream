package tui

import "charm.land/lipgloss/v2"

// styleSet carries the Modern Kyoto Desk semantic palette (Kyoto Sumi Dark &
// Washi Paper Light) while emitting zero ANSI when color is disabled or the
// terminal background is unknown.
type styleSet struct {
	brand       lipgloss.Style
	brandSub    lipgloss.Style
	heading     lipgloss.Style
	secondary   lipgloss.Style
	muted       lipgloss.Style
	focus       lipgloss.Style
	tabActive   lipgloss.Style
	tabInactive lipgloss.Style
	action      lipgloss.Style
	caution     lipgloss.Style
	error       lipgloss.Style
	success     lipgloss.Style
	selected    lipgloss.Style
	focusBar    lipgloss.Style
	divider     lipgloss.Style
	badge       lipgloss.Style
	pillJade    lipgloss.Style
	pillGreen   lipgloss.Style
	pillAmber   lipgloss.Style
	pillRed     lipgloss.Style
	pillBlue    lipgloss.Style
	pillMuted   lipgloss.Style
	card        lipgloss.Style
	modal       lipgloss.Style
	keyHint     lipgloss.Style
}

func (m *Model) isDarkTheme() bool {
	if m.themeToggle {
		return !m.darkBackground
	}
	return m.darkBackground
}

func (m *Model) colorEnabled() bool {
	return !m.noColor && m.backgroundKnown
}

func (m *Model) styles() styleSet {
	plain := lipgloss.NewStyle()
	if !m.colorEnabled() {
		return styleSet{
			brand: plain, brandSub: plain, heading: plain, secondary: plain, muted: plain,
			focus: plain, tabActive: plain, tabInactive: plain, action: plain, caution: plain,
			error: plain, success: plain, selected: plain, focusBar: plain, divider: plain,
			badge: plain, pillJade: plain, pillGreen: plain, pillAmber: plain, pillRed: plain,
			pillBlue: plain, pillMuted: plain, card: plain, modal: plain, keyHint: plain,
		}
	}
	fg := func(hex string) lipgloss.Style { return lipgloss.NewStyle().Foreground(lipgloss.Color(hex)) }
	pill := func(textHex, bgHex string) lipgloss.Style {
		return lipgloss.NewStyle().Foreground(lipgloss.Color(textHex)).Background(lipgloss.Color(bgHex)).Bold(true)
	}
	if !m.isDarkTheme() {
		// Washi Paper Light
		return styleSet{
			brand:       fg("#0F766E").Bold(true),
			brandSub:    fg("#52606D"),
			heading:     fg("#0F172A").Bold(true),
			secondary:   fg("#52606D"),
			muted:       fg("#82909E"),
			focus:       pill("#0F766E", "#DFF0EE"),
			tabActive:   pill("#0F766E", "#DFF0EE"),
			tabInactive: fg("#52606D"),
			action:      fg("#0F766E").Bold(true),
			caution:     fg("#B45309").Bold(true),
			error:       fg("#BE123C").Bold(true),
			success:     fg("#047857").Bold(true),
			selected:    lipgloss.NewStyle().Foreground(lipgloss.Color("#0F172A")).Background(lipgloss.Color("#DFF0EE")),
			focusBar:    fg("#0F766E").Bold(true),
			divider:     fg("#C8C4B8"),
			badge:       pill("#0F172A", "#E6E3DA"),
			pillJade:    pill("#0F766E", "#DFF0EE"),
			pillGreen:   pill("#047857", "#DCFCE7"),
			pillAmber:   pill("#B45309", "#FEF3C7"),
			pillRed:     pill("#BE123C", "#FFE4E6"),
			pillBlue:    pill("#0369A1", "#E0F2FE"),
			pillMuted:   pill("#52606D", "#E6E3DA"),
			card:        lipgloss.NewStyle().Border(lipgloss.RoundedBorder()).BorderForeground(lipgloss.Color("#C8C4B8")).Padding(1, 2),
			modal:       lipgloss.NewStyle().Border(lipgloss.RoundedBorder()).BorderForeground(lipgloss.Color("#0F766E")).Padding(1, 2),
			keyHint:     fg("#0F766E").Bold(true),
		}
	}
	// Kyoto Sumi Dark
	return styleSet{
		brand:       fg("#2DD4BF").Bold(true),
		brandSub:    fg("#7D8B99"),
		heading:     fg("#F8FAFC").Bold(true),
		secondary:   fg("#94A3B8"),
		muted:       fg("#64748B"),
		focus:       pill("#2DD4BF", "#152229"),
		tabActive:   pill("#2DD4BF", "#152229"),
		tabInactive: fg("#7D8B99"),
		action:      fg("#2DD4BF").Bold(true),
		caution:     fg("#F59E0B").Bold(true),
		error:       fg("#FB7185").Bold(true),
		success:     fg("#34D399").Bold(true),
		selected:    lipgloss.NewStyle().Foreground(lipgloss.Color("#F8FAFC")).Background(lipgloss.Color("#152229")),
		focusBar:    fg("#2DD4BF").Bold(true),
		divider:     fg("#23303D"),
		badge:       pill("#E6EDF3", "#161D25"),
		pillJade:    pill("#2DD4BF", "#112A2A"),
		pillGreen:   pill("#34D399", "#0F291E"),
		pillAmber:   pill("#F59E0B", "#2A1F0D"),
		pillRed:     pill("#FB7185", "#2E1219"),
		pillBlue:    pill("#38BDF8", "#0E2433"),
		pillMuted:   pill("#94A3B8", "#161D25"),
		card:        lipgloss.NewStyle().Border(lipgloss.RoundedBorder()).BorderForeground(lipgloss.Color("#23303D")).Padding(1, 2),
		modal:       lipgloss.NewStyle().Border(lipgloss.RoundedBorder()).BorderForeground(lipgloss.Color("#2DD4BF")).Padding(1, 2),
		keyHint:     fg("#2DD4BF").Bold(true),
	}
}

func (s styleSet) statusStyle(status string) lipgloss.Style {
	switch status {
	case "in_progress", "active":
		return s.pillJade
	case "accepted", "published", "completed", "paid", "settled":
		return s.pillGreen
	case "needs_revision", "review_pending", "draft":
		return s.pillAmber
	case "rejected", "failed", "blocked", "held":
		return s.pillRed
	case "ready", "open":
		return s.pillBlue
	default:
		return s.pillMuted
	}
}
