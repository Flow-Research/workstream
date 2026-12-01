package command

import (
	"encoding/json"
	"fmt"
	"io"

	"github.com/Flow-Research/workstream/cli/internal/api"
	"github.com/spf13/cobra"
)

func addTaskContextReads(task *cobra.Command, client func() (*api.Client, error), output *string, stdout io.Writer) {
	task.AddCommand(&cobra.Command{
		Use: "context TASK_ID", Short: "Inspect governing guide, policy identities and server action hints", Args: cobra.ExactArgs(1),
		RunE: func(cmd *cobra.Command, args []string) error {
			apiClient, err := client()
			if err != nil {
				return err
			}
			result, err := apiClient.WorkContext(cmd.Context(), args[0])
			if err != nil {
				return err
			}
			if *output == "json" {
				return writeJSON(stdout, result.Raw)
			}
			return writeWorkContext(stdout, result.Value)
		},
	})
	task.AddCommand(&cobra.Command{
		Use: "requirements TASK_ID", Short: "Inspect locked intake requirements (does not upload a submission)", Args: cobra.ExactArgs(1),
		RunE: func(cmd *cobra.Command, args []string) error {
			apiClient, err := client()
			if err != nil {
				return err
			}
			result, err := apiClient.SubmissionRequirements(cmd.Context(), args[0])
			if err != nil {
				return err
			}
			if *output == "json" {
				return writeJSON(stdout, result.Raw)
			}
			value := result.Value
			return writeTaskContextFields(stdout, []contextField{
				{"Task", value.TaskID}, {"Project", value.ProjectID}, {"Guide version", value.GuideVersion},
				{"Policy schema version", value.PolicySchemaVersion}, {"Merge algorithm version", value.MergeAlgorithmVersion},
				{"Required artifacts", value.RequiredArtifacts},
				{"Required evidence", value.RequiredEvidence}, {"Forbidden artifacts", value.ForbiddenArtifacts},
				{"Manifest required", value.ManifestRequired},
				{"Artifact hash required", value.ArtifactHashRequired}, {"Artifact hash algorithm", value.ArtifactHashAlgorithm},
				{"Allowed storage schemes", value.AllowedStorageSchemes}, {"Storage reference rules", value.StorageReferenceRules},
				{"Maximum file size bytes", value.MaximumFileSizeBytes}, {"Maximum package size bytes", value.MaximumPackageSizeBytes},
				{"Maximum archive entries", value.MaximumArchiveEntries}, {"Maximum archive size bytes", value.MaximumArchiveSizeBytes},
				{"Packaging", value.Packaging},
			})
		},
	})
	addTaskGuide(task, client, output, stdout)
}

type contextField struct {
	label string
	value any
}

func writeWorkContext(stdout io.Writer, value api.WorkContext) error {
	if err := writeTaskSummary(stdout, value.Task.TaskSummary); err != nil {
		return err
	}
	if err := writeCompensation(stdout, value.Task.Compensation); err != nil {
		return err
	}
	if err := writeAssignmentOutcome(stdout, value.Task.LastAssignmentOutcome); err != nil {
		return err
	}
	if err := writePendingSubmission(stdout, value.Task.PendingSubmissionOperation); err != nil {
		return err
	}
	if _, err := fmt.Fprintf(stdout,
		"Description: %s\nAcceptance criteria: %s\nRejection criteria: %s\n"+
			"Project name: %s\nProject slug: %s\nProject description: %s\n"+
			"Guide: %s (version %s; effective %s)\nGuide summary: %s\n"+
			"Review policy: %s (generation %d; %s)\n"+
			"Revision policy: %s (generation %d; %s)\n"+
			"Contribution policy version: %s\n"+
			"Lifecycle (server hints, not authorization): assigned=%t; next_actions=%s\n"+
			"Guide documents: %d\n",
		safeText(value.Task.Description), optional(value.Task.AcceptanceCriteria), optional(value.Task.RejectionCriteria),
		safeText(value.Project.Name), safeText(value.Project.Slug), optional(value.Project.Description),
		safeText(value.Guide.ID), safeText(value.Guide.Version), safeText(value.Guide.EffectiveAt), optional(value.Guide.ChangeSummary),
		safeText(value.ReviewPolicy.PolicyID), value.ReviewPolicy.Generation, safeText(value.ReviewPolicy.PolicyHash),
		safeText(value.RevisionPolicy.PolicyID), value.RevisionPolicy.Generation, safeText(value.RevisionPolicy.PolicyHash),
		safeText(value.ContributionPolicyVersionID),
		value.Lifecycle.AssignedToCurrentActor, list(value.Lifecycle.NextActions),
		len(value.GuideDocuments),
	); err != nil {
		return err
	}
	for _, doc := range value.GuideDocuments {
		if _, err := fmt.Fprintf(stdout, "  - [%d] %s (%s, %d bytes, id=%s, sha256=%s)\n",
			doc.Order, safeText(doc.Label), safeText(doc.MediaType), doc.ByteCount, safeText(doc.DocumentID), safeText(doc.SHA256)); err != nil {
			return err
		}
	}
	if value.RevisionContext != nil {
		return writeTaskContextFields(stdout, []contextField{{"Revision context", value.RevisionContext}})
	}
	return nil
}

// Compact JSON keeps nested requirements complete without interpreting them.
// Escape terminal controls even when JSON encoders leave Unicode format marks.
func writeTaskContextFields(stdout io.Writer, fields []contextField) error {
	for _, field := range fields {
		encoded, err := json.Marshal(field.value)
		if err != nil {
			return err
		}
		if _, err := fmt.Fprintf(stdout, "%s: %s\n", field.label, safeText(string(encoded))); err != nil {
			return err
		}
	}
	return nil
}
