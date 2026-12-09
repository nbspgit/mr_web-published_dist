#!/usr/bin/env python3
"""webpub — публикация папки с HTML на сайт Web-Published.

    webpub publish <папка> --section <раздел> [--name N] [--title T] [--description D] [--dry-run]
    webpub unpublish <раздел>/<имя> [--dry-run]
    webpub list [--section S]
    webpub check <папка> [--section S] [--name N]
    webpub cleanup [--dry-run]
    webpub self-update [--check]
    webpub --version

Транспорт — обычный `gdrive` с диском `webpub` (`--scope webpub` зашит здесь, а не в подсказке модели;
gdrive до 0.8.0 называет этот диск `web` — тогда берётся старое имя, mr_gdrive D45).
Публикация: файлы грузятся в `_staging/<имя>--<время>` (gdrive 0.7.1+ — одним вызовом
`upload --recursive`, старее — по файлу), старая версия уходит в `_archive`, новая переносится в
раздел. Удаления нет: снятая или заменённая публикация лежит в `_archive`.
Сервер забирает разделы раз в минуту; `_staging` и `_archive` на сайт не попадают.

Только стандартная библиотека, Python 3.10+, macOS и Windows.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import secrets
import shutil
import string
import subprocess
import sys
import tempfile
import unicodedata
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

VERSION = "0.3.7"

SITE = os.environ.get("WEBPUB_SITE", "https://workai-25.mr-group.ru").rstrip("/")
SCOPE = "webpub"
LEGACY_SCOPE = "web"  # имя диска в gdrive до 0.8.0 (mr_gdrive D45)
_scope = SCOPE  # переключается на LEGACY_SCOPE, если gdrive не знает нового имени
STAGING = "_staging"
ARCHIVE = "_archive"
STAGING_MAX_AGE = dt.timedelta(days=7)  # остатки прерванных публикаций старше — в _archive
FOLDER_MIME = "application/vnd.google-apps.folder"
MIN_BULK = (0, 7, 1)  # gdrive с `upload --recursive --files-from` (D42 в mr_gdrive)

# Откуда self-update берёт выпуск. WEBPUB_DIST — другой адрес или локальная папка (тесты).
DIST_URL = "https://raw.githubusercontent.com/nbspgit/mr_web-published_dist/main"

# Разделы и кто их видит.
# sections:begin — сгенерировано tools/gen_sections.py из server/sync/sections.json — руками не править
SECTIONS: dict[str, str] = {
    "all": "MR, OOM и MI",
    "mr": "только MR",
    "oom-mr": "OOM и MR",
    "mi-mr": "MI и MR",
    "random": "группа random и MR, только по прямой ссылке (в списках не показывается)",
}
# sections:end

# Те же правила, что в server/sync/sync.py
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,79}$")
RANDOM_TAIL_RE = re.compile(r"-[a-z0-9]{10,}$")
RANDOM_TAIL_LEN = 10
MAX_NAME = 80

MB = 1024 * 1024
MAX_TOTAL = 500 * MB      # больше — отказ (сервер не берёт файлы больше 500 МБ)
WARN_TOTAL = 200 * MB     # браузер у зрителя может открывать медленно
WARN_DATA_FILE = 50 * MB  # один файл данных, который страница грузит целиком
MAX_FILES = 2000
WARN_FILES = 1000         # ~2 мин на gdrive 0.7.1+ (~8 файлов/с); со старым gdrive — ~40 мин

JUNK_NAMES = {".DS_Store", "Thumbs.db", "desktop.ini"}
DATA_SUFFIXES = {".json", ".csv", ".tsv", ".parquet", ".arrow", ".txt"}
LOCAL_PATH_RE = re.compile(r"""(?:file://|["'(=]\s*/Users/|["'(=]\s*[A-Za-z]:\\)""")

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_NOTFOUND = 3
EXIT_NETWORK = 7
EXIT_DATA = 8

TRANSLIT = dict(zip(
    "абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
    ["a", "b", "v", "g", "d", "e", "e", "zh", "z", "i", "y", "k", "l", "m", "n", "o", "p", "r",
     "s", "t", "u", "f", "h", "ts", "ch", "sh", "sch", "", "y", "", "e", "yu", "ya"],
))


class WebpubError(Exception):
    def __init__(self, code: int, message: str, hint: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint


# ---------------------------------------------------------------------------
# gdrive
# ---------------------------------------------------------------------------


def gdrive_path() -> str:
    explicit = os.environ.get("WEBPUB_GDRIVE")
    if explicit:
        return explicit
    found = shutil.which("gdrive")
    if not found:
        raise WebpubError(EXIT_USAGE, "gdrive не найден в PATH",
                          "установите gdrive (mr-gdrive-dist, python install.py)")
    return found


WRITE_COMMANDS = {"mkdir", "upload", "mv", "rename"}


def gdrive(*args: str, scope: bool = True, show_progress: bool = False) -> Any:
    """Вызвать gdrive с --json (и --scope webpub); вернуть data или бросить WebpubError с кодом gdrive.

    show_progress: stderr gdrive не перехватывается — пользователь видит ход долгой загрузки.
    gdrive до 0.8.0 не знает имени `webpub` («scope not found», до какой-либо работы): тогда
    вызов повторяется со старым именем `web`, и дальше в этом процессе используется оно.
    """
    global _scope
    try:
        return _gdrive_call(args, _scope if scope else None, show_progress)
    except WebpubError as e:
        if not scope or _scope == LEGACY_SCOPE or f"scope not found: {SCOPE}" not in e.message:
            raise
    _scope = LEGACY_SCOPE
    return _gdrive_call(args, _scope, show_progress)


def _gdrive_call(args: tuple[str, ...], scope: str | None, show_progress: bool) -> Any:
    cmd = [gdrive_path(), *args, "--json"]
    if scope:
        cmd += ["--scope", scope]
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE,
                              stderr=None if show_progress else subprocess.PIPE,
                              text=True, encoding="utf-8", errors="replace", check=False)
    except OSError as e:
        raise WebpubError(70, f"не удалось запустить gdrive: {e}") from e
    obj: dict[str, Any] | None = None
    out = proc.stdout.strip()
    if out:
        try:
            obj = json.loads(out)
        except json.JSONDecodeError:
            obj = None
    if proc.returncode == 0 and obj is not None and obj.get("ok"):
        return obj.get("data")
    code = proc.returncode or (obj or {}).get("code") or 70
    data = (obj or {}).get("data") or {}
    message = data.get("error") if isinstance(data, dict) else None
    hint = data.get("hint") if isinstance(data, dict) else None
    if not message:
        message = ((proc.stderr or "").strip().splitlines() or ["нет ответа"])[-1]
    if isinstance(data, dict) and "uploaded" in data:
        message += f" (загружено файлов до сбоя: {data['uploaded']})"
    if code == 7 and args and args[0] in WRITE_COMMANDS:
        hint = ("запись могла примениться. Публикация безопасна для повтора: незаконченные загрузки "
                "лежат в _staging и на сайт не попадают. Проверьте `webpub list` и повторите команду")
    elif code in (4, 5, 70) and not hint:
        hint = "нужен человек: вход (gdrive login), права или сеть — не повторять вслепую"
    raise WebpubError(int(code), f"gdrive {args[0]}: {message}", hint)


@dataclass
class Entry:
    file_id: str
    name: str
    mime_type: str
    modified_time: str | None = None

    @property
    def is_folder(self) -> bool:
        return self.mime_type == FOLDER_MIME


def ls(parent: str | None = None) -> list[Entry]:
    data = gdrive("ls", *([parent] if parent else []))
    return [Entry(d["file_id"], d["name"], d.get("mime_type", ""), d.get("modified_time"))
            for d in (data or [])]


def find_child(entries: list[Entry], name: str) -> Entry | None:
    matches = [e for e in entries if e.name == name]
    if len(matches) > 1:
        ids = ", ".join(e.file_id for e in matches)
        raise WebpubError(EXIT_NOTFOUND, f"на диске несколько папок «{name}» ({ids})",
                          "разберитесь вручную в Drive: оставьте одну")
    return matches[0] if matches else None


@dataclass
class Layout:
    """Корневые папки диска webpub: разделы и служебные."""
    folders: dict[str, str]

    @classmethod
    def load(cls) -> Layout:
        gdrive("refresh")  # индекс другого публикатора мог измениться
        root = {e.name: e.file_id for e in ls() if e.is_folder}
        missing = [n for n in [*SECTIONS, STAGING, ARCHIVE] if n not in root]
        if missing:
            raise WebpubError(EXIT_NOTFOUND, f"на диске web нет папок: {', '.join(missing)}",
                              "диск настроен не полностью — сообщите владельцу Web-Published")
        return cls(root)

    def __getitem__(self, name: str) -> str:
        return self.folders[name]


def whoami() -> dict[str, Any]:
    return gdrive("whoami", scope=False) or {}


def parse_version(text: str) -> tuple[int, ...] | None:
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", text)
    return tuple(int(x) for x in m.groups()) if m else None


def gdrive_version() -> tuple[int, ...] | None:
    """Версия установленного gdrive; не узнали — None (тогда прежний путь по одному файлу)."""
    try:
        proc = subprocess.run([gdrive_path(), "--version"], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", check=False, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return parse_version(proc.stdout + proc.stderr) if proc.returncode == 0 else None


def bulk_upload_supported() -> bool:
    version = gdrive_version()
    return version is not None and version >= MIN_BULK


# ---------------------------------------------------------------------------
# Имена
# ---------------------------------------------------------------------------


def slugify(text: str) -> str:
    text = unicodedata.normalize("NFC", text).lower()
    out = []
    for ch in text:
        if ch in TRANSLIT:
            out.append(TRANSLIT[ch])
        elif ch in string.ascii_lowercase or ch in string.digits:
            out.append(ch)
        else:
            out.append("-")
    slug = re.sub(r"-+", "-", "".join(out)).strip("-")
    return slug[:MAX_NAME].rstrip("-")


def random_tail() -> str:
    alphabet = string.ascii_lowercase + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(RANDOM_TAIL_LEN))


def final_name(section: str, folder: Path, name: str | None) -> str:
    """Имя публикации = адрес. В random к имени без случайного хвоста хвост добавляется сам."""
    if name is not None:
        if not SLUG_RE.match(name):
            raise WebpubError(EXIT_USAGE, f"имя «{name}» не подходит для адреса",
                              "латиница в нижнем регистре, цифры и дефис, до 80 символов, "
                              "начинается с буквы или цифры")
        base = name
    else:
        base = slugify(folder.resolve().name)
        if not base:
            raise WebpubError(EXIT_USAGE, "не получилось составить имя из названия папки",
                              "передайте --name")
    if section == "random" and not RANDOM_TAIL_RE.search(base):
        base = base[: MAX_NAME - RANDOM_TAIL_LEN - 1].rstrip("-") + "-" + random_tail()
    return base


def url_for(section: str, name: str) -> str:
    return f"{SITE}/{section}/{name}/"


def stamp() -> str:
    return dt.datetime.now().strftime("%Y%m%d-%H%M%S")


# ---------------------------------------------------------------------------
# Проверка папки
# ---------------------------------------------------------------------------


@dataclass
class Check:
    root: Path
    files: list[Path] = field(default_factory=list)    # относительные пути для загрузки
    dirs: list[Path] = field(default_factory=list)     # относительные подпапки (родители раньше детей)
    skipped: list[str] = field(default_factory=list)
    total: int = 0
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    user_meta: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.errors


def check_folder(root: Path) -> Check:
    if not root.is_dir():
        raise WebpubError(EXIT_USAGE, f"папка не найдена: {root}")
    c = Check(root=root)
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        rel_dir = Path(dirpath).relative_to(root)
        if rel_dir != Path("."):
            c.dirs.append(rel_dir)
        for fn in sorted(filenames):
            rel = rel_dir / fn if rel_dir != Path(".") else Path(fn)
            if rel == Path("publish.json"):
                continue  # корневой publish.json дописывается и грузится отдельно
            if fn.startswith(".") or fn in JUNK_NAMES:
                c.skipped.append(str(rel))
                continue
            full = root / rel
            if full.is_symlink():
                c.skipped.append(f"{rel} (ссылка)")
                continue
            size = full.stat().st_size
            c.total += size
            c.files.append(rel)
            if size >= WARN_DATA_FILE and full.suffix.lower() in DATA_SUFFIXES:
                c.warnings.append(f"{rel}: {size // MB} МБ — страница, которая грузит его целиком, "
                                  "может открываться долго или падать в браузере; лучше агрегировать данные")
    if not (root / "index.html").is_file():
        c.errors.append("в корне папки нет index.html")
    if c.total > MAX_TOTAL:
        c.errors.append(f"размер {c.total // MB} МБ больше предела {MAX_TOTAL // MB} МБ")
    elif c.total >= WARN_TOTAL:
        c.warnings.append(f"размер {c.total // MB} МБ: у зрителей страница может открываться медленно")
    if len(c.files) > MAX_FILES:
        c.errors.append(f"{len(c.files)} файлов — больше предела {MAX_FILES}")
    elif len(c.files) >= WARN_FILES:
        c.warnings.append(f"{len(c.files)} файлов: загрузка займёт около {len(c.files) // 8 // 60 + 1} мин "
                          "(со старым gdrive — по файлу за раз, намного дольше)")
    index = root / "index.html"
    if index.is_file():
        try:
            html = index.read_text(encoding="utf-8", errors="replace")
        except OSError:
            html = ""
        if LOCAL_PATH_RE.search(html):
            c.warnings.append("index.html ссылается на локальные пути (file://, /Users/…, C:\\…): "
                              "у зрителей эти ресурсы не откроются; используйте относительные пути")
    meta_path = root / "publish.json"
    if meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if isinstance(meta, dict):
                c.user_meta = meta
            else:
                c.warnings.append("publish.json не объект — заменён")
        except (OSError, json.JSONDecodeError):
            c.warnings.append("publish.json не читается как JSON — заменён")
    return c


def build_meta(c: Check, title: str | None, description: str | None, author: str | None,
               section: str, name: str) -> dict[str, Any]:
    meta = dict(c.user_meta)
    if title:
        meta["title"] = title
    if description:
        meta["description"] = description
    meta.setdefault("title", name)
    if author:
        meta["author"] = author
    meta["section"] = section
    meta["published_at"] = dt.datetime.now().astimezone().isoformat(timespec="seconds")
    meta["published_with"] = f"webpub {VERSION}"
    return meta


# ---------------------------------------------------------------------------
# Уборка _staging
# ---------------------------------------------------------------------------


def parse_time(value: str | None) -> dt.datetime | None:
    if not value:
        return None
    try:
        t = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def stale_staging(layout: Layout, now: dt.datetime | None = None) -> list[Entry]:
    """Папки в _staging старше недели: остатки прерванных публикаций (свежие не трогаем —
    это может быть идущая сейчас публикация на другой машине). Время неизвестно — не трогаем."""
    now = now or dt.datetime.now(dt.timezone.utc)
    out = []
    for e in ls(layout[STAGING]):
        t = parse_time(e.modified_time)
        if t is not None and now - t > STAGING_MAX_AGE:
            out.append(e)
    return out


def cleanup_staging(layout: Layout, dry_run: bool = False) -> list[str]:
    """Перенести старые остатки из _staging в _archive (удаления нет). Возвращает новые имена."""
    moved = []
    for e in stale_staging(layout):
        new_name = f"staging-leftover--{e.name}"
        if not dry_run:
            gdrive("mv", e.file_id, layout[ARCHIVE])
            gdrive("rename", e.file_id, new_name)
        moved.append(new_name)
    return moved


# ---------------------------------------------------------------------------
# Команды
# ---------------------------------------------------------------------------


def say(msg: str = "") -> None:
    print(msg, file=sys.stderr, flush=True)


def cmd_check(args: argparse.Namespace) -> dict[str, Any]:
    c = check_folder(Path(args.folder))
    section = args.section
    name = final_name(section, Path(args.folder), args.name) if section else None
    if section == "random" and name and not (args.name and RANDOM_TAIL_RE.search(args.name)):
        name = name[: -RANDOM_TAIL_LEN] + "<случайный-хвост>"  # при публикации хвост будет свой
    return {
        "folder": str(c.root), "ok": c.ok, "errors": c.errors, "warnings": c.warnings,
        "files": len(c.files), "size_mb": round(c.total / MB, 1), "skipped": c.skipped,
        **({"section": section, "name": name, "url": url_for(section, name)} if section and name else {}),
    }


def cmd_publish(args: argparse.Namespace) -> dict[str, Any]:
    folder = Path(args.folder)
    c = check_folder(folder)
    if not c.ok:
        raise WebpubError(EXIT_USAGE, "папка не прошла проверку: " + "; ".join(c.errors))
    for w in c.warnings:
        say(f"warning: {w}")
    section = args.section
    name = final_name(section, folder, args.name)
    ts = stamp()
    result: dict[str, Any] = {
        "section": section, "name": name, "url": url_for(section, name),
        "visible_to": SECTIONS[section], "files": len(c.files) + 1,
        "size_mb": round(c.total / MB, 1), "warnings": c.warnings,
    }

    layout = Layout.load()
    existing = find_child(ls(layout[section]), name)
    result["replaces"] = bool(existing)
    try:
        result["staging_cleaned"] = cleanup_staging(layout, dry_run=args.dry_run)
    except WebpubError as e:  # уборка не должна мешать публикации
        result["staging_cleaned"] = []
        say(f"warning: уборка _staging не удалась: {e.message}")
    if args.dry_run:
        result["dry_run"] = True
        return result

    me = whoami()
    meta = build_meta(c, args.title, args.description, me.get("email"), section, name)

    # 1. Загрузка в _staging/<имя>--<время>
    staging_name = f"{name}--{ts}"
    say(f"Загрузка {len(c.files) + 1} файлов в {STAGING}/{staging_name} …")
    with tempfile.TemporaryDirectory() as tmp:
        if bulk_upload_supported():
            top = upload_bulk(c, layout[STAGING], staging_name, Path(tmp))
        else:
            top = upload_one_by_one(c, layout[STAGING], staging_name)
        meta_file = Path(tmp) / "publish.json"  # build_meta() собирает его, в папке пользователя его нет
        meta_file.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        # 2. publish.json и имя готовой версии — пока она ещё в _staging (на сайт не попадает).
        #    Вызовы независимы: идут одновременно, каждый вызов gdrive — секунды.
        gdrive_parallel(("upload", str(meta_file), top), ("rename", top, name))

    # 3. Старая версия — в архив, новая — в раздел. Между двумя переносами — секунды.
    if existing:
        gdrive("mv", existing.file_id, layout[ARCHIVE])
    calls: list[tuple[str, ...]] = [("mv", top, layout[section])]
    if existing:  # имя архивной копии не влияет на сайт — не ждём его до переноса новой
        calls.append(("rename", existing.file_id, f"{section}--{name}--{ts}"))
    errors = gdrive_parallel(*calls, raise_from=1)
    if errors:
        warning = f"новая версия на месте, но архивная копия не переименована: {errors[0].message}"
        result["warnings"] = [*c.warnings, warning]
        say(f"warning: {result['warnings'][-1]}")
    say("Готово. На сайте появится примерно через минуту.")
    return result


def gdrive_parallel(*calls: tuple[str, ...], raise_from: int | None = None) -> list[WebpubError]:
    """Несколько независимых вызовов gdrive одновременно (у каждого свой процесс и токен).

    Ошибка первых `raise_from` вызовов (по умолчанию — любого) бросается после завершения всех,
    первая по порядку; ошибки остальных возвращаются списком — для них хватает предупреждения.
    """
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=len(calls)) as pool:
        futures = [pool.submit(gdrive, *call) for call in calls]
    errors: list[tuple[int, WebpubError]] = []
    for i, f in enumerate(futures):
        err = f.exception()
        if isinstance(err, WebpubError):
            errors.append((i, err))
        elif err is not None:
            raise err
    limit = len(calls) if raise_from is None else raise_from
    fatal = [e for i, e in errors if i < limit]
    if fatal:
        raise fatal[0]
    return [e for i, e in errors if i >= limit]


def upload_bulk(c: Check, staging_id: str, staging_name: str, tmp: Path) -> str:
    """gdrive 0.7.1+: вся папка одним вызовом, параллельно. Грузится ровно список Check.files —
    мусор, ссылки и корневой publish.json в него не входят. Возвращает ID созданной папки."""
    listing = tmp / "files.txt"
    listing.write_text("".join(f"{rel.as_posix()}\n" for rel in c.files), encoding="utf-8")
    data = gdrive("upload", str(c.root), staging_id, "--recursive", "--name", staging_name,
                  "--files-from", str(listing), show_progress=True)
    return data["folder_id"]


def upload_one_by_one(c: Check, staging_id: str, staging_name: str) -> str:
    """Старый gdrive: папки и файлы по одному вызову (~2,5 с на файл)."""
    top = gdrive("mkdir", staging_id, staging_name)["file_id"]
    ids: dict[Path, str] = {Path("."): top}
    for d in c.dirs:
        ids[d] = gdrive("mkdir", ids[d.parent], d.name)["file_id"]
    for i, rel in enumerate(c.files, 1):
        gdrive("upload", str(c.root / rel), ids[rel.parent])
        if i % 20 == 0:
            say(f"  {i}/{len(c.files)}")
    return top


def parse_target(target: str) -> tuple[str, str]:
    parts = target.strip("/").split("/")
    if len(parts) != 2 or parts[0] not in SECTIONS or not SLUG_RE.match(parts[1]):
        raise WebpubError(EXIT_USAGE, f"«{target}»: нужно <раздел>/<имя>, например mr/q3-report",
                          f"разделы: {', '.join(SECTIONS)}")
    return parts[0], parts[1]


def cmd_unpublish(args: argparse.Namespace) -> dict[str, Any]:
    section, name = parse_target(args.target)
    layout = Layout.load()
    existing = find_child(ls(layout[section]), name)
    if existing is None:
        raise WebpubError(EXIT_NOTFOUND, f"публикации {section}/{name} нет", "посмотрите webpub list")
    result = {"section": section, "name": name, "url": url_for(section, name),
              "archived_as": f"{section}--{name}--{stamp()}"}
    if args.dry_run:
        result["dry_run"] = True
        return result
    gdrive("mv", existing.file_id, layout[ARCHIVE])
    gdrive("rename", existing.file_id, result["archived_as"])
    say("Снято. С сайта исчезнет примерно через минуту; копия лежит в _archive.")
    return result


def cmd_cleanup(args: argparse.Namespace) -> dict[str, Any]:
    layout = Layout.load()
    moved = cleanup_staging(layout, dry_run=args.dry_run)
    return {"moved_to_archive": moved, "dry_run": args.dry_run,
            "older_than_days": STAGING_MAX_AGE.days}


# ---------------------------------------------------------------------------
# self-update
# ---------------------------------------------------------------------------


def dist_source() -> str:
    return os.environ.get("WEBPUB_DIST", DIST_URL).rstrip("/\\")


def fetch_dist_file(source: str, rel: str) -> bytes:
    """Файл выпуска: raw-адрес GitHub (только urllib) или локальная папка (WEBPUB_DIST, тесты)."""
    if not re.match(r"^https?://", source):
        try:
            return (Path(source) / rel).read_bytes()
        except OSError as e:
            raise WebpubError(EXIT_NETWORK, f"self-update: не прочитать {rel} в {source}: {e}") from e
    url = f"{source}/{rel}"
    try:
        with urllib.request.urlopen(url, timeout=30) as resp:
            return resp.read()
    except (urllib.error.URLError, OSError) as e:
        raise WebpubError(EXIT_NETWORK, f"self-update: не удалось скачать {url}: {e}",
                          "проверьте сеть (GitHub должен открываться) и повторите") from e


def parse_sums(text: str) -> dict[str, str]:
    sums: dict[str, str] = {}
    for line in text.splitlines():
        if line.strip():
            digest, rel = line.split(maxsplit=1)
            rel = rel.strip().lstrip("*")
            if rel.startswith(("/", "\\")) or ".." in Path(rel).parts:
                raise WebpubError(EXIT_DATA, f"self-update: странный путь в SHA256SUMS: {rel}")
            sums[rel] = digest.lower()
    return sums


def download_release(dest: Path) -> tuple[str, list[str]]:
    """Скачать выпуск в dest, сверить SHA256SUMS. Возвращает (версия выпуска, список файлов)."""
    source = dist_source()
    sums_raw = fetch_dist_file(source, "SHA256SUMS")
    sums = parse_sums(sums_raw.decode("utf-8", errors="replace"))
    for required in ("install.py", "webpub.py"):
        if required not in sums:
            raise WebpubError(EXIT_DATA, f"self-update: в SHA256SUMS выпуска нет {required}",
                              "выпуск старого формата — обновитесь вручную: python install.py из mr_web-published_dist")
    (dest / "SHA256SUMS").write_bytes(sums_raw)
    for rel, digest in sums.items():
        body = fetch_dist_file(source, rel)
        if hashlib.sha256(body).hexdigest() != digest:
            raise WebpubError(EXIT_DATA, f"self-update: {rel} не совпадает с SHA256SUMS — ничего не установлено",
                              "если выпуск вышел только что, GitHub мог отдать смесь старых и новых файлов: "
                              "повторите через 5 минут")
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(body)
    m = re.search(r'^VERSION = "([^"]+)"', (dest / "webpub.py").read_text(encoding="utf-8"), re.MULTILINE)
    if not m:
        raise WebpubError(EXIT_DATA, "self-update: в скачанном webpub.py нет VERSION")
    return m.group(1), sorted(sums)


def cmd_self_update(args: argparse.Namespace) -> dict[str, Any]:
    """Скачать выпуск, сверить суммы и версию, запустить его install.py (ставит поверх и обновляет скилл).
    Сбой сети или сумм — установленная версия не тронута: install.py запускается последним шагом."""
    with tempfile.TemporaryDirectory(prefix="webpub-update-") as tmp:
        available, files = download_release(Path(tmp))
        have, new = parse_version(VERSION), parse_version(available)
        newer = bool(have and new and new > have)
        result: dict[str, Any] = {"installed": VERSION, "available": available,
                                  "update_available": newer, "source": dist_source()}
        if args.check or not newer:
            result["updated"] = False
            return result
        say(f"Обновление webpub {VERSION} → {available} …")
        env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
        try:
            proc = subprocess.run([sys.executable, str(Path(tmp) / "install.py")], cwd=tmp, env=env,
                                  capture_output=True, text=True, encoding="utf-8", errors="replace",
                                  check=False)
        except OSError as e:
            raise WebpubError(70, f"self-update: не удалось запустить install.py: {e}") from e
        for line in (proc.stdout + proc.stderr).splitlines():
            say(line)
        if proc.returncode != 0:
            raise WebpubError(proc.returncode, f"self-update: install.py завершился с кодом {proc.returncode}",
                              "см. сообщения установщика выше: файлы могли обновиться, "
                              "но gdrive требует внимания (вход, диск webpub)")
        result["updated"] = True
        result["files"] = files
        return result


def cmd_list(args: argparse.Namespace) -> dict[str, Any]:
    layout = Layout.load()
    sections = [args.section] if args.section else list(SECTIONS)
    out: dict[str, list[dict[str, Any]]] = {}
    for s in sections:
        out[s] = [
            {"name": e.name, "modified": e.modified_time, "url": url_for(s, e.name)}
            for e in sorted(ls(layout[s]), key=lambda e: e.modified_time or "", reverse=True)
            if e.is_folder
        ]
    return {"sections": out}


# ---------------------------------------------------------------------------
# Вывод
# ---------------------------------------------------------------------------


def render_text(command: str, data: dict[str, Any]) -> str:
    if command == "publish":
        head = "Проверка (ничего не загружено)" if data.get("dry_run") else "Опубликовано"
        lines = [f"{head}: {data['url']}",
                 f"Видят: {data['visible_to']}",
                 (f"Файлов: {data['files']}, {data['size_mb']} МБ"
                  + ("; заменяет прежнюю версию (она уйдёт в _archive)" if data.get("replaces") else ""))]
        if data.get("staging_cleaned"):
            lines.append(f"Убрано из _staging в _archive (старше недели): {len(data['staging_cleaned'])}")
        return "\n".join(lines)
    if command == "unpublish":
        head = "Будет снято" if data.get("dry_run") else "Снято"
        return f"{head}: {data['url']} → _archive/{data['archived_as']}"
    if command == "list":
        lines = []
        for s, items in data["sections"].items():
            lines.append(f"{s}: {len(items)} — видят: {SECTIONS[s]}")
            for it in items:
                lines.append(f"  {it['url']}\t{(it['modified'] or '')[:16]}")
        return "\n".join(lines)
    if command == "cleanup":
        verb = "Будет перенесено" if data["dry_run"] else "Перенесено"
        if not data["moved_to_archive"]:
            return f"В _staging нет остатков старше {data['older_than_days']} дней"
        return "\n".join([f"{verb} в _archive: {len(data['moved_to_archive'])}",
                          *(f"  {n}" for n in data["moved_to_archive"])])
    if command == "self-update":
        if data["updated"]:
            return f"webpub обновлён: {data['installed']} → {data['available']}. Новая версия — со следующего запуска"
        if data["update_available"]:
            return f"Есть новая версия: {data['available']} (установлена {data['installed']}). Обновить: webpub self-update"
        if data["available"] == data["installed"]:
            return f"Установлена последняя версия: {data['installed']}"
        return f"Установлена {data['installed']}, в выпуске {data['available']} — обновлять нечего"
    if command == "check":
        status = "OK" if data["ok"] else "НЕ ГОТОВО"
        lines = [f"{status}: {data['folder']} — {data['files']} файлов, {data['size_mb']} МБ"]
        lines += [f"  ошибка: {e}" for e in data["errors"]]
        lines += [f"  предупреждение: {w}" for w in data["warnings"]]
        if data["skipped"]:
            lines.append(f"  пропущено: {', '.join(data['skipped'])}")
        if data.get("url"):
            lines.append(f"  адрес будет: {data['url']}")
        return "\n".join(lines)
    return json.dumps(data, ensure_ascii=False, indent=2)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="webpub", description="Публикация HTML на Web-Published")
    p.add_argument("--version", action="version", version=f"webpub {VERSION}")
    sub = p.add_subparsers(dest="command", required=True)

    pp = sub.add_parser("publish", help="опубликовать папку")
    pp.add_argument("folder")
    pp.add_argument("--section", required=True, choices=list(SECTIONS))
    pp.add_argument("--name", help="имя в адресе (по умолчанию — из названия папки)")
    pp.add_argument("--title", help="название в списке публикаций")
    pp.add_argument("--description", help="описание в списке публикаций")
    pp.add_argument("--dry-run", action="store_true", help="проверить и показать план, ничего не загружая")

    pu = sub.add_parser("unpublish", help="снять публикацию (перенос в _archive)")
    pu.add_argument("target", help="<раздел>/<имя>")
    pu.add_argument("--dry-run", action="store_true")

    pl = sub.add_parser("list", help="публикации по разделам")
    pl.add_argument("--section", choices=list(SECTIONS))

    pc = sub.add_parser("check", help="только локальная проверка папки")
    pc.add_argument("folder")
    pc.add_argument("--section", choices=list(SECTIONS))
    pc.add_argument("--name")

    pk = sub.add_parser("cleanup", help="перенести остатки прерванных публикаций из _staging в _archive")
    pk.add_argument("--dry-run", action="store_true")

    ps = sub.add_parser("self-update", help="обновить webpub и скилл из mr_web-published_dist")
    ps.add_argument("--check", action="store_true", help="только сообщить, есть ли новая версия")

    for sp in (pp, pu, pl, pc, pk, ps):
        sp.add_argument("--json", action="store_true", help="машинный вывод")
    return p


HANDLERS = {"publish": cmd_publish, "unpublish": cmd_unpublish, "list": cmd_list, "check": cmd_check,
            "cleanup": cmd_cleanup, "self-update": cmd_self_update}


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass
    args = build_parser().parse_args(argv)
    try:
        data = HANDLERS[args.command](args)
    except WebpubError as e:
        if args.json:
            print(json.dumps({"ok": False, "code": e.code, "error": e.message, "hint": e.hint},
                             ensure_ascii=False, indent=2))
        else:
            print(f"{e.code}: {e.message}" + (f" → {e.hint}" if e.hint else ""), file=sys.stderr)
        return e.code
    code = EXIT_USAGE if args.command == "check" and not data["ok"] else EXIT_OK
    if args.json:
        print(json.dumps({"ok": code == 0, "code": code, "data": data}, ensure_ascii=False, indent=2))
    else:
        print(render_text(args.command, data))
    return code


if __name__ == "__main__":
    sys.exit(main())
