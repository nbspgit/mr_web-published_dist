# mr_web-published_dist

Установщик клиента публикации `webpub` и скилла `web-publish` для Claude Code.
Публикует папку с `index.html` на внутренний сайт Web-Published с входом через Google.

## Условия

- Установлен `gdrive` 0.7.0+ ([mr-gdrive-dist](https://github.com/nbspgit/mr-gdrive-dist)), выполнен вход,
  подключён диск `web` (приходит с `gdrive self-update`).
- Публикуют только участники MR.

## Установка и обновление

```bash
python install.py
```

- проверяет файлы по `SHA256SUMS`;
- кладёт `webpub.py` в `%LOCALAPPDATA%\webpub` (Windows) или `~/.local/share/webpub` (macOS);
- добавляет команду `webpub` в PATH;
- ставит скилл в `~/.claude/skills/web-publish`;
- проверяет, что `gdrive` видит диск `web`.

Обновление — скачать свежую версию и запустить `python install.py` ещё раз. Удаление — `python install.py --uninstall`.

## Использование

```bash
webpub check <папка> --section mr
webpub publish <папка> --section mr --title "Отчёт Q3"
webpub list
webpub unpublish mr/otchet-q3
```

Обычно команды запускает Claude через скилл `web-publish`.
