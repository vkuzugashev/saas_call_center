"""Репро гейта «обращения вне сессии» на заведомо сломанном файле.

Гейт в test_logic.py промолчал на HEAD-версии call_categories.py, где проба из
var/detach_probe.py находит 3 обращения. Выясняем, что именно не совпало.
"""
import ast
import os

src = open('var/old_cat.py', encoding='utf-8').read()
print('длина src:', len(src), 'CRLF:', '\r\n' in src)

rel_win = os.path.join('services', 'app', 'pages', 'call_categories.py')
print('startswith(pages-префикс):',
      rel_win.startswith(os.path.join('services', 'app', 'pages')))

tree = ast.parse(src)
for fn in [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]:
    scopes = []
    for node in ast.walk(fn):
        if not isinstance(node, ast.With):
            continue
        for item in node.items:
            if isinstance(item.optional_vars, ast.Name):
                name = item.optional_vars.id
                dump = ast.dump(ast.Module(body=node.body, type_ignores=[]))
                hit = f"id='{name}'" in dump
                print(f'  {fn.name}: with {name} -> id в теле: {hit}')
                if hit:
                    scopes.append((node.body[0].lineno, node.body[-1].end_lineno))
    print(f'  {fn.name}: scopes={scopes}')
