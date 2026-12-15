-- Runs once, when the local Postgres volume is first created.
-- Tests use their own database so they can wipe tables freely.
CREATE DATABASE payline_test OWNER payline;
