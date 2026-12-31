# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Export the standalone Claims entry with the same version of Brief's shared runtime."""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path


def build(destination: Path) -> None:
    source = Path(__file__).resolve().parent
    scripts = source.parent / "scripts"
    if destination.resolve().is_relative_to(scripts):
        raise ValueError("Choose an output folder outside the shared scripts.")
    destination.mkdir(parents=True, exist_ok=False)
    shutil.copyfile(source / "entry.py", destination / "__init__.py")
    shutil.copyfile(source / "manifest.yaml", destination / "icode.plugin.yaml")
    shutil.copyfile(source / "README.md", destination / "README.md")
    (destination / "shortcuts").mkdir()
    shutil.copyfile(source / "claims.md", destination / "shortcuts" / "claims.md")
    shutil.copytree(scripts, destination / "scripts", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path, help="New plugin directory, usually named brief_claims")
    build(parser.parse_args().destination)
