-- Local development only. The agents will connect with this read-only user.
CREATE ROLE reader LOGIN PASSWORD 'reader_dev';
GRANT USAGE ON SCHEMA public TO reader;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO reader;
ALTER ROLE reader SET statement_timeout = '10s';
