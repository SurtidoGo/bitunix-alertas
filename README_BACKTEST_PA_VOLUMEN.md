# Backtest acción del precio + volumen 5 días — 1:2

Experimento independiente, basado en las condiciones centrales de V7.1 para generar candidatos; no modifica ni reemplaza V7/V7.1/V7.2.

## Qué compara
- Base: candidatos V7-equivalentes (dirección 4H+1H, ATR mínimo, OB/FVG, liquidez, desplazamiento, volumen 1H y EMA20 15m), sin el nuevo filtro.
- Mejorada: los mismos candidatos, pero exige confluencia adicional de acción del precio en niveles 1H/4H y perfil de volumen 5 días.

## Nuevo parámetro
- Identifica niveles previos de soporte/resistencia de 1H/4H.
- Cuenta rechazos recientes de esos niveles en 15M y 1H.
- Mide el volumen relativo durante las reacciones.
- Construye perfil de volumen aproximado de 5 días con barras 1H y localiza POC.
- Exige nivel cercano + reacción + confirmación de volumen/POC o varias reacciones.

No afirma conocer intenciones ni identifica compras institucionales. El POC es aproximado: asigna el quoteVol completo de cada vela al precio típico (H+L+C)/3, no es un perfil de volumen tick-by-tick.

## Backtest
- Ventana móvil de últimos 10 días completos disponibles al iniciar el workflow.
- Entrada al cierre confirmado de 15M.
- Stop = 1 ATR(15M); objetivo = 2 ATR(15M), RR 1:2.
- Horizonte: 16 velas siguientes de 15M (4h).
- Si SL y TP tocan la misma vela, cuenta SL primero.
- TIMEOUT se valora al cierre de la última vela del horizonte.
- Coste round-trip supuesto: 0.18% del nocional; también se entrega R neto.
- Cooldown de 60 minutos por símbolo.
- Muestra dos universos: todos los candidatos base y los que pasan el filtro nuevo.

## Universo y limitaciones
Contratos actualmente OPEN, USDT, precio actual inferior a 1 USDT, volumen 24h actual >=300.000 USDT, top 120 por volumen. Contratos deslistados o que no cumplen hoy esos criterios no entran. Por tanto no es un universo histórico point-in-time perfecto.
El motor reconstruye candidatos históricos con reglas equivalentes a las condiciones centrales de V7.1, no con el código completo y estado de alertas original. No equivale a backtest exacto de alertas históricas reales.
Solo OHLCV; no hay Delta/CVD real, agresor de trades, libro histórico, funding histórico ni slippage real. El coste 0.18% es supuesto y debe contrastarse con el coste efectivo de la cuenta.
Los eventos se simulan sin apalancamiento en R; no incluir funding ni ejecuciones parciales.
