"""Núcleo del nodo de acceso (Equipo 2).

    config            raspberry-unica.toml + un archivo TOML por puerta (nodo lógico)
    vocabulario       traducción al vocabulario del servidor central
    cliente_central   HTTP(S) hacia el servidor del Equipo 3
    almacen           bandeja de eventos y caché (SQLite)
    equipo1           capa física del Equipo 1 (antecámara, interbloqueo, alarma)
    consola           comandos de mantenimiento del Equipo 1 (estado, reset...)
    servicio          decisión en línea / sin conexión y sincronización
    gpio_simulado     GPIO falso para probar sin Raspberry
"""
