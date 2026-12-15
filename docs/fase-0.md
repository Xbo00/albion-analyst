# Fase 0 · Alcance y verificación

El cliente lee Europa. SQLite en WAL permite consultar mientras escribe el recolector.
Cada trabajador abre su propia conexión. Los precios mantienen por separado la fecha
de captura y la de cada extremo. El historial de ventas no reconstruye compras antiguas.
El catálogo se descarga aparte para que una incidencia en GitHub no detenga las capturas.
Las reglas se leen de YAML y los costes variables se introducen en Streamlit.

## Comprobación del 14 de diciembre de 2026

Consulté la [documentación de AODP](https://www.albion-online-data.com/api/),
el [Swagger europeo](https://europe.albion-online-data.com/api/v2/swagger_doc)
y realicé GET comprimidos con HTTP 200 para oro, precios e históricos horarios y diarios.
En PowerShell se puede repetir la comprobación con las siguientes órdenes.

```powershell
$api = 'https://europe.albion-online-data.com/api/v2/stats'
curl.exe --compressed -fsS "$api/gold.json?count=3"
Start-Sleep -Seconds 2
curl.exe --compressed -fsS "$api/prices/T4_LEATHER,T4_ARMOR_LEATHER_SET1@3.json?locations=Martlock,Bridgewatch&qualities=1"
Start-Sleep -Seconds 2
curl.exe --compressed -fsS "$api/history/T4_LEATHER.json?locations=Martlock&qualities=1&time-scale=24"
Start-Sleep -Seconds 2
curl.exe --compressed -fsS "$api/history/T4_LEATHER.json?locations=Martlock&qualities=1&time-scale=1"
```

Oro devuelve price y timestamp. Precios devuelve item_id, city, quality y extremos
sell_price_min, sell_price_max, buy_price_min y buy_price_max con sus respectivos
campos de fecha terminados en _date. El historial usa location, item_id, quality
y data con item_count, avg_price y timestamp. Las marcas sin desplazamiento se
interpretan en UTC. Confirmé datos de Brecilien, Black Market y Fort Sterling.
En Martlock y Bridgewatch la consulta de la chaqueta T4.3 dio ceros con año 0001,
una ausencia de observación. Los resultados cambian según la hora.

La especificación europea consultada describe además orderbook por nivel de precio.
No se presupone que recoja toda la profundidad actual del mercado. Esta entrega
usa extremos para comparar escenarios y conserva el historial local.
El límite publicado es de 100 solicitudes por minuto y 300 por cinco minutos e IP,
con URL inferior a 4096 caracteres. Es necesario solicitar compresión.
Ante HTTP 429 se debe respetar RateLimit-Reset.

## Plan y límites

1. Descargar y auditar datos públicos sin interactuar con el juego.
2. Personalizar perfiles y comparar producción y transporte con un desglose.
3. Ampliar limpieza robusta y panel por ciudad.
4. Comparar modelos de oro con baselines fuera de muestra, purga temporal y costes.
5. Validar cuantiles y tiempos de primer paso por objeto y grupo.
6. Incorporar herramientas de solo lectura y validar las cifras del asistente.
7. Revisar instalación, límites y documentación.

Los valores del juego cambian con el parche. Los retornos son aleatorios y los volúmenes
observados pueden estar incompletos. No se asigna ninguna ventaja predictiva antes de
las pruebas. No se requiere ningún dato privado para configurar las dos primeras fases.
