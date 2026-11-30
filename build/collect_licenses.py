"""Reúne los textos de licencia de los componentes de terceros que se distribuyen con el programa.

Uso:  python build/collect_licenses.py <carpeta_destino>
Crea <destino>/LICENCIAS/ con un archivo por componente y AVISOS_DE_TERCEROS.txt con el resumen.
Los textos se copian de los paquetes instalados (no se escriben a mano).
"""
from __future__ import annotations

import sys
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# paquete de Python -> (nombre visible, para qué se usa)
COMPONENTS = {
    "PySide6_Essentials": ("Qt for Python (PySide6)", "Interfaz gráfica"),
    "shiboken6": ("Shiboken6", "Enlace de Qt con Python"),
    "pyqtgraph": ("pyqtgraph", "Gráficos en tiempo real"),
    "numpy": ("NumPy", "Cálculo para los gráficos"),
    "psutil": ("psutil", "Lectura de procesos, CPU, memoria y disco"),
    "pywin32": ("pywin32", "Acceso a las API de Windows"),
    "WMI": ("WMI", "Consultas de hardware de Windows"),
    "nvidia-ml-py": ("NVIDIA Management Library (pynvml)", "Temperatura y datos de gráficas NVIDIA"),
}

LGPL_NOTE = """Qt for Python (PySide6) y Qt se distribuyen bajo la licencia GNU LGPL v3.
- Las bibliotecas de Qt se incluyen como archivos independientes (carpeta _internal) y se pueden
  sustituir por otras versiones compatibles.
- El código fuente de Qt y de Qt for Python está disponible en https://code.qt.io y
  https://download.qt.io (versión {version}).
- El código fuente completo de Optimizador PC está publicado junto con este programa.
"""


def license_files(dist: metadata.Distribution) -> list[tuple[str, str]]:
    out = []
    for f in dist.files or []:
        name = f.name.lower()
        if any(k in name for k in ("license", "licence", "copying", "notice")) and not name.endswith((".py", ".pyc")):
            try:
                out.append((f.name, Path(dist.locate_file(f)).read_text(encoding="utf-8", errors="replace")))
            except OSError:
                continue
    return out


def main(dest: Path) -> None:
    lic_dir = dest / "LICENCIAS"
    lic_dir.mkdir(parents=True, exist_ok=True)
    summary = ["Optimizador PC incluye los siguientes componentes de terceros.",
               "Sus licencias completas están en la carpeta LICENCIAS.", ""]
    for pkg, (label, use) in COMPONENTS.items():
        try:
            dist = metadata.distribution(pkg)
        except metadata.PackageNotFoundError:
            continue
        version = dist.version
        lic = dist.metadata.get("License-Expression") or dist.metadata.get("License") or ""
        if len(lic) > 80 or not lic:
            classifiers = [c.split("::")[-1].strip() for c in dist.metadata.get_all("Classifier") or []
                           if c.startswith("License ::")]
            lic = ", ".join(classifiers) or lic[:80]
        files = license_files(dist)
        text = "\n\n".join(f"===== {n} =====\n{t}" for n, t in files) or f"Licencia declarada: {lic}"
        if pkg in ("PySide6_Essentials", "shiboken6"):
            # Los paquetes de Qt no traen el texto de la LGPL: se añade el oficial (gnu.org)
            extra = ROOT / "build" / "licencias_extra"
            gnu = "\n\n".join(f"===== {n} =====\n{(extra / n).read_text(encoding='utf-8')}"
                              for n in ("lgpl-3.0.txt", "gpl-3.0.txt") if (extra / n).is_file())
            text = LGPL_NOTE.format(version=version) + "\n" + gnu + "\n\n" + text
        if pkg == "nvidia-ml-py" and not files:
            text = (f"nvidia-ml-py {version} — Copyright NVIDIA Corporation. Licencia: {lic}.\n"
                    "Texto y código fuente: https://pypi.org/project/nvidia-ml-py/\n")
        (lic_dir / f"{label.split(' (')[0].replace(' ', '_')}.txt").write_text(text, encoding="utf-8-sig")
        summary.append(f"- {label} {version} — {use}. Licencia: {lic}")
    pm = ROOT / "tools" / "presentmon" / "LICENSE.txt"
    if pm.is_file():
        (lic_dir / "PresentMon.txt").write_text(pm.read_text(encoding="utf-8"), encoding="utf-8-sig")
        summary.append("- PresentMon 2.6.0 (Intel Corporation) — Medición de FPS. Licencia: MIT")
    summary.append(f"- Python {sys.version.split()[0]} — Intérprete incluido. Licencia: PSF License")
    py_lic = Path(sys.base_prefix) / "LICENSE.txt"
    (lic_dir / "Python.txt").write_text(
        py_lic.read_text(encoding="utf-8", errors="replace") if py_lic.is_file() else
        "Python Software Foundation License. Texto completo: https://docs.python.org/3/license.html\n",
        encoding="utf-8-sig")
    own = ROOT / "LICENSE"
    if own.is_file():
        (dest / "LICENCIA.txt").write_text(own.read_text(encoding="utf-8"), encoding="utf-8-sig")
    (dest / "AVISOS_DE_TERCEROS.txt").write_text("\n".join(summary) + "\n", encoding="utf-8-sig")
    print(f"Licencias en {lic_dir} ({len(list(lic_dir.iterdir()))} archivos)")


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "build" / "licencias_tmp")
