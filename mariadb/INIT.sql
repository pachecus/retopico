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

CREATE TABLE canal (
    id_c INT PRIMARY KEY AUTO_INCREMENT,
    id_sm INT,
    name_c VARCHAR(200),
    last_update_c TIMESTAMP,
    FOREIGN KEY (id_sm) REFERENCES social_media(id_sm)
);
INSERT INTO canal (id_sm, name_c, last_update_c) 
VALUES (1, 'SQL Discussion', CURRENT_TIMESTAMP);

CREATE TABLE forum (
    id_f INT PRIMARY KEY AUTO_INCREMENT,
    id_c INT,
    name_f VARCHAR(200),
    last_update_f TIMESTAMP,
    FOREIGN KEY (id_c) REFERENCES canal(id_c)
);
INSERT INTO forum (id_c, name_f, last_update_f) 
VALUES (1, 'SQL Discussion', CURRENT_TIMESTAMP);

CREATE TABLE messages (
    id_m BIGINT PRIMARY KEY AUTO_INCREMENT,
    id_f INT,
    message_m VARCHAR(500),
    clean_message_m VARCHAR(500),
    date_m TIMESTAMP,
    /* EMBEDDING */
    FOREIGN KEY (id_f) REFERENCES forum(id_f)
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