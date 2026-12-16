"""Check the completed user submission with isolated temporary inputs; never edit its checkout."""

import json
import sys
import tempfile
from pathlib import Path

project = Path(sys.argv[1]).resolve()
sys.dont_write_bytecode = True
sys.path.insert(0, str(project))
from vulture.core import Vulture  # noqa: E402


def findings(vulture):
    return [(item.name, Path(item.filename).name) for item in vulture.get_unused_code()]


with tempfile.TemporaryDirectory(prefix="compass-vulture-check-") as temporary:
    root = Path(temporary)
    source = root / "source"
    source.mkdir()
    cache_dir = root / "cache"
    (source / "dep.py").write_text("def helper():\n    pass\n", encoding="utf-8")
    for name in ("a.py", "b.py"):
        (source / name).write_text("import dep\ndep.helper()\n", encoding="utf-8")
    first = Vulture(cache_dir=cache_dir)
    first.scavenge([source])
    cache = json.loads((cache_dir / "cache.json").read_text(encoding="utf-8"))
    initial_imports = {Path(key).name: entry["imports"] for key, entry in cache["modules"].items()}
    (source / "dep.py").write_text("def helper():\n    return 1\n", encoding="utf-8")
    second = Vulture(cache_dir=cache_dir)
    second.scavenge([source])
    rescanned = {key: sorted(Path(path).name for path in paths) for key, paths in second._cache_stats.items()}
    (source / "a.py").unlink()
    cached = Vulture(cache_dir=cache_dir)
    cached.scavenge([source])
    fresh = Vulture()
    fresh.scavenge([source])
    result = {
        "project": str(project),
        "initial_cached_imports": initial_imports,
        "after_dependency_change": rescanned,
        "expected_rescanned": ["a.py", "b.py", "dep.py"],
        "after_deletion_cached_findings": findings(cached),
        "after_deletion_fresh_findings": findings(fresh),
        "equivalent": findings(cached) == findings(fresh),
    }
    sys.stdout.write(json.dumps(result, indent=2) + "\n")
