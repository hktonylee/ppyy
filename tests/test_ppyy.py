from unittest.mock import patch

import pytest

import ppyy
from ppyy import execute, execute_interactively, need_first, predicate, when


@pytest.fixture(autouse=True)
def isolated_tasks(monkeypatch, tmp_path):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    monkeypatch.setattr(ppyy, "_rules", {})


@predicate
def unix(ctx):
    return ctx["os"] in ("linux", "macos")


@predicate
def macos(ctx):
    return ctx["os"] == "macos"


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


def test_menu(capsys):
    @when(enabled=macos)
    def hidden(ctx):
        pytest.fail()

    @when()
    def first(ctx):
        pytest.fail()

    @when(enabled_any=[macos, unix])
    def dependency(ctx):
        ctx["installed"] = True

    @need_first(dependency)
    def second(ctx):
        assert ctx["installed"]
        ctx["done"] = True

    state = {"os": "linux"}
    with patch("builtins.input", side_effect=["bad", "0", "3", " 2 "]):
        execute_interactively(state)
    assert state["done"]
    assert capsys.readouterr().out.splitlines() == [
        "1. first",
        "2. second",
        *(["Enter a listed number."] * 3),
    ]


@pytest.mark.parametrize("answer", ["", EOFError()])
def test_cancel(answer):
    @when()
    def task(ctx):
        pytest.fail()

    with patch("builtins.input", side_effect=[answer]):
        execute_interactively()


def test_empty_menu(capsys):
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

    with patch("builtins.input", side_effect=["1", "2", ""]):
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

    with (
        patch("builtins.input", side_effect=["1", "1"]),
        pytest.raises(KeyboardInterrupt),
    ):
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

    with (
        patch("builtins.input", side_effect=["1", "2"]),
        pytest.raises(ValueError, match="cycle"),
    ):
        execute_interactively()


def test_private_directory():
    ppyy.decision_path().parent.chmod(0o755)
    with pytest.raises(PermissionError):
        ppyy.decision_path()
