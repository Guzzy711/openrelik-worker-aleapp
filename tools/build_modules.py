# Copyright 2026 Guzzy
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#    https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""Build src/modules.json from an ALEAPP source tree.

Usage (from the repository root):
    python3 tools/build_modules.py /path/to/ALEAPP
"""

import ast
import json
import re
import sys
from pathlib import Path


def _text(node):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _paths(node) -> list[str]:
    """The file globs of an artifact: a string or a tuple/list of strings."""
    if _text(node):
        return [_text(node)]
    if isinstance(node, (ast.Tuple, ast.List)):
        return [_text(item) for item in node.elts if _text(item)]
    return []


def artifacts_in(source: str) -> dict:
    """The artifacts an ALEAPP plugin file declares in __artifacts_v2__."""
    found = {}
    for node in ast.parse(source).body:
        if not (
            isinstance(node, ast.Assign)
            and any(getattr(t, "id", None) == "__artifacts_v2__" for t in node.targets)
            and isinstance(node.value, ast.Dict)
        ):
            continue
        for key, value in zip(node.value.keys, node.value.values):
            plugin = _text(key)
            if not plugin or not isinstance(value, ast.Dict):
                continue
            fields = {_text(k): v for k, v in zip(value.keys, value.values)}
            found[plugin] = {
                "name": _text(fields.get("name")) or plugin,
                "category": _text(fields.get("category")) or "",
                "paths": _paths(fields.get("paths")),
            }
    return found


def version_of(root: Path) -> str:
    text = (root / "scripts" / "version_info.py").read_text(encoding="utf-8")
    match = re.search(r"""leapp_version\s*=\s*['"]([^'"]+)""", text)
    return match.group(1) if match else ""


def build(root: Path) -> dict:
    modules = {}
    for path in sorted((root / "scripts" / "artifacts").glob("*.py")):
        modules.update(artifacts_in(path.read_text(encoding="utf-8")))
    profiles = {}
    for path in sorted(root.glob("*.alprofile")):
        name = path.stem.removeprefix("zProfile")
        profiles[name] = sorted(json.loads(path.read_text(encoding="utf-8"))["plugins"])
    return {
        "aleapp_version": version_of(root),
        "modules": dict(sorted(modules.items())),
        "profiles": profiles,
    }


def main():
    catalog = build(Path(sys.argv[1]))
    out = Path(__file__).resolve().parent.parent / "src" / "modules.json"
    out.write_text(json.dumps(catalog, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(
        f"ALEAPP {catalog['aleapp_version']}: {len(catalog['modules'])} modules,"
        f" {len(catalog['profiles'])} profiles -> {out}"
    )


if __name__ == "__main__":
    main()
