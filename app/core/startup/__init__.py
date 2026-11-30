"""Aplicaciones que se inician con Windows.

Se usan exactamente las mismas fuentes y el mismo mecanismo que el Administrador
de tareas (pestaña «Aplicaciones de arranque») y Configuración › Aplicaciones › Inicio:

- Desactivar NO borra la entrada ni desinstala nada: se marca como desactivada en
  la clave StartupApproved (o en el estado de la tarea de inicio de la Store).
- Por eso el cambio se ve también en el Administrador de tareas y se puede revertir
  desde allí o desde el Historial de esta aplicación.
"""
