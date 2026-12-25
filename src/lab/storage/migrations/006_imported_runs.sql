-- Runs that were measured on another computer and loaded from a file. They can be read and compared like all others, but
-- their answers are never used again for a new run, because the times would be those of the other computer.
ALTER TABLE runs ADD COLUMN imported INTEGER NOT NULL DEFAULT 0 CHECK (imported IN (0, 1));
