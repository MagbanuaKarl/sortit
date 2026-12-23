"""
SortIt - Windows Platform Utilities
Provides:
  - Single-instance kernel mutex lock (prevents duplicate watcher instances)
  - Start-with-Windows registry toggle (HKCU\\...\\Run)
  - Safe Explorer reveal helper
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Optional

from utils.logger import get_logger

logger = get_logger("platform_win")

_IS_WINDOWS = sys.platform == "win32"
_RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
_APP_REG_NAME = "SortIt"


class SingleInstanceLock:
    """
    OS-level single-instance lock using a per-session Windows named mutex.
    Ensures only one SortIt GUI/service runs per user session.
    """

    def __init__(self, name: str = "Local\\SortIt_Desktop_SingleInstance_v1"):
        self._name = name
        self._handle: Optional[int] = None
        self._acquired = False

    def acquire(self) -> bool:
        """Attempt to acquire the mutex. Returns False if another instance holds it."""
        if not _IS_WINDOWS:
            self._acquired = True
            return True

        import ctypes

        kernel32 = ctypes.windll.kernel32
        ERROR_ALREADY_EXISTS = 183

        handle = kernel32.CreateMutexW(None, False, self._name)
        if not handle:
            logger.warning("Failed to create Windows single-instance mutex.")
            return True

        last_err = kernel32.GetLastError()
        if last_err == ERROR_ALREADY_EXISTS:
            kernel32.CloseHandle(handle)
            self._acquired = False
            return False

        self._handle = handle
        self._acquired = True
        return True

    def release(self) -> None:
        if _IS_WINDOWS and self._handle:
            import ctypes

            ctypes.windll.kernel32.CloseHandle(self._handle)
            self._handle = None
        self._acquired = False

    def __enter__(self) -> "SingleInstanceLock":
        self.acquire()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.release()


def get_startup_command() -> str:
    """Build the command registered for Start with Windows."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --minimized'
    # Dev mode: run gui.py via pythonw if available
    python_exe = Path(sys.executable)
    pythonw = python_exe.with_name("pythonw.exe")
    launcher = str(pythonw if pythonw.exists() else python_exe)
    gui_script = str(Path(__file__).resolve().parent.parent / "gui.py")
    return f'"{launcher}" "{gui_script}" --minimized'


def is_startup_enabled() -> bool:
    """Check whether SortIt is registered to start with Windows."""
    if not _IS_WINDOWS:
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY_PATH, 0, winreg.KEY_READ) as key:
            winreg.QueryValueEx(key, _APP_REG_NAME)
            return True
    except FileNotFoundError:
        return False
    except OSError as exc:
        logger.warning(f"Could not read Windows startup registry key: {exc}")
        return False


def set_startup_enabled(enabled: bool, command: Optional[str] = None) -> bool:
    """Enable or disable Start with Windows via HKCU\\...\\Run."""
    if not _IS_WINDOWS:
        return False
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, _RUN_KEY_PATH, 0, winreg.KEY_SET_VALUE
        ) as key:
            if enabled:
                cmd = command or get_startup_command()
                winreg.SetValueEx(key, _APP_REG_NAME, 0, winreg.REG_SZ, cmd)
                logger.info("Enabled Start with Windows.")
            else:
                try:
                    winreg.DeleteValue(key, _APP_REG_NAME)
                    logger.info("Disabled Start with Windows.")
                except FileNotFoundError:
                    pass
        return True
    except OSError as exc:
        logger.error(f"Failed to update Windows startup registry key: {exc}")
        return False


def open_in_explorer(target_path: str) -> None:
    """Safely open a folder or reveal a file in Windows Explorer."""
    path = Path(target_path)
    if not path.exists():
        # Fallback to parent if file was moved/deleted
        if path.parent.exists():
            path = path.parent
        else:
            return

    if _IS_WINDOWS:
        if path.is_file():
            subprocess.Popen(["explorer", "/select,", str(path)])
        else:
            os.startfile(str(path))
    else:
        subprocess.Popen(["xdg-open", str(path if path.is_dir() else path.parent)])
