"""CPU, RAM, GPU e disco do computador, com uma leitura prática para decidir configurações de renderização."""
from __future__ import annotations

import os
import platform
import shutil
import sys
import threading
import time
from typing import Any

import psutil


class _Pdh:
    """Contadores de desempenho do Windows (uso da GPU e memória de vídeo)."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes
        self.ct = ctypes
        self.pdh = ctypes.WinDLL("pdh")
        self.q = wintypes.HANDLE()
        if self.pdh.PdhOpenQueryW(None, None, ctypes.byref(self.q)):
            raise OSError("pdh")
        self.c = {}
        for k, path in {"util": r"\GPU Engine(*)\Utilization Percentage",
                        "ded": r"\GPU Adapter Memory(*)\Dedicated Usage",
                        "sha": r"\GPU Adapter Memory(*)\Shared Usage"}.items():
            h = wintypes.HANDLE()
            # versão "English": funciona em qualquer idioma do Windows
            if self.pdh.PdhAddEnglishCounterW(self.q, path, None, ctypes.byref(h)) == 0:
                self.c[k] = h
        self.pdh.PdhCollectQueryData(self.q)

    def _array(self, h: Any) -> list[tuple[str, float]]:
        ct = self.ct

        class Val(ct.Structure):
            _fields_ = [("status", ct.c_ulong), ("pad", ct.c_ulong), ("dbl", ct.c_double)]

        class Item(ct.Structure):
            _fields_ = [("name", ct.c_wchar_p), ("v", Val)]
        size, n = ct.c_ulong(0), ct.c_ulong(0)
        self.pdh.PdhGetFormattedCounterArrayW(h, 0x200, ct.byref(size), ct.byref(n), None)
        if not size.value:
            return []
        buf = ct.create_string_buffer(size.value)
        if self.pdh.PdhGetFormattedCounterArrayW(h, 0x200, ct.byref(size), ct.byref(n), buf):
            return []
        items = ct.cast(buf, ct.POINTER(Item))
        return [(items[i].name, items[i].v.dbl) for i in range(n.value) if items[i].v.status in (0, 1)]

    def read(self) -> dict[str, float]:
        self.pdh.PdhCollectQueryData(self.q)
        out: dict[str, float] = {}
        if "util" in self.c:
            eng: dict[str, float] = {}
            for name, v in self._array(self.c["util"]):
                # "pid_123_luid_..._engtype_3D": soma processos do mesmo motor; o uso é o do motor mais ocupado
                k = name.split("_luid_", 1)[-1]
                eng[k] = eng.get(k, 0.0) + v
            out["util"] = min(100.0, max(eng.values(), default=0.0))
        for k in ("ded", "sha"):
            if k in self.c:
                out[k] = sum(v for _, v in self._array(self.c[k])) / 1048576
        return out


def _gpus_windows() -> list[dict[str, Any]]:
    import winreg
    out, seen = [], set()
    root = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, root) as k:
        for i in range(64):
            try:
                name = winreg.EnumKey(k, i)
            except OSError:
                break
            if not name.isdigit():
                continue
            try:
                with winreg.OpenKey(k, name) as d:
                    desc = winreg.QueryValueEx(d, "DriverDesc")[0]
                    if desc in seen or "Basic Display" in desc or "Remote" in desc:
                        continue
                    seen.add(desc)
                    g: dict[str, Any] = {"name": desc}
                    try:
                        g["driver"] = winreg.QueryValueEx(d, "DriverVersion")[0]
                    except OSError:
                        pass
                    try:
                        v = winreg.QueryValueEx(d, "HardwareInformation.qwMemorySize")[0]
                        g["dedicated_vram_mb"] = round((int.from_bytes(v, "little") if isinstance(v, bytes) else v) / 1048576)
                    except OSError:
                        pass
                    out.append(g)
            except OSError:
                continue
    return out


def _cpu_name() -> str:
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
                return winreg.QueryValueEx(k, "ProcessorNameString")[0].strip()
        except OSError:
            pass
    else:
        try:
            for ln in open("/proc/cpuinfo", encoding="utf-8"):
                if ln.startswith("model name"):
                    return ln.split(":", 1)[1].strip()
        except OSError:
            pass
    return platform.processor() or "Processador"


class ResourceMonitor:
    def __init__(self) -> None:
        self._pdh: _Pdh | None = None
        self._lock = threading.Lock()
        self.cpu_name = _cpu_name()
        self.gpus: list[dict[str, Any]] = []
        if sys.platform == "win32":
            try:
                self.gpus = _gpus_windows()
            except OSError:
                pass
            try:
                self._pdh = _Pdh()
            except Exception:
                self._pdh = None
        self._times = self._cpu_times()
        self._last = 0.0
        self._quick: dict[str, float] = {}

    @staticmethod
    def _cpu_times() -> tuple[float, float]:
        t = psutil.cpu_times()
        return sum(t[:4]) if sys.platform == "win32" else sum(t), t.idle

    def _cpu(self) -> float:
        """Uso desde a última leitura (psutil.cpu_percent guarda o estado por thread e daria 0 aqui)."""
        (a0, i0), now = self._times, self._cpu_times()
        # no Windows, 'system' já inclui interrupções; user+system+idle é o total
        if now[0] - a0 < 0.05:
            return self._quick.get("cpu", 0.0)
        self._times = now
        return round(max(0.0, min(100.0, 100 * (1 - (now[1] - i0) / (now[0] - a0)))), 1)

    def quick(self) -> dict[str, float]:
        """Leitura barata para a barra de status."""
        with self._lock:
            if time.time() - self._last < 0.9 and self._quick:
                return self._quick
            self._last = time.time()
            vm = psutil.virtual_memory()
            d = {"cpu": self._cpu(), "ram": vm.percent, "ram_free_gb": vm.available / 2 ** 30}
            if self._pdh:
                try:
                    g = self._pdh.read()
                    if "util" in g:
                        d["gpu"] = g["util"]
                    d["_ded"], d["_sha"] = g.get("ded", 0.0), g.get("sha", 0.0)
                except Exception:
                    self._pdh = None
            self._quick = d
            return d

    def full(self, disks: list[str], encoders: dict[str, list[str]] | None) -> dict[str, Any]:
        self.quick()
        time.sleep(0.5)                             # amostra real de uso
        self._last = 0
        q = self.quick()
        vm, sw = psutil.virtual_memory(), psutil.swap_memory()
        fr = psutil.cpu_freq()
        gpus = [dict(g) for g in self.gpus]
        if gpus and "gpu" in q:
            gpus[0].update(usage_percent=round(q["gpu"], 1), dedicated_used_mb=round(q.get("_ded", 0)),
                           shared_used_mb=round(q.get("_sha", 0)))
        dk = {}
        for p in disks:
            try:
                u = shutil.disk_usage(p)
                dk[os.path.splitdrive(p)[0] or p] = {"free_gb": round(u.free / 2 ** 30, 1), "total_gb": round(u.total / 2 ** 30, 1)}
            except OSError:
                pass
        free = vm.available / 2 ** 30
        hw = [c for fam in (encoders or {}).values() for c in fam if c.split("_")[-1] in ("amf", "nvenc", "qsv")]
        tips = []
        if free < 1.0:
            tips.append("RAM livre muito baixa: feche programas antes de exportar; evite transcrever com modelos 'small' ou maiores.")
        elif free < 2.5:
            tips.append("RAM livre moderada: exporte em até 1080p e prefira o modelo de transcrição 'tiny' ou 'base'.")
        if q["cpu"] > 70:
            tips.append("CPU ocupada agora: a renderização vai demorar mais que o normal.")
        if hw:
            tips.append(f"Há codificação por placa de vídeo ({', '.join(hw)}): hardware='auto' já a utiliza.")
        elif encoders is not None:
            tips.append("Sem codificação por placa de vídeo: a exportação usa só a CPU; preset='rapido' ajuda.")
        for d, v in dk.items():
            if v["free_gb"] < 3:
                tips.append(f"Pouco espaço livre em {d} ({v['free_gb']} GB).")
        return {
            "cpu": {"name": self.cpu_name, "cores": psutil.cpu_count(logical=False), "threads": psutil.cpu_count(),
                    "usage_percent": round(q["cpu"], 1), "frequency_mhz": round(fr.current) if fr else None},
            "ram": {"total_gb": round(vm.total / 2 ** 30, 1), "available_gb": round(free, 2), "usage_percent": vm.percent,
                    "swap_used_gb": round(sw.used / 2 ** 30, 1)},
            "gpu": gpus or [{"name": "Não identificada"}], "disks": dk, "video_encoders": encoders,
            "os": platform.platform(), "recommendations": tips,
        }
