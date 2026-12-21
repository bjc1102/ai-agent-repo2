$ErrorActionPreference = 'Stop'
$phoenixStorage = Join-Path $PSScriptRoot 'output/phoenix'
New-Item -ItemType Directory -Path $phoenixStorage -Force | Out-Null
$env:PHOENIX_WORKING_DIR = $phoenixStorage
$env:PHOENIX_HOST = '127.0.0.1'
$env:PHOENIX_PORT = '6006'
$env:PHOENIX_GRPC_PORT = '14317'
$env:PHOENIX_ALLOW_EXTERNAL_RESOURCES = 'false'
$env:PHOENIX_DISABLE_MODEL_COST_AUTO_UPDATE = 'true'
& (Join-Path $PSScriptRoot '.venv/Scripts/phoenix.exe') serve
exit $LASTEXITCODE

