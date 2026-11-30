# -*- coding: utf-8 -*-
"""
Runs release.ps1 for real against a throwaway repository whose "origin" is a local
bare repository. Everything lives under tmp_path; the user's git configuration is
not read and nothing outside tmp_path is touched (M12).
"""

from datetime import date
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="release.ps1 needs Windows PowerShell")

_SCRIPT = Path(__file__).resolve().parent.parent / "release.ps1"
_INIT = '"""中文說明"""\r\n\r\n__version__ = "2000.01.01"\r\n__author__ = "測試"\r\n'
_TOML = (
    '[project]\r\nversion = "2000.01.01"\r\ndescription = "音樂下載"\r\n\r\n'
    '[tool.pytest.ini_options]\r\nmarkers = [\r\n    "network: 需要真實外部工具或外網",\r\n]\r\n'
)


class Sandbox:
    def __init__(self, base: Path):
        self.base = base.resolve()
        self.work = self.base / "work"
        self.origin = self.base / "origin.git"
        empty_config = self.base / "gitconfig"
        empty_config.write_text(
            "[user]\n\tname = Release Test\n\temail = release-test@example.invalid\n",
            encoding="utf-8",
        )
        self.env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        self.env.update(
            GIT_CONFIG_GLOBAL=str(empty_config),
            GIT_CONFIG_NOSYSTEM="1",
            GIT_TERMINAL_PROMPT="0",
            GIT_CEILING_DIRECTORIES=str(self.base),
        )

    def git(self, *args: str, cwd: Path = None) -> str:
        done = subprocess.run(
            ["git", *args],
            cwd=str(cwd or self.work),
            env=self.env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        assert done.returncode == 0, (args, done.stderr)
        return done.stdout.strip()

    def create(self, init_text: str = _INIT, toml_text: str = _TOML) -> None:
        self.origin.mkdir()
        self.git("init", "--quiet", "--bare", "--initial-branch=main", cwd=self.origin)
        self.work.mkdir()
        self.git("init", "--quiet", "--initial-branch=main")
        package = self.work / "src" / "ytdlp_gui"
        package.mkdir(parents=True)
        (package / "__init__.py").write_bytes(init_text.encode("utf-8"))
        (self.work / "pyproject.toml").write_bytes(toml_text.encode("utf-8"))
        shutil.copy2(_SCRIPT, self.work / "release.ps1")
        self.git("add", "-A")
        self.git("commit", "--quiet", "-m", "initial")
        self.git("remote", "add", "origin", str(self.origin))
        self.git("push", "--quiet", "-u", "origin", "main")
        # safety: the only remote is the local bare repository
        assert self.git("remote", "get-url", "origin") == str(self.origin)

    def script(self) -> Path:
        script = self.work / "release.ps1"
        assert self.base in script.resolve().parents
        return script

    def release(self, command: str = None) -> subprocess.CompletedProcess:
        """Run the script with -File, or run a -Command that uses {script}."""
        script = self.script()
        if command is None:
            how = ["-File", str(script)]
        else:
            how = ["-Command", command.format(script="'" + str(script).replace("'", "''") + "'")]
        return subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", *how],
            cwd=str(self.work),
            env=self.env,
            capture_output=True,
            timeout=120,
        )

    def head(self) -> str:
        return self.git("rev-parse", "HEAD")

    def origin_main(self) -> str:
        return self.git("rev-parse", "main", cwd=self.origin)

    def local_tags(self) -> str:
        return self.git("tag", "--list")

    def origin_tags(self) -> str:
        return self.git("tag", "--list", cwd=self.origin)

    def read(self, relative: str) -> bytes:
        return (self.work / relative).read_bytes()


@pytest.fixture
def sandbox(tmp_path: Path) -> Sandbox:
    base = tmp_path / "release sandbox"
    base.mkdir()
    return Sandbox(base)


def _today() -> str:
    return date.today().strftime("%Y.%m.%d")


def _output(done: subprocess.CompletedProcess) -> str:
    return (done.stdout + done.stderr).decode("utf-8", errors="replace")


def _assert_refused(sandbox: Sandbox, done, message: str, head: str, origin_main: str) -> None:
    assert done.returncode != 0, _output(done)
    # the specific branch must be the reason, not an unrelated script error
    assert message in " ".join(_output(done).split()), _output(done)
    assert sandbox.head() == head
    assert sandbox.origin_main() == origin_main
    assert sandbox.read("pyproject.toml") == _TOML.encode("utf-8")


def test_script_is_ascii():
    _SCRIPT.read_bytes().decode("ascii")


def test_successful_release_keeps_text_and_line_endings(sandbox: Sandbox):
    sandbox.create()
    before = sandbox.head()
    (sandbox.work / "untracked.txt").write_text("allowed", encoding="utf-8")

    done = sandbox.release()

    assert done.returncode == 0, _output(done)
    version = _today()
    assert sandbox.read("pyproject.toml") == _TOML.replace("2000.01.01", version).encode("utf-8")
    assert sandbox.read("src/ytdlp_gui/__init__.py") == _INIT.replace("2000.01.01", version).encode("utf-8")
    assert sandbox.head() != before
    assert sandbox.git("rev-parse", "HEAD~1") == before
    assert sandbox.origin_main() == sandbox.head()
    assert sandbox.origin_tags() == f"v{version}"
    assert sandbox.git("rev-parse", f"v{version}^{{commit}}", cwd=sandbox.origin) == sandbox.head()
    changed = sandbox.git("show", "--name-only", "--format=", "HEAD").split()
    assert sorted(changed) == ["pyproject.toml", "src/ytdlp_gui/__init__.py"]


def test_version_already_today_tags_the_current_commit(sandbox: Sandbox):
    sandbox.create(_INIT.replace("2000.01.01", _today()), _TOML.replace("2000.01.01", _today()))
    before = sandbox.head()

    done = sandbox.release()

    assert done.returncode == 0, _output(done)
    assert sandbox.head() == before
    assert sandbox.origin_tags() == f"v{_today()}"


def test_refuses_other_branch(sandbox: Sandbox):
    sandbox.create()
    sandbox.git("switch", "--quiet", "-c", "feature")
    head, remote = sandbox.head(), sandbox.origin_main()

    done = sandbox.release()

    _assert_refused(sandbox, done, "Releases are made from main", head, remote)
    assert sandbox.local_tags() == ""


@pytest.mark.parametrize("stage", [False, True], ids=["unstaged", "staged"])
def test_refuses_uncommitted_tracked_changes(sandbox: Sandbox, stage: bool):
    sandbox.create()
    (sandbox.work / "release.ps1").write_bytes(sandbox.read("release.ps1") + b"\r\n# edit\r\n")
    if stage:
        sandbox.git("add", "release.ps1")
    head, remote = sandbox.head(), sandbox.origin_main()

    done = sandbox.release()

    _assert_refused(sandbox, done, "Commit or restore these changes first", head, remote)
    assert sandbox.local_tags() == ""


def test_refuses_unpushed_commits(sandbox: Sandbox):
    sandbox.create()
    sandbox.git("commit", "--quiet", "--allow-empty", "-m", "not pushed")
    head, remote = sandbox.head(), sandbox.origin_main()

    done = sandbox.release()

    _assert_refused(sandbox, done, "HEAD differs from origin/main", head, remote)
    assert sandbox.origin_tags() == ""


def test_refuses_existing_local_tag(sandbox: Sandbox):
    sandbox.create()
    sandbox.git("tag", f"v{_today()}")
    head, remote = sandbox.head(), sandbox.origin_main()

    done = sandbox.release()

    _assert_refused(sandbox, done, "already exists locally", head, remote)


def test_refuses_tag_that_exists_only_on_origin(sandbox: Sandbox):
    sandbox.create()
    sandbox.git("tag", f"v{_today()}", cwd=sandbox.origin)
    head, remote = sandbox.head(), sandbox.origin_main()

    done = sandbox.release()

    _assert_refused(sandbox, done, "already exists on origin", head, remote)
    assert sandbox.local_tags() == ""


@pytest.mark.parametrize(
    "toml_text",
    [
        _TOML.replace('version = "2000.01.01"', 'release = "x"'),
        _TOML + 'version = "9.9.9"\r\n',
    ],
    ids=["missing", "twice"],
)
def test_unexpected_version_lines_leave_both_files_untouched(sandbox: Sandbox, toml_text: str):
    sandbox.create(toml_text=toml_text)
    head = sandbox.head()

    done = sandbox.release()

    assert done.returncode != 0
    assert "Expected exactly one version line" in " ".join(_output(done).split())
    assert sandbox.read("pyproject.toml") == toml_text.encode("utf-8")
    assert sandbox.read("src/ytdlp_gui/__init__.py") == _INIT.encode("utf-8")
    assert sandbox.head() == head
    assert sandbox.local_tags() == ""


def test_invalid_utf8_is_rejected_without_writing(sandbox: Sandbox):
    sandbox.create()
    broken = _TOML.encode("utf-8") + b"# \x80\r\n"
    (sandbox.work / "pyproject.toml").write_bytes(broken)
    sandbox.git("commit", "--quiet", "-am", "broken bytes")
    sandbox.git("push", "--quiet", "origin", "main")

    done = sandbox.release()

    assert done.returncode != 0
    assert "DecoderFallbackException" in "".join(_output(done).split())
    assert sandbox.read("pyproject.toml") == broken
    assert sandbox.read("src/ytdlp_gui/__init__.py") == _INIT.encode("utf-8")
    assert sandbox.local_tags() == ""


def _write_hook(path: Path, body: str) -> None:
    path.write_bytes(f"#!/bin/sh\n{body}\n".encode("ascii"))


def test_failed_commit_stops_before_tagging(sandbox: Sandbox):
    sandbox.create()
    _write_hook(sandbox.work / ".git" / "hooks" / "pre-commit", "echo hook-refused >&2\nexit 1")
    head, remote = sandbox.head(), sandbox.origin_main()

    done = sandbox.release()

    assert done.returncode != 0
    assert "hook-refused" in _output(done)
    assert sandbox.head() == head
    assert sandbox.origin_main() == remote
    assert sandbox.local_tags() == ""
    assert sandbox.origin_tags() == ""


def test_rejected_tag_does_not_push_main_alone(sandbox: Sandbox):
    sandbox.create()
    _write_hook(
        sandbox.origin / "hooks" / "update",
        'case "$1" in refs/tags/*) echo tag-refused >&2; exit 1;; esac\nexit 0',
    )
    remote = sandbox.origin_main()

    done = sandbox.release()

    assert done.returncode != 0
    assert "tag-refused" in _output(done)
    assert "Push reported a failure" in _output(done)
    assert sandbox.origin_main() == remote
    assert sandbox.origin_tags() == ""


# ---- Review round 1 ----

# What a caller that captures everything looks like in Windows PowerShell 5.1
_REDIRECTED = "try {{ & {script} 2>&1 | Out-String -Width 300; exit 0 }} catch {{ $_ | Out-String; exit 1 }}"


def test_redirected_output_does_not_turn_success_into_failure(sandbox: Sandbox):
    sandbox.create()

    done = sandbox.release(_REDIRECTED)

    assert done.returncode == 0, _output(done)
    assert "Push reported a failure" not in _output(done)
    assert sandbox.origin_tags() == f"v{_today()}"
    assert sandbox.origin_main() == sandbox.head()


@pytest.mark.parametrize("already_today", [False, True], ids=["new-commit", "version-already-today"])
def test_redirected_release_survives_stderr_from_every_git_command(
    sandbox: Sandbox, already_today: bool
):
    if already_today:
        sandbox.create(_INIT.replace("2000.01.01", _today()), _TOML.replace("2000.01.01", _today()))
    else:
        sandbox.create()
    # git now writes to stderr whatever it does, including the staged-changes check
    sandbox.env["GIT_TRACE"] = "1"

    done = sandbox.release(_REDIRECTED)

    del sandbox.env["GIT_TRACE"]
    assert done.returncode == 0, _output(done)
    # premise: the trace of the staged-changes check really reached stderr
    assert "diff --cached --quiet" in " ".join(_output(done).split())
    assert sandbox.origin_tags() == f"v{_today()}"
    assert sandbox.origin_main() == sandbox.head()


def test_redirected_line_ending_warnings_do_not_stop_the_release(sandbox: Sandbox):
    sandbox.create(_INIT.replace("\r\n", "\n"), _TOML.replace("\r\n", "\n"))
    sandbox.git("config", "core.autocrlf", "true")

    done = sandbox.release(_REDIRECTED)

    assert done.returncode == 0, _output(done)
    # premise: git really wrote the warning to stderr
    assert "LF will be replaced by CRLF" in " ".join(_output(done).split())
    assert sandbox.origin_tags() == f"v{_today()}"


def test_redirected_failure_still_stops(sandbox: Sandbox):
    sandbox.create()
    _write_hook(sandbox.work / ".git" / "hooks" / "pre-commit", "echo hook-refused >&2\nexit 1")

    done = sandbox.release(_REDIRECTED)

    assert done.returncode != 0
    assert sandbox.local_tags() == ""
    assert sandbox.origin_tags() == ""


def test_old_local_tags_are_not_pushed_along(sandbox: Sandbox):
    sandbox.create()
    sandbox.git("tag", "-a", "v2000.01.01", "-m", "left over")
    sandbox.git("config", "push.followTags", "true")

    done = sandbox.release()

    assert done.returncode == 0, _output(done)
    assert sandbox.origin_tags() == f"v{_today()}"


def test_version_ignores_the_system_calendar(sandbox: Sandbox):
    sandbox.create()
    command = (
        "$c = New-Object Globalization.CultureInfo('zh-TW'); "
        "$c.DateTimeFormat.Calendar = New-Object Globalization.TaiwanCalendar; "
        "[Threading.Thread]::CurrentThread.CurrentCulture = $c; "
        "Write-Host ('local-format=' + (Get-Date).ToString('yyyy.MM.dd')); "
        "& {script}"
    )

    done = sandbox.release(command)

    # premise: in this session the same format string gives a Minguo year
    assert f"local-format={date.today().year - 1911}." in _output(done), _output(done)
    assert sandbox.origin_tags() == f"v{_today()}", _output(done)


def _flat(done: subprocess.CompletedProcess) -> str:
    return " ".join(_output(done).split())


def test_rejected_push_instructions_lead_back_to_a_working_release(sandbox: Sandbox):
    sandbox.create()
    before = sandbox.head()
    hook = sandbox.origin / "hooks" / "pre-receive"
    _write_hook(hook, "exit 1")
    tag = f"v{_today()}"

    done = sandbox.release()

    text = _flat(done)
    assert done.returncode != 0
    assert f"git ls-remote --tags origin refs/tags/{tag}" in text
    assert f"git push --atomic --no-follow-tags origin main refs/tags/{tag}" in text
    assert f"git tag -d {tag}" in text
    assert "git reset --keep HEAD~1" in text

    # follow the printed instructions, then release again
    sandbox.git("tag", "-d", tag)
    sandbox.git("reset", "--keep", "HEAD~1")
    assert sandbox.head() == before
    hook.unlink()
    assert sandbox.release().returncode == 0
    assert sandbox.origin_tags() == tag


def test_rejected_push_without_a_new_commit_never_suggests_reset(sandbox: Sandbox):
    sandbox.create(_INIT.replace("2000.01.01", _today()), _TOML.replace("2000.01.01", _today()))
    _write_hook(sandbox.origin / "hooks" / "pre-receive", "exit 1")

    done = sandbox.release()

    text = _flat(done)
    assert done.returncode != 0
    assert f"git tag -d v{_today()}" in text
    assert "git reset" not in text


def test_failed_commit_instructions_restore_a_clean_tree(sandbox: Sandbox):
    sandbox.create()
    hook = sandbox.work / ".git" / "hooks" / "pre-commit"
    _write_hook(hook, "exit 1")
    restore = "git restore --staged --worktree -- src/ytdlp_gui/__init__.py pyproject.toml"

    done = sandbox.release()

    assert done.returncode != 0
    assert restore in _flat(done)
    assert "git reset" not in _flat(done)

    sandbox.git(*restore.split()[1:])
    assert sandbox.git("status", "--porcelain", "--untracked-files=no") == ""
    hook.unlink()
    assert sandbox.release().returncode == 0
