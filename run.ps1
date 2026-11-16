Set-Location -Path $PSScriptRoot

Write-Host "패키지 확인 중..."
py -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) {
    Write-Host "py 가 없으면 python 으로 재시도합니다."
    python -m pip install -r requirements.txt
}

if (-not $env:DISCORD_TOKEN -or $env:DISCORD_TOKEN.Trim() -eq "") {
    $tokenFile = Join-Path $PSScriptRoot "token.txt"
    if (Test-Path $tokenFile) {
        $env:DISCORD_TOKEN = (Get-Content -Path $tokenFile -Raw).Trim()
    }
}

if (-not $env:DISCORD_TOKEN -or $env:DISCORD_TOKEN.Trim() -eq "") {
    Write-Host ""
    Write-Host "봇 토큰이 필요합니다. Developer Portal > Bot > Reset Token / View Token"
    $env:DISCORD_TOKEN = (Read-Host "토큰을 붙여넣으세요").Trim()
}

Write-Host ""
Write-Host "봇 시작. 이 창을 닫으면 오프라인이 됩니다."
Write-Host "성공하면 아래처럼 보여야 합니다:  로그인: 봇이름 | 서버 N개"
Write-Host ""

py bot.py
if ($LASTEXITCODE -ne 0) {
    python bot.py
}
