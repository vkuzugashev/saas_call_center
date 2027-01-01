"""Что даёт установленная asterisk-ami: нужные хуки обрыва соединения."""
import inspect
import os

import asterisk.ami as m
from asterisk.ami import AMIClient, AutoReconnect

print('pkg:', os.path.dirname(inspect.getfile(m)))
print('AMIClient methods:')
for name, fn in inspect.getmembers(AMIClient, predicate=inspect.isfunction):
    if 'listen' in name or 'send' in name or 'close' in name or 'login' in name:
        print('   ', name, str(inspect.signature(fn)))
print('AutoReconnect attrs:')
for name, fn in inspect.getmembers(AutoReconnect, predicate=inspect.isfunction):
    print('   ', name, str(inspect.signature(fn)))
