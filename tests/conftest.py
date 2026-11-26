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

import io
import json
import sqlite3
import sys
import tarfile
import textwrap
import zipfile

import pytest

from src import aleapp

FFS_FILES = {
    "data/data/com.android.providers.contacts/databases/calllog.db": b"sqlite",
    "data/data/com.android.providers.contacts/databases/contacts2.db": b"contacts",
    "data/data/com.google.android.apps.messaging/databases/bugle_db": b"sqlite",
    "system/build.prop": b"ro.build.version.release=14",
}


def _tar(path, files, mode="w"):
    with tarfile.open(path, mode) as archive:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return str(path)


@pytest.fixture
def ffs_tar(tmp_path):
    return _tar(tmp_path / "ffs.tar", FFS_FILES)


@pytest.fixture
def ffs_tgz(tmp_path):
    return _tar(tmp_path / "ffs.tar.gz", FFS_FILES, "w:gz")


@pytest.fixture
def ffs_zip(tmp_path):
    path = tmp_path / "ffs.zip"
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in FFS_FILES.items():
            archive.writestr(name, data)
    return str(path)


def make_tl_db(path, rows):
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE data(key TEXT, activity TEXT, datalist TEXT)")
    db.executemany(
        "INSERT INTO data VALUES(?,?,?)",
        [(key, activity, json.dumps(fields)) for key, activity, fields in rows],
    )
    db.commit()
    db.close()
    return str(path)


TL_ROWS = [
    (
        "2024-08-01 12:30:00",
        "Call Logs",
        {"Call Date": "2024-08-01 12:30:00", "Phone Number": "+4512345678", "Call Type": "Outgoing", "Duration": ""},
    ),
    (
        "2024-08-01 14:00:05+02:00",
        "Google Messages",
        {"Message Timestamp": "2024-08-01 14:00:05+02:00", "Message": "hello", "Direction": "Sent"},
    ),
    ("", "Installed Apps", {"Install Date": "", "Bundle ID": "com.example"}),
]

FAKE_ALEAPP = textwrap.dedent(
    """
    import json, os, sqlite3, sys
    args = sys.argv[1:]
    def arg(flag):
        return args[args.index(flag) + 1] if flag in args else None
    with open(os.environ["FAKE_ALEAPP_ARGS"], "w") as fh:
        json.dump({"args": args, "signal_key": os.environ.get(arg("--signal_recovery_key_env") or "-")}, fh)
    report = os.path.join(arg("-o"), arg("--custom_output_folder"))
    # Like ALEAPP: the report folder exists before the input is read, and an input
    # it can't read ends the run with exit code 0.
    os.makedirs(os.path.join(report, "_HTML"))
    if os.environ.get("FAKE_ALEAPP_SEEKER_ERROR"):
        print("Had an exception in Seeker - see details below. Terminating Program!")
        print("zipfile.BadZipFile: File is not a zip file")
        sys.exit(0)
    if os.environ.get("FAKE_ALEAPP_FAIL"):
        print("Error: could not read input")
        sys.exit(2)
    for folder in ("_TSV Exports", "_Timeline"):
        os.makedirs(os.path.join(report, folder))
    open(os.path.join(report, "_HTML", "index.html"), "w").write("<html></html>")
    open(os.path.join(report, "_lava_artifacts.db"), "w").write("lava")
    with open(os.path.join(report, "_TSV Exports", "Call Logs.tsv"), "w") as fh:
        fh.write("Call Date\\tPhone Number\\n2024-08-01 12:30:00\\t+4512345678\\n")
    db = sqlite3.connect(os.path.join(report, "_Timeline", "tl.db"))
    db.execute("CREATE TABLE data(key TEXT, activity TEXT, datalist TEXT)")
    db.execute("INSERT INTO data VALUES(?,?,?)", ("2024-08-01 12:30:00", "Call Logs",
               json.dumps({"Call Date": "2024-08-01 12:30:00", "Phone Number": "+4512345678"})))
    db.commit()
    print("Processing done")
    """
)


FAKE_SEARCH_FILES = textwrap.dedent(
    """
    import fnmatch, os, shutil, tarfile, zipfile

    class _Seeker:
        def search(self, pattern):
            found = []
            for name in self.names():
                clean = name.lstrip("./")
                if fnmatch.fnmatch("/" + clean, pattern):
                    dest = os.path.join(self.data, clean)
                    os.makedirs(os.path.dirname(dest), exist_ok=True)
                    self.copy(name, dest)
                    found.append(dest)
            return found

    class FileSeekerTar(_Seeker):
        def __init__(self, path, data):
            self.archive, self.data = tarfile.open(path, "r:*"), data
        def names(self):
            return [m.name for m in self.archive.getmembers() if m.isfile()]
        def copy(self, name, dest):
            with self.archive.extractfile(name) as src, open(dest, "wb") as dst:
                shutil.copyfileobj(src, dst)

    class FileSeekerZip(_Seeker):
        def __init__(self, path, data):
            self.archive, self.data = zipfile.ZipFile(path), data
        def names(self):
            return [n for n in self.archive.namelist() if not n.endswith("/")]
        def copy(self, name, dest):
            with self.archive.open(name) as src, open(dest, "wb") as dst:
                shutil.copyfileobj(src, dst)
    """
)


@pytest.fixture
def fake_aleapp(tmp_path, monkeypatch):
    """A stand-in aleapp.py that writes a small report; returns its record file."""
    folder = tmp_path / "aleapp"
    folder.mkdir()
    (folder / "aleapp.py").write_text(FAKE_ALEAPP)
    (folder / "scripts").mkdir()
    (folder / "scripts" / "search_files.py").write_text(FAKE_SEARCH_FILES)
    record = tmp_path / "args.json"
    monkeypatch.setattr(aleapp, "ALEAPP_DIR", str(folder))
    monkeypatch.setattr(aleapp, "ALEAPP_PYTHON", sys.executable)
    monkeypatch.setenv("FAKE_ALEAPP_ARGS", str(record))
    return record
