# -*- coding: utf-8 -*-
"""Спектральный анализ записи аудио-бенча (numpy + wave, выполняется на хосте).

Запись = MixMonitor моста: нога B играла тон 440+880 Гц, StreamEcho вернул его
обратно. Проверяем полный аудио-тракт АТС: RTP, мост, транскод, запись.

Метрики:
  * peak drift   — FFT-пик должен сидеть на 440/880 Гц (допуск ±8 Гц: дрейф
                   часов RTP и транскод не должны уводить частоту);
  * THD          — доля энергии на кратных гармониках (1760/2640/3520 Гц);
  * SNR          — энергия в полосах сигнала vs остальной спектр (шум);
  * клиппинг     — доля сэмплов |x| >= 0.99;
  * эхо-возврат  — энергия тона во второй половине файла (ответ дошёл);
  * обрывы       — RMS в скользящих окнах не проваливается в ноль в середине.

Порог «адекватной работы»: все проверки ниже PASS_LIMITS.
"""
import io
import wave

import numpy as np

F1, F2 = 440.0, 880.0
HARMONICS = (1760.0, 2640.0, 3520.0)
FREQ_TOL = 8.0          # Гц, допуск пика
THD_LIMIT = 0.10        # 10% энергии на гармониках
SNR_LIMIT = 6.0         # дБ, сигнал над шумом
CLIP_LIMIT = 0.01       # 1% клиппнутых сэмплов
ECHO_RATIO_LIMIT = 0.3  # энергия тона во 2-й половине >= 30% от 1-й
# Разброс длительностей записей ступени: при одинаковой длительности оригинала
# записи обязаны быть одинаковой длины (MixMonitor b пишет ровно время бриджа).
DURATION_SPREAD_LIMIT = 1.0  # c

PASS_LIMITS = {
    'drift_ok': True, 'thd_ok': True, 'snr_ok': True,
    'clip_ok': True, 'echo_ok': True, 'no_gaps': True,
}


def load_wav_bytes(data: bytes):
    """wav-байты -> (float-сигнал [-1..1], частота дискретизации)."""
    with wave.open(io.BytesIO(data), 'rb') as w:
        rate = w.getframerate()
        n = w.getnframes()
        raw = w.readframes(n)
    sampwidth = w.getsampwidth()
    if sampwidth == 2:
        x = np.frombuffer(raw, dtype='<i2').astype(np.float64) / 32768.0
    elif sampwidth == 1:
        x = (np.frombuffer(raw, dtype=np.uint8).astype(np.float64) - 128) / 128.0
    else:
        raise ValueError(f'sampwidth={sampwidth} не поддерживается')
    return x, rate


def _band_energy(spec, freqs, center, width=25.0):
    m = np.abs(freqs - center) <= width
    return float(np.sum(spec[m] ** 2))


def analyze_bytes(data: bytes) -> dict:
    x, rate = load_wav_bytes(data)
    res = {'rate': rate, 'frames': len(x),
           'duration': len(x) / rate if rate else 0.0}
    if len(x) < rate // 2:
        res.update({k: False for k in PASS_LIMITS})
        res['error'] = 'запись короче 0.5 с'
        return res

    # Клиппинг.
    res['clip_ratio'] = float(np.mean(np.abs(x) >= 0.99))
    res['clip_ok'] = res['clip_ratio'] < CLIP_LIMIT

    # Спектр по всему файлу (окно Ханна против утечки).
    win = np.hanning(len(x))
    spec = np.abs(np.fft.rfft(x * win))
    freqs = np.fft.rfftfreq(len(x), 1.0 / rate)

    # Пики на 440 и 880.
    def peak_at(center, width=40.0):
        m = (freqs >= center - width) & (freqs <= center + width)
        if not m.any():
            return None, 0.0
        i = np.argmax(spec[m])
        return float(freqs[m][i]), float(spec[m][i])

    p1, e1 = peak_at(F1)
    p2, e2 = peak_at(F2)
    res['peak1'], res['peak2'] = p1, p2
    res['drift_ok'] = (p1 is not None and abs(p1 - F1) <= FREQ_TOL
                       and p2 is not None and abs(p2 - F2) <= FREQ_TOL)

    # THD: энергия гармоник vs энергия тона.
    sig_e = _band_energy(spec, freqs, F1) + _band_energy(spec, freqs, F2)
    harm_e = sum(_band_energy(spec, freqs, h) for h in HARMONICS)
    res['thd'] = harm_e / sig_e if sig_e > 0 else 1.0
    res['thd_ok'] = res['thd'] < THD_LIMIT

    # SNR: полосы сигнала (±25 Гц) vs весь остальной спектр до 4 кГц.
    total = float(np.sum(spec[(freqs > 50) & (freqs < 4000)] ** 2))
    noise_e = max(total - sig_e - harm_e, 0.0)
    res['snr_db'] = 10 * np.log10(sig_e / noise_e) if noise_e > 0 else 99.0
    res['snr_ok'] = res['snr_db'] >= SNR_LIMIT

    # Эхо-возврат: тон в последней четверти файла (ответ, прошедший через мост)
    # относительно тона в первой четверти (исходный Playback).
    q = len(x) // 4

    def tone_energy(seg):
        sp = np.abs(np.fft.rfft(seg * np.hanning(len(seg))))
        fr = np.fft.rfftfreq(len(seg), 1.0 / rate)
        return (_band_energy(sp, fr, F1) + _band_energy(sp, fr, F2))

    e_first = tone_energy(x[:q])
    e_last = tone_energy(x[-q:])
    res['echo_ratio'] = e_last / e_first if e_first > 0 else 0.0
    res['echo_ok'] = res['echo_ratio'] >= ECHO_RATIO_LIMIT

    # Обрывы: RMS в окнах 100 мс; в середине сигнала не должно быть нулей.
    win_n = rate // 10
    rms = np.array([np.sqrt(np.mean(x[i:i + win_n] ** 2))
                    for i in range(0, len(x) - win_n, win_n)])
    mid = rms[len(rms) // 4: 3 * len(rms) // 4]
    res['min_rms_mid'] = float(mid.min()) if len(mid) else 0.0
    res['no_gaps'] = bool(len(mid) == 0 or mid.min() > 1e-4)

    res['ok'] = all(res[k] for k in PASS_LIMITS)
    return res


def analyze_summary(rows: list) -> dict:
    """Сводка по ступени: rows = список результатов analyze_bytes.

    duration_spread — разброс длительностей записей ступени. При одинаковой
    длительности оригинала записи обязаны быть одинаковой длины (MixMonitor
    с опцией b пишет ровно время бриджа); разброс > DURATION_SPREAD_LIMIT
    означает, что запись началась/закончилась не по бриджу — ступень не
    засчитывается.
    """
    durs = [r.get('duration', 0.0) for r in rows if r.get('duration')]
    ok = [r for r in rows if r.get('ok')]
    d_min = min(durs) if durs else None
    d_max = max(durs) if durs else None
    spread = (d_max - d_min) if (durs and len(durs) > 1) else 0.0
    return {
        'total': len(rows),
        'passed': len(ok),
        'failed': len(rows) - len(ok),
        'thd_max': max((r.get('thd', 1.0) for r in rows), default=None),
        'snr_min': min((r.get('snr_db', 0.0) for r in rows), default=None),
        'duration_min': d_min,
        'duration_max': d_max,
        'duration_spread': round(spread, 3),
        'duration_ok': spread <= DURATION_SPREAD_LIMIT,
    }
