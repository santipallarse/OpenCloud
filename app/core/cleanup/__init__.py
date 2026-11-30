"""Limpieza de archivos temporales y análisis del almacenamiento.

Borrar archivos no se puede deshacer, así que la limpieza es deliberadamente
conservadora:
- solo carpetas de temporales y cachés que Windows o los programas recrean solos,
- nunca archivos del sistema ni documentos del usuario,
- en los temporales, solo archivos sin tocar en las últimas 24 h,
- se omiten los archivos en uso y los enlaces/uniones (no se sigue ningún atajo),
- vista previa con tamaños antes de borrar y confirmación del usuario,
- registro de cada limpieza con lo borrado y el espacio liberado real.
"""
