# Fase 4 · Oro de Europa

En **Panel de oro** puedes consultar el precio en plata, la fecha UTC, la antigüedad y
la cobertura, junto con la recomendación y sus motivos. **ESPERAR** también significa que
no se han reunido pruebas suficientes para actuar. La aplicación no abre órdenes.

## Comprobar la instalación en Windows

Para instalar desde cero, sigue el [README](../README.md#puesta-en-marcha).
Si ya tienes el entorno, cierra Streamlit con Ctrl+C y abre PowerShell en la carpeta
del proyecto. Actualiza las dependencias con paquetes precompilados de Windows x64.

~~~powershell
.\.venv\Scripts\python.exe -m pip install --only-binary=:all: -r requirements.txt
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe scripts\backfill.py --gold-only --days 900
.\.venv\Scripts\python.exe scripts\train.py --horizon 7 --target-pct 2
.\.venv\Scripts\python.exe scripts\backtest.py --horizon 7 --target-pct 2
.\iniciar_app.bat
~~~

- Comprueba que pip no detecta conflictos y que pytest termina sin fallos.
  Si el instalador no encuentra una rueda, comprueba la arquitectura y la versión
  con `py -0p`. La entrega se ha ejecutado con Python 3.14 de 64 bits.
- La primera descarga consulta únicamente oro en bloques de hasta 30 días. La consola
  indica cuántas horas procesó. Repetirla actualiza la base sin duplicar horas.
  **Descargar 900 días de oro** hace la misma carga. El recolector habitual y
  **Actualizar oro** permiten mantenerla al día. La descarga no se realiza al abrir la página.
- El primer comando de análisis compara los errores y el segundo resume la simulación.
  Ambos recalculan el informe completo con la base y el perfil activo. Sin argumentos
  toman el horizonte de **Mi perfil** y el objetivo de [settings.yaml](../config/settings.yaml).
  Se admiten horizontes enteros de 1 a 365 días y objetivos mayores que cero hasta el 100 %.
  En consola usa un punto decimal, por ejemplo `--target-pct 2.5`.
- El último análisis por consola reemplaza `data/gold_report.json` de forma atómica.
  Las tasas, los retornos y las probabilidades del JSON son fracciones. El archivo incluye
  el presupuesto del escenario y permanece en local. No incluye credenciales ni el nombre
  de la cuenta. Se entrena en memoria, sin descargar ni cargar modelos ejecutables.
- Abre la segunda de las seis secciones. El primer ajuste puede tardar varios segundos.
  Revisa las cuatro pestañas, cambia el horizonte y compara la evidencia. La interfaz almacena
  en caché el ajuste hasta 30 minutos según la serie, el objetivo y el horizonte. Recalcula
  la calidad y los costes en cada consulta. Reinicia Streamlit después de editar el YAML.
- Si no hay datos, descarga el historial. Con pocos ejemplos, días incompletos o interrupciones
  recientes, es normal obtener **ESPERAR** sin métricas. Comprueba las fechas y
  `data/collector.log`. Descargar más años no corrige necesariamente un hueco reciente.

## Qué ocurrió en una prueba real

Corte del **19 de diciembre de 2026 a las 21:00 UTC**, con datos del
[Albion Online Data Project de Europa](https://europe.albion-online-data.com/api-docs).
El último precio aceptado fue de **10 129 de plata**. Se usaron 20 774 precios horarios
y 858 cierres diarios válidos desde julio de 2024. Las últimas 720 horas estaban completas.
El cambio de siete días fue de +0,09 % y la volatilidad diaria de esa semana fue del 0,09 %.
El régimen se clasificó como lateral y de volatilidad baja.

Se usó el perfil predeterminado, horizonte de siete días, objetivo de subida del 2 % y
presupuesto de 50 000 de plata. Son parámetros de prueba. Nuevas descargas, correcciones,
otra hora de corte o un perfil distinto pueden cambiar los resultados.

| Método | Brier en selección | Pinball en selección | Brier en prueba | Pinball en prueba |
| --- | ---: | ---: | ---: | ---: |
| Precio constante | 0,08472414 | 0,00574865 | 0,22614951 | 0,00694291 |
| Media móvil de siete días | 0,12347531 | 0,00702549 | 0,22049980 | 0,00776102 |
| Estacional semanal | 0,08472414 | 0,00574865 | 0,22614951 | 0,00694291 |
| Regresión Ridge | 0,08612552 | 0,00567316 | 0,22189785 | 0,00714149 |
| Gradiente de árboles | 0,07948608 | 0,00553697 | 0,21967161 | 0,00742396 |

En selección ganaron los árboles. En las **204 fechas de prueba**, del 23 de mayo
al 12 de diciembre de 2026, redujeron el error Brier un 0,38 % frente a la mejor
referencia, la media móvil. Su pérdida pinball fue un **6,93 % mayor** que la del precio
constante. El pronóstico semanal ingenuo coincide con el constante cuando el horizonte
es múltiplo de siete. Ningún modelo ganó en ambas métricas frente a las mejores referencias.

| Escenario experimental | Rentabilidad | Caída máxima | Operaciones | Intervalo del 95 % del retorno |
| --- | ---: | ---: | ---: | --- |
| Candidato | +10,58 % | 15,18 % | 2 | −1,72 % a +30,13 % |
| Mantener oro | +43,18 % | 16,22 % | 2 | +18,08 % a +75,31 % |
| Conservar la plata | 0,00 % | 0,00 % | 0 | 0,00 % a 0,00 % |

La simulación cubrió 29 períodos completos hasta el 13 de diciembre. La diferencia
respecto a mantener oro tuvo un intervalo del 95 % de −56,27 a −14,59 puntos porcentuales.
Frente a conservar la plata el intervalo incluye cero. Una compra y una venta son muy
poca evidencia. El resultado fue **ESPERAR, sin ventaja demostrada**. Las cifras de la
simulación describen qué habría ocurrido al seguir al candidato pese a sus limitaciones.

En 216 ventanas históricas del mismo régimen, el 15,28 % superó el objetivo al cierre.
Los percentiles 10, 50 y 90 del retorno fueron −2,01 %, −0,17 % y +2,98 %.
Para estudiar el primer toque quedaron 150 trayectorias completas. La frecuencia acumulada
de alcanzar al menos el 2 % fue del 2,0 % en un día, del 5,3 % en tres, del 18,7 % en siete
y del 38,7 % en catorce. Solo 58 tocaron el objetivo. El percentil 25 del tiempo fue
9,46 días y el seguimiento no permitió estimar la mediana ni el percentil 75.
Las ventanas se solapan. Estas frecuencias no son probabilidades validadas para hoy.

## Qué se puede saber con estos datos

La respuesta de oro tiene `timestamp` y `price`. No ofrece profundidad, volumen ni
la diferencia ejecutable entre las dos puntas del mercado. No se crean variables
ficticias para esos campos. Tampoco se sabe cuándo se podría haber visto cada versión
de una cotización histórica. La validación respeta las fechas de observación de la
serie descargada, que puede contener revisiones posteriores.

- En cada respuesta se agrupan horas UTC idénticas. Si hay dos precios diferentes para
  la misma hora, se descarta ese grupo y se conserva la cotización local anterior, si existe.
  El registro `collector_runs.details` contabiliza esas horas en `gold.conflict_hours`.
  En la primera carga de 900 días se apartaron 824 horas contradictorias.
- El análisis descarta importes no positivos y, desde seis observaciones previas,
  precios fuera del intervalo entre la mediana de las 24 horas anteriores dividida
  por 1,5 y esa mediana multiplicada por 1,5. El panel cuenta los descartes sobre la
  serie local. La descarga y este filtro se auditan por separado. Un cambio brusco real
  puede confundirse con un error. No se interpolan horas.
- Se forman cortes de 24 horas a la hora del último precio aceptado. Cada cierre exige
  al menos 18 horas observadas y una antigüedad de hasta tres horas al cerrar.
  Se exige el 90 % de cobertura de las últimas 720 horas anteriores al corte, los últimos
  22 cierres válidos y una cotización de hasta seis horas de edad o el máximo del perfil
  si es menor. Una última cotización rechazada bloquea la señal.
- Para definir el régimen, se compara el retorno logarítmico semanal con una banda de
  media desviación típica semanal estimada con los últimos 21 días. La volatilidad diaria
  de siete días se contrasta con su mediana anterior de hasta 90 días. Se exigen 30
  ventanas del mismo régimen. Si faltan, se indica el uso de todos los regímenes.
  Con menos de 30 ventanas en total se omite esa estimación.
- El cierre exige superar estrictamente el objetivo al cabo de H días. El primer toque
  incluye la igualdad y requiere la hora inicial exacta y las 336 posteriores completas.
  Cada ventana que no llega al objetivo queda censurada a los 14 días y se incluye en
  el denominador. Un movimiento entre observaciones horarias puede pasar inadvertido.

## Cómo se evalúa el candidato

1. Las variables usan solo el pasado y el cierre disponible en cada fecha. Se calculan
   retornos logarítmicos, volatilidades, distancia estandarizada a la media, pendiente,
   rango relativo, antigüedad, cobertura y ciclo semanal. La hora es fija dentro de cada
   serie diaria. La etiqueta es el logaritmo del cociente de precios entre el cierre
   futuro y el actual, solo si hay cierres en todo el recorrido.
2. La validación temporal usa una ventana expansiva. Se empieza con al menos 180 ejemplos
   y se reajusta cada 60 orígenes evaluables. Se purgan H días antes de cada bloque
   y entre selección y prueba. El último resultado conocido en el ajuste debe preceder
   al primer pronóstico del bloque. En **Validación** se pueden inspeccionar las fechas.
   Se exigen como mínimo 90 orígenes de selección y 90 de prueba final consecutivos.
   Se intenta reservar para prueba el 30 % de los ejemplos completos, limitado por la
   continuidad de la serie.
3. Las tres referencias usan errores históricos de entrenamiento centrados en su mediana.
   Ridge normaliza con el entrenamiento y estima bandas con residuos. Para su media se
   acotan las colas al 1 % y al 99 % antes de transformar a retornos simples.
   El gradiente por histogramas ajusta cuantiles, retorno medio simple y clasificadores
   de dirección y superación del objetivo. Los cuantiles se ordenan para evitar cruces.
4. Menor Brier implica menor error cuadrático de la probabilidad de superar el objetivo.
   Pinball promedia las pérdidas asimétricas de los cuantiles 10, 50 y 90 en log-retornos.
   La curva de calibración contrasta la predicción media con la frecuencia observada en
   cada grupo con datos. Un grupo pequeño puede ser inestable.
5. Se elige el candidato que maximiza su peor mejora relativa en selección frente a la
   mejor referencia de cada métrica. Se conserva esa elección durante la prueba. Solo se
   muestra su previsión si mejora ambas métricas en ambas etapas y los datos son fiables.
   Probar muchos horizontes después de ver la prueba puede llevar a seleccionar por azar.

## Costes, confianza y decisión

El [anuncio de los desarrolladores de noviembre de 2023](https://forum.albiononline.com/index.php/Thread/188487-Gold-Market-Purchase-Fee-set-to-0/)
describía la tarifa de compra de East y West. No he podido confirmar las tarifas vigentes
de Europa. El escenario inicial supone 0 % por compra y venta, 10 de plata por orden y
un diferencial completo del 0,20 %. Estos parámetros son independientes de los impuestos
del mercado de objetos. Verifícalos en el juego y con el parche actual.

La compra se estima como `precio × (1 + diferencial/2) × (1 + tasa de compra)`.
La venta se estima como `precio × (1 − diferencial/2) × (1 − tasa de venta)`.
Se reserva la tarifa de entrada para calcular las unidades enteras asequibles.
Se descuentan ambas tarifas del resultado y el saldo sobrante sigue en plata.
El presupuesto es el menor entre capital y límite por operación de **Mi perfil**.

**COMPRAR** exige que la ganancia esperada por comprar y vender supere el máximo entre
el margen del perfil y el 0,5 % del presupuesto. **VENDER** compara vender oro que ya
posees y recomprarlo al horizonte. La confianza es la probabilidad estimada de la
dirección correspondiente y debe alcanzar el 65 %. No mide directamente el beneficio
neto ni la probabilidad de superar el objetivo elegido.

La simulación parte de plata, decide al cierre y ejecuta al cierre del día siguiente.
Revisa la posición cada H días. Mantiene la posición al esperar, no vende en corto
y liquida al final. Las tres curvas se miden en plata liquidable. Los retornos no
están anualizados. El retraso de ejecución, los precios horarios y el supuesto de
ejecución completa limitan el realismo. No se intenta reconstruir la cola de órdenes.

Se usan 2 000 réplicas bootstrap de bloques circulares de períodos, emparejadas entre
estrategias, con semilla fija. Estos intervalos son aproximados y no abarcan el riesgo
de un cambio de régimen. Se exigen al menos 20 períodos y seis operaciones. Ambos
intervalos del 95 % de la ventaja frente a mantener oro y conservar la plata deben quedar
por encima de cero. Si falla cualquier requisito o los costes están sin confirmar,
la decisión es **ESPERAR**. La confirmación pertenece a la interfaz y se reinicia al
editar los costes. La consola siempre los considera supuestos.

## Próximas fases

La fase 5 abordará las predicciones por objeto y los tiempos hasta objetivos. El chat
con herramientas queda para la fase 6 y la revisión final para la fase 7. Los resultados
de oro no se trasladan a las series de objetos. No hay beneficios garantizados.
