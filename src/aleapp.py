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
"""ALEAPP inputs, modules and command line."""

import json
import os
from pathlib import Path

CATALOG = json.loads((Path(__file__).parent / "modules.json").read_text(encoding="utf-8"))
ALEAPP_VERSION = CATALOG["aleapp_version"]
MODULES = CATALOG["modules"]
PROFILES = CATALOG["profiles"]

ALEAPP_DIR = os.environ.get("ALEAPP_DIR", "/aleapp")
ALEAPP_PYTHON = os.environ.get("ALEAPP_PYTHON", "/aleapp/.venv/bin/python")
REPORT_FOLDER = "aleapp_report"
IMAGE_PASSWORD_ENV = "ALEAPP_IMAGE_PASSWORD"
SIGNAL_KEY_ENV = "ALEAPP_SIGNAL_KEY"

PROFILE_ALL = "all modules"

ARCHIVES = {".tar": "tar", ".tar.gz": "gz", ".tgz": "gz", ".zip": "zip"}
IMAGES = (
    ".e01", ".ex01", ".s01", ".dd", ".img", ".raw", ".bin", ".001",
    ".vmdk", ".vhd", ".vhdx", ".qcow2", ".aff", ".aff4",
)
# OpenRelik matches these with fnmatch, case-sensitive: both cases are listed.
COMPATIBLE_FILENAMES = [
    f"*{case(ext)}" for ext in [*ARCHIVES, *IMAGES] for case in (str.lower, str.upper)
]

# ALEAPP's messages when it can't read the input. It exits with 0 then, after it
# made the report folder, so these lines (with no artifact output) are how a failed
# run shows.
INPUT_ERRORS = ("Terminating Program", "Exiting.")


def archive_type(name: str) -> str | None:
    """ALEAPP's -t value for a file name: tar, gz, zip or raw."""
    lower = name.lower()
    for ext, kind in ARCHIVES.items():
        if lower.endswith(ext):
            return kind
    if lower.endswith(IMAGES):
        return "raw"
    return None


def input_type(name: str) -> str:
    kind = archive_type(name)
    if kind is None:
        raise RuntimeError(f"{name}: not a tar, tar.gz, zip or disk image")
    return kind


def selected_plugins(artifacts: list[str] | None, profile: str | None) -> list[str] | None:
    """The plugins to run: the artifacts given, else a profile's; None runs all."""
    if artifacts:
        unknown = sorted(set(artifacts) - set(MODULES))
        if unknown:
            raise RuntimeError(f"Unknown ALEAPP artifacts: {', '.join(unknown)}")
        return sorted(set(artifacts))
    if profile and profile != PROFILE_ALL:
        if profile not in PROFILES:
            raise RuntimeError(f"Unknown ALEAPP profile: {profile}")
        return PROFILES[profile]
    return None


def write_profile(plugins: list[str], path: str) -> str:
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({"leapp": "aleapp", "format_version": 1, "plugins": plugins}, handle)
    return path


def command(
    input_kind: str,
    input_path: str,
    output_dir: str,
    profile_path: str | None = None,
    image_password: bool = False,
    signal_key: bool = False,
) -> list[str]:
    """The ALEAPP command line. Secrets go through environment variables, not argv."""
    cmd = [
        ALEAPP_PYTHON, os.path.join(ALEAPP_DIR, "aleapp.py"),
        "-t", input_kind, "-i", input_path, "-o", output_dir,
        "--custom_output_folder", REPORT_FOLDER,
    ]
    if profile_path:
        cmd += ["-m", profile_path]
    if image_password:
        cmd += ["--image_password_env", IMAGE_PASSWORD_ENV]
    if signal_key:
        cmd += ["--signal_recovery_key_env", SIGNAL_KEY_ENV]
    return cmd
