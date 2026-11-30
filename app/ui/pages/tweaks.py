"""Página Tweaks: aplica de una vez los ajustes de FPS y de red elegidos (todos reversibles)."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QFrame, QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout, QWidget

from app.core import tweaks as TW
from app.ui.pages.base import BasePage, Card
from app.ui.tasks import run_async
from app.ui.theme import C
from app.utils.admin import is_admin


class TweaksPage(BasePage):
    def __init__(self, ctx) -> None:
        super().__init__("Tweaks",
                         "Ajustes de Windows para más FPS, mejor respuesta y menos latencia de red, aplicados de una "
                         "vez. Todos se pueden deshacer.")
        self.ctx = ctx
        self.bridge = ctx.safety
        self._loaded = False
        self._loading = False
        self.states: dict[str, TW.TweakState] = {}
        self.checks: dict[str, QCheckBox] = {}
        self._state_labels: dict[str, QLabel] = {}

        self.btn_refresh = QPushButton("Actualizar")
        self.btn_refresh.clicked.connect(self.reload)
        self.header_right.addWidget(self.btn_refresh)

        # --- Resumen y acciones
        top = Card("Aplicar tweaks", "tweaks", C.ACCENT)
        self.summary = QLabel("Comprobando el estado de cada ajuste…")
        self.summary.setWordWrap(True)
        top.body.addWidget(self.summary)
        note = QLabel("Antes de aplicar verás la lista exacta de cambios y podrás crear un punto de restauración. "
                      "Cuánto mejora depende del juego y del equipo: para saberlo de verdad, graba una partida en "
                      "Modo Gaming antes y otra después, y compáralas.")
        note.setWordWrap(True)
        note.setObjectName("Muted")
        top.body.addWidget(note)
        row = QHBoxLayout()
        self.btn_apply = QPushButton("Aplicar tweaks seleccionados")
        self.btn_apply.setObjectName("Primary")
        self.btn_apply.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_apply.clicked.connect(self._apply)
        row.addWidget(self.btn_apply)
        self.btn_undo = QPushButton("Deshacer los tweaks")
        self.btn_undo.clicked.connect(self._undo_all)
        row.addWidget(self.btn_undo)
        row.addStretch(1)
        top.body.addLayout(row)
        self.content.addWidget(top)

        self.group_rows: dict[str, QVBoxLayout] = {}
        for gid, icon, color in ((TW.FPS, "gaming", C.GPU), (TW.NET, "network", C.OK)):
            card = Card(TW.GROUP_NAMES[gid], icon, color)
            lay = QVBoxLayout()
            lay.setSpacing(8)
            card.body.addLayout(lay)
            self.group_rows[gid] = lay
            self.content.addWidget(card)
        self.content.addStretch(1)

        for t in TW.TWEAKS:
            self.group_rows[t.group].addWidget(self._row(t))
        self.bridge.changed.connect(self._on_changed)

    # ------------------------------------------------------------------ filas
    def _row(self, t: TW.Tweak) -> QWidget:
        box = QFrame()
        box.setObjectName("TweakRow")
        box.setStyleSheet(f"QFrame#TweakRow {{ background: {C.BG}; border-radius: 10px; }}")
        h = QHBoxLayout(box)
        h.setContentsMargins(14, 10, 14, 10)
        cb = QCheckBox()
        cb.setChecked(t.default_on)
        cb.setCursor(Qt.CursorShape.PointingHandCursor)
        cb.toggled.connect(lambda _=False: self._update_summary())
        self.checks[t.id] = cb
        h.addWidget(cb, 0, Qt.AlignmentFlag.AlignTop)
        v = QVBoxLayout()
        v.setSpacing(2)
        tags = []
        if t.requires_admin:
            tags.append("administrador")
        if t.requires_reboot:
            tags.append("reiniciar")
        tag_html = "".join(f" <span style='color:{C.WARN}; font-size:8pt'>· {x}</span>" for x in tags)
        title = QLabel(f"<b>{t.name}</b>{tag_html}")
        title.setTextFormat(Qt.TextFormat.RichText)
        v.addWidget(title)
        d = QLabel(f"{t.description} <span style='color:{C.TEXT_DIM}'>{t.benefit}</span>")
        d.setTextFormat(Qt.TextFormat.RichText)
        d.setWordWrap(True)
        d.setObjectName("Muted")
        v.addWidget(d)
        h.addLayout(v, 1)
        st = QLabel("…")
        st.setObjectName("Muted")
        st.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        st.setMinimumWidth(150)
        st.setWordWrap(True)
        self._state_labels[t.id] = st
        h.addWidget(st, 0, Qt.AlignmentFlag.AlignVCenter)
        return box

    # ------------------------------------------------------------------ estado
    def on_show(self) -> None:
        if not self._loaded:
            self._loaded = True
            self.reload()

    def _on_changed(self) -> None:
        if self._loaded:
            self.reload()

    def reload(self) -> None:
        if self._loading:
            return
        self._loading = True
        self.btn_refresh.setEnabled(False)

        def work():
            return {t.id: TW.safe_state(t) for t in TW.TWEAKS}

        def done(states):
            self._loading = False
            self.btn_refresh.setEnabled(True)
            self.states = states
            self._render()

        def error(exc):
            self._loading = False
            self.btn_refresh.setEnabled(True)
            self.summary.setText(f"No se pudo comprobar el estado: {exc}")

        run_async(work, done, error)

    def _render(self) -> None:
        admin = is_admin()
        for t in TW.TWEAKS:
            st = self.states.get(t.id)
            lab = self._state_labels[t.id]
            cb = self.checks[t.id]
            if st is None:
                continue
            if st.applied:
                lab.setText("✔ Aplicado")
                lab.setStyleSheet(f"color: {C.OK};")
                cb.setChecked(True)
                cb.setEnabled(False)
            elif not st.available:
                lab.setText("No disponible")
                lab.setStyleSheet(f"color: {C.TEXT_MUTED};")
                cb.setChecked(False)
                cb.setEnabled(False)
            else:
                pending = "Pendiente" if st.applied is False else "Sin comprobar"
                lab.setText(pending + (" · requiere admin" if t.requires_admin and not admin else ""))
                lab.setStyleSheet(f"color: {C.WARN if t.requires_admin and not admin else C.ACCENT};")
                cb.setEnabled(True)
            lab.setToolTip(st.detail)
        self._update_summary()

    def _selected(self) -> list[str]:
        return [tid for tid, cb in self.checks.items() if cb.isEnabled() and cb.isChecked()]

    def _update_summary(self) -> None:
        if not self.states:
            return
        applied = sum(1 for s in self.states.values() if s.applied)
        sel = self._selected()
        self.summary.setText(f"{applied} de {len(TW.TWEAKS)} ajustes ya están aplicados en este equipo. "
                             f"{len(sel)} seleccionado(s) para aplicar.")
        self.btn_apply.setEnabled(bool(sel))
        self.btn_undo.setEnabled(bool(self._applied_ops()))

    # ---------------------------------------------------------------- aplicar
    def _apply(self) -> None:
        ids = self._selected()
        if not ids:
            return
        actions, skipped = TW.build_actions(ids, is_admin())
        if skipped:
            names = "\n".join(f"• {t.name}" for t in skipped)
            msg = (f"Estos tweaks necesitan permisos de administrador y no se aplicarán ahora:\n\n{names}\n\n"
                   "Para aplicarlos, usa «Reiniciar como admin» en el menú lateral.")
            if not actions:
                QMessageBox.information(self, "Tweaks", msg)
                return
            if QMessageBox.question(self, "Tweaks", msg + "\n\n¿Aplicar los demás?") != QMessageBox.StandardButton.Yes:
                return
        if not actions:
            QMessageBox.information(self, "Tweaks", "Los tweaks seleccionados ya están aplicados.")
            self.reload()
            return
        self.bridge.apply(self, actions)

    # ---------------------------------------------------------------- deshacer
    def _applied_ops(self):
        try:
            return [op for op in self.bridge.manager.applied() if op.category in TW.CATEGORIES]
        except Exception:
            return []

    def _undo_all(self) -> None:
        ops = self._applied_ops()
        if not ops:
            QMessageBox.information(self, "Deshacer los tweaks", "No hay tweaks aplicados desde esta aplicación.")
            return
        if QMessageBox.question(
            self, "Deshacer los tweaks",
            f"Se desharán {len(ops)} cambio(s) hechos desde esta página y se restaurarán los valores que había "
            "antes.\n\n¿Continuar?",
        ) != QMessageBox.StandardButton.Yes:
            return
        mgr = self.bridge.manager

        def work():
            ok, errors = [], []
            for op in ops:   # del más reciente al más antiguo
                try:
                    ok.append(mgr.undo(op.id, force=True))
                except Exception as exc:
                    errors.append((op, exc))
            return ok, errors

        def done(res):
            ok, errors = res
            self.bridge.changed.emit()
            lines = [f"✔ {len(ok)} cambio(s) deshecho(s)."]
            lines += [f"✖ {op.title}: {exc}" for op, exc in errors]
            if any(op.requires_reboot for op in ok):
                lines.append("Reinicia el equipo para completar la restauración.")
            (QMessageBox.warning if errors else QMessageBox.information)(self, "Deshacer los tweaks",
                                                                          "\n\n".join(lines))

        run_async(work, done, lambda e: QMessageBox.critical(self, "Error", str(e)))
