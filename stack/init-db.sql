-- The image runs this once on a new cluster. The application never gets the
-- postgres superuser password. psql quotes the role password as an SQL literal.
\set ON_ERROR_STOP on
\getenv app_password FORGEJO_DB_PASSWORD
CREATE ROLE forgejo LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :'app_password';
CREATE DATABASE forgejo WITH OWNER forgejo ENCODING 'UTF8' TEMPLATE template0;
