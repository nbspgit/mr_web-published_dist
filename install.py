#!/usr/bin/env python3
"""install.py — установка клиента публикации webpub и скилла web-publish.

    python install.py [--uninstall]

Шаги: скопировать webpub.py в каталог установки → команда `webpub` в PATH → скилл в
~/.claude/skills/web-publish → проверить, что gdrive установлен и диск `web` подключён.

Пилотный сертификат: пока сервер отдаёт самоподписанный сертификат Caddy, установщик добавляет его корневой
сертификат (pilot-ca.crt) в хранилище ТЕКУЩЕГО пользователя: без sudo и без прав администратора.
`--no-cert` — не ставить, `--remove-cert` — только убрать. Когда сервер получит настоящий сертификат,
выпуск с PILOT_CA_ACTIVE = False сам уберёт его у всех при `webpub self-update`.

Файлы берутся из каталога рядом с этим скриптом (репозиторий mr_web-published_dist).
Повторный запуск обновляет; его же запускает `webpub self-update` из скачанного выпуска. Только стандартная библиотека, Python 3.10+, macOS и Windows.
Секретов клиент не содержит: пишет на Drive через gdrive с входом пользователя.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
IS_WINDOWS = platform.system() == "Windows"
IS_MAC = platform.system() == "Darwin"
SKILL_NAME = "web-publish"

# Корневой сертификат пилота (Caddy Local Authority). Публичный, ключ только на сервере workai-25.
# PILOT_CA_ACTIVE = False после перехода на настоящий сертификат: установщик уберёт его у пользователей.
PILOT_CA = HERE / "pilot-ca.crt"
PILOT_CA_NAME = "Caddy Local Authority - 2026 ECC Root"
PILOT_CA_SHA256 = "9b6b3aaab6f1a2b9b805145ea80a5af930ef864103d5e3f4907f70f6f14ecda2"  # отпечаток DER
PILOT_CA_ACTIVE = True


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


# ---------------------------------------------------------------------------
# Пилотный корневой сертификат (только для текущего пользователя, без прав администратора)
# ---------------------------------------------------------------------------


def pem_to_der(path: Path) -> bytes:
    text = path.read_text(encoding="ascii", errors="replace")
    m = re.search(r"-----BEGIN CERTIFICATE-----(.+?)-----END CERTIFICATE-----", text, re.DOTALL)
    if not m:
        raise ValueError("в файле нет сертификата в формате PEM")
    return base64.b64decode("".join(m.group(1).split()))


def login_keychain() -> Path:
    return Path.home() / "Library" / "Keychains" / "login.keychain-db"


def _run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)


def ca_trusted(sha1: str) -> bool:
    """Сертификат уже доверенный у этого пользователя (в том числе поставленный вручную через sudo)."""
    if IS_MAC:
        return _run(["security", "verify-cert", "-c", str(PILOT_CA), "-p", "ssl"]).returncode == 0
    return _run(["certutil", "-user", "-store", "Root", sha1]).returncode == 0


def install_ca(sha1: str) -> bool:
    if IS_MAC:
        print("  … macOS попросит пароль от учётной записи: он нужен, чтобы доверять сертификату")
        proc = _run(["security", "add-trusted-cert", "-r", "trustRoot", "-k", str(login_keychain()), str(PILOT_CA)])
    else:
        print("  … Windows покажет окно «Установить этот сертификат?» — нажмите «Да»")
        proc = _run(["certutil", "-user", "-addstore", "-f", "Root", str(PILOT_CA)])
    if proc.returncode != 0:
        warn(f"Сертификат не установлен: {(proc.stderr or proc.stdout).strip()[:200]}")
        return False
    return True


def remove_ca(sha1: str) -> bool:
    if IS_MAC:
        _run(["security", "remove-trusted-cert", str(PILOT_CA)])
        proc = _run(["security", "delete-certificate", "-Z", sha1.upper(), str(login_keychain())])
    else:
        proc = _run(["certutil", "-user", "-delstore", "Root", sha1])
    return proc.returncode == 0


def setup_pilot_ca(remove_only: bool = False, skip: bool = False) -> None:
    """Поставить (или убрать) пилотный сертификат. Сбой — только предупреждение: публикации от него не зависят."""
    if skip or not (IS_MAC or IS_WINDOWS):
        return
    if not PILOT_CA.exists():
        warn("pilot-ca.crt нет рядом с install.py — сертификат пропущен")
        return
    try:
        der = pem_to_der(PILOT_CA)
    except ValueError as e:
        warn(f"pilot-ca.crt: {e}")
        return
    if hashlib.sha256(der).hexdigest() != PILOT_CA_SHA256:
        warn("pilot-ca.crt не совпадает с ожидаемым отпечатком — сертификат НЕ установлен")
        return
    sha1 = hashlib.sha1(der).hexdigest()  # отпечаток для certutil/security, не защита
    trusted = ca_trusted(sha1)
    if remove_only or not PILOT_CA_ACTIVE:
        if not trusted:
            info("Пилотный сертификат не установлен — убирать нечего")
        elif remove_ca(sha1):
            info(f"Пилотный сертификат «{PILOT_CA_NAME}» удалён")
        else:
            warn(f"Сертификат «{PILOT_CA_NAME}» остался (поставлен не установщиком?). "
                 "Mac: sudo security delete-certificate -Z " + sha1.upper() + " /Library/Keychains/System.keychain")
        return
    if trusted:
        info("Пилотный сертификат уже доверенный")
    elif install_ca(sha1):
        info("Пилотный сертификат установлен: закройте браузер полностью и откройте снова (Firefox — отдельно)")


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
    setup_pilot_ca(remove_only=True)


def main() -> None:
    _reconfigure_stdout()
    ap = argparse.ArgumentParser(description="Установка webpub и скилла web-publish")
    ap.add_argument("--uninstall", action="store_true", help="удалить webpub, скилл и пилотный сертификат")
    ap.add_argument("--no-cert", action="store_true", help="не ставить пилотный сертификат")
    ap.add_argument("--remove-cert", action="store_true", help="только убрать пилотный сертификат")
    args = ap.parse_args()
    if sys.version_info < (3, 10):  # noqa: UP036 — установщик запускают и старым Python
        fail("нужен Python 3.10+")
    if args.uninstall:
        uninstall()
        return
    if args.remove_cert:
        setup_pilot_ca(remove_only=True)
        return
    print("Установка webpub")
    verify_sums()
    install_files()
    setup_pilot_ca(skip=args.no_cert)
    rc = check_gdrive()
    print()
    if rc == 0:
        print("Готово. Проверка:  webpub list")
    else:
        print("webpub установлен, но публиковать пока нельзя — см. предупреждения выше.")
    sys.exit(rc)


if __name__ == "__main__":
    main()
