-- Independent full reconstruction from this method's committed event log.
WITH ranked_obs AS (
 SELECT *, ROW_NUMBER() OVER (PARTITION BY entity_id ORDER BY version DESC) rn
 FROM events WHERE kind='obs'
), ranked_claim AS (
 SELECT *, ROW_NUMBER() OVER (PARTITION BY cell,bucket ORDER BY version DESC) rn
 FROM events WHERE kind='claim'
), vals AS (
 SELECT cell,bucket,COUNT(*) n,SUM(value) s FROM ranked_obs
 WHERE rn=1 AND op='upsert' GROUP BY cell,bucket
), cells AS (
 SELECT u.cell,u.bucket,
 CASE WHEN c.covered=1 AND v.n>0 THEN v.n ELSE 0 END n,
 CASE WHEN c.covered=1 AND v.n>0 THEN v.s ELSE 0 END s,
 CASE WHEN c.covered=1 AND v.n>0 THEN 1 ELSE 0 END covered
 FROM universe u LEFT JOIN ranked_claim c
 ON c.cell=u.cell AND c.bucket=u.bucket AND c.rn=1
 LEFT JOIN vals v ON v.cell=u.cell AND v.bucket=u.bucket
)
SELECT q.query_id,COALESCE(SUM(c.n),0),COALESCE(SUM(c.s),0),
 COALESCE(SUM(c.covered),0),COUNT(m.cell),
 CASE WHEN COUNT(m.cell)>0 THEN CAST(COALESCE(SUM(c.covered),0) AS REAL)/COUNT(m.cell) ELSE NULL END
FROM queries q LEFT JOIN membership m ON q.query_id=m.query_id
LEFT JOIN cells c ON c.cell=m.cell AND c.bucket=m.bucket
GROUP BY q.query_id ORDER BY q.query_id;
