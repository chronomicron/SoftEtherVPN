"""Keep Qt source strings available to Linguist before interpolation."""

from __future__ import annotations

import ast
import xml.etree.ElementTree as ET
from pathlib import Path


GUI_ROOT = Path(__file__).resolve().parents[1]


def test_qt_translation_calls_receive_templates_before_formatting():
    offenders: list[str] = []
    for path in [GUI_ROOT / "main.py", GUI_ROOT / "formatters.py", *sorted((GUI_ROOT / "widgets").glob("*.py"))]:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Compare):
                compared_translation = any(
                    isinstance(part, ast.Call)
                    and isinstance(part.func, ast.Attribute)
                    and part.func.attr == "tr"
                    for part in [node.left, *node.comparators]
                )
                if compared_translation:
                    offenders.append(f"{path.relative_to(GUI_ROOT)}:{node.lineno} compares translated display text")
            if not isinstance(node, ast.Call):
                continue
            if not isinstance(node.func, ast.Attribute) or node.func.attr != "tr":
                continue
            if not node.args:
                continue
            source = node.args[0]
            if isinstance(source, ast.JoinedStr) or (
                isinstance(source, ast.Call)
                and isinstance(source.func, ast.Attribute)
                and source.func.attr == "format"
            ):
                offenders.append(f"{path.relative_to(GUI_ROOT)}:{node.lineno}")

    assert offenders == [], "Translate the source template before formatting: " + ", ".join(offenders)


def test_japanese_catalog_has_finished_translations_for_all_extracted_strings():
    catalog = ET.parse(GUI_ROOT / "translations" / "softether_gui_ja_JP.ts")
    unfinished = [
        message.findtext("source", default="")
        for message in catalog.findall(".//message")
        if message.find("translation") is None
        or message.find("translation").get("type") == "unfinished"
    ]

    assert unfinished == []
