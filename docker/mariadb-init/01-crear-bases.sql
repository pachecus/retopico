-- MariaDB corre esto una sola vez, cuando el volumen está vacío.
-- La base viva la crea el entrypoint vía MARIADB_DATABASE; acá se agrega la
-- congelada, que tiene el mismo esquema y guarda una foto del corpus para que
-- los experimentos sean reproducibles.
CREATE DATABASE IF NOT EXISTS social_media_db_frozen
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_uca1400_ai_ci;
