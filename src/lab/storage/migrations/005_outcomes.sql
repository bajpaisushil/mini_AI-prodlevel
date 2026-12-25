-- How a request ended, for totals. NULL if it failed or was abandoned.
ALTER TABLE traces ADD COLUMN outcome TEXT CHECK (outcome IN ('answered', 'refused', 'blocked'));
CREATE INDEX traces_by_time ON traces (tenant_id, created_at);
