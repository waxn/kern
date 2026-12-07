"""Git hosting beyond browsing: push events, protected branches, archives.

``GitLive`` is a base class for tests that push and clone with a real git client; feature tests
(CI, tokens, SSH, mirrors…) build on it in their own ``test_git_*.py`` files."""
import io
import os
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

from django.test import LiveServerTestCase, TestCase, override_settings

from notes import gitevents
from notes.tests import TEST_PASSWORD, authed


class GitRoot:
    def setUp(self):
        super().setUp()
        self.git_root = tempfile.mkdtemp(prefix="kern-git-test-")
        self._override = override_settings(KERN_GIT_ROOT=self.git_root)
        self._override.enable()
        self.c = authed()

    def tearDown(self):
        self._override.disable()
        shutil.rmtree(self.git_root, ignore_errors=True)
        super().tearDown()


@override_settings(STATIC_URL="/static/")  # the live server's static handler needs one
class GitLive(GitRoot, LiveServerTestCase):
    """A live server plus helpers to make commits and push them with the real git client."""

    def git_env(self):
        return {"PATH": os.environ["PATH"], "HOME": self.git_root, "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_TERMINAL_PROMPT": "0", "GIT_AUTHOR_NAME": "Ada", "GIT_AUTHOR_EMAIL": "ada@example.com",
                "GIT_COMMITTER_NAME": "Ada", "GIT_COMMITTER_EMAIL": "ada@example.com"}

    def run_git(self, *args, cwd=None, ok=True):
        r = subprocess.run(["git", *args], cwd=cwd, env=self.git_env(), capture_output=True, text=True)
        if ok:
            self.assertEqual(r.returncode, 0, r.stderr)
        return r

    def url(self, repo, user="tester", pw=TEST_PASSWORD):
        return f"{self.live_server_url.replace('://', f'://{user}:{pw}@')}/git/{repo}.git"

    def make_repo(self, name):
        r = self.c.post("/api/git/repos", {"name": name}, format="json")
        self.assertEqual(r.status_code, 201, r.content)

    def workdir(self, files=None, msg="First"):
        work = tempfile.mkdtemp(dir=self.git_root, prefix="work-")
        self.run_git("init", "-q", "-b", "main", cwd=work)
        self.commit(work, files or {"README.md": "# Hi\n"}, msg)
        return work

    def commit(self, work, files, msg="Change"):
        for rel, content in files.items():
            p = os.path.join(work, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w") as f:
                f.write(content)
        self.run_git("add", "-A", cwd=work)
        self.run_git("commit", "-qm", msg, cwd=work)
        return self.run_git("rev-parse", "HEAD", cwd=work).stdout.strip()


class PushEventTests(GitLive):
    def setUp(self):
        super().setUp()
        self.events = []
        gitevents._loaded = True  # listeners from other modules stay out of these tests
        self._saved = list(gitevents._listeners)
        gitevents._listeners[:] = [self.events.append]

    def tearDown(self):
        gitevents._listeners[:] = self._saved
        super().tearDown()

    def test_listeners_get_ref_updates(self):
        self.make_repo("ev")
        work = self.workdir()
        sha = self.run_git("rev-parse", "HEAD", cwd=work).stdout.strip()
        self.run_git("tag", "v1", cwd=work)
        self.run_git("push", "-q", self.url("ev"), "main", "--tags", cwd=work)
        self.assertEqual(len(self.events), 1)
        ev = self.events[0]
        self.assertEqual((ev.repo, ev.pusher, ev.via), ("ev", "tester", "http"))
        self.assertEqual({(u.ref, u.old, u.new) for u in ev.updates},
                         {("refs/heads/main", gitevents.ZERO, sha), ("refs/tags/v1", gitevents.ZERO, sha)})
        self.assertTrue(ev.updates[0].created)
        # A push that changes nothing tells nobody.
        self.run_git("push", "-q", self.url("ev"), "main", cwd=work)
        self.assertEqual(len(self.events), 1)
        self.run_git("push", "-q", self.url("ev"), ":refs/tags/v1", cwd=work)
        self.assertTrue(self.events[1].updates[0].deleted)
        self.assertEqual(self.events[1].updates[0].tag, "v1")


class ProtectedBranchTests(GitLive):
    def test_force_push_and_delete_are_refused(self):
        self.make_repo("prot")
        work = self.workdir()
        self.commit(work, {"a.txt": "1\n"})
        self.run_git("push", "-q", self.url("prot"), "main", "main:feature", cwd=work)
        r = self.c.patch("/api/git/repos/prot", {"protected": [{"pattern": "main"}, {"pattern": "rel/*", "allow_force": True}]},
                         format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["protected"][0], {"pattern": "main", "allow_force": False, "allow_delete": False})

        self.run_git("reset", "-q", "--hard", "HEAD~1", cwd=work)
        self.commit(work, {"b.txt": "2\n"}, "Rewritten")
        r = self.run_git("push", "-f", self.url("prot"), "main", cwd=work, ok=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("cannot be force-pushed", r.stderr)
        r = self.run_git("push", self.url("prot"), ":main", cwd=work, ok=False)
        self.assertIn("cannot be deleted", r.stderr)
        # Unprotected branches are unaffected; fast-forwards to protected ones still work.
        self.run_git("push", "-q", "-f", self.url("prot"), "main:feature", cwd=work)
        self.run_git("push", "-q", self.url("prot"), ":feature", cwd=work)
        self.run_git("fetch", "-q", self.url("prot"), "main", cwd=work)
        self.run_git("reset", "-q", "--hard", "FETCH_HEAD", cwd=work)
        self.commit(work, {"c.txt": "3\n"})
        self.run_git("push", "-q", self.url("prot"), "main", cwd=work)

    def test_rule_validation(self):
        self.c.post("/api/git/repos", {"name": "v"}, format="json")
        for bad in ["nope", [{"pattern": ""}], [{"pattern": "-x"}], [{"pattern": "a b"}], [3]]:
            self.assertEqual(self.c.patch("/api/git/repos/v", {"protected": bad}, format="json").status_code, 400, bad)
        r = self.c.patch("/api/git/repos/v", {"protected": ["main", "main"]}, format="json")
        self.assertEqual([p["pattern"] for p in r.json()["protected"]], ["main"])


class ArchiveTests(GitLive):
    def test_zip_and_tarball(self):
        self.make_repo("arc")
        work = self.workdir({"README.md": "# A\n", "src/x.py": "x = 1\n"})
        self.run_git("push", "-q", self.url("arc"), "main", cwd=work)
        r = self.c.get("/api/git/repos/arc/archive", {"format": "zip"})
        self.assertEqual(r.status_code, 200)
        self.assertIn('filename="arc-main.zip"', r["Content-Disposition"])
        names = zipfile.ZipFile(io.BytesIO(b"".join(r.streaming_content))).namelist()
        self.assertIn("arc-main/src/x.py", names)
        r = self.c.get("/api/git/repos/arc/archive", {"format": "tar.gz", "ref": "main"})
        self.assertEqual(b"".join(r.streaming_content)[:2], b"\x1f\x8b")
        self.assertEqual(self.c.get("/api/git/repos/arc/archive", {"format": "rar"}).status_code, 400)
        self.assertEqual(self.c.get("/api/git/repos/arc/archive", {"ref": "--output=/tmp/x"}).status_code, 404)


class NoPushHooksFromRepos(GitRoot, TestCase):
    def test_hooks_path_is_kerns_own(self):
        from notes import gitrepo as g
        self.assertEqual(g.SAFE_CONFIG["core.hooksPath"], str(g.HOOKS_DIR))
        self.assertTrue(os.access(g.HOOKS_DIR / "pre-receive", os.X_OK))


# ------------------------------------------------------------ v1 hardening


class PushHardeningTests(GitLive):
    def setUp(self):
        super().setUp()
        self.events = []
        gitevents._loaded = True  # listeners from other modules stay out of these tests
        self._saved = list(gitevents._listeners)
        gitevents._listeners[:] = [self.events.append]

    def tearDown(self):
        gitevents._listeners[:] = self._saved
        super().tearDown()

    def _pack_request(self, work, sha):
        line = f"{gitevents.ZERO} {sha} refs/heads/main\0report-status\n"
        pack = subprocess.run(["git", "pack-objects", "--stdout", "--revs", "-q"], input=f"{sha}\n".encode(), cwd=work,
                              capture_output=True, check=True).stdout
        return f"{len(line) + 4:04x}{line}".encode() + b"0000" + pack

    def test_post_push_work_runs_when_the_response_is_closed_unread(self):
        from django.test import Client
        from notes.tests import basic
        self.make_repo("cut")
        work = self.workdir()
        sha = self.run_git("rev-parse", "HEAD", cwd=work).stdout.strip()
        resp = Client().post("/git/cut.git/git-receive-pack", data=self._pack_request(work, sha),
                             content_type="application/x-git-receive-pack-request", HTTP_AUTHORIZATION=basic())
        self.assertEqual(resp.status_code, 200)
        resp.close()  # the client went away: nobody reads git's report, git may exit non-zero
        self.assertEqual(len(self.events), 1)
        self.assertEqual([(u.ref, u.new) for u in self.events[0].updates], [("refs/heads/main", sha)])

    def test_overlapping_pushes_report_each_update_once(self):
        from django.contrib.auth.models import User
        from kern import tenancy
        self.make_repo("lap")
        work = self.workdir()
        self.run_git("push", "-q", self.url("lap"), "main", cwd=work)
        sha = self.run_git("rev-parse", "HEAD", cwd=work).stdout.strip()
        path = os.path.join(self.git_root, "lap.git")
        uid = User.objects.get(username="tester").id
        before_a = gitevents.snapshot(path)  # push A starts
        before_b = gitevents.snapshot(path)  # push B starts
        self.run_git("--git-dir", path, "update-ref", "refs/heads/b", sha)  # B's update lands
        self.run_git("--git-dir", path, "update-ref", "refs/heads/a", sha)  # A's update lands
        with tenancy.use(uid):
            ups_a = gitevents.after_push(uid, "lap", Path(path), before_a, "A", "http", background=False)
            ups_b = gitevents.after_push(uid, "lap", Path(path), before_b, "B", "http", background=False)
        reported = [u.ref for u in ups_a + ups_b]
        self.assertEqual(sorted(reported), ["refs/heads/a", "refs/heads/b"])  # each once
        # Deleted outside a push and pushed again at the same commit: a new update, reported again.
        self.run_git("--git-dir", path, "update-ref", "-d", "refs/heads/b")
        before = gitevents.snapshot(path)
        self.run_git("--git-dir", path, "update-ref", "refs/heads/b", sha)
        with tenancy.use(uid):
            again = gitevents.after_push(uid, "lap", Path(path), before, "C", "http", background=False)
        self.assertEqual([u.ref for u in again], ["refs/heads/b"])


class BrowseHardeningTests(GitLive):
    def push(self, name, work):
        self.make_repo(name)
        self.run_git("push", "-q", self.url(name), "main", cwd=work)

    def test_control_characters_in_names_do_not_break_stats_or_history(self):
        work = self.workdir()
        env = {**self.git_env(), "GIT_AUTHOR_NAME": "a\x1fb\x1ec", "GIT_COMMITTER_NAME": "x\x1fy"}
        with open(os.path.join(work, "n.txt"), "w") as f:
            f.write("1\n")
        subprocess.run(["git", "add", "-A"], cwd=work, env=env, check=True)
        subprocess.run(["git", "commit", "-qm", "sub\x1fject", "-m", "bo\x1edy"], cwd=work, env=env, check=True)
        self.push("ctl", work)
        r = self.c.get("/api/git/repos/ctl/stats")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertIn("a\x1fb\x1ec", [p["name"] for p in r.json()["contributors"]])
        c = self.c.get("/api/git/repos/ctl/commits").json()["commits"]
        self.assertEqual([(x["author"], x["subject"]) for x in c][0], ("a\x1fb\x1ec", "sub\x1fject"))
        self.assertEqual(c[0]["body"], "bo\x1edy")
        self.assertEqual(c[1]["subject"], "First")
        self.assertEqual(self.c.get("/api/git/repos/ctl").json()["branch_list"][0]["author"], "a\x1fb\x1ec")

    def test_big_files_are_cut_in_the_viewer_and_streamed_raw(self):
        work = self.workdir({"big.txt": "line\n" * 500_000, "README.md": "# Hi\n"})  # 2.5 MB
        self.push("big", work)
        b = self.c.get("/api/git/repos/big/blob?path=big.txt").json()
        self.assertEqual((b["truncated"], b["lines"], b["size"]), (True, None, 2_500_000))
        self.assertEqual(len(b["text"]), 1024 * 1024)
        r = self.c.get("/api/git/repos/big/raw?path=big.txt")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.streaming)
        self.assertEqual(r["Content-Length"], "2500000")
        self.assertEqual(len(b"".join(r.streaming_content)), 2_500_000)
        small = self.c.get("/api/git/repos/big/blob?path=README.md").json()
        self.assertEqual((small["truncated"], small["lines"]), (False, 1))

    def test_file_names_that_are_not_utf8(self):
        work = self.workdir()
        os.makedirs(os.path.join(work.encode(), b"d\xff"))
        with open(os.path.join(work.encode(), b"d\xff", b"caf\xe9.txt"), "w") as f:
            f.write("latin\n")
        self.run_git("add", "-A", cwd=work)
        self.run_git("commit", "-qm", "latin-1 names", cwd=work)
        self.push("enc", work)
        root = self.c.get("/api/git/repos/enc/tree").json()
        self.assertIn("d\\xff", [e["name"] for e in root["entries"]])
        sub = self.c.get("/api/git/repos/enc/tree", {"path": "d\\xff"}).json()
        self.assertEqual([e["path"] for e in sub["entries"]], ["d\\xff/caf\\xe9.txt"])
        blob = self.c.get("/api/git/repos/enc/blob", {"path": "d\\xff/caf\\xe9.txt"})
        self.assertEqual(blob.status_code, 200, blob.content)
        self.assertEqual(blob.json()["text"], "latin\n")
        self.assertEqual(blob.json()["last_commit"]["subject"], "latin-1 names")
        raw = self.c.get("/api/git/repos/enc/raw", {"path": "d\\xff/caf\\xe9.txt"})
        self.assertEqual(b"".join(raw.streaming_content), b"latin\n")
        commits = self.c.get("/api/git/repos/enc/commits", {"path": "d\\xff/caf\\xe9.txt"}).json()["commits"]
        self.assertEqual(len(commits), 1)
        files = self.c.get(f"/api/git/repos/enc/commits/{commits[0]['sha']}").json()["files"]
        self.assertEqual(files[0]["new_path"], "d\\xff/caf\\xe9.txt")

    def test_push_size_limit(self):
        from unittest import mock
        self.make_repo("lim")
        work = self.workdir({"rand.bin": os.urandom(300_000).hex()})
        with mock.patch.dict(os.environ, {"KERN_GIT_MAX_PUSH_MB": "0.1"}):
            r = self.run_git("push", "-q", self.url("lim"), "main", cwd=work, ok=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("maximum allowed size", r.stderr)
        self.assertEqual(self.c.get("/api/git/repos/lim").json()["branch_list"], [])
        self.run_git("push", "-q", self.url("lim"), "main", cwd=work)  # the default (2048 MB) lets it through
        with mock.patch.dict(os.environ, {"KERN_GIT_MAX_PUSH_MB": "0"}):
            from notes import gitrepo
            self.assertNotIn("receive.maxInputSize", gitrepo.env().values())
