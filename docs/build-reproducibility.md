# Build reproducibility — Mission 006-C

## Scope and provenance

The dependency constraints capture the successful Linux Python 3.11 and
3.12 resolutions in [Actions run 48372878952](https://github.com/LYuuss/Q-CHAIN/actions/runs/48372878952).
The CI action commit SHAs and Docker base digest come from the same run's
checkout/setup and Docker build logs. These are known-good tested inputs,
not a statement that every package is currently free from vulnerabilities.

- `requirements.txt` and `requirements-dev.txt` retain the supported version
  ranges. `constraints-ci.txt` pins the direct and transitive dependencies
  observed in that Linux matrix. Constraints only apply to packages selected
  by the resolver; Docker does not install pytest merely because it is listed.
- Both Python CI jobs use these constraints, run `pip check` and log
  `pip freeze`, then execute the existing pytest and HTTP smoke tests.
- Docker installs runtime requirements with the same constraints and checks
  their consistency. The CI Compose job passes a digest-pinned base image
  through `QCHAIN_PYTHON_IMAGE`; local Compose defaults to `python:3.11-slim`
  and may opt into the same digest. JSON and SQLite startup checks remain
  mandatory.
- CI action tags are replaced by exact commit references. No new workflow
  permissions or external services are introduced.

## Reproduce the tested dependency resolution

In a fresh Python 3.11 or 3.12 environment:

```bash
python -m pip install -c constraints-ci.txt -r requirements.txt -r requirements-dev.txt
python -m pip check
python -m pip freeze
python -m pytest
python scripts/smoke_testnet.py
python scripts/smoke_testnet.py --storage-backend sqlite
```

On the tested Linux CI architecture, the Docker input can be reproduced with:

```bash
QCHAIN_PYTHON_IMAGE=python:3.11-slim@sha256:7032841967d07aa3353905945dc186901c89b6b319c61425f4439f677a4a8a34 docker compose up -d --build --wait
bash scripts/connect_docker_nodes.sh
docker compose down
```

## Maintenance and remaining limits

Update constraints, actions and image digests deliberately in separate PRs:
resolve both supported Python versions in clean environments, review upstream
release/security notices and dependency changes, check the exact new versions
and digests, and rerun the entire CI matrix before merging. Do not retain old
pins indefinitely merely because a previous run passed.

This is a constrained, traceable build, not a fully reproducible binary build.
The hosted runner, Python patch release, package artifact selection and pip
version can still vary. Package hashes and platform-specific lockfiles are
not supplied; the CI digest is validated on the CI architecture, not on all
local platforms. Local installations can use the original compatible ranges.
Dependency consistency checking is not a vulnerability scanner or security
audit. Independent vulnerability review and further modular decomposition of
node/CLI orchestration are still follow-up work.

No consensus, wallet encoding, storage migration or default backend changes.
