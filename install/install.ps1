# Installs qr, the Quiet Robot command line, on Windows:
#
#   irm https://quietrobot.ai/install.ps1 | iex
#
# It downloads the standalone qr.exe from the latest GitHub release of
# Quiet-Robot/sandboxes-sdk, checks it against the release's SHA256SUMS.txt,
# puts it in %LOCALAPPDATA%\Programs\quietrobot and adds that folder to your
# PATH. No administrator rights and no Python are needed.
#
# Settings (environment variables):
#   $env:QR_VERSION = "0.3.0"        a version instead of the latest
#   $env:QR_INSTALL_DIR = "C:\tools" where to put qr.exe
#   $env:QR_NO_MODIFY_PATH = "1"     don't change your PATH

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

$repo = "Quiet-Robot/sandboxes-sdk"
$dir = if ($env:QR_INSTALL_DIR) { $env:QR_INSTALL_DIR } else { Join-Path $env:LOCALAPPDATA "Programs\quietrobot" }
# Windows on Arm runs the x64 build.
$asset = "qr-windows-x64.exe"
$base = if ($env:QR_VERSION) { "https://github.com/$repo/releases/download/v$($env:QR_VERSION.TrimStart('v'))" } else { "https://github.com/$repo/releases/latest/download" }

$tmp = Join-Path ([IO.Path]::GetTempPath()) ("qr-install-" + [Guid]::NewGuid())
New-Item -ItemType Directory -Path $tmp | Out-Null
try {
  Write-Host "Downloading $asset..."
  Invoke-WebRequest -UseBasicParsing -Uri "$base/$asset" -OutFile (Join-Path $tmp "qr.exe")
  Invoke-WebRequest -UseBasicParsing -Uri "$base/SHA256SUMS.txt" -OutFile (Join-Path $tmp "SHA256SUMS.txt")

  $want = $null
  foreach ($line in Get-Content (Join-Path $tmp "SHA256SUMS.txt")) {
    $parts = $line -split '\s+'
    if ($parts.Length -ge 2 -and $parts[1].TrimStart('*') -eq $asset) { $want = $parts[0].ToLower() }
  }
  if (-not $want) { throw "$asset isn't listed in SHA256SUMS.txt" }
  $got = (Get-FileHash -Algorithm SHA256 (Join-Path $tmp "qr.exe")).Hash.ToLower()
  if ($want -ne $got) { throw "Checksum mismatch for $asset (expected $want, got $got). Nothing was installed." }

  New-Item -ItemType Directory -Force -Path $dir | Out-Null
  Move-Item -Force (Join-Path $tmp "qr.exe") (Join-Path $dir "qr.exe")
} finally {
  Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
}

$version = & (Join-Path $dir "qr.exe") --version
Write-Host "Installed $version at $dir\qr.exe"

$userPath = [Environment]::GetEnvironmentVariable("Path", "User")
if (-not (($userPath -split ';') -contains $dir)) {
  if ($env:QR_NO_MODIFY_PATH -eq "1") {
    Write-Host "Add $dir to your PATH to run qr from anywhere."
  } else {
    $newPath = if ($userPath) { "$userPath;$dir" } else { $dir }
    [Environment]::SetEnvironmentVariable("Path", $newPath, "User")
    $env:Path = "$env:Path;$dir"
    Write-Host "Added $dir to your PATH. New terminals pick it up; this one already has it."
  }
}

Write-Host ""
Write-Host "Next:  qr login      (signs in with your browser)"
Write-Host "Then:  qr run -- echo hello"
