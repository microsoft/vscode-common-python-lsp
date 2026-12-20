# Copyright (c) Microsoft Corporation. All rights reserved.
# Licensed under the MIT License.
"""Tests for vscode_common_python_lsp.server."""

from __future__ import annotations

import importlib.metadata
import os
import pathlib
import sys
import unittest
from unittest.mock import MagicMock, patch

import lsprotocol.types as lsp
import pytest
from pygls import uris
from pygls.workspace import TextDocument

from vscode_common_python_lsp.notebook import SyntheticDocument
from vscode_common_python_lsp.server import ToolServer, ToolServerConfig

from .settings_fixtures import load_settings_fixture

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

BASIC_CONFIG = ToolServerConfig(
    tool_module="testtool",
    tool_display="Test Tool",
    tool_args=["--default-arg"],
    runner_script="/path/to/runner.py",
)


def _make_server(config: ToolServerConfig | None = None) -> ToolServer:
    """Create a ToolServer with a mock LanguageServer."""
    mock_lsp = MagicMock()
    return ToolServer(config or BASIC_CONFIG, server=mock_lsp)


def _make_document(path: str = "/workspace/src/main.py") -> MagicMock:
    doc = MagicMock()
    doc.path = path
    doc.source = "print('hello')"
    return doc


# ---------------------------------------------------------------------------
# ToolServerConfig
# ---------------------------------------------------------------------------


class TestToolServerConfig:
    def test_defaults(self):
        cfg = ToolServerConfig(tool_module="mod", tool_display="Mod")
        assert cfg.tool_args == []
        assert cfg.min_version == ""
        assert cfg.runner_script == ""
        assert cfg.resolve_symlinks is False
        assert cfg.default_notification_level == "off"
        assert cfg.default_settings == {}

    def test_custom_settings(self):
        cfg = ToolServerConfig(
            tool_module="flake8",
            tool_display="Flake8",
            default_settings={"severity": {"E": "Error"}, "enabled": True},
        )
        assert cfg.default_settings["severity"] == {"E": "Error"}


# ---------------------------------------------------------------------------
# Settings management
# ---------------------------------------------------------------------------


class TestGetGlobalDefaults:
    def test_base_keys_present(self):
        ts = _make_server()
        defaults = ts.get_global_defaults()
        assert "path" in defaults
        assert "interpreter" in defaults
        assert "args" in defaults
        assert "importStrategy" in defaults
        assert "showNotifications" in defaults

    def test_interpreter_defaults_to_sys_executable(self):
        ts = _make_server()
        defaults = ts.get_global_defaults()
        assert defaults["interpreter"] == [sys.executable]

    def test_global_settings_override_base(self):
        ts = _make_server()
        ts.global_settings["path"] = ["/usr/bin/tool"]
        defaults = ts.get_global_defaults()
        assert defaults["path"] == ["/usr/bin/tool"]

    def test_tool_specific_defaults_merged(self):
        cfg = ToolServerConfig(
            tool_module="flake8",
            tool_display="Flake8",
            default_settings={"enabled": True, "severity": {"E": "Error"}},
        )
        ts = _make_server(cfg)
        defaults = ts.get_global_defaults()
        assert defaults["enabled"] is True
        assert defaults["severity"] == {"E": "Error"}

    def test_global_settings_override_tool_defaults(self):
        cfg = ToolServerConfig(
            tool_module="flake8",
            tool_display="Flake8",
            default_settings={"enabled": True},
        )
        ts = _make_server(cfg)
        ts.global_settings["enabled"] = False
        defaults = ts.get_global_defaults()
        assert defaults["enabled"] is False

    def test_notification_level_from_config(self):
        cfg = ToolServerConfig(
            tool_module="flake8",
            tool_display="Flake8",
            default_notification_level="onError",
        )
        ts = _make_server(cfg)
        defaults = ts.get_global_defaults()
        assert defaults["showNotifications"] == "onError"

    def test_nested_dict_default_preserved(self):
        cfg = ToolServerConfig(
            tool_module="flake8",
            tool_display="Flake8",
            default_settings={"severity": {"E": "Error", "W": "Warning"}},
        )
        ts = _make_server(cfg)
        defaults = ts.get_global_defaults()
        assert defaults["severity"]["E"] == "Error"
        assert defaults["severity"]["W"] == "Warning"

    def test_global_overrides_nested_dict(self):
        cfg = ToolServerConfig(
            tool_module="flake8",
            tool_display="Flake8",
            default_settings={"severity": {"E": "Error"}},
        )
        ts = _make_server(cfg)
        ts.global_settings["severity"] = {"E": "Warning"}
        defaults = ts.get_global_defaults()
        assert defaults["severity"]["E"] == "Warning"


class TestUpdateWorkspaceSettings:
    @patch("vscode_common_python_lsp.server.uris")
    def test_empty_settings_uses_cwd(self, mock_uris):
        mock_uris.from_fs_path.return_value = "file:///cwd"
        ts = _make_server()
        ts.update_workspace_settings(None)

        assert len(ts.workspace_settings) == 1
        settings = list(ts.workspace_settings.values())[0]
        assert "cwd" in settings
        assert "workspaceFS" in settings
        assert "interpreter" in settings

    @patch("vscode_common_python_lsp.server.uris")
    def test_multiple_workspaces(self, mock_uris):
        mock_uris.to_fs_path.side_effect = lambda u: u.replace("file://", "")
        ts = _make_server()
        ts.update_workspace_settings(
            [
                {"workspace": "file:///ws1", "args": []},
                {"workspace": "file:///ws2", "args": ["--strict"]},
            ]
        )
        assert len(ts.workspace_settings) == 2

    @patch("vscode_common_python_lsp.server.uris")
    def test_empty_list_treated_as_none(self, mock_uris):
        mock_uris.from_fs_path.return_value = "file:///cwd"
        ts = _make_server()
        ts.update_workspace_settings([])
        assert len(ts.workspace_settings) == 1

    @patch("vscode_common_python_lsp.server.uris")
    def test_workspace_settings_include_original_keys(self, mock_uris):
        mock_uris.to_fs_path.side_effect = lambda u: u.replace("file://", "")
        ts = _make_server()
        ts.update_workspace_settings(
            [{"workspace": "file:///ws1", "args": ["--check"], "enabled": True}]
        )
        settings = list(ts.workspace_settings.values())[0]
        assert settings["args"] == ["--check"]
        assert settings["enabled"] is True

    @patch("vscode_common_python_lsp.server.uris")
    def test_multi_workspace_settings_include_defaults(self, mock_uris):
        mock_uris.to_fs_path.side_effect = lambda u: u.replace("file://", "")
        ts = _make_server()
        ts.update_workspace_settings(
            [{"workspace": "file:///ws1"}, {"workspace": "file:///ws2"}]
        )
        for ws_settings in ts.workspace_settings.values():
            assert "interpreter" in ws_settings
            assert "path" in ws_settings
            assert "args" in ws_settings
            assert "importStrategy" in ws_settings

    @patch("vscode_common_python_lsp.server.uris")
    def test_workspace_without_filesystem_path_is_skipped(self, mock_uris):
        mock_uris.to_fs_path.side_effect = lambda u: (
            "/local-workspace" if u == "file:///local-workspace" else None
        )
        ts = _make_server()
        ts.update_workspace_settings(
            [
                {"workspace": "file:///local-workspace", "args": []},
                {"workspace": "pico:", "args": []},
            ]
        )

        assert len(ts.workspace_settings) == 1
        settings = next(iter(ts.workspace_settings.values()))
        assert settings["workspace"] == "file:///local-workspace"
        assert settings["workspaceFS"]

    def test_only_virtual_workspaces_do_not_add_a_cwd_fallback(self):
        ts = _make_server()
        workspaces = ts.workspace_settings
        ts.update_workspace_settings([{"workspace": "pico:"}])

        assert ts.workspace_settings is workspaces
        assert workspaces == {}


class TestGetSettingsByPath:
    def test_matches_closest_workspace(self):
        ts = _make_server()
        ts.workspace_settings = {
            "/ws1": {"workspaceFS": "/ws1", "cwd": "/ws1"},
            "/ws2": {"workspaceFS": "/ws2", "cwd": "/ws2"},
        }
        result = ts.get_settings_by_path(pathlib.Path("/ws1/subdir/file.py"))
        assert result["workspaceFS"] == "/ws1"

    def test_file_outside_all_workspaces_returns_first(self):
        ts = _make_server()
        ts.workspace_settings = {
            "/ws1": {"workspaceFS": "/ws1"},
        }
        result = ts.get_settings_by_path(pathlib.Path("/other/file.py"))
        assert result["workspaceFS"] == "/ws1"

    def test_deeply_nested_file(self):
        ts = _make_server()
        ts.workspace_settings = {
            "/ws": {"workspaceFS": "/ws", "cwd": "/ws"},
        }
        result = ts.get_settings_by_path(pathlib.Path("/ws/a/b/c/d/file.py"))
        assert result["workspaceFS"] == "/ws"

    @patch("vscode_common_python_lsp.server.uris")
    def test_empty_workspace_settings_returns_fallback(self, mock_uris):
        mock_uris.from_fs_path.return_value = "file:///cwd"
        ts = _make_server()
        result = ts.get_settings_by_path(pathlib.Path("/some/file.py"))
        assert "workspaceFS" in result
        assert "interpreter" in result


class TestGetSettingsByDocument:
    @patch("vscode_common_python_lsp.server.uris")
    def test_none_document_returns_first(self, mock_uris):
        mock_uris.from_fs_path.return_value = "file:///ws"
        ts = _make_server()
        ts.update_workspace_settings(None)
        settings = ts.get_settings_by_document(None)
        assert "workspaceFS" in settings

    @patch("vscode_common_python_lsp.server.uris")
    def test_document_with_no_path(self, mock_uris):
        mock_uris.from_fs_path.return_value = "file:///ws"
        ts = _make_server()
        ts.update_workspace_settings(None)
        doc = MagicMock()
        doc.path = None
        settings = ts.get_settings_by_document(doc)
        assert "workspaceFS" in settings

    @patch("vscode_common_python_lsp.server.uris")
    def test_none_document_empty_workspace_settings(self, mock_uris):
        mock_uris.from_fs_path.return_value = "file:///cwd"
        ts = _make_server()
        result = ts.get_settings_by_document(None)
        assert "workspaceFS" in result
        assert "interpreter" in result

    @patch("vscode_common_python_lsp.server.uris")
    def test_no_path_document_empty_workspace_settings(self, mock_uris):
        mock_uris.from_fs_path.return_value = "file:///cwd"
        ts = _make_server()
        doc = MagicMock()
        doc.path = None
        result = ts.get_settings_by_document(doc)
        assert "workspaceFS" in result
        assert "interpreter" in result

    def test_document_in_known_workspace(self):
        ts = _make_server()
        from vscode_common_python_lsp.paths import normalize_path

        ws1_key = normalize_path(os.path.abspath("/ws1"))
        ws2_key = normalize_path(os.path.abspath("/ws2"))
        ts.workspace_settings = {
            ws1_key: {"workspaceFS": ws1_key, "cwd": ws1_key},
            ws2_key: {"workspaceFS": ws2_key, "cwd": ws2_key},
        }
        doc_path = os.path.join(os.path.abspath("/ws1"), "src", "file.py")
        doc = _make_document(doc_path)
        result = ts.get_settings_by_document(doc)
        assert result["workspaceFS"] == ws1_key

    def test_document_uses_nearest_nested_project_settings(self):
        ts = _make_server()
        from vscode_common_python_lsp.paths import normalize_path

        workspace_key = normalize_path(os.path.abspath("/workspace"))
        project_key = normalize_path(os.path.abspath("/workspace/project"))
        ts.workspace_settings = {
            workspace_key: {
                "workspaceFS": workspace_key,
                "interpreter": ["/root/python"],
            },
            project_key: {
                "workspaceFS": project_key,
                "interpreter": ["/project/python"],
            },
        }

        project_doc = _make_document(
            os.path.join(os.path.abspath("/workspace/project"), "src", "file.py")
        )
        workspace_doc = _make_document(
            os.path.join(os.path.abspath("/workspace"), "other", "file.py")
        )

        assert ts.get_settings_by_document(project_doc)["interpreter"] == [
            "/project/python"
        ]
        assert ts.get_settings_by_document(workspace_doc)["interpreter"] == [
            "/root/python"
        ]

    @patch("vscode_common_python_lsp.server.uris")
    def test_document_outside_workspaces_creates_fallback(self, mock_uris):
        mock_uris.from_fs_path.return_value = "file:///other/src"
        ts = _make_server()
        ts.workspace_settings = {
            "/ws1": {"workspaceFS": "/ws1"},
        }
        doc = _make_document("/other/src/file.py")
        result = ts.get_settings_by_document(doc)
        assert "workspaceFS" in result
        assert "interpreter" in result


class TestGetDocumentKey:
    def test_returns_none_when_no_workspace(self):
        ts = _make_server()
        doc = _make_document()
        assert ts.get_document_key(doc) is None

    def test_returns_matching_workspace_key(self):
        ts = _make_server()
        from vscode_common_python_lsp.paths import normalize_path

        ws1_key = normalize_path(os.path.abspath("/ws1"))
        ws2_key = normalize_path(os.path.abspath("/ws2"))
        ts.workspace_settings = {
            ws1_key: {"workspaceFS": ws1_key},
            ws2_key: {"workspaceFS": ws2_key},
        }
        doc_path = os.path.join(os.path.abspath("/ws1"), "src", "file.py")
        doc = _make_document(doc_path)
        assert ts.get_document_key(doc) == ws1_key

    def test_returns_none_when_document_outside_all(self):
        ts = _make_server()
        ts.workspace_settings = {
            "/ws1": {"workspaceFS": "/ws1"},
        }
        doc = _make_document("/other/file.py")
        assert ts.get_document_key(doc) is None


class TestResolveSymlinks:
    """Tests for the resolve_symlinks config propagation to normalize_path."""

    def test_default_config_has_resolve_symlinks_false(self):
        cfg = ToolServerConfig(tool_module="mod", tool_display="Mod")
        assert cfg.resolve_symlinks is False

    @patch("vscode_common_python_lsp.server.normalize_path")
    @patch("vscode_common_python_lsp.server.uris")
    def test_update_workspace_settings_passes_resolve_symlinks_false(
        self, mock_uris, mock_normalize
    ):
        mock_uris.from_fs_path.return_value = "file:///cwd"
        mock_normalize.return_value = "/normalized/cwd"
        ts = _make_server()
        ts.update_workspace_settings(None)
        mock_normalize.assert_called_with(os.getcwd(), resolve_symlinks=False)

    @patch("vscode_common_python_lsp.server.normalize_path")
    @patch("vscode_common_python_lsp.server.uris")
    def test_update_workspace_settings_passes_resolve_symlinks_true(
        self, mock_uris, mock_normalize
    ):
        mock_uris.from_fs_path.return_value = "file:///cwd"
        mock_normalize.return_value = "/normalized/cwd"
        cfg = ToolServerConfig(
            tool_module="mod", tool_display="Mod", resolve_symlinks=True
        )
        ts = _make_server(cfg)
        ts.update_workspace_settings(None)
        mock_normalize.assert_called_with(os.getcwd(), resolve_symlinks=True)

    @patch("vscode_common_python_lsp.server.normalize_path")
    @patch("vscode_common_python_lsp.server.uris")
    def test_update_workspace_settings_list_passes_resolve_symlinks(
        self, mock_uris, mock_normalize
    ):
        mock_uris.to_fs_path.side_effect = lambda u: u.replace("file://", "")
        mock_normalize.return_value = "/ws1"
        ts = _make_server()
        ts.update_workspace_settings([{"workspace": "file:///ws1"}])
        mock_normalize.assert_called_with("/ws1", resolve_symlinks=False)

    @patch("vscode_common_python_lsp.server.normalize_path")
    @patch("vscode_common_python_lsp.server.uris")
    def test_get_settings_by_document_passes_resolve_symlinks(
        self, mock_uris, mock_normalize
    ):
        mock_uris.from_fs_path.return_value = "file:///parent"
        mock_normalize.return_value = "/parent"
        ts = _make_server()
        doc = _make_document("/parent/file.py")
        # No workspace settings, document outside all → fallback path
        ts.get_settings_by_document(doc)
        mock_normalize.assert_called_with(
            str(pathlib.Path("/parent/file.py").parent),
            resolve_symlinks=False,
        )

    @patch("vscode_common_python_lsp.server.normalize_path")
    @patch("vscode_common_python_lsp.server.uris")
    def test_get_settings_by_path_empty_passes_resolve_symlinks(
        self, mock_uris, mock_normalize
    ):
        mock_uris.from_fs_path.return_value = "file:///cwd"
        mock_normalize.return_value = "/normalized/cwd"
        ts = _make_server()
        ts.get_settings_by_path(pathlib.Path("/some/file.py"))
        mock_normalize.assert_called_with(os.getcwd(), resolve_symlinks=False)


# ---------------------------------------------------------------------------
# CWD resolution
# ---------------------------------------------------------------------------


class TestGetCwd:
    def test_default_cwd_is_workspace(self):
        ts = _make_server()
        settings = {"workspaceFS": "/workspace"}
        assert ts.get_cwd(settings) == "/workspace"

    def test_explicit_cwd_setting(self):
        ts = _make_server()
        settings = {"workspaceFS": "/workspace", "cwd": "/custom"}
        assert ts.get_cwd(settings) == "/custom"

    def test_file_variable_substitution(self):
        ts = _make_server()
        settings = {"workspaceFS": "/workspace", "cwd": "${fileDirname}"}
        doc = _make_document("/workspace/src/main.py")
        result = ts.get_cwd(settings, doc)
        expected = os.path.dirname("/workspace/src/main.py")
        assert result == expected

    def test_document_path_override(self):
        ts = _make_server()
        settings = {"workspaceFS": "/workspace", "cwd": "${file}"}
        doc = _make_document("/workspace/notebook.ipynb")
        result = ts.get_cwd(settings, doc, document_path="/workspace/cell.py")
        assert result == "/workspace/cell.py"

    def test_unresolvable_variable_falls_back(self):
        ts = _make_server()
        settings = {"workspaceFS": "/workspace", "cwd": "${file}"}
        result = ts.get_cwd(settings)
        assert result == "/workspace"

    def test_relative_file_variable_falls_back_without_doc(self):
        ts = _make_server()
        for token in ["${relativeFile}", "${relativeFileDirname}"]:
            settings = {"workspaceFS": "/workspace", "cwd": token}
            result = ts.get_cwd(settings, None)
            assert result == "/workspace", f"Failed for {token}"

    @pytest.mark.parametrize(
        "var,expected",
        [
            ("${file}", "/workspace/src/foo.py"),
            ("${fileBasename}", "foo.py"),
            ("${fileBasenameNoExtension}", "foo"),
            ("${fileExtname}", ".py"),
            ("${fileDirname}", "/workspace/src"),
            ("${fileDirnameBasename}", "src"),
            ("${relativeFile}", os.path.relpath("/workspace/src/foo.py", "/workspace")),
            (
                "${relativeFileDirname}",
                os.path.relpath("/workspace/src", "/workspace"),
            ),
            ("${fileWorkspaceFolder}", "/workspace"),
        ],
    )
    def test_all_file_variables_exact(self, var, expected):
        ts = _make_server()
        settings = {"workspaceFS": "/workspace", "cwd": var}
        doc = _make_document("/workspace/src/foo.py")
        assert ts.get_cwd(settings, doc) == expected

    def test_document_path_takes_precedence_over_doc(self):
        ts = _make_server()
        settings = {"workspaceFS": "/workspace", "cwd": "${fileDirname}"}
        doc = _make_document("/workspace/original.py")
        result = ts.get_cwd(settings, doc, document_path="/workspace/override/cell.py")
        assert result == "/workspace/override"


# ---------------------------------------------------------------------------
# Tool execution
# ---------------------------------------------------------------------------


class TestExecuteTool:
    def test_path_mode(self):
        ts = _make_server()
        with patch("vscode_common_python_lsp.server.run_path") as mock_run:
            mock_run.return_value = MagicMock(stdout="ok", stderr="")
            result = ts.execute_tool(
                argv=["/usr/bin/tool", "--check"],
                mode="path",
                settings={},
                cwd="/tmp",
            )
            mock_run.assert_called_once()
            assert result.stdout == "ok"

    def test_path_mode_logs_argv_and_cwd(self):
        ts = _make_server()
        with patch("vscode_common_python_lsp.server.run_path") as mock_run:
            mock_run.return_value = MagicMock(stdout="", stderr="")
            ts.execute_tool(
                argv=["/bin/tool", "--flag"],
                mode="path",
                settings={},
                cwd="/tmp",
            )
        calls = ts.server.window_log_message.call_args_list
        messages = [str(c) for c in calls]
        assert any("--flag" in m for m in messages)
        assert any("CWD Server: /tmp" in m for m in messages)

    def test_path_mode_logs_stderr(self):
        ts = _make_server()
        with patch("vscode_common_python_lsp.server.run_path") as mock_run:
            mock_run.return_value = MagicMock(stdout="ok", stderr="some warning")
            ts.execute_tool(
                argv=["/bin/tool"],
                mode="path",
                settings={},
                cwd="/tmp",
            )
        messages = [str(c) for c in ts.server.window_log_message.call_args_list]
        assert any("some warning" in m for m in messages)

    def test_path_mode_passes_use_stdin_and_source(self):
        ts = _make_server()
        with patch("vscode_common_python_lsp.server.run_path") as mock_run:
            mock_run.return_value = MagicMock(stdout="", stderr="")
            ts.execute_tool(
                argv=["/bin/tool"],
                mode="path",
                settings={},
                cwd="/tmp",
                use_stdin=True,
                source="print('hello')",
            )
        call_kwargs = mock_run.call_args[1]
        assert call_kwargs["use_stdin"] is True
        assert call_kwargs["source"] == "print('hello')"

    @pytest.mark.parametrize("use_stdin", [False, True])
    def test_path_mode_inherits_environment_with_overrides(
        self, monkeypatch, tmp_path, use_stdin
    ):
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.setenv("PYTHON_LSP_TEST_OVERRIDE", "parent")
        ts = _make_server()
        result = ts.execute_tool(
            argv=[
                sys.executable,
                "-c",
                "import os; print(os.environ.get('HOME')); "
                "print(os.environ.get('PYTHON_LSP_TEST_OVERRIDE'))",
            ],
            mode="path",
            settings={},
            cwd=str(tmp_path),
            use_stdin=use_stdin,
            env={"PYTHON_LSP_TEST_OVERRIDE": "child"},
        )
        assert result.exit_code == 0
        assert result.stdout.splitlines() == [str(tmp_path), "child"]
        assert os.environ["PYTHON_LSP_TEST_OVERRIDE"] == "parent"

    def test_path_mode_forwards_env_and_timeout(self):
        ts = _make_server()
        with patch("vscode_common_python_lsp.server.run_path") as mock_run:
            mock_run.return_value = MagicMock(stdout="", stderr="")
            custom_env = {"MY_VAR": "value"}
            ts.execute_tool(
                argv=["/bin/tool"],
                mode="path",
                settings={},
                cwd="/tmp",
                env=custom_env,
                timeout=30.0,
            )
        call_kwargs = mock_run.call_args[1]
        assert call_kwargs["env"] == {**os.environ, **custom_env}
        assert call_kwargs["timeout"] == 30.0

    def test_rpc_mode(self):
        ts = _make_server()
        with patch(
            "vscode_common_python_lsp.server.jsonrpc.run_over_json_rpc"
        ) as mock_rpc:
            mock_rpc.return_value = MagicMock(
                stdout="rpc_out", stderr="", exception=None
            )
            result = ts.execute_tool(
                argv=["testtool", "--check"],
                mode="rpc",
                settings={"interpreter": ["python3"]},
                cwd="/tmp",
                workspace="/ws",
            )
            mock_rpc.assert_called_once()
            call_kwargs = mock_rpc.call_args[1]
            assert call_kwargs["module"] == "testtool"
            assert call_kwargs["runner_script"] == "/path/to/runner.py"
            assert result.stdout == "rpc_out"

    def test_rpc_mode_with_env_and_timeout(self):
        ts = _make_server()
        with patch(
            "vscode_common_python_lsp.server.jsonrpc.run_over_json_rpc"
        ) as mock_rpc:
            mock_rpc.return_value = MagicMock(stdout="", stderr="", exception=None)
            ts.execute_tool(
                argv=["testtool"],
                mode="rpc",
                settings={"interpreter": ["python3"]},
                cwd="/tmp",
                workspace="/ws",
                env={"EXTRA": "val"},
                timeout=5.0,
            )
            call_kwargs = mock_rpc.call_args[1]
            assert call_kwargs["env"] == {"EXTRA": "val"}
            assert call_kwargs["timeout"] == 5.0

    def test_rpc_mode_uses_tool_module_from_config(self):
        ts = _make_server()
        with patch(
            "vscode_common_python_lsp.server.jsonrpc.run_over_json_rpc"
        ) as mock_rpc:
            mock_rpc.return_value = MagicMock(stdout="", stderr="", exception=None)
            ts.execute_tool(
                argv=["--check"],
                mode="rpc",
                settings={"interpreter": ["python3"]},
                cwd="/tmp",
                workspace="/ws",
            )
        assert mock_rpc.call_args[1]["module"] == "testtool"

    def test_module_mode(self):
        ts = _make_server()
        with patch("vscode_common_python_lsp.server.run_module") as mock_run:
            mock_run.return_value = MagicMock(stdout="mod_out", stderr="")
            result = ts.execute_tool(
                argv=["testtool", "--check"],
                mode="module",
                settings={},
                cwd="/tmp",
            )
            mock_run.assert_called_once()
            assert result.stdout == "mod_out"

    def test_module_mode_logs_exception(self):
        ts = _make_server()
        with patch("vscode_common_python_lsp.server.run_module") as mock_run:
            mock_run.side_effect = RuntimeError("boom")
            with pytest.raises(RuntimeError, match="boom"):
                ts.execute_tool(
                    argv=["testtool"],
                    mode="module",
                    settings={},
                    cwd="/tmp",
                )
            ts.server.window_log_message.assert_called()

    def test_module_mode_logs_stderr(self):
        ts = _make_server()
        with patch("vscode_common_python_lsp.server.run_module") as mock_run:
            mock_run.return_value = MagicMock(stdout="ok", stderr="module warning")
            ts.execute_tool(
                argv=["testtool"],
                mode="module",
                settings={},
                cwd="/tmp",
            )
        messages = [str(c) for c in ts.server.window_log_message.call_args_list]
        assert any("module warning" in m for m in messages)

    def test_runner_script_override(self):
        ts = _make_server()
        with patch(
            "vscode_common_python_lsp.server.jsonrpc.run_over_json_rpc"
        ) as mock_rpc:
            mock_rpc.return_value = MagicMock(stdout="", stderr="", exception=None)
            ts.execute_tool(
                argv=["testtool"],
                mode="rpc",
                settings={"interpreter": ["python3"]},
                cwd="/tmp",
                workspace="/ws",
                runner_script="/custom/runner.py",
            )
            call_kwargs = mock_rpc.call_args[1]
            assert call_kwargs["runner_script"] == "/custom/runner.py"


class TestRpcToRunResult:
    def test_exception_logged_as_error(self):
        ts = _make_server()
        rpc_result = MagicMock(stdout="out", stderr="err", exception="traceback")
        result = ts._rpc_to_run_result(rpc_result)
        assert result.stdout == "out"
        assert result.stderr == "traceback\nerr"
        ts.server.window_log_message.assert_called()

    def test_exception_and_stderr_combined(self):
        ts = _make_server()
        rpc_result = MagicMock(
            stdout="out", stderr="diagnostic info", exception="fatal error"
        )
        result = ts._rpc_to_run_result(rpc_result)
        assert "fatal error" in result.stderr
        assert "diagnostic info" in result.stderr

    def test_exception_without_stderr(self):
        ts = _make_server()
        rpc_result = MagicMock(stdout="out", stderr="", exception="traceback")
        result = ts._rpc_to_run_result(rpc_result)
        assert result.stderr == "traceback"

    def test_stderr_logged_to_output(self):
        ts = _make_server()
        rpc_result = MagicMock(stdout="out", stderr="warning text", exception=None)
        result = ts._rpc_to_run_result(rpc_result)
        assert result.stderr == "warning text"
        ts.server.window_log_message.assert_called()

    def test_clean_result(self):
        ts = _make_server()
        rpc_result = MagicMock(stdout="out", stderr="", exception=None)
        result = ts._rpc_to_run_result(rpc_result)
        assert result.stdout == "out"
        assert result.stderr == ""


# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------


class TestLogging:
    def test_log_to_output(self):
        ts = _make_server()
        ts.log_to_output("hello")
        ts.server.window_log_message.assert_called_once()

    def test_log_error_shows_notification_when_enabled(self):
        ts = _make_server()
        with patch.dict(os.environ, {"LS_SHOW_NOTIFICATION": "onError"}):
            ts.log_error("bad thing")
        ts.server.window_show_message.assert_called_once()

    def test_log_error_no_notification_when_off(self):
        ts = _make_server()
        with patch.dict(os.environ, {"LS_SHOW_NOTIFICATION": "off"}):
            ts.log_error("bad thing")
        ts.server.window_show_message.assert_not_called()

    def test_log_warning_shows_notification_when_enabled(self):
        ts = _make_server()
        with patch.dict(os.environ, {"LS_SHOW_NOTIFICATION": "onWarning"}):
            ts.log_warning("caution")
        ts.server.window_show_message.assert_called_once()

    def test_log_warning_no_notification_on_error_level(self):
        ts = _make_server()
        with patch.dict(os.environ, {"LS_SHOW_NOTIFICATION": "onError"}):
            ts.log_warning("caution")
        ts.server.window_show_message.assert_not_called()

    @pytest.mark.parametrize("level", ["onWarning", "always"])
    def test_log_warning_notification_levels(self, level):
        ts = _make_server()
        with patch.dict(os.environ, {"LS_SHOW_NOTIFICATION": level}):
            ts.log_warning("msg")
        ts.server.window_show_message.assert_called_once()

    @pytest.mark.parametrize("level", ["onError", "onWarning", "always"])
    def test_log_error_notification_levels(self, level):
        ts = _make_server()
        with patch.dict(os.environ, {"LS_SHOW_NOTIFICATION": level}):
            ts.log_error("msg")
        ts.server.window_show_message.assert_called_once()

    def test_log_always_shows_notification_when_always(self):
        ts = _make_server()
        with patch.dict(os.environ, {"LS_SHOW_NOTIFICATION": "always"}):
            ts.log_always("info")
        ts.server.window_show_message.assert_called_once()

    @pytest.mark.parametrize("level", ["off", "onError", "onWarning"])
    def test_log_always_no_notification_unless_always(self, level):
        ts = _make_server()
        with patch.dict(os.environ, {"LS_SHOW_NOTIFICATION": level}):
            ts.log_always("info")
        ts.server.window_show_message.assert_not_called()

    def test_log_always_logs_to_output(self):
        ts = _make_server()
        with patch.dict(os.environ, {"LS_SHOW_NOTIFICATION": "off"}):
            ts.log_always("info msg")
        ts.server.window_log_message.assert_called_once()


# ---------------------------------------------------------------------------
# Lifecycle helpers
# ---------------------------------------------------------------------------


class TestLifecycle:
    def test_apply_settings(self):
        ts = _make_server()
        params = MagicMock()
        params.initialization_options = {
            "globalSettings": {"path": ["/tool"]},
            "settings": None,
        }
        ts.apply_settings(params)
        assert ts.global_settings["path"] == ["/tool"]
        assert len(ts.workspace_settings) > 0

    def test_apply_settings_with_workspaces(self):
        ts = _make_server()
        with patch("vscode_common_python_lsp.server.uris") as mock_uris:
            mock_uris.to_fs_path.side_effect = lambda u: u.replace("file://", "")
            params = MagicMock()
            params.initialization_options = {
                "globalSettings": {},
                "settings": [
                    {"workspace": "file:///ws1"},
                    {"workspace": "file:///ws2"},
                ],
            }
            ts.apply_settings(params)
            assert len(ts.workspace_settings) == 2

    def test_apply_settings_updates_global_settings(self):
        ts = _make_server()
        params = MagicMock()
        params.initialization_options = {
            "globalSettings": {"path": ["/first"]},
            "settings": None,
        }
        ts.apply_settings(params)
        assert ts.global_settings["path"] == ["/first"]

        params.initialization_options = {
            "globalSettings": {"path": ["/second"]},
            "settings": None,
        }
        ts.apply_settings(params)
        assert ts.global_settings["path"] == ["/second"]

    def test_log_startup_info(self):
        ts = _make_server()
        ts.global_settings = {"path": []}
        ts.log_startup_info(settings=[{"workspace": "file:///ws"}])
        assert ts.server.window_log_message.call_count >= 3

    def test_log_startup_info_without_settings(self):
        ts = _make_server()
        ts.global_settings = {"path": []}
        ts.log_startup_info()
        # Should still log CWD, global settings, sys.path
        assert ts.server.window_log_message.call_count >= 2

    def test_handle_exit(self):
        ts = _make_server()
        with patch(
            "vscode_common_python_lsp.server.jsonrpc.shutdown_json_rpc"
        ) as mock_shutdown:
            ts.handle_exit()
            mock_shutdown.assert_called_once()

    def test_handle_shutdown(self):
        ts = _make_server()
        with patch(
            "vscode_common_python_lsp.server.jsonrpc.shutdown_json_rpc"
        ) as mock_shutdown:
            ts.handle_shutdown()
            mock_shutdown.assert_called_once()

    def test_apply_settings_with_none_initialization_options(self):
        ts = _make_server()
        params = MagicMock()
        params.initialization_options = None
        ts.apply_settings(params)
        assert ts.global_settings == {}

    def test_apply_settings_without_settings_key(self):
        ts = _make_server()
        params = MagicMock()
        params.initialization_options = {
            "globalSettings": {"path": ["/tool"]},
        }
        ts.apply_settings(params)
        assert ts.global_settings["path"] == ["/tool"]

    def test_execute_tool_invalid_mode_raises(self):
        ts = _make_server()
        with pytest.raises(ValueError, match="Unknown execution mode"):
            ts.execute_tool(
                argv=["testtool"],
                mode="invalid",
                settings={},
                cwd="/tmp",
            )

    def test_execute_tool_rpc_requires_workspace(self):
        ts = _make_server()
        with pytest.raises(ValueError, match="workspace is required"):
            ts.execute_tool(
                argv=["testtool"],
                mode="rpc",
                settings={"interpreter": ["python3"]},
                cwd="/tmp",
            )

    def test_get_cwd_different_drives_no_crash(self):
        """relativeFile/relativeFileDirname don't crash on different drives."""
        ts = _make_server()
        settings = {"workspaceFS": "C:\\workspace", "cwd": "${relativeFile}"}
        doc = _make_document("D:\\other\\file.py")
        # Should not raise ValueError, should fall back gracefully
        result = ts.get_cwd(settings, doc)
        assert isinstance(result, str)


# ---------------------------------------------------------------------------
# Settings boundary characterization
# ---------------------------------------------------------------------------


class TestSettingsContract:
    def test_routing_uses_replaced_and_mutated_settings_maps(self, tmp_path):
        ts = _make_server()
        root = tmp_path / "workspace"
        project = root / "project"
        document = TextDocument((project / "demo.py").as_uri())
        file_path = pathlib.Path(document.path)
        ts.update_workspace_settings([{"workspace": root.as_uri()}])
        original = next(iter(ts.workspace_settings.values()))
        assert ts.get_settings_by_document(document) is original
        assert ts.get_settings_by_path(file_path) is original

        root_key = str(pathlib.Path(uris.to_fs_path(root.as_uri())))
        project_key = str(pathlib.Path(uris.to_fs_path(project.as_uri())))
        root_settings = {"workspaceFS": root_key}
        project_settings = {"workspaceFS": project_key}
        workspaces = {root_key: root_settings, project_key: project_settings}
        globals_ = {"args": ["--replacement"]}
        ts.workspace_settings = workspaces
        ts.global_settings = globals_

        assert ts.get_document_key(document) == project_key
        assert ts.get_settings_by_document(document) is project_settings
        assert ts.get_settings_by_path(file_path) is project_settings

        del workspaces[project_key]
        assert ts.get_document_key(document) == root_key
        assert ts.get_settings_by_document(document) is root_settings
        assert ts.get_settings_by_path(file_path) is root_settings

        workspaces.clear()
        assert ts.get_document_key(document) is None
        assert ts.get_settings_by_path(file_path)["args"] is globals_["args"]
        globals_["args"] = ["--mutated"]
        assert ts.get_settings_by_document(document)["args"] is globals_["args"]
        assert ts.workspace_settings is workspaces
        assert workspaces == {}

    def test_document_routing_preserves_facade_method_overrides(self, tmp_path):
        ts = _make_server()
        document = TextDocument((tmp_path / "demo.py").as_uri())
        settings = {"custom": True}
        ts.workspace_settings = {"custom-key": settings}
        ts.get_document_key = MagicMock(return_value="custom-key")

        assert ts.get_settings_by_document(document) is settings
        ts.get_document_key.assert_called_once_with(document)

        args = ["--custom-default"]
        ts.get_global_defaults = MagicMock(return_value={"args": args})
        ts.get_document_key.return_value = None
        fallback = ts.get_settings_by_document(document)
        assert fallback["args"] is args
        ts.get_global_defaults.assert_called_once_with()
        assert ts.workspace_settings == {"custom-key": settings}

    @pytest.mark.parametrize("relative", [False, True], ids=["anchor", "rootless"])
    def test_routing_does_not_match_the_terminal_parent(self, tmp_path, relative):
        ts = _make_server()
        terminal = pathlib.Path(".") if relative else pathlib.Path(tmp_path.anchor)
        file_path = terminal / "src" / "demo.py"
        document = _make_document(str(file_path))
        first = {"workspaceFS": "first-workspace"}
        ts.workspace_settings = {
            "first-workspace": first,
            str(terminal): {"workspaceFS": str(terminal)},
        }

        assert ts.get_document_key(document) is None
        assert ts.get_settings_by_path(file_path) is first
        fallback = ts.get_settings_by_document(document)
        assert fallback["workspaceFS"] == str(file_path.parent)
        assert fallback is not first

    def test_shared_producer_payload_and_staged_cwd(self, tmp_path):
        root = tmp_path / "workspace café"
        root.mkdir()
        fixture = load_settings_fixture("producer", root)
        options = fixture["initializationOptions"]
        ts = _make_server(
            ToolServerConfig(
                tool_module="testtool",
                tool_display="Test Tool",
                default_settings=fixture["toolDefaults"],
            )
        )

        ts.apply_settings(
            lsp.InitializeParams(
                capabilities=lsp.ClientCapabilities(),
                process_id=None,
                initialization_options=options,
            )
        )

        key = str(pathlib.Path(uris.to_fs_path(root.as_uri())))
        assert ts.global_settings == options["globalSettings"]
        assert ts.workspace_settings == {
            key: {**options["settings"][0], "workspaceFS": key}
        }
        document = TextDocument((root / "src" / "demo.py").as_uri())
        settings = ts.get_settings_by_document(document)
        assert settings is ts.workspace_settings[key]
        assert ts.get_cwd(settings, document) == str(root / "src")
        assert ts.get_cwd(settings) == key

    @pytest.mark.parametrize(
        "overrides,severity,ignore_patterns",
        [
            ({}, {"E": "Warning"}, []),
            (
                {"severity": {"W": "Hint"}, "ignorePatterns": ["workspace/**"]},
                {"W": "Hint"},
                ["workspace/**"],
            ),
        ],
        ids=["global-defaults", "explicit-workspace-overrides"],
    )
    def test_partial_payload_projection_and_shallow_precedence(
        self, tmp_path, overrides, severity, ignore_patterns
    ):
        fixture = load_settings_fixture("legacy-partial", tmp_path)
        options = fixture["initializationOptions"]
        options["settings"][0].update(overrides)
        ts = _make_server(
            ToolServerConfig(
                tool_module="testtool",
                tool_display="Test Tool",
                default_settings=fixture["toolDefaults"],
                hardcoded_settings=fixture["hardcodedSettings"],
            )
        )

        ts.apply_settings(
            lsp.InitializeParams(
                capabilities=lsp.ClientCapabilities(),
                process_id=None,
                initialization_options=options,
            )
        )

        key = str(pathlib.Path(uris.to_fs_path(tmp_path.as_uri())))
        assert ts.global_settings == options["globalSettings"]
        assert ts.global_settings["unknownGlobal"] == {"keep": True}
        assert ts.workspace_settings == {
            key: {
                "workspace": tmp_path.as_uri(),
                "workspaceFS": key,
                "cwd": str(tmp_path),
                "args": [],
                "path": [],
                "interpreter": [],
                "importStrategy": "fromEnvironment",
                "showNotifications": "off",
                "severity": severity,
                "ignorePatterns": ignore_patterns,
                "extensionOption": {"enabled": False},
            }
        }

    @pytest.mark.parametrize("value", ["empty", "null"])
    def test_explicit_values_do_not_regain_defaults(self, tmp_path, value):
        fixture = load_settings_fixture("legacy-partial", tmp_path)
        options = fixture["initializationOptions"]
        options["globalSettings"].update(
            {"path": ["global-tool"], "enabled": True, "showNotifications": "always"}
        )
        overrides = {
            "args": [],
            "path": [],
            "interpreter": [],
            "cwd": "",
            "importStrategy": "",
            "showNotifications": "",
            "enabled": False,
            "severity": {},
            "extensionOption": None,
        }
        if value == "null":
            overrides = dict.fromkeys(overrides)
        options["settings"][0].update(overrides)
        ts = _make_server(
            ToolServerConfig(
                tool_module="testtool",
                tool_display="Test Tool",
                default_settings={**fixture["toolDefaults"], "enabled": True},
            )
        )

        ts.apply_settings(
            lsp.InitializeParams(
                capabilities=lsp.ClientCapabilities(),
                process_id=None,
                initialization_options=options,
            )
        )

        settings = next(iter(ts.workspace_settings.values()))
        assert {key: settings[key] for key in overrides} == overrides
        if value == "null":
            with pytest.raises(TypeError):
                ts.get_cwd(settings)
        else:
            assert ts.get_cwd(settings) == ""

    @pytest.mark.parametrize(
        "options",
        [
            None,
            {},
            {"globalSettings": {"args": ["--global"]}},
            {"globalSettings": {"args": ["--global"]}, "settings": None},
            {"globalSettings": {"args": ["--global"]}, "settings": []},
        ],
        ids=[
            "no-options",
            "empty-options",
            "missing-settings",
            "null-settings",
            "empty-settings",
        ],
    )
    def test_absent_settings_use_server_cwd_not_client_root(
        self, tmp_path, monkeypatch, options
    ):
        cwd = tmp_path / "server cwd"
        cwd.mkdir()
        monkeypatch.chdir(cwd)
        ts = _make_server()
        ts.apply_settings(
            lsp.InitializeParams(
                capabilities=lsp.ClientCapabilities(),
                process_id=None,
                root_uri=(tmp_path / "client root").as_uri(),
                initialization_options=options,
            )
        )

        key = os.getcwd()
        globals_ = (options or {}).get("globalSettings", {})
        assert ts.global_settings == globals_
        assert ts.workspace_settings == {
            key: {
                "cwd": key,
                "workspaceFS": key,
                "workspace": uris.from_fs_path(key),
                "path": [],
                "interpreter": [sys.executable],
                "args": globals_.get("args", []),
                "importStrategy": "useBundled",
                "showNotifications": "off",
            }
        }

    def test_null_global_settings_are_rejected(self):
        ts = _make_server()
        with pytest.raises(TypeError):
            ts.apply_settings(
                lsp.InitializeParams(
                    capabilities=lsp.ClientCapabilities(),
                    process_id=None,
                    initialization_options={"globalSettings": None},
                )
            )

    def test_replaced_settings_maps_are_used_after_initial_application(self, tmp_path):
        ts = _make_server()
        params = lsp.InitializeParams(
            capabilities=lsp.ClientCapabilities(),
            process_id=None,
            initialization_options={
                "globalSettings": {"args": ["--original"]},
                "settings": [{"workspace": tmp_path.as_uri()}],
            },
        )
        ts.apply_settings(params)
        old_globals = ts.global_settings
        old_workspaces = ts.workspace_settings
        old_entry = next(iter(old_workspaces.values()))

        args = ["--replacement"]
        globals_ = {"args": args, "unknownGlobal": {"keep": True}}
        retained = {"workspaceFS": "retained"}
        workspaces = {"retained": retained}
        ts.global_settings = globals_
        ts.workspace_settings = workspaces
        params.initialization_options = {
            "globalSettings": {"path": []},
            "settings": [{"workspace": tmp_path.as_uri()}],
        }
        ts.apply_settings(params)

        key = str(pathlib.Path(uris.to_fs_path(tmp_path.as_uri())))
        assert ts.global_settings is globals_
        assert ts.workspace_settings is workspaces
        assert globals_["path"] == []
        assert ts.get_global_defaults()["args"] is args
        assert workspaces[key]["args"] is args
        assert workspaces["retained"] is retained
        assert old_globals == {"args": ["--original"]}
        assert old_workspaces == {key: old_entry}
        assert old_entry["args"] == ["--original"]

        args.append("--mutated")
        ts.global_settings["path"] = ["replacement-tool"]
        ts.update_workspace_settings([{"workspace": tmp_path.as_uri()}])
        assert workspaces[key]["args"] is args
        assert workspaces[key]["path"] is globals_["path"]

    def test_settings_values_keep_shallow_aliases_and_live_config(self, tmp_path):
        severity = {"E": "Error"}
        ignored = ["configured/**"]
        config = ToolServerConfig(
            tool_module="testtool",
            tool_display="Test Tool",
            default_settings={"severity": severity},
            hardcoded_settings={"ignorePatterns": ignored},
        )
        ts = _make_server(config)
        ts.global_settings["ignorePatterns"] = ["ignored-global/**"]
        first_defaults = ts.get_global_defaults()
        defaults = ts.get_global_defaults()
        assert defaults is not first_defaults
        assert defaults["args"] is not first_defaults["args"]
        assert defaults["severity"] is severity
        assert defaults["ignorePatterns"] is ignored

        supplied_severity = {"W": "Hint"}
        settings = [
            {"workspace": tmp_path.as_uri()},
            {
                "workspace": (tmp_path / "nested").as_uri(),
                "severity": supplied_severity,
            },
        ]
        ts.update_workspace_settings(settings)
        inherited, explicit = ts.workspace_settings.values()
        assert inherited["severity"] is severity
        assert explicit["severity"] is supplied_severity
        assert explicit is not settings[1]
        assert inherited["ignorePatterns"] is explicit["ignorePatterns"] is ignored
        inherited["severity"]["E"] = "Warning"
        assert ts.get_global_defaults()["severity"] == {"E": "Warning"}

        config.default_settings = {"severity": {}}
        config.hardcoded_settings = {"ignorePatterns": []}
        ts.update_workspace_settings(settings[:1])
        refreshed = next(iter(ts.workspace_settings.values()))
        assert refreshed["severity"] is config.default_settings["severity"]
        assert (
            refreshed["ignorePatterns"] is config.hardcoded_settings["ignorePatterns"]
        )
        assert explicit["severity"] is supplied_severity

    @pytest.mark.parametrize("lookup", ["populate", "path", "none", "outside"])
    def test_fallback_context_is_overlaid_by_configured_defaults(
        self, tmp_path, lookup
    ):
        contextual_defaults = {
            "cwd": "",
            "workspaceFS": "configured-path",
            "workspace": None,
        }
        ts = _make_server(
            ToolServerConfig(
                tool_module="testtool",
                tool_display="Test Tool",
                default_settings=contextual_defaults,
            )
        )
        if lookup == "populate":
            ts.update_workspace_settings(None)
            settings = next(iter(ts.workspace_settings.values()))
        elif lookup == "path":
            settings = ts.get_settings_by_path(tmp_path / "demo.py")
        elif lookup == "none":
            settings = ts.get_settings_by_document(None)
        else:
            settings = ts.get_settings_by_document(
                TextDocument((tmp_path / "demo.py").as_uri())
            )

        assert {
            key: settings[key] for key in contextual_defaults
        } == contextual_defaults
        ts.update_workspace_settings([{"workspace": tmp_path.as_uri()}])
        key = str(pathlib.Path(uris.to_fs_path(tmp_path.as_uri())))
        assert ts.workspace_settings[key]["workspaceFS"] == key
        assert ts.workspace_settings[key]["workspace"] == tmp_path.as_uri()
        assert ts.workspace_settings[key]["cwd"] == ""

    def test_repeated_application_retains_aliases_and_routes_real_uris(self, tmp_path):
        ts = _make_server()
        workspaces = ts.workspace_settings
        globals_ = ts.global_settings
        root = tmp_path / "root"
        nested = root / "nested"
        other = tmp_path / "other"
        for directory in (root, nested, other):
            directory.mkdir(parents=True, exist_ok=True)

        ts.apply_settings(
            lsp.InitializeParams(
                capabilities=lsp.ClientCapabilities(),
                process_id=None,
                initialization_options={
                    "globalSettings": {
                        "args": ["--first"],
                        "unknownGlobal": {"keep": True},
                    },
                    "settings": [
                        {
                            "workspace": root.as_uri(),
                            "args": ["--root"],
                            "extensionOption": {"old": True},
                        },
                        {"workspace": other.as_uri(), "args": ["--retained"]},
                    ],
                },
            )
        )
        ts.apply_settings(
            lsp.InitializeParams(
                capabilities=lsp.ClientCapabilities(),
                process_id=None,
                initialization_options={
                    "globalSettings": {"args": ["--second"], "path": []},
                    "settings": [
                        {"workspace": root.as_uri(), "args": []},
                        {"workspace": nested.as_uri(), "interpreter": []},
                        {"workspace": "pico:", "args": ["--virtual"]},
                    ],
                },
            )
        )

        assert ts.workspace_settings is workspaces
        assert ts.global_settings is globals_
        assert globals_ == {
            "args": ["--second"],
            "path": [],
            "unknownGlobal": {"keep": True},
        }
        keys = [
            str(pathlib.Path(uris.to_fs_path(p.as_uri())))
            for p in (root, nested, other)
        ]
        assert set(workspaces) == set(keys)
        assert [workspaces[key]["args"] for key in keys] == [
            [],
            ["--second"],
            ["--retained"],
        ]
        assert workspaces[keys[1]]["interpreter"] == []
        assert "extensionOption" not in workspaces[keys[0]]
        for directory, key in zip((root, nested, other), keys):
            document = TextDocument((directory / "src" / "demo.py").as_uri())
            assert ts.get_document_key(document) == key
            assert ts.get_settings_by_document(document) is workspaces[key]
            assert (
                ts.get_settings_by_path(pathlib.Path(document.path)) is workspaces[key]
            )

        outside = TextDocument((tmp_path / "outside" / "demo.py").as_uri())
        assert (
            ts.get_settings_by_path(pathlib.Path(outside.path)) is workspaces[keys[0]]
        )
        fallback = ts.get_settings_by_document(outside)
        assert fallback["workspaceFS"] == str(pathlib.Path(outside.path).parent)
        assert fallback["args"] == ["--second"]
        assert "unknownGlobal" not in fallback
        assert ts.get_settings_by_document(None) is workspaces[keys[0]]


# ---------------------------------------------------------------------------
# Opt-in participation
# ---------------------------------------------------------------------------


class TestDocumentParticipation:
    def test_retained_roots_nested_routing_and_live_updates(self, tmp_path):
        root = tmp_path / "workspace café"
        fixture = load_settings_fixture("producer", root)["workspaceEnablement"]
        ts = _make_server(
            ToolServerConfig(
                tool_module="testtool",
                tool_display="Test Tool",
                default_settings=fixture["toolDefaults"],
            )
        )
        options = fixture["initializationOptions"]
        ts.apply_settings(
            lsp.InitializeParams(
                capabilities=lsp.ClientCapabilities(),
                process_id=None,
                initialization_options=options,
            )
        )
        assert len(ts.workspace_settings) == 4
        for setting in options["settings"]:
            document = TextDocument(setting["workspace"] + "/src/demo.py")
            routed = ts.get_settings_by_document(document)
            assert routed["workspace"] == setting["workspace"]
            assert routed["enabled"] is False
            assert ts.is_document_enabled(document) is setting["_toolEnabled"]

        notebook = root / "disabled" / "demo.ipynb"
        synthetic = SyntheticDocument(
            uri=notebook.as_uri().replace("file:", "vscode-notebook-cell:", 1)
            + "#cell",
            path=str(notebook),
            source="print('cell')",
        )
        assert ts.is_document_enabled(synthetic) is False
        outside = TextDocument((tmp_path / "outside" / "demo.py").as_uri())
        assert ts.is_document_enabled(outside) is True
        assert ts.is_document_enabled(None) is True
        assert ts.is_document_enabled(_make_document(None)) is True

        ts.global_settings["_toolEnabled"] = False
        assert ts.is_document_enabled(outside) is False
        assert ts.is_document_enabled(None) is True
        ts.update_workspace_settings(
            [{"workspace": (root / "disabled").as_uri(), "_toolEnabled": True}]
        )
        assert ts.is_document_enabled(synthetic) is True
        ts.workspace_settings.clear()
        assert ts.is_document_enabled(None) is False

    def test_all_disabled_roots_do_not_fall_back_to_enabled_globals(self, tmp_path):
        roots = [tmp_path / "one", tmp_path / "two"]
        ts = _make_server()
        ts.global_settings["_toolEnabled"] = True
        ts.update_workspace_settings(
            [{"workspace": root.as_uri(), "_toolEnabled": False} for root in roots]
        )
        for root in roots:
            assert (
                ts.is_document_enabled(TextDocument((root / "demo.py").as_uri()))
                is False
            )
        assert ts.is_document_enabled(None) is False
        assert (
            ts.is_document_enabled(TextDocument((tmp_path / "outside.py").as_uri()))
            is True
        )

    def test_opted_in_symlink_routes_to_disabled_nested_root(self, tmp_path):
        root = tmp_path / "repo"
        disabled = root / "disabled"
        target = disabled / "sub"
        target.mkdir(parents=True)
        alias = root / "alias"
        try:
            alias.symlink_to(target, target_is_directory=True)
        except (NotImplementedError, OSError):
            pytest.skip("Unable to create a directory symlink")

        ts = _make_server(
            ToolServerConfig(
                tool_module="testtool",
                tool_display="Test Tool",
                resolve_symlinks=True,
            )
        )
        ts.update_workspace_settings(
            [
                {"workspace": root.as_uri(), "_toolEnabled": True},
                {"workspace": disabled.as_uri(), "_toolEnabled": False},
            ]
        )
        document = TextDocument((alias / "demo.py").as_uri())

        assert ts.get_settings_by_document(document)["workspace"] == disabled.as_uri()
        assert ts.is_document_enabled(document) is False

    def test_opted_in_filesystem_root_is_not_mistaken_for_global_fallback(
        self, tmp_path
    ):
        ts = _make_server()
        ts.global_settings["_toolEnabled"] = True
        root = pathlib.Path(tmp_path.anchor)
        ts.update_workspace_settings(
            [{"workspace": root.as_uri(), "_toolEnabled": False}]
        )
        assert (
            ts.is_document_enabled(TextDocument((tmp_path / "demo.py").as_uri()))
            is False
        )

    @pytest.mark.parametrize("opted_in", [False, True], ids=["legacy", "opted-in"])
    def test_relative_document_does_not_inherit_cwd_workspace(
        self, tmp_path, monkeypatch, opted_in
    ):
        monkeypatch.chdir(tmp_path)
        ts = _make_server(
            ToolServerConfig(
                tool_module="testtool",
                tool_display="Test Tool",
                resolve_symlinks=True,
            )
        )
        ts.global_settings["args"] = ["--global"]
        workspace = {"workspace": tmp_path.as_uri(), "args": ["--cwd"]}
        if opted_in:
            ts.global_settings["_toolEnabled"] = True
            workspace["_toolEnabled"] = False
        ts.update_workspace_settings([workspace])
        document = _make_document("Untitled-1")

        assert ts.get_document_key(document) is None
        assert ts.get_settings_by_document(document)["args"] == ["--global"]
        assert ts.is_document_enabled(document) is True

    @pytest.mark.skipif(os.name != "nt", reason="Windows paths are case-insensitive")
    def test_opted_in_windows_casing_matches_but_adjacent_prefix_does_not(
        self, tmp_path
    ):
        root = tmp_path / "MixedRoot"
        ts = _make_server()
        ts.global_settings["_toolEnabled"] = True
        ts.update_workspace_settings(
            [{"workspace": root.as_uri(), "_toolEnabled": False}]
        )
        document = _make_document(str(root / "src" / "demo.py").swapcase())
        assert ts.get_settings_by_document(document)["workspace"] == root.as_uri()
        assert ts.is_document_enabled(document) is False

        outside = _make_document(
            str(root.with_name(root.name + "-other") / "demo.py").swapcase()
        )
        assert ts.get_document_key(outside) is None
        assert ts.is_document_enabled(outside) is True
        assert (
            ts.get_settings_by_path(pathlib.Path(outside.path))["_toolEnabled"] is False
        )

    @pytest.mark.parametrize(
        ("wire_value", "expected"),
        [(False, False), (0, True), (None, True), ("false", True)],
    )
    def test_only_literal_false_disables_routed_document(
        self, tmp_path, wire_value, expected
    ):
        ts = _make_server()
        ts.global_settings["_toolEnabled"] = False
        ts.update_workspace_settings(
            [{"workspace": tmp_path.as_uri(), "_toolEnabled": wire_value}]
        )
        document = TextDocument((tmp_path / "demo.py").as_uri())
        assert ts.is_document_enabled(document) is expected

    def test_legacy_enabled_policy_and_execution_remain_consumer_owned(self, tmp_path):
        ts = _make_server(
            ToolServerConfig(
                tool_module="testtool",
                tool_display="Test Tool",
                default_settings={"enabled": False},
            )
        )
        ts.global_settings["enabled"] = False
        ts.update_workspace_settings(
            [{"workspace": tmp_path.as_uri(), "enabled": False}]
        )
        assert (
            ts.is_document_enabled(TextDocument((tmp_path / "demo.py").as_uri()))
            is True
        )
        assert ts.is_document_enabled(None) is True
        with patch("vscode_common_python_lsp.server.run_path") as run:
            run.return_value.stderr = ""
            ts.execute_tool(
                argv=["tool"], mode="path", settings={"_toolEnabled": False}
            )
        run.assert_called_once()


# ---------------------------------------------------------------------------
# Constructor
# ---------------------------------------------------------------------------


class TestToolServerInit:
    def test_creates_default_server(self):
        with (
            patch("vscode_common_python_lsp.server.LanguageServer") as mock_cls,
            patch(
                "vscode_common_python_lsp.server.importlib.metadata.version",
                return_value="1.2.3",
            ) as mock_version,
        ):
            mock_cls.return_value = MagicMock()
            ts = ToolServer(BASIC_CONFIG)
            mock_version.assert_called_once_with("vscode-python-tool-internal")
            mock_cls.assert_called_once_with(
                name="testtool-server",
                version="v1.2.3",
                max_workers=5,
            )
            assert ts.server is mock_cls.return_value

    def test_fallback_version_when_package_not_installed(self):
        with (
            patch("vscode_common_python_lsp.server.LanguageServer") as mock_cls,
            patch(
                "vscode_common_python_lsp.server.importlib.metadata.version",
                side_effect=importlib.metadata.PackageNotFoundError(
                    "vscode-python-tool-internal"
                ),
            ) as mock_version,
        ):
            mock_cls.return_value = MagicMock()
            ToolServer(BASIC_CONFIG)
            mock_version.assert_called_once_with("vscode-python-tool-internal")
            mock_cls.assert_called_once_with(
                name="testtool-server",
                version="v0.0.0-dev",
                max_workers=5,
            )

    def test_missing_internal_metadata_does_not_use_other_distributions(self):
        def lookup_version(distribution_name):
            if distribution_name == "vscode-python-tool-internal":
                raise importlib.metadata.PackageNotFoundError(distribution_name)
            return "9.9.9"

        with (
            patch("vscode_common_python_lsp.server.LanguageServer") as mock_cls,
            patch(
                "vscode_common_python_lsp.server.importlib.metadata.version",
                side_effect=lookup_version,
            ) as mock_version,
        ):
            ToolServer(BASIC_CONFIG)
            mock_version.assert_called_once_with("vscode-python-tool-internal")
            mock_cls.assert_called_once_with(
                name="testtool-server",
                version="v0.0.0-dev",
                max_workers=5,
            )

    def test_accepts_custom_server_without_metadata_lookup(self):
        with (
            patch("vscode_common_python_lsp.server.LanguageServer") as mock_cls,
            patch(
                "vscode_common_python_lsp.server.importlib.metadata.version"
            ) as mock_version,
        ):
            custom = MagicMock()
            ts = ToolServer(BASIC_CONFIG, server=custom)
            assert ts.server is custom
            mock_version.assert_not_called()
            mock_cls.assert_not_called()

    def test_empty_initial_state(self):
        ts = _make_server()
        assert ts.workspace_settings == {}
        assert ts.global_settings == {}


if __name__ == "__main__":
    unittest.main()
