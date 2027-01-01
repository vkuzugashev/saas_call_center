-- 05-crm.sql — каталог CRM площадки (централизовано, platform_admin) и выбор
-- CRM компании + её переменные (tenant_admin). bitrix24 / amoCRM — seed.
-- initdb: свежий том. Для существующей БД — services/mariadb/migrations/.

-- --------------------------------------------------------------- crm_defs
-- Каталог CRM площадки: какие CRM доступны компаниям и какие переменные
-- каждая требует (одна строка на CRM, crm_type уникален). variables — JSON-
-- массив {name,label,type,secret}: secret=1 маскируется на экране тенанта.
-- Правит platform_admin (централизовано — каталог один на все компании).
CREATE TABLE crm_defs (
    id          INT          NOT NULL AUTO_INCREMENT,
    crm_type    VARCHAR(32)  NOT NULL,
    label       VARCHAR(128) NOT NULL,
    variables   JSON         NULL,
    created_at  DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at  DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP
                             ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uq_crm_defs_type (crm_type)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

INSERT INTO crm_defs (crm_type, label, variables)
VALUES ('bitrix24', 'Bitrix24',
        '[{"name":"domain","label":"Домен Bitrix24 (b24-xxx.bitrix24.ru)","type":"text","secret":0},'
        '{"name":"user_id","label":"ID пользователя вебхука","type":"text","secret":0},'
        '{"name":"webhook_code","label":"Код вебхука (rest/<user_id>/<code>/)","type":"text","secret":1}]'),
       ('amoCRM', 'amoCRM',
        '[{"name":"subdomain","label":"Поддомен (yourcompany.amocrm.ru)","type":"text","secret":0},'
        '{"name":"client_id","label":"Client ID (OAuth)","type":"text","secret":0},'
        '{"name":"client_secret","label":"Client Secret","type":"text","secret":1},'
        '{"name":"redirect_uri","label":"Redirect URI","type":"text","secret":0}]')
ON DUPLICATE KEY UPDATE label = VALUES(label), variables = VALUES(variables);

-- -------------------------------------------------------------- tenant_crm
-- Выбор CRM компании + её переменные (одна строка на tenant). cfg — JSON
-- {var_name: value}. Нет строки (или crm_type='') — CRM выключена: отправка
-- в CRM не настраивается, dispatch остаётся на tenant_webhook.url (вне скоупа).
-- Для bitrix24 compose_url собирает https://{domain}/rest/{user_id}/{code}/
-- в tenant_webhook.url — существующий dispatch (app_new_call) работает сразу.
CREATE TABLE tenant_crm (
    tenant_id   VARCHAR(32)  NOT NULL,
    crm_type    VARCHAR(32)  NOT NULL DEFAULT '',
    cfg         JSON         NULL,
    updated_at  DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP
                             ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (tenant_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;