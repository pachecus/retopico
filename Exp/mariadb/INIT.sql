DROP DATABASE IF EXISTS social_media_db;
CREATE DATABASE social_media_db
    CHARACTER SET utf8mb4
    COLLATE utf8mb4_bin;
USE social_media_db;

-- con utf8mb4_bin:
-- 'Hola' = 'hola' da FALSE
-- 'jose' = 'josé' da FALSE
-- ORDER BY ordena por valor numerico del byte
-- Si queremos orden linguistico y que las primera dos sean TRUE tendriamos que usar: utf8mb4_unicode_ci

-- Red Social
CREATE TABLE social_media (
    id_sm INT PRIMARY KEY AUTO_INCREMENT,
    name_sm VARCHAR(50) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

INSERT INTO social_media (name_sm)
VALUES
    ('Forobolso'),
    ('GameOver Uruguay'),
    ('Montevideo Portal'),
    ('Reddit'),
    ('UruguayMilitaria'),
    ('X (Twitter)'),
    ('Youtube');

-- Foro/Canal
CREATE TABLE forum (
    id_f INT PRIMARY KEY AUTO_INCREMENT,
    id_sm INT NOT NULL,
    name_f VARCHAR(200) NOT NULL,
    last_update_f TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    FOREIGN KEY (id_sm) REFERENCES social_media(id_sm)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

-- Hilo/Video
CREATE TABLE thread (
    id_t INT PRIMARY KEY AUTO_INCREMENT,
    id_f INT NOT NULL,
    name_t VARCHAR(200) NOT NULL,
    last_update_t TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    FOREIGN KEY (id_f) REFERENCES forum(id_f)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

-- Stop Words
CREATE TABLE stop_words (
    id_sw INT PRIMARY KEY AUTO_INCREMENT,
    date_sw TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    desc_sw VARCHAR(500),
    version_sw VARCHAR(20) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

-- Corrida/run
CREATE TABLE run (
    id_r INT PRIMARY KEY AUTO_INCREMENT,
    id_sw INT,
    date_r TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    desc_r VARCHAR(500),
    topic_qtty_r INT,
    FOREIGN KEY (id_sw) REFERENCES stop_words(id_sw)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

-- Mensajes/messages
CREATE TABLE messages (
    id_m BIGINT PRIMARY KEY AUTO_INCREMENT,
    id_t INT NOT NULL,
    message_m TEXT NOT NULL,
    language_m VARCHAR(10),
    date_m TIMESTAMP NOT NULL,
    FOREIGN KEY (id_t) REFERENCES thread(id_t)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

-- Clean Messages and embeddings
CREATE TABLE message_versions (
    id_m BIGINT NOT NULL,
    id_sw INT NOT NULL,
    clean_message TEXT,
    embedding VECTOR(1024),  -- ajustar dimensión al modelo real
    PRIMARY KEY (id_m, id_sw),
    FOREIGN KEY (id_m) REFERENCES messages(id_m),
    FOREIGN KEY (id_sw) REFERENCES stop_words(id_sw),
    VECTOR INDEX (embedding)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

-- Topicos dinámicos
CREATE TABLE dynamic_topics (
    id_dt INT PRIMARY KEY AUTO_INCREMENT,
    id_r INT NOT NULL,
    name_dt VARCHAR(100),
    FOREIGN KEY (id_r) REFERENCES run(id_r)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

-- Topico x Mensaje
CREATE TABLE message_dt (
    id_m BIGINT NOT NULL,
    id_dt INT NOT NULL,
    probability_md FLOAT,
    PRIMARY KEY (id_m, id_dt),
    FOREIGN KEY (id_m) REFERENCES messages(id_m),
    FOREIGN KEY (id_dt) REFERENCES dynamic_topics(id_dt)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

--Topico x Hilo
CREATE TABLE thread_dt (
    id_t INT NOT NULL,
    id_dt INT NOT NULL,
    probability_td FLOAT,
    PRIMARY KEY (id_t, id_dt),
    FOREIGN KEY (id_t) REFERENCES thread(id_t),
    FOREIGN KEY (id_dt) REFERENCES dynamic_topics(id_dt)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

-- Schedule/Orquestador
CREATE TABLE schedule (
    id_schedule INT PRIMARY KEY AUTO_INCREMENT,
    service_s VARCHAR(100) NOT NULL,
    enabled_s BOOLEAN DEFAULT TRUE,
    interval_time_s INT,
    last_run_s TIMESTAMP NULL,
    status_s VARCHAR(20)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;