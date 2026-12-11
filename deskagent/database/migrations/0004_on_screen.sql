-- 0004_on_screen: Screen mode. The task is done through the apps on screen, like a person would
-- (mouse, keyboard, looking at the screen), instead of by editing files directly.
ALTER TABLE tasks ADD COLUMN on_screen INTEGER NOT NULL DEFAULT 0 CHECK (on_screen IN (0, 1));
