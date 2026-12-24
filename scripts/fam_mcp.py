"""Thin MCP adapter over fam's shared operations."""

from __future__ import annotations

from dataclasses import asdict
from datetime import date
from pathlib import Path
from typing import Annotated, Any, Literal

from fastmcp import FastMCP
from fastmcp.server.auth.providers.jwt import StaticTokenVerifier
from pydantic import BeforeValidator, Field, StrictBool
from starlette.requests import Request
from starlette.responses import PlainTextResponse

from scripts import fam_events, fam_tend, fam_today
from scripts.lib import people, validate, vault
from scripts.lib.people import OptionalField
from scripts.lib.person import Circle, parse_iso_date

IsoDate = Annotated[date, BeforeValidator(parse_iso_date)]
Limit = Annotated[int, Field(ge=0, strict=True)]
Cadence = Annotated[int, Field(gt=0, strict=True)]


def create_server(*, token: str | None = None) -> FastMCP:
    auth = StaticTokenVerifier(tokens={token: {"client_id": "fam"}}) if token else None
    server = FastMCP(
        "fam",
        instructions=(
            "Personal CRM backed by Obsidian Markdown. Contact dates derive only from "
            "Logged contacts. Log contacts only from user reports or evidence of an actual "
            "interaction, never from mentions. Resolve identity and explicit contact date "
            "before logging. Use exact paths from list_people or today for person operations. "
            "Use update_person for fam fields; file tools for free-form relationship context. "
            "today is read-only; assign missing or unclassified people to needs-triage "
            "with update_person rather than guessing a substantive circle."
        ),
        auth=auth,
        mask_error_details=False,
    )
    read_only = {"readOnlyHint": True, "openWorldHint": False}
    mutating = {
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    }

    @server.tool(annotations=read_only)
    def today(
        on_date: IsoDate | None = None,
        include_below_threshold: StrictBool = False,
        circle: Circle | None = None,
        include_snoozed: StrictBool = False,
        limit: Limit | None = None,
        location: str | None = None,
        relationship_tag: str | None = None,
        interaction_preference: str | None = None,
    ) -> dict[str, Any]:
        """Rank who to contact without writes. on_date defaults to server-local date.

        Returns {contacts: [...], actions: [...], triage: [...], events: [...]}. The actions
        list contains manual actions for non-triage people; triage contains people awaiting
        relationship classification. Contact cadence exclusions apply only to contacts;
        explicit events also work in inactive circles and with cadence muted.
        Events appear from their advance-notice date through event day, sorted by date.
        include_snoozed includes snoozed entries in every list. Metadata filters apply
        to every list; limit caps each independently. include_below_threshold affects
        contacts only. If no contact meets its threshold, suggests up to 10 eligible
        people by default; limit overrides that count. Contact rows include
        meets_threshold; false identifies suggestions, regardless of score sign.
        """
        return fam_today.queues(
            today=on_date or date.today(),
            include_below_threshold=include_below_threshold,
            circle=circle,
            include_snoozed=include_snoozed,
            limit=limit,
            location=location,
            relationship_tag=relationship_tag,
            interaction_preference=interaction_preference,
        )

    @server.tool(annotations=read_only)
    def events(
        on_date: IsoDate | None = None,
        days: Limit = 0,
        include_snoozed: StrictBool = False,
        limit: Limit | None = None,
    ) -> list[dict[str, Any]]:
        """Important events in reminder windows, including passive and muted contacts.

        days looks ahead for windows starting by on_date + days. Defaults to today.
        Snoozes apply unless include_snoozed; rows sort by occurrence date.
        """
        return fam_events.upcoming(
            today=on_date or date.today(),
            days=days,
            include_snoozed=include_snoozed,
            limit=limit,
        )

    @server.tool(name="validate", annotations=read_only)
    def validate_vault() -> dict[str, Any]:
        """Validate configuration, all person frontmatter and contact bullets; no writes."""
        return asdict(validate.preflight(vault.get_vault_root()))

    @server.tool(annotations=mutating)
    def tend(dry_run: StrictBool = False) -> dict[str, Any]:
        """Bulk creation from unresolved @ links.

        Preview with dry_run first. Does not infer contacts or edit existing notes.
        Inspect failed for partial creation failures.
        """
        return asdict(fam_tend.tend(dry_run=dry_run))

    @server.tool(annotations=mutating)
    def ensure_person(person_name: str, dry_run: StrictBool = False) -> dict[str, Any]:
        """Create one named person using configured backend if missing; never scan mentions.

        dry_run previews creation. Inspect failed even when other fields indicate success.
        """
        return asdict(fam_tend.tend(person_name=person_name, dry_run=dry_run))

    @server.tool(annotations=read_only)
    def list_people(
        circle: Circle | None = None,
        location: str | None = None,
        relationship_tag: str | None = None,
        interaction_preference: str | None = None,
        limit: Limit | None = None,
        sort_by: Literal["name", "score"] = "name",
        on_date: IsoDate | None = None,
    ) -> list[dict[str, Any]]:
        """List people, including inactive circles, snoozes and muted reminders.

        Location matches a casefolded substring; tag and mode match whole list entries.
        Filters combine before limit. Returns contact dates, metadata and exact paths.
        A score is not a nudge: skip routine catch-ups if periodic_contact_reminders is false.
        sort_by defaults to name; score sorts highest first, then oldest contact date.
        Score sorting adds JSON-safe scores, with inactive/snoozed people at -inf.
        on_date requires sort_by=score and defaults to the server-local date.
        """
        return people.list_people(
            circle,
            location=location,
            relationship_tag=relationship_tag,
            interaction_preference=interaction_preference,
            limit=limit,
            sort_by=sort_by,
            on_date=on_date,
        )

    @server.tool(annotations=read_only)
    def read_person(path: str) -> dict[str, Any]:
        """Read original Markdown and contact date for an exact discovered person path."""
        return people.read_person(path)

    @server.tool(annotations=mutating)
    def log_contact(
        path: str, on_date: IsoDate, description: str, complete_action: StrictBool = False
    ) -> dict[str, Any]:
        """Log one evidenced interaction with explicit date and single-line description.

        Exact date/description retries do not duplicate bullets. complete_action explicitly
        clears next_action_at; otherwise it stays unchanged. Returns added and person summary.
        """
        return people.log_contact(path, on_date, description, complete_action=complete_action)

    @server.tool(annotations={**mutating, "destructiveHint": True})
    def update_person(
        path: str,
        circle: Circle | None = None,
        cadence_days_override: Cadence | None = None,
        snooze_until: IsoDate | None = None,
        next_action_at: IsoDate | None = None,
        periodic_contact_reminders: StrictBool | None = None,
        contact_channels_ordered_preference: list[str] | None = None,
        location: str | None = None,
        relationship_tags: list[str] | None = None,
        interaction_preferences: list[str] | None = None,
        important_events: list[dict[str, Any]] | None = None,
        clear: list[OptionalField] | None = None,
    ) -> dict[str, Any]:
        """Set fam fields, or remove optional fields named in clear. Other content survives.

        Omitted/null parameters leave fields unchanged. Set and clear cannot overlap.
        Set periodic_contact_reminders=false to mute routine catch-ups until set true.
        One-off actions and events are unaffected.
        Circle changes preserve cadence override. Explicit circle can repair a missing one.
        important_events replaces the full list: each event has name, date (MM-DD annual,
        YYYY-MM-DD one-off), and optional remind_days_before (0..366, default 7).
        Read existing events before replacing; clear important_events removes the list.
        """
        changes = {
            "circle": circle,
            "cadence_days_override": cadence_days_override,
            "snooze_until": snooze_until,
            "next_action_at": next_action_at,
            "periodic_contact_reminders": periodic_contact_reminders,
            "contact_channels_ordered_preference": contact_channels_ordered_preference,
            "location": location,
            "relationship_tags": relationship_tags,
            "interaction_preferences": interaction_preferences,
            "important_events": important_events,
        }
        return people.update_person(
            path, {k: v for k, v in changes.items() if v is not None}, clear
        )

    @server.custom_route("/healthz", methods=["GET"])
    async def health(request: Request) -> PlainTextResponse:
        return PlainTextResponse("ok")

    return server


def serve(
    *, transport: Literal["stdio", "http"], host: str, port: int, token_file: str | None
) -> None:
    token = None
    if transport == "http":
        if not token_file:
            raise ValueError("HTTP transport requires --token-file or FAM_MCP_TOKEN_FILE")
        token = Path(token_file).read_text().strip()
        if not token:
            raise ValueError("MCP token file is empty")
    server = create_server(token=token)
    if transport == "http":
        server.run(transport="http", host=host, port=port)
    else:
        server.run(transport="stdio")
