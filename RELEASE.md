# Release guide

openNASR releases are built and published by GitHub Actions. The workflow uses
PyPI Trusted Publishing, so the repository does not need a long-lived PyPI API
token.

## One-time repository setup

1. Create a GitHub environment named `pypi`. Requiring a reviewer is
   recommended so a pushed tag cannot publish without explicit approval.
2. In PyPI, add a pending trusted publisher with these values:

   - PyPI project: `openNASR`
   - GitHub owner: `xDecisionSystems`
   - Repository: `openNASR`
   - Workflow: `publish-to-pypi.yml`
   - Environment: `pypi`

The pending publisher can create the first PyPI project when the package name
is still available. PyPI is the authority on package-name availability.

## Release checklist

1. Update `CHANGELOG.md` and set the release version in `core/pyproject.toml`.
   Update component versions and dependency minimums when their contracts change.
2. Run the complete local gate from a clean checkout:

   ```bash
   python -m pytest
   ruff format --check core/openNASR contract archiver api tests benchmarks tools
   ruff check core/openNASR contract archiver api tests benchmarks tools
   MYPYPATH=contract:archiver:api mypy core/openNASR contract/openNASR_contract archiver/openNASR_archiver api/openNASR_api
   python -m build --outdir dist core
   python -m twine check dist/*
   ```

3. Push the release changes to `main` and confirm CI passes.
4. Create and push an annotated tag whose name exactly matches the package
   version:

   ```bash
   git tag -a v2.1.0 -m "openNASR 2.1.0"
   git push origin v2.1.0
   ```

   The tag starts only the **signed deployment release** (`release.yml`): it
   tests the tag, builds the four wheels and the updater, signs the manifest and
   publishes a GitHub release.
5. Confirm the signed GitHub deployment release exists for the same tag.
6. **PyPI is a separate, deliberate step.** In GitHub, open Actions, choose
   "Publish to PyPI", pick the release tag as the ref and run it, then approve the
   `pypi` environment deployment. The workflow rejects a ref that does not equal
   `v` plus the version in `pyproject.toml`, builds once, validates both
   distributions, and publishes the exact artifacts it built.
7. Confirm the release on PyPI and install it in a clean environment.

## Signed deployment releases

The tag also starts `release.yml`. It tests the tag, builds the four project
wheels, and publishes them with `opennasr-update`, dependency locks for the API
and archiver, `manifest.json`, and the Sigstore bundle. The manifest records
the tag, commit, and asset hashes.
Protect release tags with a GitHub tag ruleset. The PyPI workflow never runs from a tag push; it is started by hand (step 6).

### Update an existing systemd guest

Run these commands as root inside the guest. Install a trusted Cosign binary
first. Refresh the updater itself before moving from `v2.0.0` to a release
with dependency locks. The script shipped in `v2.0.0` expects the original
manifest format.

```sh
set -eu
tag=v2.1.0
repo=https://github.com/xDecisionSystems/openNASR
cd "$(mktemp -d)"
for asset in manifest.json manifest.json.sigstore.json opennasr-update; do
  curl --fail --silent --show-error --location --output "$asset" \
    "$repo/releases/download/$tag/$asset"
done
/usr/local/bin/cosign verify-blob --bundle manifest.json.sigstore.json \
  --certificate-identity "$repo/.github/workflows/release.yml@refs/tags/$tag" \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com manifest.json
python3 - <<'PY'
import hashlib
import json
from pathlib import Path

expected = json.loads(Path("manifest.json").read_bytes())["assets"]["opennasr-update"]
if hashlib.sha256(Path("opennasr-update").read_bytes()).hexdigest() != expected:
    raise SystemExit("Updater hash mismatch")
PY
install -m 0755 opennasr-update /usr/local/sbin/opennasr-update
```

Then run the command for the applicable guest.

```sh
export PATH="/usr/local/bin:/usr/local/sbin:$PATH"
/usr/local/sbin/opennasr-update --role api --version v2.1.0
/usr/local/sbin/opennasr-update --role archiver --version v2.1.0
```

The updater pins the signature to the release workflow in this repository at
the exact tag and verifies the selected project wheels before installing them.
For release manifests with dependency locks, pip installs the role's exact
third-party wheel versions with hash checking. DuckDB uses the version
recorded by the guest installer and is installed separately. The original
`v2.0.0` release predates locks and still resolves its other dependencies at
install time. The update probes DuckDB in a
new virtual environment before changing the service's systemd executable.
The API restarts and must pass `/ready`. Use `--ready-url` if the guest listens
on a different port. Before switching the archiver, the updater runs its
read-only `status` command as the service account with the systemd environment
file. If bucket access fails, the current release stays active. The regular
archiver timer picks up the update on its next run.

To restore the previous executable, run `opennasr-update --role api --rollback`
or `opennasr-update --role archiver --rollback` on the applicable guest.
The updater also restores the previous API executable if the readiness check
fails. Archiver rollback remains available during a bucket outage.
Rollback switches code only. Service configuration, cached data, and
archiver state stay in their existing locations. The original installer venv
remains on disk. After a successful switch, the updater removes superseded
release venvs for that role while keeping the active and rollback venvs. It
defers cleanup when an archiver run is in progress.

### Automatic updates

The API and archiver guests each poll GitHub for new signed releases.
`deploy/systemd/` holds a service and timer for each: `openNASR-update.*` (API)
and `openNASR-update-archiver.*` (archiver, the same with `--role archiver`).
The archiver's new release starts on its next daily run; a run in progress is
not interrupted, and a release that fails the archiver's bucket check is not
installed. The timer starts
10 minutes after boot and then every 20 minutes (plus up to 2 minutes of random
delay), and the service runs:

```sh
opennasr-update --role api --latest --min-age 1800
```

`--latest` reads GitHub's newest published release (never a draft or
pre-release) and installs it only when all of these hold. Everything else about
the install is unchanged: the Sigstore signature, the pinned release workflow
and every asset hash are verified, and a release that does not pass `/ready` is
rolled back.

- Its tag is a plain `vX.Y.Z` and is newer than the installed one. The updater
  never moves backwards on its own.
- It was published at least `--min-age` seconds ago (30 minutes here), which
  leaves time to delete a bad release before the guest installs it.
- Automatic updates are not disabled (below).
- That tag has not failed to install in the last 24 hours. A failed automatic
  install is recorded in `/opt/openNASR/api.auto-update-failed` and the
  service run ends in the `failed` state.

Install the units on a guest (as root, once; the updater itself must already be
a release that supports `--latest`). Use the `openNASR-update-archiver` units
on the archiver guest:

```sh
install -m 644 openNASR-update.service openNASR-update.timer /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now openNASR-update.timer
```

To update by hand from inside the guest, use any of these. They share one lock
with the timer, so they cannot overlap:

```sh
systemctl start openNASR-update.service              # same check the timer runs
                                                     # (openNASR-update-archiver.service on the archiver)
opennasr-update --role api --latest                  # now, with no minimum age (--role archiver there)
opennasr-update --role api --version v2.1.41         # a specific release
journalctl -u openNASR-update.service -n 30          # what the last run did
systemctl list-timers openNASR-update.timer          # when it runs next
```

To stop automatic updates, for example during an investigation, create
`/etc/openNASR/auto-update.disabled`; remove it to resume. `opennasr-update
--rollback` creates it too, so the timer does not reinstall the release you
just rolled back. Remove the file once a fixed release is out. Manual
`--version` installs do not create or remove it, so with the timer enabled the
guest still moves on to the newest release at the next run.

### Roll out builder 2

Update the API guest first. Verify readiness and routing against its cached
builder 1 cycles, then update the archiver guest. After the update, use the
active archiver executable with its service account and environment file to
backfill September 3 through November 26, 2026. The backfill writes separate
builder 2 manifests and keeps the existing builder 1 manifests.

Verify all four builder 2 manifests with `tools/verify_bucket.py --zips`,
using the read-only API credentials and a disk-backed scratch directory.
After the API's refresh, check `/v1/airspace/at` for the October 29 cycle at
35.0402, -106.609. It should return Albuquerque Class C alongside the existing
boundaries. Check routing and readiness again.
