-- B2 Feldera SQL draft. NOT_COMPILED: do not treat as an accepted runtime program.
-- Compile and test against the exact Feldera image tag+digest before use.
-- Integer SUM width, ROW_NUMBER incrementalization, API ingress, and barrier
-- semantics require fixed-version verification per B2_ADAPTER_CONTRACT.md.

CREATE TABLE universe (
  cell BIGINT NOT NULL,
  bucket BIGINT NOT NULL,
  PRIMARY KEY (cell, bucket)
);
CREATE TABLE queries (
  query_id VARCHAR NOT NULL PRIMARY KEY
);
CREATE TABLE membership (
  query_id VARCHAR NOT NULL,
  cell BIGINT NOT NULL,
  bucket BIGINT NOT NULL,
  PRIMARY KEY (query_id, cell, bucket)
);

CREATE TABLE obs_events (
  seq BIGINT NOT NULL,
  event_id VARCHAR NOT NULL,
  entity_id VARCHAR NOT NULL,
  version BIGINT NOT NULL,
  op VARCHAR NOT NULL,
  cell BIGINT NOT NULL,
  bucket BIGINT NOT NULL,
  value BIGINT NOT NULL
);
CREATE TABLE claim_events (
  seq BIGINT NOT NULL,
  event_id VARCHAR NOT NULL,
  entity_id VARCHAR NOT NULL,
  version BIGINT NOT NULL,
  op VARCHAR NOT NULL,
  cell BIGINT NOT NULL,
  bucket BIGINT NOT NULL,
  covered BIGINT NOT NULL
);

-- Select the highest version first, then filter tombstones.
CREATE VIEW latest_obs AS
SELECT entity_id, version, op, cell, bucket, value FROM (
  SELECT *, ROW_NUMBER() OVER (PARTITION BY entity_id ORDER BY version DESC) AS rn
  FROM obs_events
) WHERE rn = 1 AND op = 'upsert';

CREATE VIEW latest_claim AS
SELECT cell, bucket, version, covered FROM (
  SELECT *, ROW_NUMBER() OVER (PARTITION BY cell, bucket ORDER BY version DESC) AS rn
  FROM claim_events
) WHERE rn = 1;

CREATE VIEW cell_state AS
SELECT u.cell, u.bucket,
  CASE WHEN c.covered = 1 AND o.n > 0 THEN o.n ELSE 0 END AS n,
  CASE WHEN c.covered = 1 AND o.n > 0 THEN o.s ELSE 0 END AS s,
  CASE WHEN c.covered = 1 AND o.n > 0 THEN 1 ELSE 0 END AS covered
FROM universe u
LEFT JOIN latest_claim c ON c.cell = u.cell AND c.bucket = u.bucket
LEFT JOIN (
  SELECT cell, bucket, COUNT(*) AS n, SUM(value) AS s
  FROM latest_obs GROUP BY cell, bucket
) o ON o.cell = u.cell AND o.bucket = u.bucket;

CREATE MATERIALIZED VIEW query_output AS
SELECT q.query_id,
  COALESCE(SUM(cs.n), 0) AS observation_count,
  COALESCE(SUM(cs.s), 0) AS observed_sum,
  COALESCE(SUM(cs.covered), 0) AS covered_cells,
  COALESCE(m.expected, 0) AS expected_cells,
  CASE WHEN COALESCE(m.expected, 0) > 0
       THEN CAST(COALESCE(SUM(cs.covered), 0) AS DOUBLE) / m.expected
       ELSE NULL END AS coverage_ratio
FROM queries q
LEFT JOIN (
  SELECT query_id, COUNT(*) AS expected FROM membership GROUP BY query_id
) m ON m.query_id = q.query_id
LEFT JOIN membership mem ON mem.query_id = q.query_id
LEFT JOIN cell_state cs ON cs.cell = mem.cell AND cs.bucket = mem.bucket
GROUP BY q.query_id, m.expected;
