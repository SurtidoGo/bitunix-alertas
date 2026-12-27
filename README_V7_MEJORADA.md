# Bitunix Scanner V7.1 — Mejorada e independiente

Esta versión nace desde la V7 original, que permanece intacta en `main`.

## Qué conserva
- La lógica de señales, puntuación, filtros, condiciones de entrada, SL y TP de V7.
- El análisis 1D como contexto, 4H como dirección principal, 1H como estructura y 15M como confirmación.
- Los módulos originales OB, FVG, liquidez, volumen, EMA20 y ORO.
- Alertas Telegram únicamente; no ejecuta operaciones.

## Qué añade (solo informativo)
1. **Ruptura/retesteo 15M:** diferencia ruptura por mecha, cierre confirmado, retesteo defendido y rechazo del intento de ruptura.
2. **Anti-persecución:** avisa cuando el precio está alejado de EMA20, la vela 15M es demasiado amplia o ya hay varias velas consecutivas en la dirección.
3. **Volumen 15M junto al de 1H:** permite comparar actividad reciente con el promedio de 20 velas.
4. **Presión resumida:** conserva la estimación OHLCV de 30 velas de 1M, pero la etiqueta expresamente como aproximación, no como Delta/CVD real ni flujo institucional.
5. **Diagnóstico ORO resumido:** muestra etiqueta y CHoCH/BOS/retest sin llenar la alerta de métricas secundarias.
6. **Telegram reorganizado:** primero decisión, precio, cierre de referencia, SL/TP; después tendencia, estructura, fuerza, riesgo y diagnóstico.

## Lo que deliberadamente NO hace
- No cambia el score original de V7.
- No añade filtros que eliminen señales.
- No usa 1M ni 5M para generar señales de ruptura o retesteo.
- No presenta presión estimada como compras institucionales.
- No activa ejecución automática.
- No sustituye ni modifica la V7 original.

## Cómo ejecutarla
En GitHub Actions, seleccionar **Bitunix Scanner V7.1 Mejorada** y pulsar **Run workflow**. Es manual y separada del workflow programado de V7 para evitar que ambas versiones manden alertas duplicadas automáticamente.

Los secretos `TELEGRAM_TOKEN` y `TELEGRAM_CHAT_ID` se reutilizan; no hay que crear otros.

## Importante
Los módulos nuevos son contexto informativo y no están validados como ventaja estadística. La V7.1 no debe considerarse más rentable por el mero hecho de incluir más datos.
