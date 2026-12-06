"""Thin native iCode launcher; benchmarks own environment setup and verification."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from importlib.resources import files
from pathlib import Path

from .adapters.icode.session.storage import Artifacts
from .provenance import dump


def prepare(config_directory: Path) -> Path:
    """Add an opt-in profile without changing models, prompts or host defaults."""
    import yaml

    agent = yaml.safe_load(files("chrys").joinpath("service/profiles/agents/builtins/Code.yaml").read_text())
    agent.update(name="CompassEval", id="c0de05003401")
    agent["extensions"] = list(dict.fromkeys([*agent.get("extensions", []), "compass"]))
    path = config_directory / "agents/CompassEval.yaml"
    if path.exists():
        raise FileExistsError("CompassEval profile already exists; it was not overwritten")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    Artifacts.write_text(path, yaml.safe_dump(agent, allow_unicode=True, sort_keys=False))
    return path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--config-dir",
        type=Path,
        help="Native iCode configuration directory; models stay host-owned",
    )
    parser.add_argument(
        "--prepare-only",
        action="store_true",
        help="Create only the CompassEval agent profile",
    )
    parser.add_argument("--task", type=Path, help="Original issue report file")
    parser.add_argument("--cwd", type=Path, help="Prepared task workspace")
    parser.add_argument("--model", help="Existing iCode model profile name or ID")
    parser.add_argument("--agent", default="CompassEval")
    parser.add_argument("--icode", help="Native icode executable (defaults to the current environment)")
    args = parser.parse_args(argv)
    if args.prepare_only:
        if args.config_dir is None:
            parser.error("--prepare-only requires --config-dir")
        try:
            path = prepare(args.config_dir.expanduser().resolve())
        except FileExistsError as exc:
            parser.error(str(exc))
        sys.stdout.write(dump({"profile": str(path), "model_calls": 0}) + "\n")
        return 0
    if not all((args.task, args.cwd, args.model)):
        parser.error("running requires --task, --cwd and --model; prepare CompassEval first")
    task, cwd = args.task.expanduser().resolve(), args.cwd.expanduser().resolve()
    if not task.is_file() or not cwd.is_dir():
        parser.error("--task must be a file and --cwd an existing directory")
    sibling = Path(sys.executable).parent / "icode"
    executable = args.icode or (str(sibling) if sibling.is_file() else shutil.which("icode"))
    if not executable:
        parser.error("Native icode executable not found; specify --icode")
    command = [
        executable,
        "run",
        "-a",
        args.agent,
        "-m",
        args.model,
        "-t",
        str(task),
        "-C",
        str(cwd),
        "--json",
    ]
    env = os.environ.copy()
    if args.config_dir is not None:
        env["CHRYS_CONFIG_DIR"] = str(args.config_dir.expanduser().resolve())
    # Preserve native stdout, stderr, exit status, prompts, retries and budgets.
    # No private host assembly, exploration gate, handoff or extra finishing turn.
    try:
        return subprocess.run(command, env=env, check=False).returncode  # noqa: S603 -- explicit argv, no shell
    except OSError as exc:
        sys.stderr.write(f"Could not launch native iCode ({type(exc).__name__})\n")
        return 1
