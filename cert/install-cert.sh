#!/bin/bash
# Web Publisher (workai-25.mr-group.ru): временный корневой сертификат сайта для тех, кто только смотрит страницы.
# macOS, только текущему пользователю (связка «вход»), без sudo. Python и webpub не нужны.
#
#   Поставить: curl -fsSL https://raw.githubusercontent.com/nbspgit/mr_web-published_dist/main/cert/install-cert.sh | bash
#   Убрать:    curl -fsSL https://raw.githubusercontent.com/nbspgit/mr_web-published_dist/main/cert/install-cert.sh | bash -s -- --remove
#
# Скрипт скачивает pilot-ca.crt из того же репозитория и ставит его, только если отпечаток SHA-256 совпал.
set -euo pipefail

URL="${WEBPUB_CA_URL:-https://raw.githubusercontent.com/nbspgit/mr_web-published_dist/main/pilot-ca.crt}"
NAME="Caddy Local Authority - 2026 ECC Root"
EXPECTED="9B6B3AAAB6F1A2B9B805145EA80A5AF930EF864103D5E3F4907F70F6F14ECDA2"  # SHA-256 сертификата (DER)
KEYCHAIN="$HOME/Library/Keychains/login.keychain-db"

if [ "$(uname)" != "Darwin" ]; then
  echo "  ⚠ Этот скрипт для macOS. Windows: https://github.com/nbspgit/mr_web-published_dist/tree/main/cert"
  exit 1
fi

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
crt="$tmp/web-publisher-ca.crt"
if ! curl -fsSL "$URL" -o "$crt"; then
  echo "  ⚠ Не удалось скачать сертификат. Проверьте, что открывается github.com, и повторите команду."
  exit 1
fi
fingerprint() { openssl x509 -in "$crt" -outform der | shasum -a "$1" | awk '{print toupper($1)}'; }
if [ "$(fingerprint 256)" != "$EXPECTED" ]; then
  echo "  ⚠ Скачанный сертификат не совпадает с ожидаемым — НЕ установлен. Напишите владельцу Web Publisher."
  exit 1
fi
sha1="$(fingerprint 1)"
trusted() { security verify-cert -c "$crt" -p ssl >/dev/null 2>&1; }

if [ "${1:-}" = "--remove" ]; then
  if ! trusted; then
    echo "  ✓ Сертификат Web Publisher не установлен — убирать нечего"
    exit 0
  fi
  security remove-trusted-cert "$crt" >/dev/null 2>&1 || true
  security delete-certificate -Z "$sha1" "$KEYCHAIN" >/dev/null 2>&1 || true
  if trusted; then
    echo "  ⚠ Сертификат «$NAME» остался: его поставили для всего Mac. Убрать:"
    echo "    sudo security delete-certificate -Z $sha1 /Library/Keychains/System.keychain"
  else
    echo "  ✓ Сертификат «$NAME» удалён"
  fi
  exit 0
fi

if trusted; then
  echo "  ✓ Сертификат Web Publisher уже установлен. Если браузер всё равно ругается — закройте его полностью (Cmd+Q) и откройте снова."
  exit 0
fi
echo "  … macOS попросит пароль от учётной записи (или Touch ID): он нужен, чтобы доверять сертификату"
if security add-trusted-cert -r trustRoot -k "$KEYCHAIN" "$crt" && trusted; then
  echo "  ✓ Сертификат установлен. Закройте браузер полностью (Cmd+Q) и откройте снова."
  echo "    Проверка: https://workai-25.mr-group.ru — предупреждения о сертификате быть не должно."
else
  echo "  ⚠ Сертификат не установлен (отменили окно с паролем?). Повторите команду; не помогло — напишите владельцу Web Publisher."
  exit 1
fi
