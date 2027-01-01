"""Проверка: колонки SQLAlchemy-моделей консоли против схемы из initdb.

Временный инструмент недели 1. Нужен потому, что create_all больше НЕ создаёт
таблицы — он обязан им соответствовать. Расхождение всплывает только при
первом запросе, то есть на проде.
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, 'services', 'app'))
os.environ.setdefault('DB_DRIVER', 'mysql')
os.environ.setdefault('DB_HOST', 'mariadb')
os.environ.setdefault('DB_USER', 'root')
os.environ.setdefault('DB_PWD', 'x')
os.environ.setdefault('DB_NAME', 'call_center')

from models.model import Base, LogBase, AsteriskBase  # noqa: E402

INITDB = os.path.join(ROOT, 'services', 'mariadb', 'initdb')

schema = {}
for fname in sorted(os.listdir(INITDB)):
    if not fname.endswith('.sql'):
        continue
    sql = open(os.path.join(INITDB, fname), encoding='utf-8').read()
    for m in re.finditer(
            r'CREATE TABLE (?:IF NOT EXISTS )?(\w+) \((.*?)\n\) ENGINE',
            sql, re.S):
        table, body = m.group(1), m.group(2)
        cols = set()
        for line in body.splitlines():
            line = line.strip()
            if not line or line.startswith('--'):
                continue
            first = line.split()[0]
            if first.upper() in ('PRIMARY', 'KEY', 'UNIQUE', 'INDEX', 'CONSTRAINT'):
                continue
            cols.add(first.lower())
        schema[table.lower()] = cols

metadatas = [('Base', Base.metadata), ('LogBase', LogBase.metadata),
             ('AsteriskBase', AsteriskBase.metadata)]

# users теперь тоже в initdb; список оставлен как страховка для запуска вне
# Docker, где таблицу по-прежнему поднимает init_db().
EXPECTED_OUTSIDE = set()

problems = 0
for label, md in metadatas:
    for table in md.tables.values():
        name = table.name.lower()
        owner = getattr(table, 'class_', None)
        owner = owner.__name__ if owner is not None else '?'
        if name not in schema:
            if name in EXPECTED_OUTSIDE:
                print(f'  вне initdb (так и задумано): {name} -> init_db()')
                continue
            print(f'  НЕТ В INITDB: {name} (модель {owner}, {label})')
            problems += 1
            continue
        missing = {c.name.lower() for c in table.columns} - schema[name]
        if missing:
            print(f'  НЕТ В СХЕМЕ: {name}.{sorted(missing)} (модель {owner})')
            problems += 1

print(f'\nтаблиц в initdb: {len(schema)}, расхождений: {problems}')
sys.exit(1 if problems else 0)

