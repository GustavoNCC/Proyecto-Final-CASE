# Capa física del Equipo 1 (copia sin cambios)

Estos archivos son del **Equipo 1** (maqueta, puertas e interbloqueo físico),
copiados **sin modificar** de su repositorio ([ZubScale/equipo1-Maqueta-e-interbloqueo](https://github.com/ZubScale/equipo1-Maqueta-e-interbloqueo), commit `06c7c98`, el último al 6 dic):

| Archivo | Qué usa el nodo |
| :--- | :--- |
| `interbloqueo.py` | `Antecamara`: interbloqueo, cierre por cruce en el PIR, presencia para la interior, alarma y `reset` |
| `puertas.py` | Estado de cada puerta: `CERRADA`, `ABIERTA`, `MOVIENDO`, `DESCONOCIDO` |
| `hardware.py` | `HardwareReal`: botones, PIR, LEDs, buzzer y servos (0° / 140°) |
| `audio.py` | `Bocina`: `exito.wav`, `error.wav`, `fallo.wav` por la bocina USB |
| `config.py` | Pines, ángulos, tiempos y puertas que requieren presencia |
| `sounds/` | Los tres sonidos |

**No se editan aquí.** Cualquier cambio de calibración (ángulos, `TIEMPO_PASO`,
pines, bocina) lo hace el Equipo 1 en su repositorio y se vuelve a copiar:

```bash
./despliegue/actualizar_equipo1.sh /ruta/a/equipo1-Maqueta-e-interbloqueo
```

También se puede usar directamente la carpeta del Equipo 1 en la Raspberry, sin
copiarla, con `equipo1 = "/home/pi/equipo1-Maqueta-e-interbloqueo"` en `config/raspberry-unica.toml`.

El nodo (Equipo 2) solo llama a `Antecamara.solicitar_apertura(puerta, autorizado)`,
el punto de integración que el Equipo 1 publicó en su README.
