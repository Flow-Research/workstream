# Workstream Protocol And Implementation

Workstream is governed contribution infrastructure. It is not a shared protocol
today. This document describes the lifecycle rules Workstream enforces, the
software that enforces them, and what it would take to formalize those rules as
a shared protocol that other systems could implement.

People and AI agents can perform work through Garden or other clients while
following the same rules for assignments, evidence, verification, review,
revision, acceptance, and contribution records.

## Lifecycle Rules

The rules describe valid lifecycle actions, their authorization and
evidence requirements, and the records they produce. The core contracts cover
versioned project rules, tasks, immutable submissions, checks, authorized
Reviews, revisions, FinalAcceptance, and ContributionRecords.

These rules describe what makes work and its records valid; an API exposes
them to clients. Supporting several API clients does not make the rules a shared
protocol, because every client still relies on the same Workstream software.

## Software Implementation

The current Workstream software enforces those contracts, checks permissions,
stores evidence, and records lifecycle outcomes. It remains the canonical
authority for the work it manages. Garden and other clients cannot bypass its
authorization or write contribution truth directly.

Workstream also evaluates contribution policy into conditional compensation
awards. Fulfillment tracking and payment-provider transfers through the
established adapter boundary are Planned, not live; see
[Current v0.1 Status](roadmap_status.md). Acceptance alone does not release
payment.
This description does not change award eligibility, finance authority, or
receipt ownership, and does not make a payment provider part of the core
lifecycle rules.

## Future Direction: A Shared Protocol

A shared protocol for governed work is a direction for Workstream, not a
description of it today. The existing canonical specifications and lifecycle
implementation would provide its starting contracts. There is no released
standalone interoperability standard, no independent conforming implementation,
and no conformance suite.

Formalization requires a versioned specification identifying normative
contracts, mandatory invariants, extension boundaries, compatibility rules,
and executable conformance tests. These should be derived from the validated
v0.1 lifecycle. Formalizing them must not expand the current implementation
into federation, consensus, blockchain settlement, or automated routing.

The current [architecture lockdown](architecture_lockdown.md),
[glossary](glossary.md), and [capability ledger](roadmap_status.md) remain
authoritative for implementation scope, stored names, and delivered behavior.
