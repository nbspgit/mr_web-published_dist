# mr_web-published_dist

Установщик клиента публикации `webpub` и скилла `web-publish` для Claude Code.
Публикует папку с `index.html` на внутренний сайт Web-Published с входом через Google.

## Условия

- Установлен `gdrive` 0.7.0+ ([mr-gdrive-dist](https://github.com/nbspgit/mr-gdrive-dist)), выполнен вход,
  подключён диск `web`: приходит с `gdrive self-update`; после обновления с 0.6.x — повторный `gdrive self-update`
  (0.7.2+) или `gdrive drives-update`. С gdrive 0.7.1 папка грузится одним параллельным
  вызовом (300 файлов — около минуты), на 0.7.0 — по файлу (~2,5 с на файл).
- Публикуют только участники MR.

## Установка и обновление

**На RDP (Windows) — пошагово: [INSTALL-windows.md](INSTALL-windows.md).**

```bash
python install.py
```

- проверяет файлы по `SHA256SUMS`;
- кладёт `webpub.py` в `%LOCALAPPDATA%\webpub` (Windows) или `~/.local/share/webpub` (macOS);
- добавляет команду `webpub` в PATH;
- ставит скилл в `~/.claude/skills/web-publish`;
- ставит пилотный корневой сертификат сайта (`pilot-ca.crt`) в хранилище **текущего пользователя**, без прав администратора:
  на macOS система попросит пароль, на Windows спросит «Установить этот сертификат?» — нажмите «Да». После этого
  закройте браузер полностью и откройте снова (Firefox использует своё хранилище, ему сертификат не ставится).
  Не нужен — `python install.py --no-cert`; убрать — `python install.py --remove-cert`;
- проверяет, что `gdrive` видит диск `web`.

Обновление — `webpub self-update` (с версии 0.3.0): скачивает выпуск отсюда, сверяет `SHA256SUMS` и
запускает его `install.py`; `webpub self-update --check` только сообщает, есть ли новая версия.
Можно и вручную: скачать свежую версию и запустить `python install.py` ещё раз.
Удаление — `python install.py --uninstall`.

## Использование

```bash
webpub check <папка> --section mr
webpub publish <папка> --section mr --title "Отчёт Q3"
webpub list
webpub unpublish mr/otchet-q3
```

Обычно команды запускает Claude через скилл `web-publish`.
