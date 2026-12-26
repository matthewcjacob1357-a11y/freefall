"""GUI launches must see ~/.local/bin, Homebrew and /usr/local/bin."""

from pathlib import Path

from freefall.providers import chatgpt


def test_gui_path_prepends_user_and_homebrew_bins():
    env = chatgpt.with_gui_path({"PATH": "/usr/bin:/bin", "HOME": "/Users/me"}, Path("/Users/me"))
    assert env["PATH"].startswith("/Users/me/.local/bin:/opt/homebrew/bin:/usr/local/bin:")
    assert env["PATH"].endswith("/usr/bin:/bin")


def test_empty_path_stays_empty_for_tests():
    env = chatgpt.with_gui_path({"PATH": "", "HOME": "/Users/me"}, Path("/Users/me"))
    assert env["PATH"] == ""
