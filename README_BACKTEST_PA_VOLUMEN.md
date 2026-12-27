# Backtest acción del precio + volumen 5 días — RR 1:2

Experimento independiente. No modifica V7, V7.1 ni V7.2.

## Qué compara
- **Base:** candidatos históricos aproximados a las condiciones centrales de V7.1.
- **PA + volumen:** exactamente los mismos candidatos, con una puntuación adicional de 4 componentes. El filtro acepta desde 2 de 4, siempre que exista al menos una evidencia estructural/de reacción/de esfuerzo-resultado. No exige que todos los componentes coincidan.

## Componentes nuevos
1. **Niveles:** máximo/mínimo del día anterior y semana anterior, además de pivotes locales confirmados en 1H/4H.
2. **Reacciones:** toque y rechazo con cierre favorable, agrupando velas consecutivas para no contar el mismo evento varias veces.
3. **Esfuerzo frente a resultado:** volumen relativo elevado, cuerpo contenido o mecha de rechazo y cierre favorable. Es un proxy OHLCV, no absorción demostrada.
4. **Perfil 5D:** POC, VAH y VAL aproximados. El quoteVol de cada vela 1H se distribuye uniformemente entre los bins que solapa su rango, en lugar de asignarse todo al precio típico. Sigue sin ser un perfil real tick-by-tick.

El CSV guarda cada componente, puntuación, nivel seleccionado, POC/VAH/VAL, reacciones y volúmenes para poder auditar qué está aceptando o rechazando.

## Simulación
- Ventana de últimos N días completos disponibles al iniciar el workflow (por defecto 10).
- Entrada al cierre confirmado de 15m.
- Stop = 1 ATR(15m); objetivo = 2 ATR(15m), RR 1:2.
- Horizonte: 16 velas siguientes de 15m (4 horas).
- Si SL y TP tocan la misma vela, cuenta SL primero.
- TIMEOUT se valora al cierre de la última vela del horizonte.
- Coste round-trip supuesto: 0.18% del nocional; resultados también en R neto.
- Cooldown de 60 minutos por símbolo.

## Universo y limitaciones
Contratos actualmente OPEN, USDT, precio actual inferior a 1 USDT, volumen 24h actual >=300.000 USDT, top por volumen con máximo 120. Los contratos deslistados o que hoy no cumplen esos criterios no entran; no es un universo point-in-time perfecto.
El motor reconstruye candidatos con reglas simplificadas equivalentes a condiciones centrales de V7.1; no reproduce exactamente el código completo ni alertas históricas reales.
Solo OHLCV: no hay Delta/CVD real, agresor de trades, libro histórico, funding histórico ni slippage real. El esfuerzo-resultado y el perfil son aproximaciones derivadas de velas. El coste 0.18% es supuesto y debe contrastarse con el coste efectivo de la cuenta.
Los resultados son exploratorios, no demuestran rentabilidad. Comparar base y filtro sobre los mismos candidatos y revisar también el tamaño de muestra.
