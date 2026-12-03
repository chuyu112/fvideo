from __future__ import annotations

import importlib.util
import inspect
from pathlib import Path
from typing import TYPE_CHECKING

from transports.base import BaseProvider

if TYPE_CHECKING:
    from kernel.router import CapabilityRouter


def load_custom_providers(
    custom_dir: str | Path = "plugins/custom",
    router: CapabilityRouter | None = None,
) -> dict[str, BaseProvider]:
    """
    Scan `plugins/custom/*.py` and instantiate discovered `BaseProvider` subclasses
    (or invoke a module-level `build_providers() -> list[BaseProvider]` factory if present).
    """
    root = Path(custom_dir)
    loaded: dict[str, BaseProvider] = {}
    if not root.is_dir():
        return loaded

    for py_path in sorted(root.glob("*.py")):
        if py_path.name.startswith("_"):
            continue
        mod_name = f"plugins_custom_{py_path.stem}"
        spec = importlib.util.spec_from_file_location(mod_name, py_path)
        if spec is None or spec.loader is None:
            continue
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

        if hasattr(module, "build_providers") and callable(module.build_providers):
            instances = module.build_providers()
            for inst in instances:
                if isinstance(inst, BaseProvider):
                    loaded[inst.name] = inst
        else:
            for _, obj in inspect.getmembers(module, inspect.isclass):
                if issubclass(obj, BaseProvider) and obj is not BaseProvider and not inspect.isabstract(obj):
                    inst = obj()
                    loaded[inst.name] = inst

    if router is not None:
        for name, prov in loaded.items():
            router.register_provider(name, prov)
    return loaded
