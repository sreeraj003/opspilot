-- The mock API connects as this read-only account, never as the owner.
-- Even if a write statement got past the API's own check, PostgreSQL refuses it:
-- the role has SELECT only, and every transaction is read-only by default.
-- The database port is not published outside Docker, so this fixed password is
-- only reachable by the API container.

CREATE ROLE opspilot_reader LOGIN PASSWORD 'reader-local-only';
GRANT CONNECT ON DATABASE company TO opspilot_reader;
GRANT USAGE ON SCHEMA sales TO opspilot_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA sales TO opspilot_reader;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;

ALTER ROLE opspilot_reader SET default_transaction_read_only = on;
ALTER ROLE opspilot_reader SET statement_timeout = '15s';
ALTER ROLE opspilot_reader SET search_path = sales;
