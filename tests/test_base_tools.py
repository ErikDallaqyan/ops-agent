from pathlib import Path
from unittest.mock import MagicMock, PropertyMock, patch

from app.tools.base import search_browser, open_app, _find_app_on_macos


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


class TestFindAppOnMacos:
    def test_exact_match(self):
        with (
            patch("pathlib.Path.is_dir", return_value=True),
            patch("pathlib.Path.iterdir") as mock_iter,
        ):
            mock_app = MagicMock(spec=Path)
            mock_app.suffix = ".app"
            type(mock_app).stem = PropertyMock(return_value="Google Chrome")
            mock_iter.return_value = [mock_app]
            result = _find_app_on_macos("google chrome")
        assert result == "Google Chrome"

    def test_partial_name_match(self):
        with (
            patch("pathlib.Path.is_dir", return_value=True),
            patch("pathlib.Path.iterdir") as mock_iter,
        ):
            mock_app = MagicMock(spec=Path)
            mock_app.suffix = ".app"
            type(mock_app).stem = PropertyMock(return_value="Google Chrome")
            mock_iter.return_value = [mock_app]
            result = _find_app_on_macos("chrome")
        assert result == "Google Chrome"

    def test_reverse_partial_match(self):
        with (
            patch("pathlib.Path.is_dir", return_value=True),
            patch("pathlib.Path.iterdir") as mock_iter,
        ):
            mock_app = MagicMock(spec=Path)
            mock_app.suffix = ".app"
            type(mock_app).stem = PropertyMock(return_value="Docker")
            mock_iter.return_value = [mock_app]
            result = _find_app_on_macos("docker desktop")
        assert result == "Docker"

    def test_no_match_returns_none(self):
        with (
            patch("pathlib.Path.is_dir", return_value=True),
            patch("pathlib.Path.iterdir") as mock_iter,
        ):
            mock_app = MagicMock(spec=Path)
            mock_app.suffix = ".app"
            type(mock_app).stem = PropertyMock(return_value="Google Chrome")
            mock_iter.return_value = [mock_app]
            result = _find_app_on_macos("firefox")
        assert result is None

    def test_empty_name_returns_none(self):
        assert _find_app_on_macos("") is None
        assert _find_app_on_macos("  ") is None

    def test_prefers_shorter_match(self):
        with (
            patch("pathlib.Path.is_dir", return_value=True),
            patch("pathlib.Path.iterdir") as mock_iter,
        ):
            mock1 = MagicMock(spec=Path)
            mock1.suffix = ".app"
            type(mock1).stem = PropertyMock(return_value="Docker Desktop")
            mock2 = MagicMock(spec=Path)
            mock2.suffix = ".app"
            type(mock2).stem = PropertyMock(return_value="Docker")
            mock_iter.return_value = [mock1, mock2]
            result = _find_app_on_macos("dock")
        assert result == "Docker"


class TestOpenApp:
    def test_darwin_exact_name_success(self):
        with (
            patch("sys.platform", "darwin"),
            patch("app.tools.base.subprocess.run") as mock_run,
        ):
            mock_run.return_value.returncode = 0
            result = open_app("Google Chrome")
        assert result == "Opened Google Chrome"

    def test_darwin_partial_name_falls_back(self):
        with (
            patch("sys.platform", "darwin"),
            patch("app.tools.base.subprocess.run") as mock_run,
            patch("app.tools.base._find_app_on_macos", return_value="Google Chrome"),
        ):
            # First call (direct open) fails, second call (found name) succeeds
            mock_run.side_effect = [
                MagicMock(returncode=1),  # open -a chrome fails
                MagicMock(returncode=0),  # open -a "Google Chrome" succeeds
            ]
            result = open_app("chrome")
        assert result == "Opened Google Chrome"

    def test_darwin_not_found_returns_error(self):
        with (
            patch("sys.platform", "darwin"),
            patch("app.tools.base.subprocess.run") as mock_run,
            patch("app.tools.base._find_app_on_macos", return_value=None),
            patch("app.tools.base.find_desktop_exec", return_value=None),
            patch("app.tools.base.shutil.which", return_value=None),
        ):
            mock_run.return_value.returncode = 1
            result = open_app("nonexistent_app_xyz")
        assert result.startswith("Error:")
        assert "nonexistent_app_xyz" in result
