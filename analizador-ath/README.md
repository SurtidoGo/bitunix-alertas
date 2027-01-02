# Analizador ATH / Trending — v2

Analizador independiente para estudiar una moneda concreta detectada como trending o rompiendo máximos. No modifica V7 ni el escáner Diario y no ejecuta operaciones.

## Ejecución
GitHub Actions → Analizador ATH - estructura y plan → Run workflow.
- symbol: contrato perpetuo de Bitunix, por ejemplo MAGMAUSDT.
- days: 7 recomendado; acepta entre 2 y 30 días.

## Datos y análisis
La fuente principal de mercado es la API pública de futuros de Bitunix (fapi.bitunix.com), sin API keys:
- Velas cerradas 15m, 1h, 4h y 1D.
- Histórico configurable de 2–30 días para 15m/1h; contexto ampliado mínimo de 14 días en 4H y 60 días en 1D para que SMA50 no quede sin datos.
- Paginación hacia atrás con `endTime` exclusivo; una página corta no detiene la búsqueda. Si Bitunix no tiene velas anteriores (por ejemplo, contrato recién listado), el informe conserva el análisis cuando hay al menos 48 horas y marca explícitamente la ventana real disponible.
- Calidad del histórico: días solicitados frente a días reales, cobertura completa/incompleta y edad de la última vela cerrada.
- Precio/ticker en vivo del mismo contrato en Bitunix, separado del cierre de la última vela 15m cerrada.
- Diferencia porcentual entre ticker y último cierre, hora de captura y aviso cuando la diferencia sea grande o la vela esté retrasada.
- Las zonas 15m se ordenan respecto al ticker vivo; las medias y tendencias siguen calculándose con velas cerradas.
- Pivotes y zonas agrupadas de soporte/resistencia.
- Pools aproximados de máximos/mínimos iguales (liquidez).
- Order blocks heurísticos: última vela contraria antes de un desplazamiento amplio.
- SMA20/SMA50 y alineación multitemporal.
- Comparación del volumen cotizado del impulso y del retroceso en 15m.
- Escenario de entrada LONG condicional, referencia de stop, resistencias objetivo e invalidación. Si faltan condiciones, devuelve WAIT / WAIT_PULLBACK; no fuerza una entrada.

## Estados y controles de calidad
- ANALYSIS_READY: marcos temporales obligatorios descargados y ventana 15m >= 47 horas. No significa que se hayan conseguido todos los días solicitados: revisar `history_15m_window_complete` y `history_15m_days_actual`.
- DATA_INSUFFICIENT: símbolo inexistente, API fallida o datos incompletos. El workflow falla para evitar un SUCCESS engañoso, pero intenta publicar el JSON parcial para diagnóstico.
- Se ejecutan py_compile y pruebas unitarias antes de consultar mercado. Las pruebas cubren paginación tras una página corta y separación entre precio vivo y último cierre.

## Límites importantes
- El análisis técnico es una aproximación; los niveles son zonas, no precios garantizados.
- Order blocks y liquidez son heurísticas basadas en OHLCV, no lectura de libro ni flujo institucional.
- Volumen OHLCV no es CVD/Delta.
- El plan actual está orientado a escenarios LONG; no abre, modifica ni cierra posiciones.
- La identificación del proyecto, contrato/red, tokenomics, unlocks, noticias y redes sociales requiere investigación pública adicional y debe contrastarse antes de atribuir información a un token cuando el símbolo sea ambiguo.
- No se calculan probabilidades de éxito ni se promete rentabilidad.
