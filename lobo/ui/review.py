"""Barra com as partes que a IA pediu para o usuário verificar."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QApplication, QHBoxLayout, QInputDialog, QLabel, QVBoxLayout, QWidget

from ..core.model import fmt_time
from .common import button, flat, label
from .timeline import REVIEW, REVIEW_CHANGE


class ReviewBar(QWidget):
    message = Signal(str, str)

    def __init__(self, ctx: Any, timeline: Any) -> None:
        super().__init__()
        self.ctx, self.timeline = ctx, timeline
        self.cur = ""
        self._known: set[str] | None = None                  # pedidos já anunciados
        self._folder: Any = None
        self.setObjectName("review")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        h = QHBoxLayout(self)
        h.setContentsMargins(12, 7, 8, 7)
        h.setSpacing(6)
        v = QVBoxLayout()
        v.setSpacing(1)
        self.head = label("")
        self.text = QLabel("")
        self.text.setWordWrap(True)
        self.text.setTextFormat(Qt.TextFormat.PlainText)     # o recado vem da IA: nunca é interpretado como HTML
        self.head.setTextFormat(Qt.TextFormat.PlainText)
        v.addWidget(self.head)
        v.addWidget(self.text)
        h.addLayout(v, 1)
        self.b_prev = flat("prev", "Parte anterior", lambda: self._go(-1), size=15)
        self.b_next = flat("next", "Próxima parte", lambda: self._go(1), size=15)
        self.b_play = button("Ver esta parte", self.watch, "play", True, "Toca só o trecho marcado e para")
        self.b_ok = button("Está bom", lambda: self.answer(True), tip="Avisa a IA que esta parte ficou boa")
        self.b_change = button("Pedir mudança", self.ask, tip="Escreva o que mudar; a IA lê a resposta")
        self.b_drop = flat("trash", "Tirar esta marca sem responder", self.drop, size=15)
        for b in (self.b_prev, self.b_next, self.b_play, self.b_ok, self.b_change, self.b_drop):
            h.addWidget(b)
        timeline.review_clicked.connect(self.open)
        self.hide()

    def items(self) -> list[dict]:
        rs = [r for r in (self.ctx.editor.doc or {}).get("reviews", []) if r["status"] != "aprovado"]
        return sorted(rs, key=lambda r: (r["status"] != "pendente", r["start"]))

    def refresh(self) -> None:
        rs = self.items()
        ids = {f"{r['id']}{r['created']}" for r in rs if r["status"] == "pendente"}
        if self._folder != self.ctx.projects.folder:
            self._folder, self._known, self.cur = self.ctx.projects.folder, None, ""
        if self._known is not None and ids - self._known:
            new = next(r for r in rs if f"{r['id']}{r['created']}" in ids - self._known)
            self.cur = new["id"]
            QApplication.alert(self.window())                # pisca na barra de tarefas se o usuário estiver em outra janela
            self.message.emit(f"{new['by']} quer que você verifique uma parte do vídeo.", "info")
        self._known = ids | (self._known or set())
        if rs and self.cur not in [r["id"] for r in rs]:
            self.cur = rs[0]["id"]
        self.timeline.review = self.cur if rs else ""
        self.setVisible(bool(rs))
        if not rs:
            return
        i = next(i for i, r in enumerate(rs) if r["id"] == self.cur)
        r, wait = rs[i], rs[i]["status"] == "pendente"
        self.head.setText((f"{r['by']} quer que você verifique esta parte" if wait else "Você pediu uma mudança nesta parte") +
                          f"  ·  {fmt_time(r['start'])[3:-1]} até {fmt_time(r['end'])[3:-1]}" + (f"  ·  {i + 1} de {len(rs)}" if len(rs) > 1 else ""))
        c = REVIEW if wait else REVIEW_CHANGE
        self.setStyleSheet(f"#review {{ background: #26{c[1:]}; border-left: 3px solid {c}; border-radius: 4px; }}")
        self.head.setStyleSheet(f"color: {c}; font-weight: 600;")
        self.text.setText(r["message"] if wait else f"{r['message']}\nSua resposta: {r['answer'] or 'mudar'}")
        self.b_prev.setVisible(len(rs) > 1)
        self.b_next.setVisible(len(rs) > 1)
        self.timeline.viewport().update()

    def open(self, rid: str) -> None:
        self.cur = rid
        self.refresh()

    def _go(self, d: int) -> None:
        rs = self.items()
        i = next((i for i, r in enumerate(rs) if r["id"] == self.cur), 0)
        self.open(rs[(i + d) % len(rs)]["id"])
        self.ctx.player.seek(rs[(i + d) % len(rs)]["start"])

    def _now(self) -> dict | None:
        return next((r for r in self.items() if r["id"] == self.cur), None)

    def watch(self) -> None:
        r = self._now()
        if r:
            self.ctx.player.play_range(r["start"], r["end"])

    def answer(self, ok: bool, text: str = "") -> None:
        r = self._now()
        if not r:
            return
        self.ctx.editor.answer_review(r["id"], ok, text)
        left = sum(x["status"] == "pendente" for x in self.items())
        if not left:
            self.message.emit("Respostas salvas. Avise a IA na conversa que você já olhou.", "ok")

    def ask(self) -> None:
        r = self._now()
        if not r:
            return
        t, ok = QInputDialog.getMultiLineText(self, "Pedir mudança", "O que você quer que mude nesta parte?", r["answer"])
        if ok:
            self.answer(False, t)

    def drop(self) -> None:
        r = self._now()
        if r:
            self.ctx.editor.remove_reviews([r["id"]])
