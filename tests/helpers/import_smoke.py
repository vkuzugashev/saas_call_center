"""Локальный smoke-тест импортов консоли: ловит отсутствующие имена на уровне
модуля и разорванные цепочки import до того, как это упрётся в Docker."""
import os
import sys

here = os.path.dirname(os.path.abspath(__file__))
app_dir = os.path.join(os.path.dirname(here), 'services', 'app')
sys.path.insert(0, app_dir)
os.chdir(app_dir)          # load_dotenv() в models/model.py ищет .env вверх от cwd

try:
    import models.model            # noqa: F401
    import pages.csvout            # noqa: F401
    import pages.api               # noqa: F401
    import pages.settings          # noqa: F401
    import pages.call_log          # noqa: F401
    import pages.contacts          # noqa: F401
except Exception as exc:
    print(f'IMPORT FAIL: {type(exc).__name__}: {exc}')
    sys.exit(1)

print('IMPORTS OK')
print('JWT_SECRET в процессе:', 'задан' if os.getenv('JWT_SECRET') else 'ПУСТО')
