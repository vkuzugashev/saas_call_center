"""Проверка синтаксиса Jinja2-шаблонов без запуска Flask.

Docker-демона в этой среде нет, консоль не поднимается, поэтому ошибка в
шаблоне ({% if %} без {% endif %}, опечатка в выражении) всплывает только на
первом рендере страницы — то есть когда её уже никто не ждёт. Здесь шаблон
компилируется в AST: этого достаточно для синтаксиса.

Запуск: python scripts/check_templates.py
"""
import os
import sys

from jinja2 import Environment, FileSystemLoader, meta

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Каталог шаблонов сервиса + его же фильтры/глобалы, чтобы parse() не спотыкался
# о незнакомые теги. url_for и прочее резолвятся на рантайме, meta.find_undeclared
# их просто вернёт как неизвестные — нас интересует SyntaxError.
env = Environment(autoescape=True, extensions=[])

targets = [
    os.path.join(ROOT, 'services', 'app', 'templates'),
    os.path.join(ROOT, 'services', 'app_signup', 'templates'),
]

errors = 0
checked = 0
for base in targets:
    if not os.path.isdir(base):
        print(f'нет каталога шаблонов: {base}')
        continue
    for dirpath, _dirs, files in os.walk(base):
        for name in sorted(files):
            if not name.endswith(('.html', '.txt')):
                continue
            path = os.path.join(dirpath, name)
            rel = os.path.relpath(path, ROOT)
            src = open(path, encoding='utf-8').read()
            checked += 1
            try:
                env.parse(src, filename=rel)
            except Exception as exc:
                errors += 1
                print(f'  ОШИБКА {rel}: {exc}')

print(f'\nшаблонов: {checked}, синтаксических ошибок: {errors}')
sys.exit(1 if errors else 0)

