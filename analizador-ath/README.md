# Analizador ATH / Trending

Módulo independiente para investigar una moneda concreta que esté ganando tendencia o explorando máximos históricos. No modifica Diario, V7 ni sus workflows.

## Uso
El workflow manual `Analizador ATH - snapshot` recibe un símbolo (por ejemplo `MAGMAUSDT`) y genera un artefacto JSON con:
- ficha CoinGecko encontrada por búsqueda de símbolo;
- ticker, mark price, funding y velas OHLCV de Binance USD-M futures (si el contrato existe);
- ventanas 15m, 1h y 4h;
- máximos y mínimos de las velas descargadas, variación y volumen.

El snapshot es evidencia de mercado, no una recomendación automática ni una señal de entrada. La investigación de proyecto, tokenomics, noticias, redes y escenarios se completa con fuentes públicas actuales y análisis humano; no se inventan objetivos ni probabilidades.

## Límites
- El símbolo puede ser ambiguo: comprobar nombre, contrato y red antes de atribuir noticias o tokenomics.
- Binance futures no equivale a Bitunix. Verificar el precio/contrato en el exchange donde se ejecutará.
- ATH histórico global debe contrastarse con varias fuentes; máximos de las velas descargadas no son necesariamente el ATH.
- El módulo no ejecuta operaciones ni solicita claves privadas/API keys.
