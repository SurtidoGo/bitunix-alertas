# Bitunix alertas — respaldo V7 original

Esta rama conserva la V7 original sin las modificaciones de la V7 integrada.

- `main.py` y `oro_giro.py`: codigo de la V7 original.
- `.github/workflows/scanner.yml`: ejecucion manual de la V7 original.
- `.github/workflows/scanner-v7-integrada.yml`: ejecucion automatica de la rama `v7-integrada-ob-retest` cada 10 minutos y bajo demanda.
- `.github/workflows/test-v7-refuerzo.yml`: pruebas de regresion de la V7 integrada.

La version operativa reforzada y su historial de backtests estan en la rama `v7-integrada-ob-retest`.
La rama experimental V7.1 se conserva separada como `v7-1-niveles-retest`.
