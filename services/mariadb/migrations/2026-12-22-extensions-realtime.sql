-- ТЗ п.5.1/6.1: диалплан в realtime (таблица extensions, читается при звонке,
-- reload не нужен). Строки пишет signup (1 строка на компанию, контекст
-- <tenant>-inbound, не файл) и экран «Входящий звонок» (s,1 Playback /
-- s,2 Queue — данные формы; маршрутизацию исполняет статический [tenant-in]
-- через func_odbc, поэтому realtime-строка — запись факта, а не файл).
-- Имена таблиц семейств задаёт третья колонка extconfig; здесь — дефолт.
CREATE TABLE IF NOT EXISTS extensions (
    id            BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    tenant_id     VARCHAR(32)     NOT NULL,
    context       VARCHAR(64)     NOT NULL,
    exten         VARCHAR(16)     NOT NULL,
    priority      SMALLINT        NOT NULL,
    app           VARCHAR(64)     NOT NULL,
    appdata       VARCHAR(255)    DEFAULT NULL,
    PRIMARY KEY (id),
    UNIQUE KEY uq_extensions_ctx_exten_prio (context, exten, priority),
    KEY idx_extensions_tenant (tenant_id),
    KEY idx_extensions_context (context)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
