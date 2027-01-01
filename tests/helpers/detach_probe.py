"""Проба: где страницы обращаются к атрибутам ORM-объектов вне сессии.

DetachedInstanceError — не 500 на пустом экране, а 500 ПОСЛЕ записи: действие
успевает committed-нуться, и пользователь видит ошибку там, где всё сохранилось.
Так упал /trunks/add: транк создан, а flash читает provider.name уже после
закрытия with-блока.
"""
import ast
import os

BASE = os.path.join('services', 'app', 'pages')
SESSION_CALLS = ("attr='query'", "attr='get'", "attr='scalar'", "attr='first'",
                 "attr='all'")


def with_scopes(fn):
    """-> [(имя сессии, первая строка блока, последняя строка блока)]."""
    out = []
    for node in ast.walk(fn):
        if not isinstance(node, ast.With):
            continue
        for item in node.items:
            if isinstance(item.optional_vars, ast.Name):
                body = ast.dump(ast.Module(body=node.body, type_ignores=[]))
                if f"id='{item.optional_vars.id}'" in body:
                    out.append((item.optional_vars.id,
                                node.body[0].lineno,
                                node.body[-1].end_lineno))
    return out


def orm_vars(fn, scopes):
    """Имена, полученные из сессии внутри её блока."""
    found = set()
    for name, start, end in scopes:
        for node in ast.walk(fn):
            if not getattr(node, 'lineno', 0) or not (start <= node.lineno <= end):
                continue
            if isinstance(node, ast.Assign):
                src = ast.dump(node.value)
                if f"id='{name}'" in src and any(c in src for c in SESSION_CALLS):
                    for t in node.targets:
                        if isinstance(t, ast.Name):
                            found.add(t.id)
            if isinstance(node, ast.For) and isinstance(node.target, ast.Name):
                if f"id='{name}'" in ast.dump(node.iter):
                    found.add(node.target.id)
    return found


total = 0
for fn in sorted(os.listdir(BASE)):
    if not fn.endswith('.py'):
        continue
    tree = ast.parse(open(os.path.join(BASE, fn), encoding='utf-8').read())
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        scopes = with_scopes(node)
        names = orm_vars(node, scopes)
        if os.environ.get('PROBE_DEBUG'):
            print(f'  {fn}::{node.name} scopes={scopes} orm={sorted(names)}')
        for sub in ast.walk(node):
            if (isinstance(sub, ast.Attribute)
                    and isinstance(sub.value, ast.Name)
                    and sub.value.id in names
                    and not any(a <= sub.lineno <= b for _, a, b in scopes)):
                total += 1
                print(f'  HIT {fn}:{sub.lineno} {sub.value.id}.{sub.attr} '
                      f'вне блока сессии')
print(f'всего обращений вне сессии: {total}')

