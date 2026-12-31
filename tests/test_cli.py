import sys

import pytest

from clean_air import cli


def test_main_without_arguments_prints_usage_like_the_console_script(monkeypatch):
    # The installed `clean-air` script calls main() with no arguments.
    monkeypatch.setattr(sys, "argv", ["clean-air"])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert "Usage" in str(exc.value)
