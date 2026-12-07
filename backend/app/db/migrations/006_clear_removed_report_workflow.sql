-- The Excel report workflow was removed. Old conversations may still carry its id; clear it
-- so clients do not render a workflow tag that no longer exists.
UPDATE chat_session SET workflow = NULL WHERE workflow = 'monitoring_report';
