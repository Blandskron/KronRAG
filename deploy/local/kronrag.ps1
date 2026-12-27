# Arranca KronRAG para un proyecto, crea su base de conocimiento y escribe app.env.
#   powershell -ExecutionPolicy Bypass -File kronrag.ps1 miapp tu@correo.org    la primera vez
#   powershell -ExecutionPolicy Bypass -File kronrag.ps1                        después
#   powershell -ExecutionPolicy Bypass -File kronrag.ps1 cargar <carpeta>       sube lo nuevo y lo
#       cambiado; con --delete, borra lo que ya no está, y con --dry-run solo lo dice
# Con el puerto 8060 ocupado, la primera vez: $env:KRONRAG_PORT = "8070"
param([string]$Proyecto = "", [string]$Correo = "")
$ErrorActionPreference = "Stop"
$carpeta = $null
if ($Proyecto -eq "cargar") {
    if (-not $Correo -or -not (Test-Path $Correo -PathType Container)) {
        Write-Output "Uso: kronrag.ps1 cargar <carpeta> [--delete] [--dry-run]"
        exit 1
    }
    $carpeta = Get-Item $Correo
    $Proyecto = $Correo = ""
}
Set-Location $PSScriptRoot

if ($carpeta -and -not (Test-Path app.env)) {
    Write-Output "Falta app.env: arranca antes con kronrag.ps1 <proyecto> <correo>."
    exit 1
}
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
if ($carpeta) {
    docker compose run --rm --no-deps -T -v "$($carpeta.FullName):/carga:ro" `
        -e KRONRAG_API_KEY -e KRONRAG_BASE kronrag `
        load /carga --url http://kronrag:8060 --prefix $carpeta.Name @args
    exit $LASTEXITCODE
}
# Con cmd: la tubería de PowerShell cambiaría la codificación de los dos archivos.
$orden = "docker compose exec -T -e KRONRAG_API_KEY -e KRONRAG_BASE kronrag python -"
if ($Proyecto) { $orden += " $Proyecto $Correo" }
cmd /c "$orden < preparar.py > app.env.nuevo"
if ($LASTEXITCODE -ne 0) { Remove-Item app.env.nuevo; exit 1 }
Move-Item app.env.nuevo app.env -Force
Write-Output "Listo: app.env."
