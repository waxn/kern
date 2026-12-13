"""CI running GitHub Actions workflows (.github/workflows/*.yml): translation, triggers (incl. path
filters), and the shell runner end to end (env, $GITHUB_ENV, conditions, optional secrets, releases)."""
from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase

from notes import ci, ci_gha as gha, ci_pipeline as pl
from notes.test_git_ci import CIBase, DockerRunnerTests

ANDROID = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "android.yml"


def wf(text, fname=".github/workflows/ci.yml"):
    return gha.load(text, fname)


class TranslateTests(SimpleTestCase):
    def test_the_android_workflow_of_this_repository(self):
        w = gha.load(ANDROID.read_text(), ".github/workflows/android.yml")
        on = w["on"]
        self.assertTrue(on["manual"])
        self.assertTrue(gha.push_matches(on, "main", None, ["android/app/x.kt"]))
        self.assertFalse(gha.push_matches(on, "main", None, ["backend/notes/ci.py"]))  # paths filter
        self.assertTrue(gha.push_matches(on, "main", None, None))  # new branch: no diff to filter on
        self.assertFalse(gha.push_matches(on, "feature", None, None))
        self.assertTrue(gha.push_matches(on, None, "android-v1.2", None))
        self.assertFalse(gha.push_matches(on, None, "v1.2", None))

        p = gha.select([w], event="push", tag="android-v1.2")
        (j,) = p["jobs"]
        self.assertEqual((p["format"], p["event"], j["name"], j["title"]), ("github", "push", "android.build", "Android / build"))
        self.assertEqual(j["image"], gha.default_image())
        self.assertEqual(j["secrets"], ["KERN_KEYSTORE_B64", "KERN_KEYSTORE_PASSWORD", "KERN_KEY_ALIAS", "KERN_KEY_PASSWORD"])
        self.assertTrue(j["optional_secrets"])
        self.assertEqual(j["artifacts"], ["android/dist/**/*.apk", "android/dist/*.apk"])
        self.assertEqual((j["release"], j["release_files"]), (True, ["android/dist/*.apk"]))
        self.assertTrue(gha.evaluate(j["release_if"], {"github": {"ref": "refs/tags/android-v1.2"}}))
        self.assertFalse(gha.evaluate(j["release_if"], {"github": {"ref": "refs/heads/main"}}))
        build = next(s for s in j["steps"] if s["name"] == "Build APKs")
        self.assertIn('cd -- "android"', build["run"])
        self.assertIn('export KERN_KEYSTORE_B64="${KERN_KEYSTORE_B64}"', build["run"])
        name = next(s for s in j["steps"] if s["name"] == "Name the APKs")
        self.assertIn('ver="${GITHUB_REF_NAME#android-v}"', name["run"])

    def test_on_forms(self):
        self.assertIsNone(wf("on: pull_request\njobs: {a: {runs-on: ubuntu-latest, steps: [{run: x}]}}")["on"]["push"])
        on = wf("on: [push, workflow_dispatch]\njobs: {}")["on"]
        self.assertTrue(on["manual"])
        self.assertTrue(gha.push_matches(on, "any/branch", None, None))
        self.assertTrue(gha.push_matches(on, None, "anytag", None))  # no filters: branches and tags
        on = wf("on: {push: {tags: ['v*']}}\njobs: {}")["on"]
        self.assertFalse(gha.push_matches(on, "main", None, None))  # tag filters only: no branches
        on = wf("on: {push: {branches: ['release/**', '!release/old*']}}\njobs: {}")["on"]
        self.assertTrue(gha.push_matches(on, "release/1/x", None, None))
        self.assertFalse(gha.push_matches(on, "release/old-1", None, None))
        self.assertFalse(gha.push_matches(on, None, "v1", None))  # branch filters only: no tags
        on = wf("on: {push: {branches-ignore: ['wip/*'], paths-ignore: ['docs/**']}}\njobs: {}")["on"]
        self.assertFalse(gha.push_matches(on, "wip/a", None, None))
        self.assertFalse(gha.push_matches(on, "main", None, ["docs/a.md", "docs/b/c.md"]))
        self.assertTrue(gha.push_matches(on, "main", None, ["docs/a.md", "src/x.py"]))

    def test_select_merges_workflows_and_handles_manual(self):
        a = wf("on: push\njobs: {t: {runs-on: ubuntu-latest, steps: [{run: a}]}}", ".github/workflows/a.yml")
        b = wf("on: [push, workflow_dispatch]\njobs:\n  t: {runs-on: ubuntu-latest, steps: [{run: b}]}\n"
               "  u: {runs-on: ubuntu-latest, needs: t, steps: [{run: c}]}", ".github/workflows/b.yaml")
        p = gha.select([a, b], event="push", branch="main")
        self.assertEqual([j["name"] for j in p["jobs"]], ["a.t", "b.t", "b.u"])
        self.assertEqual(p["jobs"][2]["needs"], ["b.t"])
        m = gha.select([a, b], event="manual")
        self.assertEqual(([j["name"] for j in m["jobs"]], m["on"]["manual"], m["event"]), (["b.t", "b.u"], True, "workflow_dispatch"))
        self.assertFalse(gha.select([a], event="manual")["on"]["manual"])
        self.assertIsNone(gha.select([wf("on: pull_request\njobs: {}")], event="push", branch="main"))
        with self.assertRaisesRegex(pl.PipelineError, "Two workflow files"):
            gha.select([a, wf("on: push\njobs: {t: {runs-on: ubuntu-latest, steps: [{run: a}]}}",
                              ".github/workflows/a.yaml")], event="push", branch="main")

    def test_unsupported_jobs_become_error_jobs_with_a_reason(self):
        base = "on: push\njobs:\n  a:\n    runs-on: ubuntu-latest\n"
        cases = {
            base + "    strategy: {matrix: {x: [1]}}\n    steps: [{run: x}]": "strategy",
            base + "    steps: [{uses: docker/login-action@v3}]": "docker/login-action",
            base + "    steps: [{run: 'echo ${{ matrix.x }}'}]": "matrix.x",
            base + "    steps: [{run: 'echo ${{ toJSON(github) }}'}]": "toJSON",
            base + "    steps: [{run: 'echo ${{ env.A == 1 }}'}]": "env.A",
            base + "    steps: [{run: 'echo ${{ always() }}'}]": "only belong in if",
            base + "    steps: [{run: x, if: failure()}]": "failure",
            base + "    steps: [{run: x, shell: pwsh}]": "pwsh",
            base + "    steps: [{uses: actions/setup-java@v4, with: {java-version-file: .tool-versions}}]": "java-version-file",
            base + "    steps: [{uses: actions/setup-java@v4, with: {distribution: temurin}}]": "java-version is missing",
            base + "    steps: [{uses: actions/setup-java@v4, with: {java-version: 'latest'}}]": "'latest'",
            base + "    steps: [{uses: actions/setup-go@v5, with: {go-version: '>=1.21'}}]": "'>=1.21'",
            base + "    steps: [{uses: actions/setup-go@v5}]": "go-version",
            base + "    steps: [{run: x, if: env.A == runner.os}]": "runner.os",
            base + "    if: env.A == 'x'\n    steps: [{run: x}]": "env.A",
            base + "    steps: [{run: x, if: hashFiles('a') != ''}]": "hashFiles",
            base + "    if: needs.b.result == 'success'\n    steps: [{run: x}]": "needs.b.result",
            "on: push\njobs: {a: {runs-on: windows-latest, steps: [{run: x}]}}": "windows-latest",
            "on: push\njobs: {a: {uses: o/r/.github/workflows/x.yml@main}}": "only workflows of this repository",
            "on: push\njobs: {a: {uses: ./.github/workflows/nope.yml}}": "no workflow",
            "on: push\njobs: {a: {uses: ./.github/workflows/ci.yml}}": "cannot call itself",
            "on: push\njobs: {a: {runs-on: ubuntu-latest, needs: zz, steps: [{run: x}]}}": "zz",
            base + "    services: {db: {image: pg, options: --privileged}}\n    steps: [{run: x}]": "--privileged",
            base + "    services: {db: {image: pg, volumes: ['/:/h']}}\n    steps: [{run: x}]": "volumes",
            base + "    services: {db: {image: pg, env: {A: '${{ secrets.X }}'}}}\n    steps: [{run: x}]": "expressions",
        }
        ok = "  b: {runs-on: ubuntu-latest, steps: [{run: fine}]}\n"
        for text, needle in cases.items():
            with self.subTest(needle):
                p = gha.select([wf(text.replace("jobs: {a:", "jobs: {b: {runs-on: ubuntu-latest, steps: [{run: fine}]}, a:")
                                   if text.startswith("on: push\njobs: {") else text + "\n" + ok)],
                               event="push", branch="main")
                bad = {j["name"]: j for j in p["jobs"]}
                self.assertIn(needle, bad["ci.a"]["unsupported"])
                self.assertIn(".github/workflows/ci.yml", bad["ci.a"]["unsupported"])
                self.assertNotIn("unsupported", bad["ci.b"])  # the other job still runs
        with self.assertRaises(pl.PipelineError):  # problems of the workflow itself still fail the run
            gha.select([wf("on: push\njobs: []")], event="push", branch="main")

    def test_called_workflows_and_services(self):
        caller = wf(ROAMLY_PUBLISH, ".github/workflows/docker-publish.yml")
        tests = wf(ROAMLY_TESTS, ".github/workflows/tests.yml")
        self.assertIsNone(gha.select([tests], event="push", branch="main"))  # tests.yml has no push trigger
        p = gha.select([caller, tests], event="push", branch="main")
        jobs = {j["name"]: j for j in p["jobs"]}
        self.assertEqual(list(jobs), ["docker-publish.test.test", "docker-publish.publish"])
        t = jobs["docker-publish.test.test"]
        self.assertEqual((t["image"], t["title"]), ("python:3.13-slim", "Publish / test / test"))
        self.assertIn('export DATABASE_URL="postgis://roamly:roamly@db:5432/roamly"', t["steps"][1]["run"])
        self.assertEqual(t["services"], [
            {"name": "db", "image": "postgis/postgis:16-3.5", "env": {"POSTGRES_USER": "roamly", "POSTGRES_DB": "roamly"},
             "health": {"cmd": "pg_isready -U roamly", "interval": 5.0, "timeout": 5.0, "retries": 20}},
            {"name": "redis", "image": "redis:8-alpine", "env": {}, "health": None}])
        self.assertEqual(jobs["docker-publish.publish"]["needs"], ["docker-publish.test.test"])
        self.assertNotIn("unsupported", jobs["docker-publish.publish"])  # docker/login-action is understood
        # A called workflow must say on: workflow_call.
        plain = wf("on: push\njobs: {t: {runs-on: ubuntu-latest, steps: [{run: x}]}}", ".github/workflows/tests.yml")
        p = gha.select([caller, plain], event="push", branch="main")
        self.assertIn("workflow_call", p["jobs"][0]["unsupported"])

    def test_expressions(self):
        ctx = {"github": {"ref": "refs/heads/Main", "event_name": "push", "ref_type": "branch"}, "secrets": {"T": "x"}}
        for expr, want in [
            ("github.ref == 'refs/heads/main'", True),  # case-insensitive like GitHub
            ("github.event_name != 'push'", False),
            ("startsWith(github.ref, 'refs/tags/') || github.ref_type == 'branch'", True),
            ("!(contains(github.ref, 'main') && endsWith(github.ref, 'x'))", True),
            ("${{ success() && secrets.T != '' }}", True),
            ("secrets.NOPE", False),
            ("always()", True),
        ]:
            with self.subTest(expr):
                self.assertEqual(gha.evaluate(gha._strip_wrapper(expr), ctx), want)

    def test_format_and_values(self):
        ctx = {"github": {"ref_type": "branch", "ref_name": "main", "run_number": "7"}, "secrets": {}}
        ver = "github.ref_type == 'tag' && github.ref_name || format('0.1.{0}', github.run_number)"
        self.assertEqual(gha.value(ver, ctx), "0.1.7")
        self.assertEqual(gha.value(ver, {"github": {"ref_type": "tag", "ref_name": "v1.2", "run_number": "7"}}), "v1.2")
        self.assertEqual(gha.value("format('{{x}} {1}-{0}', 'a', 2)", ctx), "{x} 2-a")
        self.assertEqual(gha.value("github.ref_type == 'branch'", ctx), "true")
        for bad in ("format('{1}', 'a')", "format('{x}')", "format('a}')"):
            with self.subTest(bad), self.assertRaisesRegex(pl.PipelineError, "format"):
                gha.value(bad, ctx)
        with self.assertRaisesRegex(pl.PipelineError, "at least one"):
            gha._Parser("format()").parse()

    def test_expressions_in_values_are_handed_over_not_written_into_the_script(self):
        p = gha.select([wf("on: push\nenv: {TOP: \"${{ github.ref_name || 'x' }}\"}\njobs:\n  a:\n"
                           "    runs-on: ubuntu-latest\n    steps:\n"
                           "      - {run: 'echo ${{ github.ref_name }}'}\n"
                           "      - env: {V: \"${{ format('{0}-{1}', github.ref_name, secrets.K) }}\"}\n"
                           "        run: \"echo ${{ github.ref_name || 'x' }}\"\n")], event="push", branch="main")
        (j,) = p["jobs"]
        first, second = j["steps"]
        self.assertEqual(first["exprs"], {"KERN_EXPR_1": "github.ref_name || 'x'"})  # top-level env: every step
        self.assertEqual(second["exprs"], {"KERN_EXPR_1": "github.ref_name || 'x'",
                                           "KERN_EXPR_2": "format('{0}-{1}', github.ref_name, secrets.K)"})
        self.assertIn('export V="${KERN_EXPR_2}"', second["run"])
        self.assertIn("echo ${KERN_EXPR_1}", second["run"])  # the same expression shares one variable
        self.assertNotIn("format(", second["run"])
        self.assertEqual(j["secrets"], ["K"])

    def test_queuriosity_style_android_build(self):
        text = ("on: {push: {paths: ['android/**'], tags: ['v*']}, workflow_dispatch: {}}\njobs:\n  build:\n"
                "    runs-on: ubuntu-latest\n    steps:\n      - name: Build\n        working-directory: android\n"
                "        env:\n          QZ_VERSION_CODE: ${{ github.run_number }}\n"
                "          QZ_VERSION_NAME: ${{ github.ref_type == 'tag' && github.ref_name || "
                "format('0.1.{0}', github.run_number) }}\n"
                "          QZ_KEY_PASSWORD: ${{ secrets.ANDROID_KEY_PASSWORD }}\n"
                "        run: ./gradlew --no-daemon assembleRelease\n")
        for kw in ({"event": "manual"}, {"event": "push", "tag": "v1.0"}):
            with self.subTest(**kw):
                (j,) = gha.select([wf(text, ".github/workflows/android.yml")], **kw)["jobs"]
                self.assertNotIn("unsupported", j)
                self.assertIn('export QZ_VERSION_NAME="${KERN_EXPR_1}"', j["steps"][0]["run"])

    def test_container_image_and_job_names(self):
        p = gha.select([wf("on: push\njobs:\n  b:\n    runs-on: self-hosted\n    container: {image: 'node:22', env: {A: '1'}}\n"
                           "    steps: [{run: x}]")], event="push", branch="main")
        self.assertEqual(p["jobs"][0]["image"], "node:22")
        self.assertIn('export A="1"', p["jobs"][0]["steps"][0]["run"])
        with mock.patch.dict("os.environ", {"KERN_CI_GHA_IMAGE": "ubuntu:24.04"}):
            p = gha.select([wf("on: push\njobs: {b: {runs-on: [ubuntu-22.04], steps: [{run: x}]}}")], event="push", branch="m")
            self.assertEqual(p["jobs"][0]["image"], "ubuntu:24.04")


ROAMLY_PUBLISH = """
name: Publish
on: {push: {branches: [main]}, workflow_dispatch: {}}
jobs:
  test:
    uses: ./.github/workflows/tests.yml
    secrets: inherit
  publish:
    needs: test
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: docker/login-action@v4
        with: {username: u, password: p}
"""

ROAMLY_TESTS = """
name: Tests
on: {pull_request: {}, workflow_call: {}}
jobs:
  test:
    runs-on: ubuntu-latest
    container: python:3.13-slim
    services:
      db:
        image: postgis/postgis:16-3.5
        env: {POSTGRES_USER: roamly, POSTGRES_DB: roamly}
        options: >-
          --health-cmd "pg_isready -U roamly"
          --health-interval 5s --health-timeout 5s --health-retries 20
      redis:
        image: redis:8-alpine
    env:
      DATABASE_URL: postgis://roamly:roamly@db:5432/roamly
    steps:
      - uses: actions/checkout@v7
      - run: echo "db at $DATABASE_URL"
"""


WORKFLOW = r"""
name: CI
on:
  push:
    branches: [main]
    tags: ['v*']
    paths-ignore: ['docs/**']
  workflow_dispatch:
env:
  GREETING: hello ${{ github.ref_name }}
defaults:
  run:
    working-directory: sub
jobs:
  test:
    runs-on: ubuntu-latest
    env:
      TOKEN: ${{ secrets.MISSING_TOKEN }}
      QUOTED: 'a "b" $c'
    steps:
      - uses: actions/checkout@v4
      - name: Env
        run: |
          echo "greet=$GREETING sha=${{ github.sha }} type=$GITHUB_REF_TYPE ev=${{ github.event_name }}"
          echo "token=[$TOKEN] quoted=$QUOTED pwd=$(basename "$PWD") ws=$(basename "$GITHUB_WORKSPACE")"
          echo "FROM_STEP=one" >> "$GITHUB_ENV"
          printf 'MULTI<<EOF\nl1\nl2\nEOF\n' >> "$GITHUB_ENV"
          mkdir -p "$RUNNER_TEMP/bin" && printf '#!/bin/sh\necho tool-ran\n' > "$RUNNER_TEMP/bin/mytool" && chmod +x "$RUNNER_TEMP/bin/mytool"
          echo "$RUNNER_TEMP/bin" >> "$GITHUB_PATH"
      - name: Carried
        working-directory: .
        run: echo "carried=$FROM_STEP multi=$(echo "$MULTI" | tr '\n' ,) $(mytool)"
      - name: Only on tags
        if: startsWith(github.ref, 'refs/tags/')
        run: echo tag-only-ran
      - name: Build
        run: mkdir -p dist/debug && echo rel > dist/app.apk && echo dbg > dist/debug/app-debug.apk
      - uses: actions/upload-artifact@v4
        with:
          path: sub/dist/**/*.apk
      - name: Release
        if: startsWith(github.ref, 'refs/tags/v')
        uses: softprops/action-gh-release@v2
        with:
          files: sub/dist/*.apk
  later:
    runs-on: ubuntu-latest
    needs: test
    if: github.ref == 'refs/heads/never'
    steps: [{run: echo nope}]
"""


class GhaRunTests(CIBase):
    def setup_gha(self, name, text=WORKFLOW, extra=None):
        self.make_repo(name)
        work = self.workdir({".github/workflows/ci.yml": text, "sub/.keep": "", **(extra or {})})
        self.run_git("push", "-q", self.url(name), "main", cwd=work)
        return work

    def test_workflow_runs_end_to_end(self):
        from django.contrib.auth.models import User

        from kern import tenancy
        from notes import git_releases, gitwebhooks
        work = self.setup_gha("gh")
        (run,) = self.runs("gh")
        self.assertEqual([j.name for j in run.jobs.all()], ["ci.test", "ci.later"])
        self.assertEqual(run.pipeline["format"], "github")
        self.run_git("tag", "v1.0", cwd=work)
        self.run_git("push", "-q", self.url("gh"), "v1.0", cwd=work)
        with mock.patch.object(gitwebhooks, "emit"), tenancy.use(User.objects.get(username="tester").id):
            self.run_all()
        branch_run, tag_run = self.runs("gh")
        self.assertEqual((branch_run.status, tag_run.status), ("success", "success"), branch_run.error)
        out = self.log(branch_run, "ci.test")
        self.assertIn(f"greet=hello main sha={branch_run.sha} type=branch ev=push", out)
        self.assertIn('token=[] quoted=a "b" $c pwd=sub ws=workspace', out)
        self.assertIn("not set for this repository, so empty: MISSING_TOKEN", out)
        self.assertIn("carried=one multi=l1,l2, tool-ran", out)
        self.assertIn("actions/checkout@v4: skipped", out)
        self.assertNotIn("tag-only-ran", out)
        self.assertIn("step skipped, its condition is false: Only on tags", out)
        self.assertIn("tag-only-ran", self.log(tag_run, "ci.test"))
        self.assertEqual(self.job(branch_run, "ci.later").status, "skipped")
        self.assertEqual(sorted(f.name for f in ci.run_artifacts(branch_run)), ["sub/dist/app.apk", "sub/dist/debug/app-debug.apk"])
        rel = git_releases.Release.objects.get(repo="gh", tag="v1.0")
        self.assertEqual([a.filename for a in rel.assets.all()], ["app.apk"])  # release files only, not debug

    def test_expressions_in_values_run_end_to_end(self):
        text = ("on: push\njobs:\n  a:\n    runs-on: ubuntu-latest\n    steps:\n"
                "      - env:\n          VER: ${{ github.ref_type == 'tag' && github.ref_name || "
                "format('0.1.{0}', github.run_number) }}\n"
                "        run: |\n          echo \"ver=$VER\"\n"
                "          echo \"raw=${{ format('{0}', github.ref_name) }}\"\n")
        work = self.setup_gha("ex", text)
        # A ref name with shell in it stays text: the value reaches the step as a variable.
        self.run_git("tag", "v1.2$(echo-pwned)", cwd=work)
        self.run_git("push", "-q", self.url("ex"), "v1.2$(echo-pwned)", cwd=work)
        self.run_all()
        branch_run, tag_run = self.runs("ex")
        self.assertEqual((branch_run.status, tag_run.status), ("success", "success"), self.log(tag_run, "ci.a"))
        self.assertIn(f"ver=0.1.{branch_run.id}", self.log(branch_run, "ci.a"))
        out = self.log(tag_run, "ci.a")
        self.assertIn("ver=v1.2$(echo-pwned)", out)
        self.assertIn("raw=v1.2$(echo-pwned)", out)

    def test_skipped_actions_echo_their_note_whatever_it_contains(self):
        # NOOP notes say "the job's image ..."; the apostrophe must not end the shell quoting.
        self.setup_gha("noop", "on: push\njobs:\n  a:\n    runs-on: ubuntu-latest\n    steps:\n"
                               "      - uses: actions/setup-node@v4\n      - uses: gradle/actions/setup-gradle@v4\n"
                               "      - run: echo after\n")
        self.run_all()
        (run,) = self.runs("noop")
        out = self.log(run, "ci.a")
        self.assertEqual(run.status, "success", out)
        self.assertIn("actions/setup-node@v4: skipped, the job's image must provide the tool", out)
        self.assertIn("after", out)

    def test_setup_java_installs_the_jdk_and_android_home_is_set(self):
        import os
        import tarfile
        import tempfile
        tmp = Path(tempfile.mkdtemp())
        # A stand-in JDK archive and a curl that serves it (and notes the URL), first on PATH.
        jdk = tmp / "jdk-src" / "jdk-17.0.9+9" / "bin"
        jdk.mkdir(parents=True)
        (jdk / "java").write_text('#!/bin/sh\necho "openjdk version \\"17.0.9\\" fake" >&2\n')
        (jdk / "java").chmod(0o755)
        with tarfile.open(tmp / "jdk.tar.gz", "w:gz") as tf:
            tf.add(tmp / "jdk-src" / "jdk-17.0.9+9", arcname="jdk-17.0.9+9")
        fake = tmp / "fakebin"
        fake.mkdir()
        (fake / "curl").write_text(f'#!/bin/sh\nfor a; do u="$a"; done\necho "$u" > {tmp}/url\n'
                                   f'while [ "$1" != "-o" ]; do shift; done\ncp {tmp}/jdk.tar.gz "$2"\n')
        (fake / "curl").chmod(0o755)
        text = ("on: push\njobs:\n  a:\n    runs-on: ubuntu-latest\n    steps:\n"
                "      - uses: actions/setup-java@v4\n        with: {distribution: zulu, java-version: '17.0.x'}\n"
                "      - run: |\n          java -version\n          echo \"home=$JAVA_HOME\"\n"
                "          echo \"sdk=$ANDROID_HOME same=$ANDROID_SDK_ROOT\"; test -d \"$ANDROID_HOME\"\n")
        with mock.patch.dict(os.environ, {"PATH": f"{fake}:{os.environ['PATH']}"}):
            self.setup_gha("java", text)
            self.run_all()
        (run,) = self.runs("java")
        out = self.log(run, "ci.a")
        self.assertEqual(run.status, "success", out)
        self.assertIn("setup-java: the latest 17 instead of exactly 17.0.x, Temurin instead of zulu", out)
        self.assertIn('openjdk version "17.0.9" fake', out)
        self.assertRegex(out, r"home=\S+/jdk-17\n")
        self.assertRegex(out, r"sdk=(\S+/android-sdk) same=\1")
        self.assertRegex((tmp / "url").read_text(), r"^https://api\.adoptium\.net/v3/binary/latest/17/ga/linux/"
                                                    r"(x64|aarch64)/jdk/hotspot/normal/eclipse$")

    def test_env_in_step_conditions_and_hashfiles_on_uploads(self):
        text = ("on: push\nenv: {TOP: top}\njobs:\n  a:\n    runs-on: ubuntu-latest\n"
                "    env:\n      AMO_SET: ${{ secrets.AMO != '' }}\n      REF: ${{ github.ref_name }}\n"
                "    steps:\n"
                "      - {name: signed, if: env.AMO_SET == 'true', run: echo signing}\n"
                "      - {name: plain, if: \"!env.AMO_SET || env.AMO_SET == 'false'\", run: echo no-keys}\n"
                "      - {name: own, if: env.MINE == 'm' && env.TOP == 'top' && env.REF == 'main', env: {MINE: m}, run: echo own-env}\n"
                "      - uses: actions/upload-artifact@v4\n        if: hashFiles('signed/*.xpi') != ''\n"
                "        with: {path: 'signed/*.xpi'}\n")
        self.setup_gha("envif", text)
        self.run_all()
        (run,) = self.runs("envif")
        out = self.log(run, "ci.a")
        self.assertEqual(run.status, "success", out)
        self.assertIn("step skipped, its condition is false: signed", out)
        self.assertIn("no-keys", out)
        self.assertIn("own-env", out)
        self.assertIn("is left to Kern: files that do not exist are not kept", out)
        self.assertEqual(run.pipeline["jobs"][0]["secrets"], ["AMO"])

    def test_setup_go_installs_go(self):
        import os
        import tarfile
        import tempfile
        tmp = Path(tempfile.mkdtemp())
        gobin = tmp / "src" / "go" / "bin"
        gobin.mkdir(parents=True)
        (gobin / "go").write_text('#!/bin/sh\nif [ "$1" = env ]; then echo "$HOME/go"; else echo "go version fake"; fi\n')
        (gobin / "go").chmod(0o755)
        with tarfile.open(tmp / "go.tar.gz", "w:gz") as tf:
            tf.add(tmp / "src" / "go", arcname="go")
        listing = ('[{"version": "go1.27.5", "stable": true, "files": [{"version": "go1.27.5"}]},'
                   ' {"version": "go1.26.9", "stable": true}, {"version": "go1.22.12"}, {"version": "go1.22.11"},'
                   ' {"version": "go1.28rc1"}]')
        (tmp / "list.json").write_text(listing)
        fake = tmp / "fakebin"
        fake.mkdir()
        (fake / "curl").write_text(f'#!/bin/sh\nfor a; do u="$a"; done\necho "$u" >> {tmp}/urls\n'
                                   f'case "$u" in *mode=json*) cat {tmp}/list.json; exit 0 ;; esac\n'
                                   f'while [ "$1" != "-o" ]; do shift; done\ncp {tmp}/go.tar.gz "$2"\n')
        (fake / "curl").chmod(0o755)
        text = ("on: push\njobs:\n" + "".join(
            f"  {jid}:\n    runs-on: ubuntu-latest\n    steps:\n      - uses: actions/setup-go@v5\n"
            f"        with: {{{w}}}\n      - run: go version\n" for jid, w in
            (("st", "go-version: stable"), ("old", "go-version: oldstable"), ("mod", "go-version-file: go.mod"),
             ("exact", "go-version: '1.22.3'"))))
        with mock.patch.dict(os.environ, {"PATH": f"{fake}:{os.environ['PATH']}"}):
            self.setup_gha("goset", text, {"go.mod": "module x\n\ngo 1.22\n"})
            self.run_all()
        (run,) = self.runs("goset")
        for jid, want in (("st", "go1.27.5"), ("old", "go1.26.9"), ("mod", "go1.22.12"), ("exact", "go1.22.3")):
            with self.subTest(jid):
                out = self.log(run, f"ci.{jid}")
                self.assertEqual(self.job(run, f"ci.{jid}").status, "success", out)
                self.assertIn(f"setup-go: downloading {want} (", out)
                self.assertIn("go version fake", out)
        self.assertRegex((tmp / "urls").read_text(), r"https://go\.dev/dl/go1\.22\.3\.linux-(amd64|arm64)\.tar\.gz")

    def test_rerun_translates_the_workflow_again(self):
        # A run whose steps Kern translated badly (an older Kern) gets today's translation on a re-run.
        self.setup_gha("rr", "on: [push, workflow_dispatch]\njobs:\n  a:\n    runs-on: ubuntu-latest\n"
                             "    steps:\n      - uses: actions/setup-node@v4\n      - run: echo after\n")
        self.run_all()
        (run,) = self.runs("rr")
        old = run.pipeline
        old["jobs"][0]["steps"][0]["run"] = "echo 'broken"
        type(run).objects.filter(pk=run.pk).update(pipeline=old)
        run.refresh_from_db()
        r = self.c.post(f"/api/git/repos/rr/ci/runs/{run.id}/rerun")
        self.assertEqual(r.status_code, 201)
        self.run_all()
        again = self.runs("rr")[-1]
        self.assertEqual((again.trigger, again.status), ("rerun", "success"), self.log(again, "ci.a"))
        self.assertIn("after", self.log(again, "ci.a"))

    def test_paths_ignore_and_kern_file_wins(self):
        work = self.setup_gha("pf")
        self.commit(work, {"docs/readme.md": "x"})
        self.run_git("push", "-q", self.url("pf"), "main", cwd=work)
        self.assertEqual(len(self.runs("pf")), 1)  # only docs changed
        self.commit(work, {"sub/code.txt": "x"})
        self.run_git("push", "-q", self.url("pf"), "main", cwd=work)
        self.assertEqual(len(self.runs("pf")), 2)
        self.commit(work, {".kern/ci.yml": "jobs: {k: {steps: ['echo kern']}}"})
        self.run_git("push", "-q", self.url("pf"), "main", cwd=work)
        self.assertEqual([j.name for j in self.runs("pf")[-1].jobs.all()], ["k"])

    def test_manual_runs_and_errors(self):
        self.setup_gha("man")
        r = self.c.get("/api/git/repos/man/ci/pipeline?ref=main").json()
        self.assertEqual((r["found"], r["manual"], r["jobs"]), (True, True, ["ci.test", "ci.later"]))
        self.assertEqual(self.c.post("/api/git/repos/man/ci/runs", {"ref": "main"}, format="json").status_code, 201)

        self.setup_gha("nodisp", "on: push\njobs: {a: {runs-on: ubuntu-latest, steps: [{run: x}]}}")
        r = self.c.post("/api/git/repos/nodisp/ci/runs", {"ref": "main"}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("workflow_dispatch", r.content.decode())

        self.setup_gha("bad", "on: push\njobs:\n  a: {runs-on: ubuntu-latest, steps: [{uses: foo/bar@v1}]}\n"
                              "  b: {runs-on: ubuntu-latest, steps: [{run: echo b-ran}]}\n"
                              "  c: {runs-on: ubuntu-latest, needs: a, steps: [{run: echo c}]}")
        self.run_all()
        (run,) = self.runs("bad")
        self.assertEqual((run.status, run.error), ("error", ""))
        self.assertEqual([(j.name, j.status) for j in run.jobs.order_by("position")],
                         [("ci.a", "error"), ("ci.b", "success"), ("ci.c", "skipped")])
        self.assertIn("foo/bar@v1", self.job(run, "ci.a").note)
        self.assertIn("cannot run on Kern", self.log(run, "ci.a"))
        self.assertIn("b-ran", self.log(run, "ci.b"))

        self.setup_gha("svc", ROAMLY_TESTS.replace("{pull_request: {}, workflow_call: {}}", "push"))
        self.run_all()
        (run,) = self.runs("svc")
        self.assertEqual(self.job(run, "ci.test").status, "error")
        self.assertIn("services need the Docker runner", self.log(run, "ci.test"))

        self.setup_gha("pr", "on: pull_request\njobs: {a: {runs-on: ubuntu-latest, steps: [{run: x}]}}")
        self.assertEqual(self.runs("pr"), [])


class GhaDockerServicesTests(DockerRunnerTests):
    """Services on the Docker runner: one network per job, each service on it under its own name, health
    waited for, everything removed afterwards."""

    def test_services_get_a_network_aliases_and_are_removed(self):
        self.make_repo("dsv")
        work = self.workdir({".github/workflows/tests.yml": ROAMLY_TESTS.replace("{pull_request: {}, workflow_call: {}}", "push")})
        self.run_git("push", "-q", self.url("dsv"), "main", cwd=work)
        self.fd.images |= {"python:3.13-slim", "postgis/postgis:16-3.5", "redis:8-alpine"}
        self.run_all()
        (run,) = self.runs("dsv")
        out = self.log(run, "tests.test")
        self.assertEqual(run.status, "success", out)
        self.assertIn("service db is healthy", out)
        self.assertIn("db at postgis://roamly:roamly@db:5432/roamly", out)
        (net,) = self.fd.networks
        self.assertTrue(net.startswith("kern-ci-") and self.fd.networks[net]["removed"])
        self.assertEqual(self.fd.networks[net]["cfg"]["Labels"]["kern.ci"], "1")
        by_image = {c["cfg"]["Image"]: c for c in self.fd.containers.values()}
        self.assertEqual(set(by_image), {"python:3.13-slim", "postgis/postgis:16-3.5", "redis:8-alpine"})
        for c in by_image.values():
            self.assertTrue(c["removed"])
            self.assertEqual(c["cfg"]["HostConfig"]["NetworkMode"], net)
        db = by_image["postgis/postgis:16-3.5"]["cfg"]
        self.assertEqual(db["NetworkingConfig"], {"EndpointsConfig": {net: {"Aliases": ["db"]}}})
        self.assertEqual(db["Healthcheck"]["Test"], ["CMD-SHELL", "pg_isready -U roamly"])
        self.assertIn("POSTGRES_DB=roamly", db["Env"])
        self.assertNotIn("Healthcheck", by_image["redis:8-alpine"]["cfg"])

    def test_fixed_network_setting_is_not_bypassed(self):
        self.make_repo("dfx")
        work = self.workdir({".github/workflows/tests.yml": ROAMLY_TESTS.replace("{pull_request: {}, workflow_call: {}}", "push")})
        self.run_git("push", "-q", self.url("dfx"), "main", cwd=work)
        self.fd.images |= {"python:3.13-slim"}
        with mock.patch.dict("os.environ", {"KERN_CI_DOCKER_NETWORK": "locked"}):
            self.run_all()
        (run,) = self.runs("dfx")
        self.assertEqual(self.job(run, "tests.test").status, "error")
        self.assertIn("KERN_CI_DOCKER_NETWORK", self.log(run, "tests.test"))
        self.assertEqual(self.fd.networks, {})


PUBLISH = """
name: Publish
on: {push: {branches: [main], tags: ['v*']}}
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: docker/setup-qemu-action@v4
      - uses: docker/setup-buildx-action@v4
      - uses: docker/login-action@v4
        with:
          username: ${{ secrets.HUB_USER }}
          password: ${{ secrets.HUB_TOKEN }}
      - id: meta
        uses: docker/metadata-action@v6
        with:
          images: ${{ secrets.HUB_USER }}/app
          tags: |
            type=ref,event=branch
            type=semver,pattern={{version}}
            type=semver,pattern={{major}}.{{minor}}
            type=raw,value=latest,enable={{is_default_branch}}
      - uses: docker/build-push-action@v7
        with:
          context: .
          push: true
          tags: ${{ steps.meta.outputs.tags }}
          labels: ${{ steps.meta.outputs.labels }}
          build-args: |
            MODE=ci
          cache-from: type=gha
"""


class ImageTagTests(SimpleTestCase):
    def tags(self, rules, **kw):
        from notes import ci_image as img
        args = {"branch": None, "tag": None, "sha": "0123456789abcdef", "default_branch": "main"} | kw
        return img.compute_tags({"images": "me/app", "tags": rules, "flavor": ""}, **args)

    def test_metadata_rules(self):
        rules = ("type=ref,event=branch\ntype=semver,pattern={{version}}\ntype=semver,pattern={{major}}.{{minor}}\n"
                 "type=raw,value=latest,enable={{is_default_branch}}")
        self.assertEqual(self.tags(rules, branch="main"), ["me/app:main", "me/app:latest"])
        self.assertEqual(self.tags(rules, branch="feat/x"), ["me/app:feat-x"])
        self.assertEqual(self.tags(rules, tag="v1.2.3"), ["me/app:1.2.3", "me/app:1.2", "me/app:latest"])
        self.assertEqual(self.tags(rules, tag="v2.0.0-rc.1"), ["me/app:2.0.0-rc.1"])  # no latest, no 2.0 for a pre-release
        self.assertEqual(self.tags(rules, tag="nightly"), [])
        self.assertEqual(self.tags("type=sha\ntype=ref,event=tag,prefix=v-", tag="x1"), ["me/app:sha-0123456", "me/app:v-x1"])
        self.assertEqual(self.tags("", branch="dev"), ["me/app:dev"])  # metadata-action's default rules

    def test_translation_and_resolve(self):
        from notes import ci_image as img
        p = gha.select([wf(PUBLISH)], event="push", branch="main")
        (j,) = p["jobs"]
        self.assertNotIn("unsupported", j)
        self.assertEqual(j["secrets"], ["HUB_TOKEN", "HUB_USER"])
        (step,) = [s for s in j["steps"] if s.get("build")]
        ctx = {"github": {"sha": "abc"}, "secrets": {"HUB_USER": "Me", "HUB_TOKEN": "tok"}}
        with mock.patch.object(img, "host_platform", return_value="linux/amd64"):
            r = img.resolve(step["build"], j, ctx, branch="main", tag=None, sha="abc1234", default_branch="main")
        self.assertEqual((r["destinations"], r["push"], r["context"], r["file"]), (["me/app:main", "me/app:latest"], True, ".", "Dockerfile"))
        self.assertEqual(r["build_args"], ["MODE=ci"])
        self.assertIn("org.opencontainers.image.revision=abc1234", r["labels"])
        self.assertIn("cache-from has no effect on Kern", r["notes"])
        import base64
        import json as js
        auths = js.loads(base64.b64decode(r["docker_config"]))["auths"]
        self.assertEqual(base64.b64decode(auths["https://index.docker.io/v1/"]["auth"]).decode(), "Me:tok")

    def test_platforms_other_than_this_server_are_refused_unless_allowed(self):
        from notes import ci_image as img
        p = gha.select([wf(PUBLISH.replace("context: .", "context: .\n          platforms: linux/amd64,linux/arm64"))],
                       event="push", branch="main")
        (step,) = [s for s in p["jobs"][0]["steps"] if s.get("build")]
        args = dict(branch="main", tag=None, sha="abc", default_branch="main")
        ctx = {"github": {}, "secrets": {"HUB_USER": "me", "HUB_TOKEN": "t"}}
        with mock.patch.object(img, "host_platform", return_value="linux/amd64"):
            with self.assertRaisesRegex(pl.PipelineError, "KERN_CI_BUILD_PLATFORMS"):
                img.resolve(step["build"], p["jobs"][0], ctx, **args)
            with mock.patch.dict("os.environ", {"KERN_CI_BUILD_PLATFORMS": "host"}):
                r = img.resolve(step["build"], p["jobs"][0], ctx, **args)
        self.assertEqual(r["platform"], "linux/amd64")
        self.assertTrue(any("builds only linux/amd64" in n for n in r["notes"]))

    def test_unsupported_inputs(self):
        for extra, needle in [("load: true", "load"), ("secrets: x", "secrets"), ("context: ../up", "path inside"),
                              ("tags: ${{ steps.nope.outputs.tags }}", "steps.nope")]:
            text = PUBLISH.replace("          cache-from: type=gha", "          " + extra)
            if extra.startswith(("context", "tags")):
                text = PUBLISH.replace("          " + extra.split(":")[0] + ": " + ("." if extra.startswith("context") else "${{ steps.meta.outputs.tags }}"), "          " + extra)
            with self.subTest(extra):
                (j,) = gha.select([wf(text)], event="push", branch="main")["jobs"]
                self.assertIn(needle, j.get("unsupported", ""))


class GhaImageBuildTests(DockerRunnerTests):
    """The build runs in a kaniko container of its own: the workspace is copied in under kaniko/ctx,
    registry logins become its Docker config, the executor gets the tags; everything is removed."""

    def test_build_and_push_with_kaniko(self):
        from notes import ci_image as img
        from notes import ci_runner as rn
        fake_exec = Path(self.fd.dir) / "executor"
        fake_exec.write_text('#!/bin/sh\nfor a in "$@"; do echo "ARG $a"; done\n'
                             'echo "DOCKERFILE $(cat "${PWD%/}/kaniko/ctx/Dockerfile")"\n'
                             'echo "CONFIG $(cat "$DOCKER_CONFIG/config.json")"\n')
        fake_exec.chmod(0o755)
        self.make_repo("img")
        work = self.workdir({".github/workflows/publish.yml": PUBLISH, "Dockerfile": "FROM scratch\n"})
        self.c.put("/api/git/repos/img/ci/secrets/HUB_USER", {"value": "hubuser42"}, format="json")
        self.c.put("/api/git/repos/img/ci/secrets/HUB_TOKEN", {"value": "hubtoken123"}, format="json")
        self.run_git("push", "-q", self.url("img"), "main", cwd=work)
        self.fd.images |= {gha.default_image(), img.kaniko_image()}
        with mock.patch.object(rn, "KANIKO_SHELL", "sh"), mock.patch.object(rn, "KANIKO_EXECUTOR", str(fake_exec)), \
                mock.patch.object(img, "host_platform", return_value="linux/amd64"):
            self.run_all()
        (run,) = self.runs("img")
        out = self.log(run, "publish.build")
        self.assertEqual(run.status, "success", out)
        self.assertIn("ARG --context=dir://", out)
        self.assertIn("/kaniko/ctx", out)
        self.assertIn("ARG --destination=***/app:main", out)  # the user name is a secret, so masked
        self.assertIn("ARG --destination=***/app:latest", out)
        self.assertIn("ARG --build-arg=MODE=ci", out)
        self.assertIn("ARG --custom-platform=linux/amd64", out)
        self.assertNotIn("--no-push", out)
        self.assertIn("DOCKERFILE FROM scratch", out)
        self.assertNotIn("hubuser42", out)
        self.assertIn('CONFIG {"auths": {"https://index.docker.io/v1/": {"auth": "', out)
        self.assertNotIn("hubtoken123", out)
        builds = [c for c in self.fd.containers.values() if c["cfg"]["Image"] == img.kaniko_image()]
        self.assertEqual(len(builds), 1)
        self.assertTrue(builds[0]["removed"])
        self.assertEqual(builds[0]["cfg"]["Labels"]["kern.ci"], "1")
        self.assertEqual(builds[0]["cfg"]["HostConfig"], {})  # no privileges, no mounts

    def test_shell_runner_cannot_build(self):
        with mock.patch.dict("os.environ", {"KERN_CI_RUNNER": "shell"}):
            self.make_repo("imgsh")
            work = self.workdir({".github/workflows/publish.yml": PUBLISH})
            self.c.put("/api/git/repos/imgsh/ci/secrets/HUB_USER", {"value": "hubuser42"}, format="json")
            self.run_git("push", "-q", self.url("imgsh"), "main", cwd=work)
            self.run_all()
        (run,) = self.runs("imgsh")
        self.assertEqual(self.job(run, "publish.build").status, "error")
        self.assertIn("image builds need the Docker runner", self.log(run, "publish.build"))


# ------------------------------------------------------------ v1 hardening


class GhaHardeningTests(SimpleTestCase):
    def test_github_filter_syntax(self):
        on = wf("on: {push: {tags: ['v[0-9]+.[0-9]+.[0-9]+'], branches: ['releases/v?', 'feat/**', '!feat/old*']}}\njobs: {}")["on"]
        self.assertTrue(gha.push_matches(on, None, "v1.2.3", None))
        self.assertTrue(gha.push_matches(on, None, "v10.20.30", None))
        self.assertFalse(gha.push_matches(on, None, "v1.2", None))
        self.assertFalse(gha.push_matches(on, None, "vx.2.3", None))
        self.assertTrue(gha.push_matches(on, "releases/v", None, None))
        self.assertTrue(gha.push_matches(on, "releases/", None, None))  # ? = zero or one of the character before
        self.assertFalse(gha.push_matches(on, "releases/v1", None, None))
        self.assertTrue(gha.push_matches(on, "feat/a/b", None, None))
        self.assertFalse(gha.push_matches(on, "feat/old-1", None, None))
        on = wf("on: {push: {paths: ['**/migrate-*.sql', 'docs/[ab]*.md']}}\njobs: {}")["on"]
        self.assertTrue(gha.push_matches(on, "main", None, ["db/x/migrate-1.sql"]))
        self.assertTrue(gha.push_matches(on, "main", None, ["migrate-1.sql"]))
        self.assertTrue(gha.push_matches(on, "main", None, ["docs/a1.md"]))
        self.assertFalse(gha.push_matches(on, "main", None, ["docs/c1.md", "src/migrate.sql"]))

    def test_alias_amplification_is_refused_but_small_aliases_work(self):
        big = "env:\n  A: &v '" + "x" * 20000 + "'\n" + "".join(f"  B{i}: *v\n" for i in range(499))
        with self.assertRaisesRegex(pl.PipelineError, "too large"):
            wf(big + "on: push\njobs: {}")
        laughs = "a: &a ['xxxxxxxxxx','xxxxxxxxxx','xxxxxxxxxx','xxxxxxxxxx','xxxxxxxxxx','xxxxxxxxxx']\n"
        for i, prev in zip("bcdefghij", "abcdefghi"):
            laughs += f"{i}: &{i} [*{prev},*{prev},*{prev},*{prev},*{prev},*{prev}]\n"
        with self.assertRaisesRegex(pl.PipelineError, "too large once expanded"):
            wf(laughs.replace("a: &a", "name: x\nx: &a") + "on: push\njobs: {}")
        p = gha.select([wf("on: push\nenv: {A: &a hi}\njobs:\n  t:\n    runs-on: ubuntu-latest\n    env: {B: *a}\n"
                           "    steps: [{run: echo $B}]")], event="push", branch="main")
        self.assertIn('export B="hi"', p["jobs"][0]["steps"][0]["run"])

    def test_env_repeated_into_every_step_is_charged_while_translating(self):
        env = "env:\n" + "".join(f"  V{i}: '{'x' * 1000}'\n" for i in range(60))
        steps = "".join("      - run: x\n" for _ in range(200))
        jobs = "".join(f"  j{i}:\n    runs-on: ubuntu-latest\n    steps:\n{steps}" for i in range(3))
        with self.assertRaisesRegex(pl.PipelineError, "too large once expanded"):
            gha.select([wf("on: push\n" + env + "jobs:\n" + jobs)], event="push", branch="main")

    def test_deep_nesting_is_an_error(self):
        with self.assertRaisesRegex(pl.PipelineError, "nested too deeply"):
            wf(b"on: " + b"[" * 5000)
        deep = "(" * 3000 + "true" + ")" * 3000
        p = gha.select([wf(f"on: push\njobs: {{a: {{runs-on: ubuntu-latest, if: \"{deep}\", steps: [{{run: x}}]}}}}")],
                       event="push", branch="main")
        self.assertIn("too long", p["jobs"][0]["unsupported"])

    def test_long_job_names_are_shortened_not_refused(self):
        stem = "a-very-long-workflow-file-name-for-releases"
        text = "on: push\njobs:\n  " + "j" * 60 + ": {runs-on: ubuntu-latest, steps: [{run: x}]}\n" + \
               "  " + "j" * 59 + "k: {runs-on: ubuntu-latest, steps: [{run: x}]}\n"
        p = gha.select([wf(text, f".github/workflows/{stem}.yml")], event="push", branch="main")
        names = [j["name"] for j in p["jobs"]]
        self.assertEqual(len(set(names)), 2)
        for n in names:
            self.assertTrue(pl.JOB_RE.match(n), n)
            self.assertLessEqual(len(n), 64)
        self.assertEqual(p["jobs"][0]["title"], "%s.yml / %s" % (stem, "j" * 60))
        again = gha.select([wf(text, f".github/workflows/{stem}.yml")], event="push", branch="main")
        self.assertEqual([j["name"] for j in again["jobs"]], names)  # the same on every run

    def test_status_functions_in_job_conditions(self):
        ctx = {"github": {}}
        self.assertFalse(gha.job_condition(None, ctx, {"a": "failed"}))
        self.assertTrue(gha.job_condition("always()", ctx, {"a": "failed"}))
        self.assertTrue(gha.job_condition("failure()", ctx, {"a": "success", "b": "error"}))
        self.assertFalse(gha.job_condition("failure()", ctx, {"a": "success"}))
        self.assertFalse(gha.job_condition("cancelled()", ctx, {"a": "failed"}))
        self.assertTrue(gha.job_condition("success() && github.ref == ''", {"github": {"ref": ""}}, {"a": "success"}))
        self.assertFalse(gha.job_condition("github.ref == ''", {"github": {"ref": ""}}, {"a": "skipped"}))
        p = gha.select([wf("on: push\njobs: {a: {runs-on: ubuntu-latest, steps: [{run: x, if: failure()}]}}")],
                       event="push", branch="main")
        self.assertIn("only supported in a job's if", p["jobs"][0]["unsupported"])


F4 = """
on: push
jobs:
  a: {runs-on: ubuntu-latest, steps: [{run: 'exit 3'}]}
  b: {runs-on: ubuntu-latest, needs: a, steps: [{run: echo b}]}
  cleanup: {runs-on: ubuntu-latest, needs: a, if: always(), steps: [{run: echo cleanup-ran}]}
  onfail: {runs-on: ubuntu-latest, needs: b, if: failure(), steps: [{run: echo onfail-ran}]}
  happy: {runs-on: ubuntu-latest, needs: a, if: success(), steps: [{run: echo nope}]}
"""

RELEASE_IF = """
on: {push: {tags: ['v*']}}
jobs:
  r:
    runs-on: ubuntu-latest
    steps:
      - run: echo a > app.txt
      - uses: softprops/action-gh-release@v2
        if: secrets.TOKEN != ''
        with: {files: app.txt}
"""


class GhaHardeningRunTests(CIBase):
    setup_gha = GhaRunTests.setup_gha

    def test_job_level_always_and_failure(self):
        self.setup_gha("f4", F4)
        self.run_all()
        (run,) = self.runs("f4")
        st = {j.name: j.status for j in run.jobs.all()}
        self.assertEqual(st, {"ci.a": "failed", "ci.b": "skipped", "ci.cleanup": "success", "ci.onfail": "success",
                              "ci.happy": "skipped"})
        self.assertEqual(run.status, "failed")
        self.assertIn("cleanup-ran", self.log(run, "ci.cleanup"))

    def test_release_condition_sees_the_secrets(self):
        from django.contrib.auth.models import User

        from kern import tenancy
        from notes import git_releases, gitwebhooks
        work = self.setup_gha("relif", RELEASE_IF)
        for tag, secret in (("v1", None), ("v2", "tok")):
            if secret:
                self.c.put("/api/git/repos/relif/ci/secrets/TOKEN", {"value": secret}, format="json")
            self.run_git("tag", tag, cwd=work)
            self.run_git("push", "-q", self.url("relif"), tag, cwd=work)
            with mock.patch.object(gitwebhooks, "emit"), tenancy.use(User.objects.get(username="tester").id):
                self.run_all()
        r1, r2 = self.runs("relif")
        self.assertEqual((r1.status, r2.status), ("success", "success"))
        self.assertFalse(git_releases.Release.objects.filter(repo="relif", tag="v1").exists())
        self.assertIn("condition is false", self.log(r1, "ci.r"))
        rel = git_releases.Release.objects.get(repo="relif", tag="v2")
        self.assertEqual([a.filename for a in rel.assets.all()], ["app.txt"])

    def test_more_workflow_files_than_kern_reads(self):
        extra = {f".github/workflows/w{i:02d}.yml": "on: workflow_dispatch\njobs: {t: {runs-on: ubuntu-latest, steps: [{run: x}]}}"
                 for i in range(51)}
        self.setup_gha("many", "on: push\njobs: {t: {runs-on: ubuntu-latest, steps: [{run: echo ran}]}}", extra)
        (run,) = self.runs("many")
        self.assertEqual(run.status, "queued")
        self.assertEqual([j.name for j in run.jobs.order_by("position")], ["ci.t", gha.NOTICE_JOB])
        self.run_all()
        run.refresh_from_db()
        self.assertEqual(self.job(run, "ci.t").status, "success")
        notice = self.job(run, gha.NOTICE_JOB)
        self.assertEqual(notice.status, "error")
        self.assertIn("w49.yml, w50.yml", notice.note)
