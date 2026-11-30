from __future__ import annotations

import pytest
from textual.widgets import Button, DataTable, Input, Static

from github_admin.api import Traffic
from github_admin.app import DeleteFinalConfirm, DeleteNameConfirm, GitHubAdminApp
from github_admin.model import Repo


def make_repo(name: str, **kwargs) -> Repo:
    data = {
        "name": name,
        "full_name": f"zopyx/{name}",
        "description": f"{name} description",
        "private": False,
        "archived": False,
        "fork": False,
        "language": "Python",
        "stargazers_count": 0,
        "forks_count": 0,
        "open_issues_count": 0,
        "size": 1024,
        "pushed_at": "2026-11-29T10:00:00Z",
        "created_at": "2020-01-01T00:00:00Z",
        "default_branch": "main",
        "html_url": f"https://github.com/zopyx/{name}",
        "clone_url": f"https://github.com/zopyx/{name}.git",
        "topics": [],
    }
    data.update(kwargs)
    return Repo.from_api(data)


class FakeClient:
    def __init__(self, repos: list[Repo]) -> None:
        self.repos = repos
        self.deleted: list[str] = []
        self.traffic_calls: list[str] = []

    def load_cache(self, owner: str, ttl: float = 600):
        return [], False

    def save_cache(self, owner: str, repos) -> None:
        pass

    def fetch_all(self, owner: str):
        return list(self.repos)

    def traffic(self, full_name: str) -> Traffic:
        self.traffic_calls.append(full_name)
        return Traffic(views=12, view_uniques=4, clones=3, clone_uniques=2)

    def delete_repo(self, full_name: str) -> None:
        self.deleted.append(full_name)
        self.repos = [r for r in self.repos if r.full_name != full_name]

    def get_repo(self, full_name: str) -> Repo | None:
        if full_name in self.deleted:
            return None
        return next((r for r in self.repos if r.full_name == full_name), None)


REPOS = [
    make_repo("alpha"),
    make_repo("beta", language="Rust", private=True),
    make_repo("gamma", archived=True),
    make_repo("delta", fork=True, language=None),
]


async def start(repos: list[Repo] | None = None, allow_delete: bool = False):
    client = FakeClient(list(REPOS if repos is None else repos))
    app = GitHubAdminApp("zopyx", client, allow_delete=allow_delete, use_cache=False)
    return app, client


async def test_lists_and_filters() -> None:
    app, _ = await start()
    async with app.run_test(size=(160, 40)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()

        table = app.query_one("#table", DataTable)
        assert table.row_count == 4
        assert len(app.visible_repos) == 4
        assert "4 / 4" in str(app.query_one("#status", Static).render())

        field = app.query_one("#filter", Input)
        field.value = "lang:rust"
        await pilot.pause()
        assert table.row_count == 1
        assert app.visible_repos[0].name == "beta"

        field.value = "archived:yes"
        await pilot.pause()
        assert [r.name for r in app.visible_repos] == ["gamma"]

        field.value = "stars:>5"
        await pilot.pause()
        assert table.row_count == 0
        assert "no matching repository" in str(app.query_one("#detail-text", Static).render())

        field.value = ""
        await pilot.pause()
        assert table.row_count == 4


async def test_invalid_filter_is_reported_and_keeps_rows() -> None:
    app, _ = await start()
    async with app.run_test(size=(160, 40)) as pilot:
        await app.workers.wait_for_complete()
        app.query_one("#filter", Input).value = "vis:secret"
        await pilot.pause()
        assert "vis:" in app.filter_error
        assert app.query_one("#table", DataTable).row_count == 4
        assert "⚠" in str(app.query_one("#chips", Static).render())


async def test_sorting() -> None:
    app, _ = await start()
    async with app.run_test(size=(160, 40)) as pilot:
        await app.workers.wait_for_complete()
        assert app.sort_key == "committed"
        app.action_cycle_sort()
        await pilot.pause()
        assert app.sort_key == "pushed"
        app.action_reverse_sort()
        await pilot.pause()
        assert app.sort_reverse is False
        # newest push first while reversed=False
        app.action_cycle_sort()
        await pilot.pause()
        assert app.sort_key in {"issues", "size", "description", "name"}


async def test_detail_panel_and_traffic() -> None:
    app, client = await start()
    async with app.run_test(size=(160, 40)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()
        detail = app.query_one("#detail-text", Static)
        assert "alpha" in str(detail.render())
        assert "press i to load" in str(detail.render())

        await pilot.press("i")
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert client.traffic_calls == ["zopyx/alpha"]
        assert "12 views" in str(detail.render())


async def test_delete_is_locked_without_flag() -> None:
    app, client = await start()
    async with app.run_test(size=(160, 40)) as pilot:
        await app.workers.wait_for_complete()
        assert app.allow_delete is False
        await pilot.press("d")
        await pilot.pause()
        assert len(app.screen_stack) == 1
        assert client.deleted == []
        assert app.query_one("#table", DataTable).row_count == 4


async def test_delete_requires_two_confirmations() -> None:
    app, client = await start(allow_delete=True)
    async with app.run_test(size=(160, 40)) as pilot:
        await app.workers.wait_for_complete()
        target = app.visible_repos[0]

        await pilot.press("d")
        await pilot.pause()
        assert isinstance(app.screen, DeleteNameConfirm)
        assert app.screen.query_one("#continue", Button).disabled is True

        # wrong name keeps the dialog open
        app.screen.query_one("#word", Input).value = "nope"
        await pilot.press("enter")
        await pilot.pause()
        assert isinstance(app.screen, DeleteNameConfirm)
        assert client.deleted == []

        app.screen.query_one("#word", Input).value = target.name
        await pilot.press("enter")
        await pilot.pause()
        assert isinstance(app.screen, DeleteFinalConfirm)
        assert app.screen.query_one("#delete", Button).disabled is True

        # first confirmation alone must not delete anything
        assert client.deleted == []

        app.screen.query_one("#word", Input).value = f"DELETE {target.full_name}"
        await pilot.press("enter")
        await app.workers.wait_for_complete()
        await pilot.pause()

        assert client.deleted == [target.full_name]
        assert all(r.full_name != target.full_name for r in app.repos)
        assert app.query_one("#table", DataTable).row_count == 3


async def test_delete_can_be_cancelled() -> None:
    app, client = await start(allow_delete=True)
    async with app.run_test(size=(160, 40)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.press("d")
        await pilot.pause()
        await pilot.press("escape")
        await pilot.pause()
        assert len(app.screen_stack) == 1
        assert client.deleted == []


async def test_help_screen() -> None:
    app, _ = await start()
    async with app.run_test(size=(160, 40)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.press("question_mark")
        await pilot.pause()
        assert app.screen.__class__.__name__ == "HelpScreen"
        await pilot.press("escape")
        await pilot.pause()
        assert len(app.screen_stack) == 1


@pytest.mark.parametrize("key", ["/", "r", "s", "a", "f", "v", "l"])
async def test_keys_do_not_crash(key: str) -> None:
    app, _ = await start()
    async with app.run_test(size=(160, 40)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.press(key)
        await pilot.pause()
        assert app.query_one("#table", DataTable).row_count >= 0
