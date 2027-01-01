# -*- coding: utf-8 -*-
"""Регрессионный тест аудио-тракта (маркер `asterisk`).

Один звонок по сценарию бенча: Originate Local/900@audio-bench -> нога A
(Answer, MixMonitor(b — писать только в бридже), Playback тона 440+880 Гц,
Dial) -> нога B (exten 247: Answer, Playback тона целиком — «эхо-ответ»
через мост, Hangup). Проверяем:
  * запись существует и спектрально корректна (helpers/audio/analyze.py):
    пики 440/880 Гц без дрейфа, THD < 10%, SNR > 6 дБ, без клиппинга,
    тон дошёл через мост (последняя четверть записи), без обрывов;
  * длительность записи = длительности тона (30 c ± 1 c): MixMonitor b
    пишет ровно время бриджа, jitter Dial не влияет;
  * строка в calls (tenant bench-audio) с call_end и record_file.

Запуск: py -3 -m pytest tests/asterisk/test_audio_quality.py -m asterisk -v
"""
import sys
import os
import time

import pytest

pytestmark = pytest.mark.asterisk

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                '..', 'helpers'))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                '..', 'bench'))
from audio import analyze  # noqa: E402
import bench_audio_load as bench  # noqa: E402


def test_audio_quality_single_call():
    bench.setup()  # tenant + карта контекста + тон + reload + чистка
    ami = bench.Ami()
    try:
        t0 = time.time()
        sent = ami.originate_batch(1, int(t0))
        responses = ami.collect_responses(len(sent))
    finally:
        ami.close()
    assert len(responses) == 1 and responses[0] == 'Success', \
        f'AMI не принял originate: {responses}'

    # Ждём завершения звонка: строка в calls с call_end. Звонок длится 30 c
    # (длина тона) плюс лаг конвейера app_call -> app_db, поэтому 120 c.
    since = bench.sql('SELECT NOW()')
    row = None
    deadline = time.time() + 120
    while time.time() < deadline:
        rows = [r for r in bench.db_rows(since) if r[0]]
        if rows:
            row = rows[0]
            break
        time.sleep(1)
    assert row is not None, 'строка calls с call_end не появилась за 120 c'
    assert row[1], 'у строки calls нет record_file'

    bench.wait_wav_ready()  # MixMonitor закрывает файл после Hangup-события
    recs = bench.fetch_recordings()
    assert recs, 'записи bench-audio не найдены в контейнере'
    results = []
    for name, data in recs.items():
        try:
            results.append(analyze.analyze_bytes(data))
        except Exception as exc:
            results.append({'ok': False, 'error': f'{name}: {exc}'})
    assert len(results) == 1, f'ожидалась 1 запись, получено {len(results)}'
    res = results[0]
    assert res.get('ok'), 'аудио-анализ не прошёл: %r' % res
    assert res['drift_ok'], 'дрейф пиков 440/880 Гц'
    assert res['thd_ok'], 'THD выше допуска'
    assert res['snr_ok'], 'SNR ниже допуска'
    assert res['echo_ok'], 'тон не дошёл через мост (эхо-возврат)'
    # Длительность записи = длительности тона (~30 c): MixMonitor пишет
    # только кадры бриджа, бридж живёт ровно тон ноги B. Разброс между
    # звонками проверяет бенч (duration_spread); здесь допускаем 29..31 c.
    assert 29 <= res['duration'] <= 31, \
        f'длительность записи {res["duration"]:.2f} c вне диапазона [29, 31] c'
