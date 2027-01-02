# V7 — estrategia integrada actual

La rama activa de desarrollo es `v7-integrada-ob-retest`. La rama `main` conserva la V7 anterior como respaldo recuperable.

## Funcionamiento de alertas

### Continuación por ruptura y retesteo
- La ruptura fresca de una zona Supply/Demand 1H solo arma el seguimiento; ya no envía una PREALERTA.
- Cuando el precio vuelve a esa zona, el retesteo se registra internamente; no se envía PREALERTA a Telegram.
- Si el retesteo cierra a favor de la ruptura con cuerpo suficiente y el régimen 4H acompaña, se envía **ALERTA — CONTINUACIÓN CONFIRMADA**.
- Si el retesteo todavía no confirma, se espera una vela cerrada posterior.
- Si el precio atraviesa la zona antes de confirmar, el seguimiento se invalida.
- El estado persistente evita repetir avisos de la misma zona.

### Reversiones por doble techo y doble suelo
- Doble techo: dos máximos similares, separados por un valle suficiente, y ruptura bajista confirmada de la línea de cuello; genera SHORT.
- Doble suelo: dos mínimos similares, separados por un máximo suficiente, y ruptura alcista confirmada de la línea de cuello; genera LONG.
- Se usan pivotes confirmados con velas a ambos lados, tolerancia relativa a ATR/precio y ruptura fresca de neckline al cierre de 15m.
- La mera formación visual del segundo máximo/mínimo no genera alerta.
- El volumen relativo y la dominancia de sesión se muestran como contexto, no como prueba de flujo institucional ni como filtro obligatorio.

## Contexto conservado
- Tendencias 1D, 4H y 1H; zonas OB/Supply/Demand, FVG, liquidez, EMA20, RSI, ATR, volumen y presión estimada OHLCV.
- Dominancia compradora/vendedora de sesión desde medianoche de `America/Havana`, estimada a partir de velas 15m.
- Alertas Telegram únicamente. No ejecuta operaciones.

## Automatización y pruebas
- Workflow: `.github/workflows/scanner-v7-integrada.yml`, programado cada 10 minutos y también manual.
- Antes de escanear compila los módulos y ejecuta pruebas sintéticas para doble techo, doble suelo y ausencia de confirmación.
- Usa los secretos existentes `TELEGRAM_TOKEN` y `TELEGRAM_CHAT_ID`.

## Precauciones
- Los patrones y zonas se infieren de OHLCV; no garantizan reversión ni identifican órdenes institucionales.
- Esta actualización cambia la lógica de alertas, pero no demuestra rentabilidad. Debe observarse en vivo y evaluarse con datos posteriores, incluyendo comisiones y deslizamiento.


## Refuerzo de calidad de señales (29-dic-2026)
- Todos los marcos (1D/4H/1H/15M) se filtran para usar solo velas cerradas antes de calcular indicadores.
- Régimen 4H: exige EMA20/EMA50 alineadas, cierre del lado correcto de EMA20 y pendiente EMA50 a favor.
- Acción del precio 15M: cuerpo direccional, cierre cerca del extremo favorable y límite de vela excesivamente extendida.
- Filtro anti-FOMO: no alertar si el cierre queda a más de 1.25 ATR15 de EMA20.
- Niveles: pivotes 2+2 confirmados en 1H y niveles psicológicos redondos adaptados al orden decimal del activo; se bloquea la entrada si la barrera contraria está demasiado cerca.
- Puntuación mínima elevada de 65 a 75; volumen reducido a evidencia contextual, no se trata como flujo institucional.
- Las PREALERTAS del monitor se guardan internamente y dejan de enviarse a Telegram. Solo se notifica la confirmación, que además debe alinearse con el régimen 4H. Un cooldown global de 60 minutos por símbolo/dirección cubre ambos motores.
- Cooldown de 60 minutos por símbolo y dirección para las alertas clásicas.
- La V7 original en `main` sigue intacta; este refuerzo vive solo en `v7-integrada-ob-retest`.

### Limitaciones deliberadas
- Los niveles se infieren de OHLCV; no son órdenes reales del libro. Las zonas OB/Supply/Demand ya visitadas después de su impulso se descartan como mitigadas. Los FVG también se descartan tras una entrada parcial posterior al hueco.
- Antes de emitir una señal clásica o una confirmación del monitor se consulta el libro top-5 de Bitunix: spread máximo 0,35% y al menos 1.000 USDT de profundidad agregada en bids y asks. Es un filtro de ejecutabilidad, no una señal direccional; el libro puede cambiar y sus órdenes pueden cancelarse. El endpoint y el formato de respuesta fueron contrastados con la documentación oficial.
- La psicología/FOMO se aproxima con extensión del precio y reacción en niveles; el bot no puede conocer las intenciones individuales.
- Los FVG también se descartan tras una mitigación parcial: no se consideran zonas frescas después de que el precio vuelve a entrar en el hueco.
- Estos filtros son hipótesis de selección; deben validarse con backtest cronológico, comisiones, slippage y datos fuera de muestra antes de afirmar mejora de rentabilidad.


## Evidencia consultada para el refuerzo
- Bitunix documenta que las velas Futures tienen timestamp de apertura en milisegundos y que el endpoint histórico devuelve velas cerradas; el filtro temporal adicional queda como protección defensiva.
- Bitunix documenta el libro de órdenes Futures en `/api/v1/futures/market/depth`, con niveles de precio y cantidad; el escáner usa top-5 para estimar spread y profundidad.
- La investigación sobre atención y volatilidad en cripto encuentra asociación entre atención del inversor y mayor volatilidad; la evidencia sobre FOMO/herding apoya tratar movimientos extendidos y rupturas tardías con cautela, no asumir que todo impulso continuará.
- La evidencia sobre presión alrededor de números redondos respalda mostrar esos niveles como barreras psicológicas potenciales, no como soportes/resistencias garantizados.
- Un estudio intradía de soportes/resistencias encontró que niveles con más rebotes previos tendían a rebotar más, pero su capacidad se degradaba con el tiempo; por eso el escáner usa pivotes recientes y no trata los niveles antiguos como eternos.
- El desequilibrio real de flujo de órdenes requiere datos de operaciones/libro a lo largo del tiempo; una foto instantánea del libro no demuestra presión institucional. Por eso el libro se usa para calidad de ejecución y no para predecir dirección.

Referencias de investigación y documentación:
- Bitunix Futures Get Kline: https://www.bitunix.com/api-docs/futures/market/get_kline
- Bitunix Futures Get Depth: https://www.bitunix.com/api-docs/futures/market/get_depth.html
- Al Guindy (2021), *Cryptocurrency price volatility and investor attention*.
- Wen, Bouri, Xu & Zhao (2022), *Intraday return predictability in the cryptocurrency markets: Momentum, reversal, or both*.
- Wang et al. (2023), *FoMO in the Bitcoin market: Revisiting and factors*.
- Han & Lee (2026), *Buy-sell imbalances on and around round numbers in cryptocurrencies*.
- Chung & Bellotti (2021), *Evidence and Behaviour of Support and Resistance Levels in Financial Time Series* (estudio intradía general, no prueba específica para Bitunix ni para esta estrategia).
- Silantyev (2019), *Order flow analysis of cryptocurrency markets*.

Nota: estos estudios justifican qué variables merece la pena observar, no demuestran que los filtros de esta implementación sean rentables en 15 minutos. La validación decisiva será cronológica y fuera de muestra.


## Refuerzo de consistencia y volumen (02-ene-2027)
- La señal clásica exige régimen direccional confirmado en 4H y 1H: EMA20/EMA50 alineadas, cierre al lado correcto de EMA20 y pendiente EMA50 a favor. Reduce cambios LONG/SHORT causados por cruces aislados.
- La vela cerrada de confirmación 15M debe tener volumen relativo (RVOL) mínimo de 1,20x frente a su media móvil de 20 velas. Se muestra RVOL 1H y 15M por separado.
- Las rupturas Supply/Demand del monitor y los dobles techos/suelos requieren también RVOL 15M mínimo de 1,20x, además de cierre y cuerpo direccionales.
- Una ruptura pierde vigencia si no retestea en 8 velas 15M; tras el primer retesteo no confirmado, se espera como máximo 4 velas 15M adicionales. Los setups vencidos no generan alertas tardías.
- Los eventos bloqueados por cooldown, régimen 4H o libro de órdenes no se marcan como enviados; permanecen pendientes mientras el setup siga vigente.
- Antes de escanear se validan el token de Telegram y el acceso al chat con getMe/getChat, sin enviar mensajes de prueba. Los errores de Telegram se registran sin imprimir la URL que contiene el token.
- Estos umbrales son filtros heurísticos, no un edge demostrado. El RVOL de velas OHLCV no es CVD/Delta ni identifica flujo institucional. Debe medirse el resultado fuera de muestra con comisiones y deslizamiento.
