# Investigación independiente: rupturas y retesteos

Este módulo vive en la rama investigacion-rupturas-retests. No modifica V7, main.py, oro_giro.py ni el workflow scanner.yml.

## Cómo ejecutarlo
1. Abrir Actions en GitHub.
2. Seleccionar "Investigacion independiente - Rupturas y retesteos".
3. Pulsar Run workflow.
4. Mantener los valores iniciales: 30 días, 25 contratos, volumen mínimo 1.000.000 USDT.
5. Ejecutar en la rama investigacion-rupturas-retests.
6. Descargar el artefacto resultados-rupturas-retesteos al finalizar.

## Resultados
- resumen.csv: comparación por modalidad y dirección.
- eventos.csv: eventos individuales y resultados posteriores.
- comparacion_filtros.csv: filtros evaluados exploratoriamente.
- universo.csv: contratos elegidos por liquidez.
- errores.csv: contratos sin histórico suficiente o con error.
- informe.json: parámetros y limitaciones.

## Alcance
Temporalidades: 4H y 1H para contexto, 15m para señales. No usa 1m ni 5m.
Compara ruptura anticipada, ruptura confirmada, retesteo anticipado y retesteo confirmado.
No envía Telegram ni ejecuta operaciones. Los resultados son retrospectivos y no prueban rentabilidad.
Las señales anticipadas son aproximaciones OHLCV, no reconstrucciones tick a tick. Si TP y SL aparecen en la misma vela, se contabiliza SL primero.
