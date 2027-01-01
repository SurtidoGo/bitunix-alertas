# Radar Diario — TOP 20 Trending 24h (LONG only)

## Objetivo
Descubrir las 20 criptomonedas más destacadas durante las últimas 24 horas, comprobar cuáles tienen contrato perpetuo USDT abierto en Bitunix y clasificarlas exclusivamente por oportunidad técnica LONG. No abre operaciones ni emite órdenes de compra.

## Dos etapas separadas
1. **Descubrimiento trending:** CoinGecko `/search/trending` aporta atención por búsquedas recientes (su endpoint devuelve hasta 15 monedas en el plan estándar). Se empareja por símbolo con contratos cripto USDT abiertos de Bitunix.
2. **Cobertura hasta 20:** si faltan monedas externas con contrato Bitunix, se completa la lista con monedas que muestran actividad y momentum positivo en Bitunix. El informe las etiqueta como `BITUNIX_TRENDING_FALLBACK`; no se presentan como populares en redes ni como trending social.

El score trending combina atención externa (60%) y actividad/momentum Bitunix (40%) para monedas CoinGecko. Las candidatas de respaldo se ordenan con actividad/momentum Bitunix. Los percentiles se calculan sobre el universo elegible del propio exchange. Si CoinGecko no responde o limita la API, el estado queda registrado y el radar utiliza el respaldo de Bitunix. No inventa rankings externos.

## Filtros de universo
- Solo contratos perpetuos abiertos con cotización USDT.
- Excluye stablecoins, metales, índices y referencias a acciones/tokenizados mediante lista explícita.
- Volumen mínimo por defecto: 150.000 USDT en 24h (`TRENDING_MIN_QUOTE_VOL`).
- El universo se construye con tickers y contratos públicos de Bitunix; no requiere claves privadas ni permisos de trading.

## Análisis LONG
- Contexto 1W/1D: MACD y pendiente; no son bloqueos rígidos.
- Estructura 4H: compresión, rango y soportes aproximados repetidamente defendidos.
- Confirmación 1H: proxy de presión basado en OHLCV, claramente identificado como estimación y no como Delta/CVD real.
- Se penalizan subidas 24h demasiado extendidas, rango extremo y precio alejado de la base.
- Se muestran dos puntuaciones distintas: `trending_score` (descubrimiento) y `technical_score` (calidad técnica heurística). Ninguna es probabilidad de ganar.
- Estados: PREEXPANSION, VIGILAR, EXTENDIDA, OBSERVACION y DATOS INSUFICIENTES.

## Informes y persistencia
Cada ejecución crea:
- `reports/latest_report.json`: datos completos, fuente, métricas y evidencia por moneda.
- `reports/latest_report.csv`: tabla resumida para revisar/filtrar.
- `reports/latest_report.md`: informe legible con detalle de las 20.
- `expansion_candidates.jsonl`: historial prospectivo de las candidatas, conservado hasta 90 días cuando se restaura el estado del workflow.
- `expansion_state.json`: última ejecución y lista de símbolos.

GitHub Actions publica esos archivos como artefacto con retención de 90 días. El workflow se ejecuta cada 10 minutos; GitHub puede retrasar los cron. La entrega por correo no se activa todavía porque falta configurar un proveedor de envío y sus secretos de forma segura.

## Limitaciones y validación
Para habilitar el ranking externo de CoinGecko, añadir el secreto opcional `COINGECKO_DEMO_API_KEY` en Settings → Secrets and variables → Actions del repositorio. No se debe pegar la clave en el código ni en el chat. Sin esa clave, el endpoint puede limitar o rechazar la consulta y el informe lo indicará; el radar seguirá con el ranking de actividad/momentum de Bitunix.\n\nEl endpoint trending de CoinGecko mide búsquedas/interés en su plataforma, no todo el interés social de internet. La actividad Bitunix no equivale a popularidad social. Los símbolos pueden colisionar entre proyectos; el informe conserva nombre/ID de CoinGecko cuando existe, pero el emparejamiento final exige contrato USDT en Bitunix.
La puntuación técnica es una hipótesis de ranking, no una estrategia validada. Los ensayos anteriores no demostraron una ventaja rentable para filtros rígidos de volumen/presión; por eso esas variables aportan contexto y no se tratan como confirmación institucional. Se requiere seguimiento prospectivo de MFE/MAE, rupturas fallidas, costes, spread y slippage antes de confiar en el ranking.


## Nueva clasificación de entradas tempranas (MA5/MA10/MA20)
El análisis incorpora velas cerradas de 15 minutos y calcula SMA MA5, MA10 y MA20, siguiendo la referencia visual del gráfico Bitunix (amarilla, verde y azul). El clasificador añade una etapa independiente:
- `DESPERTANDO`: ruptura reciente de rango con MA20 ascendente y medias alineadas; se evita perseguir extensión.
- `PRIMER_RETROCESO`: primer impulso seguido de corrección hacia MA20; distingue toque/ruptura de la media y recuperación confirmada.
- `CONTINUACION`: estructura alcista alineada; busca retrocesos, no compras extendidas.
- `RIESGO_CAMBIO_TENDENCIA`: precio claramente bajo MA20 con pendiente no alcista.
- `OBSERVAR` o `DATOS_INSUFICIENTES`: no existe evidencia suficiente para clasificar una entrada.

La etapa se informa junto al valor de las tres medias, distancia porcentual a MA20, pendiente de MA20, magnitud del impulso y confirmación de recuperación. Es un filtro de selección para revisión humana, no una señal automática de compra ni una garantía de continuación. La MA20 no se considera soporte válido por el mero hecho de tocarla: se exige contexto de 1H/4H y confirmación en 15m.


## Hype temprano, ruptura y base defendida (nueva hipótesis)
El módulo `hype_strategy.py` analiza velas 4H cerradas para buscar:
- Base previa estrecha de varios días.
- Ruptura por encima del techo de la base con volumen de la vela al menos 2 veces la mediana de la base.
- Evolución posterior: retesteo de la zona rota, defensa del mínimo de la base y recuperación del techo.
- Ruptura fallida con pérdida del mínimo de la base, que se descarta.
- Base pre-ruptura con varios rechazos del mínimo, que solo queda en vigilancia hasta que aparezca una ruptura válida.

Estados: `BASE_DEFENDIDA_PREBREAKOUT`, `RUPTURA_ESPERAR_RETEST`, `BASE_DEFENDIDA_ESPERAR_RECLAIM`, `RETEST_BASE_DEFENDIDA`, `RUPTURA_FALLIDA_BASE_PERDIDA`, `SIN_BASE_CLARA`.

La regla de volumen es una condición exploratoria, no prueba de compras netas ni de actividad institucional. El volumen OHLCV suma compras y ventas. La hipótesis debe validarse con resultados prospectivos y métricas MFE/MAE, comisiones, spread y slippage. No se recomienda perseguir velas verticales ni comprar solo por trending.
