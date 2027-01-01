"""Самопроверка детектора: он обязан найти баг в ТОМ коде, который его сломал.

Проверка, которая всегда зелёная, хуже её отсутствия: она даёт ложное чувство,
что класс закрыт. Поэтому детектор прогоняется на исторической версии
call_log.py/report.py из HEAD, где `def tenant_filter(query)` затенял импорт.
"""
import ast
import os
import subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def names(tree):
    imported, defined = set(), set()
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for a in node.names:
                imported.add(a.asname or a.name.split('.')[0])
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef,
                               ast.ClassDef)):
            defined.add(node.name)
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name):
                    defined.add(t.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            defined.add(node.target.id)
    return imported, defined


def detect(src):
    imp, dfn = names(ast.parse(src))
    return sorted(imp & dfn)


for rel in ('services/app/pages/call_log.py', 'services/app/pages/report.py'):
    old = subprocess.run(['git', 'show', f'HEAD:{rel}'], cwd=ROOT,
                         capture_output=True).stdout.decode('utf-8', 'replace')
    print(f'HEAD {rel}: затенено {detect(old)}')
    cur = open(os.path.join(ROOT, rel), encoding='utf-8').read()
    print(f'now  {rel}: затенено {detect(cur)}')

