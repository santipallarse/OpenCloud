"""Acciones reversibles.

Toda optimización es una subclase de `Action`. Las acciones se describen solo
con datos serializables (`params`), así que el diario puede reconstruirlas para
deshacerlas incluso días después o tras un reinicio.

Ciclo de vida (lo gestiona SafetyManager, nunca el módulo directamente):
    check()  -> valida protecciones (lanza ProtectedError)
    capture()-> estado actual (se guarda como "antes")
    apply()  -> hace el cambio
    verify() -> comprueba que el cambio está hecho de verdad
    undo(before) -> vuelve al estado "antes"
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, ClassVar

_REGISTRY: dict[str, type["Action"]] = {}


class PreconditionError(Exception):
    """No se puede aplicar ahora (p. ej. el juego está abierto). Mensaje apto para el usuario."""


def register(cls: type["Action"]) -> type["Action"]:
    if not cls.action_type:
        raise ValueError(f"{cls.__name__} necesita action_type")
    _REGISTRY[cls.action_type] = cls
    return cls


def action_from(action_type: str, params: dict[str, Any]) -> "Action":
    try:
        cls = _REGISTRY[action_type]
    except KeyError:
        raise LookupError(f"Tipo de acción desconocido: {action_type}") from None
    return cls(**params)


class Action(ABC):
    action_type: ClassVar[str] = ""
    category: ClassVar[str] = "General"

    #: texto corto para la lista ("Desactivar Discord al inicio")
    title: str = ""
    #: qué hace, en lenguaje llano
    description: str = ""
    #: qué beneficio puede aportar (sin prometer cifras)
    benefit: str = ""
    #: "bajo" | "medio" | "alto"
    risk: str = "bajo"
    requires_admin: bool = False
    requires_reboot: bool = False

    @property
    @abstractmethod
    def params(self) -> dict[str, Any]:
        """Datos mínimos para reconstruir la acción (JSON)."""

    def check(self) -> None:
        """Lanza ProtectedError si la acción toca algo protegido."""

    @abstractmethod
    def capture(self) -> Any:
        """Estado actual del elemento que se va a modificar (JSON)."""

    @abstractmethod
    def apply(self) -> None: ...

    @abstractmethod
    def verify(self) -> bool:
        """True si el sistema está en el estado deseado tras apply()."""

    @abstractmethod
    def undo(self, before: Any) -> None:
        """Restaura `before` (lo que devolvió capture() antes de aplicar)."""

    def obsolete(self) -> bool:
        """True si el cambio ya no existe por sí solo (p. ej. el proceso afectado se cerró)."""
        return False

    def is_restored(self, before: Any) -> bool:
        """True si el sistema vuelve a estar como `before` (tras undo)."""
        return self.capture() == before

    def backup(self, folder) -> str | None:
        """Copia de seguridad adicional opcional (p. ej. exportar la clave .reg)."""
        return None

    def preview(self) -> str:
        """Descripción exacta del cambio, para el diálogo de confirmación."""
        return self.description

    def describe_state(self, state: Any) -> str:
        return str(state)
