-- 0.8: logins, sessions and API keys move to the main database, which can hold many
-- entities. (An install upgraded from 0.7 copies them across before this runs.)

DROP TABLE sessions;
DROP TABLE api_keys;
DROP TABLE users;
