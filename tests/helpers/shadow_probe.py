"""Черновик статической проверки: сколько срабатываний даст «затенённый импорт»."""
import ast
import os

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def names(tree):
    imported, defined = set(), set()
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for a in node.names:
                imported.add(a.asname or a.name.split('.')[0])
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            defined.add(node.name)
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name):
                    defined.add(t.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            defined.add(node.target.id)
    return imported, defined


hits = []
base = os.path.join(ROOT, 'services')
for svc in sorted(os.listdir(base)):
    d = os.path.join(base, svc)
    if not os.path.isdir(d):
        continue
    for sub in ('', 'pages', 'models'):
        p = os.path.join(d, sub)
        if not os.path.isdir(p):
            continue
        for fn in sorted(os.listdir(p)):
            if not fn.endswith('.py'):
                continue
            fp = os.path.join(p, fn)
            try:
                tree = ast.parse(open(fp, encoding='utf-8').read())
            except SyntaxError as exc:
                hits.append(f'SYNTAX {os.path.relpath(fp, ROOT)}: {exc}')
                continue
            imp, dfn = names(tree)
            for name in sorted(imp & dfn):
                hits.append(f'{os.path.relpath(fp, ROOT)}: {name}')

print(f'всего срабатываний: {len(hits)}')
for h in hits:
    print('  ' + h)

