"""Person notes: discovery, frontmatter schema, roundtrip.

A "person" is any markdown file whose basename starts with `@` anywhere
in the vault. Frontmatter has a `fam`-namespace plus arbitrary user
fields, which pass through untouched.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Literal, get_args

import frontmatter
import yaml

from . import vault as vault_mod

Circle = Literal["reference", "passive", "needs-triage", "inner", "close", "orbit", "distant"]
CIRCLES: tuple[str, ...] = get_args(Circle)


class PersonSchemaError(RuntimeError):
    """Raised when a person note's frontmatter violates the schema."""


@dataclass
class Person:
    path: Path
    name: str
    circle: str
    body: str
    cadence_days_override: int | None = None
    snooze_until: date | None = None
    next_action_at: date | None = None
    contact_channels_ordered_preference: list[str] = field(default_factory=list)
    periodic_contact_reminders: bool = True
    location: str | None = None
    relationship_tags: list[str] = field(default_factory=list)
    interaction_preferences: list[str] = field(default_factory=list)
    important_events: list[dict[str, Any]] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)


def discover(vault_root: Path) -> list[Path]:
    """All `@*.md` files under vault_root."""
    return sorted(p for p in vault_mod.iter_files(vault_root, "@*.md") if p.is_file())


def parse_iso_date(value: object) -> date:
    """Accept only a calendar date spelled YYYY-MM-DD."""
    if isinstance(value, str):
        try:
            parsed = date.fromisoformat(value)
            if parsed.isoformat() == value:
                return parsed
        except ValueError:
            pass
    raise ValueError("expected YYYY-MM-DD date")


def _coerce_date(value: Any, file: Path, field_name: str) -> date | None:
    if value is None:
        return None
    if type(value) is date:
        return value
    try:
        return parse_iso_date(value)
    except ValueError as error:
        raise PersonSchemaError(
            f"{file}: `{field_name}` must be ISO date, got {value!r}"
        ) from error


def _string_list(value: Any, path: Path, field_name: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise PersonSchemaError(f"{path}: `{field_name}` must be a list of strings")
    return value


def _important_events(value: Any, path: Path) -> list[dict[str, Any]]:
    error = (
        f"{path}: `important_events` must be a list of events with name, date, "
        "and optional remind_days_before"
    )
    if not isinstance(value, list):
        raise PersonSchemaError(error)
    result = []
    for event in value:
        if not isinstance(event, dict) or not {"name", "date"} <= event.keys():
            raise PersonSchemaError(error)
        if event.keys() - {"name", "date", "remind_days_before"}:
            raise PersonSchemaError(error + "; unknown event field")
        name = event["name"]
        if not isinstance(name, str) or not name.strip() or any(c in name for c in "\r\n\x00"):
            raise PersonSchemaError(error + "; name must be a nonempty single line")
        raw_date = event["date"]
        value_date = raw_date.isoformat() if type(raw_date) is date else raw_date
        try:
            if not isinstance(value_date, str):
                raise ValueError
            parsed = date.fromisoformat(
                "2000-" + value_date if len(value_date) == 5 else value_date
            )
            if value_date not in {parsed.isoformat(), parsed.strftime("%m-%d")}:
                raise ValueError
        except ValueError as exc:
            raise PersonSchemaError(
                error + "; date must be YYYY-MM-DD (one-off) or MM-DD (annual)"
            ) from exc
        lead = event.get("remind_days_before", 7)
        if type(lead) is not int or not 0 <= lead <= 366:
            raise PersonSchemaError(error + "; remind_days_before must be an integer from 0 to 366")
        normalized = {"name": name.strip(), "date": value_date, "remind_days_before": lead}
        if normalized in result:
            raise PersonSchemaError(error + "; duplicate event")
        result.append(normalized)
    return result


def _read_post(path: Path) -> frontmatter.Post:
    try:
        return frontmatter.loads(vault_mod.read_text(path, encoding="utf-8"))
    except yaml.YAMLError as e:
        raise PersonSchemaError(f"{path}: malformed YAML frontmatter: {e}") from e


def load(path: Path, *, default_missing_circle: bool = False) -> Person:
    post = _read_post(path)
    if default_missing_circle and "circle" not in post.metadata:
        post.metadata["circle"] = "reference"
    return _load_post(path, post)


def with_updates(path: Path, updates: dict[str, Any]) -> Person:
    """Validate proposed frontmatter before writing; None removes a field."""
    post = _read_post(path)
    for key, value in updates.items():
        if value is None:
            post.metadata.pop(key, None)
        else:
            post.metadata[key] = value
    return _load_post(path, post)


def _load_post(path: Path, post: frontmatter.Post) -> Person:
    fm = dict(post.metadata)
    if "last_contacted" in fm:
        raise PersonSchemaError(
            f"{path}: `last_contacted` is derived from Logged contacts; "
            "remove the frontmatter field after checking the contact history"
        )
    name = path.stem.lstrip("@")
    circle = fm.pop("circle", None)
    if circle is None:
        raise PersonSchemaError(f"{path}: missing required field `circle`")
    if not isinstance(circle, str) or circle not in CIRCLES:
        raise PersonSchemaError(f"{path}: unknown circle {circle!r}; valid: {', '.join(CIRCLES)}")
    cadence_override = fm.pop("cadence_days_override", None)
    if cadence_override is not None:
        if type(cadence_override) is not int or cadence_override <= 0:
            raise PersonSchemaError(f"{path}: `cadence_days_override` must be int > 0")
    snooze = _coerce_date(fm.pop("snooze_until", None), path, "snooze_until")
    next_action = _coerce_date(fm.pop("next_action_at", None), path, "next_action_at")
    channels = _string_list(
        fm.pop("contact_channels_ordered_preference", []),
        path,
        "contact_channels_ordered_preference",
    )
    location = fm.pop("location", None)
    if location is not None and not isinstance(location, str):
        raise PersonSchemaError(f"{path}: `location` must be a string")
    tags = _string_list(fm.pop("relationship_tags", []), path, "relationship_tags")
    preferences = _string_list(
        fm.pop("interaction_preferences", []), path, "interaction_preferences"
    )
    events = _important_events(fm.pop("important_events", []), path)
    pcr_raw = fm.pop("periodic_contact_reminders", True)
    if not isinstance(pcr_raw, bool):
        raise PersonSchemaError(
            f"{path}: `periodic_contact_reminders` must be a boolean, got {pcr_raw!r}"
        )
    # Reject fam-namespace typos: anything starting with `fam_` or matching a
    # known prefix the user might have miswritten.
    for k in fm:
        if not isinstance(k, str):
            raise PersonSchemaError(f"{path}: frontmatter field names must be strings")
        if k.startswith("fam_") or k in {"cadence_days", "snooze", "next_action"}:
            raise PersonSchemaError(f"{path}: unknown fam-namespace field `{k}`")
    return Person(
        path=path,
        name=name,
        circle=circle,
        body=post.content,
        cadence_days_override=cadence_override,
        snooze_until=snooze,
        next_action_at=next_action,
        contact_channels_ordered_preference=channels,
        periodic_contact_reminders=pcr_raw,
        location=location,
        relationship_tags=tags,
        interaction_preferences=preferences,
        important_events=events,
        extra=fm,
    )


def write(person: Person) -> None:
    """Persist person back to disk preserving extra fields."""
    fm: dict[str, Any] = {"circle": person.circle}
    if person.cadence_days_override is not None:
        fm["cadence_days_override"] = person.cadence_days_override
    if person.snooze_until is not None:
        fm["snooze_until"] = person.snooze_until
    if person.next_action_at is not None:
        fm["next_action_at"] = person.next_action_at
    if person.contact_channels_ordered_preference:
        fm["contact_channels_ordered_preference"] = person.contact_channels_ordered_preference
    if not person.periodic_contact_reminders:
        fm["periodic_contact_reminders"] = False
    if person.location is not None:
        fm["location"] = person.location
    if person.relationship_tags:
        fm["relationship_tags"] = person.relationship_tags
    if person.interaction_preferences:
        fm["interaction_preferences"] = person.interaction_preferences
    if person.important_events:
        fm["important_events"] = person.important_events
    fm.update(person.extra)
    post = frontmatter.Post(person.body, **fm)
    person.path.write_text(frontmatter.dumps(post), encoding="utf-8")
