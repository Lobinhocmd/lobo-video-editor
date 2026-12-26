"""Reprodução: áudio como relógio mestre e quadros compostos em uma thread própria."""
from __future__ import annotations

import threading
import time
from collections import deque
from typing import Any

import numpy as np

from .core.events import Signal
from .core.model import doc_duration
from .media.audio_store import SR
from .render import mixer
from .render.compositor import Compositor

BLOCK = 1024


class AudioOut:
    """Saída de som com fila curta. Sem dispositivo, o relógio do sistema assume."""

    def __init__(self) -> None:
        self.stream: Any = None
        self.q: deque[np.ndarray] = deque()
        self.lock = threading.Lock()
        self.played = 0
        self.gain = 1.0
        self.error = ""
        self._stamp = (0, 0.0)

    def start(self) -> bool:
        self.stop()
        try:
            import sounddevice as sd
            self.stream = sd.OutputStream(samplerate=SR, channels=2, dtype="float32", blocksize=BLOCK, latency="low",
                                          callback=self._cb)
            self.stream.start()
            return True
        except Exception as e:                # sem placa de som, dispositivo em uso etc.
            self.error, self.stream = str(e), None
            return False

    def _cb(self, out: np.ndarray, frames: int, info: Any, status: Any) -> None:
        with self.lock:
            b = self.q.popleft() if self.q else None
        if b is None:
            out.fill(0)
            return                            # sem dados prontos: o relógio espera
        out[:len(b)] = b * self.gain
        out[len(b):] = 0
        self.played += frames
        self._stamp = (self.played, time.perf_counter())

    def position(self) -> float:
        """Segundos realmente ouvidos desde o início."""
        n, at = self._stamp
        if not n or not self.stream:
            return 0.0
        lat = float(self.stream.latency)
        return max(0.0, (n - BLOCK) / SR + min(BLOCK / SR * 2, time.perf_counter() - at) - lat)

    def stop(self) -> None:
        if self.stream:
            try:
                self.stream.abort()
                self.stream.close()
            except Exception:
                pass
        self.stream = None
        self.q.clear()
        self.played, self._stamp = 0, (0, 0.0)


class Listener:
    """Toca um arquivo de áudio avulso, fora da timeline (ouvir antes de usar)."""

    def __init__(self, player: "Player") -> None:
        self.player, self.out = player, AudioOut()
        self.path, self.duration, self.pos = "", 0.0, 0.0
        self.playing, self.error = False, ""
        self._gen, self._t0, self._done = 0, 0.0, False
        self._lock = threading.RLock()
        player.state_changed.connect(lambda on: on and self.pause())

    def load(self, path: str) -> None:
        import av
        self.stop()
        with av.open(path) as c:
            if not c.streams.audio:
                raise ValueError("Este arquivo não tem som.")
            self.duration = float(c.duration or 0) / 1e6
        self.path, self.pos = path, 0.0

    def play(self) -> bool:
        with self._lock:
            if self.playing or not self.path:
                return self.playing
            self.player.pause()
            if self.pos >= self.duration - 0.05:
                self.pos = 0.0
            self._gen += 1
            self._t0, self._done, self.error = self.pos, False, ""
            self.out.gain = self.player.audio.gain
            if not self.out.start():
                self.error = "Não encontrei uma saída de som neste computador."
                return False
            self.playing = True
            threading.Thread(target=self._feed, args=(self._gen, self.path, self.pos), daemon=True, name="previa").start()
            return True

    def pause(self) -> None:
        with self._lock:
            if self.playing:
                self.pos = self.position()
                self.playing = False
                self._gen += 1
                self.out.stop()

    def toggle(self) -> None:
        self.pause() if self.playing else self.play()

    def stop(self) -> None:
        self.pause()
        self.path, self.pos, self.duration = "", 0.0, 0.0

    def seek(self, t: float) -> None:
        with self._lock:
            was = self.playing
            self.pause()
            self.pos = max(0.0, min(t, self.duration))
            if was:
                self.play()

    def position(self) -> float:
        return min(self.duration, self._t0 + self.out.position()) if self.playing else self.pos

    def poll(self) -> bool:
        """Chamado pela janela: encerra quando o som acaba. Devolve se está tocando."""
        with self._lock:
            if self.playing and self._done and not self.out.q:
                self.playing, self.pos = False, 0.0
                self._gen += 1
                self.out.stop()
            return self.playing

    def _put(self, gen: int, x: np.ndarray) -> bool:
        while gen == self._gen and len(self.out.q) > 24:            # cerca de meio segundo de reserva
            time.sleep(0.01)
        with self.out.lock:
            if gen != self._gen:
                return False
            self.out.q.append(x)
        return True

    def _feed(self, gen: int, path: str, t: float) -> None:
        import av
        try:
            with av.open(path) as c:
                s = c.streams.audio[0]
                rs = av.AudioResampler(format="flt", layout="stereo", rate=SR)
                if t > 0.05:
                    c.seek(int(t * 1e6), backward=True)
                skip, rest = -1, np.zeros((0, 2), np.float32)
                for f in c.decode(s):
                    if skip < 0:                                    # a busca cai um pouco antes do ponto pedido
                        skip = max(0, round((t - (f.time or 0.0)) * SR)) if t > 0.05 else 0
                    for r in rs.resample(f):
                        x = r.to_ndarray().reshape(-1, 2)
                        k = min(skip, len(x))
                        skip -= k
                        rest = np.concatenate([rest, x[k:]])
                    while len(rest) >= BLOCK:
                        if not self._put(gen, rest[:BLOCK].copy()):
                            return
                        rest = rest[BLOCK:]
                for x in ([rest] if len(rest) else []) + [np.zeros((BLOCK, 2), np.float32)] * 4:     # o silêncio evita cortar o finzinho
                    self._put(gen, x)
        except Exception as e:
            self.error = f"Não consegui tocar este som: {e}"
        if gen == self._gen:
            self._done = True


class Player:
    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx
        self.frame = Signal()                 # (QImage, tempo)
        self.position_changed = Signal()      # (tempo)
        self.state_changed = Signal()         # (tocando)
        self.playing = False
        self.pos = 0.0
        self.size = (960, 540)
        self.quality = ctx.settings.get("preview_quality", "auto")
        self.comp: Compositor | None = None
        self.audio = AudioOut()
        self.dropped = self.shown = 0
        self._auto = 1.0
        self._cv = threading.Condition()
        self._dirty = False
        self._quit = False
        self._t0 = self._w0 = 0.0
        self._gen = 0
        self._has_audio = False
        ctx.projects.opened.connect(self._on_open)
        ctx.editor.changed.connect(lambda _k: self.refresh())
        threading.Thread(target=self._loop, daemon=True, name="preview").start()

    def _on_open(self, folder: Any) -> None:
        self.pause()
        old, self.comp = self.comp, (Compositor(folder, readers=5, threads=4) if folder else None)
        if old:
            with old.lock:
                old.close()
        self.pos = 0.0
        self.position_changed.emit(0.0)
        self.refresh()

    def set_size(self, w: int, h: int) -> None:
        if (w, h) != self.size:
            self.size = (max(64, w), max(36, h))
            self.refresh()

    def set_quality(self, q: str) -> None:
        self.quality, self._auto = q, 1.0
        self.ctx.settings.set("preview_quality", q)
        self.refresh()

    def refresh(self) -> None:
        with self._cv:
            self._dirty = True
            self._cv.notify_all()

    def set_volume(self, g: float) -> None:
        self.audio.gain = max(0.0, min(1.0, g))

    # ------------------------------------------------------------ transporte
    def seek(self, t: float) -> None:
        doc = self.ctx.editor.doc
        t = max(0.0, min(float(t), doc_duration(doc) if doc else 0.0)) if doc else 0.0
        was = self.playing
        if was:
            self._halt()
        self.pos = t
        if was:
            self._begin()
        self.position_changed.emit(t)
        self.refresh()

    def play(self) -> None:
        doc = self.ctx.editor.doc
        if self.playing or not doc or doc_duration(doc) <= 0:
            return
        if self.pos >= doc_duration(doc) - 0.05:
            self.pos = 0.0
        self._begin()
        self.state_changed.emit(True)

    def pause(self) -> None:
        if not self.playing:
            return
        self._halt()
        self.state_changed.emit(False)
        self.refresh()

    def toggle(self) -> None:
        self.pause() if self.playing else self.play()

    def _begin(self) -> None:
        self._t0 = self.pos
        self._gen += 1
        self.dropped = self.shown = 0
        self._fed = 0
        self._feed_some(self._gen, 6)
        self._has_audio = self._start_audio()
        self._w0 = time.perf_counter()
        self.playing = True
        threading.Thread(target=self._feeder, args=(self._gen,), daemon=True, name="mixer").start()
        with self._cv:
            self._cv.notify_all()

    def _start_audio(self) -> bool:
        keep = list(self.audio.q)
        ok = self.audio.start()
        with self.audio.lock:
            self.audio.q.extend(keep)
        return ok

    def _halt(self) -> None:
        self.pos = min(self.clock(), doc_duration(self.ctx.editor.doc) if self.ctx.editor.doc else 0.0)
        self.playing = False
        self._gen += 1
        self.audio.stop()

    def clock(self) -> float:
        if not self.playing:
            return self.pos
        if self._has_audio:
            return self._t0 + self.audio.position()
        return self._t0 + time.perf_counter() - self._w0

    def _feed_some(self, gen: int, blocks: int) -> None:
        doc, store = self.ctx.editor.doc, self.ctx.media.store
        if not doc or not store:
            return
        n = blocks * BLOCK
        x = mixer.mix(doc, store, int(round(self._t0 * SR)) + self._fed, n)
        self._fed += n
        if gen == self._gen:
            with self.audio.lock:
                self.audio.q.extend(x[i:i + BLOCK] for i in range(0, n, BLOCK))

    def _feeder(self, gen: int) -> None:
        while gen == self._gen and not self._quit:
            if self._has_audio and len(self.audio.q) < 12:           # ~250 ms de reserva
                try:
                    self._feed_some(gen, 6)
                except Exception as e:
                    print("mixer:", e)
                    time.sleep(0.1)
            else:
                time.sleep(0.01)

    # ------------------------------------------------------------ quadros
    def render_size(self) -> tuple[int, int]:
        doc = self.ctx.editor.doc
        if not doc:
            return self.size
        pw, ph = doc["settings"]["width"], doc["settings"]["height"]
        k = min(self.size[0] / pw, self.size[1] / ph, 1.0)
        f = {"full": 1.0, "half": 0.5, "quarter": 0.25}.get(self.quality)
        if f is None:
            f = self._auto if self.playing else 1.0
        return max(32, round(pw * k * f)), max(18, round(ph * k * f))

    def _loop(self) -> None:
        last_pos = -1.0
        while not self._quit:
            with self._cv:
                while not self._dirty and not self.playing and not self._quit:
                    self._cv.wait(0.5)
                self._dirty = False
            doc, comp = self.ctx.editor.doc, self.comp
            if self._quit:
                return
            if not doc or not comp:
                self.frame.emit(None, 0.0)
                time.sleep(0.02)
                continue
            fps = doc["settings"]["fps"]
            t = self.clock()
            end = doc_duration(doc)
            if self.playing and t >= end:
                self.pos = end
                self.playing = False
                self._gen += 1
                self.audio.stop()
                self.state_changed.emit(False)
                t = end
            ft = round(t * fps) / fps if not self.playing else int(t * fps + 1e-6) / fps
            if t >= end and end > 0:
                ft = max(0.0, end - 0.5 / fps)                # no fim, mostra o último quadro
            t0 = time.perf_counter()
            try:
                comp.store = self.ctx.media.store
                img = comp.render(doc, ft + 1e-6, *self.render_size())
            except Exception as e:
                print("preview:", e)
                time.sleep(0.05)
                continue
            self.frame.emit(img, ft)
            if self.playing:
                self.shown += 1
                self.pos = t
                if abs(t - last_pos) > 0.02:
                    last_pos = t
                    self.position_changed.emit(t)
                cost = time.perf_counter() - t0
                # qualidade automática: reduz quando não acompanha, volta quando sobra tempo
                if cost > 1.15 / fps:
                    self.dropped += int(cost * fps)
                    self._auto = max(0.35, self._auto * 0.92)
                elif cost < 0.5 / fps:
                    self._auto = min(1.0, self._auto * 1.01)
                nxt = (int(t * fps + 1e-6) + 1) / fps
                wait = nxt - self.clock()
                if wait > 0:
                    time.sleep(min(wait, 0.1))

    def shutdown(self) -> None:
        self._quit = True
        self.playing = False
        self._gen += 1
        self.audio.stop()
        self.refresh()
