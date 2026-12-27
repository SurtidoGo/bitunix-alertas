# Investigación independiente: rupturas y retesteos — motor v2.1

Este estudio vive en la rama `investigacion-rupturas-retests-v2`. Es independiente y **no modifica V7, `main.py`, `oro_giro.py` ni el workflow `scanner.yml`**.

## Cómo ejecutarlo
1. Abrir Actions en GitHub.
2. Seleccionar **Investigacion independiente - Rupturas y retesteos**.
3. Pulsar **Run workflow**.
4. Mantener inicialmente 30 días, 25 contratos y volumen mínimo 1.000.000 USDT.
5. Descargar el artefacto `resultados-rupturas-retesteos` al finalizar.

El workflow comprueba sintaxis y pruebas unitarias antes de descargar histórico y ejecutar el estudio.

## Diseño temporal
- 4H: contexto.
- 1H: estructura.
- 15m: señales y evaluación.
- No se utilizan 1m ni 5m como generadores de señales.

Las EMAs 1H/4H se incorporan solo después del cierre real de su vela. La señal de 15m se evalúa al cierre; por tanto, el contexto disponible en ese instante no puede incluir una vela HTF todavía abierta.

## Modalidades y significado exacto
- `BREAK_WICK_PROXY`: el máximo/mínimo de una vela 15m cruza el rango previo. Es una aproximación retrospectiva; **no es una alerta intravela real**.
- `BREAK_CONFIRMED`: el cierre de 15m queda fuera del rango y la vela cierra en la dirección de la ruptura.
- `RETEST_REJECTION_PROXY`: la vela toca la zona y cierra rechazándola. Es una señal preliminar al cierre de 15m, no una lectura intravela.
- `RETEST_CONFIRMED`: además del rechazo, el cierre supera el extremo de la vela 15m anterior.

Las dos modalidades de ruptura tienen cooldown independiente, por lo que la detección por mecha ya no bloquea la detección por cierre. Los eventos derivados de una misma vela se agrupan para identificar dependencia y evitar tratarlos como muestras independientes.

## Evaluación
- Objetivos separados de 0.5R y 1R, stop de 1R y horizonte de 16 velas 15m.
- Si TP y SL aparecen dentro de la misma vela, se asume SL primero.
- Si no se alcanza TP ni SL, se marca salida por tiempo y se valora al cierre de la última vela del horizonte.
- Se resta un coste round-trip configurable (por defecto 0.18% de precio, 0.10% comisión + 0.08% slippage).
- El split es cronológico 70/30 y elimina eventos TRAIN cuyo horizonte cruza el corte.
- Se informan TP-first, SL-first, salidas por tiempo y expectancy neta media/mediana en R.
- MFE/MAE se calculan sobre el horizonte completo de 16 velas, sin detenerse en la primera salida hipotética.
- `estabilidad_clusters.csv` calcula intervalos bootstrap del 95% remuestreando clusters símbolo-día.
- `comparacion_pareada.csv` compara modalidades que comparten grupo de evento, lado y objetivo.

## Clasificación y límites
Se excluyen símbolos conocidos de acciones, índices y materias primas y se inspeccionan metadatos cuando Bitunix los expone. Si la información del exchange es incompleta, no se puede garantizar una clasificación perfecta. El universo solo incluye contratos USDT abiertos en el momento de la ejecución; no reconstruye contratos retirados.

OHLCV no reconstruye el orden exacto de movimientos dentro de una vela, trades ejecutados, Delta/CVD, liquidaciones ni flujo institucional. La entrada de ruptura por mecha se supone en el nivel cruzado y puede no haber sido ejecutable. El estudio no incluye funding ni costes individualizados. Eventos cercanos o agrupados pueden solaparse.

**Es investigación retrospectiva, no un bot de alertas ni una estrategia validada. No demuestra rentabilidad y no debe conectarse a operaciones reales sin validación posterior.**

## Archivos de resultados
- `resumen.csv`: métricas por modalidad/dirección y TRAIN/TEST.
- `eventos.csv`: cada evento, contexto, resultado y expectancy.
- `comparacion_filtros.csv`: filtros exploratorios, no reglas probadas.
- `universo.csv`: contratos incluidos.
- `contratos_excluidos.csv`: símbolos descartados por clasificación.
- `grupos_eventos_solapados.csv`: grupos con más de una observación relacionada.
- `estabilidad_clusters.csv`: estabilidad de expectancy neta por clusters símbolo-día.
- `comparacion_pareada.csv`: diferencias entre modalidades en grupos emparejados.
- `errores.csv`: contratos sin histórico o con error.
- `informe.json`: parámetros, definiciones y limitaciones.
