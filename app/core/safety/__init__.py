"""Capa de seguridad.

Ningún módulo modifica el sistema directamente: todo cambio es una `Action`
que pasa por `SafetyManager`, que se encarga de:

1. Comprobar permisos y protecciones (servicios críticos, rutas del sistema,
   claves de registro de seguridad).
2. Guardar el estado anterior (y una copia .reg cuando se toca el registro).
3. Registrar la operación en el diario antes de aplicarla.
4. Aplicar y verificar que el cambio se hizo de verdad.
5. Si algo falla, revertir automáticamente.
6. Permitir deshacer cada cambio por separado o todos a la vez.
"""
