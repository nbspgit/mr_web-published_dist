#!/usr/bin/env python3
"""install.py — установка клиента публикации webpub и скилла web-publish.

    python install.py [--uninstall | --no-cert | --remove-cert]

Шаги: скопировать webpub.py в каталог установки → команда `webpub` в PATH → скилл в
~/.claude/skills/web-publish → проверить, что gdrive установлен и диск `webpub` подключён
(если не подключён и установщик запущен в терминале — предложить `gdrive drives-update`).

Файлы берутся из каталога рядом с этим скриптом (репозиторий mr_web-published_dist). Если рядом их нет
(скачан один install.py), установщик сам скачивает выпуск с GitHub во временную папку, сверяет SHA256SUMS
и запускает скачанный install.py с теми же ключами. Копия install.py остаётся в каталоге установки:
удаление — `python <каталог установки>/install.py --uninstall`.

Пилотный сертификат: пока сервер отдаёт самоподписанный сертификат Caddy, установщик добавляет его корневой
сертификат (pilot-ca.crt) в хранилище ТЕКУЩЕГО пользователя: без sudo и без прав администратора.
`--no-cert` — не ставить, `--remove-cert` — только убрать. Когда сервер получит настоящий сертификат,
выпуск с PILOT_CA_ACTIVE = False сам уберёт его у всех при `webpub self-update`.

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
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
IS_WINDOWS = platform.system() == "Windows"
IS_MAC = platform.system() == "Darwin"
SKILL_NAME = "web-publish"

# Откуда скачивать выпуск, если install.py запущен один (WEBPUB_DIST — локальная папка или адрес, для тестов)
DIST_URL = "https://raw.githubusercontent.com/nbspgit/mr_web-published_dist/main"
GDRIVE_MULTI_DRIVE = (0, 7, 0)  # с этой версии gdrive знает несколько дисков (диск webpub)
# Имя диска публикаций в gdrive: `webpub` с 0.8.0, `web` раньше (mr_gdrive D45) — годится любое.
SCOPE_NAMES = ("webpub", "web")
GDRIVE_RECOMMENDED = (0, 7, 2)  # gdrive self-update подключает новые диски и без новой версии (D43)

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
# Запуск одного install.py: скачать выпуск и запустить его установщик
# ---------------------------------------------------------------------------


def dist_source() -> str:
    return os.environ.get("WEBPUB_DIST", DIST_URL).rstrip("/\\")


def fetch_dist_file(source: str, rel: str) -> bytes:
    if not re.match(r"^https?://", source):
        try:
            return (Path(source) / rel).read_bytes()
        except OSError as e:
            fail(f"не прочитать {rel} в {source}: {e}")
    url = f"{source}/{rel}"
    try:
        with urllib.request.urlopen(url, timeout=30) as resp:
            return resp.read()
    except (urllib.error.URLError, OSError) as e:
        fail(f"не удалось скачать {url}: {e}. Проверьте, что GitHub открывается, и повторите")
    raise AssertionError  # fail() не возвращается


def bootstrap(argv: list[str]) -> int:
    """Рядом нет файлов выпуска: скачать их во временную папку, сверить SHA256SUMS, запустить скачанный install.py."""
    source = dist_source()
    print(f"Скачивание webpub из {source}", flush=True)
    sums_raw = fetch_dist_file(source, "SHA256SUMS")
    with tempfile.TemporaryDirectory(prefix="webpub-install-") as tmp:
        dest = Path(tmp)
        (dest / "SHA256SUMS").write_bytes(sums_raw)
        for line in sums_raw.decode("utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            digest, rel = line.split(maxsplit=1)
            rel = rel.strip().lstrip("*")
            if rel.startswith(("/", "\\")) or ".." in Path(rel).parts:
                fail(f"странный путь в SHA256SUMS: {rel}")
            body = fetch_dist_file(source, rel)
            if hashlib.sha256(body).hexdigest() != digest.lower():
                fail(f"{rel} не совпадает с SHA256SUMS — ничего не установлено. "
                     "Если выпуск вышел только что, повторите через 5 минут")
            target = dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(body)
        if not (dest / "install.py").exists() or not (dest / "webpub.py").exists():
            fail("в выпуске нет install.py или webpub.py")
        return subprocess.run([sys.executable, str(dest / "install.py"), *argv], check=False).returncode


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

    # Копия установщика (и сертификата, чтобы его убрать): удаление без скачивания
    for extra in (HERE / "install.py", PILOT_CA):
        if extra.exists() and extra.resolve() != (root / extra.name).resolve():
            shutil.copy2(extra, root / extra.name)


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


def gdrive_whoami(gd: str) -> dict:
    proc = subprocess.run([gd, "whoami", "--json"], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", check=False)
    return json.loads(proc.stdout).get("data") or {}


def gdrive_version(gd: str) -> tuple[int, ...] | None:
    try:
        proc = subprocess.run([gd, "--version"], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", check=False)
    except OSError:
        return None
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", proc.stdout)
    return tuple(int(x) for x in m.groups()) if m else None


def run_drives_update(gd: str) -> int:
    """Вывод gdrive идёт прямо в терминал: человек видит ход подключения."""
    try:
        return subprocess.run([gd, "drives-update"], check=False).returncode
    except OSError as e:
        warn(f"Не удалось запустить gdrive drives-update: {e}")
        return 1


def ask(question: str) -> bool:
    """Вопрос только в терминале. Из `webpub self-update` (вывод перехвачен) и из агента — без вопроса, «нет»."""
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return False
    try:
        answer = input(f"  ? {question} [Y/n] ").strip().lower()
    except EOFError:
        return False
    return answer in ("", "y", "yes", "д", "да")


def _ver(v: tuple[int, ...]) -> str:
    return ".".join(map(str, v))


def check_gdrive() -> int:
    gd = find_gdrive()
    if not gd:
        warn("gdrive не найден. Сначала установите его (mr-gdrive-dist: python install.py)")
        return 1
    try:
        data = gdrive_whoami(gd)
    except (OSError, ValueError) as e:
        warn(f"Не удалось спросить gdrive whoami: {e}")
        return 1
    if not data.get("logged_in"):
        warn("gdrive: вход не выполнен — выполните  gdrive login  и запустите установщик ещё раз")
        return 1
    version = gdrive_version(gd)
    scopes = {s.get("name") for s in data.get("scopes") or []}
    if not scopes & set(SCOPE_NAMES):
        if version is None or version < GDRIVE_MULTI_DRIVE:
            shown = _ver(version) if version else "старой версии"
            warn(f"gdrive {shown} не знает о диске webpub. Выполните  gdrive self-update, "
                 "через полминуты запустите установщик ещё раз")
            return 1
        if not ask("В gdrive не подключён диск webpub. Подключить сейчас (gdrive drives-update, до минуты)?"):
            warn("В gdrive не подключён диск webpub. Выполните  gdrive drives-update")
            return 1
        rc = run_drives_update(gd)
        try:
            scopes = {s.get("name") for s in gdrive_whoami(gd).get("scopes") or []}
        except (OSError, ValueError):
            scopes = set()
        if not scopes & set(SCOPE_NAMES):
            warn(f"Диск webpub так и не подключился (gdrive drives-update, код {rc}). "
                 "Пришлите вывод выше владельцу Web Publisher")
            return 1
    info("gdrive: диск webpub подключён")
    if version is not None and version < GDRIVE_RECOMMENDED:
        warn(f"gdrive {_ver(version)} устарел. Обновите:  gdrive self-update")
    return 0


def uninstall() -> None:
    setup_pilot_ca(remove_only=True)  # до удаления каталога: pilot-ca.crt может лежать в нём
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
    ap.add_argument("--uninstall", action="store_true", help="удалить webpub, скилл и пилотный сертификат")
    ap.add_argument("--no-cert", action="store_true", help="не ставить пилотный сертификат")
    ap.add_argument("--remove-cert", action="store_true", help="только убрать пилотный сертификат")
    args = ap.parse_args()
    if sys.version_info < (3, 10):  # noqa: UP036 — установщик запускают и старым Python
        fail("нужен Python 3.10+")
    if not (HERE / "webpub.py").exists():
        sys.exit(bootstrap(sys.argv[1:]))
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
