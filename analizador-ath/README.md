# Analizador ATH / Trending — v3

Analizador independiente para estudiar una moneda trending o próxima a romper máximos. Trabaja con datos públicos de Bitunix Futures, no ejecuta operaciones y no modifica V7 ni Diario.

## Ejecución

GitHub Actions → **Analizador ATH - estructura y plan** → Run workflow.
- `symbol`: contrato perpetuo de Bitunix, por ejemplo `MAGMAUSDT`.
- `days`: histórico 2–30 días; recomendado 7.

## Datos de mercado y calidad

- Estados: `ANALYSIS_READY` indica cobertura sin huecos detectados en las ventanas verificadas; `ANALYSIS_READY_WITH_GAPS` indica que el cálculo pudo completarse, pero faltan intervalos históricos y sus niveles/volumen deben tratarse con cautela. `DATA_INSUFFICIENT` significa que no se pudo completar el análisis mínimo.

- Fuente principal: API pública Bitunix Futures (`fapi.bitunix.com`), sin claves privadas.
- Velas cerradas 15m, 1h, 4h y 1D. El campo `quoteVol` se interpreta como volumen cotizado/turnover en USDT; `baseVol` como cantidad del activo.
- Paginación hacia atrás con `endTime` exclusivo. Las páginas cortas no terminan por sí solas la descarga; existe un límite de páginas para evitar bucles de peticiones ante respuestas anómalas, y cualquier ventana no cubierta queda marcada como incompleta. El JSON incluye los timestamps UTC exactos de los huecos y bloquea planes operativos si faltan velas recientes.
- Valida OHLC positivos y coherentes, volúmenes no negativos, duplicados y huecos temporales.
- Informa días solicitados/reales, cobertura, huecos, antigüedad de última vela y diferencia entre ticker vivo y último cierre 15m.
- Precio vivo solo para referencia de mercado; indicadores y estructura se calculan con velas cerradas.

## Análisis técnico

- Pivotes, soportes/resistencias agrupados, rangos y ATR.
- Pools aproximados de máximos/mínimos iguales.
- Order blocks heurísticos (última vela opuesta antes de desplazamiento); no representan actividad institucional observada.
- SMA20/SMA50 y alineación 15m/1h/4h/1D.
- Detector de cruces SMA20/SMA50 por temporalidad: cruces alcistas/bajistas recientes (últimas 5 velas cerradas) y cruces próximos cuando la separación es <=1.5%, se estrecha y la SMA20 se inclina en la dirección esperada. Se reporta en `trend_alignment.<tf>.moving_average_cross`; es una alerta de vigilancia, no una entrada automática ni una predicción garantizada.
- Plan LONG condicional. El bot no fuerza una entrada y puede devolver WAIT / WAIT_PULLBACK / SETUP_IN_REVIEW.

## Modelo de volumen v3

El volumen se evalúa por contexto y siempre junto con el comportamiento del precio:

1. **Volumen relativo (RVOL):** volumen cotizado de la última vela cerrada frente a la mediana de las 20 velas anteriores. La mediana reduce la distorsión por picos aislados.
2. **Volumen y localización del cierre:** dirección de vela, porcentaje de cierre dentro del rango, cuerpo/mechas y rango frente a ATR.
3. **Esfuerzo vs resultado:** detecta velas de volumen inusualmente alto con poco avance o rechazo. Puede sugerir absorción/indecisión; no identifica quién absorbió.
4. **OBV direccional proxy y CMF20 proxy:** aproximaciones calculadas con velas OHLCV. No son flujo de órdenes ni delta agresor.
5. **Multitemporalidad:** el contexto de volumen se calcula por separado en 15m, 1h y 4h; el plan usa 15m para gatillo y 1h como filtro adicional.
6. **Impulso y retroceso:** intenta segmentar un swing reciente real entre extremos de precio y compara volumen cotizado medio. Si no hay retroceso identificable, lo declara; no llama pullback a las cuatro velas siguientes de forma automática.
7. **Ruptura + retest:** busca cierre por encima del máximo reciente con RVOL elevado, retest del nivel con menor volumen y confirmación posterior. Los umbrales (1.5x para ruptura, 1.2x para confirmación, 0.85x para el retest) son filtros heurísticos iniciales, no leyes del mercado ni parámetros optimizados.
8. **Flujo público de operaciones:** toma una muestra breve del canal WebSocket `trade` de Bitunix y suma el notional de lados reportados buy/sell. Se informa como muestra local y no como CVD histórico; si hay menos de 20 operaciones se marca LOW_SAMPLE. No es filtro autónomo de entrada.
9. **Defensa de soporte:** no permite pasar a SETUP_IN_REVIEW solo porque haya contracción de volumen; exige retest observable, recuperación confirmada y alineación de marcos mayores.

### Interpretación prudente

- Precio sube + volumen relativo elevado + cierre cerca del máximo: participación consistente con avance alcista, no garantía de continuación.
- Precio cae + volumen elevado + cierre cerca del mínimo: presión bajista consistente con el movimiento.
- Volumen decreciente durante retroceso: puede ser compatible con corrección menos agresiva, pero no confirma suelo ni compra.
- Volumen alto + poco avance / mecha de rechazo: alerta de esfuerzo sin resultado; posible absorción, distribución o indecisión. No se puede distinguir solo con OHLCV.
- Volumen bajo en ruptura: mayor riesgo de ruptura sin participación; esperar cierre y retest.
- Un pico de volumen aislado no es señal de compra o venta.

## Límites explícitos

- Cada operación ejecutada tiene comprador y vendedor. El volumen total no es «compras netas» ni «ventas netas».
- OHLCV no permite calcular CVD/delta real porque no identifica el lado agresor de cada operación. OBV/CMF y volumen por color de vela son proxies.
- La liquidez está fragmentada entre exchanges; el volumen Bitunix describe ese mercado/contrato, no todo el mercado global.
- Order blocks, liquidez y absorción son etiquetas heurísticas; no se afirma conocer órdenes institucionales.
- Los umbrales no son probabilidades ni una ventaja estadística demostrada. Hace falta backtest fuera de muestra por símbolo y timeframe, con fees, slippage y funding.
- El módulo no hace investigación fundamental/social completa del proyecto, ni verifica contratos de redes spot, tokenomics o unlocks. Esos datos requieren identificar inequívocamente el activo y contrastar fuentes independientes.
- Nunca coloca órdenes, modifica posiciones ni gestiona cuentas.

## Scanner Top 20 LONG (Bitunix)

- Consulta únicamente endpoints públicos de Bitunix Futures; no usa CoinGecko ni claves privadas.
- Forma un universo de contratos USDT abiertos con liquidez y momentum positivo de 24h.
- Para el Top 20 analiza hasta 40 candidatos (2 veces el cupo solicitado) y después selecciona hasta 20 según estructura y MACD 1D/4H/1H/15m, retroceso LONG con contracción de volumen, ruptura/retest, extensión respecto a SMA20 y continuidad reciente de datos.
- Un retroceso SHORT, volumen de corrección creciente, extensión severa o huecos recientes penalizan la prioridad; un retest defendido y volumen decreciente la mejoran.
- El `setup_quality_score` es una puntuación heurística para ordenar una lista de vigilancia, no una probabilidad de éxito. El scanner no convierte una puntuación alta en una orden LONG.
- Si no hay 20 análisis técnicamente utilizables, publica menos de 20 y registra los candidatos descartados o con datos insuficientes. Nunca rellena con activos bajistas/neutrales ni con análisis fallidos.
- Excluye materias primas por subyacentes conocidos (por ejemplo NATGAS, oro/plata, petróleo WTI/Brent, cobre y otros metales/granos), y también ETF/índices/volatilidad conocidos que no son criptomonedas, además de metadatos del contrato. La lista es conservadora y debe actualizarse si Bitunix añade nuevos símbolos.
- Informa cuántos contratos de materias primas y productos no cripto excluyó, sus símbolos y cuántos candidatos positivos encontró.
- La extensión contra SMA20 diaria/4H se calcula usando el mismo precio vivo del ticker para ambas medias. Si una SMA20 no está disponible, la distancia queda nula; nunca se sustituye por el porcentaje de un cierre antiguo.
- Extensión moderada es advertencia; extensión severa bloquea perseguir el precio. La distancia a la media no constituye una señal LONG por sí sola.

## Pruebas

GitHub Actions ejecuta `py_compile` y pruebas unitarias para niveles, paginación, precio vivo/cierre, extensión SMA20 con precio vivo, volumen relativo, doji de alto volumen, retroceso de menor volumen, volumen inválido, ruptura + retest, exclusión de materias primas/ETF, volumen mínimo y ranking de calidad Top 20 sin relleno bajista.

## Referencias metodológicas

Consulta [REFERENCIAS_VOLUMEN.md](REFERENCIAS_VOLUMEN.md) para fuentes oficiales y estudios revisados.

## Investigación fundamental y de noticias

- `research.py` genera un segundo informe `ath_research.json` junto al análisis técnico.
- Primero consulta el endpoint público oficial de Bitunix `trading_pairs` para confirmar que el contrato existe y obtener `base`/`quote`. Esto confirma el ticker del perpetuo, no su dirección blockchain.
- `asset_registry.json` contiene mapeos curados solo cuando hay fuentes primarias independientes. Para MAGMA, la dirección Sui coincide entre el anuncio oficial de listado de Binance y la documentación de tokenomics del proyecto. El informe mantiene la limitación: Bitunix no publica la dirección on-chain en `trading_pairs`, por lo que el mapeo no es una atestación directa de Bitunix.
- DEX Screener hace dos búsquedas separadas: candidatos por ticker (no verificados) y pools por contrato exacto. Para cada pool exacto informa liquidez; menos de 25.000 USD se etiqueta `LOW_LIQUIDITY`. La proximidad de precio nunca prueba identidad.
- Para tokens Sui consulta el GraphQL RPC oficial (`coinMetadata`) y obtiene metadata, suministro on-chain total y estado del suministro. No usa JSON-RPC: Sui deshabilitó ese servicio en sus full nodes Mainnet en julio de 2026. El informe compara el suministro total on-chain con el máximo declarado por el proyecto cuando existe una fuente primaria curada. El suministro total no equivale al circulante ni revela concentración de holders. También compara de forma contextual market cap/FDV de DEX Screener con TVL de DeFiLlama (no es un múltiplo de valoración estandarizado), calcula concentración de liquidez entre los pools devueltos y marca titulares sobre unlocks, vesting, reservas, retiros de liquidez, seguridad o manipulación para revisión primaria y detecta discrepancias de fechas/cantidades entre titulares y referencias de terceros sin escoger una como verdadera; las fechas estimadas no se presentan como calendario oficial.
- DeFiLlama se consulta con el slug curado o con uno exacto suministrado. El informe resume TVL actual y referencias de 7/30 días sin volcar toda la serie histórica. TVL no es capitalización del token.
- Google News RSS ejecuta búsquedas generales, de unlocks/vesting/tokenomics/seguridad y una búsqueda específica de desbloqueos de enero; elimina duplicados, filtra titulares ajenos, ordena por fecha real y conserva la consulta que encontró cada noticia. Reddit RSS público fue retirado en noviembre de 2026 y no se scrapea. X puede consultarse opcionalmente con el secreto `X_BEARER_TOKEN` en GitHub Actions; se muestran publicaciones/métricas y alertas por palabras de riesgo, pero no se inventa una puntuación de sentimiento. Sin secreto, queda `NOT_CONFIGURED`. Los titulares requieren revisión de la fuente original. CryptoPanic se añade si está configurado `CRYPTOPANIC_AUTH_TOKEN`.
- Auditorías y documentación oficial se muestran como referencias con alcance y limitaciones; no se afirma que todos los contratos desplegados estén auditados ni que estén libres de vulnerabilidades.
- Para MAGMA, el registro contiene las reglas de asignación y vesting publicadas (51% reserva de ecosistema, 15% contribuidores, 15% inversores, etc.); como las fuentes consultadas no ofrecen un calendario completo de fechas verificable, el bot no inventa días exactos. Las noticias sobre unlocks se marcan para comprobación. No se infiere concentración de holders sin un indexador on-chain adecuado. No se usa CoinGecko ni se requiere su API key.
- Para activar las fuentes autenticadas, añade las claves en GitHub → Settings → Secrets and variables → Actions. Nunca pegues las claves en el código ni en el chat.
- El workflow admite `chain`, `contract` y `defillama_slug` como entradas opcionales. No rellenarlas con datos adivinados.
- Noticias, votos, perfiles y datos DEX no equivalen a verificación independiente del proyecto, seguridad del contrato o legitimidad del equipo. El informe conserva las fuentes y limitaciones.

Fuentes técnicas: [DEX Screener API](https://docs.dexscreener.com/api/reference), [DeFiLlama API](https://api-docs.defillama.com/) y [CryptoPanic API](https://cryptopanic.com/developers/api/).
