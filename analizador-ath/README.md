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
- Paginación hacia atrás con `endTime` exclusivo. Las páginas cortas no terminan por sí solas la descarga; existe un límite de páginas para evitar bucles de peticiones ante respuestas anómalas, y cualquier ventana no cubierta queda marcada como incompleta.
- Valida OHLC positivos y coherentes, volúmenes no negativos, duplicados y huecos temporales.
- Informa días solicitados/reales, cobertura, huecos, antigüedad de última vela y diferencia entre ticker vivo y último cierre 15m.
- Precio vivo solo para referencia de mercado; indicadores y estructura se calculan con velas cerradas.

## Análisis técnico

- Pivotes, soportes/resistencias agrupados, rangos y ATR.
- Pools aproximados de máximos/mínimos iguales.
- Order blocks heurísticos (última vela opuesta antes de desplazamiento); no representan actividad institucional observada.
- SMA20/SMA50 y alineación 15m/1h/4h/1D.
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

## Pruebas

GitHub Actions ejecuta `py_compile` y pruebas unitarias para niveles, paginación, precio vivo/cierre, volumen relativo, doji de alto volumen, retroceso de menor volumen, volumen inválido y ruptura + retest.

## Referencias metodológicas

Consulta [REFERENCIAS_VOLUMEN.md](REFERENCIAS_VOLUMEN.md) para fuentes oficiales y estudios revisados.

## Investigación fundamental y de noticias

- `research.py` genera un segundo informe `ath_research.json` junto al análisis técnico.
- DEX Screener busca pares por ticker base (por ejemplo, `MAGMAUSDT` → `MAGMA`) solo para mostrar candidatos; nunca declara identidad confirmada por ticker. Cuando hay precio Bitunix, ordena candidatos por proximidad de precio y luego liquidez, y agrupa pools duplicados por red+contrato. Separa los candidatos con diferencia de precio ≤5% de las colisiones de ticker; ese umbral es solo un filtro heurístico y no demuestra identidad. Para revisar el token correcto se deben indicar `chain` y `contract` exactos.
- DeFiLlama se consulta solo con `defillama_slug` explícito; devuelve datos del protocolo como TVL, cadenas, categoría, enlaces y auditorías si la fuente los publica.
- CryptoPanic se consulta si está configurado el secreto `CRYPTOPANIC_AUTH_TOKEN`; de lo contrario queda como `NOT_CONFIGURED`.
- Para activar las fuentes autenticadas, añade las claves en GitHub → Settings → Secrets and variables → Actions. Nunca pegues las claves en el código ni en el chat.
- El workflow admite `chain`, `contract` y `defillama_slug` como entradas opcionales. No rellenarlas con datos adivinados.
- Noticias, votos, perfiles y datos DEX no equivalen a verificación independiente del proyecto, seguridad del contrato o legitimidad del equipo. El informe conserva las fuentes y limitaciones.

Fuentes técnicas: [DEX Screener API](https://docs.dexscreener.com/api/reference), [DeFiLlama API](https://api-docs.defillama.com/) y [CryptoPanic API](https://cryptopanic.com/developers/api/).
