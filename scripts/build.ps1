<#
.SYNOPSIS
  Builds the native client DLL and packages the Blender extension zip.
.EXAMPLE
  .\scripts\build.ps1                 # build + package into dist\
  .\scripts\build.ps1 -SkipPackage    # only build the DLL
#>
param(
    [string]$Blender = "C:\Program Files\Blender Foundation\Blender 5.3\blender.exe",
    [string]$Config = "Release",
    [string]$BuildDir = "",
    [switch]$SkipPackage
)
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent

$vsRoot = & "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe" -latest -products * -property installationPath
if (-not $vsRoot) { throw "Visual Studio with the C++ workload was not found." }
$vcvars = Join-Path $vsRoot "VC\Auxiliary\Build\vcvars64.bat"
$cmakeDir = Join-Path $vsRoot "Common7\IDE\CommonExtensions\Microsoft\CMake"
$buildDir = if ($BuildDir) { [System.IO.Path]::GetFullPath($BuildDir) } else { Join-Path $root "build" }

$env:PATH = "$cmakeDir\CMake\bin;$cmakeDir\Ninja;" + $env:PATH
$cmd = "call `"$vcvars`" >nul && " +
       "cmake -S `"$root`" -B `"$buildDir`" -G Ninja -DCMAKE_BUILD_TYPE=$Config && cmake --build `"$buildDir`""
& $env:ComSpec /c $cmd
if ($LASTEXITCODE -ne 0) { throw "Native build failed." }

$libDir = Join-Path $root "addon\lib"
New-Item -ItemType Directory -Force $libDir | Out-Null
Copy-Item (Join-Path $buildDir "streamline_client.dll") $libDir -Force

if (-not $SkipPackage) {
    $dist = Join-Path $root "dist"
    New-Item -ItemType Directory -Force $dist | Out-Null
    & $Blender --command extension build --source-dir (Join-Path $root "addon") --output-dir $dist
    if ($LASTEXITCODE -ne 0) { throw "Extension packaging failed." }
}
