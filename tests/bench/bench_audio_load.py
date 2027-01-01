# -*- coding: utf-8 -*-
"""Аудио-бенч: одновременные звонки с подачей звука и проверкой записи.

Сценарий каждого звонка (полный аудио-тракт АТС, без софтфона):
  Originate Local/bench@audio-bench
    -> нога A: Answer, MixMonitor, Dial(Local/247@audio-bench)
    -> нога B: exten 247: Answer, Playback(custom/bench-tone) (30 c), Hangup
  Длительность записи = длительности тона (~30 c): MixMonitor пишет только
  кадры бриджа, а бридж живёт ровно тон ноги B — обе границы медиа-якорные,
  разброс между звонками минимален (проверяется duration_spread в
  analyze.analyze_summary).
  Анализатор (helpers/audio/analyze.py) проверяет спектр:
  дрейф пиков, THD, SNR, клиппинг, эхо-возврат, обрывы.

Ступени 10/50/100/200/500 одновременных звонков через ОДИН raw-AMI сокет
(порт 5038 проброшен на хост). На ступени меряем:
  * успешность (файл + анализ + строка в calls с call_end и record_file);
  * задержки originate -> файл, originate -> строка в БД;
  * аудио-метрики (THD max, SNR min);
  * порог = последняя ступень со 100% успешностью и метриками в допуске.

Запуск: py -3 tests/bench/bench_audio_load.py [10 50 100 200 500]
Отчёт:  var/bench_audio_out.txt
"""
import io
import json
import os
import socket
import subprocess
import sys
import tarfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                '..', 'helpers'))
from audio import analyze  # noqa: E402

TENANT = 'bench-audio'
DEFAULT_STAGES = [10, 50, 100, 200, 500]
REC_DIR = '/var/spool/asterisk/recordings/bench-audio'
AMI = ('localhost', 5038, 'managerami', 'mysecret')
DB = ('scc-mariadb', 'scc', 'zmaWu419oJrESjqFGUc2dDsi', 'call_center')


def sql(query, fetch=False):
    r = subprocess.run(['docker', 'exec', DB[0], 'mariadb', '-u' + DB[1],
                        '-p' + DB[2], DB[3], '-N', '-B', '-e', query],
                       capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise RuntimeError(r.stderr)
    return r.stdout.strip() if fetch else None


def setup():
    """Tenant + маппинг контекста + тон + reload диалплана + чистка."""
    sql("INSERT IGNORE INTO tenants (id, name, plan, status, created_at) "
        "VALUES ('%s', 'Bench Audio', 'pro', 'active', NOW())" % TENANT)
    sql("INSERT IGNORE INTO tenant_context_map (context, tenant_id) "
        "VALUES ('audio-bench', '%s')" % TENANT)
    # app_ami/app_call кэшируют карты tenant-ов на 60 c; после INSERT зовём
    # инвалидацию (тот же канал, что использует app_signup), иначе часть
    # событий первого звонка уйдёт с tenant_id=None в calls_dlq.
    subprocess.run(['docker', 'exec', 'scc-redis', 'redis-cli', 'PUBLISH',
                    'scc:tenant_map_dirty', '{"by": "bench_audio"}'],
                   capture_output=True, text=True)
    time.sleep(2)
    here = os.path.dirname(os.path.abspath(__file__))
    subprocess.run([sys.executable, os.path.join(here, '..', 'helpers',
                                                 'audio', 'gen_tone.py')],
                   check=True)
    subprocess.run(['docker', 'exec', 'scc-asterisk', 'asterisk', '-rx',
                    'dialplan reload'], capture_output=True, text=True)
    clean()


def clean():
    sql("DELETE FROM calls WHERE tenant_id='%s'" % TENANT)
    sql("DELETE FROM calls_dlq WHERE body LIKE '%%audio-bench%%'")
    subprocess.run(['docker', 'exec', 'scc-asterisk', '/bin/sh', '-c',
                    'rm -f %s/*.wav' % REC_DIR], capture_output=True)


class Ami:
    """Один AMI-сокет: пачка async Originate + сбор ответов."""

    def __init__(self):
        self.sock = socket.create_connection((AMI[0], AMI[1]), timeout=10)
        self.buf = b''
        self._read_until(b'Asterisk Call Manager')
        self.send(f'Action: Login\r\nUsername: {AMI[2]}\r\n'
                  f'Secret: {AMI[3]}\r\nEvents: off\r\n\r\n')
        self._read_until(b'Response: Success')

    def send(self, text):
        self.sock.sendall(text.encode())

    def _read_until(self, marker, timeout=15):
        self.sock.settimeout(timeout)
        while marker not in self.buf:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise RuntimeError('AMI закрыл соединение')
            self.buf += chunk
        i = self.buf.find(marker) + len(marker)
        out, self.buf = self.buf[:i], self.buf[i:]
        return out

    def originate_batch(self, n, t0):
        """N async Originate; возвращает {action_id: t_send}."""
        sent = {}
        for i in range(n):
            aid = f'bench-{t0}-{i}'
            self.send(f'Action: Originate\r\n'
                      f'Channel: Local/900@audio-bench\r\n'
                      f'CallerID: 900\r\n'
                      f'Context: audio-bench\r\nExten: idle\r\nPriority: 1\r\n'
                      f'Async: true\r\nActionID: {aid}\r\n\r\n')
            sent[aid] = time.time()
        return sent

    def collect_responses(self, expect, timeout=60):
        """Читаем Response на каждый Originate (async: без ActionID в ответе)."""
        got = []
        deadline = time.time() + timeout
        while len(got) < expect and time.time() < deadline:
            try:
                pkt = self._read_until(b'\r\n\r\n', timeout=5)
            except socket.timeout:
                break
            txt = pkt.decode(errors='replace')
            if 'Response: Success' in txt and 'Originate' in txt:
                got.append('Success')
            elif 'Response: Error' in txt:
                got.append('Error')
        return got

    def close(self):
        try:
            self.send('Action: Logoff\r\n\r\n')
            self.sock.close()
        except Exception:
            pass


def wait_wav_ready(timeout=30):
    """Ждём, пока все записи получат wav-заголовок.

    MixMonitor дописывает файл уже после Hangup-события в БД, а RIFF-заголовок
    пишет только при закрытии файла: tar, снятый раньше закрытия, даёт
    «not a WAVE file». Ждём, пока каждый *.wav начнётся с 'RIFF'.
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        r = subprocess.run(
            ['docker', 'exec', 'scc-asterisk', '/bin/sh', '-c',
             'for f in %s/*.wav; do head -c 4 "$f" | grep -q RIFF || exit 1; '
             'done; true' % REC_DIR], capture_output=True, timeout=30)
        if r.returncode == 0:
            return True
        time.sleep(1)
    return False


def fetch_recordings(names=None):
    """Все wav из bench-audio одним tar-потоком: {filename: bytes}."""
    r = subprocess.run(['docker', 'exec', 'scc-asterisk', 'tar', 'cf', '-',
                        '-C', REC_DIR, '.'], capture_output=True, timeout=120)
    out = {}
    if r.returncode != 0:
        return out
    tf = tarfile.open(fileobj=io.BytesIO(r.stdout))
    for m in tf.getmembers():
        base = os.path.basename(m.name)
        if m.isfile() and base.endswith('.wav') and (not names or base in names):
            out[base] = tf.extractfile(m).read()
    return out


def db_rows(since=None):
    """Строки bench-audio: [(call_end выставлен, record_file выставлен)].

    since — фильтр call_start >= (метка времени БД на старте ступени): в
    очереди RabbitMQ могут лежать повторы старых звонков, они не должны
    засчитываться в успех текущей ступени.
    """
    q = ("SELECT record_file, MAX(call_end IS NOT NULL) FROM calls "
         "WHERE tenant_id='%s'" % TENANT)
    if since:
        q += " AND call_start >= '%s'" % since
    q += " GROUP BY record_file"
    out = sql(q, fetch=True)
    rows = []
    for line in out.splitlines():
        p = line.split('\t')
        if len(p) == 2:
            rows.append((p[1] == '1', p[0] != 'NULL' and p[0] != ''))
    return rows


def run_stage(n):
    clean()
    since = sql('SELECT NOW()')  # отсекаем повторы старых звонков из очереди
    ami = Ami()
    try:
        t0 = time.time()
        sent = ami.originate_batch(n, int(t0))
        responses = ami.collect_responses(len(sent))
    finally:
        ami.close()

    # Ждём, пока все звонки завершатся: строки в calls с call_end. app_db под
    # bursts пишет с отставанием, поэтому после плато (нет новых строк 30 c)
    # при elapsed>120 c не ждём полного догоняния — фиксируем как есть.
    deadline = time.time() + 300
    db_t = None
    last_done, last_change = -1, time.time()
    while time.time() < deadline:
        rows = db_rows(since)
        done = sum(1 for end, _ in rows if end)
        if done >= n:
            db_t = time.time() - t0
            break
        if done != last_done:
            last_done, last_change = done, time.time()
        elif time.time() - last_change > 30 and time.time() - t0 > 120:
            break
        time.sleep(1)
    rows = db_rows(since)

    # MixMonitor пишет RIFF-заголовок только при закрытии файла — ждём его,
    # иначе tar схватит недописанный файл без заголовка.
    wait_wav_ready()
    recs = fetch_recordings()
    results = []
    for name, data in recs.items():
        try:
            results.append(analyze.analyze_bytes(data))
        except Exception as exc:  # битый/недописанный wav = провал звонка
            results.append({'ok': False, 'error': f'{name}: {exc}'})

    db_ok = sum(1 for end, rec in rows if end and rec)
    summary = analyze.analyze_summary(results)
    summary['originate_ok'] = sum(1 for v in responses if v == 'Success')
    summary['db_ok'] = db_ok
    summary['stage_time'] = round(db_t, 1) if db_t else None
    return summary, results


def main():
    stages = [int(x) for x in sys.argv[1:]] or DEFAULT_STAGES
    print('=== Аудио-бенч: тон 440+880 Гц через мост, запись = время бриджа ===',
          flush=True)
    print('tenant=%s, ступени: %s' % (TENANT, stages), flush=True)
    setup()
    report = []
    for n in stages:
        print('--- ступень: %d одновременных звонков ---' % n, flush=True)
        summary, results = run_stage(n)
        print('  originate ok: {originate_ok}/{total}  db ok: {db_ok}/{total}'
              '  анализ: {passed}/{total}  время: {stage_time}s'.format(
                  **summary), flush=True)
        print('  THD max: %s  SNR min: %s дБ  длительность: %s..%s с '
              '(разброс %s с)' % (
                  None if summary['thd_max'] is None
                  else round(summary['thd_max'], 4),
                  None if summary['snr_min'] is None
                  else round(summary['snr_min'], 1),
                  None if summary['duration_min'] is None
                  else round(summary['duration_min'], 2),
                  None if summary['duration_max'] is None
                  else round(summary['duration_max'], 2),
                  summary['duration_spread']), flush=True)
        if not summary['duration_ok']:
            print('  FAIL разброс длительностей записей > %s c — запись '
                  'начинается/заканчивается не по бриджу' % (
                      analyze.DURATION_SPREAD_LIMIT), flush=True)
        bad = [r for r in results if not r.get('ok')]
        for r in bad[:3]:
            fails = [k for k in analyze.PASS_LIMITS if not r.get(k)]
            print('  FAIL %s: %s (thd=%s snr=%s echo=%s clip=%s)' % (
                r.get('error', ''), ','.join(fails),
                round(r.get('thd', -1), 3), round(r.get('snr_db', -1), 1),
                round(r.get('echo_ratio', -1), 2),
                round(r.get('clip_ratio', -1), 4)), flush=True)
        report.append({'stage': n, **summary})

    # Порог: последняя ступень со 100% успешностью (originate+db+анализ) и
    # одинаковыми длительностями записей.
    threshold = None
    for r in report:
        if (r['originate_ok'] == r['total'] and r['db_ok'] == r['total']
                and r['passed'] == r['total'] and r['duration_ok']):
            threshold = r['stage']
        else:
            break
    print('=== Итог ===', flush=True)
    if threshold:
        print('Порог адекватной работы: %d одновременных звонков' % threshold,
              flush=True)
    else:
        print('Порог не достигнут: уже ступень %s не прошла полностью'
              % (report[0]['stage'] if report else '?'), flush=True)
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       '..', '..', 'var', 'bench_audio_out.json')
    with open(out, 'w', encoding='utf-8-sig') as f:
        json.dump(report, f, ensure_ascii=False, indent=1)
    txt = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       '..', '..', 'var', 'bench_audio_out.txt')
    with open(txt, 'w', encoding='utf-8-sig') as f:
        f.write('Аудио-бенч: тон 440+880 Гц, мост Local<->Local, MixMonitor\n')
        f.write('tenant=%s, ступени: %s\n\n' % (TENANT, DEFAULT_STAGES))
        for r in report:
            f.write(
                'ступень %4d: originate %d/%d  db %d/%d  анализ %d/%d  '
                'время %ss  THD max %s  SNR min %s дБ\n' % (
                    r['stage'], r['originate_ok'], r['total'], r['db_ok'],
                    r['total'], r['passed'], r['total'], r['stage_time'],
                    None if r['thd_max'] is None
                    else round(r['thd_max'], 4),
                    None if r['snr_min'] is None
                    else round(r['snr_min'], 1)))
        f.write('\nПорог адекватной работы: %s одновременных звонков\n'
                % (threshold if threshold else 'не достигнут'))


if __name__ == '__main__':
    main()