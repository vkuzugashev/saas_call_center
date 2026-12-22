-- ТЗ п.8: категория 'problem' для фильтра транскрибации premium-плана
-- (app_snd_trns/app_summary: premium — только category='problem').
INSERT IGNORE INTO call_categories (id, name, slug) VALUES (9001, 'Проблема', 'problem');
