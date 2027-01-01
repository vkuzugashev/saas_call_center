UPDATE calls SET call_end = DATE_ADD(call_start, INTERVAL 65 SECOND)
WHERE call_status IN ('ANSWER','ANSWERED') AND call_end IS NULL;
SELECT ROW_COUNT();
SELECT id, call_status, call_start, call_end FROM calls ORDER BY call_start DESC LIMIT 5;
