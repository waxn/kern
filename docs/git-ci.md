# CI for Kern's git server

Push a `.kern/ci.yml` (or `.kern/ci.yaml`) to a repository and Kern runs it like GitHub Actions: jobs
in containers, logs you can watch live, secrets, artifacts. Open a repository's **Runs** tab to see
runs, start one with **Run**, cancel or re-run. Commits and branches show the status of their latest run.

> CI runs the code in your repositories on the machine that hosts Kern, in containers started through the
> `docker-guard` service (the only one with the host's Docker socket). That is fine for your own projects;
> do not run code you don't trust. Job containers get no memory or CPU limit unless you set one
> (`KERN_CI_DOCKER_MEMORY_MB`), can fill the host's Docker disk, and sit on Docker's default bridge network,
> where they can reach ports the host publishes. Anyone who can push to a repository can run code with its
> CI secrets. Don't want CI? Remove the `ci` and `docker-guard` services from `docker-compose.yml`
> (pipelines are then just queued).

## Pipeline file

```yaml
on:
  push: {branches: ["*"], tags: ["v*"]}   # default: every branch push, no tags. `push: false` turns it off
  manual: true                             # "Run" button in the UI (default true)
image: python:3.13                         # default image of the jobs (KERN_CI_DEFAULT_IMAGE otherwise)
env: {PYTHONUNBUFFERED: "1"}               # for every job
timeout: 20                                # minutes per job (default 30)

jobs:
  test:
    steps:
      - run: pip install -r requirements.txt
      - name: Tests
        run: pytest
        timeout: 10                        # minutes for this step
        env: {LOG_LEVEL: debug}
  build:
    needs: [test]                          # runs after test; skipped if test did not succeed
    image: node:22                         # per job image
    artifacts: [dist/*.apk, reports]       # files kept after the job (globs, relative to the checkout)
    release: true                          # on a tag run that passes: attach the artifacts to the tag's release
    steps:
      - run: ./build.sh
  deploy:
    needs: [build]
    if: {branch: main}                     # or {tag: "v*"}; both = either. Otherwise the job is skipped
    secrets: [DEPLOY_KEY]                  # only listed secrets are injected, as environment variables
    steps:
      - run: ./deploy.sh
```

- `steps` are shell scripts run with `bash -e` (`sh -e` if the image has no bash). A step that exits
  non-zero fails its job and stops it. A step can also be a plain string.
- Jobs run one after another in dependency order. A job whose `needs` did not all succeed is skipped; other
  jobs still run. A run is *failed* if any job failed. Jobs do not share files; use artifacts to keep results.
- `on` can also be `on: push` or `on: [push, manual]` (then only the listed triggers exist).
- Globs: `*` stays within a folder, `**` crosses folders, a folder name collects everything below it.
  Branch/tag patterns use `*` for anything (slashes included) and `?` for one character.
- The file may not use YAML anchors and aliases (`&x` / `*x`): a few bytes of them can stand for megabytes.
  Limits: 256 KB per file, 64 KB per value, 128 KB per `env` section, 4 MB for the whole pipeline once
  every job's `env` is filled in, 50 jobs, 200 steps per job.
- Job and step `env` values are plain text. Names starting with `KERN_` are reserved.
- A mistake in the file (bad YAML, unknown key, unknown `needs`, circle) makes a run with state *error* and
  the message as its reason, instead of running anything.

## GitHub Actions workflows

A repository with no `.kern/ci.yml` can use its `.github/workflows/*.yml` (and `.yaml`) as they are.
`.kern/ci.yml` always wins: add one (even `on: {push: false}` with a dummy job) to stop Kern running the
workflows. Each push runs every workflow whose `on` matches, together in one run; jobs are named
`<file name>.<job id>` (`android.build`). They are translated into the pipeline above, so runs, logs,
secrets, artifacts and releases work the same way.

| Supported | How |
|---|---|
| `on: push` with `branches`, `branches-ignore`, `tags`, `tags-ignore`, `paths`, `paths-ignore` | as on GitHub: only branch filters means no tags and vice versa; path filters use the push's diff (a new branch always runs; tags ignore paths). Patterns use GitHub's [filter syntax](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax#filter-pattern-cheat-sheet): `*` (not `/`), `**` (anything; `**/` any number of folders), `?` (the character before it is optional), `+` (it repeats), `[0-9a-z]` (one character from the list or ranges), `\` escapes; a `!` pattern excludes what earlier patterns matched and a later pattern can include it again. So `v[0-9]+.[0-9]+.[0-9]+` matches `v1.2.3` |
| `on: workflow_dispatch` | the **Run** button (inputs are not supported). `pull_request`, `schedule` etc. never fire |
| `runs-on: ubuntu-*` | the image `KERN_CI_GHA_IMAGE` (default `catthehacker/ubuntu:act-latest`); `container:` (`image`, `env`) picks one per job. Other runners are an error |
| `env`, `defaults.run`, `working-directory`, `shell: bash\|sh`, `timeout-minutes`, `needs`, `name` | step prelude; bash steps use `pipefail` |
| `${{ github.* }}`, `${{ secrets.X }}`, `${{ env.X }}`, `${{ runner.temp\|os\|arch }}` in `run`, `env`, `working-directory` | become shell variables (`${GITHUB_SHA}`), so they do not expand inside single quotes. Only plain references, no functions |
| Other expressions in `run`, `env`, `working-directory` (`${{ github.ref_type == 'tag' && github.ref_name \|\| format('0.1.{0}', github.run_number) }}`) | the operators and functions of `if:` plus `format()`, over `github.*` and `secrets.X`; Kern works them out when the job starts and hands each to the step as a variable (`${KERN_EXPR_1}`), so its value is never read as shell. Status functions belong in `if:` only |
| `if:` on jobs and steps | `==` `!=` `&&` `\|\|` `!`, `startsWith`, `endsWith`, `contains`, `format`, `success()`, `always()` over `github.ref`, `ref_name`, `ref_type`, `sha`, `event_name`, … (steps also `secrets.X` and `env.X`: the workflow's, the job's and the step's own `env`, worked out before the job starts, so values written to `$GITHUB_ENV` are not seen; `hashFiles()` only as the usual `if: hashFiles(...) != ''` of `actions/upload-artifact`, which Kern does anyway: files that do not exist are not kept). **Jobs** also `failure()` and `cancelled()`, judged by the jobs they need (directly or not): without one of these functions a job runs only when all of them succeeded (as `success() && …`); `always()` runs it anyway (cleanup, notifications), `failure()` when one of them failed or ended in an error. `cancelled()` is never true: once a run is cancelled, no further job starts, not even `always()` ones. **Steps**: a step is only reached when the ones before it succeeded, so `always()` does not run after a failure, and `failure()`/`cancelled()` make the job an error |
| `$GITHUB_ENV` (incl. `NAME<<EOF` blocks), `$GITHUB_PATH`, `$GITHUB_OUTPUT`, `$RUNNER_TEMP` | carried from step to step (outputs are written but cannot be read with `steps.x.outputs`) |
| `GITHUB_ACTIONS`, `GITHUB_REF`, `GITHUB_REF_NAME`, `GITHUB_REF_TYPE`, `GITHUB_SHA`, `GITHUB_REPOSITORY`, `GITHUB_EVENT_NAME`, `GITHUB_RUN_ID`, `GITHUB_ACTOR`, `GITHUB_JOB`, `GITHUB_WORKFLOW`, `GITHUB_WORKSPACE`, `RUNNER_OS` | set for every job, next to the `KERN_*` variables |
| Secrets | set them under **Settings → CI secrets** with the same names. As on GitHub, a secret that is not set is empty (the log says so); `GITHUB_TOKEN` is always empty |
| `actions/checkout` | nothing to do: the commit is already there, **without `.git`** (so no `git describe`) |
| `actions/setup-java` (`java-version`, `distribution`) | installs the Eclipse Temurin JDK of that major version (downloaded from adoptium.net, in every run: there is no cache) and sets `JAVA_HOME` and `PATH` for the later steps. Other distributions and exact versions get the latest Temurin of that major version, with a note; `java-version-file` is not supported. The image needs `curl` or `wget` and `tar` |
| `actions/setup-go` (`go-version`: `stable`, `oldstable`, `1.22`, `1.22.x`, `1.22.3`; or `go-version-file`) | installs that Go from go.dev (in every run) and puts its `bin` and `$GOPATH/bin` on `PATH`. Version ranges are not supported. The image needs `curl` or `wget` and `tar` (and a C compiler for `go test -race`) |
| `ANDROID_HOME`, `ANDROID_SDK_ROOT` | as on GitHub's runners, set in every job (an empty folder in the job's temp folder unless the image has an SDK). Once a step accepts the SDK licenses, the Android Gradle plugin downloads the platform and build tools it needs into it |
| other `actions/setup-*`, `gradle/actions/setup-gradle`, `actions/cache` | skipped with a note: the job's image must already have the tool (use `container:`); `./gradlew` fetches Gradle itself |
| `actions/upload-artifact` (`path`) | the job's artifacts (`!` exclusions are ignored, so extra files may be kept) |
| `softprops/action-gh-release` (`files`, with its `if:`) | on a successful tag run, those files are attached to the tag's release. The `if:` is evaluated when the run has finished, with the job's secrets (so `secrets.TOKEN != ''` works); when it is false the job's log says so |
| `docker/login-action`, `docker/metadata-action`, `docker/build-push-action` (`setup-qemu`/`setup-buildx` are skipped) | images are built and pushed with [kaniko](#image-builds), without Docker in the job |
| `uses: ./.github/workflows/x.yml` (a job calling a workflow of the same repository, which has `on: workflow_call`) | that workflow's jobs run in its place, named `<file>.<job>.<called job>`, with the caller's `needs` and `if`; jobs that `needs` the caller wait for all of them. `secrets: inherit` is fine; `with`/`inputs`, other repositories and nested calls are not |
| `services` (`image`, literal `env`, `options` with `--health-*` only) | Docker runner only: the job and its services share a network of their own and services are reached by their name (`db:5432`); `ports` are not published, so not on `localhost`. Kern waits until services with a health check are healthy. Not available while `KERN_CI_DOCKER_NETWORK` is set |

A job Kern cannot run ends as an *error* job whose note and log name the reason; the other jobs still run
and jobs that `needs` it are skipped. That covers other actions (e.g. `actions/download-artifact`),
`strategy`/matrix, job `outputs`, `continue-on-error`, `needs.*`/`matrix.*`/`inputs.*`/`vars.*` expressions,
functions other than those above (`toJSON`, `join`, `hashFiles`, …), and non-Linux runners. Only problems of a
whole workflow (bad YAML or `on`, jobs that need each other in a circle, a file too large) make the run
itself an error. A workflow whose `on` does not match the push is not read beyond `on`.

Kern's own handling of large repositories (workflow files are never edited for Kern):

- **Workflow files**: Kern reads the first 50 (by file name) of a commit. If there are more, every run of
  that commit gets an extra *error* job, `kern-workflows-not-read`, naming the files that were not read
  (and did not run); the others run as usual.
- **Job names**: `<file name>.<job id>` (and `.<called job>`) longer than 64 characters is shortened to its
  first 55 characters plus a hash of the whole name, the same on every run; the run's job list shows the
  full names as titles.
- **Size**: YAML anchors and aliases work as on GitHub, but a workflow may expand to at most 2 MB, an `env`
  section to 128 KB (64 KB per value), and all the jobs of a run to 4 MB: every step repeats the `env`
  sections that apply to it. Beyond that the run is an error that says so.

### Image builds

Jobs have no Docker daemon (they cannot have one without being root on the host). A
`docker/build-push-action` step runs [kaniko](https://github.com/GoogleContainerTools/kaniko) instead: a
container of its own next to the job (same network, same limits, no privileges or mounts) gets a copy of the
job's workspace under `/kaniko/ctx` and builds the Dockerfile there, then pushes the tags.

- `docker/login-action` (`registry`, `username`, `password`; Docker Hub by default) becomes the build's
  registry login. Put the values in **CI secrets**.
- `docker/metadata-action` works out the tags as GitHub does for `type=ref` (branch, tag), `type=semver`
  (`{{version}}`, `{{major}}`, `{{minor}}`, `{{patch}}`; none but `{{version}}` for pre-releases),
  `type=raw` (with `enable={{is_default_branch}}`), `type=sha`, and `flavor` `latest`/`prefix`/`suffix`;
  `steps.<id>.outputs.tags` / `labels` / `version` can be used in the build step.
- `docker/build-push-action`: `context`, `file`, `push`, `tags`, `labels`, `build-args`, `target`,
  `platforms`. `cache-from`/`cache-to` (no cache), `provenance`, `sbom` and the like are noted and
  ignored; `load`, `outputs`, `secrets` and `ssh` make the job an error.
- **Platforms**: kaniko builds for the server's own platform only. A build asking for others (e.g.
  `linux/amd64,linux/arm64`) fails with a message, unless `KERN_CI_BUILD_PLATFORMS=host` on the `ci`
  service, which builds just the server's platform. Careful when the same tags are also pushed by GitHub: a
  single-platform `:latest` from Kern replaces a multi-platform one.
- Image builds need the Docker runner. `KERN_CI_KANIKO_IMAGE` picks the kaniko image (default
  `gcr.io/kaniko-project/executor:v1.24.0-debug`; it must have `/busybox/sh`).

## What a job sees

The files of the pushed commit (no `.git` folder) in the working directory, plus
`CI=1`, `KERN_CI=1`, `KERN_REPO`, `KERN_REF` (full ref), `KERN_BRANCH` or `KERN_TAG`, `KERN_SHA`,
`KERN_RUN_ID`, `KERN_JOB` and `KERN_TRIGGER` (`push`, `manual`, `rerun`). Nothing of Kern's own environment
is passed on. A run only ever sees its own repository and the secrets of that repository.

## Secrets

Repository → **Settings → CI secrets**. Names are letters, digits and `_`, and not one of the variables Kern sets (`CI`, `KERN_REPO`, `KERN_SHA`, …). Values are stored encrypted,
never returned by the API, injected only into jobs that list them, and replaced by `***` in logs (also when
split over several lines of output). A job listing a secret that is not set fails with a message.

## Runs

- A push queues a run for every updated branch/tag whose commit has a pipeline file that matches `on`.
  Deleting a ref queues nothing. A newer push to a branch cancels that branch's queued (not running) runs.
- Cancel a queued or running run, or **Re-run** a finished one (same commit, same pipeline).
- Timeouts: 30 minutes per job by default; no timeout can exceed 6 hours. Waiting for services to become
  healthy counts against the job's timeout and stops at once when the run is cancelled.
- Logs and artifacts are kept for the newest 50 runs of a repository, and deleted with the repository.
- A repository cannot be deleted (409) while one of its runs is queued or running: cancel them or wait until
  they have finished. Renaming is refused while a run is running (queued runs follow the new name).
  Without a running `ci` service queued runs never start, so cancel them before deleting the repository.
- Artifacts: at most `KERN_CI_MAX_ARTIFACT_MB` (500) per job, enforced while the files are copied (a file
  that does not fit is refused from its size, or cut off and removed); the job then ends as an *error*.
  Copying the job's workspace out of its container (for artifacts and image builds) stops at
  `KERN_CI_MAX_WORKSPACE_MB` (4096) and when the job's time is up (at least 2 more minutes for copying
  artifacts), so a job cannot keep the worker busy with a huge (e.g. sparse) file.
- Stopping the worker (`docker compose stop ci`, an update) stops the running job, removes its containers
  and ends the run as an *error* ("The CI worker was stopped …"); run it again afterwards. The `ci` service
  has a `stop_grace_period` of 60 s for that.

## Running it

`docker compose up -d` starts the `ci` service (`entrypoint.sh ci-worker` → `manage.py ci_worker`). It
does not hold the Docker socket itself: the `docker-guard` service does, and passes on only the calls CI
needs, only for containers (and services' bridge networks named `kern-ci-*`) carrying the `kern.ci` label (no privileged mode, mounts, devices, added
capabilities or host namespaces; see `backend/dockerguard-rs/`, a small Rust program in an image of its own;
`notes/dockerguard.py` is the Python reference it is tested against). The worker starts one sibling container per job: the checkout is copied *into* the
container (the worker's own paths mean nothing to the host's Docker), logs are streamed, artifacts copied
out, and the container removed. Missing images are pulled. Containers carry the label `kern.ci=1`; leftovers
of a crash are removed when the worker starts, and runs left *running* by a crash become *error*.
The image used must have `sh`.

| Variable | Default | |
|---|---|---|
| `KERN_CI_RUNNER` | `docker` | `shell` runs steps with bash in a temp folder on the worker's machine (development, tests) |
| `KERN_CI_CONCURRENCY` | `1` | runs at the same time |
| `KERN_CI_DEFAULT_TIMEOUT_MIN` | `30` | job timeout when the pipeline has none |
| `KERN_CI_MAX_TIMEOUT_MIN` | `360` | upper limit for every timeout |
| `KERN_CI_KEEP_RUNS` | `50` | runs kept per repository |
| `KERN_CI_DEFAULT_IMAGE` | `debian:stable-slim` | image of jobs that name none |
| `KERN_CI_MAX_LOG_MB` / `KERN_CI_MAX_ARTIFACT_MB` | `20` / `500` | per job log, per job artifacts |
| `KERN_CI_MAX_WORKSPACE_MB` | `4096` | a job's workspace when it is copied out of the container |
| `KERN_DOCKER_SOCKET` | `/run/kern-docker/docker.sock` | the guard's socket (the `ci` service); the guard itself forwards to `KERN_DOCKER_UPSTREAM` (`/var/run/docker.sock`) |
| `KERN_CI_DOCKER_MEMORY_MB`, `KERN_CI_DOCKER_NETWORK` | unset | optional container limits |

To go back to the Python guard, set the `docker-guard` service to `build: ./backend`, `command: ["ci-guard"]`
and this health check, then `docker compose up -d --build docker-guard`:

```yaml
test: ["CMD", "python", "-c", "import socket;s=socket.socket(socket.AF_UNIX);s.connect('/run/kern-docker/docker.sock');s.sendall(b'GET /_ping HTTP/1.0\\r\\n\\r\\n');assert b' 200 ' in s.recv(200)"]
```

Tests of both guards:

```bash
cd backend/dockerguard-rs && cargo build --release --locked --bins --examples
cd .. && KERN_GUARD_BIN=$PWD/dockerguard-rs/target/release/kern-docker-guard \
  KERN_GUARD_JUDGE=$PWD/dockerguard-rs/target/release/examples/judge python manage.py test notes.test_dockerguard
```

## API

Under `/api/git/repos/<name>/ci/`: `GET runs?ref=&page=`, `POST runs {ref}`, `GET runs/<id>`,
`POST runs/<id>/cancel`, `POST runs/<id>/rerun`, `GET runs/<id>/jobs/<job>/log?offset=` (JSON with the new
`text`, next `offset`, `done`), `GET runs/<id>/artifacts/<job>/<path>`, `GET secrets`,
`PUT|DELETE secrets/<NAME>`, `GET status?shas=a,b` (latest run per commit), `GET pipeline?ref=`.
Other features can call `notes.ci.run_artifacts(run)` for the files of a finished run.

### Publishing releases and webhooks

- A job with `release: true` publishes its artifacts when a **tag** run succeeds: each file is attached
  (by its file name) to the release of that tag, which is created if there isn't one yet
  (see [git-releases.md](git-releases.md)). Branch runs never publish. When two files have the same name
  (`dist/a/app.zip` and `dist/b/app.zip`, or the same name from two jobs), each is attached under its path
  with `-` for `/` (`dist-a-app.zip`), with the job's name in front if that is still not unique, and the
  job's log says so. A file of the same name from an earlier run of the tag is replaced.
- Every finished run is sent to the repository's webhooks that subscribe to **CI run finished**
  (event `ci_run`, payload `{run: {id, status, ref, sha, trigger, pusher, error, started, finished, jobs}}`;
  see [git-mirrors-webhooks.md](git-mirrors-webhooks.md)).

## Example

```yaml
on: {push: {branches: [main], tags: ["v*"]}}
image: python:3.13
jobs:
  test:
    steps:
      - run: pip install -r requirements.txt
      - {name: Tests, run: pytest -q}
  release:
    needs: [test]
    if: {tag: "v*"}
    secrets: [PYPI_TOKEN]
    artifacts: [dist/*.whl]
    steps:
      - run: pip install build twine && python -m build
      - run: twine upload -u __token__ -p "$PYPI_TOKEN" dist/*
```
