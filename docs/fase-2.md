# Fase 2 · Perfil y decisiones de producción

## Comprobación en PowerShell

Desde la carpeta del proyecto con el entorno instalado, ejecuta lo siguiente.

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\iniciar_app.bat
```

Las pruebas usan respuestas simuladas, una base temporal y archivos de credenciales de prueba.
No requieren conexión al juego ni una clave. Para probar con el mercado real sigue la
[carga de la fase 1](fase-1.md#primera-carga).

1. Crea una cuenta de prueba en **Mi perfil**, activa Premium y guarda un capital de
   100000 y un máximo por operación de 50000. Cambia a otra cuenta y vuelve. Comprueba
   que se conservaron los valores. **Exportar perfil** descarga el último estado guardado.
   Al importar un nombre existente debes marcar la opción de reemplazo. El
   restablecimiento conserva el nombre y exige confirmación.
2. En la tabla introduce los niveles del tipo de producto que estás comparando. Para
   refinado indica en especialización el nivel de ese tier. Si faltan niveles se usa cero.
   Con foco diario o por sesión igual a cero solo se evalúa producción sin foco.
   Con valores positivos se usa el menor de los dos. No se cuentan reservas anteriores.
3. Elige la montura y la carga realmente libre. El nombre de la montura es informativo.
   Si activas Brecilien se incluye en compra, producción y venta. El Black Market se
   considera únicamente para vender equipo directamente en Caerleon.
4. En el optimizador compara la familia **Cuero y piel**. Cambia entre **Refinar**,
   **Fabricar** y **Transportar**. Para analizar un objeto concreto, busca su nombre
   o ID, confirma la coincidencia y revisa el resultado. Si faltan precios, busca el
   mismo objeto en la página de estado y descarga el historial con sus componentes.
5. Comprueba los importes de una fila con la cuenta siguiente. La rentabilidad puede
   cambiar entre capturas. Las filas que incumplen los filtros se explican aparte.

La clave opcional de Anthropic se guarda en `.env` en texto local. Solo se muestra un
campo de contraseña para reemplazarla o borrarla. Es común a los perfiles y queda
fuera de SQLite y de la exportación. El nombre del modelo sí pertenece al perfil.
La aplicación funciona sin ambos. El horizonte se guarda para los módulos posteriores.

## Cómo auditar una alternativa

La base de cálculo usa calidad normal. Se compra al mínimo de venta observado. Para
vender se distingue entre la compra máxima existente y publicar al mínimo disponible.
Cada operación supone una sola ejecución completa del lote al precio elegido.

- El presupuesto efectivo es el menor del capital, el máximo por operación y el
  presupuesto de la consulta. Se reserva el precio completo de ingredientes, la estación
  y la creación de la orden. El retorno no financia el lote inicial.
- El impuesto de venta es 4 % con Premium y 8 % sin él. Publicar añade 2,5 %.
  Se redondea cada tarifa al entero superior sobre el lote. Las ejecuciones parciales,
  cancelaciones y cambios de precio pueden aumentar el coste. Ver
  [referencia de impuestos](https://albionprofits.com/guides/market-fees/).
- El bono de ciudad es 18 %. La especialización local suma 40 puntos porcentuales
  al refinado correspondiente o 15 a la fabricación correspondiente. El foco suma
  59 puntos. Para un bono B en tanto por uno se usa `retorno = 1 - 1/(1+B)`.
  Los bonos se contrastaron con
  [craftingmodifiers.json](https://github.com/ao-data/ao-bin-dumps/blob/master/craftingmodifiers.json)
  y la [guía de ciudades](https://albionfreemarket.com/articles/view/albion-online-crafting-and-refining-city-bonuses).
  No se añaden bonos diarios ni de escondites.
- La estación cuesta `valor interno × unidades × 0,1125 × tarifa / 100`, redondeado
  al entero más cercano por lote. Los valores ausentes del equipo se derivan de
  los ingredientes. T1 y T2 están exentos. La tarifa inicial de 500 es un ejemplo
  editable, común a las estaciones de cada ciudad en esta comparación.
  Ver [coste de nutrición](https://albionfreemarket.com/articles/view/how-crafting-station-fees-are-calculated-in-albion-online).
- Foco por ejecución = `techo(base × 0,5^(eficiencia / 10000))`. Desde T4 se consideran
  280 puntos por nivel de especialización ordinaria, 340 para bolsas y 370 para capas.
  En fabricación se añaden 30 por nivel de maestría. En refinado la especialización
  engloba el bono propio del tier. Los puntos adicionales permiten incluir otras ramas.
  Es una aproximación por categoría. Comprueba el coste exacto en la ventana de producción.
  Ver [eficiencia de foco](https://albionfreemarket.com/articles/view/how-crafting-specialization-reduces-focus-costs-in-albion-online)
  y [nodos del juego](https://github.com/ao-data/ao-bin-dumps/blob/master/achievements.json).
- El saldo de plata tras vender es el ingreso ya descontadas las dos tasas menos el
  coste íntegro de los materiales y la estación. El beneficio económico suma el
  valor esperado de los recursos devueltos a su precio de compra. El margen divide
  ese beneficio entre los materiales consumidos, la estación y la publicación.
  Si necesitas convertir los retornos a plata, descuenta su coste de venta.
- El beneficio por hora usa el tiempo activo indicado para gestionar el lote más
  el de los trayectos. El beneficio por foco divide el beneficio total por el foco
  gastado. El peso de cada tramo entre ciudades se suma para el cociente por kg.
  La mayor de las cargas de entrada y salida debe caber en la montura. Si no
  hay desplazamiento o gasto de foco, el cociente correspondiente no se aplica.
- Los escenarios de caída del 5 % y 10 % redondean el precio unitario hacia abajo y
  vuelven a calcular las tasas sobre el mismo lote. No son predicciones.

**Ejemplo sintético comprobado por los tests.** Tres unidades de cuero T4 con
materiales por 300 en total, en Martlock sin foco y con estación a 500 requieren
27 de estación. Si se vende a una orden de compra de 150 por unidad sin Premium,
el bruto es 450 y el impuesto 36. La variación de plata es 87. El retorno esperado
vale 110,13 y el beneficio económico suma 197,13 antes de los descuentos prudenciales.

## Qué entra en las diez mejores

Cada alternativa compra en una sola ciudad, produce en una y vende en una.
Se comparan las combinaciones del perfil, con y sin foco cuando se permite.
El transporte directo prescinde de producción. Las mejoras usan la pieza anterior
y los materiales de encantamiento, sin foco, estación ni retorno. La segunda ruta
para obtener una pieza encantada consiste en fabricarla con materiales encantados.
La comparación no encadena varios procesos ni mezcla varias compras por ruta.

El sistema compara el máximo factible de cada lote con los tamaños enteros que
rodean el volumen diario típico, cuando es menor. Mantiene una ruta por producto
y proceso y muestra hasta diez alternativas. No optimiza una cartera conjunta de
lotes ni todas las combinaciones de cantidades. Si ya tienes un material, su valor
se toma al coste de reponerlo. No se administra inventario.

Para el volumen y el precio de referencia se usan las medianas de los días observados
en los 14 días UTC anteriores. Se exigen al menos tres fechas y una de ellas debe
ser de los tres últimos días. Los huecos no se cuentan como ventas nulas. Esto
puede sobrevalorar productos que se venden muy poco. Se descartan los precios nulos,
futuros, caducados o fuera de un tercio a tres veces la mediana. Un precio sin
historial contrastable solo sirve para explorar descartes.

El índice de liquidez es `mínimo(1, volumen típico / unidades)`. Se aplica al beneficio
positivo. Después se descuenta una reserva por antigüedad proporcional al desembolso
y a la fracción del límite horario ya consumida, con máximo 3 % del desembolso.
Para viajes con Caerleon o Brecilien se descuenta además un 20 %, 12 % o 6 % del
desembolso según la tolerancia baja, media o alta. Estas reservas son criterios
ajustables del analista. No miden probabilidades de muerte ni de venta. No hay
cálculo cartográfico del trayecto, escoltas, peajes ni coste de la montura.
La ruta debe verificarse dentro del juego.

## Catálogo y ajustes por parche

Los originales proceden de [ao-bin-dumps](https://github.com/ao-data/ao-bin-dumps).
Se importan las fichas comerciables con traducción española y las recetas comunes
admitidas T3 a T8, encantamientos .0 a .3. Los bloques de piedra pueden tener
varias recetas que producen cantidades distintas. El optimizador excluye diarios,
artefactos, recetas especiales, transmutación, herramientas y equipo de recolección.
Estas ampliaciones quedan pendientes. El recolector admite las cinco calidades.

**Verifica los valores de settings.yaml con la wiki oficial y el parche actual.**
Para corregir una receta o peso, sustituye el valor vacío de `catalog.overrides`
por un bloque como este dentro de `catalog`, dejando intacta la URL. El ejemplo
reproduce los datos verificados de la chaqueta T4 sin encantar.

```yaml
  overrides:
    T4_ARMOR_LEATHER_SET1:
      weight: 3.4
      recipes:
        craft:
          ingredients: {T4_LEATHER: 16}
          output_qty: 1
          base_focus: 858
```

Puedes corregir también `item_value` por ID. Ejecuta `python scripts\catalog.py`
para aplicar el cambio desde caché o añade `--refresh` para descargar el volcado.
Reinicia Streamlit después de editar el YAML. Los precios e historiales se conservan.

El análisis robusto completo, el oro, las predicciones por objeto y la conversación
quedan para las siguientes fases. No hay beneficios asegurados.
