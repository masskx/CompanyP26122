-- The Excel monitoring-report workflow was removed. Drop its metadata table on databases
-- created before the removal; the table is no longer created by 003 for new databases.
DROP TABLE IF EXISTS assistant_report;
