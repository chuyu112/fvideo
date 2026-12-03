from __future__ import annotations

from pathlib import Path

from kernel.graph import GraphScheduler, WorkflowGraph
from workflows.bgm_graph import build_bgm_graph
from workflows.drama_graph import build_drama_graph
from workflows.dub_graph import build_dub_graph
from workflows.shihuaji_graph import build_shihuaji_graph


def register_all_workflows(
    scheduler: GraphScheduler,
    *,
    skills_dir: str | Path = "skills",
) -> dict[str, WorkflowGraph]:
    """Register all 4 production media workflows (`bgm`, `dub`, `drama`, `shihuaji`) onto a scheduler."""
    graphs = {
        "bgm": build_bgm_graph(skills_dir=skills_dir),
        "dub": build_dub_graph(skills_dir=skills_dir),
        "drama": build_drama_graph(skills_dir=skills_dir),
        "shihuaji": build_shihuaji_graph(skills_dir=skills_dir),
    }
    for g in graphs.values():
        scheduler.register_graph(g)
    return graphs


__all__ = [
    "build_bgm_graph",
    "build_drama_graph",
    "build_dub_graph",
    "build_shihuaji_graph",
    "register_all_workflows",
]
