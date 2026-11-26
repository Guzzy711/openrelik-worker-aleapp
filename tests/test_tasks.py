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

import base64
import json
import os
import sys
import zipfile

import pytest
from openrelik_worker_common.task_utils import get_input_files

from src import aleapp, tasks

SIGNAL_KEY = "a" * 64


def run(input_path, tmp_path, **config):
    out = tmp_path / "output"
    out.mkdir(exist_ok=True)
    tasks.aleapp_task.send_event = lambda *a, **k: None
    result = tasks.aleapp_task.run(
        input_files=[{"id": 1, "path": input_path, "display_name": os.path.basename(input_path)}],
        output_path=str(out),
        workflow_id="wf",
        task_config=config,
    )
    return json.loads(base64.b64decode(result)), out


def test_full_file_system(ffs_tgz, fake_aleapp, tmp_path):
    result, out = run(ffs_tgz, tmp_path, artifacts=sorted(aleapp.MODULES)[:1])
    args = json.load(open(fake_aleapp))["args"]
    assert args[:4] == ["-t", "gz", "-i", ffs_tgz]
    assert "-m" in args and "-tz" not in args

    files = {f["display_name"]: f for f in result["output_files"]}
    assert set(files) == {"Call Logs.tsv", "ffs_aleapp_timeline.jsonl", "ffs_aleapp_report.zip"}
    assert files["Call Logs.tsv"]["data_type"] == "aleapp:tsv:call_logs"
    assert files["Call Logs.tsv"]["original_path"] == "_TSV Exports/Call Logs.tsv"

    event = json.loads(open(files["ffs_aleapp_timeline.jsonl"]["path"]).readline())
    assert event["@timestamp"] == "2024-08-01T12:30:00+00:00"
    assert event["data_type"] == "aleapp:call_logs"
    names = zipfile.ZipFile(files["ffs_aleapp_report.zip"]["path"]).namelist()
    assert "aleapp_report/_HTML/index.html" in names
    assert not any("_Timeline" in n or "_lava" in n for n in names)

    report = result["task_report"]
    assert "1 artifacts with data, 1 rows, 1 timeline events" in report["summary"]
    assert not [p for p in os.listdir(out) if p.startswith("aleapp-")]


def test_elasticsearch_format_and_switches(ffs_zip, fake_aleapp, tmp_path):
    result, _ = run(ffs_zip, tmp_path, timeline_format=tasks.timeline.FORMAT_ELASTICSEARCH,
                    html_report=False, tsv_files=False)
    assert [f["display_name"] for f in result["output_files"]] == ["ffs_aleapp_timeline_part001.ndjson"]
    path = result["output_files"][0]["path"]
    assert json.loads(open(path).readline()) == {"index": {"_index": "aleapp-ffs"}}


def test_signal_key_goes_through_the_environment(ffs_tar, fake_aleapp, tmp_path):
    result, _ = run(ffs_tar, tmp_path, signal_recovery_key=f" {SIGNAL_KEY} ")
    record = json.load(open(fake_aleapp))
    assert record["signal_key"] == SIGNAL_KEY
    assert SIGNAL_KEY not in record["args"]
    assert SIGNAL_KEY not in json.dumps(result)
    assert "|Signal recovery key|given|" in result["task_report"]["content"]


def test_image_password_goes_through_the_environment(tmp_path, fake_aleapp):
    image = tmp_path / "pixel.E01"
    image.write_bytes(b"EVF")
    result, _ = run(str(image), tmp_path, image_password="secret")
    args = json.load(open(fake_aleapp))["args"]
    assert args[:2] == ["-t", "raw"] and "secret" not in args
    assert "secret" not in json.dumps(result)


def test_aleapp_input_error_with_exit_code_0(ffs_tar, fake_aleapp, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_ALEAPP_SEEKER_ERROR", "1")
    with pytest.raises(RuntimeError, match="(?s)ALEAPP could not read ffs.tar:.*Terminating Program"):
        run(ffs_tar, tmp_path)


def test_aleapp_failure(ffs_tar, fake_aleapp, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_ALEAPP_FAIL", "1")
    with pytest.raises(RuntimeError, match="exited with 2:\nError: could not read input"):
        run(ffs_tar, tmp_path)


def test_no_input(tmp_path):
    with pytest.raises(RuntimeError, match="No Android extraction"):
        tasks.aleapp_task.run(input_files=[], output_path=str(tmp_path), task_config={})


def test_input_filter_takes_both_cases():
    names = ["Pixel.E01", "ffs.tar.gz", "DUMP.ZIP", "userdata.img", "notes.txt", "report.md"]
    files = [{"path": f"/x/{n}", "display_name": n} for n in names]
    kept = get_input_files(None, files, filter=tasks.COMPATIBLE_INPUTS)
    assert [f["display_name"] for f in kept] == names[:4]


def extract(input_path, tmp_path, **config):
    out = tmp_path / "output"
    out.mkdir(exist_ok=True)
    tasks.extract.send_event = lambda *a, **k: None
    result = tasks.extract.run(
        input_files=[{"id": 1, "path": input_path, "display_name": os.path.basename(input_path)}],
        output_path=str(out),
        workflow_id="wf",
        task_config=config,
    )
    return json.loads(base64.b64decode(result)), out


@pytest.mark.parametrize("fixture", ["ffs_tar", "ffs_tgz", "ffs_zip"])
def test_extract_full_file_system(fixture, request, fake_aleapp, tmp_path):
    path = request.getfixturevalue(fixture)
    result, out = extract(path, tmp_path, artifacts=["get_calllogs"])
    [contacts] = result["output_files"]
    assert contacts["original_path"] == "/data/data/com.android.providers.contacts/databases/contacts2.db"
    assert contacts["display_name"] == "contacts2.db"
    assert contacts["data_type"] == "aleapp:file:get_calllogs"
    assert open(contacts["path"], "rb").read() == b"contacts"
    assert "|get_calllogs|1|" in result["task_report"]["content"]
    assert not [p for p in os.listdir(out) if p.startswith("aleapp-")]


def test_extract_needs_a_selection(ffs_tar, fake_aleapp, tmp_path):
    with pytest.raises(RuntimeError, match="Select artifacts or a profile"):
        extract(ffs_tar, tmp_path)


def test_extract_rejects_disk_images(tmp_path, fake_aleapp):
    image = tmp_path / "pixel.E01"
    image.write_bytes(b"EVF")
    with pytest.raises(RuntimeError, match="from a disk image is not supported"):
        extract(str(image), tmp_path, artifacts=["get_calllogs"])


def test_run_aleapp_redacts_secrets(tmp_path, fake_aleapp):
    cmd = [sys.executable, "-c", "print('key is " + SIGNAL_KEY + "')"]
    tail = tasks.run_aleapp(type("T", (), {"send_event": lambda *a, **k: None})(),
                            cmd, dict(os.environ), str(tmp_path / "log"), (SIGNAL_KEY,))
    assert list(tail) == ["key is ********"]
    assert SIGNAL_KEY not in (tmp_path / "log").read_text()
