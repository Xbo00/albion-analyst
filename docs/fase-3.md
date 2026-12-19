# Fase 3 · Mercado por ciudad y objeto

Abre el panel para comparar ofertas, conocer el volumen observado y comprobar cuándo
se recogió cada precio. Las cinco calidades del juego se consultan por separado.
La calificación de fiabilidad describe la evidencia disponible para cada oferta.

## Arranque y comprobación en Windows

Para instalar desde cero, sigue la [guía de instalación](../README.md#puesta-en-marcha).
Si ya tienes el entorno de la fase 2, abre PowerShell en la carpeta del proyecto.
No se añaden dependencias ni se cambia el esquema de la base de datos.

```powershell
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m pytest -q
.\iniciar_app.bat
```

Comprueba que se superan las pruebas y que aparece la sección de mercado en la barra lateral.
En **Mercado por ciudad y objeto**, prueba estas consultas.

1. Deja vacío el buscador y selecciona **T4_LEATHER** en el seguimiento. Elige una ciudad,
   calidad normal y 30 días. Pulsa **Actualizar este objeto** si faltan precios o han caducado.
   Se actualizan el objeto y la calidad en los ocho mercados del YAML. La consulta puntual
   reutiliza el recolector, que también actualiza el oro y el informe de frescura.
   La lista periódica de objetos se conserva.
2. En **Comparar ciudades** revisa la venta mínima y la compra máxima. Una venta mínima es lo
   que te pedirían al comprar de inmediato. Una compra máxima es lo que recibirías al vender
   de inmediato, antes de impuestos. Los destacados se limitan inicialmente a las ciudades
   del perfil. Desmarca la casilla para comparar todas. La tabla siempre incluye las ocho
   plazas, incluso cuando falta toda la información de una de ellas.
3. En **Explorar una ciudad** cambia la ciudad de detalle. Verás los objetos en seguimiento
   y las consultas anteriores. El desplegable de objeto determina qué serie se dibuja debajo.
4. Escribe **chaqueta de mercenario T4.3** y confirma **T4_ARMOR_LEATHER_SET1@3**.
   El 3 representa el encantamiento. La calidad se cambia en su propio selector. Prueba
   Obra maestra y descarga la consulta puntual. Un mercado vacío es un resultado posible.
   Si el nombre no aparece, instala o renueva el catálogo en la página de estado.
5. Alterna ventas diarias, ventas horarias y capturas. En el historial activa **Ver valores
   originales e intervalo en curso**. Despliega la tabla de inspección para comparar cada
   valor original y acotado y leer el motivo. Los gráficos permiten ampliar una zona,
   ocultar series desde la leyenda y consultar detalles al pasar el ratón.

Para repetir la descarga desde la consola, ejecuta las órdenes siguientes. Las comillas
protegen los identificadores con arroba. Se piden 31 días naturales contando hoy para
intentar obtener 30 días cerrados.

```powershell
.\.venv\Scripts\python.exe scripts\backfill.py --days 31 --items "T4_ARMOR_LEATHER_SET1@3" --qualities 1 2 3 4 5
.\.venv\Scripts\python.exe scripts\collect.py --items "T4_ARMOR_LEATHER_SET1@3" --qualities 1 2 3 4 5
.\.venv\Scripts\python.exe -m pytest -q tests\test_market.py tests\test_market_ui.py tests\test_market_charts.py tests\test_data_quality.py tests\test_quote_quality.py
```

## Cómo leer una comparación

Los dos destacados eligen precios brutos fiables. En empate se prefiere la observación
más reciente. Black Market solo puede aparecer como destino. La diferencia porcentual
de cada plaza se calcula con `100 × (venta mínima − compra máxima) / venta mínima` y exige
dos lados fiables en un mercado ordinario. Las horas y los importes de ambos lados se
muestran en la tabla. La fecha de captura indica cuándo se recibió la respuesta.

Si los destacados pertenecen a distintas ciudades, se calcula el saldo del lote tras
la venta directa aplicando el impuesto del perfil. Por ejemplo, comprar 100 a 397
requiere 39 700 de plata. Vender a 405 produce 40 500 brutos. Sin Premium, el impuesto
del 8 % cuesta 3 240. Quedan 37 260 y se pierden 2 440 antes de viajar. Es un ejemplo
de cálculo con una sola ejecución completa. Ni el precio ni la profundidad están garantizados.

La liquidez es el cociente entre volumen diario típico y unidades solicitadas,
limitado a 1. Los días ausentes no equivalen a días con cero ventas y esto puede
sobrevalorar la liquidez. Usa **Transporte entre ciudades** para evaluar la ruta,
la capacidad de carga, el capital y la tolerancia al riesgo. El optimizador mantiene
su alcance de calidad normal. El panel permite consultar las cinco calidades.

## Criterios de fiabilidad

| Estado | Interpretación y efecto |
| --- | --- |
| Sin captura | No se ha recibido esa combinación en la base local. |
| Sin dato | La última captura carece de un precio positivo con fecha. No se recupera una oferta anterior. |
| Fecha dudosa | La fecha es ilegible o posterior a la captura. El precio se descarta. |
| Antigua | La edad del lado supera el máximo configurado en Mi perfil. |
| Sin contraste | La muestra está incompleta, tiene un hueco excesivo o no es reciente. Solo sirve para ejemplos descartados. |
| Atípica | El precio sale del intervalo robusto. Se conserva para inspección y se excluye del cálculo. |
| Cruce | La compra iguala o supera la venta y ambas parecían utilizables. Se excluyen los dos lados. |
| Fiable | El precio pasa los controles de fecha, historial y coherencia. Todavía puede haber cambiado. |

La página de estado y el CSV del recolector muestran únicamente frescura. El panel y
el optimizador comparten los controles completos de `game/quotes.py`. Una oferta
fresca puede ser atípica. La caché del panel dura hasta 30 segundos, la de la API hasta
60 segundos por defecto. Se conserva la fecha de recepción al usar la caché.

## Limpieza reproducible

Los umbrales son criterios del analista, editables en [settings.yaml](../config/settings.yaml)
dentro de `quality` y `economy.risk`. Reinicia el servidor tras modificarlos.

- Cada serie se separa por objeto, ciudad, calidad y frecuencia. Solo se usan intervalos
  anteriores a la observación para calcular sus límites. Se consultan hasta 14 días
  o 48 horas de contexto previo, incluso antes del primer punto del gráfico.
- Con al menos cuatro valores se obtiene la mediana de los logaritmos de los precios.
  La MAD es la mediana de las desviaciones absolutas respecto a esa mediana.
  El semiancho de la banda es `4 × 1,4826 × MAD`, limitado entre `ln(1,5)` y `ln(3)`.
  Se vuelve a la escala de plata con la exponencial. Una serie plana también tiene así
  un margen de tolerancia. En muestras pequeñas se conserva el original y se avisa.
- La winsorización coloca los precios históricos extremos en el borde de la banda para
  la vista depurada. No se utilizan esos extremos para contrastar precios posteriores.
  Un volumen extraordinario se limita a cinco veces la mediana previa. Los volúmenes bajos
  se conservan. Se evalúan precios y volumen de forma independiente.
- Tres desviaciones consecutivas con una relación máximo/mínimo de hasta 1,25 reinician
  la referencia de precios. Un hueco interrumpe la confirmación. El tercer punto puede
  iniciar el nuevo nivel sin recalificar las dos observaciones anteriores.
- Para validar una oferta actual se examinan los últimos 14 días cerrados con otros 14
  de contexto. Se requieren al menos cuatro fechas válidas del nivel vigente, la última
  de hace tres días o menos y un máximo de tres días vacíos consecutivos entre fechas.
  La banda robusta también se limita entre un tercio y tres veces la mediana del precio.
  La oferta actual se acepta o se descarta sin sustituir su importe.

La cobertura cuenta intervalos recibidos sobre intervalos cerrados solicitados.
Los atípicos recibidos se incluyen en la cobertura y se cuentan aparte. Los puntos
del período abierto se muestran solo en la vista original. Las series horarias y
diarias provienen de consultas distintas a la [API europea](https://europe.albion-online-data.com/api-docs).
La fuente puede devolver menos días de los solicitados, especialmente en frecuencia horaria.
No se suman ambas frecuencias ni se interpolan huecos. En las capturas, repetir una misma
observación no genera una nueva orden. El gráfico agrupa por lado, fecha de observación y precio.

Los datos brutos permanecen en SQLite. El análisis es descriptivo y no mide la rentabilidad
futura. El historial agregado puede revisarse con nuevas descargas y no conserva todas las
versiones de un período. La [fase 4](fase-4.md) aborda la validación temporal del oro.
