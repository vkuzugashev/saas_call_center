-- Связка «Сотрудник → SIP-номер» (объединение справочников «Пользователи» и
-- «Номера»): tenant_extensions.user_id ссылается на users.id. Nullable —
-- номер может существовать без аккаунта консоли, аккаунт — без номера.
-- Идемпотентно: повторный накат не падает (IF NOT EXISTS, MariaDB 10.6+).
ALTER TABLE tenant_extensions ADD COLUMN IF NOT EXISTS user_id INT NULL;
ALTER TABLE tenant_extensions ADD KEY IF NOT EXISTS idx_te_user_id (user_id);

