# Web Publisher (workai-25.mr-group.ru): временный корневой сертификат сайта для тех, кто только смотрит страницы.
# Ставится только текущему пользователю Windows, права администратора не нужны. Python и webpub не нужны.
#
#   Поставить: irm https://raw.githubusercontent.com/nbspgit/mr_web-published_dist/main/cert/install-cert.ps1 | iex
#   Убрать:    & ([scriptblock]::Create((irm https://raw.githubusercontent.com/nbspgit/mr_web-published_dist/main/cert/install-cert.ps1))) remove
#
# Скрипт скачивает pilot-ca.crt из того же репозитория и ставит его, только если отпечаток SHA-256 совпал.
# Весь код — внутри блока & { }: в окне PowerShell не остаётся переменных, и окно не закрывается при ошибке.
& {
    $url = 'https://raw.githubusercontent.com/nbspgit/mr_web-published_dist/main/pilot-ca.crt'
    $name = 'Caddy Local Authority - 2026 ECC Root'
    $expected = '9B6B3AAAB6F1A2B9B805145EA80A5AF930EF864103D5E3F4907F70F6F14ECDA2'  # SHA-256 сертификата (DER)
    $remove = $args -contains 'remove'

    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    $file = Join-Path $env:TEMP 'web-publisher-ca.crt'
    try {
        Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $file -ErrorAction Stop
        $cert = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2 -ArgumentList $file
    } catch {
        Write-Host "  ⚠ Не удалось скачать сертификат: $($_.Exception.Message)" -ForegroundColor Yellow
        Write-Host '    Проверьте, что открывается github.com, и повторите команду.'
        return
    }
    $sha256 = [BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash($cert.RawData)) -replace '-', ''
    if ($sha256 -ne $expected) {
        Remove-Item $file -ErrorAction SilentlyContinue
        Write-Host '  ⚠ Скачанный сертификат не совпадает с ожидаемым — НЕ установлен. Напишите владельцу Web Publisher.' -ForegroundColor Yellow
        return
    }
    $sha1 = $cert.Thumbprint
    # Cert:\CurrentUser\Root показывает и сертификаты пользователя, и общие для компьютера
    $trusted = { @(Get-ChildItem Cert:\CurrentUser\Root | Where-Object { $_.Thumbprint -eq $sha1 }).Count -gt 0 }

    if ($remove) {
        if (-not (& $trusted)) {
            Write-Host '  ✓ Сертификат Web Publisher не установлен — убирать нечего'
        } else {
            $out = certutil -user -delstore Root $sha1 2>&1
            if (& $trusted) {
                Write-Host "  ⚠ Сертификат «$name» остался: его поставили для всего компьютера, убирает администратор." -ForegroundColor Yellow
            } else {
                Write-Host "  ✓ Сертификат «$name» удалён"
            }
        }
    } elseif (& $trusted) {
        Write-Host '  ✓ Сертификат Web Publisher уже установлен. Если браузер всё равно ругается — закройте все его окна и откройте снова.'
    } else {
        Write-Host '  … Windows покажет окно «Установить этот сертификат?» (Security Warning) — нажмите «Да» (Yes)'
        $out = certutil -user -addstore -f Root $file 2>&1
        if (& $trusted) {
            Write-Host '  ✓ Сертификат установлен. Закройте ВСЕ окна браузера и откройте его снова.' -ForegroundColor Green
            Write-Host '    Проверка: https://workai-25.mr-group.ru — предупреждения о сертификате быть не должно.'
        } else {
            Write-Host '  ⚠ Сертификат не установлен (нажали «Нет» или его запрещают политики компьютера).' -ForegroundColor Yellow
            Write-Host "    Ответ certutil: $(($out | Out-String).Trim())"
            Write-Host '    Повторите команду и нажмите «Да». Не помогло — напишите владельцу Web Publisher.'
        }
    }
    Remove-Item $file -ErrorAction SilentlyContinue
} @args
