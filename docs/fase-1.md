# Fase 1 · Instalar y recoger datos en Windows

## Instalación limpia

1. Instala Python de 64 bits desde [python.org](https://www.python.org/downloads/windows/).
   Marca **Add python.exe to PATH** e instala el lanzador de Python. Abre otra
   ventana de PowerShell y comprueba que `py --version` devuelve Python 3.11 o superior.
   Se ha probado la ejecución en Windows x64 con Python 3.14.
2. Descomprime el proyecto en una carpeta corta con permiso de escritura, por ejemplo
   `D:\Albion`. Ajusta únicamente la primera línea si lo guardaste en otra carpeta.
3. Ejecuta las órdenes siguientes desde PowerShell. Crea el entorno una sola vez.

```powershell
Set-Location 'D:\Albion'
py --version
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --only-binary=:all: -r requirements.txt
python -m pip check
python -m pytest -q
```

Se espera `No broken requirements found` y una línea final con pruebas superadas.
La instalación usa paquetes precompilados. No requiere compilador, Docker ni WSL.
Si PowerShell impide activar scripts, puedes permitir scripts locales solo en esa ventana.

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned
.\.venv\Scripts\Activate.ps1
```

También puedes omitir la activación y sustituir `python` por
`.\.venv\Scripts\python.exe` en cada orden. Para usar CMD desde PowerShell,
ejecuta `cmd.exe /K ".venv\Scripts\activate.bat"`. Las órdenes que empiezan por
`python` sirven en ambas consolas.

## Primera carga

```powershell
python scripts\catalog.py
python scripts\backfill.py --days 30
python scripts\collect.py
.\iniciar_app.bat
```

El catálogo imprime los recuentos de fichas y recetas y debe resolver la chaqueta
T4.3 como `T4_ARMOR_LEATHER_SET1@3`. El historial muestra filas procesadas de oro,
ventas diarias y horarias. El último comando de recogida añade precios de compra y
venta, `data\frescura.csv` para Excel y `data\collector.log`. Las filas procesadas
incluyen las actualizaciones. Si se repite una respuesta desde caché conserva la
misma fecha y no duplica las claves. Los huecos en el historial dependen de la fuente.

Abre la dirección local indicada por Streamlit, normalmente
[127.0.0.1:8501](http://127.0.0.1:8501). El doble clic en `iniciar_app.bat`
también funciona tras instalar las dependencias. En **Estado y calidad de los datos**
puedes hacer la primera carga con **Descargar historial y capturar**. Al buscar un objeto
confirma la coincidencia para incluir sus ingredientes directos en esa consulta.
Si buscas antes de la primera carga, descarga el catálogo con el botón correspondiente.

## Ajustes y operación

El recolector lee `config\settings.yaml` y de inicio consulta 37 objetos, las ocho
plazas de Europa y calidad 1. Para ampliar la lista recurrente, añade los ID a
`collection.items` y reinicia Streamlit. Las consultas puntuales no alteran el YAML.

```powershell
python scripts\catalog.py --refresh
python scripts\backfill.py --days 14 --items T4_LEATHER T4_HIDE --cities Martlock "Fort Sterling" --qualities 1
python scripts\collect.py --items "T4_ARMOR_LEATHER_SET1@3" --qualities 1 2 3 4 5
Get-Content .\data\collector.log -Tail 6
Import-Csv .\data\frescura.csv -Delimiter ';' | Select-Object -First 5
```

El informe corresponde a la última selección. Por defecto considera frescas las observaciones
de hasta 12 horas. La aplicación con perfiles usa el límite del jugador. Los tiempos se
guardan en UTC con precisión de segundo. El recolector periódico actualiza hoy y dos días
previos, ampliando el intervalo tras una interrupción de la misma selección. Los históricos
se dividen en ventanas de hasta 30 días. La auditoría conserva los fallos parciales. Repite
la orden después de un error. No hay que borrar la base.

Los precios, la auditoría y los perfiles se guardan en `data\albion.sqlite3`.
La caché de la API tiene su propio archivo de SQLite. Los volcados comprimidos del
catálogo se conservan en `data\catalog`. El cliente usa compresión, lotes de hasta 25
objetos y 3800 caracteres de URL, una pausa mínima configurada en 1,1 segundos entre
peticiones de esta instalación, caché de 60 segundos y reintentos con espera exponencial.
Ante HTTP 429 respeta la pausa del servidor. Consulta los
[límites europeos vigentes](https://europe.albion-online-data.com/api-docs).

## Recolección periódica

Para una captura manual basta el doble clic en `iniciar_recolector.bat`.
Para usar el Programador de tareas de Windows sin dejar abierta la aplicación sigue estos pasos.

1. Abre el menú Inicio y busca **Programador de tareas**. Elige **Crear tarea**.
2. En **General** escribe un nombre y elige tu cuenta normal. No hacen falta privilegios elevados.
3. En **Desencadenadores** crea uno diario. En las opciones avanzadas activa repetir cada
   30 minutos, durante un día. Deja marcada la opción habilitada.
4. En **Acciones** elige **Iniciar un programa**. En Programa escribe
   `D:\Albion\.venv\Scripts\python.exe`. En argumentos escribe `scripts\collect.py`.
   En Iniciar en escribe `D:\Albion` sin comillas. Ajusta las dos rutas a tu carpeta.
5. En **Configuración** indica que no se inicie otra instancia si la anterior continúa.
   Guarda, pulsa **Ejecutar** y verifica el último resultado 0x0 y el registro en `data`.

Como alternativa entra en **Estado y calidad de los datos** y pulsa **Activar recolección**.
APScheduler inicia el primer ciclo después del intervalo indicado. Solo corre mientras
el proceso Streamlit permanece abierto. Para pararlo pulsa **Detener recolección** o
cierra el servidor con Ctrl+C. Cerrar solo la pestaña puede dejarlo activo.
Elige un único método de programación.

## Problemas habituales

- Si `py` no existe, vuelve al instalador oficial y habilita el lanzador. Cierra y abre PowerShell.
- Si pip no encuentra una rueda, comprueba los 64 bits y la versión de Python.
  Actualiza pip con `python -m pip install --upgrade pip` o usa Python 3.14 x64.
- Si falta un módulo, comprueba `python -c "import sys; print(sys.executable)"`.
  La ruta debe apuntar a la carpeta .venv del proyecto.
- Si la descarga falla, comprueba Internet, el acceso a GitHub y AODP y el registro local.
  No desactives la verificación TLS. Si el CSV no cambia, ciérralo en Excel.
- Si el puerto está ocupado, detén la otra instancia o ejecuta
  `python -m streamlit run src\albion_analyst\ui\app.py --server.address 127.0.0.1 --server.port 8502 --server.showEmailPrompt false`.
- Si aparece `UnicodeEncodeError` al redirigir una orden externa, ejecuta
  `$env:PYTHONUTF8 = '1'` en esa ventana y vuelve a probar. Los lanzadores ya lo hacen.
- Para una copia local cierra primero Streamlit y el recolector. Conserva `data` en privado.
  La aplicación no necesita una clave de API para descargar ni calcular.
