DROP DATABASE IF EXISTS social_media_db;
CREATE DATABASE social_media_db;
USE social_media_db;

CREATE TABLE social_media (
    id_sm INT PRIMARY KEY AUTO_INCREMENT,
    name_sm VARCHAR(20)
);
INSERT INTO social_media (name_sm) 
VALUES 
    ('Forobolso'),
    ('GameOver Uruguay'),
    ('Reddit'),
    ('Youtube');

CREATE TABLE forum (
    id_f INT PRIMARY KEY AUTO_INCREMENT,
    id_sm INT,
    name_f VARCHAR(200),
    last_update_f TIMESTAMP,
    FOREIGN KEY (id_sm) REFERENCES social_media(id_sm)
);

CREATE TABLE thread (
    id_t INT PRIMARY KEY AUTO_INCREMENT,
    id_f INT,
    name_t VARCHAR(200),
    last_update_t TIMESTAMP,
    FOREIGN KEY (id_f) REFERENCES forum(id_f)
);

CREATE TABLE messages (
    id_m BIGINT PRIMARY KEY AUTO_INCREMENT,
    id_t INT,
    message_m VARCHAR(500),
    clean_message_m VARCHAR(500),
    date_m TIMESTAMP,
    /* EMBEDDING */
    FOREIGN KEY (id_t) REFERENCES thread(id_t)
);

CREATE TABLE run (
    id_r INT PRIMARY KEY AUTO_INCREMENT,
    date_r TIMESTAMP,
    /* name_r VARCHAR(20), */
    desc_r VARCHAR(500),
    topic_qtty_r INT
);

CREATE TABLE dynamic_topics (
    id_dt INT PRIMARY KEY AUTO_INCREMENT,
    id_r INT,
    name_dt VARCHAR(100),
    FOREIGN KEY (id_r) REFERENCES run(id_r)
);

CREATE TABLE message_dt (
    id_m BIGINT,
    id_dt INT,
    probability_md FLOAT,
    PRIMARY KEY (id_m, id_dt),
    FOREIGN KEY (id_m) REFERENCES messages(id_m),
    FOREIGN KEY (id_dt) REFERENCES dynamic_topics(id_dt)
);

CREATE TABLE thread_dt (
    id_t INT,
    id_dt INT,
    probability_td FLOAT,
    PRIMARY KEY (id_t, id_dt),
    FOREIGN KEY (id_t) REFERENCES thread(id_t),
    FOREIGN KEY (id_dt) REFERENCES dynamic_topics(id_dt)
);