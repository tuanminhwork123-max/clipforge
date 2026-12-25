$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$BinDir = Join-Path $RepoRoot "bin"
$TempDir = Join-Path ([System.IO.Path]::GetTempPath()) ("clipforge-ffmpeg-" + [guid]::NewGuid().ToString("N"))
$ZipPath = Join-Path $TempDir "ffmpeg-release-essentials.zip"
$ExtractDir = Join-Path $TempDir "extracted"
$DownloadUrl = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"

New-Item -ItemType Directory -Force -Path $BinDir | Out-Null
New-Item -ItemType Directory -Force -Path $TempDir | Out-Null

try {
    Write-Host "Downloading portable FFmpeg from $DownloadUrl ..."
    Invoke-WebRequest -Uri $DownloadUrl -OutFile $ZipPath -UseBasicParsing

    Write-Host "Extracting archive..."
    Expand-Archive -Path $ZipPath -DestinationPath $ExtractDir -Force

    $ffmpegExe = Get-ChildItem -Path $ExtractDir -Filter "ffmpeg.exe" -Recurse | Select-Object -First 1
    $ffprobeExe = Get-ChildItem -Path $ExtractDir -Filter "ffprobe.exe" -Recurse | Select-Object -First 1

    if (-not $ffmpegExe -or -not $ffprobeExe) {
        throw "Could not find ffmpeg.exe and ffprobe.exe inside the downloaded archive."
    }

    Copy-Item -Path $ffmpegExe.FullName -Destination (Join-Path $BinDir "ffmpeg.exe") -Force
    Copy-Item -Path $ffprobeExe.FullName -Destination (Join-Path $BinDir "ffprobe.exe") -Force

    Write-Host "Portable FFmpeg installed to $BinDir"
    & (Join-Path $BinDir "ffmpeg.exe") -version | Select-Object -First 2
}
finally {
    if (Test-Path $TempDir) {
        Remove-Item -Path $TempDir -Recurse -Force -ErrorAction SilentlyContinue
    }
}
