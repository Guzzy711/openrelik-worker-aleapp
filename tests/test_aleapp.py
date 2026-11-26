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

import json

import pytest

from src import aleapp


@pytest.mark.parametrize(
    "name, kind",
    [
        ("ffs.tar", "tar"),
        ("FFS.TAR.GZ", "gz"),
        ("ffs.tgz", "gz"),
        ("pixel.zip", "zip"),
        ("pixel.E01", "raw"),
        ("userdata.img", "raw"),
        ("disk.001", "raw"),
        ("notes.txt", None),
    ],
)
def test_archive_type(name, kind):
    assert aleapp.archive_type(name) == kind


def test_input_type_rejects_other_files():
    assert aleapp.input_type("pixel.zip") == "zip"
    with pytest.raises(RuntimeError, match="notes.txt: not a tar"):
        aleapp.input_type("notes.txt")


def test_selected_plugins():
    some = sorted(aleapp.MODULES)[:2]
    assert aleapp.selected_plugins(some + some[:1], "Example") == some
    assert aleapp.selected_plugins([], "Example") == aleapp.PROFILES["Example"]
    assert aleapp.selected_plugins(None, aleapp.PROFILE_ALL) is None
    assert aleapp.selected_plugins(None, None) is None
    with pytest.raises(RuntimeError, match="Unknown ALEAPP artifacts: nope"):
        aleapp.selected_plugins(["nope"], None)
    with pytest.raises(RuntimeError, match="Unknown ALEAPP profile"):
        aleapp.selected_plugins(None, "nope")


def test_write_profile(tmp_path):
    path = aleapp.write_profile(["get_calllogs"], str(tmp_path / "p.alprofile"))
    assert json.load(open(path)) == {
        "leapp": "aleapp", "format_version": 1, "plugins": ["get_calllogs"],
    }


def test_command():
    cmd = aleapp.command("zip", "/in.zip", "/out", "/p.alprofile", True, True)
    assert cmd[1].endswith("aleapp.py")
    assert cmd[2:] == [
        "-t", "zip", "-i", "/in.zip", "-o", "/out",
        "--custom_output_folder", aleapp.REPORT_FOLDER, "-m", "/p.alprofile",
        "--image_password_env", aleapp.IMAGE_PASSWORD_ENV,
        "--signal_recovery_key_env", aleapp.SIGNAL_KEY_ENV,
    ]
    assert aleapp.command("tar", "/in", "/out")[2:] == [
        "-t", "tar", "-i", "/in", "-o", "/out", "--custom_output_folder", aleapp.REPORT_FOLDER,
    ]


def test_catalog():
    assert aleapp.ALEAPP_VERSION
    assert len(aleapp.MODULES) > 1000
    assert all(set(info) == {"name", "category", "paths"} for info in aleapp.MODULES.values())
    assert "*/com.android.providers.contacts/databases/contact*" in aleapp.MODULES["get_calllogs"]["paths"]
    for plugins in aleapp.PROFILES.values():
        assert set(plugins) <= set(aleapp.MODULES)
