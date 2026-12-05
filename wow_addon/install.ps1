# AH Trader addon - install + data update for the gaming PC.
#
# First install (PowerShell):
#   irm https://zimmema3.github.io/wow-ah-trader/addon/install.ps1 | iex
# It copies the addon into every Classic-type WoW folder it finds and registers a Windows
# scheduled task that refreshes the data file every 30 minutes (the game reads it on login or /reload).
#
#   -WowPath "D:\Games\World of Warcraft\_classic_era_"   use this game folder instead of searching
#   -NoSchedule                                          only install/update, no scheduled task
#   -Uninstall                                           remove the scheduled task
param([string]$WowPath = "", [switch]$NoSchedule, [switch]$Uninstall)

$ErrorActionPreference = "Stop"
$Base = "https://zimmema3.github.io/wow-ah-trader/addon"
$Home_ = Join-Path $env:LOCALAPPDATA "AHTrader"
$TaskName = "AHTrader update"
New-Item -ItemType Directory -Force $Home_ | Out-Null
$Log = Join-Path $Home_ "update.log"
function Write-Log($m) { $line = "$(Get-Date -Format s) $m"; Write-Host $line; Add-Content -Path $Log -Value $line -Encoding utf8 }

if ($Uninstall) {
    schtasks /Delete /TN $TaskName /F | Out-Null
    Write-Log "scheduled task removed (the addon folder stays in Interface\AddOns\AHTrader)"
    return
}

# remember the game folder between runs
$cfgFile = Join-Path $Home_ "wowpath.txt"
if (-not $WowPath -and (Test-Path $cfgFile)) { $WowPath = (Get-Content $cfgFile -Raw).Trim() }

function Find-AddonDirs {
    if ($WowPath) {
        $p = $WowPath.TrimEnd('\')
        if (Test-Path (Join-Path $p "Interface")) { return ,(Join-Path $p "Interface\AddOns") }
        return Get-ChildItem -Path $p -Directory -Filter "_*_" -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -notmatch "retail|ptr|beta|xptr" } |
            ForEach-Object { Join-Path $_.FullName "Interface\AddOns" }
    }
    $roots = @()
    foreach ($d in Get-PSDrive -PSProvider FileSystem) {
        foreach ($sub in "Program Files (x86)\World of Warcraft", "Program Files\World of Warcraft",
                         "World of Warcraft", "Games\World of Warcraft", "Battle.net\World of Warcraft") {
            $r = Join-Path $d.Root $sub
            if (Test-Path $r) { $roots += $r }
        }
    }
    $roots | ForEach-Object {
        Get-ChildItem -Path $_ -Directory -Filter "_*_" -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -notmatch "retail|ptr|beta|xptr" -and (Test-Path (Join-Path $_.FullName "WTF")) } |
            ForEach-Object { Join-Path $_.FullName "Interface\AddOns" }
    }
}

$dirs = @(Find-AddonDirs | Select-Object -Unique)
if (-not $dirs.Count) {
    Write-Log "WoW folder not found. Run again with -WowPath ""C:\...\World of Warcraft\_classic_era_"" (the folder with Wow*.exe)"
    return
}

$zip = Join-Path $Home_ "AHTrader.zip"
Invoke-WebRequest -Uri "$Base/AHTrader.zip?t=$([DateTimeOffset]::UtcNow.ToUnixTimeSeconds())" -OutFile $zip -UseBasicParsing
foreach ($addons in $dirs) {
    New-Item -ItemType Directory -Force $addons | Out-Null
    Expand-Archive -Path $zip -DestinationPath $addons -Force
    Write-Log "updated $addons\AHTrader"
}
if ($WowPath) { Set-Content -Path $cfgFile -Value $WowPath -Encoding utf8 }

if (-not $NoSchedule) {
    # keep a copy of this script locally and let Windows run it every 30 minutes (hidden window)
    $self = Join-Path $Home_ "install.ps1"
    Invoke-WebRequest -Uri "$Base/install.ps1" -OutFile $self -UseBasicParsing
    $cmd = "powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$self`" -NoSchedule"
    schtasks /Create /TN $TaskName /SC MINUTE /MO 30 /TR $cmd /F | Out-Null
    Write-Log "scheduled task '$TaskName' runs every 30 min (remove: add -Uninstall)"
    Write-Host ""
    Write-Host "Hotovo. Ve hre: /reload (nebo prihlaseni), u aukce tlacitko 'AH Trader' nebo /aht." -ForegroundColor Green
}
