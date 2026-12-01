package command

import (
	"fmt"
	"io"

	"github.com/Flow-Research/workstream/cli/internal/api"
	"github.com/spf13/cobra"
)

func addManagerTaskWrites(task *cobra.Command, client func() (*api.Client, error), output *string, stdout io.Writer) {
	var input, createKey string
	create := &cobra.Command{
		Use: "create PROJECT_ID", Short: "Create one draft task under current project-manager authority", Args: cobra.ExactArgs(1),
		RunE: func(cmd *cobra.Command, args []string) error {
			apiClient, err := client()
			if err != nil {
				return err
			}
			body, err := readJSONInput(input)
			if err != nil {
				return err
			}
			result, err := apiClient.CreateTask(cmd.Context(), args[0], body, createKey)
			if err != nil {
				return err
			}
			return writeManagerTask(stdout, *output, result)
		},
	}
	create.Flags().StringVar(&input, "input", "", "Required public TaskCreate JSON file (at most 1MiB)")
	create.Flags().StringVar(&createKey, "idempotency-key", "", "Required caller-owned UUID for unchanged manual replay")
	task.AddCommand(create)

	var editInput, editKey, ifMatch string
	edit := &cobra.Command{
		Use: "edit PROJECT_ID TASK_ID", Short: "Edit one draft task under current project-manager authority", Args: cobra.ExactArgs(2),
		RunE: func(cmd *cobra.Command, args []string) error {
			apiClient, err := client()
			if err != nil {
				return err
			}
			body, err := readJSONInput(editInput)
			if err != nil {
				return err
			}
			result, err := apiClient.EditDraftTask(cmd.Context(), args[0], args[1], ifMatch, body, editKey)
			if err != nil {
				return err
			}
			return writeManagerTask(stdout, *output, result)
		},
	}
	edit.Flags().StringVar(&ifMatch, "if-match", "", "Required ETag from workstream project task PROJECT_ID TASK_ID")
	edit.Flags().StringVar(&editInput, "input", "", "Required TaskDraftChanges JSON file (at most 1MiB)")
	edit.Flags().StringVar(&editKey, "idempotency-key", "", "Required caller-owned UUID for unchanged manual replay")
	task.AddCommand(edit)

	var publishKey, reason string
	publish := &cobra.Command{
		Use: "publish PROJECT_ID TASK_ID", Short: "Validate, lock policies, and publish one draft task to ready", Args: cobra.ExactArgs(2),
		RunE: func(cmd *cobra.Command, args []string) error {
			apiClient, err := client()
			if err != nil {
				return err
			}
			var note *string
			if cmd.Flags().Changed("reason") {
				note = &reason
			}
			result, err := apiClient.PublishTask(cmd.Context(), args[0], args[1], publishKey, note)
			if err != nil {
				return err
			}
			return writeManagerTask(stdout, *output, result)
		},
	}
	publish.Flags().StringVar(&publishKey, "idempotency-key", "", "Required caller-owned UUID for unchanged manual replay")
	publish.Flags().StringVar(&reason, "reason", "", "Optional publication reason (at most 1000 UTF-8 characters)")
	task.AddCommand(publish)
}

func writeManagerTask(stdout io.Writer, output string, result api.Result[api.ManagerTask]) error {
	if output == "json" {
		return writeJSONWithETag(stdout, result.Raw, result.Value.ETag)
	}
	if result.Value.ETag != "" {
		if _, err := fmt.Fprintf(stdout, "ETag: %s\n", safeText(result.Value.ETag)); err != nil {
			return err
		}
	}
	return writeTaskContextFields(stdout, []contextField{{"Manager task receipt", result.Raw}})
}
