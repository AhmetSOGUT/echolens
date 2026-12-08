"""What this machine has: NVIDIA GPUs and their memory, RAM and CPU. `echolens setup` maps
these facts to a Hardware Profile."""

import os
import platform
import shutil
import subprocess
from dataclasses import dataclass

import psutil


@dataclass(frozen=True)
class GpuFacts:
    name: str
    vram_gb: float


@dataclass(frozen=True)
class HardwareFacts:
    gpus: tuple[GpuFacts, ...]  # NVIDIA only: faster-whisper (CTranslate2) runs on CUDA
    ram_gb: float
    cpu_cores: int
    cpu_name: str

    @property
    def largest_gpu(self) -> GpuFacts | None:
        return max(self.gpus, key=lambda gpu: gpu.vram_gb, default=None)


def detect_hardware() -> HardwareFacts:
    return HardwareFacts(
        gpus=tuple(_nvidia_gpus()),
        ram_gb=_ram_gb(),
        cpu_cores=os.cpu_count() or 1,
        cpu_name=platform.processor() or platform.machine() or "unknown CPU",
    )


def _nvidia_gpus() -> list[GpuFacts]:
    """NVIDIA GPUs as `nvidia-smi` reports them; none when it is missing or fails."""
    if shutil.which("nvidia-smi") is None:
        return []
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    gpus = []
    for line in result.stdout.splitlines():
        name, _, mebibytes = line.rpartition(",")
        try:
            gpus.append(GpuFacts(name.strip(), vram_gb=round(float(mebibytes) / 1024, 1)))
        except ValueError:
            continue
    return gpus


def _ram_gb() -> float:
    return round(psutil.virtual_memory().total / 1024**3, 1)
