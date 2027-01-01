# -*- coding: utf-8 -*-
"""Генерация тестового тона для аудио-бенча и заливка его в Asterisk.

Двухчастотный сигнал 440 + 880 Гц, 8 кГц mono 16-bit wav.
Две частоты нужны анализатору: по ним отличают правильный сигнал от шума
и ловят гармонические искажения (THD на 1760/2640 Гц).

Длительность = длительность звонка бенча: нога B играет файл целиком и
вешает трубку, MixMonitor с опцией b пишет ровно время бриджа, поэтому
длительность записи у всех звонков одинакова. По умолчанию 30 c
(BENCH_TONE_SECONDS переопределяет).

Запуск: py -3 tests/helpers/audio/gen_tone.py
"""
import os
import subprocess
import wave

import numpy as np

F1, F2 = 440.0, 880.0
RATE = 8000
SECONDS = float(os.environ.get('BENCH_TONE_SECONDS', '30.0'))
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'bench-tone.wav')
CONTAINER_PATH = '/var/lib/asterisk/sounds/custom/bench-tone.wav'


def make_tone(path=OUT):
    t = np.arange(int(RATE * SECONDS)) / RATE
    # 0.5 амплитуды на частоту: суммарно ~1.0, без клиппинга с запасом.
    sig = 0.5 * np.sin(2 * np.pi * F1 * t) + 0.5 * np.sin(2 * np.pi * F2 * t)
    # 10 мс фейд на краях, чтобы щелчок на стыке не портил спектр.
    fade = int(0.01 * RATE)
    env = np.ones_like(sig)
    env[:fade] = np.linspace(0, 1, fade)
    env[-fade:] = np.linspace(1, 0, fade)
    sig *= env
    pcm = (sig * 32767 * 0.9).astype('<i2')
    with wave.open(path, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm.tobytes())
    return path


def main():
    make_tone()
    subprocess.run(['docker', 'exec', 'scc-asterisk', '/bin/mkdir', '-p',
                    '/var/lib/asterisk/sounds/custom'], check=True)
    subprocess.run(['docker', 'cp', OUT, f'scc-asterisk:{CONTAINER_PATH}'],
                   check=True)
    print('тон записан:', OUT, '->', CONTAINER_PATH)


if __name__ == '__main__':
    main()
