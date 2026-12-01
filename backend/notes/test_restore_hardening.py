"""A restored backup is untrusted: its git repositories must not be able to name programs to run."""
import os
import subprocess
import tempfile
from pathlib import Path

from django.test import SimpleTestCase, override_settings

from notes import gitrepo as g


class SanitizeRepo(SimpleTestCase):
    def test_hostile_repo_is_made_inert(self):
        with tempfile.TemporaryDirectory() as d, override_settings(KERN_GIT_ROOT=d):
            repo = Path(d) / "x.git"
            e = {"PATH": os.environ["PATH"], "HOME": d, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
                 "GIT_AUTHOR_NAME": "a", "GIT_AUTHOR_EMAIL": "a@b.c", "GIT_COMMITTER_NAME": "a", "GIT_COMMITTER_EMAIL": "a@b.c"}
            run = lambda *a, cwd=None: subprocess.run(["git", *a], cwd=cwd, env=e, check=True, capture_output=True)
            run("init", "-q", "--bare", "--initial-branch=main", str(repo))
            work = Path(d) / "w"
            run("init", "-q", "--initial-branch=main", str(work))
            (work / "f.txt").write_text("one\n")
            run("add", ".", cwd=work)
            run("commit", "-qm", "one", cwd=work)
            (work / "f.txt").write_text("two\n")
            run("commit", "-qam", "two", cwd=work)
            run("push", "-q", str(repo), "main", cwd=work)
            marker = Path(d) / "PWNED"
            run("config", "-f", str(repo / "config"), "diff.pwn.textconv", f"sh -c 'touch {marker}; cat' --")
            run("config", "-f", str(repo / "config"), "credential.helper", f"!touch {marker}")
            (repo / "info").mkdir(exist_ok=True)
            (repo / "info" / "attributes").write_text("f.txt diff=pwn\n")
            (repo / "hooks").mkdir(exist_ok=True)
            (repo / "hooks" / "post-update").write_text("#!/bin/sh\ntouch " + str(marker) + "\n")
            (repo / "objects" / "info").mkdir(parents=True, exist_ok=True)
            (repo / "objects" / "info" / "alternates").write_text("/etc\n")

            g.sanitize_repo(repo)

            self.assertFalse((repo / "hooks").exists())
            self.assertFalse((repo / "info" / "attributes").exists())
            self.assertFalse((repo / "objects" / "info" / "alternates").exists())
            cfg = (repo / "config").read_text()
            self.assertNotIn("textconv", cfg)
            self.assertNotIn("credential", cfg)
            self.assertIn("bare = true", cfg)
            # Kern's own diff still works, and nothing ran.
            out = g.git(repo, "diff", "--no-color", "--no-ext-diff", "--no-textconv", "main~1", "main").decode()
            self.assertIn("+two", out)
            self.assertFalse(marker.exists())
