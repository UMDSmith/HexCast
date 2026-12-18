"""Updating Hexcast itself from the top bar: "Update to 2.6" replaces the program's own files
in place, so nobody has to unpack a ZIP over (or next to) their folder.

What it does, in this order:

  1. downloads the repository archive from GitHub - the same archive a module update uses;
  2. checks it (it must be a Hexcast: hexcast.py, VERSION, hexcast_core/) and unpacks it into a
     staging folder inside the Hexcast folder; nothing of the running copy is touched yet;
  3. moves each changed file into place. media/, config/ and plugins/ - the streamer's sounds,
     settings and installed modules - are never read, written or removed, and neither is .venv;
  4. writes VERSION last, so a copy that stopped half-way still says it is the old version
     and offers the update again (running it again is harmless).

The running program keeps its old code in memory, so the new version starts the next time
Hexcast is started; the launcher then installs any packages the new version needs. Installed
modules are not changed: their own "Update to ..." buttons appear as usual.

A git checkout is updated with git itself instead (pull_checkout below): the same button runs a
fast-forward-only `git pull`, and refuses - changing nothing - when the checkout has changes of
its own. A Docker container (rebuild the image) is refused.

When the files are already the newest version and only the running program is older (a `git pull`
or a commit made while Hexcast ran, a ZIP unpacked over it), there is nothing to update: the top
bar asks for the restart instead (hexcast.py, _core_state).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import threading
import time
import zipfile
from pathlib import Path

from .installer import ARCHIVE_ENTRIES_MAX, DOWNLOAD_MAX, UNZIPPED_MAX, InstallError, _clean_parts
from .versions import check_url

KEEP = ("media", "config", "plugins")             # the streamer's own: never touched
NEVER = KEEP + (".venv", ".git", ".update-stage")
REQUIRED = ("hexcast.py", "VERSION", "hexcast_core/__init__.py")
PRUNE = ("hexcast_core",)                         # files gone from the new version are removed here
LAUNCHERS = ("start.sh", "start.command")
STAGE = ".update-stage"
REPLACE_TRIES = 8
REPLACE_WAIT = 0.4


def is_checkout(root: Path) -> bool:
    return (Path(root) / ".git").exists()


def blocked(root: Path) -> str:
    """Why this copy cannot update itself ("" when it can)."""
    if is_checkout(root) and not shutil.which("git"):
        return "This copy of Hexcast is a git checkout, but git is not installed here - update it with: git pull"
    if os.path.exists("/.dockerenv"):
        return "Hexcast is running in Docker - update it by rebuilding the image"
    if not os.access(root, os.W_OK):
        return "Hexcast cannot write to its own folder"
    return ""


def download(url: str, dest: Path) -> None:
    import httpx
    try:
        check_url(url, "the download address")
        size = 0
        with httpx.stream("GET", url, follow_redirects=True, timeout=30,
                          headers={"User-Agent": "Hexcast-update"}) as r:
            for hop in list(r.history) + [r]:
                check_url(str(hop.url), "the download address")
            r.raise_for_status()
            with open(dest, "wb") as f:
                for chunk in r.iter_bytes(65536):
                    size += len(chunk)
                    if size > DOWNLOAD_MAX:
                        raise InstallError("the download is far larger than expected - stopped")
                    f.write(chunk)
    except httpx.HTTPError as exc:
        raise InstallError(f"the download failed: {exc}") from None
    except ValueError as exc:
        raise InstallError(str(exc)) from None


def _same(a: Path, b: Path) -> bool:
    try:
        if a.stat().st_size != b.stat().st_size:
            return False
        with open(a, "rb") as fa, open(b, "rb") as fb:
            while True:
                x, y = fa.read(65536), fb.read(65536)
                if x != y:
                    return False
                if not x:
                    return True
    except OSError:
        return False


def _replace(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    for i in range(REPLACE_TRIES):
        try:
            os.replace(src, dest)
            return
        except OSError:
            if i + 1 == REPLACE_TRIES:
                raise InstallError(f"could not replace {dest.name} - it is in use. Close anything that has it "
                                   f"open and press Update again") from None
            time.sleep(REPLACE_WAIT)


def apply_archive(zip_path: Path, root: Path, log=lambda line: None) -> dict:
    """Put the archive's Hexcast over the one in `root`. Returns {"version", "changed", "removed"}."""
    root = root.resolve()
    try:
        zf = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile:
        raise InstallError("the download is not a zip file") from None
    stage = root / STAGE
    shutil.rmtree(stage, ignore_errors=True)
    try:
        with zf:
            infos = zf.infolist()
            if len(infos) > ARCHIVE_ENTRIES_MAX or sum(i.file_size for i in infos) > UNZIPPED_MAX:
                raise InstallError("the archive is far larger than expected")
            files = []
            for i in infos:
                if (i.external_attr >> 16) & 0o170000 == 0o120000:
                    raise InstallError("the archive contains a symbolic link")
                if not i.is_dir():
                    files.append((i, _clean_parts(i.filename)))
            tops = {p[0] for _, p in files}
            strip = 1 if len(tops) == 1 and all(len(p) > 1 for _, p in files) else 0   # GitHub's 'hexcast-main/'
            wanted: list[tuple[zipfile.ZipInfo, tuple[str, ...]]] = []
            for i, parts in files:
                rel = tuple(parts[strip:])
                if not rel or rel[0] in NEVER or rel[0].startswith("hexcast.log"):
                    continue
                if root not in root.joinpath(*rel).resolve().parents:
                    raise InstallError(f"the archive has an unsafe path: {i.filename!r}")
                wanted.append((i, rel))
            names = {"/".join(rel) for _, rel in wanted}
            missing = [n for n in REQUIRED if n not in names]
            if missing:
                raise InstallError("the download is not a Hexcast (no " + ", ".join(missing) + ")")

            log("Unpacking ...")
            for i, rel in wanted:
                target = stage.joinpath(*rel)
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(i) as src, open(target, "wb") as out:
                    shutil.copyfileobj(src, out)
                if os.name != "nt" and ((i.external_attr >> 16) & 0o111 or "/".join(rel) in LAUNCHERS):
                    os.chmod(target, 0o755)       # the launchers must stay double-clickable

        version = (stage / "VERSION").read_text(encoding="utf-8").strip()
        if not version or len(version) > 40:
            raise InstallError("the download has no usable VERSION")

        log(f"Installing Hexcast {version} ...")
        changed = 0
        order = sorted(names - {"VERSION"}) + ["VERSION"]          # VERSION last: see the module text
        for name in order:
            src, dest = stage / name, root / name
            if dest.is_file() and _same(src, dest):
                if os.name != "nt" and name in LAUNCHERS:
                    try:
                        os.chmod(dest, 0o755)
                    except OSError:
                        pass
                continue
            _replace(src, dest)
            changed += 1

        removed = 0
        for folder in PRUNE:
            base = root / folder
            for p in (list(base.rglob("*")) if base.is_dir() else []):
                rel = p.relative_to(root).as_posix()
                if p.is_file() and "__pycache__" not in p.parts and rel not in names:
                    try:
                        p.unlink()
                        removed += 1
                    except OSError:
                        pass
        return {"version": version, "changed": changed, "removed": removed}
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def _git(root: Path, *args: str, timeout: int = 180) -> subprocess.CompletedProcess:
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", LC_ALL="C")      # never sit waiting for a password
    try:
        return subprocess.run(["git", *args], cwd=root, env=env, capture_output=True, text=True,
                              errors="replace", timeout=timeout, stdin=subprocess.DEVNULL,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise InstallError("git did not answer in time - try again, or run: git pull")
    except OSError as exc:
        raise InstallError(f"git could not be started: {exc}")


def _last_line(r: subprocess.CompletedProcess) -> str:
    lines = [x.strip() for x in (r.stderr + "\n" + r.stdout).splitlines() if x.strip()]
    return lines[-1][:300] if lines else "git gave no reason"


def version_on_disk(root: Path) -> str:
    """The version this copy's files are ("" when VERSION cannot be read). It can be newer than the
    running program's: after the update button, a `git pull` or a ZIP unpacked over the folder, the
    new files wait for the next start."""
    try:
        return (root / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def pull_checkout(root: Path, log=lambda line: None) -> dict:
    """Update a git checkout the way its owner would: `git pull --ff-only`, from whatever the
    checkout already follows. Nothing is changed when the checkout has edits of its own, or when
    its history and the published one have gone different ways."""
    root = Path(root)
    before = version_on_disk(root)
    r = _git(root, "status", "--porcelain", "--untracked-files=no")
    if r.returncode:
        raise InstallError(f"git could not read this checkout: {_last_line(r)}")
    edited = [line[3:].strip() for line in r.stdout.splitlines() if line.strip()]
    if edited:
        more = f" and {len(edited) - 3} more" if len(edited) > 3 else ""
        raise InstallError("This git checkout has changes of its own (" + ", ".join(edited[:3]) + more +
                           ") - commit or undo them, then update again")
    log("Pulling the new Hexcast with git ...")
    r = _git(root, "pull", "--ff-only")
    if r.returncode:
        raise InstallError(f"git pull did not work: {_last_line(r)}")
    version = version_on_disk(root)
    if not version or len(version) > 40:
        raise InstallError("the checkout has no usable VERSION after git pull")
    if version == before:
        raise InstallError("git pull brought no new version - this checkout may follow a different "
                           "branch or repository than the one Hexcast checks for updates")
    return {"version": version, "changed": 0, "removed": 0}


class CoreUpdater:
    """One update at a time, on a background thread; the top bar polls view()."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self._lock = threading.Lock()
        self.busy = False
        self.step = ""
        self.error = ""
        self.done_version = ""

    def view(self) -> dict:
        return {"busy": self.busy, "step": self.step, "error": self.error,
                "done": bool(self.done_version), "version": self.done_version}

    def start(self, url: str) -> bool:
        with self._lock:
            if self.busy:
                return False
            self.busy, self.error = True, ""
            self.step = "Pulling the new Hexcast with git ..." if is_checkout(self.root) else "Downloading the new Hexcast ..."
        threading.Thread(target=self._run, args=(url,), name="hexcast-update", daemon=True).start()
        return True

    def run(self, url: str) -> dict:
        """Download and apply now (the thread's work; also what the tests call)."""
        reason = blocked(self.root)
        if reason:
            raise InstallError(reason)
        if is_checkout(self.root):
            return pull_checkout(self.root, self._log)
        fd, tmp = tempfile.mkstemp(suffix=".zip")
        os.close(fd)
        try:
            download(url, Path(tmp))
            return apply_archive(Path(tmp), self.root, self._log)
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass

    def _log(self, line: str) -> None:
        self.step = line

    def _run(self, url: str) -> None:
        try:
            self.done_version = self.run(url)["version"]
            self.step = ""
        except InstallError as exc:
            self.error = str(exc)
        except Exception as exc:                  # never leave the button spinning
            self.error = f"the update failed: {exc}"
        finally:
            self.busy = False
