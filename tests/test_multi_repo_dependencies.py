"""Dependencies on a board that spans repositories, where issue numbers repeat."""

from __future__ import annotations

import pytest

from herdr_kanban import state
from herdr_kanban.engine import KanbanEngine, KanbanError
from herdr_kanban.model import (
    Column,
    DepositMeta,
    Ticket,
    decode_meta,
    parse_body_dependencies,
    populate_dependency_waves,
    render_deposit_body,
)


def ticket(repo: str, number: int, body: str = "", column: Column = Column.READY, **deposit) -> Ticket:
    meta = DepositMeta(deposited_by="a", branch="main", **deposit) if deposit else None
    return Ticket(
        number=number,
        title=f"{repo}#{number}",
        body=body,
        column=column,
        repo_owner="org",
        repo_name=repo,
        repo_alias=repo,
        deposit=meta,
    )


def test_tickets_sharing_a_number_keep_their_own_dependencies() -> None:
    app = [ticket("app", 10), ticket("app", 11)]
    web = ticket("web", 1, "Depends on: app#10")
    cli = ticket("cli", 1, "Depends on: app#11")
    populate_dependency_waves([*app, web, cli])
    assert web.depends_on == web.unmet_deps == ["app#10"]
    assert cli.depends_on == cli.unmet_deps == ["app#11"]
    assert app[0].blocks == ["web#1"]


def test_a_bare_number_is_the_own_repository_first() -> None:
    mine = ticket("web", 5, column=Column.DONE)
    theirs = ticket("app", 5)
    child = ticket("web", 6, "Depends on: #5")
    populate_dependency_waves([mine, theirs, child])
    assert child.depends_on == [5]
    assert child.unmet_deps == []
    assert theirs.blocks == []


def test_a_bare_number_only_one_other_repository_has_still_means_it() -> None:
    # What earlier versions wrote for a dependency in another repository.
    upstream = ticket("app", 334)
    web = ticket("web", 1, depends_on=[334])
    populate_dependency_waves([upstream, web])
    assert web.unmet_deps == ["app#334"]
    assert upstream.blocks == ["web#1"]


def test_closing_another_repository_s_ticket_of_the_same_number_unblocks_nothing() -> None:
    closed = ticket("cli", 2, column=Column.DONE)
    open_one = ticket("app", 2)
    web = ticket("web", 3, "Depends on: app#2")
    populate_dependency_waves([closed, open_one, web])
    assert web.unmet_deps == ["app#2"]
    assert web.wave == 1


def test_the_same_number_in_another_repository_is_a_dependency() -> None:
    upstream = ticket("app", 1)
    web = ticket("web", 1, "Depends on: org/app#1")
    populate_dependency_waves([upstream, web])
    assert web.unmet_deps == ["app#1"]


def test_blocks_reaches_into_another_repository() -> None:
    upstream = ticket("app", 1, "Blocks: web#1")
    web = ticket("web", 1)
    other = ticket("cli", 1)
    populate_dependency_waves([upstream, web, other])
    assert web.unmet_deps == ["app#1"]
    assert other.depends_on == []


def test_a_ticket_that_is_not_on_the_board_stays_unmet() -> None:
    web = ticket("web", 1, "Depends on: gone#7")
    populate_dependency_waves([web])
    assert web.unmet_deps == ["gone#7"]


def test_qualified_refs_survive_the_deposit_body() -> None:
    body = render_deposit_body("", DepositMeta(deposited_by="a", branch="main", depends_on=[3, "app#10"]))
    assert "- Depends on: #3, app#10" in body
    raw = decode_meta(body)
    assert raw is not None
    assert raw["depends_on"] == [3]  # numbers alone, as older versions read them
    assert raw["depends_on_ext"] == ["app#10"]
    assert parse_body_dependencies(body, DepositMeta.from_dict(raw)) == ([3, "app#10"], [])


def test_removing_a_qualified_ref_also_removes_the_bare_number_that_meant_it() -> None:
    upstream = ticket("app", 334)
    web = ticket("web", 1, depends_on=[334])
    tickets = [upstream, web]
    populate_dependency_waves(tickets)
    left = KanbanEngine()._next_dep_refs(tickets, web, [334], set(), {"app#334"})
    assert left == []


def test_a_cycle_through_two_repositories_is_refused() -> None:
    app = ticket("app", 1, "Depends on: web#1")
    web = ticket("web", 1)
    tickets = [app, web]
    populate_dependency_waves(tickets)
    engine = KanbanEngine()
    with pytest.raises(KanbanError, match="app#1|web#1"):
        engine._reject_dependency_cycle(tickets, web, ["app#1"], [])
    engine._reject_dependency_cycle(tickets, web, [], [])


def test_the_cache_is_not_the_file_older_versions_read(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    # They read every cached dependency as a number, and fail on "app#10".
    monkeypatch.setenv("HERDR_KANBAN_CACHE_DIR", str(tmp_path))
    older = tmp_path / "board-org-1.json"
    older.write_text('{"fetched_at": 1, "tickets": []}')
    state.save_board_cache("slug", 1, [{"depends_on": ["app#10"]}], project_owner="org")
    assert older.read_text() == '{"fetched_at": 1, "tickets": []}'
    state.invalidate_board_cache("slug", 1, project_owner="org")
    assert list(tmp_path.glob("*.json")) == []
