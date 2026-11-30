"""Análisis de memoria RAM: consumo por aplicación, fugas y recomendaciones.

No se usan técnicas de "vaciado de RAM" (EmptyWorkingSet, purga de la lista en
espera): obligan a Windows a volver a leer del disco lo que ya tenía en memoria
y empeoran el rendimiento. La memoria en caché no es memoria desperdiciada.
"""
