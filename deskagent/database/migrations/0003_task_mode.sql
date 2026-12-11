-- 0003_task_mode: how a task may act.
--   auto   = plan and carry out the work
--   plan   = only look and propose a plan (read-only tools)
--   review = only look and report findings, e.g. a code review (read-only tools)
ALTER TABLE tasks ADD COLUMN mode TEXT NOT NULL DEFAULT 'auto' CHECK (mode IN ('auto', 'plan', 'review'));
