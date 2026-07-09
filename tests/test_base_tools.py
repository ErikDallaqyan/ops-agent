from unittest.mock import patch

from app.tools.base import search_browser


class TestSearchBrowser:
    def test_darwin_open_success_returns_ok(self):
        with (
            patch("sys.platform", "darwin"),
            patch("app.tools.base.subprocess.run") as mock_run,
        ):
            mock_run.return_value.returncode = 0
            result = search_browser("hello world")
        assert result == "Searched for hello world"

    def test_darwin_open_failure_returns_error(self):
        with (
            patch("sys.platform", "darwin"),
            patch("app.tools.base.subprocess.run") as mock_run,
        ):
            mock_run.return_value.returncode = 1
            result = search_browser("hello world")
        assert result.startswith("Error:")

    def test_darwin_open_exception_returns_error(self):
        with (
            patch("sys.platform", "darwin"),
            patch("app.tools.base.subprocess.run", side_effect=Exception("timeout")),
        ):
            result = search_browser("hello world")
        assert result.startswith("Error:")

    def test_linux_xdg_open_success_returns_ok(self):
        with (
            patch("sys.platform", "linux"),
            patch("app.tools.base.shutil.which", return_value="/usr/bin/xdg-open"),
            patch("app.tools.base.subprocess.run") as mock_run,
        ):
            mock_run.return_value.returncode = 0
            result = search_browser("hello world")
        assert result == "Searched for hello world"

    def test_linux_xdg_failure_falls_to_browser(self):
        with (
            patch("sys.platform", "linux"),
            patch("app.tools.base.shutil.which", side_effect=lambda x: "/usr/bin/xdg-open" if x == "xdg-open" else "/usr/bin/firefox"),
            patch("app.tools.base.subprocess.run") as mock_run,
        ):
            mock_run.return_value.returncode = 1
            result = search_browser("hello")
        assert result.startswith("Error:")

    def test_linux_all_fail_returns_error(self):
        with (
            patch("sys.platform", "linux"),
            patch("app.tools.base.shutil.which", return_value=None),
            patch("app.tools.base.subprocess.run", side_effect=Exception("no browser")),
        ):
            result = search_browser("hello")
        assert result.startswith("Error:")
