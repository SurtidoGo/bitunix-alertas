# V7 — estrategia integrada actual

La rama activa de desarrollo es `v7-integrada-ob-retest`. La rama `main` conserva la V7 anterior como respaldo recuperable.

## Funcionamiento de alertas

### Continuación por ruptura y retesteo
- La ruptura fresca de una zona Supply/Demand 1H solo arma el seguimiento; ya no envía una PREALERTA.
- Cuando el precio vuelve a esa zona, se envía **PREALERTA — RETESTEO DETECTADO**.
- Si el retesteo cierra a favor de la ruptura con cuerpo suficiente, se envía **ALERTA — CONTINUACIÓN CONFIRMADA**.
- Si el retesteo todavía no confirma, se espera una vela cerrada posterior.
- Si el precio atraviesa la zona antes de confirmar, el seguimiento se invalida.
- El estado persistente evita repetir avisos de la misma zona.

### Reversiones por doble techo y doble suelo
- Doble techo: dos máximos similares, separados por un valle suficiente, y ruptura bajista confirmada de la línea de cuello; genera SHORT.
- Doble suelo: dos mínimos similares, separados por un máximo suficiente, y ruptura alcista confirmada de la línea de cuello; genera LONG.
- Se usan pivotes confirmados con velas a ambos lados, tolerancia relativa a ATR/precio y ruptura fresca de neckline al cierre de 15m.
- La mera formación visual del segundo máximo/mínimo no genera alerta.
- El volumen relativo y la dominancia de sesión se muestran como contexto, no como prueba de flujo institucional ni como filtro obligatorio.

## Contexto conservado
- Tendencias 1D, 4H y 1H; zonas OB/Supply/Demand, FVG, liquidez, EMA20, RSI, ATR, volumen y presión estimada OHLCV.
- Dominancia compradora/vendedora de sesión desde medianoche de `America/Havana`, estimada a partir de velas 15m.
- Alertas Telegram únicamente. No ejecuta operaciones.

## Automatización y pruebas
- Workflow: `.github/workflows/scanner-v7-integrada.yml`, programado cada 10 minutos y también manual.
- Antes de escanear compila los módulos y ejecuta pruebas sintéticas para doble techo, doble suelo y ausencia de confirmación.
- Usa los secretos existentes `TELEGRAM_TOKEN` y `TELEGRAM_CHAT_ID`.

## Precauciones
- Los patrones y zonas se infieren de OHLCV; no garantizan reversión ni identifican órdenes institucionales.
- Esta actualización cambia la lógica de alertas, pero no demuestra rentabilidad. Debe observarse en vivo y evaluarse con datos posteriores, incluyendo comisiones y deslizamiento.


## Refuerzo de calidad de señales (29-dic-2026)
- Todos los marcos (1D/4H/1H/15M) se filtran para usar solo velas cerradas antes de calcular indicadores.
- Régimen 4H: exige EMA20/EMA50 alineadas, cierre del lado correcto de EMA20 y pendiente EMA50 a favor.
- Acción del precio 15M: cuerpo direccional, cierre cerca del extremo favorable y límite de vela excesivamente extendida.
- Filtro anti-FOMO: no alertar si el cierre queda a más de 1.25 ATR15 de EMA20.
- Niveles: pivotes 2+2 confirmados en 1H, búsqueda de resistencia (LONG) o soporte (SHORT) opuesto y espacio mínimo para no entrar directamente contra una barrera cercana.
- Puntuación mínima elevada de 65 a 75; volumen reducido a evidencia contextual, no se trata como flujo institucional.
- Las PREALERTAS del monitor se guardan internamente y dejan de enviarse a Telegram. Se notifica solo la confirmación; un cooldown global de 60 minutos por símbolo/dirección cubre ambos motores y evita duplicados.
- Cooldown de 60 minutos por símbolo y dirección para las alertas clásicas.
- La V7 original en `main` sigue intacta; este refuerzo vive solo en `v7-integrada-ob-retest`.

### Limitaciones deliberadas
- Los niveles se infieren de OHLCV; no son órdenes reales del libro. Las zonas OB/Supply/Demand ya visitadas después de su impulso se descartan como mitigadas.
- Antes de emitir una señal clásica o una confirmación del monitor se consulta el libro top-5 de Bitunix: spread máximo 0,35% y al menos 1.000 USDT de profundidad agregada en bids y asks. Es un filtro de ejecutabilidad, no una señal direccional.
- La psicología/FOMO se aproxima con extensión del precio y reacción en niveles; el bot no puede conocer las intenciones individuales.
- No se activa un filtro de spread/profundidad hasta verificar el endpoint de order book de Bitunix y probar sus datos reales.
- Estos filtros son hipótesis de selección; deben validarse con backtest cronológico, comisiones, slippage y datos fuera de muestra antes de afirmar mejora de rentabilidad.
