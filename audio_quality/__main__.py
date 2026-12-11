"""Check a book from the command line: ``python -m audio_quality libro.zip [--fix] [--audio] [--out corregido.zip]``.

The book given is never changed. The exit code is 1 when errors are left.
"""

from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
from collections import Counter
from pathlib import Path

from .catalogue import RULES
from .store import Store


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="audio_quality")
    parser.add_argument("book", help="un ZIP o una carpeta")
    parser.add_argument("--profile", choices=("norma", "casa"), default="norma",
                        help="norma: solo la norma DAISY; casa: además, las costumbres de producción")
    parser.add_argument("--fix", action="store_true", help="hacer las correcciones automáticas en una copia")
    parser.add_argument("--audio", action="store_true", help="convertir también el audio")
    parser.add_argument("--out", help="dónde guardar el ZIP corregido")
    args = parser.parse_args()
    source = Path(args.book)
    if not source.exists():
        parser.error(f"no existe {source}")
    with tempfile.TemporaryDirectory(prefix="audio-quality-") as folder:
        session = Store(Path(folder)).create(source.stem, args.profile)
        if source.is_dir():
            shutil.copytree(source, session.files)
        else:
            session.files.mkdir()
            shutil.copy2(source, session.files / source.name)
        try:
            session.receive()
            show(session)
            if args.fix or args.audio:
                session.correct(args.audio)
                print("\n=== Después de corregir ===")
                for entry in session.state["history"]:
                    print("\n".join(f"  + {line}" for line in entry["done"]))
                show(session)
            if args.out:
                shutil.copy2(session.export(), args.out)
                print(f"\nGuardado en {args.out}")
        except (ValueError, RuntimeError) as exc:
            print(f"No se puede comprobar: {exc}")
            return 2
        return 1 if session.state["result"]["verdict"]["errors"] else 0


def show(session) -> None:
    result = session.state["result"]
    print(f"{result['title']} · {result['format_label']}")
    print(f"{result['verdict']['errors']} errores, {result['verdict']['warnings']} avisos")
    shown: Counter = Counter()
    for issue in sorted(result["issues"], key=lambda issue: (RULES[issue["rule"]].severity, issue["rule"])):
        rule = RULES[issue["rule"]]
        shown[rule.id] += 1
        if shown[rule.id] == 1:
            print(f"\n[{'ERROR' if rule.severity == 'error' else 'aviso'}] {rule.title} ({result['counts'][rule.id]})")
        if shown[rule.id] <= 5:
            print(f"    {issue['file']}{':' + str(issue['line']) if issue['line'] else ''}  {issue['detail']}")


if __name__ == "__main__":
    sys.exit(main())
