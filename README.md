# mr_web-published_dist

Установщик клиента публикации `webpub` и скилла `web-publish` для Claude Code.
Публикует папку с `index.html` на внутренний сайт Web Publisher (workai-25.mr-group.ru) с входом через Google.

> **Только смотрите страницы и браузер пишет «Подключение не защищено»?** `webpub` ставить не нужно:
> поставьте один сертификат одной командой — **[cert/](cert/)** (Windows и macOS, без прав администратора).

## Условия

- Установлен `gdrive` 0.7.0+ ([mr-gdrive-dist](https://github.com/nbspgit/mr-gdrive-dist)), выполнен вход.
  Диск `webpub` (в gdrive до 0.8.0 — `web`) установщик проверяет сам: если он не подключён, предлагает `gdrive drives-update`.
  С gdrive 0.7.1 папка грузится одним параллельным вызовом (300 файлов — около минуты), на 0.7.0 — по файлу
  (~2,5 с на файл).
- Публикуют только участники MR.

## Установка и обновление

**На RDP (Windows) — пошагово: [INSTALL-windows.md](INSTALL-windows.md).**

Достаточно одного `install.py`: остальные файлы он скачивает сам. macOS:

```bash
curl -fsSL https://raw.githubusercontent.com/nbspgit/mr_web-published_dist/main/install.py -o /tmp/webpub-install.py
~/.local/share/gdrive/venv/bin/python /tmp/webpub-install.py
```

Из клона этого репозитория — `python install.py`. Установщик:

- если рядом нет остальных файлов — скачивает выпуск отсюда во временную папку и запускает его `install.py`;
- проверяет файлы по `SHA256SUMS`;
- кладёт `webpub.py` в `%LOCALAPPDATA%\webpub` (Windows) или `~/.local/share/webpub` (macOS);
- добавляет команду `webpub` в PATH;
- ставит скилл в `~/.claude/skills/web-publish`;
- ставит пилотный корневой сертификат сайта (`pilot-ca.crt`) в хранилище **текущего пользователя**, без прав администратора:
  на macOS система попросит пароль, на Windows спросит «Установить этот сертификат?» — нажмите «Да». После этого
  закройте браузер полностью и откройте снова (Firefox использует своё хранилище, ему сертификат не ставится).
  Не нужен — `python install.py --no-cert`; убрать — `python install.py --remove-cert`.
  Тем, кто только смотрит страницы, — тот же сертификат без `webpub`: [cert/](cert/);
- проверяет вход в `gdrive` и диск `webpub`; если диск не подключён, спрашивает и запускает `gdrive drives-update`;
- оставляет свою копию в каталоге установки — для удаления.

Обновление — `webpub self-update` (с версии 0.3.0): скачивает выпуск отсюда, сверяет `SHA256SUMS` и
запускает его `install.py`; `webpub self-update --check` только сообщает, есть ли новая версия.
Можно и вручную: запустить установщик ещё раз.
Удаление — `install.py --uninstall` из каталога установки (`%LOCALAPPDATA%\webpub` или `~/.local/share/webpub`).

## Использование

```bash
webpub check <папка> --section mr
webpub publish <папка> --section mr --title "Отчёт Q3"
webpub list
webpub unpublish mr/otchet-q3
```

Обычно команды запускает Claude через скилл `web-publish`.
