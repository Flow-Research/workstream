package command

import (
	"fmt"
	"io"

	"github.com/Flow-Research/workstream/cli/internal/login"
	"github.com/spf13/cobra"
)

func resolveStore(flagValue string, getenv environment) (login.Store, error) {
	mode := flagValue
	if mode == "" {
		mode = getenv("WORKSTREAM_CREDENTIAL_STORE")
	}
	return login.StoreForMode(mode)
}

func addLoginCommands(root *cobra.Command, stdout, stderr io.Writer, getenv environment) {
	var issuerURL, apiURL, loginStore string
	var deviceFlow bool
	signIn := &cobra.Command{Use: "login", Short: "Sign in to Flow Identity (browser or --device for headless)", Args: cobra.NoArgs, RunE: func(cmd *cobra.Command, _ []string) error {
		store, err := resolveStore(loginStore, getenv)
		if err != nil {
			return commandError{"login_unavailable", err.Error()}
		}
		client := login.NewClient()
		if deviceFlow {
			err = client.LoginDevice(cmd.Context(), store, issuerURL, apiURL, stderr)
		} else {
			err = client.Login(cmd.Context(), store, issuerURL, apiURL, stderr, login.OpenBrowser)
		}
		if err != nil {
			return commandError{"login_failed", err.Error()}
		}
		return nil
	}}
	signIn.Flags().StringVar(&issuerURL, "issuer", login.DefaultIssuer, "Trusted Flow Identity issuer")
	signIn.Flags().StringVar(&apiURL, "api-url", login.DefaultAPI, "Workstream API origin bound to this login")
	signIn.Flags().BoolVar(&deviceFlow, "device", false, "Use OAuth 2.0 device code flow for headless environments")
	signIn.Flags().StringVar(&loginStore, "store", "", "Credential store: keychain (default) or file (opt-in 0600 file; also via WORKSTREAM_CREDENTIAL_STORE)")
	root.AddCommand(signIn)

	var logoutStore string
	signOut := &cobra.Command{Use: "logout", Short: "Remove saved login and close its refresh session", Args: cobra.NoArgs, RunE: func(cmd *cobra.Command, _ []string) error {
		store, err := resolveStore(logoutStore, getenv)
		if err != nil {
			return commandError{"logout_failed", err.Error()}
		}
		if err = login.NewClient().Logout(cmd.Context(), store); err != nil {
			return commandError{"logout_failed", err.Error()}
		}
		fmt.Fprintln(stderr, "Signed out. Already-issued access tokens remain valid until expiry.")
		return nil
	}}
	signOut.Flags().StringVar(&logoutStore, "store", "", "Credential store: keychain (default) or file (also via WORKSTREAM_CREDENTIAL_STORE)")
	root.AddCommand(signOut)

	var tokenStore string
	auth := &cobra.Command{Use: "auth", Short: "Manage your Workstream API credential"}
	tokenCmd := &cobra.Command{Use: "token", Short: "Print your current API access token (keep this output private)", Args: cobra.NoArgs, RunE: func(cmd *cobra.Command, _ []string) error {
		store, err := resolveStore(tokenStore, getenv)
		if err != nil {
			return commandError{"login_unavailable", err.Error()}
		}
		_, token, err := login.NewClient().Credential(cmd.Context(), store, getenv("WORKSTREAM_API_URL"))
		if err != nil {
			return commandError{"login_required", err.Error()}
		}
		_, err = fmt.Fprintln(stdout, token)
		return err
	}}
	tokenCmd.Flags().StringVar(&tokenStore, "store", "", "Credential store: keychain (default) or file (also via WORKSTREAM_CREDENTIAL_STORE)")
	auth.AddCommand(tokenCmd)
	root.AddCommand(auth)
}
