package command

import (
	"encoding/json"
	"fmt"
	"io"
	"os"

	"github.com/Flow-Research/workstream/cli/internal/api"
	"github.com/spf13/cobra"
)

func addReviewCommands(
	root *cobra.Command,
	operations *cobra.Command,
	client func() (*api.Client, error),
	output *string,
	stdout io.Writer,
) {
	review := &cobra.Command{Use: "review", Short: "Human contribution review workflow"}

	var currentProjectID string
	currentCmd := &cobra.Command{
		Use:   "current",
		Short: "Inspect your active review lease or next eligible offer",
		Args:  cobra.NoArgs,
		RunE: func(cmd *cobra.Command, _ []string) error {
			apiClient, err := client()
			if err != nil {
				return err
			}
			res, err := apiClient.ReviewCurrent(cmd.Context(), currentProjectID)
			if err != nil {
				return err
			}
			return writeJSON(stdout, res.Raw)
		},
	}
	currentCmd.Flags().StringVar(&currentProjectID, "project-id", "", "Required project UUID")
	review.AddCommand(currentCmd)

	var claimKey, claimQueueID, claimProjectID string
	claimCmd := &cobra.Command{
		Use:   "claim",
		Short: "Claim a review offer and lock an immutable review packet",
		Args:  cobra.NoArgs,
		RunE: func(cmd *cobra.Command, _ []string) error {
			if !cmd.Flags().Changed("idempotency-key") || !cmd.Flags().Changed("project-id") || !cmd.Flags().Changed("queue-entry-id") {
				return commandError{"invalid_arguments", "--idempotency-key, --project-id, and --queue-entry-id are required"}
			}
			apiClient, err := client()
			if err != nil {
				return err
			}
			res, err := apiClient.ReviewClaim(cmd.Context(), claimKey, claimQueueID, claimProjectID)
			if err != nil {
				return err
			}
			return writeJSON(stdout, res.Raw)
		},
	}
	claimCmd.Flags().StringVar(&claimKey, "idempotency-key", "", "Required caller-owned UUID")
	claimCmd.Flags().StringVar(&claimQueueID, "queue-entry-id", "", "Required offered queue entry UUID")
	claimCmd.Flags().StringVar(&claimProjectID, "project-id", "", "Required project UUID")
	review.AddCommand(claimCmd)

	review.AddCommand(&cobra.Command{
		Use:   "context LEASE_ID",
		Short: "Inspect the locked review context, packet manifest, and prior findings",
		Args:  cobra.ExactArgs(1),
		RunE: func(cmd *cobra.Command, args []string) error {
			apiClient, err := client()
			if err != nil {
				return err
			}
			res, err := apiClient.ReviewContext(cmd.Context(), args[0])
			if err != nil {
				return err
			}
			return writeJSON(stdout, res.Raw)
		},
	})

	var subOut string
	dlSubCmd := &cobra.Command{
		Use:   "download-submission LEASE_ID",
		Short: "Download the locked submission ZIP for an active review lease",
		Args:  cobra.ExactArgs(1),
		RunE: func(cmd *cobra.Command, args []string) error {
			apiClient, err := client()
			if err != nil {
				return err
			}
			receipt, err := apiClient.DownloadReviewSubmission(cmd.Context(), args[0], subOut)
			if err != nil {
				return err
			}
			if *output == "json" {
				raw, _ := json.Marshal(receipt)
				return writeJSON(stdout, raw)
			}
			_, err = fmt.Fprintf(stdout, "Downloaded %d bytes to %s (packet %s)\n", receipt.Bytes, safeText(receipt.Path), safeText(receipt.PacketID))
			return err
		},
	}
	dlSubCmd.Flags().StringVar(&subOut, "out", "", "Destination file path")
	review.AddCommand(dlSubCmd)

	var guideOut string
	dlGuideCmd := &cobra.Command{
		Use:   "download-guide LEASE_ID INGEST_ID",
		Short: "Download a locked guide document from an active review packet",
		Args:  cobra.ExactArgs(2),
		RunE: func(cmd *cobra.Command, args []string) error {
			apiClient, err := client()
			if err != nil {
				return err
			}
			receipt, err := apiClient.DownloadReviewGuideItem(cmd.Context(), args[0], args[1], guideOut)
			if err != nil {
				return err
			}
			if *output == "json" {
				raw, _ := json.Marshal(receipt)
				return writeJSON(stdout, raw)
			}
			_, err = fmt.Fprintf(stdout, "Downloaded %d bytes to %s (packet %s)\n", receipt.Bytes, safeText(receipt.Path), safeText(receipt.PacketID))
			return err
		},
	}
	dlGuideCmd.Flags().StringVar(&guideOut, "out", "", "Destination file path")
	review.AddCommand(dlGuideCmd)

	var relKey, relReason string
	releaseCmd := &cobra.Command{
		Use:   "release LEASE_ID",
		Short: "Voluntarily release your active review lease back to the queue",
		Args:  cobra.ExactArgs(1),
		RunE: func(cmd *cobra.Command, args []string) error {
			apiClient, err := client()
			if err != nil {
				return err
			}
			res, err := apiClient.ReviewRelease(cmd.Context(), args[0], relKey, relReason)
			if err != nil {
				return err
			}
			return writeJSON(stdout, res.Raw)
		},
	}
	releaseCmd.Flags().StringVar(&relKey, "idempotency-key", "", "Required caller-owned UUID")
	releaseCmd.Flags().StringVar(&relReason, "reason", "", "Required reason for release")
	review.AddCommand(releaseCmd)

	var decPrefKey string
	declineCmd := &cobra.Command{
		Use:   "decline-preference QUEUE_ENTRY_ID",
		Short: "Decline an active reviewer preference without resetting queue age",
		Args:  cobra.ExactArgs(1),
		RunE: func(cmd *cobra.Command, args []string) error {
			apiClient, err := client()
			if err != nil {
				return err
			}
			res, err := apiClient.ReviewDeclinePreference(cmd.Context(), args[0], decPrefKey)
			if err != nil {
				return err
			}
			return writeJSON(stdout, res.Raw)
		},
	}
	declineCmd.Flags().StringVar(&decPrefKey, "idempotency-key", "", "Required caller-owned UUID")
	review.AddCommand(declineCmd)

	var decideKey, payloadFile string
	decideCmd := &cobra.Command{
		Use:   "decide LEASE_ID",
		Short: "Submit an immutable accept, needs_revision, or reject review decision",
		Args:  cobra.ExactArgs(1),
		RunE: func(cmd *cobra.Command, args []string) error {
			if payloadFile == "" {
				return commandError{"invalid_arguments", "--payload-file is required"}
			}
			raw, err := os.ReadFile(payloadFile)
			if err != nil {
				return commandError{"file_io_error", "unable to read payload file"}
			}
			apiClient, err := client()
			if err != nil {
				return err
			}
			res, err := apiClient.SubmitReviewDecision(cmd.Context(), args[0], decideKey, raw)
			if err != nil {
				return err
			}
			return writeJSON(stdout, res.Raw)
		},
	}
	decideCmd.Flags().StringVar(&decideKey, "idempotency-key", "", "Required caller-owned UUID")
	decideCmd.Flags().StringVar(&payloadFile, "payload-file", "", "Path to JSON review decision payload")
	review.AddCommand(decideCmd)

	var chainLimit int
	var chainCursor string
	chainCmd := &cobra.Command{
		Use:   "chain TASK_ID",
		Short: "Read the bounded human review chain for a task",
		Args:  cobra.ExactArgs(1),
		RunE: func(cmd *cobra.Command, args []string) error {
			apiClient, err := client()
			if err != nil {
				return err
			}
			res, err := apiClient.ReviewChain(cmd.Context(), args[0], chainLimit, chainCursor)
			if err != nil {
				return err
			}
			return writeJSON(stdout, res.Raw)
		},
	}
	chainCmd.Flags().IntVar(&chainLimit, "limit", 20, "Page size (1-50)")
	chainCmd.Flags().StringVar(&chainCursor, "cursor", "", "Opaque pagination cursor")
	review.AddCommand(chainCmd)

	root.AddCommand(review)

	// Operator review operations under `workstream operations review`.
	opReview := &cobra.Command{Use: "review", Short: "Operator human-review queue controls"}
	var qLimit int
	qCmd := &cobra.Command{
		Use:   "queue PROJECT_ID",
		Short: "Inspect project human review queue entries",
		Args:  cobra.ExactArgs(1),
		RunE: func(cmd *cobra.Command, args []string) error {
			apiClient, err := client()
			if err != nil {
				return err
			}
			res, err := apiClient.AdminReviewQueue(cmd.Context(), args[0], qLimit)
			if err != nil {
				return err
			}
			return writeJSON(stdout, res.Raw)
		},
	}
	qCmd.Flags().IntVar(&qLimit, "limit", 50, "Page size (1-100)")
	opReview.AddCommand(qCmd)

	var frKey, frReason string
	frCmd := &cobra.Command{
		Use:   "force-release LEASE_ID",
		Short: "Operator force-release of an active review lease",
		Args:  cobra.ExactArgs(1),
		RunE: func(cmd *cobra.Command, args []string) error {
			apiClient, err := client()
			if err != nil {
				return err
			}
			res, err := apiClient.AdminForceReleaseReview(cmd.Context(), args[0], frKey, frReason)
			if err != nil {
				return err
			}
			return writeJSON(stdout, res.Raw)
		},
	}
	frCmd.Flags().StringVar(&frKey, "idempotency-key", "", "Required caller-owned UUID")
	frCmd.Flags().StringVar(&frReason, "reason", "", "Required operational reason")
	opReview.AddCommand(frCmd)

	lifecycleCmd := &cobra.Command{
		Use:   "lifecycle",
		Short: "Inspect and transition the joint review lifecycle release controller",
	}
	lifecycleStatusCmd := &cobra.Command{
		Use:   "status",
		Short: "Read current joint review lifecycle phase, generation, and allowed transitions",
		Args:  cobra.NoArgs,
		RunE: func(cmd *cobra.Command, _ []string) error {
			apiClient, err := client()
			if err != nil {
				return err
			}
			res, err := apiClient.AdminReviewLifecycleStatus(cmd.Context())
			if err != nil {
				return err
			}
			return writeJSON(stdout, res.Raw)
		},
	}
	lifecycleCmd.AddCommand(lifecycleStatusCmd)

	var lcKey, lcCurrent, lcTarget, lcReason string
	var lcGen int64
	lifecycleTransitionCmd := &cobra.Command{
		Use:   "transition",
		Short: "Transition the joint review lifecycle controller under system Operator authority",
		Args:  cobra.NoArgs,
		RunE: func(cmd *cobra.Command, _ []string) error {
			for _, name := range []string{"expected-generation", "current-phase", "target-phase", "reason", "idempotency-key"} {
				if !cmd.Flags().Changed(name) {
					return commandError{"invalid_arguments", "--" + name + " is required for lifecycle transition"}
				}
			}
			apiClient, err := client()
			if err != nil {
				return err
			}
			res, err := apiClient.AdminReviewLifecycleTransition(cmd.Context(), lcKey, lcGen, lcCurrent, lcTarget, lcReason)
			if err != nil {
				return err
			}
			return writeJSON(stdout, res.Raw)
		},
	}
	lifecycleTransitionCmd.Flags().Int64Var(&lcGen, "expected-generation", -1, "Required observed controller generation (>= 0)")
	lifecycleTransitionCmd.Flags().StringVar(&lcCurrent, "current-phase", "", "Required observed phase: disabled, shadow, live, or draining")
	lifecycleTransitionCmd.Flags().StringVar(&lcTarget, "target-phase", "", "Required target phase: disabled, shadow, live, or draining")
	lifecycleTransitionCmd.Flags().StringVar(&lcReason, "reason", "", "Required nonblank operational reason")
	lifecycleTransitionCmd.Flags().StringVar(&lcKey, "idempotency-key", "", "Required caller-owned UUID for unchanged replay")
	lifecycleCmd.AddCommand(lifecycleTransitionCmd)

	opReview.AddCommand(lifecycleCmd)

	operations.AddCommand(opReview)
}
