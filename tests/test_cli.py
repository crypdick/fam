from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from scripts.lib import interactions, person


@pytest.fixture(autouse=True)
def selected_vault(vault_root: Path, monkeypatch):
    monkeypatch.setenv("OBSIDIAN_VAULT_PATH", str(vault_root))


def run(*args: str) -> int:
    from scripts.cli import main

    return main(list(args))


def test_list_show_and_queue(vault_root: Path, capsys):
    assert run("list", "--circle", "passive", "--json") == 0
    assert json.loads(capsys.readouterr().out) == [
        {
            "name": "Carol",
            "circle": "passive",
            "periodic_contact_reminders": True,
            "last_contacted": None,
            "path": "People/@Carol.md",
            "location": None,
            "relationship_tags": [],
            "interaction_preferences": [],
            "important_events": [],
        }
    ]
    assert run("person", "show", "People/@Alice.md") == 0
    assert (
        json.loads(capsys.readouterr().out)["content"]
        == (vault_root / "People/@Alice.md").read_text()
    )
    before = {p: p.read_bytes() for p in vault_root.rglob("*.md")}
    assert run("today", "--on-date", "2026-05-15", "--limit", "1", "--json") == 0
    assert json.loads(capsys.readouterr().out)["contacts"][0]["name"] == "Dan"
    assert {p: p.read_bytes() for p in vault_root.rglob("*.md")} == before


def test_full_list_table_and_json_include_everyone(vault_root: Path, capsys):
    path = vault_root / "People/@Bob.md"
    path.write_text(
        path.read_text().replace(
            "circle: inner", "circle: inner\nperiodic_contact_reminders: false"
        )
    )
    before = {p: p.read_bytes() for p in vault_root.rglob("*.md")}
    assert run("list") == 0
    table = capsys.readouterr().out
    assert "LAST_CONTACTED" in table
    assert "muted" in next(line for line in table.splitlines() if "Bob" in line)
    for name in ("Alice", "Bob", "Carol", "Dan", "Eve"):
        assert name in table
    assert run("list", "--json") == 0
    assert [row["name"] for row in json.loads(capsys.readouterr().out)] == [
        "Alice",
        "Bob",
        "Carol",
        "Dan",
        "Eve",
    ]
    assert {p: p.read_bytes() for p in vault_root.rglob("*.md")} == before


@pytest.mark.parametrize("output", [[], ["--json"]])
def test_today_is_list_today(vault_root: Path, capsys, output):
    options = ["--on-date", "2026-05-15", "--limit", "2", *output]
    assert run("today", *options) == 0
    expected = capsys.readouterr().out
    assert run("list", "--today", *options) == 0
    assert capsys.readouterr().out == expected


def test_empty_list_is_explicit(vault_root: Path, capsys):
    assert run("list", "--circle", "distant") == 0
    assert "No people match" in capsys.readouterr().out
    assert run("list", "--limit", "0", "--json") == 0
    assert json.loads(capsys.readouterr().out) == []


def test_list_sorts_by_score_without_queue_exclusions(vault_root: Path, capsys):
    path = vault_root / "People/@Bob.md"
    path.write_text(
        path.read_text().replace(
            "circle: inner", "circle: inner\nperiodic_contact_reminders: false"
        )
    )
    before = {p: p.read_bytes() for p in vault_root.rglob("*.md")}
    options = ["--sort", "score", "--on-date", "2026-05-15"]
    assert run("list", *options, "--json") == 0
    rows = json.loads(capsys.readouterr().out)
    assert [row["name"] for row in rows] == ["Dan", "Bob", "Alice", "Carol", "Eve"]
    assert rows[1]["periodic_contact_reminders"] is False
    assert [row["score"] for row in rows] == [
        "inf",
        pytest.approx(13 / 7),
        pytest.approx(-7 / 30),
        "-inf",
        "-inf",
    ]
    assert run("list", *options, "--limit", "2", "--json") == 0
    assert [row["name"] for row in json.loads(capsys.readouterr().out)] == ["Dan", "Bob"]
    assert run("list", *options) == 0
    table = capsys.readouterr().out
    assert "SCORE" in table
    assert "1.86" in table
    assert {p: p.read_bytes() for p in vault_root.rglob("*.md")} == before


def test_log_contact_preserves_context_and_requires_explicit_action_completion(vault_root: Path):
    path = vault_root / "People/@Alice.md"
    path.write_text(
        path.read_text().replace(
            "circle: close", "circle: close\nprofession: dev\nnext_action_at: 2026-05-01"
        )
        + "\nKeep this context.\n"
    )
    assert (
        run(
            "person",
            "log-contact",
            "People/@Alice.md",
            "--date",
            "2026-05-15",
            "--description",
            "Lunch",
        )
        == 0
    )
    loaded = person.load(path)
    assert loaded.next_action_at == date(2026, 5, 1)
    assert loaded.extra["profession"] == "dev"
    assert "Keep this context." in loaded.body
    assert interactions.last_contacted(loaded) == date(2026, 5, 15)
    assert "- 2026-05-15 — Lunch" in loaded.body.split("## Other references")[0]
    assert (
        run(
            "person",
            "log-contact",
            "People/@Alice.md",
            "--date",
            "2026-05-15",
            "--description",
            "Lunch",
            "--complete-action",
        )
        == 0
    )
    loaded = person.load(path)
    assert loaded.next_action_at is None
    assert loaded.body.count("- 2026-05-15 — Lunch") == 1
    assert "last_contacted:" not in path.read_text()


@pytest.mark.parametrize("body", ["# Context\nKeep me.", "```md\n## Logged contacts\n```\n"])
def test_logging_creates_missing_section(vault_root: Path, body):
    path = vault_root / "People/@Carol.md"
    path.write_text("---\ncircle: passive\n---\n\n" + body)
    assert (
        run(
            "person",
            "log-contact",
            "People/@Carol.md",
            "--date",
            "2026-05-15",
            "--description",
            "Coffee",
        )
        == 0
    )
    assert interactions.last_contacted(person.load(path)) == date(2026, 5, 15)
    assert body in person.load(path).body


@pytest.mark.parametrize("body", ["## Logged contacts\n\n## Logged contacts\n", "```md\nexample"])
def test_logging_rejects_ambiguous_or_unclosed_sections(vault_root: Path, body):
    path = vault_root / "People/@Carol.md"
    path.write_text("---\ncircle: passive\n---\n\n" + body)
    before = path.read_bytes()
    assert (
        run(
            "person",
            "log-contact",
            "People/@Carol.md",
            "--date",
            "2026-05-15",
            "--description",
            "Coffee",
        )
        == 1
    )
    assert path.read_bytes() == before


def test_update_fields_and_explicit_removal(vault_root: Path):
    path = vault_root / "People/@Alice.md"
    path.write_text(path.read_text().replace("circle: close", "circle: close\nprofession: dev"))
    body = person.load(path).body
    assert (
        run(
            "person",
            "update",
            "People/@Alice.md",
            "--circle",
            "inner",
            "--cadence-days-override",
            "14",
            "--snooze-until",
            "2026-06-01",
            "--next-action-at",
            "2026-06-02",
            "--no-periodic-contact-reminders",
            "--contact-channels-ordered-preference",
            "signal",
            "email",
        )
        == 0
    )
    loaded = person.load(path)
    assert (loaded.circle, loaded.cadence_days_override) == ("inner", 14)
    assert loaded.snooze_until == date(2026, 6, 1)
    assert loaded.next_action_at == date(2026, 6, 2)
    assert loaded.periodic_contact_reminders is False
    assert loaded.contact_channels_ordered_preference == ["signal", "email"]
    assert loaded.extra == {"profession": "dev"}
    assert loaded.body == body
    assert run("person", "update", "People/@Alice.md", "--circle", "orbit") == 0
    assert person.load(path).cadence_days_override == 14
    assert (
        run(
            "person",
            "update",
            "People/@Alice.md",
            "--clear",
            "cadence_days_override",
            "--clear",
            "snooze_until",
            "--clear",
            "next_action_at",
            "--clear",
            "periodic_contact_reminders",
            "--clear",
            "contact_channels_ordered_preference",
        )
        == 0
    )
    loaded = person.load(path)
    assert loaded.cadence_days_override is None
    assert loaded.snooze_until is None
    assert loaded.next_action_at is None
    assert loaded.periodic_contact_reminders is True
    assert loaded.contact_channels_ordered_preference == []


def test_missing_circle_requires_explicit_targeted_repair(vault_root: Path, capsys):
    path = vault_root / "People/@Carol.md"
    path.write_text("---\nprofession: dev\n---\n\n## Logged contacts\n")
    before = path.read_bytes()
    assert run("today", "--json") == 1
    assert "missing required field `circle`" in capsys.readouterr().err
    assert path.read_bytes() == before
    assert run("person", "update", "People/@Carol.md", "--circle", "reference") == 0
    assert person.load(path).circle == "reference"
    assert person.load(path).extra == {"profession": "dev"}
    assert run("validate") == 0


def test_mutations_ignore_other_invalid_notes(vault_root: Path):
    (vault_root / "People/@Invalid.md").write_text("---\ncircle: nonsense\n---\n")
    path = vault_root / "People/@Alice.md"
    invalid_before = (vault_root / "People/@Invalid.md").read_bytes()
    assert run("person", "update", "People/@Alice.md", "--circle", "inner") == 0
    assert (
        run(
            "person",
            "log-contact",
            "People/@Alice.md",
            "--date",
            "2026-05-15",
            "--description",
            "Coffee",
        )
        == 0
    )
    assert person.load(path).circle == "inner"
    assert interactions.last_contacted(person.load(path)) == date(2026, 5, 15)
    assert (vault_root / "People/@Invalid.md").read_bytes() == invalid_before
    assert run("validate") == 1


@pytest.mark.parametrize(
    "args",
    [
        ("person", "update", "People/@Alice.md", "--cadence-days-override", "0"),
        ("person", "update", "People/@Alice.md", "--snooze-until", "20260515"),
        ("person", "update", "People/@Alice.md", "--clear", "circle"),
        (
            "person",
            "log-contact",
            "People/@Alice.md",
            "--date",
            "2026-02-30",
            "--description",
            "Coffee",
        ),
        ("person", "log-contact", "People/@Alice.md", "--description", "Coffee"),
        ("today", "--limit", "-1"),
        ("today", "--circle", "unknown"),
        ("list", "--limit", "-1"),
        ("list", "--all"),
        ("list", "--include-snoozed"),
        ("list", "--on-date", "2026-05-15"),
        ("list", "--sort", "unknown"),
        ("list", "--today", "--sort", "name"),
        ("person", "list"),
        ("tend", "--scan"),
    ],
)
def test_invalid_cli_arguments_do_not_write(vault_root: Path, args):
    before = {p: p.read_bytes() for p in vault_root.rglob("*.md")}
    with pytest.raises(SystemExit) as error:
        run(*args)
    assert error.value.code == 2
    assert {p: p.read_bytes() for p in vault_root.rglob("*.md")} == before


@pytest.mark.parametrize(
    "path", ["../@Escape.md", "/etc/passwd", "fam-circles.md", ".trash/@Alice.md"]
)
def test_person_writes_reject_non_person_paths(vault_root: Path, path):
    before = {p: p.read_bytes() for p in vault_root.rglob("*.md")}
    assert run("person", "update", path, "--circle", "inner") == 1
    assert {p: p.read_bytes() for p in vault_root.rglob("*.md")} == before


@pytest.mark.parametrize(
    "options",
    [[], ["--circle", "inner", "--clear", "snooze_until", "--snooze-until", "2026-06-01"]],
)
def test_update_requires_unambiguous_changes(vault_root: Path, options):
    path = vault_root / "People/@Alice.md"
    before = path.read_bytes()
    assert run("person", "update", "People/@Alice.md", *options) == 1
    assert path.read_bytes() == before


def test_ensure_and_tend_preview(vault_root: Path, capsys):
    (vault_root / "Notes/new.md").write_text("[[@New Person]] and [[@Other Person]]")
    before = {p: p.read_bytes() for p in vault_root.rglob("*.md")}
    assert run("person", "ensure", "New Person", "--dry-run") == 0
    assert json.loads(capsys.readouterr().out)["planned"] == ["@New Person"]
    assert run("tend", "--dry-run") == 0
    assert json.loads(capsys.readouterr().out)["planned"] == ["@New Person", "@Other Person"]
    assert {p: p.read_bytes() for p in vault_root.rglob("*.md")} == before


def test_missing_circles_can_be_repaired_independently(vault_root: Path):
    for name in ("Carol", "Dan"):
        (vault_root / f"People/@{name}.md").write_text("---\nprofession: dev\n---\n")
    dan = vault_root / "People/@Dan.md"
    before = dan.read_bytes()
    assert run("person", "update", "People/@Carol.md", "--circle", "needs-triage") == 0
    assert dan.read_bytes() == before
    assert run("validate") == 1
    assert run("person", "update", "People/@Dan.md", "--circle", "needs-triage") == 0
    assert run("validate") == 0


def test_stale_derived_field_blocks_target_write_without_data_loss(vault_root: Path):
    path = vault_root / "People/@Alice.md"
    path.write_text(
        path.read_text().replace("circle: close", "circle: close\nlast_contacted: 2099-01-01")
    )
    before = path.read_bytes()
    assert run("person", "update", "People/@Alice.md", "--circle", "inner") == 1
    assert path.read_bytes() == before
    assert run("validate") == 1


def test_unconfigured_circle_is_rejected_before_writing(vault_root: Path):
    config = vault_root / "fam-circles.md"
    config.write_text(
        "\n".join(line for line in config.read_text().splitlines() if "distant:" not in line)
    )
    path = vault_root / "People/@Alice.md"
    before = path.read_bytes()
    assert run("person", "update", "People/@Alice.md", "--circle", "distant") == 1
    assert path.read_bytes() == before


def test_person_writes_reject_symlink_escape(vault_root: Path, tmp_path: Path):
    outside = tmp_path / "@Outside.md"
    outside.write_text("---\ncircle: close\n---\n\nPrivate context.")
    (vault_root / "People/@Outside.md").symlink_to(outside)
    before = outside.read_bytes()
    assert run("person", "update", "People/@Outside.md", "--circle", "inner") == 1
    assert (
        run(
            "person",
            "log-contact",
            "People/@Outside.md",
            "--date",
            "2026-05-15",
            "--description",
            "Coffee",
        )
        == 1
    )
    assert outside.read_bytes() == before


def test_contact_date_is_derived_from_latest_not_append_order(vault_root: Path):
    assert (
        run(
            "person",
            "log-contact",
            "People/@Alice.md",
            "--date",
            "2026-04-10",
            "--description",
            "Earlier call",
        )
        == 0
    )
    loaded = person.load(vault_root / "People/@Alice.md")
    assert interactions.last_contacted(loaded) == date(2026, 4, 22)
    assert "- 2026-04-10 — Earlier call" in loaded.body


def test_failed_circle_repair_reports_proposed_value_without_writing(vault_root: Path, capsys):
    config = vault_root / "fam-circles.md"
    config.write_text(
        "\n".join(line for line in config.read_text().splitlines() if "distant:" not in line)
    )
    path = vault_root / "People/@Carol.md"
    path.write_text("---\nprofession: dev\n---\n")
    before = path.read_bytes()
    assert run("person", "update", "People/@Carol.md", "--circle", "distant") == 1
    assert "circle 'distant' is not configured" in capsys.readouterr().err
    assert path.read_bytes() == before
