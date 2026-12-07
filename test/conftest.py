"""Omite las pruebas heredadas cuyas dependencias no están instaladas.

En la Raspberry (con requirements-mobile-api.txt instalado) se ejecutan todas.
"""
import importlib.util

_DEPENDENCIAS = {
    "test_db_conexion_admin.py": ("argon2", "mysql"),
    "test_mobile_api_access_requests.py": ("fastapi",),
    "test_mobile_api_presence.py": ("fastapi",),
    "test_mobile_api_rate_limit.py": ("fastapi",),
    "test_mobile_api_sessions.py": ("fastapi",),
    "test_mobile_security.py": ("fastapi", "argon2"),
    "test_alternativas_pir.py": ("tkinter",),
}

collect_ignore = [
    archivo for archivo, modulos in _DEPENDENCIAS.items()
    if any(importlib.util.find_spec(m) is None for m in modulos)
]
