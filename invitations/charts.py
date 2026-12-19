"""Диаграмма состояний.

* :func:`library_dot` — «честный» DOT из самой библиотеки (``django_fsm.chart``).
* :func:`build_dot` — тот же граф, но со стилями, счётчиками и пунктирными
  рёбрами ``on_error`` (из него рендерится SVG для клиента и документации).
"""

from __future__ import annotations

import logging

from django.db.models import Count, QuerySet
from django_fsm import chart as fsm_chart
from django_fsm.base import StateDescriptor

from invitations.fsm import describe_all_transitions, get_state_field

logger = logging.getLogger(__name__)

STATE_COLORS = {
    "draft": "#6b7280",
    "sent": "#2563eb",
    "viewed": "#7c3aed",
    "accepted": "#16a34a",
    "declined": "#dc2626",
    "expired": "#a16207",
    "cancelled": "#374151",
    "failed": "#ea580c",
}
DEFAULT_COLOR = "#475569"
FONT = "DejaVu Sans"


def state_descriptor(model, field_name: str = "state") -> StateDescriptor:
    """Дескриптор состояния FSMField — именно его рисует ``django_fsm.chart``."""
    field = get_state_field(model, field_name)
    return StateDescriptor(field._state, model)


def library_dot(model, field_name: str = "state") -> str:
    """DOT, сгенерированный самой библиотекой django-fsm."""
    return fsm_chart(state_descriptor(model, field_name))


def build_dot(
    model,
    field_name: str = "state",
    counts: dict[str, int] | None = None,
    styled: bool = True,
) -> str:
    if not styled:
        return library_dot(model, field_name)

    field = get_state_field(model, field_name)
    choices = list(field.choices or [])
    counts = counts or {}
    initial = str(field.get_default())
    transitions = describe_all_transitions(model, field_name)

    terminal = {value for value, _ in choices}
    for item in transitions:
        terminal.discard(item["source"])

    lines = [
        "digraph invitation_fsm {",
        f'  graph [rankdir=LR, fontname="{FONT}", fontsize=11, bgcolor="transparent",'
        " nodesep=0.4, ranksep=0.75, pad=0.3];",
        f'  node [shape=box, style="rounded,filled", fontname="{FONT}", fontsize=12,'
        ' fontcolor="white", color="#00000022"];',
        f'  edge [fontname="{FONT}", fontsize=10, color="#94a3b8", fontcolor="#334155",'
        " arrowsize=0.85];",
        "",
        '  __start__ [shape=point, width=0.16, color="#111827", fillcolor="#111827"];',
    ]

    for value, label in choices:
        value = str(value)
        total = counts.get(value, 0)
        text = f"{label}\\n{total}" if counts else str(label)
        peripheries = 2 if value in terminal else 1
        lines.append(
            f'  "{value}" [label="{text}", fillcolor="{STATE_COLORS.get(value, DEFAULT_COLOR)}",'
            f" peripheries={peripheries}];"
        )

    lines.append(f'  __start__ -> "{initial}" [arrowhead=none, color="#111827"];')

    for item in transitions:
        label = f"{item['label']}\\n{item['name']}()"
        for target in item["targets"]:
            lines.append(f'  "{item["source"]}" -> "{target}" [label="{label}"];')
        if item["on_error"]:
            lines.append(
                f'  "{item["source"]}" -> "{item["on_error"]}" [style=dashed,'
                ' color="#dc2626", fontcolor="#dc2626", label="on_error"];'
            )

    lines.append("}")
    return "\n".join(lines)


def render_svg(dot: str) -> str | None:
    """Рендерит DOT в SVG. Возвращает ``None``, если graphviz недоступен."""
    try:
        import graphviz
    except ImportError:
        logger.info("Пакет graphviz не установлен — SVG недоступен")
        return None
    try:
        return graphviz.Source(dot).pipe(format="svg").decode("utf-8")
    except Exception:
        logger.exception("Не удалось отрендерить SVG диаграмму")
        return None


def state_choices(model, field_name: str = "state") -> list[dict]:
    field = get_state_field(model, field_name)
    return [{"value": str(value), "label": str(label)} for value, label in (field.choices or [])]


def state_counts(queryset: QuerySet, field_name: str = "state") -> dict[str, int]:
    rows = queryset.values(field_name).annotate(total=Count("id")).order_by(field_name)
    return {row[field_name]: row["total"] for row in rows}


def build_graph(model, field_name: str = "state") -> dict:
    """Граф автомата в виде JSON — его можно нарисовать без graphviz."""
    transitions = describe_all_transitions(model, field_name)
    nodes = state_choices(model, field_name)
    outgoing: dict[str, list[dict]] = {node["value"]: [] for node in nodes}
    edges: list[dict] = []

    for item in transitions:
        for target in item["targets"]:
            edge = {
                "transition": item["name"],
                "label": item["label"],
                "source": item["source"],
                "target": target,
                "self_loop": item["source"] == target,
            }
            edges.append(edge)
            outgoing.setdefault(item["source"], []).append(edge)
        if item["on_error"]:
            edges.append(
                {
                    "transition": item["name"],
                    "label": f"{item['label']} (on_error)",
                    "source": item["source"],
                    "target": item["on_error"],
                    "self_loop": item["source"] == item["on_error"],
                    "on_error": True,
                }
            )

    return {
        "nodes": nodes,
        "edges": edges,
        "outgoing": outgoing,
        "transitions": transitions,
    }
