"""Presents a service graph as SVG, Markdown and JSON."""

from html import escape
from pathlib import Path

from failfence.graph import CLIENT, Edge, RequestTrace, ServiceGraph, layers

BOX_WIDTH, BOX_HEIGHT = 170, 48
COLUMN_GAP, ROW_GAP, MARGIN = 150, 52, 32
LEGEND_HEIGHT = 44
# How far a curve between two boxes in the same column extends sideways.
SIDE_REACH = 90

_STYLE = """
.bg{fill:#ffffff}.box{fill:#f3f5f8;stroke:#5b6675;stroke-width:1.5}.entry{fill:#dfe9fb;stroke:#2a5bb8}
text{font:600 13px system-ui,sans-serif;fill:#1a2230;text-anchor:middle}
.port,.legend{font-weight:400;font-size:12px}.legend{text-anchor:start}
.halo{stroke:#ffffff;stroke-width:5;stroke-linejoin:round;paint-order:stroke}
path{fill:none;stroke-width:2}.tested{stroke:#1f7a4d}.untested{stroke:#b3261e}
.unobserved{stroke:#7a8494;stroke-dasharray:6 5}.request{stroke:#5b6675}
"""


def edge_state(edge: Edge) -> str:
    if not edge.observed_in:
        return "unobserved"
    return "tested" if edge.tested_by else "untested"


def write_graph(graph: ServiceGraph, output: Path) -> Path:
    output.mkdir(parents=True, exist_ok=True)
    (output / "graph.json").write_text(graph.model_dump_json(indent=2), encoding="utf-8")
    (output / "graph.svg").write_text(render_svg(graph), encoding="utf-8")
    report = output / "graph.md"
    report.write_text(render_markdown(graph), encoding="utf-8")
    return report


def render_markdown(graph: ServiceGraph) -> str:
    lines = [
        "# Service graph",
        "",
        "![Service graph](graph.svg)",
        "",
        "## Connections",
        "",
        "| Caller | Dependency | Configured by | Observed in | Fault tests |",
        "|---|---|---|---|---|",
    ]
    for edge in graph.edges:
        observed = f"{len(edge.observed_in)} requests" if edge.observed_in else "**never**"
        if edge.background:
            observed += ", and while idle"
        lines.append(
            f"| {edge.caller} | {edge.service}:{edge.port} "
            f"| {', '.join(edge.configured_by) or '**not configured**'} | {observed} "
            f"| {', '.join(edge.tested_by) or '**none**'} |"
        )
    lines += [
        "",
        "## Requests",
        "",
        "| Scenario | Request | HTTP | Services contacted, in order |",
        "|---|---|---|---|",
    ]
    lines += [
        f"| {trace.scenario_id} | {trace.request_id} (`{trace.method} {trace.path}`) "
        f"| {trace.status_code or '-'} | {describe_path(trace)} |"
        for trace in graph.traces
    ]
    return "\n".join(lines) + "\n"


def describe_path(trace: RequestTrace) -> str:
    return ", ".join(f"{hop.caller} -> {hop.service}" for hop in trace.hops) or "none"


def render_svg(graph: ServiceGraph) -> str:
    """Draw services in columns by distance from the client, without external tools."""
    columns = [[CLIENT], *layers(graph)]
    tallest = max(len(column) for column in columns)
    body_height = tallest * BOX_HEIGHT + (tallest - 1) * ROW_GAP
    positions: dict[str, tuple[float, float]] = {}
    for index, column in enumerate(columns):
        height = len(column) * BOX_HEIGHT + (len(column) - 1) * ROW_GAP
        top = MARGIN + (body_height - height) / 2
        for row, service in enumerate(column):
            positions[service] = (
                MARGIN + index * (BOX_WIDTH + COLUMN_GAP),
                top + row * (BOX_HEIGHT + ROW_GAP),
            )

    width = 2 * MARGIN + len(columns) * BOX_WIDTH + (len(columns) - 1) * COLUMN_GAP
    if any(edge.caller in columns[-1] and edge.service in columns[-1] for edge in graph.edges):
        width += SIDE_REACH  # room for curves on the right of the last column
    height = 2 * MARGIN + body_height + LEGEND_HEIGHT
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'width="{width}" height="{height}" style="max-width:100%;height:auto" role="img" aria-label="Service graph">',
        f"<style>{_STYLE}</style>",
        "<defs>",
        *(
            f'<marker id="{name}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" '
            f'markerHeight="7" orient="auto"><path d="M0 0L10 5L0 10z" '
            f'style="fill:{color};stroke:none"/></marker>'
            for name, color in (
                ("tested", "#1f7a4d"), ("untested", "#b3261e"),
                ("unobserved", "#7a8494"), ("request", "#5b6675"),
            )
        ),
        "</defs>",
        f'<rect class="bg" width="{width}" height="{height}"/>',
    ]
    labels = []
    connections = [(CLIENT, entry, "request", "HTTP") for entry in graph.entry_points]
    connections += [(e.caller, e.service, edge_state(e), str(e.port)) for e in graph.edges]
    for caller, service, state, label in connections:
        curve, label_x, label_y = _connect(positions[caller], positions[service])
        parts.append(f'<path class="{state}" d="{curve}" marker-end="url(#{state})"/>')
        labels.append(
            f'<text class="port halo" x="{label_x:.0f}" y="{label_y:.0f}">{escape(label)}</text>'
        )
    for service, (x, y) in positions.items():
        kind = "box entry" if service in graph.entry_points else "box"
        parts.append(
            f'<rect class="{kind}" x="{x}" y="{y}" width="{BOX_WIDTH}" height="{BOX_HEIGHT}" '
            f'rx="6"/><text x="{x + BOX_WIDTH / 2}" y="{y + BOX_HEIGHT / 2 + 5}">'
            f"{escape(service)}</text>"
        )
    parts += labels
    legend_y = height - MARGIN / 2 - 8
    entries = (
        ("tested", "Observed, fault-tested"),
        ("untested", "Observed, not tested"),
        ("unobserved", "Not observed"),
    )
    for index, (state, text) in enumerate(entries):
        x = MARGIN + index * 200
        parts.append(
            f'<path class="{state}" d="M{x} {legend_y}h28"/>'
            f'<text class="legend" x="{x + 36}" y="{legend_y + 4}">{text}</text>'
        )
    return "\n".join([*parts, "</svg>"]) + "\n"


def _connect(
    source: tuple[float, float], target: tuple[float, float]
) -> tuple[str, float, float]:
    """Return a curve between two boxes and the position of its label."""
    middle = BOX_HEIGHT / 2
    if source[0] < target[0]:
        x1, y1 = source[0] + BOX_WIDTH, source[1] + middle
        x2, y2 = target[0], target[1] + middle
        bend = (x2 - x1) / 2
        curve = f"M{x1} {y1}C{x1 + bend} {y1} {x2 - bend} {y2} {x2} {y2}"
        return curve, (x1 + x2) / 2, (y1 + y2) / 2 + 4
    if source[0] == target[0]:
        # Same column: straight down or up, slightly off-centre so that both directions fit.
        down = source[1] < target[1]
        x = source[0] + BOX_WIDTH * (0.42 if down else 0.58)
        y1 = source[1] + (BOX_HEIGHT if down else 0)
        y2 = target[1] + (0 if down else BOX_HEIGHT)
        if abs(target[1] - source[1]) <= BOX_HEIGHT + ROW_GAP:
            return f"M{x} {y1}L{x} {y2}", x, (y1 + y2) / 2 + 4
        # Go around the boxes in between.
        x1 = source[0] + BOX_WIDTH
        y1, y2 = source[1] + middle, target[1] + middle
        reach = x1 + SIDE_REACH
        return f"M{x1} {y1}C{reach} {y1} {reach} {y2} {x1} {y2}", x1 + 68, (y1 + y2) / 2 + 4
    # Back towards the client: pass below both boxes.
    x1, y1 = source[0] + middle, source[1] + BOX_HEIGHT
    x2, y2 = target[0] + BOX_WIDTH - middle, target[1] + BOX_HEIGHT
    low = max(y1, y2) + ROW_GAP * 0.6
    return f"M{x1} {y1}C{x1} {low} {x2} {low} {x2} {y2}", (x1 + x2) / 2, low - 6
