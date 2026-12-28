# Releasing

[release-please](https://github.com/googleapis/release-please) keeps a release
pull request up to date from the commit messages. Merging it releases:
`.github/workflows/release.yaml` tags `vX.Y.Z`, creates the GitHub release,
publishes `homebase-server` to PyPI and `ghcr.io/nilsfast/homebase` (amd64,
arm64), and merges `main` back into `develop`. Nobody tags or edits versions by
hand.

## Release

1. Work is merged into `develop` and its tests are green.
2. Open a pull request from `develop` into `main` with a title without prefix,
   such as "Release". Merge it with **Create a merge commit**. Squashing loses
   the commit messages and breaks the merge back.
3. The Release workflow tests `main`, then opens or updates the pull request
   `chore(main): release X.Y.Z`.
4. Check its version, `CHANGELOG.md`, `pyproject.toml` and `uv.lock`. Edit the
   changelog there if needed, last thing before merging: a new push to `main`
   rewrites it.
5. Merge it. The pull request has no checks of its own (GitHub starts no
   workflow for it); the tests run on `main` before the tag is made.

The first release is 0.2.0, set by a `Release-As: 0.2.0` line in the commit that
added release-please. Its changelog starts after the tag `v0.0.2`. If the pull
request proposes something else, see [Forcing a version](#forcing-a-version).

## After the first release

Once `homebase-server` 0.2.0 is on PyPI, change these:

- `README.md`, "Install and run": remove the placeholder paragraph; install from
  PyPI.
- `docs/deployment.md`, "pip": remove "package on PyPI is only a placeholder";
  `pip install 'homebase-server[pdf]'`, without `git`.
- `docs/collector.md`, "Running it every 15 minutes": the same for
  `uv tool install`.
- `ROADMAP.md`: remove "The PyPI package does not contain the app" (and the
  "Known bugs" heading if it is then empty).
- This file: remove this section and the paragraph "The first release is 0.2.0".

## Commit messages

| Prefix | Next version (before 1.0) | In the changelog |
| --- | --- | --- |
| `fix:` | 0.2.0 → 0.2.1 | Bug fixes |
| `perf:` | 0.2.0 → 0.2.1 | Performance |
| `revert:` | 0.2.0 → 0.2.1 | Reverts |
| `feat:` | 0.2.0 → 0.3.0 | Features |
| `feat!:`, `fix!:` or a `BREAKING CHANGE:` footer | 0.2.0 → 0.3.0 | Breaking changes |
| `docs:`, `ci:`, `chore:`, `refactor:`, `test:`, `build:` | no release | no |

1.0.0 only comes by [forcing it](#forcing-a-version).

## One-time setup

GitHub, repository `nilsfast/homelab-docs`:

- Settings → Actions → General → Workflow permissions: tick **Allow GitHub
  Actions to create and approve pull requests**.
- Same page, Actions permissions: allow actions from `googleapis`, `astral-sh`
  and `docker`.
- Settings → Environments: `pypi`. A private repository on GitHub Free has
  limited environment settings; the workflow only needs the name.
- Do not require status checks on `main`: the release pull request has none.
- If `develop` is protected, allow GitHub Actions to push to it, or merge `main`
  into it by hand after each release.

PyPI, project `homebase-server` → Manage → Publishing → add a GitHub publisher:

| Field | Value |
| --- | --- |
| Owner | `nilsfast` |
| Repository name | `homelab-docs` |
| Workflow name | `release.yaml` |
| Environment name | `pypi` |

Renaming the workflow file, the environment or the repository breaks publishing
until the publisher matches again.

## Private repository

- **The PyPI package stays public**, with the full source in it.
- The image on ghcr.io is private. Pull it after
  `docker login ghcr.io` with a token that has `read:packages`, or change its
  visibility under the package's settings (public cannot be undone).
- Links from the PyPI page to the repository do not work for others.
- Workflow minutes are paid for beyond the free allowance.

## Check a release

```bash
gh run list --workflow release.yaml --limit 1
gh release view vX.Y.Z
python3.14 -m venv /tmp/check && /tmp/check/bin/pip install homebase-server==X.Y.Z
cd "$(mktemp -d)" && /tmp/check/bin/homebase serve --port 8781
docker run --rm -p 127.0.0.1:8781:8000 ghcr.io/nilsfast/homebase:X.Y.Z
git fetch && git log origin/develop --oneline -3   # has the release commit
```

## When it fails halfway

First choice: **Re-run failed jobs** on the workflow run. Publishing skips files
PyPI already has.

| Failed job | Then |
| --- | --- |
| `test` | Nothing was tagged. Fix on `develop`, merge into `main`. If the release pull request was already merged, the next run tags its merge commit and builds from the fixed head. |
| `release-please` | Check the pull request setting above, re-run. |
| `build`, `pypi`, `docker` | The tag and GitHub release exist. Re-run. If the code or workflow needs a change, it goes out as the next version (`fix:`); a re-run uses the old files. |
| `back-merge` | A conflict. `git switch develop && git pull && git merge origin/main`, resolve, push. |

## Forcing a version

On `develop`, then release as usual:

```bash
git commit --allow-empty -m "chore: release 1.0.0" -m "Release-As: 1.0.0"
```

## Hotfix

Branch from `main`, commit with `fix:`, open a pull request into `main`, merge,
then merge the release pull request. `develop` gets it through the merge back.

## Withdrawing a release

- PyPI: project → Manage → Releases → Options → **Yank**. Do not delete: a
  version number can never be uploaded again.
- Docker: point `latest` back:
  `docker buildx imagetools create -t ghcr.io/nilsfast/homebase:latest ghcr.io/nilsfast/homebase:OLD`
- GitHub: say so in the release notes.
- Then fix forward with a new version.
