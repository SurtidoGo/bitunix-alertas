# Referencias sobre volumen y flujo de órdenes

Fecha de revisión: 2027-01-02.

Este documento separa hechos de datos/API, resultados empíricos y convenciones de análisis técnico. Ninguna fuente respalda un umbral universal ni garantiza que un patrón de volumen prediga la siguiente vela.

## 1. Definición y fuente de volumen utilizada

**Bitunix — Get Kline (documentación oficial)**  
https://www.bitunix.com/api-docs/futures/market/get_kline

- La API devuelve OHLC, `quoteVol`, `baseVol` y `time`.
- `quoteVol` es el importe negociado en la moneda cotizada; en contratos USDT se utiliza como turnover en USDT.
- `baseVol` es la cantidad negociada del activo base.
- La documentación indica que la respuesta contiene velas cerradas, no la vela que todavía se está formando.
- Máximo documentado: 200 velas por consulta.

**Bitunix — API changelog**  
https://www.bitunix.com/api-docs/futures/log/change_log.html

- La consulta histórica usa `endTime` exclusivo y `limit` hacia atrás.
- `startTime` no está soportado en Get Kline.
- Se documentó una corrección para velas faltantes en rangos históricos; por eso el analizador informa huecos y cobertura en vez de asumir que el conteo equivale a continuidad.

## 2. Qué puede y qué no puede decir el volumen

**Blume, Easley & O'Hara (1994), “Market Statistics and Technical Analysis: The Role of Volume”, Journal of Finance.**  
https://www.kevinsheppard.com/files/teaching/mfe/advanced-econometrics/Blume_Easley_O%E2%80%99Hara.pdf

El trabajo desarrolla un modelo donde el volumen contiene información que no está contenida en el precio por sí solo. Es fundamento teórico para analizar secuencias de precio y volumen conjuntamente; no es una regla mecánica de compra/venta.

**Szetela et al. (2021), “The relationship between trend and volume on the bitcoin market”, Eurasian Economic Review.**  
https://link.springer.com/article/10.1007/s40822-021-00166-5

Estudia Bitcoin diario entre 2015 y 2019. Encuentra que la relación entre fuerza de tendencia y volumen es débil en el corto plazo y no encuentra una relación de largo plazo para tendencias alcistas y bajistas en el modelo estudiado. Conclusión práctica: no tratar volumen creciente/decreciente como una ley universal ni como pronóstico aislado.

**Balcilar et al. (2017), “Can volume predict Bitcoin returns and volatility? A quantiles-based approach”, Economic Modelling.**  
https://www.sciencedirect.com/science/article/pii/S0264999317304558

Encuentra evidencia no lineal y dependiente del cuantil: el volumen puede contener información predictiva para retornos en algunos cuantiles, pero los resultados no justifican una regla uniforme para todos los contextos.

## 3. Flujo de órdenes y limitaciones de OHLCV

**Silantyev (2019), “Order flow analysis of cryptocurrency markets”, Digital Finance.**  
https://ideas.repec.org/a/spr/digfin/v1y2019i1d10.1007_s42521-019-00007-w.html

Estudia datos de operaciones y cotizaciones de un perpetuo de BitMEX. El desequilibrio de flujo de operaciones muestra una relación fuerte con cambios contemporáneos de precio. Este tipo de análisis requiere datos de trades/quotes; no se puede reconstruir fielmente a partir de una vela OHLCV agregada.

**Cont, Kukanov & Stoikov (2014), “The Price Impact of Order Book Events”.**  
https://arxiv.org/abs/1011.6402

En datos de acciones estadounidenses, el desequilibrio de flujo de órdenes en el mejor bid/ask explica cambios de precio a corto plazo mejor que el volumen total de operaciones por sí solo. Es evidencia sobre microestructura, no una validación directa de señales para futuros de altcoins.

## 4. Reglas operativas usadas como hipótesis, no como hechos

- RVOL compara el volumen de una vela con su propio historial reciente en el mismo símbolo y timeframe. La mediana se usa para reducir el efecto de picos aislados.
- Un breakout con RVOL elevado, cierre fuerte y retest con menor volumen es una hipótesis técnica razonable para probar; no hay un múltiplo (1.5x, 2x, etc.) universalmente correcto.
- Una corrección con volumen menor puede indicar menor participación durante el retroceso, pero no demuestra que la oferta se haya agotado ni que exista acumulación.
- Un volumen elevado con poco avance del precio puede ser compatible con absorción, oferta/demanda equilibrada, liquidez baja o volatilidad; OHLCV no permite identificar con certeza cuál.
- OBV y CMF aproximan la relación precio-volumen con reglas sobre velas. No equivalen a delta, CVD ni compras agresoras.
- El volumen de un exchange describe actividad de ese mercado. El mercado cripto está fragmentado; no representa por sí solo todo el flujo global.

## 5. Cómo validar el modelo

Los parámetros iniciales del código son filtros transparentes y revisables, no valores optimizados. Antes de elevar una alerta a señal operativa, se requiere:
1. Backtest por símbolo y timeframe, separado por régimen de volatilidad/liquidez.
2. Datos no usados en el diseño (out-of-sample) y walk-forward.
3. Fees maker/taker, slippage, spread y funding de futuros.
4. Comparación contra una línea base sin filtro de volumen.
5. Métricas: expectancy neta, profit factor, drawdown, tasa de falsas rupturas, número de operaciones y sensibilidad a parámetros.
6. Evitar fuga de información: usar solo velas cerradas y datos disponibles en el momento de la señal.

**Conclusión:** el volumen es contexto y evidencia de participación. La señal solo se considera candidata cuando precio, estructura, volumen relativo, cierre de vela y retest están de acuerdo; incluso entonces sigue siendo incierta.

## 6. Flujo público de operaciones de Bitunix

**Bitunix — Public WebSocket Trade Channel**  
https://www.bitunix.com/api-docs/futures/websocket/public/Trade%20Channel.html

- El canal público `trade` transmite operaciones ejecutadas con precio (`p`), cantidad base (`v`), lado reportado (`s: buy/sell`) y tiempo.
- El analizador suma el notional aproximado (`p × v`) por lado en una muestra corta de 12 segundos.
- Se denomina desequilibrio de lado reportado de la muestra; la documentación describe `s` como filled side, pero no basta para afirmar que esa muestra sea CVD histórico ni que represente el flujo agresor de todo el mercado.
- El WebSocket es un flujo en tiempo real; no rellena velas históricas ni sustituye el análisis OHLCV.
- La muestra es local a Bitunix, breve, susceptible a ruido y se descarta como evidencia dominante si contiene menos de 20 operaciones.

**Bitunix — WebSocket connection and public interface**  
https://www.bitunix.com/api-docs/futures/websocket/prepare/WebSocket.html

La documentación identifica el dominio público `wss://fapi.bitunix.com/public/` y confirma que los canales públicos de datos no requieren autenticación. El módulo solo se suscribe al canal público de operaciones; no usa endpoints privados ni credenciales.
