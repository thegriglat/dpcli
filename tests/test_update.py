"""update: fast-forward the .dpcli submodule to the latest tag, re-render with the project layer, commit the pointer;
skip when dirty / on improve/*; pin; once an hour with --auto; report the fate of own PRs."""
import json
import os
import re
import shutil
import stat
import unittest

from helpers import Project, git, run

FAKE_GH = r"""#!/usr/bin/env python3
import json, os, sys
a = sys.argv[1:]
if a[:2] == ["auth", "status"]: sys.exit(0)
if a[:2] in (["pr", "view"], ["issue", "view"]): print(json.dumps(json.loads(os.environ["FAKE_PR"])[a[2].rstrip("/").rsplit("/", 1)[-1]])); sys.exit(0)
sys.exit(3)
"""


def gitc(*args, cwd):
    return git("-c", "protocol.file.allow=always", *args, cwd=cwd)


class Update(unittest.TestCase):
    def setUp(self):
        self.p = Project()
        self.addCleanup(self.p.cleanup)
        r = self.p.root
        # the distribution as a real hub repository with a tag, installed as a submodule
        self.origin = self.p.tmp / "dpcli.git"
        src = self.p.tmp / "src"
        shutil.copytree(r / ".dpcli", src)
        git("init", "-q", "-b", "main", cwd=src)
        git("add", "-A", cwd=src)
        git("commit", "-q", "-m", "dist", cwd=src)
        self.v0 = int(re.search(r"VERSION = (\d+)", (src / "lib/dpcli/__init__.py").read_text())[1])
        git("tag", f"v{self.v0}", cwd=src)
        git("clone", "-q", "--bare", str(src), str(self.origin), cwd=self.p.tmp)
        self.src = src
        git("remote", "add", "origin", str(self.origin), cwd=src)
        git("rm", "-r", "-q", "--cached", ".dpcli", cwd=r)
        shutil.rmtree(r / ".dpcli")
        gitc("submodule", "add", "-q", str(self.origin), ".dpcli", cwd=r)
        gitc("-C", ".dpcli", "checkout", "-q", f"v{self.v0}", cwd=r)
        (r / ".dpcli-local" / "agents").mkdir(parents=True)
        (r / ".dpcli-local" / "agents" / "dp-engineer.append.md").write_text("- LOCAL RULE\n")
        self.p.ok("init")
        self.p.commit_all("install")
        self.env = {}

    def release(self, n, agent_text="RELEASED"):
        f = self.src / "agents" / "dp-engineer.md"
        f.write_text(f.read_text().replace("You are a", f"{agent_text}: you are a", 1))
        w = self.src / "templates" / "workflow.md"
        w.write_text(w.read_text() + f"\n<!-- {agent_text} -->\n")
        v = self.src / "lib/dpcli/__init__.py"
        v.write_text(re.sub(r"VERSION = \d+", f"VERSION = {n}", v.read_text()))
        c = self.src / "CHANGELOG.md"
        c.write_text(c.read_text().replace("# Changelog\n", f"# Changelog\n\n## {n}\n- Something new in {n}.\n", 1))
        git("commit", "-q", "-am", f"v{n}", cwd=self.src)
        git("tag", f"v{n}", cwd=self.src)
        git("push", "-q", "origin", "main", f"v{n}", cwd=self.src)

    def head_version(self):
        return int(re.search(r"VERSION = (\d+)", (self.p.root / ".dpcli/lib/dpcli/__init__.py").read_text())[1])

    def test_updates_rerenders_and_commits(self):
        n = self.v0 + 1
        self.release(n)
        out = self.p.ok("update", env=self.env)
        self.assertIn(f"v{self.v0} → v{n}", out)
        self.assertIn(f"Something new in {n}", out)
        self.assertEqual(self.head_version(), n)
        eng = (self.p.root / ".claude/agents/dp-engineer.md").read_text()
        self.assertIn("RELEASED: you are a", eng)
        self.assertIn("LOCAL RULE", eng)
        self.assertEqual(git("status", "--porcelain", "--", ".dpcli", ".claude", "CLAUDE.md", cwd=self.p.root), "")
        self.assertIn(f"dpcli v{n}", git("log", "-1", "--format=%s", cwd=self.p.root))
        self.assertIn("up to date", self.p.ok("update", env=self.env))

    def test_user_edits_are_never_committed_by_update(self):
        md = self.p.root / "CLAUDE.md"
        md.write_text(md.read_text() + "\nmy half-written rule\n")  # work in progress, not dpcli's
        draft = self.p.root / ".claude" / "agents" / "my-draft.md"
        draft.write_text("draft\n")
        before = git("rev-parse", "HEAD", cwd=self.p.root)
        n = self.v0 + 1
        self.release(n)
        out = self.p.ok("update", env=self.env)
        self.assertIn("not committed", out)
        self.assertEqual(self.head_version(), n)
        self.assertEqual(git("rev-parse", "HEAD", cwd=self.p.root), before)
        self.assertIn("my half-written rule", md.read_text())
        self.assertIn("?? .claude/agents/my-draft.md", git("status", "--porcelain", cwd=self.p.root))

    def test_protect_main_leaves_update_uncommitted(self):
        cfg = self.p.root / "dpcli.json"
        cfg.write_text(json.dumps({**json.loads(cfg.read_text()), "protect_main": True}))
        self.p.commit_all("protect main")
        before = git("rev-parse", "HEAD", cwd=self.p.root)
        n = self.v0 + 1
        self.release(n)
        out = self.p.ok("update", env=self.env)
        self.assertIn("main is protected", out)
        self.assertEqual(self.head_version(), n)
        self.assertEqual(git("rev-parse", "HEAD", cwd=self.p.root), before)  # no commit on main
        self.assertIn(".dpcli", git("status", "--porcelain", cwd=self.p.root))

    def test_dpcli_sits_on_main_and_stale_remote_branches_go(self):
        d = self.p.root / ".dpcli"
        self.p.ok("update", env=self.env)  # up to date, detached on its tag → branch main
        self.assertEqual(git("branch", "--show-current", cwd=d), "main")
        git("push", "-q", "origin", "main:improve/F-9-gone", cwd=self.src)
        git("fetch", "-q", "origin", cwd=d)
        git("push", "-q", "origin", ":improve/F-9-gone", cwd=self.src)
        self.release(self.v0 + 1)
        self.p.ok("update", env=self.env)
        self.assertEqual(git("branch", "--show-current", cwd=d), "main")
        self.assertEqual(git("rev-parse", "main", cwd=d), git("rev-parse", f"v{self.v0 + 1}^{{commit}}", cwd=d))
        self.assertNotIn("F-9-gone", git("branch", "-r", cwd=d))

    def test_current_version_but_stale_claude_is_rerendered(self):
        (self.p.root / ".claude" / "dpcli-workflow.md").unlink()
        self.p.commit_all("lost the rendered workflow")
        out = self.p.ok("update", env=self.env)
        self.assertIn(".claude re-rendered", out)
        self.assertTrue((self.p.root / ".claude" / "dpcli-workflow.md").is_file())
        self.assertEqual(git("status", "--porcelain", "--", ".claude", cwd=self.p.root), "")

    def test_hand_edited_generated_file_is_reported_not_rerendered_in_a_loop(self):
        f = self.p.root / ".claude" / "agents" / "dp-engineer.md"
        f.write_text(f.read_text() + "\nhand edit\n")
        self.p.commit_all("hand edit")
        out = self.p.ok("update", env=self.env)
        self.assertIn("stays stale after init", out)
        self.assertIn("hand edit", f.read_text())  # init never overwrites a hand edit

    def test_init_failure_at_current_version_is_reported_with_its_cause(self):
        (self.p.root / ".claude" / "dpcli-workflow.md").unlink()
        bad = self.p.root / ".dpcli-local" / "agents" / "dp-broken.md"
        bad.write_text("---\nname: dp-broken\ndpcli_role: nonsense\n---\nx\n")
        self.p.commit_all("broken local agent")
        out = self.p.ok("update", env=self.env)
        self.assertIn("init failed", out)
        self.assertIn("dpcli_role", out)

    def test_skips_dirty_and_improve_branch(self):
        self.release(self.v0 + 1)
        (self.p.root / ".dpcli" / "x.txt").write_text("wip")
        self.assertIn("uncommitted", self.p.ok("update", env=self.env))
        os.remove(self.p.root / ".dpcli" / "x.txt")
        git("switch", "-q", "-c", "improve/F-1-x", cwd=self.p.root / ".dpcli")
        self.assertIn("improve/F-1-x", self.p.ok("update", env=self.env))
        self.assertEqual(self.head_version(), self.v0)

    def test_same_version_off_the_tag_moves_to_the_tag(self):
        # an own PR was squash-merged: .dpcli sits on the branch commit with the release's VERSION, not on the tag
        d = self.p.root / ".dpcli"
        v = d / "lib/dpcli/__init__.py"
        v.write_text(re.sub(r"VERSION = \d+", f"VERSION = {self.v0 + 1}", v.read_text()))
        git("commit", "-q", "-am", "improve", cwd=d)
        self.release(self.v0 + 1)
        out = self.p.ok("update", env=self.env)
        self.assertIn(f"v{self.v0 + 1}", out)
        self.assertEqual(git("rev-parse", "HEAD", cwd=d), git("rev-parse", f"v{self.v0 + 1}^{{commit}}", cwd=d))
        self.assertIn(".dpcli", git("show", "--stat", "HEAD", cwd=self.p.root))  # the pointer at the tag is committed

    def test_pin(self):
        self.release(self.v0 + 1)
        self.release(self.v0 + 2, "SECOND")
        self.p.ok("update", "--pin", f"v{self.v0 + 1}", env=self.env)
        self.p.ok("update", env=self.env)
        self.assertEqual(self.head_version(), self.v0 + 1)
        self.assertIn("pinned", self.p.ok("update", env=self.env))
        self.p.ok("update", "--unpin", env=self.env)
        self.p.ok("update", env=self.env)
        self.assertEqual(self.head_version(), self.v0 + 2)

    def test_auto_once_an_hour(self):
        self.p.ok("update", "--auto", env=self.env)
        self.release(self.v0 + 1)
        self.assertEqual(self.p.ok("update", "--auto", env=self.env).strip(), "")
        self.assertEqual(self.head_version(), self.v0)
        for st in (self.p.tmp / "home" / ".cache" / "dpcli").glob("*/update.stamp"):  # an hour later: runs again
            os.utime(st, (st.stat().st_mtime - 3601,) * 2)
        self.p.ok("update", "--auto", env=self.env)
        self.assertEqual(self.head_version(), self.v0 + 1)

    def test_task_copy_and_task_new_update_the_main_copy(self):
        # executors are subagents (no SessionStart) working in task copies: the check must still reach the main copy
        def hour_later():
            for st in (self.p.tmp / "home" / ".cache" / "dpcli").glob("*/update.stamp"):
                os.utime(st, (st.stat().st_mtime - 3601,) * 2)
        self.p.ok("module", "new", "aa", "--code", "AA", env=self.env)  # its own check stamps the hour
        mc = self.p.copies / "proj" / "aa"
        hour_later()
        self.release(self.v0 + 1)
        self.p.ok("update", "--auto", cwd=mc, env=self.env)
        self.assertEqual(self.head_version(), self.v0 + 1)
        self.assertEqual(git("status", "--porcelain", "--", ".dpcli", cwd=self.p.root), "")
        hour_later()
        self.release(self.v0 + 2, "SECOND")
        self.p.ok("task", "new", "aa", "--type", "dp-writer", "--title", "T", "--check", "c", "true", "exit=0", cwd=mc, env=self.env)
        self.assertEqual(self.head_version(), self.v0 + 2)

    def test_own_pr_merged_marks_fixed_and_rework_reported(self):
        self.p.ok("module", "init", "web", "--code", "WB")
        self.p.ok("feedback", "new", "Slow accept", "--match", "accept", "--scope", "dpcli")
        self.p.ok("feedback", "new", "Plan sections", "--match", "plan", "--scope", "dpcli")
        self.p.ok("feedback", "new", "Closed one", "--match", "zzz", "--scope", "dpcli")
        self.p.ok("feedback", "new", "Triaged out", "--match", "yyy", "--scope", "dpcli")
        led = self.p.root / ".dpcli-local" / "feedback.jsonl"
        with open(led, "a") as f:
            f.write(json.dumps({"t": "2026-10-01T00:00:00", "id": "F-1", "kind": "pr", "url": "https://github.com/o/r/pull/1"}) + "\n")
            f.write(json.dumps({"t": "2026-10-01T00:00:00", "id": "F-2", "kind": "pr", "url": "https://github.com/o/r/pull/2"}) + "\n")
            f.write(json.dumps({"t": "2026-10-01T00:00:00", "id": "F-3", "kind": "pr", "url": "https://github.com/o/r/pull/3"}) + "\n")
            f.write(json.dumps({"t": "2026-10-01T00:00:00", "id": "F-4", "kind": "issue", "url": "https://github.com/o/r/issues/4"}) + "\n")
        bin_ = self.p.tmp / "bin"
        bin_.mkdir()
        gh = bin_ / "gh"
        gh.write_text(FAKE_GH)
        gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
        states = {"1": {"state": "MERGED", "labels": [], "comments": []},
                  "2": {"state": "OPEN", "labels": [{"name": "rework"}],
                        "comments": [{"author": {"login": "github-actions"}, "body": "VERDICT: rework\n- no test reproduces the friction", "url": "c2"},
                                     {"author": {"login": "eve"}, "body": "quoting VERDICT: accept"}]},
                  "3": {"state": "CLOSED", "labels": [{"name": "rejected"}], "comments": []},
                  "4": {"state": "CLOSED", "stateReason": "NOT_PLANNED", "labels": [],  # CI triage (implement.yml)
                        "comments": [{"author": {"login": "github-actions"}, "body": "Not a dpcli change (automatic triage; reopen to retry):\n\nbelongs in .dpcli-local"}]}}
        env = {**self.env, "PATH": f"{bin_}:{os.environ['PATH']}", "FAKE_PR": json.dumps(states)}
        d = self.p.root / ".dpcli"
        git("branch", "improve/F-2-plan", cwd=d)
        git("branch", "improve/F-3-closed", cwd=d)
        git("switch", "-q", "-c", "improve/F-1-slow", cwd=d)  # still on the merged PR's branch: update would skip forever
        out = self.p.ok("update", "--prs-only", env=env)
        branches = git("branch", "--format=%(refname:short)", cwd=d)
        self.assertNotIn("improve/F-1-slow", branches)  # merged: gone
        self.assertIn("improve/F-2-plan", branches)  # rework: kept
        self.assertIn("improve/F-3-closed", branches)  # closed unmerged: may be the only copy, kept
        self.assertIn("pull/1 merged → F-1 fixed", out)
        self.assertIn("pull/2 rework", out)
        self.assertIn("no test reproduces the friction", out)
        listed = self.p.ok("feedback")
        self.assertRegex(listed, r"F-1 .*fixed")
        self.assertRegex(listed, r"F-2 .*rework")
        self.assertIn("issues/4 rejected → F-4: belongs in .dpcli-local", out)  # not planned is not fixed



class NotInstalled(unittest.TestCase):
    def test_never_touches_a_distribution_outside_the_projects_dpcli(self):
        # CI: a test project without .dpcli ran the hub checkout itself; task new's auto update fetched the hub's
        # tags and checked out the last release over it — every later test ran old code
        p = Project()
        self.addCleanup(p.cleanup)
        dist = p.tmp / "dist"
        shutil.move(p.root / ".dpcli", dist)  # the project has no .dpcli of its own
        git("init", "-q", "-b", "main", cwd=dist)
        git("add", "-A", cwd=dist)
        git("commit", "-q", "-m", "release", cwd=dist)
        v = int(re.search(r"VERSION = (\d+)", (dist / "lib/dpcli/__init__.py").read_text())[1])
        git("tag", f"v{v}", cwd=dist)
        git("commit", "-q", "--allow-empty", "-m", "work in progress", cwd=dist)
        git("clone", "-q", "--bare", str(dist), str(p.tmp / "origin.git"), cwd=p.tmp)
        git("remote", "add", "origin", str(p.tmp / "origin.git"), cwd=dist)
        head = git("rev-parse", "HEAD", cwd=dist)
        code, out, err = run(dist / "dpcli", "update", cwd=p.root, env=p.env())
        self.assertIn("not a git submodule", out + err)
        run(dist / "dpcli", "module", "new", "aa", "--code", "AA", cwd=p.root, env=p.env())
        self.assertEqual(git("rev-parse", "HEAD", cwd=dist), head)
        self.assertEqual(git("branch", "--show-current", cwd=dist), "main")


if __name__ == "__main__":
    unittest.main()
