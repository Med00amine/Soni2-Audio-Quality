"""The result as one page to print, keep or send to the provider."""

from __future__ import annotations

from collections import defaultdict
from html import escape
from pathlib import Path

from .catalogue import CATEGORIES, RULES
from .xmlio import clock

VERDICTS = {"errors": "Con errores: no se debe entregar", "review": "Sin errores; hay avisos que revisar",
            "ready": "Sin errores ni avisos"}
# Written inside the page, so a saved report keeps it.
LOGO = (Path(__file__).resolve().parents[1] / "web" / "soni2-logo.svg").read_text(encoding="utf-8")
STYLE = """body{font:16px/1.5 'Atkinson Hyperlegible',Verdana,sans-serif;max-width:60rem;margin:2rem auto;padding:0 1rem;
color:#111;background:#fff}svg{width:10rem;height:auto}h1{margin-bottom:.2rem}h2{margin-top:2.2rem;border-bottom:3px solid #111}h3{margin-bottom:.2rem}
p{margin:.3rem 0}li{margin:.3rem 0;overflow-wrap:anywhere}.where{color:#555}.verdict{font-size:1.3rem;font-weight:700}
@media print{h3{break-after:avoid}}"""


def html(view: dict) -> str:
    result = view["result"]
    found = result["verdict"]
    groups: dict[str, list[dict]] = defaultdict(list)
    for issue in result["issues"]:
        groups[issue["rule"]].append(issue)
    parts = [f"<!doctype html><html lang='es'><meta charset='utf-8'><title>Informe: {escape(result['title'])}</title>"
             f"<style>{STYLE}</style>{LOGO}<h1>{escape(result['title'])}</h1>"
             f"<p class='where'>{escape(result['format_label'])} · {clock(result['totals']['ms']).split('.')[0]} · "
             f"probado el {escape(view['created'].replace('T', ' a las '))}</p>"
             f"<p class='verdict'>{VERDICTS[found['status']]}</p>"
             f"<p>Errores: {found['errors']}. Avisos: {found['warnings']}. Marcas de quien escuchó: {found['marks']}.</p>"]
    if view["marks"]:
        parts.append("<h2>Marcado al escuchar</h2><ul>")
        for mark in view["marks"]:
            moment = f" ({escape(mark['audio'])}, {clock(mark['begin'])})" if mark["begin"] is not None else ""
            parts.append(f"<li><strong>{escape(mark['label'])}</strong>: «{escape(mark['text'])}»"
                         f"<span class='where'>{moment}</span>{' ' + escape(mark['note']) if mark['note'] else ''}</li>")
        parts.append("</ul>")
    for category, label in CATEGORIES.items():
        rules = sorted((key for key in groups if RULES[key].category == category), key=lambda key: RULES[key].severity)
        if not rules:
            continue
        parts.append(f"<h2>{label}</h2>")
        for key in rules:
            rule, issues = RULES[key], groups[key]
            kind = "Error" if rule.severity == "error" else "Aviso"
            parts.append(f"<h3>{kind}: {escape(rule.title)} ({result['counts'][key]})</h3>"
                         f"<p>{escape(rule.why)}</p><p>{escape(rule.how)}</p><ul>")
            for issue in issues:
                where = issue["file"] + (f", línea {issue['line']}" if issue["line"] else "")
                parts.append(f"<li>{escape(issue['detail'])} <span class='where'>{escape(where)}</span></li>")
            more = result["counts"][key] - len(issues)
            parts.append((f"<li>Y {more} más.</li>" if more > 0 else "") + "</ul>")
    if view["history"]:
        parts.append("<h2>Cambios hechos</h2><ol>")
        for entry in view["history"]:
            parts.append(f"<li>{escape(entry['label'])}<ul>" + "".join(
                f"<li>{escape(line)}</li>" for line in entry["done"]) + "</ul></li>")
        parts.append("</ol>")
    return "".join(parts) + "</html>"
