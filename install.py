#!/usr/bin/env python3
"""install.py — установка клиента публикации webpub и скилла web-publish.

    python install.py [--uninstall]

Шаги: скопировать webpub.py в каталог установки → команда `webpub` в PATH → скилл в
~/.claude/skills/web-publish → проверить, что gdrive установлен и диск `web` подключён.

Файлы берутся из каталога рядом с этим скриптом (репозиторий mr_web-published_dist).
Повторный запуск обновляет; его же запускает `webpub self-update` из скачанного выпуска. Только стандартная библиотека, Python 3.10+, macOS и Windows.
Секретов клиент не содержит: пишет на Drive через gdrive с входом пользователя.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
IS_WINDOWS = platform.system() == "Windows"
SKILL_NAME = "web-publish"


def info(msg: str) -> None:
    print(f"  ✓ {msg}")


def warn(msg: str) -> None:
    print(f"  ⚠ {msg}")


def fail(msg: str) -> None:
    print(f"❌ {msg}", file=sys.stderr)
    sys.exit(1)


def _reconfigure_stdout() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass


def local_appdata() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")


def install_root() -> Path:
    if IS_WINDOWS:
        return local_appdata() / "webpub"
    return Path.home() / ".local" / "share" / "webpub"


def bin_dir() -> Path:
    return install_root() / "bin" if IS_WINDOWS else Path.home() / ".local" / "bin"


def skill_dir() -> Path:
    return Path.home() / ".claude" / "skills" / SKILL_NAME


def gdrive_venv_python() -> Path:
    """Python из venv gdrive: там точно 3.10+, и он не исчезнет вместе с системным."""
    if IS_WINDOWS:
        return local_appdata() / "gdrive" / "venv" / "Scripts" / "python.exe"
    return Path.home() / ".local" / "share" / "gdrive" / "venv" / "bin" / "python"


def find_gdrive() -> str | None:
    found = shutil.which("gdrive")
    if found:
        return found
    candidate = (local_appdata() / "gdrive" / "venv" / "Scripts" / "gdrive.exe" if IS_WINDOWS
                 else Path.home() / ".local" / "share" / "gdrive" / "venv" / "bin" / "gdrive")
    return str(candidate) if candidate.exists() else None


# ---------------------------------------------------------------------------
# Проверка целостности (SHA256SUMS рядом, если есть)
# ---------------------------------------------------------------------------


def verify_sums() -> None:
    sums = HERE / "SHA256SUMS"
    if not sums.exists():
        warn("SHA256SUMS нет — проверка целостности пропущена (запуск из исходников)")
        return
    for line in sums.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        digest, rel = line.split(maxsplit=1)
        path = HERE / rel.strip().lstrip("*")
        actual = hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else "missing"
        if actual != digest:
            fail(f"файл повреждён или изменён: {rel} — скачайте установщик заново")
    info("Файлы совпадают с SHA256SUMS")


# ---------------------------------------------------------------------------
# PATH на Windows (пользовательский, через реестр, без setx)
# ---------------------------------------------------------------------------


def _on_path(directory: Path) -> bool:
    parts = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    return any(Path(p).resolve() == directory.resolve() for p in parts if Path(p).exists())


def add_windows_user_path(directory: Path) -> None:
    import winreg  # type: ignore[import-not-found]

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0,
                        winreg.KEY_READ | winreg.KEY_WRITE) as key:
        try:
            current, kind = winreg.QueryValueEx(key, "Path")
        except FileNotFoundError:
            current, kind = "", winreg.REG_EXPAND_SZ
        parts = [p for p in current.split(";") if p]
        if any(p.rstrip("\\").lower() == str(directory).rstrip("\\").lower() for p in parts):
            info(f"PATH уже содержит {directory}")
            return
        winreg.SetValueEx(key, "Path", 0, kind, ";".join([*parts, str(directory)]))
    try:
        import ctypes

        ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "Environment", 0x0002, 5000, None)
    except (AttributeError, OSError) as e:  # не критично: PATH уже в реестре
        warn(f"Не удалось разослать уведомление об изменении PATH: {e}")
    info(f"Добавлено в пользовательский PATH: {directory} (откройте новый терминал)")


# ---------------------------------------------------------------------------
# Установка
# ---------------------------------------------------------------------------


def python_for_launcher() -> str:
    venv_py = gdrive_venv_python()
    return str(venv_py) if venv_py.exists() else sys.executable


def write_if_changed(path: Path, text: str) -> bool:
    """Записать файл, только если содержимое другое (байты как есть, без перевода строк).

    Windows читает запущенный .cmd по строкам: если `webpub self-update` перезапишет webpub.cmd,
    из которого запущен, cmd дочитает новый файл со старого места и сломает команду.
    """
    data = text.encode("utf-8")
    try:
        if path.read_bytes() == data:
            return False
    except OSError:
        pass
    path.write_bytes(data)
    return True


def install_files() -> None:
    src_script = HERE / "webpub.py"
    src_skill = HERE / "skill" / SKILL_NAME / "SKILL.md"
    for p in (src_script, src_skill):
        if not p.exists():
            fail(f"нет файла {p.relative_to(HERE)} рядом с install.py")

    root = install_root()
    root.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src_script, root / "webpub.py")
    info(f"webpub.py → {root}")

    bdir = bin_dir()
    bdir.mkdir(parents=True, exist_ok=True)
    py = python_for_launcher()
    if IS_WINDOWS:
        launcher = bdir / "webpub.cmd"
        write_if_changed(launcher, f'@"{py}" "{root / "webpub.py"}" %*\r\n')
        add_windows_user_path(bdir)
    else:
        launcher = bdir / "webpub"
        write_if_changed(launcher, f'#!/bin/sh\nexec "{py}" "{root / "webpub.py"}" "$@"\n')
        launcher.chmod(0o755)
        if not _on_path(bdir):
            warn(f'{bdir} не в PATH. Добавьте в ~/.zshrc:  export PATH="$HOME/.local/bin:$PATH"')
    info(f"Команда: {launcher}")

    sdir = skill_dir()
    sdir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src_skill, sdir / "SKILL.md")
    info(f"Скилл → {sdir}")


def check_gdrive() -> int:
    gd = find_gdrive()
    if not gd:
        warn("gdrive не найден. Сначала установите его (mr-gdrive-dist: python install.py)")
        return 1
    try:
        proc = subprocess.run([gd, "whoami", "--json"], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", check=False)
        data = json.loads(proc.stdout).get("data") or {}
    except (OSError, ValueError) as e:
        warn(f"Не удалось спросить gdrive whoami: {e}")
        return 1
    scopes = {s.get("name") for s in data.get("scopes") or []}
    if "web" not in scopes:
        warn("В gdrive не подключён диск web. Обновите gdrive:  gdrive self-update")
        return 1
    info("gdrive: диск web подключён")
    if not data.get("logged_in"):
        warn("gdrive: вход не выполнен — выполните  gdrive login")
        return 1
    return 0


def uninstall() -> None:
    for p in (install_root(), skill_dir()):
        if p.exists():
            shutil.rmtree(p)
            info(f"Удалено: {p}")
    launcher = bin_dir() / ("webpub.cmd" if IS_WINDOWS else "webpub")
    if launcher.exists():
        launcher.unlink()
        info(f"Удалено: {launcher}")


def main() -> None:
    _reconfigure_stdout()
    ap = argparse.ArgumentParser(description="Установка webpub и скилла web-publish")
    ap.add_argument("--uninstall", action="store_true", help="удалить webpub и скилл")
    args = ap.parse_args()
    if sys.version_info < (3, 10):  # noqa: UP036 — установщик запускают и старым Python
        fail("нужен Python 3.10+")
    if args.uninstall:
        uninstall()
        return
    print("Установка webpub")
    verify_sums()
    install_files()
    rc = check_gdrive()
    print()
    if rc == 0:
        print("Готово. Проверка:  webpub list")
    else:
        print("webpub установлен, но публиковать пока нельзя — см. предупреждения выше.")
    sys.exit(rc)


if __name__ == "__main__":
    main()
