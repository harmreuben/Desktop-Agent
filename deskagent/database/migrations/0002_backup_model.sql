-- 0002_backup_model: optional second model, used automatically when the main one is busy.
ALTER TABLE ai_providers ADD COLUMN fallback_model TEXT;
