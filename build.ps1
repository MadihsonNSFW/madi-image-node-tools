# Zips the add-on into an installable Blender extension package.
# The version comes from blender_manifest.toml, so there is one place to bump it.

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Definition
$addon = Join-Path $root "madi_relink_image"

$manifest = Get-Content (Join-Path $addon "blender_manifest.toml") -Raw
if ($manifest -notmatch '(?m)^version\s*=\s*"([^"]+)"') {
    throw "No version found in blender_manifest.toml"
}
$version = $Matches[1]

# Stale bytecode would otherwise ship inside the zip.
Get-ChildItem -Path $addon -Recurse -Directory -Filter "__pycache__" |
    Remove-Item -Recurse -Force

$out = Join-Path $root "madi_image_tools_v$version.zip"
if (Test-Path $out) { Remove-Item $out -Force }
Compress-Archive -Path $addon -DestinationPath $out

Write-Host "Built $out"
