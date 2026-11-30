"""Invoke tasks of the catalog.

``sandbox-setup`` is the task that the public sandbox pipeline
(https://github.com/opsmill/infrahub-sandbox-pipelines) looks for. The pipeline clones this repository, lists
its tasks with ``uv run invoke --list``, then runs ``uv run invoke sandbox-setup`` against an Infrahub that
already runs. Keep this file free of work at import time, because the pipeline imports it to list the tasks.
"""

import os
import re
import shlex
import sys
import tempfile
from pathlib import Path

from invoke import Exit, task

ROOT = Path(__file__).resolve().parent

# The pipeline gives the task exactly these four variables, plus the ones listed in the demo's setup_env.
REQUIRED_VARIABLES = ("INFRAHUB_ADDRESS", "INFRAHUB_API_TOKEN", "INFRAHUB_REPO_URL", "INFRAHUB_REPO_REF")

# Seconds that the schema load waits until every Infrahub worker has the new schema. Without it, the next load can
# reach a worker that does not know the new kinds yet.
SCHEMA_WAIT_SECONDS = 60

# What the task loads on the default branch, in this order: the schema first, because the menu and the objects
# use its kinds, and the objects last, because the repository import needs the group that the objects create.
# Each entry is the kind of file, its folder and the extra options of the command.
LOADS = (
    ("schema", ROOT / "schemas", f"--wait {SCHEMA_WAIT_SECONDS}"),
    ("menu", ROOT / "menus", ""),
    ("object", ROOT / "objects", ""),
)


def read_settings(environment: dict[str, str]) -> dict[str, str]:
    """Return the four variables, or stop with a message that names the ones that are missing or empty."""
    missing = [name for name in REQUIRED_VARIABLES if not environment.get(name, "").strip()]
    if missing:
        raise Exit(
            f"Missing {', '.join(missing)}. The sandbox pipeline sets them. "
            "To run the task by hand, set all of: " + ", ".join(REQUIRED_VARIABLES) + ".",
            code=1,
        )
    return {name: environment[name].strip() for name in REQUIRED_VARIABLES}


def repository_name(location: str) -> str:
    """The name the pipeline gives the repository in Infrahub: the last part of its location, without ``.git``."""
    return re.split(r"[/:]", location.rstrip("/").removesuffix(".git"))[-1]


def infrahubctl_command(kind: str, path: Path, options: str = "") -> str:
    """The command that loads one kind of file. It uses the infrahubctl of the environment that runs the task."""
    program = Path(sys.executable).parent / "infrahubctl"
    return " ".join(part for part in (shlex.quote(str(program)), kind, "load", options, shlex.quote(str(path))) if part)


def register_repository(address: str, token: str, location: str, ref: str) -> str:
    """Register this repository in Infrahub as a read-only repository, so that Infrahub imports it. Safe to repeat."""
    from infrahub_sdk import Config, InfrahubClientSync  # imported here so that listing the tasks stays quick

    # No retry settings here: the SDK reads INFRAHUB_RETRY_ON_FAILURE and INFRAHUB_RETRY_STATUS_CODES from the
    # environment, which the pipeline sets for requests that go through Cloudflare.
    client = InfrahubClientSync(config=Config(address=address, api_token=token))
    name = repository_name(location)
    repository = client.create(kind="CoreReadOnlyRepository", name=name, location=location, ref=ref)
    repository.save(allow_upsert=True)
    return name


@task
def sandbox_setup(context):
    """Build the catalog on the Infrahub in INFRAHUB_ADDRESS: schema, menu and data, then register this repository.

    It does not create or change accounts: the pipeline owns the visitor logins. It does not wait for the repository
    import: the pipeline waits for it after this task ends.
    """
    settings = read_settings(dict(os.environ))

    # infrahubctl reads infrahubctl.toml from the working directory, and a value in that file wins over the
    # INFRAHUB_ADDRESS variable. This repository's file points at the local instance (http://localhost:8100), so the
    # commands run from an empty directory instead, and take the address and the token from the environment.
    with tempfile.TemporaryDirectory(prefix="catalog-sandbox-setup-") as workdir, context.cd(workdir):
        for kind, path, options in LOADS:
            print(f"Loading {kind} files from {path.name}/ ...", flush=True)
            context.run(infrahubctl_command(kind, path, options))

    print("Registering the repository ...", flush=True)
    name = register_repository(
        settings["INFRAHUB_ADDRESS"],
        settings["INFRAHUB_API_TOKEN"],
        settings["INFRAHUB_REPO_URL"],
        settings["INFRAHUB_REPO_REF"],
    )
    print(f"Registered '{name}' at ref '{settings['INFRAHUB_REPO_REF']}'. The pipeline waits for its import.", flush=True)
