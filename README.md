# Analista de mercado de Albion Online · Europa

Entrega acumulada hasta la fase 4 para Windows 10 y 11 de 64 bits.
Compara los precios de ocho mercados, guarda su historial en este ordenador y valora lotes de
refinado, fabricación, mejora de equipo y transporte. No realiza acciones en el juego.
El panel de oro estima rangos y plazos, contrasta modelos con referencias sencillas
y simula operaciones tras costes. Si faltan pruebas de ventaja, recomienda **ESPERAR**.

## Puesta en marcha

Instala Python 3.11 o superior para Windows x64 desde [python.org](https://www.python.org/downloads/windows/).
Activa **Add python.exe to PATH** y el lanzador de Python. Abre otra ventana de
PowerShell. Si tienes Git y acceso al repositorio, puedes descargar el proyecto
en una carpeta nueva con este comando.

```powershell
git clone https://github.com/Xbo00/albion-analyst.git D:\Albion
```

También puedes descomprimir el ZIP de GitHub. Ajusta la primera línea para que
apunte a la carpeta que contiene `requirements.txt`.

```powershell
Set-Location 'D:\Albion'
py --version
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --only-binary=:all: -r requirements.txt
python -m pip check
python -m pytest -q
python scripts\catalog.py
python scripts\backfill.py --days 30
python scripts\backfill.py --gold-only --days 900
python scripts\collect.py
.\iniciar_app.bat
```

Con el entorno ya instalado y los datos cargados basta el último comando o un doble clic
en **iniciar_app.bat**. Comprueba en el navegador la dirección que imprime Streamlit,
normalmente [127.0.0.1:8501](http://127.0.0.1:8501). Para salir pulsa Ctrl+C en la consola.
La aplicación solo escucha en la interfaz local.

Si falla la activación por la política de PowerShell, usa
`Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned`
y repite la línea de activación. Otra opción es sustituir cada
`python` por `.\.venv\Scripts\python.exe`. Para CMD desde PowerShell utiliza
`cmd.exe /K ".venv\Scripts\activate.bat"`.

En una instalación correcta, pip no informa de conflictos, pytest termina con todas
las pruebas superadas y el catálogo identifica la chaqueta T4.3 como
`T4_ARMOR_LEATHER_SET1@3`. La carga inicial imprime las filas procesadas. Las cantidades
dependen de la cobertura actual. Abre **Estado y calidad de los datos** para comprobar
los rangos de fechas y ambos lados de cada mercado. Una valoración vacía es válida
cuando faltan precios o el perfil excluye los lotes.

Si ya instalaste la fase anterior, cierra el servidor y actualiza las dependencias.
No necesitas crear otro perfil ni borrar los datos. Desde la raíz del proyecto
puedes ejecutar las siguientes órdenes en PowerShell.

```powershell
.\.venv\Scripts\python.exe -m pip install --only-binary=:all: -r requirements.txt
.\.venv\Scripts\python.exe scripts\backfill.py --gold-only --days 900
.\.venv\Scripts\python.exe scripts\train.py --horizon 7 --target-pct 2
.\.venv\Scripts\python.exe scripts\backtest.py --horizon 7 --target-pct 2
.\iniciar_app.bat
```

- [Plan, comprobación real y comandos de la fase 0](docs/fase-0.md)
- [Instalación, recolector, Programador de tareas y errores de Windows](docs/fase-1.md)
- [Perfil, cálculos, limitaciones y prueba práctica de la fase 2](docs/fase-2.md)
- [Mercados, gráficos y controles de calidad de la fase 3](docs/fase-3.md)
- [Oro, resultados medidos y validación de la fase 4](docs/fase-4.md)

## Uso diario

1. Abre **Mi perfil**. Indica capital, riesgo máximo por operación, Premium, foco y carga
   libre. Elige ciudades y niveles en la tabla. Pulsa **Guardar**. Para una segunda cuenta
   usa **Crear perfil**. Al volver se cargará la última cuenta activa.
2. Actualiza datos con **iniciar_recolector.bat** o usa la página de estado.
   Para programar el recolector consulta [la guía de Windows](docs/fase-1.md#recolección-periódica).
   En la aplicación también se puede activar APScheduler mientras el servidor siga abierto.
3. En **Mercado por ciudad y objeto** busca una pieza o material, confirma el ID y elige
   su calidad. **Actualizar este objeto** descarga la selección en los ocho mercados.
   Consulta la diferencia después de impuestos y revisa las fechas de las dos ofertas.
4. En **Optimizador de producción** elige, por ejemplo, **Cuero y piel** y **Comparar todos**.
   Ajusta los tiempos y la tarifa de cada estación. Examina tanto el cambio en plata como
   el valor de los materiales devueltos. Revisa las fechas e impuestos en el desglose.
5. En **Transporte entre ciudades** compara un origen y un destino permitidos. Revisa el
   recorrido real y las cantidades disponibles antes de comprar. Una observación antigua
   o una venta escasa pueden invalidar el margen que muestra la tabla.
6. En **Panel de oro** pulsa **Actualizar oro** y revisa la fecha UTC. Ajusta el horizonte,
   la subida objetivo y los costes. La pestaña **Objetivo y plazos** muestra lo que sucedió
   en situaciones comparables. **Validación** y **Simulación con costes** explican la decisión.
   Solo marca la confirmación si has comprobado las tarifas y el diferencial en el juego.

## Estructura y privacidad

- `config/settings.yaml` contiene la lista de seguimiento, las reglas y los supuestos.
- `src/albion_analyst/data` contiene la migración inicial, el cliente y la recogida incremental.
- `src/albion_analyst/game` reúne normalización de recetas, nombres, valoración y optimización.
- `src/albion_analyst/analytics` limpia series, mide calidad y evalúa los modelos y la estrategia de oro.
- `src/albion_analyst/profile` valida y guarda perfiles, separados de la clave local.
- `src/albion_analyst/ui` contiene las seis páginas de Streamlit.
- `scripts` incluye los comandos de catálogo, carga inicial, captura, entrenamiento y simulación.
- `tests` usa bases temporales y respuestas simuladas para las llamadas de red.

Los datos y las credenciales se excluyen del control de versiones y de los ZIP.
`data` se crea en la raíz y `.env` solo es necesario si decides guardar una clave.
No compartas estos archivos. La aplicación no solicita contraseñas de Albion.

## Qué queda pendiente

La fase 5 abordará intervalos
por objeto y tiempo hasta objetivos. La fase 6 añadirá el asistente de solo lectura y
la fase 7 revisará instalación y límites.
Los resultados del optimizador son escenarios condicionales. No garantizan beneficios.
