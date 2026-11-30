"""Etapa 11: preparación del ejecutable."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_all_action_types_registered_in_fresh_process():
    """En un proceso nuevo, sin abrir ninguna página, el gestor debe conocer todos los tipos de cambio."""
    code = (
        "import sys; sys.path.insert(0, r'%s');"
        "import tempfile, pathlib;"
        "from app.core.safety.manager import SafetyManager;"
        "from app.core.safety import actions;"
        "t = pathlib.Path(tempfile.mkdtemp());"
        "SafetyManager(t/'j.db', t/'b');"
        "print(sorted(actions._REGISTRY))" % ROOT
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120).stdout
    for t in ("registry.set_value", "registry.delete_value", "file.ini", "startup.toggle", "process.priority",
              "power.plan", "power.delete_plan", "service.start_type", "visual.animations"):
        assert t in out, t
