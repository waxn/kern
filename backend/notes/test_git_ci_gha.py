"""CI running GitHub Actions workflows (.github/workflows/*.yml): translation, triggers (incl. path
filters), and the shell runner end to end (env, $GITHUB_ENV, conditions, optional secrets, releases)."""
from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase

from notes import ci, ci_gha as gha, ci_pipeline as pl
from notes.test_git_ci import CIBase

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

    def test_unsupported_features_are_errors_with_a_reason(self):
        base = "on: push\njobs:\n  a:\n    runs-on: ubuntu-latest\n"
        cases = {
            base + "    strategy: {matrix: {x: [1]}}\n    steps: [{run: x}]": "strategy",
            base + "    steps: [{uses: docker/login-action@v3}]": "docker/login-action",
            base + "    steps: [{run: 'echo ${{ matrix.x }}'}]": "matrix.x",
            base + "    steps: [{run: 'echo ${{ format(1) }}'}]": "plain references",
            base + "    steps: [{run: x, if: failure()}]": "failure",
            base + "    steps: [{run: x, shell: pwsh}]": "pwsh",
            base + "    if: needs.b.result == 'success'\n    steps: [{run: x}]": "needs.b.result",
            "on: push\njobs: {a: {runs-on: windows-latest, steps: [{run: x}]}}": "windows-latest",
            "on: push\njobs: {a: {uses: o/r/.github/workflows/x.yml@main}}": "reusable",
            "on: push\njobs: {a: {runs-on: ubuntu-latest, needs: zz, steps: [{run: x}]}}": "zz",
        }
        for text, needle in cases.items():
            with self.subTest(needle), self.assertRaises(pl.PipelineError) as cm:
                gha.select([wf(text)], event="push", branch="main")
            self.assertIn(needle, str(cm.exception))
            self.assertIn(".github/workflows/ci.yml", str(cm.exception))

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

    def test_container_image_and_job_names(self):
        p = gha.select([wf("on: push\njobs:\n  b:\n    runs-on: self-hosted\n    container: {image: 'node:22', env: {A: '1'}}\n"
                           "    steps: [{run: x}]")], event="push", branch="main")
        self.assertEqual(p["jobs"][0]["image"], "node:22")
        self.assertIn('export A="1"', p["jobs"][0]["steps"][0]["run"])
        with mock.patch.dict("os.environ", {"KERN_CI_GHA_IMAGE": "ubuntu:24.04"}):
            p = gha.select([wf("on: push\njobs: {b: {runs-on: [ubuntu-22.04], steps: [{run: x}]}}")], event="push", branch="m")
            self.assertEqual(p["jobs"][0]["image"], "ubuntu:24.04")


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

        self.setup_gha("bad", "on: push\njobs: {a: {runs-on: ubuntu-latest, steps: [{uses: foo/bar@v1}]}}")
        (run,) = self.runs("bad")
        self.assertEqual(run.status, "error")
        self.assertIn("foo/bar@v1", run.error)

        self.setup_gha("pr", "on: pull_request\njobs: {a: {runs-on: ubuntu-latest, steps: [{run: x}]}}")
        self.assertEqual(self.runs("pr"), [])
