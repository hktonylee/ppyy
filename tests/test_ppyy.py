from unittest.mock import patch

import pytest

import ppyy
from ppyy import execute, execute_interactively, need_first, predicate, when


@pytest.fixture(autouse=True)
def isolated_tasks(monkeypatch, tmp_path):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    monkeypatch.setattr(ppyy, "_rules", {})


def test_when_guards_registration_at_call_time(monkeypatch):
    from ppyy.platform import is_macos

    @when(enabled=is_macos)
    def tools():
        ppyy.item("Basic", "brew", install=lambda: None)

    assert tools.__name__ == "tools"
    monkeypatch.setattr("sys.platform", "linux")
    tools()
    assert not ppyy._rules
    monkeypatch.setattr("sys.platform", "darwin")
    tools()
    assert [task.__name__ for task in ppyy._rules] == ["brew"]


def test_when_guards_zero_argument_generator(monkeypatch):
    from ppyy.platform import is_macos

    calls = []

    @when(enabled=is_macos)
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
    assert not ppyy._rules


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
def test_when_groups(condition, expected):
    calls = []

    @when(**{condition: [unix, macos]})
    def task(ctx):
        calls.append(ctx["os"])

    for system in ("linux", "macos", "other"):
        execute_interactively({"os": system})
    assert calls == expected


def test_when_registration_combines_groups_and_respects_veto():
    calls = []

    def yes(ctx):
        return True

    def no(ctx):
        return False

    @when(enabled_all=[yes], enabled_any=[no, yes], disabled_all=[yes, no])
    def allowed():
        calls.append("allowed")

    @when(enabled=yes, disabled_any=[no, yes])
    def blocked():
        pytest.fail()

    allowed()
    blocked()
    assert calls == ["allowed"]
    assert not ppyy._rules


@pytest.mark.parametrize("platform", ["linux", "macos", "other"])
def test_ordered_nested_paths(platform):
    calls = []

    @when(enabled=macos)
    def brew(ctx):
        calls.append("macos")

    @when(enabled=unix, disabled=macos)
    def shell(ctx):
        calls.append("linux")

    @need_first(brew, shell)
    def uv(ctx):
        calls.append("uv")
        ctx["ready"] = True

    def pip(ctx):
        calls.append("pip")

    @when()
    @need_first(uv, pip)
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
    @when(enabled_any=[macos, unix])
    def python(ctx):
        pytest.fail()

    @need_first(python)
    def app(ctx):
        pytest.fail()

    with pytest.raises(ValueError, match="No eligible path for app"):
        execute(app, {"os": "other"})


def test_failure_stops_execution():
    def fail(ctx):
        raise RuntimeError("install failed")

    def fallback(ctx):
        pytest.fail()

    @need_first(fail, fallback)
    def app(ctx):
        pytest.fail()

    with pytest.raises(RuntimeError, match="install failed"):
        execute(app)


def test_invalid_rules():
    with pytest.raises(ValueError, match="at least one"):
        need_first()

    @when()
    def app(ctx):
        pass

    need_first(app)(app)
    with pytest.raises(ValueError, match="already has"):
        need_first(app)(app)
    with pytest.raises(ValueError, match="cycle at app"):
        execute(app)


def test_plan_all_roots_before_running_shared_dependency(capsys):
    calls = []

    @when(enabled=macos)
    def hidden(ctx):
        pytest.fail()

    @when()
    def first(ctx):
        calls.append("first")

    def fallback(ctx):
        pytest.fail()

    @when(enabled_any=[macos, unix])
    def dependency(ctx):
        calls.append("dependency")

    @need_first(fallback, dependency, ask=True)
    def shared(ctx):
        calls.append("shared")

    @need_first(shared)
    def second(ctx):
        calls.append("second")

    @need_first(shared)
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
    @need_first(lambda ctx: None, lambda ctx: None, ask=True)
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

    @need_first(a, b, ask=True)
    def inner(ctx):
        calls.append("inner")

    @need_first(a, inner, ask=True)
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

    @when(enabled=macos)
    def brew(ctx):
        raise KeyboardInterrupt

    def shell(ctx):
        calls.append("shell")

    @need_first(brew, shell, ask=True)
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

    @when()
    def child(ctx):
        pytest.fail()

    @need_first(leaf, child, ask=True)
    def root(ctx):
        pytest.fail()

    need_first(root)(child)

    @need_first(root)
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

    @ppyy.done_when(installed)
    @need_first(first, second, ask=True)
    def install(ctx):
        calls.append("install")
        ctx["installed"] = True
        raise KeyboardInterrupt

    @need_first(install, second)
    def app(ctx):
        calls.append("app")

    state = {}
    with patch("builtins.input", side_effect=["1"]), pytest.raises(KeyboardInterrupt):
        execute_interactively(state)
    with patch("builtins.input", side_effect=AssertionError):
        execute_interactively(state)
    assert calls == ["first", "install", "app"]


def test_completed_root():
    @ppyy.done_when(lambda ctx: True)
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

    @ppyy.done_when(lambda ctx: True)
    def already_done(ctx):
        pytest.fail()

    @need_first(first, already_done, ask=True)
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

    @need_first(skip, run, ask=True, section="Tools")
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

    @need_first(first, second, ask=True)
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


def test_yaml_decisions(tmp_path):
    path = tmp_path / "state.yml"
    path.touch()
    assert ppyy.load(path) == {}
    choices = {
        "rerun:Tools / café": "uv",
        "Basic / rg": "skip",
        "file:Shell / .rc": "on",
    }
    ppyy.save(path, choices)
    assert path.read_text(encoding="utf-8").startswith(
        "rerun:Tools / café: uv\nBasic / rg: skip\n"
    )
    assert ppyy.load(path) == choices
    path.write_text("tool: [invalid]")
    with pytest.raises(ValueError, match="mapping"):
        ppyy.load(path)


@pytest.mark.parametrize("interactive", [False, True])
def test_setup_runs_all_prerequisites_once_in_order(interactive):
    def shared(ctx):
        ctx["calls"].append("shared")

    @ppyy.setup(need_all=[shared])
    def first(ctx):
        ctx["calls"].append("first")

    @ppyy.setup(need_all=[shared])
    def second(ctx):
        ctx["calls"].append("second")

    @ppyy.setup(need_all=[second, first])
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

    @ppyy.done_when(lambda ctx: ctx.get("ready", False))
    @when(enabled=lambda ctx: False)
    def missing(ctx):
        pytest.fail()

    @ppyy.done_when(lambda ctx: ctx.get("installed", False))
    @ppyy.setup(need_all=[first, missing])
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
    @when(enabled=lambda ctx: False)
    def missing(ctx):
        pytest.fail()

    @ppyy.setup(need_all=[missing])
    def unavailable(ctx):
        pytest.fail()

    def fallback(ctx):
        ctx["calls"].append("fallback")

    @need_first(unavailable, fallback)
    @ppyy.setup(need_all=[lambda ctx: ctx["calls"].append("required")])
    def app(ctx):
        ctx["calls"].append("app")

    ctx = {"calls": []}
    execute(app, ctx)
    assert ctx["calls"] == ["required", "fallback", "app"]
    ppyy.setup(need_all=[app])(fallback)
    with pytest.raises(ValueError, match="cycle at app"):
        execute(app, ctx)


def test_cancel_choice_in_required_branch_stops_entire_plan():
    def fail(ctx):
        pytest.fail()

    @need_first(fail, lambda ctx: None, ask=True)
    def choice(ctx):
        pytest.fail()

    @ppyy.setup(need_all=[fail, choice])
    def app(ctx):
        pytest.fail()

    with patch("builtins.input", return_value=""):
        execute_interactively()
