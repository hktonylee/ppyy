import json
import os
import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest

import ppyy
from ppyy import files, item, packages, platform


def test_item_restores_script_keys(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(ppyy._setup, "_setups", {})
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    monkeypatch.setattr("builtins.input", lambda prompt: "y")
    calls = []
    item("empty", section="Empty")
    item("tool", section="Tools/Python", done=False, uv=lambda: calls.append("uv"))
    item(".rc", section="Config", copy=lambda: pytest.fail())
    item("installed", section="Tools", done=True, install=lambda: pytest.fail())
    state = tmp_path / "state"
    saved = {
        "Tools/Python / tool": "uv",
        "Config / .rc": "skip",
    }
    state.write_text(json.dumps(saved))
    ppyy.execute_interactively(state_path=state)
    assert calls == ["uv"]
    assert "Tools/Python / tool → uv" in capsys.readouterr().out
    assert json.loads(state.read_text()) == saved


def test_platform(monkeypatch):
    monkeypatch.setattr("sys.platform", "darwin")
    assert platform.is_macos()
    assert not platform.is_linux()
    assert not platform.is_ubuntu()
    monkeypatch.setattr("sys.platform", "linux")
    monkeypatch.setattr("platform.release", lambda: "5.15-Microsoft-WSL2")
    assert platform.is_wsl()
    assert platform.is_linux()
    read = Mock(side_effect=[OSError, 'ID=ubuntu\nVERSION_ID="22.04"\n# comment'])
    monkeypatch.setattr(Path, "read_text", read)
    assert platform.is_ubuntu(before="24.04")
    read.side_effect = OSError
    assert not platform.is_ubuntu()
    read.side_effect = None
    read.return_value = "ID=ubuntu"
    assert platform.is_ubuntu()


@pytest.mark.parametrize(
    "version, expected",
    [
        ("9.10", True),
        ("22.04", True),
        ("24.04", False),
        ("24.10", False),
        ("", False),
        ("unknown", False),
    ],
)
def test_ubuntu_before(monkeypatch, version, expected):
    release = {"ID": "ubuntu", "VERSION_ID": version}
    monkeypatch.setattr(platform, "_os_release", lambda: release)
    assert platform.is_ubuntu()
    assert platform.is_ubuntu(before="24.04") is expected
    release["ID"] = "debian"
    assert not platform.is_ubuntu(before="24.04")


@pytest.fixture
def managers(monkeypatch):
    monkeypatch.setattr(ppyy._setup, "_setups", {})
    monkeypatch.setattr(packages, "_managers", {})
    monkeypatch.setattr("shutil.which", lambda name: None)
    return Mock()


@pytest.mark.parametrize(
    "value, expected",
    [
        (..., ("tool",)),
        ("name with spaces", ("name with spaces",)),
        (["--with=dep", "name with spaces"], ("--with=dep", "name with spaces")),
        ([], ()),
    ],
)
def test_package_arguments_and_forward_references(managers, value, expected):
    task = ppyy.package("tool,alias", section="CLI", custom=value)
    ppyy.package_manager("custom", need=["runtime", "config"])(managers)

    @ppyy.setup("runtime", section="Basic")
    def install_runtime():
        managers("runtime")

    @ppyy.setup("config", section="Basic")
    def configure():
        managers("config")

    managers.assert_not_called()
    ppyy.execute(task)
    assert [args for args, _ in managers.call_args_list] == [
        ("runtime",),
        ("config",),
        expected,
    ]


def test_item_action_needs(managers):
    runtime = item("runtime", section="Tools", install=lambda: managers("runtime"))
    task = item(
        "app",
        section="Tools",
        action_needs={"custom": runtime},
        custom=lambda: managers("app"),
    )
    eligible, _ = ppyy._resolver._eligibility()
    assert eligible(task)
    ppyy.execute(task)
    assert [args for args, _ in managers.call_args_list] == [("runtime",), ("app",)]


def test_item_falls_back_when_action_dependency_is_disabled(managers):
    @ppyy.setup("runtime", section="Tools", enabled=lambda: False)
    def runtime():
        pytest.fail()

    task = item(
        "app",
        section="Tools",
        key="my-app",
        action_needs={"first": runtime},
        first=lambda: pytest.fail(),
        second=managers,
    )
    assert ppyy._setup._key(task) == "Tools / my-app"
    ppyy.execute(task)
    managers.assert_called_once_with()


def test_package_reuses_callable_without_changing_its_setup(managers):
    @ppyy.setup("local", section="Tools")
    def install():
        managers("install")

    task = ppyy.package("app", section="Tools", first=install, second=install)
    ppyy.execute(task)
    assert ppyy._setup._key(install) == "Tools / local"
    managers.assert_called_once_with("install")


def test_package_availability_and_preference(managers):
    enabled = False

    @ppyy.package_manager("first", enabled=lambda: enabled)
    def first(*args):
        managers(*args)

    ppyy.package_manager("last")(managers)
    task = packages.package(
        "app", section="Tools", first=..., local=lambda: managers("local"), last="other"
    )
    ppyy.execute(task)
    managers.assert_called_once_with("local")
    enabled = True
    ppyy.execute(task)
    managers.assert_called_with("app")
    assert packages.package("empty", section="Tools") is None


def test_directory_exists(tmp_path):
    assert files.is_directory_existed is ppyy.checks.directory_exists
    app = tmp_path / "Sample.app"
    installed = ppyy.checks.directory_exists(str(app))
    assert not installed()
    app.touch()
    assert not installed()
    app.unlink()
    app.mkdir()
    assert installed()


def test_file_exists(tmp_path):
    assert files.is_file_existed is ppyy.checks.file_exists
    path = tmp_path / "config"
    installed = ppyy.checks.file_exists(path)
    assert not installed()
    path.touch()
    assert installed()
    assert files.is_file_existed(str(path))()
    path.unlink()
    path.mkdir()
    assert not installed()


def test_package_done_when_replaces_executable_check(managers, monkeypatch):
    monkeypatch.setattr(
        "shutil.which", lambda name: pytest.fail("unexpected PATH check")
    )
    ppyy.package_manager("cask")(managers)
    installed = set()
    task = packages.package(
        "app", section="Tools", cask=..., done_when=lambda: "app" in installed
    )
    ppyy.execute(task)
    installed.add("app")
    ppyy.execute(task)
    managers.assert_called_once_with("app")


def test_package_alias_and_disabled_manager(managers, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: name == "alias")
    ppyy.package_manager("os", disabled_all=[lambda: True])(managers)
    task = packages.package("tool,alias", section="Tools", os=...)
    with pytest.raises(ValueError, match="No eligible path"):
        ppyy.execute(task)
    ppyy.package_manager("custom")(managers)
    other = packages.package("other,alias", section="Tools", custom=...)
    ppyy.execute(other)
    managers.assert_not_called()


def test_invalid_manager_declarations(managers):
    for value in (True, ["ok", 2], ("tuple",)):
        with pytest.raises(TypeError, match="list of strings"):
            ppyy.package("bad", section="CLI", custom=value)
    task = ppyy.package("tool", section="CLI", custom=...)
    with pytest.raises(ValueError, match="Unknown package manager: custom"):
        ppyy.execute(task)
    ppyy.package_manager("custom", need=["runtime"])(managers)
    with pytest.raises(ValueError, match="Duplicate package manager"):
        ppyy.package_manager("custom")(managers)
    with pytest.raises(ValueError, match="runtime.*found 0"):
        ppyy.execute(task)
    for section in ("A", "B"):
        ppyy.setup("runtime", section=section)(lambda: None)
    with pytest.raises(ValueError, match="runtime.*found 2"):
        ppyy.execute_interactively()
    managers.assert_not_called()


def test_configure_files(tmp_path, monkeypatch):
    from ppyy.files import directory, link

    monkeypatch.setattr(ppyy._setup, "_setups", {})
    home = tmp_path / "home"
    home.mkdir()
    root = tmp_path / "repo"
    root.mkdir()
    (root / "source").touch()
    ppyy.files.configure(root=tmp_path, home=home)
    first = directory("dir", section="Old")
    ppyy.files.configure(root=root, home=home)
    second = directory("dir", section="New")
    assert first is not second
    link("source", "dir/link", section="New")
    task = next(
        task for task in ppyy._setup._setups if ppyy._setup._name(task) == "dir/link"
    )
    assert ppyy._setup._setups[task].need == (second,)
    ppyy.execute(task)
    assert (home / "dir/link").samefile(root / "source")


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    actions = {}

    def capture_setup(label, *, action, done_when, **options):
        def register(fn):
            row = actions.setdefault(label, {})
            row["done"] = done_when
            row[action] = fn
            return fn

        return register

    monkeypatch.setattr(files, "setup", capture_setup)
    source = tmp_path / "source"
    source.write_text("sample")
    files.configure(root=tmp_path, home=tmp_path)
    return files, actions, source


def test_directories_and_links(catalog):
    plan, actions, source = catalog
    root = source.parent
    plan.directory("dir", 0o700, section="Config")
    plan.directory("dir/child", section="Config")
    plan.link(source, "dir/link", section="Config")
    plan.hardlink("source", "hard", section="Config")
    plan.directory("source", section="Config")
    assert set(actions) == {"dir", "dir/child", "dir/link", "hard"}
    actions["dir/child"]["mkdir"]()
    actions["dir/link"]["link"]()
    assert not (root / "dir").exists()
    actions["dir"]["mkdir"]()
    assert (root / "dir").stat().st_mode & 0o777 == 0o700
    for _ in range(2):
        actions["dir/link"]["link"]()
        actions["hard"]["hardlink"]()
    assert (root / "dir/link").is_symlink()
    assert (root / "hard").samefile(source)
    plan.link(source, "dir/link", section="Config")
    plan.hardlink(source, "hard", section="Config")
    assert actions["dir/link"]["done"]() and actions["hard"]["done"]()
    (root / "wrong").symlink_to("missing")
    plan.link(source, "wrong", section="Config")
    plan.hardlink(source, "dir", section="Config")
    assert "wrong" not in actions and actions["dir"]["done"]() is True


@pytest.mark.parametrize("directory", [False, True])
def test_symlink_completion_is_live(tmp_path, monkeypatch, directory):
    monkeypatch.setattr(ppyy._setup, "_setups", {})
    source = tmp_path / "source"
    source.mkdir() if directory else source.touch()
    target = tmp_path / "link"
    files.configure(root=tmp_path, home=tmp_path)
    files.link(source, "link", section="Config")
    task = next(task for task, spec in ppyy._setup._setups.items() if spec.optional)
    (done,) = ppyy._setup._setups[task].done_when
    assert not done()
    target.symlink_to("source")
    assert done()
    target.unlink()
    target.symlink_to("missing")
    assert not done()
    (tmp_path / "missing").touch()
    assert not done()


def test_symlink_completion_checks_file_identity(catalog):
    plan, actions, source = catalog
    target = source.parent / "link"
    alias = source.parent / "alias"
    os.link(source, alias)
    target.symlink_to(alias)
    plan.link(source, "link", section="Config")
    done = actions["link"]["done"]
    assert done()

    alias.unlink()
    alias.write_bytes(source.read_bytes())
    assert not done()


def test_link_conflicts_and_rollback(catalog):
    plan, actions, source = catalog
    target = source.parent / "target"
    target.write_text("original")
    plan.link(source, "target", section="Config")
    with pytest.raises(FileNotFoundError):
        files.ops.replace_link(source.parent / "missing", target)
    assert target.read_text() == "original"
    actions["target"]["backup_and_link"]()
    assert target.samefile(source)
    assert target.with_name("target.bak").read_text() == "original"
    with pytest.raises(FileExistsError):
        files.ops.replace_link(source, target)
    target.unlink()
    target.mkdir()
    plan.link(source, "target", section="Config")
    with pytest.raises(FileNotFoundError):
        files.ops.replace_empty_dir(source.parent / "missing", target)
    assert target.is_dir()
    actions["target"]["replace_empty_dir"]()
    assert target.is_symlink()


def test_initial_copy_needs_parent_and_extra_task(tmp_path, monkeypatch):
    monkeypatch.setattr(ppyy._setup, "_setups", {})
    files.configure(root=tmp_path, home=tmp_path)
    (tmp_path / "sample").write_text("sample")
    backup = files.directory("backup", section="Config")
    parent = files.directory("dir", section="Config")
    task = files.copy_file("sample", "dir/config", section="Config", need=[backup])
    assert ppyy._setup._setups[task].need == (parent, backup)
    ppyy.execute(task)
    assert (tmp_path / "backup").is_dir()
    assert (tmp_path / "dir/config").read_text() == "sample"


@pytest.mark.parametrize("action", ["replace", "append"])
@pytest.mark.parametrize("mode", [None, 0o640, 0])
def test_sample_write_permissions(catalog, action, mode):
    plan, actions, source = catalog
    target = source.parent / "config"
    target.write_text("local")
    target.chmod(0o600)
    plan.copy_file(source, "config", section="Config", mode=mode)
    actions["config"][action]()
    assert target.stat().st_mode & 0o777 == (0o600 if mode is None else mode)


def test_copy_file(catalog):
    plan, actions, source = catalog
    target = source.parent / "dir/config"
    plan.copy_file(source, "dir/config", section="Config", mode=0o600)
    copy = actions["dir/config"]["copy"]
    copy()
    assert not target.exists()
    actions["dir"]["mkdir"]()
    copy()
    assert target.stat().st_mode & 0o777 == 0o600
    assert target.read_text() == "sample"
    target.write_text("local")
    plan.copy_file(source, "dir/config", section="Config")
    options = actions["dir/config"]
    assert not options["done"]()
    target.write_text("sample")
    options["append"]()
    assert target.read_text() == "samplesample"
    options["replace"]()
    assert target.read_text() == "sample"
    assert "diff" not in options
    target.unlink()
    target.symlink_to(source)
    assert options["done"]()
    actions.clear()
    plan.copy_file(source, "dir/config", section="Config")
    assert actions["dir/config"]["done"]()
    target.unlink()
    target.symlink_to("missing")
    assert plan.copy_file(source, "dir/config", section="Config") is None


@pytest.mark.parametrize("mode, expected", [(None, 0o640), (0o600, 0o600)])
def test_copy_replaces_link_without_changing_linked_file(catalog, mode, expected):
    plan, actions, source = catalog
    linked = source.parent / "linked"
    linked.write_text("local")
    linked.chmod(0o640)
    target = source.parent / "config"
    target.symlink_to(linked)
    plan.copy_file(source, "config", section="Config", mode=mode)

    options = actions["config"]
    assert not options["done"]()
    options["replace"]()
    assert not target.is_symlink()
    assert target.read_text() == "sample"
    assert target.stat().st_mode & 0o777 == expected
    assert linked.read_text() == "local"
    assert linked.stat().st_mode & 0o777 == 0o640
    assert options["done"]()


def test_immediate_file_operations_keep_existing_imports():
    from ppyy.files import ops

    assert ppyy.files.ops is ops
    for name in (
        "append_once", "inject", "link_to", "parent_ready", "replace_empty_dir", "replace_link"
    ):
        assert getattr(files, name) is getattr(ops, name)


def test_link_task_defers_work_but_ops_link_to_runs_immediately(tmp_path, monkeypatch):
    monkeypatch.setattr(ppyy._setup, "_setups", {})
    files.configure(root=tmp_path, home=tmp_path)
    source = tmp_path / "source"
    source.touch()
    target = tmp_path / "target"
    task = files.link("source", "target", section="Config")
    assert task is not None
    assert not target.is_symlink()
    files.ops.link_to(source, target)
    assert target.is_symlink() and target.samefile(source)


def test_file_edits(tmp_path):
    path = tmp_path / "dir/config"
    files.ops.append_once(path, "skipped")
    assert not path.exists()
    path.parent.mkdir()
    files.ops.append_once(path, "one")
    path.write_text("one")
    files.ops.append_once(path, "two")
    files.ops.append_once(path, "two")
    assert path.read_text() == "one\ntwo\n"
    path.write_text("marker")
    files.ops.inject(path, "marker", "after")
    files.ops.inject(path, "marker", "after")
    files.ops.inject(path, "marker", "before", before=True)
    assert path.read_text() == "before\nmarker\nafter\n"
    with pytest.raises(ValueError, match="Missing"):
        files.ops.inject(path, "unknown", "other")


def test_link_choices_leave_existing_links_alone(catalog):
    plan, actions, source = catalog
    target = source.parent / "config"
    other = source.parent / "other"
    choices = {"new": source, "old": "other"}
    plan.link(section="Tools", dst="config", choices=choices)
    assert not actions["config"]["done"]()
    actions["config"]["new"]()
    assert target.samefile(source)

    plan.link(section="Tools", dst="config", choices=choices)
    options = actions["config"]
    assert options["done"]()
    options["new"]()
    with pytest.raises(FileNotFoundError):
        options["old"]()
    assert target.samefile(source)
    other.write_text("old")
    with pytest.raises(FileExistsError):
        options["old"]()
    assert target.samefile(source)

    actions.clear()
    target.unlink()
    target.symlink_to("unknown")
    plan.link(section="Tools", dst="config", choices=choices)
    assert not actions and target.is_symlink()
    target.unlink()
    target.mkdir()
    plan.link(section="Tools", dst="config", choices=choices)
    assert not actions and target.is_dir()


def test_link_choices_backup(catalog):
    plan, actions, source = catalog
    target = source.parent / "config"
    target.write_text("local")
    plan.link(section="Tools", dst="config", choices={"new": source, "old": "other"})
    assert not actions["config"]["done"]()
    actions["config"]["backup_new"]()
    assert target.samefile(source)
    assert (source.parent / "config.bak").read_text() == "local"


def test_copy_choices(catalog):
    plan, actions, source = catalog
    target = source.parent / "dir/config"
    other = source.parent / "other"
    other.write_text("full")
    choices = {"minimal": "source", "full": other}
    plan.copy_file(section="Tools", dst="dir/config", choices=choices, mode=0o600)
    assert not actions["dir/config"]["done"]()
    actions["dir"]["mkdir"]()
    actions["dir/config"]["minimal"]()
    assert target.read_bytes() == source.read_bytes()
    assert target.stat().st_mode & 0o777 == 0o600

    plan.copy_file(section="Tools", dst="dir/config", choices=choices)
    assert actions["dir/config"]["done"]()
    target.write_text("local")
    plan.copy_file(section="Tools", dst="dir/config", choices=choices)
    assert not actions["dir/config"]["done"]()
    other.unlink()
    with pytest.raises(FileNotFoundError):
        actions["dir/config"]["backup_full"]()
    assert target.read_text() == "local"
    other.write_text("full")
    actions["dir/config"]["backup_full"]()
    actions["dir/config"]["backup_full"]()
    assert target.read_text() == "full"
    assert target.with_name("config.bak").read_text() == "local"
    with pytest.raises(FileExistsError):
        actions["dir/config"]["backup_minimal"]()


@pytest.mark.parametrize("method", [files.link, files.copy_file])
def test_file_choices_accept_item_keyword_names(method, tmp_path, monkeypatch):
    monkeypatch.setattr(ppyy._setup, "_setups", {})
    files.configure(root=tmp_path, home=tmp_path)
    names = ("need", "action_needs", "done", "section", "label")
    method(dst="config", section="Tools", choices=dict.fromkeys(names, "source"))
    actions = [spec.action for spec in ppyy._setup._setups.values()]
    assert actions[: len(names)] == list(names)


def test_existing_copy_prerequisite_checks_file_at_planning(tmp_path, monkeypatch):
    monkeypatch.setattr(ppyy._setup, "_setups", {})
    files.configure(root=tmp_path, home=tmp_path)
    target = tmp_path / "config"
    target.write_text("custom")
    task = files.copy_file("source", "config", section="Tools")
    ppyy.execute(task)
    target.unlink()
    with pytest.raises(ValueError, match="No eligible path for config"):
        ppyy.execute(task)


def test_invalid_file_choices(catalog):
    plan, actions, source = catalog
    for method in (plan.link, plan.copy_file):
        with pytest.raises(ValueError):
            method(section="Tools", dst="config")
        with pytest.raises(ValueError):
            method(section="Tools", src=source, dst="config", choices={"a": source})
        with pytest.raises(ValueError):
            method(section="Tools", dst="config", choices={})
        for invalid in ("skip", "   "):
            with pytest.raises(ValueError):
                method(section="Tools", dst="config", choices={invalid: source})
    with pytest.raises(TypeError, match="hard"):
        plan.link(source, "config", section="Tools", hard=True)
    with pytest.raises(TypeError, match="choices"):
        plan.hardlink(source, "config", section="Tools", choices={"a": source})
    assert not actions


def test_windows_link_status(tmp_path, monkeypatch):
    source = tmp_path / "config"
    convert = Mock(return_value=Mock(stdout="C:/user's home/config\n"))
    check = Mock()
    monkeypatch.setattr(files, "run", convert)
    monkeypatch.setattr(files, "run_powershell", check)
    assert not files._windows_link_done(source, "dst")
    convert.assert_not_called()
    source.touch()
    assert files._windows_link_done(source, "dst")
    convert.assert_called_once_with(
        "wslpath", "-w", source, text=True, capture_output=True
    )
    script = check.call_args[0][0]
    assert 'Get-Item -LiteralPath "dst"' in script
    assert "SymbolicLink" in script
    assert "'C:/user''s home/config'" in script
    assert check.call_args[1] == {"capture_output": True, "timeout": 5}
    check.side_effect = subprocess.CalledProcessError(1, "powershell.exe")
    assert not files._windows_link_done(source, "dst")
    check.side_effect = FileNotFoundError("powershell.exe")
    with pytest.raises(FileNotFoundError):
        files._windows_link_done(source, "dst")
    check.side_effect = subprocess.TimeoutExpired("powershell.exe", 5)
    with pytest.raises(subprocess.TimeoutExpired):
        files._windows_link_done(source, "dst")
    convert.side_effect = subprocess.CalledProcessError(1, "wslpath")
    with pytest.raises(subprocess.CalledProcessError):
        files._windows_link_done(source, "dst")


def test_windows_link_preview(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(ppyy._setup, "_setups", {})
    monkeypatch.setattr("platform.release", lambda: "Linux")
    convert = Mock(return_value=Mock(stdout="C:/user's home/config\n"))
    monkeypatch.setattr(files, "run", convert)

    files.configure(root=tmp_path, home=tmp_path)
    files.windows_link("config", r"$env:USERPROFILE\config", section="Tools")
    (task,) = ppyy._setup._setups
    eligible, _ = ppyy._resolver._eligibility()
    assert not eligible(task)
    monkeypatch.setattr("platform.release", lambda: "microsoft")
    eligible, _ = ppyy._resolver._eligibility()
    assert eligible(task)
    assert capsys.readouterr().out == ""
    task()
    convert.assert_called_once_with(
        "wslpath", "-w", tmp_path / "config", text=True, capture_output=True
    )
    assert capsys.readouterr().out == (
        r"""PowerShell: New-Item -ItemType SymbolicLink -Path "$env:USERPROFILE\config" -Value 'C:/user''s home/config'"""
        "\n"
    )


@pytest.mark.parametrize(
    "options",
    [
        {"marker": "marker", "src": "snippet"},
        {"patcher": ppyy.patch.insert_line_after("marker", "settings")},
    ],
)
def test_patch_if_exists_after_prerequisite(tmp_path, monkeypatch, options):
    monkeypatch.setattr(ppyy._setup, "_setups", {})
    home = tmp_path / "home"
    home.mkdir()
    files.configure(root=tmp_path, home=home)
    target = home / "config"
    (tmp_path / "snippet").write_text("settings\n")
    calls = []

    @ppyy.setup("profile", section="Tools")
    def create():
        calls.append("create")
        target.write_text("marker\n")

    task = files.patch_if_exists(
        "config", need=[create], section="Tools", **options
    )
    assert ppyy._setup._key(task) == "Tools / config"
    ppyy.execute(task)
    ppyy.execute(task)
    assert calls == ["create"]
    assert target.read_text() == "marker\nsettings\n"


def test_patch_if_exists_rechecks_target(catalog):
    plan, actions, source = catalog
    plan.patch_if_exists(
        "source", marker="sample", text="before", before=True, section="Tools"
    )
    row = actions["source"]
    assert not row["done"]()
    source.unlink()
    row["patch"]()
    assert not source.exists()
    source.write_text("other")
    with pytest.raises(ValueError, match="Missing sample"):
        row["patch"]()
    source.write_text("sample\n")
    row["patch"]()
    assert source.read_text() == "before\nsample\n"
    assert row["done"]()


@pytest.mark.parametrize("kwargs", [{}, {"src": "snippet", "text": "inline"}])
def test_patch_if_exists_requires_one_source(kwargs):
    with pytest.raises(ValueError, match="exactly one"):
        files.patch_if_exists("config", marker="marker", section="Tools", **kwargs)


def test_bind_mount_guards(catalog, monkeypatch, tmp_path):
    plan, actions, _ = catalog
    table = tmp_path / "fstab"
    table.touch()
    source = tmp_path / "src"
    target = tmp_path / "dst"
    run = Mock()
    monkeypatch.setattr(files, "run", run)
    plan.bind_mount("src", "dst", fstab=table, section="Tools")
    row = actions["Bind dst"]
    bind = row["bind"]
    with pytest.raises(ValueError):
        bind()
    source.mkdir()
    bind()
    assert not target.exists()
    target.symlink_to(source)
    with pytest.raises(ValueError):
        bind()
    assert plan.bind_mount("src", "dst", fstab=table, section="Other") is None
    target.unlink()
    actions["dst"]["mkdir"]()
    (target / "data").touch()
    with pytest.raises(FileExistsError):
        bind()
    (target / "data").unlink()
    valid = f"{source} {target} none defaults,bind 0 0\n"
    for entry in (
        f"/other {target} none bind 0 0\n",
        f"{source} {target} none rbind 0 0\n",
        valid + f"/other {target} none bind 0 0\n",
    ):
        table.write_text(entry)
        assert not row["done"]()
        with pytest.raises(FileExistsError):
            bind()
    table.write_text(valid)
    assert row["done"]()
    bind()
    run.assert_not_called()
    table.write_text(f"\n# {target} none bind 0 0\n/dev/x /mnt auto defaults 0 0")
    assert not row["done"]()
    bind()
    run.assert_called_once_with(
        "sudo",
        "tee",
        "-a",
        table,
        input=f"\n{source} {target} none bind 0 0\n",
        text=True,
    )


def test_bind_mount_escaped_paths(catalog, monkeypatch, tmp_path):
    plan, actions, _ = catalog
    (tmp_path / "src dir").mkdir()
    table = tmp_path / "fstab"
    table.touch()
    run = Mock()
    monkeypatch.setattr(files, "run", run)
    plan.bind_mount("src dir", "mount dir", fstab=table, section="Tools")
    actions["mount dir"]["mkdir"]()
    row = actions["Bind mount dir"]
    row["bind"]()
    entry = run.call_args[1]["input"]
    assert r"src\040dir" in entry and r"mount\040dir" in entry
    table.write_text(entry)
    assert row["done"]()


def test_package_rechecks_after_manager_install(managers, monkeypatch):
    available = set()
    monkeypatch.setattr("shutil.which", available.__contains__)
    ppyy.package_manager("custom", need=["runtime"])(managers)

    @ppyy.setup("runtime", section="Tools")
    def runtime():
        available.add("alias")

    task = ppyy.package("tool,alias", section="Tools", custom=...)
    ppyy.execute(task)
    assert available == {"alias"}
    managers.assert_not_called()


def test_live_directory_and_copy_checks(catalog):
    plan, actions, source = catalog
    plan.copy_file("source", "dir/config", section="Files")
    folder = source.parent / "dir"
    assert not actions["dir"]["done"]()
    folder.mkdir()
    assert actions["dir"]["done"]()
    assert not actions["dir/config"]["done"]()
    target = folder / "config"
    target.write_bytes(source.read_bytes())
    assert actions["dir/config"]["done"]()
    target.write_text("edited")
    assert not actions["dir/config"]["done"]()


def test_direct_copy_rejects_changed_destination(tmp_path, monkeypatch):
    monkeypatch.setattr(ppyy._setup, "_setups", {})
    files.configure(root=tmp_path, home=tmp_path)
    (tmp_path / "sample").write_text("sample")
    target = tmp_path / "config"
    task = files.copy_file(
        "sample", "config", section="Tools", need=[lambda: target.write_text("custom")]
    )
    with pytest.raises(ValueError, match="Action no longer available"):
        ppyy.execute(task)
    assert target.read_text() == "custom"


def test_composite_patch(catalog, monkeypatch):
    plan, actions, source = catalog
    p = ppyy.patch
    edit = p.compose(p.insert_line_after("sample", "x\ny"), p.replace_substr("1", "2"))
    plan.patch_if_exists("source", edit, section="Tools")
    row = actions["source"]
    source.unlink()
    assert not row["done"]()
    row["patch"]()
    assert not source.exists()
    source.write_bytes(b"sample\r\n1")
    writes = []
    original = Path.open

    def track(path, mode="r", **kwargs):
        if mode == "w":
            writes.append(path)
        return original(path, mode, **kwargs)

    monkeypatch.setattr(Path, "open", track)
    assert not row["done"]()
    row["patch"]()
    assert source.read_bytes() == b"sample\r\nx\r\ny\r\n2"
    assert row["done"]()
    row["patch"]()
    assert writes == [source]


@pytest.mark.parametrize(
    "edit, error",
    [
        (
            ppyy.patch.compose(
                ppyy.patch.insert_after("s", "!"),
                ppyy.patch.insert_before("missing", "x"),
            ),
            "Missing",
        ),
        (ppyy.patch.replace_substr("s", "x"), "Unstable"),
        (
            ppyy.patch.compose(
                ppyy.patch.insert_after("sample", "!"),
                ppyy.patch.replace_substr("sample", "other"),
            ),
            "Unstable",
        ),
    ],
)
def test_failed_patch(catalog, edit, error):
    plan, actions, source = catalog
    source.write_text("samples")
    plan.patch_if_exists("source", edit, section="Tools")
    row = actions["source"]
    assert not row["done"]()
    with pytest.raises(ValueError, match=error) as exc:
        row["patch"]()
    assert str(source) in str(exc.value)
    assert source.read_text() == "samples"


def test_patch_arguments():
    with pytest.raises(ValueError, match="patcher or marker"):
        files.patch_if_exists("config")
    for arg in ("marker", "src", "text", "before"):
        with pytest.raises(ValueError, match="Cannot combine"):
            files.patch_if_exists("config", ppyy.patch.compose(), **{arg: False})
