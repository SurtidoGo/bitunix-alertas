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
- Estados: PREEXPANSION, VIGILAR, EXTENDIDA, OBSERVACION, DATOS INSUFICIENTES y DATOS DESALINEADOS.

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


## Metodología refinada: atención temprana + expansión + retesteo
Esta lógica se incorporó como una hipótesis operativa para priorizar el inicio del movimiento, no para comprar una moneda solo porque subió en el ranking.

### 1. Edad y persistencia del trending
- CoinGecko `/search/trending` representa búsquedas recientes dentro de CoinGecko en una ventana de 24 horas; no es una medición completa de X, Reddit o Telegram.
- El historial prospectivo del radar cuenta apariciones repetidas de cada activo en los snapshots previos de 6h y 24h.
- Se informa `TRENDING_ACELERANDO`, `TRENDING_EMERGENTE_CONFIRMADO`, `NUEVO_TRENDING_SIN_CONFIRMAR`, `TRENDING_SOSTENIDO` o `TRENDING_INTERMITENTE`.
- Los respaldos por actividad de Bitunix conservan la etiqueta `BITUNIX_TRENDING_FALLBACK`; nunca se presentan como tendencia social externa.
- Una aparición nueva aislada no se trata como FOMO confirmado. Se requieren observaciones repetidas para confirmar persistencia.

### 2. Base defendida y ruptura inicial (4H)
- Se analiza una base de 18 velas 4H (72 horas), con rango acotado.
- La ruptura exige cierre por encima del techo de base, vela alcista con cierre en la parte superior del rango, cuerpo significativo y `quoteVol` al menos 1.8 veces la mediana de la base.
- Tras la ruptura se observa el retroceso: el precio debe volver a comprobar la zona, pero no perder el mínimo de la base mediante un cierre 4H claramente inferior. Una mecha aislada bajo el nivel que recupera antes del cierre se etiqueta como posible barrida, no como invalidación automática.
- Para llamar a la defensa confirmada deben haber transcurrido al menos 12 velas 4H (dos días). Si el suelo aguanta pero el techo aún no se recupera, el estado es `BASE_DEFENDIDA_ESPERAR_RECLAIM`; no es una entrada.
- Una pérdida clara del mínimo invalida el patrón (`RUPTURA_FALLIDA_BASE_PERDIDA`).
- Una base previa sin ruptura queda en vigilancia (`BASE_DEFENDIDA_PREBREAKOUT`); el bot no anticipa una compra antes del cierre de ruptura.

### 3. Entrada fina (15m MA5/MA10/MA20)
- Calcula SMA MA5, MA10 y MA20, equivalente a las medias configuradas en el gráfico.
- Busca impulso reciente y retroceso de 0.5–5% hacia MA20, con MA20 ascendente y MA5>MA10>MA20.
- La recuperación debe verse en velas cerradas. Un toque de MA20 ocurrido varias velas atrás no basta.
- Se limita la extensión máxima respecto a MA20 usando ATR(15m), con banda entre 1.25% y 3%. Si el precio se aleja demasiado, el estado exige esperar otro retroceso.
- La etiqueta `CANDIDATA_ENTRADA_REVISION` solo aparece cuando coinciden retesteo 4H defendido, recuperación 15m confirmada y distancia a MA20 de hasta 1.5%. Aun así exige comprobar precio en vivo, stop, spread y recorrido hasta resistencia antes de operar.

### 4. Decisión separada del score
El informe conserva `technical_score` como ranking heurístico, pero añade `entry_action` para que una puntuación alta no parezca una orden. Entre sus estados están:
- `VIGILAR_RUPTURA`, `ESPERAR_RETEST_4H`, `ESPERAR_RECLAIM_BASE`, `ESPERAR_APOYO_MA20`.
- `CANDIDATA_ENTRADA_REVISION`: candidata para revisión humana, no ejecución automática.
- `NO_PERSEGUIR_FOMO`, `NO_PERSEGUIR_ESPERAR_MA20`, `DESCARTAR_BASE_PERDIDA`, `DESCARTAR_ESTRUCTURA`.

### 5. Calidad de datos
- La entrada se apoya en velas cerradas 15m, 1h y 4h. El contexto diario/semanal es complementario; si no hay suficiente historial, el informe lo marca y no inventa MACD ni máximos diarios.
- Se compara el ticker en vivo con el último cierre 15m. Si la separación supera el umbral adaptativo (máximo entre 15% y cinco ATR 15m), el candidato queda `DATOS DESALINEADOS` y no se presenta como entrada. Es una alarma para revisar vela/contrato, no una señal de venta.
- El informe separa distancia al máximo de la ventana de compresión de 20 días y distancia al máximo 24h; no deben confundirse.
- `PREEXPANSION` se reserva para bases defendidas antes de ruptura, no para cualquier score técnico alto.
- La consulta de Klines usa `endTime` alineado a la apertura del intervalo, conforme a la documentación pública de Bitunix.
- Si faltan velas del núcleo intradía, el activo queda `DATOS_INSUFICIENTES`; no se sustituye una vela ausente por una estimación.

### Evidencia y cautelas
Estudios sobre atención en cripto encuentran relaciones entre atención anormal, actividad y rendimientos, pero también mayor volatilidad; trabajos sobre pump-and-dump documentan el peligro de entrar tarde tras promoción social. La investigación de indicadores técnicos encuentra diferencias por horizonte: los indicadores de precio pueden aportar más en corto plazo y el volumen complementa otras señales. Por eso el radar usa trending para descubrir, precio/estructura para temporizar y volumen solo como confirmación auxiliar. Ninguno de estos estudios valida específicamente los umbrales del bot ni garantiza rentabilidad.

Los umbrales (1.8x volumen, 72h de base, 2 días de defensa, 1.5% de proximidad a MA20) son reglas iniciales explícitas que deben validarse con seguimiento prospectivo y, después, con backtests sin fuga de información, costes, spread y slippage. No son probabilidades de éxito ni reglas probadas para todos los activos.


### Referencias consultadas
- Hoang & Vo (2024), *Google search and cross-section of cryptocurrency returns and trading activities*, Journal of Behavioral and Experimental Finance: https://doi.org/10.1016/j.jbef.2024.100991
- Maître, Pugachyov & Weigert (2025), *Social media-based attention and the cross-section of cryptocurrency returns*, Journal of Banking & Finance: https://doi.org/10.1016/j.jbankfin.2025.107518
- Tan & Tao (2023), *Trend-based forecast of cryptocurrency returns*, Economic Modelling: https://doi.org/10.1016/j.econmod.2023.106323
- Ardia & Bluteau (2024), *Twitter and cryptocurrency pump-and-dumps*, International Review of Financial Analysis: https://doi.org/10.1016/j.irfa.2024.103479
- Bitunix OpenAPI, *Get Kline* (parámetros `endTime`, `interval`, máximo de 200 velas y tiempos de apertura): https://www.bitunix.com/api-docs/futures/market/get_kline

Estas publicaciones no prueban los umbrales concretos del bot. Se usan para justificar separar atención, señal de precio, volumen, control de falsos breakouts y costes de ejecución.
