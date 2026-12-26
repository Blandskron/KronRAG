# Arranca KronRAG para un proyecto, crea su base de conocimiento y escribe app.env.
#   powershell -ExecutionPolicy Bypass -File kronrag.ps1 miapp tu@correo.org    la primera vez
#   powershell -ExecutionPolicy Bypass -File kronrag.ps1                        después
# Con el puerto 8060 ocupado, la primera vez: $env:KRONRAG_PORT = "8070"
param([string]$Proyecto = "", [string]$Correo = "")
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$nueva = -not (Test-Path .env)
if ($nueva -or $Proyecto -or $Correo) {
    if ($Proyecto -cnotmatch '^[a-z0-9][a-z0-9-]*$' -or $Correo -notmatch '^[^@\s"&|<>^%]+@[^@\s"&|<>^%]+$') {
        Write-Output "Uso: kronrag.ps1 <proyecto> <correo>. El proyecto, en minúsculas y con guiones."
        exit 1
    }
}
if ($nueva) {
    $puerto = if ($env:KRONRAG_PORT) { $env:KRONRAG_PORT } else { "8060" }
    $azar = New-Object byte[] 24
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($azar)
    $clave = -join ($azar | ForEach-Object { $_.ToString("x2") })
    $texto = "COMPOSE_PROJECT_NAME=$Proyecto-kronrag`nKRONRAG_DB_PASSWORD=$clave`n" +
        "KRONRAG_PORT=$puerto`nKRONRAG_PUBLIC_URL=http://localhost:$puerto`n"
    [IO.File]::WriteAllText((Join-Path $PSScriptRoot ".env"), $texto)
}

# Lo que ya había, para comprobarlo en lugar de crear otra clave.
foreach ($nombre in "KRONRAG_API_KEY", "KRONRAG_BASE") {
    $valor = ""
    if (Test-Path app.env) {
        $linea = Get-Content app.env | Where-Object { $_.StartsWith("$nombre=") } | Select-Object -First 1
        if ($linea) { $valor = $linea.Substring($nombre.Length + 1) }
    }
    [Environment]::SetEnvironmentVariable($nombre, $valor)
}

docker compose up --detach --wait --no-build
if ($LASTEXITCODE -ne 0) { exit 1 }
# Con cmd: la tubería de PowerShell cambiaría la codificación de los dos archivos.
$orden = "docker compose exec -T -e KRONRAG_API_KEY -e KRONRAG_BASE kronrag python -"
if ($Proyecto) { $orden += " $Proyecto $Correo" }
cmd /c "$orden < preparar.py > app.env.nuevo"
if ($LASTEXITCODE -ne 0) { Remove-Item app.env.nuevo; exit 1 }
Move-Item app.env.nuevo app.env -Force
Write-Output "Listo: app.env."
