"""Registry for pluggable ComfyUI Text-to-Image / Image-to-Image backends."""

from __future__ import annotations

from .base import IMAGE_RESOLUTION_PRESETS, ImageBackend
from .custom_workflow import CustomWorkflowBackend
from .krea2 import KREA2_MODES, Krea2Backend
from .moss import MossBackend, MossSpectrumBackend
from .qwen21 import Qwen21Backend

BACKENDS: dict[str, ImageBackend] = {
    MossBackend.backend_id: MossBackend(),
    Krea2Backend.backend_id: Krea2Backend(),
    Qwen21Backend.backend_id: Qwen21Backend(),
    CustomWorkflowBackend.backend_id: CustomWorkflowBackend(),
}

# Friendly aliases & legacy compatibility
BACKEND_ALIASES: dict[str, str] = {
    "moss_spectrum": MossBackend.backend_id,
    "moss_yz": MossBackend.backend_id,
    "kera2": Krea2Backend.backend_id,
    "krea": Krea2Backend.backend_id,
    "qwen2.1": Qwen21Backend.backend_id,
    "qwen_2.1": Qwen21Backend.backend_id,
    "qwen_image_2.1": Qwen21Backend.backend_id,
}

DEFAULT_BACKEND = MossBackend.backend_id


def get_backend(name: str | None = None) -> ImageBackend:
    raw = (name or DEFAULT_BACKEND).strip().lower()
    key = BACKEND_ALIASES.get(raw, raw)
    if key not in BACKENDS:
        raise KeyError(
            f"Unknown image backend '{raw}'. Registered backends: {list(BACKENDS.keys())}"
        )
    return BACKENDS[key]


def list_backends_info() -> list[dict]:
    return [
        {
            "backend_id": b.backend_id,
            "display_name": b.display_name,
            "workflow_filename": b.workflow_filename,
            "strengths": b.strengths,
            "styles": b.list_styles(),
        }
        for b in BACKENDS.values()
    ]
