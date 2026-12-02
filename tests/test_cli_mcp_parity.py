"""Check the public CLI and MCP contracts against each other."""

from __future__ import annotations

import argparse
import asyncio
import json
import shlex
import shutil
from datetime import date
from pathlib import Path

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from scripts.cli import build_parser, main
from scripts.fam_mcp import create_server
from scripts.lib import vault

OPERATIONS = {
    ("list",): "list_people",
    ("today",): "today",
    ("events",): "events",
    ("validate",): "validate",
    ("tend",): "tend",
    ("person", "ensure"): "ensure_person",
    ("person", "show"): "read_person",
    ("person", "log-contact"): "log_contact",
    ("person", "update"): "update_person",
}
ARGUMENT_NAMES = {
    "all": "include_below_threshold",
    "date": "on_date",
    "interaction": "interaction_preference",
    "name": "person_name",
    "sort": "sort_by",
    "tag": "relationship_tag",
}
ALICE = "People/@Alice.md"
SCORING_DATE = "--on-date 2026-05-15"
FILTERS = "--circle close --location francisco --tag friend --interaction call --limit 1"


def command_parsers(parser: argparse.ArgumentParser, path: tuple[str, ...] = ()):
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for name, child in action.choices.items():
                yield from command_parsers(child, (*path, name))
            return
    yield path, parser


def operation_arguments(parser: argparse.ArgumentParser, command: tuple[str, ...]):
    # Exclude presentation and queue switches used only in `list --today`.
    ignored = {"help", "json", "today"}
    if command == ("list",):
        ignored.update({"all", "include_snoozed"})
    return {
        ARGUMENT_NAMES.get(action.dest, action.dest): action
        for action in parser._actions
        if action.dest not in ignored
    }


def test_cli_and_mcp_expose_same_operations_and_arguments():
    parsers = dict(command_parsers(build_parser()))
    # Server startup configures transport; it is not a vault operation.
    assert set(parsers) - {("mcp",)} == set(OPERATIONS)

    async def check():
        async with Client(create_server()) as client:
            tools = {tool.name: tool for tool in await client.list_tools()}
            assert set(tools) == set(OPERATIONS.values())
            for command, name in OPERATIONS.items():
                schema = tools[name].input_schema
                arguments = operation_arguments(parsers[command], command)
                assert set(arguments) == set(schema["properties"]), command
                assert {key for key, action in arguments.items() if action.required} == set(
                    schema.get("required", [])
                ), command
                for key, action in arguments.items():
                    prop = schema["properties"][key]
                    if action.choices is not None:
                        choice_schema = prop.get("anyOf", [prop])[0]
                        choice_schema = choice_schema.get("items", choice_schema)
                        assert set(action.choices) == set(choice_schema["enum"]), (command, key)
                    if action.required:
                        continue
                    default = action.default
                    # Different sentinels for the same behavior.
                    if key == "sort_by" and default is None:
                        default = "name"
                    if key == "clear" and default == []:
                        default = None
                    assert default == prop.get("default"), (command, key)

    asyncio.run(check())


@pytest.fixture
def parity_vaults(vault_root: Path, tmp_path: Path, monkeypatch) -> tuple[Path, Path]:
    alice = vault_root / ALICE
    alice.write_text(
        alice.read_text().replace(
            "circle: close",
            "circle: close\nlocation: San Francisco\nrelationship_tags: [friend]\n"
            "interaction_preferences: [call]\nnext_action_at: 2026-05-16\n"
            "snooze_until: 2026-05-17\nimportant_events:\n"
            '  - {name: Birthday, date: "05-20", remind_days_before: 2}',
        )
    )
    (vault_root / "Notes/prospect.md").write_text("[[@New Person]]")

    def create_from_template(*, template: Path, file: Path, vault_root: Path) -> int:
        assert template == Path("Templates/person_template.md")
        (vault_root / file).write_text("---\ncircle: needs-triage\n---\n")
        return 1

    monkeypatch.setattr(vault, "create_from_template", create_from_template)
    return vault_root, shutil.copytree(vault_root, tmp_path / "mcp-vault")


def snapshot(root: Path) -> dict[Path, bytes]:
    return {path.relative_to(root): path.read_bytes() for path in root.rglob("*.md")}


@pytest.mark.parametrize(
    "invocation",
    [
        f"list --json --sort score {SCORING_DATE} {FILTERS}",
        f"today --json {SCORING_DATE} --all --include-snoozed {FILTERS}",
        f"events --json {SCORING_DATE} --days 3 --include-snoozed --limit 1",
        "validate --json",
        "tend",
        "tend --dry-run",
        "person ensure 'New Person'",
        "person ensure 'New Person' --dry-run",
        f"person show {ALICE}",
        f"person log-contact {ALICE} --date 2026-05-15 --description Coffee --complete-action",
        f"person update {ALICE} --circle inner --cadence-days-override 14 "
        "--snooze-until 2026-05-18 --next-action-at 2026-05-15 --no-periodic-contact-reminders "
        "--contact-channels-ordered-preference signal --location Oakland "
        "--relationship-tags friend --interaction-preferences in_person --important-events "
        """'[{"name":"Birthday","date":"05-20"}]'""",
        f"person update {ALICE} --clear location --clear snooze_until --clear relationship_tags "
        "--clear interaction_preferences --clear contact_channels_ordered_preference",
    ],
)
def test_cli_and_mcp_return_same_results_and_write_same_notes(
    invocation, parity_vaults, monkeypatch, capsys
):
    cli_vault, mcp_vault = parity_vaults
    argv = shlex.split(invocation)
    parser = build_parser()
    parsed = parser.parse_args(argv)
    command = tuple(argv[:2] if parsed.command == "person" else argv[:1])
    arguments = operation_arguments(dict(command_parsers(parser))[command], command)
    # Translate CLI spellings to MCP names, leaving omitted defaults to MCP.
    payload = {
        name: value.isoformat() if isinstance(value, date) else value
        for name, action in arguments.items()
        if (value := getattr(parsed, action.dest)) != action.default or action.required
    }

    monkeypatch.setenv("OBSIDIAN_VAULT_PATH", str(cli_vault))
    assert main(argv) == 0
    expected = json.loads(capsys.readouterr().out)
    if command == ("today",):
        assert main(["list", "--today", "--sort", "score", *argv[1:]]) == 0
        assert json.loads(capsys.readouterr().out) == expected

    monkeypatch.setenv("OBSIDIAN_VAULT_PATH", str(mcp_vault))

    async def check():
        async with Client(create_server()) as client:
            assert (await client.call_tool(OPERATIONS[command], payload)).data == expected

    asyncio.run(check())
    assert snapshot(cli_vault) == snapshot(mcp_vault)


@pytest.mark.parametrize(
    ("flags", "arguments", "message"),
    [
        ("--date 20260515", {"on_date": "20260515"}, "expected YYYY-MM-DD date"),
        (
            "--date 2026-05-15T00:00:00",
            {"on_date": "2026-05-15T00:00:00"},
            "expected YYYY-MM-DD date",
        ),
        ("--date 0", {"on_date": 0}, "expected YYYY-MM-DD date"),
        (
            "--date 2026-05-15 --complete-action=true",
            {"on_date": "2026-05-15", "complete_action": "true"},
            "valid boolean",
        ),
    ],
)
def test_log_contact_rejects_invalid_arguments_without_writing(
    vault_root, monkeypatch, flags, arguments, message
):
    monkeypatch.setenv("OBSIDIAN_VAULT_PATH", str(vault_root))
    before = snapshot(vault_root)
    with pytest.raises(SystemExit) as error:
        main(["person", "log-contact", ALICE, "--description", "Hi", *shlex.split(flags)])
    assert error.value.code == 2

    async def check():
        async with Client(create_server()) as client:
            with pytest.raises(ToolError, match=message):
                await client.call_tool(
                    "log_contact", {"path": ALICE, "description": "Hi", **arguments}
                )

    asyncio.run(check())
    assert snapshot(vault_root) == before
