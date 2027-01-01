"""Самопроверка гейта конструкторов: без default_expiration в модели он обязан
найти проблему. Проверяется на лету, съев объявление колонки из текста модели.
"""
import ast
import os

base = os.path.join('services', 'app')
model_src = open(os.path.join(base, 'models', 'model.py'), encoding='utf-8').read()
assert 'default_expiration' in model_src, 'колонки нет в модели — тест не о чём'

lines = [l for l in model_src.splitlines()
         if not l.strip().startswith('default_expiration:')]
stripped = '\n'.join(lines)
assert not any(l.strip().startswith('default_expiration:')
               for l in stripped.splitlines())


def class_cols(tree, cls):
    cols = set()
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name in ('Base', cls):
            for st in node.body:
                if isinstance(st, ast.AnnAssign) and isinstance(st.target, ast.Name):
                    cols.add(st.target.id)
    return cols


tree = ast.parse(stripped)
cols = class_cols(tree, 'PJSIPAor')
print('колонок PJSIPAor без default_expiration:', sorted(cols))

src = open(os.path.join(base, 'pages', 'trunks.py'), encoding='utf-8').read()
found = []
for node in ast.walk(ast.parse(src)):
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id == 'PJSIPAor'):
        for kw in node.keywords:
            if kw.arg and kw.arg not in cols:
                found.append(f'PJSIPAor({kw.arg})')
print('гейт нашёл бы:', found)
print('ВЫВОД:', 'краснеет как надо' if found else 'ВЕЧНО ЗЕЛЁНЫЙ — гейт бесполезен')
