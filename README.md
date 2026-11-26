# OpenRelik worker: ALEAPP

Runs [ALEAPP](https://github.com/abrignoni/ALEAPP) (Android Logs, Events, And Protobuf
Parser) on Android extractions in [OpenRelik](https://openrelik.org). The image has
ALEAPP 2026.4.6.

## Inputs

| Input | Files | ALEAPP |
| --- | --- | --- |
| Full file system extraction | `.tar`, `.tar.gz`/`.tgz`, `.zip` | `-t tar`, `-t gz`, `-t zip` |
| Disk image | `.E01`, `.dd`, `.img`, `.raw`, `.001`, `.vmdk`, ... | `-t raw` |

Upload the extraction itself. If a vendor package holds the extraction inside another
archive (as public test images often do), unpack it first and upload the inner file.

## Task: ALEAPP: Android artifacts

Settings:

- **Artifacts**: ALEAPP artifacts to run (all when empty), such as `get_calllogs`.
- **Profile**: a profile that ships with ALEAPP.
- **Timeline format**: Timesketch JSONL (default) or Elasticsearch bulk NDJSON.
- **HTML report** and **TSV per artifact**: switches, on by default.
- **Disk image password**: for an encrypted image.
- **Signal recovery key**: the 64-character key of a Signal on-device backup, to decrypt
  it. Passwords and keys reach ALEAPP through environment variables, and are not written
  to the task report.

Outputs:

- `<input>_aleapp_report.zip`: the ALEAPP HTML report; open `aleapp_report/index.html`.
- One TSV per artifact with data (`aleapp:tsv:<artifact>`).
- `<input>_aleapp_timeline.jsonl`: ALEAPP's timeline as Timesketch JSONL with `@timestamp`,
  `data_type` `aleapp:<artifact>`, and the artifact's columns. As Elasticsearch bulk NDJSON
  it is split in 50 MB parts with `index` actions for `aleapp-<input>`.
- A task report with the run time and the artifacts that returned data.

ALEAPP has no timezone setting: times without an offset are treated as UTC.

## Task: ALEAPP: Extract artifact files

Pulls out the files that selected ALEAPP artifacts read, such as `get_calllogs` (contacts2.db), `get_build` (build.prop), each as
its own OpenRelik file with its original path, for other workers: a SQLite viewer,
Plaso, YARA, hashing. SQLite `-wal` and `-shm` files come along.

- **Artifacts** or **Profile**: what to extract; one of them is required.
- Input: a full file system extraction (tar, tar.gz, zip). Disk images are not supported here.
- Data type `aleapp:file:<artifact>`; the task report counts the files per artifact.

The files are found with ALEAPP's own file search, so they are the files the
ALEAPP task would read.

## Deploy

Add the worker to the OpenRelik `docker-compose.yml`:

```yaml
  openrelik-worker-aleapp:
    container_name: openrelik-worker-aleapp
    image: ghcr.io/guzzy711/openrelik-worker-aleapp:latest
    restart: always
    environment:
      - REDIS_URL=redis://openrelik-redis:6379
    volumes:
      - ./data:/usr/share/openrelik/data
    command: "celery --app=src.app worker --task-events --concurrency=1 --loglevel=INFO -Q openrelik-worker-aleapp"
```

Then `docker compose up -d openrelik-worker-aleapp`. Or use
[openrelik-dfir-stack](https://github.com/Guzzy711/openrelik-dfir-stack), which sets it up
together with the iLEAPP and UAC workers and Elasticsearch.

## The module list

`src/modules.json` lists the ALEAPP artifacts and profiles for the task form. After
changing `ALEAPP_VERSION` in the Dockerfile, regenerate it:

```bash
git clone --depth 1 -b v2026.4.6 https://github.com/abrignoni/ALEAPP.git /tmp/ALEAPP
python3 tools/build_modules.py /tmp/ALEAPP
```

## Test

```bash
uv sync --group test
uv run pytest -s --cov=.
```

## License

Apache 2.0, see [LICENSE](LICENSE). ALEAPP is MIT licensed.
