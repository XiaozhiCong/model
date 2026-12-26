"""Git 自动同步：提交指定目录的改动 → 拉取（rebase）→ 推送。

只调用系统 git（不经过 shell），绝不强制推送；遇到冲突即中止并保留本地提交。
"""
import fnmatch
import hashlib
import os
import re
import shutil
import subprocess
import threading
from datetime import datetime
from pathlib import Path

from .db import ROOT, ERPError

ACTIONS = ("sync", "pull", "push")
TIMEOUT = 120
MAX_FILE = 50 * 1024 * 1024
# 新文件命中以下模式时拒绝自动提交（密钥、凭据、数据库）
SENSITIVE = (".env", ".env.*", "*.pem", "*.key", "*.p12", "id_rsa*", "id_ed25519*",
             ".git-credentials", ".netrc", "*.db", "*.sqlite", "*.sqlite3")
AUTH_HINT = "认证失败：请先配置 GitHub SSH 密钥（推荐）或凭据助手，并确认在终端中 git push 可以成功"
HINTS = (
    ("Author identity unknown", '尚未设置提交身份：git config --global user.name "名字"；'
                                'git config --global user.email "邮箱"'),
    ("could not read Username", AUTH_HINT),
    ("Authentication failed", AUTH_HINT),
    ("Permission denied (publickey)", AUTH_HINT),
    ("[rejected]", "推送被拒绝：远端有新提交，请使用「同步」"),
    ("not a git repository", "该目录不在 Git 仓库中"),
)
_LOCK = threading.Lock()  # 避免多个页面同时操作仓库


def default_path():
    return Path(os.environ.get("ERP_GIT_PATH") or ROOT).expanduser().resolve()


def pull_projects():
    projects = {}
    default = default_path()
    for entry in os.environ.get("ERP_GIT_PROJECTS", "").split(os.pathsep):
        if not entry:
            continue
        path = Path(entry).expanduser().resolve()
        if path == default or (path in default.parents and (path / ".git").exists()
                               and _out(default, "rev-parse", "--show-toplevel") == str(path)):
            continue
        key = hashlib.sha256(os.fsencode(path)).hexdigest()
        projects[key] = path
    return projects


def pull_project_path(key):
    path = pull_projects().get(key)
    if path is None:
        raise ERPError("项目未配置，请刷新项目列表")
    if _out(path, "rev-parse", "--show-toplevel") != str(path):
        raise ERPError("项目目录不存在或不是 Git 工作区根目录")
    return path


def _mask(text):
    return re.sub(r"://[^/@\s]+@", "://***@", text.strip())  # 不回显 URL 中的凭据


def _run(path, *args, check=True):
    exe = shutil.which("git")
    if not exe:
        raise ERPError("未安装 git，请先执行: sudo apt install git")
    env = {**os.environ, "LC_ALL": "C", "GIT_TERMINAL_PROMPT": "0"}  # 不阻塞等待输入密码
    env.setdefault("GIT_SSH_COMMAND", "ssh -o BatchMode=yes")
    try:
        r = subprocess.run([exe, "-C", str(path), "-c", "core.quotepath=false", *args], env=env,
                           capture_output=True, encoding="utf-8", errors="replace",
                           stdin=subprocess.DEVNULL, timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        raise ERPError(f"git {args[0]} 超时（{TIMEOUT} 秒）")
    if check and r.returncode:
        err = r.stderr or r.stdout
        hint = next((h for key, h in HINTS if key in err), None)
        raise ERPError(hint or f"git {args[0]} 失败: {_mask(err)[-400:]}")
    return r


def _out(path, *args):
    """成功时返回输出（去掉末尾换行），失败返回空串。"""
    r = _run(path, *args, check=False)
    return "" if r.returncode else r.stdout.rstrip("\n")


def _names(path, *args):
    return [n for n in _run(path, *args).stdout.split("\0") if n]


def browse(path, branch="", location="", offset=0):
    if location and any(part in ("", ".", "..") or "\0" in part for part in location.split("/")):
        raise ERPError("无效的项目路径")
    refs = _run(path, "for-each-ref", "--format=%(refname:strip=2) %(objectname)", "refs/heads/")
    branches = dict(line.split(" ", 1) for line in refs.stdout.splitlines())
    current = _out(path, "symbolic-ref", "--short", "HEAD")
    branch = branch or current
    revision = branches.get(branch) if branch else _out(path, "rev-parse", "--verify", "HEAD")
    if not revision:
        raise ERPError("分支不存在或尚无提交")
    prefix = _run(path, "rev-parse", "--show-prefix").stdout.removesuffix("\n")
    target = f"{revision}:{prefix}{location}"
    kind = _out(path, "cat-file", "-t", target)
    result = {"branch": branch, "branches": list(branches), "current": current, "kind": kind}

    def latest(relative):
        args = ["log", "-1", "--format=%h%x00%an%x00%ct%x00%s", revision, "--",
                ":(top,literal)" + prefix + relative]
        fields = _out(path, *args).split("\0")
        return dict(zip(("hash", "author", "time", "subject"), fields))

    if kind == "tree":
        entries = []
        for record in _names(path, "ls-tree", "--full-tree", "-z", target):
            meta, name = record.split("\t", 1)
            mode, entry_kind, _ = meta.split()
            entries.append({"name": name, "kind": "link" if mode == "120000" else entry_kind})
        entries.sort(key=lambda entry: (entry["kind"] != "tree", entry["name"].casefold()))
        result.update(total=len(entries), entries=entries[offset:offset + 40])
        for entry in result["entries"]:
            entry["commit"] = latest((location + "/" if location else "") + entry["name"])
    elif kind == "blob":
        size = int(_run(path, "cat-file", "-s", target).stdout)
        result.update(size=size, text=None)
        if size <= 256 * 1024:
            text = _run(path, "cat-file", "blob", target).stdout
            if "\0" not in text:
                result["text"] = text
    else:
        raise ERPError("该分支中没有此目录或文件")
    result["commit"] = latest(location)
    return result


def _upstream(path, branch):
    remote = _out(path, "config", f"branch.{branch}.remote") or "origin"
    merge = _out(path, "config", f"branch.{branch}.merge") or f"refs/heads/{branch}"
    return remote, merge.removeprefix("refs/heads/")


def _ready_branch(path):
    """确认仓库处于可自动操作的状态，返回当前分支名。"""
    git_dir = Path(_run(path, "rev-parse", "--absolute-git-dir").stdout.strip())
    busy = ("MERGE_HEAD", "rebase-merge", "rebase-apply", "CHERRY_PICK_HEAD", "REVERT_HEAD")
    if any((git_dir / n).exists() for n in busy) or _out(path, "ls-files", "-u"):
        raise ERPError("仓库中有未完成的合并/变基或未解决的冲突，请先手动处理")
    branch = _out(path, "symbolic-ref", "--short", "-q", "HEAD")
    if not branch:
        raise ERPError("当前处于分离 HEAD 状态，请先切换到分支")
    return branch


def _commit(path, message):
    """提交 path 目录下的改动（遵循 .gitignore），返回文件数。"""
    new = set(_names(path, "ls-files", "-z", "--others", "--exclude-standard"))
    new |= set(_names(path, "diff", "--cached", "--name-only", "-z", "--diff-filter=A", "--relative"))
    blocked = [n for n in sorted(new)
               if any(fnmatch.fnmatch(Path(n).name, p) for p in SENSITIVE)
               or ((path / n).is_file() and (path / n).stat().st_size > MAX_FILE)]
    if blocked:
        raise ERPError("发现疑似密钥/数据库或超过 50MB 的新文件，已停止提交，请加入 .gitignore: "
                       + "、".join(blocked[:5]))
    _run(path, "add", "-A", "--", ".")
    files = _names(path, "diff", "--cached", "--name-only", "-z", "--", ".")
    if files:
        _run(path, "commit", "-q", "-m", message, "--", ".")
    return len(files)


def _pull(path, remote, name):
    """变基到远端分支，返回拉取的提交数。"""
    _run(path, "fetch", "-q", remote)
    ref = f"refs/remotes/{remote}/{name}"
    if not _out(path, "rev-parse", "--verify", "-q", ref):
        return 0  # 远端还没有这个分支
    if not _out(path, "rev-parse", "--verify", "-q", "HEAD"):
        raise ERPError("本地分支还没有任何提交，请先手动检出远端分支")
    behind = int(_run(path, "rev-list", "--count", f"HEAD..{ref}").stdout)
    if not behind:
        return 0
    r = _run(path, "rebase", "--autostash", ref, check=False)
    if r.returncode:
        _run(path, "rebase", "--abort", check=False)
        if "Author identity unknown" in r.stderr:
            raise ERPError(dict(HINTS)["Author identity unknown"])
        raise ERPError("与远端更新冲突（或会覆盖未跟踪文件），已中止，本地内容保持原样，请手动合并")
    if _out(path, "ls-files", "-u"):
        raise ERPError("未提交的改动与远端更新冲突：文件中已写入冲突标记，原改动另存于 git stash，请手动解决")
    return behind


def sync(path=None, action="sync", message=None):
    """action: sync=提交+拉取+推送；pull=仅拉取；push=提交+推送。"""
    if action not in ACTIONS:
        raise ERPError("无效操作")
    path = Path(path).expanduser().resolve() if path else default_path()
    with _LOCK:
        branch = _ready_branch(path)
        remote, name = _upstream(path, branch)
        if remote not in _out(path, "remote").split():
            raise ERPError(f"未配置远程仓库 {remote}")
        committed = pulled = pushed = 0
        if action != "pull":
            committed = _commit(path, message or f"auto sync {datetime.now():%Y-%m-%d %H:%M:%S}")
        if action != "push":
            pulled = _pull(path, remote, name)
        if action != "pull" and _out(path, "rev-parse", "--verify", "-q", "HEAD"):
            ref = f"refs/remotes/{remote}/{name}"
            span = f"{ref}..HEAD" if _out(path, "rev-parse", "--verify", "-q", ref) else "HEAD"
            pushed = int(_run(path, "rev-list", "--count", span).stdout)
            if pushed:
                _run(path, "push", "-q", "-u", remote, f"HEAD:refs/heads/{name}")
    return {"committed": committed, "pulled": pulled, "pushed": pushed}


def _preview(path, tip, other, base, count):
    if not tip or not count:
        return {"commits": [], "files": []}
    span = f"{other}..{tip}" if other else tip
    commits = _run(path, "log", "-10", "--format=%h %s", span).stdout.splitlines()
    if base:
        fields = _names(path, "diff", "--name-status", "--no-renames", "-z", base, tip, "--")
        files = [f"{kind}  {name}" for kind, name in zip(fields[::2], fields[1::2])]
    else:
        files = [f"A  {name}" for name in _names(path, "ls-tree", "--full-tree", "-r", "--name-only", "-z", tip)]
    return {"commits": commits, "files": files}


def status(path=None):
    path = Path(path).expanduser().resolve() if path else default_path()
    top = _run(path, "rev-parse", "--show-toplevel").stdout.strip()
    branch = _out(path, "symbolic-ref", "--short", "-q", "HEAD")
    remote, name = _upstream(path, branch)
    remote_url = _mask(_out(path, "remote", "get-url", remote))
    local = _out(path, "rev-parse", "--verify", "-q", "HEAD")
    tracked = _out(path, "rev-parse", "--verify", "-q", f"refs/remotes/{remote}/{name}")
    ahead = behind = incoming = outgoing = None
    if branch and remote_url:
        base = _out(path, "merge-base", local, tracked) if local and tracked else ""
        if base:
            counts = _run(path, "rev-list", "--left-right", "--count", f"{tracked}...{local}")
            behind, ahead = map(int, counts.stdout.split())
        elif not local or not tracked:
            if local:
                ahead = int(_run(path, "rev-list", "--count", local).stdout)
            if tracked:
                behind = int(_run(path, "rev-list", "--count", tracked).stdout)
        if behind is not None:
            incoming = _preview(path, tracked, local, base, behind)
        if ahead is not None:
            outgoing = _preview(path, local, tracked, base, ahead)
    return {"repo": top, "path": str(path), "branch": branch,
            "incoming": incoming, "outgoing": outgoing, "tracked": bool(tracked), "has_head": bool(local),
            "remote": remote_url,
            "sync_branch": f"{remote}/{name}" if branch and remote_url else None,
            "changes": _out(path, "status", "--porcelain", "--untracked-files=all", "--", ".").splitlines(),
            "ahead": ahead, "behind": behind}


def summary(r):
    return f"提交 {r['committed']} 个文件，拉取 {r['pulled']} 个提交，推送 {r['pushed']} 个提交"
