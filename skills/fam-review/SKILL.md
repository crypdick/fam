---
name: fam-review
description: Review relationships with the user and save their choices as next steps, cadence changes, or reminders.
---

# FAM relationship review

Help the user choose whom to prioritize, keep casual, defer, or stop pursuing, without pressure to maintain everyone. Follow [fam](../fam/SKILL.md) for evidence, identity, note operations, and reminder rules. Use [fam-garden](../fam-garden/SKILL.md) for unattended preparation.

## Select and discuss

Ground suggestions in current person notes, configured tracker and review history, and separately authorized sources. Flag uncertain identities or meeting context.

Use due contacts alongside unresolved prospects and older connections, even when the due queue has entries. Respect snoozes, muted reminders, boundaries, deferrals, and bandwidth. Use JSON/MCP queue rows; omit `meets_threshold: false` unless fallback suggestions are requested. Score sign alone does not establish eligibility. Vary selection using review history. Leave unanswered questions pending until their configured revisit time unless urgent.

Before suggesting a catch-up from inventory, past reviews or pending leads, check the current person note. Skip routine nudges when `periodic_contact_reminders` is false, even for high scores. Keep explicit plans and event reminders separate.

## Save outcomes

Apply clear decisions, agreed plans, promised follow-ups, and supported important dates without extra approval. Preserve concrete context and set action dates supported by the plan; leave unclear circle intent in `needs-triage`. Suggested outreach is not completed contact and does not authorize sending messages or invitations.

Keep contact history and reminder fields in person notes; link from any tracker. Save answers and unresolved questions in configured tracker or notes. In configured review state, record whom the user saw and what they answered or deferred. Summarize saved updates.
