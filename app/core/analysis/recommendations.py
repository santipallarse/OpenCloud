"""Recomendaciones unificadas de todos los módulos, ordenadas por importancia.

Cada recomendación viene de un módulo concreto (con sus datos medidos). Aquí solo
se reúnen, se eliminan duplicados y se ordenan. Si un módulo falla, el resto se
muestra igualmente y se indica qué no se pudo analizar.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field

log = logging.getLogger(__name__)

ORDER = {"bad": 0, "warn": 1, "info": 2}


@dataclass
class Item:
    id: str
    level: str                     # "bad" | "warn" | "info"
    area: str
    title: str
    detail: str
    page: str | None = None        # página de la aplicación donde se gestiona
    actions: Callable[[], list] | None = None
    action_label: str = ""
    requires_admin: bool = False


@dataclass
class Report:
    items: list[Item] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)

    def count(self, level: str) -> int:
        return sum(1 for i in self.items if i.level == level)


def _windows() -> list[Item]:
    from app.core.windows.checks import run_all

    out = []
    for c in run_all():
        if c.level == "ok":
            continue
        out.append(Item(f"win:{c.id}", c.level, c.area, c.title, c.detail, "windows", c.actions, c.action_label,
                        c.requires_admin))
    return out


def _startup() -> list[Item]:
    from app.core.startup import advisor as A
    from app.core.startup.actions import toggle_action
    from app.core.startup.entries import scan

    entries = scan()
    out = []
    for e in entries:
        adv = A.advise(e)
        if not e.enabled and adv.level == A.ENABLE:
            out.append(Item(f"startup:enable:{e.id}", "warn", "Inicio", f"«{e.display_name}» está desactivado al inicio",
                            adv.reason, "startup", lambda e=e: [toggle_action(e, True)], "Activar", e.requires_admin))
    extra = [e for e in entries if e.enabled and A.advise(e).level in (A.DISABLE, A.BROKEN)]
    if extra:
        names = ", ".join(e.display_name for e in extra[:5]) + ("…" if len(extra) > 5 else "")
        out.append(Item("startup:disable", "warn" if len(extra) >= 3 else "info", "Inicio",
                        f"{len(extra)} programa(s) prescindibles se abren al iniciar Windows",
                        f"{names}. No hace falta que estén abiertos desde el arranque: ocupan memoria y retrasan el "
                        "inicio. Desactivarlos no los desinstala.", "startup",
                        lambda ex=extra: [toggle_action(e, False) for e in ex], "Desactivarlos",
                        any(e.requires_admin for e in extra)))
    return out


def _hardware(sessions) -> list[Item]:
    from app.core.hardware.analysis import analyze
    from app.core.hardware.inventory import collect

    out = []
    for f in analyze(collect(include_drivers=True), sessions):
        if f.level == "ok":
            continue
        out.append(Item(f"hw:{f.area}:{f.title}", f.level, f.area, f.title, f.detail, "hardware"))
    return out


def _memory(mem_inputs) -> list[Item]:
    if not mem_inputs:
        return []
    from app.core.memory import advisor

    out = []
    for r in advisor.recommend(*mem_inputs):
        if r.level == "ok":
            continue
        out.append(Item(f"mem:{r.id}", r.level, "Memoria", r.title, r.detail + (f" {r.benefit}" if r.benefit else ""),
                        "memory"))
    return out


def _processes(findings) -> list[Item]:
    return [Item(f"proc:{f.key}:{f.title}", f.level, "Procesos", f.title, f.detail, "processes") for f in findings or []]


def _cleanup() -> list[Item]:
    from app.core.cleanup import storage as S
    from app.core.cleanup import targets as T

    out = []
    ex = T.default_exclusions()
    running = T.running_names()
    total = sum(T.scan(t, ex, running=running).size for t in T.TARGETS if t.default_on and not t.requires_admin)
    if total >= 200 * 1024 ** 2:
        out.append(Item("clean:temp", "info", "Limpieza", f"Se pueden liberar {total / 1024 ** 2:.0f} MB de temporales",
                        "Archivos temporales y cachés que Windows y los programas vuelven a crear solos.", "cleanup"))
    for d in S.drives():
        if d.total and d.free / d.total < 0.15:
            out.append(Item(f"clean:space:{d.letter}", "warn", "Almacenamiento",
                            f"Queda poco espacio en {d.letter}: ({d.free / 1024 ** 3:.0f} GB libres)",
                            "Revisa en Limpieza qué carpetas ocupan más (la aplicación no borra tus archivos).",
                            "cleanup"))
    return out


def _gaming(games) -> list[Item]:
    return [Item(f"game:onedrive:{g.id}", "warn", "Juegos", f"{g.name} está dentro de OneDrive",
                 "Si OneDrive sincroniza o deja «solo en la nube» archivos del juego, puede haber tirones y cargas "
                 "lentas. Muévelo a una carpeta fuera de OneDrive.", "gaming") for g in games or [] if g.in_onedrive]


def _dedupe(items: list[Item]) -> list[Item]:
    has_low_ram = any(i.id == "mem:low_ram" for i in items)
    out, seen = [], set()
    for i in items:
        if has_low_ram and i.id.startswith("hw:Memoria:Solo"):
            continue  # misma conclusión que la página de Memoria
        if i.id.startswith("hw:Almacenamiento:Poco espacio") and any(x.id.startswith("clean:space") for x in items):
            continue
        key = (i.area, i.title)
        if key not in seen:
            seen.add(key)
            out.append(i)
    return out


def build(mem_inputs=None, process_findings=None, games=None, sessions=()) -> Report:
    """Reúne todo. Llamar en un hilo de fondo (el inventario de hardware tarda unos segundos)."""
    import pythoncom

    pythoncom.CoInitialize()
    rep = Report()
    sources = [
        ("Configuración de Windows", _windows),
        ("Aplicaciones de inicio", _startup),
        ("Hardware", lambda: _hardware(sessions)),
        ("Memoria", lambda: _memory(mem_inputs)),
        ("Procesos", lambda: _processes(process_findings)),
        ("Limpieza", _cleanup),
        ("Juegos", lambda: _gaming(games)),
    ]
    for name, fn in sources:
        try:
            rep.items += fn()
        except Exception as exc:
            log.warning("Análisis de %s falló: %s", name, exc)
            rep.failed.append(name)
    rep.items = _dedupe(rep.items)
    rep.items.sort(key=lambda i: (ORDER.get(i.level, 9), i.actions is None))
    return rep
