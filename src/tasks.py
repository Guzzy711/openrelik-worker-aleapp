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
import os
import shutil
import subprocess
import tempfile
import time
import zipfile
from collections import Counter, deque
from pathlib import Path

from openrelik_common import telemetry
from openrelik_worker_common.file_utils import create_output_file
from openrelik_worker_common.reporting import MarkdownTable, Priority, Report
from openrelik_worker_common.task_utils import create_task_result, get_input_files

from . import aleapp, timeline
from .app import celery

TASK_NAME = "openrelik-worker-aleapp.tasks.aleapp"
COMPATIBLE_INPUTS = {
    "data_types": [],
    "mime_types": [],
    "filenames": aleapp.COMPATIBLE_FILENAMES,
}
PROFILE_CHOICES = [aleapp.PROFILE_ALL] + sorted(aleapp.PROFILES)
PROGRESS_SECONDS = 30
LOG_TAIL = 40
# Left out of the report zip: the timeline is its own output, LAVA is not used.
ZIP_SKIP = ("_Timeline", "_lava_artifacts.db", "_lava_data.lava")

TASK_METADATA = {
    "display_name": "ALEAPP: Android artifacts",
    "description": (
        f"Run ALEAPP {aleapp.ALEAPP_VERSION} on an Android full file system extraction"
        " (tar, tar.gz, zip or disk image). Writes the HTML report, a TSV per artifact,"
        " and a timeline for Timesketch or Elasticsearch."
    ),
    "task_config": [
        {
            "name": "artifacts",
            "label": "Artifacts",
            "description": "ALEAPP artifacts to run; all when empty. Overrides the profile.",
            "type": "autocomplete",
            "items": list(aleapp.MODULES),
            "required": False,
        },
        {
            "name": "profile",
            "label": "Profile",
            "description": "An ALEAPP profile: a set of artifacts that ships with ALEAPP.",
            "type": "select",
            "items": PROFILE_CHOICES,
            "required": False,
        },
        {
            "name": "timeline_format",
            "label": "Timeline format",
            "description": (
                "Timesketch JSONL (default, with @timestamp, works with the"
                " Elasticsearch worker too) or Elasticsearch bulk NDJSON."
            ),
            "type": "select",
            "items": timeline.FORMATS,
            "required": False,
        },
        {
            "name": "html_report",
            "label": "HTML report (zip)",
            "description": "Add the ALEAPP HTML report as a zip file.",
            "type": "switch",
            "value": True,
            "required": False,
        },
        {
            "name": "tsv_files",
            "label": "TSV per artifact",
            "description": "Add each artifact's TSV export as a file.",
            "type": "switch",
            "value": True,
            "required": False,
        },
        {
            "name": "image_password",
            "label": "Disk image password",
            "description": "Password of an encrypted disk image.",
            "type": "text",
            "required": False,
        },
        {
            "name": "signal_recovery_key",
            "label": "Signal recovery key",
            "description": (
                "The 64-character recovery key of a Signal on-device backup, to decrypt it."
                " Without it the backup is listed but not decrypted."
            ),
            "type": "text",
            "required": False,
        },
    ],
}


def _split(value) -> list[str]:
    """A list from an autocomplete (list) or text (comma separated) field."""
    if not value:
        return []
    if isinstance(value, str):
        value = value.split(",")
    return [v.strip() for v in value if v and v.strip()]


def _switch(value, default: bool = True) -> bool:
    if value is None or value == "":
        return default
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def _base_name(name: str) -> str:
    lower = name.lower()
    for ext in list(aleapp.ARCHIVES) + list(aleapp.IMAGES):
        if lower.endswith(ext):
            return name[: -len(ext)]
    return name


def _rows(tsv: Path) -> int:
    with open(tsv, "rb") as handle:
        return max(sum(1 for _ in handle) - 1, 0)


def run_aleapp(task, cmd: list[str], env: dict, log_path: str, secrets=()) -> deque:
    """Run ALEAPP, sending progress; returns the last lines of its output.

    Secrets (passwords, keys) are blanked out of the output that is kept.
    """
    secrets = [secret for secret in secrets if secret]
    tail = deque(maxlen=LOG_TAIL)
    last_progress = time.monotonic()
    with open(log_path, "w", encoding="utf-8") as log, subprocess.Popen(
        cmd,
        cwd=aleapp.ALEAPP_DIR,
        env=env,
        # Nothing to type into: a prompt fails at once instead of waiting.
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
    ) as process:
        for line in process.stdout:
            for secret in secrets:
                line = line.replace(secret, "********")
            log.write(line)
            if line.strip():
                tail.append(line.rstrip())
            if time.monotonic() - last_progress > PROGRESS_SECONDS:
                task.send_event("task-progress", data={"aleapp": tail[-1] if tail else ""})
                last_progress = time.monotonic()
    if process.returncode:
        raise RuntimeError(
            f"ALEAPP exited with {process.returncode}:\n" + "\n".join(tail)
        )
    return tail


def zip_report(report_dir: Path, zip_path: str) -> None:
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
        for path in sorted(report_dir.rglob("*")):
            relative = path.relative_to(report_dir)
            if relative.parts[0] in ZIP_SKIP or not path.is_file():
                continue
            archive.write(path, f"{report_dir.name}/{relative.as_posix()}")


def write_timeline(tl_db: Path, output_format: str, source: str, base: str, new_output):
    """Timeline files from tl.db; returns (output files, events, skipped rows)."""
    outputs = []
    suffix = ".ndjson" if output_format == timeline.FORMAT_ELASTICSEARCH else ".jsonl"

    def new_file(part: int) -> str:
        name = f"{base}_aleapp_timeline"
        if output_format == timeline.FORMAT_ELASTICSEARCH:
            name += f"_part{part:03d}"
        output = new_output(name + suffix, "aleapp:timeline")
        outputs.append(output)
        return output.path

    writer = timeline.Writer(output_format, source, new_file)
    skipped = 0
    try:
        for event in timeline.read_events(str(tl_db)):
            if event is None:
                skipped += 1
            else:
                writer.write(event)
    finally:
        writer.close()
    return outputs, writer.events, skipped


@celery.task(bind=True, name=TASK_NAME, metadata=TASK_METADATA)
def aleapp_task(
    self,
    pipe_result: str = None,
    input_files: list = None,
    output_path: str = None,
    workflow_id: str = None,
    task_config: dict = None,
) -> str:
    """Run ALEAPP on each Android extraction."""
    task_config = task_config or {}
    input_files = get_input_files(pipe_result, input_files or [], filter=COMPATIBLE_INPUTS)
    telemetry.add_attribute_to_current_span("input_files", input_files)
    telemetry.add_attribute_to_current_span("workflow_id", workflow_id)
    if not input_files:
        raise RuntimeError(
            "No Android extraction in the input files: a tar, tar.gz, zip or disk image"
            " of a full file system extraction."
        )

    plugins = aleapp.selected_plugins(
        _split(task_config.get("artifacts")), task_config.get("profile")
    )
    output_format = task_config.get("timeline_format") or timeline.FORMAT_TIMESKETCH
    html_report = _switch(task_config.get("html_report"))
    tsv_files = _switch(task_config.get("tsv_files"))
    image_password = task_config.get("image_password") or None
    signal_key = (task_config.get("signal_recovery_key") or "").strip() or None

    output_files = []
    reports = []
    for input_file in input_files:
        name = input_file.get("display_name") or os.path.basename(input_file["path"])
        base = _base_name(name)

        def new_output(display_name, data_type, original_path=None):
            output = create_output_file(
                output_path,
                display_name=display_name,
                data_type=data_type,
                original_path=original_path,
                source_file_id=input_file.get("id"),
            )
            output_files.append(output.to_dict())
            return output

        kind = aleapp.input_type(name)
        self.send_event("task-progress", data={"file": name, "input": kind})
        work = Path(tempfile.mkdtemp(prefix="aleapp-", dir=output_path))
        started = time.monotonic()
        try:
            profile_path = (
                aleapp.write_profile(plugins, str(work / "selected.alprofile"))
                if plugins
                else None
            )
            out_dir = work / "out"
            out_dir.mkdir()
            env = dict(os.environ)
            if image_password:
                env[aleapp.IMAGE_PASSWORD_ENV] = image_password
            if signal_key:
                env[aleapp.SIGNAL_KEY_ENV] = signal_key
            cmd = aleapp.command(
                kind, input_file["path"], str(out_dir), profile_path,
                bool(image_password), bool(signal_key),
            )
            tail = run_aleapp(
                self, cmd, env, str(work / "aleapp.log"), (image_password, signal_key)
            )
            report_dir = out_dir / aleapp.REPORT_FOLDER
            produced = (report_dir / "_TSV Exports").is_dir()
            if not produced and any(m in line for line in tail for m in aleapp.INPUT_ERRORS):
                raise RuntimeError(f"ALEAPP could not read {name}:\n" + "\n".join(tail))
            if not report_dir.is_dir():
                raise RuntimeError("ALEAPP wrote no report:\n" + "\n".join(tail))
            run_time = time.monotonic() - started

            artifacts = {}
            for tsv in sorted((report_dir / "_TSV Exports").glob("*.tsv")):
                artifacts[tsv.stem] = _rows(tsv)
                if tsv_files:
                    output = new_output(
                        tsv.name,
                        f"aleapp:tsv:{timeline.slug(tsv.stem)}",
                        f"_TSV Exports/{tsv.name}",
                    )
                    shutil.move(tsv, output.path)

            events = skipped = 0
            tl_db = report_dir / "_Timeline" / "tl.db"
            if tl_db.is_file():
                _, events, skipped = write_timeline(
                    tl_db, output_format, base, base, new_output
                )

            if html_report:
                output = new_output(f"{base}_aleapp_report.zip", "aleapp:report:html")
                zip_report(report_dir, output.path)
        finally:
            shutil.rmtree(work, ignore_errors=True)

        report = Report(f"ALEAPP: {name}")
        report.summary = (
            f"ALEAPP {aleapp.ALEAPP_VERSION}: {len(artifacts)} artifacts"
            f" with data, {sum(artifacts.values())} rows, {events} timeline events"
        )
        section = report.add_section()
        section.add_header("Run")
        table = MarkdownTable(["Field", "Value"])
        for field, value in (
            ("Input", name),
            ("Input type", f"-t {kind}"),
            ("ALEAPP", aleapp.ALEAPP_VERSION),
            ("Artifacts selected", str(len(plugins)) if plugins else "all"),
            ("Signal recovery key", "given" if signal_key else "not given"),
            ("Run time", f"{run_time:.0f} s"),
            ("Timeline", f"{events} events ({output_format})"),
            ("Timeline rows without a readable time", str(skipped)),
        ):
            table.add_row([field, value])
        section.add_table(table)
        section = report.add_section()
        section.add_header(f"Artifacts with data ({len(artifacts)})")
        if artifacts:
            table = MarkdownTable(["Artifact", "Rows"])
            for artifact, rows in sorted(artifacts.items(), key=lambda kv: -kv[1]):
                table.add_row([artifact, str(rows)])
            section.add_table(table)
        else:
            report.priority = Priority.MEDIUM
            section.add_paragraph("No artifact returned data. Last ALEAPP output:")
            section.add_code_block("\n".join(tail))
        reports.append(report)

    task_report = reports[0]
    if len(reports) > 1:
        task_report = Report(f"ALEAPP ({len(reports)} inputs)")
        task_report.summary = "; ".join(r.summary for r in reports)
        for file_report in reports:
            section = task_report.add_section()
            section.add_header(file_report.title)
            section.add_paragraph(file_report.summary)
    return create_task_result(
        output_files=output_files,
        workflow_id=workflow_id,
        task_report=task_report.to_dict(),
    )


EXTRACT_TASK_NAME = "openrelik-worker-aleapp.tasks.extract"
EXTRACT_TASK_METADATA = {
    "display_name": "ALEAPP: Extract artifact files",
    "description": (
        "Extract the source files that selected ALEAPP artifacts read (mmssms.db,"
        " contacts2.db, ...) from an Android full file system extraction, as separate"
        " files with their original paths."
    ),
    "task_config": [
        {
            "name": "artifacts",
            "label": "Artifacts",
            "description": "ALEAPP artifacts whose source files to extract, such as get_calllogs.",
            "type": "autocomplete",
            "items": list(aleapp.MODULES),
            "required": False,
        },
        {
            "name": "profile",
            "label": "Profile",
            "description": "Or every artifact of an ALEAPP profile.",
            "type": "select",
            "items": sorted(aleapp.PROFILES),
            "required": False,
        },
    ],
}
SEEK_SCRIPT = str(Path(__file__).with_name("leapp_seek.py"))


def seek_files(task, kind, input_path, patterns, work: Path) -> list[dict]:
    """Copy out the files matching patterns with ALEAPP's own file seekers."""
    request = work / "seek.json"
    request.write_text(json.dumps({
        "type": kind,
        "input": input_path,
        "data_folder": str(work / "files"),
        "patterns": patterns,
        "result": str(work / "found.json"),
    }))
    run_aleapp(task, [aleapp.ALEAPP_PYTHON, SEEK_SCRIPT, str(request)], dict(os.environ),
               str(work / "seek.log"))
    return json.loads((work / "found.json").read_text())


@celery.task(bind=True, name=EXTRACT_TASK_NAME, metadata=EXTRACT_TASK_METADATA)
def extract(
    self,
    pipe_result: str = None,
    input_files: list = None,
    output_path: str = None,
    workflow_id: str = None,
    task_config: dict = None,
) -> str:
    """Extract the source files of selected ALEAPP artifacts."""
    task_config = task_config or {}
    input_files = get_input_files(pipe_result, input_files or [], filter=COMPATIBLE_INPUTS)
    telemetry.add_attribute_to_current_span("input_files", input_files)
    if not input_files:
        raise RuntimeError("No Android extraction in the input files.")
    plugins = aleapp.selected_plugins(
        _split(task_config.get("artifacts")), task_config.get("profile")
    )
    if not plugins:
        raise RuntimeError("Select artifacts or a profile to extract.")
    # Each pattern belongs to the first selected artifact that has it.
    pattern_artifact = {}
    for plugin in plugins:
        for pattern in aleapp.MODULES[plugin]["paths"]:
            pattern_artifact.setdefault(pattern, plugin)

    output_files = []
    sections = []
    for input_file in input_files:
        name = input_file.get("display_name") or os.path.basename(input_file["path"])
        kind = aleapp.input_type(name)
        if kind == "raw":
            raise RuntimeError(
                f"{name}: extracting files from a disk image is not supported; use a tar"
                " or zip extraction, or run 'ALEAPP: Android artifacts'."
            )
        self.send_event("task-progress", data={"file": name})
        work = Path(tempfile.mkdtemp(prefix="aleapp-", dir=output_path))
        per_artifact = Counter()
        try:
            found = seek_files(self, kind, input_file["path"], list(pattern_artifact), work)
            data_folder = work / "files"
            seen = set()
            for item in found:
                path = Path(item["path"])
                if path in seen:
                    continue
                seen.add(path)
                artifact = pattern_artifact[item["pattern"]]
                per_artifact[artifact] += 1
                output = create_output_file(
                    output_path,
                    display_name=path.name,
                    original_path="/" + path.relative_to(data_folder).as_posix(),
                    data_type=f"aleapp:file:{timeline.slug(artifact)}",
                    source_file_id=input_file.get("id"),
                )
                shutil.move(path, output.path)
                output_files.append(output.to_dict())
        finally:
            shutil.rmtree(work, ignore_errors=True)
        sections.append((name, per_artifact))

    report = Report(f"ALEAPP file extraction ({len(output_files)} files)")
    report.summary = f"Extracted {len(output_files)} files for {len(plugins)} artifacts."
    for name, per_artifact in sections:
        section = report.add_section()
        section.add_header(name)
        table = MarkdownTable(["Artifact", "Files"])
        for plugin in plugins:
            table.add_row([plugin, str(per_artifact.get(plugin, 0))])
        section.add_table(table)
    return create_task_result(
        output_files=output_files,
        workflow_id=workflow_id,
        task_report=report.to_dict(),
    )
