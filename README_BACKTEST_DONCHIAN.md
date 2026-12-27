# Backtest Donchian 1:2 — 5 o 10 días

Experimento independiente. No modifica V7, V7.1 ni los escáneres de alertas.

## Variantes comparadas

1. **BREAKOUT_RAW:** cierre de 15m rompe el máximo/mínimo de las 20 velas anteriores.
2. **BREAKOUT_1H_TREND:** misma ruptura, solo si EMA20/EMA50 de la última vela 1H cerrada están alineadas.
3. **BREAKOUT_RETEST:** ruptura y, dentro de las cuatro velas siguientes, retesteo del nivel con cierre de defensa; entrada en la apertura de la vela posterior.

## Reglas comunes

- Entrada en apertura de la siguiente vela de 15m.
- Stop = 1 ATR(14) de 15m; objetivo = 2 ATR.
- Horizonte máximo: 16 velas de 15m (4 horas).
- Si SL y TP aparecen en la misma vela, se contabiliza SL primero.
- Coste estimado de ida y vuelta: 0.18%. Es una hipótesis de coste, no la tarifa verificada de la cuenta.
- Universo: contratos perpetuos USDT actualmente OPEN, volumen cotizado 24h >= 1 millón USDT, ordenados por volumen actual. No limita precio a menos de 1 USDT.
- Una posición simulada abierta por símbolo y variante; no se solapan operaciones dentro de la misma variante.

## Ejecutar

En GitHub: Actions → **Backtest Donchian 1:2 (5 o 10 días)** → Run workflow.

Elegir 10 días para la primera prueba (o 5 días para una repetición corta). Máximo 40 contratos por defecto; se puede bajar si Bitunix limita las consultas.

Se generan tres archivos:
- `summary.json`: métricas comparadas.
- `trades.csv`: detalle de cada operación.
- `symbols.csv`: cobertura y errores por contrato.

## Cómo interpretar

No declarar ganador por win rate aislado. Comparar resultado neto en R, profit factor, número de operaciones, LONG/SHORT, MFE y MAE. Con muestra pequeña, una variante positiva no demuestra ventaja estadística.

Limitaciones: usa OHLCV, no trades históricos ni libro de órdenes; el universo actual no representa exactamente el universo que existía en cada fecha; el backtest no replica V7 ni V7.1; comisiones, funding y deslizamiento reales pueden cambiar el resultado.
