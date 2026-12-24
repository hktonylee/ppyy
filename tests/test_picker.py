import curses
import json
import os
from unittest.mock import Mock, call

import pytest

import ppyy
from ppyy import execute_interactively
from ppyy import _picker
from ppyy._picker import Row, pick
from ppyy._picker_search import _matches
from ppyy._picker_view import _layout


@pytest.fixture
def terminal(tmp_path, monkeypatch):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    monkeypatch.setattr(ppyy._setup, "_setups", {})
    monkeypatch.setattr(ppyy.packages, "_managers", {})
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    screen = Mock()
    screen.getmaxyx.return_value = (10, 80)
    screen.getyx.return_value = (9, 0)
    monkeypatch.setattr(curses, "wrapper", lambda fn, *args: fn(screen, *args))
    return screen


@pytest.mark.parametrize("delay", [None, "125"])
def test_picker_escape_delay(terminal, monkeypatch, delay):
    if delay is None:
        monkeypatch.delenv("ESCDELAY", raising=False)
    else:
        monkeypatch.setenv("ESCDELAY", delay)

    @ppyy.setup("tool", section="Tools")
    def tool():
        pytest.fail()

    def wrapper(*args):
        assert os.environ["ESCDELAY"] == (delay or "50")
        return False

    monkeypatch.setattr(curses, "wrapper", wrapper)
    execute_interactively()
    assert os.environ.get("ESCDELAY") == delay


@pytest.mark.parametrize("quit_key", [ord("q"), 27], ids=["q", "esc"])
def test_tree_edit_quit_resume_and_run(terminal, quit_key):
    calls = []

    def pip():
        calls.append("pip")

    def brew():
        calls.append("brew")

    def shell():
        calls.append("shell")

    @ppyy.setup(need_first=[brew, shell], ask=True)
    def uv():
        calls.append("uv")

    @ppyy.setup(need_first=[pip, uv], ask=True)
    def app():
        calls.append("app")

    terminal.getch.side_effect = [
        curses.KEY_RIGHT,
        curses.KEY_DOWN,
        curses.KEY_LEFT,
        quit_key,
    ]
    execute_interactively()
    assert not calls
    assert ppyy._decisions.decision_path().exists()
    terminal.reset_mock()
    terminal.getch.side_effect = [curses.KEY_RESIZE, curses.KEY_UP, curses.KEY_ENTER]
    execute_interactively()
    lines = [call[0][2] for call in terminal.addstr.call_args_list[:3]]
    assert lines[:2] == ["> app   ?      pip   [uv]", "    uv  ?      brew  [shell]"]
    assert lines[2].startswith("Enter Run")
    assert calls == ["shell", "uv", "app"]
    assert not ppyy._decisions.decision_path().exists()


def test_save_without_executing(terminal, tmp_path):
    state = tmp_path / "choices"

    def first():
        pytest.fail()

    def second():
        pytest.fail()

    @ppyy.setup(need_first=[first, second], ask=True)
    def tool():
        pytest.fail()

    terminal.getch.side_effect = [ord("s"), ord("q")]
    execute_interactively(state_path=state)
    assert json.loads(state.read_text()) == {
        ppyy._setup._key(tool): ppyy._setup._key(first)
    }
    lines = [call[0][2] for call in terminal.addstr.call_args_list]
    assert "s Save" in lines[1]
    assert lines[3] == lines[1]
    assert "✓ Saved" in lines[-2]


@pytest.mark.parametrize("height, width", [(3, 6), (10, 80)])
def test_saved_popup_centers_and_expires(terminal, monkeypatch, height, width):
    monkeypatch.setattr(curses, "pair_content", lambda n: (7, 0))
    monkeypatch.setattr(curses, "init_pair", Mock())
    monkeypatch.setattr(curses, "color_pair", lambda n: n << 8)
    terminal.getmaxyx.return_value = (height, width)
    terminal.getyx.return_value = (height - 1, width - 1)
    terminal.getch.side_effect = [ord("s"), -1, ord("q")]
    assert not pick(terminal, lambda: [Row("task")], Mock(), Mock())
    terminal.move.assert_any_call(height - 1, width - 1)
    assert terminal.timeout.call_args_list == [call(900), call(-1)]
    style = curses.A_BOLD | (2 << 8)
    draws = terminal.addstr.call_args_list
    if width == 6:
        assert draws[4:-2] == [call(1, 0, "Saved", style)]
    else:
        assert draws[4:-2] == [
            call(4, 32, " ╭───────────╮ ", curses.A_DIM),
            call(5, 32, " │  ✓ Saved  │ ", curses.A_DIM),
            call(6, 32, " ╰───────────╯ ", curses.A_DIM),
        ]
        terminal.chgat.assert_has_calls([call(5, 36, 1, style), call(5, 38, 5, curses.A_BOLD)])
    assert draws[-2:] == draws[:2]


def test_saved_popup_passes_through_next_key(terminal):
    terminal.getch.side_effect = [ord("s"), curses.KEY_RIGHT, ord("q")]
    change = Mock()
    assert not pick(terminal, lambda: [Row("task", ("skip", "run"))], change, Mock())
    change.assert_called_once_with(0, 1)


def test_all_done(terminal):
    @ppyy.setup(done_when=lambda: True)
    def done():
        pytest.fail()

    terminal.getch.side_effect = [10]
    execute_interactively()
    assert terminal.addstr.call_args_list[0][0][2] == "> done  ✓"


def test_picker_refresh_maps_visible_selection_back_to_plan():
    done = Row("done", status="✓")
    task = Row("task", ("skip", "run"))
    review = Mock(side_effect=[[done, task], [done, Row("task", task.options, 1)]])
    change, save = Mock(), Mock()
    picker = _picker._Picker(review, change, save)

    picker.toggle_completed()
    assert picker.rows == [task]
    assert picker.cursor == 0
    picker.select(1)
    change.assert_called_once_with(1, 1)
    save.assert_called_once_with()
    assert picker.rows[0].selected == 1
    picker.toggle_completed()
    assert picker.cursor == 1
    assert picker.rows == picker.plan


@pytest.mark.parametrize("width, action_column", [(29, 9), (30, 15)])
def test_layout_accounts_for_section_gaps_and_status_width(width, action_column):
    rows = [
        Row("Tools", header=True),
        Row("  pip", ("skip", "run")),
        Row("Git", header=True),
        Row("  cfg", ("ignore", "link")),
    ]
    layout = _layout(rows, cursor=2, top=0, height=4, width=width, center=True)
    assert layout.positions == [0, 1, 3, 4]
    assert layout.page == 3
    assert layout.top == 2
    assert layout.status_column == 9
    assert layout.action_column == action_column
    assert layout.option_widths == {0: 8}


def test_toggle_completed_preserves_selection_and_edit_target(terminal):
    rows = [
        Row("Done", header=True),
        Row("  old", status="✓"),
        Row("Tools", ("off", "on"), header=True),
        Row("  Installed", header=True),
        Row("    ready", status="✓"),
        Row("  pending", ("skip", "apply"), status=""),
    ]
    change, save = Mock(), Mock()
    terminal.getch.side_effect = [
        ord("."), curses.KEY_DOWN, curses.KEY_RIGHT, ord("."), ord("q")
    ]
    assert not pick(terminal, lambda: rows, change, save)
    change.assert_called_once_with(5, 1)
    save.assert_called_once_with()
    lines = [args[2] for args, _ in terminal.addstr.call_args_list]
    assert ". Hide done" in lines[6]
    assert lines[7].startswith("> Tools")
    assert lines[8].strip().startswith("pending")
    assert ". Show done" in lines[9]
    assert lines[-2].startswith(">   pending")
    assert ". Hide done" in lines[-1]


def test_toggle_all_completed(terminal):
    rows = [Row("Tools", header=True), Row("  ready", status="✓")]
    change, save = Mock(), Mock()
    terminal.getch.side_effect = [ord("."), curses.KEY_RIGHT, ord("."), 10]
    assert pick(terminal, lambda: rows, change, save)
    change.assert_not_called()
    save.assert_not_called()
    lines = [args[2] for args, _ in terminal.addstr.call_args_list]
    assert lines[3].startswith("> All tasks completed")
    assert "ready" in lines[-2]


def test_highlight_excludes_status_on_every_row(terminal, monkeypatch):
    monkeypatch.setattr(curses, "pair_content", lambda n: (7, 0))
    monkeypatch.setattr(curses, "init_pair", Mock())
    monkeypatch.setattr(curses, "color_pair", lambda n: n << 8)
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
    end = draws[1][2].index("✓")
    assert end == draws[3][2].index("?")
    changes = [args for args, _ in terminal.chgat.call_args_list]
    assert [args for args in changes if args[1] == end] == [
        (1, end, 1, 2 << 8),
        (3, end, 1, 3 << 8),
    ] * 4
    assert [args for args in changes if args[1] == 0] == [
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

    @ppyy.setup(done_when=lambda: True)
    def skip():
        pytest.fail()

    def first():
        calls.append("first")

    def other():
        calls.append("other")

    @ppyy.setup(need_first=[skip, first, other], ask=True, section="Tools")
    def one():
        pass

    @ppyy.setup(need_first=[skip, first], ask=True, section="Tools")
    def two():
        pass

    @ppyy.setup(need_first=[skip, other], ask=True, section="Elsewhere")
    def unrelated():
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
    @ppyy.setup(enabled=lambda: False)
    def unavailable():
        pytest.fail()

    def first():
        pass

    def second():
        pass

    @ppyy.setup(need_first=[unavailable, first, second], section="Tools", ask=True)
    def task():
        pass

    terminal.getch.side_effect = [ord("q")]
    execute_interactively()
    assert "Tools" not in terminal.addstr.call_args_list[0][0][2]


def test_selected_action_hidden_but_prerequisite_visible(terminal):
    calls = []

    def setup():
        calls.append("setup")

    @ppyy.setup(need_first=[setup])
    def brew():
        calls.append("brew")

    def cargo():
        pytest.fail()

    @ppyy.setup(need_first=[brew, cargo], ask=True)
    def just():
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


def test_mouse_selects_scrolled_row_without_changing_choice(terminal, monkeypatch):
    rows = [
        Row("Basic", header=True),
        Row("  tool", ("skip", "install")),
        Row("Git", ("off", "on"), header=True),
        Row("  config", ("skip", "link")),
    ]
    mask = Mock()
    monkeypatch.setattr(curses, "mousemask", mask)
    monkeypatch.setattr(
        curses, "getmouse", lambda: (0, 25, 0, 0, curses.BUTTON1_PRESSED)
    )
    terminal.getmaxyx.return_value = (4, 80)
    terminal.getch.side_effect = [curses.KEY_DOWN, curses.KEY_MOUSE, ord("q")]
    change, save = Mock(), Mock()
    assert not pick(terminal, lambda: rows, change, save)
    mask.assert_called_once_with(
        curses.BUTTON1_PRESSED | curses.BUTTON4_PRESSED | _picker._WHEEL_DOWN
    )
    assert [args[0] for args, _ in terminal.chgat.call_args_list if args[1] == 0][-1] == 0
    change.assert_not_called()
    save.assert_not_called()


@pytest.mark.parametrize("legacy", [False, True])
def test_mouse_wheel_scrolls_rows_and_clamps_at_edges(terminal, monkeypatch, legacy):
    down = 1 << 21
    monkeypatch.setattr(_picker, "_WHEEL_DOWN", 0 if legacy else down)
    monkeypatch.setattr(_picker.sys, "platform", "darwin")
    up_event = (0, 0, 0, 0, curses.BUTTON4_PRESSED)
    down_event = curses.error() if legacy else (0, 0, 0, 0, down)
    events = [up_event] + [down_event] * 4 + [up_event] * 3
    monkeypatch.setattr(curses, "getmouse", Mock(side_effect=events))
    terminal.getmaxyx.return_value = (4, 80)
    terminal.getch.side_effect = [curses.KEY_MOUSE] * len(events) + [27]
    rows = [Row("one"), Row("two"), Row("Tools", header=True), Row("  three")]
    change, save = Mock(), Mock()
    assert not pick(terminal, lambda: rows, change, save)
    active = [
        (y, text.split()[1])
        for (y, _, text, _), _ in terminal.addstr.call_args_list
        if text.startswith(">")
    ]
    assert active == [
        (0, "one"),
        (0, "one"),
        (0, "two"),
        (1, "Tools"),
        (2, "three"),
        (2, "three"),
        (2, "Tools"),
        (1, "two"),
        (0, "one"),
    ]
    change.assert_not_called()
    save.assert_not_called()


def test_mouse_wheel_moves_between_search_matches(terminal, monkeypatch):
    monkeypatch.setattr(_picker, "_WHEEL_DOWN", 1 << 21)
    events = [(0, 0, 0, 0, button) for button in (1 << 21, curses.BUTTON4_PRESSED)]
    monkeypatch.setattr(curses, "getmouse", Mock(side_effect=events))
    terminal.getch.side_effect = [ord("/"), ord("q")]
    terminal.get_wch.side_effect = ["m", curses.KEY_MOUSE, curses.KEY_MOUSE, "\x1b"]
    rows = [Row("match1"), Row("other"), Row("match2")]
    assert not pick(terminal, lambda: rows, Mock(), Mock())
    active = [
        args[2].split()[1]
        for args, _ in terminal.addstr.call_args_list
        if args[2].startswith(">")
    ]
    assert active[-4:] == ["match1", "match2", "match1", "match1"]


def test_mouse_ignores_non_rows_and_other_buttons(terminal, monkeypatch):
    monkeypatch.setattr(_picker, "_WHEEL_DOWN", 1 << 21)
    rows = [Row("Tools", header=True), Row("Git", header=True)]
    terminal.getmaxyx.return_value = (6, 80)
    events = [
        (0, 0, 2, 0, curses.BUTTON1_PRESSED),
        (0, 0, 1, 0, curses.BUTTON1_PRESSED),
        (0, 0, 4, 0, curses.BUTTON1_PRESSED),
        (0, 0, 5, 0, curses.BUTTON1_PRESSED),
        (0, 0, 0, 0, curses.BUTTON3_PRESSED),
        curses.error(),
    ]
    monkeypatch.setattr(curses, "getmouse", Mock(side_effect=events))
    terminal.getch.side_effect = [curses.KEY_MOUSE] * len(events) + [27]
    assert not pick(terminal, lambda: rows, Mock(), Mock())
    highlights = [args[0] for args, _ in terminal.chgat.call_args_list if args[1] == 0]
    assert highlights == [0] + [2] * len(events)


def test_click_jumps_from_search(terminal, monkeypatch):
    rows = [Row("first", ("skip", "run")), Row("second", ("skip", "run"))]
    monkeypatch.setattr(
        curses,
        "getmouse",
        Mock(
            side_effect=[
                (0, 0, 9, 0, curses.BUTTON1_PRESSED),
                (0, 0, 1, 0, curses.BUTTON1_PRESSED),
            ]
        ),
    )
    terminal.getch.side_effect = [ord("/"), curses.KEY_RIGHT, ord("q")]
    terminal.get_wch.side_effect = ["f", curses.KEY_MOUSE, curses.KEY_MOUSE]
    change = Mock()
    assert not pick(terminal, lambda: rows, change, Mock())
    change.assert_called_once_with(1, 1)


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
    assert lines[4].endswith("←→ Set")
    assert [line.split()[1] for line in lines if line.startswith(">")] == [
        "0",
        "4",
        "3",
    ]


def test_section_toggle_controls_packages_and_files(terminal):
    calls = []

    def skip():
        pass

    def package():
        calls.append("package")

    def link():
        calls.append("link")

    @ppyy.setup(need_first=[skip, package], ask=True, section="Tools")
    def tool():
        pass

    @ppyy.setup(need_first=[skip, link], ask=True, section="Tools")
    def config():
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

    def skip():
        pass

    def install():
        calls.append("install")

    @ppyy.setup(done_when=check, need_first=[skip, install], ask=True, section="Tools")
    def installed():
        pytest.fail()

    @ppyy.setup(
        done_when=lambda: False,
        need_first=[skip, install],
        ask=True,
        section="Tools",
    )
    def pending():
        calls.append("pending")

    @ppyy.setup(
        done_when=lambda: True,
        need_first=[skip, install],
        ask=True,
        section="Complete",
    )
    def finished():
        pytest.fail()

    terminal.getch.side_effect = [curses.KEY_RIGHT, 10]
    execute_interactively()
    lines = [call[0][2] for call in terminal.addstr.call_args_list]
    assert lines[1].split() == ["installed", "✓"]
    assert lines[2].split() == ["pending", "[skip]", "install"]
    assert lines[3].strip() == "Complete"
    assert lines[4].split() == ["finished", "✓"]
    assert calls == ["install", "pending"]
    check.assert_called_once_with()


def test_completed_prerequisite_is_visible(terminal):
    @ppyy.setup(done_when=lambda: True)
    def ready():
        pytest.fail()

    @ppyy.setup(need_first=[ready])
    def parent():
        pass

    terminal.getch.side_effect = [10]
    execute_interactively()
    assert terminal.addstr.call_args_list[1][0][2].strip() == "ready  ✓"


def test_item_actions_are_scoped_to_the_saved_row(terminal, tmp_path):
    calls = []
    state = tmp_path / "state.yaml"
    ppyy.item("fd", section="Basic", cargo=lambda: calls.append("fd"))
    ppyy.item("rg", section="Basic", done=True, cargo=lambda: calls.append("rg"))
    terminal.getch.side_effect = [curses.KEY_RIGHT, ord("s"), ord("q")]
    execute_interactively(state_path=state)
    assert not calls
    assert ppyy._decisions.load(state) == {"Basic / fd": "cargo"}
    assert "Basic / fd: cargo" in state.read_text()
    terminal.getch.side_effect = [10]
    execute_interactively(state_path=state)
    assert calls == ["fd"]


def test_completed_row_preserves_choice_until_needed_again(terminal, tmp_path):
    calls = []
    state = tmp_path / "state.yaml"

    @ppyy.setup("tool", section="Tools", action="install", done_when=lambda: done)
    def tool():
        calls.append("installed")

    terminal.getch.side_effect = [curses.KEY_RIGHT, 10]
    done = False
    execute_interactively(state_path=state)
    assert calls == ["installed"]

    terminal.reset_mock()
    terminal.getch.side_effect = [curses.KEY_DOWN, curses.KEY_RIGHT, 10]
    done = True
    execute_interactively(state_path=state)
    lines = [call[0][2] for call in terminal.addstr.call_args_list]
    assert lines[0].split() == [">", "Tools"]
    assert lines[1].split() == ["tool", "✓"]
    assert calls == ["installed"]
    assert ppyy._decisions.load(state) == {"Tools / tool": "install"}

    terminal.getch.side_effect = [10]
    done = False
    execute_interactively(state_path=state)
    assert calls == ["installed", "installed"]


def test_completed_choice_does_not_evaluate_or_run_installers(terminal):
    @ppyy.setup(enabled=lambda: pytest.fail())
    def installer():
        pytest.fail()

    @ppyy.setup(done_when=lambda: True, need_first=[installer], ask=True)
    def tool():
        pytest.fail()

    terminal.getch.side_effect = [curses.KEY_RIGHT, 10]
    execute_interactively()
    assert terminal.addstr.call_args_list[0][0][2].split() == [">", "tool", "✓"]


def test_nested_sections(terminal):
    calls = []

    def skip():
        pass

    def install(name):
        return lambda: calls.append(name)

    @ppyy.setup(
        need_first=[skip, install("first")], ask=True, section="Tools / Python / CLI"
    )
    def first():
        pass

    @ppyy.setup(need_first=[skip, install("second")], ask=True, section="Tools/Rust")
    def second():
        pass

    @ppyy.setup(
        need_first=[skip, install("third")], ask=True, section="Tools/Python/CLI"
    )
    def third():
        pass

    @ppyy.setup(need_first=[skip, install("fourth")], ask=True, section="Other/Python")
    def fourth():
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
        ppyy.setup(need_first=[lambda: None], ask=True, section="Tools//Python")


def test_setup_shows_choices_as_siblings(terminal):
    calls = []

    def brew():
        calls.append("brew")

    def cargo():
        calls.append("cargo")

    @ppyy.setup(need_first=[brew, cargo], ask=True)
    def first():
        calls.append("first")

    @ppyy.setup(need_first=[brew, cargo], ask=True)
    def second():
        calls.append("second")

    @ppyy.setup(need=[first, second])
    def tools():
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
        "manager",
        section="Tools",
        first=lambda: calls.append("first"),
        second=lambda: calls.append("second"),
    )

    @ppyy.setup(
        "app",
        section="Apps",
        action="install",
        need=[manager],
        enabled_all=[lambda: True],
        done_when=lambda: False,
    )
    def app():
        calls.append("app")

    terminal.getch.side_effect = [curses.KEY_DOWN] * 3 + [
        curses.KEY_RIGHT,
        ord("s"),
        27,
    ]
    execute_interactively(state_path=state)
    assert not calls
    lines = [args[2] for args, _ in terminal.addstr.call_args_list if args[1] == 0][-5:]
    assert "manager" in lines[1] and "[skip]" in lines[1]
    assert "app" in lines[3] and "[install]" in lines[3]
    assert ppyy._decisions.load(state) == {
        "Tools / manager": "skip",
        "Apps / app": "install",
    }

    terminal.getch.side_effect = [10, curses.KEY_RIGHT, curses.KEY_RIGHT, 10]
    execute_interactively(state_path=state)
    assert calls == ["second", "app"]
    terminal.getch.side_effect = [curses.KEY_LEFT, 10, 27]
    execute_interactively(state_path=state)
    assert calls == ["second", "app"]
    assert ppyy._decisions.load(state) == {
        "Tools / manager": "skip",
        "Apps / app": "install",
    }
    assert "Error: app requires manager" in [
        c[0][2] for c in terminal.addstr.call_args_list
    ]


def test_switching_manager_validates_only_selected_method(
    terminal, tmp_path, monkeypatch
):
    from ppyy.packages import package

    monkeypatch.setattr("shutil.which", lambda _: None)
    calls = []

    @ppyy.setup(section="Tools", label="cargo")
    def rust():
        calls.append("rust")

    @ppyy.setup(section="Tools")
    def python():
        calls.append("python")

    @ppyy.package_manager("cargo", need=["cargo"])
    def via_cargo(*args):
        calls.append("cargo")

    @ppyy.package_manager("uv", need=["python"])
    def via_uv(*args):
        calls.append("uv")

    package("tool", section="Apps", cargo=..., uv=...)
    state = tmp_path / "state.yaml"
    terminal.getch.side_effect = [curses.KEY_DOWN] * 4 + [
        curses.KEY_RIGHT,
        curses.KEY_RIGHT,
        10,
        curses.KEY_RIGHT,
        10,
    ]
    execute_interactively(state_path=state)
    assert calls == ["python", "uv"]
    assert ppyy._decisions.load(state) == {
        "Tools / cargo": "skip",
        "Tools / python": "run",
        "Apps / tool": "uv",
    }
    terminal.getch.side_effect = [curses.KEY_LEFT, 10, 27]
    execute_interactively(state_path=state)
    assert calls == ["python", "uv"]
    assert ppyy._decisions.load(state)["Apps / tool"] == "uv"
    assert "Error: Apps / tool requires python" in [
        c[0][2] for c in terminal.addstr.call_args_list
    ]


def test_satisfied_prerequisites_and_disabled_actions(terminal):
    calls = []

    @ppyy.setup(section="Tools", done_when=lambda: True)
    def installed():
        pytest.fail()

    @ppyy.setup(section="Tools", enabled=lambda: False, done_when=lambda: pytest.fail())
    def disabled():
        pytest.fail()

    @ppyy.setup(section="Tools", need=[installed])
    def tool():
        calls.append("tool")

    terminal.getch.side_effect = [curses.KEY_RIGHT, 10]
    execute_interactively()
    assert calls == ["tool"]


def test_numbered_reprompts_for_skipped_prerequisite(
    terminal, monkeypatch, tmp_path, capsys
):
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    state = tmp_path / "state.yaml"
    calls = []

    @ppyy.setup(section="Tools", action="install")
    def manager():
        calls.append("manager")

    @ppyy.setup(section="Tools", need=[manager])
    def tool():
        calls.append("tool")

    for answers in ([""], ["1", "2", ""], ["2", "y"]):
        monkeypatch.setattr("builtins.input", Mock(side_effect=answers))
        assert not calls
        execute_interactively(state_path=state)
    assert calls == ["manager", "tool"]
    assert "Error: tool requires manager" in capsys.readouterr().out
    assert ppyy._decisions.load(state)["Tools / manager"] == "install"


def test_optional_file_dependencies(terminal, tmp_path):

    ppyy.files.configure(root=tmp_path, home=tmp_path)
    source = tmp_path / "sample"
    source.write_text("sample")
    ppyy.files.directory("folder", section="Files")
    ppyy.files.copy_file(source, "folder/sub/file", section="Files")
    ppyy.files.link(source, "folder/sub/link", section="Files")
    terminal.getch.side_effect = [curses.KEY_RIGHT, 10]
    execute_interactively()
    assert (tmp_path / "folder/sub/link").samefile(source)
    assert (tmp_path / "folder/sub/file").read_text() == "sample"


def test_completion_after_review_skips_selected_branch(terminal, tmp_path):
    state = tmp_path / "state.yaml"
    ready = False

    def install():
        pytest.fail("the selected installer is no longer needed")

    @ppyy.setup("tool", section="Tools", done_when=lambda: ready, need_first=[install])
    def tool():
        pytest.fail("the task is already complete")

    def keys():
        nonlocal ready
        yield curses.KEY_RIGHT
        ready = True
        yield 10

    terminal.getch.side_effect = keys()
    execute_interactively(state_path=state)
    assert ppyy._decisions.load(state) == {"Tools / tool": ppyy._setup._key(install)}


def test_search_enter_closes_without_matches(terminal):
    terminal.getch.side_effect = [ord("/"), ord("q")]
    terminal.get_wch.side_effect = ["z", "\n"]
    assert not pick(terminal, lambda: [Row("tool")], Mock(), Mock())
    assert "Enter/Esc Close" in terminal.addstr.call_args_list[-3][0][2]


def test_search_jumps_to_nested_item_without_running(terminal):
    rows = [
        Row("Basic", ("off", "on"), header=True),
        Row("  hyperfine"),
        Row("  Extra", header=True),
        Row("    hyperfine", ("skip", "cargo")),
        Row("Other", header=True),
        Row("  hyperfine"),
    ]
    terminal.getmaxyx.return_value = (3, 80)
    terminal.getch.side_effect = [ord("/"), curses.KEY_RIGHT, ord("q")]
    terminal.get_wch.side_effect = list("HPF  ext bas\t")
    change = Mock()
    assert not pick(terminal, lambda: rows, change, Mock())
    change.assert_called_once_with(3, 1)
    lines = [call[0][2] for call in terminal.addstr.call_args_list]
    assert any(line.startswith("1/1") and "Esc Close  HPF  ext bas" in line for line in lines)
    assert lines[-2].split()[:2] == [">", "hyperfine"]


def test_search_switches_actions_and_keeps_match(terminal):
    selected = [0, 0, 0]

    def review():
        return [
            Row("done", status="✓"),
            Row("match one"),
            Row("match two", ("skip", "brew", "cargo"), selected[2]),
        ]

    terminal.getch.side_effect = [ord("."), ord("/"), ord("q")]
    terminal.get_wch.side_effect = [
        *"match", curses.KEY_RIGHT, curses.KEY_DOWN, curses.KEY_LEFT, curses.KEY_RIGHT,
        "x", curses.KEY_LEFT, "\x1b",
    ]
    change = Mock(side_effect=selected.__setitem__)
    save = Mock()
    assert not pick(terminal, review, change, save)
    assert [args for args, _ in change.call_args_list] == [(2, 2), (2, 0)]
    assert save.call_count == 2
    lines = [args[2] for args, _ in terminal.addstr.call_args_list]
    assert sum(line.startswith("2/2") and "Esc Close  match" in line for line in lines) == 3
    assert any(line.startswith("> match two") and "[cargo]" in line for line in lines)
    assert "[skip]" in lines[-2]


def test_search_refreshes_when_action_removes_match(terminal):
    review = Mock(
        side_effect=[[Row("first"), Row("task", ("skip", "run"))], [Row("first")]]
    )
    terminal.getch.side_effect = [ord("/"), ord("q")]
    terminal.get_wch.side_effect = ["t", "a", curses.KEY_RIGHT, "\b", "\b", "\x1b"]
    assert not pick(terminal, review, Mock(), Mock())
    lines = [args[2] for args, _ in terminal.addstr.call_args_list]
    assert any(line.startswith("No match") and "Esc Close  ta" in line for line in lines)
    assert lines[-2].startswith("> first")


@pytest.mark.parametrize("width", [9, 32, 80])
def test_footer_keeps_keys_bold_and_descriptions_normal(terminal, width):
    terminal.getmaxyx.return_value = (4, width)
    terminal.getch.side_effect = [ord("/"), ord("q")]
    terminal.get_wch.side_effect = ["a", "\x1b"]
    assert not pick(terminal, lambda: [Row("task")], Mock(), Mock())

    descriptions = []
    for method, args, _ in terminal.method_calls:
        if method == "addstr" and args[0] == 3:
            _, _, line, style = args
            assert style == curses.A_BOLD
            descriptions.append([])
        elif method == "chgat" and args[0] == 3 and args[3] == curses.A_NORMAL:
            _, start, size, _ = args
            assert start + size <= width - 1
            descriptions[-1].append(line[start : start + size])

    if width == 80:
        normal = ["Run", "Save", "Quit", "Hide done", "Find", "Move", "Set"]
        search = ["Next", "Prev", "Set", "Jump", "Close"]
    elif width == 32:
        normal = ["Run", "Save", "Quit"]
        search = ["Close"]
    else:
        normal = ["Ru"]
        search = []
    assert descriptions == [normal, search, search, normal]


def test_cursor_only_visible_in_search_field(terminal, monkeypatch):
    visibility = Mock()
    monkeypatch.setattr(curses, "curs_set", visibility)
    terminal.getch.side_effect = [ord("/"), ord("q")]
    terminal.get_wch.side_effect = ["a", "\x1b"]
    terminal.getyx.side_effect = [(9, 60), (9, 61)]
    assert not pick(terminal, lambda: [Row("abc")], Mock(), Mock())
    assert visibility.call_args_list == [call(0), call(1), call(1), call(0)]
    terminal.move.assert_any_call(9, 61)


@pytest.mark.parametrize("width", [80, 32, 10])
def test_search_input_after_menu(terminal, width):
    terminal.getmaxyx.return_value = (5, width)
    terminal.getch.side_effect = [ord("/"), ord("q")]
    terminal.get_wch.side_effect = [*"abcdefghij", "\x1b"]
    assert not pick(terminal, lambda: [Row("abcdefghij")], Mock(), Mock())
    footers = [args[2] for args, _ in terminal.addstr.call_args_list if args[0] == 4]
    fields = [args for args, _ in terminal.chgat.call_args_list if args[0] == 4 and args[3] == curses.A_REVERSE]
    assert len(fields) == 11
    for line, (_, start, size, style) in zip(footers[1:-1], fields):
        assert style == curses.A_REVERSE
        assert len(line) <= start + size == width - 1
        assert not start or line[:start].endswith("Esc Close  ")
    assert not footers[1][fields[0][1]:].strip()
    assert footers[-2][fields[-1][1]:].rstrip() == "abcdefghij"[-fields[-1][2]:]


def test_search_scrolls_wide_characters(terminal):
    terminal.getmaxyx.return_value = (5, 10)
    terminal.getch.side_effect = [ord("/"), ord("q")]
    terminal.get_wch.side_effect = [*"一二三四五", "\x1b"]
    assert not pick(terminal, lambda: [Row("item")], Mock(), Mock())
    assert terminal.addstr.call_args_list[-3][0][2] == "二三四五"


def test_search_colors_fuzzy_letters_until_exit(terminal, monkeypatch):
    monkeypatch.setattr(curses, "pair_content", lambda n: (7, 0))
    pair = Mock()
    monkeypatch.setattr(curses, "init_pair", pair)
    monkeypatch.setattr(curses, "color_pair", lambda n: 256)
    rows = [Row("  Syncthing update settings", status="")]
    terminal.getch.side_effect = [ord("/"), ord("q")]
    terminal.get_wch.side_effect = [*"chat", "\x1b"]
    assert not pick(terminal, lambda: rows, Mock(), Mock())
    pair.assert_any_call(1, curses.COLOR_CYAN, 0)
    draws = [args for args, _ in terminal.chgat.call_args_list if args[0] == 0]
    style = curses.A_REVERSE | curses.A_BOLD | 256
    assert sorted(draws[-5:-1]) == [(0, x, 1, style) for x in (7, 9, 17, 18)]
    assert draws[-1][-1] == curses.A_REVERSE


def test_dark_selection_keeps_search_and_status_colors(terminal, monkeypatch):
    monkeypatch.setattr(curses, "COLORS", 256, raising=False)
    monkeypatch.setattr(curses, "pair_content", lambda n: (7, 0))
    pair = Mock()
    monkeypatch.setattr(curses, "init_pair", pair)
    monkeypatch.setattr(curses, "color_pair", lambda n: n << 8)
    terminal.getch.side_effect = [ord("/"), ord("q")]
    terminal.get_wch.side_effect = ["u", "\x1b"]
    assert not pick(terminal, lambda: [Row("uv", status="✓")], Mock(), Mock())
    pair.assert_any_call(4, curses.COLOR_WHITE, 238)
    pair.assert_any_call(5, curses.COLOR_CYAN, 238)
    draws = [args for args, _ in terminal.chgat.call_args_list]
    assert draws.count((0, 0, 6, 4 << 8)) == 4
    assert draws.count((0, 6, 1, 2 << 8)) == 4
    assert (0, 2, 1, curses.A_BOLD | (5 << 8)) in draws


def test_search_preserves_picker_colors(terminal, monkeypatch):
    monkeypatch.setattr(curses, "pair_content", lambda n: (7, 0))
    pair = Mock()
    monkeypatch.setattr(curses, "init_pair", pair)
    monkeypatch.setattr(curses, "color_pair", lambda n: n << 8)
    rows = [
        Row("Trackpad", ("off", "on"), header=True),
        Row("  Built-in", status="✓"),
        Row("  Other", ("skip", "apply"), selected=1),
    ]
    terminal.getch.side_effect = [ord("/"), ord("q")]
    terminal.get_wch.side_effect = ["t", "\x1b"]
    assert not pick(terminal, lambda: rows, Mock(), Mock())
    assert pair.call_count == 3
    heading, _, _, menu = terminal.addstr.call_args_list[:4]
    assert heading[0][3] == menu[0][3] == curses.A_BOLD
    draws = [args for args, _ in terminal.chgat.call_args_list]
    for expected in [
        (0, 0, 14, curses.A_BOLD | curses.A_REVERSE),
        (0, 20, 5, 768),
        (1, 14, 1, 512),
        (2, 14, 1, 768),
        (2, 27, 7, 512),
    ]:
        assert draws.count(expected) == 4
    assert (0, 2, 1, curses.A_BOLD | curses.A_REVERSE | 256) in draws
    terminal.getmaxyx.return_value = (5, 6)
    terminal.getch.side_effect = [ord("q")]
    assert not pick(terminal, lambda: rows, Mock(), Mock())


def test_search_marks_best_match_and_section():
    rows = [Row("Tools", header=True), Row("  Straße chat", status="✓")]
    assert _matches(rows, "tool ss chat") == ([1], {0: {0, 1, 2, 3}, 1: {6, 9, 10, 11, 12}})
    assert _matches([Row("cat chat")], "chat") == ([0], {0: {4, 5, 6, 7}})
    assert _matches(rows, "missing") == ([], {})


def test_search_underlines_without_color_and_clips(terminal, monkeypatch):
    monkeypatch.setattr(curses, "pair_content", Mock(side_effect=curses.error))
    terminal.getmaxyx.return_value = (5, 32)
    terminal.getch.side_effect = [ord("/"), ord("q")]
    terminal.get_wch.side_effect = ["a", "\x1b"]
    rows = [Row("a"), Row("a"), Row("very long row with a")]
    assert not pick(terminal, lambda: rows, Mock(), Mock())
    marks = [args for args, _ in terminal.chgat.call_args_list if args[2] == 1]
    style = curses.A_BOLD | curses.A_UNDERLINE
    assert marks == [(0, 2, 1, style | curses.A_REVERSE), (1, 2, 1, style)]


def test_search_ranking_and_wraparound(terminal):
    rows = [Row(name) for name in ("forked", "lfd", "fdtool", "fd")]
    terminal.getch.side_effect = [ord("/"), ord("q")]
    terminal.get_wch.side_effect = [*list("fd"), curses.KEY_UP, curses.KEY_DOWN, "\t"]
    assert not pick(terminal, lambda: rows, Mock(), Mock())
    active = [
        call[0][2].split()[1]
        for call in terminal.addstr.call_args_list
        if call[0][2].startswith(">")
    ]
    assert active[-4:] == ["fd", "forked", "fd", "fd"]


@pytest.mark.parametrize("enter", ["\n", "\r", curses.KEY_ENTER])
def test_search_enter_closes_on_current_match(terminal, enter):
    rows = [Row(str(i)) for i in range(20)]
    rows[4] = Row("Tools", header=True)
    rows[5] = Row("  match one")
    rows[14] = Row("match two")
    terminal.getch.side_effect = [ord("/"), ord("q")]
    terminal.get_wch.side_effect = ["m", curses.KEY_DOWN, enter]
    assert not pick(terminal, lambda: rows, Mock(), Mock())
    active = [
        (call[0][0], call[0][2].split()[2])
        for call in terminal.addstr.call_args_list
        if call[0][2].startswith(">") and "match" in call[0][2]
    ]
    assert active == [(4, "one"), (4, "two"), (4, "two")]


@pytest.mark.parametrize("close", ["\x1b", "\n"])
def test_search_close_keeps_highlight_and_scroll_after_backspace(terminal, close):
    rows = [Row(name) for name in ("first", "second", "third", "sql")]
    terminal.getmaxyx.return_value = (3, 80)
    terminal.getch.side_effect = [ord("/"), ord("q")]
    terminal.get_wch.side_effect = [
        curses.KEY_RESIZE,
        *"sqlx",
        "\t",
        curses.KEY_DOWN,
        curses.KEY_BACKSPACE,
        close,
    ]
    save = Mock()
    assert not pick(terminal, lambda: rows, Mock(), save)
    save.assert_not_called()
    lines = [call[0][2] for call in terminal.addstr.call_args_list]
    assert any(line.startswith("No match") and "Esc Close  sqlx" in line for line in lines)
    assert lines[-4].startswith("1/1") and "Esc Close  sql" in lines[-4]
    assert lines[-2].startswith("> sql")
    assert lines[-3:-1] == lines[-6:-4]


def test_grouped_actions_switch_prerequisites_and_resume(terminal, tmp_path):
    calls = []
    state = tmp_path / "state.yaml"

    @ppyy.setup("cargo", section="Tools", action="install")
    def cargo():
        calls.append("cargo")

    @ppyy.setup("brew", section="Tools", action="install")
    def brew():
        calls.append("brew")

    @ppyy.setup("hyperfine", section="Tools", action="cargo", need=[cargo])
    def via_cargo():
        calls.append("via cargo")

    @ppyy.setup("hyperfine", section="Tools", action="brew", need=[brew])
    def via_brew():
        calls.append("via brew")

    @ppyy.setup("hyperfine", section="Tools", action="apt", enabled=lambda: False)
    def via_apt():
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
    assert lines[-3][0:4] == ["brew", "?", "[skip]", "install"]
    assert lines[-2] == [">", "hyperfine", "?", "skip", "cargo", "[brew]"]
    assert ppyy._decisions.load(state) == {
        "Tools / cargo": "skip",
        "Tools / brew": "skip",
        "Tools / hyperfine": "brew",
    }
    terminal.getch.side_effect = [10, curses.KEY_RIGHT, 10]
    execute_interactively(state_path=state)
    assert calls == ["brew", "via brew"]
    ppyy.execute(via_cargo)
    assert calls[-2:] == ["cargo", "via cargo"]


def test_grouped_action_completion_and_disabled_paths(terminal):
    calls = []

    @ppyy.setup(
        "app",
        section="Tools",
        action="disabled",
        disabled=lambda: True,
        done_when=lambda: pytest.fail(),
    )
    def disabled():
        pytest.fail()

    @ppyy.setup("app", section="Tools", action="local", done_when=lambda: done)
    def local():
        calls.append("local")

    @ppyy.setup("app", section="Tools", action="unavailable", need=[None])
    def unavailable():
        pytest.fail()

    terminal.getch.side_effect = [curses.KEY_RIGHT, 10, 10]
    done = False
    execute_interactively()
    done = True
    execute_interactively()
    assert calls == ["local"]
    lines = [call[0][2].split() for call in terminal.addstr.call_args_list]
    assert lines[1] == ["app", "[skip]", "local"]
    assert lines[-2] == ["app", "✓"]


def test_grouped_action_as_prerequisite(terminal):
    calls = []

    def prepare():
        calls.append("prepare")

    @ppyy.setup("tool", section="Tools", action="first", need=[prepare])
    def first():
        pytest.fail()

    @ppyy.setup(
        "tool", section="Tools", action="second", done_when=lambda: "prepare" in calls
    )
    def second():
        pytest.fail()

    @ppyy.setup("app", section="Tools", need=[second])
    def app():
        calls.append("app")

    terminal.getch.side_effect = [
        curses.KEY_DOWN,
        curses.KEY_DOWN,
        curses.KEY_RIGHT,
        10,
        curses.KEY_RIGHT,
        10,
    ]
    execute_interactively()
    assert calls == ["prepare", "app"]


def test_section_helpers_share_picker_paths_and_requirements(
    terminal, tmp_path, monkeypatch
):
    from ppyy.packages import package

    monkeypatch.setattr("shutil.which", lambda name: None)
    ppyy.files.configure(root=tmp_path, home=tmp_path)

    @ppyy.package_manager("cargo", need=["cargo"])
    def cargo_manager(*args):
        pytest.fail()

    @ppyy.setup_section("Tools")
    def tools():
        @ppyy.setup("cargo")
        def cargo():
            pytest.fail()

        @ppyy.setup_section("CLI")
        def cli():
            package("fd", cargo="fd-find")
            ppyy.files.link("source", ".config/link")
            ppyy.item("extra", install=lambda: pytest.fail())

    state = tmp_path / "state.yaml"
    terminal.getch.side_effect = [curses.KEY_DOWN] * 3 + [curses.KEY_RIGHT, 27]
    execute_interactively(state_path=state)
    assert ppyy._decisions.load(state) == {
        "Tools / cargo": "skip",
        "Tools/CLI / fd": "cargo",
        "Tools/CLI / .config": "skip",
        "Tools/CLI / .config/link": "skip",
        "Tools/CLI / extra": "skip",
    }


@pytest.mark.parametrize("choice", ["new", "old", "custom", "symlink"])
def test_copy_requires_link_choice_or_existing_config(terminal, tmp_path, choice):
    ppyy.files.configure(root=tmp_path, home=tmp_path)
    state = tmp_path / "state.yaml"
    shared = tmp_path / "shared"
    for name in ("new", "old", "local", "sample"):
        (tmp_path / name).write_text(name)
    if choice == "custom":
        shared.write_text("local")
    elif choice == "symlink":
        shared.symlink_to(tmp_path / "local")
    base = ppyy.files.link("local", "base", section="Tools")
    link = ppyy.files.link(
        dst="shared", choices={"new": "new", "old": "old"}, section="Tools", need=[base]
    )
    ppyy.files.copy_file("sample", "config", section="Tools", need=[link])
    choices = {"Tools / config": "copy"}
    if choice in ("new", "old"):
        choices.update({"Tools / base": "link", "Tools / shared": choice})
    ppyy._decisions.save(state, choices)
    terminal.getch.side_effect = [10]
    execute_interactively(state_path=state)
    assert (tmp_path / "config").read_text() == "sample"
    assert not (tmp_path / "shared.bak").exists()
    if choice in ("new", "old"):
        assert (tmp_path / "base").is_symlink()
        assert shared.samefile(tmp_path / choice)
    else:
        assert shared.read_text() == "local"
        assert not (tmp_path / "base").exists()


@pytest.mark.parametrize("existing", ["missing", "custom", "symlink"])
def test_sample_dependency_requires_explicit_initial_copy(terminal, tmp_path, existing):
    ppyy.files.configure(root=tmp_path, home=tmp_path)
    state = tmp_path / "state.yaml"
    (tmp_path / "sample").write_text("sample")
    target = tmp_path / "config"
    if existing == "symlink":
        target.symlink_to(tmp_path / "local")
    if existing != "missing":
        target.write_text("custom")
    config = ppyy.files.copy_file("sample", "config", section="Tools")
    seen = []

    @ppyy.setup("tool", section="Tools", need=[config])
    def tool():
        seen.append(target.read_text())

    ppyy._decisions.save(state, {"Tools / tool": "run"})
    if existing == "missing":
        terminal.getch.side_effect = [10, 27]
        execute_interactively(state_path=state)
        assert not seen and not target.exists()
        assert "Error: tool requires config" in [
            c[0][2] for c in terminal.addstr.call_args_list
        ]
        terminal.getch.side_effect = [10, curses.KEY_RIGHT, 10]
    else:
        terminal.getch.side_effect = [10]
    execute_interactively(state_path=state)
    assert seen == ["sample" if existing == "missing" else "custom"]
    choices = ppyy._decisions.load(state)
    if existing == "missing":
        assert choices["Tools / config"] == "copy"
    elif existing == "custom":
        assert choices["Tools / config"] == "skip"
    else:
        assert target.is_symlink()


def test_copy_planning_reads_each_file_once(terminal, tmp_path, monkeypatch):
    ppyy.files.configure(root=tmp_path, home=tmp_path)
    choices = {"minimal": "small", "full": "large"}
    paths = [tmp_path / name for name in ("config", "small", "large")]
    for path in paths:
        path.write_text(path.name)
    ppyy.files.copy_file(dst="config", section="Files", choices=choices)

    reads = []
    read_bytes = type(tmp_path).read_bytes

    def track(path):
        reads.append(path)
        return read_bytes(path)

    monkeypatch.setattr(type(tmp_path), "read_bytes", track)
    terminal.getch.side_effect = [27]
    execute_interactively()
    assert reads == paths


def test_named_sample_choices_and_one_time_backup(terminal, tmp_path):
    ppyy.files.configure(root=tmp_path, home=tmp_path)
    state = tmp_path / "state.yaml"
    target = tmp_path / "config"
    choices = {"minimal": "small", "full": "large"}
    for name, path in choices.items():
        (tmp_path / path).write_text(name)

    ppyy.files.copy_file(dst="config", section="Files", choices=choices)
    ppyy._decisions.save(state, {"Files / config": "full"})
    terminal.getch.side_effect = [10]
    execute_interactively(state_path=state)
    assert target.read_text() == "full"

    target.write_text("local")
    ppyy._setup._setups.clear()
    ppyy.files.copy_file(dst="config", section="Files", choices=choices)
    conflict = "Files / config"
    ppyy._decisions.save(state, {conflict: "backup_minimal"})
    terminal.getch.side_effect = [10]
    execute_interactively(state_path=state)
    assert target.read_text() == "minimal"
    assert (tmp_path / "config.bak").read_text() == "local"
    assert ppyy._decisions.load(state)[conflict] == "skip"


@pytest.mark.parametrize("choice", ["append", "replace"])
def test_file_conflicts_are_one_time_choices(terminal, tmp_path, choice):
    files = ppyy.files
    files.configure(root=tmp_path, home=tmp_path)
    state = tmp_path / "state.yaml"
    target = tmp_path / "config"
    target.write_text("local\n")
    (tmp_path / "sample").write_text("sample\n")
    files.copy_file("sample", "config", section="Files")
    ppyy._decisions.save(state, {"Files / config": choice})
    terminal.getch.side_effect = [10]
    execute_interactively(state_path=state)
    expected = "local\nsample\n" if choice == "append" else "sample\n"
    assert target.read_text() == expected
    assert ppyy._decisions.load(state) == {"Files / config": "skip"}
    if choice == "replace":
        target.write_text("later edits\n")
    before = target.read_text()
    ppyy._setup._setups.clear()
    files.copy_file("sample", "config", section="Files")
    terminal.getch.side_effect = [10]
    execute_interactively(state_path=state)
    assert target.read_text() == before


@pytest.mark.parametrize("removed", ["diff", "edit"])
@pytest.mark.parametrize("symlink", [False, True])
def test_vimdiff_conflict_opens_sample_and_target_once(
    terminal, tmp_path, monkeypatch, removed, symlink
):
    ppyy.files.configure(root=tmp_path, home=tmp_path)
    source = tmp_path / "sample"
    target = tmp_path / "config"
    source.write_text("sample")
    if symlink:
        linked = tmp_path / "linked"
        linked.write_text("local")
        target.symlink_to(linked)
    else:
        target.write_text("local")
    ppyy.files.copy_file("sample", "config", section="Files")
    state = tmp_path / "state.yaml"
    ppyy._decisions.save(state, {"Files / config": removed})
    run = Mock()
    monkeypatch.setattr("subprocess.run", run)
    terminal.getch.side_effect = [10]
    execute_interactively(state_path=state)
    run.assert_not_called()
    assert ppyy._decisions.load(state) == {"Files / config": "skip"}
    assert target.read_text() == "local"
    terminal.getch.side_effect = [curses.KEY_RIGHT, 10]
    execute_interactively(state_path=state)
    run.assert_called_once_with(("vimdiff", source, target), check=True)
    assert ppyy._decisions.load(state) == {"Files / config": "skip"}


def test_named_link_backup_runs_once(terminal, tmp_path):
    ppyy.files.configure(root=tmp_path, home=tmp_path)
    target = tmp_path / "config"
    target.write_text("local")
    choices = {"minimal": "small", "full": "large"}
    for path in choices.values():
        (tmp_path / path).touch()
    ppyy.files.link(dst="config", section="Files", choices=choices)
    state = tmp_path / "state.yaml"
    ppyy._decisions.save(state, {"Files / config": "backup_minimal"})
    terminal.getch.side_effect = [10]
    execute_interactively(state_path=state)
    assert target.samefile(tmp_path / "small")
    assert (tmp_path / "config.bak").read_text() == "local"
    assert ppyy._decisions.load(state) == {"Files / config": "skip"}


def test_consumed_choice_saved_before_later_failure(terminal, tmp_path):
    files = ppyy.files
    files.configure(root=tmp_path, home=tmp_path)
    state = tmp_path / "state.yaml"
    (tmp_path / "source").write_text("sample")
    (tmp_path / "config").write_text("local")
    files.link("source", "config", section="Files")

    @ppyy.setup("next", section="Files")
    def fail():
        raise KeyboardInterrupt

    ppyy._decisions.save(
        state, {"Files / config": "backup_and_link", "Files / next": "run"}
    )
    terminal.getch.side_effect = [10]
    with pytest.raises(KeyboardInterrupt):
        execute_interactively(state_path=state)
    assert (tmp_path / "config.bak").read_text() == "local"
    assert ppyy._decisions.load(state) == {
        "Files / config": "skip",
        "Files / next": "run",
    }


def test_failed_file_choice_can_be_retried(terminal, tmp_path):
    files = ppyy.files
    files.configure(root=tmp_path, home=tmp_path)
    state = tmp_path / "state.yaml"
    (tmp_path / "source").touch()
    (tmp_path / "config").touch()
    (tmp_path / "config.bak").touch()
    files.link("source", "config", section="Files")
    ppyy._decisions.save(state, {"Files / config": "backup_and_link"})
    terminal.getch.side_effect = [10]
    with pytest.raises(FileExistsError):
        execute_interactively(state_path=state)
    assert ppyy._decisions.load(state)["Files / config"] == "backup_and_link"


def test_file_rows_with_same_label_have_independent_choices(
    terminal, tmp_path, monkeypatch
):
    files = ppyy.files
    files.configure(root=tmp_path, home=tmp_path)
    monkeypatch.setattr("platform.release", lambda: "microsoft")
    state = tmp_path / "state.yaml"
    for folder in ("first", "second"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "config").write_text("marker\n")
        files.patch_if_exists(
            folder + "/config", section="Files", marker="marker", text="new"
        )
        files.windows_link("missing", folder, section="Files")
    ppyy._decisions.save(state, {"Files / first/config": "patch"})
    terminal.getch.side_effect = [10]
    execute_interactively(state_path=state)
    assert (tmp_path / "first/config").read_text() == "marker\nnew\n"
    assert (tmp_path / "second/config").read_text() == "marker\n"
    assert ppyy._decisions.load(state) == {
        "Files / first/config": "skip",
        "Files / second/config": "skip",
        "Files / Windows symlink first": "skip",
        "Files / Windows symlink second": "skip",
    }
    (tmp_path / "first/config").write_text("marker\n")
    terminal.getch.side_effect = [10]
    execute_interactively(state_path=state)
    assert (tmp_path / "first/config").read_text() == "marker\n"


@pytest.mark.parametrize(
    "created,answer,expected",
    [
        ("sample", None, "sample"),
        ("custom", "1", "custom"),
        ("custom", "3", "sample"),
        ("custom", "4", "customsample"),
        ("custom", "", "custom"),
    ],
)
def test_copy_rechecks_after_prerequisite(
    terminal, tmp_path, monkeypatch, capsys, created, answer, expected
):
    ppyy.files.configure(root=tmp_path, home=tmp_path)
    state = tmp_path / "state.yaml"
    target = tmp_path / "config"
    (tmp_path / "sample").write_text("sample")
    calls = []

    @ppyy.setup("prepare", section="Tools")
    def prepare():
        target.write_text(created)

    ppyy.files.copy_file("sample", "config", section="Tools", need=[prepare])

    @ppyy.setup("later", section="Tools")
    def later():
        calls.append("later")

    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    prompt = Mock(side_effect=[answer])
    monkeypatch.setattr("builtins.input", prompt)
    terminal.getch.side_effect = [curses.KEY_RIGHT, 10]
    execute_interactively(state_path=state)
    assert target.read_text() == expected
    assert calls == ([] if answer == "" else ["later"])
    if answer is None:
        prompt.assert_not_called()
    else:
        prompt.assert_called_once()
        output = capsys.readouterr().out
        assert "Tools / config → copy is no longer available" in output
        assert "1. skip\n2. vimdiff\n3. replace\n4. append" in output
        assert ppyy._decisions.load(state)["Tools / config"] == (
            "skip" if answer else "copy"
        )


def test_conflict_rechecked_while_choosing(terminal, tmp_path, monkeypatch):
    ppyy.files.configure(root=tmp_path, home=tmp_path)
    target = tmp_path / "config"
    source = tmp_path / "sample"
    source.write_text("sample")

    @ppyy.setup("prepare", section="Tools")
    def prepare():
        target.write_text("custom")

    ppyy.files.copy_file("sample", "config", section="Tools", need=[prepare])

    def answer(prompt):
        target.write_text("sample")
        return "4"

    monkeypatch.setattr("builtins.input", answer)
    terminal.getch.side_effect = [curses.KEY_RIGHT, 10]
    execute_interactively()
    assert target.read_text() == "sample"


def test_conflict_never_follows_new_symlink(terminal, tmp_path, monkeypatch, capsys):
    ppyy.files.configure(root=tmp_path, home=tmp_path)
    target = tmp_path / "config"
    target.write_text("custom")
    source = tmp_path / "sample"
    source.write_text("sample")
    linked = tmp_path / "linked"
    linked.write_text("protected")

    @ppyy.setup("prepare", section="Tools")
    def prepare():
        target.unlink()
        target.symlink_to(linked)

    ppyy.files.copy_file("sample", "config", section="Tools")
    state = tmp_path / "state.yaml"
    ppyy._decisions.save(state, {"Tools / prepare": "run", "Tools / config": "replace"})
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", Mock(side_effect=["1"]))
    terminal.getch.side_effect = [10]
    execute_interactively(state_path=state)
    assert linked.read_text() == "protected"
    assert capsys.readouterr().out.endswith("1. skip\n")


def test_changed_action_avoids_obsolete_prerequisites(terminal, monkeypatch):
    enabled = True
    calls = []

    @ppyy.setup("prepare", section="Tools")
    def prepare():
        nonlocal enabled
        enabled = False

    @ppyy.setup(
        "tool",
        section="Tools",
        action="old",
        enabled=lambda: enabled,
        need=[lambda: pytest.fail("obsolete prerequisite")],
    )
    def old():
        pytest.fail()

    @ppyy.setup("tool", section="Tools", action="new", disabled=lambda: enabled)
    def new():
        calls.append("new")

    monkeypatch.setattr("builtins.input", Mock(side_effect=["2"]))
    terminal.getch.side_effect = [curses.KEY_RIGHT, 10]
    execute_interactively()
    assert calls == ["new"]
