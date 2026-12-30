# Radar de Expansiones — Diario

## Objetivo
Encontrar contratos USDT que todavía están formando una base comprimida y se acercan a una posible expansión. El radar ordena candidatas; no ejecuta operaciones y no interpreta una base como acumulación institucional demostrada.

## Flujo de análisis
- Universo: contratos perpetuos USDT abiertos, ordenados por volumen cotizado de 24 h. Por defecto se analizan los 100 más líquidos con al menos 150.000 USDT de volumen cotizado.
- Temporalidades: 1W y 1D para contexto MACD; 1D para bases de varias semanas; 4H para compresión y niveles; 1H para presión OHLCV estimada.
- Compresión: rango de la base, ATR relativo frente al periodo previo, velas de cuerpo pequeño y contracción del volumen.
- Niveles: agrupación de mínimos/máximos cercanos y recuento de cierres que rechazan la zona.
- Presión: proxy derivado de posición del cierre, cuerpo y volumen cotizado. No es delta real, CVD ni identificación de compradores institucionales.
- Dirección: puntúa LONG y SHORT por separado. MACD semanal/diario es contexto, no bloqueo rígido.
- Activación: distancia al extremo de la base diaria. La alerta es preexpansión, no una orden de entrada.

## Alertas
- Ranking interno de todas las candidatas analizadas.
- Telegram solo para puntuación >=72 y estado PREEXPANSION.
- Máximo 5 avisos por ejecución; enfriamiento de 6 horas por símbolo/dirección y no repetir la misma vela 4H.
- Cada aviso incluye nivel de activación, defensas estimadas, compresión, presión proxy y MACD diario/semanal.
- Historial JSONL: `expansion_candidates.jsonl`; estado anti-duplicados: `expansion_state.json`.

## Lo aprendido de los backtests anteriores
Los ensayos retrospectivos de V7 mostraron que añadir presión/volumen/momentum como filtros obligatorios redujo el porcentaje de acierto y no mejoró la evidencia. Los ensayos PA/volumen y Donchian también dieron resultados netos negativos bajo sus supuestos. Por eso este radar usa esas variables como puntuación/contexto, no como veto absoluto ni como garantía de ventaja.
Los estudios de expansión anteriores no demostraron rentabilidad predictiva. Las etiquetas y puntuaciones iniciales son hipótesis operativas que deben evaluarse prospectivamente y con backtests sin fuga de información.

## Validación pendiente
Antes de confiar en las puntuaciones, comparar las candidatas guardadas con el movimiento posterior desde el momento exacto de cada registro: MFE, MAE, tiempo hasta expansión, rupturas fallidas, costes, spread y slippage. Separar por dirección, liquidez y régimen de mercado. Evitar usar velas futuras al construir el ranking.

## Ejecución
El workflow `.github/workflows/scanner-diario.yml` ejecuta `expansion_scanner.py` cada 10 minutos y envía alertas al chat/canal definido por los secrets `TELEGRAM_TOKEN` y `TELEGRAM_CHAT_ID`. El schedule de GitHub Actions puede retrasarse y no es una ejecución exacta al minuto.
