"""Diagnóstico: posibles cuellos de botella y configuraciones mejorables del hardware.

Cada hallazgo dice qué se ha visto (con el dato), por qué importa y qué hacer.
Lo que no se puede arreglar por software (p. ej. poca RAM) se dice tal cual.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date

from app.core.hardware.inventory import Inventory

GB = 1024 ** 3


@dataclass(frozen=True)
class Finding:
    level: str              # "ok" | "info" | "warn" | "bad"
    area: str               # Pantalla, Memoria, Gráfica…
    title: str
    detail: str
    action: dict = field(default_factory=dict)   # {"kind": "open", "target": "ms-settings:…", "label": "…"}


def _years(d: date | None, today: date) -> float | None:
    return (today - d).days / 365.25 if d else None


def bottleneck_from_sessions(sessions: Sequence) -> list[Finding]:
    """Qué limita el rendimiento en las partidas grabadas (por juego, última partida ≥ 5 min)."""
    out = []
    seen = set()
    for s in sessions:
        if s.game_id in seen or s.minutes < 5:
            continue
        seen.add(s.game_id)
        gpu, core, ram, fps = s.avg("gpu"), s.avg("cpu_core_max"), s.avg("ram"), s.avg("fps")
        if gpu is None:
            continue
        fps_txt = f" a {fps:.0f} FPS de media" if fps else ""
        if ram is not None and ram >= 92:
            out.append(Finding("warn", "Juegos", f"{s.game_name}: limitado por la memoria RAM",
                               f"La RAM estuvo al {ram:.0f} % de media{fps_txt}. Windows tuvo que usar el disco como "
                               "memoria, lo que provoca tirones. Cierra otros programas antes de jugar; la solución "
                               "de fondo es ampliar la RAM."))
        elif gpu >= 90:
            out.append(Finding("ok", "Juegos", f"{s.game_name}: la gráfica trabaja al máximo",
                               f"Uso medio de la gráfica del {gpu:.0f} %{fps_txt}. Es lo esperable en un juego: el "
                               "límite lo pone la gráfica. Para más FPS, baja ajustes gráficos (sombras, resolución)."))
        elif core is not None and core >= 90 and gpu < 75:
            out.append(Finding("warn", "Juegos", f"{s.game_name}: limitado por el procesador",
                               f"La gráfica solo estuvo al {gpu:.0f} % mientras algún núcleo del procesador iba al "
                               f"{core:.0f} %{fps_txt}. Subir ajustes gráficos apenas costará FPS; bajar distancia de "
                               "visión o densidad de multitudes, y cerrar programas en segundo plano, sí ayuda."))
        elif fps and gpu < 75:
            out.append(Finding("info", "Juegos", f"{s.game_name}: ni la gráfica ni el procesador van al máximo",
                               f"Gráfica al {gpu:.0f} %, núcleo más cargado al {core or 0:.0f} %{fps_txt}. Lo más "
                               "probable es un límite de FPS o la sincronización vertical: el equipo tiene margen."))
    return out


def analyze(inv: Inventory, sessions: Sequence = (), today: date | None = None) -> list[Finding]:
    today = today or date.today()
    f: list[Finding] = []

    # ------------------------------------------------------------ problemas
    for d in inv.problems:
        f.append(Finding("bad", "Dispositivos", f"Dispositivo con problemas: {d.name}",
                         f"Windows indica: {d.meaning} (código {d.code}). Revisa el Administrador de dispositivos; "
                         "suele arreglarse reinstalando o actualizando su controlador.",
                         {"kind": "open", "target": "devmgmt.msc", "label": "Administrador de dispositivos"}))

    # ------------------------------------------------------------ pantalla
    for m in inv.displays:
        if m.width * m.height < m.native_width * m.native_height * 0.98:
            f.append(Finding("warn", "Pantalla", f"Escritorio a {m.width}×{m.height} en una pantalla de "
                                                 f"{m.native_width}×{m.native_height}",
                             "Al no usar la resolución nativa, el escritorio y las ventanas se ven borrosos. Los "
                             "juegos a pantalla completa usan su propia resolución, así que no ganan rendimiento con "
                             "esto (solo los que van en ventana sin bordes). Para que el texto se vea más grande sin "
                             "perder nitidez, usa la escala (125 %, 150 %) en lugar de bajar la resolución.",
                             {"kind": "open", "target": "ms-settings:display", "label": "Configuración de pantalla"}))
        if m.refresh < m.max_refresh:
            f.append(Finding("warn", "Pantalla", f"Pantalla a {m.refresh} Hz pudiendo ir a {m.max_refresh} Hz",
                             "Con más hercios el movimiento se ve más fluido y los juegos pueden mostrar más FPS. "
                             "Cámbialo en Configuración › Pantalla › Pantalla avanzada.",
                             {"kind": "open", "target": "ms-settings:display-advanced",
                              "label": "Pantalla avanzada"}))
        elif m.max_refresh >= 100:
            f.append(Finding("ok", "Pantalla", f"Pantalla a su frecuencia máxima ({m.refresh} Hz)",
                             "Bien configurada para juegos."))

    # ------------------------------------------------------------ memoria
    if inv.ram:
        ch = inv.channels
        if (ch == 1) or (ch is None and len(inv.ram) == 1):
            f.append(Finding("warn", "Memoria", "Memoria en un solo canal",
                             "Con un único módulo (o todos en el mismo canal), el procesador y sobre todo la gráfica "
                             "integrada tienen la mitad de ancho de banda. Añadir un módulo igual en la otra ranura "
                             "suele mejorar los juegos de forma notable."))
        elif ch and ch >= 2:
            f.append(Finding("ok", "Memoria", "Memoria en doble canal",
                             f"{len(inv.ram)} módulos en canales distintos: el ancho de banda es el máximo."))
        slow = [m for m in inv.ram if m.speed_mhz and m.configured_mhz and m.configured_mhz < m.speed_mhz * 0.95]
        if slow:
            m = slow[0]
            f.append(Finding("warn", "Memoria", f"La RAM funciona a {m.configured_mhz} MHz pudiendo ir a {m.speed_mhz} MHz",
                             "En sobremesa se corrige activando el perfil XMP/EXPO en la BIOS. En portátiles la "
                             "velocidad la fija el fabricante y normalmente no se puede cambiar."))
        total = inv.ram_total or sum(m.capacity for m in inv.ram)
        if total < 12 * GB:
            free = (inv.ram_slots - len(inv.ram)) if inv.ram_slots else None
            how = ("sustituyendo los módulos actuales (no quedan ranuras libres)" if free == 0 else
                   "añadiendo módulos en las ranuras libres" if free else "ampliándola")
            f.append(Finding("warn", "Memoria", f"Solo {total / GB:.0f} GB de RAM".replace(".", ","),
                             f"Es el principal límite para juegos actuales y para tener el navegador abierto a la vez. "
                             f"Se puede mejorar {how}; 16 GB en doble canal es lo recomendable. Ningún ajuste de "
                             "software añade memoria. Más detalle en la página Memoria RAM."))

    # ------------------------------------------------------------ gráficas
    for g in inv.gpus:
        age = _years(g.driver_date, today)
        if age is None:
            continue
        if not g.integrated and age > 1:
            f.append(Finding("warn", "Gráfica", f"Controlador de {g.name} de hace {age:.0f} año(s)",
                             "Los controladores nuevos suelen traer mejoras para juegos recientes. Actualízalo desde "
                             "la aplicación del fabricante (NVIDIA App / AMD Software) o su web."))
        elif not g.integrated:
            f.append(Finding("ok", "Gráfica", f"Controlador de {g.name} reciente",
                             f"Versión {g.nvidia_driver or g.driver_version}, del {g.driver_date:%d/%m/%Y}."))
        elif age > 1.5:
            f.append(Finding("info", "Gráfica", f"Controlador de {g.name} de hace {age:.0f} año(s)",
                             "Es la gráfica integrada; actualizarlo es menos importante si juegas con la dedicada."))
        if g.pcie_width and g.pcie_max_width and g.pcie_width < g.pcie_max_width:
            f.append(Finding("info", "Gráfica", f"{g.name} conectada a PCIe {g.pcie_gen or ''}.0 x{g.pcie_width} "
                                                f"(admite x{g.pcie_max_width})",
                             "Es habitual en portátiles: el fabricante reserva líneas PCIe para otros componentes. Con "
                             "gráficas de gama media el impacto es pequeño. No se puede cambiar por software."))

    # ------------------------------------------------------------ discos
    for d in inv.disks:
        if d.health and d.health != "Correcto":
            f.append(Finding("bad", "Almacenamiento", f"El disco {d.letter}: indica estado «{d.health}»",
                             "Haz copia de seguridad de tus archivos importantes cuanto antes y revisa el disco."))
        if d.media == "HDD" and d.letter.upper() == "C":
            f.append(Finding("warn", "Almacenamiento", "Windows está instalado en un disco duro mecánico (HDD)",
                             "Es el componente que más ralentiza el arranque y la carga de programas y juegos. "
                             "Cambiar a un SSD es la mejora más notable que se puede hacer."))
        elif d.media == "SSD":
            f.append(Finding("ok", "Almacenamiento", f"Disco {d.letter}: SSD {d.bus or ''}".strip(),
                             f"{d.model or ''} en estado {d.health or 'desconocido'}."))
        if d.total and d.free / d.total < 0.10:
            f.append(Finding("warn", "Almacenamiento", f"Poco espacio libre en {d.letter}:",
                             f"Solo queda el {d.free / d.total * 100:.0f} %. Un SSD casi lleno se vuelve más lento y "
                             "Windows necesita espacio para actualizaciones. Revisa la página Limpieza."))

    # ------------------------------------------------------------ batería
    b = inv.battery
    if b and b.health_pct is not None:
        if b.health_pct < 60:
            f.append(Finding("warn", "Batería", f"Batería al {b.health_pct:.0f} % de su capacidad original",
                             f"{b.cycles or '?'} ciclos de carga. Dura bastante menos que nueva; valora sustituirla."))
        elif b.health_pct < 80:
            f.append(Finding("info", "Batería", f"Batería al {b.health_pct:.0f} % de su capacidad original",
                             f"{b.cycles or '?'} ciclos de carga. Desgaste normal con el uso."))
        else:
            f.append(Finding("ok", "Batería", f"Batería al {b.health_pct:.0f} % de su capacidad original",
                             f"{b.cycles if b.cycles is not None else '?'} ciclos de carga."))

    # ------------------------------------------------------------ BIOS / drivers antiguos
    s = inv.system
    age = _years(s.bios_date, today)
    if age is not None and age > 3:
        f.append(Finding("info", "Sistema", f"BIOS {s.bios_version} del {s.bios_date:%d/%m/%Y}",
                         f"Tiene {age:.0f} años. Comprueba si {s.manufacturer or 'el fabricante'} ofrece una versión "
                         "nueva (por ejemplo, con HP Support Assistant). Actualizar la BIOS tiene cierto riesgo: hazlo "
                         "solo desde la herramienta oficial y con el cargador conectado."))
    old = [d for d in inv.drivers if d.kind in ("NET", "MEDIA", "BLUETOOTH") and (_years(d.date, today) or 0) > 3]
    if old:
        names = ", ".join(sorted({d.device for d in old})[:4])
        f.append(Finding("info", "Controladores", f"{len(old)} controlador(es) de hace más de 3 años",
                         f"{names}. Si funcionan bien no es urgente; si notas fallos de red o sonido, busca "
                         "versiones nuevas en la web de soporte del fabricante del equipo."))

    # ------------------------------------------------------------ partidas
    f += bottleneck_from_sessions(sessions)
    for sess in sessions[:10]:
        gt = sess.summary.get("gpu_temp")
        if gt and gt.get("max", 0) >= 87:
            f.append(Finding("warn", "Temperatura", f"La gráfica llegó a {gt['max']:.0f} °C jugando a {sess.game_name}",
                             "Cerca de su límite reduce la velocidad para enfriarse. Limpia las rejillas, juega sobre "
                             "una superficie dura o usa una base refrigerante."))
            break

    order = {"bad": 0, "warn": 1, "info": 2, "ok": 3}
    f.sort(key=lambda x: order[x.level])
    return f
