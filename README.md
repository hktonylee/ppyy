# ppyy

Build an interactive Unix installer in Python. Define tasks, choose which
ones to run, and let ppyy check for missing prerequisites. Shared steps run
once. Completion checks let you rerun an installer safely.

## Install

Requires Python 3.6+ on Unix. From a checkout, run

```sh
python -m pip install .
```

## Try it

Save this as `install.py` and run `python install.py`. Both actions only
print messages, so you can try the picker without installing anything.

```python
import ppyy as pp


@pp.setup_section("Tools")
def tools():
    @pp.setup("uv", action="install")
    def install_uv():
        print("Install uv")

    @pp.setup("IPython", action="uv", need=[install_uv])
    def install_ipython():
        print("Install IPython with uv")

    return install_ipython


if __name__ == "__main__":
    pp.execute_interactively()
```

Select **install** for **uv** and **uv** for **IPython** with ↑/↓ and →.
Press **Enter** to run both steps in order. If you leave a required row
on **skip**, the picker highlights it and explains which task needs it.

```text
  Tools       off   [on]
    uv        skip  [install]
>   IPython   skip  [uv]
```

Use **/** to search, **s** to save choices, or **q** to quit.

`@pp.setup_section` calls `tools()` immediately to register both tasks, even
if the section is disabled. Keep installation work inside the `@pp.setup`
functions. The name `tools` then refers to the returned `install_ipython` task.
To run it and its prerequisite without prompts, replace `pp.execute_interactively()` with `pp.execute(tools)`.

## Build your installer

- Pass `done_when=pp.checks.command_exists("uv")` to skip installation when
  `uv` is already on `PATH`.
- Use `pp.commands.run("uv", "tool", "install", "ipython")` inside a task to run a
  command. Use `pp.commands.command(...)` to defer it until selected.
- Give multiple tasks the same section and label with different `action`
  names to offer alternatives on one row.

See the [installer guide](https://github.com/hktonylee/ppyy/blob/master/docs/guide.md)
for package managers, file conflicts, nested sections, platform checks,
and saved choices.

## Development

```sh
python -m pip install -e '.[dev]'
python -m pytest --cov=ppyy --cov-branch --cov-fail-under=100
```
