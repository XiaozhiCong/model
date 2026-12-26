import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from erp import gitsync, web
from erp.db import ERPError


@unittest.skipUnless(shutil.which("git"), "未安装 git")
class GitSyncTests(unittest.TestCase):
    """全部在临时目录中进行：本地裸仓库充当远端。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        env = mock.patch.dict(os.environ, {
            "HOME": tmp.name, "XDG_CONFIG_HOME": tmp.name, "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"})
        env.start()
        self.addCleanup(env.stop)
        self.remote, self.a, self.b = root / "r.git", root / "a", root / "b"
        self.git(root, "init", "-q", "--bare", "-b", "main", str(self.remote))
        self.git(root, "clone", "-q", str(self.remote), str(self.a))
        self.git(self.a, "symbolic-ref", "HEAD", "refs/heads/main")
        self.write(self.a, "f.txt", "base\n")
        self.assertEqual(gitsync.sync(self.a), {"committed": 1, "pulled": 0, "pushed": 1})
        self.git(root, "clone", "-q", str(self.remote), str(self.b))

    def git(self, path, *args):
        return subprocess.run(["git", "-C", str(path), *args], check=True,
                              capture_output=True, text=True).stdout

    def write(self, repo, name, text):
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)

    def test_browse(self):
        self.git(self.a, "branch", "old")
        self.write(self.a, "src/中文/a [1].txt", "saved\n")
        self.git(self.a, "add", "src")
        self.git(self.a, "commit", "-m", "add source")
        self.write(self.a, "src/中文/a [1].txt", "draft")
        root = gitsync.browse(self.a)
        self.assertEqual([item["name"] for item in root["entries"]], ["src", "f.txt"])
        self.assertEqual(root["entries"][0]["commit"]["subject"], "add source")
        self.assertEqual(root["commit"]["subject"], "add source")
        self.assertEqual(gitsync.browse(self.a, "old")["total"], 1)
        os.environ.update(ERP_GIT_PATH=str(self.a), ERP_GIT_PROJECTS=str(self.b))
        handler = next(fn for method, route, fn in web.ROUTES
                       if method == "GET" and route.match("/api/git/code"))
        self.assertEqual(handler(None, None, {"offset": ["1"]}, {})["entries"][0]["name"], "f.txt")
        project = next(iter(gitsync.pull_projects()))
        self.assertEqual(handler(None, None, {"project": [project]}, {})["total"], 1)
        with self.assertRaises(ERPError):
            handler(None, None, {"offset": ["-1"]}, {})
        self.assertEqual(gitsync.browse(self.a / "src")["entries"][0]["name"], "中文")
        self.assertEqual(gitsync.browse(self.a / "src", "", "中文/a [1].txt")["text"], "saved\n")
        self.assertEqual(self.git(self.a, "branch", "--show-current").strip(), "main")
        for branch, location in [("main", "../f.txt"), ("HEAD~1", ""), ("main", "/f.txt")]:
            with self.assertRaises(ERPError):
                gitsync.browse(self.a / "src", branch, location)

    def test_pull_projects(self):
        os.environ["ERP_GIT_PATH"] = str(self.a / "sub")
        self.write(self.a, "sub/new.txt", "update")
        gitsync.sync(self.a)
        self.write(self.b, "draft.txt", "draft")
        os.environ["ERP_GIT_PROJECTS"] = os.pathsep.join(map(str, [self.a, self.b, self.b, self.remote]))
        projects = web.git_projects(None, None, {}, {})
        self.assertEqual([item["name"] for item in projects], ["b", "r.git"])
        for key in [projects[1]["id"], "0" * 64]:
            with self.assertRaises(ERPError):
                gitsync.pull_project_path(key)
        url = f"/api/git/projects/{projects[0]['id']}/pull"
        match, handler = next((route.match(url), fn) for method, route, fn in web.ROUTES
                              if method == "POST" and route.match(url))
        result = handler(None, match, {}, {"action": "push", "path": str(self.a)})
        self.assertEqual(result, {"pulled": 1, "committed": 0, "pushed": 0})
        self.assertEqual((self.b / "sub/new.txt").read_text(), "update")
        self.assertEqual(gitsync.status(self.b)["changes"], ["?? draft.txt"])

    def test_status_sync_branch(self):
        self.git(self.a, "branch", "-m", "local-work")
        self.git(self.a, "remote", "rename", "origin", "team")
        status = gitsync.status(self.a)
        self.assertEqual(status["branch"], "local-work")
        self.assertEqual(status["sync_branch"], "team/main")
        self.git(self.a, "checkout", "--detach")
        self.assertIsNone(gitsync.status(self.a)["sync_branch"])
        self.git(self.b, "remote", "remove", "origin")
        self.assertIsNone(gitsync.status(self.b)["sync_branch"])

    def test_directional_preview(self):
        self.write(self.a, "远端 文件.txt", "remote")
        gitsync.sync(self.a)
        self.git(self.b, "fetch", "origin")
        self.git(self.b, "rm", "f.txt")
        self.git(self.b, "commit", "-m", "remove file")
        self.write(self.b, "draft.txt", "draft")
        status = gitsync.status(self.b)
        self.assertEqual((status["behind"], status["ahead"]), (1, 1))
        self.assertEqual(status["incoming"]["files"], ["A  远端 文件.txt"])
        self.assertEqual(status["outgoing"]["files"], ["D  f.txt"])
        self.assertIn("remove file", status["outgoing"]["commits"][0])
        self.assertEqual(status["changes"], ["?? draft.txt"])

    def test_two_clones_exchange_changes(self):
        self.write(self.a, "a.txt", "a")
        gitsync.sync(self.a)
        self.write(self.b, "中文.txt", "b")
        self.assertEqual(gitsync.sync(self.b), {"committed": 1, "pulled": 1, "pushed": 1})
        self.assertEqual(gitsync.sync(self.a, "pull"), {"committed": 0, "pulled": 1, "pushed": 0})
        self.assertEqual((self.a / "中文.txt").read_text(), "b")
        self.assertEqual(gitsync.sync(self.a), {"committed": 0, "pulled": 0, "pushed": 0})

    def test_only_given_directory_is_committed(self):
        self.write(self.a, "sub/in.txt", "1")
        self.write(self.a, "out.txt", "1")
        self.write(self.a, "f.txt", "changed, staged\n")
        self.git(self.a, "add", "f.txt")
        self.assertEqual(gitsync.sync(self.a / "sub")["committed"], 1)
        self.assertEqual(self.git(self.remote, "ls-tree", "-r", "--name-only", "main").split(), ["f.txt", "sub/in.txt"])
        self.assertEqual(self.git(self.remote, "show", "main:f.txt"), "base\n")
        self.assertEqual(sorted(gitsync.status(self.a)["changes"]), ["?? out.txt", "M  f.txt"])

    def test_conflict_aborts_and_keeps_local_commit(self):
        self.write(self.a, "f.txt", "from a\n")
        gitsync.sync(self.a)
        self.write(self.b, "f.txt", "from b\n")
        with self.assertRaisesRegex(ERPError, "冲突"):
            gitsync.sync(self.b)
        self.assertEqual((self.b / "f.txt").read_text(), "from b\n")
        self.assertEqual(gitsync.status(self.b)["ahead"], 1)
        self.assertFalse((self.b / ".git" / "rebase-merge").exists())
        self.assertEqual(self.git(self.remote, "show", "main:f.txt"), "from a\n")

    def test_uncommitted_conflict_is_reported(self):
        self.write(self.a, "f.txt", "from a\n")
        gitsync.sync(self.a)
        self.write(self.b, "f.txt", "dirty b\n")
        with self.assertRaisesRegex(ERPError, "stash"):
            gitsync.sync(self.b, "pull")
        self.assertIn("dirty b", self.git(self.b, "stash", "show", "-p"))
        with self.assertRaisesRegex(ERPError, "冲突"):  # 冲突未解决前拒绝继续
            gitsync.sync(self.b)

    def test_untracked_file_is_not_overwritten(self):
        self.write(self.a, "new.txt", "from a\n")
        gitsync.sync(self.a)
        self.write(self.b, "new.txt", "local\n")
        self.write(self.b, "f.txt", "dirty\n")
        with self.assertRaisesRegex(ERPError, "未跟踪"):
            gitsync.sync(self.b, "pull")
        self.assertEqual((self.b / "new.txt").read_text(), "local\n")
        self.assertEqual((self.b / "f.txt").read_text(), "dirty\n")

    def test_rejected_push(self):
        self.write(self.a, "a.txt", "a")
        gitsync.sync(self.a)
        self.write(self.b, "b.txt", "b")
        with self.assertRaisesRegex(ERPError, "同步"):
            gitsync.sync(self.b, "push")

    def test_sensitive_and_ignored_files(self):
        for name in (".env", "erp.db", "key.pem"):
            self.write(self.a, name, "secret")
            with self.assertRaisesRegex(ERPError, "gitignore"):
                gitsync.sync(self.a)
            (self.a / name).unlink()
        self.write(self.a, ".gitignore", "data/\n")
        self.write(self.a, "data/erp.db", "private")
        self.assertEqual(gitsync.sync(self.a)["committed"], 1)

    def test_bad_input(self):
        with self.assertRaisesRegex(ERPError, "无效操作"):
            gitsync.sync(self.a, "force")
        with self.assertRaisesRegex(ERPError, "仓库"):
            gitsync.status(self.a.parent)
        self.git(self.a, "checkout", "-q", "--detach")
        with self.assertRaisesRegex(ERPError, "分离"):
            gitsync.sync(self.a)

    def test_credentials_are_masked(self):
        self.git(self.a, "remote", "set-url", "origin", "https://user:token@example.com/x.git")
        self.assertEqual(gitsync.status(self.a)["remote"], "https://***@example.com/x.git")


class GitMissingTests(unittest.TestCase):
    def test_message_when_git_not_installed(self):
        with mock.patch("shutil.which", return_value=None):
            with self.assertRaisesRegex(ERPError, "未安装 git"):
                gitsync.sync()


if __name__ == "__main__":
    unittest.main()
