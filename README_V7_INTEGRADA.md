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
