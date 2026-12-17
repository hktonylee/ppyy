import sys
from unittest.mock import patch

import pytest

import ppyy
from ppyy import execute, execute_interactively, predicate


@pytest.fixture(autouse=True)
def isolated_tasks(monkeypatch, tmp_path):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    monkeypatch.setattr(ppyy, "_setups", {})


def test_setup_preserves_function_and_checks_conditions_when_resolving():
    calls = []

    def task():
        calls.append("called")

    registered = ppyy.setup(enabled=lambda: False)(task)
    assert registered is task
    with pytest.raises(ValueError, match="No eligible path"):
        execute(registered)
    assert not calls
    registered()
    assert calls == ["called"]


@predicate
def unix():
    return sys.platform in ("linux", "macos")


@predicate
def macos():
    return sys.platform == "macos"


@pytest.mark.parametrize(
    "condition, expected",
    [
        ("enabled_any", ["linux", "macos"]),
        ("enabled_all", ["macos"]),
        ("disabled_any", ["other"]),
        ("disabled_all", ["linux", "other"]),
    ],
)
def test_setup_groups(condition, expected):
    calls = []

    @ppyy.setup(**{condition: [unix, macos]})
    def task():
        calls.append(sys.platform)

    for system in ("linux", "macos", "other"):
        with patch("sys.platform", system):
            execute_interactively()
    assert calls == expected


def test_setup_registration_combines_groups_and_respects_veto():
    calls = []

    def yes():
        return True

    def no():
        return False

    @ppyy.setup(enabled_all=[yes], enabled_any=[no, yes], disabled_all=[yes, no])
    def allowed():
        calls.append("allowed")

    @ppyy.setup(enabled=yes, disabled_any=[no, yes])
    def blocked():
        pytest.fail()

    execute_interactively()
    assert calls == ["allowed"]


@pytest.mark.parametrize("platform", ["linux", "macos", "other"])
def test_ordered_nested_paths(platform):
    calls = []

    @ppyy.setup(enabled=macos)
    def brew():
        calls.append("macos")

    @ppyy.setup(enabled=unix, disabled=macos)
    def shell():
        calls.append("linux")

    @ppyy.setup(need_first=[brew, shell])
    def uv():
        calls.append("uv")

    def pip():
        calls.append("pip")

    @ppyy.setup(need_first=[uv, pip])
    def ipython():
        calls.append("ipython")

    with patch("sys.platform", platform):
        execute(ipython)
    if platform == "other":
        assert calls == ["pip", "ipython"]
    else:
        assert calls == [platform, "uv", "ipython"]


def test_no_path():
    @ppyy.setup(enabled_any=[macos, unix])
    def python():
        pytest.fail()

    @ppyy.setup(need_first=[python])
    def app():
        pytest.fail()

    with patch("sys.platform", "other"), pytest.raises(
        ValueError, match="No eligible path for app"
    ):
        execute(app)


def test_failure_stops_execution():
    def fail():
        raise RuntimeError("install failed")

    def fallback():
        pytest.fail()

    @ppyy.setup(need_first=[fail, fallback])
    def app():
        pytest.fail()

    with pytest.raises(RuntimeError, match="install failed"):
        execute(app)


def test_invalid_setups():
    with pytest.raises(ValueError, match="at least one"):
        ppyy.setup(need_first=[])

    @ppyy.setup()
    def app():
        pass

    ppyy.setup(need_first=[app])(app)
    with pytest.raises(ValueError, match="already has"):
        ppyy.setup(need_first=[app])(app)
    with pytest.raises(ValueError, match="cycle at app"):
        execute(app)


def test_plan_all_roots_before_running_shared_dependency(capsys):
    calls = []

    @ppyy.setup(enabled=macos)
    def hidden():
        pytest.fail()

    @ppyy.setup()
    def first():
        calls.append("first")

    def fallback():
        pytest.fail()

    @ppyy.setup(enabled_any=[macos, unix])
    def dependency():
        calls.append("dependency")

    @ppyy.setup(need_first=[fallback, dependency], ask=True)
    def shared():
        calls.append("shared")

    @ppyy.setup(need_first=[shared])
    def second():
        calls.append("second")

    @ppyy.setup(need_first=[shared])
    def third():
        calls.append("third")

    answers = iter(["bad", "0", "3", " 2 "])

    def answer(prompt):
        assert not calls
        return next(answers)

    with patch("sys.platform", "linux"), patch("builtins.input", side_effect=answer):
        execute_interactively()
    assert calls == ["first", "dependency", "shared", "second", "third"]
    assert capsys.readouterr().out.splitlines() == [
        "1. fallback",
        "2. dependency",
        *(["Enter a listed number."] * 3),
    ]


@pytest.mark.parametrize("answer", ["", EOFError()])
def test_cancel(answer):
    @ppyy.setup(need_first=[lambda: None, lambda: None], ask=True)
    def task():
        pytest.fail()

    with patch("builtins.input", side_effect=[answer]):
        execute_interactively()


def test_no_roots(capsys):
    execute_interactively()
    assert capsys.readouterr().out == "No eligible tasks.\n"


def test_interrupted_planning_and_execution():
    calls = []

    def a():
        pytest.fail()

    def b():
        calls.append("b")

    @ppyy.setup(need_first=[a, b], ask=True)
    def inner():
        calls.append("inner")

    @ppyy.setup(need_first=[a, inner], ask=True)
    def outer():
        calls.append("outer")
        if calls.count("outer") == 1:
            raise KeyboardInterrupt

    with patch("builtins.input", side_effect=["2", ""]):
        execute_interactively()
    assert calls == []

    with patch("builtins.input", side_effect=["2"]), pytest.raises(KeyboardInterrupt):
        execute_interactively()
    assert calls == ["b", "inner", "outer"]
    assert ppyy.decision_path().exists()

    with patch("builtins.input", side_effect=AssertionError):
        execute_interactively()
    assert calls == ["b", "inner", "outer"] * 2
    assert not ppyy.decision_path().exists()


def test_recheck_before_resume():
    calls = []

    @ppyy.setup(enabled=macos)
    def brew():
        raise KeyboardInterrupt

    def shell():
        calls.append("shell")

    @ppyy.setup(need_first=[brew, shell], ask=True)
    def app():
        calls.append("app")

    with patch("sys.platform", "macos"), patch(
        "builtins.input", side_effect=["1"]
    ), pytest.raises(KeyboardInterrupt):
        execute_interactively()
    with patch("sys.platform", "linux"), patch(
        "builtins.input", side_effect=AssertionError
    ):
        execute_interactively()
    assert calls == ["shell", "app"]


def test_cycle_in_optional_path():
    def leaf():
        pytest.fail()

    @ppyy.setup()
    def child():
        pytest.fail()

    @ppyy.setup(need_first=[leaf, child], ask=True)
    def root():
        pytest.fail()

    ppyy.setup(need_first=[root])(child)

    @ppyy.setup(need_first=[root])
    def entry():
        pytest.fail()

    with patch("builtins.input", side_effect=["2"]), pytest.raises(
        ValueError, match="cycle"
    ):
        execute_interactively()


def test_private_directory():
    ppyy.decision_path().parent.chmod(0o755)
    with pytest.raises(PermissionError):
        ppyy.decision_path()


def test_completed_dependency_on_restart():
    calls = []

    @predicate
    def installed():
        return "install" in calls

    def first():
        calls.append("first")

    def second():
        pytest.fail()

    @ppyy.setup(done_when=installed, need_first=[first, second], ask=True)
    def install():
        calls.append("install")
        raise KeyboardInterrupt

    @ppyy.setup(need_first=[install, second])
    def app():
        calls.append("app")

    with patch("builtins.input", side_effect=["1"]), pytest.raises(KeyboardInterrupt):
        execute_interactively()
    with patch("builtins.input", side_effect=AssertionError):
        execute_interactively()
    assert calls == ["first", "install", "app"]


def test_completed_root():
    @ppyy.setup(done_when=lambda: True)
    def app():
        pytest.fail()

    execute(app)
    with patch("builtins.input", side_effect=AssertionError):
        execute_interactively()
    assert not ppyy.decision_path().exists()


def test_later_choice_already_satisfied():
    calls = []

    def first():
        pytest.fail()

    @ppyy.setup(done_when=lambda: True)
    def already_done():
        pytest.fail()

    @ppyy.setup(need_first=[first, already_done], ask=True)
    def parent():
        calls.append("parent")

    with patch("builtins.input", side_effect=["2"]):
        execute_interactively()
    assert calls == ["parent"]


def test_section_numbered_prompt():
    def skip():
        pass

    def run():
        pytest.fail()

    @ppyy.setup(need_first=[skip, run], ask=True, section="Tools")
    def app():
        pass

    with patch("builtins.input", return_value="1") as prompt:
        execute_interactively()
    assert "Tools / app" in prompt.call_args[0][0]


@pytest.mark.parametrize("filename", ["choices", "state.yaml"])
def test_persistent_choices_require_confirmation_on_reuse(tmp_path, filename):
    calls = []
    path = tmp_path / "state" / filename

    def first():
        pytest.fail()

    def second():
        calls.append("second")

    @ppyy.setup(need_first=[first, second], ask=True)
    def app():
        pass

    with patch("builtins.input", return_value="2"):
        execute_interactively(state_path=path)
    assert path.stat().st_mode & 0o777 == 0o600
    for answer in ("", EOFError(), "yes"):
        with patch("builtins.input", side_effect=[answer]):
            execute_interactively(state_path=path)
    assert calls == ["second", "second"]
    assert path.exists()


def test_failed_save_preserves_previous_state(tmp_path):
    path = tmp_path / "choices"
    path.write_text("{}")
    with patch("ppyy._decisions.os.replace", side_effect=OSError), pytest.raises(
        OSError
    ):
        ppyy.save(path, {"tool": "brew"})
    assert path.read_text() == "{}"
    assert list(tmp_path.iterdir()) == [path]


def test_legacy_file_choices_migrate_on_save(tmp_path):
    path = tmp_path / "state.yaml"
    saved = {
        "file:SSH / Host dev": "append",
        "rerun:__main__.file:Shell / .rc": "link",
        "Shell / config": "skip",
        "file:Shell / config": "copy",
        "file:other": "unchanged",
    }
    ppyy.save(path, saved)
    choices = ppyy.load(path)
    assert choices == {
        "SSH / Host dev": "append",
        "Shell / config": "skip",
        "file:other": "unchanged",
    }
    ppyy.save(path, choices)
    assert "file:SSH" not in path.read_text()
    assert ppyy.load(path) == choices


def test_yaml_decisions(tmp_path):
    path = tmp_path / "state.yml"
    path.touch()
    assert ppyy.load(path) == {}
    choices = {
        "Tools / café": "uv",
        "Basic / rg": "skip",
        "Shell / .rc": "on",
    }
    ppyy.save(path, choices)
    assert path.read_text(encoding="utf-8").startswith(
        "Tools / café: uv\nBasic / rg: skip\n"
    )
    assert ppyy.load(path) == choices
    path.write_text("tool: [invalid]")
    with pytest.raises(ValueError, match="mapping"):
        ppyy.load(path)


@pytest.mark.parametrize("interactive", [False, True])
def test_setup_runs_all_prerequisites_once_in_order(interactive):
    def shared():
        calls.append("shared")

    @ppyy.setup(need=[shared])
    def first():
        calls.append("first")

    @ppyy.setup(need=[shared])
    def second():
        calls.append("second")

    @ppyy.setup(need=[second, first])
    def app():
        calls.append("app")

    calls = []
    if interactive:
        execute_interactively()
    else:
        execute(app)
    assert calls == ["shared", "second", "first", "app"]


def test_setup_requires_every_dependency_unless_done():
    ready = installed = False
    calls = []

    def first():
        calls.append("first")

    @ppyy.setup(done_when=lambda: ready, enabled=lambda: False)
    def missing():
        pytest.fail()

    @ppyy.setup(done_when=lambda: installed, need=[first, missing])
    def app():
        calls.append("app")

    with pytest.raises(ValueError, match="No eligible path for app"):
        execute(app)
    execute_interactively()
    installed = True
    execute(app)
    assert not calls
    installed = False
    ready = True
    execute(app)
    assert calls == ["first", "app"]


def test_setup_skips_ineligible_alternative_and_detects_cycles():
    @ppyy.setup(enabled=lambda: False)
    def missing():
        pytest.fail()

    @ppyy.setup(need=[missing])
    def unavailable():
        pytest.fail()

    def fallback():
        calls.append("fallback")

    @ppyy.setup(
        need_first=[unavailable, fallback],
        need=[lambda: calls.append("required")],
    )
    def app():
        calls.append("app")

    calls = []
    execute(app)
    assert calls == ["required", "fallback", "app"]
    ppyy.setup(need=[app])(fallback)
    with pytest.raises(ValueError, match="cycle at app"):
        execute(app)


def test_cancel_choice_in_required_branch_stops_entire_plan():
    def fail():
        pytest.fail()

    @ppyy.setup(need_first=[fail, lambda: None], ask=True)
    def choice():
        pytest.fail()

    @ppyy.setup(need=[fail, choice])
    def app():
        pytest.fail()

    with patch("builtins.input", return_value=""):
        execute_interactively()


def test_setup_picker_arguments():
    with pytest.raises(TypeError):
        ppyy.setup("Tools", "tool", "install")
    with pytest.raises(ValueError, match="require a section"):
        ppyy.setup(label="tool")
    with pytest.raises(ValueError, match="action or need_first"):
        ppyy.setup(section="Tools", action="run", need_first=[lambda: None])


def test_setup_direct_execution_with_optional_tasks():
    calls = []

    @ppyy.setup(section="Tools", action="install")
    def manager():
        calls.append("manager")

    @ppyy.setup(section="Tools", need=[manager])
    def tool():
        calls.append("tool")

    execute(tool)
    assert calls == ["manager", "tool"]


def test_unavailable_helper_blocks_dependents():
    missing = ppyy.item("no methods", section="Tools")

    @ppyy.setup(section="Tools", need=[missing])
    def tool():
        pytest.fail()

    with pytest.raises(ValueError, match="No eligible path"):
        execute(tool)


@pytest.mark.parametrize("interactive", [False, True])
def test_execution_rechecks_completion_after_prerequisite(interactive):
    calls = []

    def prepare():
        calls.append("prepare")

    def unnecessary():
        pytest.fail("already complete")

    @ppyy.setup(need=[prepare], done_when=lambda: "prepare" in calls)
    def tool():
        pytest.fail("the prerequisite completed this task")

    @ppyy.setup(need=[unnecessary], done_when=lambda: "prepare" in calls)
    def other():
        pytest.fail("an earlier task completed this task")

    @ppyy.setup(need=[tool, other])
    def app():
        calls.append("app")

    if interactive:
        execute_interactively()
    else:
        execute(app)
    assert calls == ["prepare", "app"]


def test_selected_installer_can_finish_its_parent():
    calls = []

    def install():
        calls.append("install")

    @ppyy.setup(need_first=[install], done_when=lambda: "install" in calls)
    def tool():
        pytest.fail("the selected installer completed this task")

    execute(tool)
    assert calls == ["install"]


def test_ambiguous_action_names():
    with pytest.raises(ValueError, match="reserved"):
        ppyy.setup("app", section="Tools", action="skip")

    @ppyy.setup("app", section="Tools", action="install")
    def first():
        pytest.fail()

    @ppyy.setup("app", section="Tools", action="install")
    def second():
        pytest.fail()

    with pytest.raises(ValueError, match="Duplicate action install"):
        execute_interactively()


def test_mixed_action_and_need_first():
    @ppyy.setup("app", section="Tools", action="install")
    def first():
        pytest.fail()

    @ppyy.setup("app", section="Tools", need_first=[first])
    def second():
        pytest.fail()

    with pytest.raises(ValueError, match="Cannot combine need_first"):
        execute_interactively()


def test_numbered_grouped_actions_keep_first_position(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    calls = []

    @ppyy.setup("app", section="Tools", action="link-new")
    def new():
        pytest.fail()

    @ppyy.setup("other", section="Tools")
    def other():
        calls.append("other")

    @ppyy.setup("app", section="Tools", action="link-old")
    def old():
        calls.append("old")

    with patch("builtins.input", side_effect=["3", "2"]) as prompt:
        execute_interactively()
    assert prompt.call_count == 2
    assert "1. skip\n2. link-new\n3. link-old" in capsys.readouterr().out
    assert calls == ["old", "other"]


def test_sections_register_once_and_export_dependencies():
    from types import SimpleNamespace

    calls = []

    @ppyy.setup_section("Basic")
    def basic():
        calls.append("register")

        @ppyy.setup("cargo")
        def install_cargo():
            calls.append("cargo")

        return SimpleNamespace(cargo=install_cargo)

    @ppyy.setup_section("Tools")
    def tools():
        @ppyy.setup_section(" Extended ")
        def extended():
            @ppyy.setup("fd", need=[basic.cargo])
            def install_fd():
                calls.append("fd")

            return install_fd

        @ppyy.setup()
        def sibling():
            pytest.fail()

        return extended

    assert calls == ["register"]
    assert [ppyy._key(task) for task in ppyy._setups] == [
        "Basic / cargo",
        "Tools/Extended / fd",
        "Tools / sibling",
    ]
    execute(tools)
    assert calls == ["register", "cargo", "fd"]


def test_nested_section_conditions_are_checked_at_planning_time():
    enabled = False
    blocked = False
    calls = []

    @ppyy.setup_section("A", enabled=lambda: enabled)
    def outer():
        @ppyy.setup_section("B", disabled_any=[lambda: blocked])
        def inner():
            @ppyy.setup("go", enabled_all=[lambda: True])
            def go():
                calls.append("go")

            return go

        return inner

    with pytest.raises(ValueError, match="No eligible path"):
        execute(outer)
    enabled = blocked = True
    with pytest.raises(ValueError, match="No eligible path"):
        execute(outer)
    blocked = False
    execute(outer)
    assert calls == ["go"]


def test_section_stack_restored_after_exception():
    with pytest.raises(ValueError, match="empty"):
        ppyy.setup_section(" ")(lambda: None)

    @ppyy.setup_section("Outer")
    def outer():
        with pytest.raises(RuntimeError, match="registration"):

            @ppyy.setup_section("Inner")
            def inner():
                raise RuntimeError("registration")

        return ppyy.item("tool", install=lambda: None)

    assert ppyy._key(outer) == "Outer / tool"
    with pytest.raises(ValueError, match="require a section"):
        ppyy.setup("outside")
