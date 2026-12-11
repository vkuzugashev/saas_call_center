-- ============================================================================
-- 03-calls.sql — журнал звонков.
--
-- ПАРТИЦИОНИРОВАНИЕ СОЗДАЁТСЯ СРАЗУ, не ALTER-ом задним числом (ТЗ п.3, п.12).
--
-- Выбран RANGE COLUMNS(call_start) по месяцам, а не LIST по tenant_id.
-- Причина (проверено): в MariaDB/InnoDB каждая уникальная клавиша обязана
-- включать столбец партиционирования. При LIST по tenant_id первичный ключ
-- стал бы (tenant_id, id), и весь существующий код обращения к звонку
-- сломался бы:
--   * services/app_rcv_trns/app.py  UPDATE calls WHERE transcription_id = %s
--   * services/app/pages/call_log.py  session.get(Call, id) -> /record/<int:id>
--   * services/app_snd_trns/app.py    UPDATE calls ... WHERE id = %s
-- При RANGE по call_start ключ = (id, call_start): запросы по id остаются
-- валидными, а приёмка ТЗ п.8 («calls за месяц») получает partition pruning —
-- читается один партициированный месяц, а не вся таблица.
-- tenant_id остаётся ведущей колонкой рабочего индекса, поэтому фильтр
-- tenant-а тоже не сканирует лишнего.
--
-- Текста транскрибации здесь нет намеренно — он в call_transcriptions.
-- ============================================================================

SET NAMES utf8mb4;

CREATE TABLE calls (
    id                   BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    tenant_id            VARCHAR(32)  NOT NULL DEFAULT 'system',
    caller               VARCHAR(24)  NOT NULL,
    callee               VARCHAR(24)  NOT NULL,
    caller_id            VARCHAR(64)  DEFAULT NULL,
    callee_id            VARCHAR(64)  DEFAULT NULL,
    contact_id           BIGINT UNSIGNED DEFAULT NULL,
    contact_name         VARCHAR(200) DEFAULT NULL,
    call_start           DATETIME     NOT NULL,
    call_end             DATETIME     DEFAULT NULL,
    call_status          VARCHAR(50)  DEFAULT NULL,
    category_id          INT          DEFAULT NULL,
    record_file          VARCHAR(255) DEFAULT NULL,
    transcription_id     VARCHAR(255) DEFAULT NULL,
    transcription_status TINYINT      NOT NULL DEFAULT 0,
    PRIMARY KEY (id, call_start),
    KEY idx_calls_tenant_start (tenant_id, call_start),
    KEY idx_calls_transcription_id (transcription_id),
    KEY idx_calls_contact (tenant_id, contact_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
PARTITION BY RANGE COLUMNS (call_start) (
    PARTITION p_init  VALUES LESS THAN ('2027-01-01'),
    PARTITION pmax    VALUES LESS THAN (MAXVALUE)
);

-- ------------------------------------------------------------------ calls_dlq
-- Сюда app_db кладёт сообщения без tenant_id (ТЗ п.3: «без него — отклонить,
-- не молча в system»). Отклонённое тело сохраняется для разбора, иначе
-- потеря звонка необнаружима.
CREATE TABLE calls_dlq (
    id         BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    reason     VARCHAR(255) NOT NULL,
    body       MEDIUMTEXT   NOT NULL,
    created_at DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    KEY idx_dlq_created (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
