from unittest.mock import patch

import pytest

import ppyy
from ppyy import execute, execute_interactively, predicate


@pytest.fixture(autouse=True)
def isolated_tasks(monkeypatch, tmp_path):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    monkeypatch.setattr(ppyy, "_setups", {})


def test_setup_guards_registration_at_call_time(monkeypatch):
    from ppyy.platform import is_macos

    @ppyy.setup(enabled=is_macos)
    def tools():
        ppyy.item("Basic", "brew", install=lambda: None)

    assert tools.__name__ == "tools"
    monkeypatch.setattr("sys.platform", "linux")
    tools()
    assert not ppyy._setups
    monkeypatch.setattr("sys.platform", "darwin")
    tools()
    assert [task.__name__ for task in ppyy._setups] == ["brew"]


def test_setup_guards_zero_argument_generator(monkeypatch):
    from ppyy.platform import is_macos

    calls = []

    @ppyy.setup(enabled=is_macos)
    def settings():
        calls.append("read")
        yield "first"
        yield "second"

    monkeypatch.setattr("sys.platform", "linux")
    assert list(settings()) == []
    assert not calls
    monkeypatch.setattr("sys.platform", "darwin")
    assert list(settings()) == ["first", "second"]
    assert calls == ["read"]
    assert not ppyy._setups


@predicate
def unix(ctx):
    return ctx["os"] in ("linux", "macos")


@predicate
def macos(ctx):
    return ctx["os"] == "macos"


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
    def task(ctx):
        calls.append(ctx["os"])

    for system in ("linux", "macos", "other"):
        execute_interactively({"os": system})
    assert calls == expected


def test_setup_registration_combines_groups_and_respects_veto():
    calls = []

    def yes(ctx):
        return True

    def no(ctx):
        return False

    @ppyy.setup(enabled_all=[yes], enabled_any=[no, yes], disabled_all=[yes, no])
    def allowed():
        calls.append("allowed")

    @ppyy.setup(enabled=yes, disabled_any=[no, yes])
    def blocked():
        pytest.fail()

    allowed()
    blocked()
    assert calls == ["allowed"]
    assert not ppyy._setups


@pytest.mark.parametrize("platform", ["linux", "macos", "other"])
def test_ordered_nested_paths(platform):
    calls = []

    @ppyy.setup(enabled=macos)
    def brew(ctx):
        calls.append("macos")

    @ppyy.setup(enabled=unix, disabled=macos)
    def shell(ctx):
        calls.append("linux")

    @ppyy.setup(need_first=[brew, shell])
    def uv(ctx):
        calls.append("uv")
        ctx["ready"] = True

    def pip(ctx):
        calls.append("pip")

    @ppyy.setup(need_first=[uv, pip])
    def ipython(ctx):
        assert ctx is state
        calls.append("ipython")

    state = {"os": platform}
    execute(ipython, state)
    if platform == "other":
        assert calls == ["pip", "ipython"]
    else:
        assert calls == [platform, "uv", "ipython"]
        assert state["ready"]


def test_no_path():
    @ppyy.setup(enabled_any=[macos, unix])
    def python(ctx):
        pytest.fail()

    @ppyy.setup(need_first=[python])
    def app(ctx):
        pytest.fail()

    with pytest.raises(ValueError, match="No eligible path for app"):
        execute(app, {"os": "other"})


def test_failure_stops_execution():
    def fail(ctx):
        raise RuntimeError("install failed")

    def fallback(ctx):
        pytest.fail()

    @ppyy.setup(need_first=[fail, fallback])
    def app(ctx):
        pytest.fail()

    with pytest.raises(RuntimeError, match="install failed"):
        execute(app)


def test_invalid_setups():
    with pytest.raises(ValueError, match="at least one"):
        ppyy.setup(need_first=[])

    @ppyy.setup()
    def app(ctx):
        pass

    ppyy.setup(need_first=[app])(app)
    with pytest.raises(ValueError, match="already has"):
        ppyy.setup(need_first=[app])(app)
    with pytest.raises(ValueError, match="cycle at app"):
        execute(app)


def test_plan_all_roots_before_running_shared_dependency(capsys):
    calls = []

    @ppyy.setup(enabled=macos)
    def hidden(ctx):
        pytest.fail()

    @ppyy.setup()
    def first(ctx):
        calls.append("first")

    def fallback(ctx):
        pytest.fail()

    @ppyy.setup(enabled_any=[macos, unix])
    def dependency(ctx):
        calls.append("dependency")

    @ppyy.setup(need_first=[fallback, dependency], ask=True)
    def shared(ctx):
        calls.append("shared")

    @ppyy.setup(need_first=[shared])
    def second(ctx):
        calls.append("second")

    @ppyy.setup(need_first=[shared])
    def third(ctx):
        calls.append("third")

    answers = iter(["bad", "0", "3", " 2 "])

    def answer(prompt):
        assert not calls
        return next(answers)

    with patch("builtins.input", side_effect=answer):
        execute_interactively({"os": "linux"})
    assert calls == ["first", "dependency", "shared", "second", "third"]
    assert capsys.readouterr().out.splitlines() == [
        "1. fallback",
        "2. dependency",
        *(["Enter a listed number."] * 3),
    ]


@pytest.mark.parametrize("answer", ["", EOFError()])
def test_cancel(answer):
    @ppyy.setup(need_first=[lambda ctx: None, lambda ctx: None], ask=True)
    def task(ctx):
        pytest.fail()

    with patch("builtins.input", side_effect=[answer]):
        execute_interactively()


def test_no_roots(capsys):
    execute_interactively()
    assert capsys.readouterr().out == "No eligible tasks.\n"


def test_interrupted_planning_and_execution():
    calls = []

    def a(ctx):
        pytest.fail()

    def b(ctx):
        calls.append("b")

    @ppyy.setup(need_first=[a, b], ask=True)
    def inner(ctx):
        calls.append("inner")

    @ppyy.setup(need_first=[a, inner], ask=True)
    def outer(ctx):
        calls.append("outer")
        if ctx.get("stop"):
            raise KeyboardInterrupt

    with patch("builtins.input", side_effect=["2", ""]):
        execute_interactively()
    assert calls == []

    with patch("builtins.input", side_effect=["2"]), pytest.raises(KeyboardInterrupt):
        execute_interactively({"stop": True})
    assert calls == ["b", "inner", "outer"]
    assert ppyy.decision_path().exists()

    with patch("builtins.input", side_effect=AssertionError):
        execute_interactively()
    assert calls == ["b", "inner", "outer"] * 2
    assert not ppyy.decision_path().exists()


def test_recheck_before_resume():
    calls = []

    @ppyy.setup(enabled=macos)
    def brew(ctx):
        raise KeyboardInterrupt

    def shell(ctx):
        calls.append("shell")

    @ppyy.setup(need_first=[brew, shell], ask=True)
    def app(ctx):
        calls.append("app")

    with patch("builtins.input", side_effect=["1"]), pytest.raises(KeyboardInterrupt):
        execute_interactively({"os": "macos"})
    with patch("builtins.input", side_effect=AssertionError):
        execute_interactively({"os": "linux"})
    assert calls == ["shell", "app"]


def test_cycle_in_optional_path():
    def leaf(ctx):
        pytest.fail()

    @ppyy.setup()
    def child(ctx):
        pytest.fail()

    @ppyy.setup(need_first=[leaf, child], ask=True)
    def root(ctx):
        pytest.fail()

    ppyy.setup(need_first=[root])(child)

    @ppyy.setup(need_first=[root])
    def entry(ctx):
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
    def installed(ctx):
        return ctx.get("installed", False)

    def first(ctx):
        calls.append("first")

    def second(ctx):
        pytest.fail()

    @ppyy.setup(done_when=installed, need_first=[first, second], ask=True)
    def install(ctx):
        calls.append("install")
        ctx["installed"] = True
        raise KeyboardInterrupt

    @ppyy.setup(need_first=[install, second])
    def app(ctx):
        calls.append("app")

    state = {}
    with patch("builtins.input", side_effect=["1"]), pytest.raises(KeyboardInterrupt):
        execute_interactively(state)
    with patch("builtins.input", side_effect=AssertionError):
        execute_interactively(state)
    assert calls == ["first", "install", "app"]


def test_completed_root():
    @ppyy.setup(done_when=lambda ctx: True)
    def app(ctx):
        pytest.fail()

    execute(app)
    with patch("builtins.input", side_effect=AssertionError):
        execute_interactively()
    assert not ppyy.decision_path().exists()


def test_later_choice_already_satisfied():
    calls = []

    def first(ctx):
        pytest.fail()

    @ppyy.setup(done_when=lambda ctx: True)
    def already_done(ctx):
        pytest.fail()

    @ppyy.setup(need_first=[first, already_done], ask=True)
    def parent(ctx):
        calls.append("parent")

    with patch("builtins.input", side_effect=["2"]):
        execute_interactively()
    assert calls == ["parent"]


def test_section_numbered_prompt():
    def skip(ctx):
        pass

    def run(ctx):
        pytest.fail()

    @ppyy.setup(need_first=[skip, run], ask=True, section="Tools")
    def app(ctx):
        pass

    with patch("builtins.input", return_value="1") as prompt:
        execute_interactively()
    assert "Tools / app" in prompt.call_args[0][0]


@pytest.mark.parametrize("filename", ["choices", "state.yaml"])
def test_persistent_choices_require_confirmation_on_reuse(tmp_path, filename):
    calls = []
    path = tmp_path / "state" / filename

    def first(ctx):
        pytest.fail()

    def second(ctx):
        calls.append("second")

    @ppyy.setup(need_first=[first, second], ask=True)
    def app(ctx):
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
    def shared(ctx):
        ctx["calls"].append("shared")

    @ppyy.setup(need=[shared])
    def first(ctx):
        ctx["calls"].append("first")

    @ppyy.setup(need=[shared])
    def second(ctx):
        ctx["calls"].append("second")

    @ppyy.setup(need=[second, first])
    def app(ctx):
        ctx["calls"].append("app")

    ctx = {"calls": []}
    if interactive:
        execute_interactively(ctx)
    else:
        execute(app, ctx)
    assert ctx["calls"] == ["shared", "second", "first", "app"]


def test_setup_requires_every_dependency_unless_done():
    calls = []

    def first(ctx):
        calls.append("first")

    @ppyy.setup(
        done_when=lambda ctx: ctx.get("ready", False), enabled=lambda ctx: False
    )
    def missing(ctx):
        pytest.fail()

    @ppyy.setup(
        done_when=lambda ctx: ctx.get("installed", False), need=[first, missing]
    )
    def app(ctx):
        calls.append("app")

    with pytest.raises(ValueError, match="No eligible path for app"):
        execute(app)
    execute_interactively()
    execute(app, {"installed": True})
    assert not calls
    execute(app, {"ready": True})
    assert calls == ["first", "app"]


def test_setup_skips_ineligible_alternative_and_detects_cycles():
    @ppyy.setup(enabled=lambda ctx: False)
    def missing(ctx):
        pytest.fail()

    @ppyy.setup(need=[missing])
    def unavailable(ctx):
        pytest.fail()

    def fallback(ctx):
        ctx["calls"].append("fallback")

    @ppyy.setup(
        need_first=[unavailable, fallback],
        need=[lambda ctx: ctx["calls"].append("required")],
    )
    def app(ctx):
        ctx["calls"].append("app")

    ctx = {"calls": []}
    execute(app, ctx)
    assert ctx["calls"] == ["required", "fallback", "app"]
    ppyy.setup(need=[app])(fallback)
    with pytest.raises(ValueError, match="cycle at app"):
        execute(app, ctx)


def test_cancel_choice_in_required_branch_stops_entire_plan():
    def fail(ctx):
        pytest.fail()

    @ppyy.setup(need_first=[fail, lambda ctx: None], ask=True)
    def choice(ctx):
        pytest.fail()

    @ppyy.setup(need=[fail, choice])
    def app(ctx):
        pytest.fail()

    with patch("builtins.input", return_value=""):
        execute_interactively()


def test_setup_picker_arguments():
    with pytest.raises(TypeError):
        ppyy.setup("Tools", "tool", "install")
    with pytest.raises(ValueError, match="require a section"):
        ppyy.setup(label="tool")
    with pytest.raises(ValueError, match="action or need_first"):
        ppyy.setup(section="Tools", action="run", need_first=[lambda ctx: None])


def test_setup_direct_execution_with_optional_tasks():
    calls = []

    @ppyy.setup(section="Tools", action="install")
    def manager():
        calls.append("manager")

    @ppyy.setup(section="Tools", need=[manager])
    def tool(ctx):
        calls.append("tool")

    execute(tool)
    assert calls == ["manager", "tool"]


def test_unavailable_helper_blocks_dependents():
    missing = ppyy.item("Tools", "no methods")

    @ppyy.setup(section="Tools", need=[missing])
    def tool(ctx):
        pytest.fail()

    with pytest.raises(ValueError, match="No eligible path"):
        execute(tool)


@pytest.mark.parametrize("interactive", [False, True])
def test_execution_rechecks_completion_after_prerequisite(interactive):
    calls = []

    def prepare(ctx):
        calls.append("prepare")
        ctx["ready"] = True

    def unnecessary(ctx):
        pytest.fail("already complete")

    @ppyy.setup(need=[prepare], done_when=lambda ctx: ctx.get("ready", False))
    def tool(ctx):
        pytest.fail("the prerequisite completed this task")

    @ppyy.setup(need=[unnecessary], done_when=lambda ctx: ctx.get("ready", False))
    def other(ctx):
        pytest.fail("an earlier task completed this task")

    @ppyy.setup(need=[tool, other])
    def app(ctx):
        calls.append("app")

    if interactive:
        execute_interactively()
    else:
        execute(app)
    assert calls == ["prepare", "app"]


def test_selected_installer_can_finish_its_parent():
    calls = []

    def install(ctx):
        calls.append("install")
        ctx["installed"] = True

    @ppyy.setup(need_first=[install], done_when=lambda ctx: ctx.get("installed", False))
    def tool(ctx):
        pytest.fail("the selected installer completed this task")

    execute(tool)
    assert calls == ["install"]


def test_ambiguous_action_names():
    with pytest.raises(ValueError, match="reserved"):
        ppyy.setup("Tools", "app", action="skip")

    @ppyy.setup("Tools", "app", action="install")
    def first(ctx):
        pytest.fail()

    @ppyy.setup("Tools", "app", action="install")
    def second(ctx):
        pytest.fail()

    with pytest.raises(ValueError, match="Duplicate action install"):
        execute_interactively()


def test_mixed_action_and_need_first():
    @ppyy.setup("Tools", "app", action="install")
    def first(ctx):
        pytest.fail()

    @ppyy.setup("Tools", "app", need_first=[first])
    def second(ctx):
        pytest.fail()

    with pytest.raises(ValueError, match="Cannot combine need_first"):
        execute_interactively()


def test_numbered_grouped_actions_keep_first_position(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    calls = []

    @ppyy.setup("Tools", "app", action="link-new")
    def new(ctx):
        pytest.fail()

    @ppyy.setup("Tools", "other")
    def other(ctx):
        calls.append("other")

    @ppyy.setup("Tools", "app", action="link-old")
    def old(ctx):
        calls.append("old")

    with patch("builtins.input", side_effect=["3", "2"]) as prompt:
        execute_interactively()
    assert prompt.call_count == 2
    assert "1. skip\n2. link-new\n3. link-old" in capsys.readouterr().out
    assert calls == ["old", "other"]
