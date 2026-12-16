package command

import (
	"io"
	"strings"

	"github.com/Flow-Research/workstream/cli/internal/api"
	"github.com/spf13/cobra"
)

func addFinanceCommands(root *cobra.Command, client func() (*api.Client, error), output *string, stdout io.Writer) {
	_ = output
	finance := &cobra.Command{
		Use:   "finance",
		Short: "Contributor payout settings and Finance Authority administration (JSON output)",
	}

	addFinanceMeCommands(finance, client, stdout)
	addFinanceSourceAndBindingCommands(finance, client, stdout)
	addFinanceExecutionAndBatchCommands(finance, client, stdout)
	addFinancePayeeAndDestinationCommands(finance, client, stdout)
	addFinanceRuleCommands(finance, client, stdout)
	addFinanceObligationAndTransferCommands(finance, client, stdout)

	root.AddCommand(finance)
}

func requireFlags(cmd *cobra.Command, names ...string) error {
	for _, name := range names {
		if !cmd.Flags().Changed(name) {
			return commandError{"invalid_arguments", "--" + name + " is required"}
		}
	}
	return nil
}

func addFinanceMeCommands(finance *cobra.Command, client func() (*api.Client, error), stdout io.Writer) {
	me := &cobra.Command{
		Use:   "me",
		Short: "Contributor self-service earnings and NGN bank accounts",
	}

	me.AddCommand(&cobra.Command{
		Use:   "earnings",
		Short: "Show your accrued pending, in-flight, and paid NGN earnings",
		Args:  cobra.NoArgs,
		RunE: func(cmd *cobra.Command, _ []string) error {
			apiClient, err := client()
			if err != nil {
				return err
			}
			res, err := apiClient.FinanceMeEarnings(cmd.Context())
			if err != nil {
				return err
			}
			return writeSafeJSON(stdout, res.Raw)
		},
	})

	me.AddCommand(&cobra.Command{
		Use:   "banks",
		Short: "List supported NGN banks from the payout provider directory",
		Args:  cobra.NoArgs,
		RunE: func(cmd *cobra.Command, _ []string) error {
			apiClient, err := client()
			if err != nil {
				return err
			}
			res, err := apiClient.FinanceMeBanks(cmd.Context())
			if err != nil {
				return err
			}
			return writeSafeJSON(stdout, res.Raw)
		},
	})

	accounts := &cobra.Command{
		Use:   "bank-accounts",
		Short: "Manage your NGN payout bank accounts",
	}

	accounts.AddCommand(&cobra.Command{
		Use:   "list",
		Short: "List your active masked NGN bank accounts",
		Args:  cobra.NoArgs,
		RunE: func(cmd *cobra.Command, _ []string) error {
			apiClient, err := client()
			if err != nil {
				return err
			}
			res, err := apiClient.FinanceMeBankAccountsList(cmd.Context())
			if err != nil {
				return err
			}
			return writeSafeJSON(stdout, res.Raw)
		},
	})

	var bankCode, accountNumber string
	var setAsDefault bool
	addCmd := &cobra.Command{
		Use:   "add",
		Short: "Verify and save an NGN NUBAN payout bank account",
		Args:  cobra.NoArgs,
		RunE: func(cmd *cobra.Command, _ []string) error {
			if err := requireFlags(cmd, "bank-code", "account-number"); err != nil {
				return err
			}
			apiClient, err := client()
			if err != nil {
				return err
			}
			res, err := apiClient.FinanceMeBankAccountsAdd(cmd.Context(), bankCode, accountNumber, setAsDefault)
			if err != nil {
				return err
			}
			return writeSafeJSON(stdout, res.Raw)
		},
	}
	addCmd.Flags().StringVar(&bankCode, "bank-code", "", "Required Paystack bank code (from finance me banks)")
	addCmd.Flags().StringVar(&accountNumber, "account-number", "", "Required 10-digit NUBAN account number")
	addCmd.Flags().BoolVar(&setAsDefault, "set-as-default", true, "Set this account as your default payout account")
	accounts.AddCommand(addCmd)

	accounts.AddCommand(&cobra.Command{
		Use:   "set-default BANK_ACCOUNT_ID",
		Short: "Set one of your active bank accounts as your sole default",
		Args:  cobra.ExactArgs(1),
		RunE: func(cmd *cobra.Command, args []string) error {
			apiClient, err := client()
			if err != nil {
				return err
			}
			res, err := apiClient.FinanceMeBankAccountsSetDefault(cmd.Context(), args[0])
			if err != nil {
				return err
			}
			return writeSafeJSON(stdout, res.Raw)
		},
	})

	accounts.AddCommand(&cobra.Command{
		Use:   "remove BANK_ACCOUNT_ID",
		Short: "Soft-revoke one of your bank accounts",
		Args:  cobra.ExactArgs(1),
		RunE: func(cmd *cobra.Command, args []string) error {
			apiClient, err := client()
			if err != nil {
				return err
			}
			res, err := apiClient.FinanceMeBankAccountsRevoke(cmd.Context(), args[0])
			if err != nil {
				return err
			}
			return writeSafeJSON(stdout, res.Raw)
		},
	})

	me.AddCommand(accounts)
	finance.AddCommand(me)
}

func addFinanceSourceAndBindingCommands(finance *cobra.Command, client func() (*api.Client, error), stdout io.Writer) {
	source := &cobra.Command{
		Use:   "source",
		Short: "Inspect and configure Finance source instances (system Finance Authority)",
	}

	source.AddCommand(&cobra.Command{
		Use:   "get SOURCE_INSTANCE_ID",
		Short: "Read one Finance source instance configuration",
		Args:  cobra.ExactArgs(1),
		RunE: func(cmd *cobra.Command, args []string) error {
			apiClient, err := client()
			if err != nil {
				return err
			}
			res, err := apiClient.FinanceSourceGet(cmd.Context(), args[0])
			if err != nil {
				return err
			}
			return writeSafeJSON(stdout, res.Raw)
		},
	})

	var srcEnabled bool
	var srcRev int64
	srcCfg := &cobra.Command{
		Use:   "configure SOURCE_INSTANCE_ID",
		Short: "Create or update one Finance source instance",
		Args:  cobra.ExactArgs(1),
		RunE: func(cmd *cobra.Command, args []string) error {
			if err := requireFlags(cmd, "enabled"); err != nil {
				return err
			}
			var expRev *int64
			if cmd.Flags().Changed("expected-revision") {
				expRev = &srcRev
			}
			apiClient, err := client()
			if err != nil {
				return err
			}
			res, err := apiClient.FinanceSourceConfigure(cmd.Context(), args[0], srcEnabled, expRev)
			if err != nil {
				return err
			}
			return writeSafeJSON(stdout, res.Raw)
		},
	}
	srcCfg.Flags().BoolVar(&srcEnabled, "enabled", false, "Required: enable or disable the Finance source instance")
	srcCfg.Flags().Int64Var(&srcRev, "expected-revision", 0, "Optional optimistic revision (omit for initial create)")
	source.AddCommand(srcCfg)
	finance.AddCommand(source)

	bindings := &cobra.Command{
		Use:   "bindings",
		Short: "List and configure Finance canonical source bindings",
	}

	var listProjectID string
	bindingsList := &cobra.Command{
		Use:   "list SOURCE_INSTANCE_ID",
		Short: "List Finance source bindings for one project",
		Args:  cobra.ExactArgs(1),
		RunE: func(cmd *cobra.Command, args []string) error {
			if err := requireFlags(cmd, "project-id"); err != nil {
				return err
			}
			apiClient, err := client()
			if err != nil {
				return err
			}
			res, err := apiClient.FinanceBindingsList(cmd.Context(), args[0], listProjectID)
			if err != nil {
				return err
			}
			return writeSafeJSON(stdout, res.Raw)
		},
	}
	bindingsList.Flags().StringVar(&listProjectID, "project-id", "", "Required project UUID")
	bindings.AddCommand(bindingsList)

	var bindUnit string
	var bindEnabled bool
	var bindRev int64
	bindingsCfg := &cobra.Command{
		Use:   "configure SOURCE_INSTANCE_ID BINDING_ID",
		Short: "Create or update one Finance source binding",
		Args:  cobra.ExactArgs(2),
		RunE: func(cmd *cobra.Command, args []string) error {
			if err := requireFlags(cmd, "unit-code", "enabled"); err != nil {
				return err
			}
			var expRev *int64
			if cmd.Flags().Changed("expected-revision") {
				expRev = &bindRev
			}
			apiClient, err := client()
			if err != nil {
				return err
			}
			res, err := apiClient.FinanceBindingConfigure(cmd.Context(), args[0], args[1], bindUnit, bindEnabled, expRev)
			if err != nil {
				return err
			}
			return writeSafeJSON(stdout, res.Raw)
		},
	}
	bindingsCfg.Flags().StringVar(&bindUnit, "unit-code", "", "Required compensation unit code (1-64 chars)")
	bindingsCfg.Flags().BoolVar(&bindEnabled, "enabled", false, "Required: enable or disable the binding")
	bindingsCfg.Flags().Int64Var(&bindRev, "expected-revision", 0, "Optional optimistic revision (omit for initial create)")
	bindings.AddCommand(bindingsCfg)
	finance.AddCommand(bindings)
}

func addFinanceExecutionAndBatchCommands(finance *cobra.Command, client func() (*api.Client, error), stdout io.Writer) {
	execution := &cobra.Command{
		Use:   "execution",
		Short: "Configure Finance project payout execution and cadence",
	}

	var exSourceID, exCadence string
	var exEnabled bool
	var exRev int64
	var exWeekday, exHour, exMinute int
	exSet := &cobra.Command{
		Use:   "set PROJECT_ID",
		Short: "Enable/disable project payout execution and optional weekly cadence",
		Args:  cobra.ExactArgs(1),
		RunE: func(cmd *cobra.Command, args []string) error {
			if err := requireFlags(cmd, "source-instance-id", "enabled", "expected-revision"); err != nil {
				return err
			}
			in := api.FinanceProjectExecutionInput{
				SourceInstanceID: exSourceID,
				Enabled:          exEnabled,
				ExpectedRevision: exRev,
			}
			if cmd.Flags().Changed("payout-cadence") {
				in.PayoutCadence = &exCadence
			}
			if cmd.Flags().Changed("payout-cutoff-weekday") {
				in.PayoutCutoffWeekday = &exWeekday
			}
			if cmd.Flags().Changed("payout-cutoff-hour-utc") {
				in.PayoutCutoffHourUTC = &exHour
			}
			if cmd.Flags().Changed("payout-cutoff-minute-utc") {
				in.PayoutCutoffMinuteUTC = &exMinute
			}
			apiClient, err := client()
			if err != nil {
				return err
			}
			res, err := apiClient.FinanceProjectExecutionSet(cmd.Context(), args[0], in)
			if err != nil {
				return err
			}
			return writeSafeJSON(stdout, res.Raw)
		},
	}
	exSet.Flags().StringVar(&exSourceID, "source-instance-id", "", "Required source instance UUID")
	exSet.Flags().BoolVar(&exEnabled, "enabled", false, "Required: enable or disable project payout execution")
	exSet.Flags().Int64Var(&exRev, "expected-revision", 0, "Required optimistic revision (>= 1)")
	exSet.Flags().StringVar(&exCadence, "payout-cadence", "", "Optional payout cadence: immediate or weekly")
	exSet.Flags().IntVar(&exWeekday, "payout-cutoff-weekday", 0, "Optional weekly cutoff weekday (0=Mon .. 6=Sun)")
	exSet.Flags().IntVar(&exHour, "payout-cutoff-hour-utc", 0, "Optional weekly cutoff hour UTC (0-23)")
	exSet.Flags().IntVar(&exMinute, "payout-cutoff-minute-utc", 0, "Optional weekly cutoff minute UTC (0-59)")
	execution.AddCommand(exSet)
	finance.AddCommand(execution)

	batches := &cobra.Command{
		Use:   "payout-batches",
		Short: "Preview and release project NGN payout batches",
	}

	var prevCutoff string
	previewCmd := &cobra.Command{
		Use:   "preview PROJECT_ID",
		Short: "Preview planned NGN bank obligations up to the cutoff",
		Args:  cobra.ExactArgs(1),
		RunE: func(cmd *cobra.Command, args []string) error {
			apiClient, err := client()
			if err != nil {
				return err
			}
			res, err := apiClient.FinancePayoutBatchPreview(cmd.Context(), args[0], prevCutoff)
			if err != nil {
				return err
			}
			return writeSafeJSON(stdout, res.Raw)
		},
	}
	previewCmd.Flags().StringVar(&prevCutoff, "cutoff-at", "", "Optional ISO-8601 UTC cutoff timestamp")
	batches.AddCommand(previewCmd)

	var relCutoff, relVerRef, relPriorRes string
	var relMaxKobo int64
	var relPriorChecked bool
	releaseCmd := &cobra.Command{
		Use:   "release PROJECT_ID",
		Short: "Atomically authorize eligible planned NGN bank obligations up to cutoff",
		Args:  cobra.ExactArgs(1),
		RunE: func(cmd *cobra.Command, args []string) error {
			in := api.FinancePayoutBatchReleaseInput{}
			if cmd.Flags().Changed("cutoff-at") {
				in.CutoffAt = &relCutoff
			}
			if cmd.Flags().Changed("max-total-kobo") {
				in.MaxTotalKobo = &relMaxKobo
			}
			if cmd.Flags().Changed("verification-reference") {
				in.VerificationReference = &relVerRef
			}
			if cmd.Flags().Changed("prior-payment-checked") {
				in.PriorPaymentChecked = &relPriorChecked
			}
			if cmd.Flags().Changed("prior-payment-result") {
				in.PriorPaymentResult = &relPriorRes
			}
			apiClient, err := client()
			if err != nil {
				return err
			}
			res, err := apiClient.FinancePayoutBatchRelease(cmd.Context(), args[0], in)
			if err != nil {
				return err
			}
			return writeSafeJSON(stdout, res.Raw)
		},
	}
	releaseCmd.Flags().StringVar(&relCutoff, "cutoff-at", "", "Optional ISO-8601 UTC cutoff timestamp")
	releaseCmd.Flags().Int64Var(&relMaxKobo, "max-total-kobo", 0, "Optional maximum batch total in kobo (>= 1)")
	releaseCmd.Flags().StringVar(&relVerRef, "verification-reference", "", "Verification reference (1-128 ASCII chars; required whenever the batch has eligible obligations)")
	releaseCmd.Flags().BoolVar(&relPriorChecked, "prior-payment-checked", true, "Confirm prior payment check completed")
	releaseCmd.Flags().StringVar(&relPriorRes, "prior-payment-result", "not_fulfilled", "Prior payment check outcome (1-64 chars)")
	batches.AddCommand(releaseCmd)
	finance.AddCommand(batches)
}

func addFinancePayeeAndDestinationCommands(finance *cobra.Command, client func() (*api.Client, error), stdout io.Writer) {
	payees := &cobra.Command{
		Use:   "payees",
		Short: "Manage Finance payee profiles",
	}

	var pContribID, pVerRef string
	pCreate := &cobra.Command{
		Use:   "create SOURCE_INSTANCE_ID PROJECT_ID",
		Short: "Create a payee project profile for a contributor",
		Args:  cobra.ExactArgs(2),
		RunE: func(cmd *cobra.Command, args []string) error {
			if err := requireFlags(cmd, "contributor-id", "verification-reference"); err != nil {
				return err
			}
			apiClient, err := client()
			if err != nil {
				return err
			}
			res, err := apiClient.FinancePayeeCreate(cmd.Context(), args[0], args[1], pContribID, pVerRef)
			if err != nil {
				return err
			}
			return writeSafeJSON(stdout, res.Raw)
		},
	}
	pCreate.Flags().StringVar(&pContribID, "contributor-id", "", "Required contributor actor UUID")
	pCreate.Flags().StringVar(&pVerRef, "verification-reference", "", "Required verification reference (1-128 chars)")
	payees.AddCommand(pCreate)

	payees.AddCommand(&cobra.Command{
		Use:   "get SOURCE_INSTANCE_ID PROJECT_ID PAYEE_ID",
		Short: "Read a payee project profile",
		Args:  cobra.ExactArgs(3),
		RunE: func(cmd *cobra.Command, args []string) error {
			apiClient, err := client()
			if err != nil {
				return err
			}
			res, err := apiClient.FinancePayeeGet(cmd.Context(), args[0], args[1], args[2])
			if err != nil {
				return err
			}
			return writeSafeJSON(stdout, res.Raw)
		},
	})

	var pSuspended bool
	var pReason string
	pSuspend := &cobra.Command{
		Use:   "suspend SOURCE_INSTANCE_ID PROJECT_ID PAYEE_ID",
		Short: "Suspend or unsuspend a payee project profile",
		Args:  cobra.ExactArgs(3),
		RunE: func(cmd *cobra.Command, args []string) error {
			if err := requireFlags(cmd, "suspended", "reason"); err != nil {
				return err
			}
			apiClient, err := client()
			if err != nil {
				return err
			}
			res, err := apiClient.FinancePayeeSuspend(cmd.Context(), args[0], args[1], args[2], pSuspended, pReason)
			if err != nil {
				return err
			}
			return writeSafeJSON(stdout, res.Raw)
		},
	}
	pSuspend.Flags().BoolVar(&pSuspended, "suspended", false, "Required: true to suspend, false to unsuspend")
	pSuspend.Flags().StringVar(&pReason, "reason", "", "Required reason (1-200 chars)")
	payees.AddCommand(pSuspend)
	finance.AddCommand(payees)

	destinations := &cobra.Command{
		Use:   "destinations",
		Short: "Register, activate, and revoke payee payout destinations",
	}

	var dRecipient, dCurrency, dVerRef string
	dCreate := &cobra.Command{
		Use:   "create SOURCE_INSTANCE_ID PROJECT_ID PAYEE_ID",
		Short: "Register a payout destination for a payee",
		Args:  cobra.ExactArgs(3),
		RunE: func(cmd *cobra.Command, args []string) error {
			if err := requireFlags(cmd, "recipient-code", "verification-reference"); err != nil {
				return err
			}
			apiClient, err := client()
			if err != nil {
				return err
			}
			res, err := apiClient.FinanceDestinationCreate(cmd.Context(), args[0], args[1], args[2], dRecipient, dCurrency, dVerRef)
			if err != nil {
				return err
			}
			return writeSafeJSON(stdout, res.Raw)
		},
	}
	dCreate.Flags().StringVar(&dRecipient, "recipient-code", "", "Required Paystack recipient code (4-128 chars)")
	dCreate.Flags().StringVar(&dCurrency, "currency", "NGN", "Currency code (NGN)")
	dCreate.Flags().StringVar(&dVerRef, "verification-reference", "", "Required verification reference (1-128 chars)")
	destinations.AddCommand(dCreate)

	var dDigest string
	dActivate := &cobra.Command{
		Use:   "activate SOURCE_INSTANCE_ID PROJECT_ID PAYEE_ID DESTINATION_ID",
		Short: "Activate a verified payout destination",
		Args:  cobra.ExactArgs(4),
		RunE: func(cmd *cobra.Command, args []string) error {
			if err := requireFlags(cmd, "expected-destination-digest"); err != nil {
				return err
			}
			apiClient, err := client()
			if err != nil {
				return err
			}
			res, err := apiClient.FinanceDestinationActivate(cmd.Context(), args[0], args[1], args[2], args[3], dDigest)
			if err != nil {
				return err
			}
			return writeSafeJSON(stdout, res.Raw)
		},
	}
	dActivate.Flags().StringVar(&dDigest, "expected-destination-digest", "", "Required 71-char destination digest (sha256:...)")
	destinations.AddCommand(dActivate)

	var dRevokeReason string
	dRevoke := &cobra.Command{
		Use:   "revoke SOURCE_INSTANCE_ID PROJECT_ID PAYEE_ID DESTINATION_ID",
		Short: "Revoke a payout destination",
		Args:  cobra.ExactArgs(4),
		RunE: func(cmd *cobra.Command, args []string) error {
			if err := requireFlags(cmd, "reason"); err != nil {
				return err
			}
			apiClient, err := client()
			if err != nil {
				return err
			}
			res, err := apiClient.FinanceDestinationRevoke(cmd.Context(), args[0], args[1], args[2], args[3], dRevokeReason)
			if err != nil {
				return err
			}
			return writeSafeJSON(stdout, res.Raw)
		},
	}
	dRevoke.Flags().StringVar(&dRevokeReason, "reason", "", "Required revocation reason (1-200 chars)")
	destinations.AddCommand(dRevoke)
	finance.AddCommand(destinations)

	arrangements := &cobra.Command{
		Use:   "arrangements",
		Short: "Manage payee settlement arrangements",
	}

	var aInstr, aUnit, aMode, aDestID, aAgrRef, aAgrSHA, aExpActive string
	aCreate := &cobra.Command{
		Use:   "create SOURCE_INSTANCE_ID PROJECT_ID PAYEE_ID",
		Short: "Create a settlement arrangement for a payee",
		Args:  cobra.ExactArgs(3),
		RunE: func(cmd *cobra.Command, args []string) error {
			if err := requireFlags(cmd, "instrument-type", "unit-code", "mode"); err != nil {
				return err
			}
			in := api.FinanceArrangementCreateInput{
				InstrumentType: aInstr,
				UnitCode:       aUnit,
				Mode:           aMode,
			}
			if cmd.Flags().Changed("destination-id") {
				in.DestinationID = &aDestID
			}
			if cmd.Flags().Changed("agreement-reference") {
				in.AgreementReference = &aAgrRef
			}
			if cmd.Flags().Changed("agreement-sha256") {
				in.AgreementSHA256 = &aAgrSHA
			}
			if cmd.Flags().Changed("expected-active-arrangement-id") {
				in.ExpectedActiveArrangementID = &aExpActive
			}
			apiClient, err := client()
			if err != nil {
				return err
			}
			res, err := apiClient.FinanceArrangementCreate(cmd.Context(), args[0], args[1], args[2], in)
			if err != nil {
				return err
			}
			return writeSafeJSON(stdout, res.Raw)
		},
	}
	aCreate.Flags().StringVar(&aInstr, "instrument-type", "", "Required: money or project_points")
	aCreate.Flags().StringVar(&aUnit, "unit-code", "", "Required compensation unit code (1-64 chars)")
	aCreate.Flags().StringVar(&aMode, "mode", "", "Required: money_ngn, points_credit, or points_to_ngn")
	aCreate.Flags().StringVar(&aDestID, "destination-id", "", "Optional destination UUID")
	aCreate.Flags().StringVar(&aAgrRef, "agreement-reference", "", "Optional agreement reference")
	aCreate.Flags().StringVar(&aAgrSHA, "agreement-sha256", "", "Optional agreement SHA-256 digest")
	aCreate.Flags().StringVar(&aExpActive, "expected-active-arrangement-id", "", "Optional current active arrangement UUID")
	arrangements.AddCommand(aCreate)
	finance.AddCommand(arrangements)
}

func addFinanceRuleCommands(finance *cobra.Command, client func() (*api.Client, error), stdout io.Writer) {
	rules := &cobra.Command{
		Use:   "rules",
		Short: "Create, inspect, update, and publish Finance payout rules",
	}

	var rcSrcID, rcProjID, rcInstr, rcUnit, rcNgn string
	var rcPointsCredit bool
	rCreate := &cobra.Command{
		Use:   "create-draft",
		Short: "Create a draft Finance rule",
		Args:  cobra.NoArgs,
		RunE: func(cmd *cobra.Command, _ []string) error {
			if err := requireFlags(cmd, "source-instance-id", "project-id", "instrument-type", "unit-code", "points-credit-enabled"); err != nil {
				return err
			}
			var ngnPtr *string
			if cmd.Flags().Changed("ngn-per-point") {
				ngnPtr = &rcNgn
			}
			apiClient, err := client()
			if err != nil {
				return err
			}
			res, err := apiClient.FinanceRuleDraftCreate(cmd.Context(), rcSrcID, rcProjID, rcInstr, rcUnit, rcPointsCredit, ngnPtr)
			if err != nil {
				return err
			}
			return writeSafeJSON(stdout, res.Raw)
		},
	}
	rCreate.Flags().StringVar(&rcSrcID, "source-instance-id", "", "Required source instance UUID")
	rCreate.Flags().StringVar(&rcProjID, "project-id", "", "Required project UUID")
	rCreate.Flags().StringVar(&rcInstr, "instrument-type", "", "Required: money or project_points")
	rCreate.Flags().StringVar(&rcUnit, "unit-code", "", "Required unit code (1-64 chars)")
	rCreate.Flags().BoolVar(&rcPointsCredit, "points-credit-enabled", false, "Required: enable project-points crediting")
	rCreate.Flags().StringVar(&rcNgn, "ngn-per-point", "", "Optional NGN-per-point decimal rate string")
	rules.AddCommand(rCreate)

	rules.AddCommand(&cobra.Command{
		Use:   "get RULE_ID",
		Short: "Read a Finance rule version",
		Args:  cobra.ExactArgs(1),
		RunE: func(cmd *cobra.Command, args []string) error {
			apiClient, err := client()
			if err != nil {
				return err
			}
			res, err := apiClient.FinanceRuleGet(cmd.Context(), args[0])
			if err != nil {
				return err
			}
			return writeSafeJSON(stdout, res.Raw)
		},
	})

	var ruRev int64
	var ruPointsCredit bool
	var ruNgn string
	rUpdate := &cobra.Command{
		Use:   "update-draft RULE_ID",
		Short: "Update an unpublished Finance rule draft",
		Args:  cobra.ExactArgs(1),
		RunE: func(cmd *cobra.Command, args []string) error {
			if err := requireFlags(cmd, "expected-revision", "points-credit-enabled"); err != nil {
				return err
			}
			var ngnPtr *string
			if cmd.Flags().Changed("ngn-per-point") {
				ngnPtr = &ruNgn
			}
			apiClient, err := client()
			if err != nil {
				return err
			}
			res, err := apiClient.FinanceRuleDraftUpdate(cmd.Context(), args[0], ruRev, ruPointsCredit, ngnPtr)
			if err != nil {
				return err
			}
			return writeSafeJSON(stdout, res.Raw)
		},
	}
	rUpdate.Flags().Int64Var(&ruRev, "expected-revision", 0, "Required optimistic draft revision (>= 1)")
	rUpdate.Flags().BoolVar(&ruPointsCredit, "points-credit-enabled", false, "Required: enable project-points crediting")
	rUpdate.Flags().StringVar(&ruNgn, "ngn-per-point", "", "Optional NGN-per-point decimal rate string")
	rules.AddCommand(rUpdate)

	var rpRev int64
	var rpActiveID string
	rPublish := &cobra.Command{
		Use:   "publish RULE_ID",
		Short: "Publish a draft Finance rule version",
		Args:  cobra.ExactArgs(1),
		RunE: func(cmd *cobra.Command, args []string) error {
			if err := requireFlags(cmd, "expected-revision"); err != nil {
				return err
			}
			var activePtr *string
			if cmd.Flags().Changed("expected-active-rule-id") {
				activePtr = &rpActiveID
			}
			apiClient, err := client()
			if err != nil {
				return err
			}
			res, err := apiClient.FinanceRulePublish(cmd.Context(), args[0], rpRev, activePtr)
			if err != nil {
				return err
			}
			return writeSafeJSON(stdout, res.Raw)
		},
	}
	rPublish.Flags().Int64Var(&rpRev, "expected-revision", 0, "Required optimistic draft revision (>= 1)")
	rPublish.Flags().StringVar(&rpActiveID, "expected-active-rule-id", "", "Optional currently active rule UUID")
	rules.AddCommand(rPublish)
	finance.AddCommand(rules)
}

func addFinanceObligationAndTransferCommands(finance *cobra.Command, client func() (*api.Client, error), stdout io.Writer) {
	obligations := &cobra.Command{
		Use:   "obligations",
		Short: "List, inspect, plan, and authorize Finance obligations",
	}

	var obProjID, obStatus string
	var obLimit int
	obList := &cobra.Command{
		Use:   "list",
		Short: "List Finance obligations for one project",
		Args:  cobra.NoArgs,
		RunE: func(cmd *cobra.Command, _ []string) error {
			if err := requireFlags(cmd, "project-id"); err != nil {
				return err
			}
			apiClient, err := client()
			if err != nil {
				return err
			}
			res, err := apiClient.FinanceObligationsList(cmd.Context(), obProjID, obStatus, obLimit)
			if err != nil {
				return err
			}
			return writeSafeJSON(stdout, res.Raw)
		},
	}
	obList.Flags().StringVar(&obProjID, "project-id", "", "Required project UUID")
	obList.Flags().StringVar(&obStatus, "status", "", "Optional operational status filter")
	obList.Flags().IntVar(&obLimit, "limit", 50, "Maximum rows to return (1-100)")
	obligations.AddCommand(obList)

	obligations.AddCommand(&cobra.Command{
		Use:   "get OBLIGATION_ID",
		Short: "Read detailed Finance obligation state, plan, attempts, and events",
		Args:  cobra.ExactArgs(1),
		RunE: func(cmd *cobra.Command, args []string) error {
			apiClient, err := client()
			if err != nil {
				return err
			}
			res, err := apiClient.FinanceObligationGet(cmd.Context(), args[0])
			if err != nil {
				return err
			}
			return writeSafeJSON(stdout, res.Raw)
		},
	})

	obligations.AddCommand(&cobra.Command{
		Use:   "plan OBLIGATION_ID",
		Short: "Request settlement planning for one Finance obligation",
		Args:  cobra.ExactArgs(1),
		RunE: func(cmd *cobra.Command, args []string) error {
			apiClient, err := client()
			if err != nil {
				return err
			}
			res, err := apiClient.FinanceObligationPlan(cmd.Context(), args[0])
			if err != nil {
				return err
			}
			return writeSafeJSON(stdout, res.Raw)
		},
	})

	var rpHash, rpReason string
	obReplace := &cobra.Command{
		Use:   "replace-plan OBLIGATION_ID",
		Short: "Replace an existing Finance obligation settlement plan",
		Args:  cobra.ExactArgs(1),
		RunE: func(cmd *cobra.Command, args []string) error {
			if err := requireFlags(cmd, "expected-plan-hash", "reason"); err != nil {
				return err
			}
			apiClient, err := client()
			if err != nil {
				return err
			}
			res, err := apiClient.FinanceObligationReplacePlan(cmd.Context(), args[0], rpHash, rpReason)
			if err != nil {
				return err
			}
			return writeSafeJSON(stdout, res.Raw)
		},
	}
	obReplace.Flags().StringVar(&rpHash, "expected-plan-hash", "", "Required 71-char current plan hash (sha256:...)")
	obReplace.Flags().StringVar(&rpReason, "reason", "", "Required: destination_change, arrangement_change, finance_rule_change, or authority_change")
	obligations.AddCommand(obReplace)

	var oaPlanHash, oaAwardDigest, oaAgrRef, oaAgrSHA, oaPriorRes, oaVerRef, oaPrevAttempt string
	var oaPriorChecked bool
	obAuthorize := &cobra.Command{
		Use:   "authorize OBLIGATION_ID",
		Short: "Authorize bank-transfer fulfillment for one planned Finance obligation",
		Args:  cobra.ExactArgs(1),
		RunE: func(cmd *cobra.Command, args []string) error {
			if err := requireFlags(cmd, "expected-plan-hash", "expected-source-award-digest", "prior-payment-checked", "prior-payment-result", "verification-reference"); err != nil {
				return err
			}
			in := api.FinanceObligationAuthorizeInput{
				ExpectedPlanHash:          oaPlanHash,
				ExpectedSourceAwardDigest: oaAwardDigest,
				PriorPaymentChecked:       oaPriorChecked,
				PriorPaymentResult:        oaPriorRes,
				VerificationReference:     oaVerRef,
			}
			if cmd.Flags().Changed("agreement-reference") {
				in.AgreementReference = &oaAgrRef
			}
			if cmd.Flags().Changed("agreement-sha256") {
				in.AgreementSHA256 = &oaAgrSHA
			}
			if cmd.Flags().Changed("expected-previous-attempt-id") {
				in.ExpectedPreviousAttemptID = &oaPrevAttempt
			}
			apiClient, err := client()
			if err != nil {
				return err
			}
			res, err := apiClient.FinanceObligationAuthorize(cmd.Context(), args[0], in)
			if err != nil {
				return err
			}
			return writeSafeJSON(stdout, res.Raw)
		},
	}
	obAuthorize.Flags().StringVar(&oaPlanHash, "expected-plan-hash", "", "Required 71-char plan hash (sha256:...)")
	obAuthorize.Flags().StringVar(&oaAwardDigest, "expected-source-award-digest", "", "Required 71-char source award digest (sha256:...)")
	obAuthorize.Flags().StringVar(&oaAgrRef, "agreement-reference", "", "Optional agreement reference")
	obAuthorize.Flags().StringVar(&oaAgrSHA, "agreement-sha256", "", "Optional agreement SHA-256 digest")
	obAuthorize.Flags().BoolVar(&oaPriorChecked, "prior-payment-checked", false, "Required: confirm prior payment check completed")
	obAuthorize.Flags().StringVar(&oaPriorRes, "prior-payment-result", "", "Required prior payment check outcome")
	obAuthorize.Flags().StringVar(&oaVerRef, "verification-reference", "", "Required verification reference (1-128 chars)")
	obAuthorize.Flags().StringVar(&oaPrevAttempt, "expected-previous-attempt-id", "", "Optional previous transfer attempt UUID")
	obligations.AddCommand(obAuthorize)
	finance.AddCommand(obligations)

	transfers := &cobra.Command{
		Use:   "transfers",
		Short: "Finalize Finance transfer attempts",
	}

	var otpRev int64
	var otpValue string
	var otpStdin bool
	otpCmd := &cobra.Command{
		Use:   "submit-otp ATTEMPT_ID",
		Short: "Submit transient Paystack transfer OTP (original authorizer only)",
		Args:  cobra.ExactArgs(1),
		RunE: func(cmd *cobra.Command, args []string) error {
			if err := requireFlags(cmd, "expected-attempt-revision"); err != nil {
				return err
			}
			hasFlag := cmd.Flags().Changed("otp")
			if hasFlag == otpStdin {
				return commandError{"invalid_arguments", "provide exactly one of --otp-stdin (recommended) or --otp"}
			}
			code := otpValue
			if otpStdin {
				raw, err := io.ReadAll(io.LimitReader(cmd.InOrStdin(), 128))
				if err != nil {
					return commandError{"file_io_error", "failed reading OTP from stdin"}
				}
				code = strings.TrimSpace(string(raw))
				if code == "" {
					return commandError{"invalid_arguments", "OTP read from stdin must be nonblank"}
				}
			}
			apiClient, err := client()
			if err != nil {
				return err
			}
			res, err := apiClient.FinanceTransferSubmitOTP(cmd.Context(), args[0], otpRev, code)
			if err != nil {
				return err
			}
			return writeSafeJSON(stdout, res.Raw)
		},
	}
	otpCmd.Flags().Int64Var(&otpRev, "expected-attempt-revision", 0, "Attempt revision (>= 1). The server checks only that the value is positive and does not compare it with the stored attempt.")
	otpCmd.Flags().StringVar(&otpValue, "otp", "", "Transient OTP code (never persisted by Workstream; prefer --otp-stdin to avoid shell history)")
	otpCmd.Flags().BoolVar(&otpStdin, "otp-stdin", false, "Read transient OTP code from stdin (recommended to keep OTP out of shell history and process argv)")
	transfers.AddCommand(otpCmd)
	finance.AddCommand(transfers)
}
