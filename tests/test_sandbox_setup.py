"""Tests for the sandbox-setup task, with a fake invoke context and no Infrahub."""

import shlex
from contextlib import contextmanager
from pathlib import Path

import pytest
from invoke import Context, Exit

import tasks

VARIABLES = {
    "INFRAHUB_ADDRESS": "https://demo.example.test",
    "INFRAHUB_API_TOKEN": "admin-token-value",
    "INFRAHUB_REPO_URL": "https://github.com/opsmill-holt/naf-product-catalog",
    "INFRAHUB_REPO_REF": "main",
}


class FakeContext(Context):
    """Records the commands the task runs, and the directory each one runs in.

    The records are class attributes: invoke's Context keeps its own attributes in its configuration, so an
    attribute set on an instance does not stay on it.
    """

    directory: str | None = None
    runs: list[tuple[str, str | None]] = []
    config_files_seen: list[bool] = []

    @classmethod
    def reset(cls) -> None:
        cls.directory = None
        cls.runs = []
        cls.config_files_seen = []

    @contextmanager
    def cd(self, path: str):
        FakeContext.directory = path
        yield
        FakeContext.directory = None

    def run(self, command: str) -> None:
        FakeContext.runs.append((command, FakeContext.directory))
        # Checked here, while the directory still exists: infrahubctl would read this file from the working directory.
        FakeContext.config_files_seen.append(
            FakeContext.directory is None or (Path(FakeContext.directory) / "infrahubctl.toml").exists()
        )


@pytest.fixture
def context() -> FakeContext:
    FakeContext.reset()
    return FakeContext()


def test_whitespace_only_value_counts_as_missing_and_values_are_stripped():
    with pytest.raises(Exit):
        tasks.read_settings({**VARIABLES, "INFRAHUB_API_TOKEN": "   "})
    assert tasks.read_settings({**VARIABLES, "INFRAHUB_REPO_REF": " main\n"})["INFRAHUB_REPO_REF"] == "main"


def test_missing_variables_are_named():
    with pytest.raises(Exit) as stop:
        tasks.read_settings({"INFRAHUB_ADDRESS": "https://demo.example.test", "INFRAHUB_REPO_REF": ""})
    assert stop.value.code == 1
    message = str(stop.value.message)
    assert "INFRAHUB_API_TOKEN" in message
    assert "INFRAHUB_REPO_URL" in message
    assert "INFRAHUB_REPO_REF" in message  # an empty value counts as missing


@pytest.mark.parametrize(
    "location",
    [
        "https://github.com/opsmill-holt/naf-product-catalog",
        "https://github.com/opsmill-holt/naf-product-catalog.git",
        "https://github.com/opsmill-holt/naf-product-catalog/",
        "git@github.com:opsmill-holt/naf-product-catalog.git",
    ],
)
def test_repository_name_is_the_last_part_of_the_location(location):
    assert tasks.repository_name(location) == "naf-product-catalog"


def test_setup_loads_schema_menu_and_objects_in_order_outside_the_repository(context, monkeypatch):
    registered = []
    monkeypatch.setattr(tasks, "register_repository", lambda *args: registered.append(args) or "naf-product-catalog")
    for name, value in VARIABLES.items():
        monkeypatch.setenv(name, value)

    tasks.sandbox_setup(context)

    kinds = [shlex.split(command)[1] for command, _ in FakeContext.runs]
    assert kinds == ["schema", "menu", "object"]
    for _, directory in FakeContext.runs:
        # infrahubctl.toml in the repository would override INFRAHUB_ADDRESS, so no command runs in the repository.
        assert directory is not None
        assert Path(directory) != tasks.ROOT
    assert FakeContext.config_files_seen == [False, False, False]
    assert [Path(shlex.split(command)[-1]).name for command, _ in FakeContext.runs] == ["schemas", "menus", "objects"]
    # The schema load waits until every worker has the schema, so that the next load does not reach one that lacks it.
    assert "--wait" in shlex.split(FakeContext.runs[0][0])
    assert registered == [tuple(VARIABLES[name] for name in tasks.REQUIRED_VARIABLES)]


def test_setup_stops_before_loading_when_a_variable_is_missing(context, monkeypatch):
    for name in VARIABLES:
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(Exit):
        tasks.sandbox_setup(context)
    assert FakeContext.runs == []


def test_token_is_not_in_the_commands_or_the_task_output(context, monkeypatch, capsys):
    monkeypatch.setattr(tasks, "register_repository", lambda *args: "naf-product-catalog")
    for name, value in VARIABLES.items():
        monkeypatch.setenv(name, value)

    tasks.sandbox_setup(context)

    assert all(VARIABLES["INFRAHUB_API_TOKEN"] not in command for command, _ in FakeContext.runs)
    captured = capsys.readouterr()
    assert VARIABLES["INFRAHUB_API_TOKEN"] not in captured.out + captured.err


def test_repository_is_registered_as_a_read_only_repository_and_upserted(monkeypatch):
    saved = []

    class FakeRepository:
        def save(self, allow_upsert: bool = False) -> None:
            saved.append(allow_upsert)

    class FakeClient:
        def __init__(self, config) -> None:
            self.config = config

        def create(self, kind: str, **data) -> FakeRepository:
            created.append((kind, data))
            return FakeRepository()

    created: list = []
    clients: list = []
    monkeypatch.setattr("infrahub_sdk.InfrahubClientSync", lambda config: clients.append(FakeClient(config)) or clients[-1])

    name = tasks.register_repository(
        "https://demo.example.test", "admin-token-value", VARIABLES["INFRAHUB_REPO_URL"], "main"
    )

    assert name == "naf-product-catalog"
    assert created == [
        (
            "CoreReadOnlyRepository",
            {"name": "naf-product-catalog", "location": VARIABLES["INFRAHUB_REPO_URL"], "ref": "main"},
        )
    ]
    assert saved == [True]  # a rerun updates the repository instead of failing on its name
    assert clients[0].config.address == "https://demo.example.test"
    assert clients[0].config.api_token == "admin-token-value"
