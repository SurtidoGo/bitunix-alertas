# V7 Integrada — OB, Supply/Demand y retesteos

Rama independiente: `v7-integrada-ob-retest`. La V7 original en `main` se conserva como respaldo.

## Qué conserva
- Núcleo de señales V7: contexto 1D, tendencia 4H/1H, confirmación EMA20 15M, score, niveles y alertas manuales por Telegram.
- Futuros USDT Bitunix; no ejecuta operaciones.
- Presión OHLCV 1M como estimación, no Delta/CVD real.

## Qué añade
- Mensaje Telegram compacto con entrada, SL/TP, tendencia, OB/FVG, liquidez, volumen y presión resumida.
- Monitor independiente que no depende de que la señal clásica supere el score mínimo.
- Zonas Supply y Demand/OB en 1H.
- PREALERTA al detectar cierre 15M rompiendo la zona.
- ALERTA de RETESTEO cuando el precio vuelve a esa misma zona.
- ALERTA de REBOTE CONFIRMADO cuando el retesteo cierra de nuevo a favor de la ruptura.
- Dominancia compradora/vendedora de la sesión de Cuba calculada con volumen y dirección de velas 15M. Es una aproximación OHLCV, no flujo agresor real.
- Estado persistente para evitar repetir el mismo aviso.

## Automatización
El workflow independiente `.github/workflows/scanner-v7-integrada.yml` se programa cada 10 minutos y también permite ejecución manual. Usa los secretos TELEGRAM_TOKEN y TELEGRAM_CHAT_ID ya existentes.

## Precauciones
- Los avisos de ruptura/retest son informativos, no órdenes de entrada automáticas.
- Dominancia de sesión no bloquea por sí sola los eventos; se muestra como contexto.
- Las zonas se calculan algorítmicamente a partir de vela contraria + desplazamiento; no son niveles institucionales garantizados.
- Debe observarse en vivo y medirse antes de considerarla una mejora rentable.
