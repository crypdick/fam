from __future__ import annotations

import asyncio
from datetime import date
from pathlib import Path

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from scripts.fam_mcp import create_server


def test_mcp_queue_validation_and_person_reads(vault_root: Path, monkeypatch):
    monkeypatch.setenv("OBSIDIAN_VAULT_PATH", str(vault_root))

    async def check():
        async with Client(create_server()) as client:
            tools = {tool.name: tool for tool in await client.list_tools()}
            assert set(tools) == {
                "today",
                "events",
                "validate",
                "tend",
                "list_people",
                "read_person",
                "ensure_person",
                "log_contact",
                "update_person",
            }
            assert tools["today"].annotations is not None
            assert tools["tend"].annotations is not None
            assert tools["read_person"].annotations is not None
            assert tools["today"].annotations.read_only_hint is True
            assert tools["tend"].annotations.read_only_hint is False
            assert tools["read_person"].annotations.read_only_hint is True
            report = await client.call_tool("validate", {})
            assert report.data == {"ok": True, "errors": []}
            queue = await client.call_tool("today", {"on_date": "2026-05-15", "limit": 1})
            assert queue.data["events"] == []
            assert queue.data["actions"] == []
            assert queue.data["triage"] == []
            assert queue.data["contacts"] == [
                {
                    "name": "Dan",
                    "circle": "orbit",
                    "last_contacted": None,
                    "days": None,
                    "days_overdue": None,
                    "score": "inf",
                    "meets_threshold": True,
                    "path": "People/@Dan.md",
                    "snoozed": False,
                    "location": None,
                    "relationship_tags": [],
                    "interaction_preferences": [],
                }
            ]
            people = await client.call_tool("list_people", {"circle": "passive"})
            assert people.data == [
                {
                    "name": "Carol",
                    "circle": "passive",
                    "periodic_contact_reminders": True,
                    "path": "People/@Carol.md",
                    "last_contacted": None,
                    "location": None,
                    "relationship_tags": [],
                    "interaction_preferences": [],
                    "important_events": [],
                }
            ]
            note = await client.call_tool("read_person", {"path": "People/@Alice.md"})
            assert note.data["content"] == (vault_root / "People/@Alice.md").read_text()
            assert note.data["last_contacted"] == "2026-04-22"
            for path in ("../outside.md", "/etc/passwd", "fam-circles.md"):
                with pytest.raises(ToolError, match="person note"):
                    await client.call_tool("read_person", {"path": path})
            for arguments in ({"limit": -1}, {"circle": "unknown"}, {"on_date": "tomorrow"}):
                with pytest.raises(ToolError):
                    await client.call_tool("today", arguments)

    asyncio.run(check())


def test_mcp_queue_falls_back_below_threshold(vault_root: Path, monkeypatch):
    monkeypatch.setenv("OBSIDIAN_VAULT_PATH", str(vault_root))

    async def check():
        async with Client(create_server()) as client:
            queue = await client.call_tool("today", {"on_date": "2026-05-15", "circle": "close"})
            assert [row["name"] for row in queue.data["contacts"]] == ["Alice"]
            assert queue.data["contacts"][0]["score"] == pytest.approx(-7 / 30)
            assert queue.data["contacts"][0]["days_overdue"] == -7
            assert queue.data["contacts"][0]["meets_threshold"] is False

    asyncio.run(check())


def test_mcp_editable_fields_match_shared_operations():
    from scripts.lib import people, person

    async def check():
        async with Client(create_server()) as client:
            tools = {tool.name: tool for tool in await client.list_tools()}
            update = tools["update_person"].input_schema["properties"]
            assert set(update) - {"path", "clear"} == set(people.EDITABLE_FIELDS)
            assert set(update["clear"]["anyOf"][0]["items"]["enum"]) == set(people.OPTIONAL_FIELDS)
            for name in ("today", "list_people", "update_person"):
                circle = tools[name].input_schema["properties"]["circle"]
                assert set(circle["anyOf"][0]["enum"]) == set(person.CIRCLES)

    asyncio.run(check())


def test_mcp_today_accepts_needs_triage_circle(vault_root: Path, monkeypatch):
    monkeypatch.setenv("OBSIDIAN_VAULT_PATH", str(vault_root))
    (vault_root / "People/@Unclassified.md").write_text(
        "---\ncircle: needs-triage\n---\n\n## Logged contacts\n"
    )

    async def check():
        async with Client(create_server()) as client:
            queue = await client.call_tool(
                "today", {"on_date": "2026-05-15", "circle": "needs-triage"}
            )
            assert queue.data["contacts"] == []
            assert queue.data["actions"] == []
            assert [row["path"] for row in queue.data["triage"]] == [
                "People/@Unclassified.md"
            ]

    asyncio.run(check())


def test_mcp_today_keeps_passive_actions_separate(vault_root: Path, monkeypatch):
    monkeypatch.setenv("OBSIDIAN_VAULT_PATH", str(vault_root))
    (vault_root / "People/@Passive Action.md").write_text(
        "---\ncircle: passive\nnext_action_at: 2026-05-15\n---\n\n## Logged contacts\n"
    )
    (vault_root / "People/@Reference Action.md").write_text(
        "---\ncircle: reference\nnext_action_at: 2026-05-14\n---\n\n## Logged contacts\n"
    )

    async def check():
        async with Client(create_server()) as client:
            result = await client.call_tool("today", {"on_date": "2026-05-15"})
            assert [row["name"] for row in result.data["actions"]] == [
                "Reference Action", "Passive Action"
            ]
            assert all(row["name"] != "Passive Action" for row in result.data["contacts"])
            filtered = await client.call_tool(
                "today", {"on_date": "2026-05-15", "circle": "passive"}
            )
            assert [row["name"] for row in filtered.data["actions"]] == ["Passive Action"]
            assert filtered.data["contacts"] == []

    asyncio.run(check())


def test_mcp_tend_previews_without_writing(vault_root: Path, monkeypatch):
    monkeypatch.setenv("OBSIDIAN_VAULT_PATH", str(vault_root))
    before = {p: p.read_bytes() for p in vault_root.rglob("*.md")}

    async def check():
        async with Client(create_server()) as client:
            result = await client.call_tool(
                "ensure_person", {"person_name": "New Person", "dry_run": True}
            )
            assert result.data == {
                "created": [],
                "retried": [],
                "failed": [],
                "planned": ["@New Person"],
            }
            result = await client.call_tool("tend", {"dry_run": True})
            assert result.data == {"created": [], "retried": [], "failed": [], "planned": []}

    asyncio.run(check())
    assert {p: p.read_bytes() for p in vault_root.rglob("*.md")} == before


def test_mcp_validation_reports_invalid_vault_and_stops_queue(vault_root: Path, monkeypatch):
    monkeypatch.setenv("OBSIDIAN_VAULT_PATH", str(vault_root))
    invalid = vault_root / "People/@Invalid.md"
    invalid.write_text("---\ncircle: nonexistent\n---\n")

    async def check():
        async with Client(create_server()) as client:
            report = await client.call_tool("validate", {})
            assert report.data["ok"] is False
            assert "unknown circle" in report.data["errors"][0]
            with pytest.raises(ToolError, match="preflight failed"):
                await client.call_tool("today", {})

    asyncio.run(check())


def test_mcp_person_reads_reject_symlink_escape(vault_root: Path, tmp_path: Path, monkeypatch):
    monkeypatch.setenv("OBSIDIAN_VAULT_PATH", str(vault_root))
    outside = tmp_path / "@Outside.md"
    outside.write_text("---\ncircle: passive\n---\nprivate")
    (vault_root / "People/@Outside.md").symlink_to(outside)

    async def check():
        async with Client(create_server()) as client:
            with pytest.raises(ToolError, match="person note"):
                await client.call_tool("read_person", {"path": "People/@Outside.md"})
            people = await client.call_tool("list_people", {})
            assert not any(row["name"] == "Outside" for row in people.data)
            await client.call_tool("today", {})

    asyncio.run(check())


def test_http_requires_auth_and_serves_real_mcp(vault_root: Path, tmp_path: Path, monkeypatch):
    import socket
    import subprocess
    import sys
    import time
    import urllib.error
    import urllib.request

    monkeypatch.setenv("OBSIDIAN_VAULT_PATH", str(vault_root))
    missing_token = subprocess.run(
        [sys.executable, "-m", "scripts.cli", "mcp", "--transport", "http"],
        capture_output=True,
        text=True,
        env={
            "PATH": str(Path(sys.executable).parent),
            "OBSIDIAN_VAULT_PATH": str(vault_root),
        },
    )
    assert missing_token.returncode != 0
    assert "HTTP transport requires" in missing_token.stderr
    token = tmp_path / "token"
    token.write_text("fixture-token")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    with (tmp_path / "server.log").open("w+") as log:
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "scripts.cli",
                "mcp",
                "--transport",
                "http",
                "--port",
                str(port),
                "--token-file",
                str(token),
            ],
            stdout=log,
            stderr=log,
        )
        try:
            deadline = time.monotonic() + 15
            while True:
                try:
                    urllib.request.urlopen(f"{url}/healthz", timeout=1).close()
                    break
                except urllib.error.URLError:
                    if process.poll() is not None or time.monotonic() >= deadline:
                        log.seek(0)
                        pytest.fail(log.read())
                    time.sleep(0.05)
            for authorization in (None, "Bearer wrong-token"):
                headers = {"Content-Type": "application/json"}
                if authorization:
                    headers["Authorization"] = authorization
                request = urllib.request.Request(f"{url}/mcp", data=b"{}", headers=headers)
                with pytest.raises(urllib.error.HTTPError) as error:
                    urllib.request.urlopen(request, timeout=2)
                assert error.value.code == 401

            async def check():
                async with Client(f"{url}/mcp", auth="fixture-token") as client:
                    result = await client.call_tool("validate", {})
                    assert result.data == {"ok": True, "errors": []}

            asyncio.run(check())
        finally:
            process.terminate()
            process.wait(timeout=10)


def test_mcp_person_writes_and_tend(vault_root: Path, monkeypatch):
    from scripts.lib import interactions, person

    monkeypatch.setenv("OBSIDIAN_VAULT_PATH", str(vault_root))
    path = vault_root / "People/@Alice.md"

    async def check():
        async with Client(create_server()) as client:
            result = await client.call_tool(
                "update_person",
                {
                    "path": "People/@Alice.md",
                    "circle": "inner",
                    "cadence_days_override": 14,
                    "next_action_at": "2026-05-01",
                    "periodic_contact_reminders": False,
                },
            )
            assert result.data["circle"] == "inner"
            result = await client.call_tool(
                "log_contact",
                {
                    "path": "People/@Alice.md",
                    "on_date": "2026-05-15",
                    "description": "Lunch",
                    "complete_action": True,
                },
            )
            assert result.data["last_contacted"] == "2026-05-15"
            assert result.data["added"] is True
            await client.call_tool(
                "update_person",
                {
                    "path": "People/@Alice.md",
                    "clear": ["cadence_days_override"],
                },
            )
            before = {p: p.read_bytes() for p in vault_root.rglob("*.md")}
            for name, arguments in [
                ("tend", {"scan": False}),
                ("tend", {"scan": True}),
                ("update_person", {"path": "People/@Alice.md", "cadence_days_override": 0}),
                ("update_person", {"path": "People/@Alice.md", "clear": ["profession"]}),
                (
                    "log_contact",
                    {"path": "People/@Alice.md", "on_date": "tomorrow", "description": "Hi"},
                ),
                (
                    "log_contact",
                    {"path": "People/@Alice.md", "on_date": "2026-05-15", "description": "\n"},
                ),
                ("update_person", {"path": "../@Escape.md", "circle": "inner"}),
            ]:
                with pytest.raises(ToolError):
                    await client.call_tool(name, arguments)
            await client.call_tool("tend", {"dry_run": True})
            assert {p: p.read_bytes() for p in vault_root.rglob("*.md")} == before

    asyncio.run(check())
    loaded = person.load(path)
    assert interactions.last_contacted(loaded) == date(2026, 5, 15)
    assert loaded.cadence_days_override is None
    assert loaded.next_action_at is None
    assert loaded.periodic_contact_reminders is False
