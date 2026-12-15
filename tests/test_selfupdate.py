"""Updating Hexcast itself in place (hexcast_core/selfupdate.py): the program's files are
replaced, media/ config/ plugins/ are never touched."""

import http.server
import io
import os
import subprocess
import threading
import zipfile
from pathlib import Path

import pytest

from conftest import ROOT
from hexcast_core import selfupdate
from hexcast_core.installer import InstallError

NEW = {
    "hexcast.py": "print('new')\n",
    "VERSION": "9.9.0\n",
    "hexcast_core/__init__.py": "# new\n",
    "hexcast_core/fresh.py": "x = 1\n",
    "static/page.html": "<p>new</p>",
    "start.sh": "#!/bin/bash\necho new\n",
    "start.command": "#!/bin/bash\nexec /bin/bash ./start.sh\n",
    "start.bat": "@echo off\r\n",
    "media/.gitkeep": "",
    "media/audio/shipped.wav": "must never arrive",
    "config/twitch_core.json": "must never arrive",
    "plugins/.gitkeep": "",
}


def archive(files=NEW, wrapper="hexcast-main/", link=None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, text in files.items():
            info = zipfile.ZipInfo(wrapper + name)
            info.external_attr = (0o100755 if name.startswith("start.") and name != "start.bat" else 0o100644) << 16
            zf.writestr(info, text)
        if link:
            info = zipfile.ZipInfo(wrapper + link)
            info.external_attr = 0o120777 << 16
            zf.writestr(info, "/etc/passwd")
    return buf.getvalue()


@pytest.fixture
def install(tmp_path):
    """An installed, used Hexcast 1.0 in a temp folder."""
    root = tmp_path / "Hexcast"
    for name, text in {
        "hexcast.py": "print('old')\n", "VERSION": "1.0.0\n",
        "hexcast_core/__init__.py": "# old\n", "hexcast_core/gone.py": "old = True\n",
        "hexcast_core/__pycache__/gone.cpython-314.pyc": "bytes",
        "static/page.html": "<p>old</p>", "static/mine.txt": "a file the streamer put here",
        "start.sh": "#!/bin/bash\necho old\n", "start.bat": "@echo off\r\n",
        "media/audio/horn.wav": "my sound", "config/twitch_core.json": '{"secret": 1}',
        "plugins/twitch/plugin.json": '{"id": "twitch"}', ".venv/pyvenv.cfg": "home = x",
    }.items():
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8", newline="")
    return root


def put(tmp_path, data: bytes) -> Path:
    z = tmp_path / "download.zip"
    z.write_bytes(data)
    return z


def test_the_program_is_replaced_and_the_streamers_things_are_not(install, tmp_path):
    bat_before = (install / "start.bat").stat().st_mtime_ns
    steps = []
    out = selfupdate.apply_archive(put(tmp_path, archive()), install, steps.append)
    assert out["version"] == "9.9.0" and out["removed"] == 1 and steps
    assert (install / "VERSION").read_text().strip() == "9.9.0"
    assert (install / "hexcast.py").read_text() == "print('new')\n"
    assert (install / "hexcast_core/fresh.py").exists()
    assert not (install / "hexcast_core/gone.py").exists()                  # no stale module left to import
    assert (install / "static/mine.txt").exists()                           # outside hexcast_core nothing is removed
    assert (install / "start.command").exists()
    assert (install / "start.bat").stat().st_mtime_ns == bat_before         # unchanged files are not rewritten
    # the streamer's own
    assert (install / "media/audio/horn.wav").read_text() == "my sound"
    assert not (install / "media/audio/shipped.wav").exists()
    assert (install / "config/twitch_core.json").read_text() == '{"secret": 1}'
    assert (install / "plugins/twitch/plugin.json").exists() and (install / ".venv/pyvenv.cfg").exists()
    assert not (install / selfupdate.STAGE).exists()
    # running it again changes nothing
    assert selfupdate.apply_archive(put(tmp_path, archive()), install)["changed"] == 0


@pytest.mark.skipif(os.name == "nt", reason="Windows has no executable mark")
def test_the_launchers_stay_double_clickable(install, tmp_path):
    selfupdate.apply_archive(put(tmp_path, archive()), install)
    assert os.access(install / "start.sh", os.X_OK) and os.access(install / "start.command", os.X_OK)


def test_a_download_that_is_not_hexcast_changes_nothing(install, tmp_path):
    for bad in (b"not a zip at all",
                archive({"README.md": "some other project", "VERSION": "3.0"}),
                archive(link="hexcast_core/evil"),
                archive({**NEW, "../outside.txt": "x"}),
                archive({**NEW, "VERSION": ""})):
        with pytest.raises(InstallError):
            selfupdate.apply_archive(put(tmp_path, bad), install)
        assert (install / "VERSION").read_text().strip() == "1.0.0"
        assert (install / "hexcast.py").read_text() == "print('old')\n"
        assert not (install / selfupdate.STAGE).exists()
    assert not (tmp_path / "outside.txt").exists()


def test_a_file_in_use_stops_the_update_before_the_version_changes(install, tmp_path, monkeypatch):
    monkeypatch.setattr(selfupdate, "REPLACE_TRIES", 2)
    monkeypatch.setattr(selfupdate, "REPLACE_WAIT", 0.01)
    real = os.replace

    def stubborn(src, dest):
        if Path(dest).name == "page.html":
            raise PermissionError("in use")
        return real(src, dest)

    monkeypatch.setattr(selfupdate.os, "replace", stubborn)
    with pytest.raises(InstallError, match="in use"):
        selfupdate.apply_archive(put(tmp_path, archive()), install)
    assert (install / "VERSION").read_text().strip() == "1.0.0"             # still offers the update
    monkeypatch.setattr(selfupdate.os, "replace", real)
    assert selfupdate.apply_archive(put(tmp_path, archive()), install)["version"] == "9.9.0"


def git(cwd, *args):
    r = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false",
                        "-c", "core.autocrlf=false", *args], cwd=cwd, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return r.stdout


@pytest.fixture
def checkout(tmp_path):
    """A published Hexcast 1.0 (`origin`) and somebody's clone of it, with their own sounds."""
    origin = tmp_path / "origin"
    origin.mkdir()
    git(origin, "init", "-q", "-b", "main")
    for name, text in {"hexcast.py": "print('old')\n", "VERSION": "1.0.0\n", "hexcast_core/__init__.py": "# old\n",
                       ".gitignore": "media/\nconfig/\nplugins/\n"}.items():
        (origin / name).parent.mkdir(parents=True, exist_ok=True)
        (origin / name).write_text(text, encoding="utf-8", newline="")
    git(origin, "add", "-A")
    git(origin, "commit", "-q", "-m", "1.0")
    clone = tmp_path / "Hexcast"
    git(tmp_path, "clone", "-q", "-c", "core.autocrlf=false", str(origin), str(clone))
    (clone / "media").mkdir()
    (clone / "media" / "horn.wav").write_text("my sound")
    return origin, clone


def publish(origin, version="9.9.0"):
    (origin / "VERSION").write_text(version + "\n", encoding="utf-8", newline="")
    (origin / "hexcast.py").write_text("print('new')\n", encoding="utf-8", newline="")
    git(origin, "commit", "-q", "-am", version)


def test_a_git_checkout_is_updated_with_git_pull(checkout):
    origin, clone = checkout
    assert selfupdate.is_checkout(clone) and selfupdate.blocked(clone) == ""
    publish(origin)
    up = selfupdate.CoreUpdater(clone)
    assert up.run("http://127.0.0.1:9/never-fetched.zip")["version"] == "9.9.0"      # no ZIP is downloaded
    assert (clone / "hexcast.py").read_text() == "print('new')\n"
    assert (clone / "media" / "horn.wav").read_text() == "my sound"
    assert git(clone, "status", "--porcelain", "--untracked-files=no") == ""


def test_a_checkout_with_changes_of_its_own_is_left_alone(checkout):
    origin, clone = checkout
    publish(origin)
    (clone / "hexcast.py").write_text("print('mine')\n", encoding="utf-8", newline="")
    with pytest.raises(InstallError, match="changes of its own.*hexcast.py"):
        selfupdate.CoreUpdater(clone).run("")
    assert (clone / "hexcast.py").read_text() == "print('mine')\n"
    assert (clone / "VERSION").read_text().strip() == "1.0.0"


def test_a_checkout_that_went_its_own_way_is_left_alone(checkout):
    origin, clone = checkout
    publish(origin)
    (clone / "notes.txt").write_text("mine")
    git(clone, "add", "notes.txt")
    git(clone, "commit", "-q", "-m", "my own commit")
    with pytest.raises(InstallError, match="git pull did not work"):
        selfupdate.CoreUpdater(clone).run("")
    assert (clone / "VERSION").read_text().strip() == "1.0.0"


def test_a_pull_that_brings_no_new_version_says_so(checkout):
    origin, clone = checkout
    with pytest.raises(InstallError, match="no new version"):
        selfupdate.CoreUpdater(clone).run("")


def test_a_checkout_without_git_installed_keeps_the_link(install, monkeypatch):
    assert selfupdate.blocked(install) == ""
    (install / ".git").mkdir()
    monkeypatch.setattr(selfupdate.shutil, "which", lambda name: None)
    assert "git is not installed" in selfupdate.blocked(install)
    with pytest.raises(InstallError, match="git pull"):
        selfupdate.CoreUpdater(install).run("http://127.0.0.1:9/x.zip")


def test_the_whole_update_from_a_local_server(install):
    data = archive()

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            ok = self.path == "/hexcast.zip"
            self.send_response(200 if ok else 404)
            self.end_headers()
            if ok:
                self.wfile.write(data)

        def log_message(self, *a):
            pass

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{httpd.server_address[1]}"
        up = selfupdate.CoreUpdater(install)
        assert up.start(base + "/missing.zip")
        for _ in range(200):
            if not up.view()["busy"]:
                break
            threading.Event().wait(0.05)
        assert up.view()["error"] and not up.view()["done"]
        assert (install / "VERSION").read_text().strip() == "1.0.0"

        assert up.start(base + "/hexcast.zip")
        for _ in range(200):
            if not up.view()["busy"]:
                break
            threading.Event().wait(0.05)
        assert up.view() == {"busy": False, "step": "", "error": "", "done": True, "version": "9.9.0"}
        assert (install / "VERSION").read_text().strip() == "9.9.0"
    finally:
        httpd.shutdown()


def test_the_mac_launchers_are_committed_as_executable():
    """GitHub's ZIP takes this from git; without it a double-click on start.command is refused.
    Windows cannot show the mark, so it lives only in git's index: set it with
    `git update-index --chmod=+x start.command start.sh` and commit from a terminal
    (a tool that un-stages and re-stages files drops it again)."""
    if not (ROOT / ".git").exists():
        pytest.skip("not a git checkout")
    out = subprocess.run(["git", "ls-files", "-s", "start.command", "start.sh"], cwd=ROOT,
                         capture_output=True, text=True, timeout=30).stdout.split("\n")
    modes = {line.split("\t")[1]: line.split()[0] for line in out if line.strip()}
    assert modes == {"start.command": "100755", "start.sh": "100755"}


def test_the_running_app_updates_a_checkout_with_git():
    """The tests run from a git checkout: the button is offered and says it uses git. It is not
    pressed here - that would pull into the very checkout under test."""
    if not (ROOT / ".git").exists():
        pytest.skip("not a git checkout")
    import importlib
    import sys
    from fastapi.testclient import TestClient
    sys.modules.pop("hexcast", None)
    hexcast = importlib.import_module("hexcast")
    try:
        with TestClient(hexcast.app) as client:
            v = client.get("/api/version").json()
            assert v["update_how"] == "git" and v["update_blocked"] == ""
            assert v["can_update"] is v["check_enabled"]
            assert v["update"] == {"busy": False, "step": "", "error": "", "done": False, "version": ""}
            assert client.post("/api/core/update", headers={"sec-fetch-site": "cross-site"}).status_code == 403
    finally:
        for name in [n for n in sys.modules if n == "hexcast" or n.startswith("hexcast_plugins")]:
            del sys.modules[name]
