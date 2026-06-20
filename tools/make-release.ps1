# Create a GitHub release and upload the built .exe as an asset.
# Usage:  powershell -ExecutionPolicy Bypass -File tools\make-release.ps1 [-Tag v1.1.0]
# Reuses the token Git Credential Manager already stored for github.com (falls
# back to a secure prompt). The token is never written to disk or echoed.
# Run this AFTER pushing main, so the tag lands on the pushed commit.
param([string]$Tag = "v1.1.0")

$ErrorActionPreference = "Stop"

$owner = "absentwiz"
$repo  = "AddressMapper"
$tag   = $Tag
$name  = "AddressMapper $tag"
$exe   = Join-Path $PSScriptRoot "..\dist\AddressMapper.exe"

if (-not (Test-Path $exe)) { throw "Build first: dist\AddressMapper.exe not found. Run build.ps1." }
$exe = (Resolve-Path $exe).Path

# Prefer the token Git Credential Manager already stored for github.com (saved
# during your first push), so there's nothing new to type or store. Fall back to
# a secure prompt if none is cached.
$pat = $null
$prevPrompt = $env:GIT_TERMINAL_PROMPT
$env:GIT_TERMINAL_PROMPT = '0'   # don't let the probe trigger an interactive prompt
try {
    # Feed the query via a temp file + cmd redirection: piping multi-line stdin
    # to a native exe is unreliable in Windows PowerShell, and PS 5.1 has no '<'.
    $tmp = New-TemporaryFile
    [IO.File]::WriteAllText($tmp.FullName, "protocol=https`nhost=github.com`n`n",
                            (New-Object Text.UTF8Encoding $false))
    $filled = cmd /c "git -c credential.interactive=false credential fill < `"$($tmp.FullName)`"" 2>$null
    Remove-Item $tmp.FullName -ErrorAction SilentlyContinue
    $line = $filled | Select-String '^password=' | Select-Object -First 1
    if ($line) { $pat = $line.Line.Substring(9) }
} catch { }
finally { $env:GIT_TERMINAL_PROMPT = $prevPrompt }

if ($pat) {
    Write-Host "Using the GitHub token stored by Git Credential Manager."
} else {
    $sec = Read-Host "GitHub Personal Access Token" -AsSecureString
    $pat = [Runtime.InteropServices.Marshal]::PtrToStringAuto(
            [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec))
}

$headers = @{
    Authorization          = "Bearer $pat"
    Accept                 = "application/vnd.github+json"
    "User-Agent"           = "AddressMapper-release"
    "X-GitHub-Api-Version" = "2022-11-28"
}

$body = @{
    tag_name   = $tag
    name       = $name
    body       = "Single-file Windows build of AddressMapper. Download AddressMapper.exe below; no install needed."
    draft      = $false
    prerelease = $false
} | ConvertTo-Json

Write-Host "Creating release $tag ..."
$rel = Invoke-RestMethod -Method Post -ContentType "application/json" `
    -Uri "https://api.github.com/repos/$owner/$repo/releases" -Headers $headers -Body $body

Write-Host "Uploading AddressMapper.exe ..."
$uploadUrl = "https://uploads.github.com/repos/$owner/$repo/releases/$($rel.id)/assets?name=AddressMapper.exe"
$bytes = [IO.File]::ReadAllBytes($exe)
$asset = Invoke-RestMethod -Method Post -ContentType "application/octet-stream" `
    -Uri $uploadUrl -Headers $headers -Body $bytes

Write-Host ""
Write-Host "Done."
Write-Host "Release: $($rel.html_url)"
Write-Host "Asset:   $($asset.browser_download_url)"
