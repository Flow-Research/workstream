package command

import (
	"io"

	"github.com/Flow-Research/workstream/cli/internal/api"
	"github.com/spf13/cobra"
)

func addGuideDispatch(guide *cobra.Command, client func() (*api.Client, error), output *string, stdout io.Writer) {
	var key string
	var mode string
	command := &cobra.Command{
		Use:   "setup-start PROJECT_ID GUIDE_ID",
		Short: "Explicitly trigger guide setup using the LLM assistant or uploaded manager rules",
		Args:  cobra.ExactArgs(2),
		RunE: func(cmd *cobra.Command, args []string) error {
			apiClient, err := client()
			if err != nil {
				return err
			}
			result, err := apiClient.RequestGuideSetup(cmd.Context(), args[0], args[1], key, mode)
			if err != nil {
				return err
			}
			if *output == "json" {
				return writeJSON(stdout, result.Raw)
			}
			return writeTaskContextFields(stdout, []contextField{{"Compilation request dispatch status (not completion, approval or activation)", result.Value}})
		},
	}
	command.Flags().StringVar(&mode, "mode", "assistant", "Setup mode: assistant (configured LLM setup agent) or manager_authored (uploaded manager rules without inference)")
	command.Flags().StringVar(&key, "idempotency-key", "", "Required caller-owned UUID; retain with the exact command, project, guide, and mode for manual replay")
	guide.AddCommand(command)
}
