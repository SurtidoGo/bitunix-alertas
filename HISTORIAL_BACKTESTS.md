# Archivo historico de backtests e investigaciones Bitunix

Este documento conserva los resultados y advertencias de los experimentos retirados del arbol operativo. No se deben interpretar como prueba de rentabilidad de V7.

## Resultados concluyentes conocidos

### Backtest de presion/volumen y momentum (30 dias, OHLCV 15m)
TP-first observado:
- Base LONG: 46.92%; SHORT: 46.84%.
- Presion + volumen: LONG 40.91%; SHORT 30.77%.
- Presion + momentum: LONG 43.55%; SHORT 45.00%.
- Tres factores: LONG 40.00%; SHORT 27.27%.
Conclusion: estos filtros no demostraron mejorar la entrada; no convertirlos en filtros obligatorios de V7.

### PA + volumen, objetivo 1:2, 10 dias
Artifact 17975346772, run 52106754531 (17-27 dic 2026):
- Universo: 95 contratos OK de 96; 57 operaciones base.
- Base: 20 TP, 35 SL, 2 timeout; win rate neto 36.84%; net R -6.724; avg net R -0.118; profit factor 0.843.
- Con filtro PA/volumen: 0 operaciones; filtro rechazo todas las 57.
Artifact 17986747546, run 52135557198 (17-27 dic 2026):
- Universo: 99 OK de 106; 51 operaciones base.
- Base: 17 TP, 32 SL, 2 timeout; win rate neto 35.29%; net R -8.474; avg net R -0.1662; PF 0.785.
- Con filtro PA/volumen: 44 operaciones; 13 TP, 29 SL, 2 timeout; win rate neto 31.82%; net R -12.576; avg net R -0.2858; PF 0.65.
- Coste asumido round-trip 0.18%; stop 1 ATR, target 2 ATR; horizonte 4h. No eran alertas V7 historicas exactas.

### Donchian breakout, 10 dias
Artifact 18154204651, run 52545544228:
- 40/40 contratos procesados, sin errores, 19-29 dic 2026.
- BREAKOUT_RAW: 1,338 operaciones; 439 TP, 853 SL, 46 timeout; win rate neto 32.74%; net R -1,333.028; avg net R -0.9963; PF 0.330.
- BREAKOUT_1H_TREND: 773 operaciones; 270 TP, 475 SL, 28 timeout; win rate neto 34.15%; net R -741.690; avg net R -0.9595; PF 0.356.
- BREAKOUT_RETEST: 795 operaciones; 238 TP, 520 SL, 37 timeout; win rate neto 31.57%; net R -567.124; avg net R -0.7134; PF 0.404.
Artifact 18154082868, run 52541980299, mismo periodo:
- RAW: 1,340 operaciones; win rate neto 32.84%; net R -1,353.155; PF 0.326.
- TREND: 773 operaciones; win rate neto 34.02%; net R -755.393; PF 0.349.
- RETEST: 795 operaciones; win rate neto 31.82%; net R -570.075; PF 0.403.
Artifact 17987012068, run 52137476123: intento anterior sin operaciones; no usar como evidencia.
Conclusion: Donchian 1:2 no mostro ventaja; todos los enfoques tuvieron resultado neto negativo en esta muestra.

### V10 y experimentos de expansion (dic 2026)
- V10 integral: 766 contratos, 56,307 eventos, 281,177 snapshots, 150,168 controles, cero errores. Fue investigacion retrospectiva, no estrategia rentable demostrada.
- V10.1/V10.1.2: artefactos de validacion por contrato conservados en el historial de Actions; las revisiones previas detectaron problemas de seleccion con informacion futura, controles/purging temporal y evaluacion de MAE. No afirmar ventaja predictiva.
- Fase 2: 30 dias, 769 contratos, 25,333 positivos, 73,376 controles, 115,797 ambiguos; no era validacion predictiva final.
- Fase 3: 1,319,172 muestras; split temporal 70/30; MFE/MAE no incluia fees, slippage, funding, OI ni libro.
- Fase 4: 122,964 eventos; base/ruptura/retest/expansion; eventos solapados y OHLCV 15m, sin ejecucion intravela ni costes.
- Fases 5-9: muestras limitadas (500-1,200 candidatos), presion OHLCV proxy, no Delta/CVD real; sin fees/slippage/funding/OI/libro; no eran backtests de rentabilidad ni estrategias.
- Investigacion de despegues: el historico necesario no permitio validar una ventaja; no tratarla como estrategia probada.

## Limites que deben mantenerse
- Ninguno de estos experimentos demuestra rentabilidad de V7 integrada.
- MFE/MAE y primer toque no equivalen a probabilidad de ganar.
- OHLCV verde/rojo no es delta/CVD ni prueba de actividad institucional.
- Universo de contratos abiertos actualmente puede introducir sesgo de supervivencia.
- Para nuevas pruebas: cronologia estricta, datos disponibles en el instante de señal, entrada realista, fees, spread, slippage, funding, ventanas completas, control de eventos solapados y test fuera de muestra intacto.
- Mantener V7 integrada sin incorporar presion/volumen como filtros obligatorios salvo evidencia robusta.

## Artefactos originales de GitHub Actions
Los ZIP originales se descargaron para preservar su contenido durante esta limpieza. Los IDs y runs siguientes permiten localizar los originales mientras GitHub conserve esos artefactos:

| Artefacto | ID | Run |
|---|---:|---:|
| backtest-donchian-10d | 18154204651 | 52545544228 |
| backtest-donchian-10d | 18154082868 | 52541980299 |
| backtest-donchian-10d | 17987012068 | 52137476123 |
| backtest-pa-volumen-10d | 17986747546 | 52135557198 |
| backtest-pa-volumen-10d | 17975346772 | 52106754531 |
| resultados-rupturas-retesteos-4 | 17948862212 | 52042481347 |
| resultados-rupturas-retesteos-3 | 17947641939 | 52038882516 |
| resultados-rupturas-retesteos-2 | 17945643371 | 52034894323 |
| validacion-v10-1-2-bitunix | 17942631790 | 52019956311 |
| validacion-v10-1-bitunix | 17938924112 | 52008744728 |
| escaner-integral-v10-bitunix | 17886714401 | 51870541754 |
| fase9-analisis-separacion-bitunix | 17866720558 | 51822978299 |
| fase8-auditoria-etiquetas-bitunix | 17862461392 | 51812924594 |
| fase7-validacion-ampliada-bitunix | 17858935127 | 51803702630 |
| fase6-descubrimiento-patrones-bitunix | 17853259762 | 51792143456 |
| fase5-microestructura-1m-bitunix | 17823298677 | 51713228334 |
| fase4-secuencias-expansion-bitunix | 17817352006 | 51697680979 |
| validacion-temporal-mfe-mae-bitunix | 17809586692 | 51680708156 |
| comparacion-expansiones-controles-bitunix | 17803203337 | 51663921029 |
| investigacion-expansiones-bitunix | 17738585022 | 51501397064 |
| backtest-despegues-bitunix | 17732106234 | 51497413701 |
| historico-bitunix-21-23-diciembre | 17677318764 | 51367913051 |
| diagnostico-despegues-bitunix | 17677031308 | 51365385260 |

Nota: los artefactos de Actions tienen caducidad; este resumen conserva los resultados principales y la trazabilidad de los 23 artefactos, pero no sustituye indefinidamente a los CSV/ZIP originales.
