import curses
import json
from unittest.mock import Mock

import pytest

import ppyy
from ppyy import execute_interactively
from ppyy._picker import Row, pick


@pytest.fixture
def terminal(tmp_path, monkeypatch):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    monkeypatch.setattr(ppyy, "_setups", {})
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    screen = Mock()
    screen.getmaxyx.return_value = (10, 80)
    monkeypatch.setattr(curses, "wrapper", lambda fn, *args: fn(screen, *args))
    return screen


@pytest.mark.parametrize("quit_key", [ord("q"), 27], ids=["q", "esc"])
def test_tree_edit_quit_resume_and_run(terminal, quit_key):
    calls = []

    def pip(ctx):
        calls.append("pip")

    def brew(ctx):
        calls.append("brew")

    def shell(ctx):
        calls.append("shell")

    @ppyy.setup(need_first=[brew, shell], ask=True)
    def uv(ctx):
        calls.append("uv")

    @ppyy.setup(need_first=[pip, uv], ask=True)
    def app(ctx):
        calls.append("app")

    terminal.getch.side_effect = [
        curses.KEY_RIGHT,
        curses.KEY_DOWN,
        curses.KEY_LEFT,
        quit_key,
    ]
    execute_interactively()
    assert not calls
    assert ppyy.decision_path().exists()
    terminal.reset_mock()
    terminal.getch.side_effect = [curses.KEY_RESIZE, curses.KEY_UP, curses.KEY_ENTER]
    execute_interactively()
    lines = [call[0][2] for call in terminal.addstr.call_args_list[:3]]
    assert lines[:2] == ["> app   ?      pip   [uv]", "    uv  ?      brew  [shell]"]
    assert lines[2].startswith("Enter Run")
    assert calls == ["shell", "uv", "app"]
    assert not ppyy.decision_path().exists()


def test_save_without_executing(terminal, tmp_path):
    state = tmp_path / "choices"

    def first(ctx):
        pytest.fail()

    def second(ctx):
        pytest.fail()

    @ppyy.setup(need_first=[first, second], ask=True)
    def tool(ctx):
        pytest.fail()

    terminal.getch.side_effect = [ord("s"), ord("q")]
    execute_interactively(state_path=state)
    assert json.loads(state.read_text()) == {ppyy._key(tool): ppyy._key(first)}
    lines = [call[0][2] for call in terminal.addstr.call_args_list]
    assert "s Save" in lines[1]
    assert lines[3].startswith("Saved")


def test_all_done(terminal):
    @ppyy.setup(done_when=lambda ctx: True)
    def done(ctx):
        pytest.fail()

    terminal.getch.side_effect = [10]
    execute_interactively()
    assert terminal.addstr.call_args_list[0][0][2] == "> done  ✓"


def test_highlight_ends_at_status_on_every_row(terminal):
    rows = [
        Row("Basic", ("off", "on"), header=True),
        Row("  tree", status="✓"),
        Row("  pending", ("skip", "install"), status=""),
        Row("  hostname", ("skip", "change")),
    ]
    terminal.getch.side_effect = [curses.KEY_DOWN] * 3 + [ord("q")]
    pick(terminal, lambda: rows, Mock(), Mock())

    draws = [call[0] for call in terminal.addstr.call_args_list]
    assert all(not style & curses.A_REVERSE for _, _, _, style in draws)
    end = draws[1][2].index("✓") + 1
    assert end == draws[3][2].index("?") + 1
    assert [call[0] for call in terminal.chgat.call_args_list] == [
        (0, 0, end, curses.A_BOLD | curses.A_REVERSE),
        (1, 0, end, curses.A_REVERSE),
        (2, 0, end, curses.A_REVERSE),
        (3, 0, end, curses.A_REVERSE),
    ]


def test_scrolling_and_resize(terminal):
    rows = [Row("task", ("first", "second")), Row("  first"), Row("another")]
    terminal.getmaxyx.side_effect = [(3, 16), (3, 16), (3, 16), (1, 10)]
    terminal.getch.side_effect = [
        curses.KEY_DOWN,
        curses.KEY_RIGHT,
        curses.KEY_DOWN,
        10,
    ]
    assert pick(terminal, lambda: rows, Mock(side_effect=AssertionError), Mock())
    lines = [call[0][2] for call in terminal.addstr.call_args_list]
    assert lines[0] == "> task  < [firs"
    assert lines[-1] == "> another"
    terminal.chgat.assert_called_with(0, 0, 5, curses.A_REVERSE)


def test_section_toggle_mixed_resume_and_override(terminal):
    calls = []

    @ppyy.setup(done_when=lambda ctx: True)
    def skip(ctx):
        pytest.fail()

    def first(ctx):
        calls.append("first")

    def other(ctx):
        calls.append("other")

    @ppyy.setup(need_first=[skip, first, other], ask=True, section="Tools")
    def one(ctx):
        pass

    @ppyy.setup(need_first=[skip, first], ask=True, section="Tools")
    def two(ctx):
        pass

    @ppyy.setup(need_first=[skip, other], ask=True, section="Elsewhere")
    def unrelated(ctx):
        pass

    terminal.getch.side_effect = [
        curses.KEY_DOWN,
        curses.KEY_LEFT,
        curses.KEY_UP,
        curses.KEY_RIGHT,
        ord("q"),
    ]
    execute_interactively()
    assert not calls
    lines = [call[0][2] for call in terminal.addstr.call_args_list]
    assert any("Tools" in line and "[mixed]" in line for line in lines)
    assert any("Tools" in line and "[on]" in line for line in lines)
    assert any("Elsewhere" in line and "[off]" in line for line in lines)
    terminal.getch.side_effect = [10]
    execute_interactively()
    assert calls == ["other", "first"]

    calls.clear()
    terminal.getch.side_effect = [curses.KEY_RIGHT, curses.KEY_LEFT, 10]
    execute_interactively()
    assert not calls
    terminal.getch.side_effect = [
        curses.KEY_RIGHT,
        curses.KEY_DOWN,
        curses.KEY_LEFT,
        10,
    ]
    execute_interactively()
    assert calls == ["first"]


def test_section_omits_unavailable_off_option(terminal):
    @ppyy.setup(enabled=lambda ctx: False)
    def unavailable(ctx):
        pytest.fail()

    def first(ctx):
        pass

    def second(ctx):
        pass

    @ppyy.setup(need_first=[unavailable, first, second], section="Tools", ask=True)
    def task(ctx):
        pass

    terminal.getch.side_effect = [ord("q")]
    execute_interactively()
    assert "Tools" not in terminal.addstr.call_args_list[0][0][2]


def test_selected_action_hidden_but_prerequisite_visible(terminal):
    calls = []

    def setup(ctx):
        calls.append("setup")

    @ppyy.setup(need_first=[setup])
    def brew(ctx):
        calls.append("brew")

    def cargo(ctx):
        pytest.fail()

    @ppyy.setup(need_first=[brew, cargo], ask=True)
    def just(ctx):
        calls.append("just")

    terminal.getch.side_effect = [10]
    execute_interactively()
    lines = [call[0][2] for call in terminal.addstr.call_args_list]
    assert lines[:-1] == ["> just     ?     [brew]  cargo", "    setup  ?"]
    assert calls == ["setup", "brew", "just"]


@pytest.mark.parametrize("selected", [0, 1, 2])
def test_option_text_stays_aligned(terminal, selected):
    rows = [
        Row("Basic", ("off", "on", "mixed"), 2, header=True),
        Row("  imgcat", ("skip", "uv"), 1),
        Row("  just", ("skip", "brew", "cargo"), selected),
        Row("  tool", ("skip", "github", "apt")),
    ]
    terminal.getch.side_effect = [ord("q")]
    pick(terminal, lambda: rows, Mock(), Mock())
    lines = [call[0][2] for call in terminal.addstr.call_args_list]
    assert lines[0].index("off") == lines[1].index("skip") == lines[2].index("skip")
    assert lines[0].index("on") == lines[1].index("uv") == lines[2].index("brew")
    assert lines[0].index("mixed") == lines[2].index("cargo") == lines[3].index("apt")
    assert f"[{rows[2].options[selected]}]" in lines[2]


def test_section_gap_is_skipped_when_scrolling(terminal):
    rows = [
        Row("Basic", header=True),
        Row("  tool", ("skip", "install")),
        Row("Git", ("off", "on"), header=True),
    ]
    terminal.getmaxyx.return_value = (4, 80)
    terminal.getch.side_effect = [curses.KEY_DOWN, curses.KEY_UP, ord("q")]
    pick(terminal, lambda: rows, Mock(), Mock())
    lines = [
        (call[0][0], call[0][2].split()[0]) for call in terminal.addstr.call_args_list
    ]
    assert lines[3:5] == [(0, "tool"), (2, ">")]
    assert lines[6:8] == [(0, ">"), (2, "Git")]


def test_page_keys_scroll_by_visible_lines_and_skip_section_gaps(terminal):
    rows = [
        Row("Basic", header=True),
        Row("  one"),
        Row("  two"),
        Row("Git", header=True),
        *[Row(f"  item{i}") for i in range(5)],
    ]
    terminal.getmaxyx.return_value = (4, 80)
    terminal.getch.side_effect = [curses.KEY_NPAGE] * 3 + [curses.KEY_PPAGE] * 3 + [27]
    pick(terminal, lambda: rows, Mock(), Mock())
    active = [
        (y, line.split()[1])
        for (y, _, line, _), _ in terminal.addstr.call_args_list
        if line.startswith(">")
    ]
    assert active == [
        (0, "Basic"),
        (1, "Git"),
        (1, "item2"),
        (2, "item4"),
        (2, "item1"),
        (1, "two"),
        (0, "Basic"),
    ]


def test_page_keys_follow_terminal_resize(terminal):
    rows = [Row(str(i)) for i in range(8)]
    terminal.getmaxyx.side_effect = [(5, 80), (1, 80), (3, 80)]
    terminal.getch.side_effect = [curses.KEY_NPAGE, curses.KEY_PPAGE, 10]
    assert pick(terminal, lambda: rows, Mock(), Mock())
    lines = [call[0][2] for call in terminal.addstr.call_args_list]
    assert "PgUp/PgDn" in lines[4]
    assert [line.split()[1] for line in lines if line.startswith(">")] == [
        "0",
        "4",
        "3",
    ]


def test_section_toggle_controls_packages_and_files(terminal):
    calls = []

    def skip(ctx):
        pass

    def package(ctx):
        calls.append("package")

    def link(ctx):
        calls.append("link")

    @ppyy.setup(need_first=[skip, package], ask=True, section="Tools")
    def tool(ctx):
        pass

    @ppyy.setup(need_first=[skip, link], ask=True, section="Tools")
    def config(ctx):
        pass

    terminal.getch.side_effect = [curses.KEY_RIGHT, 10]
    execute_interactively()
    assert calls == ["package", "link"]
    lines = [call[0][2] for call in terminal.addstr.call_args_list]
    assert any("config" in line and "[link]" in line for line in lines)
    assert all("* " not in line and "manual" not in line for line in lines)

    calls.clear()
    terminal.getch.side_effect = [curses.KEY_RIGHT, curses.KEY_LEFT, 10]
    execute_interactively()
    assert not calls


def test_no_choices_still_allows_review(terminal):
    terminal.getch.side_effect = [10]
    assert pick(terminal, lambda: [Row("task")], Mock(), Mock())
    assert terminal.addstr.call_args_list[0][0][2] == "> task  ?"


def test_empty_review(terminal):
    assert not pick(terminal, list, Mock(), Mock())
    terminal.getch.assert_not_called()


def test_completion_column_and_section_toggle(terminal):
    calls = []
    check = Mock(return_value=True)

    def skip(ctx):
        pass

    def install(ctx):
        calls.append("install")

    @ppyy.setup(done_when=check, need_first=[skip, install], ask=True, section="Tools")
    def installed(ctx):
        pytest.fail()

    @ppyy.setup(
        done_when=lambda ctx: False,
        need_first=[skip, install],
        ask=True,
        section="Tools",
    )
    def pending(ctx):
        calls.append("pending")

    @ppyy.setup(
        done_when=lambda ctx: True,
        need_first=[skip, install],
        ask=True,
        section="Complete",
    )
    def finished(ctx):
        pytest.fail()

    terminal.getch.side_effect = [curses.KEY_RIGHT, 10]
    execute_interactively()
    lines = [call[0][2] for call in terminal.addstr.call_args_list]
    assert lines[1].split() == ["installed", "✓"]
    assert lines[2].split() == ["pending", "[skip]", "install"]
    assert lines[3].strip() == "Complete"
    assert lines[4].split() == ["finished", "✓"]
    assert calls == ["install", "pending"]
    check.assert_called_once_with({})


def test_completed_prerequisite_is_visible(terminal):
    @ppyy.setup(done_when=lambda ctx: True)
    def ready(ctx):
        pytest.fail()

    @ppyy.setup(need_first=[ready])
    def parent(ctx):
        pass

    terminal.getch.side_effect = [10]
    execute_interactively()
    assert terminal.addstr.call_args_list[1][0][2].strip() == "ready  ✓"


def test_item_actions_are_scoped_to_the_saved_row(terminal, tmp_path):
    calls = []
    state = tmp_path / "state.yaml"
    ppyy.item("Basic", "fd", cargo=lambda: calls.append("fd"))
    ppyy.item("Basic", "rg", done=True, cargo=lambda: calls.append("rg"))
    state.write_text("rerun:Basic / rg: Basic / rg.cargo\n")
    terminal.getch.side_effect = [curses.KEY_RIGHT, ord("s"), ord("q")]
    execute_interactively(state_path=state)
    assert not calls
    assert ppyy.load(state) == {"Basic / fd": "cargo"}
    assert "Basic / fd: cargo" in state.read_text()
    assert "rerun:" not in state.read_text()
    terminal.getch.side_effect = [10]
    execute_interactively(state_path=state)
    assert calls == ["fd"]


def test_completed_row_preserves_choice_until_needed_again(terminal, tmp_path):
    calls = []
    state = tmp_path / "state.yaml"

    @ppyy.setup("Tools", "tool", action="install", done_when=lambda ctx: ctx["done"])
    def tool(ctx):
        calls.append("installed")

    terminal.getch.side_effect = [curses.KEY_RIGHT, 10]
    execute_interactively({"done": False}, state_path=state)
    assert calls == ["installed"]

    terminal.reset_mock()
    terminal.getch.side_effect = [curses.KEY_DOWN, curses.KEY_RIGHT, 10]
    execute_interactively({"done": True}, state_path=state)
    lines = [call[0][2] for call in terminal.addstr.call_args_list]
    assert lines[0].split() == [">", "Tools"]
    assert lines[1].split() == ["tool", "✓"]
    assert calls == ["installed"]
    assert ppyy.load(state) == {"Tools / tool": "install"}

    terminal.getch.side_effect = [10]
    execute_interactively({"done": False}, state_path=state)
    assert calls == ["installed", "installed"]


def test_completed_choice_does_not_evaluate_or_run_installers(terminal):
    @ppyy.setup(enabled=lambda ctx: pytest.fail())
    def installer(ctx):
        pytest.fail()

    @ppyy.setup(done_when=lambda ctx: True, need_first=[installer], ask=True)
    def tool(ctx):
        pytest.fail()

    terminal.getch.side_effect = [curses.KEY_RIGHT, 10]
    execute_interactively()
    assert terminal.addstr.call_args_list[0][0][2].split() == [">", "tool", "✓"]


def test_nested_sections(terminal):
    calls = []

    def skip(ctx):
        pass

    def install(name):
        return lambda ctx: calls.append(name)

    @ppyy.setup(
        need_first=[skip, install("first")], ask=True, section="Tools / Python / CLI"
    )
    def first(ctx):
        pass

    @ppyy.setup(need_first=[skip, install("second")], ask=True, section="Tools/Rust")
    def second(ctx):
        pass

    @ppyy.setup(
        need_first=[skip, install("third")], ask=True, section="Tools/Python/CLI"
    )
    def third(ctx):
        pass

    @ppyy.setup(need_first=[skip, install("fourth")], ask=True, section="Other/Python")
    def fourth(ctx):
        pass

    terminal.getmaxyx.return_value = (14, 80)
    terminal.getch.side_effect = [
        curses.KEY_RIGHT,
        curses.KEY_DOWN,
        curses.KEY_LEFT,
        10,
    ]
    execute_interactively()
    assert calls == ["second"]
    lines = [
        (call[0][0], call[0][2]) for call in terminal.addstr.call_args_list[-11:-1]
    ]
    assert [y for y, _ in lines] == [0, 1, 2, 3, 4, 5, 6, 8, 9, 10]
    assert "[mixed]" in lines[0][1]
    assert lines[1][1].startswith(">   Python") and "[off]" in lines[1][1]
    assert lines[2][1].startswith("      CLI") and "[off]" in lines[2][1]
    assert lines[3][1].startswith("        first")
    assert lines[4][1].startswith("        third")
    assert lines[5][1].startswith("    Rust") and "[on]" in lines[5][1]
    assert lines[8][1].startswith("    Python") and "[off]" in lines[8][1]


def test_empty_section_component(terminal):
    with pytest.raises(ValueError, match="Section names cannot be empty"):
        ppyy.setup(need_first=[lambda ctx: None], ask=True, section="Tools//Python")


def test_setup_shows_choices_as_siblings(terminal):
    calls = []

    def brew(ctx):
        calls.append("brew")

    def cargo(ctx):
        calls.append("cargo")

    @ppyy.setup(need_first=[brew, cargo], ask=True)
    def first(ctx):
        calls.append("first")

    @ppyy.setup(need_first=[brew, cargo], ask=True)
    def second(ctx):
        calls.append("second")

    @ppyy.setup(need=[first, second])
    def tools(ctx):
        calls.append("tools")

    terminal.getch.side_effect = [curses.KEY_DOWN, curses.KEY_RIGHT, 10]
    execute_interactively()
    lines = [call[0][2] for call in terminal.addstr.call_args_list[-4:]]
    assert lines[0].startswith("  tools")
    assert lines[1].startswith("    first") and "[brew]" in lines[1]
    assert lines[2].startswith(">   second") and "[cargo]" in lines[2]
    assert calls == ["brew", "first", "cargo", "second", "tools"]


def test_declarative_dependencies_are_editable_and_saved(terminal, tmp_path):
    state = tmp_path / "state.yaml"
    calls = []
    manager = ppyy.item(
        "Tools",
        "manager",
        first=lambda: calls.append("first"),
        second=lambda: calls.append("second"),
    )

    @ppyy.setup(
        "Apps",
        "app",
        action="install",
        need=[manager],
        enabled_all=[lambda ctx: ctx["enabled"]],
        done_when=lambda ctx: False,
    )
    def app(ctx):
        calls.append("app")

    terminal.getch.side_effect = [curses.KEY_DOWN] * 3 + [
        curses.KEY_RIGHT,
        ord("s"),
        27,
    ]
    execute_interactively({"enabled": True}, state_path=state)
    assert not calls
    lines = [call[0][2] for call in terminal.addstr.call_args_list[-5:]]
    assert "manager" in lines[1] and "[first]" in lines[1]
    assert "app" in lines[3] and "[install]" in lines[3]
    assert ppyy.load(state) == {"Tools / manager": "first", "Apps / app": "install"}

    terminal.getch.side_effect = [curses.KEY_DOWN, curses.KEY_RIGHT, 10]
    execute_interactively({"enabled": True}, state_path=state)
    assert calls == ["second", "app"]
    terminal.getch.side_effect = [curses.KEY_LEFT, 10]
    execute_interactively({"enabled": True}, state_path=state)
    assert calls == ["second", "app"]
    assert set(ppyy.load(state).values()) == {"skip"}


def test_switching_manager_releases_only_automatic_dependencies(
    terminal, tmp_path, monkeypatch
):
    from ppyy.packages import package

    monkeypatch.setattr("shutil.which", lambda _: None)
    calls = []
    monkeypatch.setattr("subprocess.run", lambda args, **kwargs: calls.append(args[0]))

    @ppyy.setup(section="Tools", label="cargo")
    def rust():
        calls.append("rust")

    @ppyy.setup("Tools")
    def python(ctx):
        calls.append("python")

    package(
        "Apps", "tool", cargo="tool", uv="tool", managers={"cargo": rust, "uv": python}
    )
    state = tmp_path / "state.yaml"
    terminal.getch.side_effect = [curses.KEY_DOWN] * 4 + [
        curses.KEY_RIGHT,
        curses.KEY_RIGHT,
        10,
    ]
    execute_interactively(state_path=state)
    assert calls == ["python", "uv"]
    assert ppyy.load(state) == {
        "Tools / cargo": "skip",
        "Tools / python": "run",
        "Apps / tool": "uv",
    }
    terminal.getch.side_effect = [curses.KEY_LEFT, 10]
    execute_interactively(state_path=state)
    assert calls == ["python", "uv"]
    assert set(ppyy.load(state).values()) == {"skip"}


def test_satisfied_prerequisites_and_disabled_actions(terminal):
    calls = []

    @ppyy.setup(section="Tools", done_when=lambda ctx: True)
    def installed(ctx):
        pytest.fail()

    @ppyy.setup(
        section="Tools", enabled=lambda ctx: False, done_when=lambda ctx: pytest.fail()
    )
    def disabled(ctx):
        pytest.fail()

    @ppyy.setup(section="Tools", need=[installed])
    def tool(ctx):
        calls.append("tool")

    terminal.getch.side_effect = [curses.KEY_RIGHT, 10]
    execute_interactively()
    assert calls == ["tool"]


def test_numbered_prerequisite_confirmation(terminal, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    state = tmp_path / "state.yaml"
    calls = []

    @ppyy.setup(section="Tools", action="install")
    def manager(ctx):
        calls.append("manager")

    @ppyy.setup(section="Tools", need=[manager])
    def tool(ctx):
        calls.append("tool")

    for answers in ([""], ["1", "2", "n"], ["y"]):
        monkeypatch.setattr("builtins.input", Mock(side_effect=answers))
        assert not calls
        execute_interactively(state_path=state)
    assert calls == ["manager", "tool"]
    assert "Required: manager → install" in capsys.readouterr().out
    assert ppyy.load(state)["Tools / manager"] == "install"


def test_optional_file_dependencies(terminal, tmp_path):
    from ppyy.files import Files

    files = Files(tmp_path, tmp_path)
    source = tmp_path / "sample"
    source.write_text("sample")
    files.directory("Files", "folder")
    files.copy_sample("Files", source, "folder/sub/file")
    files.link("Files", source, "folder/sub/link")
    terminal.getch.side_effect = [curses.KEY_DOWN] * 3 + [
        curses.KEY_RIGHT,
        curses.KEY_DOWN,
        curses.KEY_RIGHT,
        10,
    ]
    execute_interactively()
    assert (tmp_path / "folder/sub/link").samefile(source)
    assert (tmp_path / "folder/sub/file").read_text() == "sample"


def test_completion_after_review_skips_selected_branch(terminal, tmp_path):
    state = tmp_path / "state.yaml"
    ready = False

    def install(ctx):
        pytest.fail("the selected installer is no longer needed")

    @ppyy.setup("Tools", "tool", done_when=lambda ctx: ready, need_first=[install])
    def tool(ctx):
        pytest.fail("the task is already complete")

    def keys():
        nonlocal ready
        yield curses.KEY_RIGHT
        ready = True
        yield 10

    terminal.getch.side_effect = keys()
    execute_interactively(state_path=state)
    assert ppyy.load(state) == {"Tools / tool": ppyy._key(install)}


def test_search_jumps_to_nested_item_without_running(terminal):
    rows = [
        Row("Basic", ("off", "on"), header=True),
        Row("  hyperfine"),
        Row("  Extended", header=True),
        Row("    hyperfine", ("skip", "cargo")),
        Row("Other", header=True),
        Row("  hyperfine"),
    ]
    terminal.getmaxyx.return_value = (3, 80)
    terminal.getch.side_effect = [ord("/"), curses.KEY_RIGHT, ord("q")]
    terminal.get_wch.side_effect = list("HPF  ext bas\n")
    change = Mock()
    assert not pick(terminal, lambda: rows, change, Mock())
    change.assert_called_once_with(3, 1)
    lines = [call[0][2] for call in terminal.addstr.call_args_list]
    assert any(line.startswith("/HPF  ext bas   1/1") for line in lines)
    assert lines[-2].split()[:2] == [">", "hyperfine"]


def test_search_ranking_and_wraparound(terminal):
    rows = [Row(name) for name in ("forked", "lfd", "fdtool", "fd")]
    terminal.getch.side_effect = [ord("/"), ord("q")]
    terminal.get_wch.side_effect = [*list("fd"), curses.KEY_UP, curses.KEY_DOWN, "\r"]
    assert not pick(terminal, lambda: rows, Mock(), Mock())
    active = [
        call[0][2].split()[1]
        for call in terminal.addstr.call_args_list
        if call[0][2].startswith(">")
    ]
    assert active[-4:] == ["fd", "forked", "fd", "fd"]


def test_search_no_match_backspace_and_cancel(terminal):
    rows = [Row(name) for name in ("first", "second", "third", "sql")]
    terminal.getmaxyx.return_value = (3, 80)
    terminal.getch.side_effect = [ord("/"), ord("q")]
    terminal.get_wch.side_effect = [
        curses.KEY_RESIZE,
        *"sqlx",
        "\n",
        curses.KEY_BACKSPACE,
        "\x1b",
    ]
    save = Mock()
    assert not pick(terminal, lambda: rows, Mock(), save)
    save.assert_not_called()
    lines = [call[0][2] for call in terminal.addstr.call_args_list]
    assert any(line.startswith("/sqlx   No match") for line in lines)
    assert lines[-4].startswith("/sql   1/1")
    assert lines[-3:] == lines[:3]


def test_grouped_actions_switch_prerequisites_and_resume(terminal, tmp_path):
    calls = []
    state = tmp_path / "state.yaml"

    @ppyy.setup("Tools", "cargo", action="install")
    def cargo(ctx):
        calls.append("cargo")

    @ppyy.setup("Tools", "brew", action="install")
    def brew(ctx):
        calls.append("brew")

    @ppyy.setup("Tools", "hyperfine", action="cargo", need=[cargo])
    def via_cargo(ctx):
        calls.append("via cargo")

    @ppyy.setup("Tools", "hyperfine", action="brew", need=[brew])
    def via_brew(ctx):
        calls.append(ctx["message"])

    @ppyy.setup("Tools", "hyperfine", action="apt", enabled=lambda ctx: False)
    def via_apt(ctx):
        pytest.fail()

    terminal.getch.side_effect = [curses.KEY_DOWN] * 3 + [
        curses.KEY_RIGHT,
        curses.KEY_RIGHT,
        27,
    ]
    execute_interactively(state_path=state)
    assert calls == []
    lines = [call[0][2].split() for call in terminal.addstr.call_args_list]
    assert lines[-7] == [">", "hyperfine", "?", "skip", "[cargo]", "brew"]
    assert lines[-4][0:3] == ["cargo", "?", "[skip]"]
    assert lines[-3][0:4] == ["brew", "?", "skip", "[install]"]
    assert lines[-2] == [">", "hyperfine", "?", "skip", "cargo", "[brew]"]
    assert ppyy.load(state) == {
        "Tools / cargo": "skip",
        "Tools / brew": "install",
        "Tools / hyperfine": "brew",
    }
    terminal.getch.side_effect = [10]
    execute_interactively({"message": "via brew"}, state_path=state)
    assert calls == ["brew", "via brew"]
    ppyy.execute(via_cargo)
    assert calls[-2:] == ["cargo", "via cargo"]


def test_grouped_action_completion_and_disabled_paths(terminal):
    calls = []

    @ppyy.setup(
        "Tools",
        "app",
        action="disabled",
        disabled=lambda ctx: True,
        done_when=lambda ctx: pytest.fail(),
    )
    def disabled(ctx):
        pytest.fail()

    @ppyy.setup("Tools", "app", action="local", done_when=lambda ctx: ctx["done"])
    def local():
        calls.append("local")

    @ppyy.setup("Tools", "app", action="unavailable", need=[None])
    def unavailable(ctx):
        pytest.fail()

    terminal.getch.side_effect = [curses.KEY_RIGHT, 10, 10]
    execute_interactively({"done": False})
    execute_interactively({"done": True})
    assert calls == ["local"]
    lines = [call[0][2].split() for call in terminal.addstr.call_args_list]
    assert lines[1] == ["app", "[skip]", "local"]
    assert lines[-2] == ["app", "✓"]


def test_grouped_action_as_prerequisite(terminal):
    calls = []

    def prepare(ctx):
        ctx["ready"] = True
        calls.append("prepare")

    @ppyy.setup("Tools", "tool", action="first", need=[prepare])
    def first(ctx):
        pytest.fail()

    @ppyy.setup(
        "Tools", "tool", action="second", done_when=lambda ctx: ctx.get("ready")
    )
    def second(ctx):
        pytest.fail()

    @ppyy.setup("Tools", "app", need=[second])
    def app(ctx):
        calls.append("app")

    terminal.getch.side_effect = [
        curses.KEY_DOWN,
        curses.KEY_DOWN,
        curses.KEY_RIGHT,
        10,
    ]
    execute_interactively()
    assert calls == ["prepare", "app"]
