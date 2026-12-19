"""Экспорт документации автомата: DOT, SVG, JSON-отчёт и HTML-страница.

Используется в GitHub Actions, чтобы выложить диаграмму и описание переходов
на GitHub Pages вместе с артефактом сборки.
"""

from __future__ import annotations

import html
import json
from pathlib import Path

from django.core.management.base import BaseCommand

from invitations import charts
from invitations.models import TERMINAL_STATES, Invitation, InvitationState

HTML_TEMPLATE = """<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Конечный автомат приглашений · django-fsm</title>
<style>
 body {{ font-family: "Segoe UI", Roboto, system-ui, sans-serif; margin: 0; background: #f4f5fb; color: #16181d; }}
 header {{ padding: 24px 32px; background: linear-gradient(120deg,#111827,#1e3a8a); color: #fff; }}
 header h1 {{ margin: 0; font-size: 24px; }}
 header p {{ margin: 6px 0 0; color: #cbd5e1; }}
 main {{ padding: 24px 32px 48px; max-width: 1200px; }}
 section {{ background: #fff; border: 1px solid #e3e5ef; border-radius: 14px; padding: 18px 20px; margin-bottom: 18px; }}
 h2 {{ margin-top: 0; font-size: 17px; }}
 table {{ border-collapse: collapse; width: 100%; font-size: 14px; }}
 th, td {{ text-align: left; padding: 8px 10px; border-bottom: 1px solid #e3e5ef; vertical-align: top; }}
 th {{ text-transform: uppercase; font-size: 11px; letter-spacing: .04em; color: #6b7280; }}
 code {{ background: #eef0f8; padding: 1px 5px; border-radius: 4px; }}
 pre {{ background: #111827; color: #e5e7eb; padding: 14px; border-radius: 10px; overflow-x: auto; }}
 .badge {{ display: inline-block; padding: 2px 10px; border-radius: 999px; color: #fff; font-size: 12px; font-weight: 600; }}
 .badge--draft {{ background:#6b7280 }} .badge--sent {{ background:#2563eb }}
 .badge--viewed {{ background:#7c3aed }} .badge--accepted {{ background:#16a34a }}
 .badge--declined {{ background:#dc2626 }} .badge--expired {{ background:#a16207 }}
 .badge--cancelled {{ background:#374151 }} .badge--failed {{ background:#ea580c }}
 .diagram svg {{ max-width: 100%; height: auto; }}
</style>
</head>
<body>
<header>
  <h1>Конечный автомат приглашений</h1>
  <p>Сгенерировано из кода модели: django-fsm {fsm_version} · Django {django_version}</p>
</header>
<main>
  <section>
    <h2>Диаграмма состояний</h2>
    <div class="diagram">{diagram}</div>
  </section>

  <section>
    <h2>Статусы</h2>
    <table>
      <thead><tr><th>Код</th><th>Название</th><th>Терминальный</th></tr></thead>
      <tbody>{states_rows}</tbody>
    </table>
  </section>

  <section>
    <h2>Переходы</h2>
    <table>
      <thead><tr><th>Метод</th><th>Из</th><th>В</th><th>Условия</th><th>Права</th><th>При ошибке</th></tr></thead>
      <tbody>{transitions_rows}</tbody>
    </table>
  </section>

  <section>
    <h2>Как вызвать переход по REST</h2>
    <pre>{curl}</pre>
  </section>

  <section>
    <h2>DOT-исходник</h2>
    <pre>{dot}</pre>
  </section>
</main>
</body>
</html>
"""


class Command(BaseCommand):
    help = "Выгрузить документацию конечного автомата в docs/"

    def add_arguments(self, parser):
        parser.add_argument("--output", default="docs", help="Каталог для файлов")

    def handle(self, *args, **options):
        from django import get_version as django_version
        from django_fsm import __version__ as fsm_version

        outdir = Path(options["output"])
        outdir.mkdir(parents=True, exist_ok=True)

        dot = charts.build_dot(Invitation)
        svg = charts.render_svg(dot)
        graph = charts.build_graph(Invitation)

        (outdir / "state-machine.dot").write_text(dot, encoding="utf-8")
        if svg:
            (outdir / "state-machine.svg").write_text(svg, encoding="utf-8")
        (outdir / "fsm-report.json").write_text(
            json.dumps(graph, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        states_rows = "".join(
            "<tr><td><code>{value}</code></td>"
            '<td><span class="badge badge--{value}">{label}</span></td>'
            "<td>{terminal}</td></tr>".format(
                value=value,
                label=html.escape(label),
                terminal="да" if value in TERMINAL_STATES else "нет",
            )
            for value, label in InvitationState.choices
        )

        transitions_rows = "".join(
            "<tr><td><code>{name}()</code><br>{label}</td><td>{source}</td>"
            "<td>{targets}</td><td>{conditions}</td><td>{permission}</td>"
            "<td>{on_error}</td></tr>".format(
                name=html.escape(item["name"]),
                label=html.escape(item["label"]),
                source=self._badges([item["source"]]),
                targets=self._badges(item["targets"]) or "—",
                conditions="<br>".join(html.escape(c["name"]) for c in item["conditions"]) or "—",
                permission=html.escape(item["permission"]),
                on_error=self._badges([item["on_error"]]) if item["on_error"] else "—",
            )
            for item in graph["transitions"]
        )

        curl = (
            "# 1. какие переходы доступны сейчас\n"
            "curl http://localhost:8000/api/invitations/1/transitions/\n\n"
            "# 2. выполнить переход (нужна сессия или Basic Auth)\n"
            "curl -X POST http://localhost:8000/api/invitations/1/transitions/send/ \\\n"
            "     -u manager:manager123 -H 'Content-Type: application/json' -d '{}'\n\n"
            "# 3. отклонить с причиной\n"
            "curl -X POST http://localhost:8000/api/invitations/1/transitions/decline/ \\\n"
            "     -u guest:guest123 -H 'Content-Type: application/json' \\\n"
            '     -d \'{"reason": "командировка"}\''
        )

        page = HTML_TEMPLATE.format(
            fsm_version=fsm_version,
            django_version=django_version(),
            diagram=svg or "<p>graphviz не установлен — доступен только DOT.</p>",
            states_rows=states_rows,
            transitions_rows=transitions_rows,
            curl=html.escape(curl),
            dot=html.escape(dot),
        )
        (outdir / "index.html").write_text(page, encoding="utf-8")

        self.stdout.write(
            self.style.SUCCESS(
                f"Документация автомата сохранена в {outdir.resolve()} "
                f"(index.html, state-machine.svg, state-machine.dot, fsm-report.json)"
            )
        )

    def _badges(self, values) -> str:
        return " ".join(
            f'<span class="badge badge--{html.escape(value)}">{html.escape(value)}</span>'
            for value in values
        )
