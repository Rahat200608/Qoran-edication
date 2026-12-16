"""Точка входа run.py ссылается только на существующие модули и имена (регрессия после объединения модулей)."""
import ast
import importlib
from pathlib import Path


def test_run_py_imports_exist():
    tree = ast.parse((Path(__file__).resolve().parents[2] / "run.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and node.module.split(".")[0] == "app":
            module = importlib.import_module(node.module)
            for alias in node.names:
                assert hasattr(module, alias.name), f"{node.module}.{alias.name} не существует"
